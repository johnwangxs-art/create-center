#!/usr/bin/env python3
"""Shared deterministic pixel primitives for both table-row edit routes."""

import math

import numpy as np
from PIL import Image


def fit_line_angle(gray, center, radius):
    xs = np.arange(gray.shape[1])
    band = gray[center - radius : center + radius + 1]
    offsets = np.argmin(band, axis=0)
    values = band[offsets, xs]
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


def cell_interiors(line_strips):
    strips = sorted((int(left), int(right)) for left, right in line_strips)
    return [(strips[i][1], strips[i + 1][0]) for i in range(len(strips) - 1)]


def containing_interval(intervals, box):
    left, _top, right, _bottom = box
    for cell_left, cell_right in intervals:
        if cell_left <= left and right <= cell_right:
            return cell_left, cell_right
    raise ValueError(f"No table cell contains text box {box}")


def clear_source_text(result, source, box, cell, row_top, lower_start):
    left, top, _right, _bottom = box
    mask = source_text_mask(source, box)
    cell_left, cell_right = cell
    candidates = scan_background_candidates(
        source, (cell_left + 2, row_top + 2, cell_right - 2, lower_start - 2)
    )
    ys, xs = np.where(mask)
    source_y = ys + top
    indices = ((xs + left) * 131 + source_y * 17) % len(candidates)
    result[source_y, xs + left] = candidates[indices]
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
