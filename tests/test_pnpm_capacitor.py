"""Offline test for pnpm + Capacitor Android build detection in scripts/build/android.sh."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FAKE_PNPM = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_PNPM_LOG"
"""

FAKE_GRADLEW = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_GRADLE_LOG"
mkdir -p app/build/outputs/apk/debug
echo apk > app/build/outputs/apk/debug/app-debug.apk
"""


class PnpmCapacitorBuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        shutil.copytree(ROOT / "scripts" / "build", self.root / "scripts" / "build")
        app = self.root / "app"
        (app / "android").mkdir(parents=True)
        (app / "package.json").write_text('{"name": "disha-test", "scripts": {"build": "vite build"}}\n')
        (app / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
        (app / "capacitor.config.ts").write_text("export default { appId: 'com.rajexam.prep' };\n")
        gradlew = app / "android" / "gradlew"
        gradlew.write_text(FAKE_GRADLEW)
        gradlew.chmod(0o755)

        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "pnpm").write_text(FAKE_PNPM)
        (bin_dir / "pnpm").chmod(0o755)

        self.pnpm_log = self.root / "pnpm.log"
        self.gradle_log = self.root / "gradle.log"
        self.env = dict(
            os.environ,
            PATH=f"{bin_dir}:{os.environ['PATH']}",
            GITHUB_WORKSPACE=str(self.root),
            FAKE_PNPM_LOG=str(self.pnpm_log),
            FAKE_GRADLE_LOG=str(self.gradle_log),
        )

    def test_capacitor_with_pnpm_lock_uses_pnpm_and_assembles_debug(self):
        proc = subprocess.run(
            ["bash", "scripts/build/android.sh", "app", "auto"],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Framework: capacitor", proc.stdout)
        pnpm_calls = self.pnpm_log.read_text().splitlines()
        self.assertEqual(
            pnpm_calls,
            [
                "install --no-frozen-lockfile",
                "run --if-present build",
                "exec cap sync android",
            ],
        )
        self.assertIn("assembleDebug --build-cache", self.gradle_log.read_text())
        self.assertTrue((self.root / "app.apk").exists())


if __name__ == "__main__":
    unittest.main()
