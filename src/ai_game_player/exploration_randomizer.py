from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from math import exp, isfinite
import random

from ai_game_player.action_safety import SafetyStatus
from ai_game_player.candidate_identity import MAX_CANDIDATES
from ai_game_player.models import ActionCandidate

# 方針の版です。方針の表の値を変えたら上げ、Journalに残す結果と対応させます。
POLICY_VERSION = "exploration_randomizer/v1"
# 失敗した行動の重みに掛ける係数です。小さいほど同じ失敗へ戻りにくくなります。
FAILED_ACTION_FACTOR = 0.25

# 結果の理由の固定値です。Journalと試験はこの値で判定します。
REASON_OFF = "off"
REASON_NO_TRIGGER = "no_trigger"
REASON_HIGH_RISK = "high_risk_suppressed"
REASON_STABLE_PROGRESS = "stable_progress_suppressed"
REASON_BASELINE_INELIGIBLE = "baseline_ineligible"
REASON_NOT_DRAWN = "draw_not_selected"
REASON_NO_ALTERNATIVE = "no_eligible_alternative"
REASON_SAMPLED_BASELINE = "sampled_baseline"
REASON_EXPLORED = "explored"


# {
#   "責務": "ExplorationStrength: 探索の最大許容量を4段階で表す。確率そのものではない",
#   "フィールド": [
#     "OFF: 探索しない",
#     "LOW: 失敗や反復の時だけ小さく探索する（既定）",
#     "STANDARD: 通常の探索",
#     "HIGH: 安全な候補の中で広く探索する"
#   ]
# }
class ExplorationStrength(str, Enum):
    OFF = "OFF"
    LOW = "LOW"
    STANDARD = "STANDARD"
    HIGH = "HIGH"


# 既定の強さです。Issueの既定値LOWに合わせます。
DEFAULT_STRENGTH = ExplorationStrength.LOW


# {
#   "責務": "StrengthPolicy: 強さ1段階ごとの探索の上限を表す",
#   "フィールド": [
#     "probability_ceiling: きっかけがある時の探索確率の上限（0から1）",
#     "score_window: 最大有効度からこの差以内の候補だけを探索対象にする",
#     "temperature: softmax抽選の温度（正の値）"
#   ]
# }
@dataclass(frozen=True)
class StrengthPolicy:
    probability_ceiling: float
    score_window: float
    temperature: float


# 強さごとの方針の表です。方針の版 POLICY_VERSION と一緒に管理します。
STRENGTH_POLICIES: Mapping[ExplorationStrength, StrengthPolicy] = {
    ExplorationStrength.OFF: StrengthPolicy(0.0, 0.0, 1.0),
    ExplorationStrength.LOW: StrengthPolicy(0.10, 0.05, 0.10),
    ExplorationStrength.STANDARD: StrengthPolicy(0.25, 0.15, 0.20),
    ExplorationStrength.HIGH: StrengthPolicy(0.50, 0.30, 0.50),
}


# {
#   "責務": "ExplorationContext: 探索を増やすか減らすかを決める事実を保持する",
#   "フィールド": [
#     "repeated_failures: 同じ行動で連続して失敗した回数",
#     "no_effect_streak: 行動したのに変化が無かった連続回数",
#     "high_risk: 高リスクまたは取り消せない行動の判断か",
#     "stable_progress: 進行が安定しているか",
#     "failed_action_ids: 最近失敗した行動ID"
#   ]
# }
@dataclass(frozen=True)
class ExplorationContext:
    repeated_failures: int = 0
    no_effect_streak: int = 0
    high_risk: bool = False
    stable_progress: bool = False
    failed_action_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        # 件数は0以上の整数、真偽値は bool、失敗IDは文字列の集合であることを確かめます。
        for name, value in (
            ("repeated_failures", self.repeated_failures),
            ("no_effect_streak", self.no_effect_streak),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        if not isinstance(self.high_risk, bool) or not isinstance(
            self.stable_progress, bool
        ):
            raise ValueError("high_risk and stable_progress must be bool")
        if not isinstance(self.failed_action_ids, frozenset) or not all(
            isinstance(action_id, str) for action_id in self.failed_action_ids
        ):
            raise ValueError("failed_action_ids must be a frozenset of str")


# {
#   "責務": "ExplorationResult: 選択の結果と、探索したかどうか・理由・再現に必要な値を呼び出し元へ返す",
#   "フィールド": [
#     "action_id: 選んだ行動ID（実行しない時はNone）",
#     "explored: 元の選択と違う行動を選んだか",
#     "reason: 固定の理由",
#     "seed: 使った乱数の種",
#     "policy_version: 使った方針の版",
#     "strength: 使った強さの値"
#   ]
# }
@dataclass(frozen=True)
class ExplorationResult:
    action_id: str | None
    explored: bool
    reason: str
    seed: int
    policy_version: str
    strength: str


# {
#   "責務": "exploration_probability: 今回の判断で探索確率と、その理由を決める",
#   "処理": [
#     "OFFなら0。",
#     "高リスク・安定した進行なら0で抑制する。",
#     "きっかけ（失敗・無効果の回数）が0なら0。",
#     "それ以外は強さの確率の上限を返す。"
#   ],
#   "引数": [
#     "strength: 探索の強さ",
#     "context: 探索を増減する事実"
#   ],
#   "戻り値": [
#     "tuple[float, str]: 探索確率（0から1）と、確率が0の時の理由（確率が正なら理由は空文字）"
#   ]
# }
def exploration_probability(
    strength: ExplorationStrength, context: ExplorationContext
) -> tuple[float, str]:
    if strength is ExplorationStrength.OFF:
        return 0.0, REASON_OFF
    if context.high_risk:
        return 0.0, REASON_HIGH_RISK
    if context.stable_progress:
        return 0.0, REASON_STABLE_PROGRESS
    if context.repeated_failures + context.no_effect_streak == 0:
        return 0.0, REASON_NO_TRIGGER
    return STRENGTH_POLICIES[strength].probability_ceiling, ""


# {
#   "責務": "choose_exploration: 元の選択（baseline）を、安全で有効な候補の中で探索するか決め、選んだ行動を返す",
#   "処理": [
#     "入力を検査して不正なら例外にする。",
#     "baselineが適格でなければ何も選ばない。",
#     "適格な候補をallowedとsafetyとdangerousとmin_reliabilityで絞る。",
#     "OFFやきっかけ無しや抑制ならbaselineを返す。",
#     "乱数で探索するか決め、探索するなら最大有効度から窓内の候補を、softmaxと失敗の係数の重みで抽選する。",
#     "抽選の結果がbaselineならbaselineを返す。"
#   ],
#   "引数": [
#     "candidates: 行動候補の一覧（最大MAX_CANDIDATES件）",
#     "baseline_action_id: 元の選択の行動ID",
#     "allowed_action_ids: 許可された行動IDの集合",
#     "safety: 行動IDごとの安全判定",
#     "scores: 行動IDごとの有効度（大きいほど良い）。欠損の行動は適格にならない",
#     "strength: 探索の強さ（既定LOW）",
#     "context: 探索を増減する事実",
#     "min_reliability: 候補のconfidenceがこれ未満なら選ばない（0から1）",
#     "seed: 乱数の種（bool不可）"
#   ],
#   "戻り値": [
#     "ExplorationResult: 選んだ行動ID（選べない時はNone）と、探索の有無・理由・seed・方針の版・強さ"
#   ],
#   "エラー": [
#     "ValueError: 入力が不正な時（候補にないbaseline、行動IDの重複、候補数の超過、seedがint以外またはbool、min_reliabilityが範囲外、強さが型違い、有効度が有限でない値）"
#   ]
# }
def choose_exploration(
    candidates: Sequence[ActionCandidate],
    baseline_action_id: str,
    allowed_action_ids: frozenset[str],
    safety: Mapping[str, SafetyStatus],
    scores: Mapping[str, float],
    *,
    strength: ExplorationStrength = DEFAULT_STRENGTH,
    context: ExplorationContext = ExplorationContext(),
    min_reliability: float,
    seed: int,
) -> ExplorationResult:
    # 入力が不正なら推測で進めず例外にします（fail-closed）。
    if not isinstance(strength, ExplorationStrength):
        raise ValueError("strength must be an ExplorationStrength")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an int")
    if (
        isinstance(min_reliability, bool)
        or not isinstance(min_reliability, int | float)
        or not isfinite(min_reliability)
        or not 0 <= min_reliability <= 1
    ):
        raise ValueError("min_reliability must be between 0 and 1")
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError(f"candidates must not exceed {MAX_CANDIDATES}")
    by_id: dict[str, ActionCandidate] = {}
    for candidate in candidates:
        if candidate.action_id in by_id:
            raise ValueError("action_id must be unique")
        by_id[candidate.action_id] = candidate
    for score in scores.values():
        if not isfinite(score):
            raise ValueError("scores must be finite")
    if baseline_action_id not in by_id or baseline_action_id not in scores:
        raise ValueError("baseline must be a candidate with a score")

    # 適格な候補は、許可・安全・危険でない・信頼度・有効度の条件をすべて満たすものだけです。
    eligible: dict[str, float] = {}
    for action_id, candidate in by_id.items():
        if action_id not in allowed_action_ids:
            continue
        if safety.get(action_id) is not SafetyStatus.SAFE:
            continue
        if candidate.dangerous or candidate.confidence < min_reliability:
            continue
        if action_id in scores:
            eligible[action_id] = scores[action_id]

    # 元の選択が適格でなければ、強さに関係なく何も選びません。安全でない行動を通さないためです。
    baseline_score = eligible.get(baseline_action_id)
    if baseline_score is None:
        return _result(None, False, REASON_BASELINE_INELIGIBLE, seed, strength)

    probability, suppressed_reason = exploration_probability(strength, context)
    if probability == 0.0:
        return _result(baseline_action_id, False, suppressed_reason, seed, strength)

    # 乱数は種から1つだけ作り、探索するかの判定に1回、抽選に1回使います。
    generator = random.Random(seed)
    if generator.random() >= probability:
        return _result(baseline_action_id, False, REASON_NOT_DRAWN, seed, strength)

    policy = STRENGTH_POLICIES[strength]
    top = max(eligible.values())
    window = [
        action_id
        for action_id, score in eligible.items()
        if score >= top - policy.score_window
    ]
    if len(window) <= 1:
        return _result(baseline_action_id, False, REASON_NO_ALTERNATIVE, seed, strength)

    # 窓内の候補を、有効度のsoftmaxと失敗した行動の係数で重み付けして抽選します。
    weights = [
        exp((eligible[action_id] - top) / policy.temperature)
        * (FAILED_ACTION_FACTOR if action_id in context.failed_action_ids else 1.0)
        for action_id in window
    ]
    threshold = generator.random() * sum(weights)
    chosen = window[-1]
    cumulative = 0.0
    for action_id, weight in zip(window, weights, strict=True):
        cumulative += weight
        if threshold < cumulative:
            chosen = action_id
            break

    if chosen == baseline_action_id:
        return _result(chosen, False, REASON_SAMPLED_BASELINE, seed, strength)
    return _result(chosen, True, REASON_EXPLORED, seed, strength)


# {
#   "責務": "_result: 選択結果の型を、方針の版と一緒に組み立てる",
#   "処理": [
#     "固定の方針の版と強さの値を添えてExplorationResultを作る"
#   ],
#   "引数": [
#     "action_id: 選んだ行動ID（Noneは選べない）",
#     "explored: 探索したか",
#     "reason: 固定の理由",
#     "seed: 乱数の種",
#     "strength: 探索の強さ"
#   ],
#   "戻り値": [
#     "ExplorationResult: 組み立てた結果"
#   ]
# }
def _result(
    action_id: str | None,
    explored: bool,
    reason: str,
    seed: int,
    strength: ExplorationStrength,
) -> ExplorationResult:
    return ExplorationResult(
        action_id=action_id,
        explored=explored,
        reason=reason,
        seed=seed,
        policy_version=POLICY_VERSION,
        strength=strength.value,
    )
