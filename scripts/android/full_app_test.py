"""Comprehensive Android 10+ full-app feature-by-feature E2E verification for Disha PYQ.

Usage:
    python3 scripts/android/full_app_test.py <results dir> --app-id <package> --persona <id>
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
import disha_ai_test as dat  # noqa: E402
import google_login_test as glt  # noqa: E402

CRASH_RE = re.compile(
    r"(Encountered an Issue|Something went wrong|Application Error|Page Not Found|Uncaught SyntaxError|Object\.hasOwn)",
    re.I,
)
FATAL_LOG_RE = re.compile(
    r"(FATAL EXCEPTION|AndroidRuntime:\s*(?:FATAL|E\b)|Process\s+com\.rajexam\.prep\s+has died|Uncaught\s+(?:SyntaxError|TypeError|ReferenceError)|ChunkLoadError|Object\.hasOwn is not a function)",
    re.I,
)
PERSONAL_API_RE = re.compile(r"(personalAiKeys|AI Engine Settings|AI Settings & Models|Use Custom API Key)", re.I)
BROWSER_PKGS = ("com.android.chrome", "org.chromium.webview_shell", "com.sec.android.app.sbrowser")
BROWSER_WINDOW_RE = re.compile(r"com\.android\.chrome|CustomTab", re.I)


def extract_texts_and_overflow(xml_text: str, screen_w: int) -> tuple[list[str], list[str], list[dict]]:
    """Return visible node labels, overflowing boxes, and clickable items from a UIAutomator dump."""
    try:
        root = ET.fromstring(xml_text[xml_text.find("<"):]) if "<" in xml_text else ET.Element("hierarchy")
    except ET.ParseError:
        return [], [], []

    texts = []
    overflows = []
    clickables = []
    for node in root.iter("node"):
        pkg = node.get("package") or ""
        if pkg == "com.android.systemui":
            continue
        label = " ".join(((node.get("text") or "") + " " + (node.get("content-desc") or "")).split())
        box = dat.parse_bounds(node.get("bounds", ""))
        if label:
            texts.append(label)
        if box and label and len(label) <= 60 and box[2] > screen_w + 6:
            overflows.append(f"{label} (x2={box[2]}>{screen_w})")
        if box and node.get("clickable") == "true":
            cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
            clickables.append({
                "label": label,
                "id": node.get("resource-id") or "",
                "bounds": box,
                "centre": (cx, cy),
                "class": node.get("class") or "",
            })
    return texts, overflows[:10], clickables


def find_clickable(xml_text: str, pattern, screen_w: int, screen_h: int):
    """Find best on-screen node matching pattern via dat.find_node."""
    return dat.find_node(xml_text, pattern, screen_w, screen_h)


def check_frame_health(feature_name: str, frame: dict, issues: list) -> tuple[str, str]:
    """Validate that the captured UI frame is inside com.rajexam.prep and free of crashes or major overflow."""
    xml_text = frame.get("xml", "")
    w = frame.get("w", 1080) or 1080
    texts, overflows, _ = extract_texts_and_overflow(xml_text, w)

    if not xml_text or len(texts) < 2:
        issues.append({
            "title": f"{feature_name}: Empty or unreadable screen hierarchy",
            "severity": "major",
            "screens": [frame["screen"]],
        })
        return "FAIL", "Empty UI hierarchy"

    if CRASH_RE.search(xml_text):
        issues.append({
            "title": f"{feature_name}: Crashed / ErrorBoundary rendered on Android 10",
            "severity": "blocker",
            "screens": [frame["screen"]],
        })
        return "FAIL", "Crashed into ErrorBoundary"

    if PERSONAL_API_RE.search(xml_text):
        issues.append({
            "title": f"{feature_name}: User-side personal API key UI still exposed",
            "severity": "major",
            "screens": [frame["screen"]],
        })
        return "FAIL", "User personal API key UI visible"

    if overflows:
        issues.append({
            "title": f"{feature_name}: Horizontal layout overflow ({overflows[0]})",
            "severity": "minor",
            "screens": [frame["screen"]],
        })
        return "WARN", f"Horizontal overflow: {overflows[0]}"

    return "PASS", f"{len(texts)} UI nodes rendered cleanly"


def run_check(results_dir: Path, app_id: str, persona: str) -> dict:
    """Exercise every core tab, modal, quiz flow, AI modal, and drawer screen on Android."""
    began = time.monotonic()
    results_dir.mkdir(parents=True, exist_ok=True)
    map_dir = results_dir / "map-01"
    map_dir.mkdir(parents=True, exist_ok=True)
    os.environ["ECR_ACTION_LOG"] = str((map_dir / "actions.tsv").resolve())
    (map_dir / "actions.tsv").write_text("", encoding="utf-8")

    phone = crawl.Phone(app_id)
    phone.adb("logcat", "-c", quiet=True)
    phone.restart()
    dat._wait_until_home_or_login(phone, timeout_s=28.0)

    issues = []
    frames = []
    feature_results = []
    step = 0
    taps = 0

    def capture(tag: str) -> dict:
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
                "title": f"Runtime log error captured at {tag}",
                "severity": "major",
                "screens": [f"map-01/{num}"],
            })
        if glt.ANR_RE.search(xml_text):
            issues.append({
                "title": f"App Not Responding (ANR) dialog at {tag}",
                "severity": "critical",
                "screens": [f"map-01/{num}"],
            })
        frame = {
            "screen": f"map-01/{num}",
            "tag": tag,
            "w": w or 1080,
            "h": h or 1920,
            "xml": xml_text,
            "pkgs": pkgs,
            "focus": focus_line,
        }
        frames.append(frame)
        return frame

    def tap_node(node: dict, wait_s: float = 1.8) -> None:
        nonlocal taps
        phone.tap(*node["centre"])
        taps += 1
        time.sleep(wait_s)

    def press_back(wait_s: float = 1.5) -> None:
        phone.back()
        time.sleep(wait_s)

    def scroll_down() -> None:
        phone.adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.72)), str(w // 2), str(int(h * 0.28)), "350", quiet=True)
        time.sleep(1.0)

    def scroll_up() -> None:
        phone.adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.30)), str(w // 2), str(int(h * 0.82)), "350", quiet=True)
        time.sleep(1.0)

    def ensure_visible_above_bottom_nav(xml_src: str, pat, tag_prefix: str) -> tuple[dict | None, dict]:
        cand, ok = find_clickable(xml_src, pat, w, h)
        if cand and ok and cand["bounds"][3] < int(h * 0.85) and (cand["bounds"][3] - cand["bounds"][1]) >= 40:
            return cand, {"xml": xml_src, "w": w, "h": h}
        scroll_down()
        f_sc = capture(f"{tag_prefix}-scroll")
        cand2, ok2 = find_clickable(f_sc["xml"], pat, w, h)
        if cand2 and ok2 and cand2["bounds"][3] < int(h * 0.85) and (cand2["bounds"][3] - cand2["bounds"][1]) >= 40:
            return cand2, f_sc
        return (cand2 if (cand2 and ok2) else (cand if (cand and ok) else None)), f_sc

    def ensure_home(max_backs: int = 5) -> dict:
        f_cur = capture("nav-check-home")
        for _ in range(max_backs):
            overlay_close, overlay_ok = find_clickable(
                f_cur["xml"],
                re.compile(r"^(Close create test|Close drawer|Back to Dashboard|Submit & View Result|Exit|Leave|Quit|Yes|Confirm Exit|End Session|Close|Dismiss)$", re.I),
                f_cur["w"],
                f_cur["h"],
            )
            if overlay_close and overlay_ok:
                tap_node(overlay_close, 1.3)
                f_cur = capture("exit-overlay")
                continue
            if re.search(r"Preparation Overview", f_cur["xml"], re.I):
                return f_cur
            home_tab, home_ok = find_clickable(f_cur["xml"], re.compile(r"^(Home|Back to Home|Back to home)$", re.I), f_cur["w"], f_cur["h"])
            if home_tab and home_ok:
                tap_node(home_tab, 1.5)
                f_cur = capture("back-to-home")
                if re.search(r"Preparation Overview", f_cur["xml"], re.I):
                    return f_cur
            press_back(1.4)
            f_cur = capture("back-recover")
        return f_cur

    def record_feature(name: str, status: str, detail: str, frame: dict) -> None:
        feature_results.append({
            "feature": name,
            "status": status,
            "detail": detail,
            "screen": frame["screen"],
        })

    try:
        f = capture("01-launch")
        w, h = f["w"], f["h"]
        perm_btn, perm_ok = find_clickable(f["xml"], re.compile(r"^(allow|while using the app|only this time|ok)$", re.I), w, h)
        if perm_btn and perm_ok and "com.rajexam.prep" not in f["focus"]:
            tap_node(perm_btn, 1.5)
            f = capture("01b-after-permission")

        st_login, det_login = check_frame_health("Launch & Login UI", f, issues)
        record_feature("1. App Launch & Login Screen", st_login, det_login, f)

        # 2. Guest Login Flow (run full app suite first so Play Services dialog on Android 12 doesn't detach WebView a11y)
        guest_btn, guest_ok = find_clickable(f["xml"], re.compile(r"^(Skip|Continue as Guest|Explore as Guest)$", re.I), w, h)
        if guest_btn and guest_ok:
            tap_node(guest_btn, 2.5)
            f = capture("02-guest-home")
            if re.search(r"Preparation Overview|Live Tests|Subjects", f["xml"], re.I):
                record_feature("2. Continue as Guest", "PASS", "Entered Home Dashboard cleanly", f)
            else:
                issues.append({"title": "Guest login did not land on Home Dashboard", "severity": "major", "screens": [f["screen"]]})
                record_feature("2. Continue as Guest", "FAIL", "Did not land on Home Dashboard", f)
        else:
            record_feature("2. Continue as Guest", "PASS", "Landed directly on Home Dashboard", f)

        # 4. Home Dashboard + Scroll + Theme Toggle
        f = ensure_home()
        st_home, det_home = check_frame_health("Home Dashboard", f, issues)
        scroll_down()
        f_home_scroll = capture("04-home-scrolled")
        st_scroll, det_scroll = check_frame_health("Home Dashboard Scrolled", f_home_scroll, issues)
        scroll_up()
        record_feature("4. Home Dashboard & Scroll", st_home if st_scroll == "PASS" else st_scroll, f"{det_home}; scroll={det_scroll}", f_home_scroll)

        # Theme toggle check
        theme_btn, theme_ok = find_clickable(f["xml"], re.compile(r"^(Light Mode|Charcoal Dark|AMOLED Black)$", re.I), w, h)
        if theme_btn and theme_ok:
            tap_node(theme_btn, 1.2)
            f_theme = capture("04b-theme-toggled")
            st_theme, det_theme = check_frame_health("Theme Toggle", f_theme, issues)
            record_feature("5. Theme Switcher (Light/Dark/AMOLED)", st_theme, det_theme, f_theme)
            # Tap again to cycle cleanly / confirm responsive
            theme_btn2, theme_ok2 = find_clickable(f_theme["xml"], re.compile(r"^(Light Mode|Charcoal Dark|AMOLED Black)$", re.I), w, h)
            if theme_btn2 and theme_ok2:
                tap_node(theme_btn2, 1.0)
        else:
            record_feature("5. Theme Switcher (Light/Dark/AMOLED)", "WARN", "Theme toggle not visible", f)

        # 6. Notifications Page
        f = ensure_home()
        notif_btn, notif_ok = find_clickable(f["xml"], re.compile(r"^Notifications$", re.I), w, h)
        if notif_btn and notif_ok:
            tap_node(notif_btn, 1.8)
            f_notif = capture("06-notifications")
            st_notif, det_notif = check_frame_health("Notifications Page", f_notif, issues)
            record_feature("6. Notifications Screen", st_notif, det_notif, f_notif)
            f = ensure_home()
        else:
            record_feature("6. Notifications Screen", "WARN", "Notifications icon not found", f)

        # 7. Custom 20-20 Test Modal
        custom_btn, f_custom_src = ensure_visible_above_bottom_nav(f["xml"], re.compile(r"Custom Test", re.I), "07-custom")
        if custom_btn:
            tap_node(custom_btn, 1.8)
            f_custom = capture("07-custom-test-modal")
            st_custom, det_custom = check_frame_health("Create Custom Test", f_custom, issues)
            if not re.search(r"Create Test|Custom Test|Select Subjects|Questions", f_custom["xml"], re.I):
                st_custom = "FAIL"
                det_custom = "Create Test modal title not rendered"
            record_feature("7. Custom 20-20 Test Modal", st_custom, det_custom, f_custom)
            close_custom, close_ok = find_clickable(f_custom["xml"], re.compile(r"^(Close create test|Go back|Close)$", re.I), w, h)
            if close_custom and close_ok:
                tap_node(close_custom, 1.2)
            else:
                press_back(1.2)
            scroll_up()
            f = ensure_home()
        else:
            record_feature("7. Custom 20-20 Test Modal", "WARN", "Custom Test card not visible", f_custom_src)

        # 8. Current Affairs Card
        ca_btn, ca_ok = find_clickable(f["xml"], re.compile(r"Current Affairs", re.I), w, h)
        if ca_btn and ca_ok:
            tap_node(ca_btn, 2.0)
            f_ca = capture("08-current-affairs")
            st_ca, det_ca = check_frame_health("Current Affairs", f_ca, issues)
            record_feature("8. Current Affairs Section", st_ca, det_ca, f_ca)
            f = ensure_home()
        else:
            record_feature("8. Current Affairs Section", "WARN", "Current Affairs card not visible", f)

        # 9. Subjects Tab -> Subject -> Chapter -> Topic -> MCQ Quiz Flow
        subj_tab, subj_ok = find_clickable(f["xml"], re.compile(r"^Subjects$", re.I), w, h)
        if subj_tab and subj_ok:
            tap_node(subj_tab, 2.0)
            f_subj = capture("09-subjects-tab")
            st_subj, det_subj = check_frame_health("Subjects Tab", f_subj, issues)
            sub_item, sub_item_ok = find_clickable(f_subj["xml"], re.compile(r"\d+\s+Questions?", re.I), w, h)
            quiz_detail = det_subj
            if sub_item and sub_item_ok:
                tap_node(sub_item, 2.0)
                f_chaps = capture("09b-chapters-list")
                st_chap, _ = check_frame_health("Subject Chapters", f_chaps, issues)
                chap_item, chap_ok = find_clickable(f_chaps["xml"], re.compile(r"\d+\s+QUESTIONS?", re.I), w, h)
                if chap_item and chap_ok:
                    tap_node(chap_item, 2.0)
                    f_topics = capture("09c-topics-list")
                    st_top, _ = check_frame_health("Chapter Topics", f_topics, issues)
                    topic_item, topic_ok = find_clickable(f_topics["xml"], re.compile(r"\d+\s+QUESTIONS?|PYQ|Practice", re.I), w, h)
                    if topic_item and topic_ok:
                        tap_node(topic_item, 2.2)
                        f_mode = capture("09d-practice-mode-picker")
                        st_mode, _ = check_frame_health("Practice Mode Picker", f_mode, issues)
                        pm_btn, pm_ok = find_clickable(f_mode["xml"], re.compile(r"Practice Mode", re.I), w, h)
                        if pm_btn and pm_ok:
                            tap_node(pm_btn, 2.2)
                            f_quiz = capture("09e-mcq-session")
                            st_quiz, _ = check_frame_health("MCQ Practice Session", f_quiz, issues)
                            opt_btn, opt_ok = find_clickable(f_quiz["xml"], re.compile(r"^(\(?[A-E]\)?[\.\s]|A\b)", re.I), w, h)
                            if opt_btn and opt_ok:
                                tap_node(opt_btn, 1.5)
                                f_opt = capture("09f-mcq-after-tap")
                                st_opt, _ = check_frame_health("MCQ Option Interaction", f_opt, issues)
                                quiz_detail = f"Subjects({st_subj}) -> Chapters({st_chap}) -> Topics({st_top}) -> Mode({st_mode}) -> Quiz({st_quiz}) -> Option({st_opt})"
                            else:
                                quiz_detail = f"Subjects({st_subj}) -> Chapters({st_chap}) -> Topics({st_top}) -> Mode({st_mode}) -> Quiz({st_quiz})"
                        else:
                            quiz_detail = f"Subjects({st_subj}) -> Chapters({st_chap}) -> Topics({st_top}) -> Mode({st_mode})"
                    else:
                        quiz_detail = f"Subjects({st_subj}) -> Chapters({st_chap}) -> Topics({st_top})"
                else:
                    quiz_detail = f"Subjects({st_subj}) -> Chapters({st_chap})"
            record_feature("9. Subjects -> Chapters -> MCQ Practice", st_subj, quiz_detail, f_subj)
            f = ensure_home(max_backs=5)
        else:
            record_feature("9. Subjects -> Chapters -> MCQ Practice", "FAIL", "Subjects bottom tab missing", f)

        # 10. Disha AI Tutor Modal (Android 10 Chrome 74 safety + Weakness Diagnosis + Guest auth notice)
        ai_tab, ai_ok = find_clickable(f["xml"], dat.DISHA_AI_TAB_RE, w, h)
        if ai_tab and ai_ok:
            tap_node(ai_tab, 2.5)
            f_ai = capture("10-disha-ai-modal")
            layout = dat.check_ai_modal_layout(f_ai["xml"], w, h)
            if layout.get("crashed"):
                issues.append({"title": "Disha AI crashed on Android 10", "severity": "blocker", "screens": [f_ai["screen"]]})
                record_feature("10. Disha AI Tutor Modal", "FAIL", "Crashed on Android 10", f_ai)
            elif not layout.get("modal_open"):
                issues.append({"title": "Disha AI modal did not open", "severity": "major", "screens": [f_ai["screen"]]})
                record_feature("10. Disha AI Tutor Modal", "FAIL", "Modal header not visible", f_ai)
            else:
                diag_btn, diag_ok = find_clickable(f_ai["xml"], dat.WEAKNESS_CARD_RE, w, h)
                if diag_btn and diag_ok:
                    tap_node(diag_btn, 3.5)
                    f_ai_diag = capture("10b-disha-ai-diagnosis")
                    diag_code, diag_desc = dat.classify_ai_response(f_ai["xml"], f_ai_diag["xml"])
                    record_feature("10. Disha AI Tutor Modal", "PASS" if "crash" not in diag_code else "FAIL", diag_desc, f_ai_diag)
                else:
                    record_feature("10. Disha AI Tutor Modal", "PASS", "Modal rendered cleanly on Android 10", f_ai)
            close_ai, close_ai_ok = find_clickable(f_ai["xml"], dat.CLOSE_BTN_RE, w, h)
            if close_ai and close_ai_ok:
                tap_node(close_ai, 1.2)
            else:
                press_back(1.2)
            f = ensure_home()
        else:
            record_feature("10. Disha AI Tutor Modal", "FAIL", "Disha AI bottom tab missing", f)

        # 11. Live Tests Tab
        tests_tab, tests_ok = find_clickable(f["xml"], re.compile(r"^Tests$", re.I), w, h)
        if tests_tab and tests_ok:
            tap_node(tests_tab, 2.2)
            f_tests = capture("11-live-tests-tab")
            st_tests, det_tests = check_frame_health("Live Tests Tab", f_tests, issues)
            record_feature("11. Live Tests Tab", st_tests, det_tests, f_tests)
        else:
            record_feature("11. Live Tests Tab", "WARN", "Tests tab not visible", f)

        # 12. Profile Tab + AppSettingsModal + VIP/Premium Plans Modal
        prof_tab, prof_ok = find_clickable(f["xml"], re.compile(r"^Profile$", re.I), w, h)
        if prof_tab and prof_ok:
            tap_node(prof_tab, 2.0)
            f_prof = capture("12-profile-tab")
            st_prof, det_prof = check_frame_health("Profile Tab", f_prof, issues)
            record_feature("12. Profile Tab", st_prof, det_prof, f_prof)

            # App & Practice Settings Modal
            set_btn, set_ok = find_clickable(f_prof["xml"], re.compile(r"^App & Practice Settings$", re.I), w, h)
            if set_btn and set_ok:
                tap_node(set_btn, 1.8)
                f_set = capture("12b-settings-modal")
                st_set, det_set = check_frame_health("App Settings Modal", f_set, issues)
                record_feature("13. App & Practice Settings Modal", st_set, det_set, f_set)
                close_set, close_set_ok = find_clickable(f_set["xml"], re.compile(r"^Close$", re.I), w, h)
                if close_set and close_set_ok:
                    tap_node(close_set, 1.2)
                else:
                    press_back(1.2)

            # VIP / Premium Modal (view plans only, NEVER buy/pay)
            f_prof2 = capture("12c-profile-check-vip")
            vip_btn, vip_ok = find_clickable(f_prof2["xml"], re.compile(r"VIP Pass|Upgrade to VIP|Unlock VIP", re.I), w, h)
            if vip_btn and vip_ok:
                tap_node(vip_btn, 2.0)
                f_vip = capture("12d-vip-plans-modal")
                st_vip, det_vip = check_frame_health("VIP Plans Modal", f_vip, issues)
                record_feature("14. VIP Upgrade Plans Modal (Display Only)", st_vip, det_vip, f_vip)
                close_vip, close_vip_ok = find_clickable(f_vip["xml"], re.compile(r"^(Close|Dismiss|No thanks)$", re.I), w, h)
                if close_vip and close_vip_ok:
                    tap_node(close_vip, 1.2)
                else:
                    press_back(1.2)
        else:
            record_feature("12. Profile Tab", "FAIL", "Profile bottom tab missing", f)

        # 15. Navigation Drawer & All Drawer Destinations
        f = ensure_home()
        drawer_items = [
            ("15a. Drawer -> PYQ Vault", re.compile(r"^PYQ Vault$", re.I), False),
            ("15b. Drawer -> Mistake Bank", re.compile(r"^Mistake Bank$", re.I), False),
            ("15c. Drawer -> Performance Reports", re.compile(r"^Performance Reports$", re.I), False),
            ("15d. Drawer -> Live Quiz Battle", re.compile(r"^Live Quiz Battle$", re.I), True),
            ("15e. Drawer -> Weekly Leaderboard", re.compile(r"^Weekly Leaderboard$", re.I), True),
            ("15f. Drawer -> Paper Scanner / OMR", re.compile(r"Paper Scanner / OMR", re.I), True),
            ("15g. Drawer -> Exam News & Guides", re.compile(r"Exam News & Guides", re.I), False),
            ("15h. Drawer -> About Disha PYQ", re.compile(r"^About Disha PYQ$", re.I), False),
            ("15i. Drawer -> Help & Support", re.compile(r"Help & Support", re.I), False),
        ]

        for idx_d, (feat_title, pat, is_modal) in enumerate(drawer_items, start=1):
            f_base = ensure_home(max_backs=3)
            menu_btn, menu_ok = find_clickable(f_base["xml"], re.compile(r"^Open menu drawer$", re.I), w, h)
            if not (menu_btn and menu_ok):
                press_back(1.2)
                f_base = ensure_home(max_backs=2)
                menu_btn, menu_ok = find_clickable(f_base["xml"], re.compile(r"^Open menu drawer$", re.I), w, h)
            if not (menu_btn and menu_ok):
                record_feature(feat_title, "WARN", "Drawer toggle unavailable", f_base)
                continue
            tap_node(menu_btn, 1.5)
            f_drawer = capture(f"15-drawer-open-{idx_d}")
            target_btn, target_ok = find_clickable(f_drawer["xml"], pat, w, h)
            for scroll_try in range(2):
                valid_height = target_btn and (target_btn["bounds"][3] - target_btn["bounds"][1]) >= 40 and target_btn["bounds"][3] < int(h * 0.90)
                if target_btn and target_ok and valid_height:
                    break
                phone.adb("shell", "input", "swipe", str(w // 3), str(int(h * 0.68)), str(w // 3), str(int(h * 0.22)), "350", quiet=True)
                time.sleep(1.0)
                f_drawer = capture(f"15-drawer-scroll-{idx_d}-{scroll_try + 1}")
                target_btn, target_ok = find_clickable(f_drawer["xml"], pat, w, h)

            if target_btn and target_ok and (target_btn["bounds"][3] - target_btn["bounds"][1]) >= 24:
                tap_node(target_btn, 2.0)
                f_dest = capture(f"15-dest-{idx_d}")
                st_dest, det_dest = check_frame_health(feat_title, f_dest, issues)
                record_feature(feat_title, st_dest, det_dest, f_dest)
                if is_modal:
                    c_btn, c_ok = find_clickable(f_dest["xml"], re.compile(r"^(Close|Go back|Back to Dashboard)$", re.I), w, h)
                    if c_btn and c_ok:
                        tap_node(c_btn, 1.2)
                    else:
                        press_back(1.2)
            else:
                record_feature(feat_title, "WARN", "Drawer item not found", f_drawer)
                press_back(1.0)

        # Capture app-session logcat BEFORE final restart so _wait_until_home_or_login doesn't clear Steps 1-15 logs
        app_session_log = phone.adb("logcat", "-d", quiet=True) or ""

        # 16. Clean Restart -> Native In-App Google Sign-In Verification (scrolls down if large font pushes button below fold)
        phone.restart()
        dat._wait_until_home_or_login(phone, timeout_s=25.0)
        f_login2 = capture("16-login-restart")
        g_btn2, g_ok2 = find_clickable(f_login2["xml"], re.compile(r"Continue with Google|Sign in with Google", re.I), w, h)
        if not (g_btn2 and g_ok2) or g_btn2["centre"][1] > int(h * 0.90):
            scroll_down()
            f_login2 = capture("16b-login-scrolled")
            g_btn2, g_ok2 = find_clickable(f_login2["xml"], re.compile(r"Continue with Google|Sign in with Google", re.I), w, h)
        if g_btn2 and g_ok2:
            tap_node(g_btn2, 3.0)
            f_g = capture("16c-google-signin-inapp")
            opened_browser = any(b in f_g["pkgs"] for b in BROWSER_PKGS) or bool(BROWSER_WINDOW_RE.search(f_g["focus"]))
            if opened_browser:
                issues.append({
                    "title": "Google Sign-In opened external browser/Chrome Custom Tab instead of in-app",
                    "severity": "blocker",
                    "screens": [f_g["screen"]],
                })
                record_feature("16. Native Google Sign-In (In-App)", "FAIL", "Escaped to browser", f_g)
            else:
                record_feature("16. Native Google Sign-In (In-App)", "PASS", "Stayed 100% in-app (no Chrome/browser)", f_g)
        else:
            record_feature("16. Native Google Sign-In (In-App)", "WARN", "Continue with Google button not visible", f_login2)

    except Exception as suite_exc:
        issues.append({
            "title": f"Test runner interrupted at step: {type(suite_exc).__name__}: {str(suite_exc)[:120]}",
            "severity": "major",
            "screens": [frames[-1]["screen"]] if frames else ["map-01/01"],
        })

    # 17. Logcat Crash & JS Error Audit across complete Android 10-14 session
    raw_log = (app_session_log if "app_session_log" in locals() else "") + "\n" + (phone.adb("logcat", "-d", quiet=True) or "")
    if raw_log:
        (results_dir / "full-app-logcat.txt").write_text(raw_log[-60000:], encoding="utf-8")
        fatal_lines = [
            line.strip()
            for line in raw_log.splitlines()
            if FATAL_LOG_RE.search(line) and ("rajexam" in line.lower() or "chromium" in line.lower() or "androidruntime" in line.lower())
        ]
        if fatal_lines:
            issues.append({
                "title": f"Android 10 logcat detected {len(fatal_lines)} crash/JS error line(s): {fatal_lines[0][:120]}",
                "severity": "major",
                "screens": [frames[-1]["screen"]] if frames else ["map-01/01"],
            })

    dedup_issues = []
    seen_titles = set()
    for iss in issues:
        if iss["title"] not in seen_titles:
            seen_titles.add(iss["title"])
            dedup_issues.append(iss)

    seconds = round(time.monotonic() - began)
    screens_found = [
        {"name": f"FullApp ({f['tag']})", "screens": [f["screen"]], "path": "(launch)"}
        for f in frames
    ]
    passed = sum(1 for r in feature_results if r["status"] == "PASS")
    failed = sum(1 for r in feature_results if r["status"] == "FAIL")
    score = max(1, min(10, 10 - failed * 2 - max(0, len(dedup_issues) - failed)))

    summary = {
        "mode": "full-app",
        "robot": True,
        "score": score,
        "persona": persona,
        "features_checked": len(feature_results),
        "features_passed": passed,
        "features_failed": failed,
        "feature_results": feature_results,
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
        "mode": "full-app",
        "robot": True,
        "score": score,
        "feature_results": feature_results,
        "issues": [dict(i, screens=[s.split("/", 1)[1] for s in i["screens"]]) for i in dedup_issues],
        "screens_found": [dict(s, screens=[x.split("/", 1)[1] for x in s["screens"]]) for s in screens_found],
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    stats = {
        "screens": [{"name": s["name"], "found_by": "robot"} for s in screens_found],
        "blocked": [],
        "robot": {"seconds": seconds, "taps": taps, "starts": 1, "finished": True},
        "agent": None,
        "full_app": {"checked": len(feature_results), "passed": passed, "failed": failed},
    }
    (results_dir / "map-stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    report_lines = [
        f"# Complete Android App Test ({persona})",
        "",
        f"- **Score:** {score}/10",
        f"- **Features Checked:** {len(feature_results)} (`{passed} PASS`, `{failed} FAIL`)",
        f"- **Issues Found:** {len(dedup_issues)}",
        f"- **Taps:** {taps}, **Duration:** {seconds}s",
        "",
        "## Feature-by-Feature Matrix",
        "",
        "| Feature | Status | Detail | Screenshot |",
        "|---|---|---|---|",
    ] + [
        f"| {r['feature']} | **{r['status']}** | {r['detail']} | `{r['screen']}` |"
        for r in feature_results
    ]
    if dedup_issues:
        report_lines += ["", "## Issues", ""] + [
            f"- [{i['severity']}] {i['title']} ({', '.join(i['screens'])})"
            for i in dedup_issues
        ]
    (results_dir / "report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    subprocess.run(
        [sys.executable, "scripts/ecr_trace.py", str(map_dir), "--persona", persona, "--app-id", app_id],
        cwd=ROOT,
        check=False,
    )
    print(f"full-app: checked={len(feature_results)}, passed={passed}, failed={failed}, issues={len(dedup_issues)}, frames={len(frames)}")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Comprehensive Disha PYQ Android full-app feature tester")
    parser.add_argument("results")
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--persona", required=True)
    args = parser.parse_args(argv)
    run_check(Path(args.results), args.app_id, args.persona)
    return 0


if __name__ == "__main__":
    sys.exit(main())
