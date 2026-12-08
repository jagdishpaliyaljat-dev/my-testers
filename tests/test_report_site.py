"""Tests for scripts/report_site.py: a collected run becomes a static site."""
import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import report_site  # noqa: E402


def png(path, width=2, height=2):
    """A tiny valid PNG, no Pillow needed."""
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class ReportSiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.run = self.root / "run" / "48105151435"
        self.malik = self.run / "malik" / "results" / "malik"
        self.malik.mkdir(parents=True)
        (self.malik / "findings.json").write_text(json.dumps({
            "score": 6,
            "issues": [
                {"title": "Login button is cut", "severity": "major", "screen": "Sign in", "screens": ["02"]},
                {"title": "Wrong flag", "severity": "cosmetic", "screen": "About", "screens": []},
            ],
        }), encoding="utf-8")
        (self.malik / "report.md").write_text(
            "# Report\n\nThe **Login** button is cut on 02.\n\n- first\n- second\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
            encoding="utf-8")
        png(self.malik / "02.png")

        # a map run: no agent, screens listed as map-01/03
        self.ravi = self.run / "ravi" / "results" / "ravi"
        (self.ravi / "map-01").mkdir(parents=True)
        (self.ravi / "findings.json").write_text(json.dumps({
            "mode": "map", "issues": [], "taps": 12, "starts": 2, "seconds": 60,
            "screens_found": [{"name": "Home", "screens": ["map-01/03", "map-01/04"]}],
            "blocked": [{"name": "OR", "path": "agree to terms", "screens": ["map-01/05"]}],
        }), encoding="utf-8")
        (self.ravi / "report.md").write_text("# Map of the app\n\n13 screens found.\n", encoding="utf-8")
        png(self.ravi / "map-01" / "03.png")
        png(self.ravi / "map-01" / "04.png")
        png(self.ravi / "map-01" / "05.png")
        (self.run / "SUMMARY.md").write_text("# Agent test summary\n\n1 report.\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_site_lists_issues_and_personas(self):
        out = self.root / "site"
        report_site.build(self.run, out, title="Demo app", date="2026-12-08", repo="o/r", run_id="1")
        index = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn("Login button is cut", index)
        self.assertIn("Demo app", index)
        self.assertIn("major", index)
        self.assertIn("malik.html", index)
        # cosmetic after major in the table
        self.assertLess(index.index("Login button is cut"), index.index("Wrong flag"))
        # no map-only notice when an agent reported
        self.assertNotIn("map: robot", index)

    def test_persona_page_has_report_screenshots_and_markdown(self):
        out = self.root / "site"
        report_site.build(self.run, out)
        page = (out / "malik.html").read_text(encoding="utf-8")
        self.assertIn("<b>Login</b>", page)
        self.assertIn("<table>", page)
        self.assertIn("<li>first</li>", page)
        self.assertIn("Score 6/10", page)
        shots = list((out / "assets" / "malik").iterdir())
        self.assertEqual(len(shots), 1)
        self.assertTrue((out / "files" / "malik" / "report.md").is_file())
        self.assertTrue((out / "files" / "malik" / "findings.json").is_file())

    def test_map_run_shows_screens_and_the_notice(self):
        import shutil
        shutil.rmtree(self.malik)          # a map run: no agent at all
        out = self.root / "site"
        report_site.build(self.run, out)
        page = (out / "ravi.html").read_text(encoding="utf-8")
        self.assertIn("Home", page)
        self.assertIn("Blocked at: OR", page)
        self.assertEqual(len(list((out / "assets" / "ravi").iterdir())), 2)   # 03/04 one screen, 05 the blocked form
        index = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn("map: robot", index)

    def test_markdown_escapes_html(self):
        rendered = report_site.markdown("<script>alert(1)</script> **bold** [x](javascript:1)")
        self.assertIn("&lt;script&gt;", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn("<b>bold</b>", rendered)


if __name__ == "__main__":
    unittest.main()
