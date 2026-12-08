"""Tests for 20-device Android persona roster and focused google-login runner."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts/android"))
import google_login_test as glt  # noqa: E402


class GoogleLoginFlowTests(unittest.TestCase):
    def test_twenty_android_personas_defined(self):
        personas = json.loads((ROOT / "personas.json").read_text(encoding="utf-8"))
        android = [p for p in personas if p.get("platform") == "android"]
        self.assertEqual(len(android), 20)

    def test_find_google_button_handles_visible_and_clipped_bounds(self):
        clipped = '<hierarchy><node text="Continue with Google" clickable="true" bounds="[94,2343][987,2339]" /></hierarchy>'
        btn, on_screen = glt.find_google_button(clipped, 1080, 2400)
        self.assertIsNotNone(btn)
        self.assertFalse(on_screen)

        visible = '<hierarchy><node text="Continue with Google" clickable="true" bounds="[94,1810][987,1960]" /></hierarchy>'
        btn2, on_screen2 = glt.find_google_button(visible, 1080, 2400)
        self.assertIsNotNone(btn2)
        self.assertTrue(on_screen2)
        self.assertEqual(btn2["centre"], (540, 1885))

        partial_nexus = '<hierarchy><node text="Continue with Google" clickable="true" bounds="[110,1764][971,1794]" /></hierarchy>'
        btn3, on_screen3 = glt.find_google_button(partial_nexus, 1080, 1920)
        self.assertIsNotNone(btn3)
        self.assertTrue(on_screen3)
        self.assertEqual(btn3["centre"], (540, 1779))

    def test_classify_post_tap_variants(self):
        code1, _ = glt.classify_post_tap(["Sign in - Google Accounts"], {"com.android.chrome"}, "mCurrentFocus=com.android.chrome", "")
        self.assertEqual(code1, "oauth_browser_handover")
        code2, _ = glt.classify_post_tap(["Choose an account"], {"com.google.android.gms"}, "mCurrentFocus=com.google.android.gms", "")
        self.assertEqual(code2, "native_google_sheet")
        code3, _ = glt.classify_post_tap(["Connecting to Google Sign-In..."], {"com.rajexam.prep"}, "", "")
        self.assertEqual(code3, "in_app_feedback")
        code4, _ = glt.classify_post_tap(["Sign in to DISHA PYQ"], {"com.rajexam.prep"}, "", "")
        self.assertEqual(code4, "no_observable_response")

    def test_is_login_settled_rejects_splash_and_zero_bounds(self):
        splash = '<hierarchy><node package="com.rajexam.prep" text="Preparing your study workspace..." /><node text="Continue with Google" bounds="[110,1764][971,1794]" /></hierarchy>'
        self.assertFalse(glt.is_login_settled(splash))
        zero = '<hierarchy><node package="com.rajexam.prep" text="Sign In" /><node text="Continue with Google" bounds="[0,0][0,0]" /></hierarchy>'
        self.assertFalse(glt.is_login_settled(zero))
        ready = '<hierarchy><node package="com.rajexam.prep" text="Sign In" /><node text="Continue with Google" bounds="[110,1141][971,1265]" /></hierarchy>'
        self.assertTrue(glt.is_login_settled(ready))

    def test_workflow_and_runner_support_google_login_mode(self):
        wf = (ROOT / ".github/workflows/agent-testers.yml").read_text(encoding="utf-8")
        runner = (ROOT / "scripts/android/run_agent.sh").read_text(encoding="utf-8")
        self.assertIn("google-login", wf)
        self.assertIn("google-login)", runner)


if __name__ == "__main__":
    unittest.main()
