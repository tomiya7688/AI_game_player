"""X11Driverの、動きの設定を使う入力と送信記録の試験。外部コマンドと待ちは偽物にする。"""

from collections.abc import Mapping, Sequence
import math
import random
import unittest
from unittest.mock import patch

from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_motion import MotionSettings
from ai_game_player.spd_x11_driver import MAX_KEY_REPEATS, MAX_SENT_INPUTS, SpdSentInput, X11Driver

MOTION = MotionSettings(
    speed_px_per_s=100.0, wobble_px=0.0, click_delay_s=0.5, key_hold_s=0.2, repeat_interval_s=0.3
)
CLICK = ("xdotool", "click", "1")
LOCATE = ("xdotool", "getmouselocation", "--shell")
DOWN = ("xdotool", "keydown", "--", "a")
UP = ("xdotool", "keyup", "--", "a")


# {
#   "責務": "_Fake: 実行したコマンドと待ちを順に記録する、runnerとsleeperの偽物",
#   "フィールド": {"events": "コマンドのtupleと「sleep」と秒の組の列", "location": "getmouselocationの出力", "fail": "コマンドを受けて送出する例外か、Noneを返す関数", "interrupt_sleep": "待ちで送出する例外"}
# }
class _Fake:
    # {
    #   責務: [__init__: 偽の現在位置と失敗の条件を受け取る] 引数: [location: 出力, fail: 失敗の条件, interrupt_sleep: 待ちの例外] 戻り値: [なし]
    # }
    def __init__(self, location=b"X=0\nY=0\nSCREEN=0\nWINDOW=1\n", fail=None, interrupt_sleep=None) -> None:
        self.events: list[tuple] = []
        self.location = location
        self.fail = fail
        self.interrupt_sleep = interrupt_sleep

    # {
    #   "責務": "run: コマンドを記録する",
    #   "処理": ["コマンドをeventsに追記する", "failがあれば、それが返す例外を送出する", "getmouselocationなら現在位置の出力を返し、それ以外は空を返す"],
    #   "引数": {"command": "コマンド", "env": "環境変数（使わない）", "timeout_s": "上限秒（使わない）"},
    #   "戻り値": "現在位置の出力か空のbytes",
    #   "エラー": "failが返す例外"
    # }
    def run(self, command: Sequence[str], env: Mapping[str, str], timeout_s: float) -> bytes:
        self.events.append(tuple(command))
        error = self.fail(tuple(command)) if self.fail else None
        if error is not None:
            raise error
        return self.location if tuple(command) == LOCATE else b""

    # {
    #   "責務": "sleep: 待ち時間を記録する",
    #   "処理": ["「sleep」と秒の組をeventsに追記する", "interrupt_sleepがあれば送出する"],
    #   "引数": {"seconds": "秒"},
    #   "戻り値": "なし",
    #   "エラー": "interrupt_sleep"
    # }
    def sleep(self, seconds: float) -> None:
        self.events.append(("sleep", seconds))
        if self.interrupt_sleep is not None:
            raise self.interrupt_sleep

    @property
    def commands(self) -> list[tuple]:
        return [event for event in self.events if event[0] != "sleep"]

    @property
    def sleeps(self) -> list[float]:
        return [event[1] for event in self.events if event[0] == "sleep"]


# {
#   "責務": "_driver: 偽物を差し込んだX11Driverを作る",
#   "処理": ["表示先を:90にする", "偽のrunnerとsleeperを渡す", "乱数は種1で固定する"],
#   "引数": {"fake": "偽物", "motion": "動きの設定（既定はMOTION）"},
#   "戻り値": "X11Driver"
# }
def _driver(fake: _Fake, motion: MotionSettings | None = MOTION) -> X11Driver:
    return X11Driver(":90", fake.run, motion=motion, sleeper=fake.sleep, rng=random.Random(1))


# {
#   "責務": "_boom: CAPTURE_FAILEDの再試行可能な失敗を作る",
#   "処理": ["retryable=TrueのSpdAdapterFailureを作る"],
#   "引数": "なし",
#   "戻り値": "SpdAdapterFailure"
# }
def _boom() -> SpdAdapterFailure:
    return SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, "boom", retryable=True)


# {
#   "責務": "_move: xdotoolのmousemoveコマンドの期待値を作る",
#   "処理": ["座標を文字列にして並べる"],
#   "引数": {"x": "x座標", "y": "y座標"},
#   "戻り値": "mousemoveコマンドのtuple"
# }
def _move(x: int, y: int) -> tuple:
    return ("xdotool", "mousemove", str(x), str(y))


# {
#   "責務": "ClickMotionTest: クリックの経路移動、待ち、送信記録の試験",
#   "フィールド": "なし（unittest.TestCaseの試験メソッドのみ）"
# }
class ClickMotionTest(unittest.TestCase):
    def test_moves_along_path_then_clicks_with_waits(self) -> None:
        fake = _Fake()
        driver = _driver(fake)
        driver.click(12, 0)
        self.assertEqual(fake.commands, [LOCATE, _move(4, 0), _move(8, 0), _move(12, 0), CLICK])
        self.assertEqual(fake.sleeps, [0.04, 0.04, 0.04, 0.5])
        self.assertEqual(fake.events[-2:], [("sleep", 0.5), CLICK])
        self.assertEqual(driver.sent_inputs, (SpdSentInput("click", "12,0", MOTION, True),))

    def test_travel_time_follows_speed_with_wobble(self) -> None:
        motion = MotionSettings(200.0, 10.0, 0.0, 0.1, 0.3)
        fake = _Fake(location=b"X=10\nY=10\n")
        _driver(fake, motion).click(200, 120)
        points = [(10, 10)] + [(int(c[2]), int(c[3])) for c in fake.commands[1:-1]]
        self.assertEqual(points[-1], (200, 120))
        length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        self.assertAlmostEqual(sum(fake.sleeps[:-1]), length / 200.0)
        self.assertTrue(all(a != b for a, b in zip(points, points[1:])))

    def test_already_at_target_only_clicks(self) -> None:
        fake = _Fake(location=b"X=5\nY=6\n")
        _driver(fake).click(5, 6)
        self.assertEqual(fake.commands, [LOCATE, CLICK])

    # {
    #   責務: [test_negative_target_is_rejected: 負の目標は何も送らず、記録もしないことを確かめる]
    #   処理: [x、y、両方が負の場合をそれぞれclickする] 引数: [なし] 戻り値: [なし]
    # }
    def test_negative_target_is_rejected(self) -> None:
        fake = _Fake(location=b"X=8\nY=0\n")
        driver = _driver(fake)
        for x, y in ((-12, 0), (0, -1), (-1, -1)):
            with self.assertRaises(ValueError):
                driver.click(x, y)
        self.assertEqual(fake.events, [])
        self.assertEqual(driver.sent_inputs, ())

    # {
    #   責務: [test_path_points_are_clamped_and_duplicates_skipped: 途中の負の点を0にし、同じ画素を飛ばすことを確かめる]
    #   処理: [経路の計算を固定の点列に差し替えてclickする] 引数: [なし] 戻り値: [なし]
    # }
    def test_path_points_are_clamped_and_duplicates_skipped(self) -> None:
        fake = _Fake(location=b"X=8\nY=0\n")
        path = [(6.0, -3.0), (6.2, 0.0), (4.0, 0.0)]
        with patch("ai_game_player.spd_x11_driver.plan_mouse_path", return_value=path):
            _driver(fake).click(4, 0)
        self.assertEqual(fake.commands, [LOCATE, _move(6, 0), _move(4, 0), CLICK])

    def test_unparsable_location_sends_nothing(self) -> None:
        for output in (b"", b"X=1\n", b"X=a\nY=2\n"):
            fake = _Fake(location=output)
            driver = _driver(fake)
            with self.assertRaises(SpdAdapterFailure) as caught:
                driver.click(10, 10)
            self.assertIs(caught.exception.kind, SpdAdapterFailureKind.INPUT_FAILED)
            self.assertEqual(fake.commands, [LOCATE])
            self.assertEqual(driver.sent_inputs, (SpdSentInput("click", "10,10", MOTION, False),))

    def test_failure_midway_stops_sending(self) -> None:
        fake = _Fake(fail=lambda command: _boom() if command == _move(8, 0) else None)
        driver = _driver(fake)
        with self.assertRaises(SpdAdapterFailure) as caught:
            driver.click(40, 0)
        self.assertIs(caught.exception.kind, SpdAdapterFailureKind.INPUT_FAILED)
        self.assertEqual(fake.commands, [LOCATE, _move(4, 0), _move(8, 0)])
        self.assertFalse(driver.sent_inputs[0].completed)


# {
#   "責務": "KeyMotionTest: キー押下の保持、解放、連打の試験",
#   "フィールド": "なし（unittest.TestCaseの試験メソッドのみ）"
# }
class KeyMotionTest(unittest.TestCase):
    def test_holds_key_for_configured_time(self) -> None:
        fake = _Fake()
        driver = _driver(fake)
        driver.press_key("a")
        self.assertEqual(fake.events, [DOWN, ("sleep", 0.2), UP])
        self.assertEqual(driver.sent_inputs, (SpdSentInput("key", "a", MOTION, True),))

    def test_keydown_failure_releases_and_keeps_original_error(self) -> None:
        errors = {DOWN: _boom(), UP: SpdAdapterFailure(SpdAdapterFailureKind.TOOL_MISSING, "later")}
        fake = _Fake(fail=errors.get)
        driver = _driver(fake)
        with self.assertRaises(SpdAdapterFailure) as caught:
            driver.press_key("a")
        self.assertIs(caught.exception.kind, SpdAdapterFailureKind.INPUT_FAILED)
        self.assertEqual(fake.events, [DOWN, UP])
        self.assertFalse(driver.sent_inputs[0].completed)

    def test_interrupted_hold_releases_key(self) -> None:
        fake = _Fake(fail=lambda command: _boom() if command == UP else None, interrupt_sleep=KeyboardInterrupt())
        driver = _driver(fake)
        with self.assertRaises(KeyboardInterrupt):
            driver.press_key("a")
        self.assertEqual(fake.commands, [DOWN, UP])
        self.assertFalse(driver.sent_inputs[0].completed)

    def test_keyup_failure_is_raised(self) -> None:
        fake = _Fake(fail=lambda command: _boom() if command == UP else None)
        driver = _driver(fake)
        with self.assertRaises(SpdAdapterFailure):
            driver.press_key("a")
        self.assertEqual(fake.commands, [DOWN, UP])
        self.assertFalse(driver.sent_inputs[0].completed)

    def test_repeats_with_interval_between_presses(self) -> None:
        fake = _Fake()
        driver = _driver(fake)
        driver.press_key_repeated("a", 3)
        press = [DOWN, ("sleep", 0.2), UP]
        self.assertEqual(fake.events, press + [("sleep", 0.3)] + press + [("sleep", 0.3)] + press)
        self.assertEqual(len(driver.sent_inputs), 3)

    def test_repeat_stops_after_failure(self) -> None:
        fake = _Fake()
        fake.fail = lambda command: _boom() if command == DOWN and fake.commands.count(DOWN) == 2 else None
        driver = _driver(fake)
        with self.assertRaises(SpdAdapterFailure):
            driver.press_key_repeated("a", 5)
        self.assertEqual(fake.commands, [DOWN, UP, DOWN, UP])
        self.assertEqual([record.completed for record in driver.sent_inputs], [True, False])

    def test_repeat_rejects_invalid_times_and_missing_motion(self) -> None:
        fake = _Fake()
        for times in (0, -1, MAX_KEY_REPEATS + 1, 1.0, True):
            with self.assertRaises(ValueError):
                _driver(fake).press_key_repeated("a", times)
        with self.assertRaises(ValueError):
            _driver(fake, None).press_key_repeated("a", 1)
        self.assertEqual(fake.events, [])


# {
#   "責務": "SentInputRecordTest: 送信記録（動きなしの記録と件数の上限）の試験",
#   "フィールド": "なし（unittest.TestCaseの試験メソッドのみ）"
# }
class SentInputRecordTest(unittest.TestCase):
    def test_records_without_motion_and_keeps_commands(self) -> None:
        fake = _Fake()
        driver = _driver(fake, None)
        driver.click(3, 4)
        driver.press_key("a")
        self.assertEqual(fake.events, [("xdotool", "mousemove", "3", "4", "click", "1"), ("xdotool", "key", "--", "a")])
        self.assertEqual(
            driver.sent_inputs,
            (SpdSentInput("click", "3,4", None, True), SpdSentInput("key", "a", None, True)),
        )

    def test_keeps_only_latest_records(self) -> None:
        driver = _driver(_Fake(), None)
        for index in range(MAX_SENT_INPUTS + 1):
            driver.press_key(str(index))
        self.assertEqual(len(driver.sent_inputs), MAX_SENT_INPUTS)
        self.assertEqual(driver.sent_inputs[0].target, "1")


if __name__ == "__main__":
    unittest.main()
