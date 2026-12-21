from pathlib import Path
from contextlib import redirect_stdout
import io
import json
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import patch

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.campaign_contract import CampaignState
from ai_game_player.run_control import RunController
from ai_game_player.decision_withheld import DecisionDisposition
from ai_game_player.planning_contract import SearchBudget
from ai_game_player.planning_outcome import PlanningOutcome
from ai_game_player.planning_readiness import PlannerNotReady
from ai_game_player.planning_result import PlanningCounters
from ai_game_player.models import ScreenObservation
from ai_game_player.screen_capture import ScreenFrame
from tools import compare_2048_windows_planning as comparison


READINESS_BUDGET = SearchBudget(max_depth=2, max_nodes=10000, wall_time_ms=400)


class FakeMonitor:
    def start(self):
        return self

    def close(self):
        return {"samples": 3}


class FakeEpisode:
    def capture_preflight(self, *, expected_rearm_token, **kwargs):
        self.pipeline.controller.ensure_running(expected_rearm_token)
        return self.observe(**kwargs)

    def activate_preflight(self, *, expected_rearm_token, **kwargs):
        self.pipeline.controller.ensure_running(expected_rearm_token)
        return self.observe(**kwargs)

    def validate_preprocessing(self):
        return {"match": True, "binary": {"sha256": "fixture"}}

    def __init__(self, *args, **kwargs):
        self.wgc_timeout_ms = kwargs.get("wgc_timeout_ms")
        self.records = []
        self.frame_count = 0
        self.closed = False
        self.launcher = SimpleNamespace(
            server=SimpleNamespace(test_seed_metadata={"seed": kwargs["test_seed"]})
        )
        self.source = SimpleNamespace(not_before=0, latest_observation=None)
        self.pipeline = SimpleNamespace(
            controller=RunController(),
            engine=SimpleNamespace(provider=SimpleNamespace()),
            run_and_execute=self.execute,
            load_execution_history=lambda: self.records,
        )

    def execute(self, expected_rearm_token=None, **kwargs):
        self.pipeline.controller.ensure_running(expected_rearm_token)
        result = ExecutionResult("move", True, "fixture", "sent")
        self.records.append(result)
        return result

    def observe(self, **kwargs):
        self.frame_count += 1
        self.source.latest_observation = ScreenObservation(
            "fixture",
            100,
            100,
            features={
                "capture_metadata": {
                    "source_id": "comparison-fixture",
                    "source_generation": 1,
                    "frame_id": f"frame-{self.frame_count}",
                    "monotonic_ns": time.monotonic_ns(),
                },
                "game_2048": {
                    "board": [
                        [2 + 2 * len(self.records), 0, 0, 0],
                        [0] * 4,
                        [0] * 4,
                        [0] * 4,
                    ]
                },
            },
        )
        return CampaignState(f"board{len(self.records)}", False, 0, 2)

    def close(self):
        self.closed = True


class WindowsPlanningComparisonTests(unittest.TestCase):
    # {
    #   責務: [hold_episodeの判断期限を実時間から切り離し、準備時間の長さに左右されない決定的な時計で検査する]
    #   処理: [comparisonのtime参照だけを偽時計へ差し替え、入力(select)は偽時計を進めるだけにして実時間の待ちをなくす]
    #   引数: [outcomes: 判断結果の列, during_hold: 保留中に呼ぶ関数, capture_mode: 観測の種類, with_plan: 計画結果を持つか, deadline_seconds: 偽時計上の判断開始期限までの秒数, select_delay: 入力1回の偽時計上の所要秒数]
    #   戻り値: [(comparison.run_episodeの結果辞書, 最後に作られたFakeEpisode)]
    # }
    def hold_episode(
        self,
        outcomes,
        *,
        during_hold=None,
        capture_mode="fresh",
        with_plan=False,
        deadline_seconds=None,
        select_delay=0.0,
    ):
        episodes = []
        remaining = iter(outcomes)
        # 偽時計: 準備に実時間がかかっても期限判定は変わらない。入力だけが時計を進める。
        clock = [1000.0]

        def advance(seconds):
            clock[0] += seconds

        fake_time = SimpleNamespace(
            monotonic=lambda: clock[0],
            monotonic_ns=lambda: round(clock[0] * 1e9),
            sleep=advance,
        )

        class Episode(FakeEpisode):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                episodes.append(self)
                if with_plan:
                    self.pipeline.engine.provider.last_planning_result = (
                        SimpleNamespace(
                            reason="compute_budget",
                            completed_depth=0,
                            counters=PlanningCounters(nodes_visited=7),
                        )
                    )

            def observe(self, **kwargs):
                old = self.source.latest_observation
                state = super().observe(**kwargs)
                # フレーム時刻も偽時計で刻む(実時計の起動後秒数に依存させない。
                # Linux CIは起動直後で実時計が偽時計の開始値より小さく、保留後の新フレーム検査が落ちる)。
                advance(0.001)
                metadata = self.source.latest_observation.features["capture_metadata"]
                metadata["monotonic_ns"] = round(clock[0] * 1e9)
                if self.frame_count > 2 and capture_mode == "cached":
                    self.source.latest_observation = old
                if self.frame_count > 2 and capture_mode == "target_lost":
                    raise RuntimeError("owned target was lost")
                return state

        def run(orchestrator, **kwargs):
            choice = next(remaining)
            if choice == "select":
                advance(select_delay)
                return episodes[0].execute()
            if during_hold is not None:
                during_hold(episodes[0])
            return DecisionDisposition(
                PlanningOutcome(choice), ("planning_unavailable",), "planner"
            )

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", Episode),
            patch.object(comparison.DecisionOrchestrator, "run", run),
            patch.object(comparison, "time", fake_time),
            patch.object(
                comparison.TesseractOcrRecognizer, "optional", return_value=object()
            ),
            patch.object(
                comparison,
                "evaluate_visible_score",
                return_value={"value": 0, "confidence": 0.9},
            ),
        ):
            extra = {}
            if deadline_seconds is not None:
                extra["deadline_monotonic"] = clock[0] + deadline_seconds
            result = comparison.run_episode(
                "planner", 480, 12, Path(directory), Path(directory), **extra
            )
        return result, episodes[0]

    def readiness_episode(self, calls):
        class Episode(FakeEpisode):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.pipeline.engine.provider = SimpleNamespace(
                    planner=object(), search_budget=READINESS_BUDGET
                )

            def capture_preflight(self, **kwargs):
                calls.append("capture_preflight")
                raise RuntimeError("stop here")

            def activate_preflight(self, **kwargs):
                calls.append("activate_preflight")
                return super().activate_preflight(**kwargs)

        return Episode

    def run_readiness(self, provider, gate, calls):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(
                comparison, "ReferenceGame2048Episode", self.readiness_episode(calls)
            ),
            patch.object(comparison, "wait_for_reference_2048_planner_ready", gate),
        ):
            return comparison.run_episode(
                provider, 481, 12, Path(directory), Path(directory)
            )

    def test_planner_waits_for_worker_readiness_before_any_observation(self):
        calls = []

        def gate(budget, deadline, **kwargs):
            calls.append(("gate", budget, deadline - time.monotonic()))
            return {"status": "ready", "probe_count": 2}

        result = self.run_readiness("planner", gate, calls)
        self.assertEqual(calls[0][0], "gate")
        self.assertIs(calls[0][1], READINESS_BUDGET)
        self.assertLessEqual(calls[0][2], comparison.PLANNER_READY_TIMEOUT_SECONDS)
        self.assertEqual(calls[1], "capture_preflight")
        self.assertEqual(result["planner_readiness"]["status"], "ready")
        self.assertEqual(result["failure_stage"], "initial_observation")
        self.assertEqual(
            comparison.comparison_summary(result)["planner_readiness"]["status"],
            "ready",
        )

    def test_unready_planner_fails_closed_before_activation_without_input(self):
        calls = []

        def gate(budget, deadline, **kwargs):
            raise PlannerNotReady(
                "planner worker not ready within the startup deadline",
                {"status": "not_ready", "probe_count": 9},
            )

        result = self.run_readiness("planner", gate, calls)
        self.assertEqual(calls, [])
        self.assertEqual(result["failure_stage"], "planner_readiness")
        self.assertEqual(result["failure"]["type"], "PlannerNotReady")
        self.assertEqual(result["planner_readiness"]["status"], "not_ready")
        self.assertEqual(result["actions"], 0)
        self.assertFalse(result["success"])

    def test_baseline_provider_never_waits_for_planner_readiness(self):
        calls = []

        def gate(budget, deadline, **kwargs):
            calls.append("gate")

        result = self.run_readiness("baseline", gate, calls)
        self.assertEqual(calls, ["capture_preflight"])
        self.assertEqual(result["planner_readiness"], {"status": "not_applicable"})

    def test_each_attempt_keeps_its_own_fixed_worker_metadata(self):
        current = {"parent_timing": {"spawn_started_at_ns": 1}}

        # The existing fake fixture reuses one mutable diagnostic object.
        def factory(*args, **kwargs):
            episode = FakeEpisode(*args, **kwargs)
            episode.pipeline.engine.provider.runtime_diagnostics = lambda: {
                "worker": current
            }
            return episode

        def run(orchestrator, **kwargs):
            current["parent_timing"]["spawn_started_at_ns"] += 1
            return DecisionDisposition(
                PlanningOutcome.ABSTAIN, ("planning_unavailable",), "planner"
            )

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", factory),
            patch.object(comparison.DecisionOrchestrator, "run", run),
            patch.object(
                comparison.TesseractOcrRecognizer, "optional", return_value=object()
            ),
            patch.object(
                comparison,
                "evaluate_visible_score",
                return_value={"value": 0, "confidence": 0.9},
            ),
        ):
            result = comparison.run_episode(
                "planner", 479, 12, Path(directory), Path(directory)
            )
        self.assertEqual(
            [
                a["worker_diagnostic"]["parent_timing"]["spawn_started_at_ns"]
                for a in result["attempt_records"]
            ],
            list(range(2, 14)),
        )
        self.assertFalse(result["success"])

    def test_all_twelve_holds_consume_attempts_without_inputs_and_fail_gate(self):
        result, episode = self.hold_episode(["abstain"] * 12, with_plan=True)
        self.assertFalse(result["success"])
        self.assertEqual(
            (result["attempts"], result["holds"], result["actions"]), (12, 12, 0)
        )
        self.assertEqual(result["hold_rate"], 1)
        self.assertEqual(result["nodes"], 12 * 7)
        self.assertTrue(result["all_attempts_held"])
        self.assertEqual(result["board_changes"], 0)
        self.assertEqual(episode.records, [])
        self.assertEqual(len(result["latency_ms"]["samples"]), 12)
        self.assertEqual(len(result["attempt_records"]), 12)
        self.assertEqual(result["resources"]["samples"], 3)
        self.assertEqual(episode.frame_count, 13)
        self.assertTrue(episode.closed)

    def test_no_deadline_keeps_the_short_attempt_cap_behavior(self):
        result, _ = self.hold_episode(["select"] * 12)
        self.assertEqual(result["stop_reason"], "attempt_cap_reached")
        self.assertEqual(result["attempts"], 12)

    def test_deadline_stops_new_decisions_but_never_cuts_an_inflight_one(self):
        result, episode = self.hold_episode(
            ["select"] * 12, deadline_seconds=0.4, select_delay=0.15
        )
        self.assertEqual(result["stop_reason"], "wall_budget_reached")
        self.assertLess(result["attempts"], 12)
        # 開始済みの判断はすべて入力まで完了している。
        self.assertEqual(result["actions"], result["attempts"])
        self.assertEqual(len(episode.records), result["actions"])
        self.assertTrue(episode.closed)

    def test_expired_deadline_starts_no_decision_and_no_input(self):
        result, episode = self.hold_episode(["select"] * 12, deadline_seconds=-1.0)
        self.assertEqual(result["stop_reason"], "wall_budget_reached")
        self.assertEqual((result["attempts"], result["actions"]), (0, 0))
        self.assertEqual(episode.records, [])
        self.assertFalse(result["success"])

    # {
    #   責務: [test_terminal_reached_by_the_last_input_reports_terminal: 最後の入力での終局を停止理由と得点評価へ伝える]
    #   処理: [12回目の入力後に終局する偽episodeを実行し、stop_reasonと評価引数を確認する]
    #   引数: [なし]
    #   戻り値: []
    # }
    def test_terminal_reached_by_the_last_input_reports_terminal(self):
        class LastInputTerminal(FakeEpisode):
            def observe(self, **kwargs):
                state = super().observe(**kwargs)
                return CampaignState(state.signature, len(self.records) >= 12, 0, 2)

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", LastInputTerminal),
            patch.object(
                comparison.DecisionOrchestrator,
                "run",
                lambda orchestrator, **kwargs: orchestrator.pipeline.run_and_execute(),
            ),
            patch.object(
                comparison.TesseractOcrRecognizer, "optional", return_value=object()
            ),
            patch.object(
                comparison,
                "evaluate_visible_score",
                return_value={"value": 0, "confidence": 0.9},
            ) as evaluate,
        ):
            result = comparison.run_episode(
                "cycling", 480, 12, Path(directory), Path(directory)
            )
        self.assertEqual(result["attempts"], 12)
        self.assertEqual(result["stop_reason"], "terminal")
        # 終局したepisodeだけ、得点評価へfade後のframeを要求する。
        self.assertIs(evaluate.call_args.kwargs["terminal"], True)

    def test_deadline_stop_needs_only_one_input_but_keeps_the_other_gates(self):
        result, _ = self.hold_episode(
            ["select"] + ["abstain"] * 11, deadline_seconds=0.12, select_delay=0.15
        )
        self.assertEqual(result["stop_reason"], "wall_budget_reached")
        self.assertEqual(result["actions"], 1)
        self.assertTrue(result["minimum_actual_input_met"])
        self.assertTrue(result["stopped_input_rejected"])

    def test_terminal_state_is_reported_as_the_stop_reason(self):
        class Terminal(FakeEpisode):
            def observe(self, **kwargs):
                state = super().observe(**kwargs)
                return CampaignState(state.signature, True, 0, 2)

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", Terminal),
        ):
            result = comparison.run_episode(
                "cycling", 480, 12, Path(directory), Path(directory)
            )
        self.assertEqual(result["stop_reason"], "terminal")
        self.assertEqual(result["attempts"], 0)

    def test_one_hold_then_eleven_inputs_reports_the_hold_and_same_attempt_cap(self):
        result, episode = self.hold_episode(["abstain"] + ["select"] * 11)
        self.assertTrue(result["success"])
        self.assertEqual(
            (result["attempts"], result["holds"], result["actions"]), (12, 1, 11)
        )
        self.assertAlmostEqual(result["hold_rate"], 1 / 12)
        self.assertFalse(result["all_attempts_held"])
        self.assertEqual(result["board_changes"], 11)
        self.assertEqual(len(result["latency_ms"]["samples"]), 12)
        self.assertEqual(len(result["attempt_records"]), 12)
        self.assertEqual(result["attempt_records"][0]["outcome"], "abstain")
        self.assertTrue(result["stopped_input_rejected"])
        self.assertTrue(result["stale_generation_rejected"])
        summary = comparison.comparison_summary(result)
        self.assertEqual(summary["decision_attempt_count"], 12)
        self.assertAlmostEqual(summary["hold_rate"], 1 / 12)
        self.assertEqual(summary["confirmed_actual_actions"], 11)
        self.assertEqual(len(episode.records), 11)

    def test_stop_or_rearm_during_hold_never_captures_or_sends_another_input(self):
        for rearm in (False, True):
            with self.subTest(rearm=rearm):

                def interrupt(episode):
                    episode.pipeline.controller.stop("fixture Stop")
                    if rearm:
                        episode.pipeline.controller.start()

                result, episode = self.hold_episode(["abstain"], during_hold=interrupt)
                self.assertFalse(result["success"])
                self.assertEqual((result["attempts"], result["actions"]), (1, 0))
                self.assertEqual(len(result["latency_ms"]["samples"]), 1)
                self.assertEqual(episode.records, [])
                self.assertEqual(episode.frame_count, 2)

    def test_escalate_target_loss_and_cached_capture_end_the_bounded_comparison(self):
        for disposition, capture in (
            ("escalate", "fresh"),
            ("abstain", "cached"),
            ("abstain", "target_lost"),
        ):
            with self.subTest(disposition=disposition, capture=capture):
                result, episode = self.hold_episode([disposition], capture_mode=capture)
                self.assertFalse(result["success"])
                self.assertEqual((result["attempts"], result["actions"]), (1, 0))
                self.assertEqual(episode.records, [])

    def test_initial_unknown_requires_fresh_available_parity_before_any_input(self):
        unknown = {
            "match": False,
            "semantic_available": [False, False],
            "semantic_values_equal": True,
            "primitive_fields_equal": {"signature": True},
            "candidate_equal": True,
            "baseline_values_equal": True,
        }
        for recover in (True, False):
            with self.subTest(recover=recover):
                instances = []
                observations = []

                class InitialEpisode(FakeEpisode):
                    def __init__(self, *args, **kwargs):
                        super().__init__(*args, **kwargs)
                        self.parity_calls = 0
                        instances.append(self)

                    def observe(self, **kwargs):
                        observations.append((len(self.records), kwargs))
                        return super().observe(**kwargs)

                    def validate_preprocessing(self):
                        self.parity_calls += 1
                        return (
                            {"match": True}
                            if recover and self.parity_calls == 2
                            else unknown
                        )

                with (
                    tempfile.TemporaryDirectory() as directory,
                    patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
                    patch.object(
                        comparison, "ReferenceGame2048Episode", InitialEpisode
                    ),
                    patch.object(
                        comparison.TesseractOcrRecognizer,
                        "optional",
                        return_value=object(),
                    ),
                    patch.object(
                        comparison,
                        "evaluate_visible_score",
                        return_value={"value": 0, "confidence": 0.9},
                    ),
                ):
                    result = comparison.run_episode(
                        "planner", 479, 3, Path(directory), Path(directory)
                    )
                self.assertEqual(result["actions"], 3 if recover else 0)
                self.assertEqual(instances[0].parity_calls, 2 if recover else 3)
                self.assertEqual(
                    len(result["preprocessing_attempts"]), 2 if recover else 3
                )
                self.assertTrue(
                    all(count == 0 for count, _ in observations[: 2 if recover else 3])
                )
                self.assertEqual(
                    observations[1][1]["deadline_monotonic"],
                    observations[0][1]["deadline_monotonic"],
                )
                self.assertGreater(instances[0].source.not_before, 0)
                self.assertEqual(result["success"], recover)

    def test_initial_available_mismatch_is_not_retried(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", FakeEpisode),
            patch.object(
                FakeEpisode,
                "validate_preprocessing",
                return_value={"match": False, "semantic_available": [True, True]},
            ) as parity,
        ):
            result = comparison.run_episode(
                "planner", 479, 3, Path(directory), Path(directory)
            )
        self.assertEqual(parity.call_count, 1)
        self.assertEqual(result["actions"], 0)
        self.assertFalse(result["success"])

    def test_initial_capture_cannot_extend_the_original_ready_deadline(self):
        now = [100.0]

        class SlowInitialEpisode(FakeEpisode):
            def observe(self, **kwargs):
                now[0] += comparison.SCREEN_READY_TIMEOUT_SECONDS + 1
                return super().observe(**kwargs)

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", SlowInitialEpisode),
            patch.object(comparison.time, "monotonic", side_effect=lambda: now[0]),
        ):
            result = comparison.run_episode(
                "planner", 479, 3, Path(directory), Path(directory)
            )
        self.assertEqual(result["actions"], 0)
        self.assertFalse(result["success"])
        self.assertIn("ready deadline", result["failure"]["message"])

    def test_fresh_after_parity_cannot_turn_unknown_board_into_an_input(self):
        class UnknownFreshEpisode(FakeEpisode):
            def observe(self, **kwargs):
                state = super().observe(**kwargs)
                self.source.latest_observation.features["game_2048"]["board"][0][0] = (
                    None
                )
                return state

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", UnknownFreshEpisode),
        ):
            result = comparison.run_episode(
                "cycling", 479, 3, Path(directory), Path(directory)
            )
        self.assertEqual(result["actions"], 0)
        self.assertFalse(result["success"])
        self.assertIn("typed board unavailable", result["failure"]["message"])

    def test_failure_header_is_diagnostic_top_strip_without_changing_ocr_region(self):
        frame = ScreenFrame(1000, 800, bytes(1000 * 800 * 4))
        original = [410, 63, 225, 94]
        self.assertEqual(
            comparison.failure_header_bbox(frame, original), [202, 0, 640, 240]
        )
        self.assertEqual(original, [410, 63, 225, 94])
        self.assertEqual(
            comparison.failure_header_bbox(ScreenFrame(20, 10, bytes(800))),
            [0, 0, 20, 10],
        )

    def test_whole_page_number_without_a_score_label_is_never_the_metric(self):
        frame = ScreenFrame(2, 2, bytes(16))
        episode = SimpleNamespace(
            source=SimpleNamespace(
                window_handle=1,
                capture_evaluation_frame=lambda: (
                    frame,
                    {"status": "fresh_evaluation_frame"},
                ),
            )
        )
        observation = ScreenObservation(
            "score",
            2,
            2,
            features={"ocr_candidates": [{"text": "2048", "confidence": 0.99}]},
        )
        with (
            patch.object(comparison.FrameAnalyzer, "analyze", return_value=observation),
            patch.object(
                comparison.ReferenceGame2048Adapter,
                "adapt",
                return_value=(
                    ScreenObservation(
                        "score",
                        2,
                        2,
                        features={
                            "game_2048": {"score": 2048, "score_confidence": 0.99}
                        },
                    ),
                    [],
                ),
            ),
        ):
            result = comparison.evaluate_visible_score(episode, object())
        self.assertIsNone(result["value"])
        self.assertEqual(result["confidence"], 0)
        self.assertEqual(result["attempts"][0]["value"], 2048)
        self.assertEqual(
            result["attempts"][1]["status"], "score_label_unavailable_or_ambiguous"
        )

    def test_short_comparison_requires_actual_inputs_and_stop_stale_rejection(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(
                comparison, "ReferenceGame2048Episode", side_effect=FakeEpisode
            ) as factory,
            (
                patch.object(
                    comparison.TesseractOcrRecognizer, "optional", return_value=object()
                )
            ),
            (
                patch.object(
                    comparison,
                    "evaluate_visible_score",
                    return_value={"value": 8, "confidence": 0.9},
                )
            ),
        ):
            result = comparison.run_episode(
                "planner", 479, 3, Path(directory), Path(directory)
            )
        self.assertTrue(result["success"])
        self.assertEqual(factory.call_args.kwargs["wgc_timeout_ms"], 250)
        self.assertEqual(result["actions"], 3)
        self.assertEqual(result["execution_history_count"], 3)
        self.assertTrue(result["stopped_input_rejected"])
        self.assertTrue(result["stale_generation_rejected"])
        self.assertEqual(result["score_evaluation"]["value"], 8)
        self.assertEqual(len(result["latency_ms"]["samples"]), 3)
        self.assertEqual(result["board_changes"], 3)

    def test_sent_messages_without_observed_board_changes_cannot_pass(self):
        observe = FakeEpisode.observe

        def unchanged(episode, **kwargs):
            state = observe(episode, **kwargs)
            episode.source.latest_observation.features["game_2048"]["board"] = [
                [2, 0, 0, 0],
                [0] * 4,
                [0] * 4,
                [0] * 4,
            ]
            return state

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", FakeEpisode),
            patch.object(FakeEpisode, "observe", unchanged),
            patch.object(
                comparison.TesseractOcrRecognizer, "optional", return_value=object()
            ),
            patch.object(
                comparison,
                "evaluate_visible_score",
                return_value={"value": 0, "confidence": 0.9},
            ),
        ):
            result = comparison.run_episode(
                "cycling", 479, 3, Path(directory), Path(directory)
            )
        self.assertFalse(result["success"])
        self.assertEqual(result["actions"], 3)
        self.assertEqual(result["board_changes"], 0)
        self.assertTrue(result["stopped_input_rejected"])
        self.assertIn("observed board change", result["failure"]["message"])

    def test_missing_score_is_failure_and_owned_episode_is_closed(self):
        instances = []

        def factory(*args, **kwargs):
            episode = FakeEpisode(*args, **kwargs)
            instances.append(episode)
            return episode

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", side_effect=factory),
            (
                patch.object(
                    comparison.TesseractOcrRecognizer, "optional", return_value=object()
                )
            ),
            (
                patch.object(
                    comparison, "evaluate_visible_score", return_value={"value": None}
                )
            ),
        ):
            result = comparison.run_episode(
                "baseline", 479, 3, Path(directory), Path(directory)
            )
        self.assertFalse(result["success"])
        self.assertIn("visible score OCR", result["failure"]["message"])
        self.assertTrue(instances[0].closed)
        summary = comparison.comparison_summary(result)
        self.assertEqual(summary["failure_stage"], "score_evaluation")
        self.assertEqual(summary["confirmed_actual_actions"], 3)
        self.assertEqual(summary["score_status"], "unavailable")
        self.assertEqual(summary["stop_probe"], "unverified")

    def test_missing_optional_sampler_becomes_a_reported_failure(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(
                comparison,
                "PlanningResourceMonitor",
                side_effect=ImportError("optional sampler unavailable"),
            ),
        ):
            result = comparison.run_episode(
                "planner", 479, 3, Path(directory), Path(directory)
            )
        self.assertFalse(result["success"])
        self.assertEqual(result["failure"]["type"], "ImportError")
        self.assertIsNone(result["resources"])

    def test_nonselect_preserves_current_core_reason_without_fake_input(self):
        def factory(*args, **kwargs):
            episode = FakeEpisode(*args, **kwargs)
            episode.pipeline.engine.provider.last_planning_result = SimpleNamespace(
                reason="invalid_model_or_quality"
            )
            episode.pipeline.engine.provider.last_policy_decision = SimpleNamespace(
                reason_codes=("planning_unavailable",)
            )
            return episode

        withheld = DecisionDisposition(
            PlanningOutcome.ABSTAIN, ("planning_unavailable",), "planner"
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "PlanningResourceMonitor", FakeMonitor),
            patch.object(comparison, "ReferenceGame2048Episode", side_effect=factory),
            patch.object(comparison.DecisionOrchestrator, "run", return_value=withheld),
            patch.object(
                comparison.TesseractOcrRecognizer, "optional", return_value=object()
            ),
            patch.object(
                comparison,
                "evaluate_visible_score",
                return_value={"value": 0, "confidence": 0.9},
            ),
        ):
            result = comparison.run_episode(
                "planner", 479, 3, Path(directory), Path(directory)
            )
        summary = comparison.comparison_summary(result)
        self.assertFalse(summary["success"])
        self.assertEqual(summary["core_reason"], "invalid_model_or_quality")
        self.assertEqual(summary["policy_reason_codes"], ["planning_unavailable"])
        self.assertEqual(summary["disposition"], "abstain")
        self.assertEqual(summary["confirmed_actual_actions"], 0)
        self.assertEqual(summary["score"], 0)
        self.assertEqual(summary["stop_probe"], "rejected")

    def test_cli_emits_bounded_episode_summary_before_report_publication(self):
        captured = io.StringIO()
        published_counts = []

        def episode(provider, *args, **kwargs):
            return {
                "provider": provider,
                "seed": 479,
                "success": False,
                "actions": 0,
                "failure": {
                    "type": "RuntimeError",
                    "message": "x" * 2000 + "\nsecond line",
                },
                "failure_stage": "game_initialization",
                "wall_seconds": 1.5,
                "raw_frame": "must not be logged",
                "profile": {"private": True},
            }

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(comparison, "os", SimpleNamespace(name="nt")),
            patch.object(
                comparison, "new_probe_directory", return_value=Path(directory)
            ),
            patch.object(comparison, "run_episode", side_effect=episode),
            patch.object(comparison.subprocess, "check_output", return_value="test\n"),
            patch.object(
                comparison, "source_fingerprint", return_value={"hash": "same"}
            ),
            patch.object(
                comparison,
                "publish_validation_report",
                side_effect=lambda *args: published_counts.append(
                    len(captured.getvalue().splitlines())
                ),
            ),
            redirect_stdout(captured),
        ):
            self.assertEqual(comparison.main(["--allow-live-input"]), 1)
        lines = captured.getvalue().splitlines()
        summaries = [json.loads(line) for line in lines[:3]]
        self.assertEqual(
            [s["provider"] for s in summaries], ["cycling", "baseline", "planner"]
        )
        self.assertEqual(published_counts, [1, 2, 3, 3])
        self.assertTrue(all(len(s["failure_message"]) == 512 for s in summaries))
        self.assertNotIn("must not be logged", captured.getvalue())
        self.assertNotIn("private", captured.getvalue())
