import unittest
from collections.abc import Callable

from ai_game_player.action_cadence import (
    DEFAULT_LOOP_INTERVAL_MS,
    FAST_REALTIME_INTERVAL_MS,
    MAX_LOOP_INTERVAL_MS,
    MIN_LOOP_INTERVAL_MS,
    TURN_BASED_INTERVAL_MS,
    CadenceProfile,
    LoopCadenceMetrics,
    resolve_loop_interval_ms,
)
from ai_game_player.game_session import (
    GameSessionController,
    LoopObservation,
    SessionStatus,
    SessionStep,
)
from ai_game_player.models import ScreenObservation


# {
#   "責務": "テスト用の時計を、秒単位で手動に進められるようにする",
#   "フィールド": {"now": "現在時刻（秒）"}
# }
class FakeClock:
    """テスト用の時計。秒単位で手動に進める。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


# {
#   "責務": "close の呼出し回数だけを持つsession runtimeの代用品",
#   "フィールド": {"close_count": "closeが呼ばれた回数"}
# }
class FakeRuntime:
    """close の呼出し回数だけを持つ session runtime の代用品。"""

    def __init__(self) -> None:
        self.close_count = 0

    # {
    #   "責務": "close呼出し回数を1増やす",
    #   "処理": ["close_countを加算する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def close(self) -> None:
        self.close_count += 1


# {
#   "責務": "予約されたcallbackを手動で1件ずつ実行する",
#   "フィールド": {"pending": "未実行のcallback", "delays": "予約された遅延（ミリ秒）の履歴", "cancelled": "取消された予約"}
# }
class FakeScheduler:
    """予約された callback を手動で1件ずつ実行する。"""

    def __init__(self) -> None:
        self.next_id = 0
        self.pending: dict[int, Callable[[], None]] = {}
        self.delays: list[int] = []
        self.cancelled: set[int] = set()

    # {
    #   "責務": "callbackを予約し、予約IDを返す",
    #   "処理": ["IDを採番して保持する", "遅延を記録する"],
    #   "引数": {"delay_ms": "遅延（ミリ秒）", "callback": "実行するcallback"},
    #   "戻り値": {"object": "予約ID"}
    # }
    def schedule(self, delay_ms: int, callback: Callable[[], None]) -> object:
        self.next_id += 1
        self.pending[self.next_id] = callback
        self.delays.append(delay_ms)
        return self.next_id

    # {
    #   "責務": "予約を取り消す",
    #   "処理": ["取消集合へ追加し、未実行の予約を外す"],
    #   "引数": {"token": "予約ID"},
    #   "戻り値": []
    # }
    def cancel(self, token: object) -> None:
        self.cancelled.add(int(token))
        self.pending.pop(int(token), None)

    # {
    #   "責務": "最も古い未取消の予約を1件実行する",
    #   "処理": ["予約を取り出して実行する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def run_next(self) -> None:
        token = next(iter(self.pending))
        self.pending.pop(token)()


class TestResolveLoopInterval(unittest.TestCase):
    """Profileごとの操作間隔の解決（受入条件: 後方互換・fast・fallback・下限上限）を確認する。"""

    def test_fixed_profile_keeps_the_current_default_interval(self):
        decision = resolve_loop_interval_ms(CadenceProfile.FIXED)

        self.assertEqual(decision.interval_ms, DEFAULT_LOOP_INTERVAL_MS)
        self.assertEqual(decision.interval_ms, 1000)
        self.assertEqual(decision.source, "profile")

    def test_fast_realtime_profile_selects_an_independent_short_interval(self):
        decision = resolve_loop_interval_ms(CadenceProfile.FAST_REALTIME)

        self.assertEqual(decision.interval_ms, FAST_REALTIME_INTERVAL_MS)
        self.assertLess(decision.interval_ms, DEFAULT_LOOP_INTERVAL_MS)
        self.assertGreaterEqual(decision.interval_ms, MIN_LOOP_INTERVAL_MS)

    def test_turn_based_profile_uses_the_turn_interval(self):
        decision = resolve_loop_interval_ms(CadenceProfile.TURN_BASED)

        self.assertEqual(decision.interval_ms, TURN_BASED_INTERVAL_MS)

    def test_fixed_interval_below_the_floor_is_raised_to_the_floor(self):
        decision = resolve_loop_interval_ms(CadenceProfile.FIXED, fixed_interval_ms=50)

        self.assertEqual(decision.interval_ms, MIN_LOOP_INTERVAL_MS)
        self.assertEqual(decision.source, "clamped_min")

    def test_fixed_interval_above_the_ceiling_is_lowered_to_the_ceiling(self):
        decision = resolve_loop_interval_ms(
            CadenceProfile.FIXED, fixed_interval_ms=MAX_LOOP_INTERVAL_MS + 1
        )

        self.assertEqual(decision.interval_ms, MAX_LOOP_INTERVAL_MS)
        self.assertEqual(decision.source, "clamped_max")

    def test_non_positive_fixed_interval_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve_loop_interval_ms(CadenceProfile.FIXED, fixed_interval_ms=0)

    def test_auto_without_measurement_falls_back_to_the_default(self):
        decision = resolve_loop_interval_ms(CadenceProfile.AUTO)

        self.assertEqual(decision.interval_ms, DEFAULT_LOOP_INTERVAL_MS)
        self.assertEqual(decision.source, "fallback_default")

    def test_auto_with_invalid_measurement_falls_back_to_the_default(self):
        for value in (float("nan"), float("inf"), 0.0, -5.0):
            with self.subTest(value=value):
                decision = resolve_loop_interval_ms(
                    CadenceProfile.AUTO, measured_critical_path_p95_ms=value
                )

                self.assertEqual(decision.interval_ms, DEFAULT_LOOP_INTERVAL_MS)
                self.assertEqual(decision.source, "fallback_default")

    def test_auto_uses_a_usable_measurement_within_the_bounds(self):
        self.assertEqual(
            resolve_loop_interval_ms(
                CadenceProfile.AUTO, measured_critical_path_p95_ms=350.2
            ).interval_ms,
            351,
        )
        self.assertEqual(
            resolve_loop_interval_ms(
                CadenceProfile.AUTO, measured_critical_path_p95_ms=20.0
            ).interval_ms,
            MIN_LOOP_INTERVAL_MS,
        )
        self.assertEqual(
            resolve_loop_interval_ms(
                CadenceProfile.AUTO, measured_critical_path_p95_ms=10**9
            ).interval_ms,
            MAX_LOOP_INTERVAL_MS,
        )


class TestLoopCadenceMetrics(unittest.TestCase):
    """2種類の遅れを分離して保持し、p50/p95を返すことを確認する。"""

    def test_empty_metrics_report_no_percentiles(self):
        summary = LoopCadenceMetrics().summary()

        self.assertEqual(summary["scheduling_wait"]["count"], 0)
        self.assertIsNone(summary["scheduling_wait"]["p95"])
        self.assertIsNone(summary["critical_path"]["p50"])

    def test_scheduling_wait_and_critical_path_are_kept_separate(self):
        metrics = LoopCadenceMetrics()
        for wait, critical in [(10, 100), (20, 200), (30, 300), (40, 400)]:
            metrics.record(wait, critical)

        summary = metrics.summary()

        self.assertEqual(summary["scheduling_wait"]["p50"], 20)
        self.assertEqual(summary["scheduling_wait"]["p95"], 40)
        self.assertEqual(summary["critical_path"]["p50"], 200)
        self.assertEqual(summary["critical_path"]["p95"], 400)

    def test_invalid_samples_are_ignored(self):
        metrics = LoopCadenceMetrics()
        metrics.record(float("nan"), -1.0)
        metrics.record(5.0, 7.0)

        summary = metrics.summary()

        self.assertEqual(summary["scheduling_wait"]["count"], 1)
        self.assertEqual(summary["critical_path"]["count"], 1)

    def test_window_is_bounded(self):
        metrics = LoopCadenceMetrics(window_size=3)
        for value in range(10):
            metrics.record(float(value), float(value))

        self.assertEqual(metrics.summary()["scheduling_wait"]["count"], 3)
        self.assertEqual(metrics.summary()["scheduling_wait"]["p50"], 8.0)


class TestCadenceSession(unittest.TestCase):
    """GameSessionController の連続実行へPolicyを適用した時の挙動を確認する。"""

    # {
    #   "責務": "テスト用のGameSessionControllerを、FakeSchedulerとFakeRuntimeで組み立てる",
    #   "処理": ["step_handlerが無ければ既定の成功stepを使う", "controllerを生成して返す"],
    #   "引数": {"step_handler": "step処理の代用（任意）", "clock": "注入する時計（任意）"},
    #   "戻り値": {"tuple": "controller、scheduler、呼出し記録"}
    # }
    def make_controller(self, step_handler=None, clock=None):
        scheduler = FakeScheduler()

        calls = []
        if step_handler is None:

            def step_handler(_runtime, command):
                calls.append(command)
                return SessionStep()

        controller = GameSessionController(
            FakeRuntime,
            step_handler,
            scheduler=scheduler,
            loop_observer=lambda: LoopObservation(ScreenObservation("menu", 1, 1)),
            clock=clock,
        )
        return controller, scheduler, calls

    def test_profile_without_explicit_interval_uses_the_fast_interval(self):
        controller, scheduler, _calls = self.make_controller()

        controller.start_loop(
            interval_ms=DEFAULT_LOOP_INTERVAL_MS, profile=CadenceProfile.FAST_REALTIME
        )

        self.assertEqual(scheduler.delays, [FAST_REALTIME_INTERVAL_MS])
        controller.stop()

    def test_without_profile_the_caller_interval_is_passed_through(self):
        controller, scheduler, _calls = self.make_controller()

        controller.start_loop(interval_ms=1)

        self.assertEqual(scheduler.delays, [1])
        controller.stop()

    def test_fast_profile_never_overlaps_a_deferred_step(self):
        def deferred_step(_runtime, _command):
            return SessionStep(deferred=True)

        controller, scheduler, _calls = self.make_controller(step_handler=deferred_step)
        controller.start_loop(profile=CadenceProfile.FAST_REALTIME)
        scheduler.run_next()

        self.assertTrue(controller.has_pending_step)
        self.assertEqual(scheduler.pending, {})
        self.assertEqual(scheduler.delays, [FAST_REALTIME_INTERVAL_MS])
        self.assertTrue(controller.complete_step(SessionStep()))
        self.assertEqual(len(scheduler.delays), 2)
        controller.stop()

    def test_stop_and_rearm_invalidate_the_old_fast_callback(self):
        controller, scheduler, calls = self.make_controller()
        controller.start_loop(profile=CadenceProfile.FAST_REALTIME)
        scheduler.run_next()
        old_callback = next(iter(scheduler.pending.values()))
        controller.stop()
        calls_before = list(calls)

        old_callback()
        controller.start_loop(profile=CadenceProfile.FAST_REALTIME)
        old_callback()

        self.assertEqual(calls, calls_before)
        self.assertEqual(controller.status, SessionStatus.RUNNING)
        controller.stop()

    def test_timing_splits_scheduling_wait_from_critical_path(self):
        clock = FakeClock()

        def timed_step(_runtime, _command):
            clock.now += 0.02  # 1周期の処理時間は20ms
            return SessionStep()

        controller, scheduler, _calls = self.make_controller(
            step_handler=timed_step, clock=clock
        )
        controller.start_loop(profile=CadenceProfile.FAST_REALTIME)
        clock.now = 0.25  # 予約時刻0.2sから50ms遅れて実行される
        scheduler.run_next()

        summary = controller.cadence_metrics.summary()
        self.assertAlmostEqual(summary["scheduling_wait"]["p50"], 50.0)
        self.assertAlmostEqual(summary["critical_path"]["p50"], 20.0)
        controller.stop()


if __name__ == "__main__":
    unittest.main()
