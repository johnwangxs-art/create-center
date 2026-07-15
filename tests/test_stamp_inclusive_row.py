import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from tests.evidence_fixtures import attach_validated_job


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "edit_stamp_inclusive_row.py"
FONT = Path("/System/Library/Fonts/Supplemental/Arial.ttf")


class StampInclusiveRowTest(unittest.TestCase):
    def test_preserves_crossing_stamp_and_scan_background(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source_path = tmp / "source.png"
            output_png = tmp / "edited.png"
            output_jpg = tmp / "edited.jpg"
            preview_path = tmp / "preview.png"
            report_path = tmp / "report.json"
            config_path = tmp / "config.json"

            source = Image.new("RGB", (240, 260), (248, 247, 246))
            draw = ImageDraw.Draw(source)
            for x in (20, 70, 150, 220):
                draw.line((x, 40, x, 180), fill=(35, 35, 35), width=2)
            for y in (40, 50, 90, 130, 180):
                draw.line((20, y, 220, y + 4), fill=(35, 35, 35), width=2)

            draw.rectangle((29, 64, 57, 74), fill=(25, 25, 25))
            draw.rectangle((82, 60, 135, 80), fill=(18, 18, 18))
            draw.ellipse((160, 80, 205, 150), outline=(205, 35, 30), width=4)
            draw.line((166, 112, 199, 112), fill=(205, 35, 30), width=3)
            source.save(source_path)

            config = {
                "input": str(source_path),
                "output_png": str(output_png),
                "output_jpg": str(output_jpg),
                "preview": str(preview_path),
                "report": str(report_path),
                "source_match": {
                    "status": "verified",
                    "original_text": "OLD",
                    "matched_text": "OLD",
                    "match_count": 1,
                    "box": [76, 56, 142, 86],
                    "method": "full_image_scan_and_visual_confirmation",
                },
                "row": {"top": 50, "lower_start": 90, "expand_by": 30},
                "target": {
                    "box": [70, 50, 150, 90],
                    "text_x": 78,
                    "text": "NEW",
                    "old_text_box": [76, 56, 142, 86],
                    "font_path": str(FONT),
                    "font_size": 18,
                    "line_advance": 20,
                    "color": "#000000",
                    "weight_offset_px": 0.5,
                },
                "preserve_boxes": [[24, 56, 66, 80]],
                "cells": [[20, 70], [70, 150], [150, 220]],
                "line_strips": [[18, 23], [68, 73], [148, 153], [218, 223]],
                "stamp_region": {"box": [154, 74, 212, 156], "required": True},
                "skew": {"line_centers": [50, 90], "search_radius": 4},
                "scanner_effect": {"enabled": False},
                "jpeg_quality": 98,
            }
            attach_validated_job(config, tmp, "stamp-row")
            config_path.write_text(json.dumps(config), encoding="utf-8")

            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--config", str(config_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue(preview_path.is_file())

            edited = np.asarray(Image.open(output_png).convert("RGB"))
            original = np.asarray(source)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            with Image.open(preview_path) as preview:
                preview_size = preview.size
            self.assertGreater(preview_size[0], 0)
            self.assertGreater(preview_size[1], 0)
            self.assertLessEqual(preview_size[0], edited.shape[1])
            self.assertLessEqual(preview_size[1], edited.shape[0])
            self.assertEqual(edited.shape, (290, 240, 3))
            np.testing.assert_array_equal(edited[120:], original[90:])

            red = (original[..., 0] - original[..., 1] > 50) & (original[..., 0] > 150)
            ys, xs = np.where(red)
            np.testing.assert_array_equal(edited[ys + 30, xs], original[ys, xs])

            self.assertEqual(report["stamp"]["move_start"], 80)
            self.assertTrue(report["stamp"]["pixels_match_source"])
            self.assertGreater(abs(report["skew"]["target_angle_degrees"]), 0.01)
            self.assertFalse(report["background"]["whole_cell_white_fill"])
            self.assertTrue(report["final_review"]["passed"])
            self.assertTrue(report["final_review"]["downstream_exact_translation"])
            self.assertTrue(report["final_review"]["complete_stamp_box_exact"])
            self.assertTrue(report["final_review"]["all_dividers_continuous"])
            self.assertEqual(report["job_validation"]["status"], "validated")
            self.assertEqual(len(report["job_validation"]["job_digest"]), 64)
            self.assertFalse(np.all(edited[80:110, 74:146] == 255))
            self.assertTrue(all(item["center_error_px"] <= 1 for item in report["preserved"]))

            gray = np.mean(edited, axis=2)
            for left, right in config["line_strips"]:
                self.assertTrue(
                    all(np.any(gray[y, left:right] < 180) for y in range(50, 120)),
                    (left, right),
                )


if __name__ == "__main__":
    unittest.main()
