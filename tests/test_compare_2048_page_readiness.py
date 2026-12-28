from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from ai_game_player.screen_capture import ScreenFrame
from tools import compare_2048_windows_planning as compare
from tools.comparison_page_readiness import (
    page_failure_frame,
    page_readiness_context,
    probe_page_frame,
)
from tools.planning_failure_header import OwnedGameFailureHeader
from tools.run_2048_campaign import ReferenceGame2048Episode
from tools.reference_game_2048_launcher import (
    ReferenceGame2048Launcher,
    classify_page_frame,
)


# {
#   "責務": {"fake_frame": "指定した色の並びを持つ小さなBGRA frameを作る"},
#   "処理": ["色ごとに1画素ずつ並べる", "残りは最初の色で埋める"],
#   "引数": {"colors": "BGRA4バイトのbytesのlist"},
#   "戻り値": {"frame": "8x8の合成ScreenFrame"}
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
#   "責務": {"FakeClock": "時計とsleepを決定論的に進める"},
#   "フィールド": {"now": "現在の擬似秒"}
# }
class FakeClock:
    # {
    #   "責務": {"__init__": "擬似時刻を0秒で初期化する"},
    #   "処理": ["nowを0.0にする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __init__(self):
        self.now = 0.0

    # {
    #   "責務": {"__call__": "現在の擬似秒を返す"},
    #   "処理": ["nowを返す"],
    #   "引数": {},
    #   "戻り値": {"now": "現在の擬似秒"}
    # }
    def __call__(self):
        return self.now

    # {
    #   "責務": {"sleep": "擬似時刻を指定秒だけ進める。実時間は待たない"},
    #   "処理": ["nowへsecondsを加算する"],
    #   "引数": {"seconds": "進める秒数"},
    #   "戻り値": []
    # }
    def sleep(self, seconds):
        self.now += seconds


# {
#   "責務": {"ScriptedProbe": "呼ばれるたびに用意した状態を順に返す。尽きたら最後の状態を返す"},
#   "フィールド": {"states": "状態の列", "calls": "呼出回数"}
# }
class ScriptedProbe:
    # {
    #   "責務": {"__init__": "用意した状態の列を保持し、呼出回数を0にする"},
    #   "処理": ["状態の列をlistにコピーする", "callsを0にする"],
    #   "引数": {"states": "順に返す状態の列"},
    #   "戻り値": []
    # }
    def __init__(self, states):
        self.states = list(states)
        self.calls = 0

    # {
    #   "責務": {"__call__": "次の状態を {'state': 状態} の形で返す"},
    #   "処理": ["呼出回数に対応する状態を選ぶ", "尽きていれば最後の状態を使う", "呼出回数を1増やす"],
    #   "引数": {},
    #   "戻り値": {"probe_result": "stateを持つdict"}
    # }
    def __call__(self):
        state = self.states[min(self.calls, len(self.states) - 1)]
        self.calls += 1
        return {"state": state}


# {
#   "責務": {"WaitForPageReadyTests": "wait_for_comparison_page_ready の待機・打切り条件を検証する"},
#   "フィールド": {}
# }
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

    # {
    #   "責務": {"test_two_rendered_frames_inside_deadline_are_ready": "期限内に2連続rendered揃えばreadyになることを確かめる"},
    #   "処理": ["期限1.0秒、確認間隔0.5秒で待つ", "両方のprobeが期限より前に完了する", "readyで戻ることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_two_rendered_frames_inside_deadline_are_ready(self):
        clock = FakeClock()
        probe = ScriptedProbe(["rendered", "rendered"])
        result = compare.wait_for_comparison_page_ready(
            probe, 1.0, clock=clock, sleep=clock.sleep, poll_seconds=0.5
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(probe.calls, 2)

    # {
    #   "責務": {"test_rendered_pair_completed_after_deadline_is_timeout": "期限後に得た2連続renderedがreadyにならずtimeoutになることを確かめる"},
    #   "処理": ["期限1.0秒、確認間隔0.5秒で待つ", "1回目のprobeは期限直前(0.9秒)に完了し、rendered", "sleep後の2回目のprobeは期限後(1.4秒)に完了し、rendered", "statusがtimeoutでprobeが2回であることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rendered_pair_completed_after_deadline_is_timeout(self):
        clock = FakeClock()
        completion_times = [0.9, 1.4]

        # 呼出ごとに完了時刻を設定してから rendered を返す。期限後の完了を再現する。
        def probe():
            clock.now = completion_times[min(probe.calls, len(completion_times) - 1)]
            probe.calls += 1
            return {"state": "rendered"}

        probe.calls = 0
        result = compare.wait_for_comparison_page_ready(
            probe, 1.0, clock=clock, sleep=clock.sleep, poll_seconds=0.5
        )
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(probe.calls, 2)
        self.assertEqual(result["probe"]["state"], "rendered")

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
#   "責務": {"FakeEpisode": "run_episodeが触る面だけを持ち、呼出順と入力経路の呼出を記録する"},
#   "フィールド": {"events": "呼出順の記録", "input_calls": "入力経路の呼出回数"}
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

    # {
    #   "責務": {"_probe": "次のフレームを判定し、probe_page_renderの結果として返す"},
    #   "処理": ["page_probeの呼出を記録する", "残りフレームを1つ取り出す（最後の1枚は繰り返す）", "classify_page_frameで判定する"],
    #   "引数": {},
    #   "戻り値": {"probe_result": "classify_page_frameの結果dict"}
    # }
    def _probe(self):
        self.events.append("page_probe")
        frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return classify_page_frame(frame)

    # {
    #   "責務": {"capture_preflight": "初回観測の呼出を記録し、テスト用に例外で打ち切る"},
    #   "処理": ["initial_observationを記録する", "RuntimeErrorを送出する"],
    #   "引数": {"kwargs": "呼出元が渡す任意の引数（未使用）"},
    #   "戻り値": [],
    #   "エラー": {"RuntimeError": "常に送出する（初回観測の後で止めるため）"}
    # }
    def capture_preflight(self, **kwargs):
        self.events.append("initial_observation")
        raise RuntimeError("stop after initial observation")

    # {
    #   "責務": {"act": "入力経路の呼出回数を1増やす。入力は送らない"},
    #   "処理": ["input_callsを1増やす"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def act(self):
        self.input_calls += 1

    # {
    #   "責務": {"close": "closeの呼出順を記録する"},
    #   "処理": ["eventsへcloseを追加する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def close(self):
        self.events.append("close")


# {
#   "責務": {"RunEpisodeOrderTests": "run_episodeで描画準備と初回観測の順序・エラー経路を検証する"},
#   "フィールド": {}
# }
class RunEpisodeOrderTests(unittest.TestCase):
    # {
    #   "責務": {"run_fake": "FakeEpisodeでcompare.run_episodeを実行し、呼出順の記録を返す"},
    #   "処理": ["FakeEpisodeを作る生成関数を差し替える", "計測系の部品を差し替える", "run_episodeを呼ぶ", "記録した呼出順を返す"],
    #   "引数": {"provider": "比較対象のprovider", "frames": "page_probeが順に返すframe列", "timeout": "観測期限（省略可）", "evidence": "描画確認が保持したframeと参照値。指定時は失敗証跡を有効にする"},
    #   "戻り値": {"events": "呼出順の記録のlist"}
    # }
    def run_fake(self, provider, frames, *, timeout=None, evidence=None):
        events = []
        episodes = []

        def factory(*args, **kwargs):
            episode = FakeEpisode(events, frames)
            if evidence is not None:
                episode.launcher.page_probe_evidence = evidence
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
                    provider,
                    479,
                    1,
                    Path(directory),
                    Path(directory) / "out",
                    save_failure_evidence=evidence is not None,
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

    # {
    #   "責務": {"test_unserved_scripts_use_dedicated_error": "script未配信の期限切れは描画の遅さと別の文言になることを確かめる"},
    #   "処理": ["probeをscripts_unservedに固定し、期限0で実行する", "段階と文言を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_unserved_scripts_use_dedicated_error(self):
        def unserved_probe(episode):
            return lambda: {
                "state": "scripts_unserved",
                "unserved_scripts": ["application_js"],
            }

        with patch.object(compare, "page_probe_for", unserved_probe):
            result, events, _ = self.run_fake("cycling", [BLANK], timeout=0.0)
        self.assertEqual(result["failure_stage"], "page_readiness")
        self.assertEqual(
            result["failure"]["message"],
            "comparison page readiness startup scripts unserved",
        )
        self.assertNotIn("initial_observation", events)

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


# {
#   "責務": {"PageReadinessDiagnosticsTests": "期限切れの原因を切り分ける診断(Issue #1111)を検証する"},
#   "フィールド": {}
# }
class PageReadinessDiagnosticsTests(unittest.TestCase):
    # {
    #   "責務": {"probed_launcher": "fake captureで1回probeしたlauncherを返す"},
    #   "処理": ["GDIへ落ちた経路を持つfake captureを作る", "実launcherのprobe_page_renderを呼ぶ"],
    #   "引数": {},
    #   "戻り値": {"pair": "[launcher, probe結果]"}
    # }
    def probed_launcher(self):
        launcher = ReferenceGame2048Launcher.__new__(ReferenceGame2048Launcher)
        launcher.browser = SimpleNamespace(window_info=SimpleNamespace(handle=77))
        capture = SimpleNamespace(
            capture=lambda handle: BLANK,
            last_capture_backend="gdi",
            last_gdi_method="bitblt",
            last_backend_failure_reason="wgc_timeout",
            last_backend_error="NativeRuntimeError: detail",
        )
        return launcher, launcher.probe_page_render(capture=capture)

    # {
    #   "責務": {"test_blank_probe_records_color_and_backend": "空白probeに色値と取得経路が残ることを確かめる"},
    #   "処理": ["GDIのfake captureでprobeする", "結果と保持frameを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_blank_probe_records_color_and_backend(self):
        launcher, result = self.probed_launcher()
        self.assertEqual(result["solid_color_bgra"], "ffffffff")
        self.assertEqual(result["capture_backend"], "gdi")
        self.assertEqual(result["gdi_method"], "bitblt")
        self.assertEqual(result["backend_failure_reason"], "wgc_timeout")
        self.assertEqual(result["backend_error_type"], "NativeRuntimeError")
        self.assertIs(launcher.page_probe_evidence[0], BLANK)

    # {
    #   "責務": {"test_descriptive_backend_error_has_no_error_type": "説明文の失敗理由は型名として残さないことを確かめる"},
    #   "処理": ["型名形式でない失敗理由を持つfake captureでprobeする", "backend_error_typeがNoneであることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_descriptive_backend_error_has_no_error_type(self):
        for message in (
            "Native Runtime is unavailable",
            "Windows Graphics Capture is not supported by this Windows runtime",
            "library load failed: detail",
        ):
            with self.subTest(message=message):
                capture = SimpleNamespace(
                    capture=lambda handle: BLANK, last_backend_error=message
                )
                result = probe_page_frame(capture, 77)[0]
                self.assertIsNone(result["backend_error_type"])

    # {
    #   "責務": {"test_wait_records_counts_and_bounded_transitions": "件数が残り、変化点が上限で止まることを確かめる"},
    #   "処理": ["状態を交互に返すprobeで期限まで待つ", "件数と変化点を確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_wait_records_counts_and_bounded_transitions(self):
        clock = FakeClock()
        probe = ScriptedProbe(["blank", "not_ready"] * 20 + ["blank"])
        result = compare.wait_for_comparison_page_ready(
            probe, 30.0, clock=clock, sleep=clock.sleep, poll_seconds=1.0
        )
        self.assertEqual(result["probe_count"], 31)
        self.assertEqual(sum(result["state_counts"].values()), 31)
        self.assertEqual(len(result["transitions"]), 8)
        self.assertEqual(result["transitions"][1]["elapsed_ms"], 1000.0)

    # {
    #   "責務": {"test_context_isolates_unavailable_items": "取得できない項目が他の項目を壊さないことを確かめる"},
    #   "処理": ["一部の読取りを持たないlauncherを渡す", "各項目を確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_context_isolates_unavailable_items(self):
        launcher = SimpleNamespace(
            window_info=SimpleNamespace(handle=5),
            browser_process=SimpleNamespace(pid=9, poll=lambda: None),
            server=SimpleNamespace(page_response_summary=lambda: "ok=1"),
        )
        context = page_readiness_context(
            launcher, window_snapshot=lambda handle, pid: {"hwnd": handle, "pid": pid}
        )
        self.assertEqual(context["window"], {"hwnd": 5, "pid": 9})
        self.assertEqual(context["page_responses"], "ok=1")
        self.assertIsNone(context["browser_exit_code"])
        self.assertEqual(context["server_resources"]["error_type"], "AttributeError")

    # {
    #   "責務": {"test_timeout_keeps_context_and_original_failure": "期限切れでcontextが残り、元の失敗が変わらないことを確かめる"},
    #   "処理": ["空白frameで期限切れにする", "contextと失敗文言を確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_timeout_keeps_context_and_original_failure(self):
        result, _, _ = RunEpisodeOrderTests().run_fake("cycling", [BLANK], timeout=0.0)
        self.assertIn("server_resources", result["page_ready"]["context"])
        self.assertEqual(
            result["failure"]["message"], "comparison page readiness deadline expired"
        )

    # {
    #   "責務": {"test_probe_frame_produces_failure_header": "保持したframeから失敗headerを作れることを確かめる"},
    #   "処理": ["probeしたframeと参照値をemitへ渡す", "readyと取得経路を確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_probe_frame_produces_failure_header(self):
        launcher, _ = self.probed_launcher()
        frame, reference = page_failure_frame(SimpleNamespace(launcher=launcher))
        lines = []
        header = OwnedGameFailureHeader(
            enabled=True, provider="planner", seed=479, write_line=lines.append
        )
        # PNG化はPillowが要るので差し替える(符号化はtest_planning_failure_headerの範囲)。
        with (
            patch.object(header, "_owned_target", lambda episode: (77, 9)),
            patch.object(header, "_encode_png", lambda frame, crop: b"png"),
        ):
            result = header.emit(
                SimpleNamespace(),
                failed=True,
                frame=frame,
                crop_bbox=compare.preflight_failure_bbox(frame),
                capture_diagnostics=reference,
            )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["capture"]["backend"], "gdi")

    # {
    #   "責務": {"test_page_timeout_passes_probe_frame_to_preflight_header": "run_episodeの期限切れがprobeのframeをheaderへ渡すことを確かめる"},
    #   "処理": ["emitを記録用に差し替える", "frame、参照値、scopeを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_page_timeout_passes_probe_frame_to_preflight_header(self):
        seen = {}

        def record(header, episode, **kwargs):
            seen.update(kwargs)
            return {"status": "ready"}

        reference = {"backend": "gdi"}
        with patch.object(compare.OwnedGameFailureHeader, "emit", record):
            RunEpisodeOrderTests().run_fake(
                "cycling", [BLANK], timeout=0.0, evidence=(BLANK, reference)
            )
        self.assertIs(seen["frame"], BLANK)
        self.assertIs(seen["capture_diagnostics"], reference)
        self.assertEqual(seen["diagnostic_scope"], "preflight_board")

    # {
    #   "責務": {"test_header_accepts_episode_in_page_readiness_state": "描画準備中の実episode型でもheaderが出ることを確かめる"},
    #   "処理": ["構築直後の状態を持つepisodeを作る", "preflight_boardでemitしてreadyを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_header_accepts_episode_in_page_readiness_state(self):
        launcher, _ = self.probed_launcher()
        frame, reference = page_failure_frame(SimpleNamespace(launcher=launcher))
        # 実クラスの型と、構築直後(page_readiness時点)の状態で所有確認を通す。
        episode = ReferenceGame2048Episode.__new__(ReferenceGame2048Episode)
        episode._comparison_preflight = True
        episode._safety_rearmed = False
        episode.launcher = SimpleNamespace(
            window_info=SimpleNamespace(handle=77, process_id=9),
            browser_process=SimpleNamespace(pid=9, poll=lambda: None),
        )
        episode.source = SimpleNamespace(window_handle=77)
        header = OwnedGameFailureHeader(
            enabled=True,
            provider="planner",
            seed=479,
            write_line=lambda line: None,
            probe=lambda handle: SimpleNamespace(valid=True, handle=handle, pid=9),
        )
        with patch.object(header, "_encode_png", lambda frame, crop: b"png"):
            result = header.emit(
                episode,
                failed=True,
                frame=frame,
                crop_bbox=compare.preflight_failure_bbox(frame),
                capture_diagnostics=reference,
                diagnostic_scope="preflight_board",
            )
        self.assertEqual(result["status"], "ready")

    # {
    #   "責務": {"test_header_without_frame_reports_frame_not_captured": "frameなしの理由がframe_not_capturedになることを確かめる"},
    #   "処理": ["frame=Noneでemitする", "理由を確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_header_without_frame_reports_frame_not_captured(self):
        header = OwnedGameFailureHeader(
            enabled=True, provider="planner", seed=479, write_line=lambda line: None
        )
        with patch.object(header, "_owned_target", lambda episode: (77, 9)):
            result = header.emit(
                SimpleNamespace(),
                failed=True,
                frame=None,
                crop_bbox=None,
                capture_diagnostics={},
            )
        self.assertEqual(result["reason"], "frame_not_captured")


if __name__ == "__main__":
    unittest.main()
