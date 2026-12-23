"""観測と反例から、操作と状態遷移の力学仮説を生成・更新する純粋な契約。

ゲーム名に依存しない信号条件と操作の役割で規則を表します。出力は常に仮説であり、
確定したルール・操作許可ではありません。LLM・OS・保存処理は呼びません。
設計: doc/design/issue-783-rule-hypotheses.md
"""

import hashlib
import json
from dataclasses import asdict, replace
from typing import Any

from ai_game_player.evaluation_signals import (
    Availability,
    EvaluationSignalV2,
    SignalKind,
)
from ai_game_player.knowledge_scope import KnowledgeScope
from ai_game_player.world_model_hypothesis_types import (
    ActionPattern,
    DeltaKind,
    EvidenceEntry,
    ExperienceSlice,
    HypothesisConfidence,
    HypothesisPolicy,
    HypothesisProvenance,
    HypothesisRecord,
    HypothesisStatus,
    HypothesisUpdate,
    MechanicsHypothesis,
    MechanicsHypothesisStore,
    NextStatePrediction,
    Operator,
    OutcomeAlternative,
    PredictedSignalDelta,
    SignalPredicate,
)

__all__ = [
    "ActionPattern",
    "DeltaKind",
    "EvidenceEntry",
    "ExperienceSlice",
    "HypothesisConfidence",
    "HypothesisPolicy",
    "HypothesisProvenance",
    "HypothesisRecord",
    "HypothesisStatus",
    "HypothesisUpdate",
    "MechanicsHypothesis",
    "MechanicsHypothesisStore",
    "NextStatePrediction",
    "Operator",
    "OutcomeAlternative",
    "PredictedSignalDelta",
    "SignalPredicate",
    "predict_next",
    "propose_and_update",
]


# {
#   "責務": {"_observed": "観測した事実の信号だけをキーで引ける形にする"},
#   "処理": ["OBSERVED の信号だけを残す", "同じキーが複数あれば曖昧として除く"],
#   "引数": {"signals": "信号の tuple"},
#   "戻り値": {"facts": "キーから信号への辞書"}
# }
def _observed(
    signals: tuple[EvaluationSignalV2, ...],
) -> dict[str, EvaluationSignalV2]:
    found: dict[str, EvaluationSignalV2] = {}
    repeated: set[str] = set()
    for signal in signals:
        if signal.availability is not Availability.OBSERVED:
            continue
        if signal.key in found:
            repeated.add(signal.key)
        found[signal.key] = signal
    return {key: value for key, value in found.items() if key not in repeated}


# {
#   "責務": {"_rejection": "学習に使えない事象の理由を返す"},
#   "処理": [
#     "無送信・dry-run を拒否する", "観測の欠落を拒否する",
#     "session・target・世代・時計が混ざる事象を拒否する", "操作前より新しくない観測を拒否する"
#   ],
#   "引数": {"item": "事象", "policy": "方針"},
#   "戻り値": {"reason": "拒否理由。使える場合は None"}
# }
def _rejection(item: ExperienceSlice, policy: HypothesisPolicy) -> str | None:
    if item.dry_run:
        return "dry_run"
    if item.action is not None and (not item.action_sent or item.action_ref is None):
        return "action_not_sent"
    if item.action is None and (item.action_sent or item.action_ref is not None):
        return "control_has_action"
    before, after = _observed(item.before), _observed(item.after)
    if not before or not after:
        return "missing_observation"
    signals = (*before.values(), *after.values())
    identities = {
        (
            s.session_id,
            s.target_id,
            s.source_generation,
            s.run_generation,
            s.clock_id,
        )
        for s in signals
    }
    if len(identities) != 1:
        return "mixed_context"
    generation = signals[0].run_generation
    if generation < policy.min_run_generation or (
        item.action is not None and item.action_run_generation != generation
    ):
        return "old_epoch"
    if signals[0].clock_id is None or any(s.captured_ns is None for s in signals):
        return "unverifiable_order"
    if min(s.captured_ns or 0 for s in after.values()) <= max(
        s.captured_ns or 0 for s in before.values()
    ):
        return "not_fresh_after"
    return None


# {
#   "責務": {"_holds": "前提条件1件が観測で成り立つかを判定する"},
#   "処理": ["信号がないか型・単位が違えば不明にする", "演算子で比較する"],
#   "引数": {"predicate": "前提条件", "facts": "観測した信号の辞書"},
#   "戻り値": {"result": "True・False、判定できなければ None"}
# }
def _holds(
    predicate: SignalPredicate, facts: dict[str, EvaluationSignalV2]
) -> bool | None:
    signal = facts.get(predicate.key)
    if (
        signal is None
        or signal.kind is not predicate.kind
        or signal.unit != predicate.unit
    ):
        return None
    left: Any = signal.value
    right: Any = predicate.value
    if predicate.operator is Operator.EQ:
        return bool(left == right)
    if predicate.operator is Operator.NE:
        return bool(left != right)
    if predicate.operator is Operator.LT:
        return bool(left < right)
    if predicate.operator is Operator.LE:
        return bool(left <= right)
    if predicate.operator is Operator.GT:
        return bool(left > right)
    return bool(left >= right)


# {
#   "責務": {"_realized": "想定したキーで実際に起きた変化を前後の観測から作る"},
#   "処理": ["前後の型と単位が一致するかを調べる", "想定の型に合わせて変化を分類する"],
#   "引数": {"effect": "想定する変化", "before": "前の事実", "after": "後の事実"},
#   "戻り値": {"result": "（実現した変化, 想定と一致するか）。観測できなければ None"}
# }
def _realized(
    effect: PredictedSignalDelta,
    before: dict[str, EvaluationSignalV2],
    after: dict[str, EvaluationSignalV2],
) -> tuple[PredictedSignalDelta, bool] | None:
    old, new = before.get(effect.key), after.get(effect.key)
    if old is None or new is None:
        return None
    if any(s.kind is not effect.kind or s.unit != effect.unit for s in (old, new)):
        return None
    old_value: Any = old.value
    new_value: Any = new.value
    if old_value == new_value:
        change, value = DeltaKind.UNCHANGED, None
    elif effect.change in (DeltaKind.INCREASE, DeltaKind.DECREASE):
        change = DeltaKind.INCREASE if new_value > old_value else DeltaKind.DECREASE
        value = None
    else:
        change, value = DeltaKind.SET, new_value
    actual = PredictedSignalDelta(effect.key, effect.kind, effect.unit, change, value)
    matched = (
        new_value == effect.value
        if effect.change is DeltaKind.SET
        else change is effect.change
    )
    return actual, matched


# {
#   "責務": {"_judge": "仮説に対する事象1件の判定と証拠を作る"},
#   "処理": [
#     "scope・操作・遅延が対象外の事象は使わない", "前提が偽なら out_of_scope、不明なら unobserved にする",
#     "無操作の対照区間で効果が起きれば spontaneous にする", "複数操作の区間は原因を特定せず unobserved にする"
#   ],
#   "引数": {"hypothesis": "仮説", "item": "使える事象"},
#   "戻り値": {"entry": "証拠。この仮説と無関係なら None"}
# }
def _judge(
    hypothesis: MechanicsHypothesis, item: ExperienceSlice
) -> EvidenceEntry | None:
    if item.scope != hypothesis.context_scope:
        return None
    if item.action is not None:
        low, high = hypothesis.delay_window_steps
        if item.action != hypothesis.action_pattern:
            return None
        if not low <= item.delay_steps <= high:
            return None
    before, after = _observed(item.before), _observed(item.after)
    held = [_holds(predicate, before) for predicate in hypothesis.preconditions]
    outcomes = [_realized(effect, before, after) for effect in hypothesis.effects]
    seen = [outcome for outcome in outcomes if outcome is not None]
    known = len(seen) == len(outcomes)
    matched = known and all(same for _, same in seen)
    if item.action is None:
        # 対照区間は、操作なしでも同じ効果が起きた場合だけ証拠にします。
        if False in held or None in held or not matched:
            return None
        verdict = "spontaneous"
    elif False in held:
        verdict = "out_of_scope"
    elif None in held or not known or item.concurrent_action_refs:
        verdict = "unobserved"
    else:
        verdict = "support" if matched else "contradiction"
    facts = tuple(
        sorted(
            (s.key, s.kind.value, s.unit, s.value)
            for s in before.values()
            if s.kind in (SignalKind.BOOLEAN, SignalKind.CATEGORY)
        )[:16]
    )
    keys = [
        f"ref:{item.ref}",
        *(f"obs:{s.observation_ref}" for s in after.values()),
    ]
    if item.correlation_group is not None:
        keys.append(f"group:{item.correlation_group}")
    keys.extend(
        f"signal:{s.correlation_group}"
        for s in after.values()
        if s.correlation_group is not None
    )
    if item.action_ref is not None:
        keys.append(f"action:{item.action_ref}")
    return EvidenceEntry(
        item.ref,
        item.episode_ref,
        verdict,
        tuple(sorted(set(keys))),
        facts,
        tuple(actual for actual, _ in seen),
        _digest(asdict(item)),
    )


# {
#   "責務": {"_digest": "値の正規化 JSON の指紋を作る"},
#   "処理": ["キー順を固定した JSON にする", "SHA-256 を計算する"],
#   "引数": {"value": "JSON にできる値（Enum は値にする）"},
#   "戻り値": {"digest": "16進の指紋"}
# }
def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


# {
#   "責務": {"_canonical": "値を順序の固定した JSON のバイト列にする"},
#   "処理": ["Enum を値にして JSON にする"],
#   "引数": {"value": "JSON にできる値"},
#   "戻り値": {"data": "UTF-8 のバイト列"}
# }
def _canonical(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=lambda item: item.value,
    ).encode()


# {
#   "責務": {"_independent": "出所を共有する証拠をまとめ、独立した塊にする"},
#   "処理": ["鍵が重なる証拠を同じ塊へ併合する"],
#   "引数": {"entries": "証拠の tuple"},
#   "戻り値": {"clusters": "塊ごとの証拠の一覧"}
# }
def _independent(entries: tuple[EvidenceEntry, ...]) -> list[list[EvidenceEntry]]:
    clusters: list[tuple[set[str], list[EvidenceEntry]]] = []
    for entry in entries:
        keys, members = set(entry.independence_keys), [entry]
        rest = []
        for other_keys, other_members in clusters:
            if keys & other_keys:
                keys |= other_keys
                members = other_members + members
            else:
                rest.append((other_keys, other_members))
        clusters = [*rest, (keys, members)]
    return [members for _, members in clusters]


# {
#   "責務": {"_assess": "証拠から件数・代替結果・未知の割合・状態を再計算する"},
#   "処理": [
#     "独立した塊ごとに支持・矛盾を数える。支持と矛盾が混ざる塊は数えない",
#     "規則を選ぶのに使った事象と同じ出所の支持は数えない",
#     "矛盾があれば REFUTED、対照区間で効果が起きれば PROPOSED、独立支持が基準以上なら SUPPORTED にする",
#     "内容が変われば版を上げ、直前の版を parent_ref にする"
#   ],
#   "引数": {"record": "更新後の証拠を持つ記録", "previous": "更新前の仮説", "policy": "方針"},
#   "戻り値": {"record": "仮説を更新した記録"}
# }
def _assess(
    record: HypothesisRecord,
    previous: MechanicsHypothesis,
    policy: HypothesisPolicy,
) -> HypothesisRecord:
    support = contradiction = 0
    alternatives: dict[tuple[PredictedSignalDelta, ...], int] = {}
    for members in _independent(record.evidence):
        decided = [e for e in members if e.verdict in ("support", "contradiction")]
        verdicts = {e.verdict for e in decided}
        if len(verdicts) != 1:
            continue
        # 前提を選んだ証拠で、その前提を確認したことにはできません。
        if verdicts == {"support"} and any(
            e.slice_ref in record.derivation_refs for e in members
        ):
            continue
        support += verdicts == {"support"}
        contradiction += verdicts == {"contradiction"}
        alternatives[decided[0].realized] = alternatives.get(decided[0].realized, 0) + 1
    observed = support + contradiction
    if contradiction:
        status = HypothesisStatus.REFUTED
    elif record.count("spontaneous") or record.capacity_blocked:
        status = HypothesisStatus.PROPOSED
    elif support >= policy.min_support:
        status = HypothesisStatus.SUPPORTED
    elif record.count("out_of_scope") and not (observed or record.count("support")):
        status = HypothesisStatus.OUT_OF_SCOPE
    else:
        status = HypothesisStatus.PROPOSED
    updated = replace(
        previous,
        source_episode_refs=tuple(
            sorted(
                set(previous.source_episode_refs)
                | {e.episode_ref for e in record.evidence}
            )
        )[: policy.max_evidence],
        outcome_alternatives=tuple(
            OutcomeAlternative(effects, count)
            for effects, count in sorted(
                alternatives.items(),
                key=lambda pair: _digest([asdict(e) for e in pair[0]]),
            )
        ),
        # 1件分を未知に残す経験則です。較正した確率ではありません。
        unknown_mass=1.0 / (observed + 1),
        confidence_kind=HypothesisConfidence.HEURISTIC
        if observed
        else HypothesisConfidence.UNKNOWN,
        support_count=support,
        contradiction_count=contradiction,
        status=status,
    )
    if updated != previous:
        updated = replace(
            updated,
            version=previous.version + 1,
            parent_ref=f"{previous.id}@{previous.version}",
        )
    return replace(record, hypothesis=updated)


# {
#   "責務": {"_fresh": "提案の検証状態と件数を消し、未検証の仮説にする"},
#   "処理": ["提案が名乗る状態・件数・信頼度を使わない"],
#   "引数": {"proposal": "提案された仮説"},
#   "戻り値": {"hypothesis": "版1の PROPOSED 仮説"}
# }
def _fresh(proposal: MechanicsHypothesis) -> MechanicsHypothesis:
    return replace(
        proposal,
        version=1,
        parent_ref=None,
        source_episode_refs=(),
        outcome_alternatives=(),
        unknown_mass=1.0,
        confidence_kind=HypothesisConfidence.UNKNOWN,
        support_count=0,
        contradiction_count=0,
        status=HypothesisStatus.PROPOSED,
    )


# {
#   "責務": {"_alternatives": "反証された仮説から、前提を1件足した代替仮説を作る"},
#   "処理": [
#     "支持の全件で同じ値を持つ非数値の事実を候補にする",
#     "矛盾の全件で異なる値が観測されたキーだけを前提にする"
#   ],
#   "引数": {"record": "反証された記録"},
#   "戻り値": {"proposals": "代替仮説の一覧。説明できるキーがなければ空"}
# }
def _alternatives(record: HypothesisRecord) -> list[MechanicsHypothesis]:
    base = record.hypothesis
    supports = [e for e in record.evidence if e.verdict == "support"]
    failures = [e for e in record.evidence if e.verdict == "contradiction"]
    if not supports or not failures:
        return []
    used = {predicate.key for predicate in base.preconditions}
    found = []
    for key, kind, unit, value in supports[0].facts:
        if key in used:
            continue
        if not all((key, kind, unit, value) in e.facts for e in supports):
            continue
        if not all(
            any(f[:3] == (key, kind, unit) and f[3] != value for f in e.facts)
            for e in failures
        ):
            continue
        predicate = SignalPredicate(key, SignalKind(kind), unit, Operator.EQ, value)
        suffix = _digest(asdict(predicate))[:8]
        found.append(
            _fresh(
                replace(
                    base,
                    id=f"{base.id[:100]}.alt.{suffix}",
                    preconditions=(*base.preconditions, predicate),
                    provenance=HypothesisProvenance.SELF_INFERRED,
                )
            )
        )
    return found


# {
#   "責務": {"_rule": "仮説の規則部分（検証結果を除く）を取り出す"},
#   "処理": ["scope・操作・前提・効果・遅延を組にする"],
#   "引数": {"hypothesis": "仮説"},
#   "戻り値": {"rule": "比較用の組"}
# }
def _rule(hypothesis: MechanicsHypothesis) -> tuple[object, ...]:
    return (
        hypothesis.context_scope,
        hypothesis.action_pattern,
        frozenset(hypothesis.preconditions),
        frozenset(hypothesis.effects),
        hypothesis.delay_window_steps,
    )


# {
#   "責務": {"_apply": "記録1件へ事象群を足して再評価する"},
#   "処理": [
#     "同じ参照の再送は無視し、内容が違えば拒否する", "証拠の上限を超えた事象は保留にして支持を止める",
#     "再計算する"
#   ],
#   "引数": {"record": "記録", "slices": "使える事象", "policy": "方針", "rejected": "拒否の追記先", "unresolved": "保留の追記先"},
#   "戻り値": {"record": "更新した記録"}
# }
def _apply(
    record: HypothesisRecord,
    slices: list[ExperienceSlice],
    policy: HypothesisPolicy,
    rejected: set[tuple[str, str]],
    unresolved: set[str],
) -> HypothesisRecord:
    previous = record.hypothesis
    evidence = list(record.evidence)
    known = {entry.slice_ref: entry.digest for entry in evidence}
    blocked = record.capacity_blocked
    for item in slices:
        entry = _judge(previous, item)
        if entry is None:
            continue
        if item.ref in known:
            if known[item.ref] != entry.digest:
                rejected.add((item.ref, "ref_content_mismatch"))
            continue
        if len(evidence) >= policy.max_evidence:
            blocked = True
            unresolved.add(item.ref)
            continue
        known[item.ref] = entry.digest
        evidence.append(entry)
    if len(evidence) == len(record.evidence) and blocked == record.capacity_blocked:
        return record
    return _assess(
        replace(record, evidence=tuple(evidence), capacity_blocked=blocked),
        previous,
        policy,
    )


# {
#   "責務": {"_conflicts": "同じ操作の仮説が同じ事象で食い違う組を列挙する"},
#   "処理": ["同じ scope と操作の組で、支持と矛盾が分かれる事象を集める"],
#   "引数": {"records": "記録の一覧"},
#   "戻り値": {"conflicts": "（仮説ID, 仮説ID, 事象参照）の tuple"}
# }
def _conflicts(
    records: list[HypothesisRecord],
) -> tuple[tuple[str, str, str], ...]:
    found = set()
    for left in records:
        for right in records:
            a, b = left.hypothesis, right.hypothesis
            if a.id >= b.id or (a.context_scope, a.action_pattern) != (
                b.context_scope,
                b.action_pattern,
            ):
                continue
            others = {e.slice_ref: e.verdict for e in right.evidence}
            for entry in left.evidence:
                pair = {entry.verdict, others.get(entry.slice_ref)}
                # 片方だけが矛盾する事象は、2仮説が同じ観測を違って説明している印です。
                if "contradiction" in pair and pair & {"support", "out_of_scope"}:
                    found.add((a.id, b.id, entry.slice_ref))
    return tuple(sorted(found))


# {
#   "責務": {"propose_and_update": "提案と観測から仮説の Store を純粋に更新する"},
#   "処理": [
#     "事象数の上限を超えたら何も変えず CAPACITY を返す", "使えない事象を理由付きで除く",
#     "提案を未検証にして登録する。上限超過と識別子の衝突は保留にする",
#     "各仮説を再評価し、反証された仮説の代替を作る", "Store が大きすぎれば元の Store を返す"
#   ],
#   "引数": {"history": "観測の事象", "proposals": "提案された仮説", "previous": "直前の Store", "policy": "容量と基準"},
#   "戻り値": {"update": "状態・新しい Store・拒否・保留・衝突"}
# }
def propose_and_update(
    history: tuple[ExperienceSlice, ...],
    proposals: tuple[MechanicsHypothesis, ...],
    previous: MechanicsHypothesisStore,
    policy: HypothesisPolicy = HypothesisPolicy(),
) -> HypothesisUpdate:
    if len(history) > policy.max_events:
        return HypothesisUpdate(
            "CAPACITY", previous, unresolved=tuple(item.ref for item in history)
        )
    rejected: set[tuple[str, str]] = set()
    unresolved: set[str] = set()
    slices = []
    for item in history:
        reason = _rejection(item, policy)
        if reason is None:
            slices.append(item)
        else:
            rejected.add((item.ref, reason))
    records = {record.hypothesis.id: record for record in previous.records}
    capacity = False

    # {
    #   "責務": {"register": "提案1件を上限を守って登録し、手元の事象で評価する"},
    #   "処理": ["上限と衝突を調べる", "同じ規則があれば足さない", "登録して評価する"],
    #   "引数": {"proposal": "提案された仮説", "derivation": "規則を選ぶのに使った事象の参照"},
    #   "戻り値": []
    # }
    def register(
        proposal: MechanicsHypothesis, derivation: tuple[str, ...] = ()
    ) -> None:
        nonlocal capacity
        existing = records.get(proposal.id)
        if existing is not None:
            if _rule(existing.hypothesis) != _rule(proposal):
                rejected.add((proposal.id, "id_conflict"))
            return
        if any(_rule(r.hypothesis) == _rule(proposal) for r in records.values()):
            return
        in_scope = sum(
            r.hypothesis.context_scope == proposal.context_scope
            for r in records.values()
        )
        if (
            in_scope >= policy.max_hypotheses
            or len(proposal.preconditions) > policy.max_preconditions
            or len(proposal.effects) > policy.max_effects
        ):
            capacity = True
            unresolved.add(proposal.id)
            return
        start = HypothesisRecord(_fresh(proposal), derivation_refs=derivation)
        records[proposal.id] = _apply(start, slices, policy, rejected, unresolved)

    for key, record in list(records.items()):
        records[key] = _apply(record, slices, policy, rejected, unresolved)
    for proposal in proposals:
        register(proposal)
    for record in list(records.values()):
        if record.hypothesis.status is HypothesisStatus.REFUTED:
            used = tuple(sorted(e.slice_ref for e in record.evidence))
            for alternative in _alternatives(record):
                register(alternative, used)
    ordered = [records[key] for key in sorted(records)]
    if len(_canonical([asdict(r) for r in ordered])) > policy.max_store_bytes:
        return HypothesisUpdate(
            "CAPACITY",
            previous,
            tuple(sorted(rejected)),
            tuple(sorted({item.ref for item in history} | {p.id for p in proposals})),
        )
    capacity = capacity or any(item.ref in unresolved for item in history)
    return HypothesisUpdate(
        "CAPACITY" if capacity else "OK",
        MechanicsHypothesisStore(tuple(ordered)),
        tuple(sorted(rejected)),
        tuple(sorted(unresolved)),
        _conflicts(ordered),
    )


# {
#   "責務": {"predict_next": "現在の観測と操作に当てはまる仮説ごとの予測を返す"},
#   "処理": [
#     "反証済み・scope違い・操作違い・前提が確認できない仮説を除く",
#     "観測した結果の型に重みを付け、残りを未知にする"
#   ],
#   "引数": {"store": "仮説の Store", "scope": "現在の適用範囲", "signals": "現在の信号", "action": "検討する操作"},
#   "戻り値": {"predictions": "予測の tuple。空なら全て未知"}
# }
def predict_next(
    store: MechanicsHypothesisStore,
    scope: KnowledgeScope,
    signals: tuple[EvaluationSignalV2, ...],
    action: ActionPattern,
) -> tuple[NextStatePrediction, ...]:
    facts = _observed(signals)
    predictions = []
    for record in store.records:
        h = record.hypothesis
        if (
            h.status is HypothesisStatus.REFUTED
            or h.context_scope != scope
            or h.action_pattern != action
            or not all(_holds(p, facts) is True for p in h.preconditions)
        ):
            continue
        observed = sum(a.observed_count for a in h.outcome_alternatives)
        alternatives = tuple(
            (a.effects, a.observed_count / (observed + 1))
            for a in h.outcome_alternatives
        )
        predictions.append(
            NextStatePrediction(
                f"{h.id}@{h.version}", h.status, alternatives, h.unknown_mass
            )
        )
    return tuple(predictions)
