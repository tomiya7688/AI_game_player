"""core-ipc/v1のschemaが、Rust codecと共有する正例・負例と一致することを確認する。"""

import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "core_ipc_v1.schema.json"
FIXTURES = ROOT / "core" / "rust" / "tests" / "fixtures"
HAS_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None


# {
#   "責務": {"_bodies": "fixtureの本文を1行ずつJSONとして読む"},
#   "処理": ["jsonlを行に分けて復号する"],
#   "引数": {"name": "fixtureのファイル名"},
#   "戻り値": {"bodies": "本文の一覧"}
# }
def _bodies(name: str) -> list[dict[str, object]]:
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


# {
#   "責務": {"CoreIpcSchemaTest": "schemaと共有fixtureの一致を確認する"},
#   "フィールド": {}
# }
@unittest.skipUnless(HAS_JSONSCHEMA, "jsonschema is a development dependency")
class CoreIpcSchemaTest(unittest.TestCase):
    # {
    #   "責務": {"setUp": "schemaを検証して読み込む"},
    #   "処理": ["メタschemaで検査する", "validatorを作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        from jsonschema import Draft202012Validator

        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        self.validator = Draft202012Validator(schema)

    def test_golden_covers_every_type_and_is_valid(self) -> None:
        bodies = _bodies("core_ipc_v1_golden.jsonl")
        for body in bodies:
            self.assertEqual([], list(self.validator.iter_errors(body)), body["type"])
        self.assertEqual(
            set(self.validator.schema["properties"]["type"]["enum"]),
            {body["type"] for body in bodies},
        )

    def test_invalid_fixtures_are_rejected(self) -> None:
        for body in _bodies("core_ipc_v1_invalid.jsonl"):
            self.assertFalse(self.validator.is_valid(body), body)


if __name__ == "__main__":
    unittest.main()
