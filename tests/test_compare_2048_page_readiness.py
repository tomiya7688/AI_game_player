from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from ai_game_player.screen_capture import ScreenFrame
from tools import compare_2048_windows_planning as compare
from tools.reference_game_2048_launcher import (
    ReferenceGame2048Launcher,
    classify_page_frame,
)


# {
#   責務: [fake_frame: 指定した色の並びを持つ小さなBGRA frameを作る]
#   処理: [色ごとに1画素ずつ並べ、残りは最初の色で埋める]
#   引数: [colors: BGRA4バイトのbytesのlist]
#   戻り値: [ScreenFrame: 8x8の合成frame]
# }
def fake_frame(colors):
    pixels = [
        colors[index] if index < len(colors) else colors[0] for index in range(64)
    ]
    return ScreenFrame(width=8, height=8, bgra=b"".join(pixels))


BLANK = fake_frame([b"\xff\xff\xff\xff"])
RENDERED = fake_frame(
    [b"\xef\xf8\xfa\xff", b"\xa0\xad\xbb\xff", b"\x00\x00\x00\xff", b"\x10\x20\x30\xff"]
)


# {
#   責務: [FakeClock: 時計とsleepを決定論的に進める]
#   フィールド: [now: 現在の擬似秒]
# }
class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


# {
#   責務: [ScriptedProbe: 呼ばれるたびに用意した状態を順に返す。尽きたら最後の状態を返す]
#   フィールド: [states: 状態の列, calls: 呼出回数]
# }
class ScriptedProbe:
    def __init__(self, states):
        self.states = list(states)
        self.calls = 0

    def __call__(self):
        state = self.states[min(self.calls, len(self.states) - 1)]
        self.calls += 1
        return {"state": state}


class WaitForPageReadyTests(unittest.TestCase):
    def test_waits_until_rendered_frames_are_consecutive(self):
        clock = FakeClock()
        probe = ScriptedProbe(["blank", "rendered", "blank", "rendered", "rendered"])
        result = compare.wait_for_comparison_page_ready(
            probe, 60.0, clock=clock, sleep=clock.sleep, poll_seconds=1.0
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(probe.calls, 5)
        self.assertEqual(result["wait_ms"], 4000.0)

    def test_times_out_when_never_rendered(self):
        clock = FakeClock()
        probe = ScriptedProbe(["blank"])
        result = compare.wait_for_comparison_page_ready(
            probe, 5.0, clock=clock, sleep=clock.sleep, poll_seconds=1.0
        )
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["probe"]["state"], "blank")
        self.assertGreaterEqual(result["wait_ms"], 5000.0)

    def test_capture_unavailable_repeated_stops_before_deadline(self):
        clock = FakeClock()
        limit = compare.PAGE_READY_CAPTURE_FAILURE_LIMIT
        probe = ScriptedProbe(["capture_unavailable"])
        result = compare.wait_for_comparison_page_ready(
            probe, 60.0, clock=clock, sleep=clock.sleep, poll_seconds=0.25
        )
        self.assertEqual(result["status"], "capture_unavailable")
        self.assertEqual(probe.calls, limit)
        self.assertLess(result["wait_ms"], 60.0 * 1000)

    def test_capture_failure_below_limit_then_rendered_is_ready(self):
        clock = FakeClock()
        limit = compare.PAGE_READY_CAPTURE_FAILURE_LIMIT
        states = ["capture_unavailable"] * (limit - 1) + ["rendered", "rendered"]
        probe = ScriptedProbe(states)
        result = compare.wait_for_comparison_page_ready(
            probe, 60.0, clock=clock, sleep=clock.sleep, poll_seconds=0.25
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(probe.calls, limit + 1)

    def test_capture_failure_streak_resets_on_other_state(self):
        clock = FakeClock()
        limit = compare.PAGE_READY_CAPTURE_FAILURE_LIMIT
        states = ["capture_unavailable"] * (limit - 1) + ["blank"]
        states += ["capture_unavailable"] * (limit - 1) + ["rendered", "rendered"]
        probe = ScriptedProbe(states)
        result = compare.wait_for_comparison_page_ready(
            probe, 60.0, clock=clock, sleep=clock.sleep, poll_seconds=0.25
        )
        self.assertEqual(result["status"], "ready")

    def test_launcher_probe_classifies_frames_with_capture_only(self):
        for frame, expected in ((BLANK, "blank"), (RENDERED, "rendered")):
            capture_calls = []

            def capture(handle, frame=frame):
                capture_calls.append(handle)
                return frame

            # captureだけを持つfakeを渡し、入力経路を呼べないことを固定する。
            launcher = ReferenceGame2048Launcher.__new__(ReferenceGame2048Launcher)
            launcher.browser = SimpleNamespace(window_info=SimpleNamespace(handle=77))
            result = launcher.probe_page_render(
                capture=SimpleNamespace(capture=capture)
            )
            self.assertEqual(result["state"], expected)
            self.assertEqual(capture_calls, [77])

    def test_launcher_probe_reports_capture_failure_as_state(self):
        def capture(handle):
            raise OSError("gone")

        launcher = ReferenceGame2048Launcher.__new__(ReferenceGame2048Launcher)
        launcher.browser = SimpleNamespace(window_info=SimpleNamespace(handle=1))
        result = launcher.probe_page_render(capture=SimpleNamespace(capture=capture))
        self.assertEqual(result["state"], "capture_unavailable")
        self.assertEqual(result["failure_type"], "OSError")


# {
#   責務: [FakeEpisode: run_episodeが触る面だけを持ち、呼出順と入力経路の呼出を記録する]
#   フィールド: [events: 呼出順の記録, input_calls: 入力経路の呼出回数]
# }
class FakeEpisode:
    def __init__(self, events, frames):
        self.events = events
        self.input_calls = 0
        self.frames = list(frames)
        self.launcher = SimpleNamespace(
            server=SimpleNamespace(test_seed_metadata={}),
            probe_page_render=self._probe,
        )
        self.source = SimpleNamespace(
            window_handle=5,
            frame_preprocessing_profile="fake",
        )
        self.pipeline = SimpleNamespace(
            controller=SimpleNamespace(rearm_token=1), engine=None
        )

    def _probe(self):
        self.events.append("page_probe")
        frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return classify_page_frame(frame)

    def capture_preflight(self, **kwargs):
        self.events.append("initial_observation")
        raise RuntimeError("stop after initial observation")

    def act(self):
        self.input_calls += 1

    def close(self):
        self.events.append("close")


class RunEpisodeOrderTests(unittest.TestCase):
    def run_fake(self, provider, frames, *, timeout=None):
        events = []
        episodes = []

        def factory(*args, **kwargs):
            episode = FakeEpisode(events, frames)
            episodes.append(episode)
            return episode

        patches = [
            patch.object(compare, "ReferenceGame2048Episode", factory),
            patch.object(
                compare,
                "PlanningResourceMonitor",
                lambda: SimpleNamespace(
                    start=lambda: SimpleNamespace(stop=lambda: {}, snapshot=lambda: {})
                ),
            ),
            patch.object(
                compare,
                "EventJournal",
                lambda path: SimpleNamespace(close=lambda: None),
            ),
            patch.object(compare.time, "sleep", lambda seconds: None),
            patch.object(
                compare,
                "wait_for_reference_2048_planner_ready",
                lambda budget, deadline: (
                    events.append("planner_ready") or {"status": "ready"}
                ),
            ),
            patch.object(
                compare,
                "planner_search_budget",
                lambda episode: object() if provider == "planner" else None,
            ),
        ]
        if timeout is not None:
            patches.append(patch.object(compare, "PAGE_READY_TIMEOUT_SECONDS", timeout))
        with tempfile.TemporaryDirectory() as directory:
            from contextlib import ExitStack

            with ExitStack() as stack:
                for item in patches:
                    stack.enter_context(item)
                result = compare.run_episode(
                    provider, 479, 1, Path(directory), Path(directory) / "out"
                )
        return result, events, episodes[0]

    def test_every_provider_renders_before_initial_observation(self):
        for provider in ("cycling", "baseline", "planner"):
            with self.subTest(provider=provider):
                result, events, episode = self.run_fake(provider, [BLANK, RENDERED])
                self.assertEqual(result["page_ready"]["status"], "ready")
                self.assertIn("wait_ms", result["page_ready"])
                self.assertEqual(result["failure_stage"], "initial_observation")
                self.assertLess(
                    max(i for i, e in enumerate(events) if e == "page_probe"),
                    events.index("initial_observation"),
                )
                if provider == "planner":
                    self.assertLess(
                        events.index("planner_ready"),
                        events.index("initial_observation"),
                    )
                self.assertEqual(episode.input_calls, 0)

    def test_page_readiness_timeout_uses_dedicated_error_and_stage(self):
        result, events, episode = self.run_fake("cycling", [BLANK], timeout=0.0)
        self.assertEqual(result["failure_stage"], "page_readiness")
        self.assertEqual(
            result["failure"]["message"], "comparison page readiness deadline expired"
        )
        self.assertEqual(result["page_ready"]["status"], "timeout")
        self.assertNotIn("initial_observation", events)
        self.assertEqual(episode.input_calls, 0)

    def test_capture_unavailable_uses_dedicated_error_and_stage(self):
        def failing_probe(episode):
            return lambda: {"state": "capture_unavailable", "failure_type": "OSError"}

        with patch.object(compare, "page_probe_for", failing_probe):
            result, events, episode = self.run_fake("cycling", [BLANK])
        self.assertEqual(result["failure_stage"], "page_readiness")
        self.assertEqual(result["page_ready"]["status"], "capture_unavailable")
        self.assertEqual(result["page_ready"]["probe"]["failure_type"], "OSError")
        self.assertEqual(
            result["failure"]["message"],
            "comparison page readiness capture unavailable",
        )
        self.assertNotIn("initial_observation", events)
        self.assertEqual(episode.input_calls, 0)

    def test_launcher_without_probe_is_not_applicable_and_continues(self):
        with patch.object(compare, "page_probe_for", lambda episode: None):
            result, events, _ = self.run_fake("cycling", [BLANK])
        self.assertEqual(result["page_ready"]["status"], "not_applicable")
        self.assertEqual(result["failure_stage"], "initial_observation")

    def test_observation_deadline_constant_is_unchanged(self):
        self.assertEqual(compare.SCREEN_READY_TIMEOUT_SECONDS, 45.0)
        self.assertEqual(compare.PAGE_READY_TIMEOUT_SECONDS, 60.0)


if __name__ == "__main__":
    unittest.main()
