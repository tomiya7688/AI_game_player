"""spd_motion の設定検査と経路計算の試験。"""

import math
import random
import unittest

from ai_game_player.spd_motion import STEP_PX, MotionSettings, plan_mouse_path


def _settings(**overrides: float) -> MotionSettings:
    values = {"speed_px_per_s": 200.0, "wobble_px": 6.0, "click_delay_s": 0.5, "key_hold_s": 0.1, "repeat_interval_s": 0.3}
    values.update(overrides)
    return MotionSettings(**values)


class MotionSettingsTest(unittest.TestCase):
    def test_accepts_values_within_range(self) -> None:
        self.assertEqual(_settings().wobble_px, 6.0)

    def test_rejects_out_of_range_and_non_finite(self) -> None:
        with self.assertRaises(ValueError):
            _settings(speed_px_per_s=0.0)
        with self.assertRaises(ValueError):
            _settings(wobble_px=-1.0)
        with self.assertRaises(ValueError):
            _settings(key_hold_s=float("nan"))
        with self.assertRaises(ValueError):
            _settings(repeat_interval_s=math.inf)


class PlanMousePathTest(unittest.TestCase):
    def test_ends_exactly_at_target_and_starts_after_start(self) -> None:
        path = plan_mouse_path((100.0, 100.0), (400.0, 300.0), _settings(), random.Random(1))
        self.assertEqual(path[-1], (400.0, 300.0))
        self.assertNotEqual(path[0], (100.0, 100.0))

    def test_wobble_stays_within_setting(self) -> None:
        settings = _settings(wobble_px=6.0)
        start, target = (0.0, 0.0), (300.0, 0.0)
        path = plan_mouse_path(start, target, settings, random.Random(7))
        for x, y in path:
            # 直線 y=0 からの横ずれは wobble_px を超えない
            self.assertLessEqual(abs(y), settings.wobble_px + 1e-9)

    def test_steps_are_at_most_step_length(self) -> None:
        path = plan_mouse_path((0.0, 0.0), (200.0, 0.0), _settings(wobble_px=0.0), random.Random(0))
        previous = (0.0, 0.0)
        for point in path:
            self.assertLessEqual(math.dist(previous, point), STEP_PX + 1e-9)
            previous = point

    def test_same_start_and_target_returns_single_point(self) -> None:
        self.assertEqual(plan_mouse_path((5.0, 5.0), (5.0, 5.0), _settings(), random.Random(0)), [(5.0, 5.0)])

    def test_seed_reproduces_path(self) -> None:
        a = plan_mouse_path((0.0, 0.0), (100.0, 50.0), _settings(), random.Random(3))
        b = plan_mouse_path((0.0, 0.0), (100.0, 50.0), _settings(), random.Random(3))
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
