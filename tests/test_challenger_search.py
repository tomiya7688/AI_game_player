import ast
import json
import unittest
from pathlib import Path

from ai_game_player import challenger_search as search
from ai_game_player.challenger_evaluation import evaluate_candidate
from ai_game_player.challenger_evaluation_models import EvaluationPolicy
from ai_game_player.challenger_update import build_challenger, propose_updates
from ai_game_player.challenger_update_policy import ChallengerUpdatePolicy

from test_challenger_update import CHAMPIONS, overconfident, report_of


# {
#   "責務": ["make_plan: 試験用の十分な予算を持つ計画を作る"],
#   "処理": ["既定値へ指定値を上書きする"],
#   "引数": ["overrides: 上書き値"],
#   "戻り値": ["SearchPlan"]
# }
def make_plan(**overrides):
    values = {"max_evaluations": 30, "max_cost": 100.0, "max_level": 1.0}
    return search.SearchPlan(**{**values, **overrides})


# {
#   "責務": ["peak: 指定位置が最適な単峰の偽目的関数を作る"],
#   "処理": ["Championの値を0とした差を返し、正ならescalate、負ならde_escalateにする"],
#   "引数": ["optimum: 最適level"],
#   "戻り値": ["callable: 候補からSearchResultを返す"]
# }
def peak(optimum):
    def evaluate(candidate):
        score = optimum**2 - (candidate.level - optimum) ** 2
        signal = "escalate" if score > 0 else "de_escalate"
        return search.SearchResult(signal=signal, score=score, cost=1.0)

    return evaluate


# {
#   "責務": ["constant: 常に同じ結果を返す偽の評価を作る"],
#   "処理": ["指定値でSearchResultを作る"],
#   "引数": ["signal: 信号, values: 追加値"],
#   "戻り値": ["callable"]
# }
def constant(signal="hold", **values):
    result = search.SearchResult(
        **{"signal": signal, "score": 0.0, "cost": 1.0, **values}
    )
    return lambda candidate: result


# {
#   "責務": ["run: 停止するまで提案と記録を繰り返す"],
#   "処理": ["候補を偽の評価へ渡して記録する"],
#   "引数": ["plan: 計画, evaluate: 偽の評価, options: proposeの引数"],
#   "戻り値": ["tuple: (状態, 停止理由)"]
# }
def run(plan, evaluate, **options):
    state = search.start(plan)
    for _ in range(search.HARD_MAX_EVALUATIONS + 1):
        step = search.propose(plan, state, **options)
        if step.candidate is None:
            return state, step.stop_reason
        state = search.record(plan, state, step.candidate, evaluate(step.candidate))
    raise AssertionError("search did not stop")


# {
#   "責務": ["levels: 履歴の候補のlevelを順に返す"],
#   "処理": ["entriesからlevelを取り出す"],
#   "引数": ["state: 探索状態"],
#   "戻り値": ["list: level"]
# }
def levels(state):
    return [candidate.level for candidate, _ in state.entries]


# {
#   "責務": ["SearchTest: #427の完了条件を決定的に検証する"],
#   "フィールド": []
# }
class SearchTest(unittest.TestCase):
    def test_converges_near_known_optimum(self):
        for optimum in (0.07, 0.37, 0.62, 0.9):
            state, reason = run(make_plan(patience=6), peak(optimum))
            self.assertAlmostEqual(state.best[0].level, optimum, delta=0.03)
            self.assertIn(reason, ("no_improvement", "saturated"))

    def test_small_first_then_expands_on_gain(self):
        state, _ = run(make_plan(), peak(0.9))
        self.assertEqual(levels(state)[:3], [0.1, 0.25, 0.475])

    def test_shrinks_after_regression_and_stops_when_repeated(self):
        state, reason = run(make_plan(initial_step=0.4), constant("de_escalate"))
        self.assertEqual(reason, "repeated_regression")
        self.assertEqual(levels(state), [0.4, 0.2])
        self.assertIsNone(state.best)

    def test_no_gain_shrinks_and_stops_by_patience(self):
        state, reason = run(make_plan(initial_step=0.4), constant("hold"))
        self.assertEqual(reason, "no_improvement")
        self.assertEqual(levels(state), [0.4, 0.2, 0.1])

    def test_hold_with_higher_score_is_not_best(self):
        state, _ = run(make_plan(), constant("hold", score=0.5))
        self.assertIsNone(state.best)

    def test_saturates_below_min_step(self):
        plan = make_plan(min_step=0.1, initial_step=0.1, max_level=0.1, patience=9)
        state, reason = run(plan, constant("hold"))
        self.assertEqual(reason, "saturated")
        self.assertEqual(levels(state), [0.1])

    def test_best_so_far_survives_later_regression(self):
        results = iter(["escalate"] + ["de_escalate"] * 8)
        state, _ = run(
            make_plan(),
            lambda candidate: constant(next(results), score=0.3)(candidate),
        )
        self.assertEqual((state.best[0].index, state.best_score), (0, 0.3))

    def test_evaluation_and_cost_budgets(self):
        state, reason = run(make_plan(max_evaluations=2), peak(0.9))
        self.assertEqual((len(state.entries), reason), (2, "evaluation_budget"))
        state, reason = run(make_plan(max_cost=3.0), peak(0.9))
        self.assertEqual((state.spent, reason), (3.0, "resource_budget"))
        state, reason = run(make_plan(max_cost=2.5), peak(0.9))
        self.assertEqual((state.spent, reason), (2.0, "resource_budget"))

    def test_overrun_or_resource_violation_is_never_best(self):
        for plan, values in (
            (make_plan(max_cost=0.5), {}),
            (make_plan(max_latency_ms=1.0), {"latency_ms": 2.0}),
            (make_plan(max_memory_bytes=1), {"memory_bytes": 2}),
            (make_plan(max_artifact_bytes=1), {"artifact_bytes": 2}),
        ):
            state, _ = run(plan, constant("escalate", score=0.5, **values))
            self.assertIsNone(state.best)

    def test_unsafe_incompatible_and_external_stops(self):
        for values, expected in (
            ({"safe": False}, "unsafe_candidate"),
            ({"compatible": False}, "incompatible_candidate"),
        ):
            state, reason = run(make_plan(), constant("escalate", score=0.5, **values))
            self.assertEqual((len(state.entries), reason), (1, expected))
            self.assertIsNone(state.best)
        for options, expected in (
            ({"stop_requested": True}, "user_stop"),
            ({"training_value": False}, "no_training_value"),
            ({"pressure": "pause"}, "resource_pressure"),
        ):
            self.assertEqual(run(make_plan(), peak(0.5), **options)[1], expected)
        with self.assertRaises(ValueError):
            run(make_plan(), peak(0.5), pressure="high")

    def test_pressure_reduces_range_and_count(self):
        plan = make_plan(max_evaluations=4)
        state, reason = run(plan, peak(0.9), pressure="reduce")
        self.assertEqual(levels(state)[0], 0.05)
        self.assertEqual((len(state.entries), reason), (2, "evaluation_budget"))

    def test_aggressiveness_widens_bounds_within_budget(self):
        low, high = (
            search.SearchPlan.from_aggressiveness(a, max_evaluations=99, max_cost=9.0)
            for a in (0.0, 1.0)
        )
        for name in (
            "initial_step",
            "max_level",
            "expansion",
            "max_evaluations",
            "patience",
        ):
            self.assertLess(getattr(low, name), getattr(high, name))
        self.assertLessEqual(high.max_level, 1.0)
        self.assertEqual(low.max_regressions, high.max_regressions)
        tight = search.SearchPlan.from_aggressiveness(
            1.0, max_evaluations=2, max_cost=9.0
        )
        self.assertEqual(tight.max_evaluations, 2)
        state, _ = run(low, peak(0.9))
        self.assertLessEqual(max(levels(state)), low.max_level)
        for bad in (-0.1, 1.1, float("nan"), True):
            with self.assertRaises(ValueError):
                search.SearchPlan.from_aggressiveness(
                    bad, max_evaluations=2, max_cost=1.0
                )

    def test_invalid_inputs_are_rejected(self):
        for overrides in (
            {"max_evaluations": 65},
            {"max_cost": 0},
            {"initial_step": 0.001},
            {"shrink": 1.0},
            {"seed": -1},
        ):
            with self.assertRaises(ValueError):
                make_plan(**overrides)
        for values in ({"signal": "passed"}, {"score": float("nan")}, {"cost": -1.0}):
            with self.assertRaises(ValueError):
                constant(**values)
        plan = make_plan()
        state = search.start(plan)
        candidate = search.propose(plan, state).candidate
        after = search.record(plan, state, candidate, constant()(candidate))
        with self.assertRaises(ValueError):
            search.record(plan, after, candidate, constant()(candidate))

    def test_history_reproduces_and_rejects_edits(self):
        plan = make_plan(seed=7)
        first, second = run(plan, peak(0.62))[0], run(plan, peak(0.62))[0]
        recorded = search.history(plan, first)
        self.assertEqual(recorded, search.history(plan, second))
        self.assertEqual(recorded["entries"][1]["candidate"]["seed"], 8)
        restored = search.replay(json.loads(json.dumps(recorded)))
        self.assertEqual(restored, (plan, first))
        recorded["entries"][0]["candidate"]["level"] = 0.2
        with self.assertRaises(ValueError):
            search.replay(recorded)
        with self.assertRaises(ValueError):
            search.replay({})

    def test_bounded_challengers_and_event_results_reuse_existing_pipeline(self):
        report = report_of(overconfident(1, 2, 3, 4))
        champion = next(item for item in CHAMPIONS if item.component == "decision")
        plan = make_plan(initial_step=0.2)
        candidate = search.propose(plan, search.start(plan)).candidate
        scales = []
        for level in (candidate.level, 1.0):
            chosen = search.replace(candidate, level=level)
            policy = search.policy_for_candidate(ChallengerUpdatePolicy(), chosen)
            proposal = next(
                item
                for item in propose_updates(report, CHAMPIONS, policy).proposals
                if item.strategy == "calibration"
            )
            artifact = build_challenger(
                proposal, champion, policy, created_at="2026-12-25T00:00:00Z"
            )
            scales.append(artifact.challenger.confidence_scale)
        self.assertGreater(scales[0], scales[1])
        _, event = evaluate_candidate(
            artifact,
            [],
            EvaluationPolicy(),
            evaluation_ref="search.1",
            evaluated_at="2026-12-25T00:00:01Z",
        )
        result = search.result_from_event(event, cost=1.0)
        self.assertEqual((result.signal, result.score), ("hold", 0.0))
        self.assertGreater(result.artifact_bytes, 0)

    def test_search_does_not_depend_on_promotion_gate(self):
        tree = ast.parse(Path(search.__file__).read_text(encoding="utf-8"))
        modules = {
            node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        }
        self.assertFalse([name for name in modules if "promotion" in name])


if __name__ == "__main__":
    unittest.main()
