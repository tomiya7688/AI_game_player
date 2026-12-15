from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from ai_game_player.window_selector import WindowInfo
from tools import reference_game_2048_launcher as launcher_module
from tools.reference_game_2048_launcher import BrowserWindowSession


# {
#   "責務": {"FakeEvidence": "失敗時の証跡保存を模擬し、manifest.jsonだけを作る"},
#   "フィールド": {"directory": "startup-failure用の保存先", "calls": "save()の呼出し回数"}
# }
class FakeEvidence:
    # {
    #   "責務": {"__init__": "保存先を保持する"},
    #   "処理": ["保存先を保持する", "呼出し回数を0にする"],
    #   "引数": {"directory": "startup-failure用の保存先"},
    #   "戻り値": []
    # }
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.calls = 0

    # {
    #   "責務": {"save": "所有PIDのmanifestを保存先に作る"},
    #   "処理": ["ディレクトリを作る", "既存と同じschemaのmanifest.jsonを書く"],
    #   "引数": {"pid": "起動したブラウザのPID", "phase_durations_ms": "区間時間"},
    #   "戻り値": {"manifest": "作成したmanifest.jsonのパス"}
    # }
    def save(self, pid, phase_durations_ms):
        self.calls += 1
        self.directory.mkdir(parents=True, exist_ok=True)
        manifest = self.directory / "manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "schema": "2048-startup-evidence/v1",
                    "launched_pid": pid,
                    "phase_durations_ms": phase_durations_ms,
                    "windows": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return manifest


# {
#   "責務": {"FlushFailingHandle": "flushだけをOSErrorにし、他の操作は本物のファイルへ委譲する包み"},
#   "フィールド": {"_inner": "包まれた本物のファイルハンドル"},
#   "処理": ["flushで例外を出す", "それ以外の属性は本物へ委譲する"],
#   "引数": {"inner": "包む本物のファイルハンドル"},
#   "戻り値": []
# }
class FlushFailingHandle:
    def __init__(self, inner) -> None:
        self._inner = inner

    # {
    #   "責務": {"flush": "書込み反映を失敗させる"},
    #   "処理": ["OSErrorを送出する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def flush(self) -> None:
        raise OSError("flush failed")

    # {
    #   "責務": {"__getattr__": "flush以外の操作を本物のハンドルへ委譲する"},
    #   "処理": ["属性名を本物のハンドルへ渡す"],
    #   "引数": {"name": "取得する属性名"},
    #   "戻り値": ["本物のハンドルの属性"]
    # }
    def __getattr__(self, name: str):
        return getattr(self._inner, name)


# {
#   "責務": {"BrowserLogStartupTests": "ブラウザ起動時の診断ログの引数・保存・失敗時の挙動を決定論的に試験する"},
#   "処理": ["Popenと証跡保存を偽物に置き換える", "一時フォルダだけを使う"],
#   "引数": {},
#   "フィールド": {"なし": "試験ごとに一時フォルダを作り、状態を共有しない"},
#   "戻り値": []
# }
class BrowserLogStartupTests(unittest.TestCase):
    # {
    #   "責務": {"setUp": "一時フォルダと試験用のブラウザ実行ファイルを用意する"},
    #   "処理": ["一時フォルダを作る", "存在するダミーのブラウザを置く"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="browser-logs-test-")
        self.root = Path(self._temp.name)
        self.browser = self.root / "browser.exe"
        self.browser.write_bytes(b"")
        self.source = self.root / "source"
        self.source.mkdir()

    # {
    #   "責務": {"tearDown": "一時フォルダを削除する"},
    #   "処理": ["一時フォルダを削除する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def tearDown(self):
        self._temp.cleanup()

    # {
    #   "責務": {"_run_start": "偽のPopenで起動を試み、起動引数とstderrの渡し先を記録する"},
    #   "処理": ["偽のPopenを登録する", "窓待ちをtimeoutにするか成功させる", "start()を呼ぶ", "記録を返す"],
    #   "引数": {
    #     "diagnostics": "post_failure_render_diagnosticsの値",
    #     "window_error": "窓待ちで投げる例外（省略可）",
    #     "evidence": "失敗時の証跡保存器（省略可）",
    #     "write_logs": "偽のブラウザがログを書くなら真"
    #   },
    #   "戻り値": {
    #     "session": "start()に使ったBrowserWindowSession",
    #     "popen_calls": "Popenへ渡した引数と宛先の記録",
    #     "raised": "start()が投げた例外（成功時はnull）"
    #   }
    # }
    def _run_start(
        self, *, diagnostics, window_error=None, evidence=None, write_logs=False
    ):
        popen_calls = []
        session = BrowserWindowSession(
            self.browser,
            self.source,
            failure_evidence=evidence,
            post_failure_render_diagnostics=diagnostics,
        )

        def fake_popen(arguments, **kwargs):
            # 偽のブラウザ: 指定されたプロファイルへログを書く。
            profile = next(
                Path(argument.split("=", 1)[1])
                for argument in arguments
                if argument.startswith("--user-data-dir=")
            )
            if write_logs:
                (profile / "browser-stderr.log").write_bytes(b"stderr-line\n")
                (profile / "netlog.json").write_bytes(b'{"events":[]}')
            popen_calls.append((list(arguments), kwargs))
            return Mock(pid=7)

        window = (
            patch.object(session, "_wait_for_window", side_effect=window_error)
            if window_error is not None
            else patch.object(
                session, "_wait_for_window", return_value=WindowInfo(1, "2048", 2)
            )
        )
        raised = None
        with (
            patch.object(launcher_module, "os", SimpleNamespace(name="nt")),
            patch.object(launcher_module.subprocess, "Popen", side_effect=fake_popen),
            patch.object(
                launcher_module, "focus_resize_browser_window", return_value=True
            ),
            patch.object(launcher_module.subprocess, "run", return_value=Mock()),
            window,
        ):
            try:
                session.start("http://127.0.0.1:1/")
            except Exception as error:
                raised = error
            else:
                session.close()
        return {"session": session, "popen_calls": popen_calls, "raised": raised}

    # {
    #   "責務": {"test_disabled_diagnostics_keeps_default_arguments": "診断無効時は既定の引数とDEVNULLのままであることを試験する"},
    #   "処理": ["診断無効で起動する", "ログ用の引数が無いことを確かめる", "stderrがDEVNULLであることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "期待": "--log-net-log と --enable-logging が無く、stderrはDEVNULL"
    # }
    def test_disabled_diagnostics_keeps_default_arguments(self):
        result = self._run_start(diagnostics=False)
        arguments, kwargs = result["popen_calls"][0]
        self.assertFalse(any(item.startswith("--log-net-log") for item in arguments))
        self.assertFalse(any(item.startswith("--enable-logging") for item in arguments))
        self.assertIs(kwargs["stderr"], launcher_module.subprocess.DEVNULL)

    # {
    #   "責務": {"test_enabled_diagnostics_adds_log_arguments_and_file_stderr": "診断有効時に3つの引数とstderrファイルが入ることを試験する"},
    #   "処理": ["診断有効で起動する", "3つの引数を確かめる", "stderrがファイルであることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "期待": "--enable-logging=stderr、--v=1、--log-net-log=<プロファイル内>が入り、stderrはファイル"
    # }
    def test_enabled_diagnostics_adds_log_arguments_and_file_stderr(self):
        result = self._run_start(diagnostics=True)
        arguments, kwargs = result["popen_calls"][0]
        self.assertIn("--enable-logging=stderr", arguments)
        self.assertIn("--v=1", arguments)
        netlog_arguments = [
            item for item in arguments if item.startswith("--log-net-log=")
        ]
        self.assertEqual(len(netlog_arguments), 1)
        self.assertTrue(netlog_arguments[0].endswith("netlog.json"))
        # 既存のremote-debugging引数は残す。
        self.assertIn("--remote-debugging-port=0", arguments)
        self.assertIsNot(kwargs["stderr"], launcher_module.subprocess.DEVNULL)
        self.assertTrue(hasattr(kwargs["stderr"], "write"))

    # {
    #   "責務": {"test_startup_failure_copies_logs_next_to_manifest": "起動失敗時に2ファイルがmanifestと同じフォルダへ複製されることを試験する"},
    #   "処理": ["診断有効で窓待ちを失敗させる", "証跡とログを保存させる", "複製先の中身を確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "期待": "browser-stderr.logとnetlog.jsonがmanifestと同じフォルダにあり、manifestにbrowser_logsがある"
    # }
    def test_startup_failure_copies_logs_next_to_manifest(self):
        evidence = FakeEvidence(self.root / "evidence")
        result = self._run_start(
            diagnostics=True,
            window_error=TimeoutError("owned window not found"),
            evidence=evidence,
            write_logs=True,
        )
        manifest = result["session"].failure_evidence_manifest
        self.assertIsNotNone(manifest)
        folder = manifest.parent
        self.assertEqual((folder / "browser-stderr.log").read_bytes(), b"stderr-line\n")
        self.assertEqual((folder / "netlog.json").read_bytes(), b'{"events":[]}')
        value = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(value["schema"], "2048-startup-evidence/v1")
        self.assertEqual(
            value["browser_logs"]["netlog.json"],
            {"bytes": 13, "original_bytes": 13, "truncated": False},
        )

    # {
    #   "責務": {"test_copy_is_bounded_and_records_truncation": "上限を超えたとき、末尾・先頭の切り詰めがmanifestに記録されることを試験する"},
    #   "処理": ["上限を小さく差し替えて、上限超過のログを用意する", "起動失敗させて複製する", "bytesが上限以下でtruncatedが真であることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "期待": "既定の上限が256KiBと8MiBで、超過時はtruncated=true、bytes<=上限"
    # }
    def test_copy_is_bounded_and_records_truncation(self):
        self.assertEqual(launcher_module.BROWSER_STDERR_TAIL_BYTES, 256 * 1024)
        self.assertEqual(launcher_module.NETLOG_HEAD_BYTES, 8 * 1024 * 1024)
        evidence = FakeEvidence(self.root / "evidence")
        with (
            patch.object(launcher_module, "BROWSER_STDERR_TAIL_BYTES", 4),
            patch.object(launcher_module, "NETLOG_HEAD_BYTES", 5),
        ):
            # 偽のブラウザが書くログを上限より長くするため、write_logsで固定内容を使う。
            result = self._run_start(
                diagnostics=True,
                window_error=TimeoutError("owned window not found"),
                evidence=evidence,
                write_logs=True,
            )
        manifest = result["session"].failure_evidence_manifest
        value = json.loads(manifest.read_text(encoding="utf-8"))
        stderr_entry = value["browser_logs"]["browser-stderr.log"]
        self.assertTrue(stderr_entry["truncated"])
        self.assertEqual(stderr_entry["original_bytes"], len(b"stderr-line\n"))
        self.assertLessEqual(stderr_entry["bytes"], 4)
        self.assertEqual(stderr_entry["bytes"], 4)
        self.assertEqual(
            (manifest.parent / "browser-stderr.log").read_bytes(), b"ine\n"
        )
        netlog_entry = value["browser_logs"]["netlog.json"]
        self.assertTrue(netlog_entry["truncated"])
        self.assertEqual(netlog_entry["bytes"], 5)
        self.assertEqual((manifest.parent / "netlog.json").read_bytes(), b'{"eve')

    # {
    #   "責務": {"test_copy_failure_keeps_original_startup_error": "複製が失敗しても元の起動例外がそのまま上がることを試験する"},
    #   "処理": ["複製関数を失敗させる", "起動して例外型と文言を確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "期待": "TimeoutErrorの文言が変わらず上がる"
    # }
    def test_copy_failure_keeps_original_startup_error(self):
        evidence = FakeEvidence(self.root / "evidence")
        with (
            patch.object(
                launcher_module,
                "_copy_limited_file",
                side_effect=OSError("copy failed"),
            ),
            self.assertLogs(launcher_module._LOGGER.name, level="WARNING"),
        ):
            result = self._run_start(
                diagnostics=True,
                window_error=TimeoutError("owned window not found"),
                evidence=evidence,
                write_logs=True,
            )
        self.assertIsInstance(result["raised"], TimeoutError)
        self.assertEqual(str(result["raised"]), "owned window not found")
        self.assertIsNotNone(result["session"].failure_evidence_manifest)

    # {
    #   "責務": {"test_stderr_flush_failure_still_copies_netlog": "stderrのflushが失敗しても、netlog.jsonが複製されmanifestに載ることを試験する"},
    #   "処理": ["flushだけ失敗するハンドルへ差し替えて窓待ちを失敗させる", "元の起動例外が上がることを確かめる", "netlog.jsonの複製とmanifestの記録を確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "期待": "flush失敗は警告だけで、netlog.jsonがmanifestのbrowser_logsに入る"
    # }
    def test_stderr_flush_failure_still_copies_netlog(self):
        evidence = FakeEvidence(self.root / "evidence")
        session = BrowserWindowSession(
            self.browser,
            self.source,
            failure_evidence=evidence,
            post_failure_render_diagnostics=True,
        )

        def fake_popen(arguments, **kwargs):
            # 偽のブラウザ: 両方のログを書く。
            profile = next(
                Path(argument.split("=", 1)[1])
                for argument in arguments
                if argument.startswith("--user-data-dir=")
            )
            (profile / "browser-stderr.log").write_bytes(b"stderr-line\n")
            (profile / "netlog.json").write_bytes(b'{"events":[]}')
            return Mock(pid=7)

        def fail_window(*_args):
            # stderrハンドルは起動時に開かれているため、そのflushだけを失敗させる。
            session._stderr_handle = FlushFailingHandle(session._stderr_handle)
            raise TimeoutError("owned window not found")

        with (
            patch.object(launcher_module, "os", SimpleNamespace(name="nt")),
            patch.object(launcher_module.subprocess, "Popen", side_effect=fake_popen),
            patch.object(launcher_module.subprocess, "run", return_value=Mock()),
            patch.object(session, "_wait_for_window", side_effect=fail_window),
            self.assertLogs(launcher_module._LOGGER.name, level="WARNING") as logs,
        ):
            with self.assertRaises(TimeoutError) as raised:
                session.start("http://127.0.0.1:1/")
        self.assertEqual(str(raised.exception), "owned window not found")
        self.assertTrue(any("flush" in line for line in logs.output))
        manifest = session.failure_evidence_manifest
        self.assertIsNotNone(manifest)
        self.assertEqual(
            (manifest.parent / "netlog.json").read_bytes(), b'{"events":[]}'
        )
        value = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertIn("netlog.json", value["browser_logs"])
        self.assertEqual(
            value["browser_logs"]["netlog.json"],
            {"bytes": 13, "original_bytes": 13, "truncated": False},
        )

    # {
    #   "責務": {"test_success_saves_no_browser_logs": "成功時は証跡フォルダへ何も保存しないことを試験する"},
    #   "処理": ["診断有効で窓を見つけて起動する", "証跡保存器が呼ばれないことを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "期待": "save()が0回、証跡フォルダが作られない"
    # }
    def test_success_saves_no_browser_logs(self):
        evidence = FakeEvidence(self.root / "evidence")
        result = self._run_start(diagnostics=True, evidence=evidence, write_logs=True)
        self.assertEqual(evidence.calls, 0)
        self.assertFalse((self.root / "evidence").exists())
        self.assertIsNone(result["session"]._stderr_handle)


if __name__ == "__main__":
    unittest.main()
