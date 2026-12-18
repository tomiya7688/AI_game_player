import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ai_game_player.light_session import SessionLightAdaptation
from ai_game_player.run_control import RunController
from ai_game_player.runtime_mode_config import RuntimePhase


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
#   "責務": "本番Pipelineの必要な属性だけを持つテスト用の代役を作る",
#   "処理": "判断・実行観測は未設定、executorは実入力なし(dry-run)にする",
#   "引数": ["dry_run: executorをdry-runにするか", "live_executor: 実入力executorの代役"],
#   "戻り値": ["unittest.mock.Mock: DecisionPipelineの代役"]
# }
def fake_pipeline(dry_run=True, live_executor=None):
    pipeline = mock.Mock()
    pipeline.engine.last_decision_context = None
    pipeline.engine.last_execution_observation = None
    pipeline.engine.knowledge_adapter = None
    pipeline.executor.dry_run = dry_run
    pipeline.executor.live_executor = live_executor
    return pipeline


class TestSessionLightAdaptation(unittest.TestCase):
    # {
    #   "責務": "一時ディレクトリに接続した本番相当のSessionLightAdaptationを作る",
    #   "処理": "テスト用Pipelineと一時rootで生成し、終了時のcloseをaddCleanupへ登録する",
    #   "引数": ["pipeline: 使用するPipelineの代役（省略時は既定）"],
    #   "戻り値": ["tuple[SessionLightAdaptation, Mock]: Sessionとpipeline"]
    # }
    def make_session(self, pipeline=None):
        tmp = make_temp_dir(self)
        pipeline = pipeline or fake_pipeline()
        session = SessionLightAdaptation(pipeline, Path(tmp), RunController())
        self.addCleanup(session.close)
        return session, pipeline

    def test_init_installs_adapter_and_enters_infer_mode(self):
        session, pipeline = self.make_session()
        self.assertIs(pipeline.engine.knowledge_adapter, session.runner.adapter)
        self.assertIs(session.mode.snapshot.phase, RuntimePhase.INFER)

    def test_held_inputs_is_true_while_a_step_is_owned(self):
        session, _ = self.make_session()
        token = session.begin_step()
        try:
            self.assertTrue(session._held_inputs())
        finally:
            session.finish_step(token)
        self.assertFalse(session._busy)

    def test_held_inputs_reports_no_hold_for_dry_run_or_missing_live_executor(self):
        session, _ = self.make_session(fake_pipeline(dry_run=True))
        self.assertFalse(session._held_inputs())
        session.pipeline.executor.dry_run = False
        session.pipeline.executor.live_executor = None
        self.assertFalse(session._held_inputs())

    def test_held_inputs_follows_declared_live_executor_flag(self):
        for flag in (True, False):
            with self.subTest(flag=flag):
                live = SimpleNamespace(has_held_inputs=flag)
                session, _ = self.make_session(
                    fake_pipeline(dry_run=False, live_executor=live)
                )
                self.assertIs(session._held_inputs(), flag)

    def test_held_inputs_fails_closed_for_unknown_live_executor(self):
        live = object()
        session, _ = self.make_session(fake_pipeline(dry_run=False, live_executor=live))
        self.assertTrue(session._held_inputs())

    def test_step_can_be_begun_again_after_finish(self):
        session, _ = self.make_session()
        session.finish_step(session.begin_step())
        token = session.begin_step()
        session.finish_step(token)
        self.assertFalse(session._busy)

    def test_finish_step_releases_busy_even_when_projection_fails(self):
        session, pipeline = self.make_session()
        pipeline.engine.last_decision_context = object()
        token = session.begin_step()
        with mock.patch.object(
            session.projector, "bind", side_effect=RuntimeError("bind failed")
        ):
            with self.assertRaisesRegex(RuntimeError, "bind failed"):
                session.finish_step(token)
        self.assertFalse(session._busy)
        pipeline.engine.last_decision_context = None
        session.finish_step(session.begin_step())

    def test_finish_step_records_pipeline_utility(self):
        session, _ = self.make_session()
        with mock.patch.object(session.runner, "record_utility") as record:
            session.finish_step(session.begin_step())
        record.assert_called_once()
        measurement = record.call_args.args[0]
        self.assertEqual(measurement.method_id, "decision_pipeline")
        self.assertGreaterEqual(measurement.latency_ms, 0.0)

    def test_observe_execution_skips_enqueue_when_no_learning_event(self):
        session, _ = self.make_session()
        with mock.patch.object(session.projector, "project", return_value=None):
            with mock.patch.object(session.runner, "enqueue") as enqueue:
                self.assertFalse(session.observe_execution(mock.Mock()))
        enqueue.assert_not_called()

    def test_observe_execution_returns_enqueue_decision_for_projected_event(self):
        session, _ = self.make_session()
        event = object()
        with mock.patch.object(session.projector, "project", return_value=event):
            with mock.patch.object(
                session.runner, "enqueue", return_value=True
            ) as enqueue:
                self.assertTrue(session.observe_execution(mock.Mock()))
        enqueue.assert_called_once_with(event)

    def test_close_latches_stop_and_is_safe_to_repeat(self):
        session, _ = self.make_session()
        session.close()
        self.assertTrue(session.mode.snapshot.stop_requested)
        self.assertIs(session.mode.snapshot.phase, RuntimePhase.STOPPING)
        session.close()
