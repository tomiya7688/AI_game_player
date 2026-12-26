"""lease期限が壁時計の変更に左右されないことを、時間待ちなしで確認する（Issue #1159）。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_game_player import fail_safe_runtime, heartbeat_diagnostic
from ai_game_player.fail_safe_runtime import (
    AtomicJsonStore,
    FailSafeRuntime,
    FailSafeState,
    InputLedger,
    run_external_watchdog,
)


# {
#   "責務": "壁時計と起動起点の時計を別々に動かせる試験用の時計",
#   "フィールド": "wall: 壁時計の秒, boot: 起動起点の秒"
# }
class TwoClocks:
    # {
    #   "責務": "両時計の初期値を決める", "処理": "壁時計は実時刻、起動起点は固定値で始める",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def __init__(self) -> None:
        self.wall = time.time()
        self.boot = 5000.0

    # {
    #   "責務": "実時間の経過を表す", "処理": "両時計を同じ秒だけ進める",
    #   "引数": "seconds: 進める秒", "戻り値": "なし"
    # }
    def elapse(self, seconds: float) -> None:
        self.wall += seconds
        self.boot += seconds


# {
#   "責務": "時計の巻き戻し・進み・旧形式の状態で停止が遅れないことを確認する",
#   "フィールド": "clocks: 試験用の時計, root: 状態directory, released: OSへ送ったはずの解放"
# }
class LeaseClockTests(unittest.TestCase):
    # {
    #   "責務": "時計とOS境界を差し替える", "処理": "moduleのtimeと共有時計を偽物にし、OS入力とprocess確認を止める",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.clocks = TwoClocks()
        self.released: list[int] = []
        fake_time = SimpleNamespace(
            time=lambda: self.clocks.wall,
            sleep=self.clocks.elapse,
            monotonic=lambda: self.clocks.boot,
        )
        for target, value in (
            ("time", fake_time),
            ("fail_safe_clock", lambda: self.clocks.boot),
            ("_process_alive", lambda pid: True),
            ("_windows_target_matches", lambda handle, pid: True),
            ("_release_key_os", lambda key, mode, handle: self.released.append(key)),
            ("_RELEASE_SETTLE_SECONDS", 0.0),
        ):
            patcher = patch.object(fail_safe_runtime, target, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    # {
    #   "責務": "観測済みのactive leaseを作る", "処理": "heartbeatを止めてrearmと観測を行う",
    #   "引数": "なし", "戻り値": "FailSafeRuntime: 実行中のRuntime"
    # }
    def armed(self) -> FailSafeRuntime:
        runtime = FailSafeRuntime(self.root, external_watchdog=False)
        self.addCleanup(runtime.close)
        with patch.object(runtime, "_start_heartbeat_locked"):
            runtime.rearm(target_pid=os.getpid(), target_handle=1)
        self.assertTrue(runtime.record_observation())
        return runtime

    # {
    #   "責務": "watchdogの判定を1回だけ実行する", "処理": "実行上限0秒で起動してleaseを読み直す",
    #   "引数": "なし", "戻り値": "dict: 判定後のlease"
    # }
    def watch_once(self) -> dict[str, object]:
        self.assertEqual(run_external_watchdog(self.root, max_runtime_seconds=0), 0)
        return AtomicJsonStore(self.root / "lease.json").read()

    def test_wall_rollback_does_not_delay_lease_expiry(self) -> None:
        self.armed()
        self.clocks.elapse(1.0)
        self.clocks.wall -= 3600.0
        lease = self.watch_once()
        self.assertEqual(lease["state"], FailSafeState.RECOVERY_REQUIRED.value)
        self.assertEqual(lease["reason"], "lease_expired")

    def test_wall_forward_does_not_change_lease_judgement(self) -> None:
        self.armed()
        self.clocks.wall += 3600.0
        self.assertEqual(self.watch_once()["state"], FailSafeState.ACTIVE.value)
        self.clocks.boot += 1.0
        self.assertEqual(self.watch_once()["reason"], "lease_expired")

    def test_runtime_does_not_extend_expired_lease_after_wall_rollback(self) -> None:
        runtime = self.armed()
        self.clocks.elapse(1.0)
        self.clocks.wall -= 3600.0
        self.assertFalse(runtime.heartbeat())
        self.assertEqual(runtime.reason, "lease_expired")

    def test_legacy_wall_clock_lease_is_stopped(self) -> None:
        later = self.clocks.wall + 3600.0
        AtomicJsonStore(self.root / "lease.json").write(
            {
                "schema": "kadoka-control-lease/v1",
                "state": "active",
                "epoch": "old",
                "owner_pid": 123,
                "lease_expires_at": later,
                "observation_at": self.clocks.wall,
                "observation_expires_at": later,
                "updated_at": self.clocks.wall,
            }
        )
        lease = self.watch_once()
        self.assertEqual(lease["state"], FailSafeState.RECOVERY_REQUIRED.value)
        self.assertEqual(lease["reason"], "unsupported_lease_schema")

    def test_lease_written_in_the_future_of_this_boot_is_stopped(self) -> None:
        self.armed()
        # 再起動で起動起点の時計が戻った状態。
        self.clocks.boot -= 100.0
        lease = self.watch_once()
        self.assertEqual(lease["reason"], "lease_clock_mismatch")

    def test_legacy_ledger_entry_is_released_as_expired(self) -> None:
        self.armed()
        AtomicJsonStore(self.root / "input_ledger.json").write(
            {
                "schema": "kadoka-input-ledger/v1",
                "held_keys": {"65": self.clocks.wall + 3600.0},
                "held_mouse": {},
            }
        )
        self.assertEqual(self.watch_once()["state"], FailSafeState.ACTIVE.value)
        self.assertEqual(self.released, [65])

    def test_hold_ttl_is_not_delayed_by_wall_rollback(self) -> None:
        self.armed()
        InputLedger(self.root / "input_ledger.json").hold_key(65, 0.5)
        self.clocks.elapse(0.6)
        self.clocks.wall -= 3600.0
        self.assertEqual(self.watch_once()["state"], FailSafeState.ACTIVE.value)
        self.assertEqual(self.released, [65])


# {
#   "責務": "heartbeat診断の余裕計算がlease期限と同じく休止中の時間を含むことを確認する",
#   "フィールド": "なし"
# }
class DiagnosticMarginClockTests(unittest.TestCase):
    def test_margin_includes_suspend_on_boottime_platform(self) -> None:
        now = {"boot": 0, "mono": 0}
        fake_time = SimpleNamespace(
            CLOCK_BOOTTIME=7,
            clock_gettime_ns=lambda clock_id: now["boot"],
            monotonic_ns=lambda: now["mono"],
        )
        with patch.object(heartbeat_diagnostic, "time", fake_time):
            recorder = heartbeat_diagnostic.HeartbeatDiagnostics()
            # 2回目の更新から書込完了までに、20msの書込と5秒の休止が入る。
            for renewed, suspend_ns in ((1000.0, 0), (1000.3, 5_000_000_000)):
                row = recorder.begin()
                recorder.mark(row, "renewal_mono_ns")
                recorder.renewal(row, renewed, renewed + 0.75)
                now["mono"] += 20_000_000
                now["boot"] += 20_000_000 + suspend_ns
                recorder.mark(row, "lease_write_finished_mono_ns")
                recorder.finish(row, "renewed")
            summary = recorder.summary()
        self.assertAlmostEqual(summary["margin_ms_min"], -4570.0, places=1)
        self.assertEqual(summary["negative_margin_count"], 1)


# {
#   "責務": "共有時計が別processと同じ基準を持つことを確認する",
#   "フィールド": "なし"
# }
class SharedClockBaseTests(unittest.TestCase):
    def test_child_reading_is_between_parent_readings(self) -> None:
        code = (
            "from ai_game_player.fail_safe_runtime import fail_safe_clock;"
            "print(repr(fail_safe_clock()))"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        before = fail_safe_runtime.fail_safe_clock()
        output = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        ).stdout
        after = fail_safe_runtime.fail_safe_clock()
        self.assertLessEqual(before, float(output))
        self.assertLessEqual(float(output), after)


if __name__ == "__main__":
    unittest.main()
