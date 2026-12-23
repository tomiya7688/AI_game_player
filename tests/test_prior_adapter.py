import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from ai_game_player.baseline_provider import BaselineDecisionProvider
from ai_game_player.candidate_category import categorize
from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.knowledge_feature_adapter import KnowledgeFeatureAdapter
from ai_game_player.light_session import SessionLightAdaptation
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.prior_holder import PriorHolder
from ai_game_player.provider import RuleProvider
from ai_game_player.run_control import RunController
from ai_game_player.strategic_prior import (
    EphemeralEvidence,
    MacroBinding,
    StrategicPrior,
)
from test_knowledge_feature_adapter import make_adapter, make_snapshot

PRIOR_ID = "macro." + "a" * 32
BINDING = MacroBinding("state-000001", 1, "goal-ref", "turn.1")
CANDIDATES = [
    ActionCandidate("score-label", "click", "Attack", x=10, y=10, confidence=0.95),
    ActionCandidate("move-control", "click", "Left", x=40, y=40, confidence=0.95),
]
ATTACK = categorize("click", "Attack")
MOVE = categorize("click", "Left")


# {
#   "責務": "2候補の観測と判断材料を作る。",
#   "処理": ["固定の観測と候補から DecisionContext を組み立てる"],
#   "引数": [],
#   "戻り値": {"tuple": "(観測, DecisionContext)"}
# }
def make_context():
    observation = ScreenObservation("menu", 100, 80, features={"signature": "s"})
    return observation, DecisionContextBuilder().build(
        observation, CANDIDATES, CANDIDATES
    )


# {
#   "責務": "指定の重みを持つ一時 evidence を作る。",
#   "処理": ["固定の結び付けと期限で EphemeralEvidence を作る"],
#   "引数": {"weights": "カテゴリと重みの組", "forbidden": "禁止カテゴリ"},
#   "戻り値": {"EphemeralEvidence": "試験用の evidence"}
# }
def make_evidence(weights=(), forbidden=()):
    return EphemeralEvidence(
        PRIOR_ID,
        "request.1",
        "macro",
        tuple(weights),
        frozenset(forbidden),
        BINDING.state_class,
        BINDING.episode_generation,
        BINDING.goal_ref,
        BINDING.turn_id,
        1000,
    )


# {
#   "責務": "move を優先する prior を作る。",
#   "処理": ["固定の結び付けで StrategicPrior を作る"],
#   "引数": {"expires_at_ms": "失効時刻"},
#   "戻り値": {"StrategicPrior": "試験用の prior"}
# }
def make_prior(expires_at_ms=1000):
    return StrategicPrior(
        PRIOR_ID,
        "request.1",
        BINDING,
        expires_at_ms,
        (MOVE,),
        (ATTACK,),
        frozenset(),
    )


# {
#   "責務": {"PriorAdapterTests": "priorの合成、二重反映しないこと、漏れないこと、Sessionの配線の受入試験。"},
#   "フィールド": {}
# }
class PriorAdapterTests(unittest.TestCase):
    def test_knowledge_and_prior_are_summed_once(self):
        snapshot = make_snapshot({"score-label": 0.8, "move-control": 0.2})
        observation, context = make_context()
        plain = make_adapter(snapshot).project(context, observation)
        merged = make_adapter(
            snapshot,
            ephemeral_source=lambda _: make_evidence([(MOVE, 0.5), (ATTACK, 0.5)]),
        ).apply(context, observation)
        k = plain.to_dict()["priors"]
        effective = dict(merged.knowledge_projection.effective_priors)
        self.assertEqual(effective["score-label"], min(1.0, k["score-label"] + 0.5))
        self.assertAlmostEqual(effective["move-control"], k["move-control"] + 0.5)
        provider = BaselineDecisionProvider()
        parts = provider.decide(merged).contributions
        weight = provider.weights["knowledge_prior"]
        for action_id, value in effective.items():
            self.assertAlmostEqual(
                parts[action_id]["knowledge_prior"], weight * value, places=5
            )
        self.assertEqual(merged.knowledge_projection.to_dict()["priors"], k)

    def test_forbidden_category_is_minus_one_and_candidates_are_kept(self):
        snapshot = make_snapshot({"score-label": 0.8, "move-control": 0.0})
        observation, context = make_context()
        merged = make_adapter(
            snapshot,
            ephemeral_source=lambda _: make_evidence(forbidden=[ATTACK]),
        ).apply(context, observation)
        self.assertEqual(
            dict(merged.knowledge_projection.effective_priors)["score-label"], -1.0
        )
        self.assertEqual(merged.allowed_action_ids, context.allowed_action_ids)
        provider = BaselineDecisionProvider()
        self.assertEqual(
            provider.decide(merged).contributions["score-label"]["knowledge_prior"],
            -provider.weights["knowledge_prior"],
        )

    def test_all_forbidden_discards_prior(self):
        holder = PriorHolder(lambda: 0)
        holder.submit(
            replace(
                make_prior(),
                forbidden_categories=frozenset({ATTACK, MOVE}),
                preferred_categories=(),
                avoid_categories=(),
            )
        )
        observation, context = make_context()
        adapter = make_adapter(
            make_snapshot(), ephemeral_source=holder, binding_source=lambda _: BINDING
        )
        first = adapter.project(context, observation)
        self.assertEqual(first.to_dict()["macro"]["reason"], "all_excluded")
        self.assertIsNone(first.effective_priors)
        second = adapter.project(context, observation)
        self.assertEqual(second.to_dict()["macro"]["reason"], "missing")

    def test_prior_and_knowledge_fail_independently(self):
        observation, context = make_context()
        missing = KnowledgeFeatureAdapter(
            lambda _: None,
            lambda _: None,
            ephemeral_source=lambda _: make_evidence([(MOVE, 0.5)]),
        ).apply(context, observation)
        self.assertEqual(missing.knowledge_projection.to_dict()["status"], "fallback")
        self.assertEqual(
            BaselineDecisionProvider().decide(missing).selected_action_id,
            "move-control",
        )
        self.assertEqual(
            RuleProvider().choose_context(missing).action_id, "move-control"
        )

        # {
        #   "責務": "取得元の障害を再現する。",
        #   "処理": ["本文を持つ例外を送出する"],
        #   "引数": {"_": "使わない結び付け"},
        #   "戻り値": [],
        #   "エラー": {"RuntimeError": "常に送出"}
        # }
        def broken(_):
            raise RuntimeError("secret text")

        kept = make_adapter(make_snapshot(), ephemeral_source=broken).project(
            context, observation
        )
        self.assertEqual(kept.to_dict()["status"], "applied")
        self.assertEqual(
            kept.to_dict()["macro"],
            {"status": "fallback", "reason": "source_unavailable"},
        )
        self.assertNotIn("secret", json.dumps(kept.to_dict()))

    def test_weights_score_and_margin_do_not_leak(self):
        observation, context = make_context()
        merged = make_adapter(
            make_snapshot({"score-label": 0.0, "move-control": 0.0}),
            expose_to_models=True,
            ephemeral_source=lambda _: make_evidence([(MOVE, 0.123457)]),
        ).apply(context, observation)
        decision = BaselineDecisionProvider(min_margin=0.0).choose_context(merged)
        self.assertEqual(decision.reason, "R3_highest_weighted_score")
        dumped = json.dumps(
            [
                merged.to_dict(include_knowledge=True),
                merged.knowledge_projection.to_dict(),
                merged.knowledge_projection.to_model_dict(),
                decision.reason,
            ],
            default=str,
        )
        self.assertNotIn("123457", dumped)
        self.assertNotIn("macro", merged.knowledge_projection.to_model_dict())

    def test_marker_weight_is_not_written_by_a_real_pipeline(self):
        # {
        #   "責務": {"Source": "固定の観測と候補を返す観測元の代役。"},
        #   "フィールド": {}
        # }
        class Source:
            # {
            #   "責務": "固定の観測と候補を返す。",
            #   "処理": ["2候補の観測を作る"],
            #   "引数": [],
            #   "戻り値": {"tuple": "(観測, 候補一覧)"}
            # }
            def read(self):
                return make_context()[0], list(CANDIDATES)

        with tempfile.TemporaryDirectory() as directory:
            pipeline = DecisionPipeline(
                Source(),
                Path(directory),
                BaselineDecisionProvider(min_margin=0.0),
                knowledge_adapter=KnowledgeFeatureAdapter(
                    lambda _: None,
                    lambda _: None,
                    ephemeral_source=lambda _: make_evidence([(MOVE, 0.123457)]),
                ),
            )
            try:
                result = pipeline.run_and_execute()
                self.assertEqual(result.action_id, "move-control")
            finally:
                pipeline.close()
            files = [path for path in Path(directory).rglob("*") if path.is_file()]
            self.assertTrue(files)
            for path in files:
                self.assertNotIn(b"123457", path.read_bytes(), path.name)

    def test_binding_and_ttl_boundaries(self):
        observation, context = make_context()
        for change in (
            {"state_class": "state-000002"},
            {"episode_generation": 2},
            {"goal_ref": "other"},
            {"turn_id": "turn.2"},
        ):
            holder = PriorHolder(lambda: 0)
            holder.submit(make_prior())
            projection = make_adapter(
                make_snapshot(),
                ephemeral_source=holder,
                binding_source=lambda _, c=change: replace(BINDING, **c),
            ).project(context, observation)
            self.assertEqual(
                projection.to_dict()["macro"]["reason"], "binding_mismatch"
            )
            self.assertIsNone(projection.effective_priors)
        now = [999]
        holder = PriorHolder(lambda: now[0])
        holder.submit(make_prior(1000))
        self.assertIsNotNone(holder(BINDING))
        self.assertIsNone(holder(None))
        self.assertEqual(holder.last_miss, ("state_unconfirmed", PRIOR_ID))
        self.assertIsNotNone(holder(BINDING))
        holder.notify_terminal(True)
        self.assertIsNone(holder(BINDING))
        self.assertEqual(holder.last_miss, ("terminal", PRIOR_ID))
        holder.notify_terminal(False)
        now[0] = 1000
        self.assertIsNone(holder(BINDING))
        self.assertEqual(holder.last_miss, ("expired", PRIOR_ID))

    def test_terminal_and_unconfirmed_state_have_own_reasons(self):
        observation, context = make_context()
        holder = PriorHolder(lambda: 0)
        holder.submit(make_prior())
        for terminal, current, reason in (
            (False, None, "state_unconfirmed"),
            (True, BINDING, "terminal"),
        ):
            holder.notify_terminal(terminal)
            projection = make_adapter(
                make_snapshot(),
                ephemeral_source=holder,
                binding_source=lambda _, c=current: c,
            ).project(context, observation)
            self.assertEqual(
                projection.to_dict()["macro"],
                {"status": "fallback", "reason": reason, "prior_id": PRIOR_ID},
            )
            self.assertIsNone(projection.effective_priors)

    def test_no_prior_keeps_current_projection_and_choice(self):
        snapshot = make_snapshot()
        observation, context = make_context()
        plain = make_adapter(snapshot).apply(context, observation)
        wired = make_adapter(
            snapshot,
            ephemeral_source=PriorHolder(),
            binding_source=lambda _: BINDING,
        ).apply(context, observation)
        self.assertEqual(plain.knowledge_projection, wired.knowledge_projection)
        provider = BaselineDecisionProvider(min_margin=0.0)
        self.assertEqual(provider.choose_context(plain), provider.choose_context(wired))

    def test_session_adapter_reflects_the_prior_once(self):
        holder = PriorHolder(lambda: 0)
        holder.submit(make_prior())

        # {
        #   "責務": {"Source": "固定の観測と候補を返す観測元の代役。"},
        #   "フィールド": {}
        # }
        class Source:
            # {
            #   "責務": "固定の観測と候補を返す。",
            #   "処理": ["2候補の観測を作る"],
            #   "引数": [],
            #   "戻り値": {"tuple": "(観測, 候補一覧)"}
            # }
            def read(self):
                return make_context()[0], list(CANDIDATES)

        with tempfile.TemporaryDirectory() as directory:
            pipeline = DecisionPipeline(
                Source(), Path(directory) / "game", BaselineDecisionProvider()
            )
            session = SessionLightAdaptation(
                pipeline,
                Path(directory) / "learning",
                RunController(),
                prior_holder=holder,
                binding_source=lambda _: BINDING,
            )
            try:
                self.assertEqual(pipeline.run().action_id, "move-control")
                projection = pipeline.engine.last_decision_context.knowledge_projection
                self.assertEqual(
                    dict(projection.effective_priors),
                    {"score-label": -0.5, "move-control": 0.5},
                )
            finally:
                session.close()
                pipeline.close()
            self.assertIsNone(holder(BINDING))


if __name__ == "__main__":
    unittest.main()
