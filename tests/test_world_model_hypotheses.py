"""未知ゲームの力学仮説（Issue #783）の golden 試験。"""

import unittest

from ai_game_player.evaluation_signals import (
    Availability,
    ConfidenceKind,
    EvaluationSignalV2,
    SignalKind,
)
from ai_game_player.knowledge_scope import KnowledgeScope
from ai_game_player.world_model_hypotheses import (
    ActionPattern,
    DeltaKind,
    ExperienceSlice,
    HypothesisConfidence,
    HypothesisPolicy,
    HypothesisStatus,
    MechanicsHypothesis,
    MechanicsHypothesisStore,
    Operator,
    PredictedSignalDelta,
    SignalPredicate,
    predict_next,
    propose_and_update,
)

SCOPE = KnowledgeScope("game-x", "scene-a", "default", "player", "line")
PRESS = ActionPattern("button", "self", ("click",))


# {
#   "責務": {"signals": "試験用の観測信号を作る"},
#   "処理": ["値の型から信号の種類を決める"],
#   "引数": {"ref": "観測参照", "time": "取得時刻", "values": "キーと値", "target": "対象", "generation": "実行の世代"},
#   "戻り値": {"signals": "信号の tuple"}
# }
def signals(ref, time, values, target="window", generation=1):
    kinds = {bool: SignalKind.BOOLEAN, str: SignalKind.CATEGORY}
    return tuple(
        EvaluationSignalV2(
            key,
            kinds.get(type(value), SignalKind.NUMERIC),
            value,
            Availability.OBSERVED,
            ref,
            "session",
            target,
            1,
            generation,
            "unit",
            ConfidenceKind.UNASSESSED,
            "probe",
            "1",
            clock_id="clock",
            captured_ns=time,
        )
        for key, value in values.items()
    )


# {
#   "責務": {"event": "試験用の事象を作る"},
#   "処理": ["前後の信号と操作の receipt を組にする"],
#   "引数": {"number": "事象番号", "before": "前の値", "after": "後の値", "changes": "事象の上書き項目"},
#   "戻り値": {"slice": "事象"}
# }
def event(number, before, after, **changes):
    fields = {
        "action": PRESS,
        "action_ref": f"receipt-{number}",
        "action_sent": True,
        "action_run_generation": 1,
    }
    fields.update(changes)
    return ExperienceSlice(
        f"slice-{number}",
        f"episode-{number}",
        fields.pop("scope", SCOPE),
        signals(f"before-{number}", number * 10, before),
        signals(f"after-{number}", number * 10 + 1, after),
        **fields,
    )


# {
#   "責務": {"proposal": "試験用の提案仮説を作る"},
#   "処理": ["操作と効果を固定し、前提を足す"],
#   "引数": {"name": "識別子", "effect": "効果", "preconditions": "前提", "changes": "上書き項目"},
#   "戻り値": {"hypothesis": "仮説"}
# }
def proposal(name, effect, *preconditions, **changes):
    return MechanicsHypothesis(
        name, SCOPE, PRESS, (effect,), tuple(preconditions), **changes
    )


OPENS = PredictedSignalDelta(
    "ui.dialog", SignalKind.BOOLEAN, "unit", DeltaKind.SET, True
)
HP_DOWN = PredictedSignalDelta(
    "state.hp", SignalKind.NUMERIC, "unit", DeltaKind.DECREASE
)


# {
#   "責務": {"run": "空の Store から1回更新する"},
#   "処理": ["事象と提案を渡す"],
#   "引数": {"history": "事象", "proposals": "提案"},
#   "戻り値": {"update": "更新結果"}
# }
def run(history, proposals):
    return propose_and_update(
        tuple(history), tuple(proposals), MechanicsHypothesisStore()
    )


# {
#   "責務": {"WorldModelHypothesisTests": "仮説の生成・改訂・上限の golden を確かめる"},
#   "フィールド": {}
# }
class WorldModelHypothesisTests(unittest.TestCase):
    def test_scene_change_keeps_two_hypotheses_and_conflict(self):
        history = [
            event(
                n,
                {"ui.dialog": False, "scene.id": scene},
                {"ui.dialog": opened, "scene.id": scene},
            )
            for n, scene, opened in (
                (1, "menu", True),
                (2, "menu", True),
                (3, "battle", False),
            )
        ]
        update = run(history, [proposal("open", OPENS)])
        base = update.store.get("open").hypothesis
        self.assertIs(base.status, HypothesisStatus.REFUTED)
        self.assertEqual((base.support_count, base.contradiction_count), (2, 1))
        self.assertEqual(len(base.outcome_alternatives), 2)
        self.assertIsNotNone(base.parent_ref)
        alternatives = [r for r in update.store.records if r.hypothesis.id != "open"]
        self.assertEqual(len(alternatives), 1)
        scoped = alternatives[0]
        self.assertEqual(scoped.hypothesis.preconditions[0].key, "scene.id")
        # 前提を選んだ観測だけでは支持にしません。新しい観測2件で支持になります。
        self.assertIs(scoped.hypothesis.status, HypothesisStatus.PROPOSED)
        self.assertEqual(scoped.hypothesis.support_count, 0)
        self.assertEqual(scoped.count("out_of_scope"), 1)
        self.assertEqual(update.conflicts[0][2], "slice-3")
        fresh = tuple(
            event(
                n,
                {"ui.dialog": False, "scene.id": "menu"},
                {"ui.dialog": True, "scene.id": "menu"},
            )
            for n in (4, 5)
        )
        later = propose_and_update((*history, *fresh), (), update.store).store
        promoted = later.get(scoped.hypothesis.id).hypothesis
        self.assertIs(promoted.status, HypothesisStatus.SUPPORTED)
        self.assertEqual(promoted.support_count, 2)

    def test_key_requirement_is_derived_without_game_names(self):
        door = PredictedSignalDelta(
            "door.open", SignalKind.BOOLEAN, "unit", DeltaKind.SET, True
        )
        history = [
            event(
                n,
                {"item.held": held, "door.open": False},
                {"item.held": held, "door.open": held},
            )
            for n, held in ((1, True), (2, False), (3, True))
        ]
        update = run(history, [proposal("door", door)])
        derived = [r for r in update.store.records if r.hypothesis.id != "door"]
        predicate = derived[0].hypothesis.preconditions[0]
        self.assertEqual((predicate.key, predicate.value), ("item.held", True))
        self.assertIs(derived[0].hypothesis.status, HypothesisStatus.PROPOSED)

    def test_effect_without_action_is_not_supported(self):
        history = [
            event(1, {"state.hp": 9}, {"state.hp": 8}),
            event(2, {"state.hp": 8}, {"state.hp": 7}),
            event(
                3,
                {"state.hp": 7},
                {"state.hp": 6},
                action=None,
                action_ref=None,
                action_sent=False,
                action_run_generation=None,
            ),
        ]
        record = run(history, [proposal("hp", HP_DOWN)]).store.get("hp")
        self.assertIs(record.hypothesis.status, HypothesisStatus.PROPOSED)
        self.assertEqual(record.count("spontaneous"), 1)

    def test_unsent_dry_run_old_epoch_and_mixed_target_are_rejected(self):
        values = ({"state.hp": 9}, {"state.hp": 8})
        mixed = ExperienceSlice(
            "slice-4",
            "episode-4",
            SCOPE,
            signals("b", 1, values[0]),
            signals("a", 2, values[1], target="other"),
            PRESS,
            "receipt-4",
            True,
            action_run_generation=1,
        )
        update = run(
            [
                event(1, *values, action_sent=False),
                event(2, *values, dry_run=True),
                event(3, *values, action_run_generation=0),
                mixed,
            ],
            [proposal("hp", HP_DOWN)],
        )
        self.assertEqual(
            [reason for _, reason in update.rejected],
            ["action_not_sent", "dry_run", "old_epoch", "mixed_context"],
        )
        self.assertEqual(update.store.get("hp").evidence, ())

    def test_correlated_sources_count_once_and_claims_are_ignored(self):
        history = [
            event(n, {"state.hp": 9}, {"state.hp": 8}, correlation_group="same")
            for n in (1, 2)
        ]
        claimed = proposal(
            "hp",
            HP_DOWN,
            status=HypothesisStatus.SUPPORTED,
            support_count=99,
            unknown_mass=0.0,
            confidence_kind=HypothesisConfidence.CALIBRATED,
        )
        hypothesis = run(history, [claimed]).store.get("hp").hypothesis
        self.assertEqual(hypothesis.support_count, 1)
        self.assertIs(hypothesis.status, HypothesisStatus.PROPOSED)
        self.assertIs(hypothesis.confidence_kind, HypothesisConfidence.HEURISTIC)
        self.assertEqual(hypothesis.unknown_mass, 0.5)

    def test_other_scope_does_not_refute_and_resend_is_not_recounted(self):
        history = tuple(event(n, {"state.hp": 9}, {"state.hp": 8}) for n in (1, 2))
        first = run(history, [proposal("hp", HP_DOWN)])
        other = KnowledgeScope("game-x", "scene-b", "default", "player", "line")
        again = propose_and_update(
            (*history, event(3, {"state.hp": 9}, {"state.hp": 9}, scope=other)),
            (),
            first.store,
        )
        self.assertEqual(again.store, first.store)
        self.assertIs(
            again.store.get("hp").hypothesis.status, HypothesisStatus.SUPPORTED
        )

    def test_prediction_keeps_unknown_mass_and_skips_refuted(self):
        history = [event(n, {"state.hp": 9}, {"state.hp": 8}) for n in (1, 2)]
        store = run(history, [proposal("hp", HP_DOWN)]).store
        now = signals("now", 100, {"state.hp": 5})
        (prediction,) = predict_next(store, SCOPE, now, PRESS)
        self.assertEqual(prediction.source, "HYPOTHETICAL")
        self.assertAlmostEqual(
            sum(w for _, w in prediction.alternatives) + prediction.unknown_mass, 1.0
        )
        refuted = propose_and_update(
            (event(3, {"state.hp": 5}, {"state.hp": 5}),), (), store
        ).store
        self.assertEqual(predict_next(refuted, SCOPE, now, PRESS), ())

    def test_capacity_is_reported_without_adopting_partial_results(self):
        history = tuple(event(n, {"state.hp": 9}, {"state.hp": 8}) for n in range(1, 4))
        empty = MechanicsHypothesisStore()
        hp = (proposal("hp", HP_DOWN),)
        many = propose_and_update(history, hp, empty, HypothesisPolicy(max_events=2))
        self.assertEqual((many.state, many.store), ("CAPACITY", empty))
        small = propose_and_update(
            history, hp, empty, HypothesisPolicy(max_store_bytes=10)
        )
        self.assertEqual((small.state, small.store), ("CAPACITY", empty))
        full = propose_and_update(history, hp, empty, HypothesisPolicy(max_evidence=2))
        self.assertEqual(full.state, "CAPACITY")
        self.assertEqual(full.unresolved, ("slice-3",))
        self.assertIs(full.store.get("hp").hypothesis.status, HypothesisStatus.PROPOSED)
        one = propose_and_update(
            history,
            (*hp, proposal("open", OPENS)),
            empty,
            HypothesisPolicy(max_hypotheses=1),
        )
        self.assertEqual((one.state, one.unresolved), ("CAPACITY", ("open",)))

    def test_free_text_and_wrong_types_are_rejected(self):
        with self.assertRaises(ValueError):
            SignalPredicate(
                "scene.id", SignalKind.CATEGORY, "unit", Operator.EQ, "run rm -rf"
            )
        with self.assertRaises(ValueError):
            SignalPredicate("scene.id", SignalKind.CATEGORY, "unit", Operator.GT, "a")
        with self.assertRaises(ValueError):
            ActionPattern("click the buy button", "self", ("click",))


if __name__ == "__main__":
    unittest.main()
