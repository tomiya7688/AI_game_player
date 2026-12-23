"""Issue Form・PR Template・実装Packet記入手順の欄と参照関係を検査する試験です。

設計: doc/design/issue-575-readiness-templates.md
YAML解析の依存を増やさないため、標準ライブラリだけで standard.yml の構造を読みます。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISSUE_FORM = ROOT / ".github" / "ISSUE_TEMPLATE" / "standard.yml"
PR_TEMPLATE = ROOT / ".github" / "pull_request_template.md"
WORKFLOW = ROOT / "doc" / "ワークフロー" / "ワークフロー.md"
GUIDE = ROOT / "doc" / "contributor" / "implementation_readiness.md"

# 実装Packetの9欄（Issue Formの id と、記入規則の名前）。順序も固定する。
PACKET_FIELDS = (
    "deliverable",
    "source_of_truth",
    "target_paths",
    "inputs_outputs",
    "chosen_method",
    "dependencies",
    "fixtures",
    "budgets_security",
    "acceptance_deferred",
)
# spec_status の選択肢と、初期値の添字（0始まり）。
SPEC_STATUS_OPTIONS = ["READY", "DESIGN_NEEDED", "RESEARCH", "BLOCKED"]
SPEC_STATUS_DEFAULT_INDEX = 1
# 既存のIssue Form欄。今回の変更で消してはいけない。
EXISTING_FORM_IDS = (
    "issue_type",
    "summary",
    "background",
    "goal",
    "scope",
    "out_of_scope",
    "design",
    "completion",
    "dependencies",
    "notes",
)
# PR Templateの既存節。今回の変更で消してはいけない。
EXISTING_PR_HEADINGS = (
    "Summary",
    "Validation",
    "Acceptance criteria (close check)",
    "Documentation consistency",
    "Self-review",
    "Local light review",
    "AI review (CodeRabbit / GitHub Copilot)",
    "Regression coverage (bug fixes)",
)
# Method Fidelity表の列数と、到達段階の5種。
METHOD_FIDELITY_COLUMNS = 7
METHOD_FIDELITY_STAGES = (
    "Implemented",
    "required-deferred",
    "optional-unverified",
    "explicit-out-of-scope",
    "superseded",
)
GUIDE_ANCHOR = '<a id="implementation-readiness"></a>'
WORKFLOW_LINK = "../contributor/implementation_readiness.md#implementation-readiness"

_BLOCK_START = re.compile(r"^  - type: (\S+)\s*$")
_ID = re.compile(r"^    id: (\S+)\s*$")
_REQUIRED = re.compile(r"^      required: (true|false)\s*$")
_DEFAULT = re.compile(r"^      default: (\d+)\s*$")
_OPTIONS_START = re.compile(r"^      options:\s*$")
_OPTION = re.compile(r"^        - (.+?)\s*$")


# {"責務":"Issue Formの入力欄を、type・id・必須・選択肢・初期値の一覧にする",
#  "処理":["body配下の '  - type:' 行で欄を区切る","id・required・options・defaultを行単位で読む","markdownの説明欄も含めて返す"],
#  "引数":{"text":"standard.yml の全文"},
#  "戻り値":{"fields":"欄ごとの辞書の一覧"}}
def parse_form_fields(text):
    fields = []
    current = None
    in_options = False
    for line in text.splitlines():
        start = _BLOCK_START.match(line)
        if start:
            current = {
                "type": start.group(1),
                "id": None,
                "required": False,
                "options": [],
                "default": None,
            }
            fields.append(current)
            in_options = False
            continue
        if current is None:
            continue
        if _OPTIONS_START.match(line):
            in_options = True
            continue
        option = _OPTION.match(line)
        if in_options and option:
            current["options"].append(option.group(1))
            continue
        in_options = False
        ident = _ID.match(line)
        if ident:
            current["id"] = ident.group(1)
            continue
        required = _REQUIRED.match(line)
        if required:
            current["required"] = required.group(1) == "true"
            continue
        default = _DEFAULT.match(line)
        if default:
            current["default"] = int(default.group(1))
    return fields


# {"責務":"Markdownの見出し（## で始まる行）の名前を、出現順に返す",
#  "処理":["行頭の '## ' を見る","見出し名の前後の空白を除く"],
#  "引数":{"text":"Markdown全文"},
#  "戻り値":{"headings":"見出し名の一覧"}}
def level_two_headings(text):
    return [line[3:].strip() for line in text.splitlines() if line.startswith("## ")]


# {"責務":"Issue Formの spec_status と実装Packet9欄を検査する","フィールド":{"cls.text":"standard.yml の全文","cls.fields":"欄の一覧","cls.by_id":"id から欄を引く辞書"}}
class ImplementationReadinessFormTests(unittest.TestCase):
    """Issue Formの spec_status と実装Packet9欄を検査します。"""

    @classmethod
    # {"責務":"テスト対象ファイルを読み、欄の一覧や文書の内容を準備する","処理":["ファイルを読み込む","必要な値を解析して属性に保存する"],"引数":{"cls":"テストクラス"},"戻り値":[]}
    def setUpClass(cls):
        cls.text = ISSUE_FORM.read_text(encoding="utf-8")
        cls.fields = parse_form_fields(cls.text)
        cls.by_id = {field["id"]: field for field in cls.fields if field["id"]}

    def test_spec_status_is_required_dropdown_with_states_and_default(self):
        field = self.by_id["spec_status"]
        self.assertEqual(field["type"], "dropdown")
        self.assertTrue(field["required"])
        self.assertEqual(field["options"], SPEC_STATUS_OPTIONS)
        self.assertEqual(field["default"], SPEC_STATUS_DEFAULT_INDEX)
        self.assertEqual(field["options"][field["default"]], "DESIGN_NEEDED")

    def test_packet_fields_are_required_textareas_in_order(self):
        packet_ids = [
            field["id"]
            for field in self.fields
            if field["id"] and field["id"].startswith("packet_")
        ]
        self.assertEqual(packet_ids, [f"packet_{name}" for name in PACKET_FIELDS])
        for name in PACKET_FIELDS:
            field = self.by_id[f"packet_{name}"]
            self.assertEqual(field["type"], "textarea", name)
            self.assertTrue(field["required"], name)

    def test_form_ids_are_unique_and_existing_fields_are_kept(self):
        ids = [field["id"] for field in self.fields if field["id"]]
        self.assertEqual(len(ids), len(set(ids)), "Issue Formの欄idが重複しています")
        for existing in EXISTING_FORM_IDS:
            self.assertIn(existing, ids)

    def test_markdown_packet_header_precedes_packet_fields(self):
        self.assertIn("## 実装Packet（9欄）", self.text)
        self.assertLess(
            self.text.index("## 実装Packet（9欄）"),
            self.text.index("id: packet_deliverable"),
        )


# {"責務":"PR Templateの既存節とMethod Fidelity表を検査する","フィールド":{"cls.text":"pull_request_template.md の全文"}}
class PullRequestTemplateTests(unittest.TestCase):
    """PR Templateの既存節とMethod Fidelity表を検査します。"""

    @classmethod
    # {"責務":"テスト対象ファイルを読み、欄の一覧や文書の内容を準備する","処理":["ファイルを読み込む","必要な値を解析して属性に保存する"],"引数":{"cls":"テストクラス"},"戻り値":[]}
    def setUpClass(cls):
        cls.text = PR_TEMPLATE.read_text(encoding="utf-8")

    def test_existing_sections_are_kept(self):
        headings = level_two_headings(self.text)
        for heading in EXISTING_PR_HEADINGS:
            self.assertIn(heading, headings)

    def test_method_fidelity_section_has_table_with_seven_columns(self):
        headings = level_two_headings(self.text)
        self.assertIn("Method Fidelity", headings)
        section = self.text.split("## Method Fidelity", 1)[1]
        section = section.split("\n## ", 1)[0]
        header = next(
            line for line in section.splitlines() if line.startswith("| 要件ID")
        )
        self.assertEqual(header.count("|") - 1, METHOD_FIDELITY_COLUMNS)
        for stage in METHOD_FIDELITY_STAGES:
            self.assertIn(stage, section)

    def test_method_fidelity_is_after_acceptance_criteria(self):
        self.assertLess(
            self.text.index("## Acceptance criteria (close check)"),
            self.text.index("## Method Fidelity"),
        )


# {"責務":"記入手順の文書、目次からの参照、記入例を検査する","フィールド":{"cls.guide":"実装準備の記入手順の全文","cls.workflow":"ワークフロー文書の全文"}}
class ReadinessGuideTests(unittest.TestCase):
    """記入手順の文書、目次からの参照、記入例を検査します。"""

    @classmethod
    # {"責務":"テスト対象ファイルを読み、欄の一覧や文書の内容を準備する","処理":["ファイルを読み込む","必要な値を解析して属性に保存する"],"引数":{"cls":"テストクラス"},"戻り値":[]}
    def setUpClass(cls):
        cls.guide = GUIDE.read_text(encoding="utf-8")
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_workflow_links_to_guide_anchor_that_exists(self):
        self.assertIn(WORKFLOW_LINK, self.workflow)
        self.assertIn(GUIDE_ANCHOR, self.guide)
        target = (WORKFLOW.parent / WORKFLOW_LINK.split("#", 1)[0]).resolve()
        self.assertEqual(target, GUIDE.resolve())
        self.assertTrue(target.is_file())

    def test_guide_has_ready_and_design_needed_examples(self):
        headings = level_two_headings(self.guide)
        ready = [h for h in headings if h.startswith("記入例1") and "READY" in h]
        design = [
            h for h in headings if h.startswith("記入例2") and "DESIGN_NEEDED" in h
        ]
        self.assertEqual(len(ready), 1)
        self.assertEqual(len(design), 1)

    def test_guide_names_every_packet_field(self):
        for name in PACKET_FIELDS:
            self.assertIn(f"`{name}`", self.guide, name)

    def test_guide_lists_every_spec_status_value(self):
        for value in SPEC_STATUS_OPTIONS:
            self.assertIn(f"`{value}`", self.guide)


if __name__ == "__main__":
    unittest.main()
