from pathlib import Path
import unittest

# Issue #1166: 両 workflow が eng 確認スクリプトを choco install の直後に呼ぶことを確かめる。
SCRIPT = Path("tools/ci/ensure_tesseract_eng.ps1")
WORKFLOWS = (
    Path(".github/workflows/language-ci.yml"),
    Path(".github/workflows/windows-long-comparison.yml"),
)
CALL = "./tools/ci/ensure_tesseract_eng.ps1 -OcrPath $ocr"


# {
#   "責務": {"TesseractEngCheckWorkflowTests": "eng確認スクリプトの存在と、両workflowでの呼出し位置を検証する"},
#   "フィールド": {}
# }
class TesseractEngCheckWorkflowTests(unittest.TestCase):
    # {
    #   "責務": {"test_script_exists_and_forces_one_reinstall_then_fails_loudly": "確認スクリプトが存在し、再インストール1回と失敗時throwを持つことを検証する"},
    #   "処理": ["スクリプト本文を読む", "--list-langs確認、再インストール命令の1回出現、throwの存在を検査する"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_script_exists_and_forces_one_reinstall_then_fails_loudly(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("--list-langs", text)
        # Issue #1169: 再インストールは上限時間つきの共通ラッパー経由で1回だけ行う。
        self.assertEqual(
            1,
            text.count('"install", "tesseract", "--no-progress", "--yes", "--force"'),
        )
        self.assertIn("invoke_with_timeout.ps1", text)
        self.assertIn("throw", text)

    def test_both_workflows_call_the_check_right_after_choco_install(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=str(path)):
                text = path.read_text(encoding="utf-8")
                self.assertEqual(1, text.count(CALL))
                # Issue #1169: choco 導入も上限時間つきラッパー経由で行い、その直後に確認する。
                choco = text.index(
                    'invoke_with_timeout.ps1 -Name "choco install tesseract"'
                )
                self.assertLess(choco, text.index(CALL))
                self.assertLess(text.index(CALL), text.index('"TESSERACT_CMD=$ocr"'))


if __name__ == "__main__":
    unittest.main()
