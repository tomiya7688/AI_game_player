"""RetentionValueVector・policy投影の受入条件を決定論的に検証する（Issue #793）。"""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path

import jsonschema

from ai_game_player.retention_value import (
    DEFAULT_RETENTION_VALUE_POLICY,
    HardProtection,
    RetentionCost,
    RetentionPolicyError,
    RetentionValuePolicy,
    RetentionValueError,
    compute_retention_value,
    project_retention_value,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "config" / "retention_value_v1.schema.json"

_REPRO_OK = {"seed": True, "frame": True, "artifact": True, "version": True}


# {
#   "責務": "テスト用の既知metadataを作り、指定キーで上書きする",
#   "処理": ["既知の値を辞書に入れる", "指定された項目で上書きする"],
#   "引数": {"overrides": "上書きするキーと値"},
#   "戻り値": {"metadata": "テスト用のmetadata辞書"}
# }
def _metadata(**overrides: object) -> dict[str, object]:
    """テスト用の既知metadataを作り、指定キーで上書きする。"""
    base: dict[str, object] = {
        "bucket_count": 4,
        "event_severity": "failure",
        "judgements": ["win", "lose"],
        "regression_refs": 1,
        "reproducibility": dict(_REPRO_OK),
        "nearest_distance": 0.5,
        "source_refs": ["experience:abc"],
    }
    base.update(overrides)
    return base


# {
#   "責務": "同じ入力から同じvectorが得られることを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class DeterminismTests(unittest.TestCase):
    """同じ入力から同じvectorが得られることを確かめる。"""

    def test_same_input_gives_same_vector(self) -> None:
        first = compute_retention_value(_metadata(), training_value_hint=0.3)
        second = compute_retention_value(_metadata(), training_value_hint=0.3)
        self.assertEqual(first, second)
        self.assertEqual(first.to_dict(), second.to_dict())


# {
#   "責務": "対応する入力の軸だけが変わることを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class AxisIsolationTests(unittest.TestCase):
    """対応する入力の軸だけが変わることを確かめる。"""

    # {
    #   "責務": "各試験の前に共通の入力を準備する",
    #   "処理": ["既知の入力からベースのvectorを作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.base = compute_retention_value(
            _metadata(
                event_severity="none",
                bucket_count=None,
                judgements=None,
                regression_refs=None,
                nearest_distance=None,
            )
        )

    def test_failure_changes_only_failure_value(self) -> None:
        failed = compute_retention_value(
            _metadata(
                event_severity="failure",
                bucket_count=None,
                judgements=None,
                regression_refs=None,
                nearest_distance=None,
            )
        )
        self.assertAlmostEqual(failed.failure_value, 0.7 * 1.0 + 0.3 * 1.0)
        self.assertAlmostEqual(self.base.failure_value, 0.7 * 0.0 + 0.3 * 1.0)
        self.assertEqual(failed.rarity, self.base.rarity)
        self.assertEqual(failed.disagreement, self.base.disagreement)
        self.assertEqual(failed.regression_value, self.base.regression_value)

    def test_rare_bucket_raises_rarity_only(self) -> None:
        rare = compute_retention_value(
            _metadata(
                event_severity="none",
                bucket_count=1,
                judgements=None,
                regression_refs=None,
                nearest_distance=None,
            )
        )
        self.assertEqual(rare.rarity, 1.0)
        self.assertIsNone(self.base.rarity)
        self.assertEqual(rare.failure_value, self.base.failure_value)

    def test_disagreement_changes_only_disagreement(self) -> None:
        agreed = compute_retention_value(
            _metadata(
                event_severity="none",
                bucket_count=None,
                judgements=["x", "x", "x"],
                regression_refs=None,
                nearest_distance=None,
            )
        )
        split = compute_retention_value(
            _metadata(
                event_severity="none",
                bucket_count=None,
                judgements=["x", "y"],
                regression_refs=None,
                nearest_distance=None,
            )
        )
        self.assertEqual(agreed.disagreement, 0.0)
        self.assertEqual(split.disagreement, 0.5)
        self.assertEqual(split.rarity, agreed.rarity)

    def test_regression_saturates_and_reproducibility_changes_only_its_axis(
        self,
    ) -> None:
        many = compute_retention_value(
            _metadata(
                event_severity="none",
                bucket_count=None,
                judgements=None,
                regression_refs=9,
                nearest_distance=None,
                reproducibility=None,
            )
        )
        self.assertEqual(many.regression_value, 1.0)
        self.assertIsNone(many.reproducibility)

        full = compute_retention_value(
            _metadata(
                event_severity="none",
                bucket_count=None,
                judgements=None,
                regression_refs=0,
                nearest_distance=None,
                reproducibility=dict(_REPRO_OK),
            )
        )
        partial = compute_retention_value(
            _metadata(
                event_severity="none",
                bucket_count=None,
                judgements=None,
                regression_refs=0,
                nearest_distance=None,
                reproducibility={**_REPRO_OK, "seed": False},
            )
        )
        self.assertEqual(full.reproducibility, 1.0)
        self.assertEqual(partial.reproducibility, 0.75)
        self.assertEqual(full.regression_value, 0.0)

    def test_diversity_passes_through_distance(self) -> None:
        vector = compute_retention_value(_metadata(nearest_distance=0.25))
        self.assertEqual(vector.diversity_contribution, 0.25)


# {
#   "責務": "unknownを0と区別し0扱いで断定しないことを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class UnknownTests(unittest.TestCase):
    """unknownを0と区別し、0扱いで断定しないことを確かめる。"""

    def test_missing_metadata_is_unknown_not_zero(self) -> None:
        vector = compute_retention_value({"source_refs": ["experience:a"]})
        for axis in (
            "rarity",
            "failure_value",
            "disagreement",
            "regression_value",
            "reproducibility",
            "diversity_contribution",
        ):
            self.assertIsNone(getattr(vector, axis), axis)
        self.assertEqual(vector.evidence_count, 0)
        self.assertEqual(vector.confidence, 0.0)

    def test_zero_is_distinct_from_unknown(self) -> None:
        zero = compute_retention_value(_metadata(regression_refs=0))
        unknown = compute_retention_value(_metadata(regression_refs=None))
        self.assertEqual(zero.regression_value, 0.0)
        self.assertIsNone(unknown.regression_value)
        self.assertNotEqual(zero.to_dict(), unknown.to_dict())

    def test_partial_reproducibility_makes_failure_unknown(self) -> None:
        vector = compute_retention_value(
            _metadata(reproducibility={**_REPRO_OK, "frame": None})
        )
        self.assertIsNone(vector.reproducibility)
        self.assertIsNone(vector.failure_value)

    def test_single_judgement_is_unknown_disagreement(self) -> None:
        vector = compute_retention_value(_metadata(judgements=["only"]))
        self.assertIsNone(vector.disagreement)


# {
#   "責務": "#169のtraining_value hintが他軸と評価を壊さないことを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class TrainingHintTests(unittest.TestCase):
    """#169のtraining_value hintが他軸と評価を壊さないことを確かめる。"""

    def test_hint_changes_only_hint_field(self) -> None:
        low = compute_retention_value(_metadata(), training_value_hint=0.1)
        high = compute_retention_value(_metadata(), training_value_hint=0.9)
        self.assertEqual(low.training_value_hint, 0.1)
        self.assertEqual(high.training_value_hint, 0.9)
        for axis in (
            "rarity",
            "failure_value",
            "disagreement",
            "regression_value",
            "reproducibility",
            "diversity_contribution",
            "confidence",
            "evidence_count",
        ):
            self.assertEqual(getattr(low, axis), getattr(high, axis), axis)
        self.assertEqual(
            project_retention_value(low).score,
            project_retention_value(high).score,
        )

    def test_hint_is_optional(self) -> None:
        vector = compute_retention_value(_metadata())
        self.assertIsNone(vector.training_value_hint)

    def test_invalid_hint_is_rejected(self) -> None:
        with self.assertRaises(RetentionValueError):
            compute_retention_value(_metadata(), training_value_hint=1.5)


# {
#   "責務": "source_refsの保持と保存コストの分離を試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class ProvenanceAndCostSeparationTests(unittest.TestCase):
    """source_refsの保持と、保存コストを価値から分離することを確かめる。"""

    def test_source_refs_are_preserved(self) -> None:
        refs = ["experience:a", "regression:case-3"]
        vector = compute_retention_value(_metadata(source_refs=refs))
        self.assertEqual(vector.source_refs, tuple(refs))
        self.assertEqual(vector.to_dict()["source_refs"], refs)

    def test_source_refs_required(self) -> None:
        metadata = _metadata()
        del metadata["source_refs"]
        with self.assertRaises(RetentionValueError):
            compute_retention_value(metadata)

    def test_cost_fields_in_metadata_are_rejected(self) -> None:
        for key in ("storage_cost_bytes", "artifact_type", "privacy_class", "age_ms"):
            with self.subTest(key=key):
                with self.assertRaises(RetentionValueError):
                    compute_retention_value(_metadata(**{key: 1}))

    def test_huge_artifact_cost_does_not_lower_value(self) -> None:
        vector = compute_retention_value(_metadata())
        small = project_retention_value(
            vector,
            cost=RetentionCost(1024, "failure_video", "internal", 1000),
        )
        huge = project_retention_value(
            vector,
            cost=RetentionCost(10**12, "failure_video", "internal", 1000),
        )
        self.assertEqual(small.score, huge.score)
        self.assertEqual(huge.cost.storage_cost_bytes, 10**12)
        self.assertIsNotNone(huge.score)


# {
#   "責務": "不正・非有限・過大な入力を拒否することを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class MalformedInputTests(unittest.TestCase):
    """不正・非有限・過大な入力を拒否することを確かめる。"""

    def test_bad_inputs_are_rejected(self) -> None:
        cases: dict[str, dict[str, object]] = {
            "bool_bucket": {"bucket_count": True},
            "zero_bucket": {"bucket_count": 0},
            "float_bucket": {"bucket_count": 2.0},
            "nan_distance": {"nearest_distance": float("nan")},
            "inf_distance": {"nearest_distance": float("inf")},
            "out_of_range_distance": {"nearest_distance": 1.2},
            "unknown_severity": {"event_severity": "exploded"},
            "non_str_severity": {"event_severity": 3},
            "negative_regression": {"regression_refs": -1},
            "bool_regression": {"regression_refs": False},
            "repro_missing_key": {"reproducibility": {"seed": True}},
            "repro_non_bool": {"reproducibility": {**_REPRO_OK, "seed": 1}},
            "judgements_too_many": {"judgements": [f"j{i}" for i in range(17)]},
            "judgements_empty_label": {"judgements": ["a", ""]},
            "judgements_str": {"judgements": "ab"},
            "empty_source_refs": {"source_refs": []},
            "too_many_source_refs": {"source_refs": [f"r{i}" for i in range(33)]},
            "long_source_ref": {"source_refs": ["x" * 257]},
            "unknown_key": {"surprise": 1},
        }
        for name, override in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(RetentionValueError):
                    compute_retention_value(_metadata(**override))

    def test_non_mapping_is_rejected(self) -> None:
        with self.assertRaises(RetentionValueError):
            compute_retention_value(["not", "a", "mapping"])  # type: ignore[arg-type]


# {
#   "責務": "vectorのコンストラクタが範囲と整合を保証することを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class VectorContractTests(unittest.TestCase):
    """vectorのコンストラクタが範囲と整合を保証することを確かめる。"""

    def test_out_of_range_axis_is_rejected(self) -> None:
        vector = compute_retention_value(_metadata())
        with self.assertRaises(RetentionValueError):
            replace(vector, rarity=1.5)

    def test_confidence_must_match_known_axes(self) -> None:
        vector = compute_retention_value(_metadata())
        with self.assertRaises(RetentionValueError):
            replace(vector, confidence=0.5)

    def test_evidence_count_must_match_known_axes(self) -> None:
        vector = compute_retention_value(_metadata())
        with self.assertRaises(RetentionValueError):
            replace(vector, evidence_count=0)

    def test_unknown_confidence_is_rejected(self) -> None:
        vector = compute_retention_value(_metadata())
        with self.assertRaises(RetentionValueError):
            replace(vector, confidence=None)  # type: ignore[arg-type]


# {
#   "責務": "to_dictの出力がversioned schemaに適合することを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class SchemaTests(unittest.TestCase):
    """to_dictの出力がversioned schemaに適合し、違反を拒否することを確かめる。"""

    # {
    #   "責務": "各試験の前に共通の入力を準備する",
    #   "処理": ["既知の入力からベースのvectorを作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.validator = jsonschema.Draft202012Validator(self.schema)

    def test_output_matches_schema(self) -> None:
        self.validator.validate(compute_retention_value(_metadata()).to_dict())

    def test_unknown_output_matches_schema(self) -> None:
        self.validator.validate(
            compute_retention_value({"source_refs": ["experience:a"]}).to_dict()
        )

    def test_schema_rejects_out_of_range_and_missing_fields(self) -> None:
        data = compute_retention_value(_metadata()).to_dict()
        bad_range = dict(data, rarity=2.0)
        missing = {k: v for k, v in data.items() if k != "source_refs"}
        for bad in (bad_range, missing):
            with self.subTest(bad=sorted(bad)):
                self.assertFalse(self.validator.is_valid(bad))


# {
#   "責務": "policy投影の重み・強制条件・unknownの扱いを試験する",
#   "フィールド": "なし: unittest.TestCaseの試験メソッドだけを持つ"
# }
class PolicyProjectionTests(unittest.TestCase):
    """policy投影の重み・強制条件・unknownの扱いを確かめる。"""

    def test_projection_is_versioned_and_bounded(self) -> None:
        projection = project_retention_value(compute_retention_value(_metadata()))
        self.assertEqual(
            projection.policy_version, DEFAULT_RETENTION_VALUE_POLICY.version
        )
        self.assertGreaterEqual(projection.score, 0.0)
        self.assertLessEqual(projection.score, 1.0)
        self.assertEqual(projection.known_weight_ratio, 1.0)
        self.assertIsNone(projection.forced_action)

    def test_all_unknown_gives_no_score(self) -> None:
        vector = compute_retention_value({"source_refs": ["experience:a"]})
        projection = project_retention_value(vector)
        self.assertIsNone(projection.score)
        self.assertEqual(projection.known_weight_ratio, 0.0)

    def test_partial_unknown_excludes_axis_from_average(self) -> None:
        vector = compute_retention_value(
            {"bucket_count": 2, "source_refs": ["experience:a"]}
        )
        policy = RetentionValuePolicy(
            version="test-v1",
            weights={axis: 1.0 for axis in DEFAULT_RETENTION_VALUE_POLICY.weights},
            floors={},
            caps={},
        )
        projection = project_retention_value(vector, policy)
        self.assertEqual(projection.score, 0.5)
        self.assertAlmostEqual(projection.known_weight_ratio, 1 / 6)

    def test_floors_and_caps_bound_axis_values(self) -> None:
        vector = compute_retention_value(_metadata(bucket_count=1, regression_refs=0))
        policy = RetentionValuePolicy(
            version="test-capped-v1",
            weights={
                "rarity": 1.0,
                "failure_value": 0.0,
                "disagreement": 0.0,
                "regression_value": 1.0,
                "reproducibility": 0.0,
                "diversity_contribution": 0.0,
            },
            floors={"regression_value": 0.4},
            caps={"rarity": 0.6},
        )
        projection = project_retention_value(vector, policy)
        self.assertEqual(projection.score, (0.6 + 0.4) / 2)

    def test_protection_forces_keep_without_overriding_score(self) -> None:
        vector = compute_retention_value(_metadata(bucket_count=1))
        plain = project_retention_value(vector)
        protected = project_retention_value(
            vector, protection=HardProtection(live_reference=True, pinned=True)
        )
        self.assertEqual(protected.forced_action, "keep")
        self.assertEqual(protected.keep_reasons, ("pinned", "live_reference"))
        self.assertEqual(protected.score, plain.score)

    def test_privacy_delete_forces_delete(self) -> None:
        projection = project_retention_value(
            compute_retention_value(_metadata()),
            protection=HardProtection(privacy_delete_required=True),
        )
        self.assertEqual(projection.forced_action, "delete")
        self.assertEqual(projection.delete_reasons, ("privacy_delete_required",))

    def test_conflicting_hard_flags_are_rejected(self) -> None:
        with self.assertRaises(RetentionValueError):
            project_retention_value(
                compute_retention_value(_metadata()),
                protection=HardProtection(user_keep=True, user_delete=True),
            )

    def test_non_bool_protection_is_rejected(self) -> None:
        with self.assertRaises(RetentionValueError):
            HardProtection(pinned=1)  # type: ignore[arg-type]

    def test_policy_validation(self) -> None:
        full = dict(DEFAULT_RETENTION_VALUE_POLICY.weights)
        bad_policies: list[dict[str, object]] = [
            {"weights": {**full, "rarity": -1.0}},
            {"weights": {axis: 0.0 for axis in full}},
            {"weights": {**full, "training_value_hint": 1.0}},
            {"weights": full, "floors": {"rarity": 0.8}, "caps": {"rarity": 0.2}},
            {"weights": full, "caps": {"rarity": 1.5}},
        ]
        for case in bad_policies:
            with self.subTest(case=sorted(case)):
                with self.assertRaises(RetentionPolicyError):
                    RetentionValuePolicy(
                        version="bad-v1",
                        weights=case["weights"],  # type: ignore[arg-type]
                        floors=case.get("floors", {}),  # type: ignore[arg-type]
                        caps=case.get("caps", {}),  # type: ignore[arg-type]
                    )
        with self.assertRaises(RetentionPolicyError):
            RetentionValuePolicy(version="", weights=full, floors={}, caps={})

    def test_projection_rejects_wrong_types(self) -> None:
        with self.assertRaises(RetentionValueError):
            project_retention_value({"rarity": 1.0})  # type: ignore[arg-type]
        with self.assertRaises(RetentionValueError):
            project_retention_value(
                compute_retention_value(_metadata()),
                cost={"storage_cost_bytes": 1},  # type: ignore[arg-type]
            )

    def test_protection_must_be_hard_protection_or_none(self) -> None:
        vector = compute_retention_value(_metadata())
        with self.assertRaises(RetentionValueError):
            project_retention_value(vector, protection={})  # type: ignore[arg-type]
        with self.assertRaises(RetentionValueError):
            project_retention_value(vector, protection=0)  # type: ignore[arg-type]
        unprotected = project_retention_value(vector, protection=None)
        self.assertIsNone(unprotected.forced_action)
        self.assertEqual(unprotected.keep_reasons, ())
        self.assertEqual(unprotected.delete_reasons, ())

    def test_weight_sum_overflow_is_rejected(self) -> None:
        full = dict(DEFAULT_RETENTION_VALUE_POLICY.weights)
        axes = sorted(full)[:2]
        overflow = {**full, axes[0]: 1e308, axes[1]: 1e308}
        with self.assertRaises(RetentionPolicyError):
            RetentionValuePolicy(
                version="overflow-v1", weights=overflow, floors={}, caps={}
            )

    def test_retention_cost_rejects_negative_values(self) -> None:
        with self.assertRaises(RetentionValueError):
            RetentionCost(-1, "video", "internal", 0)
        with self.assertRaises(RetentionValueError):
            RetentionCost(1, "", "internal", 0)


if __name__ == "__main__":
    unittest.main()
