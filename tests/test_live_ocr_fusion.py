import json
import unittest
import tempfile
from pathlib import Path
from time import monotonic, perf_counter

from ai_game_player.capture_region import CaptureRegion, CaptureRegionMode, PixelRect
from ai_game_player.evidence_fusion import FusionPolicy
from ai_game_player.fusion_context import (
    ContributionAdapter,
    FusionScope,
    ocr_method_key,
)
from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.method_reliability import (
    MethodReliabilityProfile,
    MethodReliabilityTable,
    TaskCategory,
)
from ai_game_player.models import ActionDecision, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.provider import RuleProvider
from ai_game_player.live_ocr_fusion import (
    FUSION_STATUS_PROVIDER,
    LiveOcrFusionConfig,
    SessionOcrFusionAdapter,
)
from ai_game_player.observation_service import LiveObservationService
from ai_game_player.ocr_provider import OcrProviderConfig, OcrResult
from ai_game_player.screen_capture import ScreenFrame

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "ocr" / "live_fusion.json"
FRAME_WIDTH = 64
FRAME_HEIGHT = 48
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


# {
#   "責務": "固定の結果を返すOCR提供元の試験用実装。呼び出し回数とcloseの回数を記録する",
#   "フィールド": {"name": "提供元名", "model": "モデル名", "rows": "返す結果の辞書列", "calls": "認識の呼び出し回数", "closed": "closeの呼び出し回数"}
# }
class FakeProvider:
    """固定の結果を返すOCR提供元。呼び出し回数とcloseの回数を記録する。"""

    def __init__(self, name, model, rows=None, preprocessing="default", error=None):
        self.name = name
        self.model = model
        self.preprocessing = preprocessing
        self.rows = list(rows or [])
        self.error = error
        self.calls = 0
        self.frame_ids = []
        self.frames = []
        self.closed = 0

    # {
    #   "責務": "固定の結果をOcrResultとして返す",
    #   "処理": "呼び出しを記録し、設定された例外があれば送出し、なければ行をOcrResultへ変換する",
    #   "引数": {"frame": "認識対象の画面", "frame_id": "結果に入れる識別子"},
    #   "戻り値": "OcrResultの一覧"
    # }
    def recognize(self, frame, frame_id=""):
        self.calls += 1
        self.frame_ids.append(frame_id)
        self.frames.append(frame)
        if self.error is not None:
            raise RuntimeError(self.error)
        return [
            OcrResult(
                row["text"],
                (row["x"], row["y"], row["width"], row["height"]),
                row["confidence"],
                self.name,
                self.model,
                self.preprocessing,
                frame_id,
            )
            for row in self.rows
        ]

    # {
    #   "責務": "OCR提供元の解放を記録する",
    #   "処理": "closeの呼び出し回数を1増やす",
    #   "引数": {},
    #   "戻り値": {}
    # }
    def close(self):
        self.closed += 1


# {
#   "責務": "fixtureの提供元定義からFakeProviderを作る",
#   "処理": "指定した提供元の名前・モデル・結果を取り出して作る",
#   "引数": {"block": "fixtureの1ケース", "key": "primary・secondary・fallbackのいずれか", "error": "認識時に送出する例外文。Noneなら正常"},
#   "戻り値": "FakeProvider"
# }
def provider_from_fixture(block, key="primary", error=None):
    """fixtureの提供元定義からFakeProviderを作る。"""
    spec = block[key]
    return FakeProvider(spec["name"], spec["model"], spec["results"], error=error)


# {
#   "責務": "テスト用の小さな黒いBGRA画面を作る",
#   "処理": "既定の幅と高さから新しいScreenFrameを作る",
#   "引数": {},
#   "戻り値": "ScreenFrame"
# }
def make_frame():
    """テスト用の小さなBGRA画面を作る。"""
    return ScreenFrame(FRAME_WIDTH, FRAME_HEIGHT, bytes(FRAME_WIDTH * FRAME_HEIGHT * 4))


# {
#   "責務": "LiveOcrFusionConfigの生成時検証を試験する",
#   "フィールド": {}
# }
class LiveOcrFusionConfigTests(unittest.TestCase):
    def test_fused_mode_requires_a_provider(self):
        with self.assertRaisesRegex(ValueError, "at least one provider"):
            LiveOcrFusionConfig(mode="fused", providers=())

    def test_duplicate_provider_key_is_rejected(self):
        provider = FakeProvider("ocr_a", "model-a")
        with self.assertRaisesRegex(ValueError, "unique"):
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(provider),
                    OcrProviderConfig(FakeProvider("ocr_a", "model-a")),
                ),
            )

    def test_invalid_mode_and_limits_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "mode"):
            LiveOcrFusionConfig(mode="vote")
        with self.assertRaisesRegex(ValueError, "max_results"):
            LiveOcrFusionConfig(max_results=0)
        with self.assertRaisesRegex(ValueError, "max_latency_ms"):
            LiveOcrFusionConfig(max_latency_ms=0)


# {
#   "責務": "SessionOcrFusionAdapterの融合・期限・上限・解放を試験する",
#   "フィールド": {}
# }
class SessionOcrFusionAdapterTests(unittest.TestCase):
    # {
    #   "責務": "提供元を並べた融合設定を作る",
    #   "処理": "各提供元をOcrProviderConfigにしてfused設定を返す",
    #   "引数": {"providers": "融合対象のFakeProvider列"},
    #   "戻り値": "LiveOcrFusionConfig"
    # }
    def fused_config(self, *providers, max_results=128, max_latency_ms=250.0):
        return LiveOcrFusionConfig(
            mode="fused",
            providers=tuple(OcrProviderConfig(provider) for provider in providers),
            max_results=max_results,
            max_latency_ms=max_latency_ms,
        )

    def test_two_providers_agreeing_are_fused_into_one_element(self):
        block = FIXTURE["agree"]
        adapter = SessionOcrFusionAdapter(
            self.fused_config(
                provider_from_fixture(block), provider_from_fixture(block, "secondary")
            )
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertEqual(len(batch.elements), 1)
        self.assertIn("ocr_a", batch.elements[0].source)
        self.assertIn("ocr_b", batch.elements[0].source)
        states = {status.provider: status.state for status in batch.statuses}
        self.assertEqual(states, {"ocr_a": "success", "ocr_b": "success"})
        self.assertFalse(batch.fallback_used)

    def test_same_text_in_different_boxes_stays_separate(self):
        block = FIXTURE["same_text_other_box"]
        adapter = SessionOcrFusionAdapter(
            self.fused_config(
                provider_from_fixture(block), provider_from_fixture(block, "secondary")
            )
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertEqual(len(batch.elements), 2)

    def test_empty_primary_uses_fallback(self):
        block = FIXTURE["primary_empty_fallback"]
        primary = provider_from_fixture(block)
        fallback = provider_from_fixture(block, "fallback")
        adapter = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(primary),
                    OcrProviderConfig(fallback, fallback=True),
                ),
            )
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertTrue(batch.fallback_used)
        self.assertEqual([element.text for element in batch.elements], ["OK"])
        self.assertEqual(fallback.calls, 1)

    # {
    #   "責務": "アダプターがバッチを作り直しても、fallbackの判定理由（上流のno_elements）が失われないことを確かめる",
    #   "処理": "主系が空でfallbackが動く設定でバッチを作り、fallback_reasonsを比べる",
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_fallback_reasons_survive_adapter_rebuild(self):
        block = FIXTURE["primary_empty_fallback"]
        primary = provider_from_fixture(block)
        fallback = provider_from_fixture(block, "fallback")
        adapter = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(primary),
                    OcrProviderConfig(fallback, fallback=True),
                ),
            )
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertTrue(batch.fallback_used)
        self.assertEqual(
            [reason.to_dict() for reason in batch.fallback_reasons],
            [{"roi_id": "frame", "code": "no_elements", "candidate_count": 0}],
        )

    # {
    #   "責務": "fallbackが無く主系も空の時、no_elementsの理由がアダプターの返却値に残ることを確かめる",
    #   "処理": "主系だけの設定で空の結果を認識し、fallback_usedとfallback_reasonsを比べる",
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_primary_only_empty_keeps_no_elements_reason(self):
        primary = provider_from_fixture(FIXTURE["primary_empty_fallback"])
        adapter = SessionOcrFusionAdapter(self.fused_config(primary))
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertFalse(batch.fallback_used)
        self.assertEqual(
            [reason.to_dict() for reason in batch.fallback_reasons],
            [{"roi_id": "frame", "code": "no_elements", "candidate_count": 0}],
        )

    def test_provider_error_is_isolated(self):
        block = FIXTURE["agree"]
        broken = provider_from_fixture(block, error="engine crashed")
        working = provider_from_fixture(block, "secondary")
        adapter = SessionOcrFusionAdapter(self.fused_config(broken, working))
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        states = {status.provider: status.state for status in batch.statuses}
        self.assertEqual(states["ocr_a"], "error")
        self.assertEqual(states["ocr_b"], "success")
        self.assertEqual(len(batch.elements), 1)
        self.assertEqual(batch.elements[0].text, "PLAY")

    def test_temporal_history_boosts_repeats_until_reset(self):
        block = FIXTURE["agree"]
        adapter = SessionOcrFusionAdapter(
            self.fused_config(
                provider_from_fixture(block), provider_from_fixture(block, "secondary")
            )
        )
        self.addCleanup(adapter.close)

        first = adapter.recognize_batch(make_frame(), "f1").elements[0].confidence
        second = adapter.recognize_batch(make_frame(), "f2").elements[0].confidence
        adapter.reset()
        third = adapter.recognize_batch(make_frame(), "f3").elements[0].confidence

        self.assertGreater(second, first)
        self.assertEqual(third, first)

    def test_deadline_exceeded_returns_primary_only(self):
        block = FIXTURE["primary_empty_fallback"]
        primary = provider_from_fixture(block)
        fallback = provider_from_fixture(block, "fallback")
        # 主系は空なので、通常ならfallbackが動く。1回目が開始、2回目が終了の時刻で、差は1秒（期限250msを超える）。
        clock = iter([0.0, 1.0])
        adapter = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(primary),
                    OcrProviderConfig(fallback, fallback=True),
                ),
                max_latency_ms=250.0,
            ),
            clock=lambda: next(clock),
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertEqual(fallback.calls, 1)
        self.assertEqual(batch.results, ())
        self.assertEqual(batch.elements, ())
        self.assertFalse(batch.fallback_used)
        states = [
            status.state
            for status in batch.statuses
            if status.provider == FUSION_STATUS_PROVIDER
        ]
        self.assertEqual(states, ["deadline_exceeded"])

    # {
    #   "責務": "期限超過時の再融合が現在Frameを時間支持に数えないことを試験する",
    #   "処理": ["期限内の融合と期限超過の融合で同じ単一提供元の結果を作り、信頼度が一致することを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_deadline_refusion_does_not_count_current_frame_as_history(self):
        block = FIXTURE["agree"]
        normal = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(OcrProviderConfig(provider_from_fixture(block)),),
                max_latency_ms=250.0,
            ),
            clock=lambda: 0.0,
        )
        self.addCleanup(normal.close)
        expected = normal.recognize_batch(make_frame(), "frame-1").elements

        clock = iter([0.0, 1.0])
        late = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(OcrProviderConfig(provider_from_fixture(block)),),
                max_latency_ms=250.0,
            ),
            clock=lambda: next(clock),
        )
        self.addCleanup(late.close)
        batch = late.recognize_batch(make_frame(), "frame-1")

        self.assertEqual(
            [element.confidence for element in batch.elements],
            [element.confidence for element in expected],
        )

    def test_result_limit_truncates_and_records_status(self):
        block = FIXTURE["same_text_other_box"]
        adapter = SessionOcrFusionAdapter(
            self.fused_config(
                provider_from_fixture(block),
                provider_from_fixture(block, "secondary"),
                max_results=1,
            )
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertEqual(len(batch.elements), 1)
        truncated = [status for status in batch.statuses if status.state == "truncated"]
        self.assertEqual(len(truncated), 1)
        self.assertEqual(truncated[0].result_count, 2)

    def test_frame_id_from_begin_frame_is_attached_to_results(self):
        block = FIXTURE["agree"]
        primary = provider_from_fixture(block)
        adapter = SessionOcrFusionAdapter(self.fused_config(primary))
        self.addCleanup(adapter.close)

        adapter.begin_frame("stream:0:7")
        batch = adapter.recognize_batch(make_frame(), "live")
        adapter.end_frame()

        self.assertEqual(primary.frame_ids, ["stream:0:7"])
        self.assertEqual({result.frame_id for result in batch.results}, {"stream:0:7"})

    def test_close_releases_each_provider_once_and_rejects_later_use(self):
        block = FIXTURE["agree"]
        primary = provider_from_fixture(block)
        secondary = provider_from_fixture(block, "secondary")
        adapter = SessionOcrFusionAdapter(self.fused_config(primary, secondary))

        adapter.close()
        adapter.close()

        self.assertEqual((primary.closed, secondary.closed), (1, 1))
        with self.assertRaisesRegex(RuntimeError, "closed"):
            adapter.recognize_batch(make_frame(), "frame-1")


# {
#   "責務": "LiveObservationServiceの既定経路と融合経路を試験する",
#   "フィールド": {}
# }
class LiveObservationServiceFusionTests(unittest.TestCase):
    # {
    #   "責務": "fake captureと実FrameAnalyzerを使うServiceを作り、試験後に閉じる",
    #   "処理": "時間設定とfusion設定を与えてLiveObservationServiceを作り、cleanupでcloseを登録する",
    #   "引数": {"config": "融合設定", "capture_frame": "frame取得関数", "maximum_frame_age_seconds": "許容するFrame経過秒", "capture_region": "ROI設定", "ocr_factory": "既定経路のOCR生成関数", "analyzer_factory": "既定経路のAnalyzer生成関数"},
    #   "戻り値": "試験後に閉じるLiveObservationService"
    # }
    def make_service(
        self, ocr_fusion_config=None, ocr_factory=None, analyzer_factory=None
    ):
        service = LiveObservationService(
            capture_frame=lambda _handle: make_frame(),
            analyzer_factory=analyzer_factory
            or (lambda recognizer: FrameAnalyzer(recognizer)),
            ocr_factory=ocr_factory or (lambda: None),
            capture_interval_seconds=0.01,
            frame_wait_timeout_seconds=2.0,
            ocr_fusion_config=ocr_fusion_config,
        )
        self.addCleanup(service.close)
        return service

    def test_default_path_still_builds_ocr_per_frame(self):
        built = []
        service = self.make_service(ocr_factory=lambda: built.append(1) or None)

        service.capture_observation(None)
        service.capture_observation(None)

        self.assertEqual(len(built), 2)

    def test_fused_session_builds_analyzer_once_and_reuses_provider(self):
        block = FIXTURE["agree"]
        primary = provider_from_fixture(block)
        analyzer_built = []

        def analyzer_factory(recognizer):
            analyzer_built.append(recognizer)
            return FrameAnalyzer(recognizer)

        config = LiveOcrFusionConfig(
            mode="fused", providers=(OcrProviderConfig(primary),)
        )
        service = self.make_service(config, analyzer_factory=analyzer_factory)

        for _ in range(3):
            service.capture_observation(None)

        self.assertEqual(len(analyzer_built), 1)
        self.assertIsInstance(analyzer_built[0], SessionOcrFusionAdapter)
        self.assertEqual(primary.calls, 3)

    def test_fused_results_reach_observation_with_matching_frame_id(self):
        block = FIXTURE["agree"]
        config = LiveOcrFusionConfig(
            mode="fused",
            providers=(
                OcrProviderConfig(provider_from_fixture(block)),
                OcrProviderConfig(provider_from_fixture(block, "secondary")),
            ),
        )
        service = self.make_service(config)

        observation = service.capture_observation(None)

        frame_id = observation.features["capture_metadata"]["frame_id"]
        self.assertEqual(
            {item["frame_id"] for item in observation.features["ocr_results"]},
            {frame_id},
        )
        self.assertEqual(len(observation.features["ocr_candidates"]), 1)
        self.assertEqual(
            {item["provider"] for item in observation.features["ocr_provider_status"]},
            {"ocr_a", "ocr_b"},
        )
        self.assertFalse(observation.features["ocr_fallback_used"])

    def test_source_generation_change_resets_temporal_history(self):
        block = FIXTURE["agree"]
        config = LiveOcrFusionConfig(
            mode="fused",
            providers=(
                OcrProviderConfig(provider_from_fixture(block)),
                OcrProviderConfig(provider_from_fixture(block, "secondary")),
            ),
        )
        service = self.make_service(config)

        def confidence(window_handle):
            observation = service.capture_observation(window_handle)
            return observation.features["ocr_candidates"][0]["confidence"]

        first = confidence(1)
        repeated = confidence(1)
        changed = confidence(2)

        self.assertGreater(repeated, first)
        self.assertEqual(changed, first)

    def test_close_releases_fusion_provider_once(self):
        block = FIXTURE["agree"]
        primary = provider_from_fixture(block)
        config = LiveOcrFusionConfig(
            mode="fused", providers=(OcrProviderConfig(primary),)
        )
        service = LiveObservationService(
            capture_frame=lambda _handle: make_frame(),
            capture_interval_seconds=0.01,
            frame_wait_timeout_seconds=2.0,
            ocr_fusion_config=config,
        )

        service.capture_observation(None)
        self.assertTrue(service.close())
        service.close()

        self.assertEqual(primary.closed, 1)

    # {
    #   "責務": "Analyzer生成に失敗しても、作ったAdapterの提供元がcloseで解放されることを試験する",
    #   "処理": ["analyzer_factoryが例外を送出する構成で1Frameを解析させ、closeの後に提供元のcloseが1回呼ばれたことを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_close_releases_provider_when_analyzer_factory_fails(self):
        primary = provider_from_fixture(FIXTURE["agree"])

        def failing_factory(_adapter):
            raise RuntimeError("analyzer factory failed")

        service = LiveObservationService(
            capture_frame=lambda _handle: make_frame(),
            analyzer_factory=failing_factory,
            capture_interval_seconds=0.01,
            frame_wait_timeout_seconds=2.0,
            ocr_fusion_config=LiveOcrFusionConfig(
                mode="fused", providers=(OcrProviderConfig(primary),)
            ),
        )
        with self.assertRaises(RuntimeError):
            service.capture_observation(None)

        service.close()

        self.assertEqual(primary.closed, 1)


# {
#   "責務": "融合の上限・提供元の失敗・上限超過の境界を試験する",
#   "フィールド": {}
# }
class DownstreamReadTests(unittest.TestCase):
    # {
    #   "責務": "上限・期限の監査を含む融合結果を既存のContributionAdapterが読めることを試験する",
    #   "フィールド": {}
    # }
    def test_capped_and_deadline_observations_are_read_by_the_contribution_adapter(
        self,
    ):
        block = FIXTURE["agree"]
        capped = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(provider_from_fixture(block)),
                    OcrProviderConfig(provider_from_fixture(block, "secondary")),
                ),
                max_results=1,
            )
        )
        self.addCleanup(capped.close)
        report = fusion_adapter_for_report(
            ("ocr_a", "model-a"), ("ocr_b", "model-b")
        ).report(
            observation_from_batch(capped.recognize_batch(make_frame(), "frame-1"))
        )
        self.assertIsNotNone(report)

        deadline_block = FIXTURE["primary_empty_fallback"]
        clock = iter([0.0, 1.0])
        late = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(provider_from_fixture(deadline_block)),
                    OcrProviderConfig(
                        provider_from_fixture(deadline_block, "fallback"), fallback=True
                    ),
                ),
                max_latency_ms=250.0,
            ),
            clock=lambda: next(clock),
        )
        self.addCleanup(late.close)
        batch = late.recognize_batch(make_frame(), "frame-1")
        report = fusion_adapter_for_report(
            ("ocr_a", "model-a"), ("ocr_fallback", "model-f")
        ).report(observation_from_batch(batch))
        self.assertIsNotNone(report)
        self.assertEqual(
            {
                status.provider: status.state
                for status in batch.statuses
                if status.provider == "ocr_fallback"
            },
            {"ocr_fallback": "skipped"},
        )

    # {
    #   "責務": "融合要素の上限で切った観測でも、既存のContributionAdapterが寄与報告を返すことを試験する",
    #   "処理": ["離れた2要素を作り、max_results=1で切ってから報告を作り、statusがokでgroupsが空でないことを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_element_truncation_keeps_contribution_report(self):
        block = FIXTURE["same_text_other_box"]
        adapter = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(provider_from_fixture(block)),
                    OcrProviderConfig(provider_from_fixture(block, "secondary")),
                ),
                max_results=1,
            )
        )
        self.addCleanup(adapter.close)
        batch = adapter.recognize_batch(make_frame(), "frame-1")
        self.assertIn("truncated", [status.state for status in batch.statuses])

        report = fusion_adapter_for_report(
            ("ocr_a", "model-a"), ("ocr_b", "model-b")
        ).report(observation_from_batch(batch))

        self.assertEqual(report.status, "ok")
        self.assertTrue(report.groups)


# {
#   "責務": "融合の上限・提供元の失敗・上限超過の境界を試験する",
#   "フィールド": {}
# }
class LiveOcrFusionEdgeTests(unittest.TestCase):
    def test_result_limit_caps_raw_results_to_stay_within_downstream_input_limit(self):
        block = FIXTURE["same_text_other_box"]
        adapter = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(
                    OcrProviderConfig(provider_from_fixture(block)),
                    OcrProviderConfig(provider_from_fixture(block, "secondary")),
                ),
                max_results=1,
            )
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        self.assertEqual(len(batch.results), 1)
        states = [
            status.state
            for status in batch.statuses
            if status.provider == FUSION_STATUS_PROVIDER
        ]
        self.assertIn("truncated_results", states)

    def test_provider_without_model_fails_alone(self):
        block = FIXTURE["agree"]
        broken = FakeProvider("ocr_bad", "", block["primary"]["results"])
        working = provider_from_fixture(block)
        adapter = SessionOcrFusionAdapter(
            LiveOcrFusionConfig(
                mode="fused",
                providers=(OcrProviderConfig(broken), OcrProviderConfig(working)),
            )
        )
        self.addCleanup(adapter.close)

        batch = adapter.recognize_batch(make_frame(), "frame-1")

        states = {status.provider: status.state for status in batch.statuses}
        self.assertEqual(states["ocr_bad"], "error")
        self.assertEqual(states["ocr_a"], "success")
        self.assertEqual([element.text for element in batch.elements], ["PLAY"])

    def test_max_results_above_downstream_limit_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "must not exceed"):
            LiveOcrFusionConfig(max_results=257)


# {
#   "責務": "融合経路のframe・ROI・Scene切替・Pipeline接続を試験する",
#   "フィールド": {}
# }
class LiveObservationServiceFusionEdgeTests(unittest.TestCase):
    # {
    #   "責務": "fake captureと実FrameAnalyzerを使うServiceを作り、試験後に閉じる",
    #   "処理": "時間設定とfusion設定を与えてLiveObservationServiceを作り、cleanupでcloseを登録する",
    #   "引数": {"config": "融合設定", "capture_frame": "frame取得関数", "maximum_frame_age_seconds": "許容するFrame経過秒", "capture_region": "ROI設定", "ocr_factory": "既定経路のOCR生成関数", "analyzer_factory": "既定経路のAnalyzer生成関数"},
    #   "戻り値": "試験後に閉じるLiveObservationService"
    # }
    def make_service(
        self,
        config,
        capture_frame=None,
        maximum_frame_age_seconds=1.0,
        capture_region=None,
    ):
        service = LiveObservationService(
            capture_frame=capture_frame or (lambda _handle: make_frame()),
            analyzer_factory=lambda recognizer: FrameAnalyzer(recognizer),
            ocr_factory=lambda: None,
            capture_region=capture_region,
            capture_interval_seconds=0.01,
            frame_wait_timeout_seconds=0.5,
            maximum_frame_age_seconds=maximum_frame_age_seconds,
            ocr_fusion_config=config,
        )
        self.addCleanup(service.close)
        return service

    # {
    #   "責務": "提供元を並べた融合設定を作る",
    #   "処理": "各提供元をOcrProviderConfigにしてfused設定を返す",
    #   "引数": {"providers": "融合対象のFakeProvider列"},
    #   "戻り値": "LiveOcrFusionConfig"
    # }
    def fused_config(self, *providers):
        return LiveOcrFusionConfig(
            mode="fused", providers=tuple(OcrProviderConfig(p) for p in providers)
        )

    def test_stale_frames_never_reach_the_providers(self):
        block = FIXTURE["agree"]
        primary = provider_from_fixture(block)

        def stale(_handle):
            return ScreenFrame(
                FRAME_WIDTH,
                FRAME_HEIGHT,
                bytes(FRAME_WIDTH * FRAME_HEIGHT * 4),
                captured_at=monotonic() - 10,
            )

        service = self.make_service(self.fused_config(primary), capture_frame=stale)

        with self.assertRaises(TimeoutError):
            service.capture_observation(None)
        self.assertEqual(primary.calls, 0)

    def test_frame_object_is_passed_to_provider_without_copy(self):
        block = FIXTURE["agree"]
        primary = provider_from_fixture(block)
        frame = make_frame()
        service = self.make_service(
            self.fused_config(primary),
            capture_frame=lambda _handle: frame,
            maximum_frame_age_seconds=60.0,
        )

        service.capture_observation(None)

        self.assertGreaterEqual(primary.calls, 1)
        self.assertIs(primary.frames[0], frame)

    def test_scene_reset_and_roi_change_clear_temporal_support(self):
        block = FIXTURE["agree"]
        service = self.make_service(
            self.fused_config(
                provider_from_fixture(block), provider_from_fixture(block, "secondary")
            )
        )

        def confidence():
            return service.capture_observation(1).features["ocr_candidates"][0][
                "confidence"
            ]

        first = confidence()
        repeated = confidence()
        service.reset_ocr_fusion_history()
        after_scene = confidence()
        repeated_again = confidence()
        service.set_capture_region(
            CaptureRegion(CaptureRegionMode.FIXED_REGION, PixelRect(0, 0, 32, 24))
        )
        after_roi = confidence()

        self.assertGreater(repeated, first)
        self.assertEqual(after_scene, first)
        self.assertGreater(repeated_again, after_scene)
        self.assertEqual(after_roi, first)

    def test_roi_local_boxes_are_mapped_back_to_the_capture_coordinates(self):
        provider = FakeProvider(
            "ocr_a",
            "model-a",
            [
                {
                    "text": "PLAY",
                    "x": 2,
                    "y": 3,
                    "width": 10,
                    "height": 5,
                    "confidence": 0.6,
                }
            ],
        )
        service = self.make_service(
            self.fused_config(provider),
            capture_frame=lambda _handle: ScreenFrame(96, 96, bytes(96 * 96 * 4)),
            capture_region=CaptureRegion(
                CaptureRegionMode.FIXED_REGION, PixelRect(10, 20, 30, 40)
            ),
        )

        observation = service.capture_observation(None)

        self.assertEqual(
            observation.features["ocr_results"][0]["bbox"], (12, 23, 10, 5)
        )

    def test_decision_pipeline_receives_the_fused_candidate(self):
        block = FIXTURE["agree"]
        service = self.make_service(
            self.fused_config(
                provider_from_fixture(block), provider_from_fixture(block, "secondary")
            )
        )
        seen = {}

        class LiveSource:
            def read(self):
                return service.capture_observation(None), []

        class RecordingProvider(RuleProvider):
            def choose(self, candidates, observation, purpose="", personality=""):
                seen["candidates"] = candidates
                seen["observation"] = observation
                target = next(c for c in candidates if c.label == "PLAY")
                return ActionDecision(target.action_id, "fused PLAY", "test")

        with tempfile.TemporaryDirectory() as directory:
            pipeline = DecisionPipeline(
                LiveSource(), Path(directory), RecordingProvider()
            )
            decision = pipeline.run()
            saved = "\n".join(
                path.read_text(encoding="utf-8", errors="ignore")
                for path in Path(directory).rglob("*")
                if path.is_file()
            )

        self.assertTrue(decision.action_id.startswith("ocr-"))
        fused = seen["observation"].features["ocr_candidates"]
        self.assertEqual(fused[0]["source"], "ocr_fusion:ocr_a+ocr_b")
        frame_id = seen["observation"].features["capture_metadata"]["frame_id"]
        self.assertEqual(
            {item["frame_id"] for item in seen["observation"].features["ocr_results"]},
            {frame_id},
        )
        self.assertIn(frame_id, saved)


# {
#   "責務": "融合結果を既存のContributionAdapterへ渡す試験用の信頼度表を作る",
#   "処理": "提供元名とモデルごとにプロファイルを作り、固定のFusionPolicyとScopeを持つAdapterを返す",
#   "引数": {"providers": "(提供元名, モデル名)の列"},
#   "戻り値": "ContributionAdapter"
# }
def fusion_adapter_for_report(*providers):
    """融合結果を既存のContributionAdapterへ渡すための信頼度表を作る。"""
    profiles = tuple(
        MethodReliabilityProfile(
            ocr_method_key(name, model, "default"), TaskCategory.TEXT, 0.8
        )
        for name, model in providers
    )
    return ContributionAdapter(
        MethodReliabilityTable("table-1", profiles),
        FusionPolicy("policy-1"),
        lambda: FusionScope("game-a", "scene-a", 3, 7, 1000),
    )


# {
#   "責務": "融合のOcrBatchから、FrameAnalyzerが作る形のScreenObservationを組み立てる",
#   "処理": "結果・候補・提供元の状態・フォールバック使用を辞書化してfeaturesに入れる",
#   "引数": {"batch": "融合が返したOcrBatch"},
#   "戻り値": "ScreenObservation"
# }
def observation_from_batch(batch):
    """FrameAnalyzerが作る形のfeaturesを、融合のOcrBatchから組み立てる。"""
    return ScreenObservation(
        "live",
        FRAME_WIDTH,
        FRAME_HEIGHT,
        [item["text"] for item in batch.to_candidate_dicts()],
        {
            "ocr_results": [result.to_dict() for result in batch.results],
            "ocr_candidates": batch.to_candidate_dicts(),
            "ocr_provider_status": [status.to_dict() for status in batch.statuses],
            "ocr_fallback_used": batch.fallback_used,
        },
    )


# {
#   "責務": "同じ合成Frame列で単一OCRと融合を比べ、生成回数・候補数・上位1件の誤りを数える",
#   "処理": "単一OCRと融合を同じ出力源で実行し、Frameごとの候補と上位1件を集計する",
#   "引数": {"fused": "Trueなら融合経路", "frames": "Frame数", "timings": "Frameごとの解析時間（秒）を追加するlist。Noneなら記録しない"},
#   "戻り値": {"dict": "frames・ocr_built・analyzer_built・candidates_per_frame・top1_wrong_frames"}
# }
def measure_frames(fused, frames=50, timings=None):
    """同じ合成Frame列で単一OCRと融合を比べ、生成回数・候補数・上位1件の誤りを数える。

    単一OCRと融合のocr_aは同じ出力（PLAYと、5フレームに1回だけ高信頼で誤読するPLAV）を返す。
    融合のocr_bはPLAYだけを返す。両者の差は融合の効果だけになるようにする。
    """
    index_holder = [0]
    counters = {"ocr_built": 0, "analyzer_built": 0}

    def rows_for(index, with_misread):
        rows = [
            {
                "text": "PLAY",
                "x": 10,
                "y": 10,
                "width": 40,
                "height": 12,
                "confidence": 0.6,
            }
        ]
        if with_misread:
            rows.append(
                {
                    "text": "PLAV",
                    "x": 10,
                    "y": 10,
                    "width": 40,
                    "height": 12,
                    "confidence": 0.9 if index % 5 == 0 else 0.3,
                }
            )
        return rows

    class SingleRecognizer:
        def recognize(self, frame):
            return rows_for(index_holder[0], True)

    class IndexedProvider(FakeProvider):
        def __init__(self, name, model, with_misread):
            super().__init__(name, model)
            self.with_misread = with_misread

        def recognize(self, frame, frame_id=""):
            self.rows = rows_for(index_holder[0], self.with_misread)
            return super().recognize(frame, frame_id)

    def ocr_factory():
        counters["ocr_built"] += 1
        return SingleRecognizer()

    def analyzer_factory(recognizer):
        counters["analyzer_built"] += 1
        return FrameAnalyzer(recognizer)

    if fused:
        config = LiveOcrFusionConfig(
            mode="fused",
            providers=(
                OcrProviderConfig(IndexedProvider("ocr_a", "model-a", True)),
                OcrProviderConfig(IndexedProvider("ocr_b", "model-b", False)),
            ),
        )
    else:
        config = None
    service = LiveObservationService(
        capture_frame=lambda _handle: make_frame(),
        analyzer_factory=analyzer_factory,
        ocr_factory=ocr_factory,
        capture_interval_seconds=0.01,
        frame_wait_timeout_seconds=2.0,
        ocr_fusion_config=config,
    )
    top_wrong = 0
    candidate_total = 0
    try:
        for index in range(frames):
            index_holder[0] = index
            started = perf_counter()
            observation = service.capture_observation(None)
            if timings is not None:
                timings.append(perf_counter() - started)
            candidates = observation.features["ocr_candidates"]
            candidate_total += len(candidates)
            top = max(candidates, key=lambda item: item["confidence"])
            if top["text"] != "PLAY":
                top_wrong += 1
    finally:
        service.close()
    return {
        "frames": frames,
        "ocr_built": counters["ocr_built"],
        "analyzer_built": counters["analyzer_built"],
        "candidates_per_frame": candidate_total / frames,
        "top1_wrong_frames": top_wrong,
    }


# {
#   "責務": "同じ合成Frame列での単一OCRと融合の生成回数・候補数・上位1件の誤りを比べる",
#   "フィールド": {}
# }
class LiveOcrFusionMeasurementTests(unittest.TestCase):
    def test_fifty_frames_build_each_resource_once_for_fused_and_per_frame_for_single(
        self,
    ):
        single = measure_frames(fused=False, frames=50)
        fused = measure_frames(fused=True, frames=50)

        self.assertEqual(single["ocr_built"], 50)
        self.assertEqual(single["analyzer_built"], 50)
        self.assertEqual(fused["ocr_built"], 0)
        self.assertEqual(fused["analyzer_built"], 1)
        self.assertEqual(fused["frames"], 50)


if __name__ == "__main__":
    unittest.main()
