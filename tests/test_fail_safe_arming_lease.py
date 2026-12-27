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

    # {
    #   "責務": "停止後の状態で入力もleaseの延長も受け付けないことを確認する",
    #   "処理": "arm中の印、heartbeat、観測、commandを照合する",
    #   "引数": "state: 期待する停止状態",
    #   "戻り値": "なし"
    # }
    def assert_stays_stopped(self, state: FailSafeState) -> None:
        self.assertFalse(self.runtime._arming)
        self.assertTrue(self.runtime._heartbeat_shutdown.is_set())
        self.runtime.heartbeat()
        self.runtime.record_observation()
        command = self.runtime.make_command(
            "a", target_pid=os.getpid(), target_handle=1
        )
        self.assertFalse(self.runtime.check_command(command).allowed)
        self.assertEqual(self.runtime.state, state)
        self.assertEqual(self.runtime.lease_store.read()["state"], state.value)

    # {
    #   "責務": "指定threadが_arm_lockの取得を始めたことを通知するlockへ差し替える",
    #   "処理": "元のlockを包み、対象thread名の取得開始時にeventを立てる",
    #   "引数": "name: 対象thread名、reached: 通知先",
    #   "戻り値": "なし"
    # }
    def watch_arm_lock(self, name: str, reached: threading.Event) -> None:
        original = self.runtime._arm_lock

        class Watched:
            def __enter__(self) -> None:
                if threading.current_thread().name == name:
                    reached.set()
                original.acquire()

            def __exit__(self, *_: object) -> None:
                original.release()

        self.runtime._arm_lock = Watched()

    def test_close_during_watchdog_start_stops_the_new_watchdog(self, _matches):
        for method in ("initialize", "rearm"):
            with self.subTest(method=method):
                self.setUp()
                alive = []
                reached = threading.Event()
                closer = threading.Thread(target=self.runtime.close, name="closer")

                def start():
                    closer.start()
                    # closeが監視を止めるか、arm終了待ちに入るまで進めてから起動を完了する。
                    self.assertTrue(reached.wait(10))
                    alive.append(True)

                def stop():
                    alive.clear()
                    if threading.current_thread() is closer:
                        reached.set()

                self.watch_arm_lock("closer", reached)
                watchdog = self.runtime._watchdog
                with patch.object(watchdog, "start", start):
                    with patch.object(watchdog, "stop", stop):
                        with self.assertRaisesRegex(RuntimeError, "while arming"):
                            self.arm(method)
                        closer.join(10)
                self.assertFalse(closer.is_alive())
                self.assertEqual(alive, [], "watchdog survived close")
                self.assert_stays_stopped(FailSafeState.SAFE_IDLE)

    def test_rearm_waiting_before_a_stop_does_not_revive(self, _matches):
        reached = threading.Event()
        errors = []
        starts = []

        def queued_rearm():
            try:
                self.arm("rearm")
            except RuntimeError as error:
                errors.append(str(error))

        waiter = threading.Thread(target=queued_rearm, name="waiter")

        def spawn():
            starts.append(True)
            if len(starts) == 1:
                waiter.start()
                self.assertTrue(reached.wait(10))
                self.runtime.emergency_stop("user")

        self.watch_arm_lock("waiter", reached)
        self.spawn = spawn
        with self.assertRaisesRegex(RuntimeError, "while arming"):
            self.arm("rearm")
        waiter.join(10)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(errors, ["safety lease was stopped before re-arm"])
        self.assertEqual(len(starts), 1)
        self.assert_stays_stopped(FailSafeState.EMERGENCY_STOP)

    def test_unreadable_confirmation_stops_the_runtime(self, _matches):
        for method in ("initialize", "rearm"):
            with self.subTest(method=method):
                self.setUp()
                original = self.runtime.lease_store.read
                failures = []

                def read():
                    if failures:
                        raise failures.pop()
                    return original()

                self.spawn = lambda: failures.append(TimeoutError("lease busy"))
                with patch.object(self.runtime.lease_store, "read", read):
                    with self.assertRaises(TimeoutError):
                        self.arm(method)
                self.assertEqual(self.runtime.reason, "arming_check_failed")
                self.assert_stays_stopped(FailSafeState.RECOVERY_REQUIRED)

    def test_heartbeat_start_failure_stops_the_runtime(self, _matches):
        with patch.object(
            self.runtime, "_start_heartbeat_locked", side_effect=OSError("thread")
        ):
            with self.assertRaises(OSError):
                self.arm()
        self.assertEqual(self.runtime.reason, "heartbeat_start_failed")
        self.assert_stays_stopped(FailSafeState.RECOVERY_REQUIRED)

    def test_stop_during_watchdog_start_is_kept(self, _matches):
        def spawn():
            self.assert_lock_free()
            self.runtime.emergency_stop("user")

        self.spawn = spawn
        with self.assertRaisesRegex(RuntimeError, "stopped while arming"):
            self.arm()
        self.assert_stays_stopped(FailSafeState.EMERGENCY_STOP)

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
