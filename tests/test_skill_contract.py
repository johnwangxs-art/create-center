import json
import ast
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]


class SkillContractTest(unittest.TestCase):
    def test_fromarray_calls_do_not_use_deprecated_mode_argument(self):
        for path in (SKILL_ROOT / "scripts").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr == "fromarray":
                    self.assertEqual(
                        len(node.args),
                        1,
                        f"{path.name}:{node.lineno} passes deprecated fromarray mode",
                    )

    def test_skill_declares_fixed_command_order_and_stop_gates(self):
        text = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
        commands = [
            "check_requirements.py",
            "prepare_job.py",
            "confirm_job.py",
            "validate_job.py",
            "edit_table_row.py",
        ]
        positions = [text.index(command) for command in commands]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("needs_confirmation", text)
        self.assertIn("Unvalidated legacy config", text)
        self.assertIn('final_review.passed == true', text)
        self.assertIn("API models may propose coordinates but cannot self-confirm", text)

    def test_examples_require_evidence_confirmation_validation_and_skew(self):
        for name in ("example-config.json", "example-stamp-config.json"):
            config = json.loads((SKILL_ROOT / "scripts" / name).read_text())
            self.assertIn("confirmation_manifest", config, name)
            self.assertIn("validated_job", config, name)
            self.assertEqual(
                config["target"]["old_text_box"], config["source_match"]["box"], name
            )
            self.assertGreaterEqual(len(config["skew"]["line_centers"]), 2, name)

    def test_cross_platform_workflow_scripts_exist(self):
        for name in (
            "prepare_job.py",
            "confirm_job.py",
            "validate_job.py",
            "example-ocr.json",
        ):
            self.assertTrue((SKILL_ROOT / "scripts" / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
