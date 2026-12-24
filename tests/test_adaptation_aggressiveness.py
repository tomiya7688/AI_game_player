import json
import unittest

from ai_game_player import adaptation_aggressiveness as adaptation
from ai_game_player import challenger_search as search


# {
#   "責務": ["AdaptationAggressivenessTest: 積極度の写像・安全上限・fail-closedを決定的に確かめる"],
#   "フィールド": []
# }
class AdaptationAggressivenessTest(unittest.TestCase):
    # {
    #   "責務": ["bounds: 試験用の積極度から上限の組を作る"],
    #   "処理": ["既定の資源費用と指定の評価回数で map_to_bounds を呼ぶ"],
    #   "引数": ["percent: 0..100の積極度, max_evaluations: 評価回数の予算"],
    #   "戻り値": ["AdapterBounds"]
    # }
    def bounds(
        self, percent: float, *, max_evaluations: int = 99
    ) -> adaptation.AdapterBounds:
        return adaptation.map_to_bounds(
            adaptation.AggressivenessSetting(percent),
            max_evaluations=max_evaluations,
            max_cost=9.0,
        )

    def test_default_is_balanced_and_normalized(self):
        setting = adaptation.AggressivenessSetting()
        self.assertEqual(setting.percent, 50.0)
        self.assertEqual(setting.normalized, 0.5)
        for percent in (0, 0.0, 33.3, 100, 100.0):
            self.assertEqual(
                adaptation.AggressivenessSetting(percent).normalized, percent / 100
            )

    def test_mapping_is_monotone_and_strict_between_ends(self):
        low, mid, high = (self.bounds(p) for p in (0.0, 50.0, 100.0))
        self.assertLess(low.max_update_fraction, high.max_update_fraction)
        self.assertGreater(low.min_evidence_samples, high.min_evidence_samples)
        self.assertGreater(
            low.update_interval_snapshots, high.update_interval_snapshots
        )
        for name in ("max_update_fraction",):
            self.assertLessEqual(getattr(low, name), getattr(mid, name))
            self.assertLessEqual(getattr(mid, name), getattr(high, name))
        self.assertGreaterEqual(low.min_evidence_samples, mid.min_evidence_samples)
        self.assertGreaterEqual(mid.min_evidence_samples, high.min_evidence_samples)

    def test_safety_ceilings_and_floors_hold_at_maximum(self):
        high = self.bounds(100.0)
        self.assertLessEqual(
            high.max_update_fraction, adaptation.SAFE_MAX_UPDATE_FRACTION
        )
        self.assertGreaterEqual(
            high.min_evidence_samples, adaptation.MIN_EVIDENCE_FLOOR
        )
        self.assertGreaterEqual(high.update_interval_snapshots, 1)
        self.assertLessEqual(high.search_plan.max_level, 1.0)

    def test_search_plan_is_reused_from_challenger_search(self):
        for percent in (0.0, 50.0, 100.0):
            bounds = self.bounds(percent, max_evaluations=99)
            expected = search.SearchPlan.from_aggressiveness(
                percent / 100, max_evaluations=99, max_cost=9.0
            )
            self.assertEqual(bounds.search_plan, expected)

    def test_search_budget_is_never_exceeded(self):
        bounds = self.bounds(100.0, max_evaluations=2)
        self.assertEqual(bounds.search_plan.max_evaluations, 2)

    def test_invalid_settings_are_rejected(self):
        for bad in (-0.1, 100.1, float("nan"), float("inf"), True, "50", None):
            with self.assertRaises(ValueError):
                adaptation.AggressivenessSetting(bad)

    def test_huge_integer_is_value_error_not_overflow(self):
        # 巨大な整数は範囲外としてValueErrorになり、OverflowErrorにならないことを確かめる。
        with self.assertRaises(ValueError):
            adaptation.AggressivenessSetting(10**400)
        plan = search.SearchPlan.from_aggressiveness(
            0.5, max_evaluations=9, max_cost=9.0
        )
        with self.assertRaises(ValueError):
            adaptation.AdapterBounds(
                percent=50.0,
                max_update_fraction=10**400,
                min_evidence_samples=50,
                update_interval_snapshots=5,
                search_plan=plan,
            )

    def test_adapter_bounds_reject_invalid_percent_when_built_directly(self):
        # map_to_bounds を通さず直接構築しても、不正な積極度を拒否することを確かめる。
        plan = search.SearchPlan.from_aggressiveness(
            0.5, max_evaluations=9, max_cost=9.0
        )
        for percent in (float("nan"), float("inf"), -0.1, 100.1, True, "50", None):
            with self.assertRaises(ValueError):
                adaptation.AdapterBounds(
                    percent=percent,
                    max_update_fraction=0.1,
                    min_evidence_samples=50,
                    update_interval_snapshots=5,
                    search_plan=plan,
                )

    def test_invalid_budget_is_rejected(self):
        with self.assertRaises(ValueError):
            adaptation.map_to_bounds(
                adaptation.AggressivenessSetting(50.0),
                max_evaluations=0,
                max_cost=1.0,
            )

    def test_adapter_bounds_reject_values_beyond_safety(self):
        plan = search.SearchPlan.from_aggressiveness(
            0.5, max_evaluations=9, max_cost=9.0
        )
        for kwargs in (
            {"max_update_fraction": adaptation.SAFE_MAX_UPDATE_FRACTION + 0.01},
            {"max_update_fraction": 0.0},
            {"min_evidence_samples": adaptation.MIN_EVIDENCE_FLOOR - 1},
            {"update_interval_snapshots": 0},
        ):
            values = {
                "percent": 50.0,
                "max_update_fraction": 0.1,
                "min_evidence_samples": 50,
                "update_interval_snapshots": 5,
                "search_plan": plan,
                **kwargs,
            }
            with self.assertRaises(ValueError):
                adaptation.AdapterBounds(**values)

    def test_diagnostic_is_json_compatible_and_lists_mapping(self):
        value = adaptation.diagnostic(self.bounds(50.0))
        encoded = json.loads(json.dumps(value))
        self.assertEqual(
            encoded["schema_version"], adaptation.ADAPTATION_SCHEMA_VERSION
        )
        self.assertEqual(encoded["normalized"], 0.5)
        self.assertEqual(
            set(encoded["search"]),
            {
                "max_evaluations",
                "initial_step",
                "max_level",
                "expansion",
                "patience",
            },
        )


if __name__ == "__main__":
    unittest.main()
