"""改善の部品を、ModeのLEARN/EVALUATE/PROMOTE段階で非同期に起動する口。"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import threading

from ai_game_player.artifact_store import FileSystemArtifactStore
from ai_game_player.challenger_evaluation import (
    evaluate_candidate,
    save_evaluation_event,
)
from ai_game_player.challenger_evaluation_models import (
    EvaluationCase,
    EvaluationPolicy,
)
from ai_game_player.challenger_promotion import ChampionRegistry
from ai_game_player.challenger_promotion_models import PromotionCriteria
from ai_game_player.challenger_update import (
    build_challenger,
    propose_updates,
    save_challenger,
)
from ai_game_player.challenger_update_policy import ChallengerUpdatePolicy
from ai_game_player.experience import ExperienceEpisode
from ai_game_player.judge_layer import (
    JudgeDeclaration,
    JudgeLayer,
    JudgeRegistry,
    SyncMode,
)
from ai_game_player.run_control import ExecutionCancelled
from ai_game_player.runtime_mode_config import RuntimeOperation, RuntimePhase
from ai_game_player.runtime_mode_controller import (
    RuntimeModeController,
    RuntimeModeTransitionError,
)
from ai_game_player.training_diagnosis import diagnose_episodes
from ai_game_player.training_diagnosis_policy import TrainingDiagnosisPolicy


# 改善の判断機の宣言。期限と想定時間は宣言値で、実測ではない。
IMPROVEMENT_DECLARATIONS = tuple(
    JudgeDeclaration(
        name, JudgeLayer.IMPROVEMENT, SyncMode.ASYNC, 60_000, latency_ms, False
    )
    for name, latency_ms in (
        ("training_diagnosis", 5_000),
        ("challenger_update", 5_000),
        ("promotion_gate", 1_000),
    )
)
# 改善を起動できる段階。終了時はこの段階へ戻す。
_START_PHASES = frozenset({RuntimePhase.IDLE, RuntimePhase.INFER, RuntimePhase.PAUSED})
_IMPROVEMENT_PHASES = frozenset(
    {RuntimePhase.LEARN, RuntimePhase.EVALUATE, RuntimePhase.PROMOTE}
)


# {
#   "責務": {"ImprovementRequest": "1回の改善の入力を保持する。"},
#   "フィールド": {"episodes": "診断するExperience episode群", "cases": "比較評価の症例", "criteria": "昇格基準", "evaluation_policy": "評価方針", "diagnosis_policy": "任意の診断方針", "update_policy": "任意の更新方針"}
# }
@dataclass(frozen=True)
class ImprovementRequest:
    episodes: tuple[ExperienceEpisode, ...]
    cases: tuple[EvaluationCase, ...]
    criteria: PromotionCriteria
    evaluation_policy: EvaluationPolicy
    diagnosis_policy: TrainingDiagnosisPolicy | None = None
    update_policy: ChallengerUpdatePolicy | None = None


# {
#   "責務": {"ImprovementOutcome": "改善の結果を固定コードで表す。"},
#   "フィールド": {"status": "refused/no_proposal/not_promoted/rejected/promoted/cancelled/failed", "reason": "固定の理由コード", "artifact_id": "作成したChallengerの識別子（無ければNone）"}
# }
@dataclass(frozen=True)
class ImprovementOutcome:
    status: str
    reason: str = ""
    artifact_id: str | None = None


# {
#   "責務": {"ImprovementTicket": "起動した改善の完了と結果を受け取る。"},
#   "フィールド": {"_done": "完了の通知", "_outcome": "完了後の結果"}
# }
class ImprovementTicket:
    def __init__(self) -> None:
        self._done = threading.Event()
        self._outcome: ImprovementOutcome | None = None

    @property
    def outcome(self) -> ImprovementOutcome | None:
        return self._outcome

    # {
    #   "責務": "改善の完了を待つ。hot pathからは呼ばない。",
    #   "処理": ["完了の通知を待つ"],
    #   "引数": {"timeout": "待つ上限秒。Noneは無期限"},
    #   "戻り値": {"ImprovementOutcome": "結果。未完了ならNone"}
    # }
    def wait(self, timeout: float | None = None) -> ImprovementOutcome | None:
        self._done.wait(timeout)
        return self._outcome

    # {
    #   "責務": "結果を確定して待機を解除する。",
    #   "処理": ["結果を保存する", "完了を通知する"],
    #   "引数": {"outcome": "確定した結果"},
    #   "戻り値": []
    # }
    def complete(self, outcome: ImprovementOutcome) -> None:
        self._outcome = outcome
        self._done.set()


# {
#   "責務": "改善の処理を呼出し元と別のスレッドで開始する。",
#   "処理": ["daemonスレッドを起動する"],
#   "引数": {"work": "実行する処理"},
#   "戻り値": []
# }
def _start_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="improvement-path", daemon=True).start()


# {
#   "責務": "現在時刻を評価・昇格が使うUTC Z形式で返す。",
#   "処理": ["UTCの秒精度の文字列にする"],
#   "引数": [],
#   "戻り値": {"str": "UTC Z時刻"}
# }
def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# {
#   "責務": {"ImprovementPath": "改善を1件ずつ、Modeの段階に従って非同期に実行する。"},
#   "フィールド": {"mode": "Session共有のMode制御", "registry": "Champion登録簿", "store": "Challengerと評価の保存先", "judges": "改善の判断機の宣言の登録簿", "boundary_lock": "起動の受付とStep開始を直列化するlock", "_ticket": "最後に受け付けた改善", "_clock/_spawn/_evaluator": "時刻・起動・評価の差し替え口"}
# }
class ImprovementPath:
    # {
    #   "責務": "宣言を登録して起動口を構成する。",
    #   "処理": ["改善の宣言を検証して登録する", "依存を保持する"],
    #   "引数": {"mode": "Mode制御", "registry": "Champion登録簿", "store": "Artifact保存先", "clock": "UTC Z時刻の取得元", "spawn": "処理を非同期に開始する関数", "evaluator": "比較評価の関数"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "宣言の違反"}
    # }
    def __init__(
        self,
        mode: RuntimeModeController,
        registry: ChampionRegistry,
        store: FileSystemArtifactStore,
        *,
        clock: Callable[[], str] = _utc_now,
        spawn: Callable[[Callable[[], None]], None] = _start_thread,
        evaluator: Callable = evaluate_candidate,
    ) -> None:
        self.mode = mode
        self.registry = registry
        self.store = store
        self.judges = JudgeRegistry()
        for declaration in IMPROVEMENT_DECLARATIONS:
            self.judges.register(declaration)
        self.boundary_lock = threading.Lock()
        self._ticket: ImprovementTicket | None = None
        self._clock = clock
        self._spawn = spawn
        self._evaluator = evaluator

    # {
    #   "責務": "改善が受付済みで未完了かを返す。",
    #   "処理": ["最後の受付の結果が未確定かを調べる"],
    #   "引数": [],
    #   "戻り値": {"bool": "実行中ならTrue"}
    # }
    @property
    def active(self) -> bool:
        return self._ticket is not None and self._ticket.outcome is None

    # {
    #   "責務": "改善を検査して非同期に起動する。改善の計算はこの呼出しで実行しない。",
    #   "処理": ["二重起動・Mode・段階を検査する", "受け付けた処理をspawnへ渡す"],
    #   "引数": {"request": "改善の入力"},
    #   "戻り値": {"ImprovementTicket": "受付。拒否はrefusedで確定済み"}
    # }
    def submit(self, request: ImprovementRequest) -> ImprovementTicket:
        ticket = ImprovementTicket()
        with self.boundary_lock:
            state = self.mode.snapshot
            reason = ""
            if self.active:
                reason = "busy"
            elif (
                RuntimeOperation.HEAVY_TRAINING
                not in state.effective_config.operations(RuntimePhase.LEARN)
            ):
                reason = "mode_forbids_improvement"
            elif (
                state.phase not in _START_PHASES
                or state.step_active
                or state.stop_requested
            ):
                reason = "boundary_not_available"
            if reason:
                ticket.complete(ImprovementOutcome("refused", reason))
                return ticket
            self._ticket = ticket

        def work() -> None:
            # 想定外の例外でも受付を必ず確定し、実行中のまま残さない。
            outcome = ImprovementOutcome("failed", "unexpected_error")
            try:
                outcome = self._run(request, state.phase)
            finally:
                ticket.complete(outcome)

        try:
            self._spawn(work)
        except RuntimeError:
            ticket.complete(ImprovementOutcome("refused", "start_failed"))
        return ticket

    # {
    #   "責務": "段階の実行結果を固定コードにし、起動前の段階へ戻す。",
    #   "処理": ["段階を実行する", "停止はcancelled、その他の失敗はfailedにする", "段階を戻す"],
    #   "引数": {"request": "改善の入力", "origin": "起動前の段階"},
    #   "戻り値": {"ImprovementOutcome": "結果"}
    # }
    def _run(
        self, request: ImprovementRequest, origin: RuntimePhase
    ) -> ImprovementOutcome:
        try:
            return self._stages(request)
        except ExecutionCancelled:
            return ImprovementOutcome("cancelled", "runtime_stopped")
        except Exception as error:
            # 例外の本文は保存先などを含み得るため、型名だけを残す。
            return ImprovementOutcome("failed", type(error).__name__)
        finally:
            self._restore(origin)

    # {
    #   "責務": "LEARN、EVALUATE、PROMOTEの順に改善の部品を実行する。",
    #   "処理": ["LEARNで診断しChallengerを作って保存する", "EVALUATEで比較評価し合否を記録する", "合格した時だけPROMOTEでGateの採否を確定する"],
    #   "引数": {"request": "改善の入力"},
    #   "戻り値": {"ImprovementOutcome": "提案なし・不合格・却下・昇格のいずれか"},
    #   "エラー": {"ExecutionCancelled": "停止", "Exception": "段階の遷移や部品の失敗"}
    # }
    def _stages(self, request: ImprovementRequest) -> ImprovementOutcome:
        state = self.mode.transition(RuntimePhase.LEARN)
        report = diagnose_episodes(request.episodes, request.diagnosis_policy)
        champions = {}
        for target in report.targets:
            champion = self.registry.champion(target.component, target.scope)
            if champion is not None:
                champions[(champion.component, champion.scope.key)] = champion
        proposals = propose_updates(
            report, champions.values(), request.update_policy
        ).proposals
        if not proposals:
            return ImprovementOutcome("no_proposal", "no_update_proposal")
        proposal = proposals[0]
        artifact = build_challenger(
            proposal,
            champions[(proposal.component, proposal.scope.key)],
            request.update_policy,
            created_at=self._clock(),
        )
        # 保存の直前に、停止と世代の変更が無いことを確かめる。
        self.mode.run_if_allowed(
            RuntimeOperation.KNOWLEDGE_BUILD, state.epoch, lambda: None
        )
        save_challenger(self.store, artifact)
        artifact_id = artifact.artifact_id

        state = self.mode.transition(RuntimePhase.EVALUATE)
        evaluation, event = self._evaluator(
            artifact,
            request.cases,
            request.evaluation_policy,
            evaluation_ref=f"evaluation.{artifact_id.rsplit('.', 1)[-1]}",
            evaluated_at=self._clock(),
        )
        save_evaluation_event(self.store, event)
        passed = event.signal == "escalate"
        self.mode.record_evaluation(artifact_id, passed, expected_epoch=state.epoch)
        if not passed:
            return ImprovementOutcome("not_promoted", event.reasons[0], artifact_id)

        state = self.mode.transition(RuntimePhase.PROMOTE)
        decision = self.registry.decide(
            artifact,
            evaluation,
            request.criteria,
            at=self._clock(),
            publish_guard=lambda publish: self.mode.run_if_allowed(
                RuntimeOperation.PROMOTION, state.epoch, publish
            ),
        )
        return ImprovementOutcome(
            decision.status, ",".join(decision.reasons), artifact_id
        )

    # {
    #   "責務": "改善の段階から起動前の段階へ戻す。停止やエラーは再開しない。",
    #   "処理": ["改善の段階にいればPAUSEDへ移る", "起動前の段階へ移る"],
    #   "引数": {"origin": "起動前の段階"},
    #   "戻り値": []
    # }
    def _restore(self, origin: RuntimePhase) -> None:
        try:
            if self.mode.snapshot.phase in _IMPROVEMENT_PHASES:
                self.mode.transition(RuntimePhase.PAUSED)
                self.mode.transition(origin)
        except (RuntimeModeTransitionError, ExecutionCancelled, RuntimeError):
            # 戻せない場合は改善の段階や停止のまま残し、推論を始めさせない。
            pass

    # {
    #   "責務": "終了時に実行中の改善を期限内で回収する。停止要求は呼出し側が先に行う。",
    #   "処理": ["実行中なら完了を待つ"],
    #   "引数": {"timeout": "待つ上限秒"},
    #   "戻り値": []
    # }
    def close(self, timeout: float = 2.0) -> None:
        if self._ticket is not None:
            self._ticket.wait(timeout)
