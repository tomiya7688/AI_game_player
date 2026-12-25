"""非LLMを含む型付きcandidate Decision Providerの契約と境界検証。

設計: doc/design/issue-525-decision-provider-contract.md
Providerは能力を宣言し、Coreは許可候補だけを含む要求を渡し、Providerは候補IDだけで応答できる。
結果は検証のあと既存のActionDecisionへ変換し、既存のDecisionVerifierを通す。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

from ai_game_player.models import ActionDecision

if TYPE_CHECKING:
    from ai_game_player.decision_context import DecisionContext


# 文字列フィールドの上限（文字数）。候補IDやIDは128文字まで。
MAX_ID_LENGTH = 128
# 自然言語の理由・目的の上限（文字数）。
MAX_TEXT_LENGTH = 200
# 許可候補と確率分布の件数の上限。
MAX_CANDIDATES = 256
# 応答期限（ミリ秒）の範囲。
MIN_DEADLINE_MS = 1
MAX_DEADLINE_MS = 60000
# 確率の合計の許容誤差。
PROBABILITY_SUM_TOLERANCE = 1e-6


# {
#   "責務": "Providerの種類を表す。判断の扱いを種類で分けるためのラベルを提供する",
#   "フィールド": {"値": "generative_llm・decision_model・classifier・deterministicの固定4種類"}
# }
class ProviderKind(str, Enum):
    GENERATIVE_LLM = "generative_llm"
    DECISION_MODEL = "decision_model"
    CLASSIFIER = "classifier"
    DETERMINISTIC = "deterministic"


# {
#   "責務": "Providerが受け付ける入力の種類を表す",
#   "フィールド": {"値": "structured_state・text・image・multimodalの固定4種類"}
# }
class InputModality(str, Enum):
    STRUCTURED_STATE = "structured_state"
    TEXT = "text"
    IMAGE = "image"
    MULTIMODAL = "multimodal"


# {
#   "責務": "判断の種類を表す。要求が求める種類とProviderの宣言を照合する",
#   "フィールド": {"値": "candidate_choice・score・binary_gate・freeform_reasoningの固定4種類"}
# }
class DecisionCapability(str, Enum):
    CANDIDATE_CHOICE = "candidate_choice"
    SCORE = "score"
    BINARY_GATE = "binary_gate"
    FREEFORM_REASONING = "freeform_reasoning"


# {
#   "責務": "応答の速さの等級を表す。実際の数値は固定せず、Routerが比較に使う区分として扱う",
#   "フィールド": {"値": "realtime・interactive・backgroundの固定3種類"}
# }
class LatencyClass(str, Enum):
    REALTIME = "realtime"
    INTERACTIVE = "interactive"
    BACKGROUND = "background"


# {
#   "責務": "Providerの実行場所を表す。遠隔Providerの扱いを区別するために使う",
#   "フィールド": {"値": "localまたはremoteの2種類"}
# }
class LocalOrRemote(str, Enum):
    LOCAL = "local"
    REMOTE = "remote"


# {
#   "責務": "判断契約の境界で検出した拒否理由を、コードで区別して呼び出し側へ伝える",
#   "フィールド": {"code": "拒否理由の固定コード", "message": "人が読む説明"}
# }
class DecisionContractError(ValueError):
    # {
    #   "責務": "拒否理由のコードと説明を保持した例外を作る",
    #   "処理": ["コードと説明をフィールドへ保存する", "説明を例外の文字列にする"],
    #   "引数": {"code": "拒否理由の固定コード", "message": "人が読む説明"},
    #   "戻り値": []
    # }
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _require_text(
    name: str, value: object, max_length: int, *, allow_empty: bool = False
) -> str:
    # {
    #   "責務": "文字列フィールドの型・空でないこと・長さを検査する",
    #   "処理": ["str型か確かめる", "空の扱いを確かめる", "上限文字数を超えないか確かめる"],
    #   "引数": {"name": "フィールド名", "value": "検査する値", "max_length": "上限文字数", "allow_empty": "空を許すか"},
    #   "戻り値": {"str": "検査に通った文字列"}
    # }
    if not isinstance(value, str):
        raise DecisionContractError(
            "invalid_value", f"{name} は文字列である必要があります"
        )
    if not allow_empty and not value.strip():
        raise DecisionContractError("invalid_value", f"{name} は空にできません")
    if len(value) > max_length:
        raise DecisionContractError(
            "limit_exceeded", f"{name} は{max_length}文字以内にしてください"
        )
    return value


def _require_number(name: str, value: object) -> float:
    # {
    #   "責務": "数値フィールドが真偽値を含まない有限の数であることを検査する",
    #   "処理": ["真偽値を拒否する", "数値以外を拒否する", "NaNと無限大を拒否する"],
    #   "引数": {"name": "フィールド名", "value": "検査する値"},
    #   "戻り値": {"float": "検査に通った値"}
    # }
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DecisionContractError(
            "invalid_value", f"{name} は数値である必要があります"
        )
    number = float(value)
    if not math.isfinite(number):
        raise DecisionContractError(
            "invalid_value", f"{name} は有限の数である必要があります"
        )
    return number


def _require_bool(name: str, value: object) -> bool:
    # {
    #   "責務": "真偽値フィールドが本物の真偽値であることを検査する",
    #   "処理": ["bool型か確かめる"],
    #   "引数": {"name": "フィールド名", "value": "検査する値"},
    #   "戻り値": {"bool": "検査に通った値"}
    # }
    if not isinstance(value, bool):
        raise DecisionContractError(
            "invalid_value", f"{name} は真偽値である必要があります"
        )
    return value


def _check_known_keys(data: dict[str, Any], allowed: set[str]) -> None:
    # {
    #   "責務": "JSON辞書に既知の項目以外が無いことを確かめ、自由座標などの混入を境界で止める",
    #   "処理": ["既知でないキーを集める", "1件でもあれば拒否する"],
    #   "引数": {"data": "検査するJSON辞書", "allowed": "許可するキーの集合"},
    #   "戻り値": []
    # }
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise DecisionContractError(
            "unknown_field", f"未知の項目があります: {', '.join(unknown)}"
        )


def _to_enum(enum_type: type[Enum], value: object, name: str) -> Any:
    # {
    #   "責務": "文字列または列挙の値を、指定の列挙へ変換する",
    #   "処理": ["既に列挙なら返す", "文字列として列挙に変換し、失敗なら拒否する"],
    #   "引数": {"enum_type": "変換先の列挙型", "value": "変換する値", "name": "フィールド名"},
    #   "戻り値": {"Enum": "変換後の列挙値"}
    # }
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)
    except ValueError as error:
        raise DecisionContractError(
            "invalid_value", f"{name} の値が不正です: {value!r}"
        ) from error


# {
#   "責務": "Providerが宣言する判断能力を表す。種類・入力・判断の種類・速さ・確率と確信度の対応を機械可読にする",
#   "フィールド": {
#     "provider_kind": "Providerの種類",
#     "provider_id": "Provider識別子",
#     "model_version": "モデルとバージョン（任意）",
#     "input_modalities": "受け付ける入力の集合",
#     "decision_capabilities": "扱える判断の種類の集合",
#     "latency_class": "応答の速さの等級",
#     "supports_probability_distribution": "確率分布を返せるか",
#     "supports_calibrated_confidence": "校正済みの確信度を返せるか",
#     "supports_batch": "まとめ処理できるか",
#     "supports_parallel_questions": "複数質問を並列に扱えるか",
#     "local_or_remote": "実行場所"
#   }
# }
@dataclass(frozen=True)
class ProviderCapability:
    provider_kind: ProviderKind
    provider_id: str
    input_modalities: frozenset[InputModality]
    decision_capabilities: frozenset[DecisionCapability]
    latency_class: LatencyClass
    supports_probability_distribution: bool
    supports_calibrated_confidence: bool
    supports_batch: bool
    supports_parallel_questions: bool
    local_or_remote: LocalOrRemote
    model_version: str = ""

    # {
    #   "責務": "宣言の値を検査し、列挙と集合の形へ正規化する",
    #   "処理": ["列挙と集合の値を変換する", "文字列と真偽値の型を検査する", "判断の種類が空でないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_kind",
            _to_enum(ProviderKind, self.provider_kind, "provider_kind"),
        )
        object.__setattr__(
            self,
            "latency_class",
            _to_enum(LatencyClass, self.latency_class, "latency_class"),
        )
        object.__setattr__(
            self,
            "local_or_remote",
            _to_enum(LocalOrRemote, self.local_or_remote, "local_or_remote"),
        )
        object.__setattr__(
            self,
            "input_modalities",
            frozenset(
                _to_enum(InputModality, value, "input_modalities")
                for value in self.input_modalities
            ),
        )
        object.__setattr__(
            self,
            "decision_capabilities",
            frozenset(
                _to_enum(DecisionCapability, value, "decision_capabilities")
                for value in self.decision_capabilities
            ),
        )
        if not self.decision_capabilities:
            raise DecisionContractError(
                "invalid_value", "decision_capabilities は1件以上必要です"
            )
        _require_text("provider_id", self.provider_id, MAX_ID_LENGTH)
        _require_text(
            "model_version", self.model_version, MAX_ID_LENGTH, allow_empty=True
        )
        for name in (
            "supports_probability_distribution",
            "supports_calibrated_confidence",
            "supports_batch",
            "supports_parallel_questions",
        ):
            _require_bool(name, getattr(self, name))

    # {
    #   "責務": "宣言をJSONへ変換する",
    #   "処理": ["列挙を文字列にする", "集合を並び順の決まった配列にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSONへ変換できる宣言"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_kind": self.provider_kind.value,
            "provider_id": self.provider_id,
            "model_version": self.model_version,
            "input_modalities": sorted(value.value for value in self.input_modalities),
            "decision_capabilities": sorted(
                value.value for value in self.decision_capabilities
            ),
            "latency_class": self.latency_class.value,
            "supports_probability_distribution": self.supports_probability_distribution,
            "supports_calibrated_confidence": self.supports_calibrated_confidence,
            "supports_batch": self.supports_batch,
            "supports_parallel_questions": self.supports_parallel_questions,
            "local_or_remote": self.local_or_remote.value,
        }

    # {
    #   "責務": "JSONの辞書から宣言を読み込み、未知の項目と型の誤りを拒否する",
    #   "処理": ["未知の項目を拒否する", "必須項目を読む", "値の検査は生成時に任せる"],
    #   "引数": {"data": "宣言のJSON辞書"},
    #   "戻り値": {"ProviderCapability": "検査済みの宣言"}
    # }
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProviderCapability:
        _check_known_keys(data, set(_CAPABILITY_KEYS))
        try:
            return cls(
                provider_kind=data["provider_kind"],
                provider_id=data["provider_id"],
                model_version=data.get("model_version", ""),
                input_modalities=frozenset(data["input_modalities"]),
                decision_capabilities=frozenset(data["decision_capabilities"]),
                latency_class=data["latency_class"],
                supports_probability_distribution=data[
                    "supports_probability_distribution"
                ],
                supports_calibrated_confidence=data["supports_calibrated_confidence"],
                supports_batch=data["supports_batch"],
                supports_parallel_questions=data["supports_parallel_questions"],
                local_or_remote=data["local_or_remote"],
            )
        except KeyError as error:
            raise DecisionContractError(
                "invalid_value", f"必須項目がありません: {error.args[0]}"
            ) from error


_CAPABILITY_KEYS = (
    "provider_kind",
    "provider_id",
    "model_version",
    "input_modalities",
    "decision_capabilities",
    "latency_class",
    "supports_probability_distribution",
    "supports_calibrated_confidence",
    "supports_batch",
    "supports_parallel_questions",
    "local_or_remote",
)


# {
#   "責務": "Coreが候補の中から選ぶようProviderへ渡す要求を表す。自由座標を含まず、許可された候補IDだけを渡す",
#   "フィールド": {
#     "request_id": "要求の識別子",
#     "snapshot_id": "判断元の観測ID",
#     "turn_id": "判断の手番",
#     "decision_capability": "求める判断の種類",
#     "allowed_action_ids": "応答してよい候補ID（重複なし・1〜256件）",
#     "goal": "目的の短い表示（任意）",
#     "deadline_ms": "応答期限（ミリ秒）",
#     "strategic_prior_id": "戦略priorの参照ID（値は持たない）"
#   }
# }
@dataclass(frozen=True)
class CandidateDecisionRequest:
    request_id: str
    snapshot_id: str
    turn_id: str
    decision_capability: DecisionCapability
    allowed_action_ids: tuple[str, ...]
    deadline_ms: int
    goal: str = ""
    strategic_prior_id: str = ""

    # {
    #   "責務": "要求の値を検査し、許可候補の一覧を正規化する",
    #   "処理": ["識別子と目的の長さを確かめる", "許可候補の件数と重複を確かめる", "応答期限の範囲を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("request_id", self.request_id, MAX_ID_LENGTH)
        _require_text("snapshot_id", self.snapshot_id, MAX_ID_LENGTH)
        _require_text("turn_id", self.turn_id, MAX_ID_LENGTH)
        object.__setattr__(
            self,
            "decision_capability",
            _to_enum(
                DecisionCapability, self.decision_capability, "decision_capability"
            ),
        )
        allowed = tuple(self.allowed_action_ids)
        if not allowed:
            raise DecisionContractError(
                "invalid_value", "allowed_action_ids は1件以上必要です"
            )
        if len(allowed) > MAX_CANDIDATES:
            raise DecisionContractError(
                "limit_exceeded",
                f"allowed_action_ids は{MAX_CANDIDATES}件以内にしてください",
            )
        for action_id in allowed:
            _require_text("allowed_action_ids", action_id, MAX_ID_LENGTH)
        if len(set(allowed)) != len(allowed):
            raise DecisionContractError(
                "invalid_value", "allowed_action_ids に重複があります"
            )
        object.__setattr__(self, "allowed_action_ids", allowed)
        deadline = _require_number("deadline_ms", self.deadline_ms)
        if (
            isinstance(self.deadline_ms, float)
            or not MIN_DEADLINE_MS <= deadline <= MAX_DEADLINE_MS
        ):
            raise DecisionContractError(
                "invalid_value",
                f"deadline_ms は{MIN_DEADLINE_MS}〜{MAX_DEADLINE_MS}の整数にしてください",
            )
        _require_text("goal", self.goal, MAX_TEXT_LENGTH, allow_empty=True)
        _require_text(
            "strategic_prior_id",
            self.strategic_prior_id,
            MAX_ID_LENGTH,
            allow_empty=True,
        )

    # {
    #   "責務": "既存のDecisionContextから、候補の範囲とsnapshotを引き継いだ要求を作る",
    #   "処理": ["DecisionContextのsnapshotと許可候補を使う", "呼び出し側が渡す識別子・期限・目的で残りを埋める"],
    #   "引数": {
    #     "context": "判断元の文脈",
    #     "request_id": "要求の識別子",
    #     "turn_id": "判断の手番",
    #     "decision_capability": "求める判断の種類",
    #     "deadline_ms": "応答期限（ミリ秒）",
    #     "goal": "目的の短い表示",
    #     "strategic_prior_id": "戦略priorの参照ID"
    #   },
    #   "戻り値": {"CandidateDecisionRequest": "検査済みの要求"}
    # }
    @classmethod
    def from_decision_context(
        cls,
        context: DecisionContext,
        *,
        request_id: str,
        turn_id: str,
        decision_capability: DecisionCapability,
        deadline_ms: int,
        goal: str = "",
        strategic_prior_id: str = "",
    ) -> CandidateDecisionRequest:
        return cls(
            request_id=request_id,
            snapshot_id=context.snapshot_id,
            turn_id=turn_id,
            decision_capability=decision_capability,
            allowed_action_ids=tuple(context.allowed_action_ids),
            deadline_ms=deadline_ms,
            goal=goal,
            strategic_prior_id=strategic_prior_id,
        )


# {
#   "責務": "Providerが返す候補の選択と、その根拠（確率・確信度・出所・時間）を表す。自然言語の理由は任意",
#   "フィールド": {
#     "request_id": "対応する要求のID",
#     "snapshot_id": "要求のsnapshot",
#     "turn_id": "要求の手番",
#     "provider_id": "応答したProviderのID",
#     "selected_action_id": "選んだ候補ID",
#     "probability_by_action": "候補ごとの確率（任意）",
#     "confidence": "確信度（任意）",
#     "confidence_calibrated": "確信度が校正済みか",
#     "reason": "文章の理由（任意）",
#     "latency_ms": "観測した応答時間（ミリ秒）"
#   }
# }
@dataclass(frozen=True)
class CandidateDecisionResult:
    request_id: str
    snapshot_id: str
    turn_id: str
    provider_id: str
    selected_action_id: str
    confidence_calibrated: bool
    latency_ms: float
    probability_by_action: dict[str, float] | None = None
    confidence: float | None = None
    reason: str | None = None

    # {
    #   "責務": "結果の型と個別の範囲を検査する。候補との照合は validate_result に任せる",
    #   "処理": ["識別子と選んだ候補の長さを確かめる", "確率の型・件数を確かめる", "確信度と時間の範囲を確かめる", "理由の長さを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("request_id", self.request_id, MAX_ID_LENGTH)
        _require_text("snapshot_id", self.snapshot_id, MAX_ID_LENGTH)
        _require_text("turn_id", self.turn_id, MAX_ID_LENGTH)
        _require_text("provider_id", self.provider_id, MAX_ID_LENGTH)
        _require_text("selected_action_id", self.selected_action_id, MAX_ID_LENGTH)
        _require_bool("confidence_calibrated", self.confidence_calibrated)
        latency = _require_number("latency_ms", self.latency_ms)
        if latency < 0:
            raise DecisionContractError(
                "invalid_value", "latency_ms は0以上にしてください"
            )
        if self.probability_by_action is not None:
            if not isinstance(self.probability_by_action, dict):
                raise DecisionContractError(
                    "invalid_value", "probability_by_action は辞書である必要があります"
                )
            if len(self.probability_by_action) > MAX_CANDIDATES:
                raise DecisionContractError(
                    "limit_exceeded",
                    f"probability_by_action は{MAX_CANDIDATES}件以内にしてください",
                )
            normalized: dict[str, float] = {}
            for action_id, value in self.probability_by_action.items():
                _require_text("probability_by_action のキー", action_id, MAX_ID_LENGTH)
                # 有限性と範囲は validate_result で probability_out_of_range として拒否するため、ここでは型だけを見る。
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise DecisionContractError(
                        "invalid_value",
                        "probability_by_action の値は数値である必要があります",
                    )
                normalized[action_id] = float(value)
            object.__setattr__(self, "probability_by_action", normalized)
        if self.confidence is not None:
            confidence = _require_number("confidence", self.confidence)
            if not 0.0 <= confidence <= 1.0:
                raise DecisionContractError(
                    "invalid_value", "confidence は0以上1以下にしてください"
                )
        if self.confidence is None and self.confidence_calibrated:
            raise DecisionContractError(
                "invalid_value", "確信度が無いのに校正済みとは指定できません"
            )
        if self.reason is not None:
            _require_text("reason", self.reason, MAX_TEXT_LENGTH, allow_empty=True)

    # {
    #   "責務": "結果をJSONへ変換する。任意項目は無い時に出さない",
    #   "処理": ["必須項目を入れる", "値がある任意項目だけを追加する"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSONへ変換できる結果"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "request_id": self.request_id,
            "snapshot_id": self.snapshot_id,
            "turn_id": self.turn_id,
            "provider_id": self.provider_id,
            "selected_action_id": self.selected_action_id,
            "confidence_calibrated": self.confidence_calibrated,
            "latency_ms": self.latency_ms,
        }
        if self.probability_by_action is not None:
            data["probability_by_action"] = dict(self.probability_by_action)
        if self.confidence is not None:
            data["confidence"] = self.confidence
        if self.reason is not None:
            data["reason"] = self.reason
        return data

    # {
    #   "責務": "JSONの辞書から結果を読み込み、未知の項目を拒否する（自由座標の混入を止める）",
    #   "処理": ["未知の項目を拒否する", "必須項目を読む", "任意項目は無ければNoneにする"],
    #   "引数": {"data": "結果のJSON辞書"},
    #   "戻り値": {"CandidateDecisionResult": "検査済みの結果"}
    # }
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CandidateDecisionResult:
        _check_known_keys(data, set(_RESULT_KEYS))
        try:
            return cls(
                request_id=data["request_id"],
                snapshot_id=data["snapshot_id"],
                turn_id=data["turn_id"],
                provider_id=data["provider_id"],
                selected_action_id=data["selected_action_id"],
                confidence_calibrated=data["confidence_calibrated"],
                latency_ms=data["latency_ms"],
                probability_by_action=data.get("probability_by_action"),
                confidence=data.get("confidence"),
                reason=data.get("reason"),
            )
        except KeyError as error:
            raise DecisionContractError(
                "invalid_value", f"必須項目がありません: {error.args[0]}"
            ) from error


_RESULT_KEYS = (
    "request_id",
    "snapshot_id",
    "turn_id",
    "provider_id",
    "selected_action_id",
    "confidence_calibrated",
    "latency_ms",
    "probability_by_action",
    "confidence",
    "reason",
)


# {
#   "責務": "Providerの応答を要求・Providerの能力と照合し、一つでも違反があれば拒否する",
#   "処理": [
#     "要求との識別子の一致を確かめる（古いsnapshot・turnを拒否）",
#     "Providerの識別子と判断の種類が宣言と一致するか確かめる",
#     "選んだ候補が許可された候補か確かめる",
#     "確率を返せる能力があるか、キーが許可候補の中か、値が0〜1か、合計が1かを確かめる",
#     "校正済みの確信度を返せる能力があるか確かめる",
#     "応答時間が期限以内か確かめる"
#   ],
#   "引数": {
#     "capability": "Providerが宣言した能力",
#     "request": "Coreが渡した要求",
#     "result": "Providerの応答"
#   },
#   "戻り値": [],
#   "エラー": {"DecisionContractError": "拒否理由のcodeを持つ（stale_or_mismatched_binding・action_not_allowed・capability_mismatch・probability_*・deadline_exceeded・limit_exceeded）"}
# }
def validate_result(
    capability: ProviderCapability,
    request: CandidateDecisionRequest,
    result: CandidateDecisionResult,
) -> None:
    if (
        result.request_id != request.request_id
        or result.snapshot_id != request.snapshot_id
        or result.turn_id != request.turn_id
    ):
        raise DecisionContractError(
            "stale_or_mismatched_binding",
            "要求または観測・手番が一致しません（古い応答の可能性）",
        )
    if result.provider_id != capability.provider_id:
        raise DecisionContractError(
            "capability_mismatch", "応答したProviderが宣言と一致しません"
        )
    if request.decision_capability not in capability.decision_capabilities:
        raise DecisionContractError(
            "capability_mismatch", "Providerが要求された判断の種類を宣言していません"
        )
    if result.selected_action_id not in request.allowed_action_ids:
        raise DecisionContractError(
            "action_not_allowed", "選んだ候補が許可された候補ではありません"
        )
    if result.probability_by_action is not None:
        _validate_probability(capability, request, result.probability_by_action)
    if result.confidence_calibrated and not capability.supports_calibrated_confidence:
        raise DecisionContractError(
            "capability_mismatch", "Providerは校正済みの確信度を宣言していません"
        )
    if result.latency_ms > request.deadline_ms:
        raise DecisionContractError("deadline_exceeded", "応答時間が期限を超えました")


# {
#   "責務": "確率分布の能力・キー・値・合計を検査する",
#   "処理": ["能力が無ければ拒否する", "件数が上限を超えれば拒否する", "キーが許可候補の中か確かめる", "値が有限かつ0〜1か確かめる", "合計が1に十分近いか確かめる"],
#   "引数": {"capability": "Providerの能力", "request": "要求", "probabilities": "候補ごとの確率"},
#   "戻り値": []
# }
def _validate_probability(
    capability: ProviderCapability,
    request: CandidateDecisionRequest,
    probabilities: dict[str, float],
) -> None:
    if not capability.supports_probability_distribution:
        raise DecisionContractError(
            "capability_mismatch", "Providerは確率分布を宣言していません"
        )
    if len(probabilities) > len(request.allowed_action_ids):
        raise DecisionContractError(
            "limit_exceeded", "確率分布の件数が許可候補数を超えています"
        )
    allowed = set(request.allowed_action_ids)
    for action_id, value in probabilities.items():
        if action_id not in allowed:
            raise DecisionContractError(
                "probability_key_not_allowed",
                "確率分布に許可されていない候補があります",
            )
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise DecisionContractError(
                "probability_out_of_range", "確率は0以上1以下の有限の数にしてください"
            )
    if abs(sum(probabilities.values()) - 1.0) > PROBABILITY_SUM_TOLERANCE:
        raise DecisionContractError(
            "probability_sum_mismatch", "確率の合計が1になりません"
        )


# {
#   "責務": "検証を通った応答を、既存のActionDecisionへ写して既存のDecisionVerifierへ渡せる形にする",
#   "処理": ["validate_resultで検証する", "選んだ候補・理由（無ければ空文字）・Provider・snapshotを写す", "確率と確信度はActionDecisionへ入れない"],
#   "引数": {
#     "capability": "Providerの能力",
#     "request": "要求",
#     "result": "Providerの応答"
#   },
#   "戻り値": {"ActionDecision": "既存の判断記録。実行の前にDecisionVerifierを通す"},
#   "エラー": {"DecisionContractError": "validate_resultと同じ拒否理由"}
# }
def to_action_decision(
    capability: ProviderCapability,
    request: CandidateDecisionRequest,
    result: CandidateDecisionResult,
) -> ActionDecision:
    validate_result(capability, request, result)
    return ActionDecision(
        action_id=result.selected_action_id,
        reason=result.reason or "",
        provider=result.provider_id,
        snapshot_id=result.snapshot_id,
    )
