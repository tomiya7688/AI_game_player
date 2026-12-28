"""Issue #1209: 停止した既定の緊急停止監視の再起動とfail-closedを試験する。

実キー入力・実画面は使わない。監視のpollerは注入した関数、OS判定は
safety_guard.os の差し替えで与える。既定の緊急停止と _DEFAULT_MONITOR は
各試験の前後に保存・復元する。
"""

import os
import time
import unittest
from unittest import mock

from ai_game_player import safety_guard
from ai_game_player.models import ActionCandidate
from ai_game_player.safety_guard import (
    EmergencyStopMonitor,
    SafetyGuard,
    SafetyGuardConfig,
    default_emergency_stop,
    ensure_default_emergency_monitor,
)


# {
#   "責務": ["_NtOsProxy: safety_guard の os を、name だけ nt に見せる代理にする"],
#   "処理": ["name を nt に固定し、それ以外の属性は実際の os へ委譲する"],
#   "フィールド": ["name: 常に nt を返す文字列"],
#   "引数": [],
#   "戻り値": ["_NtOsProxy: os の代わりに使う代理"]
# }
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

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("user32 unavailable")
            return False

        stop = default_emergency_stop()
        with self._use_poller(flaky):
            first = ensure_default_emergency_monitor()
            self.assertTrue(_wait_until(stop.is_triggered))
            self.assertTrue(_wait_until(lambda: not first.is_running()))
            self.assertEqual(stop.reason, "emergency stop monitor failed")
            restarted = ensure_default_emergency_monitor()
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


if __name__ == "__main__":
    unittest.main()
