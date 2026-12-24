"""本番SessionのStep所有・実行観測と、有界軽量workerのcomposition。"""

from pathlib import Path
import inspect
import time
from uuid import uuid4

from ai_game_player.artifact_store import FileSystemArtifactStore
from ai_game_player.challenger_promotion import ChampionRegistry
from ai_game_player.execution_receipt import ExecutionObservation
from ai_game_player.improvement_path import (
    ImprovementPath,
    ImprovementRequest,
    ImprovementTicket,
)
from ai_game_player.knowledge_scope import KnowledgeScope
from ai_game_player.learning_identity import LearningIdentityPolicy
from ai_game_player.light_adaptation import LightAdaptationRunner
from ai_game_player.light_adaptation_budget import LightAdaptationBudget
from ai_game_player.light_execution_projection import (
    LightExecutionProjector,
    VerifiedActionEffect,
)
from ai_game_player.light_utility import UtilityMeasurement
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.run_control import RunController
from ai_game_player.runtime_mode_config import RuntimeModeConfig, RuntimePhase
from ai_game_player.runtime_mode_controller import (
    RuntimeModeController,
    RuntimeModeTransitionError,
)
from ai_game_player.runtime_mode_state import RuntimeStepToken
from typing import Callable
from ai_game_player.models import ScreenObservation
from ai_game_player.prior_holder import PriorHolder
from ai_game_player.strategic_prior import MacroBinding


# {
#   "責務": {"SessionLightAdaptation": "本番SessionのStep境界へModeとlight workerを接続する。"},
#   "フィールド": {"pipeline": "実Pipeline", "mode": "Session共有RunControlのMode gate", "runner": "bounded worker", "projector": "receiptと学習keyの対応", "prior_holder": "任意のマクロ判断prior保持器", "improvement": "改善の起動口", "_step_started/_busy": "所有Stepの測定"}
# }
class SessionLightAdaptation:
    # {
    #   "責務": "Sessionの標準推論を保ち、明示scope/profileだけを共有学習に使う。",
    #   "処理": ["scope省略時はSession固有のopaque scopeで隔離する", "Mode/workerを作り、cached版のadapterを実Engineへ接続する", "prior保持器があればadapterの入力にする"],
    #   "引数": {"pipeline": "Session本番部品", "root": "保存先", "controller": "Session停止世代", "config": "Mode宣言", "scope": "信頼済みscope", "identity": "profile設定", "budget": "有限更新予算", "prior_holder": "任意のPriorHolder", "binding_source": "現在のMacroBindingの取得元"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "構成の失敗", "OSError": "初期保存の失敗"}
    # }
    def __init__(
        self,
        pipeline: DecisionPipeline,
        root: Path,
        controller: RunController,
        *,
        config: RuntimeModeConfig | None = None,
        scope: KnowledgeScope | None = None,
        identity: LearningIdentityPolicy | None = None,
        budget: LightAdaptationBudget | None = None,
        prior_holder: PriorHolder | None = None,
        binding_source: (
            Callable[[ScreenObservation], MacroBinding | None] | None
        ) = None,
    ) -> None:
        self.pipeline = pipeline
        self._busy = False
        self._step_started = 0.0
        self.mode = RuntimeModeController(
            config,
            run_control=controller,
            held_input_probe=self._held_inputs,
            journal=pipeline.event_journal,
        )
        self.mode.transition(RuntimePhase.INFER)
        selected_scope = scope or KnowledgeScope(
            "session." + uuid4().hex, "unresolved", "unavailable", "local", "isolated"
        )
        self.runner = LightAdaptationRunner(
            selected_scope,
            root,
            self.mode,
            identity=identity,
            budget=budget,
            ephemeral_source=prior_holder,
            binding_source=binding_source,
        )
        self.prior_holder = prior_holder
        self.projector = LightExecutionProjector(selected_scope, self.runner.identity)
        pipeline.engine.knowledge_adapter = self.runner.adapter
        self.improvement = ImprovementPath(
            self.mode,
            ChampionRegistry(Path(root) / "improvement" / "champions.json"),
            FileSystemArtifactStore(Path(root) / "improvement" / "artifacts"),
        )
        self.runner.start()

    # {
    #   責務: [_held_inputs: worker公開境界でowned key/mouseとStep実行中状態をIOなしで検査する]
    #   処理: [未知custom backendはfail closed、dryrun/未作成backendは保持無しとする]
    #   引数: [なし] 戻り値: [bool: 保持または判定不能ならTrue]
    # }
    def _held_inputs(self) -> bool:
        if self._busy:
            return True
        executor = self.pipeline.executor
        if executor.dry_run or executor.live_executor is None:
            return False
        held = inspect.getattr_static(executor.live_executor, "has_held_inputs", None)
        if type(held) is bool:
            return held
        from ai_game_player.windows_input import WindowsInputExecutor

        if type(executor.live_executor) is WindowsInputExecutor:
            return executor.live_executor.has_held_inputs
        return True

    # {
    #   "責務": "Session共有のModeで改善を非同期に起動する。改善の計算はこの呼出しで実行しない。",
    #   "処理": ["改善の起動口へ渡す"],
    #   "引数": {"request": "改善の入力"},
    #   "戻り値": {"ImprovementTicket": "受付と結果"}
    # }
    def start_improvement(self, request: ImprovementRequest) -> ImprovementTicket:
        return self.improvement.submit(request)

    # {
    #   責務: [begin_step: safe境界でだけpending Modeと知識を切り替え、一版のStepを所有する]
    #   処理: [改善の実行中は拒否する。公開はmemoryだけ、Artifact版をtokenに固定してからbusyにする]
    #   引数: [なし] 戻り値: [RuntimeStepToken: 同期Stepの所有token]
    #   エラー: [RuntimeModeTransitionError: improvement_in_progressや推論不可]
    # }
    def begin_step(self) -> RuntimeStepToken:
        # 軽量適応の公開が改善の段階を動かさないよう、受付と同じlockで先に拒否する。
        with self.improvement.boundary_lock:
            if self.improvement.active:
                raise RuntimeModeTransitionError("improvement_in_progress")
            if self.mode.snapshot.pending_config is not None:
                self.mode.apply_pending_mode()
            self.runner.publish_at_boundary()
            current = self.runner.capture(self.runner.scope)
            token = self.mode.begin_step(current.version if current else "static")
            self._busy = True
            self._step_started = time.monotonic()
            return token

    # {
    #   責務: [finish_step: 実判断の識別対応と数値時間を有限queueへ渡してStepを解放する]
    #   処理: [通常Outcomeをmodeで止めず、学習enqueueだけrunner gateへ任せる]
    #   引数: [token: beginで所有したStep] 戻り値: [なし]
    # }
    def finish_step(self, token: RuntimeStepToken) -> None:
        try:
            context = self.pipeline.engine.last_decision_context
            if context is not None:
                self.projector.bind(context)
            observed = self.pipeline.engine.last_execution_observation
            if observed is not None:
                self.observe_execution(observed)
            self.runner.record_utility(
                UtilityMeasurement(
                    "decision_pipeline", (time.monotonic() - self._step_started) * 1000
                )
            )
        finally:
            self._busy = False
            self.mode.finish_step(token)

    # {
    #   責務: [observe_execution: 実行記録を保ちつつ、学習用の明示効果とunknownを分ける]
    #   処理: [receiptとprofileの再対応を検証し、有限canonical deltaだけをenqueueする]
    #   引数: [observation: #628実行観測, evidence: 任意の信頼済み因果証拠]
    #   戻り値: [bool: 学習queueへ採用したか]
    # }
    def observe_execution(
        self,
        observation: ExecutionObservation,
        evidence: VerifiedActionEffect | None = None,
    ) -> bool:
        event = self.projector.project(observation, evidence)
        return self.runner.enqueue(event) if event is not None else False

    # {
    #   "責務": "セッションが判定した終局状態をprior保持器へ伝える。",
    #   "処理": ["保持器があれば通知する"],
    #   "引数": {"terminal": "現在の観測が終局か"},
    #   "戻り値": []
    # }
    def notify_terminal(self, terminal: bool) -> None:
        if self.prior_holder is not None:
            self.prior_holder.notify_terminal(terminal)

    # {
    #   "責務": "停止を要求し、保持中のpriorを破棄してworkerを閉じる。",
    #   "処理": ["Modeへ停止を要求する", "実行中の改善を回収する", "priorがあれば破棄する", "workerとMode記録を閉じる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        self.mode.request_stop()
        self.improvement.close()
        if self.prior_holder is not None:
            self.prior_holder.discard()
        self.runner.close()
        self.mode.flush()
