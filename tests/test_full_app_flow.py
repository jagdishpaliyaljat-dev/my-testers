import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts/android"))
import full_app_test as fat


def test_check_frame_health_detects_clean_screen():
    xml = (
        '<hierarchy rotation="0">'
        '<node package="com.rajexam.prep" class="android.widget.TextView" text="Preparation Overview" bounds="[20,100][500,160]" clickable="false"/>'
        '<node package="com.rajexam.prep" class="android.widget.Button" text="Live Tests" bounds="[20,200][520,340]" clickable="true"/>'
        '</hierarchy>'
    )
    issues = []
    status, detail = fat.check_frame_health("Home Dashboard", {"xml": xml, "w": 1080, "screen": "map-01/01"}, issues)
    assert status == "PASS"
    assert issues == []
    assert "UI nodes" in detail


def test_check_frame_health_catches_error_boundary_and_overflow_and_personal_key():
    crash_xml = (
        '<hierarchy rotation="0">'
        '<node package="com.rajexam.prep" class="android.widget.TextView" text="Encountered an Issue" bounds="[20,100][500,160]"/>'
        '<node package="com.rajexam.prep" class="android.widget.Button" text="Reload" bounds="[20,200][300,280]"/>'
        '</hierarchy>'
    )
    crash_issues = []
    st, _ = fat.check_frame_health("Disha AI", {"xml": crash_xml, "w": 1080, "screen": "map-01/02"}, crash_issues)
    assert st == "FAIL"
    assert crash_issues[0]["severity"] == "blocker"

    overflow_xml = (
        '<hierarchy rotation="0">'
        '<node package="com.rajexam.prep" class="android.widget.TextView" text="Home" bounds="[20,100][300,160]"/>'
        '<node package="com.rajexam.prep" class="android.widget.TextView" text="Clipped Button" bounds="[20,200][1150,280]"/>'
        '</hierarchy>'
    )
    ov_issues = []
    st2, _ = fat.check_frame_health("Home", {"xml": overflow_xml, "w": 1080, "screen": "map-01/03"}, ov_issues)
    assert st2 == "WARN"
    assert ov_issues[0]["severity"] == "minor"

    key_xml = (
        '<hierarchy rotation="0">'
        '<node package="com.rajexam.prep" class="android.widget.TextView" text="Settings" bounds="[20,100][300,160]"/>'
        '<node package="com.rajexam.prep" class="android.widget.Button" text="AI Engine Settings" bounds="[20,200][500,280]"/>'
        '</hierarchy>'
    )
    key_issues = []
    st3, _ = fat.check_frame_health("Settings", {"xml": key_xml, "w": 1080, "screen": "map-01/04"}, key_issues)
    assert st3 == "FAIL"
    assert "API key" in key_issues[0]["title"]
    assert "com.android.chrome" in fat.BROWSER_PKGS
    assert fat.BROWSER_WINDOW_RE.search("com.android.chrome/org.chromium.chrome.browser.ChromeTabbedActivity")
    assert not fat.FATAL_LOG_RE.search("12-08 22:24:55.060 D AndroidRuntime: >>>>>> START com.android.internal.os.RuntimeInit uid 0")
    assert fat.FATAL_LOG_RE.search("E AndroidRuntime: FATAL EXCEPTION: main")
    assert fat.FATAL_LOG_RE.search("chromium: Uncaught TypeError: Object.hasOwn is not a function")
