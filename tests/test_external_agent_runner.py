"""外部CLI起動部品（Issue #569）の試験。fake CLIはsys.executableで動く一時のPythonスクリプト。"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import contextlib
from unittest import mock

from ai_game_player import external_agent_runner as runner_module
from ai_game_player import spd_host_process
from ai_game_player.external_agent_runner import (
    JOB_SETTLE_S,
    KILL_CONFIRM_S,
    ExternalAgentRunner,
    RunnerPolicy,
    RunnerRequest,
    RunnerResult,
    _stop_tree,
)

# argv[1] で振る舞いを切り替えるfake CLI
FAKE_CLI = r"""
import json, os, subprocess, sys, time
mode = sys.argv[1]
if mode == "ok":
    sys.stdin.read()
    print(json.dumps({"answer": 42}))
elif mode == "list":
    print("[1, 2]")
elif mode == "badjson":
    print("{not json")
elif mode == "nan":
    print('{"n": NaN}')
elif mode == "inf":
    print('{"n": Infinity}')
elif mode == "empty":
    pass
elif mode == "exit1":
    sys.stderr.write("boom-error")
    sys.exit(1)
elif mode == "sleep":
    time.sleep(60)
elif mode == "bigout":
    sys.stdout.write("x" * 5_000_000)
    sys.stdout.flush()
    time.sleep(30)
elif mode == "bigerr":
    sys.stderr.write("e" * 1_000_000)
    sys.stderr.flush()
    print(json.dumps({"ok": True}))
elif mode == "grandchild":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(sys.argv[2], "w") as f:
        f.write(str(child.pid))
    time.sleep(60)
elif mode == "env":
    names = sys.argv[2:]
    print(json.dumps({n: os.environ.get(n) for n in names}))
elif mode == "marker":
    open(sys.argv[2], "w").write("started")
    print("{}")
"""


# {
#   "責務": "sleepした分だけ進む試験用の時計。runnerのtimeモジュールの代わりにする",
#   "フィールド": {"now": "仮想の経過秒"}
# }
class SleepClock:
    # {
    #   "責務": "時刻0の時計を作る",
    #   "処理": ["経過秒を0にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.now = 0.0

    # {
    #   "責務": "仮想の現在時刻を返す",
    #   "処理": ["経過秒を返す"],
    #   "引数": [],
    #   "戻り値": {"now": "仮想の経過秒"}
    # }
    def monotonic(self) -> float:
        return self.now

    # {
    #   "責務": "実際に待ち、待った分だけ仮想時刻を進める",
    #   "処理": ["実時間で待つ", "経過秒へ加える"],
    #   "引数": {"seconds": "待つ秒数"},
    #   "戻り値": []
    # }
    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)
        self.now += seconds


# {
#   "責務": "条件が成立するまで仮想時刻を止める時計。子の起動遅れを期限に数えないために使う",
#   "フィールド": {"ready": "時刻を進めてよければTrueを返す関数", "limit": "条件を待つ実時間の上限"}
# }
class GatedClock(SleepClock):
    # {
    #   "責務": "条件と実時間の上限を持つ時計を作る",
    #   "処理": ["条件を保持する", "60秒後を上限にする"],
    #   "引数": {"ready": "時刻を進める条件"},
    #   "戻り値": []
    # }
    def __init__(self, ready) -> None:
        super().__init__()
        self.ready = ready
        self.limit = time.monotonic() + 60

    # {
    #   "責務": "実際に待ち、条件成立後(または上限超過後)だけ仮想時刻を進める",
    #   "処理": ["実時間で待つ", "条件か上限を調べて経過秒へ加える"],
    #   "引数": {"seconds": "待つ秒数"},
    #   "戻り値": []
    # }
    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)
        if self.ready() or time.monotonic() >= self.limit:
            self.now += seconds


# {
#   "責務": "一定の仮想時刻を過ぎると立ったとみなす取消イベント",
#   "フィールド": {"clock": "参照する時計", "at": "取消にする仮想秒"}
# }
class ClockCancel:
    # {
    #   "責務": "時計と取消時刻を持つイベントを作る",
    #   "処理": ["時計と時刻を保持する"],
    #   "引数": {"clock": "参照する時計", "at": "取消にする仮想秒"},
    #   "戻り値": []
    # }
    def __init__(self, clock: SleepClock, at: float) -> None:
        self.clock = clock
        self.at = at

    # {
    #   "責務": "取消時刻に達したかを返す",
    #   "処理": ["仮想時刻と比べる"],
    #   "引数": [],
    #   "戻り値": {"set": "達していればTrue"}
    # }
    def is_set(self) -> bool:
        return self.clock.now >= self.at


# {
#   "責務": "runnerの時計を差し替え、停止処理の呼出しを記録する",
#   "処理": ["時計と記録用の停止処理を差し替える", "記録の一覧を渡す"],
#   "引数": {"clock": "差し替える時計"},
#   "戻り値": {"stops": "(仮想時刻, 子, 猶予, 呼出し時点のpoll結果, 子のwaitへ渡した上限, グループ消滅待ちの上限)の一覧"},
#   "補足": "process.waitとPOSIXのグループ消滅待ちは仮想時計に乗らないので、渡された上限を記録して別に検査する"
# }
@contextlib.contextmanager
def recorded_stops(clock: SleepClock):
    stops: list[tuple] = []
    real_stop_tree = runner_module._stop_tree

    # {
    #   "責務": "停止処理の呼出しを記録してから本来の処理へ渡す",
    #   "処理": ["仮想時刻・子・猶予・生存状態を記録する", "子のwaitとグループ消滅待ちの上限を記録しながら本来の停止処理を呼ぶ"],
    #   "引数": {"process": "子のPopen", "job": "WindowsのJob", "grace_s": "猶予秒"},
    #   "戻り値": {"cleanup": "本来の停止処理の戻り値"}
    # }
    def recording_stop_tree(process, job, grace_s):
        waits: list[float | None] = []
        group_waits: list[float] = []
        stops.append((clock.now, process, grace_s, process.poll(), waits, group_waits))
        real_wait = process.wait
        real_group_wait = spd_host_process._wait_group_gone

        # {
        #   "責務": "子のwaitの上限を記録して本来のwaitを呼ぶ",
        #   "処理": ["上限を記録する", "本来のwaitを呼ぶ"],
        #   "引数": {"timeout": "待つ上限秒"},
        #   "戻り値": {"code": "終了コード"}
        # }
        def recording_wait(timeout=None):
            waits.append(timeout)
            return real_wait(timeout=timeout)

        # {
        #   "責務": "グループ消滅待ちの上限を記録して本来の処理を呼ぶ",
        #   "処理": ["上限を記録する", "本来の待ちを呼ぶ"],
        #   "引数": {"pgid": "プロセスグループ", "timeout_s": "待つ上限秒"},
        #   "戻り値": {"gone": "消えたらTrue"}
        # }
        def recording_group_wait(pgid, timeout_s):
            group_waits.append(timeout_s)
            return real_group_wait(pgid, timeout_s)

        with (
            mock.patch.object(process, "wait", recording_wait),
            mock.patch.object(
                spd_host_process, "_wait_group_gone", recording_group_wait
            ),
        ):
            return real_stop_tree(process, job, grace_s)

    with (
        mock.patch.object(runner_module, "time", clock),
        mock.patch.object(runner_module, "_stop_tree", recording_stop_tree),
    ):
        yield stops


# 停止処理が仮想時計上で使える最大の秒数(Jobの集計待ちと終了確認)
STOP_BOUND_S = (
    runner_module.JOB_SETTLE_S
    + runner_module.KILL_CONFIRM_S
    + 2 * runner_module.POLL_INTERVAL_S
)


# {
#   "責務": "試験用のfake CLIを置く一時ディレクトリを管理する共通基底",
#   "フィールド": {"tmp": "一時ディレクトリ", "script": "fake CLIのパス", "cwd": "子の作業ディレクトリ"}
# }
class FakeCliTestCase(unittest.TestCase):
    # {
    #   "責務": "一時ディレクトリとfake CLIを用意する",
    #   "処理": ["一時ディレクトリを作る", "スクリプトを書く", "作業ディレクトリを作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.script = self.tmp / "fake_cli.py"
        self.script.write_text(FAKE_CLI, encoding="utf-8")
        self.cwd = self.tmp / "work"
        self.cwd.mkdir()
        self.runner = ExternalAgentRunner()

    # {
    #   "責務": "fake CLIを起動するRunnerPolicyを作る",
    #   "処理": ["Pythonとスクリプトとモードをargvにする", "既定の短い期限を設定する"],
    #   "引数": {"mode": "fake CLIの振る舞い", "args": "モードへ渡す追加引数", "kwargs": "RunnerPolicyの上書き項目"},
    #   "戻り値": {"policy": "RunnerPolicy"}
    # }
    def policy(self, mode: str, *args: str, **kwargs) -> RunnerPolicy:
        params = {
            "argv": (sys.executable, str(self.script), mode, *args),
            "cwd": self.cwd,
            "env_allowlist": ("SYSTEMROOT", "PATH"),
            # 結果を見るテストは負荷時の子プロセス起動遅れで落ちないよう長めにする。時間切れを見るテストは個別に5.0を指定する。
            "timeout_s": 30.0,
            "grace_s": 0.3,
        }
        params.update(kwargs)
        return RunnerPolicy(**params)


# {
#   "責務": "指定pidのプロセスが生きているかを返す（WindowsはOpenProcess、POSIXはkill 0）",
#   "処理": ["Windowsは終了コードがSTILL_ACTIVEか調べる", "POSIXはシグナル0を送り、/procでZ・Xなら停止済みとする"],
#   "引数": {"pid": "調べるプロセスID"},
#   "戻り値": {"alive": "生きていればTrue"}
# }
def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(
            0x1000, False, pid
        )  # 照会だけの権限（PROCESS_QUERY_LIMITED_INFORMATION）
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # 実行中を表す値（STILL_ACTIVE）
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # 回収前のゾンビ(Z)と終了(X)は停止済みとして扱う。/procが無ければkill 0の結果のまま
    try:
        fields = (
            Path(f"/proc/{pid}/stat")
            .read_text(encoding="utf-8")
            .rsplit(")", 1)[1]
            .split()
        )
    except (OSError, IndexError):
        return True
    return not (fields and fields[0] in ("Z", "X"))


# {
#   "責務": "RunnerPolicyとRunnerRequestの不正値がValueErrorになることを確かめる",
#   "フィールド": {}
# }
class RunnerPolicyValidationTest(FakeCliTestCase):
    def test_invalid_policies_raise_value_error(self) -> None:
        exe = sys.executable
        cases = [
            {"argv": ("python", "x")},  # 相対パス
            {"argv": ()},  # 空のargv
            {"argv": (exe, "")},  # 空文字
            {"argv": (str(self.tmp / "none.exe"),)},  # 実在しない
            {"cwd": self.tmp / "no-such-dir"},
            {"env_allowlist": ("ANTHROPIC_API_KEY",)},
            {"env_allowlist": ("claude_code_user_email",)},
            {"timeout_s": 0},
            {"timeout_s": 601},
            {"grace_s": 6},
            {"grace_s": -1},
        ]
        for override in cases:
            with self.subTest(override=override):
                with self.assertRaises(ValueError):
                    self.policy("ok", **override)

    def test_invalid_request_id_raises(self) -> None:
        with self.assertRaises(ValueError):
            RunnerRequest(request_id="bad id!")


# {
#   "責務": "fake CLIで起動・停止・出力検査の振る舞いを確かめる",
#   "フィールド": {}
# }
class RunnerBehaviourTest(FakeCliTestCase):
    # {
    #   "責務": "停止処理の実時間の待ちが決めた上限で呼ばれたことを確かめる",
    #   "処理": ["停止開始時に子が生きていれば猶予(POSIXは強制終了の確認も)の上限と一致するか調べる", "終了済みなら猶予待ちが無いか調べる", "グループ消滅待ちの上限を調べる"],
    #   "引数": {"stop": "recorded_stopsの1件"},
    #   "戻り値": []
    # }
    def assert_stop_waits_bounded(self, stop: tuple) -> None:
        _, _, grace_s, polled, waits, group_waits = stop
        kill_wait = spd_host_process.KILL_WAIT_SECONDS
        if os.name == "nt":
            self.assertEqual(waits, [grace_s] if polled is None else [])
            self.assertEqual(group_waits, [])
        elif polled is None:
            self.assertEqual(waits, [grace_s, kill_wait])
            self.assertEqual(group_waits, [kill_wait])
        else:
            # 終了済みでも孫が残る場合だけ強制停止の確認を待つ
            self.assertIn(waits, ([], [kill_wait]))
            self.assertEqual(group_waits, waits)

    def test_ok(self) -> None:
        result = self.runner.run(self.policy("ok"), RunnerRequest("r-1", "hello"))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.value, {"answer": 42})
        self.assertEqual(result.request_id, "r-1")
        self.assertEqual(result.cleanup, "clean")
        self.assertEqual(result.exit_code, 0)
        self.assertIsNone(result.error_code)

    def test_validator_rejection(self) -> None:
        request = RunnerRequest("r-2", "", validator=lambda _v: "bad_schema")
        result = self.runner.run(self.policy("ok"), request)
        self.assertEqual(result.status, "invalid_output")
        self.assertEqual(result.error_code, "bad_schema")
        self.assertIsNone(result.value)

    def test_invalid_outputs(self) -> None:
        for mode in ("badjson", "list", "empty"):
            with self.subTest(mode=mode):
                result = self.runner.run(self.policy(mode), RunnerRequest("r-3"))
                self.assertEqual(result.status, "invalid_output")
                self.assertIsNone(result.value)

    # {
    #   "責務": "NaN・Infinityを含む出力がinvalid_outputになることを確かめる",
    #   "処理": ["非有限数を出すfake CLIを走らせる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_non_finite_numbers_are_invalid(self) -> None:
        for mode in ("nan", "inf"):
            with self.subTest(mode=mode):
                result = self.runner.run(self.policy(mode), RunnerRequest("r-nan"))
                self.assertEqual(result.status, "invalid_output")
                self.assertEqual(result.error_code, "invalid_json")

    # {
    #   "責務": "スレッド開始の失敗がspawn_failedになり、子が残らないことを確かめる",
    #   "処理": ["Thread.startをRuntimeErrorにして仮想時計で実行する", "結果、仮想時刻0で停止へ移ったこと、戻りが停止処理の上限内で子が残らないことを調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_thread_start_failure_returns_spawn_failed(self) -> None:
        pid_file = self.tmp / "thread_fail_pid.txt"
        policy = self.policy("sleep", str(pid_file), timeout_s=5.0)
        with (
            recorded_stops(SleepClock()) as stops,
            mock.patch.object(
                threading.Thread, "start", side_effect=RuntimeError("no threads")
            ),
        ):
            result = self.runner.run(policy, RunnerRequest("r-ts"))
        self.assertEqual(result.status, "spawn_failed")
        self.assertEqual(result.error_code, "thread_start_failed")
        self.assertIn(result.cleanup, ("clean", "killed"))
        # 期限(5秒)を待たず、すぐ停止へ移って子を残さない
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0][0], 0.0)
        self.assertLessEqual(result.elapsed_ms, STOP_BOUND_S * 1000)
        self.assert_stop_waits_bounded(stops[0])
        self.assertIsNotNone(stops[0][1].poll(), "子プロセスが残っています")

    # {
    #   "責務": "読み取りスレッドが終わらないとき、パイプを閉じずcleanup=failedで戻ることを確かめる",
    #   "処理": ["is_alive を常にTrueにし、joinの期限を記録して実行する", "cleanupがfailed、joinが上限つき、停止後の戻りが上限内、出力パイプが開いたままか調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stuck_reader_is_not_closed_and_cleanup_failed(self) -> None:
        policy = self.policy("ok", timeout_s=30.0)
        clock = SleepClock()
        joins: list[float | None] = []
        real_join = threading.Thread.join

        # {
        #   "責務": "joinの期限を記録して本来のjoinを呼ぶ",
        #   "処理": ["期限を記録する", "本来のjoinを呼ぶ"],
        #   "引数": {"thread": "対象のスレッド", "timeout": "期限秒"},
        #   "戻り値": []
        # }
        def recording_join(thread, timeout=None):
            joins.append(timeout)
            real_join(thread, timeout)

        with (
            recorded_stops(clock) as stops,
            mock.patch.object(threading.Thread, "is_alive", return_value=True),
            mock.patch.object(threading.Thread, "join", recording_join),
        ):
            result = self.runner.run(policy, RunnerRequest("r-stuck", "x"))
        process = stops[0][1]
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        self.assertEqual(result.cleanup, "failed")
        self.assertEqual(joins, [runner_module.JOIN_TIMEOUT_S] * 3)
        # 子の起動時間は含めず、停止処理以降の時間だけを見る
        self.assertLessEqual(result.elapsed_ms, (stops[0][0] + STOP_BOUND_S) * 1000)
        self.assert_stop_waits_bounded(stops[0])
        self.assertFalse(process.stdout.closed)
        self.assertFalse(process.stderr.closed)

    def test_nonzero_exit(self) -> None:
        result = self.runner.run(self.policy("exit1"), RunnerRequest("r-4"))
        self.assertEqual(result.status, "nonzero_exit")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("boom-error", result.stderr_excerpt)

    # {
    #   "責務": "期限で停止へ移り、猶予を渡して子を残さず戻ることを、実時間の上限に依存せず確かめる",
    #   "処理": ["runnerの時計をsleepした分だけ進む時計に差し替える", "停止処理を呼んだ時刻と引数を記録して実行する", "状態・停止時刻・猶予・子の終了を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_timeout(self) -> None:
        policy = self.policy("sleep", timeout_s=0.5, grace_s=0.3)
        with recorded_stops(SleepClock()) as stops:
            result = self.runner.run(policy, RunnerRequest("r-5"))
        self.assertEqual(result.status, "timeout")
        self.assertIsNone(result.exit_code)
        self.assertIn(result.cleanup, ("clean", "killed"))
        self.assertEqual(len(stops), 1)
        stopped_at, process, grace_s = stops[0][:3]
        self.assert_stop_waits_bounded(stops[0])
        # 期限の直後(ポーリング1回以内)に停止へ移る
        self.assertGreaterEqual(stopped_at, 0.5)
        self.assertLessEqual(stopped_at, 0.5 + 2 * runner_module.POLL_INTERVAL_S)
        self.assertEqual(grace_s, 0.3)
        # 停止処理まで含めて戻りが上限内(仮想時刻なので負荷に左右されない)
        bound = 0.5 + 2 * runner_module.POLL_INTERVAL_S
        bound += runner_module.JOB_SETTLE_S + runner_module.KILL_CONFIRM_S
        self.assertLessEqual(result.elapsed_ms, bound * 1000)
        self.assertIsNotNone(process.poll(), "子プロセスが残っています")

    # {
    #   "責務": "取消が立った直後に停止へ移り、子を残さず戻ることを確かめる",
    #   "処理": ["仮想時刻0.3秒で立つ取消を渡して実行する", "状態・停止時刻・戻り時刻・子の終了を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_cancel(self) -> None:
        clock = SleepClock()
        with recorded_stops(clock) as stops:
            result = self.runner.run(
                self.policy("sleep", timeout_s=5.0),
                RunnerRequest("r-6"),
                ClockCancel(clock, 0.3),
            )
        self.assertEqual(result.status, "cancelled")
        self.assertIn(result.cleanup, ("clean", "killed"))
        self.assertEqual(len(stops), 1)
        stopped_at, process = stops[0][0], stops[0][1]
        self.assertGreaterEqual(stopped_at, 0.3)
        self.assertLessEqual(stopped_at, 0.3 + 2 * runner_module.POLL_INTERVAL_S)
        self.assertLessEqual(result.elapsed_ms, (stopped_at + STOP_BOUND_S) * 1000)
        self.assert_stop_waits_bounded(stops[0])
        self.assertIsNotNone(process.poll(), "子プロセスが残っています")

    # {
    #   "責務": "期限切れで停止したとき孫プロセスも残らないことを確かめる",
    #   "処理": ["孫のpidが書かれるまで期限を進めない時計で実行する", "状態と孫の終了を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_grandchild_is_not_left_behind(self) -> None:
        pid_file = self.tmp / "grandchild.pid"
        policy = self.policy("grandchild", str(pid_file), timeout_s=1.5, grace_s=0.3)
        clock = GatedClock(lambda: pid_file.exists() and pid_file.stat().st_size > 0)
        with mock.patch.object(runner_module, "time", clock):
            result = self.runner.run(policy, RunnerRequest("r-7"))
        self.assertEqual(result.status, "timeout")
        self.assertIn(result.cleanup, ("clean", "killed"))
        pid = int(pid_file.read_text())
        deadline = time.monotonic() + 2.0
        while pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(pid_alive(pid), "孫プロセスが残っています")

    # {
    #   "責務": "標準出力の超過で、子の終了や期限を待たずに停止することを確かめる",
    #   "処理": ["大量出力する子を実行する", "状態と抜粋の長さ、停止時点で子が生きていたことを調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stdout_limit(self) -> None:
        policy = self.policy("bigout", max_stdout_bytes=100_000, timeout_s=30.0)
        with recorded_stops(SleepClock()) as stops:
            result = self.runner.run(policy, RunnerRequest("r-8"))
        self.assertEqual(result.status, "output_too_large")
        self.assertLessEqual(len(result.stdout_excerpt), 2000)
        self.assertEqual(len(stops), 1)
        self.assertLess(stops[0][0], 30.0)
        self.assertIsNone(stops[0][3], "子の自然終了を待っています")

    def test_stderr_limit_does_not_stop(self) -> None:
        policy = self.policy("bigerr", max_stderr_bytes=1000)
        result = self.runner.run(policy, RunnerRequest("r-9"))
        self.assertEqual(result.status, "ok")
        self.assertLessEqual(len(result.stderr_excerpt), 1000)

    def test_stdin_limit_does_not_spawn(self) -> None:
        marker = self.tmp / "marker.txt"
        policy = self.policy("marker", str(marker), max_stdin_bytes=10)
        result = self.runner.run(policy, RunnerRequest("r-10", "x" * 11))
        self.assertEqual(result.status, "stdin_too_large")
        self.assertFalse(marker.exists())

    def test_env_secrets_are_hidden_and_allowlist_works(self) -> None:
        names = (
            "ANTHROPIC_API_KEY",
            "CLAUDE_CODE_USER_EMAIL",
            "AGP_TEST_ALLOWED",
            "AGP_TEST_ABSENT",
        )
        policy = self.policy(
            "env",
            *names,
            env_allowlist=("SYSTEMROOT", "PATH", "AGP_TEST_ALLOWED", "AGP_TEST_ABSENT"),
        )
        patched = {
            "ANTHROPIC_API_KEY": "secret-1",
            "CLAUDE_CODE_USER_EMAIL": "a@example.invalid",
            "AGP_TEST_ALLOWED": "visible",
        }
        with mock.patch.dict(os.environ, patched):
            os.environ.pop("AGP_TEST_ABSENT", None)
            result = self.runner.run(policy, RunnerRequest("r-11"))
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            result.value,
            {
                "ANTHROPIC_API_KEY": None,
                "CLAUDE_CODE_USER_EMAIL": None,
                "AGP_TEST_ALLOWED": "visible",
                "AGP_TEST_ABSENT": None,
            },
        )

    def test_spawn_failed(self) -> None:
        # 実在するが実行できないファイルを指す
        text_file = self.tmp / "not_executable.txt"
        text_file.write_text("x", encoding="utf-8")
        policy = RunnerPolicy(argv=(str(text_file),), cwd=self.cwd, timeout_s=2.0)
        result = self.runner.run(policy, RunnerRequest("r-12"))
        self.assertEqual(result.status, "spawn_failed")
        self.assertIsNone(result.value)

    def test_cleanup_failed_is_demoted_by_caller(self) -> None:
        # 呼び出し側の降格の例。okでもcleanupがfailedなら結果を採用しない
        def adopt(res: RunnerResult) -> dict | None:
            if res.status != "ok" or res.cleanup == "failed":
                return None
            return res.value

        good = self.runner.run(self.policy("ok"), RunnerRequest("r-13"))
        self.assertEqual(adopt(good), {"answer": 42})
        bad = RunnerResult(
            request_id="r-13",
            status="ok",
            exit_code=0,
            value={"answer": 42},
            error_code=None,
            stdout_excerpt="",
            stderr_excerpt="",
            elapsed_ms=1.0,
            cleanup="failed",
        )
        self.assertIsNone(adopt(bad))

    # {
    #   "責務": "20回連続実行の結果を検査する",
    #   "処理": "20回実行し各回の status と cleanup を検査する。実行時間は p50/p95 を計算して [measure] 行に出力するだけで assert しない",
    #   "引数": [],
    #   "戻り値": [],
    #   "補足": "時間の比率と上限は負荷で変わるため assert しない（#1029）。20回すべてが ok かつ cleanup=clean であることだけを検査する。時間は標準出力の [measure] 行で記録し、検証記録で扱う"
    # }
    def test_twenty_consecutive_runs(self) -> None:
        durations: list[float] = []
        for index in range(20):
            result = self.runner.run(
                self.policy("ok"), RunnerRequest(f"loop-{index}", "x")
            )
            self.assertEqual(result.status, "ok")
            self.assertEqual(result.cleanup, "clean")
            durations.append(result.elapsed_ms)
        # 時間は負荷で変わるため計測値の表示だけに使い、assert には使わない（#1029）
        durations.sort()
        p50 = durations[len(durations) // 2]
        p95 = durations[min(len(durations) - 1, int(len(durations) * 0.95))]
        print(f"\n[measure] 20 runs p50={p50:.0f}ms p95={p95:.0f}ms", file=sys.stderr)


# {
#   "責務": "WindowsのJob集計の遅れを決定論的に再現する偽Jobを提供する",
#   "フィールド": {"created": "作成時刻（monotonic秒）", "busy_s": "この秒数の間は生存数1を返す。0以下なら生存数は常に1（terminate後は0）", "terminate_calls": "terminateが呼ばれた回数"}
# }
class FakeJob:
    # {
    #   "責務": "偽Jobの初期状態を作る",
    #   "引数": {"busy_s": "生存数1を返す秒数。Noneなら作成直後から0.5秒。0以下なら常に1（terminateで0へ）"},
    #   "戻り値": []
    # }
    def __init__(self, busy_s: float | None = 0.5) -> None:
        self.created = time.monotonic()
        self.busy_s = busy_s
        self.terminate_calls = 0
        self.terminated = False

    # {
    #   "責務": "Jobの生存数を返す（集計の遅れを模擬する）",
    #   "処理": ["terminate後は0", "busy_sが正なら作成からbusy_s秒は1、その後0", "busy_sが0以下なら1"],
    #   "引数": [],
    #   "戻り値": {"count": "生存数"}
    # }
    def active_count(self) -> int:
        if self.terminated:
            return 0
        if self.busy_s is not None and self.busy_s <= 0:
            return 1
        busy_s = 0.5 if self.busy_s is None else self.busy_s
        return 1 if time.monotonic() - self.created < busy_s else 0

    # {
    #   "責務": "強制終了の呼び出しを数え、以後の生存数を0にする",
    #   "処理": ["呼び出し回数を増やす", "terminated を立てる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def terminate(self) -> None:
        self.terminate_calls += 1
        self.terminated = True


# {
#   "責務": "_stop_treeがJOB_SETTLE_S待ちを行い、親終了後のJob集計の遅れを生存と誤認しないことを、FakeJobで決定論的に検査する",
#   "フィールド": {},
#   "補足": ["FakeJobを使うテストであり、実プロセスのJob集計には依存しない", "テストは2件: 0になるまで待つ場合と、生存が続く場合"]
# }
class StopTreeSettleTest(unittest.TestCase):
    # {
    #   "責務": "親終了後にJob集計が遅れても、0になれば clean で terminate しないことを確かめる",
    #   "処理": ["親が終了済みのPopenを作る", "生存数が0.5秒後に0になる偽Jobで _stop_tree を呼ぶ", "結果とterminate回数を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_late_job_count_settles_to_clean_without_terminate(self) -> None:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        job = FakeJob(busy_s=0.5)
        cleanup = _stop_tree(process, job, 0.3)  # type: ignore[arg-type]
        self.assertEqual(cleanup, "clean")
        self.assertEqual(job.terminate_calls, 0)

    # {
    #   "責務": "親終了後も子孫が残る場合は、JOB_SETTLE_S待った後に強制終了して killed になることを確かめる",
    #   "処理": ["親が終了済みのPopenを作る", "terminateするまで生存数1の偽Jobで sleepした分だけ進む時計を使って _stop_tree を呼ぶ", "仮想の経過秒とterminate回数を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_surviving_descendant_is_killed_after_settle(self) -> None:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        job = FakeJob(busy_s=0)  # 0以下: terminateまで生存数は1
        clock = SleepClock()
        with mock.patch.object(runner_module, "time", clock):
            cleanup = _stop_tree(process, job, 0.3)  # type: ignore[arg-type]
        elapsed = clock.now
        self.assertEqual(cleanup, "killed")
        self.assertGreaterEqual(job.terminate_calls, 1)
        self.assertGreaterEqual(elapsed, JOB_SETTLE_S)
        self.assertLess(elapsed, JOB_SETTLE_S + KILL_CONFIRM_S)


if __name__ == "__main__":
    unittest.main()
