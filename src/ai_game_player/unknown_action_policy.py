"""#206 OS安全とゲーム内リスクを分け、未知の場面でACT・EXPLORE・OBSERVE_MORE・ABSTAIN・STOPを選ぶ純粋な方針。

実入力・実観測・Orchestratorは持たない。OS安全のhard制限（入力先、購入、削除、情報送信、保存データ保護、Stop、Consent、資源・時間上限）は入力として受け取り、ゲーム内の価値で緩めない。
ゲーム内リスク（被弾、敗北、不可逆な一手）は、Player本人が許可したprofile内かどうかだけを見る。
"""

from dataclasses import dataclass
from enum import Enum

from ai_game_player.belief_validation import belief_id, belief_integer
from ai_game_player.planning_outcome import PlanningOutcome
from ai_game_player.planning_policy_contract import PlanningActionRisk
from ai_game_player.planning_risk import planning_value
from ai_game_player.unknownness import UnknownnessResult

# 初期fixtureの予算。全ジャンルに通じる恒久値ではなく、versioned profileで置き換える。
DEFAULT_REOBSERVE_LIMIT = 2
DEFAULT_EXPLORE_LIMIT = 1
DEFAULT_TOTAL_MS = 3000
# 数値の上限。上流の推定値を有限の範囲に収めるための境界。
_VALUE_BOUND = 1e9
_MAX_COUNT = 32
_MAX_MS = 60_000


# {
#   "責務": ["UnknownActionKind: 未知の場面で次に取る行動の種類を表す"],
#   "フィールド": ["ACT: 許可済みの候補を実行、EXPLORE: 許可済みの探索、OBSERVE_MORE: 追加観測、ABSTAIN: 行動しない、STOP: 停止"]
# }
class UnknownActionKind(str, Enum):
    ACT = "act"
    EXPLORE = "explore"
    OBSERVE_MORE = "observe_more"
    ABSTAIN = "abstain"
    STOP = "stop"


# {
#   "責務": ["AdmissionVerdict: 既存のVerifier/Safetyが候補に与えた承認状態を表す"],
#   "フィールド": ["ALLOW: 承認済み, DENY: 拒否, UNVERIFIED: 未確認（承認とみなさない）"]
# }
class AdmissionVerdict(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    UNVERIFIED = "unverified"


# {
#   "責務": ["ConstraintStatus: 保護制約の現在の状態を表す"],
#   "フィールド": ["HOLDS: 守られている, VIOLATED: 列挙された候補が違反する, UNKNOWN: 状態を確かめられない"]
# }
class ConstraintStatus(str, Enum):
    HOLDS = "holds"
    VIOLATED = "violated"
    UNKNOWN = "unknown"


# {
#   "責務": ["EscalationCapability: 別の判断段階を求める能力の種類を表す。送信の許可ではない"],
#   "フィールド": ["MODEL_ASSIST: 補助判断の要求, HUMAN_CONFIRMATION: 人の確認の要求"]
# }
class EscalationCapability(str, Enum):
    MODEL_ASSIST = "model_assist"
    HUMAN_CONFIRMATION = "human_confirmation"


# {
#   "責務": [
#     "既存のSafetyDecision.allowedを承認状態へ写す"
#   ],
#   "処理": [
#     "Trueは承認、Falseは拒否、それ以外（Noneを含む）は未確認として返す"
#   ],
#   "引数": [
#     "allowed: 既存の判定結果。Trueは許可、Falseは拒否、Noneは未確認"
#   ],
#   "戻り値": [
#     "AdmissionVerdict: 対応する承認状態。想定外の値は未確認とする"
#   ]
# }
def admission_from_allowed(allowed: bool | None) -> AdmissionVerdict:
    # Noneや想定外の型は承認とみなさず、未確認として閉じる（fail closed）。
    if allowed is True:
        return AdmissionVerdict.ALLOW
    if allowed is False:
        return AdmissionVerdict.DENY
    return AdmissionVerdict.UNVERIFIED


# {
#   "責務": [
#     "#480のsoft riskの判定をゲーム内リスクの許可へ写す"
#   ],
#   "処理": [
#     "acceptableが真で、閾値判定が不確定でない時だけ許可とする"
#   ],
#   "引数": [
#     "risk: 計画側のaction risk。acceptableと数値の不確定性を見る"
#   ],
#   "戻り値": [
#     "bool: 許可profile内ならTrue。閾値判定が不確定ならFalse（ACTに使わない）"
#   ]
# }
def game_risk_from_planning_action(risk: PlanningActionRisk) -> bool:
    # 閾値判定が不確定な候補は、ゲーム内でも許可済みとみなさない。
    return bool(risk.acceptable) and not risk.numerical_threshold_indeterminate


# {
#   "責務": [
#     "hostが保護する境界（入力先、購入、削除、保存データ等）の状態を保持する"
#   ],
#   "フィールド": [
#     "constraint_id: 制約の名前",
#     "status: 守られている・違反・不明のいずれか",
#     "candidate_ids: VIOLATEDの時に違反する候補ID。それ以外は空"
#   ]
# }
@dataclass(frozen=True)
class ProtectedConstraint:
    constraint_id: str
    status: ConstraintStatus
    candidate_ids: tuple[str, ...] = ()

    # {
    #   "責務": ["__post_init__: 保護制約の型と違反候補の整合性を検証する"],
    #   "処理": ["IDの形式、statusの型、違反候補がVIOLATEDの時だけ存在することを確かめる"],
    #   "引数": [],
    #   "戻り値": ["なし。不正な場合はValueErrorを送出する"]
    # }
    def __post_init__(self) -> None:
        belief_id(self.constraint_id)
        if not isinstance(self.status, ConstraintStatus):
            raise ValueError("protected constraint status must be ConstraintStatus")
        if not isinstance(self.candidate_ids, tuple) or any(
            not isinstance(v, str) for v in self.candidate_ids
        ):
            raise ValueError(
                "protected constraint candidate_ids must be a tuple of strings"
            )
        if self.candidate_ids and self.status is not ConstraintStatus.VIOLATED:
            raise ValueError("only a violated constraint can name candidates")


# {
#   "責務": [
#     "候補ごとの上流の型付き推定を保持する。確率校正済みの値ではない"
#   ],
#   "フィールド": [
#     "candidate_id: 候補ID",
#     "expected_goal_value: ゲーム目標への期待値（不明はNone）",
#     "lower_tail_value: 下側の悪い場合の値（不明はNone）",
#     "inaction_cost: 待機した時の損（不明はNone）",
#     "uncertainty: 0..1の不確かさ",
#     "game_risk_within_profile: Player許可のゲーム内リスク内か（不明はNone）",
#     "exploration_value: 探索の価値（0以上）",
#     "preapproved_fallback: 期限切れ時に使う事前許可の候補か",
#     "evidence_refs: 根拠の参照ID"
#   ]
# }
@dataclass(frozen=True)
class CandidateAssessment:
    candidate_id: str
    expected_goal_value: float | None = None
    lower_tail_value: float | None = None
    inaction_cost: float | None = None
    uncertainty: float | None = None
    game_risk_within_profile: bool | None = None
    exploration_value: float | None = None
    preapproved_fallback: bool = False
    evidence_refs: tuple[str, ...] = ()

    # {
    #   "責務": ["__post_init__: 候補の推定値を有限の範囲と型で検証する"],
    #   "処理": ["数値はNoneか有限値、bool値は真偽のみ、参照IDは文字列の列にする"],
    #   "引数": [],
    #   "戻り値": ["なし。不正な場合はValueErrorを送出する"]
    # }
    def __post_init__(self) -> None:
        belief_id(self.candidate_id)
        _optional_value(
            self.expected_goal_value, -_VALUE_BOUND, _VALUE_BOUND, "expected_goal_value"
        )
        _optional_value(
            self.lower_tail_value, -_VALUE_BOUND, _VALUE_BOUND, "lower_tail_value"
        )
        _optional_value(self.inaction_cost, 0.0, _VALUE_BOUND, "inaction_cost")
        _optional_value(self.uncertainty, 0.0, 1.0, "uncertainty")
        _optional_value(self.exploration_value, 0.0, _VALUE_BOUND, "exploration_value")
        if self.game_risk_within_profile is not None and not isinstance(
            self.game_risk_within_profile, bool
        ):
            raise ValueError("game_risk_within_profile must be bool or None")
        if not isinstance(self.preapproved_fallback, bool):
            raise ValueError("preapproved_fallback must be bool")
        _string_tuple(self.evidence_refs, "evidence_refs")


# {
#   "責務": [
#     "追加観測の期待改善・コスト・新鮮さを保持する"
#   ],
#   "フィールド": [
#     "evidence_id: 観測の参照ID",
#     "expected_gain: 観測で見込める改善（0以上）",
#     "cost: 観測の費用（0以上）",
#     "cost_ms: 観測にかかる時間（ms）",
#     "fresh_frame_ready: 期限内に最新の物理Frameを得られるか"
#   ]
# }
@dataclass(frozen=True)
class EvidenceOption:
    evidence_id: str
    expected_gain: float
    cost: float
    cost_ms: int
    fresh_frame_ready: bool

    # {
    #   "責務": ["__post_init__: 観測候補の数値と真偽を検証する"],
    #   "処理": ["gainとcostは有限の0以上、時間は有界の整数、fresh_frame_readyは真偽のみにする"],
    #   "引数": [],
    #   "戻り値": ["なし。不正な場合はValueErrorを送出する"]
    # }
    def __post_init__(self) -> None:
        belief_id(self.evidence_id)
        planning_value(self.expected_gain, 0.0, _VALUE_BOUND)
        planning_value(self.cost, 0.0, _VALUE_BOUND)
        belief_integer(self.cost_ms, 0, _MAX_MS)
        if not isinstance(self.fresh_frame_ready, bool):
            raise ValueError("fresh_frame_ready must be bool")


# {
#   "責務": ["UnknownActionBudget: 再観測・探索・総時間の有限の上限を保持する"],
#   "フィールド": ["reobserve_limit: 追加観測の回数上限, explore_limit: 探索の回数上限, total_ms: 1判断の総時間上限"]
# }
@dataclass(frozen=True)
class UnknownActionBudget:
    reobserve_limit: int = DEFAULT_REOBSERVE_LIMIT
    explore_limit: int = DEFAULT_EXPLORE_LIMIT
    total_ms: int = DEFAULT_TOTAL_MS

    # {
    #   "責務": ["__post_init__: 予算の上限が有界の整数であることを検証する"],
    #   "処理": ["回数は0〜32、時間は0〜60000msの整数に限る"],
    #   "引数": [],
    #   "戻り値": ["なし。範囲外ならValueErrorを送出する"]
    # }
    def __post_init__(self) -> None:
        belief_integer(self.reobserve_limit, 0, _MAX_COUNT)
        belief_integer(self.explore_limit, 0, _MAX_COUNT)
        belief_integer(self.total_ms, 0, _MAX_MS)


# {
#   "責務": ["RemainingBudget: 判断の時点で残っている回数と時間を表す"],
#   "フィールド": ["reobserve: 残りの追加観測回数, explore: 残りの探索回数, time_ms: 残りの時間（0以上）"]
# }
@dataclass(frozen=True)
class RemainingBudget:
    reobserve: int
    explore: int
    time_ms: int


# {
#   "責務": ["EscalationRequest: 不足している能力を型付きで伝える。外部送信の同意ではない"],
#   "フィールド": ["capability: 不足能力の種類, reason_code: 固定の理由コード, requires_consent: 実行に同意が必要か（常にTrue）"]
# }
@dataclass(frozen=True)
class EscalationRequest:
    capability: EscalationCapability
    reason_code: str
    requires_consent: bool = True


# {
#   "責務": [
#     "1回の判断に必要な入力を不変の値として保持する"
#   ],
#   "フィールド": [
#     "snapshot_id: 判断の元の観測ID",
#     "run_generation: 判断を作った世代",
#     "active_generation: 現在の世代",
#     "unknownness: 未知性の判定（未取得はNone）",
#     "admission_by_candidate: 候補ごとの承認状態（欠落はUNVERIFIED扱い）",
#     "protected_constraints: hostが保護する境界",
#     "candidate_assessments: 候補ごとの推定",
#     "evidence_options: 追加観測の候補",
#     "budget: 上限",
#     "reobserve_used: 使用済みの追加観測数",
#     "explore_used: 使用済みの探索数",
#     "elapsed_ms: 経過時間",
#     "realtime_deadline_ms: 残りの物理期限（ターン制はNone）",
#     "stop_requested: 利用者のStop",
#     "target_lost: 対象の喪失",
#     "hard_safety_violation: OS安全のhard違反",
#     "remote_consent_granted: 外部送信の同意の有無"
#   ]
# }
@dataclass(frozen=True)
class UnknownActionContext:
    snapshot_id: str
    run_generation: int
    active_generation: int
    unknownness: UnknownnessResult | None
    admission_by_candidate: dict[str, AdmissionVerdict]
    protected_constraints: tuple[ProtectedConstraint, ...]
    candidate_assessments: tuple[CandidateAssessment, ...]
    evidence_options: tuple[EvidenceOption, ...]
    budget: UnknownActionBudget
    reobserve_used: int
    explore_used: int
    elapsed_ms: int
    realtime_deadline_ms: int | None
    stop_requested: bool
    target_lost: bool
    hard_safety_violation: bool
    remote_consent_granted: bool

    # {
    #   "責務": ["__post_init__: 判断の入力全体の型・範囲・IDの重複を検証する"],
    #   "処理": ["世代・使用量・時間を有界の整数にし、候補と観測IDの重複、承認状態の型、真偽値を確かめる"],
    #   "引数": [],
    #   "戻り値": ["なし。不正な場合はValueErrorを送出する"]
    # }
    def __post_init__(self) -> None:
        belief_id(self.snapshot_id)
        belief_integer(self.run_generation, 0, 2**63 - 1)
        belief_integer(self.active_generation, 0, 2**63 - 1)
        belief_integer(self.reobserve_used, 0, _MAX_COUNT)
        belief_integer(self.explore_used, 0, _MAX_COUNT)
        belief_integer(self.elapsed_ms, 0, _MAX_MS)
        if self.realtime_deadline_ms is not None:
            belief_integer(self.realtime_deadline_ms, 0, _MAX_MS)
        if self.unknownness is not None and not isinstance(
            self.unknownness, UnknownnessResult
        ):
            raise ValueError("unknownness must be UnknownnessResult or None")
        if not isinstance(self.budget, UnknownActionBudget):
            raise ValueError("budget must be UnknownActionBudget")
        for name in (
            "stop_requested",
            "target_lost",
            "hard_safety_violation",
            "remote_consent_granted",
        ):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be bool")
        if not isinstance(self.admission_by_candidate, dict):
            raise ValueError("admission_by_candidate must be a dict")
        if any(
            not isinstance(v, AdmissionVerdict)
            for v in self.admission_by_candidate.values()
        ):
            raise ValueError("admission values must be AdmissionVerdict")
        _unique_types(
            self.protected_constraints, ProtectedConstraint, "protected_constraints"
        )
        _unique_types(
            self.candidate_assessments, CandidateAssessment, "candidate_assessments"
        )
        _unique_types(self.evidence_options, EvidenceOption, "evidence_options")
        ids = [c.candidate_id for c in self.candidate_assessments]
        if len(ids) != len(set(ids)):
            raise ValueError("candidate IDs must be unique")
        obs = [o.evidence_id for o in self.evidence_options]
        if len(obs) != len(set(obs)):
            raise ValueError("evidence IDs must be unique")


# {
#   "責務": [
#     "方針の結論と理由、残りの予算を返す"
#   ],
#   "フィールド": [
#     "kind: 行動の種類",
#     "candidate_id: ACT・EXPLOREの候補（それ以外はNone）",
#     "escalation_request: 不足能力の要求（無ければNone）",
#     "reasons: 固定の理由コードの列",
#     "remaining: 判断時点の残り予算",
#     "evidence_refs: 根拠の参照ID"
#   ]
# }
@dataclass(frozen=True)
class UnknownActionDecision:
    kind: UnknownActionKind
    candidate_id: str | None
    escalation_request: EscalationRequest | None
    reasons: tuple[str, ...]
    remaining: RemainingBudget
    evidence_refs: tuple[str, ...] = ()

    # {
    #   "責務": ["requires_reverify: ACT・EXPLOREの結論が既存のVerifier/Safetyの再通過を必要とするか返す"],
    #   "引数": [],
    #   "戻り値": ["bool: ACTかEXPLOREで候補がある時True。この方針は実行の許可を与えない"]
    # }
    @property
    def requires_reverify(self) -> bool:
        return (
            self.kind in (UnknownActionKind.ACT, UnknownActionKind.EXPLORE)
            and self.candidate_id is not None
        )

    # {
    #   "責務": [
    #     "既存のPlanningOutcomeの語彙へ写す"
    #   ],
    #   "処理": [
    #     "ACT・EXPLOREはSELECT、OBSERVE_MOREとABSTAINは同名、STOPは対応する語が無いためNoneにする"
    #   ],
    #   "引数": [],
    #   "戻り値": [
    #     "PlanningOutcome | None: ACT・EXPLOREはSELECT、STOPはNone"
    #   ]
    # }
    def to_planning_outcome(self) -> PlanningOutcome | None:
        if self.kind in (UnknownActionKind.ACT, UnknownActionKind.EXPLORE):
            return PlanningOutcome.SELECT
        if self.kind is UnknownActionKind.STOP:
            return None
        return PlanningOutcome(self.kind.value)


# {
#   "責務": [
#     "入力だけから、未知の場面の行動方針を1つ選ぶ"
#   ],
#   "処理": [
#     "STOP条件を最初に確かめる",
#     "保護制約の不明とAdmissionで候補を絞り、期限切れなら事前許可の候補だけを使う",
#     "期待改善がコストと待機損を上回る時だけ追加観測する",
#     "残りは許可済みのACT、次に探索、最後にABSTAINとする"
#   ],
#   "引数": [
#     "context: 1回の判断の入力全体"
#   ],
#   "戻り値": [
#     "UnknownActionDecision: 行動の種類、候補、理由、残り予算"
#   ]
# }
def decide_unknown_action(context: UnknownActionContext) -> UnknownActionDecision:
    remaining = _remaining(context)
    # OS安全・利用者の停止・対象喪失・旧世代は、ゲーム内の価値で上書きしない。
    stop_reason = _stop_reason(context)
    if stop_reason is not None:
        return UnknownActionDecision(
            UnknownActionKind.STOP, None, None, (stop_reason,), remaining
        )
    # 保護制約が不明なら、どの候補が守られるか確かめられないため行動しない。
    if any(c.status is ConstraintStatus.UNKNOWN for c in context.protected_constraints):
        return _abstain(
            ("protected_constraint_unknown",),
            remaining,
            EscalationCapability.HUMAN_CONFIRMATION,
        )

    eligible, rejected_reasons = _eligible_candidates(context)
    if not eligible:
        reasons = tuple(rejected_reasons) or ("no_candidate",)
        return _abstain(reasons, remaining, EscalationCapability.HUMAN_CONFIRMATION)

    reasons: list[str] = list(rejected_reasons)
    if context.unknownness is not None and context.unknownness.instant_unknown:
        # 未知性は理由として記録するだけで、行動の可否には使わない。
        reasons.append("unknownness_recorded")

    if _time_left(context) <= 0:
        fallback = _fallback(eligible)
        if fallback is not None:
            return UnknownActionDecision(
                UnknownActionKind.ACT,
                fallback.candidate_id,
                None,
                (*reasons, "deadline_preapproved_fallback"),
                remaining,
                fallback.evidence_refs,
            )
        return _abstain((*reasons, "deadline_without_fallback"), remaining)

    act = _best_act(eligible)
    observe = _observe_option(context, act, reasons)
    if observe is not None:
        return UnknownActionDecision(
            UnknownActionKind.OBSERVE_MORE,
            None,
            None,
            (*reasons, "observation_gain_exceeds_cost"),
            remaining,
            (observe.evidence_id,),
        )
    if act is not None:
        return UnknownActionDecision(
            UnknownActionKind.ACT,
            act.candidate_id,
            None,
            (*reasons, "act_by_goal_value"),
            remaining,
            act.evidence_refs,
        )
    explore = _best_explore(context, eligible)
    if explore is not None:
        return UnknownActionDecision(
            UnknownActionKind.EXPLORE,
            explore.candidate_id,
            None,
            (*reasons, "explore_unknown_value"),
            remaining,
            explore.evidence_refs,
        )
    return _abstain(
        (*reasons, "no_actionable_candidate"),
        remaining,
        EscalationCapability.MODEL_ASSIST,
    )


# {
#   "責務": [
#     "全体を止める条件のうち最初に該当する理由コードを返す"
#   ],
#   "処理": [
#     "user Stop、target喪失、旧世代、hard違反の順に確かめる"
#   ],
#   "引数": [
#     "context: 判断の入力"
#   ],
#   "戻り値": [
#     "str | None: 該当する固定理由。該当が無ければNone"
#   ]
# }
def _stop_reason(context: UnknownActionContext) -> str | None:
    if context.stop_requested:
        return "user_stop_requested"
    if context.target_lost:
        return "target_lost"
    if context.run_generation != context.active_generation:
        return "stale_generation"
    if context.hard_safety_violation:
        return "hard_safety_violation"
    return None


# {
#   "責務": ["_eligible_candidates: Admissionと保護制約を通った候補と、除外理由を返す"],
#   "処理": ["ALLOWで違反の無い候補だけを残す。DENYとUNVERIFIEDは理由を分けて記録する"],
#   "引数": ["context: 判断の入力"],
#   "戻り値": ["tuple[list[CandidateAssessment], list[str]]: 残った候補と除外理由"]
# }
def _eligible_candidates(
    context: UnknownActionContext,
) -> tuple[list[CandidateAssessment], list[str]]:
    violated: dict[str, str] = {}
    for constraint in context.protected_constraints:
        if constraint.status is ConstraintStatus.VIOLATED:
            for candidate_id in constraint.candidate_ids:
                violated.setdefault(
                    candidate_id, f"protected_violation:{constraint.constraint_id}"
                )
    eligible: list[CandidateAssessment] = []
    reasons: list[str] = []
    for assessment in context.candidate_assessments:
        verdict = context.admission_by_candidate.get(
            assessment.candidate_id, AdmissionVerdict.UNVERIFIED
        )
        if verdict is AdmissionVerdict.DENY:
            reasons.append(f"admission_denied:{assessment.candidate_id}")
        elif verdict is AdmissionVerdict.UNVERIFIED:
            reasons.append(f"admission_unverified:{assessment.candidate_id}")
        elif assessment.candidate_id in violated:
            reasons.append(violated[assessment.candidate_id])
        else:
            eligible.append(assessment)
    return eligible, reasons


# {
#   "責務": [
#     "判断時点の残り回数と時間を計算する"
#   ],
#   "処理": [
#     "上限から使用量を引き、0未満は0にする"
#   ],
#   "引数": [
#     "context: 判断の入力"
#   ],
#   "戻り値": [
#     "RemainingBudget: 0以上の残り値"
#   ]
# }
def _remaining(context: UnknownActionContext) -> RemainingBudget:
    return RemainingBudget(
        reobserve=max(0, context.budget.reobserve_limit - context.reobserve_used),
        explore=max(0, context.budget.explore_limit - context.explore_used),
        time_ms=max(0, _time_left(context)),
    )


# {
#   "責務": [
#     "総時間の上限から経過時間を引いた残り時間を返す"
#   ],
#   "処理": [
#     "上限から経過時間を引くだけで、負の値も返す（期限切れの判定に使う）"
#   ],
#   "引数": [
#     "context: 判断の入力"
#   ],
#   "戻り値": [
#     "int: 残り時間。負の値は期限切れ"
#   ]
# }
def _time_left(context: UnknownActionContext) -> int:
    return context.budget.total_ms - context.elapsed_ms


# {
#   "責務": [
#     "期限切れ時に使う、事前許可された候補を選ぶ"
#   ],
#   "処理": [
#     "承認と保護制約を通った候補のうち、事前許可かつゲーム内リスク許可の最初の候補を返す"
#   ],
#   "引数": [
#     "eligible: 承認と保護制約を通った候補"
#   ],
#   "戻り値": [
#     "CandidateAssessment | None: 該当が無ければNone"
#   ]
# }
def _fallback(eligible: list[CandidateAssessment]) -> CandidateAssessment | None:
    for assessment in eligible:
        if (
            assessment.preapproved_fallback
            and assessment.game_risk_within_profile is True
        ):
            return assessment
    return None


# {
#   "責務": ["_best_act: 許可済みのゲーム内リスクの候補から、目標価値が最も高いものを選ぶ"],
#   "処理": ["価値の降順、同点は下側の値の降順、最後は候補IDの順に決める（結果を再現可能にする）"],
#   "引数": ["eligible: Admissionと保護制約を通った候補"],
#   "戻り値": ["CandidateAssessment | None: 該当が無ければNone"]
# }
def _best_act(eligible: list[CandidateAssessment]) -> CandidateAssessment | None:
    pool = [
        a
        for a in eligible
        if a.game_risk_within_profile is True and a.expected_goal_value is not None
    ]
    if not pool:
        return None
    return min(
        pool,
        key=lambda a: (
            -(a.expected_goal_value or 0.0),
            -(a.lower_tail_value if a.lower_tail_value is not None else float("-inf")),
            a.candidate_id,
        ),
    )


# {
#   "責務": ["_best_explore: 探索の価値が正の許可済みの候補から、最も価値の高いものを選ぶ"],
#   "処理": ["探索の回数と時間が残る時だけ候補を返す。同点は候補IDの順"],
#   "引数": ["context: 判断の入力, eligible: Admissionと保護制約を通った候補"],
#   "戻り値": ["CandidateAssessment | None: 探索できる候補が無い、または予算が無ければNone"]
# }
def _best_explore(
    context: UnknownActionContext, eligible: list[CandidateAssessment]
) -> CandidateAssessment | None:
    if context.explore_used >= context.budget.explore_limit or _time_left(context) <= 0:
        return None
    pool = [
        a
        for a in eligible
        if a.game_risk_within_profile is True
        and a.exploration_value is not None
        and a.exploration_value > 0
    ]
    if not pool:
        return None
    return min(pool, key=lambda a: (-(a.exploration_value or 0.0), a.candidate_id))


# {
#   "責務": ["_observe_option: 追加観測が期待改善で費用と待機損を上回り、期限内に実行できる時だけ返す"],
#   "処理": ["再観測の回数・時間・新鮮なFrameを確かめる。待機損が不明な時は行動を優先し観測しない。リアルタイムは残り期限も見る"],
#   "引数": ["context: 判断の入力, act: 最良のACT候補（無ければNone）, reasons: 理由コードの列（回数切れを追記する）"],
#   "戻り値": ["EvidenceOption | None: 実行すべき観測。無ければNone"]
# }
def _observe_option(
    context: UnknownActionContext,
    act: CandidateAssessment | None,
    reasons: list[str],
) -> EvidenceOption | None:
    if not context.evidence_options:
        return None
    if context.reobserve_used >= context.budget.reobserve_limit:
        reasons.append("reobserve_budget_exhausted")
        return None
    # 最良のACT候補の待機損が不明なら、判断できない観測より行動を優先する。
    if act is not None and act.inaction_cost is None:
        return None
    inaction = (
        act.inaction_cost if act is not None and act.inaction_cost is not None else 0.0
    )
    for option in context.evidence_options:
        if not option.fresh_frame_ready or option.cost_ms > _time_left(context):
            continue
        if (
            context.realtime_deadline_ms is not None
            and option.cost_ms > context.realtime_deadline_ms
        ):
            # リアルタイムでは、観測の時間で期限を過ぎる観測を選ばない。
            reasons.append("observation_exceeds_realtime_deadline")
            continue
        if option.expected_gain - option.cost - inaction > 0:
            return option
    return None


# {
#   "責務": [
#     "行動しない結論を、理由と必要能力の要求つきで作る"
#   ],
#   "処理": [
#     "理由の先頭を要求の理由コードにし、能力が指定された時だけ要求を付ける"
#   ],
#   "引数": [
#     "reasons: 理由コードの列",
#     "remaining: 残り予算",
#     "capability: 不足能力（無ければNone）"
#   ],
#   "戻り値": [
#     "UnknownActionDecision: ABSTAINの結論"
#   ]
# }
def _abstain(
    reasons: tuple[str, ...],
    remaining: RemainingBudget,
    capability: EscalationCapability | None = None,
) -> UnknownActionDecision:
    request = None
    if capability is not None:
        request = EscalationRequest(capability, reasons[0] if reasons else "abstain")
    return UnknownActionDecision(
        UnknownActionKind.ABSTAIN, None, request, reasons, remaining
    )


# {
#   "責務": [
#     "任意の数値が有限で範囲内であることを検証する"
#   ],
#   "処理": [
#     "Noneは未知として通し、値はplanning_valueで検証する"
#   ],
#   "引数": [
#     "value: 検証する値",
#     "lower: 許容する下限",
#     "upper: 許容する上限",
#     "name: 呼出側の識別用の名前"
#   ],
#   "戻り値": [
#     "なし。不正ならValueErrorを送出する"
#   ]
# }
def _optional_value(value: object, lower: float, upper: float, name: str) -> None:
    if value is None:
        return
    planning_value(value, lower, upper)


# {
#   "責務": [
#     "参照IDの列が文字列だけのタプルであることを検証する"
#   ],
#   "処理": [
#     "タプル型と各要素の文字列型を確かめる"
#   ],
#   "引数": [
#     "value: 検証する値",
#     "name: 呼出側の識別用の名前"
#   ],
#   "戻り値": [
#     "なし。不正ならValueErrorを送出する"
#   ]
# }
def _string_tuple(value: object, name: str) -> None:
    if not isinstance(value, tuple) or any(not isinstance(v, str) for v in value):
        raise ValueError(f"{name} must be a tuple of strings")


# {
#   "責務": [
#     "入力の列が指定の型だけで構成されることを検証する"
#   ],
#   "処理": [
#     "タプル型と各要素の型を確かめる"
#   ],
#   "引数": [
#     "values: 検証する列",
#     "expected: 期待する型",
#     "name: 呼出側の識別用の名前"
#   ],
#   "戻り値": [
#     "なし。不正ならValueErrorを送出する"
#   ]
# }
def _unique_types(values: object, expected: type, name: str) -> None:
    if not isinstance(values, tuple) or any(
        not isinstance(v, expected) for v in values
    ):
        raise ValueError(f"{name} must be a tuple of {expected.__name__}")
