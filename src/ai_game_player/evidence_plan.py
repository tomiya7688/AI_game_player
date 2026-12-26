"""Issue #551: EvidencePlanの型付き契約と、Cheap-firstのdeterministic policy。

1Stepで追加のFrame・追加の推論・optional verifier・軽量Methodのどれを使うかを決めます。
画面もモデルも時計も使わない純粋な部品です。行動の許可や安全規則の上書きは返しません。
設計: doc/design/issue-551-evidence-plan.md
"""

from dataclasses import dataclass
from enum import Enum
from math import isfinite

from ai_game_player.action_safety import SafetyStatus
from ai_game_player.decision_reliability import ReliabilityStatus
from ai_game_player.knowledge_scope import validate_identifier
from ai_game_player.method_reliability import TaskCategory
from ai_game_player.planning_outcome import PlanningOutcome

# 上限。超えたら切り捨てず ValueError にする。
MAX_OPTIONS = 256
MAX_TOTAL_LATENCY_MS = 60000.0
MAX_COMPUTE_UNITS_PER_OPTION = 64
MAX_COMPUTE_UNITS_BUDGET = 256
MAX_ESCALATIONS = 3
ALLOWED_FRAME_COUNTS = (1, 3, 5)

# 既定の閾値。測定で決めた値ではない。#409 utilityで差し替える候補。
LOW_CONFIDENCE_BELOW = 0.5
NOISY_AT_OR_ABOVE = 0.5
CANDIDATE_CLOSE_BELOW = 0.1
LOW_COVERAGE_BELOW = 0.5

# 合意の既定値
DEFAULT_AGREEMENT = 0.6
DISAGREEMENT_AGREEMENT = 0.8
HIGH_RISK_AGREEMENT = 1.0


# {
#   "責務": {"_require_unit": "0以上1以下の有限実数（bool除く）であることを検査する"},
#   "処理": ["型がintかfloatかを確かめる", "非有限値を拒否する", "範囲を比べる"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型・有限性・範囲が不正"}
# }
def _require_unit(value: object, name: str) -> None:
    if type(value) is float and not isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number")
    if not 0 <= value <= 1:
        raise ValueError(f"{name} must be between 0 and 1")


# {
#   "責務": {"_require_optional_unit": "Noneを許しつつ、値があれば0以上1以下を検査する"},
#   "処理": ["Noneなら何もしない", "値があれば_require_unitで検査する"],
#   "引数": {"value": "検査する値（Noneを含む）", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "値が不正"}
# }
def _require_optional_unit(value: object, name: str) -> None:
    if value is None:
        return
    _require_unit(value, name)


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
#   "責務": {"_require_int_in": "整数で、許可された値の集合に入ることを検査する"},
#   "処理": ["型がint（bool除く）かを確かめる", "集合に含まれるかを確かめる"],
#   "引数": {"value": "検査する値", "allowed": "許可する整数の並び", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型または値が不正"}
# }
def _require_int_in(value: object, allowed: tuple[int, ...], name: str) -> None:
    if type(value) is not int or value not in allowed:
        raise ValueError(f"{name} must be one of {allowed}")


# {
#   "責務": {"_require_non_negative_ms": "0以上で上限以下の有限な時間（ミリ秒）を検査する"},
#   "処理": ["型がintかfloatかを確かめる", "非有限値と範囲外を拒否する"],
#   "引数": {"value": "検査する時間", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型・有限性・範囲が不正"}
# }
def _require_non_negative_ms(value: object, name: str) -> None:
    if type(value) is float and not isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number")
    if not 0 <= value <= MAX_TOTAL_LATENCY_MS:
        raise ValueError(f"{name} must be between 0 and {MAX_TOTAL_LATENCY_MS}")


# {
#   "責務": {"EvidenceNeed": "追加Evidenceが必要な種類を表す"},
#   "フィールド": {"VISION": "観測を増やす必要", "DECISION": "判断を複数回取る必要", "VERIFY": "意味の検証が必要"}
# }
class EvidenceNeed(str, Enum):
    VISION = "vision"
    DECISION = "decision"
    VERIFY = "verify"


# {
#   "責務": {"EvidenceScope": "判断の対象（作業・場面・ROI・被覆率）を表す"},
#   "フィールド": {"task": "作業の種類", "scene_id": "場面の識別子", "roi_id": "ROIの識別子（任意）", "coverage": "ROIの被覆率（0〜1）"}
# }
@dataclass(frozen=True, slots=True)
class EvidenceScope:
    task: TaskCategory
    scene_id: str
    roi_id: str | None
    coverage: float

    # {
    #   "責務": {"__post_init__": "場面・ROI・被覆率の入力を検査して正規化する"},
    #   "処理": ["task型を確かめる", "識別子を検証する", "被覆率を0〜1で検査する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "入力が不正"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.task, TaskCategory):
            raise ValueError("task must be a TaskCategory")
        validate_identifier(self.scene_id, "scene_id")
        if self.roi_id is not None:
            validate_identifier(self.roi_id, "roi_id")
        _require_unit(self.coverage, "coverage")


# {
#   "責務": {"EvidenceSignals": "1Stepの不確実性・危険・失敗の材料を表す"},
#   "フィールド": {
#     "scope": "判断の対象", "recognition_confidence": "認識の確信度（0〜1、未取得はNone）",
#     "candidate_margin": "上位2候補の差（0〜1、未取得はNone）", "observation_noise": "観測の雑音（0〜1、未取得はNone）",
#     "unknownness_persistent": "未知が続いているか", "recognition_error": "認識がエラーになったか",
#     "frame_generation_mismatch": "Frame世代が現在と違うか（stale）", "decision_disagreement": "判断の複数回が割れたか",
#     "reliability": "判断の信頼度状態（未取得はNone）", "safety": "行動の安全状態（未取得はNone）",
#     "high_risk": "高リスク・不可逆な行動か", "recent_failure": "直近に失敗があったか"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvidenceSignals:
    scope: EvidenceScope
    recognition_confidence: float | None
    candidate_margin: float | None
    observation_noise: float | None
    unknownness_persistent: bool
    recognition_error: bool
    frame_generation_mismatch: bool
    decision_disagreement: bool
    reliability: ReliabilityStatus | None
    safety: SafetyStatus | None
    high_risk: bool
    recent_failure: bool

    # {
    #   "責務": {"__post_init__": "各信号の型と範囲を検査する"},
    #   "処理": ["scopeの型を確かめる", "数値信号を0〜1で検査する", "bool信号の型を確かめる", "状態値の型を確かめる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "入力が不正"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.scope, EvidenceScope):
            raise ValueError("scope must be an EvidenceScope")
        _require_optional_unit(self.recognition_confidence, "recognition_confidence")
        _require_optional_unit(self.candidate_margin, "candidate_margin")
        _require_optional_unit(self.observation_noise, "observation_noise")
        for flag, name in (
            (self.unknownness_persistent, "unknownness_persistent"),
            (self.recognition_error, "recognition_error"),
            (self.frame_generation_mismatch, "frame_generation_mismatch"),
            (self.decision_disagreement, "decision_disagreement"),
            (self.high_risk, "high_risk"),
            (self.recent_failure, "recent_failure"),
        ):
            _require_bool(flag, name)
        if self.reliability is not None and not isinstance(
            self.reliability, ReliabilityStatus
        ):
            raise ValueError("reliability must be a ReliabilityStatus or None")
        if self.safety is not None and not isinstance(self.safety, SafetyStatus):
            raise ValueError("safety must be a SafetyStatus or None")


# {
#   "責務": {"EvidenceOption": "呼出し側が登録する追加Evidenceの候補1件を表す"},
#   "フィールド": {
#     "option_id": "候補の識別子", "addresses": "解決する需要", "frames": "追加Frame数（VISIONのみ3か5）",
#     "samples": "追加の判断回数（DECISIONのみ3か5）", "verifier": "意味verifierを使うか（VERIFYのみtrue）",
#     "cheap": "非MLで定数時間〜限定時間の方法か", "compute_units": "計算量の見積もり（1〜64）", "latency_ms": "時間の見積もり（ミリ秒）"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvidenceOption:
    option_id: str
    addresses: EvidenceNeed
    frames: int
    samples: int
    verifier: bool
    cheap: bool
    compute_units: int
    latency_ms: float

    # {
    #   "責務": {"__post_init__": "候補の識別子と、需要に応じた数量の組合せを検査する"},
    #   "処理": ["識別子を検証する", "addressesの型を確かめる", "需要ごとに許される数量だけを受理する", "計算量と時間を検査する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "候補が不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.option_id, "option_id")
        if not isinstance(self.addresses, EvidenceNeed):
            raise ValueError("addresses must be an EvidenceNeed")
        _require_bool(self.verifier, "verifier")
        _require_bool(self.cheap, "cheap")
        _require_int_in(self.frames, ALLOWED_FRAME_COUNTS, "frames")
        _require_int_in(self.samples, ALLOWED_FRAME_COUNTS, "samples")
        if self.addresses is EvidenceNeed.VISION:
            if self.frames == 1 or self.samples != 1 or self.verifier:
                raise ValueError("VISION option must add frames only")
        elif self.addresses is EvidenceNeed.DECISION:
            if self.samples == 1 or self.frames != 1 or self.verifier:
                raise ValueError("DECISION option must add samples only")
        elif not self.verifier or self.frames != 1 or self.samples != 1:
            raise ValueError("VERIFY option must enable the verifier only")
        if (
            type(self.compute_units) is not int
            or not 1 <= self.compute_units <= MAX_COMPUTE_UNITS_PER_OPTION
        ):
            raise ValueError(
                f"compute_units must be an int between 1 and {MAX_COMPUTE_UNITS_PER_OPTION}"
            )
        _require_non_negative_ms(self.latency_ms, "latency_ms")


# {
#   "責務": {"EvidenceBudget": "1Stepで使ってよい追加Evidenceの上限を表す"},
#   "フィールド": {
#     "max_frames": "Frame数の上限（1・3・5）", "max_samples": "判断回数の上限（1・3・5）",
#     "max_compute_units": "計算量の上限", "max_escalations": "追加を選べる件数の上限（0〜3）",
#     "deadline_ms": "このStepで使える時間（ミリ秒）"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvidenceBudget:
    max_frames: int
    max_samples: int
    max_compute_units: int
    max_escalations: int
    deadline_ms: float

    # {
    #   "責務": {"__post_init__": "予算の各上限を検査する"},
    #   "処理": ["Frame数と判断回数を許可値で検査する", "計算量・追加件数を範囲で検査する", "時間を検査する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "予算が不正"}
    # }
    def __post_init__(self) -> None:
        _require_int_in(self.max_frames, ALLOWED_FRAME_COUNTS, "max_frames")
        _require_int_in(self.max_samples, ALLOWED_FRAME_COUNTS, "max_samples")
        if (
            type(self.max_compute_units) is not int
            or not 1 <= self.max_compute_units <= MAX_COMPUTE_UNITS_BUDGET
        ):
            raise ValueError(
                f"max_compute_units must be an int between 1 and {MAX_COMPUTE_UNITS_BUDGET}"
            )
        if (
            type(self.max_escalations) is not int
            or not 0 <= self.max_escalations <= MAX_ESCALATIONS
        ):
            raise ValueError(
                f"max_escalations must be an int between 0 and {MAX_ESCALATIONS}"
            )
        _require_non_negative_ms(self.deadline_ms, "deadline_ms")


# {
#   "責務": {"EvidencePlan": "1Stepで実行を許す追加Evidenceの計画を表す"},
#   "フィールド": {
#     "observation_frames": "使うFrame数", "decision_samples": "使う判断回数", "semantic_verifier": "意味verifierを使うか",
#     "required_agreement": "必要な合意率（0.6〜1.0）", "method_ids": "選んだ候補のID", "early_exit": "1-passで終えるか",
#     "deadline_ms": "時間の上限", "compute_units": "計算量の合計", "escalation_ceiling": "追加を選べる件数の上限"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvidencePlan:
    observation_frames: int
    decision_samples: int
    semantic_verifier: bool
    required_agreement: float
    method_ids: tuple[str, ...]
    early_exit: bool
    deadline_ms: float
    compute_units: int
    escalation_ceiling: int

    # {
    #   "責務": {"to_dict": "計画を、Journalへ書けるJSON互換の辞書にする"},
    #   "処理": ["各項目を基本型へ変換する", "タプルはリストにする"],
    #   "引数": [],
    #   "戻り値": {"dict": "項目名から値への辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "observation_frames": self.observation_frames,
            "decision_samples": self.decision_samples,
            "semantic_verifier": self.semantic_verifier,
            "required_agreement": self.required_agreement,
            "method_ids": list(self.method_ids),
            "early_exit": self.early_exit,
            "deadline_ms": self.deadline_ms,
            "compute_units": self.compute_units,
            "escalation_ceiling": self.escalation_ceiling,
        }


# {
#   "責務": {"EvidencePlanResult": "計画と、そこから導く判断（進む・再観測・保留・停止）を表す"},
#   "フィールド": {
#     "plan": "計画", "decision": "PlanningOutcome（Noneは計画どおり進めてよい）", "stop": "deadlineで追加を払えず停止するか",
#     "reasons": "発火したtriggerの固定語彙", "unmet": "予算内で満たせなかった需要", "budget_exhausted": "予算が尽きたか"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvidencePlanResult:
    plan: EvidencePlan
    decision: PlanningOutcome | None
    stop: bool
    reasons: tuple[str, ...]
    unmet: tuple[EvidenceNeed, ...]
    budget_exhausted: bool

    # {
    #   "責務": {"to_dict": "結果を、Journalへ書けるJSON互換の辞書にする"},
    #   "処理": ["計画を辞書にする", "判断と需要を文字列にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "結果の辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "plan": self.plan.to_dict(),
            "decision": None if self.decision is None else self.decision.value,
            "stop": self.stop,
            "reasons": list(self.reasons),
            "unmet": [need.value for need in self.unmet],
            "budget_exhausted": self.budget_exhausted,
        }


# {
#   "責務": {"_triggers": "入力の信号から、発火したtriggerの固定語彙と需要の集合を求める"},
#   "処理": ["Visionの信号（確信度・雑音・僅差・被覆・失敗・stale・未知）を見る", "Decisionの信号（不一致・信頼度・高リスク）を見る", "Safetyの信号（SUSPICIOUS）を見る"],
#   "引数": {"signals": "判断材料"},
#   "戻り値": {"tuple": "（reasons: 発火したtriggerの並び, needs: 需要の集合）"}
# }
def _triggers(
    signals: EvidenceSignals,
) -> tuple[tuple[str, ...], frozenset[EvidenceNeed]]:
    reasons: list[str] = []
    needs: set[EvidenceNeed] = set()
    confidence = signals.recognition_confidence
    if confidence is not None and confidence < LOW_CONFIDENCE_BELOW:
        reasons.append("low_recognition_confidence")
        needs.add(EvidenceNeed.VISION)
    noise = signals.observation_noise
    if noise is not None and noise >= NOISY_AT_OR_ABOVE:
        reasons.append("noisy_observation")
        needs.add(EvidenceNeed.VISION)
    margin = signals.candidate_margin
    if margin is not None and margin < CANDIDATE_CLOSE_BELOW:
        reasons.append("candidate_close")
        needs.add(EvidenceNeed.VISION)
    if signals.scope.coverage < LOW_COVERAGE_BELOW:
        reasons.append("low_roi_coverage")
        needs.add(EvidenceNeed.VISION)
    if signals.recognition_error:
        reasons.append("recognition_error")
        needs.add(EvidenceNeed.VISION)
    if signals.frame_generation_mismatch:
        reasons.append("stale_frame")
        needs.add(EvidenceNeed.VISION)
    if signals.recent_failure:
        reasons.append("recent_failure")
        needs.add(EvidenceNeed.VISION)
    if signals.unknownness_persistent:
        reasons.append("unknownness_persistent")
        needs.add(EvidenceNeed.VISION)
    if signals.decision_disagreement:
        reasons.append("decision_disagreement")
        needs.add(EvidenceNeed.DECISION)
    if signals.reliability is ReliabilityStatus.CAUTION:
        reasons.append("reliability_caution")
        needs.add(EvidenceNeed.DECISION)
    if signals.reliability in (ReliabilityStatus.VERIFY, ReliabilityStatus.REJECT):
        reasons.append("reliability_verify")
        needs.update((EvidenceNeed.DECISION, EvidenceNeed.VERIFY))
    if signals.safety is SafetyStatus.SUSPICIOUS:
        reasons.append("safety_suspicious")
        needs.add(EvidenceNeed.VERIFY)
    if signals.high_risk:
        reasons.append("high_risk_action")
        needs.add(EvidenceNeed.DECISION)
    return tuple(reasons), frozenset(needs)


# {
#   "責務": {"_agreement": "需要と信号から必要な合意率を決める"},
#   "処理": ["高リスクなら最大にする", "判断の不一致・信頼度の警告があれば上げる", "それ以外は既定値にする"],
#   "引数": {"signals": "判断材料", "needs": "需要の集合"},
#   "戻り値": {"float": "必要な合意率（0.6〜1.0）"}
# }
def _agreement(signals: EvidenceSignals, needs: frozenset[EvidenceNeed]) -> float:
    if signals.high_risk:
        return HIGH_RISK_AGREEMENT
    if EvidenceNeed.DECISION in needs:
        return DISAGREEMENT_AGREEMENT
    return DEFAULT_AGREEMENT


# {
#   "責務": {"_ordered_candidates": "需要に合う候補を、cheap-firstの順に並べる"},
#   "処理": ["需要が一致する候補だけを残す", "cheapを先にし、次に計算量・時間・IDの順に並べる"],
#   "引数": {"options": "登録された候補", "need": "解決したい需要"},
#   "戻り値": {"list": "並べた候補の列"}
# }
def _ordered_candidates(
    options: tuple[EvidenceOption, ...], need: EvidenceNeed
) -> list[EvidenceOption]:
    candidates = [option for option in options if option.addresses is need]
    return sorted(
        candidates,
        key=lambda o: (not o.cheap, o.compute_units, o.latency_ms, o.option_id),
    )


# {
#   "責務": {"plan_evidence": "1Stepの追加Evidence計画を、予算と候補から決定論的に作る"},
#   "処理": [
#     "入力と候補を検査する",
#     "BLOCKなら追加を選ばずABSTAINを返す",
#     "需要がなければ1-passで早期終了する",
#     "需要ごとにcheap-firstで、予算に入る候補を1件選ぶ",
#     "満たせなかった需要から判断（ABSTAIN・OBSERVE_MORE・停止）を決める"
#   ],
#   "引数": {
#     "signals": "判断材料", "budget": "予算", "options": "追加Evidenceの候補の並び（256件まで）"
#   },
#   "戻り値": {"EvidencePlanResult": "計画と判断"},
#   "エラー": {"ValueError": "入力・候補が不正、または候補IDが重複"}
# }
def plan_evidence(
    signals: EvidenceSignals,
    *,
    budget: EvidenceBudget,
    options: tuple[EvidenceOption, ...],
) -> EvidencePlanResult:
    if not isinstance(signals, EvidenceSignals) or not isinstance(
        budget, EvidenceBudget
    ):
        raise ValueError("signals and budget must be typed contracts")
    if type(options) is not tuple or len(options) > MAX_OPTIONS:
        raise ValueError(f"options must be a tuple of at most {MAX_OPTIONS} items")
    seen: set[str] = set()
    for option in options:
        if not isinstance(option, EvidenceOption):
            raise ValueError("options must contain EvidenceOption items")
        if option.option_id in seen:
            raise ValueError("option_id must be unique")
        seen.add(option.option_id)

    reasons, needs = _triggers(signals)
    baseline = EvidencePlan(
        observation_frames=1,
        decision_samples=1,
        semantic_verifier=False,
        required_agreement=DEFAULT_AGREEMENT,
        method_ids=(),
        early_exit=False,
        deadline_ms=float(budget.deadline_ms),
        compute_units=1,
        escalation_ceiling=budget.max_escalations,
    )
    if signals.safety is SafetyStatus.BLOCK:
        # 安全規則の遮断は、どの予算でも追加Evidenceで上書きしない
        return EvidencePlanResult(
            plan=baseline,
            decision=PlanningOutcome.ABSTAIN,
            stop=False,
            reasons=("safety_block",),
            unmet=(),
            budget_exhausted=False,
        )
    if not needs:
        # 需要が無い1-pass。最も安い経路で終える
        return EvidencePlanResult(
            plan=EvidencePlan(
                observation_frames=1,
                decision_samples=1,
                semantic_verifier=False,
                required_agreement=DEFAULT_AGREEMENT,
                method_ids=(),
                early_exit=True,
                deadline_ms=float(budget.deadline_ms),
                compute_units=1,
                escalation_ceiling=budget.max_escalations,
            ),
            decision=None,
            stop=False,
            reasons=(),
            unmet=(),
            budget_exhausted=False,
        )

    frames = 1
    samples = 1
    verifier = False
    method_ids: list[str] = []
    units = 1
    latency = 0.0
    unmet: list[EvidenceNeed] = []
    deadline_hit = False
    for need in (EvidenceNeed.VISION, EvidenceNeed.DECISION, EvidenceNeed.VERIFY):
        if need not in needs:
            continue
        chosen = None
        # 時間超過で棄却した候補の記録は需要ごとに持つ（代替で解決した需要の停止理由にしないため）
        need_deadline_hit = False
        for option in _ordered_candidates(options, need):
            if len(method_ids) >= budget.max_escalations:
                break
            if units + option.compute_units > budget.max_compute_units:
                continue
            if option.frames > budget.max_frames or option.samples > budget.max_samples:
                continue
            # 他の予算で入らない候補は、時間超過の根拠にしない
            if latency + option.latency_ms > budget.deadline_ms:
                need_deadline_hit = True
                continue
            chosen = option
            break
        if chosen is None:
            unmet.append(need)
            # 未達で終わった需要の時間超過だけを停止の根拠にする
            deadline_hit = deadline_hit or need_deadline_hit
            continue
        method_ids.append(chosen.option_id)
        units += chosen.compute_units
        latency += chosen.latency_ms
        frames = max(frames, chosen.frames)
        samples = max(samples, chosen.samples)
        verifier = verifier or chosen.verifier

    plan = EvidencePlan(
        observation_frames=frames,
        decision_samples=samples,
        semantic_verifier=verifier,
        required_agreement=_agreement(signals, needs),
        method_ids=tuple(method_ids),
        early_exit=False,
        deadline_ms=float(budget.deadline_ms),
        compute_units=units,
        escalation_ceiling=budget.max_escalations,
    )
    return _judge(plan, reasons, tuple(unmet), deadline_hit)


# {
#   "責務": {"_judge": "満たせなかった需要から、判断と停止を決める"},
#   "処理": ["需要が無ければ計画どおり進める", "時間切れで未達なら停止（STOP）にする", "判断・検証が未達ならABSTAINにする", "観測だけが未達ならOBSERVE_MORE（追加の方法は使わず1回取り直す）にする"],
#   "引数": {"plan": "計画", "reasons": "発火したtrigger", "unmet": "未達の需要", "deadline_hit": "未達で終わった需要が、時間超過で候補を捨てたか"},
#   "戻り値": {"EvidencePlanResult": "判断付きの結果"}
# }
def _judge(
    plan: EvidencePlan,
    reasons: tuple[str, ...],
    unmet: tuple[EvidenceNeed, ...],
    deadline_hit: bool,
) -> EvidencePlanResult:
    if not unmet:
        return EvidencePlanResult(plan, None, False, reasons, (), False)
    if deadline_hit:
        return EvidencePlanResult(
            plan, PlanningOutcome.ABSTAIN, True, reasons, unmet, True
        )
    if EvidenceNeed.DECISION in unmet or EvidenceNeed.VERIFY in unmet:
        return EvidencePlanResult(
            plan, PlanningOutcome.ABSTAIN, False, reasons, unmet, True
        )
    return EvidencePlanResult(
        plan, PlanningOutcome.OBSERVE_MORE, False, reasons, unmet, True
    )
