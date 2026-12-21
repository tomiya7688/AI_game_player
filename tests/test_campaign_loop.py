import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player.campaign_contract import (
    CampaignActionResult,
    CampaignConfig,
    CampaignFailure,
    CampaignState,
)
from ai_game_player.campaign_loop import (
    CampaignLoop,
    CampaignProgress,
    _outcome_for_state_change,
)


# {
#   "責務": "テスト終了時に削除される一時ディレクトリを作る",
#   "処理": "TemporaryDirectoryを作り、後始末をunittestのaddCleanupへ登録する",
#   "引数": ["case: 後始末を登録するunittest.TestCase"],
#   "戻り値": ["str: 一時ディレクトリのパス"]
# }
def make_temp_dir(case):
    directory = tempfile.TemporaryDirectory()
    case.addCleanup(directory.cleanup)
    return directory.name


# {
#   "責務": "画面状態の列を順に返すCampaignEpisodeの代役を作る",
#   "処理": "observeは状態を順に返し、actは指定結果を返す。record_outcomeとcloseは記録用のMockにする",
#   "引数": ["states: observeが順に返すCampaignStateの一覧", "action: actが返すCampaignActionResult（省略時は実行済みlive操作）"],
#   "戻り値": ["unittest.mock.Mock: CampaignEpisodeの代役"]
# }
def scripted_episode(states, action=None):
    episode = mock.Mock()
    episode.observe.side_effect = list(states)
    episode.act.return_value = action or CampaignActionResult("a1", True, "live")
    return episode


# {
#   "責務": "時刻を固定した決定論的なCampaignLoopを作る",
#   "処理": "clockは常に0.0を返し、sleeperはMockにする。deadlineは到達しないためstep上限やmilestoneで止まる",
#   "引数": ["config: 検証するCampaignConfig"],
#   "戻り値": ["CampaignLoop: 時刻を固定したloop"]
# }
def make_loop(config):
    return CampaignLoop(config, clock=lambda: 0.0, sleeper=mock.Mock())


# {
#   "責務": "trace JSONLを読み、event dictの一覧を返す",
#   "処理": "1行ずつJSONとして読む",
#   "引数": ["path: JSONLファイル"],
#   "戻り値": ["list[dict]: event一覧（存在しなければ空）"]
# }
def read_events(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# {
#   "責務": "待機時間0・時間上限100秒のテスト用CampaignConfigを作る",
#   "処理": "既定値を入れ、呼出側の指定で上書きする",
#   "引数": ["overrides: CampaignConfigへ渡す上書き値"],
#   "戻り値": ["CampaignConfig: テスト用の設定"]
# }
def config(**overrides):
    values = {"profile": "pr", "duration_seconds": 100.0, "step_delay_seconds": 0.0}
    values.update(overrides)
    return CampaignConfig(**values)


class TestCampaignLoop(unittest.TestCase):
    def test_milestone_stops_loop_and_records_metrics(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode(
            [
                CampaignState("s0", False, score=10, max_tile=2),
                CampaignState("s1", False, score=30, max_tile=4),
            ]
        )
        factory = mock.Mock(return_value=episode)
        progress = CampaignProgress(started_at=0.0)
        reached = make_loop(config()).execute(
            factory, trace, progress, milestone_probe=lambda state: state.score == 30
        )
        self.assertTrue(reached)
        factory.assert_called_once_with(1)
        self.assertEqual(progress.step_count, 1)
        self.assertEqual(progress.action_count, 1)
        self.assertTrue(progress.live_input_verified)
        self.assertEqual(len(progress.latencies_ms), 1)
        self.assertEqual(progress.last_score, 30)
        self.assertEqual(progress.peak_score, 30)
        self.assertEqual(progress.max_tile, 4)
        self.assertEqual(progress.score_samples, 2)
        events = [event["event"] for event in read_events(trace)]
        self.assertEqual(events, ["episode_started", "step", "milestone_reached"])

    def test_deadline_before_first_action_returns_false_without_acting(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode([CampaignState("s0", False)])
        progress = CampaignProgress(started_at=0.0)
        loop = CampaignLoop(
            config(duration_seconds=1.0), clock=lambda: 5.0, sleeper=mock.Mock()
        )
        reached = loop.execute(mock.Mock(return_value=episode), trace, progress)
        self.assertFalse(reached)
        self.assertEqual(progress.step_count, 0)
        episode.act.assert_not_called()

    def test_step_limit_stops_before_duration_deadline(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode(
            [CampaignState(f"s{index}", False) for index in range(4)]
        )
        progress = CampaignProgress(started_at=0.0)
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config(max_steps=2)).execute(
                mock.Mock(return_value=episode), trace, progress
            )
        self.assertEqual(raised.exception.category, "step_limit")
        self.assertEqual(progress.step_count, 2)

    def test_terminal_state_restarts_with_new_episode_within_limit(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        first = scripted_episode([CampaignState("t1", True, score=5)])
        second = scripted_episode(
            [CampaignState("n0", False), CampaignState("n1", False, score=9)]
        )
        factory = mock.Mock(side_effect=[first, second])
        progress = CampaignProgress(started_at=0.0)
        reached = make_loop(config(terminal_restart_limit=1)).execute(
            factory,
            trace,
            progress,
            milestone_probe=lambda state: state.signature == "n1",
        )
        self.assertTrue(reached)
        self.assertEqual(factory.call_args_list, [mock.call(1), mock.call(2)])
        first.close.assert_called_once()
        self.assertEqual(progress.terminal_restart_count, 1)
        self.assertEqual(progress.episode_number, 2)
        events = [event["event"] for event in read_events(trace)]
        self.assertIn("episode_terminal", events)

    def test_terminal_restart_limit_zero_fails_immediately(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode([CampaignState("t1", True)])
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config(terminal_restart_limit=0)).execute(
                mock.Mock(return_value=episode), trace, CampaignProgress(started_at=0.0)
            )
        self.assertEqual(raised.exception.category, "terminal_restart_limit")

    def test_replacement_episode_opening_on_terminal_screen_fails(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        first = scripted_episode([CampaignState("t1", True)])
        second = scripted_episode([CampaignState("t2", True)])
        factory = mock.Mock(side_effect=[first, second])
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config(terminal_restart_limit=1)).execute(
                factory, trace, CampaignProgress(started_at=0.0)
            )
        self.assertEqual(raised.exception.category, "restart_failed")

    def test_unexecuted_or_dry_run_action_is_not_accepted_as_live_input(self):
        cases = (
            CampaignActionResult("a1", False, "live", "not sent"),
            CampaignActionResult("a1", True, "dry-run", "simulated"),
        )
        for action in cases:
            with self.subTest(action=action):
                trace = Path(make_temp_dir(self)) / "trace.jsonl"
                episode = scripted_episode([CampaignState("s0", False)], action=action)
                progress = CampaignProgress(started_at=0.0)
                with self.assertRaises(CampaignFailure) as raised:
                    make_loop(config()).execute(
                        mock.Mock(return_value=episode), trace, progress
                    )
                self.assertEqual(raised.exception.category, "live_input_not_verified")
                self.assertFalse(progress.live_input_verified)
                events = [event["event"] for event in read_events(trace)]
                self.assertEqual(events, ["episode_started", "action_not_executed"])

    def test_stall_without_recovery_budget_fails(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode(
            [CampaignState("s0", False), CampaignState("s0", False)]
        )
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config(stall_action_limit=1, recovery_limit=0)).execute(
                mock.Mock(return_value=episode), trace, CampaignProgress(started_at=0.0)
            )
        self.assertEqual(raised.exception.category, "stall_limit")

    def test_stall_recovers_with_new_episode_and_resets_counter(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        first = scripted_episode(
            [CampaignState("s0", False), CampaignState("s0", False)]
        )
        second = scripted_episode(
            [CampaignState("s0", False), CampaignState("s1", False)]
        )
        factory = mock.Mock(side_effect=[first, second])
        progress = CampaignProgress(started_at=0.0)
        reached = make_loop(config(stall_action_limit=1, recovery_limit=1)).execute(
            factory,
            trace,
            progress,
            milestone_probe=lambda state: state.signature == "s1",
        )
        self.assertTrue(reached)
        self.assertEqual(progress.recovery_count, 1)
        self.assertEqual(progress.unchanged_action_count, 0)
        first.close.assert_called_once()
        events = [event["event"] for event in read_events(trace)]
        self.assertIn("stall_detected", events)
        self.assertIn("recovery_started", events)

    def test_milestone_probe_must_return_bool(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode(
            [CampaignState("s0", False), CampaignState("s1", False)]
        )
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config()).execute(
                mock.Mock(return_value=episode),
                trace,
                CampaignProgress(started_at=0.0),
                milestone_probe=lambda state: 1,
            )
        self.assertEqual(raised.exception.category, "milestone_failure")

    def test_milestone_probe_exception_is_wrapped_with_cause(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode(
            [CampaignState("s0", False), CampaignState("s1", False)]
        )
        cause = RuntimeError("bad predicate")
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config()).execute(
                mock.Mock(return_value=episode),
                trace,
                CampaignProgress(started_at=0.0),
                milestone_probe=mock.Mock(side_effect=cause),
            )
        self.assertEqual(raised.exception.category, "milestone_failure")
        self.assertIs(raised.exception.__cause__, cause)

    def test_episode_factory_exception_becomes_start_failure(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        cause = ValueError("no game window")
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config()).execute(
                mock.Mock(side_effect=cause), trace, CampaignProgress(started_at=0.0)
            )
        self.assertEqual(raised.exception.category, "episode_start_failure")
        self.assertIs(raised.exception.__cause__, cause)

    def test_campaign_failure_from_factory_passes_through_unchanged(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config()).execute(
                mock.Mock(
                    side_effect=CampaignFailure("recognition_failure", "no board")
                ),
                trace,
                CampaignProgress(started_at=0.0),
            )
        self.assertEqual(raised.exception.category, "recognition_failure")

    def test_close_episode_releases_once_and_clears_current(self):
        episode = scripted_episode([])
        progress = CampaignProgress(
            started_at=0.0, current_episode=episode, episode_number=1
        )
        loop = make_loop(config())
        loop.close_episode(progress)
        loop.close_episode(progress)
        episode.close.assert_called_once()
        self.assertIsNone(progress.current_episode)

    def test_close_episode_failure_is_cleanup_failure(self):
        episode = scripted_episode([])
        episode.close.side_effect = RuntimeError("busy")
        progress = CampaignProgress(
            started_at=0.0, current_episode=episode, episode_number=3
        )
        with self.assertRaises(CampaignFailure) as raised:
            make_loop(config()).close_episode(progress)
        self.assertEqual(raised.exception.category, "cleanup_failure")
        self.assertIn("episode 3 cleanup failed", raised.exception.detail)
        self.assertIsNone(progress.current_episode)

    def test_close_after_run_turns_cleanup_failure_into_run_failure(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode([])
        episode.close.side_effect = RuntimeError("busy")
        progress = CampaignProgress(
            started_at=0.0, current_episode=episode, episode_number=1, success=True
        )
        make_loop(config()).close_after_run(trace, progress)
        self.assertFalse(progress.success)
        self.assertEqual(progress.stop_reason, "cleanup_failure")
        self.assertIn("busy", progress.failure_detail)
        events = [event["event"] for event in read_events(trace)]
        self.assertEqual(events, ["cleanup_failure"])

    def test_close_after_run_appends_cleanup_to_existing_failure(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        episode = scripted_episode([])
        episode.close.side_effect = RuntimeError("busy")
        progress = CampaignProgress(
            started_at=0.0,
            current_episode=episode,
            episode_number=1,
            failure_detail="step limit reached",
        )
        make_loop(config()).close_after_run(trace, progress)
        self.assertTrue(
            progress.failure_detail.startswith("step limit reached; cleanup failed:")
        )

    def test_close_after_run_keeps_state_when_cleanup_succeeds(self):
        trace = Path(make_temp_dir(self)) / "trace.jsonl"
        progress = CampaignProgress(
            started_at=0.0, current_episode=scripted_episode([]), success=True
        )
        make_loop(config()).close_after_run(trace, progress)
        self.assertTrue(progress.success)
        self.assertFalse(trace.exists())


class TestOutcomeForStateChange(unittest.TestCase):
    def test_terminal_state_is_failure_regardless_of_change(self):
        for changed in (True, False):
            with self.subTest(changed=changed):
                status, confidence, _ = _outcome_for_state_change(changed, True)
                self.assertEqual((status, confidence), ("failure", 0.9))

    def test_changed_signature_is_ongoing(self):
        status, confidence, _ = _outcome_for_state_change(True, False)
        self.assertEqual((status, confidence), ("ongoing", 0.9))

    def test_unchanged_signature_is_unknown_with_low_confidence(self):
        status, confidence, _ = _outcome_for_state_change(False, False)
        self.assertEqual((status, confidence), ("unknown", 0.25))
