import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

# Issue #1166: 両 workflow が eng 確認スクリプトを choco install の直後に呼ぶことを確かめる。
SCRIPT = Path("tools/ci/ensure_tesseract_eng.ps1")
WORKFLOWS = (
    Path(".github/workflows/language-ci.yml"),
    Path(".github/workflows/windows-long-comparison.yml"),
)
CALL = "./tools/ci/ensure_tesseract_eng.ps1 -OcrPath $ocr"
PWSH = shutil.which("pwsh")
# tessdata にある traineddata を一覧にする偽の tesseract。
FAKE_TESSERACT = """$data = Join-Path $PSScriptRoot 'tessdata'
"List of available languages in `"$data`" (n):"
Get-ChildItem -LiteralPath $data -Filter *.traineddata | ForEach-Object { $_.BaseName }
exit 0
"""


# {
#   "責務": {"TesseractEngCheckWorkflowTests": "eng確認スクリプトの存在と、両workflowでの呼出し位置を検証する"},
#   "フィールド": {}
# }
class TesseractEngCheckWorkflowTests(unittest.TestCase):
    # {
    #   "責務": {"test_script_uses_pinned_verified_download_and_fails_loudly": "確認スクリプトが--forceを使わず、固定commitの取得とSHA256照合と失敗時throwを持つことを検証する"},
    #   "処理": ["スクリプト本文を読む", "--list-langs確認、固定URL、ハッシュ照合、throwの存在と--forceの不在を検査する"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_script_uses_pinned_verified_download_and_fails_loudly(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("--list-langs", text)
        # Issue #1169: --force の再インストールは停止するため使わない。
        self.assertNotIn('"--force"', text)
        self.assertRegex(text, r"tessdata_fast/[0-9a-f]{40}/eng\.traineddata")
        self.assertRegex(text, r'\$EngSha256 = "[0-9a-f]{64}"')
        self.assertIn("Get-FileHash", text)
        self.assertIn("invoke_with_timeout.ps1", text)
        self.assertIn("throw", text)

    # {
    #   "責務": {"test_both_workflows_call_the_check_right_after_choco_install": "両workflowがchoco導入の直後に確認を呼ぶことを検証する"},
    #   "処理": ["workflow本文を読み、呼出しの回数と順序を検査する"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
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


# {
#   "責務": {"EnsureTesseractEngBehaviorTests": "eng欠落時の取得・照合・配置を、偽のtesseractとfile URLで検証する"},
#   "フィールド": {}
# }
@unittest.skipUnless(
    PWSH and shutil.which("curl"),
    "pwsh か curl が無いため、eng確認スクリプトの実行試験を省略します",
)
class EnsureTesseractEngBehaviorTests(unittest.TestCase):
    # {
    #   "責務": {"run_script": "一時ディレクトリに偽のtesseractと取得元を作り、確認スクリプトを実行する"},
    #   "処理": ["偽tesseractとosdだけのtessdataと取得元ファイルを作る", "指定のSHA256でスクリプトを実行する"],
    #   "引数": {"tmp": "一時ディレクトリ", "sha256": "期待値として渡すハッシュ"},
    #   "戻り値": ["CompletedProcess と 配置先のパス"]
    # }
    def run_script(self, tmp, sha256):
        root = Path(tmp)
        (root / "tessdata").mkdir()
        (root / "tessdata" / "osd.traineddata").write_bytes(b"osd")
        fake = root / "tesseract.ps1"
        fake.write_text(FAKE_TESSERACT, encoding="utf-8")
        source = root / "source.bin"
        source.write_bytes(b"english")
        result = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT.resolve())]
            + ["-OcrPath", str(fake), "-EngUrl", source.as_uri()]
            + ["-EngSha256", sha256, "-DownloadTimeoutSec", "30"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        return result, root / "tessdata" / "eng.traineddata"

    # {
    #   "責務": {"test_missing_eng_is_downloaded_and_placed": "SHA256が一致すればengが配置され成功することを検証する"},
    #   "処理": ["正しいハッシュで実行し、終了コードと配置内容を確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_missing_eng_is_downloaded_and_placed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, placed = self.run_script(
                tmp, hashlib.sha256(b"english").hexdigest()
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertEqual(b"english", placed.read_bytes())
            self.assertIn("osd.traineddata", result.stdout)

    # {
    #   "責務": {"test_hash_mismatch_is_not_placed": "SHA256が不一致なら配置せず失敗することを検証する"},
    #   "処理": ["誤ったハッシュで実行し、非0終了と未配置を確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_hash_mismatch_is_not_placed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, placed = self.run_script(tmp, "0" * 64)
            self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertFalse(placed.exists())


if __name__ == "__main__":
    unittest.main()
