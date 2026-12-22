"""Experienceの保存価値を、provenance付きの RetentionValueVector として計算する（Issue #793）。

LLMを使わず、既存metadataの数値や列挙値から決定論的に各軸を求める。
unknown（None）は0と区別し、保存コスト・成果物種別・privacy・ageは価値に含めない。
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

VALUE_SCHEMA_VERSION = 1
VALUE_POLICY_VERSION = "retention-value-v1"
MAX_SOURCE_REFS = 32
MAX_SOURCE_REF_LENGTH = 256
MAX_JUDGEMENTS = 16
MAX_BUCKET_COUNT = 1_000_000_000
REGRESSION_SATURATION_REFS = 3
FAILURE_SEVERITY_SHARE = 0.7
REPRODUCIBILITY_KEYS = ("seed", "frame", "artifact", "version")
SCORED_AXES = (
    "rarity",
    "failure_value",
    "disagreement",
    "regression_value",
    "reproducibility",
    "diversity_contribution",
)
EVENT_SEVERITY_WEIGHTS = MappingProxyType(
    {
        "none": 0.0,
        "no_effect": 0.2,
        "recovery": 0.6,
        "safety_reject": 0.8,
        "failure": 1.0,
    }
)
_METADATA_KEYS = frozenset(
    {
        "bucket_count",
        "event_severity",
        "judgements",
        "regression_refs",
        "reproducibility",
        "nearest_distance",
        "source_refs",
    }
)
_FORBIDDEN_METADATA_KEYS = frozenset(
    {"storage_cost_bytes", "artifact_type", "privacy_class", "age_ms"}
)


# {
#   "責務": "RetentionValueError: 価値の入力・vector・policyが契約外であることを呼出元へ通知する",
#   "フィールド": "なし: ValueErrorの理由文だけを持つ"
# }
class RetentionValueError(ValueError):
    """Retention valueの入力が契約外であることを示す。"""


# {
#   "責務": "0以上1以下の有限な数、またはunknown(None)だけを受け付ける",
#   "処理": ["Noneはそのまま返す", "boolと非数値を拒否する", "NaN・無限大・範囲外を拒否する"],
#   "引数": {"name": "エラー文に出す項目名", "value": "検査する値"},
#   "戻り値": "検査済みのfloat、またはNone"
# }
def _unit_or_none(name: str, value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RetentionValueError(f"{name} は数値かunknown(None)である必要があります")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise RetentionValueError(f"{name} は0以上1以下の有限な値である必要があります")
    return number


# {
#   "責務": "値を0以上1以下に収める",
#   "処理": ["下限0未満を0にする", "上限1超を1にする"],
#   "引数": {"value": "0以上1以下でないことがある値"},
#   "戻り値": "0以上1以下のfloat"
# }
def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


# {
#   "責務": "出典参照の列を、件数と長さの上限つきで検証する",
#   "処理": ["列であることと件数（1以上32以下）を確認する", "各要素が空でない文字列で256文字以下か確認する"],
#   "引数": {"value": "出典参照の列"},
#   "戻り値": "検証済みの出典参照のタプル"
# }
def _source_refs(value: object) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise RetentionValueError("source_refs は文字列の列である必要があります")
    if not 1 <= len(value) <= MAX_SOURCE_REFS:
        raise RetentionValueError(
            f"source_refs は1件以上{MAX_SOURCE_REFS}件以下である必要があります"
        )
    refs: list[str] = []
    for ref in value:
        if (
            not isinstance(ref, str)
            or not ref.strip()
            or len(ref) > MAX_SOURCE_REF_LENGTH
        ):
            raise RetentionValueError(
                "source_refs の各要素は空でない文字列で、長さは256文字以下である必要があります"
            )
        refs.append(ref)
    return tuple(refs)


# {
#   "責務": "bucket内頻度から希少性（逆数）を求める。未知はNoneのまま返す",
#   "処理": ["Noneならunknownとして返す", "intの範囲を検査する", "1/件数を0〜1に収める"],
#   "引数": {"value": "同じbucketの件数（正の整数）またはNone"},
#   "戻り値": "希少性のfloat、またはNone"
# }
def _rarity(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise RetentionValueError(
            "bucket_count は整数かunknown(None)である必要があります"
        )
    if not 1 <= value <= MAX_BUCKET_COUNT:
        raise RetentionValueError(
            f"bucket_count は1以上{MAX_BUCKET_COUNT}以下である必要があります"
        )
    return _clamp01(1.0 / value)


# {
#   "責務": "event種別の重大度を固定表の重みに変換する。未知の種別は拒否する",
#   "処理": ["Noneならunknownとして返す", "文字列で固定表にあるか確認する", "表の重みを返す"],
#   "引数": {"value": "event_severity の文字列またはNone"},
#   "戻り値": "0〜1の重大度、またはNone"
# }
def _severity(value: object) -> float | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in EVENT_SEVERITY_WEIGHTS:
        raise RetentionValueError(
            f"event_severity は {sorted(EVENT_SEVERITY_WEIGHTS)} のいずれかである必要があります"
        )
    return EVENT_SEVERITY_WEIGHTS[value]


# {
#   "責務": "再現に必要な4要素（seed・frame・artifact・version）の揃い具合を0〜1で求める",
#   "処理": ["Noneならunknownとして返す", "キーが4要素と完全一致するか確認する", "いずれかがNoneならunknownとする", "真の数を要素数で割る"],
#   "引数": {"value": "キーが再現要素名、値がbool・Noneの辞書、またはNone"},
#   "戻り値": "再現性のfloat、またはNone"
# }
def _reproducibility(value: object) -> float | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != set(REPRODUCIBILITY_KEYS):
        raise RetentionValueError(
            f"reproducibility は {list(REPRODUCIBILITY_KEYS)} の全キーを持つ辞書である必要があります"
        )
    flags = [value[key] for key in REPRODUCIBILITY_KEYS]
    if any(flag is not None and not isinstance(flag, bool) for flag in flags):
        raise RetentionValueError(
            "reproducibility の値は bool かNone である必要があります"
        )
    if any(flag is None for flag in flags):
        return None
    return sum(1 for flag in flags if flag) / len(REPRODUCIBILITY_KEYS)


# {
#   "責務": "複数の判定者のラベルから不一致量を求める。2件未満は不一致を測れないためunknownとする",
#   "処理": ["Noneまたは2件未満ならNoneを返す", "件数の上限と各要素が空でない文字列かを検査する", "最多ラベルの割合の補数を不一致量とする"],
#   "引数": {"value": "判定ラベルの列（認識器・provider・評価器の結果）またはNone"},
#   "戻り値": "不一致量のfloat、またはNone"
# }
def _disagreement(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise RetentionValueError("judgements は文字列の列かNone である必要があります")
    if len(value) > MAX_JUDGEMENTS:
        raise RetentionValueError(
            f"judgements は{MAX_JUDGEMENTS}件以下である必要があります"
        )
    if any(not isinstance(label, str) or not label for label in value):
        raise RetentionValueError(
            "judgements の各要素は空でない文字列である必要があります"
        )
    if len(value) < 2:
        return None
    most_common = Counter(value).most_common(1)[0][1]
    return _clamp01(1.0 - most_common / len(value))


# {
#   "責務": "Regression/Test Familyが参照する件数を、飽和つきの0〜1に変換する",
#   "処理": ["Noneならunknownとして返す", "0以上の整数か検査する", "件数を飽和件数で割って1で止める"],
#   "引数": {"value": "参照しているregressionケースの件数、またはNone"},
#   "戻り値": "regression価値のfloat、またはNone"
# }
def _regression(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RetentionValueError(
            "regression_refs は0以上の整数かunknown(None)である必要があります"
        )
    return min(1.0, value / REGRESSION_SATURATION_REFS)


# {
#   "責務": "RetentionValueVectorの1件分の値を保持し、範囲と整合を保証する",
#   "フィールド": [
#     "rarity: 同じbucketの希少性（0〜1、Noneはunknown）",
#     "failure_value: 失敗・回復などの重大度と再現性の合成（0〜1、Noneはunknown）",
#     "disagreement: 判定者間の不一致量（0〜1、Noneはunknown）",
#     "regression_value: regressionケースからの参照量（0〜1、Noneはunknown）",
#     "reproducibility: 再現に必要な要素の揃い具合（0〜1、Noneはunknown）",
#     "diversity_contribution: 近傍との距離（0〜1、Noneはunknown。最終選択時に更新可能）",
#     "confidence: 既知の軸数÷評価軸数（0〜1）",
#     "evidence_count: 既知の軸数（0〜6）",
#     "source_refs: 値の根拠になった出典参照（1〜32件）",
#     "policy_version: 計算規則のversion",
#     "training_value_hint: #169のtraining_valueを任意に渡す別軸（0〜1、Noneは未提供）。scoreには含めない"
#   ]
# }
@dataclass(frozen=True)
class RetentionValueVector:
    rarity: float | None
    failure_value: float | None
    disagreement: float | None
    regression_value: float | None
    reproducibility: float | None
    diversity_contribution: float | None
    confidence: float
    evidence_count: int
    source_refs: tuple[str, ...]
    policy_version: str = VALUE_POLICY_VERSION
    training_value_hint: float | None = None

    # {
    #   "責務": "各軸・confidence・evidence_countの範囲と相互の整合を検証し、正規化する",
    #   "処理": ["各軸を0〜1またはNoneに正規化する", "confidenceを検査する", "evidence_countと既知軸数の一致を確認する", "source_refsとpolicy_versionを検査する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        for name in SCORED_AXES:
            object.__setattr__(self, name, _unit_or_none(name, getattr(self, name)))
        object.__setattr__(
            self,
            "training_value_hint",
            _unit_or_none("training_value_hint", self.training_value_hint),
        )
        confidence = _unit_or_none("confidence", self.confidence)
        if confidence is None:
            raise RetentionValueError("confidence は unknown にできません")
        object.__setattr__(self, "confidence", confidence)
        if isinstance(self.evidence_count, bool) or not isinstance(
            self.evidence_count, int
        ):
            raise RetentionValueError("evidence_count は整数である必要があります")
        known = sum(1 for name in SCORED_AXES if getattr(self, name) is not None)
        if self.evidence_count != known:
            raise RetentionValueError(
                "evidence_count は既知の軸数と一致する必要があります"
            )
        if not math.isclose(self.confidence, known / len(SCORED_AXES)):
            raise RetentionValueError(
                "confidence は既知の軸数÷評価軸数と一致する必要があります"
            )
        object.__setattr__(self, "source_refs", _source_refs(self.source_refs))
        if not isinstance(self.policy_version, str) or not self.policy_version:
            raise RetentionValueError(
                "policy_version は空でない文字列である必要があります"
            )

    # {
    #   "責務": "vectorをschema（config/retention_value_v1.schema.json）に合う辞書へ変換する",
    #   "処理": ["各軸をそのまま並べる（unknownはnull）", "schema_versionを付ける", "source_refsを配列にする"],
    #   "引数": {},
    #   "戻り値": {"辞書": "JSONへ出せる値のみを持つvectorの表現"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"schema_version": VALUE_SCHEMA_VERSION}
        data["policy_version"] = self.policy_version
        for name in SCORED_AXES:
            data[name] = getattr(self, name)
        data["training_value_hint"] = self.training_value_hint
        data["confidence"] = self.confidence
        data["evidence_count"] = self.evidence_count
        data["source_refs"] = list(self.source_refs)
        return data


# {
#   "責務": "単一metadataから決定論的にRetentionValueVectorを計算する",
#   "処理": ["保存コストなど禁止キーと未知キーを拒否する", "source_refsの必須を確認する", "各軸を固定規則で計算する", "既知軸数からconfidenceとevidence_countを決める"],
#   "引数": {
#     "metadata": "1件のExperienceのmetadata。キーはbucket_count・event_severity・judgements・regression_refs・reproducibility・nearest_distance・source_refs（すべて任意、source_refsのみ必須）",
#     "training_value_hint": "#169のtraining_valueを渡す任意ヒント（0〜1またはNone）。他軸の計算には使わない"
#   },
#   "戻り値": {"vector": "計算済みのRetentionValueVector"}
# }
def compute_retention_value(
    metadata: Mapping[str, Any], *, training_value_hint: float | None = None
) -> RetentionValueVector:
    if not isinstance(metadata, Mapping):
        raise RetentionValueError("metadata は辞書である必要があります")
    forbidden = sorted(str(key) for key in metadata if key in _FORBIDDEN_METADATA_KEYS)
    if forbidden:
        raise RetentionValueError(
            f"保存コスト・種別・privacy・ageは価値の入力に含めません: {forbidden}"
        )
    unknown = sorted(str(key) for key in metadata if key not in _METADATA_KEYS)
    if unknown:
        raise RetentionValueError(f"未知のmetadataキーは拒否します: {unknown}")
    if "source_refs" not in metadata:
        raise RetentionValueError("source_refs は必須です")

    severity = _severity(metadata.get("event_severity"))
    reproducibility = _reproducibility(metadata.get("reproducibility"))
    failure_value = (
        None
        if severity is None or reproducibility is None
        else _clamp01(
            FAILURE_SEVERITY_SHARE * severity
            + (1.0 - FAILURE_SEVERITY_SHARE) * reproducibility
        )
    )
    scored = {
        "rarity": _rarity(metadata.get("bucket_count")),
        "failure_value": failure_value,
        "disagreement": _disagreement(metadata.get("judgements")),
        "regression_value": _regression(metadata.get("regression_refs")),
        "reproducibility": reproducibility,
        "diversity_contribution": _unit_or_none(
            "nearest_distance", metadata.get("nearest_distance")
        ),
    }
    known = sum(1 for value in scored.values() if value is not None)
    return RetentionValueVector(
        **scored,
        confidence=known / len(SCORED_AXES),
        evidence_count=known,
        source_refs=_source_refs(metadata["source_refs"]),
        training_value_hint=_unit_or_none("training_value_hint", training_value_hint),
    )


DEFAULT_RETENTION_VALUE_POLICY_VERSION = "retention-value-policy-v1"


# {
#   "責務": "RetentionValuePolicyの重み・下限・上限が契約内であることを呼出元へ知らせる",
#   "フィールド": "なし: ValueErrorの理由文だけを持つ"
# }
class RetentionPolicyError(RetentionValueError):
    """Retention value policyが契約外であることを示す。"""


# {
#   "責務": "価値vectorを削除順へ使うための、versioned な重み・下限・上限を1つの不変値として固定する",
#   "フィールド": [
#     "version: policyのversion（vectorのpolicy_versionとは別に記録する）",
#     "weights: 評価軸ごとの非負の重み（合計は正）。training_value_hintは含めない",
#     "floors: 軸ごとの下限（0〜1、既定0）",
#     "caps: 軸ごとの上限（0〜1、既定1）。下限以上であること"
#   ]
# }
@dataclass(frozen=True)
class RetentionValuePolicy:
    version: str
    weights: Mapping[str, float]
    floors: Mapping[str, float]
    caps: Mapping[str, float]

    # {
    #   "責務": "policyの各項目を検証し、辞書を読み取り専用に固定する",
    #   "処理": ["versionを検査する", "重みは評価軸名・非負・合計が正かを確認し、合計が有限かも確認する", "下限・上限は軸名と0〜1、下限≦上限を確認する", "辞書を読み取り専用にする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version:
            raise RetentionPolicyError(
                "policy version は空でない文字列である必要があります"
            )
        weights = _axis_mapping("weights", self.weights)
        if any(weight < 0 for weight in weights.values()) or sum(weights.values()) <= 0:
            raise RetentionPolicyError("weights は非負で、合計が正である必要があります")
        if not math.isfinite(sum(weights.values())):
            raise RetentionPolicyError("weights の合計は有限な値である必要があります")
        floors = _axis_mapping("floors", self.floors, default=0.0)
        caps = _axis_mapping("caps", self.caps, default=1.0)
        for axis in SCORED_AXES:
            if not floors[axis] <= caps[axis]:
                raise RetentionPolicyError(
                    f"{axis} の下限は上限以下である必要があります"
                )
        object.__setattr__(self, "weights", MappingProxyType(weights))
        object.__setattr__(self, "floors", MappingProxyType(floors))
        object.__setattr__(self, "caps", MappingProxyType(caps))


# {
#   "責務": "policyの辞書を評価軸名と数値の表に検証して変換する",
#   "処理": ["辞書であることと未知の軸名がないことを確認する", "未指定の軸に既定値を入れる", "数値を有限な実数として検査する"],
#   "引数": {
#     "name": "エラー文に出す項目名",
#     "table": "軸名から数値への辞書",
#     "default": "未指定の軸に入れる既定値（重みは必須のためNone）"
#   },
#   "戻り値": "全評価軸を持つ辞書"
# }
def _axis_mapping(
    name: str, table: Mapping[str, float], default: float | None = None
) -> dict[str, float]:
    if not isinstance(table, Mapping):
        raise RetentionPolicyError(f"{name} は辞書である必要があります")
    unknown = sorted(str(key) for key in table if key not in SCORED_AXES)
    if unknown:
        raise RetentionPolicyError(f"{name} に未知の評価軸があります: {unknown}")
    result: dict[str, float] = {}
    for axis in SCORED_AXES:
        if axis in table:
            value = table[axis]
        elif default is not None:
            value = default
        else:
            raise RetentionPolicyError(f"{name} に {axis} がありません")
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise RetentionPolicyError(f"{name}.{axis} は有限な数である必要があります")
        number = float(value)
        if name == "weights":
            if number < 0:
                raise RetentionPolicyError(f"{name}.{axis} は非負である必要があります")
        elif not 0.0 <= number <= 1.0:
            raise RetentionPolicyError(
                f"{name}.{axis} は0以上1以下である必要があります"
            )
        result[axis] = number
    return result


DEFAULT_RETENTION_VALUE_POLICY = RetentionValuePolicy(
    version=DEFAULT_RETENTION_VALUE_POLICY_VERSION,
    weights={
        "rarity": 1.0,
        "failure_value": 1.0,
        "disagreement": 1.0,
        "regression_value": 1.0,
        "reproducibility": 0.5,
        "diversity_contribution": 1.0,
    },
    floors={},
    caps={},
)
_LOCKS_KEEP = (
    "protected",
    "pinned",
    "live_reference",
    "legal_restriction",
    "user_keep",
)
_LOCKS_DELETE = ("privacy_delete_required", "user_delete")


# {
#   "責務": "価値scoreで上書きできない保護・privacy・ユーザー指示のフラグを表す",
#   "フィールド": [
#     "protected: Protected/pinned扱いの保護",
#     "pinned: ユーザーまたは運用によるpin",
#     "live_reference: 生存中の参照がある",
#     "legal_restriction: 法的・規約上の保持制限",
#     "user_keep: ユーザーの明示的な保持指示",
#     "privacy_delete_required: privacy上の削除義務",
#     "user_delete: ユーザーの明示的な削除指示"
#   ]
# }
@dataclass(frozen=True)
class HardProtection:
    protected: bool = False
    pinned: bool = False
    live_reference: bool = False
    legal_restriction: bool = False
    user_keep: bool = False
    privacy_delete_required: bool = False
    user_delete: bool = False

    # {
    #   "責務": "各フラグが真偽値であることを確かめる",
    #   "処理": ["全フィールドをbool必須で検査する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        for name in _LOCKS_KEEP + _LOCKS_DELETE:
            if not isinstance(getattr(self, name), bool):
                raise RetentionValueError(f"{name} は bool である必要があります")


# {
#   "責務": "保存コストと成果物の属性を、価値とは別の選択Policy入力として保持する",
#   "フィールド": [
#     "storage_cost_bytes: 保存に使うbyte数（0以上）。価値scoreには使わない",
#     "artifact_type: 成果物の種別（空でない文字列）",
#     "privacy_class: privacy区分（空でない文字列）",
#     "age_ms: 登録からの経過ms（0以上）"
#   ]
# }
@dataclass(frozen=True)
class RetentionCost:
    storage_cost_bytes: int
    artifact_type: str
    privacy_class: str
    age_ms: int

    # {
    #   "責務": "コストの各項目を検証する",
    #   "処理": ["byteとmsが0以上の整数か確認する", "種別とprivacy区分が空でない文字列か確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        for name in ("storage_cost_bytes", "age_ms"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise RetentionValueError(f"{name} は0以上の整数である必要があります")
        for name in ("artifact_type", "privacy_class"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise RetentionValueError(
                    f"{name} は空でない文字列である必要があります"
                )


# {
#   "責務": "policyによるvectorの投影結果と、強制条件を1つにまとめて選択層へ渡す",
#   "フィールド": [
#     "policy_version: 投影に使ったpolicyのversion",
#     "score: 既知の軸の重み付き平均（0〜1）。既知の軸がなければNone（0ではない）",
#     "known_weight_ratio: 既知の軸の重みが全体に占める割合（0〜1）",
#     "forced_action: keep・delete・None。保護やprivacyの条件が優先し、scoreでは覆さない",
#     "keep_reasons: keepを強制した条件名",
#     "delete_reasons: deleteを強制した条件名",
#     "cost: 価値とは別に渡された保存コスト（scoreには使わない）"
#   ]
# }
@dataclass(frozen=True)
class RetentionProjection:
    policy_version: str
    score: float | None
    known_weight_ratio: float
    forced_action: str | None
    keep_reasons: tuple[str, ...]
    delete_reasons: tuple[str, ...]
    cost: RetentionCost | None


# {
#   "責務": "vectorを、versioned policyで削除順に使える投影へ変換する。強制条件はscoreで覆さない",
#   "処理": ["保護フラグから強制条件を集める", "保持と削除の条件が同時に立つ場合は拒否する", "既知の軸だけを下限・上限で挟み重み付き平均を求める", "強制条件とコストを結果へ添える"],
#   "引数": {
#     "vector": "計算済みのRetentionValueVector",
#     "policy": "投影に使うRetentionValuePolicy（既定はDEFAULT_RETENTION_VALUE_POLICY）",
#     "protection": "強制条件のHardProtection（None なら既定の何も立たないHardProtection。None以外でHardProtection型でない値はRetentionValueError）",
#     "cost": "保存コストのRetentionCost（任意、scoreには入れない）"
#   },
#   "戻り値": {"projection": "投影結果のRetentionProjection"}
# }
def project_retention_value(
    vector: RetentionValueVector,
    policy: RetentionValuePolicy = DEFAULT_RETENTION_VALUE_POLICY,
    *,
    protection: HardProtection | None = None,
    cost: RetentionCost | None = None,
) -> RetentionProjection:
    if not isinstance(vector, RetentionValueVector):
        raise RetentionValueError("vector は RetentionValueVector である必要があります")
    if not isinstance(policy, RetentionValuePolicy):
        raise RetentionPolicyError(
            "policy は RetentionValuePolicy である必要があります"
        )
    if cost is not None and not isinstance(cost, RetentionCost):
        raise RetentionValueError("cost は RetentionCost である必要があります")
    if protection is not None and not isinstance(protection, HardProtection):
        raise RetentionValueError(
            "protection は HardProtection または None である必要があります"
        )
    locks = HardProtection() if protection is None else protection
    keep_reasons = tuple(name for name in _LOCKS_KEEP if getattr(locks, name))
    delete_reasons = tuple(name for name in _LOCKS_DELETE if getattr(locks, name))
    if keep_reasons and delete_reasons:
        raise RetentionValueError(
            f"保持と削除の強制条件が同時に立っています: keep={list(keep_reasons)} delete={list(delete_reasons)}"
        )
    forced = "delete" if delete_reasons else "keep" if keep_reasons else None

    total_weight = sum(policy.weights.values())
    numerator = 0.0
    known_weight = 0.0
    for axis in SCORED_AXES:
        value = getattr(vector, axis)
        if value is None:
            continue
        bounded = min(policy.caps[axis], max(policy.floors[axis], value))
        numerator += policy.weights[axis] * bounded
        known_weight += policy.weights[axis]
    score = None if known_weight == 0 else numerator / known_weight
    return RetentionProjection(
        policy_version=policy.version,
        score=score,
        known_weight_ratio=known_weight / total_weight,
        forced_action=forced,
        keep_reasons=keep_reasons,
        delete_reasons=delete_reasons,
        cost=cost,
    )
