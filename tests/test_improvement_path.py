import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from ai_game_player.artifact_store import FileSystemArtifactStore
from ai_game_player.challenger_evaluation import evaluate_candidate
from ai_game_player.challenger_evaluation_models import (
    EvaluationCase,
    EvaluationPolicy,
)
from ai_game_player.challenger_promotion import ChampionRegistry
from ai_game_player.challenger_promotion_models import PromotionCriteria
from ai_game_player.improvement_path import (
    IMPROVEMENT_DECLARATIONS,
    ImprovementPath,
    ImprovementRequest,
)
from ai_game_player.judge_layer import JudgeLayer, SyncMode, validate_declaration
from ai_game_player.learning_identity import (
    LearningIdentityKind,
    LearningIdentityPolicy,
)
from ai_game_player.light_session import SessionLightAdaptation
from ai_game_player.run_control import RunController
from ai_game_player.runtime_mode_config import (
    RuntimeMode,
    RuntimeModeConfig,
    RuntimePhase,
)
from ai_game_player.runtime_mode_controller import (
    RuntimeModeController,
    RuntimeModeTransitionError,
)
from tests.test_challenger_update import DECISION, SCOPE, case
from tests.test_training_diagnosis import context_event, episode, outcome_event

CRITERIA = PromotionCriteria(
    min_target_gain=0.1, min_target_cases=10, min_regression_cases=10
)


# {
#   "責務": "過信による失敗を確定ラベル付きで持つepisodeを作る。",
#   "処理": ["操作効果eventと判断文脈eventを1stepずつ並べる"],
#   "引数": {"count": "失敗の件数"},
#   "戻り値": {"episodes": "episodeのtuple"}
# }
def episodes(count=3):
    steps = tuple(
        (outcome_event(n), context_event(n, expected=0.9)) for n in range(1, count + 1)
    )
    return (episode(*steps),)


# {
#   "責務": "対象群と回帰群の評価症例を作る。",
#   "処理": ["信号と結果を指定した症例を12件ずつ作る"],
#   "引数": {"regression_signal": "回帰群の信号。0.5なら候補が回帰する"},
#   "戻り値": {"cases": "EvaluationCaseのtuple"}
# }
def cases(regression_signal=0.9):
    rows = (("t", "target", 0.5, "failure"), ("r", "regression", None, "success"))
    return tuple(
        EvaluationCase(
            case(
                f"{prefix}{n}",
                decision_expected_success=signal or regression_signal,
                outcome=outcome,
            ),
            group,
        )
        for prefix, group, signal, outcome in rows
        for n in range(12)
    )


# {
#   "責務": "改善の入力を作る。",
#   "処理": ["既定値を引数で上書きする"],
#   "引数": {"changes": "上書きする項目"},
#   "戻り値": {"ImprovementRequest": "入力"}
# }
def request(**changes):
    values = {
        "episodes": episodes(),
        "cases": cases(),
        "criteria": CRITERIA,
        "evaluation_policy": EvaluationPolicy(min_scored_per_group=10),
    }
    values.update(changes)
    return ImprovementRequest(**values)


# {
#   "責務": {"Ticks": "呼ぶたびに1秒進むUTC Z時刻を返す。実時間に依存しない。"},
#   "フィールド": {"second": "次の秒"}
# }
class Ticks:
    def __init__(self):
        self.second = 0

    def __call__(self):
        self.second += 1
        return f"2026-12-24T00:00:{self.second:02d}Z"


# {
#   "責務": {"ImprovementPathTest": "改善の起動口の受入条件を確かめる。"},
#   "フィールド": {"registry": "Champion登録簿", "store": "保存先", "queued": "起動待ちの処理", "phases": "遷移した段階"}
# }
class ImprovementPathTest(unittest.TestCase):
    # {
    #   "責務": "Champion登録済みの一時保存先を用意する。",
    #   "処理": ["一時ディレクトリと登録簿を作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.registry = ChampionRegistry(root / "champions.json")
        self.registry.initialize(DECISION, at="2026-12-23T00:00:00Z")
        self.store = FileSystemArtifactStore(root / "artifacts")
        self.queued = []
        self.phases = []

    # {
    #   "責務": "指定Modeの制御と、手動で実行する起動口を作る。",
    #   "処理": ["INFERへ移り、遷移を記録する", "起動を配列へ積む起動口を作る"],
    #   "引数": {"mode": "RuntimeMode", "evaluator": "差し替える評価関数"},
    #   "戻り値": {"ImprovementPath": "試験対象"}
    # }
    def path(self, mode=RuntimeMode.INFERENCE_WITH_LEARNING, evaluator=None):
        controller = RuntimeModeController(
            RuntimeModeConfig(mode),
            run_control=RunController(),
            held_input_probe=lambda: False,
        )
        controller.transition(RuntimePhase.INFER)
        original = controller.transition

        def record(phase):
            self.phases.append(phase)
            return original(phase)

        controller.transition = record
        return ImprovementPath(
            controller,
            self.registry,
            self.store,
            clock=Ticks(),
            spawn=self.queued.append,
            evaluator=evaluator or partial(evaluate_candidate, clock=lambda: 0.0),
        )

    # {
    #   "責務": "現在の判断Championを返す。",
    #   "処理": ["登録簿から読む"],
    #   "引数": {},
    #   "戻り値": {"ComponentParameters": "現在のChampion"}
    # }
    def champion(self):
        return self.registry.champion("decision", SCOPE)

    # {
    #   "責務": "積まれた改善を実行する。",
    #   "処理": ["処理を取り出して実行する"],
    #   "引数": {"ticket": "受付"},
    #   "戻り値": {"ImprovementOutcome": "結果"}
    # }
    def run_queued(self, ticket):
        self.queued.pop()()
        return ticket.outcome

    def test_declarations_are_valid_async_improvement(self):
        self.assertEqual(
            [d.name for d in IMPROVEMENT_DECLARATIONS],
            ["training_diagnosis", "challenger_update", "promotion_gate"],
        )
        for declaration in IMPROVEMENT_DECLARATIONS:
            self.assertEqual(validate_declaration(declaration), [])
            self.assertIs(declaration.layer, JudgeLayer.IMPROVEMENT)
            self.assertIs(declaration.sync_mode, SyncMode.ASYNC)

    def test_submit_does_not_run_and_stages_follow_mode(self):
        path = self.path()
        ticket = path.submit(request())
        self.assertIsNone(ticket.outcome)
        self.assertEqual(self.phases, [])
        self.assertEqual(self.champion(), DECISION)
        outcome = self.run_queued(ticket)
        self.assertEqual((outcome.status, outcome.reason), ("promoted", ""))
        self.assertEqual(
            self.phases,
            [
                RuntimePhase.LEARN,
                RuntimePhase.EVALUATE,
                RuntimePhase.PROMOTE,
                RuntimePhase.PAUSED,
                RuntimePhase.INFER,
            ],
        )
        self.assertNotEqual(self.champion(), DECISION)

    def test_default_spawn_runs_off_the_calling_thread(self):
        threads = []
        released = threading.Event()

        def evaluator(*args, **kwargs):
            threads.append(threading.current_thread())
            released.wait()
            return evaluate_candidate(*args, clock=lambda: 0.0, **kwargs)

        path = self.path()
        threaded = ImprovementPath(
            path.mode,
            self.registry,
            self.store,
            clock=Ticks(),
            evaluator=evaluator,
        )
        ticket = threaded.submit(request())
        # 評価を止めている間もsubmitは戻っている。
        self.assertIsNone(ticket.outcome)
        released.set()
        self.assertEqual(ticket.wait().status, "promoted")
        self.assertNotIn(threading.current_thread(), threads)

    def test_refuses_modes_without_heavy_training(self):
        for mode in (
            RuntimeMode.INFERENCE_ONLY,
            RuntimeMode.INFERENCE_WITH_LIGHT_ADAPTATION,
        ):
            outcome = self.path(mode).submit(request()).outcome
            self.assertEqual(
                (outcome.status, outcome.reason),
                ("refused", "mode_forbids_improvement"),
            )
        self.assertEqual((self.queued, self.phases), ([], []))

    def test_refuses_active_step_and_second_request(self):
        path = self.path()
        token = path.mode.begin_step("static")
        self.assertEqual(
            path.submit(request()).outcome.reason, "boundary_not_available"
        )
        path.mode.finish_step(token)
        path.submit(request())
        self.assertEqual(path.submit(request()).outcome.reason, "busy")
        self.assertEqual(len(self.queued), 1)

    def test_failed_evaluation_never_reaches_promote(self):
        path = self.path()
        outcome = self.run_queued(path.submit(request(cases=cases(0.5))))
        self.assertEqual(
            (outcome.status, outcome.reason), ("not_promoted", "regression")
        )
        self.assertNotIn(RuntimePhase.PROMOTE, self.phases)
        self.assertEqual(self.champion(), DECISION)
        self.assertIs(path.mode.snapshot.phase, RuntimePhase.INFER)

    def test_gate_rejection_keeps_champion(self):
        strict = PromotionCriteria(
            min_target_gain=0.1, min_target_cases=100, min_regression_cases=10
        )
        outcome = self.run_queued(self.path().submit(request(criteria=strict)))
        self.assertEqual(
            (outcome.status, outcome.reason),
            ("rejected", "insufficient_target_cases"),
        )
        self.assertEqual(self.champion(), DECISION)

    def test_stop_just_before_publication_keeps_champion(self):
        path = self.path()
        decide = self.registry.decide

        def stopping_decide(*args, publish_guard, **kwargs):
            def guard(publish):
                path.mode.request_stop()
                publish_guard(publish)

            return decide(*args, publish_guard=guard, **kwargs)

        self.registry.decide = stopping_decide
        outcome = self.run_queued(path.submit(request()))
        self.assertEqual(outcome.status, "cancelled")
        self.assertEqual(self.champion(), DECISION)
        self.assertIs(path.mode.snapshot.phase, RuntimePhase.STOPPING)

    def test_stop_before_start_cancels_without_changes(self):
        path = self.path()
        ticket = path.submit(request())
        path.mode.request_stop()
        self.assertEqual(self.run_queued(ticket).status, "cancelled")
        self.assertEqual(self.champion(), DECISION)

    def test_no_proposal_and_errors_return_to_origin(self):
        path = self.path()
        outcome = self.run_queued(path.submit(request(episodes=())))
        self.assertEqual(outcome.status, "no_proposal")
        self.assertIs(path.mode.snapshot.phase, RuntimePhase.INFER)
        outcome = self.run_queued(path.submit(request(episodes=(object(),))))
        self.assertEqual((outcome.status, outcome.reason), ("failed", "ValueError"))
        self.assertIs(path.mode.snapshot.phase, RuntimePhase.INFER)

    def test_session_launches_and_blocks_steps_while_improving(self):
        with tempfile.TemporaryDirectory() as directory:
            session = SessionLightAdaptation(
                SimpleNamespace(
                    engine=SimpleNamespace(),
                    event_journal=None,
                    executor=SimpleNamespace(dry_run=True, live_executor=None),
                ),
                Path(directory),
                RunController(),
                config=RuntimeModeConfig(RuntimeMode.INFERENCE_WITH_LEARNING),
                scope=SCOPE,
                identity=LearningIdentityPolicy(
                    LearningIdentityKind.STABLE_ID, SCOPE.profile_id
                ),
            )
            queued = []
            session.improvement._spawn = queued.append
            try:
                ticket = session.start_improvement(request())
                self.assertIsNone(ticket.outcome)
                with self.assertRaisesRegex(
                    RuntimeModeTransitionError, "improvement_in_progress"
                ):
                    session.begin_step()
                queued.pop()()
                # 本番の登録簿はChampion未登録なので、提案せず推論へ戻る。
                self.assertEqual(ticket.outcome.status, "no_proposal")
                self.assertIs(session.mode.snapshot.phase, RuntimePhase.INFER)
                token = session.begin_step()
                session._busy = False
                session.mode.finish_step(token)
            finally:
                session.close()


if __name__ == "__main__":
    unittest.main()
