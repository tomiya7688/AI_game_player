"""Issue #554: 相関を考慮した証拠の統合と、衝突・再観測の判定。

複数の認識手法の結果を、同じ出所は1票にして1つの値へまとめます。
点数は確率ではなく相対的な値です。画面もOS入力も扱わない純粋な部品で、行動や許可は返しません。
"""

from dataclasses import asdict, dataclass, replace
from enum import Enum
from math import isfinite

from ai_game_player.knowledge_scope import validate_identifier
from ai_game_player.method_reliability import (
    MethodEvidence,
    MethodKey,
    MethodReliabilityTable,
    ReliabilityKind,
    group_evidence,
)

# 入力と失敗の上限。超えたら黙って切り捨てず ValueError にする。
MAX_INPUTS = 256
MAX_FAILURES = 256
MAX_VALUE_LENGTH = 512


# {
#   "責務": {"_require_unit": "0以上1以下の有限実数（bool除く）であることを検査する"},
#   "処理": ["型がintかfloatかを確かめる", "非有限値とfloatに収まらない整数を拒否する", "範囲を比べる"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型・有限性・範囲が不正"}
# }
def _require_unit(value: object, name: str) -> None:
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number")
    try:
        finite = isfinite(value)
    except OverflowError:
        # 巨大な整数はfloat化できない。呼出し側がValueErrorだけを扱えるようにそろえる
        finite = False
    if not finite:
        raise ValueError(f"{name} must be a finite number")
    if not 0 <= value <= 1:
        raise ValueError(f"{name} must be between 0 and 1")


# {
#   "責務": {"_require_bool": "真偽値そのものであることを検査する"},
#   "処理": ["型がboolかを確かめる"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型が不正"}
# }
def _require_bool(value: object, name: str) -> None:
    if type(value) is not bool:
        raise ValueError(f"{name} must be a bool")


# {
#   "責務": {"_round6": "点数を保存と比較に使う桁へ丸める"},
#   "処理": ["floatにしてから小数6桁へ丸める"],
#   "引数": {"value": "丸める値"},
#   "戻り値": {"float": "丸めた値"}
# }
def _round6(value: float) -> float:
    return round(float(value), 6)


# {
#   "責務": {"FailureReason": "手法が結果を返せなかった理由を固定語彙で表す"},
#   "フィールド": {"NO_RESULT": "結果なし", "ERROR": "エラー", "TIMEOUT": "時間切れ", "DEPENDENCY_MISSING": "依存の欠落"}
# }
class FailureReason(str, Enum):
    NO_RESULT = "no_result"
    ERROR = "error"
    TIMEOUT = "timeout"
    DEPENDENCY_MISSING = "dependency_missing"


# {
#   "責務": {"FusionStatus": "統合結果の状態を表す"},
#   "フィールド": {"ACCEPTED": "採用できる", "CONFLICT": "点差が小さい", "LOW_EVIDENCE": "点数が足りない", "UNCALIBRATED": "校正済みの裏付けが無い", "NO_EVIDENCE": "票が無い"}
# }
class FusionStatus(str, Enum):
    ACCEPTED = "accepted"
    CONFLICT = "conflict"
    LOW_EVIDENCE = "low_evidence"
    UNCALIBRATED = "uncalibrated"
    NO_EVIDENCE = "no_evidence"


# {
#   "責務": {"NextStep": "呼出し側が次に取る手順を表す"},
#   "フィールド": {"ACCEPT": "値を使う", "REOBSERVE": "もう一度観測する", "FALLBACK": "別の方法へ移る"}
# }
class NextStep(str, Enum):
    ACCEPT = "accept"
    REOBSERVE = "reobserve"
    FALLBACK = "fallback"


# {
#   "責務": {"ContributionReason": "入力1件が投票でどう扱われたかを表す"},
#   "フィールド": {"COUNTED": "票になった", "CORRELATED": "同じグループの別の入力が代表", "GROUP_TIE": "グループ内で値が割れて同点", "UNKNOWN_RELIABILITY": "信頼度が不明", "NO_SCORE": "scoreが無い", "ZERO_STRENGTH": "強さが0", "STALE": "古い画面世代"}
# }
class ContributionReason(str, Enum):
    COUNTED = "counted"
    CORRELATED = "correlated"
    GROUP_TIE = "group_tie"
    UNKNOWN_RELIABILITY = "unknown_reliability"
    NO_SCORE = "no_score"
    ZERO_STRENGTH = "zero_strength"
    STALE = "stale"


# {
#   "責務": {"FusionInput": "1手法の認識結果を表す"},
#   "フィールド": {"evidence": "結果の参照情報", "value": "認識した値（1〜512文字）", "temporal_consistency": "時間の一貫性（0〜1、任意）", "dangerous": "危険な内容か"}
# }
@dataclass(frozen=True, slots=True)
class FusionInput:
    evidence: MethodEvidence
    value: str
    temporal_consistency: float | None = None
    dangerous: bool = False

    # {
    #   "責務": {"__post_init__": "入力1件の型と範囲を検査する"},
    #   "処理": ["証拠の型、値の長さ、一貫性の範囲、危険フラグの型を確かめる"],
    #   "引数": {"self": "構築中の入力"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・範囲が不正"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.evidence, MethodEvidence):
            raise ValueError("evidence must be a MethodEvidence")
        if type(self.value) is not str or not 1 <= len(self.value) <= MAX_VALUE_LENGTH:
            raise ValueError(f"value must be a str of 1..{MAX_VALUE_LENGTH} characters")
        if self.temporal_consistency is not None:
            _require_unit(self.temporal_consistency, "temporal_consistency")
        _require_bool(self.dangerous, "dangerous")


# {
#   "責務": {"FusionFailure": "実行したが結果を返せなかった手法を表す"},
#   "フィールド": {"method": "手法キー", "reason": "失敗の理由"}
# }
@dataclass(frozen=True, slots=True)
class FusionFailure:
    method: MethodKey
    reason: FailureReason

    # {
    #   "責務": {"__post_init__": "手法と理由の型を検査する"},
    #   "処理": ["MethodKeyとFailureReasonかを確かめる"],
    #   "引数": {"self": "構築中の失敗"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型が不正"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.method, MethodKey):
            raise ValueError("method must be a MethodKey")
        if not isinstance(self.reason, FailureReason):
            raise ValueError("reason must be a FailureReason")


# {
#   "責務": {"FusionPolicy": "版付きの採用条件を表す（既定値は測定で決めた値ではない）"},
#   "フィールド": {"version": "方針の版", "accept_threshold": "採用に必要な点数", "conflict_margin": "衝突とみなさない最小の点差", "require_calibrated_support": "校正済みの裏付けを必須にするか"}
# }
@dataclass(frozen=True, slots=True)
class FusionPolicy:
    version: str
    accept_threshold: float = 0.7
    conflict_margin: float = 0.2
    require_calibrated_support: bool = False

    # {
    #   "責務": {"__post_init__": "方針の版・閾値・フラグを検査する"},
    #   "処理": ["版は識別子、閾値と点差は0〜1、フラグはboolかを確かめる"],
    #   "引数": {"self": "構築中の方針"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・範囲・識別子が不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.version, "version")
        _require_unit(self.accept_threshold, "accept_threshold")
        _require_unit(self.conflict_margin, "conflict_margin")
        _require_bool(self.require_calibrated_support, "require_calibrated_support")


# {
#   "責務": {"Contribution": "入力1件の扱いと強さの内訳を表す"},
#   "フィールド": {"evidence_id": "参照ID", "method": "手法キー", "value": "認識した値", "reason": "扱いの理由", "correlation_id": "相関グループID（staleはNone）", "reliability_kind": "信頼度の由来", "reliability": "信頼度", "score": "手法の自己申告値", "temporal_consistency": "時間の一貫性", "strength": "投票の強さ", "calibrated": "校正済みか"}
# }
@dataclass(frozen=True, slots=True)
class Contribution:
    evidence_id: str
    method: MethodKey
    value: str
    reason: ContributionReason
    correlation_id: str | None
    reliability_kind: ReliabilityKind
    reliability: float | None
    score: float | None
    temporal_consistency: float | None
    strength: float
    calibrated: bool

    # {
    #   "責務": {"to_dict": "扱いの全項目を辞書にする"},
    #   "処理": ["手法は5項目の辞書、列挙型は値の文字列で出す"],
    #   "引数": {"self": "扱い"},
    #   "戻り値": {"dict": "全項目を含む辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "evidence_id": self.evidence_id,
            "method": asdict(self.method),
            "value": self.value,
            "reason": self.reason.value,
            "correlation_id": self.correlation_id,
            "reliability_kind": self.reliability_kind.value,
            "reliability": self.reliability,
            "score": self.score,
            "temporal_consistency": self.temporal_consistency,
            "strength": self.strength,
            "calibrated": self.calibrated,
        }


# {
#   "責務": {"ValueScore": "値ごとの点数を表す"},
#   "フィールド": {"value": "値", "score": "点数（確率ではない）", "group_count": "投票した相関グループ数"}
# }
@dataclass(frozen=True, slots=True)
class ValueScore:
    value: str
    score: float
    group_count: int


# {
#   "責務": {"FusionResult": "統合の結果を表す（行動や許可は持たない）"},
#   "フィールド": {"status": "状態", "next_step": "次の手順", "value": "1位の値", "score": "1位の点数", "ranking": "値の順位", "contributions": "入力ごとの扱い（evidence_id順）", "failures": "失敗した手法", "conflict": "複数の値を観測したか", "calibrated_support": "1位の票が全て校正済みか", "dangerous": "危険な入力があるか", "policy_version": "方針の版", "table_version": "信頼度表の版"}
# }
@dataclass(frozen=True, slots=True)
class FusionResult:
    status: FusionStatus
    next_step: NextStep
    value: str | None
    score: float | None
    ranking: tuple[ValueScore, ...]
    contributions: tuple[Contribution, ...]
    failures: tuple[FusionFailure, ...]
    conflict: bool
    calibrated_support: bool
    dangerous: bool
    policy_version: str
    table_version: str

    # {
    #   "責務": {"to_dict": "結果の全項目を辞書にする"},
    #   "処理": ["列挙型は値の文字列、tupleは列、入れ子は辞書にする"],
    #   "引数": {"self": "結果"},
    #   "戻り値": {"dict": "全項目を含む辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "next_step": self.next_step.value,
            "value": self.value,
            "score": self.score,
            "ranking": [asdict(item) for item in self.ranking],
            "contributions": [item.to_dict() for item in self.contributions],
            "failures": [
                {"method": asdict(item.method), "reason": item.reason.value}
                for item in self.failures
            ],
            "conflict": self.conflict,
            "calibrated_support": self.calibrated_support,
            "dangerous": self.dangerous,
            "policy_version": self.policy_version,
            "table_version": self.table_version,
        }


# {
#   "責務": {"_failure_key": "失敗を並べ替えるためのキーを作る"},
#   "処理": ["手法の5項目はNoneを後ろに置いて並べ、最後に理由を比べる"],
#   "引数": {"failure": "失敗"},
#   "戻り値": {"tuple": "並べ替えキー"}
# }
def _failure_key(failure: FusionFailure) -> tuple[object, ...]:
    # Noneと文字列は直接比較できないため、有無と値の組にする
    parts = tuple(
        (item is None, item or "") for item in asdict(failure.method).values()
    )
    return (parts, failure.reason.value)


# {
#   "責務": {"_check_arguments": "統合の引数を検査する"},
#   "処理": ["型と件数を確かめる", "evidence_idの重複と、task・game_id・scene_idの混在を拒否する"],
#   "引数": {"inputs": "手法の結果", "table": "信頼度表", "policy": "採用条件", "failures": "失敗した手法"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型・件数超過・重複・混在"}
# }
def _check_arguments(
    inputs: object, table: object, policy: object, failures: object
) -> None:
    if type(inputs) is not tuple or len(inputs) > MAX_INPUTS:
        raise ValueError(f"inputs must be a tuple of at most {MAX_INPUTS} entries")
    if type(failures) is not tuple or len(failures) > MAX_FAILURES:
        raise ValueError(f"failures must be a tuple of at most {MAX_FAILURES} entries")
    if not isinstance(table, MethodReliabilityTable):
        raise ValueError("table must be a MethodReliabilityTable")
    if not isinstance(policy, FusionPolicy):
        raise ValueError("policy must be a FusionPolicy")
    if any(not isinstance(item, FusionInput) for item in inputs):
        raise ValueError("inputs must contain FusionInput only")
    if any(not isinstance(item, FusionFailure) for item in failures):
        raise ValueError("failures must contain FusionFailure only")
    if len({item.evidence.evidence_id for item in inputs}) != len(inputs):
        raise ValueError("duplicate evidence_id")
    # 1回の呼出しは1つの問いだけを扱う
    questions = {
        (item.evidence.task, item.evidence.game_id, item.evidence.scene_id)
        for item in inputs
    }
    if len(questions) > 1:
        raise ValueError("inputs must share task, game_id and scene_id")


# {
#   "責務": {"_assess": "入力1件の信頼度と強さを求め、投票前の扱いを作る"},
#   "処理": ["staleは信頼度を調べず強さ0にする", "信頼度表を引き、不明・scoreなし・強さ0を区別する", "校正済みかを判定する"],
#   "引数": {"item": "手法の結果", "table": "信頼度表", "correlation_id": "相関グループID（staleはNone）"},
#   "戻り値": {"Contribution": "扱い。強さが正の入力の理由は投票で決めるため仮にcorrelatedとする"}
# }
def _assess(
    item: FusionInput, table: MethodReliabilityTable, correlation_id: str | None
) -> Contribution:
    evidence = item.evidence
    kind = ReliabilityKind.UNKNOWN
    reliability = None
    strength = 0.0
    calibrated = False
    if correlation_id is None:
        reason = ContributionReason.STALE
    else:
        resolved = table.resolve(
            evidence.method,
            evidence.task,
            game_id=evidence.game_id,
            scene_id=evidence.scene_id,
        )
        kind = resolved.kind
        reliability = resolved.value
        calibrated = (
            kind is ReliabilityKind.CALIBRATED and evidence.declares_calibration
        )
        if reliability is None:
            reason = ContributionReason.UNKNOWN_RELIABILITY
        elif evidence.score is None:
            reason = ContributionReason.NO_SCORE
        else:
            consistency = item.temporal_consistency
            strength = _round6(
                reliability
                * evidence.score
                * (1 if consistency is None else consistency)
            )
            reason = (
                ContributionReason.CORRELATED
                if strength > 0
                else ContributionReason.ZERO_STRENGTH
            )
    return Contribution(
        evidence_id=evidence.evidence_id,
        method=evidence.method,
        value=item.value,
        reason=reason,
        correlation_id=correlation_id,
        reliability_kind=kind,
        reliability=reliability,
        score=evidence.score,
        temporal_consistency=item.temporal_consistency,
        strength=strength,
        calibrated=calibrated,
    )


# {
#   "責務": {"fuse_evidence": "複数の手法の結果を相関を考慮して1つの値へまとめ、次の手順を返す"},
#   "処理": ["引数を検査し、相関グループとstaleを求める", "入力ごとの強さを決め、グループごとに最大1票を選ぶ", "値ごとの点数と順位を求め、衝突・閾値・校正の順に状態を判定する"],
#   "引数": {"inputs": "手法の結果のtuple", "table": "信頼度表", "policy": "採用条件", "current_frame_generation": "現在の画面世代", "failures": "失敗した手法のtuple"},
#   "戻り値": {"FusionResult": "統合結果"},
#   "エラー": {"ValueError": "型・範囲・件数超過・重複・混在"}
# }
def fuse_evidence(
    inputs: tuple[FusionInput, ...],
    *,
    table: MethodReliabilityTable,
    policy: FusionPolicy,
    current_frame_generation: int,
    failures: tuple[FusionFailure, ...] = (),
) -> FusionResult:
    _check_arguments(inputs, table, policy, failures)
    correlation = group_evidence(
        tuple(item.evidence for item in inputs),
        current_frame_generation=current_frame_generation,
    )
    group_ids = {
        evidence_id: group.correlation_id
        for group in correlation.groups
        for evidence_id in group.evidence_ids
    }
    contributions = {
        item.evidence.evidence_id: _assess(
            item, table, group_ids.get(item.evidence.evidence_id)
        )
        for item in inputs
    }

    # グループごとに1票。掛け算の順序が入力順に左右されないよう、グループの順に集める
    votes: dict[str, list[float]] = {}
    counted: list[Contribution] = []
    for group in correlation.groups:
        positive = [
            contributions[evidence_id]
            for evidence_id in group.evidence_ids
            if contributions[evidence_id].strength > 0
        ]
        if not positive:
            continue
        best = max(item.strength for item in positive)
        leaders = [item for item in positive if item.strength == best]
        if len({item.value for item in leaders}) > 1:
            for item in positive:
                contributions[item.evidence_id] = replace(
                    item, reason=ContributionReason.GROUP_TIE
                )
            continue
        # evidence_idsは昇順なので、先頭が代表になる
        representative = replace(leaders[0], reason=ContributionReason.COUNTED)
        contributions[representative.evidence_id] = representative
        counted.append(representative)
        votes.setdefault(representative.value, []).append(best)

    scores: list[ValueScore] = []
    for value, strengths in votes.items():
        remaining = 1.0
        for strength in strengths:
            remaining *= 1 - strength
        scores.append(ValueScore(value, _round6(1 - remaining), len(strengths)))
    ranking = tuple(sorted(scores, key=lambda item: (-item.score, item.value)))

    # 観測した値の違いは、投票しなかった強さ正の入力も含めて数える
    conflict = (
        len({item.value for item in contributions.values() if item.strength > 0}) > 1
    )
    top = ranking[0] if ranking else None
    supporters = [
        item for item in counted if top is not None and item.value == top.value
    ]
    calibrated_support = bool(supporters) and all(
        item.calibrated for item in supporters
    )

    if top is None:
        status, next_step = FusionStatus.NO_EVIDENCE, NextStep.FALLBACK
    elif (
        len(ranking) > 1
        and _round6(top.score - ranking[1].score) < policy.conflict_margin
    ):
        status, next_step = FusionStatus.CONFLICT, NextStep.REOBSERVE
    elif top.score < policy.accept_threshold:
        status, next_step = FusionStatus.LOW_EVIDENCE, NextStep.REOBSERVE
    elif policy.require_calibrated_support and not calibrated_support:
        status, next_step = FusionStatus.UNCALIBRATED, NextStep.REOBSERVE
    else:
        status, next_step = FusionStatus.ACCEPTED, NextStep.ACCEPT

    return FusionResult(
        status=status,
        next_step=next_step,
        value=None if top is None else top.value,
        score=None if top is None else top.score,
        ranking=ranking,
        contributions=tuple(contributions[key] for key in sorted(contributions)),
        failures=tuple(sorted(failures, key=_failure_key)),
        conflict=conflict,
        calibrated_support=calibrated_support,
        # 危険フラグはstaleや強さ0も含めた全入力で判定し、点数に左右されない
        dangerous=any(item.dangerous for item in inputs),
        policy_version=policy.version,
        table_version=table.version,
    )
