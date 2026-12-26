"""Issue #494: 能力の宣言と検索Adapterの試験。偽のProviderと合成画面を使う。"""

import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.embedding_retrieval import (
    EMBEDDING_RETRIEVAL_MANIFEST,
    BoundedEmbeddingCache,
    EmbeddingRetrievalAdapter,
    RetrievalSettings,
    capability_of,
    similarity,
)
from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_embedding import (
    EmbeddingBatch,
    EmbeddingCache,
    EmbeddingMemory,
    EmbeddingPipeline,
    EmbeddingProviderConfig,
    EmbeddingVector,
    HashedTextEmbeddingProvider,
)


# {
#   "責務": "呼出回数を数える偽のProvider。",
#   "フィールド": {"lane": "検索空間", "version": "モデルの版", "values": "返すベクトル", "calls": "呼出回数"}
# }
class FakeProvider:
    name = "fake"
    model = "fake-model"
    preprocessing = "none"

    def __init__(self, lane="visual", version="1", values=(1.0, 0.0), fail=False):
        self.lane = lane
        self.version = version
        self.values = tuple(values)
        self.fail = fail
        self.calls = 0

    # {
    #   "責務": "固定のベクトルを返す。",
    #   "処理": ["呼出回数を増やす", "failなら例外にする"],
    #   "引数": {"frame": "画面", "element": "要素"},
    #   "戻り値": {"EmbeddingVector": "固定のベクトル"}
    # }
    def embed(self, frame, element):
        self.calls += 1
        if self.fail:
            raise RuntimeError("model unavailable")
        return EmbeddingVector(
            self.lane,
            self.values,
            self.name,
            self.model,
            self.version,
            self.preprocessing,
        )


# {
#   "責務": "能力の宣言と検索Adapterを確かめる。",
#   "フィールド": {"path": "記憶ファイル", "memory": "試験用の記憶"}
# }
class EmbeddingRetrievalTests(unittest.TestCase):
    # {
    #   "責務": "一時の記憶を用意する。",
    #   "処理": ["一時ディレクトリに記憶を作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "embedding.json"
        self.memory = EmbeddingMemory(self.path)

    # {
    #   "責務": "単色の合成画面を作る。",
    #   "処理": ["画素を敷き詰める"],
    #   "引数": {"pixel": "BGRAの1画素"},
    #   "戻り値": {"ScreenFrame": "画面"}
    # }
    def frame(self, pixel=b"\x40\x80\xc0\xff"):
        return ScreenFrame(32, 24, pixel * (32 * 24))

    # {
    #   "責務": "試験用のUI要素を作る。",
    #   "処理": ["固定の領域に文字を付ける"],
    #   "引数": {"text": "要素の文字"},
    #   "戻り値": {"DetectedElement": "要素"}
    # }
    def element(self, text="START"):
        return DetectedElement("b", "button", (4, 4, 16, 10), "test", 0.9, text)

    # {
    #   "責務": "有効なAdapterを作る。",
    #   "処理": ["Providerを設定にまとめる"],
    #   "引数": {"providers": "Provider", "settings": "上書きする設定"},
    #   "戻り値": {"EmbeddingRetrievalAdapter": "Adapter"}
    # }
    def adapter(self, providers, **settings):
        return EmbeddingRetrievalAdapter(
            [EmbeddingProviderConfig(provider) for provider in providers],
            self.memory,
            RetrievalSettings(**{"enabled": True, **settings}),
        )

    # {
    #   "責務": "記憶へ1件追加する。",
    #   "処理": ["Providerで埋め込みを作り保存する"],
    #   "引数": {"game_id": "ゲームID", "identity_id": "識別子", "provider": "Provider", "text": "要素の文字"},
    #   "戻り値": []
    # }
    def remember(self, game_id, identity_id, provider, text="START"):
        element = self.element(text)
        vector = provider.embed(self.frame(), element)
        self.memory.add(game_id, identity_id, element, EmbeddingBatch((vector,), ()))

    def test_hashed_text_is_lexical_and_never_semantic_evidence(self):
        provider = HashedTextEmbeddingProvider(8)
        self.assertEqual(provider.lane, "lexical")
        capability = capability_of(provider.embed(self.frame(), self.element()))
        self.assertEqual(capability.kind, "lexical")
        self.assertFalse(capability.semantic_evidence)

    def test_semantic_lane_is_unverified_until_declared(self):
        vector = FakeProvider("semantic").embed(None, None)
        self.assertFalse(capability_of(vector).semantic_evidence)
        verified = capability_of(vector, frozenset({("fake-model", "1")}))
        self.assertTrue(verified.semantic_evidence)
        self.assertEqual(
            capability_of(FakeProvider("x").embed(None, None)).kind, "unknown"
        )

    def test_legacy_hashed_semantic_data_is_read_as_lexical(self):
        legacy = {
            "lane": "semantic",
            "values": [1.0, 0.0],
            "provider": "prototype_centroid",
            "model": "signed-token-hash",
            "version": "1",
            "preprocessing": "casefold-whitespace",
        }
        self.assertEqual(EmbeddingVector.from_dict(legacy).lane, "lexical")
        genuine = {**legacy, "model": "text-encoder"}
        self.assertEqual(EmbeddingVector.from_dict(genuine).lane, "semantic")
        record = {
            "record_id": "r",
            "game_id": "g",
            "identity_id": "start",
            "element_type": "button",
            "vector": legacy,
            "text": "START",
        }
        self.path.write_text(json.dumps({"records": [record], "prototypes": []}))
        self.assertEqual(self.memory.records()[0].vector.lane, "lexical")

    def test_lexical_vector_does_not_suppress_semantic_fallback(self):
        semantic = FakeProvider("semantic")
        pipeline = EmbeddingPipeline(
            [
                EmbeddingProviderConfig(HashedTextEmbeddingProvider(8)),
                EmbeddingProviderConfig(semantic, fallback=True),
            ]
        )
        pipeline.embed(self.frame(), self.element())
        self.assertEqual(semantic.calls, 1)

    def test_pipeline_keeps_an_empty_injected_cache(self):
        cache = EmbeddingCache()
        self.assertIs(EmbeddingPipeline([], cache).cache, cache)

    def test_disabled_by_default_calls_nothing(self):
        provider = FakeProvider()
        adapter = EmbeddingRetrievalAdapter(
            [EmbeddingProviderConfig(provider)], self.memory
        )
        report = adapter.query(self.frame(), self.element(), "game-a")
        self.assertEqual(report.status, "disabled")
        self.assertEqual(report.matches, ())
        self.assertEqual(provider.calls, 0)

    def test_same_and_cross_game_scopes(self):
        provider = FakeProvider()
        self.remember("game-a", "start-a", provider)
        self.remember("game-b", "start-b", provider)
        adapter = self.adapter([provider])
        same = adapter.query(self.frame(), self.element(), "game-a")
        cross = adapter.query(
            self.frame(), self.element(), "game-a", scope="cross_game"
        )
        self.assertEqual([m.identity_id for m in same.matches], ["start-a"])
        self.assertEqual([m.identity_id for m in cross.matches], ["start-b"])
        self.assertEqual(same.candidate_count, 1)
        with self.assertRaises(ValueError):
            adapter.query(self.frame(), self.element(), "game-a", scope="all")

    def test_hash_collision_without_shared_word_is_not_a_match(self):
        provider = HashedTextEmbeddingProvider(4)
        # 次元4では別の単語が同じ方向になる組がある。その組を探して衝突を作る。
        query = provider.embed(self.frame(), self.element("START"))
        other = next(
            word
            for word in (f"word{index}" for index in range(200))
            if provider.embed(self.frame(), self.element(word)).values == query.values
        )
        self.remember("game-a", "unrelated", provider, other)
        adapter = self.adapter([provider])
        report = adapter.query(self.frame(), self.element("START"), "game-a")
        self.assertEqual(report.matches, ())
        self.remember("game-a", "start", provider, "start game")
        self.remember("game-a", "exact", provider, "START")
        report = adapter.query(self.frame(), self.element("START"), "game-a")
        self.assertIn("exact", [m.identity_id for m in report.matches])
        self.assertNotIn("unrelated", [m.identity_id for m in report.matches])
        self.assertTrue(all(not m.semantic_evidence for m in report.matches))

    def test_different_spaces_are_rejected(self):
        visual = FakeProvider("visual").embed(None, None)
        lexical = FakeProvider("lexical").embed(None, None)
        semantic = FakeProvider("semantic").embed(None, None)
        for left, right in ((visual, lexical), (visual, semantic), (lexical, semantic)):
            with self.assertRaises(ValueError):
                similarity(left, right)
        self.assertAlmostEqual(similarity(visual, visual), 1.0)

    def test_cache_is_bounded_and_counted(self):
        provider = FakeProvider()
        adapter = self.adapter([provider], max_cache_entries=1)
        first = adapter.query(self.frame(), self.element(), "g")
        second = adapter.query(self.frame(), self.element(), "g")
        self.assertEqual((first.cache_hits, first.cache_misses), (0, 1))
        self.assertEqual((second.cache_hits, second.cache_misses), (1, 0))
        adapter.query(self.frame(), self.element("OTHER"), "g")
        adapter.query(self.frame(), self.element(), "g")
        self.assertEqual(provider.calls, 3)
        metrics = adapter.metrics()
        self.assertEqual(metrics["cache_entries"], 1)
        self.assertEqual(metrics["cache_vector_bytes"], 16)
        self.assertEqual((metrics["cache_hits"], metrics["cache_misses"]), (1, 3))

    def test_cache_evicts_least_recently_used(self):
        cache = BoundedEmbeddingCache(2)
        vector = FakeProvider().embed(None, None)
        cache.put("a", vector)
        cache.put("b", vector)
        cache.get("a")
        cache.put("c", vector)
        self.assertIsNone(cache.get("b"))
        self.assertIsNotNone(cache.get("a"))

    def test_model_version_change_invalidates_cache(self):
        adapter = self.adapter([FakeProvider(version="1")])
        adapter.query(self.frame(), self.element(), "g")
        adapter.replace_providers([EmbeddingProviderConfig(FakeProvider(version="1"))])
        self.assertEqual(adapter.metrics()["cache_entries"], 1)
        adapter.replace_providers([EmbeddingProviderConfig(FakeProvider(version="2"))])
        self.assertEqual(adapter.metrics()["cache_entries"], 0)

    def test_dimension_change_invalidates_cache(self):
        adapter = self.adapter([HashedTextEmbeddingProvider(8)])
        adapter.query(self.frame(), self.element(), "g")
        adapter.replace_providers(
            [EmbeddingProviderConfig(HashedTextEmbeddingProvider(16))]
        )
        report = adapter.query(self.frame(), self.element(), "g")
        self.assertEqual((report.cache_hits, report.cache_misses), (0, 1))

    def test_top_k_applies_per_lane_without_duplicate_records(self):
        first, second, lexical = FakeProvider(), FakeProvider(), FakeProvider("lexical")
        second.name = "fake-2"
        self.remember("g", "one", first)
        self.remember("g", "two", first)
        self.remember("g", "text", lexical)
        adapter = self.adapter([first, second, lexical], top_k=1)
        report = adapter.query(self.frame(), self.element(), "g")
        self.assertEqual(
            sorted(match.lane for match in report.matches), ["lexical", "visual"]
        )
        adapter = self.adapter([first, second], top_k=5)
        report = adapter.query(self.frame(), self.element(), "g")
        records = [match.record_id for match in report.matches]
        self.assertEqual(len(records), 2)
        self.assertEqual(len(set(records)), 2)

    def test_latency_percentiles_and_record_bound(self):
        provider = FakeProvider()
        for index in range(3):
            self.remember("g", f"id-{index}", provider)
        ticks = iter([0.0, 0.010, 1.0, 1.030])
        adapter = EmbeddingRetrievalAdapter(
            [EmbeddingProviderConfig(provider)],
            self.memory,
            RetrievalSettings(enabled=True, max_records=2),
            clock=lambda: next(ticks),
        )
        report = adapter.query(self.frame(), self.element(), "g")
        adapter.query(self.frame(), self.element(), "g")
        self.assertEqual(report.candidate_count, 2)
        metrics = adapter.metrics()
        self.assertAlmostEqual(metrics["latency_p50_ms"], 10.0)
        self.assertAlmostEqual(metrics["latency_p95_ms"], 30.0)
        self.assertEqual(metrics["candidates_total"], 4)

    def test_failures_do_not_raise(self):
        adapter = self.adapter([FakeProvider(fail=True)])
        self.assertEqual(
            adapter.query(self.frame(), self.element(), "g").status, "error"
        )
        self.path.write_text("not json")
        adapter = self.adapter([FakeProvider()])
        self.assertEqual(
            adapter.query(self.frame(), self.element(), "g").status, "error"
        )

    def test_manifest_does_not_claim_semantic(self):
        self.assertEqual(
            EMBEDDING_RETRIEVAL_MANIFEST.capabilities,
            frozenset({"embedding.visual", "embedding.lexical"}),
        )

    def test_invalid_settings_are_rejected(self):
        for name in ("top_k", "max_cache_entries", "max_records", "latency_window"):
            with self.assertRaises(ValueError):
                RetrievalSettings(**{name: 0})


if __name__ == "__main__":
    unittest.main()
