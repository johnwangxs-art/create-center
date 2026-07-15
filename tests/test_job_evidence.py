import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw


SKILL_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = SKILL_ROOT / "scripts" / "job_evidence.py"
CONFIRM_SCRIPT = SKILL_ROOT / "scripts" / "confirm_job.py"
VALIDATE_SCRIPT = SKILL_ROOT / "scripts" / "validate_job.py"
EDIT_SCRIPT = SKILL_ROOT / "scripts" / "edit_table_row.py"


def load_module(test_case):
    if not MODULE_PATH.is_file():
        test_case.fail("scripts/job_evidence.py does not exist")
    spec = importlib.util.spec_from_file_location("job_evidence", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class JobEvidenceTest(unittest.TestCase):
    def make_source(self, path):
        image = Image.new("RGB", (160, 120), (247, 246, 245))
        pixels = image.load()
        for y in range(image.height):
            for x in range(image.width):
                variation = (x * 17 + y * 11) % 5
                pixels[x, y] = (247 + variation, 246 + variation, 245 + variation)
        draw = ImageDraw.Draw(image)
        draw.rectangle((10, 20, 150, 90), outline=(30, 30, 30), width=2)
        draw.rectangle((30, 40, 90, 60), fill=(45, 45, 45))
        image.save(path)
        return image

    def test_prepare_job_hashes_source_and_tight_crop(self):
        module = load_module(self)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.png"
            self.make_source(source)
            output = tmp / "evidence"

            manifest = module.prepare_evidence(
                source,
                "OLD TEXT",
                [28, 38, 94, 64],
                output,
            )

            expected_file_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            with Image.open(source) as image:
                crop = image.convert("RGB").crop((28, 38, 94, 64))
                expected_crop_hash = hashlib.sha256(crop.tobytes()).hexdigest()

            self.assertEqual(manifest["schema"], "editing-table-image-text/evidence/v2")
            self.assertEqual(manifest["status"], "needs_confirmation")
            self.assertEqual(manifest["source_sha256"], expected_file_hash)
            self.assertEqual(manifest["crop_sha256"], expected_crop_hash)
            self.assertEqual(manifest["source_match"]["box"], [28, 38, 94, 64])
            self.assertTrue(Path(manifest["context_preview"]).is_file())
            self.assertTrue(Path(manifest["zoom_preview"]).is_file())
            self.assertTrue(Path(manifest["coordinate_overlay"]).is_file())
            saved = json.loads((output / "evidence-manifest.json").read_text())
            self.assertEqual(saved, manifest)

    def test_prepare_job_rejects_box_touching_table_border(self):
        module = load_module(self)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.png"
            self.make_source(source)

            with self.assertRaisesRegex(ValueError, "table border"):
                module.prepare_evidence(
                    source,
                    "OLD TEXT",
                    [9, 18, 40, 42],
                    tmp / "evidence",
                )

    def make_evidence(self, tmp, original_text="OLD TEXT"):
        module = load_module(self)
        source = tmp / "source.png"
        self.make_source(source)
        output = tmp / "evidence"
        module.prepare_evidence(source, original_text, [28, 38, 94, 64], output)
        return source, output / "evidence-manifest.json"

    def run_confirm(self, *args):
        if not CONFIRM_SCRIPT.is_file():
            self.fail("scripts/confirm_job.py does not exist")
        return subprocess.run(
            [sys.executable, str(CONFIRM_SCRIPT), *map(str, args)],
            capture_output=True,
            text=True,
        )

    def run_validate(self, *args):
        if not VALIDATE_SCRIPT.is_file():
            self.fail("scripts/validate_job.py does not exist")
        return subprocess.run(
            [sys.executable, str(VALIDATE_SCRIPT), *map(str, args)],
            capture_output=True,
            text=True,
        )

    def make_confirmation(self, tmp, evidence):
        confirmation = tmp / "confirmation.json"
        completed = self.run_confirm(
            "--evidence-manifest",
            evidence,
            "--external-confirmation-id",
            "integration-review-1",
            "--output",
            confirmation,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return confirmation

    def make_config(self, tmp, source, confirmation, old_text_box=None):
        validated = tmp / "validated-job.json"
        config = {
            "input": str(source),
            "output_png": str(tmp / "edited.png"),
            "output_jpg": str(tmp / "edited.jpg"),
            "confirmation_manifest": str(confirmation),
            "validated_job": str(validated),
            "source_match": {
                "status": "verified",
                "original_text": "OLD TEXT",
                "matched_text": "OLD TEXT",
                "match_count": 1,
                "box": [28, 38, 94, 64],
                "method": "evidence_manifest_and_external_confirmation",
            },
            "row": {
                "top": 20,
                "lower_start": 90,
                "expand_by": 20,
                "canvas_mode": "extend",
            },
            "target": {
                "box": [20, 20, 100, 90],
                "old_text_box": old_text_box or [28, 38, 94, 64],
                "text_x": 24,
                "text": "NEW",
                "font_path": "/System/Library/Fonts/Supplemental/Arial.ttf",
                "font_size": 18,
                "line_advance": 20,
                "color": "#000000",
                "weight_offset_px": 0.5,
            },
            "preserve_boxes": [],
            "line_strips": [[8, 13], [148, 153]],
            "skew": {"line_centers": [20, 90], "search_radius": 4},
        }
        config_path = tmp / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        return config_path, validated

    def test_external_ocr_requires_exact_unique_full_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            _source, evidence = self.make_evidence(tmp)
            ocr = tmp / "ocr.json"
            ocr.write_text(
                json.dumps(
                    {
                        "provider": "test-ocr",
                        "observations": [
                            {
                                "text": "OLD TEXT",
                                "box": [28, 38, 94, 64],
                                "confidence": 0.99,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            output = tmp / "confirmation.json"

            completed = self.run_confirm(
                "--evidence-manifest",
                evidence,
                "--ocr-json",
                ocr,
                "--output",
                output,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            confirmation = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(confirmation["status"], "confirmed")
            self.assertEqual(confirmation["confirmation_mode"], "exact_ocr")
            self.assertEqual(confirmation["match_count"], 1)
            self.assertEqual(confirmation["matched_text"], "OLD TEXT")

    def test_partial_ocr_match_stays_needs_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            _source, evidence = self.make_evidence(tmp)
            ocr = tmp / "ocr.json"
            ocr.write_text(
                json.dumps(
                    {
                        "provider": "test-ocr",
                        "observations": [
                            {"text": "OLD", "box": [28, 38, 60, 64], "confidence": 1}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            output = tmp / "confirmation.json"

            completed = self.run_confirm(
                "--evidence-manifest",
                evidence,
                "--ocr-json",
                ocr,
                "--output",
                output,
            )

            self.assertEqual(completed.returncode, 2, completed.stderr)
            confirmation = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(confirmation["status"], "needs_confirmation")
            self.assertEqual(confirmation["match_count"], 0)

    def test_multiple_exact_ocr_matches_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            _source, evidence = self.make_evidence(tmp)
            ocr = tmp / "ocr.json"
            ocr.write_text(
                json.dumps(
                    {
                        "provider": "test-ocr",
                        "observations": [
                            {"text": "OLD TEXT", "box": [28, 38, 94, 64]},
                            {"text": "OLD TEXT", "box": [100, 70, 155, 95]},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            completed = self.run_confirm(
                "--evidence-manifest",
                evidence,
                "--ocr-json",
                ocr,
                "--output",
                tmp / "confirmation.json",
            )

            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("multiple", completed.stderr.lower())

    def test_validate_job_binds_source_crop_text_and_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source, evidence = self.make_evidence(tmp)
            confirmation = self.make_confirmation(tmp, evidence)
            config, validated = self.make_config(tmp, source, confirmation)

            completed = self.run_validate(
                "--config",
                config,
                "--confirmation-manifest",
                confirmation,
                "--output",
                validated,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            manifest = json.loads(validated.read_text(encoding="utf-8"))
            self.assertEqual(
                manifest["schema"], "editing-table-image-text/validated-job/v2"
            )
            self.assertEqual(manifest["status"], "validated")
            self.assertEqual(manifest["source_match"]["box"], [28, 38, 94, 64])
            self.assertEqual(manifest["route"], "standard")
            self.assertEqual(len(manifest["job_digest"]), 64)

    def test_validate_job_rejects_old_text_box_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source, evidence = self.make_evidence(tmp)
            confirmation = self.make_confirmation(tmp, evidence)
            config, validated = self.make_config(
                tmp, source, confirmation, old_text_box=[26, 36, 96, 66]
            )

            completed = self.run_validate(
                "--config",
                config,
                "--confirmation-manifest",
                confirmation,
                "--output",
                validated,
            )

            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("old_text_box must exactly equal source_match.box", completed.stderr)
            self.assertFalse(validated.exists())

    def test_editor_rejects_self_asserted_verified_source_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.png"
            self.make_source(source)
            output = tmp / "edited.png"
            config = {
                "input": str(source),
                "output_png": str(output),
                "output_jpg": str(tmp / "edited.jpg"),
                "source_match": {
                    "status": "verified",
                    "original_text": "OLD TEXT",
                    "matched_text": "OLD TEXT",
                    "match_count": 1,
                    "box": [28, 38, 94, 64],
                    "method": "full_image_scan_and_visual_confirmation",
                },
                "row": {"top": 20, "lower_start": 90, "expand_by": 20, "canvas_mode": "extend"},
                "target": {
                    "box": [20, 20, 100, 90],
                    "old_text_box": [28, 38, 94, 64],
                    "text": "NEW",
                    "font_path": "/System/Library/Fonts/Supplemental/Arial.ttf",
                    "font_size": 18,
                },
                "preserve_boxes": [],
                "line_strips": [[8, 13], [148, 153]],
            }
            config_path = tmp / "bad-config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")

            completed = subprocess.run(
                [sys.executable, str(EDIT_SCRIPT), "--config", str(config_path)],
                capture_output=True,
                text=True,
            )

            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("Unvalidated legacy config", completed.stderr)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
