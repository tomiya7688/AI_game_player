"""Application-independent factories for long-lived session components."""

from __future__ import annotations

import inspect
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO
from uuid import uuid4

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.artifact_admission import ArtifactAdmissionCoordinator
from ai_game_player.artifact_store import FileSystemArtifactStore
from ai_game_player.atomic_json import stage_json_write
from ai_game_player.data_inventory import load_data_inventory
from ai_game_player.evaluator import ActionEvaluator
from ai_game_player.event_journal import EventJournal
from ai_game_player.model_call_record import selection_facts
from ai_game_player.fusion_context import ocr_method_key
from ai_game_player.method_reliability import (
    MethodReliabilityProfile,
    MethodReliabilityTable,
    TaskCategory,
)
from ai_game_player.models import ActionCandidate, ActionDecision, ScreenObservation
from ai_game_player.outcome import OutcomeAssessment, OutcomeEvaluator
from ai_game_player.observation_source import ObservationSource
from ai_game_player.ocr_provider import OcrProviderConfig
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.decision_orchestrator import DecisionOrchestrator
from ai_game_player.decision_withheld import DecisionDisposition
from ai_game_player.provider import OllamaProvider
from ai_game_player.retention_collector import RetentionCollector
from ai_game_player.retention_policy import RetentionPolicy
from ai_game_player.run_control import RunController
from ai_game_player.runtime.composition import _close_provider
from ai_game_player.runtime.pipeline_resource_trace import PipelineResourceTrace
from ai_game_player.runtime.provider_selection import (
    OUTCOME_CAPABILITY,
    DecisionProviderCatalog,
    ProviderResolution,
    catalog_from_factories,
    default_catalog,
    record_resolution,
)
from ai_game_player.runtime.retention_adapter import (
    CompositeReferenceProvider,
    ExperienceReferenceSource,
    JournalReferenceSource,
    PinnedReferenceSource,
    ReferenceSource,
    RetentionTraceEvent,
    RetentionTriggerPolicy,
    RuntimeRetentionAdapter,
    RuntimeRetentionReport,
    SkippedRetention,
)
from ai_game_player.runtime.resource_lifecycle import (
    ResourceLifecycleError,
    SessionResourceRegistry,
)
from ai_game_player.runtime_log import RuntimeLog
from ai_game_player.knowledge_scope import KnowledgeScope
from ai_game_player.learning_identity import LearningIdentityPolicy
from ai_game_player.light_adaptation_budget import LightAdaptationBudget
from ai_game_player.light_session import SessionLightAdaptation
from ai_game_player.runtime_mode_config import RuntimeModeConfig
from ai_game_player.runtime_evaluation_adapter import RuntimeEvaluationAdapter
from ai_game_player.evaluation_profile import EvaluationProfile
from ai_game_player.evaluation_prediction import EvaluationPredictionBatch
from ai_game_player.execution_receipt import ExecutionObservation
from ai_game_player.light_execution_projection import VerifiedActionEffect
from ai_game_player.prior_holder import PriorHolder
from ai_game_player.strategic_prior import MacroBinding

MIGRATION_LOCK_RETRY_INTERVAL_SECONDS = 0.05
MIGRATION_LOCK_TIMEOUT_SECONDS = 30.0


_LOGGER = logging.getLogger(__name__)


# {
#   責務: [_legacy_migration_lock: 複数プロセスによる同時legacy移行をOS file lockで直列化する]
#   処理: [Windows byte-range lockの競合を有限時間だけ再試行し、期限後はerrorを返す。他OSはfcntl flockで待つ]
#   引数: [lock_path: game directory内のmigration lock file]
#   戻り値: [Iterator[None]: lock保持中のcontext]
#   エラー: [OSError: lock fileを作成またはunlockできない場合, TimeoutError: Windows lockを30秒以内に取得できない場合]
# }
@contextmanager
def _legacy_migration_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            with _windows_migration_lock(lock_file, lock_path):
                yield
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


# {
#   責務: [_windows_migration_lock: Windows file handleのbyte range lockを有限時間だけ取得する]
#   処理: [非blocking lockをretry deadlineまで試し、deadlineを過ぎたらTimeoutErrorを送出して取得済みlockだけを解放する]
#   引数: [lock_file: 共有区間を保持するopen file handle, lock_path: timeout errorへ表示するlockの保存先]
#   戻り値: [Iterator[None]: Windows lock保持中のcontext]
#   エラー: [OSError: lock file書込またはunlock失敗, TimeoutError: lock取得が期限内に完了しない場合]
# }
@contextmanager
def _windows_migration_lock(lock_file: BinaryIO, lock_path: Path) -> Iterator[None]:
    import msvcrt

    lock_file.seek(0, os.SEEK_END)
    if lock_file.tell() == 0:
        lock_file.write(b"0")
        lock_file.flush()
    deadline = time.monotonic() + MIGRATION_LOCK_TIMEOUT_SECONDS
    while True:
        lock_file.seek(0)
        try:
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError as error:
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                raise TimeoutError(
                    f"Timed out waiting for migration lock: {lock_path}"
                ) from error
            time.sleep(min(MIGRATION_LOCK_RETRY_INTERVAL_SECONDS, remaining_seconds))
    try:
        yield
    finally:
        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)


# {
#   "責務": "解決したProviderへ、呼び出し記録用の選択の事実を付ける（#627）",
#   "処理": ["選んだManifestの宣言能力と代替理由の分類を付ける", "属性を持てないProviderは付けず、表示側で未確認にする"],
#   "引数": {"provider": "解決したProvider", "resolution": "選択結果", "catalog": "登録"},
#   "戻り値": []
# }
def _attach_model_call_selection(
    provider: Any,
    resolution: ProviderResolution,
    catalog: DecisionProviderCatalog,
) -> None:
    facts = selection_facts(
        resolution.requested,
        resolution.manifest_id,
        catalog.manifest_id(resolution.requested),
        catalog.capabilities(resolution.manifest_id),
        resolution.degraded,
        resolution.reasons,
    )
    try:
        provider.model_call_selection = facts
    except Exception as error:
        # 記録用の属性はSession開始の必須条件にしない。型名だけを残して未確認で続ける
        _LOGGER.warning(
            "model call selection was not attached error=%s", type(error).__name__
        )


# {
#   責務: [_supports_session_journal: pipeline factoryが移行制御付きSession Journalを受け取れるか判定する]
#   処理: [各migration parameterがkeywordで受け取れるfactoryだけをJournal対応とみなし、同名のPOSITIONAL_ONLY parameterがあるfactoryは除外する]
#   引数: [pipeline_factory: RuntimeCompositionへ注入されたfactory]
#   戻り値: [bool: 新旧保存データの移行制御を安全に指定できる場合はTrue]
# }
def _supports_session_journal(pipeline_factory: Callable[..., Any]) -> bool:
    try:
        parameters = inspect.signature(pipeline_factory).parameters.values()
    except (TypeError, ValueError):
        return True
    parameters_by_name = {parameter.name: parameter for parameter in parameters}
    accepts_arbitrary_keywords = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters
    )
    required_migration_arguments = {
        "event_journal",
        "migrate_legacy",
        "migrate_runtime_log",
    }
    if any(
        parameter_name in parameters_by_name
        and parameters_by_name[parameter_name].kind == inspect.Parameter.POSITIONAL_ONLY
        for parameter_name in required_migration_arguments
    ):
        return False
    keyword_parameters = {
        parameter.name
        for parameter in parameters
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return accepts_arbitrary_keywords or required_migration_arguments.issubset(
        keyword_parameters
    )


# {
#   責務: [_accepted_pipeline_arguments: 注入されたpipeline factoryが宣言するkeywordだけを選ぶ]
#   処理: [**kwargs factoryには全argumentを渡し、明示signatureではPOSITIONAL_ONLY以外の宣言parameterだけを渡す]
#   引数: [pipeline_factory: RuntimeCompositionへ注入されたfactory, arguments: Session設定から組み立てたkeyword値]
#   戻り値: [dict[str, Any]: factoryが受け取れるkeyword]
# }
def _accepted_pipeline_arguments(
    pipeline_factory: Callable[..., Any],
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    try:
        parameters = inspect.signature(pipeline_factory).parameters
    except (TypeError, ValueError):
        return dict(arguments)
    if any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    ):
        return dict(arguments)
    return {
        name: value
        for name, value in arguments.items()
        if name in parameters
        and parameters[name].kind != inspect.Parameter.POSITIONAL_ONLY
    }


# {
#   責務: [_declares_parameter: pipeline factoryが指定名のkeywordを明示的に宣言しているか判定する]
#   処理: [**kwargsでは真にせず、POSITIONAL_ONLY以外の宣言parameterだけを見る(未知keywordを黙って渡さない)]
#   引数: [pipeline_factory: 注入されたfactory, name: 確認するparameter名]
#   戻り値: [bool: 明示的に受け取れる場合だけTrue]
# }
def _declares_parameter(pipeline_factory: Callable[..., Any], name: str) -> bool:
    try:
        parameters = inspect.signature(pipeline_factory).parameters
    except (TypeError, ValueError):
        return False
    declared = parameters.get(name)
    return declared is not None and declared.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    )


# {
#   責務: [_runtime_log_migration_paths: RuntimeLog JSONL sourceごとの移行markerとlockを決める]
#   処理: [RuntimeLog.pathに固有のsidecar名を作り、異なるgame directoryでも同じlog sourceを一度だけ移行する]
#   引数: [runtime_log: 旧JSONL sourceを所有するapplication logger]
#   戻り値: [tuple[Path, Path]: source別migration markerとinterprocess lock]
# }
def _runtime_log_migration_paths(runtime_log: RuntimeLog) -> tuple[Path, Path]:
    source_path = runtime_log.path.resolve()
    marker = source_path.with_name(
        source_path.name + ".session-event-migration-v1.complete"
    )
    return marker, marker.with_suffix(".lock")


# {
#   責務: [_recover_interrupted_migration: 前回processが完了markerを公開する前に停止したmigrationを破棄する]
#   処理: [pending record自身のfactory完了記録、または旧形式pendingに対応するgame history markerだけを完了証拠として扱い、共有RuntimeLog markerだけではpartial databaseを確定しない]
#   引数: [pending_path: migration中にatomic作成するjournal名とsource情報, session_events_directory: session journalを所有するdirectory]
#   戻り値: []
#   エラー: [ValueErrorまたはOSError: pending recordが不正かmigration artifactを破棄できない場合]
# }
def _recover_interrupted_migration(
    pending_path: Path,
    session_events_directory: Path,
) -> None:
    if not pending_path.exists():
        return
    pending = json.loads(pending_path.read_text(encoding="utf-8"))
    journal_name = pending.get("journal_name")
    if (
        not isinstance(journal_name, str)
        or Path(journal_name).name != journal_name
        or not journal_name.endswith(".sqlite3")
    ):
        raise ValueError(
            f"Invalid interrupted migration journal name in {pending_path}"
        )
    game_history_marker = session_events_directory / "legacy_migration_v1.complete"
    runtime_source = pending.get("runtime_log_source")
    runtime_marker: Path | None = None
    if isinstance(runtime_source, str):
        source_path = Path(runtime_source)
        if source_path.is_absolute():
            runtime_marker = source_path.with_name(
                source_path.name + ".session-event-migration-v1.complete"
            )
    marker_paths: list[Path] = []
    if pending.get("game_history") is True:
        marker_paths.append(game_history_marker)
    if pending.get("runtime_log") is True and runtime_marker is not None:
        marker_paths.append(runtime_marker)
    factory_completed = pending.get("factory_completed") is True
    legacy_game_history_completed = (
        pending.get("factory_completed") is None
        and pending.get("game_history") is True
        and game_history_marker.exists()
    )
    if factory_completed or legacy_game_history_completed:
        for marker in marker_paths:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch(exist_ok=True)
        pending_path.unlink()
        return
    _remove_partial_journal_files(session_events_directory / journal_name)
    for marker_path in marker_paths:
        marker_path.unlink(missing_ok=True)
    pending_path.unlink()


# {
#   責務: [_remove_partial_journal_files: 初期化に失敗したSession専用SQLite databaseとsidecarを削除する]
#   処理: [呼出元が今回生成したdatabase pathに対応するSQLite本体・journal・WAL・SHM entryだけをunlinkする]
#   引数: [database_path: 初期化失敗Sessionが所有する新規SQLite database path]
#   戻り値: []
#   エラー: [OSError: 失敗Sessionのdatabase artifactを削除できない場合]
# }
def _remove_partial_journal_files(database_path: Path) -> None:
    for artifact_path in (
        database_path,
        Path(f"{database_path}-journal"),
        Path(f"{database_path}-wal"),
        Path(f"{database_path}-shm"),
    ):
        artifact_path.unlink(missing_ok=True)


# {
#   責務: [SessionRetentionConfig: Sessionごとの Artifact 保持(GC)の有効化・容量policy・trigger・Experience参照元を保持する]
#   フィールド: [enabled: Falseならadapterを作らずどの経路もcollectを呼ばない, policy: 容量とTTL。Noneなら保守的な既定値(soft 1GiB/hard 2GiB・TTLはdata inventoryの型別既定),
#     trigger: GCの起動条件と作業上限, experience_paths: 参照を持つExperience JSONL（writer契約を守るものだけを設定する。既定は空）]
# }
@dataclass(frozen=True)
class SessionRetentionConfig:
    enabled: bool = True
    policy: RetentionPolicy | None = None
    trigger: RetentionTriggerPolicy = field(default_factory=RetentionTriggerPolicy)
    experience_paths: tuple[Path, ...] = ()


# OCR手法寄与の宣言値の表の版。実測ではなく設定のweightだけを根拠にする
DECLARED_OCR_TABLE_VERSION = "ocr-declared-v1"


# {
#   "責務": {"declared_table_from_ocr_configs": "OCR提供元設定のweightから、手法寄与の記録用の宣言値の表を作る"},
#   "処理": ["有効な設定だけを対象にする", "(提供元, モデル, 前処理)ごとに1件の宣言値(weight)を持つプロファイルを作る", "weightが範囲外・型不正、同じ組の重複、有効な設定が0件、識別子にできない名前、上限超過の時は表を作らずNoneを返す"],
#   "引数": {"configs": "OcrProviderConfigの列"},
#   "戻り値": {"MethodReliabilityTable | None": "宣言値の表。作れない構成ではNone（アダプターを有効にしない）"}
# }
def declared_table_from_ocr_configs(
    configs: Sequence[OcrProviderConfig],
) -> MethodReliabilityTable | None:
    profiles: list[MethodReliabilityProfile] = []
    seen: set[Any] = set()
    try:
        for config in configs:
            if not config.enabled:
                continue
            weight = config.weight
            if type(weight) not in (int, float) or not 0 <= weight <= 1:
                return None
            provider = config.provider
            key = ocr_method_key(provider.name, provider.model, provider.preprocessing)
            if key in seen:
                return None
            seen.add(key)
            profiles.append(
                MethodReliabilityProfile(key, TaskCategory.TEXT, float(weight))
            )
        if not profiles:
            return None
        return MethodReliabilityTable(DECLARED_OCR_TABLE_VERSION, tuple(profiles))
    except (ValueError, TypeError, AttributeError):
        # 識別子にできない名前や上限超過は、表を作らない（有効化しない）側へ倒す
        return None


@dataclass(frozen=True)
# {
#   "責務": {"SessionRuntimeConfiguration": "セッション開始時に確定するProvider・保存先・入力対象の設定を保持する。"},
#   "フィールド": {
#     "provider_name/model/endpoint": "判断Provider設定", "game_directory": "sessionデータ保存先", "dry_run": "実入力を禁止する設定",
#     "window_handle/window_process_id/input_mode": "入力対象と入力方式",
#     "runtime_mode/knowledge_scope/learning_identity/adaptation_budget": "bounded学習の構成",
#     "evaluation_profile/evaluation_goal_id/evaluation_predictions": "信頼済みhostが注入する6軸の方針と数値仮説",
#     "evaluation_expose_to_models": "評価要約の明示送信許可", "retention": "Session ArtifactのGC設定",
#     "prior_holder": "任意のマクロ判断prior保持器。省略時は反映しない", "binding_source": "観測から現在のMacroBindingを返す任意の関数"
#   }
# }
class SessionRuntimeConfiguration:
    provider_name: str
    model: str
    endpoint: str
    game_directory: Path
    dry_run: bool
    window_handle: int | None
    input_mode: str
    window_process_id: int | None
    runtime_mode: RuntimeModeConfig = field(default_factory=RuntimeModeConfig)
    knowledge_scope: KnowledgeScope | None = None
    learning_identity: LearningIdentityPolicy | None = None
    adaptation_budget: LightAdaptationBudget | None = None
    evaluation_profile: EvaluationProfile | None = None
    evaluation_goal_id: str = "unresolved"
    evaluation_predictions: EvaluationPredictionBatch | None = None
    evaluation_expose_to_models: bool = False
    retention: SessionRetentionConfig = field(default_factory=SessionRetentionConfig)
    prior_holder: PriorHolder | None = None
    binding_source: Callable[[ScreenObservation], MacroBinding | None] | None = None


# {
#   責務: [_default_retention_policy: Experience用途の保守的な既定のRetentionPolicyを作る]
#   処理: [soft 1GiB・hard 2GiB・TTLなしを基本に、型別TTLをdata inventory(#224)から渡す]
#   引数: [なし]
#   戻り値: [RetentionPolicy: 既定policy]
# }
def _default_retention_policy() -> RetentionPolicy:
    return RetentionPolicy(
        soft_budget_bytes=1024**3,
        hard_limit_bytes=2 * 1024**3,
        default_ttl_ms=None,
        ttl_ms_by_type=load_data_inventory().ttl_ms_by_artifact_type(),
    )


# {
#   責務: [_journal_trace: retention.gc/v1 eventをSession Journalへ記録するTrace受信関数を作る]
#   処理: [payloadだけを持つ(artifact_refsなし)eventをappendする。失敗は呼出側(adapter)がstatsに数える]
#   引数: [journal: 記録先のSession Journal]
#   戻り値: [Callable: RetentionTraceEventを受けてJournalへ記録する関数]
# }
def _journal_trace(journal: EventJournal) -> Callable[[RetentionTraceEvent], None]:
    def record(event: RetentionTraceEvent) -> None:
        payload = event.to_payload()
        journal.append(
            "retention.gc/v1", status=str(payload["outcome"]), payload=payload
        )

    return record


# {
#   責務: [_create_retention_adapter: Session専用rootのCollector・Admission・参照provider・adapterを、ディスクへ書かずに組み立てる]
#   処理: [rootをgame_directory/session_artifacts/<session_id>に決め、Journal参照sourceと設定されたExperience参照源を合成し、
#     adapterを作ってJournalのreference guardに接続する]
#   引数: [configuration: Session設定, session_id: このSessionのID, journal: Session Journal]
#   戻り値: [RuntimeRetentionAdapter | None: 無効設定ならNone]
#   エラー: [ValueError/RetentionPolicyError: 構成不正(Session開始を失敗させる)]
# }
def _create_retention_adapter(
    configuration: SessionRuntimeConfiguration,
    session_id: str,
    journal: EventJournal,
) -> RuntimeRetentionAdapter | None:
    retention = configuration.retention
    if not retention.enabled:
        return None
    policy = (
        retention.policy
        if retention.policy is not None
        else _default_retention_policy()
    )
    root = configuration.game_directory / "session_artifacts" / session_id
    collector = RetentionCollector(FileSystemArtifactStore(root), policy)
    admission = ArtifactAdmissionCoordinator(collector)
    pins = PinnedReferenceSource()
    sources: list[ReferenceSource] = [
        JournalReferenceSource(
            journal, batch_limit=retention.trigger.journal_batch_limit
        )
    ]
    names: set[str] = set()
    for experience_path in retention.experience_paths:
        if experience_path.name in names:
            raise ValueError("experience_paths must have unique file names")
        names.add(experience_path.name)
        sources.append(ExperienceReferenceSource(experience_path.name, experience_path))
    provider = CompositeReferenceProvider(session_id, sources, pins=pins)
    adapter = RuntimeRetentionAdapter(
        collector,
        admission,
        provider,
        retention.trigger,
        session_id=session_id,
        trace=_journal_trace(journal),
        pins=pins,
    )
    journal.set_reference_guard(adapter.assert_recording)
    return adapter


# {
#   責務: [ManagedSessionRuntime: GameSessionControllerが1Session中に共有するpipelineとproviderの寿命を管理する]
#   フィールド: [pipeline: 判断・実行のsession runtime, _provider: pipelineとloop評価が共有するprovider,
#     resources: Session内resourceのlease Registry(closeの先頭で閉じる), _run_control: 世代(rearm_token)の正本, outcome_fallback: 評価を持たないProvider向けの評価関数]
# }
class ManagedSessionRuntime:
    # {
    #   責務: [__init__: Session Controllerが所有するPipelineとProviderを関連付ける]
    #   処理: [shutdown成功状態を個別に初期化し、失敗したresourceだけを再試行可能にする]
    #   引数: [pipeline: session中に再利用する判断・実行pipeline, provider: pipelineへ注入したsession scoped provider,
    #     adaptation: light適応worker, resources: 共有するRegistry(省略時は内部生成), run_control: 世代同期元(省略可),
    #     retention/retention_journal: Session ArtifactのGC adapterとその参照元Journal(省略時はGCしない)]
    #   戻り値: []
    # }
    def __init__(
        self,
        pipeline: DecisionPipeline,
        provider: Any,
        adaptation: SessionLightAdaptation | None = None,
        *,
        resources: SessionResourceRegistry | None = None,
        run_control: RunController | None = None,
        retention: RuntimeRetentionAdapter | None = None,
        retention_journal: EventJournal | None = None,
    ) -> None:
        self.retention = retention
        self._retention_journal = retention_journal
        self._retention_closed = retention is None
        self.retention_close_result: (
            RuntimeRetentionReport | SkippedRetention | None
        ) = None
        # 世代の正本はRunController.rearm_token。それを持たない旧テスト用controllerでは同期しない
        if not isinstance(getattr(run_control, "rearm_token", None), int):
            run_control = None
        self._run_control = run_control
        self._step_lock = threading.Lock()
        self._step_count = 0
        self.resources = (
            resources
            if resources is not None
            else SessionResourceRegistry(
                uuid4().hex,
                trace_sink=PipelineResourceTrace(pipeline),
                initial_generation=run_control.rearm_token
                if run_control is not None
                else 0,
            )
        )
        self.pipeline = pipeline
        self._provider = provider
        self.outcome_fallback: Callable[..., OutcomeAssessment] | None = None
        self._pipeline_closed = False
        self._provider_closed = False
        self.adaptation = adaptation
        self.orchestrator = DecisionOrchestrator(pipeline)
        self._adaptation_closed = adaptation is None

    # {
    #   責務: [run: session pipelineの判断処理を実行する]
    #   処理: [引数を同じsession pipelineへ渡す]
    #   引数: [arguments: DecisionPipeline.runが受け取る実行設定]
    #   戻り値: [ActionDecision: session providerが選んだ操作]
    # }
    def run(self, **arguments: Any) -> ActionDecision | DecisionDisposition:
        token = self.adaptation.begin_step() if self.adaptation is not None else None
        try:
            with self._step_scope():
                result = self.orchestrator.run(**arguments)
            if isinstance(result, ExecutionResult):
                raise RuntimeError("decision-only orchestration returned an execution")
            return result
        finally:
            if token is not None and self.adaptation is not None:
                self.adaptation.finish_step(token)

    # {
    #   責務: [run_and_execute: session pipelineで判断と安全検証付き実行を行う]
    #   処理: [引数を同じsession pipelineへ渡し、pipelineが管理する結果を返す]
    #   引数: [arguments: DecisionPipeline.run_and_executeが受け取る実行設定]
    #   戻り値: [ExecutionResultまたはDecisionDisposition: 実操作結果または無入力停止]
    # }
    def run_and_execute(
        self, **arguments: Any
    ) -> ExecutionResult | DecisionDisposition:
        token = self.adaptation.begin_step() if self.adaptation is not None else None
        try:
            with self._step_scope():
                result = self.orchestrator.run(execute=True, **arguments)
            if isinstance(result, ActionDecision):
                raise RuntimeError(
                    "execution orchestration returned an unexecuted selection"
                )
            return result
        finally:
            if token is not None and self.adaptation is not None:
                self.adaptation.finish_step(token)

    # {
    #   責務: [_step_scope: 世代をrearm_tokenへ同期し、1 stepをtask_scopeで包む]
    #   処理: [rearm_tokenがRegistryの世代より大きければadvance_generationで旧世代資源を解放する]
    #   引数: []
    #   戻り値: [ContextManager: step終了時にTASK資源を解放する]
    #   エラー: [ResourceLifecycleError: Registryが閉じている場合]
    # }
    def _step_scope(self) -> Any:
        if self._run_control is not None:
            token = self._run_control.rearm_token
            if token > self.resources.current_generation:
                try:
                    self.resources.advance_generation(token)
                except ResourceLifecycleError as exc:
                    # 並行stepが先に同じ世代へ進めた場合は正常(他のcodeは閉鎖等の異常として伝播)
                    if exc.code != "stale_generation":
                        raise
        with self._step_lock:
            self._step_count += 1
            task_id = f"step-{self._step_count}"
        return self.resources.task_scope(task_id)

    # {
    #   責務: [load_execution_history: Pipelineが提供するSession実行履歴を返し、旧factoryにmetrics APIがなければ空履歴を返す]
    #   引数: [なし]
    #   戻り値: [list[ExecutionResult]: Pipelineが提供する履歴、または旧factory互換の空一覧]
    # }
    def load_execution_history(self) -> list[ExecutionResult]:
        load_history = getattr(self.pipeline, "load_execution_history", None)
        if not callable(load_history):
            return []
        return load_history()

    # {
    #   責務: [complete_execution_observation: Sessionのpost-action観測をPipelineの実行受領記録へ結び付ける]
    #   処理: [対応するPipelineにだけ転送し、legacy runtimeでは操作しない]
    #   引数: [observation: 取得済みpost-action画面, expected_rearm_token: 観測対象の実行世代]
    #   戻り値: [object: Pipelineが公開したOutcome、または非対応時None]
    # }
    def complete_execution_observation(
        self,
        observation: ScreenObservation,
        *,
        expected_rearm_token: int,
        verified_effect: VerifiedActionEffect | None = None,
    ) -> object:
        complete = getattr(self.pipeline, "complete_execution_observation", None)
        result = (
            complete(observation, expected_rearm_token=expected_rearm_token)
            if callable(complete)
            else None
        )
        if self.adaptation is not None and isinstance(result, ExecutionObservation):
            self.adaptation.observe_execution(result, verified_effect)
        return result

    # {
    #   "責務": "session Providerを再利用して現在画面の終局状態を評価する。",
    #   "処理": ["Providerへ現在と直前のObservationを渡し、評価を持たなければ代替の評価関数を使う", "終局かどうかをlight適応側へ通知する"],
    #   "引数": {"observation": "現在画面", "previous": "session内の直前画面"},
    #   "戻り値": {"OutcomeAssessment": "success/failure/ongoing状態と根拠"}
    # }
    def assess_outcome(
        self,
        observation: ScreenObservation,
        previous: ScreenObservation | None,
    ) -> OutcomeAssessment:
        assess = getattr(self._provider, "assess_outcome", None)
        if assess is None and self.outcome_fallback is not None:
            fallback = self.outcome_fallback

            def assess(current: Any, _previous: Any) -> OutcomeAssessment:
                return fallback(current)

        if assess is None:
            raise RuntimeError("Session provider does not support outcome assessment")
        assessment = assess(observation, previous)
        if self.adaptation is not None:
            self.adaptation.notify_terminal(assessment.status in ("success", "failure"))
        return assessment

    # {
    #   責務: [_close_retention: Journalが開いている間に、保持policyの最終GCを1回行う]
    #   処理: [Journalをflushしてからadapterのclose_sessionを呼ぶ。skipやpressureでも失敗にせず、結果はretention_close_resultへ残す]
    #   引数: [errors: closeの失敗を集める一覧(flush失敗だけを加える)]
    #   戻り値: []
    # }
    def _close_retention(self, errors: list[Exception]) -> None:
        if self._retention_closed or self.retention is None:
            return
        self._retention_closed = True
        if self._retention_journal is not None:
            try:
                self._retention_journal.flush()
            except Exception as exc:
                errors.append(exc)
        try:
            self.retention_close_result = self.retention.close_session()
        except Exception as exc:
            errors.append(exc)

    # {
    #   責務: [close: session終了時にPipelineとProviderのresourceを解放する]
    #   処理: [最初にResource Registryを閉じ、実入力executorを止め、Provider終了失敗を記録した後でJournalを閉じ、失敗resourceを再試行可能にする]
    #   引数: []
    #   戻り値: []
    #   エラー: [RuntimeError: いずれかのresource解放に失敗した場合]
    # }
    def close(self) -> None:
        errors: list[Exception] = []
        # Registryはjournalが開いている間(先頭)で閉じる。失敗しても後続のcloseは中断しない
        try:
            report = self.resources.close_session()
            if report.failed or report.deferred or report.truncated:
                errors.append(
                    RuntimeError(
                        "resource cleanup incomplete: "
                        f"failed={report.failed} deferred={report.deferred} truncated={report.truncated}"
                    )
                )
        except Exception as exc:
            errors.append(exc)
        if not self._adaptation_closed and self.adaptation is not None:
            try:
                self.adaptation.close()
                self._adaptation_closed = True
            except Exception as exc:
                errors.append(exc)
        close_execution_resources = getattr(
            self.pipeline, "close_execution_resources", None
        )
        close_event_journal = getattr(self.pipeline, "close_event_journal", None)
        staged_pipeline_cleanup = callable(close_execution_resources) and callable(
            close_event_journal
        )
        if not staged_pipeline_cleanup:
            # 段階closeを持たないpipelineはclose()でJournalも閉じるため、その前に最終GCを行う
            self._close_retention(errors)
        execution_resources_closed = True
        if not self._pipeline_closed and staged_pipeline_cleanup:
            try:
                close_execution_resources()
            except Exception as exc:
                errors.append(exc)
                execution_resources_closed = False
        elif not self._pipeline_closed:
            try:
                self.pipeline.close()
                self._pipeline_closed = True
            except Exception as exc:
                errors.append(exc)
        if not self._provider_closed:
            try:
                _close_provider(self._provider)
                self._provider_closed = True
            except Exception as exc:
                errors.append(exc)
                record_failure = getattr(self.pipeline, "record_shutdown_failure", None)
                if callable(record_failure):
                    try:
                        record_failure("provider", exc)
                    except Exception as logging_error:
                        errors.append(logging_error)
        if staged_pipeline_cleanup:
            # provider終了の記録まで書き終えた後、Journalを閉じる前に最終GCを行う
            self._close_retention(errors)
        if not self._pipeline_closed and staged_pipeline_cleanup:
            try:
                close_event_journal()
                self._pipeline_closed = execution_resources_closed
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise RuntimeError(
                "Session runtime cleanup failed: " + "; ".join(map(str, errors))
            ) from errors[0]


# {
#   責務: [RuntimeComposition: GUI設定をProvider・Evaluator・Pipeline実装へ組み立てるcomposition root]
#   フィールド: [provider_catalog: 判断Providerの登録と選択, _pipeline_factory: session pipeline生成経路, action_evaluator/outcome_evaluator: application共有評価器]
# }
class RuntimeComposition:
    # {
    #   責務: [__init__: Provider・Pipeline・Evaluatorのcomposition pointを構成する]
    #   処理: [登録catalogか注入されたfactoryから登録を作り、評価器を一度だけ生成する]
    #   引数: [provider_factories: Provider名別の生成関数, provider_catalog: 登録catalog（factoriesと併用不可）, pipeline_factory: Pipeline生成関数, action_evaluator_factory/outcome_evaluator_factory: 評価器生成関数]
    #   戻り値: []
    # }
    def __init__(
        self,
        *,
        provider_factories: Mapping[str, Callable[[str, str], Any]] | None = None,
        pipeline_factory: Callable[..., DecisionPipeline] = DecisionPipeline,
        action_evaluator_factory: Callable[[], ActionEvaluator] = ActionEvaluator,
        outcome_evaluator_factory: Callable[[], OutcomeEvaluator] = OutcomeEvaluator,
        provider_catalog: DecisionProviderCatalog | None = None,
    ) -> None:
        if provider_factories is not None:
            if provider_catalog is not None:
                raise ValueError("provider_factories and provider_catalog conflict")
            provider_catalog = catalog_from_factories(provider_factories)
        self.provider_catalog = provider_catalog or default_catalog()
        self._pipeline_factory = pipeline_factory
        self.action_evaluator = action_evaluator_factory()
        self.outcome_evaluator = outcome_evaluator_factory()

    # {
    #   責務: [create_session_runtime: 1 Session用のProviderとPipelineを生成して所有関係を返す]
    #   処理: [catalogで判断Providerを解決して結果を記録し、factoryがJournal移行制御を受け取れる場合に限り専用Journalを生成し、factory完了をpendingに記録してからgame historyとRuntimeLogのmarkerを公開する]
    #   引数: [configuration: Session開始時の確定設定, source: session中に更新されるObservation source, controller: 停止世代を共有するcontroller, automated_cursor_position_callback: 実入力カーソル位置の通知先, runtime_log: active Sessionへruntime eventを記録するapplication logger]
    #   戻り値: [ManagedSessionRuntime: closeでPipelineとProviderを順序付き解放するsession runtime]
    #   エラー: [ValueError: Providerが未登録の場合, LookupError: 利用できるProviderがない場合, Exception: Pipeline初期化失敗]
    # }
    def create_session_runtime(
        self,
        configuration: SessionRuntimeConfiguration,
        *,
        source: ObservationSource,
        controller: RunController,
        automated_cursor_position_callback: Callable[
            [tuple[int, int] | None, bool], None
        ]
        | None = None,
        runtime_log: RuntimeLog | None = None,
    ) -> ManagedSessionRuntime:
        resolution = self.provider_catalog.resolve(
            configuration.provider_name, configuration.model, configuration.endpoint
        )
        provider = resolution.provider
        _attach_model_call_selection(provider, resolution, self.provider_catalog)
        session_id = uuid4().hex
        pipeline_arguments = {
            "evaluation_adapter": RuntimeEvaluationAdapter(
                configuration.evaluation_profile,
                scope=configuration.knowledge_scope,
                goal_id=configuration.evaluation_goal_id,
                predictions=configuration.evaluation_predictions,
                expose_to_models=configuration.evaluation_expose_to_models,
            ),
            "dry_run": configuration.dry_run,
            "window_handle": configuration.window_handle,
            "input_mode": configuration.input_mode,
            "window_process_id": configuration.window_process_id,
            "automated_cursor_position_callback": automated_cursor_position_callback,
            "runtime_log": runtime_log,
        }
        if not _supports_session_journal(self._pipeline_factory):
            pipeline_arguments = _accepted_pipeline_arguments(
                self._pipeline_factory,
                pipeline_arguments,
            )
            try:
                pipeline = self._pipeline_factory(
                    source,
                    configuration.game_directory,
                    provider,
                    controller,
                    **pipeline_arguments,
                )
            except Exception as initialization_error:
                try:
                    _close_provider(provider)
                except Exception as cleanup_error:
                    raise RuntimeError(
                        f"Pipeline initialization failed ({initialization_error}); "
                        f"provider cleanup also failed ({cleanup_error})"
                    ) from initialization_error
                raise
            return self._publish_runtime(
                _managed_session(pipeline, provider, configuration, controller),
                resolution,
                runtime_log,
            )

        session_events_directory = configuration.game_directory / "session_events"
        migration_marker = session_events_directory / "legacy_migration_v1.complete"
        migration_lock = migration_marker.with_suffix(".lock")
        runtime_log_marker: Path | None = None
        runtime_log_lock: Path | None = None
        accepts_runtime_log = "runtime_log" in _accepted_pipeline_arguments(
            self._pipeline_factory, {"runtime_log": None}
        )
        if runtime_log is not None and accepts_runtime_log:
            runtime_log_marker, runtime_log_lock = _runtime_log_migration_paths(
                runtime_log
            )
        pending_path = session_events_directory / "legacy_migration_v1.pending"
        event_journal: EventJournal | None = None
        retention_adapter: RuntimeRetentionAdapter | None = None
        journal_pipeline: Any | None = None
        pipeline_cleanup_attempted = False
        try:
            with ExitStack() as migration_locks:
                migration_locks.enter_context(_legacy_migration_lock(migration_lock))
                if runtime_log_lock is not None:
                    migration_locks.enter_context(
                        _legacy_migration_lock(runtime_log_lock)
                    )
                _recover_interrupted_migration(pending_path, session_events_directory)
                migrate_legacy = not migration_marker.exists()
                migrate_runtime_log = (
                    runtime_log is not None
                    and runtime_log_marker is not None
                    and not runtime_log_marker.exists()
                )
                session_journal_path = (
                    session_events_directory / f"{session_id}.sqlite3"
                )
                newly_created_markers: list[Path] = []
                pending_write_created = migrate_legacy or migrate_runtime_log
                pending_record = {
                    "journal_name": session_journal_path.name,
                    "game_history": migrate_legacy,
                    "runtime_log": migrate_runtime_log,
                    "runtime_log_source": (
                        str(runtime_log.path.resolve())
                        if migrate_runtime_log and runtime_log is not None
                        else None
                    ),
                    "factory_completed": False,
                }
                try:
                    if pending_write_created:
                        staged_pending = stage_json_write(
                            pending_path,
                            pending_record,
                        )
                        try:
                            staged_pending.publish()
                        finally:
                            staged_pending.discard()
                    event_journal = EventJournal(
                        session_journal_path, session_id=session_id
                    )
                    retention_adapter = _create_retention_adapter(
                        configuration, session_id, event_journal
                    )
                    journal_pipeline_arguments = {
                        **pipeline_arguments,
                        "event_journal": event_journal,
                        "migrate_legacy": migrate_legacy,
                        "migrate_runtime_log": migrate_runtime_log,
                    }
                    if _declares_parameter(self._pipeline_factory, "retention_adapter"):
                        journal_pipeline_arguments["retention_adapter"] = (
                            retention_adapter
                        )
                    journal_pipeline = self._pipeline_factory(
                        source,
                        configuration.game_directory,
                        provider,
                        controller,
                        **_accepted_pipeline_arguments(
                            self._pipeline_factory,
                            journal_pipeline_arguments,
                        ),
                    )
                    if journal_pipeline is None:
                        raise RuntimeError(
                            "Journal-aware pipeline factory returned no Session runtime"
                        )
                    if pending_write_created:
                        pending_record["factory_completed"] = True
                        staged_pending = stage_json_write(pending_path, pending_record)
                        try:
                            staged_pending.publish()
                        finally:
                            staged_pending.discard()
                    if migrate_legacy:
                        migration_marker.parent.mkdir(parents=True, exist_ok=True)
                        migration_marker.touch(exist_ok=True)
                        newly_created_markers.append(migration_marker)
                    if migrate_runtime_log and runtime_log_marker is not None:
                        runtime_log_marker.parent.mkdir(parents=True, exist_ok=True)
                        runtime_log_marker.touch(exist_ok=True)
                        newly_created_markers.append(runtime_log_marker)
                    if pending_write_created:
                        pending_path.unlink(missing_ok=True)
                except Exception as initialization_error:
                    pipeline_cleanup_attempted = True
                    cleanup_errors: list[Exception] = []
                    if journal_pipeline is not None:
                        try:
                            journal_pipeline.close()
                        except Exception as cleanup_error:
                            cleanup_errors.append(cleanup_error)
                    if event_journal is not None:
                        try:
                            event_journal.close()
                        except Exception as cleanup_error:
                            cleanup_errors.append(cleanup_error)
                    for created_marker in newly_created_markers:
                        try:
                            created_marker.unlink(missing_ok=True)
                        except Exception as cleanup_error:
                            cleanup_errors.append(cleanup_error)
                    try:
                        _remove_partial_journal_files(session_journal_path)
                    except Exception as cleanup_error:
                        cleanup_errors.append(cleanup_error)
                    if cleanup_errors:
                        raise RuntimeError(
                            f"Session pipeline initialization failed ({initialization_error}); "
                            "cleanup also failed ("
                            + "; ".join(map(str, cleanup_errors))
                            + ")"
                        ) from initialization_error
                    pending_path.unlink(missing_ok=True)
                    raise
        except Exception as initialization_error:
            cleanup_errors: list[Exception] = []
            if not pipeline_cleanup_attempted:
                if journal_pipeline is not None:
                    try:
                        journal_pipeline.close()
                    except Exception as cleanup_error:
                        cleanup_errors.append(cleanup_error)
                if event_journal is not None:
                    try:
                        event_journal.close()
                    except Exception as cleanup_error:
                        cleanup_errors.append(cleanup_error)
            try:
                _close_provider(provider)
            except Exception as provider_cleanup_error:
                cleanup_errors.append(provider_cleanup_error)
            if cleanup_errors:
                raise RuntimeError(
                    f"Session setup failed ({initialization_error}); "
                    "resource cleanup also failed ("
                    + "; ".join(map(str, cleanup_errors))
                    + ")"
                ) from initialization_error
            raise
        return self._publish_runtime(
            _managed_session(
                journal_pipeline,
                provider,
                configuration,
                controller,
                retention=retention_adapter,
                retention_journal=event_journal,
            ),
            resolution,
            runtime_log,
        )

    # {
    #   "責務": "Journal接続後のSessionへ選択結果と評価の代替を反映する。",
    #   "処理": ["ローカル評価器を代替として渡す", "選択結果をRuntimeLogへ記録する"],
    #   "引数": {"runtime": "生成済みSession", "resolution": "Providerの選択結果", "runtime_log": "記録先"},
    #   "戻り値": {"ManagedSessionRuntime": "同じSession"}
    # }
    def _publish_runtime(
        self,
        runtime: ManagedSessionRuntime,
        resolution: ProviderResolution,
        runtime_log: RuntimeLog | None,
    ) -> ManagedSessionRuntime:
        runtime.outcome_fallback = self.outcome_evaluator.assess
        record_resolution(runtime_log, resolution)
        return runtime

    # {
    #   責務: [assess_outcome: 指定Providerまたはローカルfallbackで画面状態を評価する]
    #   処理: [outcome評価を宣言したProviderは評価後に解放し、ほかは共有OutcomeEvaluatorを使う]
    #   引数: [provider_name/model/endpoint: 評価Provider設定, observation: 現在画面, previous: 直前画面]
    #   戻り値: [OutcomeAssessment: success/failure/ongoing状態と根拠]
    #   エラー: [Provider接続・評価に失敗した場合は呼び出し元へ送出]
    # }
    def assess_outcome(
        self,
        provider_name: str,
        model: str,
        endpoint: str,
        observation: ScreenObservation,
        previous: ScreenObservation | None,
    ) -> OutcomeAssessment:
        if not self.provider_catalog.supports(provider_name, OUTCOME_CAPABILITY):
            return self.outcome_evaluator.assess(observation)
        provider = self.provider_catalog.resolve(
            provider_name, model, endpoint, capability=OUTCOME_CAPABILITY
        ).provider
        try:
            return provider.assess_outcome(observation, previous)
        finally:
            _close_provider(provider)

    # {
    #   責務: [assess_locally: 共有OutcomeEvaluatorで画面状態を評価する]
    #   処理: [OCR textのterminal keywordをローカル規則で調べる]
    #   引数: [observation: 評価対象の画面観測]
    #   戻り値: [OutcomeAssessment: success/failure/ongoing状態と根拠]
    # }
    def assess_locally(self, observation: ScreenObservation) -> OutcomeAssessment:
        return self.outcome_evaluator.assess(observation)

    # {
    #   責務: [explain_actions: 共有ActionEvaluatorで候補の許可・拒否理由を返す]
    #   処理: [同じevaluator instanceへ現在の画面と候補を渡す]
    #   引数: [observation: 候補座標の検証に使う画面, candidates: 検査する操作候補]
    #   戻り値: [list[dict[str, object]]: 候補ごとのaccepted状態と理由]
    # }
    def explain_actions(
        self,
        observation: ScreenObservation,
        candidates: list[ActionCandidate],
    ) -> list[dict[str, object]]:
        return self.action_evaluator.explain(observation, candidates)

    # {
    #   責務: [list_models: 指定Ollama endpointから利用可能なモデル名を取得する]
    #   処理: [OllamaProviderのmodel catalog APIへendpointを渡す]
    #   引数: [endpoint: Ollama HTTP endpoint]
    #   戻り値: [list[str]: endpointが返したmodel名]
    #   エラー: [RuntimeError: endpointへ接続できないか応答形式を解釈できない場合]
    # }
    @staticmethod
    def list_models(endpoint: str) -> list[str]:
        return OllamaProvider.list_models(endpoint)


# {
#   "責務": "本番Pipelineにだけ既定のlight Mode/workerの寿命を接続する。",
#   "処理": ["custom legacy factory互換を維持する", "prior保持器と結び付けの取得元をlight適応へ渡す", "初期化失敗時はPipeline/Providerを解放する"],
#   "引数": {"pipeline/provider": "構築済みSession部品", "configuration": "確定設定", "controller": "Session停止世代", "retention/retention_journal": "Session ArtifactのGC adapterと参照元Journal（省略可）"},
#   "戻り値": {"ManagedSessionRuntime": "一つのModeとworkerを所有するruntime"},
#   "エラー": {"Exception": "初期化失敗。解放を試みて元の例外を伝える"}
# }
def _managed_session(
    pipeline: DecisionPipeline,
    provider: Any,
    configuration: SessionRuntimeConfiguration,
    controller: RunController,
    *,
    retention: RuntimeRetentionAdapter | None = None,
    retention_journal: EventJournal | None = None,
) -> ManagedSessionRuntime:
    adaptation = None
    try:
        if isinstance(pipeline, DecisionPipeline):
            adaptation = SessionLightAdaptation(
                pipeline,
                configuration.game_directory / "light_adaptation",
                controller,
                config=configuration.runtime_mode,
                scope=configuration.knowledge_scope,
                identity=configuration.learning_identity,
                budget=configuration.adaptation_budget,
                prior_holder=configuration.prior_holder,
                binding_source=configuration.binding_source,
            )
        return ManagedSessionRuntime(
            pipeline,
            provider,
            adaptation,
            run_control=controller,
            retention=retention,
            retention_journal=retention_journal,
        )
    except Exception:
        try:
            pipeline.close()
        finally:
            _close_provider(provider)
        raise
