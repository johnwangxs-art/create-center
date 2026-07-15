#!/usr/bin/env python3
"""Confirm source-match evidence with exact OCR or an explicit external decision."""

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

from job_evidence import EVIDENCE_SCHEMA, sha256_file, sha256_pixels


CONFIRMATION_SCHEMA = "editing-table-image-text/confirmation/v2"


def normalize_ocr_text(value):
    if not isinstance(value, str):
        return ""
    return value.replace("\r", "").replace("\n", "")


def box_inside(inner, outer):
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and inner[2] <= outer[2]
        and inner[3] <= outer[3]
    )


def load_verified_evidence(path):
    path = Path(path).resolve()
    evidence = json.loads(path.read_text(encoding="utf-8"))
    if evidence.get("schema") != EVIDENCE_SCHEMA:
        raise ValueError("Unsupported evidence manifest schema")
    source = Path(evidence["input"])
    if sha256_file(source) != evidence.get("source_sha256"):
        raise ValueError("Source image hash no longer matches evidence")
    with Image.open(source) as image:
        if sha256_pixels(image, evidence["source_match"]["box"]) != evidence.get(
            "crop_sha256"
        ):
            raise ValueError("Source crop hash no longer matches evidence")
    return path, evidence


def exact_ocr_decision(evidence, ocr):
    original = evidence["original_text"]
    observations = ocr.get("observations")
    if not isinstance(observations, list):
        raise ValueError("OCR JSON must contain an observations list")

    exact = [
        item
        for item in observations
        if normalize_ocr_text(item.get("text")) == original
    ]
    if len(exact) > 1:
        raise ValueError("OCR found multiple exact full-text matches")
    evidence_box = evidence["source_match"]["box"]
    if len(exact) == 1:
        observed_box = exact[0].get("box")
        if not isinstance(observed_box, list) or len(observed_box) != 4:
            raise ValueError("Exact OCR observation is missing a pixel box")
        if not box_inside(observed_box, evidence_box):
            raise ValueError("Exact OCR match lies outside the evidence box")
        return "confirmed", original, 1

    contained = []
    for item in observations:
        box = item.get("box")
        if isinstance(box, list) and len(box) == 4 and box_inside(box, evidence_box):
            contained.append(item)
    contained.sort(key=lambda item: (item["box"][1], item["box"][0]))
    joined = "".join(normalize_ocr_text(item.get("text")) for item in contained)
    if joined == original and contained:
        return "confirmed", original, 1
    return "needs_confirmation", None, 0


def build_confirmation(
    evidence_path,
    evidence,
    confirmation_mode,
    status,
    matched_text,
    match_count,
    provider=None,
    external_confirmation_id=None,
):
    return {
        "schema": CONFIRMATION_SCHEMA,
        "status": status,
        "evidence_manifest": str(evidence_path),
        "evidence_sha256": sha256_file(evidence_path),
        "input": evidence["input"],
        "source_sha256": evidence["source_sha256"],
        "crop_sha256": evidence["crop_sha256"],
        "original_text": evidence["original_text"],
        "matched_text": matched_text,
        "match_count": match_count,
        "box": evidence["source_match"]["box"],
        "confirmation_mode": confirmation_mode,
        "provider": provider,
        "external_confirmation_id": external_confirmation_id,
    }


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-manifest", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--ocr-json", type=Path)
    group.add_argument("--external-confirmation-id")
    parser.add_argument("--output", required=True, type=Path)
    return parser.parse_args()


def main():
    args = parse_args()
    evidence_path, evidence = load_verified_evidence(args.evidence_manifest)
    if args.ocr_json:
        ocr = json.loads(args.ocr_json.read_text(encoding="utf-8"))
        status, matched_text, match_count = exact_ocr_decision(evidence, ocr)
        confirmation = build_confirmation(
            evidence_path,
            evidence,
            "exact_ocr",
            status,
            matched_text,
            match_count,
            provider=ocr.get("provider", "external"),
        )
    else:
        confirmation = build_confirmation(
            evidence_path,
            evidence,
            "external_visual_confirmation",
            "confirmed",
            evidence["original_text"],
            1,
            external_confirmation_id=args.external_confirmation_id,
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(confirmation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(confirmation, ensure_ascii=False, indent=2))
    if confirmation["status"] != "confirmed":
        sys.exit(2)


if __name__ == "__main__":
    main()
