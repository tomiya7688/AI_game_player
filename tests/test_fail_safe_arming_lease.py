import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_game_player.fail_safe_runtime import (
    FailSafeConfig,
    FailSafeRuntime,
    FailSafeState,
    run_external_watchdog,
)

TTL = 0.75


# {
#   "責務": "実時間を使わずにlease期限を進める",
#   "フィールド": "value: 現在の秒"
# }
class FakeClock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


# {
#   "責務": "arm中の遅いI/O・process起動でleaseが失効しないことと停止条件の不変を固定する（Issue #794）",
#   "フィールド": "root: 状態directory、clock: 偽時計、runtime: 対象、spawn: watchdog起動中に実行する台本"
# }
@patch("ai_game_player.fail_safe_runtime._windows_target_matches", return_value=True)
class ArmingLeaseTests(unittest.TestCase):
    # {
    #   "責務": "偽時計と偽watchdog起動を持つRuntimeを用意する",
    #   "処理": "process起動と実時間のheartbeat threadを置き換え、後始末を登録する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.clock = FakeClock()
        self.runtime = FailSafeRuntime(
            self.root, FailSafeConfig(), clock=self.clock, external_watchdog=True
        )
        self.spawn = lambda: None
        watchdog = self.runtime._watchdog
        for name, replacement in (
            ("start", lambda: self.spawn()),
            ("stop", lambda: None),
        ):
            patcher = patch.object(watchdog, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        # heartbeat threadは実時間で動くため止め、台本から別threadで呼ぶ。
        patcher = patch.object(self.runtime, "_start_heartbeat_locked")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.runtime.close)

    # {
    #   "責務": "指定した方法でarmする",
    #   "処理": "自processを対象にinitializeまたはrearmを呼ぶ",
    #   "引数": "method: initializeまたはrearm",
    #   "戻り値": "なし"
    # }
    def arm(self, method: str = "initialize") -> None:
        getattr(self.runtime, method)(target_pid=os.getpid(), target_handle=1)

    # {
    #   "責務": "heartbeat thread相当が使うRuntime lockが空いていることを確認する",
    #   "処理": "別threadで待たずに取得を試みる。時間の上限を使わないので負荷に依存しない",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def assert_lock_free(self) -> None:
        acquired = []

        def probe() -> None:
            got = self.runtime._lock.acquire(blocking=False)
            if got:
                self.runtime._lock.release()
            acquired.append(got)

        thread = threading.Thread(target=probe)
        thread.start()
        thread.join()
        self.assertTrue(acquired[0], "runtime lock is held while the watchdog starts")

    # {
    #   "責務": "TTLを超えるprocess起動を、heartbeatと監視の読取つきで再現する",
    #   "処理": "各周期でwatchdogを1回実行し、時計を進めてheartbeatで更新する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def slow_spawn(self) -> None:
        for _ in range(8):
            self.assertEqual(
                run_external_watchdog(
                    self.root, max_runtime_seconds=0, clock=self.clock
                ),
                0,
            )
            self.clock.value += TTL / 3
            self.assert_lock_free()
            self.assertTrue(self.runtime.heartbeat())

    # {
    #   "責務": "arm後に観測とcommandが受理されることを確認する",
    #   "処理": "観測を記録し、commandを作って判定する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def assert_admits_after_observation(self) -> None:
        self.assertTrue(self.runtime.record_observation())
        command = self.runtime.make_command(
            "a", target_pid=os.getpid(), target_handle=1
        )
        self.assertTrue(self.runtime.check_command(command).allowed)

    def test_slow_watchdog_start_keeps_lease_renewable(self, _matches):
        for method in ("initialize", "rearm"):
            with self.subTest(method=method):
                if method == "rearm":
                    self.spawn = lambda: None
                    self.runtime.safe_idle()
                self.spawn = self.slow_spawn
                self.arm(method)
                self.assert_admits_after_observation()

    def test_slow_journal_does_not_consume_the_lease(self, _matches):
        original = self.runtime.journal.record

        def slow_record(*args, **kwargs):
            original(*args, **kwargs)
            self.clock.value += TTL * 2

        with patch.object(self.runtime.journal, "record", slow_record):
            self.arm()
        self.assert_admits_after_observation()

    def test_no_command_is_admitted_until_arming_finishes(self, _matches):
        decisions = []

        def spawn():
            self.assert_lock_free()
            self.assertTrue(self.runtime.record_observation())
            command = self.runtime.make_command(
                "a", target_pid=os.getpid(), target_handle=1
            )
            decisions.append(self.runtime.check_command(command))

        self.spawn = spawn
        self.arm()
        self.assertFalse(decisions[0].allowed)
        self.assertEqual(decisions[0].code, "runtime_not_active")
        self.assert_admits_after_observation()

    def test_stop_during_watchdog_start_is_kept(self, _matches):
        def spawn():
            self.assert_lock_free()
            self.runtime.emergency_stop("user")

        self.spawn = spawn
        with self.assertRaisesRegex(RuntimeError, "stopped while arming"):
            self.arm()
        self.assertEqual(self.runtime.state, FailSafeState.EMERGENCY_STOP)
        self.assertEqual(self.runtime.lease_store.read()["state"], "emergency_stop")

    def test_watchdog_start_failure_stops_the_runtime(self, _matches):
        def spawn():
            raise OSError("spawn failed")

        self.spawn = spawn
        with self.assertRaises(OSError):
            self.arm()
        self.assertEqual(self.runtime.state, FailSafeState.RECOVERY_REQUIRED)
        self.assertEqual(self.runtime.reason, "watchdog_start_failed")

    def test_lease_without_renewal_still_expires(self, _matches):
        self.arm()
        self.clock.value += TTL + 0.001
        self.assertFalse(self.runtime.record_observation())
        self.assertEqual(self.runtime.reason, "lease_expired")


if __name__ == "__main__":
    unittest.main()
