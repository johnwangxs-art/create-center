#!/usr/bin/env python3
"""Generate immutable source-match evidence without editing the source image."""

import argparse
import json
from pathlib import Path

from job_evidence import prepare_evidence


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--original-text", required=True)
    parser.add_argument("--box", required=True, nargs=4, type=int, metavar=("L", "T", "R", "B"))
    parser.add_argument("--output-dir", required=True, type=Path)
    return parser.parse_args()


def main():
    args = parse_args()
    manifest = prepare_evidence(
        args.input,
        args.original_text,
        list(args.box),
        args.output_dir,
    )
    print(
        json.dumps(
            {
                "status": manifest["status"],
                "evidence_manifest": str(
                    (args.output_dir / "evidence-manifest.json").resolve()
                ),
                "context_preview": manifest["context_preview"],
                "zoom_preview": manifest["zoom_preview"],
                "coordinate_overlay": manifest["coordinate_overlay"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
