import copy
import json
import random
import unittest
from types import SimpleNamespace

from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.evidence_fusion import FusionPolicy
from ai_game_player.fusion_context import (
    ContributionAdapter,
    FusionScope,
    ocr_method_key,
    _parse_statuses,
)
from ai_game_player.method_reliability import (
    MethodReliabilityProfile,
    MethodReliabilityTable,
    TaskCategory,
)
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.ocr_provider import OcrProviderConfig
from ai_game_player.runtime.session_composition import declared_table_from_ocr_configs

SCOPE = FusionScope("game-a", "scene-a", 3, 7, 1000)
POLICY = FusionPolicy("policy-1")


def table(*providers, reliability=0.8):
    return MethodReliabilityTable(
        "table-1",
        tuple(
            MethodReliabilityProfile(
                ocr_method_key(name, "model", "default"),
                TaskCategory.TEXT,
                reliability,
            )
            for name in providers
        ),
    )


def result(text, bbox, source="a", confidence=0.9, **extra):
    value = {
        "text": text,
        "bbox": bbox,
        "confidence": confidence,
        "source": source,
        "model": "model",
        "preprocessing": "default",
        "frame_id": "f1",
        "dangerous": False,
    }
    value.update(extra)
    return value


def observation(results=None, statuses=None, fallback_used=False):
    features = {"signature": "sig"}
    if results is not None:
        features["ocr_results"] = results
    if statuses is not None:
        features["ocr_provider_status"] = statuses
    features["ocr_fallback_used"] = fallback_used
    return ScreenObservation("screen", 640, 480, ["x"], features)


def adapter(*providers, scope_provider=None):
    return ContributionAdapter(
        table(*providers), POLICY, scope_provider or (lambda: SCOPE)
    )


class FusionContextTest(unittest.TestCase):
    def test_two_providers_on_same_place_become_one_question_with_two_votes(self):
        report = adapter("a", "b").report(
            observation(
                [
                    result("START", (10, 10, 50, 20), "a"),
                    result("START", (11, 10, 50, 20), "b"),
                ]
            )
        )
        self.assertEqual(report.status, "ok")
        self.assertFalse(report.fallback)
        self.assertEqual(len(report.groups), 1)
        fused = report.groups[0]["result"]
        self.assertEqual(fused["status"], "accepted")
        self.assertEqual(fused["value"], "START")
        self.assertEqual(fused["ranking"][0]["group_count"], 2)
        self.assertEqual(report.groups[0]["bbox"], (10, 10, 51, 20))
        # 現在の画面の結果なので古い世代として扱われない
        reasons = {item["reason"] for item in fused["contributions"]}
        self.assertNotIn("stale", reasons)
        self.assertEqual(report.policy_version, "policy-1")
        self.assertEqual(report.table_version, "table-1")

    def test_same_provider_duplicates_count_as_one_vote(self):
        report = adapter("a").report(
            observation(
                [
                    result("START", (10, 10, 50, 20), "a", confidence=0.9),
                    result("START", (10, 10, 50, 20), "a", confidence=0.8),
                ]
            )
        )
        fused = report.groups[0]["result"]
        self.assertEqual(fused["ranking"][0]["group_count"], 1)
        reasons = sorted(item["reason"] for item in fused["contributions"])
        self.assertEqual(reasons, ["correlated", "counted"])

    def test_different_text_at_same_place_conflicts(self):
        report = adapter("a", "b").report(
            observation(
                [
                    result("START", (10, 10, 50, 20), "a"),
                    result("STOP", (10, 10, 50, 20), "b"),
                ]
            )
        )
        self.assertEqual(len(report.groups), 1)
        fused = report.groups[0]["result"]
        self.assertTrue(fused["conflict"])
        self.assertEqual(fused["status"], "conflict")
        self.assertEqual(fused["next_step"], "reobserve")

    def test_same_text_far_apart_are_separate_questions(self):
        report = adapter("a").report(
            observation(
                [
                    result("OK", (10, 10, 30, 20), "a"),
                    result("OK", (300, 300, 30, 20), "a"),
                ]
            )
        )
        self.assertEqual(len(report.groups), 2)
        self.assertEqual(
            [group["bbox"] for group in report.groups],
            [(10, 10, 30, 20), (300, 300, 30, 20)],
        )

    def test_iou_exactly_half_is_same_question_and_below_is_not(self):
        same = adapter("a", "b").report(
            observation(
                [
                    result("A", (0, 0, 10, 10), "a"),
                    result("A", (0, 0, 10, 20), "b"),
                ]
            )
        )
        self.assertEqual(len(same.groups), 1)
        apart = adapter("a", "b").report(
            observation(
                [
                    result("A", (0, 0, 10, 10), "a"),
                    result("A", (0, 0, 10, 21), "b"),
                ]
            )
        )
        self.assertEqual(len(apart.groups), 2)

    def test_transitive_chain_joins_one_question(self):
        # A-B と B-C のIoUは0.5、A-C は0.25。それでも同じ問いにまとまる
        report = adapter("a", "b", "c").report(
            observation(
                [
                    result("A", (0, 0, 10, 10), "a"),
                    result("A", (0, 0, 10, 20), "b"),
                    result("A", (0, 0, 10, 40), "c"),
                ]
            )
        )
        self.assertEqual(len(report.groups), 1)
        self.assertEqual(report.groups[0]["bbox"], (0, 0, 10, 40))

    def test_result_is_independent_of_input_order(self):
        items = [
            result("START", (10, 10, 50, 20), "a"),
            result("START", (12, 10, 50, 20), "b"),
            result("STOP", (10, 10, 50, 20), "c"),
            result("OK", (300, 300, 30, 20), "a"),
            result("OK", (300, 301, 30, 20), "b"),
        ]
        expected = adapter("a", "b", "c").report(observation(items)).to_dict()
        generator = random.Random(555)
        for _ in range(10):
            shuffled = list(items)
            generator.shuffle(shuffled)
            actual = adapter("a", "b", "c").report(observation(shuffled)).to_dict()
            self.assertEqual(actual, expected)

    def test_report_is_json_serializable(self):
        report = adapter("a").report(
            observation([result("START", (10, 10, 50, 20), "a")])
        )
        self.assertEqual(json.loads(json.dumps(report.to_dict())), report.to_dict())
        self.assertEqual(report.to_dict()["schema"], "method-contribution/v1")

    def test_not_applicable_without_usable_results(self):
        for case in (
            observation(),
            observation([]),
            observation([result("   ", (0, 0, 5, 5), "a")]),
        ):
            report = adapter("a").report(case)
            self.assertEqual(report.status, "not_applicable")
            self.assertFalse(report.fallback)
            self.assertEqual(report.groups, ())

    def test_all_providers_failed_is_not_applicable_and_keeps_states(self):
        report = adapter("a").report(
            observation(
                [],
                [
                    {
                        "provider": "a",
                        "model": "model",
                        "state": "error",
                        "fallback": False,
                        "result_count": 0,
                        "error": "secret screen text",
                    }
                ],
                fallback_used=True,
            )
        )
        self.assertEqual(report.status, "not_applicable")
        self.assertTrue(report.ocr_fallback_used)
        self.assertEqual(report.provider_states[0]["state"], "error")
        # 提供元の例外文面は画面の文字を含みうるため写さない
        self.assertNotIn("secret", json.dumps(report.to_dict()))

    def test_status_table_maps_failure_states(self):
        def status(state, count=0):
            return {
                "provider": "a",
                "model": "model",
                "state": state,
                "fallback": False,
                "result_count": count,
            }

        expected = {
            "error": "error",
            "timeout": "timeout",
            "dependency_missing": "dependency_missing",
        }
        for state, reason in expected.items():
            _, failures = _parse_statuses([status(state)])
            self.assertEqual([item.reason.value for item in failures], [reason])
        _, failures = _parse_statuses([status("success", 0)])
        self.assertEqual([item.reason.value for item in failures], ["no_result"])
        for state, count in (("success", 2), ("disabled", 0), ("skipped", 0)):
            _, failures = _parse_statuses([status(state, count)])
            self.assertEqual(failures, ())
        with self.assertRaises(ValueError):
            _parse_statuses([status("mystery")])

    def test_failures_are_shared_by_every_question_without_extra_votes(self):
        statuses = [
            {
                "provider": "b",
                "model": "model",
                "state": "timeout",
                "fallback": False,
                "result_count": 0,
            },
            {
                "provider": "a",
                "model": "model",
                "state": "success",
                "fallback": False,
                "result_count": 2,
            },
        ]
        report = adapter("a").report(
            observation(
                [
                    result("OK", (10, 10, 30, 20), "a"),
                    result("NO", (300, 300, 30, 20), "a"),
                ],
                statuses,
            )
        )
        self.assertEqual(len(report.groups), 2)
        for group in report.groups:
            failures = group["result"]["failures"]
            self.assertEqual([item["reason"] for item in failures], ["timeout"])
            self.assertEqual(group["result"]["ranking"][0]["group_count"], 1)
        self.assertEqual(
            [state["state"] for state in report.provider_states], ["timeout", "success"]
        )

    def test_limit_of_256_results(self):
        def many(count):
            return [
                result(f"T{index}", (index * 40, 0, 30, 20), "a")
                for index in range(count)
            ]

        report = adapter("a").report(observation(many(256)))
        self.assertEqual(report.status, "ok")
        self.assertEqual(len(report.groups), 256)
        over = adapter("a").report(observation(many(257)))
        self.assertEqual(over.status, "fusion_unavailable")
        self.assertEqual(over.unavailable_reason, "invalid_input")
        self.assertTrue(over.fallback)
        self.assertEqual(over.groups, ())

    def test_invalid_input_falls_back_without_changing_observation(self):
        items = [
            {
                "text": "OK",
                "bbox": [0, 0, 0, 5],
                "confidence": 0.5,
                "source": "a",
                "model": "m",
            }
        ]
        target = observation(items)
        before = copy.deepcopy(target)
        report = adapter("a").report(target)
        self.assertEqual(report.status, "fusion_unavailable")
        self.assertEqual(report.unavailable_reason, "invalid_input")
        self.assertEqual(report.error_type, "ValueError")
        self.assertEqual(target, before)

    def test_unexpected_exception_records_type_only(self):
        def broken():
            raise RuntimeError("private screen text")

        target = observation([result("OK", (0, 0, 10, 10), "a")])
        before = copy.deepcopy(target)
        report = adapter("a", scope_provider=broken).report(target)
        self.assertEqual(report.status, "fusion_unavailable")
        self.assertEqual(report.unavailable_reason, "internal_error")
        self.assertEqual(report.error_type, "RuntimeError")
        self.assertTrue(report.fallback)
        self.assertEqual(report.groups, ())
        self.assertNotIn("private", json.dumps(report.to_dict()))
        self.assertEqual(target, before)

    def test_wrong_scope_type_is_invalid_input(self):
        report = adapter("a", scope_provider=lambda: "scope").report(
            observation([result("OK", (0, 0, 10, 10), "a")])
        )
        self.assertEqual(report.unavailable_reason, "invalid_input")

    def test_scope_validation(self):
        for args in (
            ("Bad Id", "scene", 0, 0, 0),
            ("game", "scene", -1, 0, 0),
            ("game", "scene", True, 0, 0),
        ):
            with self.assertRaises(ValueError):
                FusionScope(*args)

    def test_provider_names_are_normalized_to_identifiers(self):
        key = ocr_method_key("Easy OCR", "Model/V1", "Gray Scale")
        self.assertRegex(key.source_id, r"^easy_ocr\.[0-9a-f]{12}$")
        self.assertRegex(key.model_id, r"^model_v1\.[0-9a-f]{12}$")
        self.assertRegex(key.preprocessing_id, r"^gray_scale\.[0-9a-f]{12}$")
        report = ContributionAdapter(
            MethodReliabilityTable(
                "t",
                (MethodReliabilityProfile(key, TaskCategory.TEXT, 0.9),),
            ),
            POLICY,
            lambda: SCOPE,
        ).report(
            observation(
                [
                    result(
                        "OK",
                        (0, 0, 10, 10),
                        "Easy OCR",
                        model="Model/V1",
                        preprocessing="Gray Scale",
                    )
                ]
            )
        )
        self.assertEqual(report.groups[0]["result"]["status"], "accepted")

    def test_distinct_names_never_collapse_to_one_key(self):
        slash = ocr_method_key("a/b", "m").source_id
        under = ocr_method_key("a_b", "m").source_id
        self.assertNotEqual(slash, under)
        self.assertEqual(under, "a_b")
        self.assertEqual(slash, ocr_method_key("a/b", "m").source_id)
        self.assertNotEqual(
            ocr_method_key("A", "m").source_id, ocr_method_key("a", "m").source_id
        )
        long_a = ocr_method_key("x" * 200 + "a", "m")
        long_b = ocr_method_key("x" * 200 + "b", "m")
        self.assertNotEqual(long_a.source_id, long_b.source_id)
        self.assertNotEqual(long_a.method_id, long_b.method_id)
        self.assertLessEqual(len(long_a.method_id), 128)
        valid_long_a = ocr_method_key("y" * 128, "m")
        valid_long_b = ocr_method_key("y" * 127 + "z", "m")
        self.assertNotEqual(valid_long_a.method_id, valid_long_b.method_id)

    def test_to_dict_result_is_independent_of_report(self):
        report = adapter("a").report(
            observation([result("START", (10, 10, 50, 20), "a")])
        )
        before = copy.deepcopy(report.groups[0]["result"])
        payload = report.to_dict()
        payload["groups"][0]["result"]["status"] = "changed"
        payload["groups"][0]["result"]["extra"] = 1
        self.assertEqual(report.groups[0]["result"], before)

    def test_failed_report_keeps_ocr_fallback_used(self):
        many = [
            result(f"T{index}", (index * 40, 0, 30, 20), "a") for index in range(257)
        ]
        report = adapter("a").report(observation(many, fallback_used=True))
        self.assertEqual(report.status, "fusion_unavailable")
        self.assertTrue(report.ocr_fallback_used)
        plain = adapter("a").report(observation(many))
        self.assertFalse(plain.ocr_fallback_used)

    def test_apply_returns_new_context_and_keeps_candidates(self):
        candidates = [ActionCandidate("go", "click", "Go", x=10, y=10, confidence=0.9)]
        target = observation([result("Go", (0, 0, 10, 10), "a")])
        context = DecisionContextBuilder().build(target, candidates, candidates)
        applied = adapter("a").apply(context, target)
        self.assertIsNone(context.method_contribution)
        self.assertEqual(applied.method_contribution.status, "ok")
        self.assertEqual(applied.candidates, context.candidates)
        self.assertEqual(applied.allowed_action_ids, context.allowed_action_ids)
        # モデル向けには出さず、local監査の時だけ出す
        self.assertNotIn("method_contribution", applied.to_dict())
        self.assertNotIn("method_contribution", applied.to_dict(include_knowledge=True))
        audit = applied.to_dict(include_evaluation=True)
        self.assertEqual(
            audit["method_contribution"]["schema"], "method-contribution/v1"
        )
        self.assertEqual(
            context.to_dict(include_evaluation=True),
            {
                key: value
                for key, value in audit.items()
                if key != "method_contribution"
            },
        )

    def test_declared_table_from_ocr_configs(self):
        def config(name, weight=0.7, enabled=True, preprocessing="default"):
            provider = SimpleNamespace(
                name=name, model="model", preprocessing=preprocessing
            )
            return OcrProviderConfig(provider, weight, enabled)

        built = declared_table_from_ocr_configs(
            [config("a", 0.7), config("b", 0.4), config("c", enabled=False)]
        )
        self.assertIsNotNone(built)
        self.assertEqual(len(built.profiles), 2)
        self.assertEqual([item.base_reliability for item in built.profiles], [0.7, 0.4])
        # 重複、有効な設定が0件、範囲外のweightは表を作らない
        self.assertIsNone(declared_table_from_ocr_configs([config("a"), config("a")]))
        self.assertIsNone(declared_table_from_ocr_configs([]))
        self.assertIsNone(declared_table_from_ocr_configs([config("a", enabled=False)]))
        bad = SimpleNamespace(
            provider=SimpleNamespace(name="a", model="m", preprocessing="p"),
            weight=1.5,
            enabled=True,
        )
        self.assertIsNone(declared_table_from_ocr_configs([bad]))
        unnamed = SimpleNamespace(
            provider=SimpleNamespace(name="  ", model="m", preprocessing="p"),
            weight=0.5,
            enabled=True,
        )
        self.assertIsNone(declared_table_from_ocr_configs([unnamed]))


if __name__ == "__main__":
    unittest.main()
