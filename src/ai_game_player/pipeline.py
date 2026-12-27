from dataclasses import replace
from pathlib import Path
from datetime import datetime, timezone
import time
from typing import Callable, Iterable

from ai_game_player.action_executor import ActionExecutor, ExecutionResult
from ai_game_player.action_safety import (
    ActionSafetyAuditLog,
    ActionSafetyEvaluator,
    ActionSafetyResult,
    SafetyEvaluationContext,
    SafetyStatus,
)
from ai_game_player.candidate_identity import merge_context_from_features
from ai_game_player.candidate_merger import CandidateMerger
from ai_game_player.decision_verifier import ReliabilityStatus
from ai_game_player.engine import GamePlayerEngine
from ai_game_player.execution_history import ExecutionHistory
from ai_game_player.execution_receipt import ExecutionObservation, ExecutionReceipt
from ai_game_player.decision_withheld import DecisionDisposition, DecisionWithheld
from ai_game_player.observation_freshness import ObservationFreshness
from ai_game_player.planning_outcome import PlanningOutcome
from ai_game_player.event_journal import EventJournal
from ai_game_player.fail_safe_runtime import (
    FailSafeConfig,
    FailSafeRuntime,
    FailSafeState,
)
from ai_game_player.journal_adapters import LegacyEventAdapter
from ai_game_player.knowledge_feature_adapter import KnowledgeFeatureAdapter
from ai_game_player.runtime_evaluation_adapter import RuntimeEvaluationAdapter
from ai_game_player.models import (
    ActionCandidate,
    ActionDecision,
    DetectedElement,
    ScreenObservation,
)
from ai_game_player.observation_source import ObservationSource
from ai_game_player.ocr_detector import OcrTextCandidateDetector
from ai_game_player.perception_stage import PerceptionStage
from ai_game_player.run_control import ExecutionCancelled, RunController
from ai_game_player.safety_guard import (
    EmergencyStop,
    SafetyGuard,
    SafetyGuardConfig,
    safety_correlation_scope,
)
from ai_game_player.hook_runtime import HookRuntime
from ai_game_player.perception_hook_boundary import PerceptionHookBoundary
from ai_game_player.runtime_log import RuntimeLog
from ai_game_player.self_check_models import SelfCheckConfig, SelfCheckEvent
from ai_game_player.self_check_session_adapter import SelfCheckSessionAdapter
from ai_game_player.live_unknownness import (
    LiveUnknownnessAdapter,
    LiveUnknownnessAvailability,
    LiveUnknownnessSnapshot,
)
from ai_game_player.recovery_models import RecoveryAction, RecoveryPlan
from ai_game_player.recovery_session_adapter import RecoverySessionAdapter
from ai_game_player.unknownness import (
    UnknownnessEvidence,
    UnknownnessMonitor,
    UnknownnessResult,
)
from ai_game_player.unknownness_recovery_bridge import unknownness_to_self_check_event


# {
#   "責務": {
#     "DecisionPipeline": "画面観測から検証済み判断、安全評価、世代guard付き実行までを接続する"
#   },
#   "フィールド": {
#     "source": "画面と候補を返す入力元",
#     "engine": "Decision Context作成と回答検証",
#     "safety_evaluator": "操作リスク評価",
#     "executor": "dry-runまたはOS入力",
#     "controller": "停止・再開世代",
#     "event_journal": "任意のSession event保存先",
#     "perception": "任意の非同期認識段階。closeで停止する",
#     "perception_hooks": "任意のperception/output Hook境界"
#   },
#   "処理": [
#     "判断snapshotに含まれる候補実体を実行まで保ち、Action SafetyとDecision Reliabilityを別の根拠として記録する。game adapterが新しい画面の観測完了時刻をFailSafeRuntimeへ記録する入口も提供する"
#   ],
#   "履歴": [
#     "指定Journalへ判断・実行・安全eventを追記し、RuntimeLog bindingはこのPipelineが所有するtokenで解除する"
#   ]
# }
class DecisionPipeline:
    # {
    #   "責務": "観測・判断・実行の部品を対象識別情報付きで接続する",
    #   "処理": [
    #     "候補生成と判断用の部品を初期化する",
    #     "HWND・PID・入力方式をActionExecutorへ渡す",
    #     "RunControllerの停止状態を実入力の停止確認へ渡す",
    #     "自動カーソル通知関数をActionExecutorへ渡す",
    #     "Session履歴・安全評価・RuntimeLog bindingを先に初期化し、失敗時にexecutorを残さない",
    #     "すべての履歴adapterを初期化した後にActionExecutorを生成する"
    #   ],
    #   "引数": {
    #     "source": "判断対象の画面観測と操作候補を提供する入力元",
    #     "game_directory": "ゲーム固有の履歴・安全状態を保存するdirectory",
    #     "provider": "操作候補から次の判断を選ぶProvider",
    #     "controller": "stop/rearm世代を共有するRunController",
    #     "dry_run": "trueなら入力を送らず実行内容だけを記録する設定",
    #     "window_handle": "入力対象のHWND",
    #     "input_mode": "OS mouseまたはwindow messageの入力方式",
    #     "window_process_id": "対象HWNDを所有するprocess ID",
    #     "safety_evaluator": "操作候補のリスクを評価するoptional evaluator",
    #     "safety_guard": "実入力を監視するoptional SafetyGuard",
    #     "safety_guard_config": "SafetyGuardの閾値と制限",
    #     "emergency_stop": "OS入力を停止するoptional emergency stop",
    #     "fail_safe_runtime": "persistent fail-safe状態を管理するoptional runtime",
    #     "fail_safe_config": "fail-safeの制限と復旧設定",
    #     "external_watchdog": "trueなら外部watchdog processを起動する設定",
    #     "automated_cursor_position_callback": "自動入力workerの開始・完了位置を通知する関数",
    #     "event_journal": "このSession専用のevent保存先。未指定ならSession Journalを使わない",
    #     "runtime_log": "application log。Journal指定時はeventを同じSessionへ複製する",
    #     "migrate_legacy": "trueなら旧history・trace・execution・safety記録をJournalへ移行する",
    #     "migrate_runtime_log": "trueなら旧RuntimeLog JSONLをJournalへ移行する",
    #     "knowledge_adapter": "選択済みKnowledgeをstep固定で投影する。Safetyや実入力許可は変更しない",
    #     "evaluation_adapter": "通常推論で6軸を投影する既定部品。ModeのArtifact評価とは別",
    #     "unknownness_monitor": "指定時だけSafety判定の後に未知を評価する。未指定なら従来どおり",
    #     "unknownness_evidence_provider": "観測から未知の根拠を集める関数。未指定または空を返す場合は未知なしとして扱う",
    #     "recovery_adapter": "持続的な未知をSelfCheckEventへ変換して渡す回復Adapter。未指定なら見送りだけ行う",
    #     "monotonic_clock": "回復Adapterへ渡すmonotonic時刻の取得関数（試験で差し替える）",
    #     "perception": "指定時だけ高度な認識を非同期に実行し、同じ画面の結果を候補へ統合する段階。Pipelineのcloseが停止する",
    #     "hook_runtime": "指定時だけperception/output境界をread/inject Hookへ公開する。runtimeは既定で無効で、Hook出力は候補・判断・Safetyへ戻さない",
    #     "self_check_enabled": "Trueなら実操作の結果をSelfCheckMonitorへ渡す。Falseなら何もしない",
    #     "self_check_config": "SelfCheckの検出設定。未指定は既定値",
    #     "expected_outcome_provider": "実行結果から期待statusを返す任意の関数。未指定なら期待との不一致は判定しない",
    #     "live_unknownness_enabled": "Trueなら判断ごとに実根拠で未知を観測する（入力は変えない）。Falseなら何もしない"
    #   },
    #   "戻り値": []
    # }
    def __init__(
        self,
        source: ObservationSource,
        game_directory: Path,
        provider: object | None = None,
        controller: RunController | None = None,
        dry_run: bool = True,
        window_handle: int | None = None,
        input_mode: str = "mouse",
        window_process_id: int | None = None,
        safety_evaluator: ActionSafetyEvaluator | None = None,
        safety_guard: SafetyGuard | None = None,
        safety_guard_config: SafetyGuardConfig | None = None,
        emergency_stop: EmergencyStop | None = None,
        fail_safe_runtime: FailSafeRuntime | None = None,
        fail_safe_config: FailSafeConfig | None = None,
        external_watchdog: bool = True,
        automated_cursor_position_callback: Callable[
            [tuple[int, int] | None, bool], None
        ]
        | None = None,
        event_journal: EventJournal | None = None,
        runtime_log: RuntimeLog | None = None,
        migrate_legacy: bool = True,
        migrate_runtime_log: bool = True,
        knowledge_adapter: KnowledgeFeatureAdapter | None = None,
        evaluation_adapter: RuntimeEvaluationAdapter | None = None,
        hook_runtime: HookRuntime | None = None,
        unknownness_monitor: UnknownnessMonitor | None = None,
        unknownness_evidence_provider: Callable[
            [ScreenObservation], Iterable[UnknownnessEvidence]
        ]
        | None = None,
        recovery_adapter: RecoverySessionAdapter | None = None,
        monotonic_clock: Callable[[], float] = time.monotonic,
        perception: PerceptionStage | None = None,
        self_check_enabled: bool = True,
        self_check_config: SelfCheckConfig | None = None,
        expected_outcome_provider: Callable[[ExecutionObservation], str | None]
        | None = None,
        live_unknownness_enabled: bool = True,
    ) -> None:
        self.source = source
        self.perception = perception
        self.unknownness_monitor = unknownness_monitor
        self.unknownness_evidence_provider = unknownness_evidence_provider
        self.recovery_adapter = recovery_adapter
        self._monotonic_clock = monotonic_clock
        self._unknownness_step = 0
        self.last_unknownness_result: UnknownnessResult | None = None
        self.last_recovery_plan: RecoveryPlan | None = None
        self.self_check = (
            SelfCheckSessionAdapter(
                self_check_config, monotonic_clock, expected_outcome_provider
            )
            if self_check_enabled
            else None
        )
        self.last_self_check_events: tuple[SelfCheckEvent, ...] = ()
        self._recovery_step = 0
        # 観測専用。入力の可否は既存の未知ゲート・Safety・Verifierだけが決める
        self.live_unknownness = (
            LiveUnknownnessAdapter(clock=monotonic_clock)
            if live_unknownness_enabled
            else None
        )
        self.last_live_unknownness: LiveUnknownnessSnapshot | None = None
        self.last_observation: ScreenObservation | None = None
        self.expected_fresh_reference: ObservationFreshness | None = None
        self.reobservation_check: Callable[[], None] | None = None
        self.ocr = OcrTextCandidateDetector()
        self.merger = CandidateMerger()
        self.event_journal = event_journal
        self.runtime_log = runtime_log
        self._runtime_log_attachment_token: object | None = None
        self._runtime_log_detached = runtime_log is None or event_journal is None
        self._event_journal_closed = event_journal is None
        self._executor_closed = False
        self.engine = GamePlayerEngine(
            game_directory,
            provider,
            event_journal=event_journal,
            migrate_legacy=migrate_legacy,
            knowledge_adapter=knowledge_adapter,
            evaluation_adapter=evaluation_adapter,
        )
        self.controller = controller or RunController()
        self._seen_rearm_token = 0
        execution_history_path = game_directory / "execution_history.json"
        self.execution_history = ExecutionHistory(
            execution_history_path,
            LegacyEventAdapter(
                event_journal,
                execution_history_path,
                "execution.result",
                migrate_legacy=migrate_legacy,
            )
            if event_journal is not None
            else None,
        )
        self.safety_evaluator = safety_evaluator or ActionSafetyEvaluator(
            game=game_directory
        )
        safety_audit_path = game_directory / "action_safety.json"
        self.safety_audit = ActionSafetyAuditLog(
            safety_audit_path,
            LegacyEventAdapter(
                event_journal,
                safety_audit_path,
                "safety.audit",
                migrate_legacy=migrate_legacy,
            )
            if event_journal is not None
            else None,
        )
        self.last_safety_result: ActionSafetyResult | None = None
        self.perception_hooks = (
            PerceptionHookBoundary(
                hook_runtime,
                session_id=event_journal.session_id
                if event_journal is not None
                else None,
            )
            if hook_runtime is not None
            else None
        )
        if self.event_journal is not None and self.runtime_log is not None:
            self._runtime_log_attachment_token = self.runtime_log.attach_event_journal(
                self.event_journal,
                migrate_legacy=migrate_runtime_log,
            )
        try:
            self.executor = ActionExecutor(
                dry_run,
                window_handle=window_handle,
                window_process_id=window_process_id,
                input_mode=input_mode,
                safety_guard=safety_guard,
                safety_config=safety_guard_config,
                safety_log_path=game_directory / "safety_guard.jsonl",
                safety_journal=event_journal,
                emergency_stop=emergency_stop,
                fail_safe_runtime=fail_safe_runtime,
                fail_safe_config=fail_safe_config,
                fail_safe_state_directory=game_directory / "fail_safe",
                external_watchdog=external_watchdog,
                run_controller_stop_checker=lambda: not self.controller.is_running,
                automated_cursor_position_callback=automated_cursor_position_callback,
            )
        except Exception:
            if (
                self._runtime_log_attachment_token is not None
                and self.runtime_log is not None
            ):
                self.runtime_log.detach_event_journal(
                    self._runtime_log_attachment_token
                )
                self._runtime_log_detached = True
            raise

    # {
    #   責務: [record_observation: 新しい画面の観測完了時刻をFailSafeRuntimeへ記録する]
    #   処理: [game adapterが画面の状態取得を終えた直後に呼び出し、ActionExecutorへ時刻更新を委譲する]
    #   引数: []
    #   戻り値: [None: 結果値を返さない]
    #   エラー: [RuntimeError: FailSafeRuntimeが観測時刻の更新を受理しない場合]
    # }
    def record_observation(self) -> None:
        self.executor.record_observation()

    # {
    #   "責務": {
    #     "_read_candidates": "画面観測と設定済み候補から判断用の候補一覧を作る"
    #   },
    #   "処理": [
    #     "sourceから画面と設定済み候補を取得する（鮮度要求時は新しいFrameであることを検証する）",
    #     "FailSafeRuntimeが実行中なら観測完了時刻を更新する",
    #     "sourceが統合済み候補を返す場合は再統合せず、そのまま判断候補にする",
    #     "perception指定時は、同じ画面の認識結果を観測と候補へ足し、無ければ非同期の認識を始める",
    #     "それ以外は、OCR候補と画像候補を観測の座標系・Frame・世代つきで設定済み候補へ統合する",
    #     "hook_runtime指定時は統合結果をperception/output Hookへ公開する"
    #   ],
    #   "引数": {
    #     "ocr_texts": "呼び出し側が指定するOCR結果。NoneならScreenObservationのocr_candidatesを使用する。指定時は別Frame由来の可能性があるため、OCRには観測の文脈を付けない",
    #     "require_fresh_observation": "Trueなら新しいFrameを再取得し、古いFrameや他のFrameなら判断を保留する"
    #   },
    #   "戻り値": {
    #     "tuple[ScreenObservation, list[ActionCandidate]]": "観測と統合済み候補一覧の組"
    #   },
    #   "エラー": {
    #     "DecisionWithheld": "新しいFrameを取得できない場合、または失敗時HALT方針のHookが失敗した場合",
    #     "ValueError": "統合済み候補を返すsourceに、追加のOCR結果を指定した場合",
    #     "Exception": "source、OCR検出、候補変換で発生した例外を呼び出し元へ伝える"
    #   }
    # }
    def _read_candidates(
        self,
        ocr_texts: list[dict[str, object]] | None = None,
        *,
        require_fresh_observation: bool = False,
    ) -> tuple[ScreenObservation, list[ActionCandidate]]:
        if require_fresh_observation:
            fresh_reader = getattr(self.source, "read_fresh", None)
            if not callable(fresh_reader):
                raise DecisionWithheld(
                    DecisionDisposition(
                        PlanningOutcome.ABSTAIN,
                        ("fresh_source_unavailable",),
                        "observation_source",
                    )
                )
            observation, configured = fresh_reader()
            try:
                reference = ObservationFreshness.from_observation(observation)
                if (
                    self.expected_fresh_reference is not None
                    and not reference.is_newer_than(self.expected_fresh_reference)
                ):
                    raise ValueError("fresh source returned a cached or foreign frame")
            except ValueError:
                raise DecisionWithheld(
                    DecisionDisposition(
                        PlanningOutcome.ABSTAIN,
                        ("fresh_capture_not_new",),
                        "observation_source",
                    )
                ) from None
        else:
            observation, configured = self.source.read()
        self.last_observation = observation
        runtime = self.executor.fail_safe_runtime
        if runtime is not None and runtime.state == FailSafeState.ACTIVE:
            self.record_observation()
        if getattr(self.source, "candidates_are_merged", False) is True:
            # 追加の入力を混ぜると、画面準備で外した候補を戻せてしまうため受け付けない
            if ocr_texts is not None:
                raise ValueError("統合済みの候補には追加のOCR結果を指定できません")
            candidates = list(configured)
        else:
            recognized: list[DetectedElement] = []
            if self.perception is not None:
                observation, recognized = self.perception.apply(observation)
                self.last_observation = observation
            candidates = self._merge_detected_candidates(
                observation, configured, ocr_texts, recognized
            )
        if self.perception_hooks is not None:
            # read/inject Hookだけを呼ぶ。出力は候補・判断・Safetyへ戻さない。
            self.perception_hooks.run(observation, candidates)
        return observation, candidates

    # {
    #   "責務": {"_merge_detected_candidates": "設定済み候補へ、画面内の認識文字と画像の候補を一度だけ統合する"},
    #   "処理": ["認識文字を共通要素へ変換する", "画像候補を読み込む", "観測の座標系・Frame・世代つきで重複を統合する"],
    #   "引数": {"observation": "候補を含む画面観測", "configured": "sourceが返した未統合の設定済み候補", "ocr_texts": "呼び出し側が指定するOCR結果。Noneなら観測内の認識文字を使う", "recognized": "非同期の認識が同じ画面から得た要素"},
    #   "戻り値": {"candidates": "衝突と拒否を除いた判断候補"},
    #   "エラー": {"ValueError": "候補の形式が不正な場合"}
    # }
    def _merge_detected_candidates(
        self,
        observation: ScreenObservation,
        configured: list[ActionCandidate],
        ocr_texts: list[dict[str, object]] | None,
        recognized: list[DetectedElement],
    ) -> list[ActionCandidate]:
        detected = self.ocr.detect(
            observation,
            ocr_texts
            if ocr_texts is not None
            else observation.features.get("ocr_candidates", []),
        )
        image = [
            ActionCandidate.from_dict(value)
            for value in observation.features.get("image_candidates", [])
            if isinstance(value, dict)
        ]
        # 外部指定のOCR結果は観測Frameと同じとは限らないため、文脈は画像だけに付ける
        merge_groups = ("image",) if ocr_texts is not None else ("ocr", "image")
        return self.merger.merge(
            configured,
            detected + recognized,
            image,
            merge_context_from_features(observation.features, merge_groups),
        )

    # {
    #   責務: [_decide: 候補を判断し、推論応答を履歴へ確定する前に停止状態を再検証する]
    #   処理: [観測候補を取得してproviderを呼び、履歴公開をrun世代lock内で行うguardをengineへ渡す]
    #   引数: [ocr_texts: 画面から認識したOCR候補, purpose: 判断providerへ渡すゲーム目標, personality: 判断方針, expected_rearm_token: 判断開始時の再開世代]
    #   戻り値: [ActionDecision・候補・ScreenObservation: 同一snapshotの判断情報]
    # }
    def _decide(
        self,
        ocr_texts: list[dict[str, object]] | None = None,
        purpose: str = "",
        personality: str = "",
        expected_rearm_token: int | None = None,
        require_fresh_observation: bool = False,
    ) -> tuple[ActionDecision, list[ActionCandidate], ScreenObservation]:
        observation, candidates = self._read_candidates(
            ocr_texts, require_fresh_observation=require_fresh_observation
        )
        decision, _ = self.engine.step_with_candidate(
            observation,
            candidates,
            purpose,
            personality,
            before_provider=lambda: self.controller.ensure_running(
                expected_rearm_token
            ),
            commit_guard=lambda commit: self.controller.run_if_current(
                expected_rearm_token, commit
            ),
            action_generation=expected_rearm_token,
        )
        self._observe_live_unknownness(observation, expected_rearm_token)
        return decision, candidates, observation

    # {
    #   責務: [run: 実行世代を固定して判断し、停止後に返った推論結果を破棄する]
    #   処理: [開始時の世代を検証し、判断後にも同世代の実行許可を確認する]
    #   引数: [expected_rearm_token: 呼び出し元が保持する実行開始時の世代]
    #   戻り値: [ActionDecision: 有効な実行世代で得た判断]
    #   エラー: [ExecutionCancelled: 停止後または再開前の推論結果]
    # }
    def run(
        self,
        ocr_texts: list[dict[str, object]] | None = None,
        purpose: str = "",
        personality: str = "",
        expected_rearm_token: int | None = None,
        require_fresh_observation: bool = False,
    ) -> ActionDecision:
        run_token = (
            self.controller.rearm_token
            if expected_rearm_token is None
            else expected_rearm_token
        )
        self.controller.ensure_running(run_token)
        self._sync_runtime_rearm()
        decision, _, _ = self._decide(
            ocr_texts, purpose, personality, run_token, require_fresh_observation
        )
        self.controller.ensure_running(run_token)
        return decision

    # {
    #   責務: [run_and_execute: 現在画面で選んだ候補を信頼性・Action Safety・停止世代の条件に従って実行する]
    #   処理: [同一snapshotの候補実体を固定し、Safety BLOCKまたは実入力前の追加確認が残る場合は履歴を停止扱いにして入力しない]
    #   引数: [ocr_texts: 観測へ加えるOCR候補, purpose: ゲーム内達成目標, personality: provider応答方針, expected_rearm_token: 判断開始時の実行世代]
    #   戻り値: [ExecutionResult: dry-runまたは入力executorが返した実行結果]
    #   エラー: [RuntimeError: Safety条件が実行を拒否した場合, ExecutionCancelled: 判断または入力の途中で実行世代が失効した場合]
    # }
    def run_and_execute(
        self,
        ocr_texts: list[dict[str, object]] | None = None,
        purpose: str = "",
        personality: str = "",
        expected_rearm_token: int | None = None,
        require_fresh_observation: bool = False,
    ) -> ExecutionResult:
        run_token = (
            self.controller.rearm_token
            if expected_rearm_token is None
            else expected_rearm_token
        )
        self.controller.ensure_running(run_token)
        self._sync_runtime_rearm()
        observation, candidates = self._read_candidates(
            ocr_texts, require_fresh_observation=require_fresh_observation
        )
        if not self.executor.dry_run:
            self.complete_execution_observation(
                observation, expected_rearm_token=run_token
            )
        decision, selected = self.engine.step_with_candidate(
            observation,
            candidates,
            purpose,
            personality,
            before_provider=lambda: self.controller.ensure_running(run_token),
            commit_guard=lambda commit: self.controller.run_if_current(
                run_token, commit
            ),
            action_generation=run_token,
        )
        self.controller.ensure_running(run_token)
        # 判断文脈が揃った直後、Safetyより前に観測専用の未知判定を1回行う
        self._observe_live_unknownness(observation, run_token)
        reliability_result = self.engine.last_reliability_result
        reliability_record = (
            reliability_result.to_dict() if reliability_result is not None else None
        )
        safety_context, snapshot_id = self._safety_context(
            selected.action_id, purpose, reliability_record
        )
        assessment = self.safety_evaluator.evaluate(
            observation, selected, safety_context, tuple(candidates)
        )
        self.last_safety_result = assessment
        self.safety_audit.append_evaluation(
            assessment, snapshot_id=snapshot_id, goal=purpose
        )
        if assessment.status == SafetyStatus.BLOCK:
            reason = f"Action Safety Evaluator blocked action: {selected.action_id}"
            self.engine.mark_last_decision_not_executed(reason)
            raise RuntimeError(reason)
        withheld_result = self._evaluate_unknownness(
            observation, selected.action_id, snapshot_id, run_token
        )
        if withheld_result is not None:
            return withheld_result
        if (
            assessment.requires_verification or assessment.verification_requests
        ) and not self.executor.dry_run:
            requests = assessment.request_text(selected)
            self.engine.mark_last_decision_not_executed(
                f"Action Safety verification required: {requests}"
            )
            raise RuntimeError(
                f"Action Safety Evaluator requires verification before live input: {requests}"
            )
        if not self.executor.dry_run and reliability_result is None:
            raise RuntimeError(
                "Decision Verifier did not produce a reliability result; live input is blocked"
            )
        if (
            not self.executor.dry_run
            and reliability_result is not None
            and reliability_result.status != ReliabilityStatus.TRUST
        ):
            self.engine.mark_last_decision_not_executed(
                f"Decision Reliability requires verification: {reliability_result.status.value}"
            )
            raise RuntimeError(
                "Decision Reliability requires verification before live input: "
                f"{reliability_result.status.value}"
            )

        self.controller.ensure_running(run_token)
        if not self.executor.dry_run and getattr(
            self.engine.provider, "requires_fresh_selection", False
        ):
            try:
                self.expected_fresh_reference = ObservationFreshness.from_observation(
                    observation
                )
                note_stage = getattr(self.engine.provider, "note_runtime_stage", None)
                if callable(note_stage):
                    note_stage("fresh_read_start")
                fresh_observation, fresh_candidates = self._read_candidates(
                    ocr_texts, require_fresh_observation=True
                )
                if callable(note_stage):
                    note_stage("fresh_read_end")
                self.controller.ensure_running(run_token)
                allowed_fresh = self.engine.evaluator.evaluate(
                    fresh_observation, fresh_candidates
                )
                getattr(self.engine.provider, "validate_planned_selection")(
                    fresh_observation, allowed_fresh, selected, run_token
                )
                context = self.engine.last_decision_context
                if context is None:
                    raise RuntimeError("planning decision context is missing")
                fresh_reliability = self.engine.decision_verifier.verify(
                    decision,
                    context,
                    fresh_observation,
                    evaluator_allowed_action_ids=[
                        item.action_id for item in allowed_fresh
                    ],
                )
                if callable(note_stage):
                    note_stage("verification_end")
                if fresh_reliability.status != ReliabilityStatus.TRUST:
                    raise DecisionWithheld(
                        DecisionDisposition(
                            PlanningOutcome.ABSTAIN,
                            ("planning_fresh_verification_required",),
                            "belief_planner",
                            snapshot_id,
                        )
                    )
                fresh_safety_context, _ = self._safety_context(
                    selected.action_id, purpose, fresh_reliability.to_dict()
                )
                assessment = self.safety_evaluator.evaluate(
                    fresh_observation,
                    selected,
                    fresh_safety_context,
                    tuple(fresh_candidates),
                )
                if callable(note_stage):
                    note_stage("safety_end")
                self.last_safety_result = assessment
                self.safety_audit.append_evaluation(
                    assessment, snapshot_id=snapshot_id, goal=purpose
                )
                if (
                    assessment.status == SafetyStatus.BLOCK
                    or assessment.requires_verification
                    or assessment.verification_requests
                ):
                    raise DecisionWithheld(
                        DecisionDisposition(
                            PlanningOutcome.ABSTAIN,
                            ("planning_fresh_safety_withheld",),
                            "belief_planner",
                            snapshot_id,
                        )
                    )
                observation = fresh_observation
            except DecisionWithheld as withheld:
                self._record_planning_withheld(withheld, run_token)
                raise
        self.controller.ensure_running(run_token)
        self._bind_execution_stop_checker(run_token)
        check_dispatch = getattr(self.engine.provider, "check_planned_dispatch", None)

        # {
        #   責務: [before_dispatch: 実送信の直前に世代/総再観測時間/一手期限を再確認する]
        #   処理: [I/O無し検査をActionExecutorとWindows実OS境界で共用する]
        #   引数: [なし] 戻り値: [なし] エラー: [ExecutionCancelled/DecisionWithheld: 無入力で拒否]
        # }
        def before_dispatch() -> None:
            self.controller.ensure_running(run_token)
            if self.reobservation_check is not None:
                self.reobservation_check()
            if callable(check_dispatch):
                check_dispatch(run_token)

        self.executor.before_dispatch = before_dispatch
        try:
            # SafetyGuard判定に同じsnapshot・assessmentを相関付けるため、Executor呼出しの間だけ文脈を束縛する
            with safety_correlation_scope(
                {"assessment_id": assessment.assessment_id, "snapshot_id": snapshot_id}
            ):
                result = self.executor.execute(selected)
        except Exception as error:
            dispatch = getattr(self.executor, "input_dispatch_started", None)
            status = "not_executed" if dispatch is False else "dispatch_unknown"
            self._record_execution_receipt(
                observation,
                selected.action_id,
                snapshot_id,
                run_token,
                status,
                dispatch,
                type(error).__name__,
            )
            if isinstance(error, DecisionWithheld):
                context = self.engine.last_decision_context
                if context is not None:
                    disposition = error.disposition
                    self.controller.run_if_current(
                        run_token,
                        lambda: self.engine.trace.append_disposition(
                            context, disposition
                        ),
                    )
            raise
        finally:
            self.executor.before_dispatch = None
        dispatch = getattr(self.executor, "input_dispatch_started", None)
        if result.mode == "dry_run":
            status, dispatch = "dry_run", False
        elif dispatch is False:
            status = "not_dispatched" if result.executed else "not_executed"
        elif result.executed:
            status, dispatch = "executed", True
        else:
            status = "dispatch_unknown"
        try:
            self._record_execution_receipt(
                observation,
                selected.action_id,
                snapshot_id,
                run_token,
                status,
                dispatch,
                result.mode,
            )
        finally:
            self.execution_history.append(result)
            self.safety_audit.append_execution(assessment.assessment_id, result)
        return result

    # {
    #   "責務": "_evaluate_unknownness: Safety BLOCKでないと確定した後に未知を評価し、入力を見送るか回復計画を起動する",
    #   "処理": [
    #     "1: monitor未指定なら何もしない",
    #     "2: 根拠を集めevaluateを1回呼ぶ（根拠が空なら未知なしで進む）",
    #     "3: 評価をEvent Journalへ記録する",
    #     "4: 持続的な未知だけSelfCheckEventへ変換してhandle_eventへ渡す",
    #     "5: REQUEST_STOPは既存の停止経路（Adapterのrequest_stop）の後に実行を取り消す",
    #     "6: 瞬間的または持続的な未知ならこの回の入力を見送る"
    #   ],
    #   "引数": [
    #     "observation: 判断した観測",
    #     "action_id: 選択済み候補ID",
    #     "snapshot_id: 判断のsnapshot ID",
    #     "run_token: 判断開始時の実行世代"
    #   ],
    #   "戻り値": ["ExecutionResult | None: 見送る場合は入力なしの結果。続行してよい場合はNone"],
    #   "エラー": [
    #     "ExecutionCancelled: 回復計画がREQUEST_STOPの場合",
    #     "ValueError: 根拠やIDが不正な場合"
    #   ]
    # }
    def _evaluate_unknownness(
        self,
        observation: ScreenObservation,
        action_id: str,
        snapshot_id: str,
        run_token: int,
    ) -> ExecutionResult | None:
        if self.unknownness_monitor is None:
            return None
        evidence = (
            tuple(self.unknownness_evidence_provider(observation))
            if self.unknownness_evidence_provider is not None
            else ()
        )
        self._unknownness_step += 1
        observation_id = f"{snapshot_id or 'unknownness'}#{self._unknownness_step}"
        result = self.unknownness_monitor.evaluate(observation_id, evidence)
        self.last_unknownness_result = result
        if self.event_journal is not None:
            self.event_journal.append(
                "unknownness.evaluation",
                status="unknown"
                if result.instant_unknown or result.persistent_unknown
                else "clear",
                snapshot_id=snapshot_id or None,
                payload=result.to_dict(),
            )
        if not (result.instant_unknown or result.persistent_unknown):
            return None
        reason = f"Unknownness withheld input: {action_id}"
        event = unknownness_to_self_check_event(
            result, self._unknownness_step, observation.screen_id
        )
        if event is not None and self.recovery_adapter is not None:
            plan = self.recovery_adapter.handle_event(
                self._order_recovery_event(event),
                snapshot_id=snapshot_id or observation_id,
                action_generation=run_token,
                now_monotonic=self._monotonic_clock(),
                stop_requested=not self.controller.is_running,
            )
            self.last_recovery_plan = plan
            self.engine.mark_last_decision_not_executed(reason)
            if plan.action is RecoveryAction.REQUEST_STOP:
                raise ExecutionCancelled(plan.stop_reason or "recovery:stop")
            return ExecutionResult(action_id, False, "unknown_withheld", reason)
        self.engine.mark_last_decision_not_executed(reason)
        return ExecutionResult(action_id, False, "unknown_withheld", reason)

    # {
    #   責務: [_record_planning_withheld: fresh入力検査の非操作結果を現世代だけへ保存する]
    #   処理: [元のplanned判断を未実行にし、非SELECT監査を独立追記する]
    #   引数: [withheld: 固定理由, generation: 判断開始世代] 戻り値: [なし]
    # }
    def _record_planning_withheld(
        self, withheld: DecisionWithheld, generation: int
    ) -> None:
        context = self.engine.last_decision_context

        # {
        #   責務: [publish: 現Run世代の未実行状態と非操作監査をまとめて確定する]
        #   処理: [実入力済みのOutcomeを変更しない]
        #   引数: [なし] 戻り値: [なし]
        # }
        def publish() -> None:
            self.engine.mark_last_decision_not_executed(str(withheld))
            if context is not None:
                self.engine.trace.append_disposition(context, withheld.disposition)

        self.controller.run_if_current(generation, publish)

    # {
    #   責務: [_record_execution_receipt: Executor結果を同じ判断snapshot・実行世代へ結び付ける]
    #   処理: [現在世代ならpending更新を許可し、停止済み世代は学習不可のauditだけへ保存する]
    #   引数: [observation: 入力直前画面, action_id/snapshot_id: 検証済み判断参照,
    #     generation: 実行開始世代, status/dispatch: Executorの送信証拠, reason: 固定監査理由]
    #   戻り値: [なし]
    #   エラー: [ExecutionCancelled: 停止・再開で実行世代が変わった, RuntimeError: traceの不整合]
    # }
    def _record_execution_receipt(
        self,
        observation: ScreenObservation,
        action_id: str,
        snapshot_id: str,
        generation: int,
        status: str,
        dispatch: bool | None,
        reason: str,
    ) -> None:
        if not snapshot_id:
            if status in {"dry_run", "not_executed", "not_dispatched"}:
                return
            raise RuntimeError("actual execution requires a bound decision snapshot")
        receipt = ExecutionReceipt(
            snapshot_id,
            action_id,
            generation,
            observation.screen_id,
            str(observation.features.get("signature", "")),
            status,
            dispatch,
            reason=reason,
        )

        # {
        #   責務: [register_current: 現世代の受領事実と入力前停止の監査を一度に保存する]
        #   処理: [同じguard内で元判断だけを更新し、停止/rearm後の別判断を停止扱いにしない]
        #   引数: [なし]
        #   戻り値: [なし]
        #   エラー: [RuntimeError: 元traceの参照不整合]
        # }
        def register_current() -> None:
            self.engine.record_execution_receipt(observation, receipt)
            acknowledge = getattr(
                self.engine.provider, "acknowledge_planned_execution", None
            )
            if callable(acknowledge):
                acknowledge(receipt)
            if status == "not_executed":
                self.engine.mark_last_decision_not_executed(
                    f"OS入力を開始する前に実行器が失敗しました: {reason}"
                )

        try:
            self.controller.run_if_current(generation, register_current)
        except ExecutionCancelled:
            stale_receipt = replace(receipt, eligible_for_learning=False)
            self.controller.record_execution_audit(
                lambda: self.engine.record_execution_receipt(
                    observation, stale_receipt, activate=False
                )
            )
            raise

    # {
    #   責務: [complete_execution_observation: 明示された実操作後の画面を同世代のpending操作へ帰属する]
    #   処理: [dry-runを除外し、検出後にも世代を検査してOutcomeを一度だけ公開する]
    #   引数: [observation: post-actionの実画面, expected_rearm_token: 観測開始時の実行世代。Noneは現在世代]
    #   戻り値: [ExecutionObservationまたはNone: receiptと元の実操作結果。pendingが無い場合None]
    #   エラー: [ExecutionCancelled: 観測中に停止・再開した]
    # }
    def complete_execution_observation(
        self, observation: ScreenObservation, *, expected_rearm_token: int | None = None
    ) -> ExecutionObservation | None:
        token = (
            self.controller.rearm_token
            if expected_rearm_token is None
            else expected_rearm_token
        )
        self.controller.ensure_running(token)
        if self.executor.dry_run:
            return None
        validate = getattr(self.engine.provider, "validate_execution_observation", None)
        if callable(validate) and self.engine.has_pending_execution_observation:
            validate(observation)
        result = self.engine.complete_execution_observation(
            observation,
            token,
            commit_guard=lambda commit: self.controller.run_if_current(token, commit),
        )
        # 世代guardのlockを抜けた後に監視する。監視は入力の可否を変えない
        if result is not None:
            self._run_self_check(result, token)
        return result

    # {
    #   "責務": "_run_self_check: 実操作の結果を監視し、イベントを記録して回復側へ渡す",
    #   "処理": [
    #     "無効、または停止・再開で世代が変わった場合は何もしない",
    #     "observeの例外は記録して戻る。失敗した1 stepの検出は捨て、次のstepの監視は続ける",
    #     "新しいイベントを1件ずつ公開し、1件の公開が失敗しても記録して残りのイベントを続ける",
    #     "監視側の例外はここで止めて記録し、呼び出し元の判断と入力の流れを変えない"
    #   ],
    #   "引数": {"result": "受領記録と対応する操作後のOutcome", "token": "観測した実行世代"},
    #   "戻り値": []
    # }
    def _run_self_check(self, result: ExecutionObservation, token: int) -> None:
        if (
            self.self_check is None
            or not self.controller.is_running
            or self.controller.rearm_token != token
        ):
            return
        try:
            self.last_self_check_events = self.self_check.observe(result)
        except Exception as error:
            self._record_self_check_failure(error)
            return
        # イベントごとに捕捉し、1件の公開失敗で後続のイベントを落とさない
        for event in self.last_self_check_events:
            try:
                self._publish_self_check_event(event, result, token)
            except Exception as error:
                self._record_self_check_failure(error)

    # {
    #   "責務": "_publish_self_check_event: 1件のイベントをJournalと回復Adapterへ渡す",
    #   "処理": ["Journalの失敗は記録して回復側への通知を続ける", "回復Adapterの停止要求はAdapter自身が行い、ここでは入力も例外送出もしない"],
    #   "引数": {"event": "検出イベント", "result": "検出元の実行結果", "token": "実行世代"},
    #   "戻り値": [],
    #   "エラー": {"Exception": "回復Adapterの失敗は呼び出し元（イベントごとの捕捉）が記録し、後続イベントを続ける"}
    # }
    def _publish_self_check_event(
        self, event: SelfCheckEvent, result: ExecutionObservation, token: int
    ) -> None:
        snapshot_id = result.receipt.snapshot_id
        if self.event_journal is not None:
            try:
                self.event_journal.append(
                    "self_check.event",
                    status=event.severity.value,
                    snapshot_id=snapshot_id,
                    payload=event.to_dict(),
                )
            except Exception as error:
                self._record_self_check_failure(error)
        if self.recovery_adapter is not None:
            self.last_recovery_plan = self.recovery_adapter.handle_event(
                self._order_recovery_event(event),
                snapshot_id=snapshot_id,
                action_generation=token,
                now_monotonic=self._monotonic_clock(),
                stop_requested=not self.controller.is_running,
            )

    # {
    #   "責務": "_order_recovery_event: 未知判定とSelf-Checkが共用する回復Adapterへ、小さくならないstep番号で渡す",
    #   "処理": ["これまでの最大値以上へstep番号をそろえる"],
    #   "引数": {"event": "送るイベント"},
    #   "戻り値": {"SelfCheckEvent": "step番号をそろえたイベント"}
    # }
    def _order_recovery_event(self, event: SelfCheckEvent) -> SelfCheckEvent:
        self._recovery_step = max(self._recovery_step, event.step_count)
        return replace(event, step_count=self._recovery_step)

    # {
    #   "責務": "_record_self_check_failure: 監視の失敗を例外の型名だけで記録する",
    #   "処理": ["Journalがあれば追記し、追記の失敗は無視して本処理を続ける"],
    #   "引数": {"error": "発生した例外"},
    #   "戻り値": []
    # }
    def _record_self_check_failure(self, error: Exception) -> None:
        if self.event_journal is None:
            return
        try:
            self.event_journal.append(
                "self_check.failure",
                status="failed",
                payload={"error_type": type(error).__name__},
            )
        except Exception:
            pass

    # {
    #   "責務": "_observe_live_unknownness: 判断に使った観測を未知判定へ1回渡し、結果をJournalへ残す",
    #   "処理": [
    #     "無効なら何もしない",
    #     "判断文脈と実行世代を渡して判定を1回行う。同じFrameの再送は再利用される",
    #     "評価されたものだけJournalへ範囲と出所を書く",
    #     "追記はbest_effortにし、失敗しても必須記録用のJournal状態を変えない",
    #     "例外はその場で記録して戻る。判断・Safety・入力の流れは変えない"
    #   ],
    #   "引数": {"observation": "判断に使った実観測", "token": "判断開始時の実行世代。Noneなら現在の世代"},
    #   "戻り値": [],
    #   "エラー": {"Exception": "判定・記録の失敗は捕捉してunknownness.failureとして残す"}
    # }
    def _observe_live_unknownness(
        self, observation: ScreenObservation, token: int | None
    ) -> None:
        if self.live_unknownness is None:
            return
        try:
            epoch = token if token is not None else self.controller.rearm_token
            snapshot = self.live_unknownness.observe(
                observation=observation,
                evaluation=self.engine.last_decision_context,
                knowledge=None,
                epoch=epoch,
                scene_ref=observation.screen_id,
            )
            self.last_live_unknownness = snapshot
            if (
                snapshot.availability is not LiveUnknownnessAvailability.REUSED
                and self.event_journal is not None
            ):
                self.event_journal.append(
                    "unknownness.result",
                    status=snapshot.availability.value,
                    payload=snapshot.journal_payload(),
                    best_effort=True,
                )
        except Exception as error:
            self._record_live_unknownness_failure(error)

    # {
    #   "責務": "_record_live_unknownness_failure: 未知観測の失敗を例外の型名だけで記録する",
    #   "処理": ["Journalがあれば追記し、追記の失敗は無視して本処理を続ける"],
    #   "引数": {"error": "発生した例外"},
    #   "戻り値": []
    # }
    def _record_live_unknownness_failure(self, error: Exception) -> None:
        if self.event_journal is None:
            return
        try:
            self.event_journal.append(
                "unknownness.failure",
                status="failed",
                payload={"error_type": type(error).__name__},
                best_effort=True,
            )
        except Exception:
            pass

    # {
    #   責務: [load_execution_history: pipelineが現在のlegacy互換形で保持する実行履歴を返す]
    #   引数: [なし]
    #   戻り値: [list[ExecutionResult]: 旧保存分とSession Journalの実行結果]
    # }
    def load_execution_history(self) -> list[ExecutionResult]:
        return self.execution_history.load()

    def record_safety_outcome(
        self, status: str, confidence: float, evidence: str = ""
    ) -> None:
        if self.last_safety_result is None:
            raise RuntimeError("no action safety assessment is available")
        self.safety_audit.append_outcome(
            self.last_safety_result.assessment_id, status, confidence, evidence
        )
        normalized = status.casefold()
        changed = (
            normalized in {"ongoing", "success"}
            or "screen signature changed" in evidence.casefold()
        )
        self.executor.record_progress(changed)

    def trigger_emergency_stop(self, reason: str = "emergency stop requested") -> None:
        self.controller.stop()
        self.executor.trigger_emergency_stop(reason)

    # {
    #   責務: [initialize_safety: 実操作前の初回観測から現在世代の安全leaseを開始する]
    #   処理: [Start/Stop解除を行わずI/O前後の世代と緊急停止を検査し、最後のmemory公開だけをRun lockで守る]
    #   引数: [expected_rearm_token: 初回capture前に保持した実行世代]
    #   戻り値: [なし]
    #   エラー: [ValueError: 世代が非負整数でない, ExecutionCancelled/RuntimeError: Stop/rearm、緊急停止、lease初期化失敗]
    # }
    def initialize_safety(self, *, expected_rearm_token: int) -> None:
        if type(expected_rearm_token) is not int or expected_rearm_token < 0:
            raise ValueError("initial safety lease requires a captured generation")

        # {
        #   責務: [check_current: 初回観測の世代と緊急停止を再確認する]
        #   処理: [Run lockを短い世代確認だけに使い、Eventは解除しない]
        #   引数: [なし] 戻り値: [なし]
        #   エラー: [ExecutionCancelled/RuntimeError: Stop/rearmまたは緊急停止]
        # }
        def check_current() -> None:
            self.controller.ensure_running(expected_rearm_token)
            self.executor.ensure_initialization_not_stopped()

        check_current()
        self.executor.initialize_safety(check_current)
        check_current()
        self.record_observation()
        check_current()
        self.controller.run_if_current(
            expected_rearm_token,
            lambda: setattr(self, "_seen_rearm_token", expected_rearm_token),
        )

    def rearm_safety(self) -> None:
        self.controller.start()
        self._sync_runtime_rearm()

    # {
    #   責務: [close: 入力executor・runtime log binding・Session Journalを終了する]
    #   処理: [executor・runtime log・Journalを順番に閉じ、各cleanup errorを集めて送出する]
    #   引数: [self: 終了するDecisionPipeline]
    #   戻り値: []
    #   エラー: [executorまたはJournal closeで発生した終了errorを呼出元へ送る]
    # }
    def close(self) -> None:
        close_errors: list[Exception] = []
        try:
            self.close_execution_resources()
        except Exception as error:
            close_errors.append(error)
        try:
            self.close_event_journal()
        except Exception as error:
            close_errors.append(error)
        if close_errors:
            raise RuntimeError(
                "Pipeline cleanup failed: " + "; ".join(map(str, close_errors))
            ) from close_errors[0]

    # {
    #   "責務": "実入力executorと認識workerを停止し、失敗をJournalへ記録する",
    #   "処理": [
    #     "executorが未終了なら停止する。終了後もJournalは開いたままにして、後続Providerの終了失敗を保存できるようにする",
    #     "executorが閉じ済みでも認識workerを必ず停止を試みる。停止できなければ失敗を記録し、次の呼出しで再試行できるようにする",
    #     "executorの例外は、perception記録の失敗より優先して呼出元へ送る。executorが成功した場合のperception記録の失敗は送出する"
    #   ],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {
    #     "Exception": "executor終了の例外（記録失敗時はRuntimeError）、またはexecutorが成功した時のperception失敗記録の例外"
    #   }
    # }
    def close_execution_resources(self) -> None:
        executor_error: Exception | None = None
        try:
            if not self._executor_closed:
                self.executor.close()
                self._executor_closed = True
        except Exception as error:
            executor_error = error
            try:
                self.record_shutdown_failure("executor", error)
            except Exception as logging_error:
                raise RuntimeError(
                    f"Executor shutdown failed ({error}); failure logging also failed ({logging_error})"
                ) from error
        finally:
            # 入力の停止を先に済ませ、戻らないproviderの待ちで遅らせない。
            # executorが閉じ済みでもworkerは停止を試みる（前回停止できなかった場合の再試行）
            if self.perception is not None and not self.perception.close():
                try:
                    self.record_shutdown_failure(
                        "perception", TimeoutError("perception worker did not stop")
                    )
                except Exception:
                    # executorの例外が進行中なら、その例外を優先して握り潰す
                    if executor_error is None:
                        raise
        if executor_error is not None:
            raise executor_error

    # {
    #   責務: [close_event_journal: RuntimeLogのSession bindingとSession Journalを閉じる]
    #   処理: [RuntimeLog bindingを保持したまま事前checkpointし、失敗をRuntimeLogまたは未閉鎖Journalへ記録してからJournalを閉じ最後にdetachする。closeがcheckpoint errorを送出してもJournalはclosedとして扱う]
    #   引数: [なし]
    #   戻り値: []
    #   エラー: [Exception: SQLite checkpointまたは接続closeに失敗した場合]
    # }
    def close_event_journal(self) -> None:
        close_error: Exception | None = None
        if not self._event_journal_closed and self.event_journal is not None:
            try:
                self.event_journal.flush()
            except Exception as error:
                close_error = error
                try:
                    self.record_shutdown_failure("event_journal_checkpoint", error)
                except Exception:
                    pass
            try:
                self.event_journal.close()
            except Exception as error:
                if close_error is None:
                    close_error = error
                try:
                    self.record_shutdown_failure("event_journal_close", error)
                except Exception:
                    pass
            finally:
                # EventJournalは最終checkpoint失敗時もconnectionを解放してclosed状態になる。
                self._event_journal_closed = True
        if not self._runtime_log_detached and self.runtime_log is not None:
            if self._runtime_log_attachment_token is not None:
                self.runtime_log.detach_event_journal(
                    self._runtime_log_attachment_token
                )
            self._runtime_log_detached = True
        if close_error is not None:
            raise close_error

    # {
    #   責務: [record_shutdown_failure: Provider・executorの終了失敗をJournalへ記録する]
    #   処理: [Journalを閉じる前にruntime logへ追記し、runtime logがなければ同じrecordをSession Journalへ直接appendする]
    #   引数: [resource: 終了に失敗したresource名, error: resource closeが送出した例外]
    #   戻り値: []
    #   エラー: [OSErrorまたはEventJournalError: 保存先が一つだけ失敗した場合の元の例外, RuntimeError: JSONLとJournalの両方が失敗した場合]
    # }
    def record_shutdown_failure(self, resource: str, error: Exception) -> None:
        event_name = "session.shutdown_failed"
        message = f"Session shutdown failed while closing {resource}"
        context = {"status": "failed", "resource": resource, "error": str(error)}
        if self.runtime_log is not None:
            self.runtime_log.write(event_name, message, context)
            return
        if self.event_journal is not None:
            self.event_journal.append(
                "runtime.log",
                status="failed",
                payload={
                    "legacy_record": {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "event": event_name,
                        "message": message,
                        "context": context,
                    }
                },
            )

    def _sync_runtime_rearm(self) -> None:
        runtime = self.executor.fail_safe_runtime
        if runtime is None:
            return
        token = self.controller.rearm_token
        if token <= self._seen_rearm_token:
            return
        self.executor.rearm_safety()
        self._seen_rearm_token = token

    # {
    #   責務: [_bind_execution_stop_checker: 実入力中に現在のRunController世代を監視する]
    #   処理: [開始時の世代が変わるか停止状態になった場合にTrueを返す関数をActionExecutorへ登録する]
    #   引数: [run_token: 現在の実行stepが開始時に保持した再開世代]
    #   戻り値: [なし。ActionExecutorの停止確認を現在のrun世代へ更新する]
    # }
    def _bind_execution_stop_checker(self, run_token: int) -> None:
        self.executor.run_controller_stop_checker = lambda: (
            not self.controller.is_running or self.controller.rearm_token != run_token
        )

    # {
    #   責務: [_safety_context: 同じ判断traceから目的寄与点と信頼性根拠をSafety Evaluatorへ渡す]
    #   処理: [指定actionの評価値を読み、Action Safety用のcontextとsnapshot IDを組み立てる]
    #   引数: [action_id: Safety評価する候補ID, purpose: 判断時に利用者が指定したゲーム目標, decision_reliability: 同じ選択のDecision Verifier結果。未取得ならNone]
    #   戻り値: [tuple[SafetyEvaluationContext, str]: Safety評価入力と根拠となるsnapshot ID]
    # }
    def _safety_context(
        self,
        action_id: str,
        purpose: str,
        decision_reliability: dict[str, object] | None = None,
    ) -> tuple[SafetyEvaluationContext, str]:
        recent = self.engine.trace.recent(1)
        if not recent:
            return SafetyEvaluationContext(
                current_goal=purpose, decision_reliability=decision_reliability
            ), ""
        entry = recent[-1]
        raw_context = entry.get("context", {})
        if not isinstance(raw_context, dict):
            return (
                SafetyEvaluationContext(
                    current_goal=purpose, decision_reliability=decision_reliability
                ),
                str(entry.get("snapshot_id", "")),
            )
        utility_score = None
        utility_confidence = None
        candidates = raw_context.get("candidates", [])
        if isinstance(candidates, list):
            for candidate in candidates:
                if (
                    not isinstance(candidate, dict)
                    or str(candidate.get("action_id", "")) != action_id
                ):
                    continue
                evaluation = candidate.get("evaluation", {})
                if isinstance(evaluation, dict):
                    score = evaluation.get("score")
                    confidence = evaluation.get("confidence")
                    utility_score = (
                        float(score) if isinstance(score, (int, float)) else None
                    )
                    utility_confidence = (
                        float(confidence)
                        if isinstance(confidence, (int, float))
                        else None
                    )
                break
        return (
            SafetyEvaluationContext(
                current_goal=purpose,
                utility_score=utility_score,
                utility_confidence=utility_confidence,
                decision_reliability=decision_reliability,
            ),
            str(raw_context.get("snapshot_id", entry.get("snapshot_id", ""))),
        )
