import unittest

from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.ocr_provider import (
    OcrDecisionImpactEvaluator,
    OcrFusionPipeline,
    OcrProviderConfig,
    OcrResult,
    OcrRoiRequirement,
    RecognizerOcrProvider,
)
from ai_game_player.screen_capture import ScreenFrame


class FakeProvider:
    def __init__(self, name, model, results=None, preprocessing="default", error=None):
        self.name = name
        self.model = model
        self.preprocessing = preprocessing
        self.results = list(results or [])
        self.error = error
        self.calls = 0

    def recognize(self, frame, frame_id=""):
        self.calls += 1
        if self.error is not None:
            raise RuntimeError(self.error)
        return [
            OcrResult(
                text,
                bbox,
                confidence,
                self.name,
                self.model,
                self.preprocessing,
                frame_id,
            )
            for text, bbox, confidence in self.results
        ]


class LegacyRecognizer:
    def recognize(self, frame):
        return [
            {
                "text": "START",
                "x": 10,
                "y": 20,
                "width": 50,
                "height": 12,
                "confidence": 0.8,
            }
        ]


class OcrProviderTest(unittest.TestCase):
    def frame(self):
        return ScreenFrame(100, 80, bytes(100 * 80 * 4))

    def test_legacy_recognizer_adapter_adds_provenance(self):
        provider = RecognizerOcrProvider(
            LegacyRecognizer(), "tesseract", "tesseract-5", "gray"
        )
        result = provider.recognize(self.frame(), "frame-a")[0]
        self.assertEqual(result.source, "tesseract")
        self.assertEqual(result.model, "tesseract-5")
        self.assertEqual(result.preprocessing, "gray")
        self.assertEqual(result.frame_id, "frame-a")
        self.assertEqual(result.bbox, (10, 20, 50, 12))

    def test_multiple_providers_fuse_agreeing_text_and_boxes(self):
        first = FakeProvider("fast", "small", [("START", (10, 20, 50, 12), 0.8)])
        second = FakeProvider("accurate", "large", [(" start ", (12, 20, 48, 12), 0.7)])
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(first), OcrProviderConfig(second, weight=0.8)],
            fallback_threshold=0.0,
        )
        batch = pipeline.recognize_batch(self.frame(), "menu")
        self.assertEqual(len(batch.results), 2)
        self.assertEqual(len(batch.elements), 1)
        self.assertGreater(batch.elements[0].confidence, 0.8)
        self.assertIn("accurate", batch.elements[0].source)
        self.assertIn("fast", batch.elements[0].source)

    def test_conflicting_text_in_same_region_stays_separate(self):
        first = FakeProvider("a", "m1", [("SAVE", (10, 10, 40, 15), 0.8)])
        second = FakeProvider("b", "m2", [("LOAD", (10, 10, 40, 15), 0.8)])
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(first), OcrProviderConfig(second)],
            fallback_threshold=0.0,
        )
        batch = pipeline.recognize_batch(self.frame())
        self.assertEqual({element.text for element in batch.elements}, {"SAVE", "LOAD"})

    def test_low_confidence_primary_triggers_fallback(self):
        primary = FakeProvider("fast", "small", [("HP 10", (5, 5, 30, 10), 0.3)])
        fallback = FakeProvider("strong", "large", [("HP 10", (5, 5, 30, 10), 0.9)])
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(primary), OcrProviderConfig(fallback, fallback=True)],
            fallback_threshold=0.6,
        )
        batch = pipeline.recognize_batch(self.frame())
        self.assertTrue(batch.fallback_used)
        self.assertEqual(fallback.calls, 1)
        self.assertGreater(batch.elements[0].confidence, 0.9)

    def test_high_confidence_primary_skips_fallback(self):
        primary = FakeProvider("fast", "small", [("START", (5, 5, 30, 10), 0.9)])
        fallback = FakeProvider("strong", "large", [("START", (5, 5, 30, 10), 0.99)])
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(primary), OcrProviderConfig(fallback, fallback=True)],
            fallback_threshold=0.6,
        )
        batch = pipeline.recognize_batch(self.frame())
        self.assertFalse(batch.fallback_used)
        self.assertEqual(fallback.calls, 0)
        status = next(value for value in batch.statuses if value.provider == "strong")
        self.assertEqual(status.state, "skipped")

    def test_provider_failure_is_isolated(self):
        broken = FakeProvider("broken", "bad", error="load failed")
        healthy = FakeProvider("healthy", "ok", [("GO", (1, 1, 20, 10), 0.8)])
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(broken), OcrProviderConfig(healthy)],
            fallback_threshold=0.0,
        )
        batch = pipeline.recognize_batch(self.frame())
        self.assertEqual([element.text for element in batch.elements], ["GO"])
        status = next(value for value in batch.statuses if value.provider == "broken")
        self.assertEqual(status.state, "error")
        self.assertIn("load failed", status.error)

    def test_temporal_consistency_boosts_repeated_evidence(self):
        provider = FakeProvider("fast", "small", [("NEXT", (10, 10, 30, 10), 0.5)])
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(provider)], fallback_threshold=0.0, temporal_window=3
        )
        first = pipeline.recognize_batch(self.frame(), "f1").elements[0].confidence
        second = pipeline.recognize_batch(self.frame(), "f2").elements[0].confidence
        self.assertGreater(second, first)

    def test_frame_analyzer_preserves_raw_provenance_and_fused_elements(self):
        provider = FakeProvider(
            "fast", "small", [("START", (10, 20, 50, 12), 0.8)], preprocessing="gray"
        )
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(provider)], fallback_threshold=0.0
        )
        observation = FrameAnalyzer(ocr=pipeline).analyze(self.frame(), "menu")
        self.assertEqual(observation.ocr_text, ["START"])
        self.assertEqual(observation.features["ocr_results"][0]["model"], "small")
        self.assertEqual(
            observation.features["ocr_results"][0]["preprocessing"], "gray"
        )
        self.assertEqual(observation.features["ocr_results"][0]["frame_id"], "menu")
        self.assertEqual(
            observation.features["ocr_provider_status"][0]["state"], "success"
        )
        self.assertEqual(
            observation.features["detected_elements"][0]["element_type"], "text"
        )

    def test_decision_impact_separates_recognition_only_from_downstream_error(self):
        evaluator = OcrDecisionImpactEvaluator()
        recognition_only = evaluator.assess("START", "5TART", "start", "start", "start")
        self.assertEqual(recognition_only.impact, "recognition_only")
        decision_error = evaluator.assess("START", "5TART", "start", "quit", "quit")
        self.assertTrue(decision_error.recognition_error)
        self.assertTrue(decision_error.decision_error)
        self.assertTrue(decision_error.execution_error)
        self.assertEqual(decision_error.impact, "execution_error")

    def test_invalid_weight_is_rejected(self):
        provider = FakeProvider("fast", "small")
        with self.assertRaises(ValueError):
            OcrProviderConfig(provider, weight=1.1)


# {
#   "責務": "重要ROIごとの不足でfallbackを判断する試験を、fakeのOCR提供元だけで行う",
#   "フィールド": {
#     "UNRELATED": "ROI外の高confidenceの無関係な見出し",
#     "SCORE_BOX": "スコア領域の要素の矩形",
#     "SCORE_ROI": "判断対象の重要ROIの矩形"
#   }
# }
class OcrRoiFallbackTest(unittest.TestCase):
    """重要ROIごとの不足でfallbackを判断する試験（OCRエンジンはfakeのみ）。"""

    # 無関係な見出し（高confidence、ROI外）と、スコア領域（ROI内）を含むFrame
    UNRELATED = ("HOME MENU", (0, 0, 200, 20), 0.95)
    SCORE_BOX = (5, 100, 80, 15)
    SCORE_ROI = (0, 90, 120, 30)

    # {
    #   "責務": "試験用の画面Frameを作る",
    #   "処理": "200×130のBGRA画面を黒で作る",
    #   "引数": {},
    #   "戻り値": "ScreenFrame"
    # }
    def frame(self):
        return ScreenFrame(200, 130, bytes(200 * 130 * 4))

    # {
    #   "責務": "主系とfallbackのfake提供元を持つOCR融合パイプラインを作る",
    #   "処理": "fake提供元の結果と例外を設定し、fallback付きのOcrFusionPipelineを組み立てる",
    #   "引数": {
    #     "primary_results": "主系の(文字, 矩形, confidence)列",
    #     "fallback_results": "fallbackの(文字, 矩形, confidence)列（任意）",
    #     "roi": "重要ROIの列（任意。Noneなら全体判定）",
    #     "error": "fallback提供元に発生させる例外メッセージ（任意）"
    #   },
    #   "戻り値": "(OcrFusionPipeline, fallbackのFakeProvider) の組"
    # }
    def pipeline(self, primary_results, fallback_results=None, roi=None, error=None):
        primary = FakeProvider("fast", "small", primary_results)
        fallback = FakeProvider("strong", "large", fallback_results or [], error=error)
        pipeline = OcrFusionPipeline(
            [OcrProviderConfig(primary), OcrProviderConfig(fallback, fallback=True)],
            fallback_threshold=0.55,
            roi_requirements=roi,
        )
        return pipeline, fallback

    def test_low_confidence_important_roi_triggers_fallback_despite_high_unrelated_text(
        self,
    ):
        pipeline, fallback = self.pipeline(
            [self.UNRELATED, ("SCORE 120", self.SCORE_BOX, 0.3)],
            [("SCORE 120", self.SCORE_BOX, 0.9)],
            roi=[OcrRoiRequirement("score", self.SCORE_ROI, "numeric")],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertTrue(batch.fallback_used)
        self.assertEqual(fallback.calls, 1)
        self.assertEqual(
            [reason.to_dict() for reason in batch.fallback_reasons],
            [{"roi_id": "score", "code": "low_confidence", "candidate_count": 1}],
        )
        score = next(e for e in batch.elements if e.text == "SCORE 120")
        self.assertGreater(score.confidence, 0.9)

    def test_without_roi_the_same_frame_keeps_global_max_behavior(self):
        # 回帰: ROI未指定では、最大confidenceが閾値以上ならfallbackしない（既存挙動）
        pipeline, fallback = self.pipeline(
            [self.UNRELATED, ("SCORE 120", self.SCORE_BOX, 0.3)],
            [("SCORE 120", self.SCORE_BOX, 0.9)],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertFalse(batch.fallback_used)
        self.assertEqual(fallback.calls, 0)
        self.assertEqual(batch.fallback_reasons, ())

    def test_empty_roi_list_is_the_same_as_no_roi(self):
        pipeline, fallback = self.pipeline([self.UNRELATED], roi=[])
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertFalse(batch.fallback_used)
        self.assertEqual(fallback.calls, 0)

    def test_satisfied_roi_skips_fallback(self):
        pipeline, fallback = self.pipeline(
            [self.UNRELATED, ("SCORE 120", self.SCORE_BOX, 0.9)],
            roi=[OcrRoiRequirement("score", self.SCORE_ROI, "numeric")],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertFalse(batch.fallback_used)
        self.assertEqual(fallback.calls, 0)
        self.assertEqual(batch.fallback_reasons, ())

    def test_numeric_roi_without_digits_reports_kind_mismatch(self):
        pipeline, fallback = self.pipeline(
            [self.UNRELATED, ("SCORE OK", self.SCORE_BOX, 0.9)],
            [("SCORE 120", self.SCORE_BOX, 0.95)],
            roi=[OcrRoiRequirement("score", self.SCORE_ROI, "numeric")],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertTrue(batch.fallback_used)
        self.assertEqual(fallback.calls, 1)
        self.assertEqual(batch.fallback_reasons[0].code, "kind_mismatch")

    def test_expected_text_missing_reports_expected_missing(self):
        pipeline, fallback = self.pipeline(
            [self.UNRELATED, ("PAUSE", self.SCORE_BOX, 0.9)],
            [("PAUSE", self.SCORE_BOX, 0.9)],
            roi=[
                OcrRoiRequirement(
                    "menu", self.SCORE_ROI, "text", expected_text="GAME OVER"
                )
            ],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertTrue(batch.fallback_used)
        self.assertEqual(batch.fallback_reasons[0].code, "expected_missing")
        self.assertEqual(batch.fallback_reasons[0].roi_id, "menu")

    def test_expected_text_matches_after_normalization(self):
        pipeline, fallback = self.pipeline(
            [("  game   over ", self.SCORE_BOX, 0.9)],
            roi=[
                OcrRoiRequirement(
                    "menu", self.SCORE_ROI, "text", expected_text="GAME OVER"
                )
            ],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertFalse(batch.fallback_used)
        self.assertEqual(fallback.calls, 0)

    def test_roi_without_any_element_reports_missing(self):
        pipeline, fallback = self.pipeline(
            [self.UNRELATED],
            [("SCORE 120", self.SCORE_BOX, 0.9)],
            roi=[OcrRoiRequirement("score", self.SCORE_ROI, "numeric")],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertTrue(batch.fallback_used)
        self.assertEqual(batch.fallback_reasons[0].code, "missing")
        self.assertEqual(batch.fallback_reasons[0].candidate_count, 0)

    def test_fallback_failure_keeps_reasons_and_error_status(self):
        pipeline, fallback = self.pipeline(
            [self.UNRELATED, ("SCORE 120", self.SCORE_BOX, 0.3)],
            roi=[OcrRoiRequirement("score", self.SCORE_ROI, "numeric")],
            error="strong model unavailable",
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertTrue(batch.fallback_used)
        self.assertEqual(fallback.calls, 1)
        self.assertEqual(batch.fallback_reasons[0].code, "low_confidence")
        status = next(value for value in batch.statuses if value.provider == "strong")
        self.assertEqual(status.state, "error")
        self.assertIn("strong model unavailable", status.error)
        # 主系の結果は失われず、要素として残る
        self.assertTrue(any(e.text == "SCORE 120" for e in batch.elements))

    def test_global_fallback_records_reason_when_no_roi(self):
        pipeline, fallback = self.pipeline([("LOW", self.SCORE_BOX, 0.2)], [])
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertTrue(batch.fallback_used)
        self.assertEqual(
            batch.fallback_reasons[0].code, "max_confidence_below_threshold"
        )

    # {
    #   "責務": "同じROIの複数候補のうち、最も先の段階まで進んだ候補で理由コードが決まることを確かめる",
    #   "処理": "低confidenceの数字と閾値以上の非数字を同じROIに置き、kind_mismatchになることを比べる",
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_reason_uses_furthest_stage_among_candidates(self):
        pipeline, _ = self.pipeline(
            [("12", (5, 95, 30, 10), 0.3), ("ABC", (50, 95, 30, 10), 0.9)],
            roi=[OcrRoiRequirement("score", self.SCORE_ROI, "numeric")],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertEqual(
            [reason.to_dict() for reason in batch.fallback_reasons],
            [{"roi_id": "score", "code": "kind_mismatch", "candidate_count": 2}],
        )

    # {
    #   "責務": "数字条件を満たす候補があれば、期待文字列の不一致（expected_missing）を優先して返すことを確かめる",
    #   "処理": "閾値以上の非数字と閾値以上の数字（期待文字列と不一致）を同じROIに置く",
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_expected_text_mismatch_beats_kind_mismatch(self):
        pipeline, _ = self.pipeline(
            [("ABC", (5, 95, 30, 10), 0.9), ("77", (50, 95, 30, 10), 0.9)],
            roi=[OcrRoiRequirement("score", self.SCORE_ROI, "numeric", "OK")],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertEqual(
            [reason.to_dict() for reason in batch.fallback_reasons],
            [{"roi_id": "score", "code": "expected_missing", "candidate_count": 2}],
        )

    # {
    #   "責務": "複数の重要ROIが不足した時、ROIごとに1件ずつ宣言順で理由を返し、満たしたROIは含めないことを確かめる",
    #   "処理": "低confidenceのみのROI・満たすROI・候補なしのROIを宣言順に並べて判定する",
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_multiple_unsatisfied_rois_report_one_reason_each_in_declared_order(self):
        right = (140, 0, 40, 20)
        hp = (0, 40, 60, 20)
        pipeline, _ = self.pipeline(
            [("LOW", (150, 0, 20, 10), 0.2), ("HP 10", (5, 45, 40, 10), 0.9)],
            roi=[
                OcrRoiRequirement("right", right),
                OcrRoiRequirement("hp", hp),
                OcrRoiRequirement("score", self.SCORE_ROI, "numeric"),
            ],
        )
        batch = pipeline.recognize_batch(self.frame(), "f1")
        self.assertEqual(
            [reason.to_dict() for reason in batch.fallback_reasons],
            [
                {"roi_id": "right", "code": "low_confidence", "candidate_count": 1},
                {"roi_id": "score", "code": "missing", "candidate_count": 0},
            ],
        )

    def test_invalid_roi_requirement_is_rejected(self):
        with self.assertRaises(ValueError):
            OcrRoiRequirement("", self.SCORE_ROI)
        with self.assertRaises(ValueError):
            OcrRoiRequirement("score", (0, 0, 0, 10))
        with self.assertRaises(ValueError):
            OcrRoiRequirement("score", self.SCORE_ROI, "image")
        with self.assertRaises(ValueError):
            OcrRoiRequirement("score", self.SCORE_ROI, "text", expected_text="  ")


if __name__ == "__main__":
    unittest.main()
