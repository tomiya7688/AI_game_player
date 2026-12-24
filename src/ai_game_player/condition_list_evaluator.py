"""Session終了・再起動条件のlistを、信号と前回の状態から評価する純粋な関数。

設計: doc/design/issue-384-condition-list.md
時刻（now）とframe番号は呼出し側が渡す。時刻関数は呼ばず、入力の状態を変更せず、新しい状態を返す。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from ai_game_player.condition_list_model import (
    ConditionAction,
    ConditionKind,
    ConditionList,
    ConditionRule,
    MatchResult,
)

# 根拠の文字列の上限（文字数）。matcher が長い根拠を返しても切り詰める。
MAX_EVIDENCE_CHARACTERS = 200


# {
#   "責務": "SessionSignals: 評価時点でのSessionの信号。判明していない信号は None にする",
#   "フィールド": {
#     "process_exited": "対象プロセスが終了したか（不明は None）",
#     "window_lost": "選択中の窓を失ったか（不明は None）",
#     "outcome_status": "構造化されたOutcomeの状態（不明は None）",
#     "elapsed_seconds": "経過秒数（不明は None）",
#     "step_count": "Step数（不明は None）",
#     "manual_completion": "利用者の明示的な完了信号（不明は None）",
#     "matchers": "matcher_id から MatchResult への対応"
#   }
# }
@dataclass(frozen=True)
class SessionSignals:
    process_exited: bool | None = None
    window_lost: bool | None = None
    outcome_status: str | None = None
    elapsed_seconds: float | None = None
    step_count: int | None = None
    manual_completion: bool | None = None
    matchers: Mapping[str, MatchResult] = field(default_factory=dict)


# {
#   "責務": "RuleState: 1規則の連続確認・解除・冷却の状態",
#   "フィールド": {
#     "consecutive_matches": "不発火の間に連続して成立した回数",
#     "consecutive_misses": "発火後に連続して不成立だった回数",
#     "fired": "発火済みで、解除を待っているか",
#     "cooldown_until": "この時刻までは再び発火しない（時刻は呼出し側が渡した now の単位）。未設定は None"
#   }
# }
@dataclass(frozen=True)
class RuleState:
    consecutive_matches: int = 0
    consecutive_misses: int = 0
    fired: bool = False
    cooldown_until: float | None = None


# {
#   "責務": "ConditionState: 全規則の状態を rule_id ごとに持つ不変の状態",
#   "フィールド": {
#     "rules": "rule_id から RuleState への対応。未登録の規則は初期状態とみなす"
#   }
# }
@dataclass(frozen=True)
class ConditionState:
    rules: Mapping[str, RuleState] = field(default_factory=dict)


# {
#   "責務": "RuleJudgement: 1規則の1回の判定結果と根拠",
#   "フィールド": {
#     "rule_id": "規則の識別子",
#     "matched": "この回の判定で成立したか（判定できない時は False）",
#     "reason": "判定の理由コード（例: signal_unknown、expect_mismatch、matched）",
#     "confidence": "判定に使った確信度（判定しなかった時は None）",
#     "evidence": "根拠の説明（200文字以内）"
#   }
# }
@dataclass(frozen=True)
class RuleJudgement:
    rule_id: str
    matched: bool
    reason: str
    confidence: float | None
    evidence: str


# {
#   "責務": "ConditionDecision: 1回の評価で採用された行動と、全規則の根拠",
#   "フィールド": {
#     "action": "採用された行動。成立した規則がなければ None",
#     "rule_id": "採用された規則の識別子。なければ None",
#     "fired_rule_ids": "この回に発火した規則の識別子（優先順）",
#     "judgements": "評価した全規則の判定結果（有効な規則のみ、入力順）"
#   }
# }
@dataclass(frozen=True)
class ConditionDecision:
    action: ConditionAction | None
    rule_id: str | None
    fired_rule_ids: tuple[str, ...]
    judgements: tuple[RuleJudgement, ...]

    # {
    #   "責務": "to_journal_event: 判定結果をEvent Journal用の辞書にする",
    #   "処理": "採用された行動・規則・発火一覧・各規則の根拠を、値だけからなる辞書へ変換する。",
    #   "引数": "now: 評価時刻（呼出し側の単位）, frame_index: 評価したframe番号",
    #   "戻り値": "dict[str, Any]: JSONへ直列化できる値だけの辞書"
    # }
    def to_journal_event(self, now: float, frame_index: int) -> dict[str, Any]:
        return {
            "event": "condition_decision",
            "now": _finite_float(now),
            "frame_index": int(frame_index),
            "action": self.action.value if self.action is not None else None,
            "rule_id": self.rule_id,
            "fired_rule_ids": list(self.fired_rule_ids),
            "judgements": [
                {
                    "rule_id": item.rule_id,
                    "matched": item.matched,
                    "reason": item.reason,
                    "confidence": item.confidence,
                    "evidence": item.evidence,
                }
                for item in self.judgements
            ],
        }


# {
#   "責務": "_finite_float: 値を有限な float として取り出す（取り出せなければ None）",
#   "処理": "bool と数以外は None にする。桁あふれ（巨大な int）と NaN・無限大も None にする。",
#   "引数": "value: 取り出す値",
#   "戻り値": "float | None: 有限な値。取り出せなければ None"
# }
def _finite_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


# {
#   "責務": "_unknown: 判定できない信号を不成立の判定として表す（fail-closed）",
#   "処理": "理由コードと根拠を入れ、成立を False にする。",
#   "引数": "rule_id: 規則の識別子, reason: 理由コード, evidence: 根拠の説明",
#   "戻り値": "RuleJudgement: 不成立の判定"
# }
def _unknown(rule_id: str, reason: str, evidence: str = "") -> RuleJudgement:
    return RuleJudgement(
        rule_id=rule_id,
        matched=False,
        reason=reason,
        confidence=None,
        evidence=evidence[:MAX_EVIDENCE_CHARACTERS],
    )


# {
#   "責務": "_judge_matcher: 外部または確定的な matcher の結果を、規則の条件と確信度で判定する",
#   "処理": "matcher の結果が無い、または matched が None なら不明とする。deterministic は確信度を 1.0 とみなす。確信度が有限でない、または範囲外なら不成立とする。matched が expect と一致し、確信度が min_confidence 以上の時だけ成立とする。",
#   "引数": "rule: 規則, signals: 評価時の信号",
#   "戻り値": "RuleJudgement: 判定結果"
# }
def _judge_matcher(rule: ConditionRule, signals: SessionSignals) -> RuleJudgement:
    spec = rule.when
    result = signals.matchers.get(spec.matcher_id or "")
    if not isinstance(result, MatchResult):
        return _unknown(rule.rule_id, "matcher_missing")
    if result.matched is None:
        return _unknown(rule.rule_id, "matcher_undetermined", result.evidence)
    evidence = str(result.evidence)[:MAX_EVIDENCE_CHARACTERS]
    if spec.deterministic:
        confidence = 1.0
    else:
        finite = _finite_float(result.confidence)
        if finite is None or not 0.0 <= finite <= 1.0:
            return _unknown(rule.rule_id, "invalid_confidence", evidence)
        confidence = finite
    if bool(result.matched) != spec.expect:
        return RuleJudgement(
            rule.rule_id, False, "expect_mismatch", confidence, evidence
        )
    if confidence < rule.min_confidence:
        return RuleJudgement(
            rule.rule_id, False, "below_min_confidence", confidence, evidence
        )
    return RuleJudgement(rule.rule_id, True, "matched", confidence, evidence)


# {
#   "責務": "_judge: 1規則の条件を信号から判定する",
#   "処理": "条件の種類ごとに信号を読む。信号が無い、または値が不正なら不明（不成立）とする。",
#   "引数": "rule: 規則, signals: 評価時の信号",
#   "戻り値": "RuleJudgement: 判定結果"
# }
def _judge(rule: ConditionRule, signals: SessionSignals) -> RuleJudgement:
    spec = rule.when
    kind = spec.kind
    if kind is ConditionKind.MATCHER:
        return _judge_matcher(rule, signals)
    if kind is ConditionKind.OUTCOME_STATUS:
        if signals.outcome_status is None:
            return _unknown(rule.rule_id, "signal_unknown")
        matched = signals.outcome_status == spec.status
    elif kind is ConditionKind.ELAPSED_AT_LEAST:
        elapsed = _finite_float(signals.elapsed_seconds)
        if elapsed is None:
            return _unknown(rule.rule_id, "signal_unknown")
        matched = elapsed >= (spec.seconds or 0.0)
    elif kind is ConditionKind.STEPS_AT_LEAST:
        if signals.step_count is None:
            return _unknown(rule.rule_id, "signal_unknown")
        matched = signals.step_count >= (spec.steps or 0)
    else:
        flag = {
            ConditionKind.PROCESS_EXITED: signals.process_exited,
            ConditionKind.WINDOW_LOST: signals.window_lost,
            ConditionKind.MANUAL_COMPLETION: signals.manual_completion,
        }.get(kind)
        if not isinstance(flag, bool):
            return _unknown(rule.rule_id, "signal_unknown")
        matched = flag
    reason = "matched" if matched else "not_matched"
    return RuleJudgement(rule.rule_id, matched, reason, None, kind.value)


# {
#   "責務": "_advance: 1規則の状態を1回の判定で進め、この回に発火したかを返す",
#   "処理": "発火前は成立の連続数を数え、persistence に達し冷却が終わっていれば発火して冷却時刻を設定する。発火後は不成立の連続数を数え、release に達したら再び発火できるようにする。",
#   "引数": "rule: 規則, judgement: 判定結果, previous: 前回の状態, now: 評価時刻",
#   "戻り値": "tuple[RuleState, bool]: 新しい状態と、この回に発火したか"
# }
def _advance(
    rule: ConditionRule,
    judgement: RuleJudgement,
    previous: RuleState,
    now: float,
) -> tuple[RuleState, bool]:
    if not previous.fired:
        matches = previous.consecutive_matches + 1 if judgement.matched else 0
        cooled = previous.cooldown_until is None or now >= previous.cooldown_until
        if judgement.matched and cooled and matches >= rule.persistence_frames:
            return RuleState(0, 0, True, now + rule.cooldown_seconds), True
        return RuleState(matches, 0, False, previous.cooldown_until), False
    misses = 0 if judgement.matched else previous.consecutive_misses + 1
    if misses >= rule.release_frames:
        return RuleState(0, 0, False, previous.cooldown_until), False
    return RuleState(0, misses, True, previous.cooldown_until), False


# {
#   "責務": "evaluate_condition_list: 信号と前回の状態から、採用する行動と新しい状態を決める",
#   "処理": "有効な規則を priority の小さい順、同じ priority は入力順で並べる。各規則を判定して状態を進め、発火した規則の先頭を採用する（first match）。採用されなかった発火も発火済みとして状態に残す。",
#   "引数": "condition_list: 検証済みの list, signals: 評価時の信号, state: 前回の状態, now: 評価時刻（有限な数）",
#   "戻り値": "tuple[ConditionDecision, ConditionState]: 判定結果と新しい状態（入力の状態は変えない）",
#   "エラー": "ValueError: now が有限な数でない時"
# }
def evaluate_condition_list(
    condition_list: ConditionList,
    signals: SessionSignals,
    state: ConditionState,
    now: float,
) -> tuple[ConditionDecision, ConditionState]:
    now_value = _finite_float(now)
    if now_value is None:
        raise ValueError("now は有限な数で渡してください")
    ordered = sorted(
        enumerate(condition_list.rules),
        key=lambda item: (item[1].priority, item[0]),
    )
    judgements: dict[str, RuleJudgement] = {}
    new_rules: dict[str, RuleState] = dict(state.rules)
    fired: list[str] = []
    for _, rule in ordered:
        if not rule.enabled:
            continue
        judgement = _judge(rule, signals)
        judgements[rule.rule_id] = judgement
        previous = state.rules.get(rule.rule_id, RuleState())
        new_state, did_fire = _advance(rule, judgement, previous, now_value)
        new_rules[rule.rule_id] = new_state
        if did_fire:
            fired.append(rule.rule_id)
    chosen = next(
        (rule for _, rule in ordered if rule.rule_id in fired),
        None,
    )
    # 入力順の判定一覧（有効な規則のみ）を作り直す。
    ordered_judgements = tuple(
        judgements[rule.rule_id]
        for rule in condition_list.rules
        if rule.rule_id in judgements
    )
    decision = ConditionDecision(
        action=chosen.then if chosen is not None else None,
        rule_id=chosen.rule_id if chosen is not None else None,
        fired_rule_ids=tuple(fired),
        judgements=ordered_judgements,
    )
    return decision, ConditionState(rules=new_rules)
