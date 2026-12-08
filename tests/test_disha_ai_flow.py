"""Unit tests for the focused Disha AI Tutor Android runner."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts/android"))
import disha_ai_test as dat  # noqa: E402


class DishaAITestSuite(unittest.TestCase):
    def test_find_node_matches_skip_guest_and_disha_ai_tab(self):
        xml = (
            '<hierarchy>'
            '<node text="Skip" bounds="[840,178][1042,296]" />'
            '<node content-desc="Open Disha AI Tutor" bounds="[438,2175][643,2330]" />'
            '<node text="Close" bounds="[960,120][1040,200]" />'
            '</hierarchy>'
        )
        skip_btn, ok1 = dat.find_node(xml, dat.SKIP_OR_GUEST_RE, 1080, 2400)
        self.assertTrue(ok1)
        self.assertEqual(skip_btn["centre"], (941, 237))

        ai_tab, ok2 = dat.find_node(xml, dat.DISHA_AI_TAB_RE, 1080, 2400)
        self.assertTrue(ok2)
        self.assertEqual(ai_tab["centre"], (540, 2252))

    def test_check_ai_modal_layout_detects_clean_and_overflow(self):
        clean_xml = (
            '<hierarchy>'
            '<node text="Disha AI Tutor" bounds="[120,160][520,210]" />'
            '<node text="Total Practice" bounds="[40,360][250,410]" />'
            '<node text="Accuracy" bounds="[280,360][490,410]" />'
            '<node text="Smart Suggestions Based on Your Data" bounds="[40,600][800,650]" />'
            '<node text="AI Weakness Diagnosis" bounds="[40,680][900,820]" />'
            '<node content-desc="Send message" bounds="[940,2200][1040,2300]" />'
            '</hierarchy>'
        )
        res = dat.check_ai_modal_layout(clean_xml, 1080, 2400)
        self.assertTrue(res["modal_open"])
        self.assertEqual(res["overflow_labels"], [])
        self.assertEqual(res["missing_sections"], [])

        clipped_xml = '<hierarchy><node text="Disha AI Tutor" bounds="[120,160][1150,210]" /></hierarchy>'
        res2 = dat.check_ai_modal_layout(clipped_xml, 1080, 2400)
        self.assertTrue(res2["modal_open"])
        self.assertEqual(len(res2["overflow_labels"]), 1)

    def test_classify_ai_response_variants(self):
        before = '<hierarchy><node text="Disha AI Tutor" /></hierarchy>'
        vip = '<hierarchy><node text="Disha AI Tutor केवल VIP पास धारकों के लिए उपलब्ध है।" /></hierarchy>'
        code1, _ = dat.classify_ai_response(before, vip)
        self.assertEqual(code1, "vip_gate_shown")

        api_prompt = '<hierarchy><node text="Add Free Gemini / OpenRouter API Key" /></hierarchy>'
        code2, _ = dat.classify_ai_response(before, api_prompt)
        self.assertEqual(code2, "api_key_or_ai_notice")

        same_code, _ = dat.classify_ai_response(before, before)
        self.assertEqual(same_code, "no_response")

        crash = '<hierarchy><node text="Disha AI Tutor Encountered an Issue" /></hierarchy>'
        crash_code, _ = dat.classify_ai_response(before, crash)
        self.assertEqual(crash_code, "overlay_error_boundary")

        auth = '<hierarchy><node text="Please sign in to your Disha account" /><node text="Sign In on Profile" /></hierarchy>'
        auth_code, _ = dat.classify_ai_response(before, auth)
        self.assertEqual(auth_code, "auth_required_english")

    def test_closed_home_bottom_nav_is_not_flagged_as_open_modal(self):
        home_xml = (
            '<hierarchy>'
            '<node text="Open Disha AI Tutor" bounds="[438,2175][643,2330]" />'
            '<node text="Disha AI Tutor" bounds="[0,0][0,0]" />'
            '</hierarchy>'
        )
        res = dat.check_ai_modal_layout(home_xml, 1080, 2400)
        self.assertFalse(res["modal_open"])

    def test_workflow_and_runner_support_disha_ai_mode(self):
        wf = (ROOT / ".github/workflows/agent-testers.yml").read_text(encoding="utf-8")
        runner = (ROOT / "scripts/android/run_agent.sh").read_text(encoding="utf-8")
        self.assertIn("disha-ai", wf)
        self.assertIn("disha-ai)", runner)
        self.assertIn('google_login_test.py "results/$PERSONA" --app-id "$APP_ID" --persona "$PERSONA"', runner)


if __name__ == "__main__":
    unittest.main()
