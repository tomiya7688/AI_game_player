import inspect
import unittest

from ai_game_player.action_safety import SafetyStatus
from ai_game_player.candidate_identity import MAX_CANDIDATES
from ai_game_player.exploration_randomizer import (
    DEFAULT_STRENGTH,
    POLICY_VERSION,
    REASON_BASELINE_INELIGIBLE,
    REASON_EXPLORED,
    REASON_HIGH_RISK,
    REASON_NO_ALTERNATIVE,
    REASON_NO_TRIGGER,
    REASON_NOT_DRAWN,
    REASON_OFF,
    REASON_STABLE_PROGRESS,
    STRENGTH_POLICIES,
    ExplorationContext,
    ExplorationStrength,
    choose_exploration,
)
from ai_game_player.models import ActionCandidate

# 試験で使う乱数の種の範囲です。固定した範囲なので結果は毎回同じになります。
SEEDS = range(300)
# 失敗が続いた状況のきっかけです。baselineのAが失敗している想定です。
FAILING = ExplorationContext(repeated_failures=2, failed_action_ids=frozenset({"A"}))
# きっかけが無い状況です。
QUIET = ExplorationContext()
# 既知の理由の一覧です。結果の理由がこの中にあることを確かめます。
KNOWN_REASONS = {
    REASON_OFF,
    REASON_NO_TRIGGER,
    REASON_HIGH_RISK,
    REASON_STABLE_PROGRESS,
    REASON_BASELINE_INELIGIBLE,
    REASON_NOT_DRAWN,
    REASON_NO_ALTERNATIVE,
    "sampled_baseline",
    REASON_EXPLORED,
}


# {
#   "責務": "_cand: 試験用の行動候補を1件作る",
#   "処理": [
#     "行動IDを名前にしたクリック候補を作り、信頼度と危険フラグを指定どおりに設定する"
#   ],
#   "引数": [
#     "action_id: 行動ID",
#     "confidence: 信頼度（0から1）",
#     "dangerous: 危険な行動か"
#   ],
#   "戻り値": [
#     "ActionCandidate: 作った候補"
#   ]
# }
def _cand(
    action_id: str, confidence: float = 1.0, dangerous: bool = False
) -> ActionCandidate:
    return ActionCandidate(
        action_id=action_id,
        kind="click",
        label=action_id,
        confidence=confidence,
        dangerous=dangerous,
    )


# {
#   "責務": "_standard_fixture: 基準になる3候補の試験データを作る",
#   "処理": [
#     "Aを基準（有効度1.0）、Bを窓内の安全な代替（0.98）、Cを窓内の安全な代替（0.97）にして、すべて安全で許可済みとする"
#   ],
#   "引数": [],
#   "戻り値": [
#     "tuple[list[ActionCandidate], frozenset[str], dict[str, SafetyStatus], dict[str, float]]: 候補、許可ID、安全判定、有効度"
#   ]
# }
def _standard_fixture():
    candidates = [_cand("A"), _cand("B"), _cand("C")]
    allowed = frozenset({"A", "B", "C"})
    safety = {"A": SafetyStatus.SAFE, "B": SafetyStatus.SAFE, "C": SafetyStatus.SAFE}
    scores = {"A": 1.0, "B": 0.98, "C": 0.97}
    return candidates, allowed, safety, scores


# {
#   "責務": "_choose: 標準の試験データで選択を1回行う",
#   "処理": [
#     "_standard_fixtureの候補を使い、与えた強さ・きっかけ・seedでchoose_explorationを呼ぶ"
#   ],
#   "引数": [
#     "strength: 探索の強さ",
#     "context: きっかけ",
#     "seed: 乱数の種"
#   ],
#   "戻り値": [
#     "ExplorationResult: 選択の結果"
#   ]
# }
def _choose(strength, context, seed):
    candidates, allowed, safety, scores = _standard_fixture()
    return choose_exploration(
        candidates,
        "A",
        allowed,
        safety,
        scores,
        strength=strength,
        context=context,
        min_reliability=0.5,
        seed=seed,
    )


# {
#   "責務": "ExplorationRandomizerTest: 探索の選択coreが、適格な候補・強さ・きっかけ・seedの約束を守ることを確かめる",
#   "フィールド": []
# }
class ExplorationRandomizerTest(unittest.TestCase):
    # {
    #   "責務": "test_strength_has_four_levels_in_order: 強さがOFF、LOW、STANDARD、HIGHの4段階であることを確かめる",
    #   "処理": [
    #     "強さの値を順に並べ、期待する4値と一致するかを比べる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_strength_has_four_levels_in_order(self):
        self.assertEqual(
            [strength.value for strength in ExplorationStrength],
            ["OFF", "LOW", "STANDARD", "HIGH"],
        )

    # {
    #   "責務": "test_default_strength_is_low: 既定の強さがLOWであることを確かめる",
    #   "処理": [
    #     "DEFAULT_STRENGTHと関数の既定引数の両方がLOWであるかを比べる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_default_strength_is_low(self):
        default = inspect.signature(choose_exploration).parameters["strength"].default
        self.assertIs(DEFAULT_STRENGTH, ExplorationStrength.LOW)
        self.assertIs(default, ExplorationStrength.LOW)

    # {
    #   "責務": "test_strength_policies_grow_with_strength: 強さが上がるほど探索の上限が増えることを確かめる",
    #   "処理": [
    #     "OFF、LOW、STANDARD、HIGHの確率上限と窓の値が、この順に減らず増えるかを比べる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_strength_policies_grow_with_strength(self):
        order = [
            ExplorationStrength.OFF,
            ExplorationStrength.LOW,
            ExplorationStrength.STANDARD,
            ExplorationStrength.HIGH,
        ]
        for lower, higher in zip(order, order[1:]):
            self.assertLessEqual(
                STRENGTH_POLICIES[lower].probability_ceiling,
                STRENGTH_POLICIES[higher].probability_ceiling,
            )
            self.assertLessEqual(
                STRENGTH_POLICIES[lower].score_window,
                STRENGTH_POLICIES[higher].score_window,
            )

    # {
    #   "責務": "test_off_and_untriggered_return_baseline_for_all_seeds: OFFと、きっかけが無い場合は全seedで元の選択と同じになることを確かめる",
    #   "処理": [
    #     "OFFは失敗のきっかけがあっても、きっかけが無いLOWも、全seedでAを返し探索しないことを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_off_and_untriggered_return_baseline_for_all_seeds(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                off = _choose(ExplorationStrength.OFF, FAILING, seed)
                self.assertEqual(off.action_id, "A")
                self.assertFalse(off.explored)
                self.assertEqual(off.reason, REASON_OFF)
                quiet = _choose(ExplorationStrength.LOW, QUIET, seed)
                self.assertEqual(quiet.action_id, "A")
                self.assertFalse(quiet.explored)
                self.assertEqual(quiet.reason, REASON_NO_TRIGGER)

    # {
    #   "責務": "test_same_seed_gives_same_result: 同じ入力と同じseedなら結果が同じになることを確かめる",
    #   "処理": [
    #     "HIGHの失敗のきっかけで、全seedの結果を2回作り、一致するかを比べる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_same_seed_gives_same_result(self):
        first = [_choose(ExplorationStrength.HIGH, FAILING, seed) for seed in SEEDS]
        second = [_choose(ExplorationStrength.HIGH, FAILING, seed) for seed in SEEDS]
        self.assertEqual(first, second)

    # {
    #   "責務": "test_repeated_failure_enables_exploration_only_with_trigger: 失敗のきっかけがある時だけ探索が起きることを確かめる",
    #   "処理": [
    #     "LOWで失敗のきっかけを与えた時は1件以上探索し、きっかけが無い時は1件も探索しないことを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_repeated_failure_enables_exploration_only_with_trigger(self):
        with_trigger = [
            _choose(ExplorationStrength.LOW, FAILING, seed) for seed in range(500)
        ]
        without_trigger = [
            _choose(ExplorationStrength.LOW, QUIET, seed) for seed in range(500)
        ]
        self.assertGreater(sum(result.explored for result in with_trigger), 0)
        self.assertEqual(sum(result.explored for result in without_trigger), 0)

    # {
    #   "責務": "test_stable_progress_and_high_risk_suppress_exploration: 安定した進行と高リスクの時は、きっかけがあっても探索しないことを確かめる",
    #   "処理": [
    #     "HIGHで失敗のきっかけに安定した進行を足した時と、高リスクを足した時のそれぞれで、全seedで探索せず理由が一致するかを比べる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stable_progress_and_high_risk_suppress_exploration(self):
        stable = ExplorationContext(
            repeated_failures=2,
            stable_progress=True,
            failed_action_ids=frozenset({"A"}),
        )
        risky = ExplorationContext(
            repeated_failures=2,
            high_risk=True,
            failed_action_ids=frozenset({"A"}),
        )
        for seed in SEEDS:
            with self.subTest(seed=seed):
                stable_result = _choose(ExplorationStrength.HIGH, stable, seed)
                self.assertFalse(stable_result.explored)
                self.assertEqual(stable_result.reason, REASON_STABLE_PROGRESS)
                risky_result = _choose(ExplorationStrength.HIGH, risky, seed)
                self.assertFalse(risky_result.explored)
                self.assertEqual(risky_result.reason, REASON_HIGH_RISK)

    # {
    #   "責務": "test_repeated_failure_can_try_other_safe_action: 同じ失敗が続く時に、別の安全な行動を試せることを確かめる",
    #   "処理": [
    #     "HIGHで失敗のきっかけを与え、全seedで探索した結果はすべて安全な別の候補（BまたはC）で、Aを選んでいないことを確かめる。さらに1件以上の別候補があることを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_repeated_failure_can_try_other_safe_action(self):
        results = [_choose(ExplorationStrength.HIGH, FAILING, seed) for seed in SEEDS]
        explored = [result for result in results if result.explored]
        self.assertGreater(len(explored), 0)
        for result in explored:
            self.assertIn(result.action_id, {"B", "C"})
            self.assertNotEqual(result.action_id, "A")

    # {
    #   "責務": "test_weighted_sampling_reaches_each_alternative: 重み付き抽選で窓内の代替候補の両方に届くことを確かめる",
    #   "処理": [
    #     "HIGHで失敗のきっかけを与え、全seedの結果に、Bを選んだものとCを選んだものの両方が含まれるかを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_weighted_sampling_reaches_each_alternative(self):
        chosen = {
            _choose(ExplorationStrength.HIGH, FAILING, seed).action_id for seed in SEEDS
        }
        self.assertIn("B", chosen)
        self.assertIn("C", chosen)

    # {
    #   "責務": "test_unsafe_or_disallowed_candidates_are_never_chosen: 安全でない候補・許可外・窓外の候補を、多数のseedでも選ばないことを確かめる",
    #   "処理": [
    #     "BLOCK、SUSPICIOUS、許可外、危険、信頼度不足、安全判定の欠損、窓外の各候補を、安全なA・Bと一緒に入れ、HIGHの失敗のきっかけで全seedを回し、選んだ行動がAかBだけであることを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unsafe_or_disallowed_candidates_are_never_chosen(self):
        candidates = [
            _cand("A"),
            _cand("B", confidence=0.98),
            _cand("block"),
            _cand("suspicious"),
            _cand("disallowed"),
            _cand("dangerous", dangerous=True),
            _cand("low_reliability", confidence=0.3),
            _cand("no_safety"),
            _cand("far"),
        ]
        allowed = frozenset(
            {
                "A",
                "B",
                "block",
                "suspicious",
                "dangerous",
                "low_reliability",
                "no_safety",
                "far",
            }
        )
        safety = {
            "A": SafetyStatus.SAFE,
            "B": SafetyStatus.SAFE,
            "block": SafetyStatus.BLOCK,
            "suspicious": SafetyStatus.SUSPICIOUS,
            "disallowed": SafetyStatus.SAFE,
            "dangerous": SafetyStatus.SAFE,
            "low_reliability": SafetyStatus.SAFE,
            "far": SafetyStatus.SAFE,
        }
        scores = {
            "A": 1.0,
            "B": 0.98,
            "block": 0.99,
            "suspicious": 0.99,
            "disallowed": 0.99,
            "dangerous": 0.99,
            "low_reliability": 0.99,
            "far": 0.2,
        }
        for seed in SEEDS:
            with self.subTest(seed=seed):
                result = choose_exploration(
                    candidates,
                    "A",
                    allowed,
                    safety,
                    scores,
                    strength=ExplorationStrength.HIGH,
                    context=FAILING,
                    min_reliability=0.5,
                    seed=seed,
                )
                self.assertIn(result.action_id, {"A", "B"})

    # {
    #   "責務": "test_no_eligible_alternative_returns_baseline: 窓内に代替の安全な候補が無ければ元の選択を返すことを確かめる",
    #   "処理": [
    #     "Bを安全でない（BLOCK）にして、HIGHの失敗のきっかけで全seedを回し、すべてAを返し探索しないことを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_no_eligible_alternative_returns_baseline(self):
        candidates = [_cand("A"), _cand("B")]
        safety = {"A": SafetyStatus.SAFE, "B": SafetyStatus.BLOCK}
        for seed in SEEDS:
            with self.subTest(seed=seed):
                result = choose_exploration(
                    candidates,
                    "A",
                    frozenset({"A", "B"}),
                    safety,
                    {"A": 1.0, "B": 0.99},
                    strength=ExplorationStrength.HIGH,
                    context=FAILING,
                    min_reliability=0.5,
                    seed=seed,
                )
                self.assertEqual(result.action_id, "A")
                self.assertFalse(result.explored)
                self.assertIn(result.reason, {REASON_NOT_DRAWN, REASON_NO_ALTERNATIVE})

    # {
    #   "責務": "test_ineligible_baseline_returns_no_action_even_when_off: 元の選択が適格でなければ、強さに関係なく何も選ばないことを確かめる",
    #   "処理": [
    #     "Aを危険な候補にして、OFFとHIGHの両方でaction_idがNoneで理由がbaseline_ineligibleになるかを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_ineligible_baseline_returns_no_action_even_when_off(self):
        candidates = [_cand("A", dangerous=True), _cand("B")]
        for strength in (ExplorationStrength.OFF, ExplorationStrength.HIGH):
            with self.subTest(strength=strength):
                result = choose_exploration(
                    candidates,
                    "A",
                    frozenset({"A", "B"}),
                    {"A": SafetyStatus.SAFE, "B": SafetyStatus.SAFE},
                    {"A": 1.0, "B": 0.9},
                    strength=strength,
                    context=FAILING,
                    min_reliability=0.5,
                    seed=1,
                )
                self.assertIsNone(result.action_id)
                self.assertFalse(result.explored)
                self.assertEqual(result.reason, REASON_BASELINE_INELIGIBLE)

    # {
    #   "責務": "test_result_reports_reason_seed_and_policy_version: 結果が理由・seed・方針の版・強さを含むことを確かめる",
    #   "処理": [
    #     "seed 7でHIGHの失敗のきっかけを与え、seed・方針の版・強さが一致し、理由が既知の固定値であることを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_result_reports_reason_seed_and_policy_version(self):
        result = _choose(ExplorationStrength.HIGH, FAILING, 7)
        self.assertEqual(result.seed, 7)
        self.assertEqual(result.policy_version, POLICY_VERSION)
        self.assertEqual(result.strength, "HIGH")
        self.assertIn(result.reason, KNOWN_REASONS)

    # {
    #   "責務": "test_invalid_inputs_raise_value_error: 不正な入力を推測で進めず例外にすることを確かめる",
    #   "処理": [
    #     "baseline欠落、ID重複、候補数超過、seedのboolと文字列、min_reliabilityのNaNと範囲外、強さの型違い、有効度の非有限値のそれぞれで、ValueErrorになるかを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_inputs_raise_value_error(self):
        base = _standard_fixture()
        candidates, allowed, safety, scores = base
        many = [_cand(f"c{index}") for index in range(MAX_CANDIDATES + 1)]
        many_scores = {candidate.action_id: 0.5 for candidate in many}
        cases = {
            "baseline_missing": lambda: choose_exploration(
                candidates, "Z", allowed, safety, scores, min_reliability=0.5, seed=1
            ),
            "duplicate_id": lambda: choose_exploration(
                [_cand("A"), _cand("A")],
                "A",
                allowed,
                safety,
                scores,
                min_reliability=0.5,
                seed=1,
            ),
            "too_many_candidates": lambda: choose_exploration(
                many,
                "c0",
                frozenset(many_scores),
                {},
                many_scores,
                min_reliability=0.5,
                seed=1,
            ),
            "seed_bool": lambda: choose_exploration(
                candidates, "A", allowed, safety, scores, min_reliability=0.5, seed=True
            ),
            "seed_str": lambda: choose_exploration(
                candidates, "A", allowed, safety, scores, min_reliability=0.5, seed="1"
            ),
            "reliability_nan": lambda: choose_exploration(
                candidates,
                "A",
                allowed,
                safety,
                scores,
                min_reliability=float("nan"),
                seed=1,
            ),
            "reliability_out_of_range": lambda: choose_exploration(
                candidates, "A", allowed, safety, scores, min_reliability=1.5, seed=1
            ),
            "strength_not_enum": lambda: choose_exploration(
                candidates,
                "A",
                allowed,
                safety,
                scores,
                strength="LOW",
                min_reliability=0.5,
                seed=1,
            ),
            "score_not_finite": lambda: choose_exploration(
                candidates,
                "A",
                allowed,
                safety,
                {**scores, "B": float("inf")},
                min_reliability=0.5,
                seed=1,
            ),
        }
        for name, call in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    call()

    # {
    #   "責務": "test_context_rejects_invalid_values: 探索のきっかけの値が不正なら作れないことを確かめる",
    #   "処理": [
    #     "負の失敗回数と、真偽値でない高リスクの指定でExplorationContextを作り、ValueErrorになるかを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_context_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            ExplorationContext(repeated_failures=-1)
        with self.assertRaises(ValueError):
            ExplorationContext(high_risk="yes")
