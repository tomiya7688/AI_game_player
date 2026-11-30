import struct
import unittest

from ai_game_player.spd_adapter import SpdAction, SpdScreenInputAdapter
from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_ui_layout import SpdUiLayout
from ai_game_player.spd_x11_driver import X11Driver


def fake_png(width, height):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\0" * 9


LAYOUT = SpdUiLayout.from_dict(
    {"width": 1280, "height": 720, "clicks": {"start": [640, 400], "later": [10, 10]},
     "keys": {"wait": "s"}, "confirmed": ["start", "wait"]}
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


def make(recorder, ticks=(0.0, 0.1)):
    times = iter(ticks)
    sleeps = []
    adapter = SpdScreenInputAdapter(X11Driver(":90", recorder), LAYOUT, clock=lambda: next(times), sleeper=sleeps.append)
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
        adapter.act(SpdAction("click", "start"))
        adapter.act(SpdAction("key", "wait"))
        self.assertEqual(rec.calls[0][0], ("xdotool", "mousemove", "640", "400", "click", "1"))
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
        for action in (SpdAction("click", "nope"), SpdAction("drag", "start"), SpdAction("wait", seconds=99)):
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
        ]
        for value in bad:
            with self.assertRaises(SpdAdapterFailure) as ctx:
                SpdUiLayout.from_dict(value)
            self.assertIs(ctx.exception.kind, SpdAdapterFailureKind.INVALID_LAYOUT)


if __name__ == "__main__":
    unittest.main()
