import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "check_requirements.py"


def find_test_font():
    windir = Path(os.environ.get("WINDIR", "C:/Windows"))
    candidates = [
        Path.home() / "Library/Fonts/SIMSUN.TTC",
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        windir / "Fonts" / "arial.ttf",
    ]
    return next((path for path in candidates if path.is_file()), None)


class CheckRequirementsTest(unittest.TestCase):
    def run_checker(self, *arguments):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *arguments],
            cwd=SKILL_ROOT,
            capture_output=True,
            text=True,
        )

    def test_json_report_accepts_an_explicit_usable_font(self):
        font = find_test_font()
        if font is None:
            self.skipTest("No platform test font is available")

        completed = self.run_checker("--json", "--font", str(font))

        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertTrue(report["ready"])
        self.assertTrue(report["python"]["ok"])
        self.assertTrue(report["pillow"]["ok"])
        self.assertEqual(report["pillow"]["minimum"], "12.0")
        self.assertEqual(report["font"]["path"], str(font.resolve()))
        self.assertEqual(report["font"]["source"], "explicit")
        self.assertTrue(report["font"]["family"])

    def test_missing_explicit_font_fails_without_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing-font.ttc"
            completed = self.run_checker("--json", "--font", str(missing))

        self.assertEqual(completed.returncode, 1)
        report = json.loads(completed.stdout)
        self.assertFalse(report["ready"])
        self.assertFalse(report["font"]["ok"])
        self.assertIsNone(report["font"]["path"])
        self.assertIsNone(report["font"]["source"])
        self.assertTrue(
            any("does not exist" in message for message in report["messages"])
        )


if __name__ == "__main__":
    unittest.main()
