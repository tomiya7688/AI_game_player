"""任意（既定は無効）で使うEmbedding検索Adapterと、能力の宣言（Issue #494）。

設計: doc/design/issue-494-embedding-capability.md
"""

from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from time import perf_counter

from ai_game_player.models import DetectedElement
from ai_game_player.runtime.manifest import CapabilityManifest
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_embedding import (
    EmbeddingCache,
    EmbeddingMemory,
    EmbeddingPipeline,
    EmbeddingProviderConfig,
    EmbeddingProviderStatus,
    EmbeddingRecord,
    EmbeddingVector,
    cosine_similarity,
)

_KNOWN_KINDS = ("visual", "lexical", "semantic")
SCOPES = ("same_game", "cross_game")

# このAdapterが提供する能力。意味の一致（semantic）は宣言しない。
EMBEDDING_RETRIEVAL_MANIFEST = CapabilityManifest(
    "embedding.retrieval",
    frozenset({"embedding.visual", "embedding.lexical"}),
    "embedding_retrieval",
)


# {
#   "責務": "ベクトルの一致が何を根拠にするかを表す。",
#   "フィールド": {"kind": "visual・lexical・semantic・unknown", "verification": "verified または unverified"}
# }
@dataclass(frozen=True)
class EmbeddingCapability:
    kind: str
    verification: str

    # {
    #   "責務": "意味の一致の根拠にできるかを返す。",
    #   "処理": ["semanticで検証済みの時だけ真にする"],
    #   "引数": {},
    #   "戻り値": {"bool": "根拠にできればTrue"}
    # }
    @property
    def semantic_evidence(self) -> bool:
        return self.kind == "semantic" and self.verification == "verified"


# {
#   "責務": "ベクトルの能力を区分する。",
#   "処理": ["laneを区分にする", "semanticは検証済みの指定がある時だけverifiedにする"],
#   "引数": {"vector": "埋め込み", "verified_semantic_models": "検証済みの(model, version)の集合"},
#   "戻り値": {"EmbeddingCapability": "区分と検証状態"}
# }
def capability_of(
    vector: EmbeddingVector,
    verified_semantic_models: frozenset[tuple[str, str]] = frozenset(),
) -> EmbeddingCapability:
    kind = vector.lane if vector.lane in _KNOWN_KINDS else "unknown"
    verified = (
        kind == "semantic"
        and (vector.model, vector.version) in verified_semantic_models
    )
    return EmbeddingCapability(kind, "verified" if verified else "unverified")


# {
#   "責務": "同じ埋め込み空間の2つのベクトルの類似度を返す。",
#   "処理": ["lane・model・version・前処理・次元が違えば拒否する", "cosine類似度を計算する"],
#   "引数": {"left": "埋め込み", "right": "埋め込み"},
#   "戻り値": {"float": "cosine類似度"}
# }
def similarity(left: EmbeddingVector, right: EmbeddingVector) -> float:
    if not left.compatible_with(right):
        raise ValueError("cannot compare vectors from different embedding spaces")
    return cosine_similarity(left.values, right.values)


# {
#   "責務": "検索Adapterの設定を保持する。",
#   "フィールド": {"enabled": "有効か（既定は偽）", "top_k": "laneごとの返却件数", "max_cache_entries": "cacheの件数上限", "max_records": "比較する記録の上限（新しい順）", "latency_window": "検索時間を保持する件数", "verified_semantic_models": "意味の一致を検証済みの(model, version)"}
# }
@dataclass(frozen=True)
class RetrievalSettings:
    enabled: bool = False
    top_k: int = 5
    max_cache_entries: int = 256
    max_records: int = 4096
    latency_window: int = 256
    verified_semantic_models: frozenset[tuple[str, str]] = frozenset()

    # {
    #   "責務": "上限値を検査する。",
    #   "処理": ["1未満の上限を拒否する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        limits = (
            self.top_k,
            self.max_cache_entries,
            self.max_records,
            self.latency_window,
        )
        if min(limits) < 1:
            raise ValueError("retrieval limits must be positive")


# {
#   "責務": "検索で見つかった1件を、根拠の区分と共に保持する。",
#   "フィールド": {"identity_id": "UIの識別子", "similarity": "類似度", "record_id": "記録ID", "game_id": "ゲームID", "lane": "検索空間", "kind": "能力の区分", "verification": "検証状態", "semantic_evidence": "意味の一致の根拠にできるか"}
# }
@dataclass(frozen=True)
class RetrievalMatch:
    identity_id: str
    similarity: float
    record_id: str
    game_id: str
    lane: str
    kind: str
    verification: str
    semantic_evidence: bool


# {
#   "責務": "1回の検索の結果と観測値を保持する。",
#   "フィールド": {"status": "disabled・success・empty・error", "matches": "見つかった記録", "provider_statuses": "Providerの状態", "candidate_count": "比較した件数", "cache_hits": "cacheの当たり数", "cache_misses": "cacheの外れ数", "elapsed_ms": "検索時間"}
# }
@dataclass(frozen=True)
class RetrievalReport:
    status: str
    matches: tuple[RetrievalMatch, ...] = ()
    provider_statuses: tuple[EmbeddingProviderStatus, ...] = ()
    candidate_count: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    elapsed_ms: float = 0.0


# {
#   "責務": "件数に上限があるメモリ内の埋め込みcache。",
#   "フィールド": {"max_entries": "件数上限"}
# }
class BoundedEmbeddingCache(EmbeddingCache):
    # {
    #   "責務": "空のcacheを作る。",
    #   "処理": ["上限を検査する", "使った順を保つ辞書を持つ"],
    #   "引数": {"max_entries": "件数上限"},
    #   "戻り値": []
    # }
    def __init__(self, max_entries: int) -> None:
        if max_entries < 1:
            raise ValueError("cache size must be positive")
        super().__init__()
        self.max_entries = max_entries
        self._entries: OrderedDict[str, EmbeddingVector] = OrderedDict()

    # {
    #   "責務": "cacheからベクトルを取り出す。",
    #   "処理": ["見つかれば最近使った扱いにする"],
    #   "引数": {"key": "cacheのキー"},
    #   "戻り値": {"EmbeddingVector | None": "無ければNone"}
    # }
    def get(self, key: str) -> EmbeddingVector | None:
        vector = self._entries.get(key)
        if vector is not None:
            self._entries.move_to_end(key)
        return vector

    # {
    #   "責務": "ベクトルを保存する。",
    #   "処理": ["保存する", "上限を超えた分を古い順に捨てる"],
    #   "引数": {"key": "cacheのキー", "vector": "埋め込み"},
    #   "戻り値": []
    # }
    def put(self, key: str, vector: EmbeddingVector) -> None:
        self._entries[key] = vector
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)

    # {
    #   "責務": "保持中のベクトルの大きさを概算する。",
    #   "処理": ["値1個を8byteとして合計する"],
    #   "引数": {},
    #   "戻り値": {"int": "byte数の概算"}
    # }
    def vector_bytes(self) -> int:
        return sum(vector.dimension for vector in self._entries.values()) * 8

    # {
    #   "責務": "全件を捨てる。",
    #   "処理": ["辞書を空にする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def clear(self) -> None:
        self._entries.clear()


# {
#   "責務": "任意の段として、埋め込みの作成と同じ空間の近傍検索を行う。",
#   "フィールド": {"settings": "設定", "memory": "保存済みの記憶", "_pipeline": "Provider実行", "_cache": "このsessionのcache", "_latencies": "直近の検索時間", "_counts": "累計の観測値"}
# }
class EmbeddingRetrievalAdapter:
    # {
    #   "責務": "Adapterを作る。",
    #   "処理": ["上限付きcacheを持つPipelineを作る", "観測値を初期化する"],
    #   "引数": {"providers": "Providerの設定", "memory": "記憶", "settings": "設定。省略時は無効", "clock": "秒を返す時計"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        providers: list[EmbeddingProviderConfig],
        memory: EmbeddingMemory,
        settings: RetrievalSettings = RetrievalSettings(),
        *,
        clock: Callable[[], float] = perf_counter,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self._clock = clock
        self._cache = BoundedEmbeddingCache(settings.max_cache_entries)
        self._pipeline = EmbeddingPipeline(providers, self._cache)
        self._latencies: deque[float] = deque(maxlen=settings.latency_window)
        self._counts = {"cache_hits": 0, "cache_misses": 0, "candidates_total": 0}

    # {
    #   "責務": "Providerを差し替え、古いcacheを無効にする。",
    #   "処理": ["Providerの識別情報が変わればcacheを空にする", "Pipelineを作り直す"],
    #   "引数": {"providers": "新しいProviderの設定"},
    #   "戻り値": []
    # }
    def replace_providers(self, providers: list[EmbeddingProviderConfig]) -> None:
        if _identities(providers) != _identities(self._pipeline.providers):
            self._cache.clear()
        self._pipeline = EmbeddingPipeline(providers, self._cache)

    # {
    #   "責務": "1つのUI要素に近い記録を検索する。",
    #   "処理": ["無効ならProviderも記憶も呼ばない", "埋め込みを作る", "範囲と同じ空間の記録だけ比較する", "観測値を記録する", "失敗は状態errorにする"],
    #   "引数": {"frame": "画面", "element": "UI要素", "game_id": "今のゲームID", "scope": "same_game または cross_game"},
    #   "戻り値": {"RetrievalReport": "結果と観測値"}
    # }
    def query(
        self,
        frame: ScreenFrame,
        element: DetectedElement,
        game_id: str,
        *,
        scope: str = "same_game",
    ) -> RetrievalReport:
        if scope not in SCOPES:
            raise ValueError(f"unknown retrieval scope: {scope}")
        if not self.settings.enabled:
            return RetrievalReport("disabled")
        started = self._clock()
        statuses: tuple[EmbeddingProviderStatus, ...] = ()
        matches: list[RetrievalMatch] = []
        candidates = 0
        try:
            batch = self._pipeline.embed(frame, element)
            statuses = batch.statuses
            records = [
                record
                for record in self.memory.records()[-self.settings.max_records :]
                if (record.game_id == game_id) == (scope == "same_game")
            ]
            for vector in batch.vectors:
                found, compared = self._search(vector, element, records)
                matches.extend(found)
                candidates += compared
            matches = _top_per_lane(matches, self.settings.top_k)
            failed = not batch.vectors and any(s.state == "error" for s in statuses)
            status = "error" if failed else "success" if matches else "empty"
        except Exception:  # 任意の段なので、失敗でPlayerを止めない
            status, matches = "error", []
        elapsed_ms = (self._clock() - started) * 1000
        hits = sum(s.cache_hit for s in statuses)
        misses = sum(
            not s.cache_hit and s.state in ("success", "empty", "error")
            for s in statuses
        )
        self._latencies.append(elapsed_ms)
        self._counts["cache_hits"] += hits
        self._counts["cache_misses"] += misses
        self._counts["candidates_total"] += candidates
        return RetrievalReport(
            status, tuple(matches), statuses, candidates, hits, misses, elapsed_ms
        )

    # {
    #   "責務": "これまでの観測値を返す。",
    #   "処理": ["累計値とcacheの大きさを集める", "直近の検索時間のp50とp95を求める"],
    #   "引数": {},
    #   "戻り値": {"dict": "cache・候補数・検索時間・ベクトルbyte数の概算"}
    # }
    def metrics(self) -> dict[str, float]:
        ordered = sorted(self._latencies)
        return {
            **self._counts,
            "cache_entries": len(self._cache),
            "cache_vector_bytes": self._cache.vector_bytes(),
            "latency_p50_ms": _percentile(ordered, 0.50),
            "latency_p95_ms": _percentile(ordered, 0.95),
        }

    # {
    #   "責務": "1つのベクトルを、同じ空間の記録と比較する。",
    #   "処理": ["空間が違う記録を除く", "lexicalは同じ単語が無い記録を除く", "上限はlaneごとの集約後に掛けるので、ここでは全件を返す"],
    #   "引数": {"query": "問い合わせの埋め込み", "element": "UI要素", "records": "範囲内の記録"},
    #   "戻り値": {"tuple": "(一致の一覧, 比較した件数)"}
    # }
    def _search(
        self,
        query: EmbeddingVector,
        element: DetectedElement,
        records: list[EmbeddingRecord],
    ) -> tuple[list[RetrievalMatch], int]:
        capability = capability_of(query, self.settings.verified_semantic_models)
        words = _words(element.text)
        found: list[RetrievalMatch] = []
        compared = 0
        for record in records:
            if not query.compatible_with(record.vector):
                continue
            compared += 1
            # ハッシュの衝突だけで一致にしないため、実際の単語の重なりを要求する
            if capability.kind == "lexical" and not words & _words(record.text):
                continue
            found.append(
                RetrievalMatch(
                    record.identity_id,
                    similarity(query, record.vector),
                    record.record_id,
                    record.game_id,
                    query.lane,
                    capability.kind,
                    capability.verification,
                    capability.semantic_evidence,
                )
            )
        return found, compared


# {
#   "責務": "laneごとに一致をまとめ、記録の重複を除いて上限件数にする。",
#   "処理": ["類似度の高い順に並べる", "同じlaneの同じ記録は最も高い1件を残す", "laneごとにtop_k件までにする"],
#   "引数": {"matches": "全ベクトルの一致", "top_k": "laneごとの上限"},
#   "戻り値": {"list": "絞った一致"}
# }
def _top_per_lane(matches: list[RetrievalMatch], top_k: int) -> list[RetrievalMatch]:
    lanes: dict[str, dict[str, RetrievalMatch]] = {}
    for match in sorted(matches, key=lambda m: m.similarity, reverse=True):
        lane = lanes.setdefault(match.lane, {})
        if len(lane) < top_k:
            lane.setdefault(match.record_id, match)
    return [match for lane in lanes.values() for match in lane.values()]


# {
#   "責務": "Providerの識別情報の一覧を返す。",
#   "処理": ["名前・lane・model・version・前処理と、次元を持つ場合は次元を集める"],
#   "引数": {"providers": "Providerの設定"},
#   "戻り値": {"list": "識別情報の一覧"}
# }
def _identities(providers: list[EmbeddingProviderConfig]) -> list[tuple[object, ...]]:
    return [
        (
            p.name,
            p.lane,
            p.model,
            p.version,
            p.preprocessing,
            getattr(p, "dimension", None),
        )
        for p in (config.provider for config in providers)
    ]


# {
#   "責務": "文字列を比較用の単語の集合にする。",
#   "処理": ["大文字小文字をそろえて空白で区切る"],
#   "引数": {"text": "文字列。Noneは空"},
#   "戻り値": {"set": "単語の集合"}
# }
def _words(text: str | None) -> set[str]:
    return set((text or "").casefold().split())


# {
#   "責務": "昇順の値から分位点を返す。",
#   "処理": ["nearest-rank法で選ぶ", "空は0にする"],
#   "引数": {"ordered": "昇順の値", "fraction": "0より大きく1以下の割合"},
#   "戻り値": {"float": "分位点"}
# }
def _percentile(ordered: list[float], fraction: float) -> float:
    if not ordered:
        return 0.0
    return ordered[ceil(fraction * len(ordered)) - 1]
