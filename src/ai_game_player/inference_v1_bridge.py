"""Provider API v1と#525の判断契約を、InferenceTask v2へ変換する（Issue #447・#524）。

設計: doc/design/issue-447-inference-task-v2.md
変換できない情報は、切り詰めも補完もせず拒否する。通信・保存・時計には触れない。
v1の契約（schemas/inference_provider/v1）と#525・#522の型は変更しない。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_ID_LENGTH,
    MAX_TEXT_LENGTH,
    CandidateDecisionRequest,
    CandidateDecisionResult,
    DecisionCapability,
    DecisionContractError,
    _check_known_keys,
    _require_bool,
    _require_number,
    _require_text,
)
from ai_game_player.inference_result_v2 import (
    MAX_MODEL_LENGTH,
    DecisionResult,
    InferenceResult,
    ResultMeta,
    validate_result_v2,
)
from ai_game_player.inference_task_v2 import (
    InferenceTaskRequest,
    InputItem,
    InputKind,
    OutputKind,
    PrivacyClass,
    Provenance,
    TaskKind,
    check_structured_size,
    normalize_json,
    require_int,
    require_mapping,
    thaw_json,
)

# v1の版の識別子。
SCHEMA_V1_REQUEST = "kadoka.inference.request/1"
SCHEMA_V1_RESPONSE = "kadoka.inference.response/1"
# 変換した要求・結果の出所に書く文字列。
V1_SOURCE = "inference_provider/v1"
# 戦略priorの参照IDを入れる拡張の鍵。
EXT_STRATEGIC_PRIOR = "kadoka.strategic_prior_id"
# v1の機微の印を保つ拡張の鍵。user_privateだけでは機微の有無を区別できないため。
EXT_SENSITIVE = "kadoka.v1_sensitive_data_present"
# v1のschemaが求めるdate-time（RFC 3339）の形。時差は必須。
_DATE_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})"
)
# v1だけが持つ上限。
_V1_MAX_PROVIDER_LENGTH = 64
_V1_MAX_MODEL_ID_LENGTH = 256
_V1_MAX_OUTPUT_TOKENS = 65536
_V1_MAX_STOP = 32
_V1_MAX_STOP_LENGTH = 256
_V1_DATA_CLASSES = frozenset(
    {
        "decision_context",
        "ocr_text",
        "cropped_image",
        "raw_frame",
        "history",
        "trace",
        "ui_metadata",
        "model_output",
    }
)
# 例外の説明に含めてよいv1のエラーコード（message本文は含めない）。
_V1_ERROR_CODES = frozenset(
    {
        "invalid_request",
        "unsupported_protocol",
        "unsupported_operation",
        "model_unavailable",
        "schema_violation",
        "deadline_exceeded",
        "rate_limited",
        "auth_failed",
        "provider_unavailable",
        "provider_error",
        "cancelled",
    }
)
# 失敗状態ごとの拒否コード。
_V1_FAILURE_CODES = {
    "error": "provider_error",
    "timeout": "deadline_exceeded",
    "cancelled": "provider_cancelled",
}
# 判断のtask kindと#525の判断の種類の1対1の対応。
_DECISION_KINDS = {
    TaskKind.CANDIDATE_DECISION: DecisionCapability.CANDIDATE_CHOICE,
    TaskKind.SCORE_CANDIDATES: DecisionCapability.SCORE,
    TaskKind.BINARY_GATE: DecisionCapability.BINARY_GATE,
}


# {
#   "責務": "v1の要求のうちv2の要求に入らない値を保持する。v2からv1へ戻す時は呼び出し側が明示して作る",
#   "フィールド": {
#     "model_id": "使うモデルのID（1〜256文字）",
#     "trace_id": "追跡ID（1〜128文字）",
#     "max_output_tokens": "出力token数の上限（1〜65536）",
#     "privacy": "v1のprivacy辞書",
#     "model_revision": "モデルの改訂。省略可",
#     "created_at": "要求の作成日時の文字列。省略可",
#     "stop": "停止文字列（32件以内）",
#     "sampling": "v1のsampling辞書",
#     "extensions": "v1の拡張の辞書"
#   }
# }
@dataclass(frozen=True)
class V1RequestEnvelope:
    model_id: str
    trace_id: str
    max_output_tokens: int
    privacy: dict[str, Any]
    model_revision: str | None = None
    created_at: str | None = None
    stop: tuple[str, ...] = ()
    sampling: dict[str, Any] = field(default_factory=dict)
    extensions: dict[str, Any] = field(default_factory=dict)

    # {
    #   "責務": "v1固有の値を検査する",
    #   "処理": ["識別子と上限を確かめる", "停止文字列・sampling・privacy・拡張を検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("model.id", self.model_id, _V1_MAX_MODEL_ID_LENGTH)
        _require_text("trace_id", self.trace_id, MAX_ID_LENGTH)
        require_int(
            "max_output_tokens", self.max_output_tokens, 1, _V1_MAX_OUTPUT_TOKENS
        )
        _check_optional_text(
            "model.revision", self.model_revision, _V1_MAX_MODEL_ID_LENGTH
        )
        if self.created_at is not None:
            _check_date_time(self.created_at)
        if (
            not isinstance(self.stop, (list, tuple))
            or len(self.stop) > _V1_MAX_STOP
            or not all(
                isinstance(item, str) and len(item) <= _V1_MAX_STOP_LENGTH
                for item in self.stop
            )
        ):
            raise DecisionContractError("invalid_value", "stop が不正です")
        object.__setattr__(self, "stop", tuple(self.stop))
        object.__setattr__(self, "sampling", _check_sampling(self.sampling))
        object.__setattr__(self, "privacy", _check_privacy(self.privacy))
        extensions = normalize_json(
            "extensions", require_mapping("extensions", self.extensions)
        )
        check_structured_size("extensions", extensions)
        object.__setattr__(self, "extensions", extensions)


# {
#   "責務": "v1の判断の要求を、v2の要求とv1固有値の組へ変換する",
#   "処理": ["版・操作・未知の項目を確かめる", "束縛・候補・判断文脈・期限を読む", "privacyを緩めずに区分へ写す"],
#   "引数": {"data": "v1の要求のJSON辞書", "requester": "要求した主体の識別子"},
#   "戻り値": {"tuple": "(InferenceTaskRequest, V1RequestEnvelope)"},
#   "エラー": {"DecisionContractError": "変換できない場合"}
# }
def task_from_v1_request(
    data: object, *, requester: str
) -> tuple[InferenceTaskRequest, V1RequestEnvelope]:
    top = _require_object(
        "request",
        data,
        required=(
            "schema",
            "request_id",
            "operation",
            "model",
            "context",
            "input",
            "constraints",
            "sampling",
            "privacy",
        ),
        optional=("extensions",),
        schema=SCHEMA_V1_REQUEST,
    )
    if top["operation"] != "decision":
        raise DecisionContractError(
            "unsupported_operation", "判断（decision）以外の操作は変換できません"
        )
    model = _require_object("model", top["model"], ("id",), ("revision",))
    context = _require_object(
        "context",
        top["context"],
        ("trace_id",),
        ("session_id", "turn_id", "frame_id", "created_at"),
    )
    # messages（画像を含む）は黙って落とさず、未知の項目として拒否する。
    inputs = _require_object(
        "input", top["input"], ("decision_context", "allowed_action_ids"), ()
    )
    constraints = _require_object(
        "constraints",
        top["constraints"],
        ("deadline_ms", "max_output_tokens", "response_format"),
        ("stop",),
    )
    response_format = _require_object(
        "response_format",
        constraints["response_format"],
        ("type",),
        ("json_schema",),
    )
    if (
        response_format["type"] != "candidate_selection"
        or response_format.get("json_schema") is not None
    ):
        raise DecisionContractError(
            "invalid_value", "判断の応答形式は candidate_selection だけです"
        )
    envelope = V1RequestEnvelope(
        model_id=model["id"],
        model_revision=model.get("revision"),
        trace_id=context["trace_id"],
        created_at=context.get("created_at"),
        max_output_tokens=constraints["max_output_tokens"],
        stop=constraints.get("stop", ()),
        sampling=top["sampling"],
        privacy=top["privacy"],
        extensions=top.get("extensions", {}),
    )
    deadline = constraints["deadline_ms"]
    if deadline is None:
        raise DecisionContractError("invalid_value", "deadline_ms は必須です")
    task = InferenceTaskRequest(
        task_id=top["request_id"],
        task_kind=TaskKind.CANDIDATE_DECISION,
        desired_output=OutputKind.DECISION,
        provenance=Provenance(requester=requester, source=V1_SOURCE),
        privacy_class=_privacy_classes(envelope.privacy),
        inputs=(
            InputItem(InputKind.CANDIDATE_SET, inputs["allowed_action_ids"]),
            InputItem(InputKind.STRUCTURED, inputs["decision_context"]),
        ),
        deadline_ms=deadline,
        session_id=context.get("session_id"),
        frame_id=_binding_text("frame_id", context.get("frame_id")),
        turn_id=_binding_text("turn_id", context.get("turn_id")),
        extensions={EXT_SENSITIVE: envelope.privacy["sensitive_data_present"]},
    )
    return task, envelope


# {
#   "責務": "v2の判断の要求とv1固有値から、v1の要求を作る",
#   "処理": ["v1で表せない内容を拒否する", "privacyが緩まないことを確かめる", "v1の辞書を組み立てる"],
#   "引数": {"task": "CANDIDATE_DECISIONの要求", "envelope": "v1固有の値"},
#   "戻り値": {"dict": "v1の要求のJSON辞書"},
#   "エラー": {"DecisionContractError": "変換で情報が失われる場合"}
# }
def v1_request_from_task(
    task: InferenceTaskRequest, envelope: V1RequestEnvelope
) -> dict[str, Any]:
    if task.task_kind is not TaskKind.CANDIDATE_DECISION:
        raise DecisionContractError(
            "unsupported_task_kind", "v1へ変換できるのは CANDIDATE_DECISION だけです"
        )
    if (
        task.options
        or set(task.extensions) - {EXT_SENSITIVE}
        or task.priority is not None
    ):
        raise DecisionContractError(
            "unrepresentable", "options・extensions・priority はv1で表せません"
        )
    candidates = _single_input(task, InputKind.CANDIDATE_SET)
    state = _single_input(task, InputKind.STRUCTURED)
    if len(task.inputs) != 2 or candidates is None or state is None:
        raise DecisionContractError(
            "unrepresentable", "入力は候補集合1件と構造化入力1件にしてください"
        )
    if task.deadline_ms is None:
        raise DecisionContractError("invalid_value", "v1には期限が必要です")
    _check_not_loosened(task, envelope.privacy)
    context: dict[str, Any] = {
        "trace_id": envelope.trace_id,
        "turn_id": task.turn_id,
        "frame_id": task.frame_id,
    }
    if task.session_id is not None:
        context["session_id"] = task.session_id
    if envelope.created_at is not None:
        context["created_at"] = envelope.created_at
    data: dict[str, Any] = {
        "schema": SCHEMA_V1_REQUEST,
        "request_id": task.task_id,
        "operation": "decision",
        "model": {"id": envelope.model_id, "revision": envelope.model_revision},
        "context": context,
        "input": {
            "decision_context": thaw_json(state),
            "allowed_action_ids": list(candidates),
        },
        "constraints": {
            "deadline_ms": task.deadline_ms,
            "max_output_tokens": envelope.max_output_tokens,
            "response_format": {"type": "candidate_selection"},
            "stop": list(envelope.stop),
        },
        "sampling": dict(envelope.sampling),
        "privacy": dict(envelope.privacy),
    }
    if envelope.extensions:
        data["extensions"] = dict(envelope.extensions)
    return data


# {
#   "責務": "#525の判断の要求をv2の要求へ変換する",
#   "処理": ["判断の種類をtask kindへ写す", "候補・目的・戦略priorを入れる", "束縛と期限を写す"],
#   "引数": {"request": "#525の要求", "provenance": "出所", "privacy_class": "扱い区分", "session_id": "セッション。省略可"},
#   "戻り値": {"InferenceTaskRequest": "v2の要求"},
#   "エラー": {"DecisionContractError": "対応するtask kindが無い場合"}
# }
def task_from_decision_request(
    request: CandidateDecisionRequest,
    *,
    provenance: Provenance,
    privacy_class: tuple[PrivacyClass, ...],
    session_id: str | None = None,
) -> InferenceTaskRequest:
    kind = next(
        (
            kind
            for kind, capability in _DECISION_KINDS.items()
            if capability is request.decision_capability
        ),
        None,
    )
    if kind is None:
        raise DecisionContractError(
            "unsupported_task_kind", "この判断の種類に対応するtask kindはありません"
        )
    inputs = [InputItem(InputKind.CANDIDATE_SET, request.allowed_action_ids)]
    if request.goal:
        inputs.append(InputItem(InputKind.INLINE_TEXT, request.goal))
    extensions = {}
    if request.strategic_prior_id:
        extensions[EXT_STRATEGIC_PRIOR] = request.strategic_prior_id
    return InferenceTaskRequest(
        task_id=request.request_id,
        task_kind=kind,
        desired_output=OutputKind.DECISION,
        provenance=provenance,
        privacy_class=privacy_class,
        inputs=tuple(inputs),
        deadline_ms=request.deadline_ms,
        session_id=session_id,
        frame_id=request.snapshot_id,
        turn_id=request.turn_id,
        extensions=extensions,
    )


# {
#   "責務": "v2の判断の要求を#525の要求へ変換する。to_action_decisionへ渡す束縛と候補を作る",
#   "処理": ["判断のtask kindか確かめる", "表せない入力・設定を拒否する", "候補・目的・戦略priorと束縛を写す"],
#   "引数": {"task": "判断のv2の要求"},
#   "戻り値": {"CandidateDecisionRequest": "#525の要求"},
#   "エラー": {"DecisionContractError": "対応しない種類や表せない内容の場合"}
# }
def decision_request_from_task(
    task: InferenceTaskRequest, *, state_retained_by_caller: bool = False
) -> CandidateDecisionRequest:
    capability = _DECISION_KINDS.get(task.task_kind)  # type: ignore[arg-type]
    if capability is None:
        raise DecisionContractError(
            "unsupported_task_kind", "判断の要求へ変換できないtask kindです"
        )
    if (
        task.options
        or set(task.extensions) - {EXT_STRATEGIC_PRIOR, EXT_SENSITIVE}
        or task.priority is not None
    ):
        raise DecisionContractError(
            "unrepresentable",
            "options・priority・未対応の拡張は判断の要求で表せません",
        )
    candidates = _single_input(task, InputKind.CANDIDATE_SET)
    goal = _single_input(task, InputKind.INLINE_TEXT)
    # structuredは#525の要求に項目が無い。呼び出し側が保持すると明示した時だけ外す。
    allowed_kinds = {InputKind.CANDIDATE_SET, InputKind.INLINE_TEXT}
    if state_retained_by_caller:
        allowed_kinds.add(InputKind.STRUCTURED)
    if candidates is None or any(
        item.kind not in allowed_kinds for item in task.inputs
    ):
        raise DecisionContractError(
            "unrepresentable", "判断の要求で表せない入力があります"
        )
    if task.deadline_ms is None:
        raise DecisionContractError("invalid_value", "判断の要求には期限が必要です")
    return CandidateDecisionRequest(
        request_id=task.task_id,
        snapshot_id=task.frame_id,  # type: ignore[arg-type]
        turn_id=task.turn_id,  # type: ignore[arg-type]
        decision_capability=capability,
        allowed_action_ids=candidates,
        deadline_ms=task.deadline_ms,
        goal="" if goal is None else goal,
        strategic_prior_id=task.extensions.get(EXT_STRATEGIC_PRIOR, ""),
    )


# {
#   "責務": "v1の応答を、要求に束縛したv2の判断の結果へ変換する",
#   "処理": ["版・要求ID・操作・状態を確かめる", "Providerと選択と時間を読む", "validate_result_v2で要求と照合する"],
#   "引数": {"data": "v1の応答のJSON辞書", "task": "送った判断の要求"},
#   "戻り値": {"DecisionResult": "検査済みの結果"},
#   "エラー": {"DecisionContractError": "失敗の応答、束縛の不一致、不正な値"}
# }
def result_from_v1_response(data: object, task: InferenceTaskRequest) -> DecisionResult:
    if task.task_kind is not TaskKind.CANDIDATE_DECISION:
        raise DecisionContractError(
            "unsupported_task_kind",
            "v1の判断の応答は CANDIDATE_DECISION の要求にだけ使えます",
        )
    top = _require_object(
        "response",
        data,
        required=("schema", "request_id", "status", "operation", "timing"),
        optional=("provider", "result", "error", "usage", "extensions"),
        schema=SCHEMA_V1_RESPONSE,
    )
    if top["request_id"] != task.task_id:
        raise DecisionContractError(
            "stale_or_mismatched_binding", "応答の request_id が要求と一致しません"
        )
    if top["operation"] != "decision":
        raise DecisionContractError(
            "unsupported_operation", "判断以外の応答は変換できません"
        )
    _check_status(top)
    provider = _require_object(
        "provider",
        top.get("provider"),
        ("provider_id", "provider_version", "protocol_version", "model_id"),
        ("model_revision",),
    )
    require_int("protocol_version", provider["protocol_version"], 1, 1)
    _require_text("provider_id", provider["provider_id"], _V1_MAX_PROVIDER_LENGTH)
    _require_text(
        "provider_version", provider["provider_version"], _V1_MAX_PROVIDER_LENGTH
    )
    _require_text("model_id", provider["model_id"], MAX_MODEL_LENGTH)
    selection = _require_object(
        "result",
        top.get("result"),
        ("selected_action_id",),
        ("confidence", "reason"),
    )
    reason = selection.get("reason")
    _check_optional_text("reason", reason, MAX_TEXT_LENGTH, allow_empty=True)
    timing = _require_object(
        "timing", top["timing"], ("total_ms",), ("queue_ms", "inference_ms")
    )
    latency = _require_number("total_ms", timing["total_ms"])
    decision = CandidateDecisionResult(
        request_id=task.task_id,
        snapshot_id=task.frame_id,  # type: ignore[arg-type]
        turn_id=task.turn_id,  # type: ignore[arg-type]
        provider_id=provider["provider_id"],
        selected_action_id=selection["selected_action_id"],
        confidence_calibrated=False,
        latency_ms=latency,
        confidence=selection.get("confidence"),
        reason=reason,
    )
    result = DecisionResult(
        meta=ResultMeta(
            result_id=task.task_id,
            task_id=task.task_id,
            provider_id=decision.provider_id,
            latency_ms=latency,
            confidence_calibrated=False,
            provenance=Provenance(
                requester=decision.provider_id,
                source=V1_SOURCE,
                parent_task_id=task.task_id,
            ),
            confidence=decision.confidence,
            model_id=provider["model_id"],
            model_version=provider.get("model_revision"),
            frame_id=task.frame_id,
            turn_id=task.turn_id,
            session_id=task.session_id,
        ),
        decision=decision,
    )
    validate_result_v2(task, result)
    return result


# {
#   "責務": "v2の判断の結果から、v1の成功応答を作る",
#   "処理": ["判断の結果だけを受け付ける", "v1の上限と必須項目を確かめる", "v1から読み戻せない値を持つ結果は拒否する"],
#   "引数": {"result": "判断の結果", "provider_version": "Providerの版（1〜64文字）"},
#   "戻り値": {"dict": "v1の応答のJSON辞書"},
#   "エラー": {"DecisionContractError": "v1で表せない場合"}
# }
def v1_response_from_result(
    result: InferenceResult, *, provider_version: str
) -> dict[str, Any]:
    if not isinstance(result, DecisionResult):
        raise DecisionContractError(
            "unsupported_output", "v1の応答にできるのは判断の結果だけです"
        )
    meta, decision = result.meta, result.decision
    _require_text("provider_id", meta.provider_id, _V1_MAX_PROVIDER_LENGTH)
    _require_text("provider_version", provider_version, _V1_MAX_PROVIDER_LENGTH)
    if meta.model_id is None:
        raise DecisionContractError(
            "unrepresentable", "v1の応答には model_id が必要です"
        )
    # 確率・校正・警告・拡張はv1の応答から読み戻せないため、黙って落とさない。
    if (
        decision.probability_by_action is not None
        or decision.confidence_calibrated
        or meta.warnings
        or meta.extensions
    ):
        raise DecisionContractError(
            "unrepresentable", "確率・校正・警告・拡張はv1の応答で表せません"
        )
    selection: dict[str, Any] = {"selected_action_id": decision.selected_action_id}
    if decision.confidence is not None:
        selection["confidence"] = decision.confidence
    if decision.reason is not None:
        selection["reason"] = decision.reason
    data: dict[str, Any] = {
        "schema": SCHEMA_V1_RESPONSE,
        "request_id": meta.task_id,
        "status": "success",
        "operation": "decision",
        "provider": {
            "provider_id": meta.provider_id,
            "provider_version": provider_version,
            "protocol_version": 1,
            "model_id": meta.model_id,
            "model_revision": meta.model_version,
        },
        "result": selection,
        "timing": {"total_ms": meta.latency_ms},
    }
    return data


# {
#   "責務": "辞書の必須項目・未知の項目・版を確かめる",
#   "処理": ["辞書か確かめる", "版があれば一致を確かめる", "未知の項目と欠落を拒否する"],
#   "引数": {"name": "項目名", "value": "検査する値", "required": "必須の鍵", "optional": "任意の鍵", "schema": "期待する版。省略で検査しない"},
#   "戻り値": {"dict": "検査に通った辞書"}
# }
def _require_object(
    name: str,
    value: object,
    required: tuple[str, ...],
    optional: tuple[str, ...],
    schema: str | None = None,
) -> dict[str, Any]:
    mapping = require_mapping(name, value)
    if schema is not None and mapping.get("schema") != schema:
        raise DecisionContractError(
            "unsupported_version", f"schema が {schema} ではありません"
        )
    _check_known_keys(mapping, {*required, *optional})
    missing = [key for key in required if key not in mapping]
    if missing:
        raise DecisionContractError(
            "invalid_value", f"{name} の必須項目がありません: {', '.join(missing)}"
        )
    return mapping


# {
#   "責務": "値がある時だけ文字列として検査する",
#   "処理": ["Noneは通す", "文字列の長さを確かめる"],
#   "引数": {"name": "項目名", "value": "値", "max_length": "上限", "allow_empty": "空を許すか"},
#   "戻り値": []
# }
def _check_optional_text(
    name: str, value: object, max_length: int, *, allow_empty: bool = False
) -> None:
    if value is not None:
        _require_text(name, value, max_length, allow_empty=allow_empty)


# {
#   "責務": "v1へ戻すprivacyが要求の扱い区分と機微の印より緩くならないことを確かめる",
#   "処理": ["local_onlyへの送信許可を拒否する", "機微の印がある要求は機微ありを必須にする", "user_privateの要求は機微ありか、機微なしと記録された送信可の元の組だけを許す"],
#   "引数": {"task": "v2の要求", "privacy": "検査済みのv1のprivacy辞書"},
#   "戻り値": [],
#   "エラー": {"DecisionContractError": "緩くなる場合"}
# }
def _check_not_loosened(task: InferenceTaskRequest, privacy: dict[str, Any]) -> None:
    classes = set(task.privacy_class)
    remote = privacy["remote_transmission_allowed"]
    sensitive = privacy["sensitive_data_present"]
    mark = task.extensions.get(EXT_SENSITIVE)
    loosened = (
        (PrivacyClass.LOCAL_ONLY in classes and remote)
        or (mark is True and not sensitive)
        or (
            PrivacyClass.USER_PRIVATE in classes
            and not sensitive
            and not (mark is False and remote)
        )
    )
    if loosened:
        raise DecisionContractError(
            "privacy_not_allowed", "v1のprivacyが要求の扱い区分より緩くなります"
        )


# {
#   "責務": "v1のcreated_atがdate-timeの形であることを確かめる",
#   "処理": ["RFC 3339の形を確かめる", "実在する日時かを確かめる"],
#   "引数": {"value": "created_atの値"},
#   "戻り値": [],
#   "エラー": {"DecisionContractError": "形が違う場合"}
# }
def _check_date_time(value: object) -> None:
    text = _require_text("created_at", value, MAX_ID_LENGTH)
    valid = _DATE_TIME.fullmatch(text) is not None
    if valid:
        try:
            datetime.fromisoformat(text.upper().replace("Z", "+00:00"))
        except ValueError:
            valid = False
    if not valid:
        raise DecisionContractError("invalid_value", "created_at は date-time です")


# {
#   "責務": "v1の束縛（文字列か整数）をv2の文字列へ揃える",
#   "処理": ["整数は10進の文字列にする", "真偽値・null・空は拒否する"],
#   "引数": {"name": "項目名", "value": "v1の値"},
#   "戻り値": {"str": "束縛の識別子"}
# }
def _binding_text(name: str, value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return _require_text(name, value, MAX_ID_LENGTH)


# {
#   "責務": "v1のsampling辞書を検査する",
#   "処理": ["未知の項目を拒否する", "値の型と範囲を確かめる"],
#   "引数": {"value": "sampling辞書"},
#   "戻り値": {"dict": "検査に通った辞書の写し"}
# }
def _check_sampling(value: object) -> dict[str, Any]:
    sampling = _require_object(
        "sampling", value, (), ("temperature", "top_p", "top_k", "seed")
    )
    if "temperature" in sampling:
        if not 0 <= _require_number("temperature", sampling["temperature"]) <= 2:
            raise DecisionContractError("invalid_value", "temperature が範囲外です")
    if "top_p" in sampling:
        if not 0 < _require_number("top_p", sampling["top_p"]) <= 1:
            raise DecisionContractError("invalid_value", "top_p が範囲外です")
    for name in ("top_k", "seed"):
        item = sampling.get(name)
        if item is not None and (isinstance(item, bool) or not isinstance(item, int)):
            raise DecisionContractError("invalid_value", f"{name} は整数です")
    if sampling.get("top_k") is not None and sampling["top_k"] < 1:
        raise DecisionContractError("invalid_value", "top_k は1以上です")
    return dict(sampling)


# {
#   "責務": "v1のprivacy辞書を検査する",
#   "処理": ["必須項目と未知の項目を確かめる", "真偽値とデータ区分を確かめる"],
#   "引数": {"value": "privacy辞書"},
#   "戻り値": {"dict": "検査に通った辞書の写し"}
# }
def _check_privacy(value: object) -> dict[str, Any]:
    privacy = _require_object(
        "privacy",
        value,
        ("remote_transmission_allowed", "data_classes", "sensitive_data_present"),
        ("policy_ref",),
    )
    _require_bool("remote_transmission_allowed", privacy["remote_transmission_allowed"])
    _require_bool("sensitive_data_present", privacy["sensitive_data_present"])
    classes = privacy["data_classes"]
    if (
        not isinstance(classes, (list, tuple))
        or not all(isinstance(item, str) for item in classes)
        or len(set(classes)) != len(classes)
        or set(classes) - _V1_DATA_CLASSES
    ):
        raise DecisionContractError("invalid_value", "data_classes が不正です")
    _check_optional_text(
        "policy_ref", privacy.get("policy_ref"), _V1_MAX_MODEL_ID_LENGTH
    )
    return {**privacy, "data_classes": list(classes)}


# {
#   "責務": "v1のprivacyを緩めずにv2の扱い区分へ写す。publicは使わない",
#   "処理": ["外部送信が不可ならlocal_onlyにする", "機微があるか送信可ならuser_privateにする"],
#   "引数": {"privacy": "検査済みのprivacy辞書"},
#   "戻り値": {"tuple[PrivacyClass, ...]": "扱い区分"}
# }
def _privacy_classes(privacy: dict[str, Any]) -> tuple[PrivacyClass, ...]:
    if privacy["remote_transmission_allowed"]:
        return (PrivacyClass.USER_PRIVATE,)
    if privacy["sensitive_data_present"]:
        return (PrivacyClass.LOCAL_ONLY, PrivacyClass.USER_PRIVATE)
    return (PrivacyClass.LOCAL_ONLY,)


# {
#   "責務": "v1の応答が成功かを確かめ、失敗は理由コードで拒否する",
#   "処理": ["失敗状態は対応するコードで拒否する", "定義済みのエラーコードだけを説明に含める", "成功にerrorがあれば拒否する"],
#   "引数": {"top": "応答の辞書"},
#   "戻り値": []
# }
def _check_status(top: dict[str, Any]) -> None:
    status = top["status"]
    error = top.get("error")
    if status == "success":
        if error is not None:
            raise DecisionContractError(
                "invalid_value", "成功の応答に error があります"
            )
        return
    failure = _V1_FAILURE_CODES.get(status) if isinstance(status, str) else None
    if failure is None:
        raise DecisionContractError("invalid_value", "status が不正です")
    code = error.get("code") if isinstance(error, dict) else None
    detail = code if isinstance(code, str) and code in _V1_ERROR_CODES else "unknown"
    raise DecisionContractError(failure, f"Providerが失敗を返しました（{detail}）")


# {
#   "責務": "指定の種類の入力が1件だけの時に値を返す",
#   "処理": ["同じ種類の入力を集める", "2件以上は拒否する"],
#   "引数": {"task": "要求", "kind": "入力の種類"},
#   "戻り値": {"Any": "入力の値。無ければNone"}
# }
def _single_input(task: InferenceTaskRequest, kind: InputKind) -> Any:
    values = [item.value for item in task.inputs if item.kind is kind]
    if len(values) > 1:
        raise DecisionContractError("unrepresentable", f"{kind.value} の入力は1件です")
    return values[0] if values else None
