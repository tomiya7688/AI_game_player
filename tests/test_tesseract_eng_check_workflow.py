from pathlib import Path
import unittest

# Issue #1166: 両 workflow が eng 確認スクリプトを choco install の直後に呼ぶことを確かめる。
SCRIPT = Path("tools/ci/ensure_tesseract_eng.ps1")
WORKFLOWS = (
    Path(".github/workflows/language-ci.yml"),
    Path(".github/workflows/windows-long-comparison.yml"),
)
CALL = "./tools/ci/ensure_tesseract_eng.ps1 -OcrPath $ocr"


class TesseractEngCheckWorkflowTests(unittest.TestCase):
    def test_script_exists_and_forces_one_reinstall_then_fails_loudly(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("--list-langs", text)
        self.assertEqual(1, text.count("install tesseract --no-progress --yes --force"))
        self.assertIn("throw", text)

    def test_both_workflows_call_the_check_right_after_choco_install(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=str(path)):
                text = path.read_text(encoding="utf-8")
                self.assertEqual(1, text.count(CALL))
                choco = text.index("choco install tesseract")
                self.assertLess(choco, text.index(CALL))
                self.assertLess(text.index(CALL), text.index('"TESSERACT_CMD=$ocr"'))


if __name__ == "__main__":
    unittest.main()
