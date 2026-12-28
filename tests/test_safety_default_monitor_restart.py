"""Issue #1209: 停止した既定の緊急停止監視の再起動とfail-closedを試験する。

実キー入力・実画面は使わない。監視のpollerは注入した関数、OS判定は
safety_guard.os の差し替えで与える。既定の緊急停止と _DEFAULT_MONITOR は
各試験の前後に保存・復元する。
"""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player import safety_guard
from ai_game_player.action_executor import ActionExecutor
from ai_game_player.models import ActionCandidate
from ai_game_player.safety_guard import (
    EmergencyStop,
    EmergencyStopMonitor,
    SafetyGuard,
    SafetyGuardConfig,
    default_emergency_stop,
    ensure_default_emergency_monitor,
)


# {
#   "責務": ["_BrokenMonitor: 開始時に例外を出す監視の代用を提供し、起動失敗を再現する"],
#   "フィールド": ["stop: 対象の緊急停止"]
# }
class _BrokenMonitor:
    """開始時に例外を出す監視の代用（起動失敗の再現用）。"""

    def __init__(self, stop):
        self.stop = stop

    # {
    #   "責務": ["start: 監視の開始が失敗する状況を再現する"],
    #   "処理": ["常にRuntimeErrorを出す"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["RuntimeError: 常に送出する"]
    # }
    def start(self):
        raise RuntimeError("can't start new thread")

    # {
    #   "責務": ["is_running: 起動に失敗した監視は動いていないと返す"],
    #   "処理": ["常にFalseを返す"],
    #   "引数": [],
    #   "戻り値": ["bool: 常にFalse"]
    # }
    def is_running(self):
        return False


# {
#   "責務": ["_NtOsProxy: safety_guard の os を、name だけ nt に見せる代理にする"],
#   "処理": ["name を nt に固定し、それ以外の属性は実際の os へ委譲する"],
#   "フィールド": ["name: 常に nt を返す文字列"],
#   "引数": [],
#   "戻り値": ["_NtOsProxy: os の代わりに使う代理"]
# }
class _BrokenMonitor:
    """開始時に例外を出す監視の代用（起動失敗の再現用）。"""

    def __init__(self, stop):
        self.stop = stop

    def start(self):
        raise RuntimeError("can't start new thread")

    def is_running(self):
        return False


class _NtOsProxy:
    name = "nt"

    def __getattr__(self, attr):
        return getattr(os, attr)


# {
#   "責務": ["_wait_until: 条件が真になるかタイムアウトまで短く待つ"],
#   "処理": ["条件を5ms間隔で確認し、真になった時点か期限で戻る"],
#   "引数": ["predicate: 引数なしで真偽を返す関数, timeout: 秒の上限"],
#   "戻り値": ["bool: 最後に確認した条件の真偽"]
# }
def _wait_until(predicate, timeout=1.0):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.005)
    return predicate()


# {
#   "責務": ["既定の緊急停止監視が停止した後の再起動と、失敗時の緊急停止を試験する"],
#   "フィールド": ["_saved_monitor: 試験前の既定の監視", "_created: 試験で作った監視"]
# }
class DefaultMonitorRestartTests(unittest.TestCase):
    # {
    #   "責務": ["setUp: 既定の監視と緊急停止の現状を保存し、試験用の状態にする"],
    #   "処理": ["_DEFAULT_MONITORを空にし、緊急停止を解除し、OS判定をnt扱いにする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        stop = default_emergency_stop()
        self._saved_monitor = safety_guard._DEFAULT_MONITOR
        self._saved_triggered = stop.is_triggered()
        self._saved_reason = stop.reason
        self._created = []
        safety_guard._DEFAULT_MONITOR = None
        stop.rearm()
        self._os_patch = mock.patch.object(safety_guard, "os", _NtOsProxy())
        self._os_patch.start()

    # {
    #   "責務": ["tearDown: 試験で作った監視を止め、既定の共有状態を元へ戻す"],
    #   "処理": ["作った監視を停止し、_DEFAULT_MONITORと緊急停止の状態を復元する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def tearDown(self):
        self._os_patch.stop()
        for monitor in self._created:
            monitor.stop()
        with safety_guard._DEFAULT_MONITOR_LOCK:
            safety_guard._DEFAULT_MONITOR = self._saved_monitor
        stop = default_emergency_stop()
        stop.rearm()
        if self._saved_triggered:
            stop.trigger(self._saved_reason)

    # {
    #   "責務": ["_use_poller: 監視のpollerを注入した実スレッドの監視を生成させる"],
    #   "処理": ["EmergencyStopMonitorの生成を差し替え、作った監視を後始末用に記録する"],
    #   "引数": ["poller: 引数なしで押下の真偽を返す関数"],
    #   "戻り値": ["unittest.mock._patch: with で使う差し替え"]
    # }
    def _use_poller(self, poller):
        def factory(stop):
            monitor = EmergencyStopMonitor(stop, poller=poller, interval_seconds=0.01)
            self._created.append(monitor)
            return monitor

        return mock.patch.object(
            safety_guard, "EmergencyStopMonitor", side_effect=factory
        )

    # {
    #   "責務": ["test_stopped_monitor_is_restarted: 停止した監視を呼出しで作り直すことを確かめる"],
    #   "処理": ["監視を作って止め、再度呼ぶと新しい生きた監視が返り、緊急停止は立たないことを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stopped_monitor_is_restarted(self):
        with self._use_poller(lambda: False):
            first = ensure_default_emergency_monitor()
            first.stop()
            self.assertFalse(first.is_running())
            second = ensure_default_emergency_monitor()
        self.assertIsNotNone(second)
        self.assertIsNot(second, first)
        self.assertTrue(second.is_running())
        self.assertFalse(default_emergency_stop().is_triggered())

    # {
    #   "責務": ["test_alive_monitor_is_reused: 生きている監視は作り直さないことを確かめる"],
    #   "処理": ["2回呼び、同じ監視が返ることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_alive_monitor_is_reused(self):
        with self._use_poller(lambda: False):
            first = ensure_default_emergency_monitor()
            second = ensure_default_emergency_monitor()
        self.assertIs(first, second)
        self.assertEqual(len(self._created), 1)

    # {
    #   "責務": ["test_restart_does_not_clear_triggered_stop: 再起動が既に立った緊急停止を解除しないことを確かめる"],
    #   "処理": ["緊急停止を立て、死んだ監視を置いてから呼び、停止の状態と理由が残ることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_restart_does_not_clear_triggered_stop(self):
        stop = default_emergency_stop()
        stop.trigger("F12 emergency stop")
        dead = EmergencyStopMonitor(stop, poller=lambda: False, interval_seconds=0.01)
        safety_guard._DEFAULT_MONITOR = dead
        with self._use_poller(lambda: False):
            restarted = ensure_default_emergency_monitor()
        self.assertIsNotNone(restarted)
        self.assertIsNot(restarted, dead)
        self.assertTrue(stop.is_triggered())
        self.assertEqual(stop.reason, "F12 emergency stop")

    # {
    #   "責務": ["test_poller_failure_then_restart_keeps_stop: poller失敗で止まった監視が再起動され、停止は残ることを確かめる"],
    #   "処理": ["1回目のpollerだけ例外にし、監視が緊急停止を立てて終了した後に呼び直す。再起動後も理由が残ることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_poller_failure_then_restart_keeps_stop(self):
        calls = []
        go = threading.Event()

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                # 監視が呼出元へ返ってから失敗させ、戻り値をNoneにしない
                go.wait(timeout=5)
                raise RuntimeError("user32 unavailable")
            return False

        stop = default_emergency_stop()
        try:
            with self._use_poller(flaky):
                first = ensure_default_emergency_monitor()
                self.assertIsNotNone(first)
                go.set()
                self.assertTrue(_wait_until(stop.is_triggered))
                self.assertTrue(_wait_until(lambda: not first.is_running()))
                self.assertEqual(stop.reason, "emergency stop monitor failed")
                restarted = ensure_default_emergency_monitor()
        finally:
            go.set()
        self.assertIsNotNone(restarted)
        self.assertIsNot(restarted, first)
        self.assertTrue(restarted.is_running())
        self.assertTrue(stop.is_triggered())
        self.assertEqual(stop.reason, "emergency stop monitor failed")

    # {
    #   "責務": ["test_restart_failure_is_fail_closed: 作り直しに失敗したら監視ありと返さず緊急停止を立てることを確かめる"],
    #   "処理": ["startが例外を出す監視に差し替えて呼び、Noneと緊急停止・理由を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_restart_failure_is_fail_closed(self):
        class _BrokenMonitor:
            def __init__(self, stop):
                self.stop = stop

            def start(self):
                raise RuntimeError("can't start new thread")

            def is_running(self):
                return False

        with mock.patch.object(safety_guard, "EmergencyStopMonitor", _BrokenMonitor):
            result = ensure_default_emergency_monitor()
        stop = default_emergency_stop()
        self.assertIsNone(result)
        self.assertIsNone(safety_guard._DEFAULT_MONITOR)
        self.assertTrue(stop.is_triggered())
        self.assertEqual(stop.reason, "emergency stop monitor could not start")

    # {
    #   "責務": ["test_guard_blocks_after_fail_closed: fail-closed後にSafetyGuardが行動を許可しないことを確かめる"],
    #   "処理": ["起動失敗で緊急停止を立て、既定の緊急停止を使うガードで候補を検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_guard_blocks_after_fail_closed(self):
        class _BrokenMonitor:
            def __init__(self, stop):
                self.stop = stop

            def start(self):
                raise RuntimeError("can't start new thread")

            def is_running(self):
                return False

        with mock.patch.object(safety_guard, "EmergencyStopMonitor", _BrokenMonitor):
            ensure_default_emergency_monitor()
        guard = SafetyGuard(
            SafetyGuardConfig(require_target=False, require_foreground=False),
            emergency_stop=default_emergency_stop(),
            native_validator=None,
        )
        decision = guard.check(ActionCandidate("go", "click", "GO", 100, 100))
        self.assertFalse(decision.allowed)

    # {
    #   "責務": ["test_is_running_reflects_thread_state: is_runningがスレッドの状態を正しく返すことを確かめる"],
    #   "処理": ["未開始・開始後・停止後の順に確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_is_running_reflects_thread_state(self):
        monitor = EmergencyStopMonitor(
            default_emergency_stop(), poller=lambda: False, interval_seconds=0.01
        )
        self.assertFalse(monitor.is_running())
        monitor.start()
        self.assertTrue(monitor.is_running())
        monitor.stop()
        self.assertFalse(monitor.is_running())

    # {
    #   "責務": ["test_stale_read_keeps_existing_reason: 古い確認結果で既存の停止理由を上書きしないことを確かめる"],
    #   "処理": ["停止理由を立てた後、is_triggeredが未設定を返す状況で監視の作り直しを失敗させ、理由が残ることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stale_read_keeps_existing_reason(self):
        stop = default_emergency_stop()
        stop.trigger("F12 emergency stop")
        with (
            mock.patch.object(safety_guard, "EmergencyStopMonitor", _BrokenMonitor),
            mock.patch.object(EmergencyStop, "is_triggered", return_value=False),
        ):
            self.assertIsNone(ensure_default_emergency_monitor())
        self.assertEqual(stop.reason, "F12 emergency stop")

    # {
    #   "責務": ["test_rearm_refused_while_monitor_unavailable: 監視を復旧できない間は緊急停止の解除を拒否することを確かめる"],
    #   "処理": ["監視の作り直しを失敗させたうえで解除を呼び、例外と停止の継続を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rearm_refused_while_monitor_unavailable(self):
        stop = default_emergency_stop()
        stop.trigger("F12 emergency stop")
        with mock.patch.object(safety_guard, "EmergencyStopMonitor", _BrokenMonitor):
            with self.assertRaisesRegex(
                RuntimeError, "emergency_stop_monitor_unavailable"
            ):
                safety_guard.rearm_default_emergency_stop()
        self.assertTrue(stop.is_triggered())
        self.assertEqual(stop.reason, "F12 emergency stop")

    # {
    #   "責務": ["test_retry_after_start_failure_keeps_stop_until_explicit_rearm: 起動失敗後の再試行で停止が残り、明示の解除だけで解けることを確かめる"],
    #   "処理": ["1回目の起動を失敗させ、2回目の呼出しで監視が動いても停止は残ることを確認し、解除で停止が消えることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_retry_after_start_failure_keeps_stop_until_explicit_rearm(self):
        stop = default_emergency_stop()
        calls = []

        def factory(stop_arg):
            calls.append(1)
            if len(calls) == 1:
                return _BrokenMonitor(stop_arg)
            monitor = EmergencyStopMonitor(
                stop_arg, poller=lambda: False, interval_seconds=0.01
            )
            self._created.append(monitor)
            return monitor

        with mock.patch.object(
            safety_guard, "EmergencyStopMonitor", side_effect=factory
        ):
            self.assertIsNone(ensure_default_emergency_monitor())
            self.assertTrue(stop.is_triggered())
            self.assertEqual(stop.reason, "emergency stop monitor could not start")
            retried = ensure_default_emergency_monitor()
            self.assertIsNotNone(retried)
            self.assertTrue(retried.is_running())
            # 再試行が成功しても停止は解除しない
            self.assertTrue(stop.is_triggered())
            self.assertEqual(stop.reason, "emergency stop monitor could not start")
            safety_guard.rearm_default_emergency_stop()
        self.assertFalse(stop.is_triggered())

    # {
    #   "責務": ["_build_executor: 実入力の実行境界を、OSや実入力に触れずに構築する"],
    #   "処理": ["FailSafeRuntimeを差し替え、監視の確認結果を指定して構築する"],
    #   "引数": ["emergency_stop: 実行境界へ渡す緊急停止", "monitor_ok: 監視の確認結果", "state_dir: 状態保存先"],
    #   "戻り値": ["ActionExecutor: 構築した実行境界"]
    # }
    def _build_executor(self, emergency_stop, monitor_ok, state_dir):
        with (
            mock.patch(
                "ai_game_player.action_executor.FailSafeRuntime", mock.MagicMock()
            ),
            mock.patch(
                "ai_game_player.action_executor.ensure_default_emergency_monitor_for_input",
                return_value=monitor_ok,
            ),
        ):
            return ActionExecutor(
                dry_run=False,
                window_handle=1,
                window_process_id=1,
                emergency_stop=emergency_stop,
                fail_safe_state_directory=Path(state_dir),
            )

    # {
    #   "責務": ["test_executor_triggers_its_own_stop_when_monitor_unavailable: 監視が無い時は実行境界が使う緊急停止も立つことを確かめる"],
    #   "処理": ["独自の緊急停止を渡し、監視の確認を失敗させて構築し、独自の停止が立つことを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_executor_triggers_its_own_stop_when_monitor_unavailable(self):
        custom = EmergencyStop()
        with tempfile.TemporaryDirectory() as tmp:
            self._build_executor(custom, monitor_ok=False, state_dir=tmp)
        self.assertTrue(custom.is_triggered())
        self.assertEqual(custom.reason, "emergency stop monitor could not start")

    # {
    #   "責務": ["test_executor_rearm_refused_when_monitor_unavailable: 監視が無い時は実行境界の緊急停止解除も拒否することを確かめる"],
    #   "処理": ["停止が立った実行境界を監視なしで作り、解除を呼んで例外と停止の継続を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_executor_rearm_refused_when_monitor_unavailable(self):
        custom = EmergencyStop()
        custom.trigger("F12 emergency stop")
        with tempfile.TemporaryDirectory() as tmp:
            executor = self._build_executor(custom, monitor_ok=False, state_dir=tmp)
            with (
                mock.patch(
                    "ai_game_player.action_executor.ensure_default_emergency_monitor_for_input",
                    return_value=False,
                ),
                self.assertRaisesRegex(
                    RuntimeError, "emergency_stop_monitor_unavailable"
                ),
            ):
                executor.rearm_safety()
        self.assertTrue(custom.is_triggered())
        self.assertEqual(custom.reason, "F12 emergency stop")


if __name__ == "__main__":
    unittest.main()
