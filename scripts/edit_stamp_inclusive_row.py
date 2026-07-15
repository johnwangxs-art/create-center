#!/usr/bin/env python3
"""Expand a scanned-table row while moving a crossing stamp as exact source pixels."""

import argparse
import importlib.util
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from job_evidence import validate_job_binding


def parse_args():
    parser = argparse.ArgumentParser(
        description="Expand a table row without splitting a stamp that crosses its border."
    )
    parser.add_argument("--config", required=True, type=Path)
    return parser.parse_args()


def require(mapping, key):
    if key not in mapping:
        raise ValueError(f"Missing required config key: {key}")
    return mapping[key]


def load_base_module():
    path = Path(__file__).with_name("edit_table_row.py")
    spec = importlib.util.spec_from_file_location("edit_table_row_base", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fit_line_angle(gray, center, radius):
    left, right = 0, gray.shape[1]
    xs = np.arange(left, right)
    band = gray[center - radius : center + radius + 1, left:right]
    offsets = np.argmin(band, axis=0)
    values = band[offsets, np.arange(len(xs))]
    valid = values < 120
    x = xs[valid]
    y = (center - radius + offsets[valid]).astype(float)
    if len(x) < max(40, gray.shape[1] // 4):
        raise ValueError(f"Insufficient line pixels near y={center}")
    slope, intercept = np.polyfit(x, y, 1)
    residual = y - (slope * x + intercept)
    inliers = np.abs(residual - np.median(residual)) < 1.8
    slope, _ = np.polyfit(x[inliers], y[inliers], 1)
    return math.degrees(math.atan(float(slope))), int(inliers.sum())


def detect_stamp(source, stamp_config):
    left, top, right, bottom = require(stamp_config, "box")
    patch = source[top:bottom, left:right].astype(np.int16)
    red, green, blue = patch[..., 0], patch[..., 1], patch[..., 2]
    min_red = int(stamp_config.get("min_red", 105))
    dominance = int(stamp_config.get("red_dominance", 24))
    max_green = int(stamp_config.get("max_green", 205))
    local = (
        (red >= min_red)
        & (red - green >= dominance)
        & (red - blue >= dominance)
        & (green <= max_green)
    )
    ys, xs = np.where(local)
    if len(xs) == 0:
        if stamp_config.get("required", False):
            raise ValueError("Required stamp region contains no colored stamp pixels")
        return None
    return {
        "box": [
            int(left + xs.min()),
            int(top + ys.min()),
            int(left + xs.max() + 1),
            int(top + ys.max() + 1),
        ],
        "x": xs + left,
        "y": ys + top,
    }


def scan_background_candidates(source, box):
    left, top, right, bottom = box
    patch = source[top:bottom, left:right]
    light = patch.min(axis=2) >= 235
    neutral = patch.max(axis=2) - patch.min(axis=2) <= 14
    values = patch[light & neutral]
    if len(values) < 32:
        raise ValueError(f"Insufficient scan background samples in {box}")
    return values


def fill_region(result, box, candidates):
    left, top, right, bottom = box
    height, width = bottom - top, right - left
    y, x = np.indices((height, width))
    indices = (x * 131 + y * 17 + left * 7 + top * 11) % len(candidates)
    result[top:bottom, left:right] = candidates[indices]


def dilate(mask, radius=1):
    expanded = mask.copy()
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            shifted = np.roll(np.roll(mask, dy, axis=0), dx, axis=1)
            if dy < 0:
                shifted[dy:] = False
            elif dy > 0:
                shifted[:dy] = False
            if dx < 0:
                shifted[:, dx:] = False
            elif dx > 0:
                shifted[:, :dx] = False
            expanded |= shifted
    return expanded


def source_text_mask(source, box, padding=1):
    left, top, right, bottom = box
    patch = source[top:bottom, left:right]
    gray = np.mean(patch, axis=2)
    neutral = patch.max(axis=2) - patch.min(axis=2) <= 18
    return dilate((gray < 240) & neutral, padding)


def containing_cell(cells, box):
    left, _top, right, _bottom = box
    for cell_left, cell_right in cells:
        if cell_left <= left and right <= cell_right:
            return cell_left, cell_right
    raise ValueError(f"No cell contains text box {box}")


def repair_mapped_text(result, source, box, cell, row_top, move_start, expand_by):
    left, top, _right, _bottom = box
    mask = source_text_mask(source, box)
    cell_left, cell_right = cell
    candidates = scan_background_candidates(
        source, (cell_left + 3, row_top + 2, cell_right - 3, move_start)
    )
    ys, xs = np.where(mask)
    source_y = ys + top
    destination_y = np.where(source_y < move_start, source_y, source_y + expand_by)
    indices = ((xs + left) * 131 + source_y * 17) % len(candidates)
    result[destination_y, xs + left] = candidates[indices]
    return int(mask.sum())


def paste_centered_source_text(result, source_image, box, row_center):
    left, top, right, bottom = box
    patch = source_image.crop((left, top, right, bottom))
    array = np.asarray(patch)
    gray = np.mean(array, axis=2)
    neutral = array.max(axis=2) - array.min(axis=2) <= 18
    ink = (gray < 100) & neutral
    ys, xs = np.where(ink)
    if len(xs) == 0:
        raise ValueError(f"No text ink detected in preserve box {box}")
    ink_box = (int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1))
    ink_center = (ink_box[1] + ink_box[3] - 1) / 2
    destination_y = round(row_center - ink_center)
    alpha = Image.fromarray(np.where((gray < 240) & neutral, 255, 0).astype(np.uint8), "L")
    result.paste(patch, (left, destination_y), alpha)
    return {
        "source_box": list(box),
        "detected_ink_box": list(ink_box),
        "destination_y": destination_y,
        "center_error_px": abs(destination_y + ink_center - row_center),
    }


def render_target(result, target, angle_degrees, row_top, new_lower_start, base):
    font_path = require(target, "font_path")
    font_size = int(require(target, "font_size"))
    line_advance = int(target.get("line_advance", font_size))
    weight = float(target.get("weight_offset_px", 0.5))
    if target.get("color", "#000000") != "#000000":
        raise ValueError("target.color must be #000000")
    box = require(target, "box")
    text_x = int(target.get("text_x", box[0] + 4))
    max_width = int(target.get("max_text_width", box[2] - text_x - 4))
    font = ImageFont.truetype(font_path, font_size)
    lines = target.get("lines") or base.wrap_text(require(target, "text"), font, max_width)
    if "text" in target and "".join(lines) != target["text"]:
        raise ValueError("Wrapped target text is incomplete")

    scale = 4
    render_font = ImageFont.truetype(font_path, font_size * scale)
    weight_steps = round(weight * scale)
    widths = [math.ceil(render_font.getlength(line)) + weight_steps for line in lines]
    glyph_boxes = [render_font.getbbox(line) for line in lines]
    glyph_height = max(item[3] - item[1] for item in glyph_boxes)
    layer_height = line_advance * scale * (len(lines) - 1) + glyph_height
    layer = Image.new("L", (max(widths) + 16, layer_height + 16), 0)
    draw = ImageDraw.Draw(layer)
    for index, (line, glyph_box) in enumerate(zip(lines, glyph_boxes)):
        y = index * line_advance * scale - glyph_box[1]
        for offset_x in range(weight_steps + 1):
            draw.text((offset_x, y), line, font=render_font, fill=255)

    shear = math.tan(math.radians(angle_degrees))
    center_x = (layer.width - 1) / 2
    layer = layer.transform(
        layer.size,
        Image.Transform.AFFINE,
        (1, 0, 0, -shear, 1, shear * center_x),
        resample=Image.Resampling.BICUBIC,
    )
    layer = layer.resize(
        (math.ceil(layer.width / scale), math.ceil(layer.height / scale)),
        Image.Resampling.LANCZOS,
    )
    text_bbox = layer.getbbox()
    row_center = (row_top + new_lower_start) / 2
    destination_y = round(row_center - (text_bbox[1] + text_bbox[3] - 1) / 2)
    result.paste(Image.new("RGB", layer.size, "black"), (text_x, destination_y), layer)
    return {
        "lines": lines,
        "destination": [text_x, destination_y],
        "text_bbox": text_bbox,
        "font_name": list(font.getname()),
        "font_size": font_size,
        "line_advance": line_advance,
        "max_text_width": max_width,
        "weight_offset_px": weight,
        "render_scale": scale,
        "angle_degrees": angle_degrees,
        "vertical_shear": shear,
    }


def main():
    args = parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    validated_job = validate_job_binding(config)
    base = load_base_module()
    source_image = Image.open(require(config, "input")).convert("RGB")
    source_match = base.validate_source_match(config, source_image.size)
    source = np.asarray(source_image).copy()
    row = require(config, "row")
    row_top = int(require(row, "top"))
    lower_start = int(require(row, "lower_start"))
    expand_by = int(require(row, "expand_by"))
    new_lower_start = lower_start + expand_by
    if not (0 <= row_top < lower_start < source.shape[0]) or expand_by <= 0:
        raise ValueError("Invalid row geometry")

    stamp = detect_stamp(source, require(config, "stamp_region"))
    if stamp is None:
        raise ValueError("No stamp detected; use edit_table_row.py instead")
    move_start = int(stamp["box"][1])
    if not row_top <= move_start <= lower_start:
        raise ValueError("Stamp must start within the row being expanded")
    move_destination = move_start + expand_by

    skew = config.get("skew", {})
    centers = skew.get("line_centers", [row_top, lower_start])
    radius = int(skew.get("search_radius", 6))
    gray = np.asarray(source_image.convert("L"))
    line_results = [fit_line_angle(gray, int(center), radius) for center in centers]
    angle = float(np.median([item[0] for item in line_results]))

    result = np.empty((source.shape[0] + expand_by, source.shape[1], 3), dtype=np.uint8)
    result[:move_start] = source[:move_start]
    result[move_destination:] = source[move_start:]

    margin_right = max(8, min(source.shape[1] // 8, source.shape[1] - 1))
    margin_candidates = scan_background_candidates(
        source, (0, row_top + 2, margin_right, move_start)
    )
    fill_region(result, (0, move_start, source.shape[1], move_destination), margin_candidates)

    cells = require(config, "cells")
    for left, right in cells:
        candidates = scan_background_candidates(
            source, (left + 3, row_top + 2, right - 3, move_start)
        )
        fill_region(result, (left, move_start, right, move_destination), candidates)

    target = require(config, "target")
    old_text_box = require(target, "old_text_box")
    repaired_target_pixels = repair_mapped_text(
        result,
        source,
        old_text_box,
        containing_cell(cells, old_text_box),
        row_top,
        move_start,
        expand_by,
    )
    for box in require(config, "preserve_boxes"):
        repair_mapped_text(
            result,
            source,
            box,
            containing_cell(cells, box),
            row_top,
            move_start,
            expand_by,
        )

    result_image = Image.fromarray(result, "RGB")
    row_center = (row_top + new_lower_start) / 2
    preserved = [
        paste_centered_source_text(result_image, source_image, box, row_center)
        for box in config["preserve_boxes"]
    ]

    result = np.asarray(result_image).copy()
    for left, right in require(config, "line_strips"):
        strip = source[row_top:move_start, left:right]
        extended = Image.fromarray(strip, "RGB").resize(
            (right - left, move_destination - row_top), Image.Resampling.NEAREST
        )
        result[row_top:move_destination, left:right] = np.asarray(extended)

    result_image = Image.fromarray(result, "RGB")
    target_report = render_target(result_image, target, angle, row_top, new_lower_start, base)
    scanner_report = base.apply_scanner_effect(
        result_image,
        target_report,
        target,
        row_top,
        new_lower_start,
        config.get("scanner_effect", {"enabled": True}),
        protected_x_strips=config.get("line_strips", []),
    )

    output = np.asarray(result_image)
    valid_stamp = stamp["y"] + expand_by < output.shape[0]
    stamp_matches = bool(
        np.array_equal(
            output[stamp["y"][valid_stamp] + expand_by, stamp["x"][valid_stamp]],
            source[stamp["y"][valid_stamp], stamp["x"][valid_stamp]],
        )
    )
    if not stamp_matches:
        raise ValueError("Translated stamp pixels do not match source")

    stamp_left, stamp_top, stamp_right, stamp_bottom = stamp["box"]
    complete_stamp_box_exact = bool(
        np.array_equal(
            output[
                stamp_top + expand_by : stamp_bottom + expand_by,
                stamp_left:stamp_right,
            ],
            source[stamp_top:stamp_bottom, stamp_left:stamp_right],
        )
    )
    downstream_exact = bool(
        np.array_equal(output[new_lower_start:], source[lower_start:])
    )
    output_gray = np.mean(output, axis=2)
    line_threshold = int(config.get("line_continuity_threshold", 180))
    divider_checks = [
        bool(
            all(
                np.any(output_gray[y, left:right] < line_threshold)
                for y in range(row_top, new_lower_start)
            )
        )
        for left, right in config["line_strips"]
    ]
    final_review = {
        "downstream_exact_translation": downstream_exact,
        "complete_stamp_box_exact": complete_stamp_box_exact,
        "all_detected_stamp_pixels_exact": stamp_matches,
        "all_dividers_continuous": all(divider_checks),
        "divider_checks": divider_checks,
        "preserved_centers_within_1px": all(
            item["center_error_px"] <= 1 for item in preserved
        ),
        "rendered_angle_matches_detected": math.isclose(
            target_report["angle_degrees"], angle, abs_tol=1e-9
        ),
        "scanner_scope_unchanged": scanner_report.get(
            "changed_pixels_outside_scope", 0
        ) == 0
        and scanner_report.get("protected_line_pixels_changed", 0) == 0,
    }
    final_review["passed"] = bool(all(final_review.values()))
    if not final_review["passed"]:
        failed = [key for key, value in final_review.items() if not value]
        raise ValueError(f"Final review failed: {', '.join(failed)}")

    output_png = Path(require(config, "output_png"))
    output_jpg = Path(require(config, "output_jpg"))
    output_png.parent.mkdir(parents=True, exist_ok=True)
    output_jpg.parent.mkdir(parents=True, exist_ok=True)
    result_image.save(output_png, optimize=True)
    jpeg_kwargs = {
        "quality": int(config.get("jpeg_quality", 98)),
        "subsampling": 0,
        "progressive": False,
    }
    if source_image.info.get("icc_profile"):
        jpeg_kwargs["icc_profile"] = source_image.info["icc_profile"]
    if source_image.info.get("dpi"):
        jpeg_kwargs["dpi"] = source_image.info["dpi"]
    result_image.save(output_jpg, **jpeg_kwargs)

    preview_path = config.get("preview")
    if preview_path:
        preview_path = Path(preview_path)
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        padding = int(config.get("preview_padding", 20))
        stamp_box = stamp["box"]
        left = max(0, min(item[0] for item in config["line_strips"]) - padding)
        right = min(
            result_image.width,
            max(max(item[1] for item in config["line_strips"]), stamp_box[2]) + padding,
        )
        top = max(0, row_top - padding)
        bottom = min(
            result_image.height,
            max(new_lower_start, stamp_box[3] + expand_by) + padding,
        )
        result_image.crop((left, top, right, bottom)).save(preview_path)

    report = {
        "input_size": list(source_image.size),
        "output_size": list(result_image.size),
        "job_validation": {
            key: validated_job[key]
            for key in (
                "schema",
                "status",
                "source_sha256",
                "crop_sha256",
                "job_digest",
                "confirmation_mode",
            )
        },
        "preview": str(preview_path) if preview_path else None,
        "row": {
            "top": row_top,
            "lower_start": lower_start,
            "expand_by": expand_by,
            "new_lower_start": new_lower_start,
        },
        "source_match": source_match,
        "skew": {
            "line_angles_degrees": [round(item[0], 5) for item in line_results],
            "line_inlier_counts": [item[1] for item in line_results],
            "target_angle_degrees": round(angle, 5),
            "rendered_angle_degrees": round(target_report["angle_degrees"], 5),
        },
        "stamp": {
            "detected_box": stamp["box"],
            "move_start": move_start,
            "move_destination": move_destination,
            "detected_pixels": int(len(stamp["x"])),
            "pixels_match_source": stamp_matches,
        },
        "background": {
            "whole_cell_white_fill": False,
            "source_scan_texture_only": True,
            "old_target_repair_pixels": repaired_target_pixels,
        },
        "preserved": preserved,
        "target": target_report,
        "scanner_effect": scanner_report,
        "final_review": final_review,
    }
    report_path = config.get("report")
    if report_path:
        Path(report_path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
