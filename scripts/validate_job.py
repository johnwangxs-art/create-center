#!/usr/bin/env python3
"""Bind confirmed evidence to edit geometry before any output file is opened."""

import argparse
import json
from pathlib import Path

from job_evidence import build_validated_job


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--confirmation-manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    return parser.parse_args()


def main():
    args = parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    validated = build_validated_job(config, args.confirmation_manifest)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(validated, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(validated, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
