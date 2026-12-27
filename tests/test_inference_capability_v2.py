"""InferenceTask v2の能力宣言・送信前検査・受信後検査・Provider選択の試験（Issue #523）。

設計: doc/design/issue-523-capability-discovery.md
試験はfakeの宣言と合成の要求・結果だけを使う。ネットワーク・GPU・時計には触れない。
"""

from __future__ import annotations

import json
import unittest
from typing import Any

from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.inference_capability_v2 import (
    CODE_DEADLINE_TOO_SHORT,
    CODE_GPU_NOT_ALLOWED,
    CODE_LIMIT_EXCEEDED,
    CODE_PRIVACY_NOT_ALLOWED,
    CODE_REMOTE_CONSENT_REQUIRED,
    CODE_RESULT_LATENCY_EXCEEDED,
    CODE_RESULT_PROVIDER_MISMATCH,
    CODE_STALE_BINDING,
    CODE_STALE_RESULT,
    CODE_UNSUPPORTED_INPUT,
    CODE_UNSUPPORTED_MASK_FORMAT,
    CODE_UNSUPPORTED_MEDIA_TYPE,
    CODE_UNSUPPORTED_OUTPUT,
    CODE_UNSUPPORTED_TASK_KIND,
    CODE_UNSUPPORTED_VERSION,
    InferenceCapabilityV2,
    InferenceContextV2,
    check_request_v2,
    check_result_v2,
    select_providers_v2,
)
from ai_game_player.inference_result_v2 import (
    ClassificationResult,
    DetectedObject,
    DetectionResult,
    EmbeddingResult,
    MetricHint,
    ResultMeta,
    SegmentationResult,
    SegmentMask,
    TextResult,
)
from ai_game_player.inference_task_v2 import (
    InferenceTaskRequest,
    InputItem,
    InputKind,
    OutputKind,
    PrivacyClass,
    Provenance,
    ResourceRef,
    TaskKind,
)

_ALL_INPUTS = [kind.value for kind in InputKind]
_ALL_PRIVACY = ["public", "local_only", "user_private"]


# {
#   "責務": "試験用のfake宣言の辞書を作る。既定はローカルで画像と判断を扱うProviderの宣言",
#   "処理": ["既定の値の辞書を作る", "指定された項目で上書きする"],
#   "引数": {"overrides": "上書きする項目"},
#   "戻り値": {"dict[str, Any]": "宣言の辞書"}
# }
def make_capability_dict(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema": "inference_capability/v2",
        "schema_version": 2,
        "provider_id": "p-local",
        "task_kinds": [
            "TEXT_CLASSIFY",
            "TEXT_EMBED",
            "OBJECT_DETECT",
            "OCR",
            "CANDIDATE_DECISION",
        ],
        "output_kinds": [
            "classification",
            "embedding",
            "detection",
            "text",
            "decision",
        ],
        "input_kinds": _ALL_INPUTS,
        "media_types": ["image/png"],
        "mask_formats": [],
        "coordinate_space": "normalized_xyxy",
        "max_inputs": 4,
        "max_candidates": 8,
        "max_results": 8,
        "max_text_chars": 100,
        "max_vector_dim": 16,
        "max_deadline_ms": 1000,
        "p95_latency_ms": 100,
        "requires_gpu": False,
        "location": "local",
        "privacy_classes": _ALL_PRIVACY,
        "supports_batch": False,
        "supports_stream": False,
    }
    data.update(overrides)
    return data


# {
#   "責務": "試験用のfake宣言を作る",
#   "処理": ["辞書から宣言を作る"],
#   "引数": {"overrides": "上書きする項目"},
#   "戻り値": {"InferenceCapabilityV2": "試験用の宣言"}
# }
def make_capability(**overrides: Any) -> InferenceCapabilityV2:
    return InferenceCapabilityV2.from_dict(make_capability_dict(**overrides))


# {
#   "責務": "試験用の要求を作る",
#   "処理": ["既定の出所と区分で要求を作る", "指定された項目を入れる"],
#   "引数": {"kind": "task kind", "desired": "期待する結果型", "inputs": "入力", "deadline": "期限", "privacy": "privacy区分", "frame": "frame", "turn": "turn", "session": "session"},
#   "戻り値": {"InferenceTaskRequest": "試験用の要求"}
# }
def make_request(
    kind: TaskKind | str = TaskKind.TEXT_CLASSIFY,
    desired: OutputKind = OutputKind.CLASSIFICATION,
    inputs: tuple[InputItem, ...] = (),
    deadline: int | None = None,
    privacy: tuple[PrivacyClass, ...] = (PrivacyClass.PUBLIC,),
    frame: str | None = None,
    turn: str | None = None,
    session: str | None = None,
) -> InferenceTaskRequest:
    return InferenceTaskRequest(
        task_id="t1",
        task_kind=kind,
        desired_output=desired,
        provenance=Provenance(requester="tester", source="unit-test"),
        privacy_class=privacy,
        inputs=inputs,
        deadline_ms=deadline,
        frame_id=frame,
        turn_id=turn,
        session_id=session,
    )


# {
#   "責務": "試験用の結果の共通項目を作る",
#   "処理": ["既定の識別子と処理時間で共通項目を作る", "指定の項目で上書きする"],
#   "引数": {"provider_id": "Providerの識別", "latency_ms": "処理時間", "frame_id": "frame", "turn_id": "turn"},
#   "戻り値": {"ResultMeta": "試験用の共通項目"}
# }
def make_meta(
    provider_id: str = "p-local",
    latency_ms: float = 1.5,
    frame_id: str | None = None,
    turn_id: str | None = None,
) -> ResultMeta:
    return ResultMeta(
        result_id="r1",
        task_id="t1",
        provider_id=provider_id,
        latency_ms=latency_ms,
        confidence_calibrated=False,
        provenance=Provenance(requester="tester", source="unit-test"),
        frame_id=frame_id,
        turn_id=turn_id,
    )


# {
#   "責務": "試験用の画像のResourceRef入力を作る",
#   "処理": ["固定の識別子・png・sha256で入力を作る"],
#   "引数": {"media_type": "media type"},
#   "戻り値": {"InputItem": "resource_ref入力"}
# }
def make_image_input(media_type: str = "image/png") -> InputItem:
    return InputItem(InputKind.RESOURCE_REF, ResourceRef("img-1", media_type, "a" * 64))


# {
#   "責務": "宣言の値の検査（版・未知の項目・範囲・矛盾）を試験する",
#   "処理": ["各試験で不正な値を入れ、対応する拒否を確かめる"],
#   "引数": [],
#   "戻り値": [],
#   "フィールド": {"試験の入力": "fakeの宣言・合成の要求・合成の結果"}
# }
class InferenceCapabilityV2DeclarationTest(unittest.TestCase):
    # {
    #   "責務": "期待する拒否理由コードで例外が出ることを確かめる",
    #   "処理": ["操作を実行し、DecisionContractErrorのcodeを比べる"],
    #   "引数": {"code": "期待する拒否理由", "action": "実行する操作"},
    #   "戻り値": []
    # }
    def assert_code(self, code: str, action: Any) -> None:
        with self.assertRaises(DecisionContractError) as context:
            action()
        self.assertEqual(context.exception.code, code)

    def test_roundtrip_is_json_safe_and_equal(self) -> None:
        capability = make_capability(task_kinds=["TEXT_CLASSIFY", "ext:acme.scan"])
        text = json.dumps(capability.to_dict(), allow_nan=False)
        restored = InferenceCapabilityV2.from_dict(json.loads(text))
        self.assertEqual(restored, capability)

    def test_unknown_version_is_rejected(self) -> None:
        self.assert_code(
            CODE_UNSUPPORTED_VERSION,
            lambda: InferenceCapabilityV2.from_dict(
                make_capability_dict(schema_version=1)
            ),
        )
        self.assert_code(
            CODE_UNSUPPORTED_VERSION,
            lambda: InferenceCapabilityV2.from_dict(
                make_capability_dict(schema="inference_capability/v3")
            ),
        )

    def test_unknown_key_and_missing_key_are_rejected(self) -> None:
        # 未知の項目は _check_known_keys が "unknown_field" で拒否する。
        self.assert_code(
            "unknown_field",
            lambda: InferenceCapabilityV2.from_dict(
                make_capability_dict(vendor_flag=True)
            ),
        )
        # 必須項目の欠落は from_dict の必須検査が "invalid_value" で拒否する。
        data = make_capability_dict()
        del data["max_inputs"]
        self.assert_code("invalid_value", lambda: InferenceCapabilityV2.from_dict(data))

    def test_unknown_enum_and_bad_task_kind_are_rejected(self) -> None:
        self.assertRaises(
            DecisionContractError,
            InferenceCapabilityV2.from_dict,
            make_capability_dict(output_kinds=["segmentation2"]),
        )
        self.assertRaises(
            DecisionContractError,
            InferenceCapabilityV2.from_dict,
            make_capability_dict(task_kinds=["FREE_FORM"]),
        )

    def test_standard_kind_must_match_output_table(self) -> None:
        self.assert_code(
            CODE_UNSUPPORTED_OUTPUT,
            lambda: make_capability(
                task_kinds=["TEXT_CLASSIFY"], output_kinds=["text"]
            ),
        )

    def test_coordinate_space_must_be_normalized(self) -> None:
        self.assertRaises(
            DecisionContractError,
            InferenceCapabilityV2.from_dict,
            make_capability_dict(coordinate_space="pixel"),
        )

    def test_bool_and_nan_numbers_are_rejected(self) -> None:
        self.assertRaises(
            DecisionContractError,
            InferenceCapabilityV2.from_dict,
            make_capability_dict(max_inputs=True),
        )
        self.assertRaises(
            DecisionContractError,
            InferenceCapabilityV2.from_dict,
            make_capability_dict(p95_latency_ms=float("nan")),
        )

    def test_unknown_mask_format_is_rejected(self) -> None:
        self.assertRaises(
            DecisionContractError,
            InferenceCapabilityV2.from_dict,
            make_capability_dict(mask_formats=["bitmap"]),
        )


# {
#   "責務": "送信前の検査（能力・上限・世代・GPU・privacy・Remote）を試験する",
#   "処理": ["能力不足・上限超過・世代不一致などの負例を送り、理由コードを確かめる", "互換な要求が通ることを確かめる"],
#   "引数": [],
#   "戻り値": [],
#   "フィールド": {"試験の入力": "fakeの宣言・合成の要求・合成の結果"}
# }
class InferenceRequestCheckTest(unittest.TestCase):
    # {
    #   "責務": "期待する拒否理由コードで例外が出ることを確かめる",
    #   "処理": ["操作を実行し、DecisionContractErrorのcodeを比べる"],
    #   "引数": {"code": "期待する拒否理由", "action": "実行する操作"},
    #   "戻り値": []
    # }
    def assert_code(self, code: str, action: Any) -> None:
        with self.assertRaises(DecisionContractError) as context:
            action()
        self.assertEqual(context.exception.code, code)

    def test_compatible_request_passes(self) -> None:
        check_request_v2(make_request(), make_capability(), InferenceContextV2())

    def test_missing_task_kind_is_rejected(self) -> None:
        # 検出だけを宣言するVLMにIMAGE_SEGMENTを送っても、近い種類へ読み替えない。
        self.assert_code(
            CODE_UNSUPPORTED_TASK_KIND,
            lambda: check_request_v2(
                make_request(
                    kind=TaskKind.IMAGE_SEGMENT,
                    desired=OutputKind.SEGMENTATION,
                ),
                make_capability(),
                InferenceContextV2(),
            ),
        )

    def test_missing_output_kind_is_rejected(self) -> None:
        # 標準のtask kindは#522の対応表で出力型が決まるため、拡張kindで出力型の不一致を確かめる。
        capability = make_capability(
            task_kinds=["ext:acme.scan"], output_kinds=["text"]
        )
        self.assert_code(
            CODE_UNSUPPORTED_OUTPUT,
            lambda: check_request_v2(
                make_request(
                    kind="ext:acme.scan",
                    desired=OutputKind.DETECTION,
                ),
                capability,
                InferenceContextV2(),
            ),
        )

    def test_unsupported_input_kind_is_rejected(self) -> None:
        self.assert_code(
            CODE_UNSUPPORTED_INPUT,
            lambda: check_request_v2(
                make_request(
                    inputs=(InputItem(InputKind.ROI_REF, (0.0, 0.0, 0.5, 0.5)),)
                ),
                make_capability(input_kinds=["inline_text"]),
                InferenceContextV2(),
            ),
        )

    def test_media_type_must_match_exactly(self) -> None:
        self.assert_code(
            CODE_UNSUPPORTED_MEDIA_TYPE,
            lambda: check_request_v2(
                make_request(
                    kind=TaskKind.OBJECT_DETECT,
                    desired=OutputKind.DETECTION,
                    inputs=(make_image_input("image/jpeg"),),
                ),
                make_capability(),
                InferenceContextV2(),
            ),
        )

    def test_input_count_and_candidate_limits(self) -> None:
        many = tuple(InputItem(InputKind.INLINE_TEXT, "a") for _ in range(5))
        self.assert_code(
            CODE_LIMIT_EXCEEDED,
            lambda: check_request_v2(
                make_request(inputs=many), make_capability(), InferenceContextV2()
            ),
        )
        candidates = InputItem(
            InputKind.CANDIDATE_SET, tuple(f"c{i}" for i in range(9))
        )
        self.assert_code(
            CODE_LIMIT_EXCEEDED,
            lambda: check_request_v2(
                make_request(
                    kind=TaskKind.CANDIDATE_DECISION,
                    desired=OutputKind.DECISION,
                    inputs=(candidates,),
                    frame="f1",
                    turn="turn1",
                ),
                make_capability(),
                InferenceContextV2(),
            ),
        )

    def test_text_length_limit(self) -> None:
        long_text = InputItem(InputKind.INLINE_TEXT, "x" * 101)
        self.assert_code(
            CODE_LIMIT_EXCEEDED,
            lambda: check_request_v2(
                make_request(inputs=(long_text,)),
                make_capability(),
                InferenceContextV2(),
            ),
        )

    def test_deadline_limits(self) -> None:
        self.assert_code(
            CODE_LIMIT_EXCEEDED,
            lambda: check_request_v2(
                make_request(deadline=1001), make_capability(), InferenceContextV2()
            ),
        )
        self.assert_code(
            CODE_DEADLINE_TOO_SHORT,
            lambda: check_request_v2(
                make_request(deadline=50), make_capability(), InferenceContextV2()
            ),
        )

    def test_stale_frame_binding_is_rejected(self) -> None:
        # 要求のframeが現在のframeと違う場合は古い世代として拒否する。
        self.assert_code(
            CODE_STALE_BINDING,
            lambda: check_request_v2(
                make_request(frame="f-old"),
                make_capability(),
                InferenceContextV2(frame_id="f-now"),
            ),
        )
        check_request_v2(
            make_request(frame="f-now"),
            make_capability(),
            InferenceContextV2(frame_id="f-now"),
        )

    def test_gpu_is_not_enabled_by_default(self) -> None:
        capability = make_capability(requires_gpu=True)
        self.assert_code(
            CODE_GPU_NOT_ALLOWED,
            lambda: check_request_v2(make_request(), capability, InferenceContextV2()),
        )
        check_request_v2(make_request(), capability, InferenceContextV2(allow_gpu=True))

    def test_undeclared_privacy_is_rejected(self) -> None:
        capability = make_capability(privacy_classes=["public"])
        self.assert_code(
            CODE_PRIVACY_NOT_ALLOWED,
            lambda: check_request_v2(
                make_request(privacy=(PrivacyClass.USER_PRIVATE,)),
                capability,
                InferenceContextV2(),
            ),
        )

    def test_remote_never_receives_local_only(self) -> None:
        # 明示許可があってもlocal_onlyはRemoteへ送らない。
        capability = make_capability(location="remote")
        self.assert_code(
            CODE_PRIVACY_NOT_ALLOWED,
            lambda: check_request_v2(
                make_request(privacy=(PrivacyClass.LOCAL_ONLY,)),
                capability,
                InferenceContextV2(remote_consent=True),
            ),
        )

    def test_remote_requires_explicit_consent(self) -> None:
        capability = make_capability(location="remote")
        self.assert_code(
            CODE_REMOTE_CONSENT_REQUIRED,
            lambda: check_request_v2(make_request(), capability, InferenceContextV2()),
        )
        check_request_v2(
            make_request(), capability, InferenceContextV2(remote_consent=True)
        )


# {
#   "責務": "Providerの選択が決定論的で、不適合なProviderへ落ちないことを試験する",
#   "処理": ["互換と非互換の宣言を混ぜて選択する", "全滅の時に空になることを確かめる"],
#   "引数": [],
#   "戻り値": [],
#   "フィールド": {"試験の入力": "fakeの宣言・合成の要求・合成の結果"}
# }
class ProviderSelectionTest(unittest.TestCase):
    def test_selection_is_sorted_and_keeps_reasons(self) -> None:
        capabilities = [
            make_capability(
                provider_id="p-b", task_kinds=["OCR"], output_kinds=["text"]
            ),
            make_capability(provider_id="p-a"),
        ]
        selection = select_providers_v2(
            make_request(), capabilities, InferenceContextV2()
        )
        self.assertEqual(selection.compatible, ("p-a",))
        self.assertEqual(
            selection.rejected,
            (("p-b", CODE_UNSUPPORTED_TASK_KIND),),
        )

    def test_no_fallback_to_incompatible_provider(self) -> None:
        capabilities = [make_capability(provider_id="p-a", requires_gpu=True)]
        selection = select_providers_v2(
            make_request(), capabilities, InferenceContextV2()
        )
        self.assertEqual(selection.compatible, ())
        self.assertEqual(selection.rejected, (("p-a", CODE_GPU_NOT_ALLOWED),))

    def test_duplicate_provider_id_is_rejected(self) -> None:
        capabilities = [make_capability(), make_capability()]
        self.assertRaises(
            DecisionContractError,
            select_providers_v2,
            make_request(),
            capabilities,
            InferenceContextV2(),
        )

    def test_empty_declarations_select_nothing(self) -> None:
        selection = select_providers_v2(make_request(), [], InferenceContextV2())
        self.assertEqual(selection.compatible, ())


# {
#   "責務": "受信後の検査（Provider・出力型・マスク形式・件数・期限・世代）を試験する",
#   "処理": ["宣言と合わない結果を送り、理由コードを確かめる", "互換な結果が通ることを確かめる"],
#   "引数": [],
#   "戻り値": [],
#   "フィールド": {"試験の入力": "fakeの宣言・合成の要求・合成の結果"}
# }
class InferenceResultCheckTest(unittest.TestCase):
    # {
    #   "責務": "期待する拒否理由コードで例外が出ることを確かめる",
    #   "処理": ["操作を実行し、DecisionContractErrorのcodeを比べる"],
    #   "引数": {"code": "期待する拒否理由", "action": "実行する操作"},
    #   "戻り値": []
    # }
    def assert_code(self, code: str, action: Any) -> None:
        with self.assertRaises(DecisionContractError) as context:
            action()
        self.assertEqual(context.exception.code, code)

    def test_compatible_result_passes(self) -> None:
        result = ClassificationResult(meta=make_meta(), labels=("a",), scores=(0.9,))
        check_result_v2(make_request(), make_capability(), InferenceContextV2(), result)

    def test_wrong_argument_types_are_contract_errors(self) -> None:
        # 属性アクセスの前に型を確かめ、AttributeError ではなく invalid_value で拒否する。
        result = ClassificationResult(meta=make_meta(), labels=("a",), scores=(0.9,))
        self.assert_code(
            "invalid_value",
            lambda: check_result_v2(
                make_request(),
                object(),
                InferenceContextV2(),
                result,  # type: ignore[arg-type]
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: check_result_v2(
                make_request(),
                make_capability(),
                None,
                result,  # type: ignore[arg-type]
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: check_result_v2(
                None,  # type: ignore[arg-type]
                make_capability(),
                InferenceContextV2(),
                result,
            ),
        )

    def test_provider_mismatch_is_rejected(self) -> None:
        result = ClassificationResult(
            meta=make_meta(provider_id="p-other"), labels=("a",), scores=(0.9,)
        )
        self.assert_code(
            CODE_RESULT_PROVIDER_MISMATCH,
            lambda: check_result_v2(
                make_request(), make_capability(), InferenceContextV2(), result
            ),
        )

    def test_segmentation_is_not_promoted_from_detection(self) -> None:
        # 検出だけを宣言するProviderは、領域の結果を返しても受け付けない（暗黙の昇格を防ぐ）。
        result = SegmentationResult(
            meta=make_meta(),
            masks=(
                SegmentMask(score=0.5, polygon=((0.1, 0.1), (0.2, 0.1), (0.2, 0.2))),
            ),
        )
        self.assert_code(
            CODE_UNSUPPORTED_OUTPUT,
            lambda: check_result_v2(
                make_request(
                    kind=TaskKind.IMAGE_SEGMENT, desired=OutputKind.SEGMENTATION
                ),
                make_capability(),
                InferenceContextV2(),
                result,
            ),
        )

    def test_undeclared_mask_format_is_rejected(self) -> None:
        capability = make_capability(
            task_kinds=["IMAGE_SEGMENT"],
            output_kinds=["segmentation"],
            mask_formats=["polygon"],
        )
        result = SegmentationResult(
            meta=make_meta(), masks=(SegmentMask(score=0.4, rle=(0, 3, 2)),)
        )
        self.assert_code(
            CODE_UNSUPPORTED_MASK_FORMAT,
            lambda: check_result_v2(
                make_request(
                    kind=TaskKind.IMAGE_SEGMENT, desired=OutputKind.SEGMENTATION
                ),
                capability,
                InferenceContextV2(),
                result,
            ),
        )

    def test_result_count_limit_is_checked(self) -> None:
        objects = tuple(
            DetectedObject("button", (0.1, 0.1, 0.2, 0.2), 0.5) for _ in range(9)
        )
        result = DetectionResult(meta=make_meta(), objects=objects)
        self.assert_code(
            CODE_LIMIT_EXCEEDED,
            lambda: check_result_v2(
                make_request(kind=TaskKind.OBJECT_DETECT, desired=OutputKind.DETECTION),
                make_capability(),
                InferenceContextV2(),
                result,
            ),
        )

    def test_embedding_dimension_limit_is_checked(self) -> None:
        result = EmbeddingResult(
            meta=make_meta(),
            dimension=17,
            metric_hint=MetricHint.COSINE,
            inline_vector=tuple(0.1 for _ in range(17)),
        )
        self.assert_code(
            CODE_LIMIT_EXCEEDED,
            lambda: check_result_v2(
                make_request(kind=TaskKind.TEXT_EMBED, desired=OutputKind.EMBEDDING),
                make_capability(),
                InferenceContextV2(),
                result,
            ),
        )

    def test_result_latency_over_deadline_is_rejected(self) -> None:
        result = ClassificationResult(
            meta=make_meta(latency_ms=5000.0), labels=("a",), scores=(0.9,)
        )
        self.assert_code(
            CODE_RESULT_LATENCY_EXCEEDED,
            lambda: check_result_v2(
                make_request(deadline=1000),
                make_capability(),
                InferenceContextV2(),
                result,
            ),
        )

    def test_expired_frame_result_is_rejected(self) -> None:
        # 要求は世代を持たないが、現在の文脈のframeと結果のframeが違えば古い結果として拒否する。
        result = ClassificationResult(
            meta=make_meta(frame_id="f-old"), labels=("a",), scores=(0.9,)
        )
        self.assert_code(
            CODE_STALE_RESULT,
            lambda: check_result_v2(
                make_request(),
                make_capability(),
                InferenceContextV2(frame_id="f-now"),
                result,
            ),
        )

    def test_result_is_still_validated_by_v2_contract(self) -> None:
        # #522の検査（task_idの一致など）が先に働く。
        result = ClassificationResult(
            meta=ResultMeta(
                result_id="r1",
                task_id="other",
                provider_id="p-local",
                latency_ms=1.0,
                confidence_calibrated=False,
                provenance=Provenance(requester="tester", source="unit-test"),
            ),
            labels=("a",),
            scores=(0.9,),
        )
        self.assertRaises(
            DecisionContractError,
            check_result_v2,
            make_request(),
            make_capability(),
            InferenceContextV2(),
            result,
        )

    def test_non_decision_results_have_no_action_route(self) -> None:
        # 分類・検出・領域・埋め込み・テキストの結果はActionへ変換する手段を持たない。
        results = (
            ClassificationResult(meta=make_meta(), labels=("a",), scores=(0.9,)),
            DetectionResult(
                meta=make_meta(),
                objects=(DetectedObject("a", (0.1, 0.1, 0.2, 0.2), 0.5),),
            ),
            EmbeddingResult(
                meta=make_meta(),
                dimension=2,
                metric_hint=MetricHint.COSINE,
                inline_vector=(0.1, 0.2),
            ),
            TextResult(meta=make_meta(), text="ok"),
        )
        for result in results:
            with self.subTest(result=type(result).__name__):
                self.assertFalse(hasattr(result, "as_candidate_result"))
                self.assertFalse(hasattr(result, "to_action_decision"))


if __name__ == "__main__":
    unittest.main()
