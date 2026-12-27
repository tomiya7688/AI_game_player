import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

# Issue #1169: 上限時間つき実行ラッパーが、超過時に止めて1回だけ再試行し、失敗を終了コードで返すことを確かめる。
# 偽のコマンド（Python の sleep と sys.exit）だけを使い、ネットワークは使わない。
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "ci" / "invoke_with_timeout.ps1"
# ラッパーは PowerShell 7 の API を使うため、5.1（powershell）では代替しない。
PWSH = shutil.which("pwsh")


# {
#   "責務": {"ps_quote": "値をPowerShellの単一引用符の文字列リテラルに変換する"},
#   "処理": ["文字列にする", "単一引用符を2つに重ねて両端を単一引用符で囲む"],
#   "引数": {"value": "変換する値"},
#   "戻り値": ["PowerShellの文字列リテラル（str）"]
# }
def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


# {
#   "責務": {"run_wrapper": "上限時間つき実行ラッパーを -Command 経由で1回実行し、結果を返す"},
#   "処理": ["偽コマンドの引数をPowerShellの配列に変換する", "pwsh でラッパーを呼ぶ", "終了コードと出力を返す"],
#   "引数": {"args": "Python側のコマンド配列", "timeout_sec": "1試行の上限秒", "retries": "再試行回数"},
#   "戻り値": ["終了コードと標準出力・標準エラーを持つ CompletedProcess"]
# }
def run_wrapper(args, timeout_sec, retries=1, extra_env=None):
    arg_list = ", ".join(ps_quote(a) for a in args)
    # 出力の文字化けを避けるため、pwsh の標準出力を UTF-8 にしてから実行する。
    command = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        f"& {ps_quote(SCRIPT)} -Name 'fake' -FilePath {ps_quote(sys.executable)} "
        f"-ArgumentList @({arg_list}) -TimeoutSec {timeout_sec} -Retries {retries}; "
        "exit $LASTEXITCODE"
    )
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **(extra_env or {})},
        timeout=120,
    )


# {
#   "責務": {"CiInvokeWithTimeoutTests": "上限時間つき実行ラッパーの成功・超過・失敗・再試行の挙動を検証する"},
#   "フィールド": {}
# }
@unittest.skipUnless(PWSH, "pwsh が無いため、PowerShell ラッパーの試験を省略します")
class CiInvokeWithTimeoutTests(unittest.TestCase):
    # {
    #   "責務": {"test_success_exits_zero_without_retry": "終了コード0のコマンドは1回で成功することを検証する"},
    #   "処理": ["0を返す偽コマンドを上限付きで実行する", "終了コード0と再試行なしを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_success_exits_zero_without_retry(self):
        result = run_wrapper(["-c", "import sys; sys.exit(0)"], timeout_sec=30)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("試行 1/2", result.stdout)
        self.assertNotIn("試行 2/2", result.stdout)

    # {
    #   "責務": {"test_timeout_is_killed_without_retry_and_fails_loudly": "上限を超えたコマンドが止められ、再試行されずに失敗することを検証する"},
    #   "処理": ["起動のたびに記録ファイルへ1行追記してから60秒眠る偽コマンドを、上限1秒・再試行1回で実行する", "記録が1行だけであること（起動1回）、終了コード1、再試行しない旨、短時間で終わることを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_timeout_is_killed_without_retry_and_fails_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            launches = Path(tmp) / "launches.txt"
            code = (
                "import pathlib,sys,time; "
                "pathlib.Path(sys.argv[1]).open('a', encoding='utf-8').write('launch\\n'); "
                "time.sleep(60)"
            )
            started = time.monotonic()
            result = run_wrapper(["-c", code, str(launches)], timeout_sec=1, retries=1)
            elapsed = time.monotonic() - started
            # 起動回数は決定論的に1回だけであることを、記録ファイルの行数で確かめる。
            launched_count = launches.read_text(encoding="utf-8").count("launch")
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertEqual(1, launched_count, "上限超過後に再起動されています")
        self.assertIn("試行 1/2", result.stdout)
        self.assertNotIn("試行 2/2", result.stdout)
        self.assertIn("上限 1 秒を超えた", result.stdout)
        self.assertIn("止めました", result.stdout)
        self.assertIn("再試行せず終了します", result.stderr)
        self.assertIn("::error::[fake] 試行 1/2 で失敗しました", result.stderr)
        self.assertLess(elapsed, 60, "上限超過のプロセスが止められていません")

    # {
    #   "責務": {"test_nonzero_exit_is_retried_and_reports_exit_code": "非0終了が再試行され、終了コードが原因として残ることを検証する"},
    #   "処理": ["終了コード3の偽コマンドを実行する", "再試行の後に終了コード1で失敗し、原因に3が出ることを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_nonzero_exit_is_retried_and_reports_exit_code(self):
        result = run_wrapper(
            ["-c", "import sys; sys.exit(3)"], timeout_sec=30, retries=1
        )
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("試行 2/2", result.stdout)
        self.assertIn("終了コード 3", result.stderr)

    # {
    #   "責務": {"test_nonzero_exit_then_success_is_retried": "非0終了の後の2回目で成功する場合に、全体が成功することを検証する"},
    #   "処理": ["初回は目印ファイルを作って終了コード9、2回目は目印を見て終了コード0で終わる偽コマンドを使う", "終了コード0と2回目の成功を確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_nonzero_exit_then_success_is_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            flag = str(Path(tmp) / "flag.txt")
            code = (
                "import os,sys; p=sys.argv[1]; exists=os.path.exists(p); "
                "open(p,'a').close(); sys.exit(0 if exists else 9)"
            )
            result = run_wrapper(["-c", code, flag], timeout_sec=30, retries=1)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("試行 2/2", result.stdout)
        self.assertIn("成功しました（試行 2/2）", result.stdout)

    # {
    #   "責務": {"test_unconfirmed_stop_fails_without_retry_and_reports_leftover": "停止を確認できない超過は再試行せず、停止未確認の旨を出して非0で終わることを検証する"},
    #   "処理": ["停止失敗の試験用環境変数を立てる", "8秒眠る偽コマンドを上限1秒・再試行1回で実行する", "停止命令が出ないため停止未確認になり、試行2回目が無く、停止未確認と再試行しない旨が標準エラーに出ることを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_unconfirmed_stop_fails_without_retry_and_reports_leftover(self):
        result = run_wrapper(
            ["-c", "import time; time.sleep(8)"],
            timeout_sec=1,
            retries=1,
            extra_env={"CI_INVOKE_WITH_TIMEOUT_TEST_STOP_FAILURE": "1"},
        )
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("試行 1/2", result.stdout)
        self.assertNotIn("試行 2/2", result.stdout)
        self.assertIn("停止を確認できませんでした", result.stderr)
        self.assertIn("再試行せず終了します", result.stderr)
        self.assertIn("停止を確認できませんでした", result.stdout)
        self.assertNotIn("止めました", result.stdout)

    # {
    #   "責務": {"test_enumeration_failure_is_treated_as_unconfirmed": "子孫を列挙できない超過は、親を止めても停止未確認にすることを検証する"},
    #   "処理": ["列挙失敗の試験用環境変数を立てて超過させる", "再試行せず非0で終わることを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_enumeration_failure_is_treated_as_unconfirmed(self):
        result = run_wrapper(
            ["-c", "import time; time.sleep(30)"],
            timeout_sec=1,
            extra_env={"CI_INVOKE_WITH_TIMEOUT_TEST_ENUM_FAILURE": "1"},
        )
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertNotIn("試行 2/2", result.stdout)
        self.assertIn("子孫を列挙できませんでした", result.stderr)

    # {
    #   "責務": {"test_orphaned_grandchild_is_stopped_before_confirmation": "中間の親が先に終了した孫も、停止確認の時点で消えていることを検証する"},
    #   "処理": ["親が中間プロセスを、中間が孫を起動する偽コマンドを使う", "中間は記録される時間だけ待って終了し、親は超過する", "停止確認の成功後に孫が書くはずのファイルが無いことを確かめる"],
    #   "引数": {"self": "unittest のテストケース"},
    #   "戻り値": []
    # }
    def test_orphaned_grandchild_is_stopped_before_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            started = Path(tmp) / "started.txt"
            survived = Path(tmp) / "survived.txt"
            grandchild = (
                "import sys,time,pathlib; pathlib.Path(sys.argv[1]).touch(); "
                "time.sleep(20); pathlib.Path(sys.argv[2]).touch()"
            )
            middle = (
                "import subprocess,sys,time; "
                "subprocess.Popen([sys.executable,'-c',*sys.argv[1:]]); time.sleep(6)"
            )
            parent = (
                "import subprocess,sys,time; "
                "subprocess.Popen([sys.executable,'-c',*sys.argv[1:]]); time.sleep(60)"
            )
            begin = time.monotonic()
            result = run_wrapper(
                ["-c", parent, middle, grandchild, str(started), str(survived)],
                timeout_sec=10,
                retries=0,
            )
            self.assertTrue(started.exists(), result.stdout + result.stderr)
            # 孫が生き残っていれば書き込む時刻まで待ってから確かめる。
            time.sleep(max(0.0, 24 - (time.monotonic() - begin)))
            self.assertFalse(survived.exists(), result.stdout + result.stderr)
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("プロセス木を止めました", result.stdout)


if __name__ == "__main__":
    unittest.main()
