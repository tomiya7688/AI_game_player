import json
import unittest
from pathlib import Path

from ai_game_player.frame_analyzer import FrameAnalyzer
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
    #   "引数": [],
    #   "戻り値": []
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
#   "処理": "既定の幅と高さから、新しいScreenFrameを作る",
#   "引数": [],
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
    # {
    #   責務: [test_fused_mode_requires_a_provider: 融合modeは提供元が無ければ生成できない]
    #   戻り値: []
    # }
    def test_fused_mode_requires_a_provider(self):
        with self.assertRaisesRegex(ValueError, "at least one provider"):
            LiveOcrFusionConfig(mode="fused", providers=())

    # {
    #   責務: [test_duplicate_provider_key_is_rejected: 同じ提供元・モデル・前処理の組は重複として拒否する]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_invalid_mode_and_limits_are_rejected: 不明なmodeと不正な上限・期限を拒否する]
    #   戻り値: []
    # }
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
    #   "責務": "fixtureの提供元を融合設定にする",
    #   "処理": "modeをfusedにしたLiveOcrFusionConfigを作る",
    #   "引数": {"providers": "融合対象のFakeProvider列", "max_results": "融合要素の上限", "max_latency_ms": "融合の期限（ミリ秒）"},
    #   "戻り値": "fused設定のLiveOcrFusionConfig"
    # }
    def fused_config(self, *providers, max_results=128, max_latency_ms=250.0):
        return LiveOcrFusionConfig(
            mode="fused",
            providers=tuple(OcrProviderConfig(provider) for provider in providers),
            max_results=max_results,
            max_latency_ms=max_latency_ms,
        )

    # {
    #   責務: [test_two_providers_agreeing_are_fused_into_one_element: 同じ文字と近い位置の結果は1要素にまとまり、両方の出所を残す]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_same_text_in_different_boxes_stays_separate: 同じ文字でも離れた位置の結果は別の要素のままにする]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_empty_primary_uses_fallback: 主系が空の時だけfallbackを実行し、使用を記録する]
    #   戻り値: []
    # }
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
    #   責務: [test_provider_error_is_isolated: 1つの提供元の例外が他の提供元の結果を消さない]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_temporal_history_boosts_repeats_until_reset: 同じSessionの連続Frameは時間支持で信頼度が上がり、resetで元に戻る]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_deadline_exceeded_returns_primary_only: 期限を超えた融合は主系の結果だけに戻し、監査に残す]
    #   戻り値: []
    # }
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
    #   責務: [test_result_limit_truncates_and_records_status: 要素数の上限を超えた時は信頼度の高い順に切り、切ったことを監査に残す]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_frame_id_from_begin_frame_is_attached_to_results: begin_frameで渡した識別子が提供元の結果に入る]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_close_releases_each_provider_once_and_rejects_later_use: closeは提供元を1回だけ解放し、閉じた後の認識を拒否する]
    #   戻り値: []
    # }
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
    #   "責務": "fake captureと実FrameAnalyzerを使う観測Serviceを作り、試験後に閉じる",
    #   "処理": "固定frame・既定の時間設定でLiveObservationServiceを作り、cleanupでcloseを登録する",
    #   "引数": {"ocr_fusion_config": "融合設定。Noneなら既定経路", "ocr_factory": "既定経路のOCR生成関数", "analyzer_factory": "既定経路のAnalyzer生成関数"},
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

    # {
    #   責務: [test_default_path_still_builds_ocr_per_frame: 融合を指定しない既定経路はFrameごとにOCRを作る（従来どおり）]
    #   戻り値: []
    # }
    def test_default_path_still_builds_ocr_per_frame(self):
        built = []
        service = self.make_service(ocr_factory=lambda: built.append(1) or None)

        service.capture_observation(None)
        service.capture_observation(None)

        self.assertEqual(len(built), 2)

    # {
    #   責務: [test_fused_session_builds_analyzer_once_and_reuses_provider: 融合時はAnalyzerとAdapterを1回だけ作り、Frameごとに提供元を使う]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_fused_results_reach_observation_with_matching_frame_id: 融合の結果と監査がObservationへ届き、frame識別子がcapture_metadataと一致する]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_source_generation_change_resets_temporal_history: 画面の世代が変わると時間支持が消え、元の信頼度に戻る]
    #   戻り値: []
    # }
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

    # {
    #   責務: [test_close_releases_fusion_provider_once: Serviceのcloseで融合の提供元を1回だけ解放する]
    #   戻り値: []
    # }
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


if __name__ == "__main__":
    unittest.main()
