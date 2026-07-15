#!/usr/bin/env python3
"""Portable, non-editing evidence generation for a proposed source-text match."""

import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


EVIDENCE_SCHEMA = "editing-table-image-text/evidence/v2"
CONFIRMATION_SCHEMA = "editing-table-image-text/confirmation/v2"
VALIDATED_JOB_SCHEMA = "editing-table-image-text/validated-job/v2"


def sha256_file(path):
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_box(box, image_size, field_name="box"):
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise ValueError(f"{field_name} must contain four coordinates")
    if not all(isinstance(value, int) for value in box):
        raise ValueError(f"{field_name} coordinates must be integers")
    left, top, right, bottom = box
    width, height = image_size
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError(f"{field_name} lies outside the source image")
    return left, top, right, bottom


def sha256_pixels(image, box):
    validated = validate_box(box, image.size)
    crop = image.convert("RGB").crop(validated)
    return hashlib.sha256(crop.tobytes()).hexdigest()


def detect_border_contact(
    gray,
    box,
    margin=2,
    extension=8,
    dark_threshold=150,
    occupancy=0.65,
):
    """Detect a long dark rule that touches a proposed text box and continues outside it."""
    array = np.asarray(gray)
    height, width = array.shape
    left, top, right, bottom = box
    y0, y1 = max(0, top - extension), min(height, bottom + extension)
    x0, x1 = max(0, left - extension), min(width, right + extension)

    def continues_vertically(column):
        values = array[y0:y1, column] < dark_threshold
        if values.mean() < occupancy:
            return False
        before = bool(array[top - 1, column] < dark_threshold) if top > 0 else False
        after = bool(array[bottom, column] < dark_threshold) if bottom < height else False
        return bool(before or after)

    def continues_horizontally(row):
        values = array[row, x0:x1] < dark_threshold
        if values.mean() < occupancy:
            return False
        before = bool(array[row, left - 1] < dark_threshold) if left > 0 else False
        after = bool(array[row, right] < dark_threshold) if right < width else False
        return bool(before or after)

    vertical_candidates = range(left, min(right, left + margin + 1))
    vertical_candidates = list(vertical_candidates) + list(
        range(max(left, right - margin - 1), right)
    )
    horizontal_candidates = range(top, min(bottom, top + margin + 1))
    horizontal_candidates = list(horizontal_candidates) + list(
        range(max(top, bottom - margin - 1), bottom)
    )
    return any(continues_vertically(x) for x in vertical_candidates) or any(
        continues_horizontally(y) for y in horizontal_candidates
    )


def create_context_preview(image, box, path, padding=48):
    left, top, right, bottom = box
    context_box = (
        max(0, left - padding),
        max(0, top - padding),
        min(image.width, right + padding),
        min(image.height, bottom + padding),
    )
    preview = image.crop(context_box).convert("RGB")
    draw = ImageDraw.Draw(preview)
    draw.rectangle(
        (
            left - context_box[0],
            top - context_box[1],
            right - context_box[0] - 1,
            bottom - context_box[1] - 1,
        ),
        outline=(255, 0, 0),
        width=2,
    )
    preview.save(path)
    return list(context_box)


def create_zoom_preview(image, box, path, scale=4):
    crop = image.crop(box).convert("RGB")
    crop.resize(
        (crop.width * scale, crop.height * scale),
        Image.Resampling.NEAREST,
    ).save(path)


def create_coordinate_overlay(image, box, path, grid=100):
    overlay = image.convert("RGB").copy()
    draw = ImageDraw.Draw(overlay)
    for x in range(0, overlay.width, grid):
        draw.line((x, 0, x, overlay.height - 1), fill=(0, 120, 255), width=1)
        draw.text((x + 2, 2), str(x), fill=(0, 80, 220))
    for y in range(0, overlay.height, grid):
        draw.line((0, y, overlay.width - 1, y), fill=(0, 120, 255), width=1)
        draw.text((2, y + 2), str(y), fill=(0, 80, 220))
    left, top, right, bottom = box
    draw.rectangle((left, top, right - 1, bottom - 1), outline=(255, 0, 0), width=4)
    overlay.save(path)


def prepare_evidence(source_path, original_text, box, output_dir):
    source_path = Path(source_path).resolve()
    output_dir = Path(output_dir).resolve()
    if not source_path.is_file():
        raise ValueError(f"Input image does not exist: {source_path}")
    if not isinstance(original_text, str) or not original_text:
        raise ValueError("original_text must be a non-empty string")

    output_dir.mkdir(parents=True, exist_ok=True)
    image = Image.open(source_path).convert("RGB")
    box = list(validate_box(list(box), image.size, "source_match.box"))
    if detect_border_contact(image.convert("L"), box):
        raise ValueError("source_match.box appears to touch a table border")

    context_path = output_dir / "source-match-context.png"
    zoom_path = output_dir / "source-match-zoom-4x.png"
    overlay_path = output_dir / "source-coordinate-overlay.png"
    context_box = create_context_preview(image, box, context_path)
    create_zoom_preview(image, box, zoom_path)
    create_coordinate_overlay(image, box, overlay_path)

    manifest = {
        "schema": EVIDENCE_SCHEMA,
        "status": "needs_confirmation",
        "input": str(source_path),
        "source_sha256": sha256_file(source_path),
        "input_size": list(image.size),
        "input_mode": "RGB",
        "original_text": original_text,
        "source_match": {"box": box},
        "crop_sha256": sha256_pixels(image, box),
        "context_box": context_box,
        "context_preview": str(context_path),
        "zoom_preview": str(zoom_path),
        "coordinate_overlay": str(overlay_path),
    }
    manifest_path = output_dir / "evidence-manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def canonical_sha256(value):
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def box_contains(outer, inner):
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and inner[2] <= outer[2]
        and inner[3] <= outer[3]
    )


def load_confirmation(path):
    path = Path(path).resolve()
    confirmation = json.loads(path.read_text(encoding="utf-8"))
    if confirmation.get("schema") != CONFIRMATION_SCHEMA:
        raise ValueError("Unsupported confirmation manifest schema")
    if confirmation.get("status") != "confirmed":
        raise ValueError("Source match is not confirmed")
    if confirmation.get("confirmation_mode") not in {
        "exact_ocr",
        "external_visual_confirmation",
        "user_visual_confirmation",
    }:
        raise ValueError("Unsupported source-match confirmation mode")
    if confirmation.get("matched_text") != confirmation.get("original_text"):
        raise ValueError("Confirmed matched_text must exactly equal original_text")
    if confirmation.get("match_count") != 1:
        raise ValueError("Confirmation must contain exactly one full-text match")

    evidence_path = Path(confirmation["evidence_manifest"]).resolve()
    if sha256_file(evidence_path) != confirmation.get("evidence_sha256"):
        raise ValueError("Evidence manifest hash no longer matches confirmation")
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    if evidence.get("schema") != EVIDENCE_SCHEMA:
        raise ValueError("Unsupported evidence manifest schema")
    if evidence.get("source_sha256") != confirmation.get("source_sha256"):
        raise ValueError("Confirmation source hash differs from evidence")
    if evidence.get("crop_sha256") != confirmation.get("crop_sha256"):
        raise ValueError("Confirmation crop hash differs from evidence")
    if evidence.get("original_text") != confirmation.get("original_text"):
        raise ValueError("Confirmation text differs from evidence")
    if evidence.get("source_match", {}).get("box") != confirmation.get("box"):
        raise ValueError("Confirmation box differs from evidence")
    return path, confirmation, evidence_path, evidence


def validate_job_geometry(config, image_size, confirmation):
    source_match = config.get("source_match")
    if not isinstance(source_match, dict):
        raise ValueError("Missing source_match")
    if source_match.get("original_text") != confirmation["original_text"]:
        raise ValueError("Config original_text differs from confirmation")
    if source_match.get("matched_text") != confirmation["matched_text"]:
        raise ValueError("Config matched_text differs from confirmation")
    if source_match.get("match_count") != 1:
        raise ValueError("Config source_match.match_count must be 1")
    source_box = list(
        validate_box(source_match.get("box"), image_size, "source_match.box")
    )
    if source_box != confirmation["box"]:
        raise ValueError("Config source_match.box differs from confirmation")

    row = config.get("row")
    target = config.get("target")
    if not isinstance(row, dict) or not isinstance(target, dict):
        raise ValueError("Missing row or target configuration")
    target_box = list(validate_box(target.get("box"), image_size, "target.box"))
    old_text_box = target.get("old_text_box")
    if old_text_box != source_box:
        raise ValueError("target.old_text_box must exactly equal source_match.box")
    if not box_contains(target_box, source_box):
        raise ValueError("source_match.box must be contained by target.box")
    row_top = int(row.get("top", -1))
    lower_start = int(row.get("lower_start", -1))
    if not (0 <= row_top < lower_start <= image_size[1]):
        raise ValueError("Invalid row geometry")
    if not (row_top <= source_box[1] and source_box[3] <= lower_start):
        raise ValueError("source_match.box is outside the configured row")
    if not (row_top <= target_box[1] and target_box[3] <= lower_start):
        raise ValueError("target.box is outside the configured source row")
    if int(row.get("expand_by", 0)) <= 0:
        raise ValueError("row.expand_by must be positive")

    for index, box in enumerate(config.get("preserve_boxes", [])):
        validate_box(box, image_size, f"preserve_boxes[{index}]")
    width, _height = image_size
    for index, strip in enumerate(config.get("line_strips", [])):
        if (
            not isinstance(strip, list)
            or len(strip) != 2
            or not all(isinstance(value, int) for value in strip)
            or not (0 <= strip[0] < strip[1] <= width)
        ):
            raise ValueError(f"Invalid line_strips[{index}]")
    for index, cell in enumerate(config.get("cells", [])):
        if (
            not isinstance(cell, list)
            or len(cell) != 2
            or not all(isinstance(value, int) for value in cell)
            or not (0 <= cell[0] < cell[1] <= width)
        ):
            raise ValueError(f"Invalid cells[{index}]")

    input_path = Path(config["input"]).resolve()
    for key in ("output_png", "output_jpg", "preview", "report"):
        if config.get(key) and Path(config[key]).resolve() == input_path:
            raise ValueError(f"{key} must not overwrite the input image")

    route = "stamp_inclusive" if "stamp_region" in config else "standard"
    if route == "stamp_inclusive" and not config.get("cells"):
        raise ValueError("Stamp-inclusive jobs require cells")
    return source_box, route


def job_binding(config, source_sha256, crop_sha256, route):
    return {
        "input": str(Path(config["input"]).resolve()),
        "source_sha256": source_sha256,
        "crop_sha256": crop_sha256,
        "source_match": config["source_match"],
        "row": config["row"],
        "target": config["target"],
        "route": route,
    }


def build_validated_job(config, confirmation_path):
    confirmation_path, confirmation, evidence_path, evidence = load_confirmation(
        confirmation_path
    )
    source_path = Path(config["input"]).resolve()
    if source_path != Path(confirmation["input"]).resolve():
        raise ValueError("Config input differs from confirmed evidence input")
    source_hash = sha256_file(source_path)
    if source_hash != confirmation["source_sha256"]:
        raise ValueError("Source image hash no longer matches confirmation")
    with Image.open(source_path) as image:
        image = image.convert("RGB")
        source_box, route = validate_job_geometry(config, image.size, confirmation)
        crop_hash = sha256_pixels(image, source_box)
    if crop_hash != confirmation["crop_sha256"]:
        raise ValueError("Source crop hash no longer matches confirmation")

    binding = job_binding(config, source_hash, crop_hash, route)
    return {
        "schema": VALIDATED_JOB_SCHEMA,
        "status": "validated",
        "input": str(source_path),
        "source_sha256": source_hash,
        "crop_sha256": crop_hash,
        "source_match": config["source_match"],
        "route": route,
        "evidence_manifest": str(evidence_path),
        "evidence_sha256": sha256_file(evidence_path),
        "confirmation_manifest": str(confirmation_path),
        "confirmation_sha256": sha256_file(confirmation_path),
        "confirmation_mode": confirmation["confirmation_mode"],
        "job_digest": canonical_sha256(binding),
    }


def validate_job_binding(config):
    validated_path = config.get("validated_job")
    if not validated_path:
        raise ValueError(
            "Unvalidated legacy config: run prepare_job.py, confirm_job.py, "
            "and validate_job.py first"
        )
    validated_path = Path(validated_path).resolve()
    validated = json.loads(validated_path.read_text(encoding="utf-8"))
    if validated.get("schema") != VALIDATED_JOB_SCHEMA:
        raise ValueError("Unsupported validated-job schema")
    if validated.get("status") != "validated":
        raise ValueError("Job status is not validated")

    source_path = Path(config["input"]).resolve()
    source_hash = sha256_file(source_path)
    if source_hash != validated.get("source_sha256"):
        raise ValueError("Source image hash no longer matches validated job")
    with Image.open(source_path) as image:
        image = image.convert("RGB")
        source_box = config.get("source_match", {}).get("box")
        crop_hash = sha256_pixels(image, source_box)
        _source_box, route = validate_job_geometry(
            config,
            image.size,
            {
                "original_text": validated["source_match"]["original_text"],
                "matched_text": validated["source_match"]["matched_text"],
                "box": validated["source_match"]["box"],
            },
        )
    if crop_hash != validated.get("crop_sha256"):
        raise ValueError("Source crop hash no longer matches validated job")
    binding = job_binding(config, source_hash, crop_hash, route)
    if canonical_sha256(binding) != validated.get("job_digest"):
        raise ValueError("Config geometry or text differs from validated job")
    return validated
