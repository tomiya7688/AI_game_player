"""InferenceTask v2の要求・型付き結果・束縛の試験（Issue #522）。

設計: doc/design/issue-522-inference-task-v2.md
試験は合成入力だけを使い、外部通信・Provider・実ゲームには接続しない。
"""

from __future__ import annotations

import json
import unittest
from typing import Any

from ai_game_player.decision_provider_contract import (
    CandidateDecisionResult,
    DecisionContractError,
)
from ai_game_player.inference_result_v2 import (
    ClassificationResult,
    DecisionResult,
    DetectedObject,
    DetectionResult,
    EmbeddingResult,
    MetricHint,
    ResultMeta,
    SegmentationResult,
    SegmentMask,
    TextResult,
    result_from_dict,
    result_to_dict,
    validate_result_v2,
)
from ai_game_player.inference_task_v2 import (
    MAX_INPUTS,
    MAX_STRUCTURED_BYTES,
    SCHEMA_TASK,
    TASK_OUTPUT,
    InferenceTaskRequest,
    InputItem,
    InputKind,
    OutputKind,
    PrivacyClass,
    Priority,
    Provenance,
    ResourceRef,
    TaskKind,
)


# {
#   "責務": "試験用の出所を作る",
#   "処理": ["固定の依頼者と出所で出所を作る"],
#   "引数": [],
#   "戻り値": {"Provenance": "試験用の出所"}
# }
def make_provenance() -> Provenance:
    return Provenance(requester="tester", source="unit-test")


# {
#   "責務": "試験用の要求を作る。判断の結果の種類では候補集合と束縛を自動で入れる",
#   "処理": ["種類に対応する結果型を選ぶ", "判断の種類なら候補集合・frame・turnを入れる", "要求を作る"],
#   "引数": {"kind": "task kind", "extra_inputs": "追加の入力", "extensions": "拡張の辞書"},
#   "戻り値": {"InferenceTaskRequest": "試験用の要求"}
# }
def make_request(
    kind: TaskKind | str = TaskKind.TEXT_CLASSIFY,
    extra_inputs: tuple[InputItem, ...] = (),
    extensions: dict[str, Any] | None = None,
    desired: OutputKind | None = None,
) -> InferenceTaskRequest:
    is_decision = (
        isinstance(kind, TaskKind) and TASK_OUTPUT[kind] is OutputKind.DECISION
    )
    inputs = extra_inputs
    frame_id = None
    turn_id = None
    if is_decision:
        inputs = (InputItem(InputKind.CANDIDATE_SET, ("a1", "a2")), *extra_inputs)
        frame_id = "f1"
        turn_id = "turn1"
    if desired is None:
        desired = TASK_OUTPUT[kind] if isinstance(kind, TaskKind) else OutputKind.TEXT
    return InferenceTaskRequest(
        task_id="t1",
        task_kind=kind,
        desired_output=desired,
        provenance=make_provenance(),
        privacy_class=(PrivacyClass.PUBLIC,),
        inputs=inputs,
        frame_id=frame_id,
        turn_id=turn_id,
        extensions=extensions or {},
    )


# {
#   "責務": "試験用の共通項目を作る。判断の結果と同じ束縛の値を持つ",
#   "処理": ["固定の識別子と処理時間で共通項目を作る", "frameとturnを指定の値にする"],
#   "引数": {"frame_id": "フレームの識別子", "turn_id": "ターンの識別子"},
#   "戻り値": {"ResultMeta": "試験用の共通項目"}
# }
def make_meta(frame_id: str | None = None, turn_id: str | None = None) -> ResultMeta:
    return ResultMeta(
        result_id="r1",
        task_id="t1",
        provider_id="p1",
        latency_ms=1.5,
        confidence_calibrated=False,
        provenance=make_provenance(),
        frame_id=frame_id,
        turn_id=turn_id,
    )


# {
#   "責務": "試験用の判断の結果（#525の型）を作る",
#   "処理": ["固定の候補と確率で判断の結果を作る"],
#   "引数": {"selected": "選んだ候補"},
#   "戻り値": {"CandidateDecisionResult": "試験用の判断の結果"}
# }
def make_decision(selected: str = "a1") -> CandidateDecisionResult:
    return CandidateDecisionResult(
        request_id="t1",
        snapshot_id="f1",
        turn_id="turn1",
        provider_id="p1",
        selected_action_id=selected,
        confidence_calibrated=False,
        latency_ms=1.5,
        probability_by_action={"a1": 0.7, "a2": 0.3},
    )


# {
#   "責務": "出力の種類ごとに、試験用の正しい結果を1つ作る",
#   "処理": ["出力の種類で分岐して結果を作る"],
#   "引数": {"output": "期待する結果の型"},
#   "戻り値": {"InferenceResult": "試験用の結果"}
# }
def make_result(output: OutputKind):
    if output is OutputKind.CLASSIFICATION:
        return ClassificationResult(
            meta=make_meta(), labels=("button", "icon"), scores=(0.9, 0.1)
        )
    if output is OutputKind.DETECTION:
        return DetectionResult(
            meta=make_meta(),
            objects=(DetectedObject("button", (0.1, 0.1, 0.2, 0.2), 0.8),),
        )
    if output is OutputKind.SEGMENTATION:
        return SegmentationResult(
            meta=make_meta(),
            masks=(
                SegmentMask(
                    score=0.5,
                    class_label="x",
                    polygon=((0.1, 0.1), (0.2, 0.1), (0.2, 0.2)),
                ),
                SegmentMask(score=0.4, rle=(0, 3, 2)),
                SegmentMask(
                    score=0.3, mask_ref=ResourceRef("mask-1", "image/png", "a" * 64)
                ),
            ),
        )
    if output is OutputKind.EMBEDDING:
        return EmbeddingResult(
            meta=make_meta(),
            dimension=2,
            metric_hint=MetricHint.COSINE,
            inline_vector=(0.1, 0.2),
        )
    if output is OutputKind.TEXT:
        return TextResult(meta=make_meta(), text="ok", structured_fields={"k": [1, 2]})
    return DecisionResult(
        meta=make_meta(frame_id="f1", turn_id="turn1"), decision=make_decision()
    )


# {
#   "責務": "試験用にJSONの往復を行う（NaNを許さない厳格なJSON）",
#   "処理": ["NaNを拒否してJSON文字列にする", "JSONとして読み直す"],
#   "引数": {"data": "JSON用の辞書"},
#   "戻り値": {"dict": "読み直した辞書"}
# }
def json_roundtrip(data: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(data, allow_nan=False))


# {
#   "責務": "試験用の正しい領域（正規化座標）を作る",
#   "処理": ["固定の座標を返す"],
#   "引数": [],
#   "戻り値": {"tuple": "正規化座標"}
# }
def valid_bbox() -> tuple[float, float, float, float]:
    return (0.1, 0.1, 0.2, 0.2)


# {
#   "責務": "InferenceTask v2の要求・結果・束縛の試験をまとめる",
#   "フィールド": {"値": "unittest.TestCaseの試験メソッドと補助メソッド"}
# }
class InferenceTaskV2Test(unittest.TestCase):
    # {
    #   "責務": "コードの拒否理由が期待どおりかを確かめる",
    #   "処理": ["関数を実行し、DecisionContractErrorを期待する", "codeを比べる"],
    #   "引数": {"code": "期待する拒否コード", "call": "実行する関数"},
    #   "戻り値": []
    # }
    def assert_code(self, code: str, call) -> None:
        with self.assertRaises(DecisionContractError) as info:
            call()
        self.assertEqual(info.exception.code, code)

    # {
    #   "責務": "全標準kindが結果型の対応表に入っていることを確かめる（追加漏れを検出する）",
    #   "処理": ["対応表の鍵と列挙を比べる", "件数が17であることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_every_standard_kind_has_output_mapping(self) -> None:
        self.assertEqual(set(TASK_OUTPUT), set(TaskKind))
        self.assertEqual(len(TaskKind), 17)

    # {
    #   "責務": "全標準kindの要求がJSONの往復で同じ値に戻ることを確かめる",
    #   "処理": ["kindごとに要求を作る", "JSONへ往復させる", "再度読み込んで同じ辞書になるか比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_request_roundtrip_for_every_standard_kind(self) -> None:
        for kind in TaskKind:
            with self.subTest(kind=kind.value):
                request = make_request(kind)
                data = json_roundtrip(request.to_dict())
                restored = InferenceTaskRequest.from_dict(data)
                self.assertEqual(restored.to_dict(), request.to_dict())
                self.assertEqual(restored.task_kind, kind)

    # {
    #   "責務": "全結果の型がJSONの往復で同じ値に戻り、版の識別子を持つことを確かめる",
    #   "処理": ["型ごとに結果を作る", "JSONへ往復させて読み直す", "辞書が一致することを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_result_roundtrip_for_each_variant(self) -> None:
        for output in OutputKind:
            with self.subTest(output=output.value):
                result = make_result(output)
                data = json_roundtrip(result_to_dict(result))
                self.assertEqual(data["schema"], "inference_result/v2")
                self.assertEqual(data["schema_version"], 2)
                restored = result_from_dict(data)
                self.assertEqual(result_to_dict(restored), result_to_dict(result))

    # {
    #   "責務": "期待する結果と結果の型が一致しない時に拒否されることを確かめる",
    #   "処理": ["テキストの要求を作る", "分類の結果を検査する", "不一致の拒否コードを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_result_type_must_match_desired_output(self) -> None:
        request = make_request(TaskKind.TEXT_CLASSIFY)
        self.assert_code(
            "invalid_value",
            lambda: validate_result_v2(request, make_result(OutputKind.TEXT)),
        )

    # {
    #   "責務": "標準kindと結果型の不一致を要求の作成時に拒否することを確かめる",
    #   "処理": ["OBJECT_DETECTに文字列の結果型を指定する", "拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_task_kind_output_mismatch_is_rejected(self) -> None:
        self.assert_code(
            "invalid_value",
            lambda: make_request(TaskKind.OBJECT_DETECT, desired=OutputKind.TEXT),
        )

    # {
    #   "責務": "拡張kindと拡張の鍵を受け付け、roundtripで保持することを確かめる",
    #   "処理": ["ext形式のkindと拡張を入れて要求を作る", "JSONへ往復させる", "拡張が残っていることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_extension_kind_and_keys_are_kept(self) -> None:
        request = make_request(
            "ext:acme.custom_task", extensions={"acme.flag": 1, "acme.note": "x"}
        )
        data = json_roundtrip(request.to_dict())
        restored = InferenceTaskRequest.from_dict(data)
        self.assertEqual(restored.task_kind, "ext:acme.custom_task")
        self.assertEqual(restored.extensions, {"acme.flag": 1, "acme.note": "x"})

    # {
    #   "責務": "拡張kindの形式違いと未知の標準kindを拒否することを確かめる",
    #   "処理": ["形式違いの文字列を試す", "未知の値を試す", "拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_malformed_or_unknown_kind_is_rejected(self) -> None:
        for kind in ("acme.custom", "ext:Acme.custom", "ext:acme", "NOT_A_KIND", 7):
            with self.subTest(kind=kind):
                self.assert_code(
                    "invalid_value",
                    lambda kind=kind: make_request(kind, desired=OutputKind.TEXT),
                )

    # {
    #   "責務": "版の欠落・別の版・トップレベルの未知の項目を拒否することを確かめる",
    #   "処理": ["正しい辞書を作る", "版や項目を壊して読み込む", "拒否コードを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_version_and_unknown_top_level_are_rejected(self) -> None:
        base = make_request().to_dict()
        wrong_version = dict(base, schema_version=1)
        self.assert_code(
            "unsupported_version", lambda: InferenceTaskRequest.from_dict(wrong_version)
        )
        wrong_schema = dict(base, schema="inference_task/v1")
        self.assert_code(
            "unsupported_version", lambda: InferenceTaskRequest.from_dict(wrong_schema)
        )
        unknown = dict(base, vendor_payload={"x": 1})
        self.assert_code(
            "unknown_field", lambda: InferenceTaskRequest.from_dict(unknown)
        )
        missing = {key: value for key, value in base.items() if key != "task_id"}
        self.assert_code(
            "invalid_value", lambda: InferenceTaskRequest.from_dict(missing)
        )
        result = json_roundtrip(result_to_dict(make_result(OutputKind.TEXT)))
        result["schema_version"] = 3
        self.assert_code("unsupported_version", lambda: result_from_dict(result))

    # {
    #   "責務": "数値の不正（NaN・無限大・真偽値・範囲外）を拒否することを確かめる",
    #   "処理": ["期限・確率・領域・確信度・処理時間それぞれに不正値を入れる", "拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_numbers_are_rejected(self) -> None:
        self.assert_code(
            "limit_exceeded",
            lambda: InferenceTaskRequest(
                task_id="t1",
                task_kind=TaskKind.PLAN,
                desired_output=OutputKind.TEXT,
                provenance=make_provenance(),
                privacy_class=(PrivacyClass.PUBLIC,),
                deadline_ms=0,
            ),
        )
        self.assert_code(
            "limit_exceeded",
            lambda: InferenceTaskRequest(
                task_id="t1",
                task_kind=TaskKind.PLAN,
                desired_output=OutputKind.TEXT,
                provenance=make_provenance(),
                privacy_class=(PrivacyClass.PUBLIC,),
                deadline_ms=60001,
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: InferenceTaskRequest(
                task_id="t1",
                task_kind=TaskKind.PLAN,
                desired_output=OutputKind.TEXT,
                provenance=make_provenance(),
                privacy_class=(PrivacyClass.PUBLIC,),
                deadline_ms=True,
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: make_request(
                TaskKind.TEXT_EXTRACT,
                extra_inputs=(InputItem(InputKind.STRUCTURED, {"x": float("nan")}),),
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: make_request(
                TaskKind.TEXT_EXTRACT, extensions={"acme.x": float("inf")}
            ),
        )
        self.assert_code("invalid_value", lambda: make_meta_with(latency_ms=True))
        self.assert_code("limit_exceeded", lambda: make_meta_with(confidence=1.5))
        self.assert_code(
            "invalid_value", lambda: make_meta_with(confidence=float("nan"))
        )
        self.assert_code(
            "invalid_value",
            lambda: ClassificationResult(
                meta=make_meta(), labels=("a",), scores=(float("nan"),)
            ),
        )
        self.assert_code(
            "invalid_value", lambda: DetectedObject("a", (0.5, 0.1, 0.2, 0.2), 0.5)
        )
        self.assert_code(
            "limit_exceeded", lambda: DetectedObject("a", valid_bbox(), 1.2)
        )
        self.assert_code(
            "limit_exceeded", lambda: DetectedObject("a", (-0.1, 0.1, 0.2, 0.2), 0.5)
        )
        self.assert_code(
            "limit_exceeded", lambda: DetectedObject("a", (0.1, 0.1, 1.2, 0.2), 0.5)
        )
        self.assert_code(
            "invalid_value",
            lambda: make_request(
                TaskKind.TEXT_EXTRACT,
                extra_inputs=(InputItem(InputKind.ROI_REF, (0.5, 0.1, 0.2, 0.2)),),
            ),
        )

    # {
    #   "責務": "上限（入力・候補・文字数・構造化データ・点列・RLE・次元・件数）の境界を確かめる",
    #   "処理": ["各上限の1つ超えを作る", "拒否されることを確かめる", "上限ちょうどは通ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_limits_are_enforced(self) -> None:
        too_many_inputs = tuple(
            InputItem(InputKind.INLINE_TEXT, "x") for _ in range(MAX_INPUTS + 1)
        )
        self.assert_code(
            "limit_exceeded",
            lambda: make_request(TaskKind.TEXT_EXTRACT, extra_inputs=too_many_inputs),
        )
        exact_inputs = tuple(
            InputItem(InputKind.INLINE_TEXT, "x") for _ in range(MAX_INPUTS - 1)
        )
        make_request(TaskKind.TEXT_EXTRACT, extra_inputs=exact_inputs)
        candidates = tuple(f"c{i}" for i in range(257))
        self.assert_code(
            "limit_exceeded", lambda: InputItem(InputKind.CANDIDATE_SET, candidates)
        )
        self.assert_code(
            "invalid_value", lambda: InputItem(InputKind.CLASS_SET, ("a", "a"))
        )
        self.assert_code(
            "limit_exceeded", lambda: InputItem(InputKind.INLINE_TEXT, "x" * 8001)
        )
        big = {"blob": "x" * (MAX_STRUCTURED_BYTES + 1)}
        self.assert_code("limit_exceeded", lambda: InputItem(InputKind.STRUCTURED, big))
        self.assert_code(
            "limit_exceeded",
            lambda: SegmentMask(score=0.5, polygon=((0.1, 0.1), (0.2, 0.2))),
        )
        self.assert_code(
            "limit_exceeded", lambda: SegmentMask(score=0.5, rle=tuple([1] * 65537))
        )
        self.assert_code(
            "invalid_value",
            lambda: EmbeddingResult(
                meta=make_meta(),
                dimension=3,
                metric_hint=MetricHint.L2,
                inline_vector=(0.1, 0.2),
            ),
        )
        self.assert_code(
            "limit_exceeded",
            lambda: EmbeddingResult(
                meta=make_meta(),
                dimension=8193,
                metric_hint=MetricHint.L2,
                inline_vector=tuple([0.0] * 8193),
            ),
        )
        self.assert_code(
            "limit_exceeded",
            lambda: make_meta_with(warnings=tuple("w" for _ in range(9))),
        )
        self.assert_code(
            "limit_exceeded",
            lambda: make_meta_with(extensions={f"acme.k{i}": 1 for i in range(9)}),
        )
        self.assert_code(
            "limit_exceeded", lambda: TextResult(meta=make_meta(), text="x" * 8001)
        )

    # {
    #   "責務": "マスクの形と埋め込みのベクトルが排他であることを確かめる（0個・2個は拒否）",
    #   "処理": ["形を0個と2個にして拒否を確かめる", "ベクトルを0個と2個にして拒否を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_geometry_and_vector_are_exclusive(self) -> None:
        self.assert_code("invalid_value", lambda: SegmentMask(score=0.5))
        self.assert_code(
            "invalid_value",
            lambda: SegmentMask(
                score=0.5, rle=(1,), polygon=((0.1, 0.1), (0.2, 0.2), (0.3, 0.1))
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: EmbeddingResult(
                meta=make_meta(), dimension=1, metric_hint=MetricHint.NONE
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: EmbeddingResult(
                meta=make_meta(),
                dimension=1,
                metric_hint=MetricHint.NONE,
                inline_vector=(0.1,),
                vector_ref=ResourceRef("v1", "application/x"),
            ),
        )

    # {
    #   "責務": "判断の要求に候補集合と束縛（frame・turn）が必要なことを確かめる",
    #   "処理": ["候補集合を外した判断の要求を作る", "frameを外した判断の要求を作る", "拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_decision_request_needs_candidates_and_binding(self) -> None:
        self.assert_code(
            "invalid_value",
            lambda: InferenceTaskRequest(
                task_id="t1",
                task_kind=TaskKind.CANDIDATE_DECISION,
                desired_output=OutputKind.DECISION,
                provenance=make_provenance(),
                privacy_class=(PrivacyClass.PUBLIC,),
                frame_id="f1",
                turn_id="turn1",
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: InferenceTaskRequest(
                task_id="t1",
                task_kind=TaskKind.CANDIDATE_DECISION,
                desired_output=OutputKind.DECISION,
                provenance=make_provenance(),
                privacy_class=(PrivacyClass.PUBLIC,),
                inputs=(InputItem(InputKind.CANDIDATE_SET, ("a1",)),),
                turn_id="turn1",
            ),
        )

    # {
    #   "責務": "判断の結果が候補集合の外の選択・確率を含むと拒否されることを確かめる",
    #   "処理": ["候補外を選んだ結果を作る", "候補外の確率を含む結果を作る", "拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_decision_must_stay_within_candidates(self) -> None:
        request = make_request(TaskKind.CANDIDATE_DECISION)
        outside = DecisionResult(
            meta=make_meta("f1", "turn1"), decision=make_decision("zz")
        )
        self.assert_code("invalid_value", lambda: validate_result_v2(request, outside))
        bad_probability = CandidateDecisionResult(
            request_id="t1",
            snapshot_id="f1",
            turn_id="turn1",
            provider_id="p1",
            selected_action_id="a1",
            confidence_calibrated=False,
            latency_ms=1.5,
            probability_by_action={"a1": 0.5, "zz": 0.5},
        )
        self.assert_code(
            "invalid_value",
            lambda: validate_result_v2(
                request,
                DecisionResult(meta=make_meta("f1", "turn1"), decision=bad_probability),
            ),
        )

    # {
    #   "責務": "分類・検出・マスクのラベルがclass集合の外だと拒否されることを確かめる",
    #   "処理": ["class集合を入れた要求を作る", "集合の外のラベルを含む結果を検査する", "拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_labels_must_stay_within_class_set(self) -> None:
        request = make_request(
            TaskKind.IMAGE_CLASSIFY,
            extra_inputs=(InputItem(InputKind.CLASS_SET, ("button", "icon")),),
        )
        bad = ClassificationResult(meta=make_meta(), labels=("enemy",), scores=(0.9,))
        self.assert_code("invalid_value", lambda: validate_result_v2(request, bad))
        good = ClassificationResult(meta=make_meta(), labels=("icon",), scores=(0.9,))
        validate_result_v2(request, good)

    # {
    #   "責務": "結果のtask_id・frame・turnが要求と一致しない時に拒否されることを確かめる",
    #   "処理": ["判断の要求を作る", "task_idの違う結果・frameの違う結果・turnの違う結果を検査する", "拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_binding_mismatch_is_rejected(self) -> None:
        request = make_request(TaskKind.CANDIDATE_DECISION)
        other_task = DecisionResult(
            meta=ResultMeta(
                result_id="r1",
                task_id="t2",
                provider_id="p1",
                latency_ms=1.5,
                confidence_calibrated=False,
                provenance=make_provenance(),
                frame_id="f1",
                turn_id="turn1",
            ),
            decision=CandidateDecisionResult(
                request_id="t2",
                snapshot_id="f1",
                turn_id="turn1",
                provider_id="p1",
                selected_action_id="a1",
                confidence_calibrated=False,
                latency_ms=1.5,
            ),
        )
        self.assert_code(
            "invalid_value", lambda: validate_result_v2(request, other_task)
        )
        # 結果の束縛（frame・turn）は判断の結果の生成時に、包んだ結果と一致させる
        self.assert_code(
            "invalid_value",
            lambda: DecisionResult(
                meta=make_meta("f9", "turn1"), decision=make_decision()
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: DecisionResult(
                meta=make_meta("f1", "turn9"), decision=make_decision()
            ),
        )
        # 要求の束縛の違い（frame）は検査で拒否する
        request_other_frame = InferenceTaskRequest(
            task_id="t1",
            task_kind=TaskKind.CANDIDATE_DECISION,
            desired_output=OutputKind.DECISION,
            provenance=make_provenance(),
            privacy_class=(PrivacyClass.PUBLIC,),
            inputs=(InputItem(InputKind.CANDIDATE_SET, ("a1", "a2")),),
            frame_id="f9",
            turn_id="turn1",
        )
        self.assert_code(
            "invalid_value",
            lambda: validate_result_v2(
                request_other_frame, make_result(OutputKind.DECISION)
            ),
        )

    # {
    #   "責務": "判断の結果を包む時に、共通項目と#525の結果の値が食い違うと拒否されることを確かめる",
    #   "処理": ["Providerの違う共通項目を作る", "包む時に拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_decision_wrapper_keeps_values_consistent(self) -> None:
        mismatched = ResultMeta(
            result_id="r1",
            task_id="t1",
            provider_id="other",
            latency_ms=1.5,
            confidence_calibrated=False,
            provenance=make_provenance(),
            frame_id="f1",
            turn_id="turn1",
        )
        self.assert_code(
            "invalid_value",
            lambda: DecisionResult(meta=mismatched, decision=make_decision()),
        )

    # {
    #   "責務": "Vision・テキスト・埋め込みの結果にActionへ進む経路が無いことを確かめる",
    #   "処理": ["判断以外の結果型に取り出し口が無いか確かめる", "判断の結果だけが#525の結果を返すか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_non_decision_results_have_no_action_path(self) -> None:
        for cls in (
            ClassificationResult,
            DetectionResult,
            SegmentationResult,
            EmbeddingResult,
            TextResult,
        ):
            with self.subTest(cls=cls.__name__):
                self.assertFalse(hasattr(cls, "as_candidate_result"))
                self.assertFalse(hasattr(cls, "to_action_decision"))
        decision = make_result(OutputKind.DECISION)
        self.assertIsInstance(decision.as_candidate_result(), CandidateDecisionResult)

    # {
    #   "責務": "参照型の形式（sha256の桁・未知の項目）と優先度・扱い区分の不正を拒否することを確かめる",
    #   "処理": ["sha256を不正な値にして拒否を確かめる", "未知の項目を含む参照を拒否する", "空の扱い区分と不正な優先度を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_reference_and_enum_fields_are_checked(self) -> None:
        self.assert_code("invalid_value", lambda: ResourceRef("r", "image/png", "ABC"))
        self.assert_code(
            "unknown_field",
            lambda: ResourceRef.from_dict(
                {"resource_id": "r", "media_type": "image/png", "extra": 1}
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: InferenceTaskRequest(
                task_id="t1",
                task_kind=TaskKind.PLAN,
                desired_output=OutputKind.TEXT,
                provenance=make_provenance(),
                privacy_class=(),
            ),
        )
        self.assert_code(
            "invalid_value",
            lambda: InferenceTaskRequest(
                task_id="t1",
                task_kind=TaskKind.PLAN,
                desired_output=OutputKind.TEXT,
                provenance=make_provenance(),
                privacy_class=(PrivacyClass.PUBLIC,),
                priority="top",
            ),
        )
        self.assertEqual(Priority.URGENT.value, "urgent")

    # {
    #   "責務": "JSON互換でない値（NaN）を結果のペイロードで拒否することを確かめる",
    #   "処理": ["NaNを含む結果の辞書を作る", "読み込みが拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_nan_in_result_payload_is_rejected(self) -> None:
        data = result_to_dict(make_result(OutputKind.TEXT))
        data["payload"]["structured_fields"] = {"x": float("nan")}
        self.assert_code("invalid_value", lambda: result_from_dict(data))

    # {
    #   "責務": "要求のschemaが定数と一致し、v1の型を含まないことを確かめる",
    #   "処理": ["schema定数を確かめる", "要求の辞書に版の値が入ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_request_schema_constant_is_written(self) -> None:
        data = make_request().to_dict()
        self.assertEqual(data["schema"], SCHEMA_TASK)
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(data["provenance"]["requester"], "tester")


# {
#   "責務": "共通項目を試験用の値で作り、上書きする項目を指定する（不正値の試験に使う）",
#   "処理": ["固定の値で共通項目の辞書を作る", "指定の項目で上書きして作る"],
#   "引数": {"overrides": "上書きする項目"},
#   "戻り値": {"ResultMeta": "試験用の共通項目"}
# }
def make_meta_with(**overrides: Any) -> ResultMeta:
    values: dict[str, Any] = {
        "result_id": "r1",
        "task_id": "t1",
        "provider_id": "p1",
        "latency_ms": 1.5,
        "confidence_calibrated": False,
        "provenance": make_provenance(),
    }
    values.update(overrides)
    return ResultMeta(**values)


class ImmutabilityAndStrictNullTest(unittest.TestCase):
    # {
    #   "責務": "拡張の不変化、非結果型の拒否、循環参照の拒否、任意項目の null 拒否を確かめる",
    #   "処理": ["保持された拡張を変更できないことを確かめる", "結果の型でない値を拒否することを確かめる", "循環参照を拒否することを確かめる", "null の任意項目を拒否することを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }

    def test_extensions_cannot_be_changed_after_validation(self) -> None:
        source: dict[str, Any] = {"acme.flag": 1, "acme.list": [1, 2]}
        meta = make_meta_with(extensions=source)
        request = make_request(extensions=source)
        source["acme.flag"] = 99
        with self.assertRaises(TypeError):
            meta.extensions["acme.flag"] = 2  # type: ignore[index]
        with self.assertRaises(TypeError):
            request.extensions["acme.new"] = 2  # type: ignore[index]
        self.assertEqual(meta.extensions["acme.flag"], 1)
        self.assertEqual(request.extensions["acme.flag"], 1)
        dumped = meta.to_dict()["extensions"]
        dumped["acme.flag"] = 5
        self.assertEqual(meta.extensions["acme.flag"], 1)
        self.assertEqual(meta.to_dict()["extensions"]["acme.list"], [1, 2])

    def test_validate_rejects_a_value_that_is_not_a_result(self) -> None:
        with self.assertRaises(DecisionContractError):
            validate_result_v2(make_request(), object())  # type: ignore[arg-type]

    def test_cyclic_json_value_is_rejected_as_contract_error(self) -> None:
        cyclic: dict[str, Any] = {}
        cyclic["self"] = cyclic
        with self.assertRaises(DecisionContractError):
            make_meta_with(extensions={"acme.x": cyclic})
        with self.assertRaises(DecisionContractError):
            make_request(extensions={"acme.x": cyclic})

    def test_explicit_null_optional_fields_are_rejected(self) -> None:
        with self.assertRaises(DecisionContractError):
            ResourceRef.from_dict(
                {"resource_id": "a", "media_type": "b", "sha256": None}
            )
        with self.assertRaises(DecisionContractError):
            Provenance.from_dict({"requester": "a", "source": None})
        with self.assertRaises(DecisionContractError):
            Provenance.from_dict({"requester": "a", "parent_task_id": None})
        data = result_to_dict(make_result(OutputKind.CLASSIFICATION))
        data["meta"]["model_id"] = None
        with self.assertRaises(DecisionContractError):
            result_from_dict(json_roundtrip(data))
        request = make_request().to_dict()
        request["deadline_ms"] = None
        with self.assertRaises(DecisionContractError):
            InferenceTaskRequest.from_dict(json_roundtrip(request))


if __name__ == "__main__":
    unittest.main()
