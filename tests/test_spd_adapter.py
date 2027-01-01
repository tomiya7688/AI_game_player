import os
import random
import stat
import struct
import sys
import tempfile
import unittest

from ai_game_player.spd_adapter import (
    SpdAction,
    SpdClickRecord,
    SpdClickRoute,
    SpdScreenInputAdapter,
)
from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_hud_failure import SpdHudFailure, SpdHudFailureKind
from ai_game_player.spd_target_finder import SpdTargetFinder
from ai_game_player.spd_ui_layout import SpdUiLayout
from ai_game_player.spd_x11_driver import X11Driver, run_command


def fake_png(width, height):
    header = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", width, height)
        + b"\0" * 9
    )
    return header + b"\0\0\0\0IEND\xaeB`\x82"


LAYOUT = SpdUiLayout.from_dict(
    {
        "width": 1280,
        "height": 720,
        "clicks": {"start": [640, 400], "later": [10, 10]},
        "keys": {"wait": "s"},
        "confirmed": ["start", "wait"],
    }
)


class Recorder:
    def __init__(self, png=None, error=None):
        self.calls = []
        self.png = png or fake_png(1280, 720)
        self.error = error

    def __call__(self, command, env, timeout):
        self.calls.append((tuple(command), dict(env)))
        if self.error:
            raise self.error
        return self.png if command[0] == "import" else b""


def make(recorder, ticks=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5)):
    times = iter(ticks)
    sleeps = []
    adapter = SpdScreenInputAdapter(
        X11Driver(":90", recorder),
        LAYOUT,
        clock=lambda: next(times),
        sleeper=sleeps.append,
    )
    return adapter, sleeps


class SpdAdapterTest(unittest.TestCase):
    def test_observe_returns_png_and_elapsed(self):
        rec = Recorder()
        adapter, _ = make(rec)
        frame = adapter.observe()
        self.assertEqual((frame.width, frame.height), (1280, 720))
        self.assertAlmostEqual(frame.elapsed_s, 0.1)
        self.assertEqual(rec.calls[0][1]["DISPLAY"], ":90")

    def test_observe_rejects_wrong_size(self):
        adapter, _ = make(Recorder(png=fake_png(800, 600)))
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.observe()
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.CAPTURE_FAILED)

    def test_observe_rejects_non_png(self):
        adapter, _ = make(Recorder(png=b"not a png at all, long enough bytes"))
        with self.assertRaises(SpdAdapterFailure):
            adapter.observe()

    def test_click_and_key_commands(self):
        rec = Recorder()
        adapter, _ = make(rec)
        record = adapter.act(SpdAction("click", "start"))
        self.assertIsNone(adapter.act(SpdAction("key", "wait")))
        self.assertEqual(record, SpdClickRecord(SpdClickRoute.FIXED_TABLE, 640, 400))
        self.assertEqual(
            rec.calls[0][0], ("xdotool", "mousemove", "640", "400", "click", "1")
        )
        self.assertEqual(rec.calls[1][0], ("xdotool", "key", "--", "s"))

    def test_unconfirmed_sends_nothing(self):
        rec = Recorder()
        adapter, _ = make(rec)
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.act(SpdAction("click", "later"))
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.UNCONFIRMED_OPERATION)
        self.assertEqual(rec.calls, [])

    def test_unknown_names_and_kinds(self):
        adapter, _ = make(Recorder())
        for action in (
            SpdAction("click", "nope"),
            SpdAction("drag", "start"),
            SpdAction("wait", seconds=99),
        ):
            with self.assertRaises(SpdAdapterFailure) as ctx:
                adapter.act(action)
            self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.INVALID_ACTION)

    def test_wait_sleeps(self):
        adapter, sleeps = make(Recorder())
        adapter.act(SpdAction("wait", seconds=0.5))
        self.assertEqual(sleeps, [0.5])

    def test_input_failure_is_typed_and_missing_tool_kept(self):
        failing = SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, "boom")
        adapter, _ = make(Recorder(error=failing))
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.act(SpdAction("click", "start"))
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.INPUT_FAILED)
        missing = SpdAdapterFailure(SpdAdapterFailureKind.TOOL_MISSING, "xdotool")
        adapter, _ = make(Recorder(error=missing))
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.act(SpdAction("click", "start"))
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.TOOL_MISSING)

    def test_layout_validation(self):
        bad = [
            {"width": 100, "height": 100, "clicks": {"a": [100, 5]}},
            {"width": 100, "height": 100, "keys": {"a": "-x"}},
            {"width": 100, "height": 100, "clicks": {"a": [1, 1]}, "keys": {"a": "s"}},
            {"width": 100, "height": 100, "confirmed": ["ghost"]},
            {"height": 100},
            {"width": 100, "height": 100, "clicks": {"a": "64,40"}},
            {"width": 100, "height": 100, "clicks": {"a": [1.5, 2]}},
            {"width": 100, "height": 100, "keys": {"a": "ctrl s"}},
            [1, 2],
            {
                "width": 100,
                "height": 100,
                "clicks": {"a": [1, 1]},
                "confirmed": {"a": False},
            },
            {"width": 100, "height": 100, "confirmed": [1]},
        ]
        for value in bad:
            with self.assertRaises(SpdAdapterFailure) as ctx:
                SpdUiLayout.from_dict(value)
            self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.INVALID_LAYOUT)

    def test_layout_is_isolated_from_caller_dict(self):
        clicks = {"start": (1, 1)}
        layout = SpdUiLayout(100, 100, clicks, {}, frozenset({"start"}))
        clicks["start"] = (5000, 1)
        self.assertEqual(layout.clicks["start"], (1, 1))
        with self.assertRaises(TypeError):
            layout.clicks["x"] = (1, 1)

    def test_oversized_png_rejected(self):
        adapter, _ = make(Recorder(png=fake_png(1280, 720) + b"0" * 17_000_000))
        with self.assertRaises(SpdAdapterFailure):
            adapter.observe()

    def test_wait_rejects_nan_and_negative(self):
        adapter, _ = make(Recorder())
        for seconds in (float("nan"), -1.0, float("inf")):
            with self.assertRaises(SpdAdapterFailure):
                adapter.act(SpdAction("wait", seconds=seconds))


class FlakyDriver:
    """最初のfail_times回だけ一時失敗し、その後は正常な画面を返す試験用の担当。"""

    def __init__(self, fail_times, error=None):
        self.calls = 0
        self.fail_times = fail_times
        self.error = error or SpdAdapterFailure(
            SpdAdapterFailureKind.CAPTURE_FAILED, "flaky", retryable=True
        )

    def capture_png(self):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise self.error
        return fake_png(1280, 720)

    def click(self, x, y):
        pass

    def press_key(self, key):
        pass


class ObserveRetryTest(unittest.TestCase):
    def _adapter(self, driver, attempts=3):
        sleeps = []
        adapter = SpdScreenInputAdapter(
            driver,
            LAYOUT,
            clock=lambda: 0.0,
            sleeper=sleeps.append,
            capture_attempts=attempts,
        )
        return adapter, sleeps

    def test_transient_failure_is_retried_then_succeeds(self):
        driver = FlakyDriver(2)
        adapter, sleeps = self._adapter(driver)
        self.assertEqual(adapter.observe().width, 1280)
        self.assertEqual((driver.calls, len(sleeps)), (3, 2))

    def test_transient_failure_gives_up_after_limit(self):
        driver = FlakyDriver(10)
        adapter, _ = self._adapter(driver)
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.observe()
        self.assertEqual(driver.calls, 3)
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.CAPTURE_FAILED)

    def test_permanent_failure_is_not_retried(self):
        for error in (
            SpdAdapterFailure(SpdAdapterFailureKind.TOOL_MISSING, "import"),
            SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, "no permission"),
        ):
            driver = FlakyDriver(10, error)
            adapter, sleeps = self._adapter(driver)
            with self.assertRaises(SpdAdapterFailure):
                adapter.observe()
            self.assertEqual((driver.calls, sleeps), (1, []))

    def test_wrong_size_is_not_retried(self):
        driver = FlakyDriver(0)
        driver.capture_png = lambda: fake_png(800, 600)
        adapter, sleeps = self._adapter(driver)
        with self.assertRaises(SpdAdapterFailure):
            adapter.observe()
        self.assertEqual(sleeps, [])

    def test_attempts_must_be_positive(self):
        with self.assertRaises(ValueError):
            self._adapter(FlakyDriver(0), attempts=0)

    def test_truncated_png_is_retried_and_waits_counted(self):
        driver = FlakyDriver(0)
        driver.capture_png = lambda: b"\x89PNG"
        adapter, sleeps = self._adapter(driver)
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.observe()
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(len(sleeps), 2)

    def test_truncated_body_with_valid_header_is_retried(self):
        calls = []
        pngs = [fake_png(1280, 720)[:-12], fake_png(1280, 720)]

        class Driver(FlakyDriver):
            def capture_png(self):
                calls.append(1)
                return pngs[min(len(calls) - 1, 1)]

        adapter, sleeps = self._adapter(Driver(0))
        self.assertEqual(adapter.observe().width, 1280)
        self.assertEqual((len(calls), len(sleeps)), (2, 1))

    def test_permanent_kind_cannot_be_marked_retryable(self):
        failure = SpdAdapterFailure(
            SpdAdapterFailureKind.TOOL_MISSING, "import", retryable=True
        )
        self.assertFalse(failure.retryable)
        self.assertTrue(
            SpdAdapterFailure(
                SpdAdapterFailureKind.CAPTURE_FAILED, "x", retryable=True
            ).retryable
        )

    def test_non_png_output_is_retryable(self):
        with self.assertRaises(SpdAdapterFailure) as ctx:
            X11Driver(
                ":90", Recorder(png=b"not a png at all, long enough bytes")
            ).capture_png()
        self.assertTrue(ctx.exception.retryable)


# {
#   "責務": {"_button_pixels": "区画ごとに濃淡を変えた、決定論的な合成ボタンの画素の行列を作る"},
#   "処理": ["固定した乱数の種で12×8の濃淡を作る", "各濃淡を4×4画素に広げて(R,G,B)の行列にする"],
#   "引数": {},
#   "戻り値": {"rows": "32行48列の(R,G,B)の行列"}
# }
def _button_pixels():
    rng = random.Random(1)
    cells = [[rng.randrange(256) for _ in range(12)] for _ in range(8)]
    return [[(cells[y // 4][x // 4],) * 3 for x in range(48)] for y in range(32)]


# {
#   "責務": {"_screen_pixels": "無地の1280×720の画面へボタンを貼り、画素の行列にする"},
#   "処理": ["背景色で720行を塗る", "位置の指定があればボタンの画素を貼る"],
#   "引数": {"position": "ボタンの左上(x, y)。Noneなら貼らない"},
#   "戻り値": {"rows": "720行1280列の(R,G,B)の行列"}
# }
def _screen_pixels(position=None):
    background = (40, 40, 40)
    rows = [[background] * 1280 for _ in range(720)]
    if position:
        left, top = position
        for dy, button_row in enumerate(_button_pixels()):
            rows[top + dy][left : left + len(button_row)] = button_row
    return rows


# {
#   "責務": {"ClickTargetTest": "画面から対象を見つけるクリックと、固定表への退避を確かめる"},
#   "フィールド": {"finder": "startを覚えた探索器"}
# }
class ClickTargetTest(unittest.TestCase):
    # {
    #   "責務": {"setUp": "合成ボタンをstartとして覚える"},
    #   "処理": ["ボタンの画素を行列にして学習する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self):
        self.finder = SpdTargetFinder(scales=(1.0,))
        self.finder.learn("start", _button_pixels(), 0, 0, 48, 32)

    # {
    #   "責務": {"_act": "指定の画面でstartなどのクリックを実行するAdapterを作る"},
    #   "処理": ["記録する実行役とAdapterを組み立てる", "PNGの復号は差し替え関数で画素の行列を返す"],
    #   "引数": {"pixels": "画面の画素の行列", "options": "Adapterの追加設定（decodeを含めば、それで復号する）"},
    #   "戻り値": {"result": "(Adapter, 記録する実行役)"}
    # }
    def _act(self, pixels, **options):
        rec = Recorder()
        options.setdefault("decode", lambda _png: pixels)
        adapter = SpdScreenInputAdapter(
            X11Driver(":90", rec), LAYOUT, finder=self.finder, **options
        )
        return adapter, rec

    def test_moved_button_is_clicked_at_found_center(self):
        adapter, rec = self._act(_screen_pixels((901, 503)), allow_fixed_fallback=True)
        record = adapter.act(SpdAction("click", "start"))
        self.assertEqual(record, SpdClickRecord(SpdClickRoute.SCREEN, 925, 519))
        self.assertEqual([c[0][0] for c in rec.calls], ["import", "xdotool"])
        self.assertEqual(
            rec.calls[-1][0], ("xdotool", "mousemove", "925", "519", "click", "1")
        )

    def test_not_found_sends_no_input(self):
        adapter, rec = self._act(_screen_pixels())
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.act(SpdAction("click", "start"))
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.TARGET_NOT_FOUND)
        self.assertEqual([c[0][0] for c in rec.calls], ["import"])

    def test_fallback_uses_table_and_marks_record(self):
        adapter, rec = self._act(_screen_pixels(), allow_fixed_fallback=True)
        record = adapter.act(SpdAction("click", "start"))
        self.assertEqual(record, SpdClickRecord(SpdClickRoute.FIXED_TABLE, 640, 400))
        self.assertEqual(record.route.value, "固定表による操作")
        self.assertEqual(
            rec.calls[-1][0], ("xdotool", "mousemove", "640", "400", "click", "1")
        )

    def test_unreadable_screen_sends_no_input(self):
        def unreadable(_png):
            raise SpdHudFailure(SpdHudFailureKind.IMAGE_UNREADABLE, "broken")

        adapter, rec = self._act(None, decode=unreadable, allow_fixed_fallback=True)
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.act(SpdAction("click", "start"))
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.CAPTURE_FAILED)
        self.assertEqual([c[0][0] for c in rec.calls], ["import"])

    def test_unconfirmed_is_refused_before_capture(self):
        adapter, rec = self._act(_screen_pixels(), allow_fixed_fallback=True)
        with self.assertRaises(SpdAdapterFailure) as ctx:
            adapter.act(SpdAction("click", "later"))
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.UNCONFIRMED_OPERATION)
        self.assertEqual(rec.calls, [])


class RunCommandTest(unittest.TestCase):
    def test_success_and_failures(self):
        self.assertEqual(
            run_command((sys.executable, "-c", "print('x', end='')"), {}, 10), b"x"
        )
        with self.assertRaises(SpdAdapterFailure) as ctx:
            run_command(("definitely-not-a-command-919",), {}, 10)
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.TOOL_MISSING)
        with self.assertRaises(SpdAdapterFailure) as ctx:
            run_command((sys.executable, "-c", "import sys; sys.exit(3)"), {}, 10)
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.CAPTURE_FAILED)
        self.assertTrue(ctx.exception.retryable)
        with self.assertRaises(SpdAdapterFailure) as ctx:
            run_command((sys.executable, "-c", "import time; time.sleep(5)"), {}, 0.2)
        self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.CAPTURE_FAILED)
        self.assertTrue(ctx.exception.retryable)

    def test_permission_error_is_typed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "tool")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n")
            os.chmod(path, stat.S_IRUSR)
            with self.assertRaises(SpdAdapterFailure) as ctx:
                run_command((path,), {}, 10)
            self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.CAPTURE_FAILED)
            self.assertFalse(ctx.exception.retryable)


if __name__ == "__main__":
    unittest.main()
