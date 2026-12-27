"""v1・#525とInferenceTask v2の変換、および偽Multimodal Providerの契約試験（Issue #447・#524）。

設計: doc/design/issue-447-inference-task-v2.md
ネットワーク・GPU・時計・OS入力を使わない。
"""

from __future__ import annotations

import copy
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import unittest
from typing import Any

from ai_game_player.decision_provider_contract import (
    CandidateDecisionRequest,
    DecisionCapability,
    DecisionContractError,
    InputModality,
    LatencyClass,
    LocalOrRemote,
    ProviderCapability,
    ProviderKind,
    to_action_decision,
)
from ai_game_player.inference_capability_v2 import (
    InferenceCapabilityV2,
    InferenceContextV2,
    check_request_v2,
    check_result_v2,
)
from ai_game_player.inference_result_v2 import (
    DecisionResult,
    DetectedObject,
    DetectionResult,
    EmbeddingResult,
    InferenceResult,
    MetricHint,
    ResultMeta,
    TextResult,
    result_from_dict,
    result_to_dict,
)
from ai_game_player.inference_task_v2 import (
    InferenceTaskRequest,
    InputItem,
    InputKind,
    PrivacyClass,
    Provenance,
    ResourceRef,
    TaskKind,
    TASK_OUTPUT,
)
from ai_game_player.inference_v1_bridge import (
    decision_request_from_task,
    result_from_v1_response,
    task_from_decision_request,
    task_from_v1_request,
    v1_request_from_task,
    v1_response_from_result,
)

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas/inference_provider/v1"
_HAS_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None


# {
#   "責務": "v1の正式な例を読み込む",
#   "処理": ["examplesのJSONを読む"],
#   "引数": {"name": "ファイル名"},
#   "戻り値": {"dict": "例の辞書"}
# }
def _example(name: str) -> dict[str, Any]:
    return json.loads((_SCHEMA_DIR / "examples" / name).read_text(encoding="utf-8"))


# {
#   "責務": "v1の例の要求の一部を差し替える",
#   "処理": ["例を複製する", "区切り文字で指定した位置へ値を入れる"],
#   "引数": {"path": "ドット区切りの位置", "value": "入れる値"},
#   "戻り値": {"dict": "差し替えた要求"}
# }
def _request_with(path: str, value: object) -> dict[str, Any]:
    data = _example("decision_request.json")
    *parents, key = path.split(".")
    target = data
    for name in parents:
        target = target[name]
    target[key] = value
    return data


# {
#   "責務": "判断のProvider宣言（#525）を作る",
#   "処理": ["候補選択だけを宣言する"],
#   "引数": {"provider_id": "ProviderのID"},
#   "戻り値": {"ProviderCapability": "試験用の宣言"}
# }
def _decision_capability(provider_id: str) -> ProviderCapability:
    return ProviderCapability(
        provider_kind=ProviderKind.DECISION_MODEL,
        provider_id=provider_id,
        input_modalities=frozenset({InputModality.STRUCTURED_STATE}),
        decision_capabilities=frozenset({DecisionCapability.CANDIDATE_CHOICE}),
        latency_class=LatencyClass.INTERACTIVE,
        supports_probability_distribution=False,
        supports_calibrated_confidence=False,
        supports_batch=False,
        supports_parallel_questions=False,
        local_or_remote=LocalOrRemote.LOCAL,
    )


# {
#   "責務": "偽ProviderのInferenceTask v2の能力宣言を作る",
#   "処理": ["ローカルの画像と判断を扱う宣言を作る"],
#   "引数": {"provider_id": "ProviderのID"},
#   "戻り値": {"InferenceCapabilityV2": "試験用の宣言"}
# }
def _fake_capability(provider_id: str) -> InferenceCapabilityV2:
    kinds = [
        TaskKind.OBJECT_DETECT,
        TaskKind.OCR,
        TaskKind.IMAGE_EMBED,
        TaskKind.VISUAL_QUESTION_ANSWER,
        TaskKind.CANDIDATE_DECISION,
    ]
    return InferenceCapabilityV2.from_dict(
        {
            "schema": "inference_capability/v2",
            "schema_version": 2,
            "provider_id": provider_id,
            "task_kinds": [kind.value for kind in kinds],
            "output_kinds": sorted({TASK_OUTPUT[kind].value for kind in kinds}),
            "input_kinds": [kind.value for kind in InputKind],
            "media_types": ["image/png"],
            "mask_formats": [],
            "coordinate_space": "normalized_xyxy",
            "max_inputs": 4,
            "max_candidates": 8,
            "max_results": 8,
            "max_text_chars": 1000,
            "max_vector_dim": 16,
            "max_deadline_ms": 10000,
            "p95_latency_ms": 100,
            "requires_gpu": False,
            "location": "local",
            "privacy_classes": [item.value for item in PrivacyClass],
            "supports_batch": False,
            "supports_stream": False,
        }
    )


# {
#   "責務": "画像系のtaskに固定の結果を返す偽Provider",
#   "処理": ["task kindごとに固定の型付き結果を作る"],
#   "引数": {"task": "要求"},
#   "戻り値": {"InferenceResult": "固定の結果"}
# }
def _fake_vision_provider(task: InferenceTaskRequest) -> InferenceResult:
    meta = ResultMeta(
        result_id="r1",
        task_id=task.task_id,
        provider_id="fake.vision",
        latency_ms=10.0,
        confidence_calibrated=False,
        provenance=Provenance(requester="fake.vision"),
        frame_id=task.frame_id,
    )
    if task.task_kind is TaskKind.OBJECT_DETECT:
        return DetectionResult(meta, (DetectedObject("button", (0, 0, 0.5, 0.5), 0.9),))
    if task.task_kind is TaskKind.IMAGE_EMBED:
        return EmbeddingResult(meta, 2, MetricHint.COSINE, inline_vector=(0.0, 1.0))
    return TextResult(meta, "START")


# {
#   "責務": "v1の要求とv2の要求の変換と拒否を確かめる",
#   "フィールド": {}
# }
class V1RequestBridgeTest(unittest.TestCase):
    # {
    #   "責務": "v1の例の要求がv2を経由して意味を保って戻ることを確かめる",
    #   "処理": ["v2へ変換して束縛と区分を見る", "v1へ戻して差分が規則どおりか見る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_example_round_trip(self) -> None:
        original = _example("decision_request.json")
        task, envelope = task_from_v1_request(original, requester="core")
        self.assertEqual(task.task_kind, TaskKind.CANDIDATE_DECISION)
        self.assertEqual((task.turn_id, task.frame_id), ("42", "frame-0042"))
        self.assertEqual(task.privacy_class, (PrivacyClass.LOCAL_ONLY,))
        restored = v1_request_from_task(
            InferenceTaskRequest.from_dict(json.loads(json.dumps(task.to_dict()))),
            envelope,
        )
        expected = copy.deepcopy(original)
        # 整数のturn_idは文字列で戻る（設計の規則）。
        expected["context"]["turn_id"] = "42"
        self.assertEqual(restored, expected)

    # {
    #   "責務": "privacyが緩まずに写ることを確かめる",
    #   "処理": ["送信可否と機微の組を順に変換する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_privacy_mapping_never_public(self) -> None:
        cases = {
            (False, False): (PrivacyClass.LOCAL_ONLY,),
            (False, True): (PrivacyClass.LOCAL_ONLY, PrivacyClass.USER_PRIVATE),
            (True, False): (PrivacyClass.USER_PRIVATE,),
            (True, True): (PrivacyClass.USER_PRIVATE,),
        }
        for (allowed, sensitive), expected in cases.items():
            with self.subTest(allowed=allowed, sensitive=sensitive):
                data = _example("decision_request.json")
                data["privacy"]["remote_transmission_allowed"] = allowed
                data["privacy"]["sensitive_data_present"] = sensitive
                task, _ = task_from_v1_request(data, requester="core")
                self.assertEqual(task.privacy_class, expected)

    # {
    #   "責務": "変換できないv1の要求を理由コードつきで拒否することを確かめる",
    #   "処理": ["不正な要求を順に渡して理由コードを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_invalid_requests(self) -> None:
        cases = [
            ("schema", "kadoka.inference.request/2", "unsupported_version"),
            ("operation", "text_generation", "unsupported_operation"),
            ("unknown", 1, "unknown_field"),
            ("input.messages", [], "unknown_field"),
            ("context.frame_id", None, "invalid_value"),
            ("context.turn_id", True, "invalid_value"),
            ("constraints.deadline_ms", 60001, "limit_exceeded"),
            ("constraints.deadline_ms", None, "invalid_value"),
            ("input.allowed_action_ids", ["a" * 129], "limit_exceeded"),
            (
                "input.allowed_action_ids",
                [str(i) for i in range(257)],
                "limit_exceeded",
            ),
            ("input.decision_context", {"x": "a" * 20000}, "limit_exceeded"),
            ("sampling.temperature", float("nan"), "invalid_value"),
            ("privacy.data_classes", ["password"], "invalid_value"),
            ("extensions", {"x": float("nan")}, "invalid_value"),
            ("extensions", {"x": "a" * 20000}, "limit_exceeded"),
            ("privacy.remote_transmission_allowed", "yes", "invalid_value"),
        ]
        for path, value, code in cases:
            with self.subTest(path=path, code=code):
                with self.assertRaises(DecisionContractError) as caught:
                    task_from_v1_request(_request_with(path, value), requester="core")
                self.assertEqual(caught.exception.code, code)

    # {
    #   "責務": "v1で失われる内容を持つv2の要求と、privacyの緩和を拒否することを確かめる",
    #   "処理": ["optionsを足した要求を戻す", "local_onlyに送信許可を付けて戻す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_lossy_or_loosening_reverse(self) -> None:
        task, envelope = task_from_v1_request(
            _example("decision_request.json"), requester="core"
        )
        data = task.to_dict()
        data["options"] = {"temperature": 0.5}
        with self.assertRaises(DecisionContractError) as caught:
            v1_request_from_task(InferenceTaskRequest.from_dict(data), envelope)
        self.assertEqual(caught.exception.code, "unrepresentable")
        allowed = _request_with("privacy.remote_transmission_allowed", True)
        _, loose = task_from_v1_request(allowed, requester="core")
        with self.assertRaises(DecisionContractError) as caught:
            v1_request_from_task(task, loose)
        self.assertEqual(caught.exception.code, "privacy_not_allowed")
        # 機微の印が消えるenvelopeも拒否する。
        for classes in (("local_only", "user_private"), ("user_private",)):
            with self.subTest(classes=classes):
                data = {**task.to_dict(), "privacy_class": list(classes)}
                with self.assertRaises(DecisionContractError) as caught:
                    v1_request_from_task(InferenceTaskRequest.from_dict(data), envelope)
                self.assertEqual(caught.exception.code, "privacy_not_allowed")


# {
#   "責務": "v1の応答とv2の判断の結果の変換と拒否を確かめる",
#   "フィールド": {}
# }
class V1ResponseBridgeTest(unittest.TestCase):
    # {
    #   "責務": "例の要求に対応する判断の要求を用意する",
    #   "処理": ["例の要求を変換する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.task, self.envelope = task_from_v1_request(
            _example("decision_request.json"), requester="core"
        )

    # {
    #   "責務": "例の要求・応答が能力検査を通り、ActionDecisionまで1本の経路で進むことを確かめる",
    #   "処理": ["送信前検査", "v1の応答を変換", "受信後検査", "to_action_decision"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_example_end_to_end(self) -> None:
        capability = _fake_capability("kadoka.local.llamacpp")
        context = InferenceContextV2(frame_id="frame-0042", turn_id="42")
        check_request_v2(self.task, capability, context)
        result = result_from_v1_response(_example("decision_response.json"), self.task)
        check_result_v2(self.task, capability, context, result)
        self.assertFalse(result.meta.confidence_calibrated)
        action = to_action_decision(
            _decision_capability("kadoka.local.llamacpp"),
            decision_request_from_task(self.task, state_retained_by_caller=True),
            result.as_candidate_result(),
        )
        self.assertEqual(
            (action.action_id, action.snapshot_id), ("move-left", "frame-0042")
        )

    # {
    #   "責務": "応答の往復で意味が保たれることを確かめる",
    #   "処理": ["v2を経由してv1へ戻し、残る項目を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_response_round_trip(self) -> None:
        original = _example("decision_response.json")
        result = result_from_v1_response(original, self.task)
        restored = v1_response_from_result(
            result_from_dict(json.loads(json.dumps(result_to_dict(result)))),
            provider_version="0.1.0",
        )
        for key in (
            "schema",
            "request_id",
            "status",
            "operation",
            "provider",
            "result",
        ):
            self.assertEqual(restored[key], original[key])
        self.assertEqual(restored["timing"]["total_ms"], 89.1)

    # {
    #   "責務": "失敗・古い・許可外の応答を結果にしないことを確かめる",
    #   "処理": ["応答を差し替えて理由コードを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_invalid_responses(self) -> None:
        cases = [
            ({"request_id": "req-old"}, "stale_or_mismatched_binding"),
            ({"operation": "text_generation"}, "unsupported_operation"),
            ({"provider": None}, "invalid_value"),
            ({"result": {"selected_action_id": "jump"}}, "invalid_value"),
            (
                {"result": {"selected_action_id": "move-left", "reason": "a" * 201}},
                "limit_exceeded",
            ),
            (
                {"result": {"selected_action_id": "move-left", "x": 1}},
                "unknown_field",
            ),
            ({"status": "timeout"}, "deadline_exceeded"),
            ({"status": "cancelled"}, "provider_cancelled"),
            (
                {
                    "status": "error",
                    "error": {"code": "auth_failed", "message": "secret-text"},
                },
                "provider_error",
            ),
        ]
        for overrides, code in cases:
            with self.subTest(overrides=overrides):
                data = {**_example("decision_response.json"), **overrides}
                with self.assertRaises(DecisionContractError) as caught:
                    result_from_v1_response(data, self.task)
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("secret-text", str(caught.exception))

    # {
    #   "責務": "v1へ出した要求と応答がv1のJSON Schemaに適合することを確かめる",
    #   "処理": ["v1の辞書を作る", "schemaで検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    @unittest.skipUnless(_HAS_JSONSCHEMA, "jsonschema is a development dependency")
    def test_outputs_match_v1_schemas(self) -> None:
        from jsonschema import Draft202012Validator

        result = result_from_v1_response(_example("decision_response.json"), self.task)
        outputs = {
            "inference_request": v1_request_from_task(self.task, self.envelope),
            "inference_response": v1_response_from_result(
                result, provider_version="0.1.0"
            ),
        }
        for name, data in outputs.items():
            schema = json.loads(
                (_SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8")
            )
            Draft202012Validator(
                schema, format_checker=Draft202012Validator.FORMAT_CHECKER
            ).validate(data)


# {
#   "責務": "#525の判断の要求とv2の往復を確かめる",
#   "フィールド": {}
# }
class DecisionContractBridgeTest(unittest.TestCase):
    # {
    #   "責務": "#525の判断の要求がv2を往復しても同じになることを確かめる",
    #   "処理": ["3種類の判断を往復する", "自由推論は拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_round_trip(self) -> None:
        for capability in (
            DecisionCapability.CANDIDATE_CHOICE,
            DecisionCapability.SCORE,
            DecisionCapability.BINARY_GATE,
            DecisionCapability.FREEFORM_REASONING,
        ):
            with self.subTest(capability=capability):
                request = CandidateDecisionRequest(
                    request_id="q1",
                    snapshot_id="s1",
                    turn_id="t1",
                    decision_capability=capability,
                    allowed_action_ids=("a", "b"),
                    deadline_ms=500,
                    goal="勝つ",
                    strategic_prior_id="prior-1",
                )
                arguments = {
                    "provenance": Provenance(requester="core"),
                    "privacy_class": (PrivacyClass.LOCAL_ONLY,),
                }
                if capability is DecisionCapability.FREEFORM_REASONING:
                    with self.assertRaises(DecisionContractError) as caught:
                        task_from_decision_request(request, **arguments)
                    self.assertEqual(caught.exception.code, "unsupported_task_kind")
                    continue
                task = task_from_decision_request(request, **arguments)
                self.assertEqual(decision_request_from_task(task), request)


# {
#   "責務": "PR #1190のレビュー指摘の再発を防ぐ（表せないものは拒否する）",
#   "フィールド": {}
# }
class ReviewRegressionTest(unittest.TestCase):
    # {
    #   "責務": "例の要求に対応する判断の要求を用意する",
    #   "処理": ["例の要求を変換する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.task, self.envelope = task_from_v1_request(
            _example("decision_request.json"), requester="core"
        )

    # {
    #   "責務": "拒否理由のコードを確かめる",
    #   "処理": ["呼び出して例外のコードを比べる"],
    #   "引数": {"code": "期待するコード", "function": "呼び出す関数", "args": "引数", "kwargs": "キーワード引数"},
    #   "戻り値": []
    # }
    def _assert_code(self, code: str, function: Any, *args: Any, **kwargs: Any) -> None:
        with self.assertRaises(DecisionContractError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    # {
    #   "責務": "送信許可が真でも機微の印がenvelopeの差し替えで消えないことを確かめる",
    #   "処理": ["機微ありの要求を作る", "機微なしのenvelopeで戻して拒否を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_sensitive_mark_is_not_cleared_when_remote_allowed(self) -> None:
        data = _request_with("privacy.remote_transmission_allowed", True)
        data["privacy"]["sensitive_data_present"] = True
        task, envelope = task_from_v1_request(data, requester="core")
        self.assertEqual(
            v1_request_from_task(task, envelope)["privacy"], data["privacy"]
        )
        plain = _request_with("privacy.remote_transmission_allowed", True)
        _, cleared = task_from_v1_request(plain, requester="core")
        self._assert_code("privacy_not_allowed", v1_request_from_task, task, cleared)

    # {
    #   "責務": "#525の要求で表せないpriorityと構造化入力を黙って落とさないことを確かめる",
    #   "処理": ["priority付きを拒否する", "構造化入力つきは明示が無ければ拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_decision_request_rejects_dropped_content(self) -> None:
        self._assert_code("unrepresentable", decision_request_from_task, self.task)
        urgent = InferenceTaskRequest.from_dict(
            {**self.task.to_dict(), "priority": "urgent"}
        )
        self._assert_code(
            "unrepresentable",
            decision_request_from_task,
            urgent,
            state_retained_by_caller=True,
        )

    # {
    #   "責務": "候補選択の応答を別の種類の判断の要求へ束縛しないことを確かめる",
    #   "処理": ["task kindを差し替えて応答を変換する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_response_is_bound_only_to_candidate_decision(self) -> None:
        for kind in ("SCORE_CANDIDATES", "BINARY_GATE"):
            with self.subTest(kind=kind):
                task = InferenceTaskRequest.from_dict(
                    {**self.task.to_dict(), "task_kind": kind}
                )
                self._assert_code(
                    "unsupported_task_kind",
                    result_from_v1_response,
                    _example("decision_response.json"),
                    task,
                )

    # {
    #   "責務": "v1の応答で表せない値を持つ結果を拒否することを確かめる",
    #   "処理": ["確率・校正・警告・拡張を足して拒否を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_response_rejects_unrepresentable_values(self) -> None:
        result = result_from_v1_response(_example("decision_response.json"), self.task)
        cases = {
            "probability": ({}, {"probability_by_action": {"move-left": 1.0}}),
            "calibrated": (
                {"confidence_calibrated": True},
                {"confidence_calibrated": True},
            ),
            "warnings": ({"warnings": ("low light",)}, {}),
            "extensions": ({"extensions": {"a.b": 1}}, {}),
        }
        for name, (meta, decision) in cases.items():
            with self.subTest(name=name):
                changed = DecisionResult(
                    replace(result.meta, **{"extensions": {}, **meta}),
                    replace(result.decision, **decision),
                )
                self._assert_code(
                    "unrepresentable",
                    v1_response_from_result,
                    changed,
                    provider_version="0.1.0",
                )

    # {
    #   "責務": "v1のschemaが求める日時の形でないcreated_atを出力しないことを確かめる",
    #   "処理": ["不正な日時を拒否する", "時差つきの日時は通す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_created_at_must_be_date_time(self) -> None:
        for value in ("yesterday", "2026-09-20", "2026-09-20T02:30:00", ""):
            with self.subTest(value=value):
                self._assert_code(
                    "invalid_value",
                    task_from_v1_request,
                    _request_with("context.created_at", value),
                    requester="core",
                )
        task_from_v1_request(
            _request_with("context.created_at", "2026-09-20T02:30:00Z"),
            requester="core",
        )


# {
#   "責務": "偽Providerの画像系の結果が共通の契約を通ることを確かめる",
#   "フィールド": {}
# }
class FakeMultimodalProviderContractTest(unittest.TestCase):
    # {
    #   "責務": "偽Providerの画像系の結果が共通の契約を通り、Actionへ進む手段を持たないことを確かめる",
    #   "処理": ["送信前検査", "偽Providerの呼び出し", "JSON往復", "受信後検査"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_vision_tasks(self) -> None:
        capability = _fake_capability("fake.vision")
        context = InferenceContextV2(frame_id="f1")
        image = InputItem(InputKind.RESOURCE_REF, ResourceRef("img-1", "image/png"))
        for kind in (
            TaskKind.OBJECT_DETECT,
            TaskKind.OCR,
            TaskKind.IMAGE_EMBED,
            TaskKind.VISUAL_QUESTION_ANSWER,
        ):
            with self.subTest(kind=kind):
                task = InferenceTaskRequest(
                    task_id="t1",
                    task_kind=kind,
                    desired_output=TASK_OUTPUT[kind],
                    provenance=Provenance(requester="core"),
                    privacy_class=(PrivacyClass.LOCAL_ONLY,),
                    inputs=(image,),
                    frame_id="f1",
                )
                check_request_v2(task, capability, context)
                wire = json.dumps(
                    result_to_dict(_fake_vision_provider(task)), allow_nan=False
                )
                result = result_from_dict(json.loads(wire))
                check_result_v2(task, capability, context, result)
                self.assertFalse(hasattr(result, "as_candidate_result"))
                with self.assertRaises(DecisionContractError):
                    v1_response_from_result(result, provider_version="1")


if __name__ == "__main__":
    unittest.main()
