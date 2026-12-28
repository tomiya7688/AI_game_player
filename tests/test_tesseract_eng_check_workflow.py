import hashlib
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
        # 予備の取得元も同じ commit を指す（版を混ぜない）。
        self.assertRegex(
            text,
            r"cdn\.jsdelivr\.net/gh/tesseract-ocr/tessdata_fast@[0-9a-f]{40}/eng\.traineddata",
        )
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
    #   "責務": {"test_both_workflows_restore_pinned_cache_before_install": "両workflowがSHA256検証済みeng取得物を、同じ版固定のactions/cacheで導入の前に復元し、確認にも-CachePathを渡すことを検証する"},
    #   "処理": ["両workflowの本文を読み、cacheのcommit SHA固定、同一のキー、保存先、導入より前の位置、-CachePathの有無を検査する"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_both_workflows_restore_pinned_cache_before_install(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=str(path)):
                text = path.read_text(encoding="utf-8")
                # actions/cache は commit SHA に固定し、版をコメントで残す。
                self.assertRegex(text, r"uses: actions/cache@[0-9a-f]{40} # v4")
                self.assertIn("path: build/tesseract-eng/eng.traineddata", text)
                self.assertIn(
                    "key: tesseract-eng-traineddata-923915d4ced2a7235221788285785a29c4a42d4a-7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
                    text,
                )
                self.assertLess(
                    text.index("uses: actions/cache@"),
                    text.index(
                        'invoke_with_timeout.ps1 -Name "choco install tesseract"'
                    ),
                )
                self.assertIn("-CachePath", text)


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
    #   "引数": {"tmp": "一時ディレクトリ", "sha256": "期待値として渡すハッシュ", "url": "主の取得元（省略時は一時ファイル）", "fallback": "予備の取得元（省略時は存在しないファイル。外部へ出ないため）", "extra": "追加のスクリプト引数"},
    #   "戻り値": ["CompletedProcess と 配置先のパス"]
    # }
    def run_script(self, tmp, sha256, url=None, extra=(), cwd=None, fallback=None):
        root = Path(tmp)
        (root / "tessdata").mkdir()
        (root / "tessdata" / "osd.traineddata").write_bytes(b"osd")
        fake = root / "tesseract.ps1"
        fake.write_text(FAKE_TESSERACT, encoding="utf-8")
        source = root / "source.bin"
        source.write_bytes(b"english")
        if url is None:
            url = source.as_uri()
        # 予備を省略した時は存在しないローカルURLにし、試験が外部の取得元へ出ないようにする。
        if fallback is None:
            fallback = (root / "missing-fallback.bin").as_uri()
        result = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT.resolve())]
            + ["-OcrPath", str(fake), "-EngUrl", url, "-EngFallbackUrl", fallback]
            + ["-EngSha256", sha256, "-DownloadTimeoutSec", "30"]
            + list(extra),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            cwd=cwd,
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
    #   "責務": {"test_cache_hit_is_used_without_download": "検証済みキャッシュがあれば取得せず配置することを検証する"},
    #   "処理": ["取得元を存在しないURLにし、正しいキャッシュを置いて実行する", "終了コード0と配置内容を確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_cache_hit_is_used_without_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache" / "eng.traineddata"
            cache.parent.mkdir()
            cache.write_bytes(b"english")
            result, placed = self.run_script(
                tmp,
                hashlib.sha256(b"english").hexdigest(),
                url=(Path(tmp) / "missing.bin").as_uri(),
                extra=["-CachePath", str(cache)],
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            # 取得元は存在しないため、終了コード0はキャッシュ経由で配置できたことを示す。
            self.assertEqual(b"english", placed.read_bytes())

    # {
    #   "責務": {"test_verified_download_is_written_to_cache": "SHA256一致の取得物だけをキャッシュへ保存することを検証する"},
    #   "処理": ["キャッシュ無しで実行し、保存先に同じ内容が出来ることを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_verified_download_is_written_to_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache" / "eng.traineddata"
            result, placed = self.run_script(
                tmp,
                hashlib.sha256(b"english").hexdigest(),
                extra=["-CachePath", str(cache)],
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertEqual(b"english", cache.read_bytes())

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

    # {
    #   "責務": {"test_fallback_is_used_when_primary_download_fails": "主の取得が失敗した時だけ予備を使い、SHA256一致なら配置することを検証する"},
    #   "処理": ["主を存在しないファイルにし、予備に正しい内容を置いて実行する", "終了コード0と配置内容を確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_fallback_is_used_when_primary_download_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            fallback = Path(tmp) / "fallback.bin"
            fallback.write_bytes(b"english")
            result, placed = self.run_script(
                tmp,
                hashlib.sha256(b"english").hexdigest(),
                url=(Path(tmp) / "missing-primary.bin").as_uri(),
                fallback=fallback.as_uri(),
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertEqual(b"english", placed.read_bytes())

    # {
    #   "責務": {"test_fallback_mismatch_after_primary_mismatch_is_not_placed": "主も予備もSHA256が一致しなければ配置せず失敗することを検証する"},
    #   "処理": ["主と予備に別内容のファイルを置いて実行する", "非0終了と未配置を確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_fallback_mismatch_after_primary_mismatch_is_not_placed(self):
        with tempfile.TemporaryDirectory() as tmp:
            primary = Path(tmp) / "primary.bin"
            primary.write_bytes(b"wrong-primary")
            fallback = Path(tmp) / "fallback.bin"
            fallback.write_bytes(b"wrong-fallback")
            result, placed = self.run_script(
                tmp,
                hashlib.sha256(b"english").hexdigest(),
                url=primary.as_uri(),
                fallback=fallback.as_uri(),
            )
            self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertFalse(placed.exists())

    # {
    #   "責務": {"test_partial_download_is_retried_and_not_appended": "途中切断(curl終了コード18)が再試行され、部分ファイルへ追記されず正しい内容で配置されることを検証する"},
    #   "処理": ["1回目は本文を途中で切るローカルHTTPサーバーを立てる", "2回目以降は完全な本文を返す", "スクリプトを実行し、終了コード0と配置内容を確かめる", "要求が2回以上あったことを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_partial_download_is_retried_and_not_appended(self):
        body = b"english"
        hits = []

        # 処理: 1回目だけ本文の途中で接続を閉じ、2回目以降は完全な本文を返す。
        class TruncatingHandler(BaseHTTPRequestHandler):
            # 処理: GET要求に応答する。
            # 引数: なし（self は BaseHTTPRequestHandler の要求処理対象）
            # 戻り値: []
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if len(hits) == 1:
                    self.wfile.write(body[:3])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(body)

            # 処理: 標準エラーへの要求ログを出さない（試験の出力を汚さないため）。
            # 引数: args（ログ内容、未使用）
            # 戻り値: []
            def log_message(self, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), TruncatingHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                url = f"http://127.0.0.1:{server.server_address[1]}/eng.traineddata"
                result, placed = self.run_script(
                    tmp, hashlib.sha256(body).hexdigest(), url=url
                )
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                # 追記されていれば内容が壊れ、SHA256 不一致で失敗する。
                self.assertEqual(body, placed.read_bytes())
                self.assertGreaterEqual(len(hits), 2)
        finally:
            server.shutdown()
            server.server_close()

    # {
    #   "責務": {"test_bare_cache_path_is_written_in_working_directory": "-CachePath がファイル名だけでも親なし扱いで失敗せず、作業ディレクトリへキャッシュを書くことを検証する"},
    #   "処理": ["作業ディレクトリを一時ディレクトリにし、ファイル名だけの-CachePathで取得・保存を行う", "終了コード0と保存内容を確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_bare_cache_path_is_written_in_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, placed = self.run_script(
                tmp,
                hashlib.sha256(b"english").hexdigest(),
                extra=["-CachePath", "eng-cache.traineddata"],
                cwd=tmp,
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertEqual(
                b"english", (Path(tmp) / "eng-cache.traineddata").read_bytes()
            )
            self.assertEqual(b"english", placed.read_bytes())


if __name__ == "__main__":
    unittest.main()
