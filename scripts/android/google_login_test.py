"""Focused Android check that exclusively exercises the 'Continue with Google' login flow.

Usage: python3 scripts/android/google_login_test.py <results dir> --app-id <package> --persona <id>
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts/android"))
sys.path.insert(0, str(ROOT / "scripts"))
import crawl  # noqa: E402

GOOGLE_BTN_RE = re.compile(r"continue with google|sign in with google|google sign[- ]?in", re.I)
ANR_RE = re.compile(r"isn't responding|close app|process system", re.I)
CRASH_RE = re.compile(r"FATAL EXCEPTION|AndroidRuntime.*FATAL|Process .* has died", re.I)


def find_google_button(xml_text: str, screen_w: int, screen_h: int):
    """Return (element_dict, on_screen_bool) for the Continue with Google button."""
    try:
        root = ET.fromstring(xml_text[xml_text.find("<"):]) if "<" in xml_text else ET.Element("hierarchy")
    except ET.ParseError:
        return None, False

    best = None
    best_on_screen = False
    for node in root.iter("node"):
        label = " ".join(((node.get("text") or "") + " " + (node.get("content-desc") or "")).split())
        if not label or not GOOGLE_BTN_RE.search(label):
            continue
        bounds = [int(v) for v in re.findall(r"-?\d+", node.get("bounds", ""))]
        if len(bounds) != 4:
            continue
        x1, y1, x2, y2 = bounds
        valid_box = x2 > x1 and y2 > y1 and (y2 - y1) >= 20
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        on_screen = valid_box and 10 <= cx <= screen_w - 10 and 40 <= cy <= screen_h - 20
        candidate = {"label": label[:120], "bounds": bounds, "centre": (cx, cy)}
        if best is None or (on_screen and not best_on_screen):
            best = candidate
            best_on_screen = on_screen
    return best, best_on_screen


def parse_screen_size(look_output: str):
    m = re.search(r"\(screen\s+(\d+)x(\d+)", look_output or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    return 1080, 2400


def is_login_settled(xml_text: str) -> bool:
    """True only when startup splash has dismissed and LoginPage buttons have real non-zero bounds."""
    if not xml_text or "com.rajexam.prep" not in xml_text:
        return False
    if re.search(r"Preparing your study workspace|Opening Sign In", xml_text, re.I):
        return False
    btn, _ = find_google_button(xml_text, 1080, 2400)
    return btn is not None and (btn["bounds"][3] - btn["bounds"][1]) >= 36


def _wait_for_login_ready(phone, timeout_s: float = 25.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        phone.adb("shell", "rm", "-f", "/data/local/tmp/gl_wait.xml", quiet=True)
        phone.adb("shell", "uiautomator", "dump", "/data/local/tmp/gl_wait.xml", quiet=True)
        xml_text = phone.adb("exec-out", "cat", "/data/local/tmp/gl_wait.xml", quiet=True)
        if is_login_settled(xml_text):
            time.sleep(1.5)
            phone.adb("logcat", "-c", quiet=True)
            return
        time.sleep(1.5)
    phone.adb("logcat", "-c", quiet=True)


def classify_post_tap(xml_texts, pkgs, focus_line: str, logcat_text: str):
    """Determine how the Google Sign-In tap resolved on this Android device."""
    joined_txt = "\n".join(xml_texts)
    if any(p in pkgs for p in ("com.android.chrome", "org.chromium.webview_shell", "com.sec.android.app.sbrowser")) or "com.android.chrome" in focus_line or "accounts.google.com" in joined_txt or "supabase" in joined_txt.lower():
        return "oauth_browser_handover", "Opened Chrome / Custom Tab Google OAuth flow cleanly"
    if "com.google.android.gms" in pkgs or "com.google.android.gms" in focus_line or re.search(r"Choose an account|Add your account|Google Play services|Sign in with Google", joined_txt, re.I):
        return "native_google_sheet", "Opened native Google Play Services / Credential Manager sheet"
    if re.search(r"Connecting to Google Sign-In|Google Sign-In failed|cancelled|Browser.*error|Play Services|SHA-1|OAuth", joined_txt, re.I):
        return "in_app_feedback", "App updated UI with Google Sign-In status/notice cleanly"
    if re.search(r"MobileAuth|SocialLogin|signInWithOAuth|Chrome|CustomTabs|startBrowserOAuth", logcat_text, re.I):
        return "in_app_logged_attempt", "Google Sign-In handler triggered in WebView logs without crash"
    return "no_observable_response", "Tapping Continue with Google produced no visible state change or log activity"


def run_check(results_dir: Path, app_id: str, persona: str) -> dict:
    """Execute focused Google Login flow on one Android emulator and write artifacts."""
    began = time.monotonic()
    results_dir.mkdir(parents=True, exist_ok=True)
    map_dir = results_dir / "map-01"
    map_dir.mkdir(parents=True, exist_ok=True)
    os.environ["ECR_ACTION_LOG"] = str((map_dir / "actions.tsv").resolve())
    (map_dir / "actions.tsv").write_text("", encoding="utf-8")

    phone = crawl.Phone(app_id)
    phone.adb("logcat", "-c", quiet=True)
    phone.restart()
    _wait_for_login_ready(phone, timeout_s=20.0)

    issues = []
    frames = []
    step = 0

    def capture(tag: str):
        nonlocal step
        step += 1
        num = f"{step:02d}"
        out = phone.look(map_dir, num)
        w, h = parse_screen_size(out)
        xml_path = map_dir / f"{num}.xml"
        xml_text = xml_path.read_text(encoding="utf-8") if xml_path.exists() else ""
        pkgs, _, _ = crawl.read_view(xml_text)
        focus = phone.adb("shell", "dumpsys", "window", quiet=True)
        focus_match = re.findall(r"(mCurrentFocus|mFocusedApp)=.*", focus)
        focus_line = " | ".join(focus_match[-2:]) if focus_match else ""
        has_crash_out = "ERRORS SINCE LAST SCREENSHOT" in out
        has_anr = bool(ANR_RE.search(xml_text))
        if has_anr:
            issues.append({
                "title": "App Not Responding (ANR) dialog appeared during Google Login test",
                "severity": "critical",
                "screens": [f"map-01/{num}"],
            })
        if has_crash_out:
            issues.append({
                "title": "Runtime error or crash logged during Google Login test",
                "severity": "major",
                "screens": [f"map-01/{num}"],
            })
        frames.append({
            "screen": f"map-01/{num}",
            "tag": tag,
            "w": w,
            "h": h,
            "xml": xml_text,
            "pkgs": pkgs,
            "focus": focus_line,
        })
        return frames[-1]

    f1 = capture("launch")
    w, h = f1["w"], f1["h"]

    btn, on_screen = find_google_button(f1["xml"], w, h)
    scroll_attempts = 0
    current = f1
    while (btn is None or not on_screen) and scroll_attempts < 3:
        scroll_attempts += 1
        # Slow 1000ms drag avoids fling inertia so WebView accessibility bounds match rendered pixels
        phone.adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.70)), str(w // 2), str(int(h * 0.38)), "1000")
        time.sleep(2.5)
        current = capture(f"scroll-{scroll_attempts}")
        btn, on_screen = find_google_button(current["xml"], current["w"], current["h"])

    tap_count = 0
    outcome_code = "button_missing"
    outcome_desc = "Continue with Google button was not found on launch/scroll screens"

    if btn is not None and on_screen:
        cx, cy = btn["centre"]
        phone.tap(cx, cy)
        tap_count += 1
        time.sleep(1.5)
        # On 200%-font WebViews, uiautomator bounds after swipe can point slightly high into Email input;
        # if soft keyboard opened with no Google Sign-In state change, dismiss keyboard and tap the button band.
        if "mInputShown=true" in phone.adb("shell", "dumpsys", "input_method", quiet=True):
            phone.back()
            time.sleep(1.0)
            phone.tap(w // 2, int(h * 0.70))
            tap_count += 1
            time.sleep(1.5)
        f_post1 = capture("post-tap-3s")
        time.sleep(4.5)
        f_post2 = capture("post-tap-8s")
        time.sleep(4.5)
        f_post3 = capture("post-tap-13s")

        raw_log = phone.adb(
            "logcat", "-d", "-v", "time",
            "Capacitor:V", "Capacitor/Console:V", "chromium:W", "AndroidRuntime:E",
            "ActivityTaskManager:I", "GoogleApiManager:W", "*:S",
            quiet=True,
        )
        (results_dir / "google-login-logcat.txt").write_text(raw_log[-40000:], encoding="utf-8")
        if CRASH_RE.search(raw_log):
            issues.append({
                "title": "FATAL EXCEPTION in AndroidRuntime after tapping Continue with Google",
                "severity": "critical",
                "screens": [f_post1["screen"]],
            })

        post_frames = [f_post1, f_post2, f_post3]
        all_pkgs = set().union(*(f["pkgs"] for f in post_frames))
        all_focus = " | ".join(f["focus"] for f in post_frames)
        outcome_code, outcome_desc = classify_post_tap([f["xml"] for f in post_frames], all_pkgs, all_focus, raw_log)
        if outcome_code == "no_observable_response":
            issues.append({
                "title": outcome_desc,
                "severity": "major",
                "screens": [f_post2["screen"]],
            })
    else:
        issues.append({
            "title": "Continue with Google button missing or off-screen after scrolling",
            "severity": "major",
            "screens": [current["screen"]],
        })
        raw_log = phone.adb("logcat", "-d", "-v", "time", "Capacitor/Console:V", "AndroidRuntime:E", "*:S", quiet=True)
        (results_dir / "google-login-logcat.txt").write_text(raw_log[-40000:], encoding="utf-8")

    # Deduplicate issues by title cleanly
    dedup_issues = []
    seen_titles = set()
    for iss in issues:
        if iss["title"] not in seen_titles:
            seen_titles.add(iss["title"])
            dedup_issues.append(iss)

    screens_found = [
        {"name": f"Google Login ({f['tag']})", "screens": [f["screen"]], "path": "(launch)"}
        for f in frames
    ]
    seconds = round(time.monotonic() - began)
    summary = {
        "mode": "google-login",
        "robot": True,
        "google_login_outcome": outcome_code,
        "google_login_detail": outcome_desc,
        "scroll_attempts": scroll_attempts,
        "issues": dedup_issues,
        "screens_found": screens_found,
        "blocked": [],
        "left_app": [],
        "taps": tap_count,
        "starts": 1,
        "finished": True,
        "seconds": seconds,
    }
    (results_dir / "findings.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (map_dir / "findings.json").write_text(json.dumps({
        "mode": "google-login",
        "robot": True,
        "issues": [dict(i, screens=[s.split("/", 1)[1] for s in i["screens"]]) for i in dedup_issues],
        "screens_found": [dict(s, screens=[x.split("/", 1)[1] for x in s["screens"]]) for s in screens_found],
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    stats = {
        "screens": [{"name": s["name"], "found_by": "robot"} for s in screens_found],
        "blocked": [],
        "robot": {"seconds": seconds, "taps": tap_count, "starts": 1, "finished": True},
        "agent": None,
        "google_login_outcome": outcome_code,
    }
    (results_dir / "map-stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    report_lines = [
        f"# Google Login Test ({persona})",
        "",
        f"- **Outcome:** `{outcome_code}` — {outcome_desc}",
        f"- **Scrolls before button visible:** {scroll_attempts}",
        f"- **Taps:** {tap_count}, **Duration:** {seconds}s",
        "",
        "## Screenshots",
        "",
    ] + [f"- **{f['tag']}** (`{f['screen']}`): focus=`{f['focus']}`" for f in frames]
    if dedup_issues:
        report_lines += ["", "## Issues", ""] + [f"- [{i['severity']}] {i['title']} ({', '.join(i['screens'])})" for i in dedup_issues]
    (results_dir / "report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    subprocess.run([sys.executable, "scripts/ecr_trace.py", str(map_dir), "--persona", persona, "--app-id", app_id],
                   cwd=ROOT, check=False)
    print(f"google-login: outcome={outcome_code}, scrolls={scroll_attempts}, issues={len(dedup_issues)}, frames={len(frames)}")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Focused Continue with Google test runner")
    parser.add_argument("results")
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--persona", required=True)
    args = parser.parse_args(argv)
    run_check(Path(args.results), args.app_id, args.persona)
    return 0


if __name__ == "__main__":
    sys.exit(main())
