"""Focused Android check that exercises Disha AI Tutor end-to-end on real emulators.

Usage: python3 scripts/android/disha_ai_test.py <results dir> --app-id <package> --persona <id>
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
import google_login_test as glt  # noqa: E402

SKIP_OR_GUEST_RE = re.compile(r"^(skip|continue as guest|explore as guest)$", re.I)
PERMISSION_ALLOW_RE = re.compile(r"^(allow|while using the app|only this time|ok)$", re.I)
DISHA_AI_TAB_RE = re.compile(r"^(open disha ai tutor|disha ai)$", re.I)
AI_HEADER_RE = re.compile(r"^(Disha AI Tutor|24[×x]7 Rajasthan Exam AI Mentor)$", re.I)
OVERLAY_CRASH_RE = re.compile(r"Encountered an Issue", re.I)
WEAKNESS_CARD_RE = re.compile(r"AI Weakness Diagnosis", re.I)
SETTINGS_BTN_RE = re.compile(r"^(ai settings & models|configure|ai engine settings)$", re.I)
SEND_BTN_RE = re.compile(r"^send message$", re.I)
CLOSE_BTN_RE = re.compile(r"^close$", re.I)
INPUT_HINT_RE = re.compile(r"Ask your exam doubt|Listening\.\.\.", re.I)
FREE_OR_VIP_GATE_RE = re.compile(
    r"VIP पास|VIP Pass|Unlock VIP Pass|मुफ़्त AI डाउट|Please sign in|Sign In on Profile|Check / Add API Key|Configure|API Key|Gemini|OpenRouter|POSTMORTEM|पोस्टमॉर्टम|अध्ययन नुस्खा|kadam|कदम",
    re.I,
)


def parse_bounds(bounds_str: str):
    vals = [int(v) for v in re.findall(r"-?\d+", bounds_str or "")]
    if len(vals) != 4:
        return None
    x1, y1, x2, y2 = vals
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def find_node(xml_text: str, pattern, screen_w: int, screen_h: int, class_hint: str = ""):
    """Find best UIAutomator node matching pattern or class_hint, preferring visible on-screen elements."""
    try:
        root = ET.fromstring(xml_text[xml_text.find("<"):]) if "<" in xml_text else ET.Element("hierarchy")
    except ET.ParseError:
        return None, False

    best = None
    best_on_screen = False
    for node in root.iter("node"):
        cls = node.get("class") or ""
        label = " ".join(((node.get("text") or "") + " " + (node.get("content-desc") or "")).split())
        hint = (node.get("hint") or "").strip()
        combined = " ".join(part for part in (label, hint) if part)

        matched = False
        if pattern is not None and combined and pattern.search(combined):
            matched = True
        elif class_hint and cls == class_hint:
            matched = True
        if not matched:
            continue

        box = parse_bounds(node.get("bounds", ""))
        if not box:
            continue
        x1, y1, x2, y2 = box
        if (y2 - y1) < 18 or (x2 - x1) < 18:
            continue
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        on_screen = 4 <= cx <= screen_w - 4 and 40 <= cy <= screen_h - 10
        cand = {
            "label": (combined or cls)[:120],
            "bounds": box,
            "centre": (cx, cy),
            "class": cls,
        }
        if best is None or (on_screen and not best_on_screen):
            best = cand
            best_on_screen = on_screen
    return best, best_on_screen


def check_ai_modal_layout(xml_text: str, screen_w: int, screen_h: int) -> dict:
    """Inspect DishaAITutorModal accessibility/bounds for horizontal overflow and missing key controls."""
    try:
        root = ET.fromstring(xml_text[xml_text.find("<"):]) if "<" in xml_text else ET.Element("hierarchy")
    except ET.ParseError:
        return {"modal_open": False, "overflow_labels": [], "missing_sections": ["xml_parse_error"]}

    all_texts = []
    visible_texts = []
    overflow_labels = []
    for node in root.iter("node"):
        t = " ".join(((node.get("text") or "") + " " + (node.get("content-desc") or "")).split())
        if not t:
            continue
        all_texts.append(t)
        box = parse_bounds(node.get("bounds", ""))
        if box:
            visible_texts.append(t)
            if box[2] > screen_w + 4 and len(t) <= 80:
                overflow_labels.append(f"{t} (x2={box[2]} > w={screen_w})")

    joined = "\n".join(all_texts)
    modal_open = any(AI_HEADER_RE.search(t) for t in visible_texts)
    crashed = any(OVERLAY_CRASH_RE.search(t) for t in visible_texts)
    expected = [
        ("header", re.compile(r"^Disha AI Tutor$", re.I)),
        ("stats_total_practice", re.compile(r"Total Practice", re.I)),
        ("stats_accuracy", re.compile(r"Accuracy", re.I)),
        ("smart_suggestions", re.compile(r"Smart Suggestions Based on Your Data", re.I)),
        ("weakness_card", WEAKNESS_CARD_RE),
        ("send_button", SEND_BTN_RE),
    ]
    missing_sections = [
        name for name, pat in expected if not any(pat.search(t) for t in visible_texts)
    ]
    return {
        "modal_open": modal_open,
        "crashed": crashed,
        "overflow_labels": overflow_labels[:10],
        "missing_sections": missing_sections,
        "joined_text": joined,
    }


def classify_ai_response(xml_before: str, xml_after: str) -> tuple[str, str]:
    """Classify what happened inside Disha AI Tutor after tapping a prompt or sending a question."""
    if not xml_after:
        return "no_response", "Empty UI hierarchy after Disha AI interaction"
    if OVERLAY_CRASH_RE.search(xml_after):
        return "overlay_error_boundary", "Disha AI crashed into OverlayErrorBoundary (Encountered an Issue)"
    if FREE_OR_VIP_GATE_RE.search(xml_after) and xml_after != xml_before:
        if re.search(r"VIP पास|VIP Pass|Unlock VIP Pass", xml_after, re.I):
            return "vip_gate_shown", "Disha AI opened cleanly and enforced VIP/Free feature gate notice"
        if re.search(r"Please sign in|Sign In on Profile", xml_after, re.I):
            return "auth_required_english", "Disha AI surfaced English sign-in guidance with Sign In CTA cleanly"
        if re.search(r"API Key|Gemini|OpenRouter|Configure", xml_after, re.I):
            return "api_key_or_ai_notice", "Disha AI responded with API key setup / assistant guidance"
        return "ai_reply_rendered", "Disha AI rendered assistant response card"
    if re.search(r"Disha AI is preparing your answer", xml_after, re.I):
        return "ai_loading", "Disha AI entered loading/streaming response state"
    if xml_after != xml_before:
        return "ui_updated", "Disha AI updated chat view cleanly"
    return "no_response", "Tapping Disha AI prompt produced no visible UI update"


def _wait_until_home_or_login(phone, timeout_s: float = 25.0):
    """Wait until startup splash disappears and LoginPage or Home screen appears."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        phone.adb("shell", "rm", "-f", "/data/local/tmp/dai_wait.xml", quiet=True)
        phone.adb("shell", "uiautomator", "dump", "/data/local/tmp/dai_wait.xml", quiet=True)
        xml_text = phone.adb("exec-out", "cat", "/data/local/tmp/dai_wait.xml", quiet=True)
        if xml_text and "com.rajexam.prep" in xml_text:
            if not re.search(r"Preparing your study workspace|Opening Sign In", xml_text, re.I):
                if re.search(r"Skip|Continue as Guest|Continue with Google|Open Disha AI Tutor|Preparation Overview", xml_text, re.I):
                    time.sleep(1.2)
                    phone.adb("logcat", "-c", quiet=True)
                    return xml_text
        time.sleep(1.5)
    phone.adb("logcat", "-c", quiet=True)
    return ""


def run_check(results_dir: Path, app_id: str, persona: str) -> dict:
    """Execute Disha AI Tutor end-to-end verification on one Android emulator."""
    began = time.monotonic()
    results_dir.mkdir(parents=True, exist_ok=True)
    map_dir = results_dir / "map-01"
    map_dir.mkdir(parents=True, exist_ok=True)
    os.environ["ECR_ACTION_LOG"] = str((map_dir / "actions.tsv").resolve())
    (map_dir / "actions.tsv").write_text("", encoding="utf-8")

    phone = crawl.Phone(app_id)
    phone.adb("logcat", "-c", quiet=True)
    phone.restart()
    _wait_until_home_or_login(phone, timeout_s=25.0)

    issues = []
    frames = []
    step = 0
    taps = 0

    def capture(tag: str):
        nonlocal step
        step += 1
        num = f"{step:02d}"
        out = phone.look(map_dir, num)
        w, h = glt.parse_screen_size(out)
        xml_path = map_dir / f"{num}.xml"
        xml_text = xml_path.read_text(encoding="utf-8") if xml_path.exists() else ""
        pkgs, _, _ = crawl.read_view(xml_text)
        focus = phone.adb("shell", "dumpsys", "window", quiet=True)
        focus_match = re.findall(r"(mCurrentFocus|mFocusedApp)=.*", focus)
        focus_line = " | ".join(focus_match[-2:]) if focus_match else ""
        if "ERRORS SINCE LAST SCREENSHOT" in out:
            issues.append({
                "title": f"Runtime error logged during Disha AI test ({tag})",
                "severity": "major",
                "screens": [f"map-01/{num}"],
            })
        if glt.ANR_RE.search(xml_text):
            issues.append({
                "title": f"App Not Responding (ANR) dialog appeared ({tag})",
                "severity": "critical",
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

    f = capture("launch")
    w, h = f["w"], f["h"]

    # Dismiss permission prompt if Android shows notification dialog
    perm_btn, perm_ok = find_node(f["xml"], PERMISSION_ALLOW_RE, w, h)
    if perm_btn and perm_ok and "com.rajexam.prep" not in f["focus"]:
        phone.tap(*perm_btn["centre"])
        taps += 1
        time.sleep(1.5)
        f = capture("after-permission")

    # Skip Login / Continue as Guest if LoginPage is shown
    ai_tab, ai_tab_ok = find_node(f["xml"], DISHA_AI_TAB_RE, w, h)
    if not (ai_tab and ai_tab_ok):
        guest_btn, guest_ok = find_node(f["xml"], SKIP_OR_GUEST_RE, w, h)
        if not (guest_btn and guest_ok):
            phone.adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.72)), str(w // 2), str(int(h * 0.30)), "900")
            time.sleep(1.8)
            f = capture("login-scroll")
            guest_btn, guest_ok = find_node(f["xml"], SKIP_OR_GUEST_RE, w, h)
        if guest_btn and guest_ok:
            phone.tap(*guest_btn["centre"])
            taps += 1
            time.sleep(2.5)
            f = capture("home-guest")
        ai_tab, ai_tab_ok = find_node(f["xml"], DISHA_AI_TAB_RE, w, h)

    opened_ai = False
    ai_layout = {"modal_open": False, "overflow_labels": [], "missing_sections": ["not_opened"]}
    weakness_outcome = "not_tested"
    weakness_detail = "Disha AI modal did not open"
    custom_query_outcome = "not_tested"
    settings_opened = False
    closed_cleanly = False

    if ai_tab and ai_tab_ok:
        phone.tap(*ai_tab["centre"])
        taps += 1
        time.sleep(2.0)
        f_ai = capture("disha-ai-opened")
        ai_layout = check_ai_modal_layout(f_ai["xml"], f_ai["w"], f_ai["h"])
        opened_ai = ai_layout["modal_open"]

        if not opened_ai:
            issues.append({
                "title": "Tapping Disha AI bottom nav button did not open Disha AI Tutor modal",
                "severity": "blocker",
                "screens": [f_ai["screen"]],
            })
        else:
            if ai_layout["overflow_labels"]:
                issues.append({
                    "title": f"Disha AI modal horizontal overflow detected ({len(ai_layout['overflow_labels'])} labels)",
                    "severity": "major",
                    "screens": [f_ai["screen"]],
                })
            if ai_layout["missing_sections"]:
                issues.append({
                    "title": f"Disha AI modal missing expected controls: {', '.join(ai_layout['missing_sections'])}",
                    "severity": "minor",
                    "screens": [f_ai["screen"]],
                })

            # Step 2: Tap "AI Weakness Diagnosis" smart card
            weak_btn, weak_ok = find_node(f_ai["xml"], WEAKNESS_CARD_RE, f_ai["w"], f_ai["h"])
            if weak_btn and weak_ok:
                phone.tap(*weak_btn["centre"])
                taps += 1
                time.sleep(3.0)
                f_weak = capture("weakness-diagnosis-tap")
                weakness_outcome, weakness_detail = classify_ai_response(f_ai["xml"], f_weak["xml"])
                if weakness_outcome == "overlay_error_boundary":
                    issues.append({
                        "title": weakness_detail,
                        "severity": "critical",
                        "screens": [f_weak["screen"]],
                    })
                elif weakness_outcome == "no_response":
                    issues.append({
                        "title": weakness_detail,
                        "severity": "major",
                        "screens": [f_weak["screen"]],
                    })
                elif weakness_outcome == "vip_gate_shown" and re.search(r"केवल VIP पास|मुफ़्त AI डाउट", f_weak["xml"]):
                    issues.append({
                        "title": "Disha AI Tutor gate message displays Hindi text instead of English-only UI policy",
                        "severity": "minor",
                        "screens": [f_weak["screen"]],
                    })
            else:
                weakness_outcome = "button_missing"
                weakness_detail = "AI Weakness Diagnosis card was not visible on Disha AI modal"
                issues.append({
                    "title": weakness_detail,
                    "severity": "minor",
                    "screens": [f_ai["screen"]],
                })

            # Step 3: Ask custom exam doubt in input box & tap Send
            latest_frame = frames[-1]
            inp, inp_ok = find_node(latest_frame["xml"], INPUT_HINT_RE, latest_frame["w"], latest_frame["h"], class_hint="android.widget.EditText")
            if inp and inp_ok:
                phone.tap(*inp["centre"])
                taps += 1
                time.sleep(1.0)
                subprocess.run(
                    [sys.executable, "scripts/android/type.py", "What is RPSC RAS exam pattern?"],
                    cwd=ROOT,
                    check=False,
                )
                time.sleep(1.0)
                f_typed = capture("question-typed")
                send_btn, send_ok = find_node(f_typed["xml"], SEND_BTN_RE, f_typed["w"], f_typed["h"])
                if not (send_btn and send_ok):
                    phone.back()
                    time.sleep(1.0)
                    f_typed = capture("keyboard-dismissed")
                    send_btn, send_ok = find_node(f_typed["xml"], SEND_BTN_RE, f_typed["w"], f_typed["h"])
                if send_btn and send_ok:
                    phone.tap(*send_btn["centre"])
                    taps += 1
                    time.sleep(3.5)
                    f_sent = capture("question-sent")
                    custom_query_outcome, custom_desc = classify_ai_response(f_typed["xml"], f_sent["xml"])
                    if custom_query_outcome == "overlay_error_boundary":
                        issues.append({
                            "title": custom_desc,
                            "severity": "critical",
                            "screens": [f_sent["screen"]],
                        })
                else:
                    custom_query_outcome = "send_button_missing"
                    issues.append({
                        "title": "Send message button unreachable after typing in Disha AI input",
                        "severity": "major",
                        "screens": [f_typed["screen"]],
                    })
            else:
                custom_query_outcome = "input_missing"
                issues.append({
                    "title": "Disha AI chat text input field missing or off-screen",
                    "severity": "major",
                    "screens": [latest_frame["screen"]],
                })

            # Step 4: Open AI Settings & Models drawer cleanly
            latest_frame = frames[-1]
            set_btn, set_ok = find_node(latest_frame["xml"], SETTINGS_BTN_RE, latest_frame["w"], latest_frame["h"])
            if set_btn and set_ok:
                phone.tap(*set_btn["centre"])
                taps += 1
                time.sleep(2.0)
                f_set = capture("ai-settings-opened")
                settings_opened = bool(re.search(r"AI Tutor Engine|Gemini|OpenRouter|API Key|Settings", f_set["xml"], re.I))
                if not settings_opened:
                    issues.append({
                        "title": "AI Settings button did not open AI Engine Settings modal",
                        "severity": "minor",
                        "screens": [f_set["screen"]],
                    })
                # Close settings modal via Close button or Back
                cls_btn, cls_ok = find_node(f_set["xml"], CLOSE_BTN_RE, f_set["w"], f_set["h"])
                if cls_btn and cls_ok:
                    phone.tap(*cls_btn["centre"])
                    taps += 1
                else:
                    phone.back()
                time.sleep(1.2)

            # Step 5: Close Disha AI Tutor modal cleanly
            f_pre_close = capture("before-close-ai")
            cls_ai, cls_ai_ok = find_node(f_pre_close["xml"], CLOSE_BTN_RE, f_pre_close["w"], f_pre_close["h"])
            if cls_ai and cls_ai_ok:
                phone.tap(*cls_ai["centre"])
                taps += 1
            else:
                phone.back()
            time.sleep(1.5)
            f_closed = capture("after-close-ai")
            closed_layout = check_ai_modal_layout(f_closed["xml"], f_closed["w"], f_closed["h"])
            closed_cleanly = not closed_layout["modal_open"]
            if not closed_cleanly:
                issues.append({
                    "title": "Disha AI Tutor modal remained open after tapping Close",
                    "severity": "minor",
                    "screens": [f_closed["screen"]],
                })
    else:
        issues.append({
            "title": "Could not reach Disha AI bottom navigation button after Skip / Guest login",
            "severity": "blocker",
            "screens": [frames[-1]["screen"]],
        })

    raw_log = phone.adb(
        "logcat", "-d", "-v", "time",
        "Capacitor:V", "Capacitor/Console:V", "chromium:W", "AndroidRuntime:E", "*:S",
        quiet=True,
    )
    (results_dir / "disha-ai-logcat.txt").write_text(raw_log[-40000:], encoding="utf-8")
    if glt.CRASH_RE.search(raw_log):
        issues.append({
            "title": "FATAL EXCEPTION in AndroidRuntime during Disha AI test",
            "severity": "critical",
            "screens": [frames[-1]["screen"]],
        })

    dedup_issues = []
    seen_titles = set()
    for iss in issues:
        if iss["title"] not in seen_titles:
            seen_titles.add(iss["title"])
            dedup_issues.append(iss)

    screens_found = [
        {"name": f"Disha AI ({f['tag']})", "screens": [f["screen"]], "path": "(launch)"}
        for f in frames
    ]
    seconds = round(time.monotonic() - began)
    summary = {
        "mode": "disha-ai",
        "robot": True,
        "disha_ai_opened": opened_ai,
        "weakness_outcome": weakness_outcome,
        "weakness_detail": weakness_detail,
        "custom_query_outcome": custom_query_outcome,
        "settings_opened": settings_opened,
        "closed_cleanly": closed_cleanly,
        "overflow_labels": ai_layout.get("overflow_labels", []),
        "missing_sections": ai_layout.get("missing_sections", []),
        "issues": dedup_issues,
        "screens_found": screens_found,
        "blocked": [],
        "left_app": [],
        "taps": taps,
        "starts": 1,
        "finished": True,
        "seconds": seconds,
    }
    (results_dir / "findings.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (map_dir / "findings.json").write_text(json.dumps({
        "mode": "disha-ai",
        "robot": True,
        "issues": [dict(i, screens=[s.split("/", 1)[1] for s in i["screens"]]) for i in dedup_issues],
        "screens_found": [dict(s, screens=[x.split("/", 1)[1] for x in s["screens"]]) for s in screens_found],
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    stats = {
        "screens": [{"name": s["name"], "found_by": "robot"} for s in screens_found],
        "blocked": [],
        "robot": {"seconds": seconds, "taps": taps, "starts": 1, "finished": True},
        "agent": None,
        "disha_ai_opened": opened_ai,
        "weakness_outcome": weakness_outcome,
        "custom_query_outcome": custom_query_outcome,
    }
    (results_dir / "map-stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    report_lines = [
        f"# Disha AI Tutor Test ({persona})",
        "",
        f"- **Opened Disha AI Modal:** `{opened_ai}`",
        f"- **AI Weakness Diagnosis:** `{weakness_outcome}` — {weakness_detail}",
        f"- **Custom Question Send:** `{custom_query_outcome}`",
        f"- **AI Engine Settings Opened:** `{settings_opened}`",
        f"- **Closed Cleanly Back to Home:** `{closed_cleanly}`",
        f"- **Taps:** {taps}, **Duration:** {seconds}s",
        "",
        "## Screenshots",
        "",
    ] + [f"- **{f['tag']}** (`{f['screen']}`): focus=`{f['focus']}`" for f in frames]
    if dedup_issues:
        report_lines += ["", "## Issues", ""] + [f"- [{i['severity']}] {i['title']} ({', '.join(i['screens'])})" for i in dedup_issues]
    (results_dir / "report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    subprocess.run([sys.executable, "scripts/ecr_trace.py", str(map_dir), "--persona", persona, "--app-id", app_id],
                   cwd=ROOT, check=False)
    print(f"disha-ai: opened={opened_ai}, weakness={weakness_outcome}, query={custom_query_outcome}, settings={settings_opened}, issues={len(dedup_issues)}")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Focused Disha AI Tutor test runner")
    parser.add_argument("results")
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--persona", required=True)
    args = parser.parse_args(argv)
    run_check(Path(args.results), args.app_id, args.persona)
    return 0


if __name__ == "__main__":
    sys.exit(main())
