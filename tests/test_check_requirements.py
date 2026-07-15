import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "check_requirements.py"
SPEC = importlib.util.spec_from_file_location("check_requirements", SCRIPT)
CHECKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECKER)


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
        self.assertEqual(report["pillow"]["minimum"], "11.0")
        self.assertTrue(report["numpy"]["ok"])
        self.assertEqual(report["font"]["path"], str(font.resolve()))
        self.assertEqual(report["font"]["source"], "explicit")
        self.assertTrue(report["font"]["family"])

    def test_pillow_11_3_is_supported(self):
        font = find_test_font()
        if font is None:
            self.skipTest("No platform test font is available")
        _pillow, image_font = CHECKER.load_pillow()

        with mock.patch.object(
            CHECKER,
            "load_pillow",
            return_value=(SimpleNamespace(__version__="11.3.0"), image_font),
        ):
            report = CHECKER.build_report(font)

        self.assertTrue(report["pillow"]["ok"])
        self.assertEqual(report["pillow"]["minimum"], "11.0")
        self.assertFalse(any("upgrading" in message for message in report["messages"]))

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

    def test_existing_explicit_font_without_pillow_reports_validation_blocker(self):
        font = find_test_font()
        if font is None:
            self.skipTest("No platform test font is available")

        with mock.patch.object(CHECKER, "load_pillow", return_value=(None, None)):
            report = CHECKER.build_report(font)

        self.assertFalse(report["ready"])
        self.assertFalse(report["pillow"]["ok"])
        self.assertFalse(report["font"]["ok"])
        self.assertTrue(
            any("cannot be validated" in message for message in report["messages"])
        )
        self.assertFalse(
            any("SimSun was not found" in message for message in report["messages"])
        )

    def test_missing_numpy_blocks_stamp_inclusive_workflow(self):
        font = find_test_font()
        if font is None:
            self.skipTest("No platform test font is available")

        with mock.patch.object(CHECKER, "load_numpy", return_value=None):
            report = CHECKER.build_report(font)

        self.assertFalse(report["ready"])
        self.assertFalse(report["numpy"]["ok"])
        self.assertTrue(
            any("NumPy is missing" in message for message in report["messages"])
        )

    def test_discovered_font_without_pillow_is_not_reported_missing(self):
        font = find_test_font()
        if font is None:
            self.skipTest("No platform test font is available")

        with mock.patch.object(CHECKER, "load_pillow", return_value=(None, None)), \
             mock.patch.object(CHECKER, "simsun_candidates", return_value=[font]):
            report = CHECKER.build_report()

        self.assertTrue(
            any("candidate exists" in message for message in report["messages"])
        )
        self.assertFalse(
            any("SimSun was not found" in message for message in report["messages"])
        )

    def test_human_output_distinguishes_outdated_pillow_from_missing(self):
        report = {
            "ready": False,
            "python": {"ok": True, "version": "3.12.0"},
            "pillow": {"ok": False, "version": "10.4.0"},
            "numpy": {"ok": True, "version": "2.0.0"},
            "font": {"ok": False, "path": None},
            "messages": ["Pillow 11.0 or newer is required."],
        }
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            CHECKER.print_human(report)

        self.assertIn("Pillow: 10.4.0 (unsupported)", output.getvalue())
        self.assertNotIn("Pillow: missing", output.getvalue())


if __name__ == "__main__":
    unittest.main()
