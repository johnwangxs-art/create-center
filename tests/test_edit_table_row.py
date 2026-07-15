import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from tests.evidence_fixtures import attach_validated_job


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "edit_table_row.py"
FONT = Path("/System/Library/Fonts/Supplemental/Arial.ttf")


def flattened_pixels(image):
    modern = getattr(image, "get_flattened_data", None)
    return modern() if modern is not None else image.getdata()


class EditTableRowTest(unittest.TestCase):
    def test_flattened_pixels_falls_back_to_getdata_for_pillow_11(self):
        spec = importlib.util.spec_from_file_location("edit_table_row", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        class Pillow11Image:
            def getdata(self):
                return [10, 20, 30]

        self.assertEqual(module.flattened_pixels(Pillow11Image()), [10, 20, 30])

    def run_textured_standard_job(self, tmp):
        source_path = tmp / "textured-source.png"
        output_png = tmp / "textured-edited.png"
        report_path = tmp / "textured-report.json"
        config_path = tmp / "textured-config.json"
        source = Image.new("RGB", (200, 180), (246, 245, 244))
        pixels = source.load()
        for y in range(source.height):
            for x in range(source.width):
                value = (x * 13 + y * 7) % 6
                pixels[x, y] = (246 + value, 245 + value, 244 + value)
        draw = ImageDraw.Draw(source)
        for x in (20, 60, 120, 160, 190):
            draw.line((x, 50, x, 140), fill=(35, 35, 35), width=2)
        draw.line((20, 50, 190, 52), fill=(35, 35, 35), width=2)
        draw.line((20, 90, 190, 92), fill=(35, 35, 35), width=2)
        draw.line((20, 130, 190, 132), fill=(35, 35, 35), width=2)
        draw.rectangle((67, 62, 111, 74), fill=(18, 18, 18))
        source.save(source_path)
        config = {
            "input": str(source_path),
            "output_png": str(output_png),
            "output_jpg": str(tmp / "textured-edited.jpg"),
            "report": str(report_path),
            "source_match": {
                "status": "verified",
                "original_text": "OLD",
                "matched_text": "OLD",
                "match_count": 1,
                "box": [67, 62, 112, 75],
                "method": "full_image_scan_and_visual_confirmation",
            },
            "row": {
                "top": 50,
                "lower_start": 90,
                "expand_by": 30,
                "canvas_mode": "extend",
            },
            "target": {
                "box": [62, 52, 119, 89],
                "old_text_box": [67, 62, 112, 75],
                "text_x": 66,
                "text": "NEW",
                "font_path": str(FONT),
                "font_size": 18,
                "line_advance": 20,
                "color": "#000000",
                "weight_offset_px": 0.5,
            },
            "preserve_boxes": [],
            "line_strips": [
                [18, 23],
                [58, 63],
                [118, 123],
                [158, 163],
                [188, 193],
            ],
            "skew": {"line_centers": [51, 91], "search_radius": 4},
            "scanner_effect": {"enabled": False},
            "jpeg_quality": 98,
        }
        attach_validated_job(config, tmp, "textured-standard")
        config_path.write_text(json.dumps(config), encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "--config", str(config_path)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return source, Image.open(output_png).convert("RGB"), json.loads(
            report_path.read_text(encoding="utf-8")
        )

    def test_requires_verified_unique_full_image_source_match(self):
        spec = importlib.util.spec_from_file_location("edit_table_row", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        valid = {
            "status": "verified",
            "original_text": "OLD TEXT",
            "matched_text": "OLD TEXT",
            "match_count": 1,
            "box": [12, 14, 90, 28],
            "method": "full_image_scan_and_visual_confirmation",
        }

        report = module.validate_source_match(
            {"source_match": valid, "target": {"box": [10, 10, 100, 30]}},
            (120, 140),
        )

        self.assertEqual(report["match_count"], 1)
        for change in (
            {"status": "unverified"},
            {"match_count": 0},
            {"match_count": 2},
            {"matched_text": "DIFFERENT"},
        ):
            invalid = dict(valid)
            invalid.update(change)
            with self.assertRaises(ValueError):
                module.validate_source_match(
                    {"source_match": invalid, "target": {"box": [10, 10, 100, 30]}},
                    (120, 140),
                )

    def test_auto_wrap_keeps_project_code_tail_together_when_it_fits(self):
        spec = importlib.util.spec_from_file_location("edit_table_row", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        font = ImageFont.truetype(str(FONT), 24)
        tail = "/ABC123/ZZ"
        max_width = int(font.getlength(tail)) + 2
        lines = module.wrap_text("ABCDEFGHIJKLMN" + tail, font, max_width)
        self.assertEqual("".join(lines), "ABCDEFGHIJKLMN" + tail)
        self.assertIn(tail, lines)

    def test_auto_wrap_keeps_spaced_project_code_and_name_together(self):
        spec = importlib.util.spec_from_file_location("edit_table_row", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        font = ImageFont.truetype(str(FONT), 24)
        tail = "/24H I000739001 /王辰捷"
        text = "海南省数据要素化与数据应用安全技术创新中心" + tail
        max_width = int(font.getlength(tail)) + 2

        lines = module.wrap_text(text, font, max_width)

        self.assertEqual("".join(lines), text)
        self.assertEqual(lines[-1], tail)

    def test_preserves_pixels_and_rebuilds_only_the_target_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source_path = tmp / "source.png"
            output_png = tmp / "edited.png"
            output_jpg = tmp / "edited.jpg"
            preview = tmp / "preview.png"
            config_path = tmp / "config.json"

            source = Image.new("RGB", (200, 240), "white")
            draw = ImageDraw.Draw(source)
            for x in (20, 60, 120, 160, 190):
                draw.line((x, 50, x, 209), fill=(35, 35, 35), width=2)
            draw.line((20, 50, 190, 50), fill=(35, 35, 35), width=2)
            draw.line((20, 90, 190, 90), fill=(35, 35, 35), width=2)
            draw.line((20, 120, 190, 120), fill=(35, 35, 35), width=2)

            # Source screenshot ink: deliberately low in the row.
            draw.rectangle((29, 72, 51, 79), fill=(18, 18, 18))
            draw.rectangle((129, 68, 151, 78), fill=(28, 28, 28))
            draw.rectangle((169, 71, 184, 77), fill=(38, 38, 38))
            # Old target text that must disappear.
            draw.rectangle((67, 65, 111, 75), fill=(12, 12, 12))
            # Distinctive lower content for exact-shift verification.
            for y in range(91, 210):
                draw.point((25 + (y % 150), y), fill=(y % 251, 40, 90))
            # A visually blank scan can still contain isolated compression noise.
            draw.point((199, 239), fill=(210, 210, 210))
            source.save(source_path)

            config = {
                "input": str(source_path),
                "output_png": str(output_png),
                "output_jpg": str(output_jpg),
                "preview": str(preview),
                "source_match": {
                    "status": "verified",
                    "original_text": "OLD",
                    "matched_text": "OLD",
                    "match_count": 1,
                    "box": [67, 65, 112, 76],
                    "method": "full_image_scan_and_visual_confirmation",
                },
                "row": {
                    "top": 52,
                    "lower_start": 90,
                    "expand_by": 30,
                    "canvas_mode": "preserve",
                },
                "target": {
                    "box": [62, 52, 119, 90],
                    "text_x": 66,
                    "lines": ["NEW"],
                    "font_path": str(FONT),
                    "font_size": 18,
                    "line_advance": 20,
                    "color": "#000000",
                    "weight_offset_px": 1,
                },
                "preserve_boxes": [
                    [24, 52, 57, 90],
                    [124, 52, 157, 90],
                    [164, 52, 187, 90],
                ],
                "line_strips": [
                    [18, 23],
                    [58, 63],
                    [118, 123],
                    [158, 163],
                    [188, 193],
                ],
                "background": [255, 255, 255],
                "ink_threshold": 100,
                "background_threshold": 240,
                "skew": {"line_centers": [50, 90], "search_radius": 4},
                "jpeg_quality": 98,
                "scanner_effect": {"enabled": False},
            }
            attach_validated_job(config, tmp, "preserve-row")
            config_path.write_text(json.dumps(config), encoding="utf-8")

            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--config", str(config_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue(output_png.exists())
            self.assertTrue(output_jpg.exists())
            self.assertTrue(preview.exists())

            edited = Image.open(output_png).convert("RGB")
            self.assertEqual(edited.size, source.size)
            self.assertIsNone(
                ImageChops.difference(
                    edited.crop((0, 0, 200, 52)), source.crop((0, 0, 200, 52))
                ).getbbox()
            )
            self.assertIsNone(
                ImageChops.difference(
                    edited.crop((0, 120, 200, 240)),
                    source.crop((0, 90, 200, 210)),
                ).getbbox()
            )

            gray = edited.convert("L")
            row_center = (52 + 120) / 2
            for x1, x2 in ((24, 57), (124, 157), (164, 187)):
                points = [
                    (x, y)
                    for y in range(52, 120)
                    for x in range(x1, x2)
                    if gray.getpixel((x, y)) < 100
                ]
                y_min = min(y for _, y in points)
                y_max = max(y for _, y in points)
                self.assertLessEqual(
                    abs((y_min + y_max) / 2 - row_center),
                    1,
                    (x1, x2, y_min, y_max, row_center),
                )

            for x in (20, 60, 120, 160, 190):
                self.assertTrue(
                    all(gray.getpixel((x, y)) < 180 for y in range(52, 120)), x
                )

            target_pixels = [
                edited.getpixel((x, y))
                for y in range(52, 120)
                for x in range(62, 119)
            ]
            self.assertIn((0, 0, 0), target_pixels)
            self.assertEqual(edited.getpixel((70, 66)), (255, 255, 255))

    def test_supports_half_pixel_weight_and_wraps_text_to_cell_width(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source_path = tmp / "source.png"
            config_path = tmp / "config.json"
            half_png = tmp / "half.png"
            half_jpg = tmp / "half.jpg"
            half_report = tmp / "half-report.json"
            no_scan_png = tmp / "half-no-scan.png"
            no_scan_jpg = tmp / "half-no-scan.jpg"
            regular_png = tmp / "regular.png"
            regular_jpg = tmp / "regular.jpg"

            source = Image.new("RGB", (120, 140), "white")
            draw = ImageDraw.Draw(source)
            draw.line((10, 10, 10, 49), fill="black", width=2)
            draw.line((110, 10, 110, 49), fill="black", width=2)
            draw.line((10, 10, 110, 10), fill="black", width=2)
            draw.line((10, 30, 110, 30), fill="black", width=2)
            source.save(source_path)

            text = "ABCDEFGHIJKLMN"
            config = {
                "input": str(source_path),
                "output_png": str(half_png),
                "output_jpg": str(half_jpg),
                "report": str(half_report),
                "source_match": {
                    "status": "verified",
                    "original_text": text,
                    "matched_text": text,
                    "match_count": 1,
                    "box": [14, 14, 100, 29],
                    "method": "full_image_scan_and_visual_confirmation",
                },
                "row": {
                    "top": 12,
                    "lower_start": 30,
                    "expand_by": 104,
                    "canvas_mode": "preserve",
                },
                "target": {
                    "box": [12, 12, 109, 30],
                    "text_x": 14,
                    "text": text,
                    "font_path": str(FONT),
                    "font_size": 24,
                    "line_advance": 24,
                    "max_text_width": 50,
                    "color": "#000000",
                    "weight_offset_px": 0.5,
                },
                "preserve_boxes": [],
                "line_strips": [[8, 13], [108, 113]],
                "skew": {"line_centers": [10, 30], "search_radius": 4},
                "background": [255, 255, 255],
                "scanner_effect": {
                    "enabled": True,
                    "edge_padding_px": 2,
                    "optical_blur_radius_px": 0.25,
                    "base_ink_opacity": 0.95,
                    "low_frequency_variation": 0.018,
                    "vertical_banding": 0.006,
                    "horizontal_scan_variation": 0.004,
                    "fine_grain": 0.004,
                    "dropout_probability": 0.0012,
                    "seed": 123456,
                },
            }
            attach_validated_job(config, tmp, "half-weight")
            config_path.write_text(json.dumps(config), encoding="utf-8")
            half = subprocess.run(
                [sys.executable, str(SCRIPT), "--config", str(config_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(half.returncode, 0, half.stderr)

            report = json.loads(half_report.read_text(encoding="utf-8"))
            self.assertEqual(report["target"]["weight_offset_px"], 0.5)
            self.assertEqual(report["target"]["font_size"], 24)
            self.assertEqual(report["target"]["line_advance"], 24)
            self.assertEqual(report["target"]["max_text_width"], 50)
            self.assertEqual(report["target"]["wrap_mode"], "automatic")
            scanner = report["scanner_effect"]
            self.assertTrue(scanner["enabled"])
            self.assertEqual(scanner["changed_pixels_outside_scope"], 0)
            self.assertEqual(scanner["optical_blur_radius_px"], 0.25)
            self.assertGreater(len(report["target"]["lines"]), 1)
            self.assertEqual("".join(report["target"]["lines"]), text)
            font = ImageFont.truetype(str(FONT), 24)
            self.assertTrue(
                all(font.getlength(line) <= 50 for line in report["target"]["lines"])
            )

            config["output_png"] = str(no_scan_png)
            config["output_jpg"] = str(no_scan_jpg)
            config["scanner_effect"]["enabled"] = False
            config.pop("report")
            config_path.write_text(json.dumps(config), encoding="utf-8")
            no_scan = subprocess.run(
                [sys.executable, str(SCRIPT), "--config", str(config_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(no_scan.returncode, 0, no_scan.stderr)

            scan_image = Image.open(half_png).convert("RGB")
            no_scan_image = Image.open(no_scan_png).convert("RGB")
            difference = ImageChops.difference(scan_image, no_scan_image)
            self.assertIsNotNone(difference.getbbox())
            scope = scanner["effect_scope"]
            outside = difference.copy()
            ImageDraw.Draw(outside).rectangle(
                (scope[0], scope[1], scope[2] - 1, scope[3] - 1), fill="black"
            )
            self.assertIsNone(outside.getbbox())
            for left, right in config["line_strips"]:
                self.assertEqual(
                    scan_image.crop((left, 12, right, 134)).tobytes(),
                    no_scan_image.crop((left, 12, right, 134)).tobytes(),
                    "scanner effect must not alter table-divider pixels",
                )

            config["output_png"] = str(regular_png)
            config["output_jpg"] = str(regular_jpg)
            config["target"]["weight_offset_px"] = 0
            attach_validated_job(config, tmp, "regular-weight")
            config_path.write_text(json.dumps(config), encoding="utf-8")
            regular = subprocess.run(
                [sys.executable, str(SCRIPT), "--config", str(config_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(regular.returncode, 0, regular.stderr)

            half_image = Image.open(no_scan_png).convert("L")
            regular_image = Image.open(regular_png).convert("L")
            half_ink = sum(255 - value for value in flattened_pixels(half_image))
            regular_ink = sum(255 - value for value in flattened_pixels(regular_image))
            self.assertGreater(half_ink, regular_ink)

    def test_standard_route_uses_source_scan_texture(self):
        with tempfile.TemporaryDirectory() as tmp:
            _source, edited, report = self.run_textured_standard_job(Path(tmp))
            colors = set(flattened_pixels(edited.crop((70, 100, 115, 118))))
            self.assertGreater(len(colors), 4)
            self.assertTrue(report["background"]["source_scan_texture_only"])
            self.assertFalse(report["background"]["whole_cell_white_fill"])

    def test_scanner_effect_preserves_intersecting_table_line_pixels(self):
        spec = importlib.util.spec_from_file_location("edit_table_row", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        image = Image.new("RGB", (120, 40), "white")
        ImageDraw.Draw(image).rectangle((108, 0, 112, 39), fill=(23, 23, 23))
        before = image.crop((108, 0, 113, 40)).tobytes()
        module.apply_scanner_effect(
            image,
            {"destination": [100, 10], "text_bbox": [0, 0, 10, 10]},
            {"box": [0, 0, 109, 30]},
            0,
            30,
            {"enabled": True, "edge_padding_px": 2, "seed": 123456},
            protected_x_strips=[[108, 113]],
        )
        self.assertEqual(before, image.crop((108, 0, 113, 40)).tobytes())

    def test_standard_route_detects_and_renders_source_skew(self):
        with tempfile.TemporaryDirectory() as tmp:
            _source, _edited, report = self.run_textured_standard_job(Path(tmp))
            self.assertGreater(abs(report["skew"]["target_angle_degrees"]), 0.01)
            self.assertTrue(
                math.isclose(
                    report["skew"]["target_angle_degrees"],
                    report["skew"]["rendered_angle_degrees"],
                    abs_tol=1e-5,
                )
            )

    def test_standard_route_reports_complete_final_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            _source, _edited, report = self.run_textured_standard_job(Path(tmp))
            self.assertTrue(report["final_review"]["passed"])
            self.assertTrue(report["final_review"]["pixels_above_row_unchanged"])
            self.assertTrue(report["final_review"]["downstream_exact_translation"])
            self.assertTrue(report["final_review"]["all_dividers_continuous"])
            self.assertTrue(report["final_review"]["rendered_angle_matches_detected"])
            self.assertEqual(report["job_validation"]["status"], "validated")
            self.assertEqual(len(report["job_validation"]["source_sha256"]), 64)
            self.assertEqual(len(report["job_validation"]["crop_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
