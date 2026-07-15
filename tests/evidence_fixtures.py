import json
import sys
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from job_evidence import build_validated_job, prepare_evidence, sha256_file


def attach_validated_job(config, directory, name="job"):
    directory = Path(directory)
    source_box = list(config["source_match"]["box"])
    config["target"].setdefault("old_text_box", source_box)
    evidence_dir = directory / f"{name}-evidence"
    evidence = prepare_evidence(
        config["input"],
        config["source_match"]["original_text"],
        source_box,
        evidence_dir,
    )
    evidence_path = evidence_dir / "evidence-manifest.json"
    confirmation_path = directory / f"{name}-confirmation.json"
    confirmation = {
        "schema": "editing-table-image-text/confirmation/v2",
        "status": "confirmed",
        "evidence_manifest": str(evidence_path.resolve()),
        "evidence_sha256": sha256_file(evidence_path),
        "input": evidence["input"],
        "source_sha256": evidence["source_sha256"],
        "crop_sha256": evidence["crop_sha256"],
        "original_text": evidence["original_text"],
        "matched_text": evidence["original_text"],
        "match_count": 1,
        "box": source_box,
        "confirmation_mode": "external_visual_confirmation",
        "provider": "unit-test",
        "external_confirmation_id": name,
    }
    confirmation_path.write_text(
        json.dumps(confirmation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    config["confirmation_manifest"] = str(confirmation_path)
    validated_path = directory / f"{name}-validated.json"
    config["validated_job"] = str(validated_path)
    validated = build_validated_job(config, confirmation_path)
    validated_path.write_text(
        json.dumps(validated, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return config
