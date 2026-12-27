import tempfile
import unittest
from pathlib import Path

from ai_game_player.bright_region_detector import BrightRegionDetector
from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_recognition import (
    DetectorProviderAdapter,
    KnownUiDetector,
    UiAdmissionContext,
    UiDetectionImpactEvaluator,
    UiDetectionPipeline,
    UiProviderConfig,
    UiRecognitionMemory,
    UiTransferEvaluator,
)


class FakeProvider:
    def __init__(self, name, elements=None, error=None):
        self.name = name
        self.elements = list(elements or [])
        self.error = error
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        if self.error:
            raise RuntimeError(self.error)
        return list(self.elements)


def make_frame(width=20, height=12, bbox=(4, 3, 8, 4), value=255):
    pixels = bytearray(width * height * 4)
    left, top, region_width, region_height = bbox
    for y in range(top, top + region_height):
        for x in range(left, left + region_width):
            offset = (y * width + x) * 4
            pixels[offset : offset + 4] = bytes((value, value, value, 255))
    return ScreenFrame(width, height, bytes(pixels))


class UiRecognitionTest(unittest.TestCase):
    def test_initial_game_uses_generic_provider(self):
        provider = DetectorProviderAdapter("bright", BrightRegionDetector(min_pixels=9))
        pipeline = UiDetectionPipeline([UiProviderConfig(provider, generic=True)])
        batch = pipeline.detect_batch(make_frame())
        self.assertTrue(batch.generic_used)
        self.assertEqual(len(batch.elements), 1)
        self.assertEqual(batch.elements[0].bbox, (4, 3, 8, 4))
        self.assertIn("bright_region", batch.elements[0].source)

    def test_multiple_detectors_fuse_source_and_confidence(self):
        first = FakeProvider(
            "shape",
            [DetectedElement("a", "button", (4, 3, 8, 4), "shape", 0.7, "START")],
        )
        second = FakeProvider(
            "edge",
            [DetectedElement("b", "button", (4, 3, 8, 4), "edge", 0.6, " start ")],
        )
        pipeline = UiDetectionPipeline(
            [UiProviderConfig(first), UiProviderConfig(second)]
        )
        batch = pipeline.detect_batch(make_frame())
        self.assertEqual(len(batch.elements), 1)
        self.assertGreater(batch.elements[0].confidence, 0.7)
        self.assertIn("shape", batch.elements[0].source)
        self.assertIn("edge", batch.elements[0].source)

    def test_provider_failure_is_isolated(self):
        broken = FakeProvider("broken", error="model load failed")
        healthy = FakeProvider(
            "healthy", [DetectedElement("ok", "button", (4, 3, 8, 4), "healthy", 0.8)]
        )
        batch = UiDetectionPipeline(
            [UiProviderConfig(broken), UiProviderConfig(healthy)]
        ).detect_batch(make_frame())
        self.assertEqual(len(batch.elements), 1)
        status = next(value for value in batch.statuses if value.provider == "broken")
        self.assertEqual(status.state, "error")
        self.assertIn("model load failed", status.error)

    def test_memory_keeps_visual_interaction_transition_and_negative_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            element = DetectedElement(
                "start", "button", (4, 3, 8, 4), "generic", 0.95, "START"
            )
            positive = memory.record(
                "game-a",
                frame,
                element,
                interaction_id="click",
                transition_id="menu->play",
            )
            negative = memory.record(
                "game-a",
                frame,
                element,
                sample_kind="hard_negative",
                interaction_id="ignore",
                transition_id="none",
            )
            loaded = memory.samples("game-a")
            self.assertEqual(len(loaded), 2)
            self.assertEqual(positive.visual_id, negative.visual_id)
            self.assertEqual(positive.interaction_id, "click")
            self.assertEqual(positive.transition_id, "menu->play")
            self.assertEqual(negative.sample_kind, "hard_negative")

    def test_known_ui_skips_generic_detector_only_when_explained(self):
        # 旧仕様（既知要素が1件あれば省略）はIssue #499の欠陥だったため、説明済みの文脈を渡した時だけ省略する形に変えた。
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            element = DetectedElement(
                "start", "button", (4, 3, 8, 4), "generic", 0.95, "START"
            )
            memory.record("game-a", frame, element)
            known = KnownUiDetector(memory, "game-a")
            generic = FakeProvider("heavy", [element])
            pipeline = UiDetectionPipeline(
                [
                    UiProviderConfig(known, generic=False),
                    UiProviderConfig(generic, generic=True),
                ],
                known_threshold=0.8,
            )
            context = UiAdmissionContext(
                "s1", "s1", ((4, 3, 8, 4),), pipeline.fingerprint(frame)
            )
            batch = pipeline.detect_batch(frame, context=context)
            self.assertFalse(batch.generic_used)
            self.assertEqual(batch.admission_reason, "explained")
            self.assertEqual(generic.calls, 0)
            self.assertEqual(len(batch.elements), 1)
            self.assertEqual(batch.elements[0].text, "START")

    def test_unknown_ui_falls_back_to_generic_detector(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            known = KnownUiDetector(memory, "game-a")
            element = DetectedElement(
                "start", "button", (4, 3, 8, 4), "generic", 0.9, "START"
            )
            generic = FakeProvider("heavy", [element])
            batch = UiDetectionPipeline(
                [
                    UiProviderConfig(known, generic=False),
                    UiProviderConfig(generic, generic=True),
                ]
            ).detect_batch(make_frame())
            self.assertTrue(batch.generic_used)
            self.assertEqual(generic.calls, 1)
            self.assertEqual(len(batch.elements), 1)

    def test_cross_game_prototype_requires_multiple_games(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            first = DetectedElement(
                "a", "button", (4, 3, 8, 4), "generic", 0.9, "START"
            )
            second = DetectedElement(
                "b", "button", (4, 3, 8, 4), "generic", 0.8, "NEXT"
            )
            # 同じ輝度でも、操作結果（transition）が揃わなければ昇格しない（Issue #501）
            memory.record(
                "game-a",
                frame,
                first,
                interaction_id="click",
                transition_id="menu->play",
            )
            self.assertEqual(memory.promote_cross_game(), [])
            memory.record(
                "game-b",
                frame,
                second,
                interaction_id="click",
                transition_id="menu->play",
            )
            prototypes = memory.promote_cross_game()
            self.assertEqual(len(prototypes), 1)
            self.assertEqual(prototypes[0].source_games, ("game-a", "game-b"))
            transferred = memory.detect_prototypes(frame)
            self.assertEqual(len(transferred), 1)
            self.assertEqual(transferred[0].source, "ui_cross_game_prototype")

    def test_cross_game_transfer_metrics_measure_miss_and_false_positive(self):
        reference = [
            DetectedElement("a", "button", (0, 0, 10, 10), "reference", 1.0),
            DetectedElement("b", "button", (20, 0, 10, 10), "reference", 1.0),
        ]
        detected = [
            DetectedElement("x", "button", (0, 0, 10, 10), "prototype", 0.9),
            DetectedElement("y", "button", (40, 0, 10, 10), "prototype", 0.9),
        ]
        metrics = UiTransferEvaluator().evaluate(reference, detected)
        self.assertEqual(metrics.true_positive, 1)
        self.assertEqual(metrics.false_positive, 1)
        self.assertEqual(metrics.missed, 1)
        self.assertEqual(metrics.precision, 0.5)
        self.assertEqual(metrics.recall, 0.5)

    def test_detection_impact_separates_recall_from_wrong_operation(self):
        reference = [DetectedElement("a", "button", (0, 0, 10, 10), "reference", 1.0)]
        impact = UiDetectionImpactEvaluator().assess(
            reference, [], "start", "quit", "quit"
        )
        self.assertEqual(impact.recall, 0.0)
        self.assertTrue(impact.decision_error)
        self.assertTrue(impact.execution_error)


# {
#   "責務": "指定した矩形を白で塗ったテスト用の画面を作る。",
#   "処理": [
#     "画素配列を作る",
#     "矩形の画素を白にする"
#   ],
#   "引数": {
#     "rects": "(x, y, 幅, 高さ)の列",
#     "width": "画面の幅",
#     "height": "画面の高さ"
#   },
#   "戻り値": {
#     "ScreenFrame": "テスト用の画面"
#   }
# }
def make_frame_with(rects, width=20, height=12):
    pixels = bytearray(width * height * 4)
    for left, top, region_width, region_height in rects:
        for y in range(top, top + region_height):
            for x in range(left, left + region_width):
                offset = (y * width + x) * 4
                pixels[offset : offset + 4] = bytes((255, 255, 255, 255))
    return ScreenFrame(width, height, bytes(pixels))


# {
#   "責務": "UiAdmissionTest の判定条件（説明済み・画面変化・低信頼・providerのerror）を検証する。",
#   "フィールド": {
#     "KNOWN": "既知要素のbbox"
#   }
# }
class UiAdmissionTest(unittest.TestCase):
    KNOWN = (4, 3, 8, 4)

    # {
    #   "責務": "テスト用に軽量providerと汎用providerを組んだパイプラインを作る。",
    #   "処理": [
    #     "既知providerと汎用providerを設定する",
    #     "パイプラインを返す"
    #   ],
    #   "引数": {
    #     "known_elements": "軽量providerが返す要素",
    #     "generic_elements": "汎用providerが返す要素",
    #     "broken": "軽量providerを失敗させるか"
    #   },
    #   "戻り値": {
    #     "tuple": "(パイプライン, 汎用provider)"
    #   }
    # }
    def _pipeline(self, known_elements, generic_elements, broken=False):
        known = FakeProvider(
            "known", known_elements, error="model load failed" if broken else None
        )
        generic = FakeProvider("heavy", generic_elements)
        pipeline = UiDetectionPipeline(
            [
                UiProviderConfig(known, generic=False),
                UiProviderConfig(generic, generic=True),
            ],
            known_threshold=0.8,
        )
        return pipeline, generic

    # {
    #   "責務": "テスト用の既知ボタン要素を作る。",
    #   "処理": [
    #     "指定bboxと信頼度でDetectedElementを作る"
    #   ],
    #   "引数": {
    #     "bbox": "bbox",
    #     "confidence": "信頼度"
    #   },
    #   "戻り値": {
    #     "list[DetectedElement]": "既知要素を1件含む列"
    #   }
    # }
    def _known(self, bbox=KNOWN, confidence=0.95):
        return [DetectedElement("k", "button", bbox, "known", confidence, "START")]

    def test_mixed_known_and_unknown_dialog_calls_generic(self):
        reference = make_frame_with([self.KNOWN])
        current = make_frame_with([self.KNOWN, (12, 6, 6, 5)])
        new_dialog = DetectedElement(
            "n", "button", (12, 6, 6, 5), "generic", 0.9, "NEW"
        )
        pipeline, generic = self._pipeline(self._known(), [new_dialog])
        context = UiAdmissionContext(
            "s1", "s1", (self.KNOWN,), pipeline.fingerprint(reference)
        )
        batch = pipeline.detect_batch(current, context=context)
        self.assertTrue(batch.generic_used)
        self.assertEqual(batch.admission_reason, "outside_change")
        self.assertEqual(generic.calls, 1)
        self.assertIn("NEW", [element.text for element in batch.elements])
        self.assertIsNotNone(batch.fingerprint)

    def test_overlay_outside_known_region_calls_generic(self):
        reference = make_frame_with([self.KNOWN])
        overlay = make_frame_with([self.KNOWN, (0, 0, 20, 12)])
        pipeline, generic = self._pipeline(self._known(), [])
        context = UiAdmissionContext(
            "s1", "s1", (self.KNOWN,), pipeline.fingerprint(reference)
        )
        batch = pipeline.detect_batch(overlay, context=context)
        self.assertEqual(batch.admission_reason, "outside_change")
        self.assertEqual(generic.calls, 1)

    def test_scene_change_calls_generic_even_when_explained(self):
        frame = make_frame_with([self.KNOWN])
        pipeline, generic = self._pipeline(self._known(), [])
        context = UiAdmissionContext(
            "s2", "s1", (self.KNOWN,), pipeline.fingerprint(frame)
        )
        batch = pipeline.detect_batch(frame, context=context)
        self.assertEqual(batch.admission_reason, "epoch_changed")
        self.assertEqual(generic.calls, 1)

    def test_false_high_confidence_element_does_not_explain_required_roi(self):
        frame = make_frame_with([self.KNOWN])
        pipeline, generic = self._pipeline(self._known(bbox=(0, 0, 2, 2)), [])
        context = UiAdmissionContext(
            "s1", "s1", (self.KNOWN,), pipeline.fingerprint(frame)
        )
        batch = pipeline.detect_batch(frame, context=context)
        self.assertEqual(batch.admission_reason, "unexplained_roi")
        self.assertEqual(generic.calls, 1)

    def test_low_confidence_element_does_not_explain_required_roi(self):
        frame = make_frame_with([self.KNOWN])
        pipeline, generic = self._pipeline(self._known(confidence=0.5), [])
        context = UiAdmissionContext(
            "s1", "s1", (self.KNOWN,), pipeline.fingerprint(frame)
        )
        batch = pipeline.detect_batch(frame, context=context)
        self.assertEqual(batch.admission_reason, "unexplained_roi")
        self.assertEqual(generic.calls, 1)

    def test_provider_error_never_skips_generic(self):
        frame = make_frame_with([self.KNOWN])
        pipeline, generic = self._pipeline(self._known(), [], broken=True)
        context = UiAdmissionContext(
            "s1", "s1", (self.KNOWN,), pipeline.fingerprint(frame)
        )
        batch = pipeline.detect_batch(frame, context=context)
        self.assertEqual(batch.admission_reason, "provider_error")
        self.assertEqual(generic.calls, 1)
        status = next(value for value in batch.statuses if value.provider == "known")
        self.assertEqual(status.state, "error")

    def test_no_context_calls_generic(self):
        frame = make_frame_with([self.KNOWN])
        pipeline, generic = self._pipeline(self._known(), [])
        batch = pipeline.detect_batch(frame)
        self.assertEqual(batch.admission_reason, "no_context")
        self.assertTrue(batch.generic_used)
        self.assertEqual(generic.calls, 1)

    def test_missing_reference_calls_generic(self):
        frame = make_frame_with([self.KNOWN])
        pipeline, generic = self._pipeline(self._known(), [])
        context = UiAdmissionContext("s1", "s1", (self.KNOWN,), None)
        batch = pipeline.detect_batch(frame, context=context)
        self.assertEqual(batch.admission_reason, "no_reference")
        self.assertEqual(generic.calls, 1)

    def test_fingerprint_length_mismatch_counts_as_change(self):
        frame = make_frame_with([self.KNOWN])
        pipeline, generic = self._pipeline(self._known(), [])
        context = UiAdmissionContext("s1", "s1", (self.KNOWN,), "00")
        batch = pipeline.detect_batch(frame, context=context)
        self.assertEqual(batch.admission_reason, "outside_change")
        self.assertEqual(generic.calls, 1)

    def test_change_inside_explained_region_calls_generic(self):
        # 既知要素のbboxが画面の大部分を覆い、その内側だけに新しいUIが出た場合
        reference = make_frame_with([self.KNOWN])
        current = make_frame_with([(4, 3, 8, 2)])
        pipeline, generic = self._pipeline(self._known(), [])
        context = UiAdmissionContext(
            "s1", "s1", (self.KNOWN,), pipeline.fingerprint(reference)
        )
        batch = pipeline.detect_batch(current, context=context)
        self.assertEqual(batch.admission_reason, "outside_change")
        self.assertEqual(generic.calls, 1)

    def test_failed_generic_detection_returns_no_fingerprint(self):
        # 汎用providerが失敗したら指紋を返さず、次回に「実行済み」と誤判定させない
        frame = make_frame_with([self.KNOWN])
        generic = FakeProvider("heavy", error="model load failed")
        pipeline = UiDetectionPipeline(
            [
                UiProviderConfig(
                    FakeProvider("known", self._known(confidence=0.5)), generic=False
                ),
                UiProviderConfig(generic, generic=True),
            ],
            known_threshold=0.8,
        )
        context = UiAdmissionContext(
            "s1", "s1", (self.KNOWN,), pipeline.fingerprint(frame)
        )
        batch = pipeline.detect_batch(frame, context=context)
        self.assertEqual(batch.admission_reason, "unexplained_roi")
        self.assertEqual(generic.calls, 1)
        self.assertIsNone(batch.fingerprint)
        retry = UiAdmissionContext("s1", "s1", (self.KNOWN,), batch.fingerprint)
        next_batch = pipeline.detect_batch(frame, context=retry)
        self.assertEqual(next_batch.admission_reason, "no_reference")
        self.assertEqual(generic.calls, 2)


if __name__ == "__main__":
    unittest.main()
