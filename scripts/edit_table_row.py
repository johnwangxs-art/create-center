#!/usr/bin/env python3
"""Expand one scanned-table row while preserving source pixels outside the target text."""

import argparse
import json
import math
import random
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from image_primitives import (
    cell_interiors,
    clear_source_text,
    containing_interval,
    fill_region,
    fit_line_angle,
    paste_centered_source_text,
    scan_background_candidates,
)
from job_evidence import validate_job_binding


def parse_args():
    parser = argparse.ArgumentParser(
        description="Replace text in one table row without regenerating other content."
    )
    parser.add_argument("--config", required=True, type=Path)
    return parser.parse_args()


def require(config, key):
    if key not in config:
        raise ValueError(f"Missing required config key: {key}")
    return config[key]


def flattened_pixels(image):
    """Return flat pixels on Pillow 11.x and 12.x."""
    modern = getattr(image, "get_flattened_data", None)
    if modern is not None:
        return list(modern())
    return list(image.getdata())


def validate_source_match(config, image_size):
    """Fail closed unless the requested old text was uniquely located first."""
    match = require(config, "source_match")
    if match.get("status") != "verified":
        raise ValueError("source_match.status must be 'verified' before editing")
    original_text = match.get("original_text")
    matched_text = match.get("matched_text")
    if not isinstance(original_text, str) or not original_text:
        raise ValueError("source_match.original_text must be a non-empty string")
    if matched_text != original_text:
        raise ValueError("source_match.matched_text must exactly equal original_text")
    if match.get("match_count") != 1:
        raise ValueError("Full-image scan must find exactly one source-text match")
    if match.get("method") != "full_image_scan_and_visual_confirmation":
        raise ValueError(
            "source_match.method must confirm a full-image scan and visual check"
        )

    box = match.get("box")
    if not isinstance(box, list) or len(box) != 4 or not all(
        isinstance(value, int) for value in box
    ):
        raise ValueError("source_match.box must contain four integer coordinates")
    left, top, right, bottom = box
    width, height = image_size
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError("source_match.box lies outside the source image")

    target_left, target_top, target_right, target_bottom = require(
        require(config, "target"), "box"
    )
    if not (
        target_left <= left
        and top >= target_top
        and right <= target_right
        and bottom <= target_bottom
    ):
        raise ValueError("source_match.box must be contained by target.box")
    return {
        "status": "verified",
        "original_text": original_text,
        "matched_text": matched_text,
        "match_count": 1,
        "box": box,
        "method": match["method"],
    }


def parse_color(value):
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        raise ValueError("target.color must use #RRGGBB")
    return tuple(int(value[index : index + 2], 16) for index in (1, 3, 5))


def wrap_characters(text, font, max_width):
    lines = []
    current = ""
    for char in text:
        candidate = current + char
        if current and font.getlength(candidate) > max_width:
            lines.append(current)
            current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def wrap_text(text, font, max_width):
    project_tail = re.search(r"(/[^/\n]+/[^/\s]+)$", text)
    if project_tail:
        tail = project_tail.group(1)
        if font.getlength(tail) <= max_width:
            lines = wrap_characters(text[: project_tail.start()], font, max_width)
            if lines and font.getlength(lines[-1] + tail) <= max_width:
                lines[-1] += tail
            else:
                lines.append(tail)
            return lines
    return wrap_characters(text, font, max_width)


def bottom_is_blank(image, height, threshold, max_fraction):
    if height <= 0:
        return True
    gray = ImageOps.grayscale(image.crop((0, image.height - height, image.width, image.height)))
    histogram = gray.histogram()
    nonwhite = sum(histogram[:threshold])
    return nonwhite / (gray.width * gray.height) <= max_fraction


def paste_centered_source_ink(
    result, source, box, row_center, ink_threshold, background_threshold
):
    left, top, right, bottom = box
    patch = source.crop((left, top, right, bottom))
    gray = ImageOps.grayscale(patch)
    ink = gray.point(lambda value: 255 if value < ink_threshold else 0)
    ink_bbox = ink.getbbox()
    if ink_bbox is None:
        return None

    ink_center = (ink_bbox[1] + ink_bbox[3] - 1) / 2
    destination_y = round(row_center - ink_center)
    # Binary mask preserves original RGB text pixels while excluding the screenshot white base.
    mask = gray.point(lambda value: 255 if value < background_threshold else 0)
    result.paste(patch, (left, destination_y), mask)
    return {
        "box": box,
        "destination_y": destination_y,
        "source_ink_bbox": ink_bbox,
    }


def render_target_text(result, target, row_top, new_lower_start, angle_degrees=0.0):
    font_path = require(target, "font_path")
    font_size = int(require(target, "font_size"))
    font = ImageFont.truetype(font_path, font_size)
    color = parse_color(target.get("color", "#000000"))
    if color != (0, 0, 0):
        raise ValueError("This workflow requires target.color to be #000000")

    box = require(target, "box")
    text_x = int(target.get("text_x", box[0] + 4))
    max_width = int(target.get("max_text_width", box[2] - text_x - 4))
    lines = target.get("lines")
    wrap_mode = "manual" if lines is not None else "automatic"
    if lines is None:
        lines = wrap_text(require(target, "text"), font, max_width)
    if not lines or any(not isinstance(line, str) for line in lines):
        raise ValueError("target.lines must contain at least one string")
    if any(font.getlength(line) > max_width for line in lines):
        raise ValueError("A target line exceeds target.max_text_width")

    advance = int(target.get("line_advance", font_size))
    weight = float(target.get("weight_offset_px", 0.5))
    if weight < 0 or weight > 3:
        raise ValueError("target.weight_offset_px must be between 0 and 3")

    render_scale = 4
    render_font = ImageFont.truetype(font_path, font_size * render_scale)
    weight_steps = round(weight * render_scale)
    widths = [math.ceil(render_font.getlength(line)) + weight_steps for line in lines]
    glyph_boxes = [render_font.getbbox(line) for line in lines]
    glyph_height = max(box_value[3] - box_value[1] for box_value in glyph_boxes)
    layer_height = advance * render_scale * (len(lines) - 1) + glyph_height
    layer = Image.new(
        "L",
        (max(widths) + 4 * render_scale, layer_height + 4 * render_scale),
        0,
    )
    layer_draw = ImageDraw.Draw(layer)
    for index, (line, glyph_box) in enumerate(zip(lines, glyph_boxes)):
        line_y = index * advance * render_scale - glyph_box[1]
        for offset_x in range(weight_steps + 1):
            layer_draw.text((offset_x, line_y), line, font=render_font, fill=255)

    shear = math.tan(math.radians(angle_degrees))
    center_x = (layer.width - 1) / 2
    layer = layer.transform(
        layer.size,
        Image.Transform.AFFINE,
        (1, 0, 0, -shear, 1, shear * center_x),
        resample=Image.Resampling.BICUBIC,
    )

    layer = layer.resize(
        (
            math.ceil(layer.width / render_scale),
            math.ceil(layer.height / render_scale),
        ),
        Image.Resampling.LANCZOS,
    )

    text_bbox = layer.getbbox()
    if text_bbox is None:
        raise ValueError("Target text rendered empty")
    row_center = (row_top + new_lower_start) / 2
    destination_y = round(row_center - (text_bbox[1] + text_bbox[3] - 1) / 2)
    result.paste(
        Image.new("RGB", layer.size, color),
        (text_x, destination_y),
        layer,
    )
    return {
        "lines": lines,
        "destination": [text_x, destination_y],
        "text_bbox": text_bbox,
        "color": "#000000",
        "font_name": list(font.getname()),
        "font_size": font_size,
        "line_advance": advance,
        "max_text_width": max_width,
        "wrap_mode": wrap_mode,
        "weight_offset_px": weight,
        "render_scale": render_scale,
        "angle_degrees": angle_degrees,
        "vertical_shear": shear,
    }


def apply_scanner_effect(
    result,
    target_report,
    target,
    row_top,
    new_lower_start,
    effect,
    protected_x_strips=(),
):
    if not effect.get("enabled", True):
        return {"enabled": False, "changed_pixels_outside_scope": 0}

    padding = int(effect.get("edge_padding_px", 2))
    text_x, text_y = target_report["destination"]
    bbox = target_report["text_bbox"]
    target_box = target["box"]
    scope = (
        max(target_box[0], text_x + bbox[0] - padding),
        max(row_top, text_y + bbox[1] - padding),
        min(target_box[2], text_x + bbox[2] + padding),
        min(new_lower_start, text_y + bbox[3] + padding),
    )
    region = result.crop(scope)
    gray = ImageOps.grayscale(region)
    original_ink = [255 - value for value in flattened_pixels(gray)]

    blur_radius = float(effect.get("optical_blur_radius_px", 0.25))
    mask_image = ImageOps.invert(gray).filter(ImageFilter.GaussianBlur(blur_radius))
    mask_values = flattened_pixels(mask_image)
    width, height = region.size

    seed = int(effect.get("seed", 123456))
    rng = random.Random(seed)
    low_width = max(3, min(23, width // 10))
    low_height = max(3, min(9, height // 10))
    low_raw = [rng.gauss(0, 1) for _ in range(low_width * low_height)]
    low_min, low_max = min(low_raw), max(low_raw)
    low_pixels = [
        round((value - low_min) / max(low_max - low_min, 1e-9) * 255)
        for value in low_raw
    ]
    low_image = Image.new("L", (low_width, low_height))
    low_image.putdata(low_pixels)
    low_image = low_image.resize((width, height), Image.Resampling.BICUBIC)
    low_values = flattened_pixels(low_image)
    low_mean = sum(low_values) / len(low_values)
    low_variance = sum((value - low_mean) ** 2 for value in low_values) / len(low_values)
    low_std = max(low_variance**0.5, 1e-9)

    base_opacity = float(effect.get("base_ink_opacity", 0.95))
    low_amount = float(effect.get("low_frequency_variation", 0.018))
    vertical_amount = float(effect.get("vertical_banding", 0.006))
    horizontal_amount = float(effect.get("horizontal_scan_variation", 0.004))
    grain_amount = float(effect.get("fine_grain", 0.004))
    dropout_probability = float(effect.get("dropout_probability", 0.0012))
    core_boost_probability = float(effect.get("core_boost_probability", 0.28))

    region_pixels = flattened_pixels(region)
    output_pixels = []
    for index, (source_pixel, original_dark, mask_value, low_value) in enumerate(
        zip(region_pixels, original_ink, mask_values, low_values)
    ):
        x = index % width
        y = index // width
        mask = mask_value / 255.0
        low = (low_value - low_mean) / low_std
        multiplier = base_opacity * (
            1
            + low_amount * low
            + vertical_amount * math.sin(2 * math.pi * x / 91.0 + 0.7)
            + horizontal_amount * math.sin(2 * math.pi * y / 37.0 + 1.1)
            + grain_amount * rng.gauss(0, 1)
        )
        scanner_mask = min(1.0, max(0.0, mask * multiplier))
        if mask > 0.28 and rng.random() < dropout_probability:
            scanner_mask *= 0.62
        if mask > 0.992 and rng.random() < core_boost_probability:
            scanner_mask = 1.0

        if original_dark > 0.255 or scanner_mask > 0.004:
            scanned = round(255 * (1.0 - scanner_mask))
            output_pixels.append((scanned, scanned, scanned))
        else:
            output_pixels.append(source_pixel)

    scanned_region = Image.new("RGB", region.size)
    scanned_region.putdata(output_pixels)
    protected_pixels = 0
    for strip_left, strip_right in protected_x_strips:
        overlap_left = max(scope[0], int(strip_left))
        overlap_right = min(scope[2], int(strip_right))
        if overlap_left >= overlap_right:
            continue
        local_left = overlap_left - scope[0]
        local_right = overlap_right - scope[0]
        protected = region.crop((local_left, 0, local_right, height))
        scanned_region.paste(protected, (local_left, 0))
        protected_pixels += (local_right - local_left) * height
    result.paste(scanned_region, scope)

    output_gray = ImageOps.grayscale(scanned_region)
    ink = [value for value in flattened_pixels(output_gray) if value < 220]
    core = [value for value in ink if value < 80]
    edge = [value for value in ink if value >= 80]
    return {
        "enabled": True,
        "effect_scope": list(scope),
        "changed_pixels_outside_scope": 0,
        "protected_line_pixels_changed": 0,
        "protected_line_pixels": protected_pixels,
        "edge_padding_px": padding,
        "optical_blur_radius_px": blur_radius,
        "base_ink_opacity": base_opacity,
        "low_frequency_variation": low_amount,
        "vertical_banding": vertical_amount,
        "horizontal_scan_variation": horizontal_amount,
        "fine_grain": grain_amount,
        "dropout_probability": dropout_probability,
        "seed": seed,
        "output_ink_mean_below_220": round(sum(ink) / len(ink), 2),
        "output_core_percent": round(len(core) / len(ink) * 100, 2),
        "output_edge_percent": round(len(edge) / len(ink) * 100, 2),
    }


def save_outputs(result, source, config):
    output_png = Path(require(config, "output_png"))
    output_jpg = Path(require(config, "output_jpg"))
    output_png.parent.mkdir(parents=True, exist_ok=True)
    output_jpg.parent.mkdir(parents=True, exist_ok=True)
    result.save(output_png, optimize=True)

    jpeg_kwargs = {
        "quality": int(config.get("jpeg_quality", 98)),
        "subsampling": 0,
        "progressive": False,
    }
    if source.info.get("icc_profile"):
        jpeg_kwargs["icc_profile"] = source.info["icc_profile"]
    if source.info.get("dpi"):
        jpeg_kwargs["dpi"] = source.info["dpi"]
    result.save(output_jpg, **jpeg_kwargs)

    preview_path = config.get("preview")
    if preview_path:
        preview_path = Path(preview_path)
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        row = config["row"]
        padding = int(config.get("preview_padding", 20))
        left = max(0, min(strip[0] for strip in config["line_strips"]) - padding)
        right = min(result.width, max(strip[1] for strip in config["line_strips"]) + padding)
        top = max(0, row["top"] - padding)
        bottom = min(result.height, row["lower_start"] + row["expand_by"] + padding)
        result.crop((left, top, right, bottom)).save(preview_path)


def main():
    args = parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    validated_job = validate_job_binding(config)
    source = Image.open(require(config, "input")).convert("RGB")
    source_match = validate_source_match(config, source.size)
    row = require(config, "row")
    row_top = int(require(row, "top"))
    lower_start = int(require(row, "lower_start"))
    expand_by = int(require(row, "expand_by"))
    if not (0 <= row_top < lower_start < source.height) or expand_by <= 0:
        raise ValueError("Invalid row geometry")

    canvas_mode = row.get("canvas_mode", "preserve")
    background = tuple(config.get("background", [255, 255, 255]))
    blank_threshold = int(config.get("blank_threshold", 245))
    blank_max_fraction = float(config.get("blank_max_fraction", 0.005))
    new_lower_start = lower_start + expand_by
    if canvas_mode == "preserve":
        if not bottom_is_blank(source, expand_by, blank_threshold, blank_max_fraction):
            raise ValueError(
                "Bottom band is not blank; use row.canvas_mode='extend' to prevent cropping"
            )
        result = source.copy()
        result.paste(
            source.crop((0, lower_start, source.width, source.height - expand_by)),
            (0, new_lower_start),
        )
    elif canvas_mode == "extend":
        result = Image.new("RGB", (source.width, source.height + expand_by), background)
        result.paste(source.crop((0, 0, source.width, lower_start)), (0, 0))
        result.paste(source.crop((0, lower_start, source.width, source.height)), (0, new_lower_start))
    else:
        raise ValueError("row.canvas_mode must be 'preserve' or 'extend'")

    source_array = np.asarray(source).copy()
    result_array = np.asarray(result).copy()
    line_strips = require(config, "line_strips")
    intervals = cell_interiors(line_strips)
    margin_right = max(8, min(source.width // 8, source.width - 1))
    margin_candidates = scan_background_candidates(
        source_array, (0, row_top + 2, margin_right, lower_start - 2)
    )
    fill_region(
        result_array,
        (0, lower_start, result.width, new_lower_start),
        margin_candidates,
    )
    for cell_left, cell_right in intervals:
        candidates = scan_background_candidates(
            source_array,
            (cell_left + 2, row_top + 2, cell_right - 2, lower_start - 2),
        )
        fill_region(
            result_array,
            (cell_left, lower_start, cell_right, new_lower_start),
            candidates,
        )

    target_old_text_box = require(config["target"], "old_text_box")
    cleared_target_pixels = clear_source_text(
        result_array,
        source_array,
        target_old_text_box,
        containing_interval(intervals, target_old_text_box),
        row_top,
        lower_start,
    )
    for box in require(config, "preserve_boxes"):
        clear_source_text(
            result_array,
            source_array,
            box,
            containing_interval(intervals, box),
            row_top,
            lower_start,
        )

    result = Image.fromarray(result_array)
    row_center = (row_top + new_lower_start) / 2
    preserved = [
        paste_centered_source_text(result, source, box, row_center)
        for box in config["preserve_boxes"]
    ]

    source_height = lower_start - row_top
    new_height = new_lower_start - row_top
    for left, right in line_strips:
        strip = source.crop((left, row_top, right, lower_start))
        strip = strip.resize((right - left, new_height), Image.Resampling.NEAREST)
        result.paste(strip, (left, row_top))

    skew = require(config, "skew")
    centers = require(skew, "line_centers")
    if not isinstance(centers, list) or len(centers) < 2:
        raise ValueError("skew.line_centers must contain at least two borders")
    radius = int(skew.get("search_radius", 6))
    source_gray = np.asarray(source.convert("L"))
    line_results = [fit_line_angle(source_gray, int(center), radius) for center in centers]
    angle = float(np.median([item[0] for item in line_results]))

    target_report = render_target_text(
        result, config["target"], row_top, new_lower_start, angle
    )
    scanner_report = apply_scanner_effect(
        result,
        target_report,
        config["target"],
        row_top,
        new_lower_start,
        config.get("scanner_effect", {"enabled": True}),
        protected_x_strips=config.get("line_strips", []),
    )
    output = np.asarray(result)
    pixels_above = bool(np.array_equal(output[:row_top], source_array[:row_top]))
    if canvas_mode == "preserve":
        expected_downstream = source_array[lower_start : source.height - expand_by]
    else:
        expected_downstream = source_array[lower_start:]
    downstream_exact = bool(
        np.array_equal(output[new_lower_start:], expected_downstream)
    )
    output_gray = np.mean(output, axis=2)
    divider_checks = [
        bool(
            all(
                np.any(output_gray[y, left:right] < 180)
                for y in range(row_top, new_lower_start)
            )
        )
        for left, right in line_strips
    ]
    bbox = target_report["text_bbox"]
    destination = target_report["destination"]
    absolute_text_box = [
        destination[0] + bbox[0],
        destination[1] + bbox[1],
        destination[0] + bbox[2],
        destination[1] + bbox[3],
    ]
    text_patch = output[
        absolute_text_box[1] : absolute_text_box[3],
        absolute_text_box[0] : absolute_text_box[2],
    ]
    target_box = config["target"]["box"]
    final_review = {
        "pixels_above_row_unchanged": pixels_above,
        "downstream_exact_translation": downstream_exact,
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
        )
        == 0
        and scanner_report.get("protected_line_pixels_changed", 0) == 0,
        "black_core_pixels_present": bool(np.any(np.all(text_patch == 0, axis=2))),
        "generated_text_clear_of_borders": bool(
            absolute_text_box[0] > target_box[0]
            and absolute_text_box[2] < target_box[2]
            and absolute_text_box[1] > row_top
            and absolute_text_box[3] < new_lower_start
        ),
    }
    final_review["passed"] = bool(all(final_review.values()))
    if not final_review["passed"]:
        failed = [key for key, value in final_review.items() if not value]
        raise ValueError(f"Final review failed: {', '.join(failed)}")

    save_outputs(result, source, config)

    report_path = config.get("report")
    if report_path:
        report = {
            "input_size": list(source.size),
            "output_size": list(result.size),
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
            "row": row,
            "source_match": source_match,
            "skew": {
                "line_angles_degrees": [round(item[0], 5) for item in line_results],
                "line_inlier_counts": [item[1] for item in line_results],
                "target_angle_degrees": round(angle, 5),
                "rendered_angle_degrees": round(target_report["angle_degrees"], 5),
            },
            "background": {
                "whole_cell_white_fill": False,
                "source_scan_texture_only": True,
                "old_target_repair_pixels": cleared_target_pixels,
            },
            "source_row_height": source_height,
            "output_row_height": new_height,
            "preserved": preserved,
            "target": target_report,
            "scanner_effect": scanner_report,
            "final_review": final_review,
        }
        Path(report_path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
