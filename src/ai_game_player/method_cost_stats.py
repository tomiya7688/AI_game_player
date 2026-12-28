"""Issue #539: 手法・区分・ハードウェア別の実行コスト統計（待ち時間・実行時間・資源・失敗率）。

鍵ごとに、待ち時間・実行時間・CPU・RAM・VRAM・IOの値を有界な指数移動平均（EWMA）と直近窓の分位点で保持します。
cold-startの事前値（prior）は、実測とは別の欄・別の期限で持ちます。
画面もOS入力も扱わない純粋な部品です。時計と値は呼び出し側が注入し、永続化と実行経路への接続は行いません。
"""

from collections import deque
from dataclasses import dataclass
from enum import Enum
from math import isfinite
from types import MappingProxyType
from typing import Callable, Mapping

from ai_game_player.knowledge_scope import validate_identifier
from ai_game_player.method_reliability import MethodKey, TaskCategory

# 鍵の数の上限。超えた新しい鍵は拒否し、件数を数える
MAX_BUCKETS = 128
# 項目ごとに保持する直近窓の件数
MAX_WINDOW = 64
# 事前値の件数の上限
MAX_PRIORS = MAX_BUCKETS
# 分位点と外れ値の切り詰めを有効にする最少の実測件数
MIN_SAMPLES = 5
# 指数移動平均の係数（新しい値の重み）
EWMA_ALPHA = 0.2
# 外れ値の上限倍率。現在のEWMAのこの倍を超える値は切り詰めてEWMAに入れる
OUTLIER_FACTOR = 10.0

# 時間と資源の項目（分位点を返す）
COST_METRICS = ("queue_wait_ms", "wall_ms", "cpu_ms", "ram_mb", "vram_mb", "io_bytes")
# 率の項目（EWMAだけ返す）
RATE_METRICS = ("timeout_rate", "failure_rate")

RECORDED = "recorded"
REJECTED_BUCKET_LIMIT = "rejected_bucket_limit"


# {
#   "責務": {"StartState": "観測が冷えた状態か温まった状態かを固定語彙で表す"},
#   "フィールド": {"COLD": "初回または読込直後", "WARM": "温まった後"}
# }
class StartState(str, Enum):
    COLD = "cold"
    WARM = "warm"


# {
#   "責務": {"_require_finite": "有限な実数であることを検査する（bool・文字列を拒否する）"},
#   "処理": ["型を確かめ、巨大な整数による変換失敗も ValueError にそろえる"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型または有限性が不正"}
# }
def _require_finite(value: object, name: str) -> None:
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number")
    try:
        finite = isfinite(value)
    except OverflowError:
        # 巨大な整数はfloat化できない。有限ではないものとして扱う
        finite = False
    if not finite:
        raise ValueError(f"{name} must be a finite number")


# {
#   "責務": {"_require_nonnegative": "0以上の有限な実数であることを検査する"},
#   "処理": ["有限な実数か確かめた後、0未満を拒否する"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型・有限性・範囲が不正"}
# }
def _require_nonnegative(value: object, name: str) -> None:
    _require_finite(value, name)
    if value < 0:
        raise ValueError(f"{name} must be zero or greater")


# {
#   "責務": {"_check_key_type": "引数が統計の鍵（CostBucketKey）であることを検査する"},
#   "処理": ["CostBucketKey のインスタンスか確かめる（識別子の検査は鍵の構築時に済んでいる）"],
#   "引数": {"key": "検査する値"},
#   "戻り値": [],
#   "エラー": {"ValueError": "鍵の型が不正"}
# }
def _check_key_type(key: object) -> None:
    if not isinstance(key, CostBucketKey):
        raise ValueError("key must be a CostBucketKey")


# {
#   "責務": {"CostBucketKey": "手法・問題種別・場面・ハードウェア・起動状態で統計の鍵を表す"},
#   "フィールド": {
#     "method": "手法キー（手法・版・提供元・バックエンド）",
#     "task": "問題種別",
#     "scene_id": "場面の識別子",
#     "hardware_id": "ハードウェアの識別子",
#     "start_state": "cold か warm"
#   }
# }
@dataclass(frozen=True, slots=True)
class CostBucketKey:
    method: MethodKey
    task: TaskCategory
    scene_id: str
    hardware_id: str
    start_state: StartState

    # {
    #   "責務": {"__post_init__": "鍵の全項目を検査する"},
    #   "処理": ["手法・問題種別・起動状態の型を確かめ、識別子を validate_identifier で検査する"],
    #   "引数": {"self": "構築中の鍵"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型または識別子が不正"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.method, MethodKey):
            raise ValueError("method must be a MethodKey")
        if not isinstance(self.task, TaskCategory):
            raise ValueError("task must be a TaskCategory")
        if not isinstance(self.start_state, StartState):
            raise ValueError("start_state must be a StartState")
        validate_identifier(self.scene_id, "scene_id")
        validate_identifier(self.hardware_id, "hardware_id")


# {
#   "責務": {"CostObservation": "1回の実行で得た資源・時間・結果の観測を表す"},
#   "フィールド": {
#     "key": "統計の鍵",
#     "queue_wait_ms": "待ち時間（ミリ秒。Noneは不明）",
#     "wall_ms": "経過時間（ミリ秒。Noneは不明）",
#     "cpu_ms": "CPU時間（ミリ秒。Noneは不明）",
#     "ram_mb": "RAMの使用量（MB。Noneは不明）",
#     "vram_mb": "VRAMの使用量（MB。Noneは不明）",
#     "io_bytes": "IOの転送量（バイト。Noneは不明）",
#     "timed_out": "タイムアウトしたか",
#     "failed": "失敗したか"
#   }
# }
@dataclass(frozen=True, slots=True)
class CostObservation:
    key: CostBucketKey
    queue_wait_ms: float | None = None
    wall_ms: float | None = None
    cpu_ms: float | None = None
    ram_mb: float | None = None
    vram_mb: float | None = None
    io_bytes: float | None = None
    timed_out: bool = False
    failed: bool = False

    # {
    #   "責務": {"__post_init__": "観測の全項目を検査する"},
    #   "処理": ["鍵の型を確かめ、資源の値を0以上の有限な実数として検査し、フラグを bool として検査する"],
    #   "引数": {"self": "構築中の観測"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・範囲・フラグが不正"}
    # }
    def __post_init__(self) -> None:
        _check_key_type(self.key)
        for name in COST_METRICS:
            value = getattr(self, name)
            if value is not None:
                _require_nonnegative(value, name)
        if type(self.timed_out) is not bool or type(self.failed) is not bool:
            raise ValueError("timed_out and failed must be bool")


# {
#   "責務": {"MetricTrack": "1項目の指数移動平均・件数・直近窓を保持する"},
#   "フィールド": {
#     "count": "受け入れた値の件数",
#     "ewma": "指数移動平均（値が無ければNone）",
#     "window": "直近窓（分位点を求める項目だけ使う）",
#     "clipped": "外れ値として切り詰めた件数"
#   }
# }
class MetricTrack:
    # {
    #   "責務": {"__init__": "空の項目を作る"},
    #   "処理": ["件数0、EWMAなし、空の直近窓を作る"],
    #   "引数": {"self": "作成中の項目", "keep_window": "分位点用の窓を持つか"},
    #   "戻り値": []
    # }
    def __init__(self, keep_window: bool) -> None:
        self.count = 0
        self.ewma: float | None = None
        self.clipped = 0
        self._window: deque[float] | None = (
            deque(maxlen=MAX_WINDOW) if keep_window else None
        )

    # {
    #   "責務": {"add": "1つの値を取り込み、EWMAと窓を更新する"},
    #   "処理": [
    #     "件数が MIN_SAMPLES 以上で clip が真なら、EWMA用の値を現在のEWMAの OUTLIER_FACTOR 倍で切り詰める",
    #     "EWMAを更新し、窓には切り詰めていない生の値を入れる"
    #   ],
    #   "引数": {"value": "0以上の有限な実数", "clip": "外れ値の切り詰めを行うか"},
    #   "戻り値": {"bool": "切り詰めたかどうか"}
    # }
    def add(self, value: float, clip: bool) -> bool:
        clipped = False
        if self.ewma is None:
            self.ewma = float(value)
        else:
            sample = float(value)
            if clip and self.count >= MIN_SAMPLES and self.ewma > 0:
                limit = self.ewma * OUTLIER_FACTOR
                if sample > limit:
                    sample = limit
                    clipped = True
            self.ewma = self.ewma + EWMA_ALPHA * (sample - self.ewma)
        self.count += 1
        if clipped:
            self.clipped += 1
        if self._window is not None:
            self._window.append(float(value))
        return clipped

    # {
    #   "責務": {"percentile": "直近窓から最近傍順位法で分位点を求める"},
    #   "処理": [
    #     "percent が整数（bool不可）で1以上100以下かを検査する",
    #     "窓の件数が MIN_SAMPLES 未満なら未知（None）を返す",
    #     "昇順に並べ、順位 ceil(percent×n/100) の値を返す（整数計算で誤差を避ける）"
    #   ],
    #   "引数": {"percent": "1以上100以下の整数（50 または 95）"},
    #   "戻り値": {"float | None": "分位点。少数標本や窓なしの時はNone"},
    #   "エラー": {"ValueError": "percent が整数でない、または範囲外"}
    # }
    def percentile(self, percent: int) -> float | None:
        if type(percent) is not int or not 1 <= percent <= 100:
            raise ValueError("percent must be an integer from 1 to 100")
        if self._window is None or len(self._window) < MIN_SAMPLES:
            return None
        ordered = sorted(self._window)
        size = len(ordered)
        rank = -(-percent * size // 100)
        index = min(max(rank - 1, 0), size - 1)
        return float(ordered[index])


# {
#   "責務": {"_Bucket": "1つの鍵の全項目と観測件数を保持する"},
#   "フィールド": {"observations": "受け入れた観測の件数", "metrics": "時間・資源の項目", "rates": "失敗率などの項目"}
# }
class _Bucket:
    # {
    #   "責務": {"__init__": "全項目を空で作る"},
    #   "処理": ["時間・資源の項目は窓付き、率の項目は窓なしで作る"],
    #   "引数": {"self": "作成中の鍵の統計"},
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.observations = 0
        self.metrics: dict[str, MetricTrack] = {
            name: MetricTrack(True) for name in COST_METRICS
        }
        self.rates: dict[str, MetricTrack] = {
            name: MetricTrack(False) for name in RATE_METRICS
        }


# {
#   "責務": {"CostPrior": "cold-startの事前値を、供給元と期限つきで表す"},
#   "フィールド": {
#     "values": "項目ごとの事前値（COST_METRICSの項目だけ、0以上の有限な実数）",
#     "source_id": "事前値の供給元の識別子（例: #222のprobe）",
#     "expires_at": "期限の時刻（注入された時計の単位と同じ）"
#   }
# }
@dataclass(frozen=True, slots=True)
class CostPrior:
    values: Mapping[str, float]
    source_id: str
    expires_at: float

    # {
    #   "責務": {"__post_init__": "事前値の項目・値・供給元・期限を検査する"},
    #   "処理": ["項目名が COST_METRICS に含まれるか、値が0以上の有限な実数か、期限が有限かを確かめ、値を複製する"],
    #   "引数": {"self": "構築中の事前値"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "項目名・値・識別子・期限が不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.source_id, "source_id")
        _require_finite(self.expires_at, "expires_at")
        copied: dict[str, float] = {}
        for name, value in self.values.items():
            if name not in COST_METRICS:
                raise ValueError(f"prior metric {name} is not supported")
            _require_nonnegative(value, name)
            copied[name] = value
        object.__setattr__(self, "values", MappingProxyType(copied))


# {
#   "責務": {"MetricSummary": "1項目の返り値（EWMA・分位点・件数・出どころ）を表す"},
#   "フィールド": {
#     "ewma": "指数移動平均（出どころの値。不明はNone）",
#     "p50": "中央値（実測が足りない時はNone）",
#     "p95": "95パーセンタイル（実測が足りない時はNone）",
#     "online_ewma": "実測だけの指数移動平均（事前値と混ぜない）",
#     "online_count": "実測の件数",
#     "source": "online・prior・unknown のいずれか"
#   }
# }
@dataclass(frozen=True, slots=True)
class MetricSummary:
    ewma: float | None
    p50: float | None
    p95: float | None
    online_ewma: float | None
    online_count: int
    source: str


# {
#   "責務": {"CostEstimate": "1つの鍵の推定結果（時間・資源・率）を表す"},
#   "フィールド": {
#     "key": "統計の鍵",
#     "observation_count": "受け入れた観測の件数",
#     "metrics": "時間・資源の項目ごとの要約",
#     "timeout_rate": "タイムアウトの率（EWMA。不明はNone）",
#     "failure_rate": "失敗の率（EWMA。不明はNone）"
#   }
# }
@dataclass(frozen=True, slots=True)
class CostEstimate:
    key: CostBucketKey
    observation_count: int
    metrics: Mapping[str, MetricSummary]
    timeout_rate: float | None
    failure_rate: float | None


# {
#   "責務": {"CostStatsTable": "鍵ごとのコスト統計を上限つきで保持し、推定を返す"},
#   "フィールド": {
#     "_clock": "注入された時計（秒を返す関数）",
#     "_buckets": "鍵ごとの統計",
#     "_priors": "鍵ごとの事前値（実測とは別）",
#     "_counters": "拒否・切り詰め・期限切れの件数"
#   }
# }
class CostStatsTable:
    # {
    #   "責務": {"__init__": "注入された時計で空の表を作る"},
    #   "処理": ["時計を保持し、統計・事前値・件数の入れ物を空で作る"],
    #   "引数": {"self": "作成中の表", "clock": "有限な実数の秒を返す関数"},
    #   "戻り値": []
    # }
    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._buckets: dict[CostBucketKey, _Bucket] = {}
        self._priors: dict[CostBucketKey, CostPrior] = {}
        self._counters = {
            "rejected_bucket_limit": 0,
            "rejected_prior_limit": 0,
            "clipped": 0,
            "expired_prior": 0,
        }

    # {
    #   "責務": {"_now": "注入された時計の現在値を有限な実数として読む"},
    #   "処理": ["時計を呼び、有限な実数か確かめる"],
    #   "引数": {"self": "表"},
    #   "戻り値": {"float": "現在の時刻（秒）"},
    #   "エラー": {"ValueError": "時計の値が有限な実数ではない"}
    # }
    def _now(self) -> float:
        value = self._clock()
        _require_finite(value, "clock")
        return float(value)

    # {
    #   "責務": {"record": "1回の観測を鍵の統計へ取り込む"},
    #   "処理": [
    #     "観測の鍵が未登録で上限に達していれば拒否して件数を数える",
    #     "時間・資源の値を項目ごとに取り込む（タイムアウトの wall_ms は打ち切り値なので入れない）",
    #     "タイムアウトと失敗のフラグを率の項目に取り込む"
    #   ],
    #   "引数": {"observation": "検査済みの観測"},
    #   "戻り値": {"str": "recorded または rejected_bucket_limit"},
    #   "エラー": {"ValueError": "観測の型が不正"}
    # }
    def record(self, observation: CostObservation) -> str:
        if not isinstance(observation, CostObservation):
            raise ValueError("observation must be a CostObservation")
        bucket = self._buckets.get(observation.key)
        if bucket is None:
            if len(self._buckets) >= MAX_BUCKETS:
                self._counters["rejected_bucket_limit"] += 1
                return REJECTED_BUCKET_LIMIT
            bucket = _Bucket()
            self._buckets[observation.key] = bucket
        bucket.observations += 1
        for name in COST_METRICS:
            value = getattr(observation, name)
            if value is None or (name == "wall_ms" and observation.timed_out):
                continue
            if bucket.metrics[name].add(value, clip=True):
                self._counters["clipped"] += 1
        bucket.rates["timeout_rate"].add(
            1.0 if observation.timed_out else 0.0, clip=False
        )
        bucket.rates["failure_rate"].add(1.0 if observation.failed else 0.0, clip=False)
        return RECORDED

    # {
    #   "責務": {"set_prior": "鍵の事前値を実測とは別の欄に登録する"},
    #   "処理": [
    #     "既に登録済みの鍵なら置き換え、新しい鍵で上限に達していれば拒否して件数を数える",
    #     "事前値は統計（EWMA・窓）へ書き込まない"
    #   ],
    #   "引数": {"key": "統計の鍵", "prior": "事前値"},
    #   "戻り値": {"bool": "登録できたか"},
    #   "エラー": {"ValueError": "鍵または事前値の型が不正"}
    # }
    def set_prior(self, key: CostBucketKey, prior: CostPrior) -> bool:
        _check_key_type(key)
        if not isinstance(prior, CostPrior):
            raise ValueError("prior must be a CostPrior")
        if key not in self._priors and len(self._priors) >= MAX_PRIORS:
            self._counters["rejected_prior_limit"] += 1
            return False
        self._priors[key] = prior
        return True

    # {
    #   "責務": {"invalidate_prior": "鍵の事前値を消す（版の変更時などに呼び出し側が使う）"},
    #   "処理": ["事前値があれば取り除く"],
    #   "引数": {"key": "統計の鍵"},
    #   "戻り値": {"bool": "消した事前値があったか"},
    #   "エラー": {"ValueError": "鍵の型が不正"}
    # }
    def invalidate_prior(self, key: CostBucketKey) -> bool:
        _check_key_type(key)
        return self._priors.pop(key, None) is not None

    # {
    #   "責務": {"estimate": "鍵の現在の推定値を、出どころつきで返す"},
    #   "処理": [
    #     "期限切れの事前値は取り除いて件数を数える",
    #     "項目ごとに、実測が MIN_SAMPLES 以上なら online、事前値が有効なら prior、1件以上の実測なら online、無ければ unknown とする",
    #     "実測の EWMA と件数は、出どころに関係なく別の欄に返す"
    #   ],
    #   "引数": {"key": "統計の鍵"},
    #   "戻り値": {"CostEstimate": "推定結果。未登録の鍵は件数0と未知"},
    #   "エラー": {"ValueError": "鍵の型が不正、または時計が不正"}
    # }
    def estimate(self, key: CostBucketKey) -> CostEstimate:
        _check_key_type(key)
        now = self._now()
        prior = self._priors.get(key)
        if prior is not None and now >= prior.expires_at:
            del self._priors[key]
            self._counters["expired_prior"] += 1
            prior = None
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _Bucket()
        metrics: dict[str, MetricSummary] = {}
        for name in COST_METRICS:
            track = bucket.metrics[name]
            metrics[name] = _summarize(track, prior, name)
        return CostEstimate(
            key=key,
            observation_count=bucket.observations,
            metrics=metrics,
            timeout_rate=bucket.rates["timeout_rate"].ewma,
            failure_rate=bucket.rates["failure_rate"].ewma,
        )

    # {
    #   "責務": {"bucket_count": "保持している鍵の数を返す"},
    #   "処理": ["統計の辞書の件数を返す"],
    #   "引数": {"self": "表"},
    #   "戻り値": {"int": "鍵の数（上限以下）"}
    # }
    def bucket_count(self) -> int:
        return len(self._buckets)

    # {
    #   "責務": {"counters": "拒否・切り詰め・期限切れの件数の写しを返す"},
    #   "処理": ["件数の辞書を複製して返す（内部の値を変えさせない）"],
    #   "引数": {"self": "表"},
    #   "戻り値": {"dict[str, int]": "件数の写し"}
    # }
    def counters(self) -> dict[str, int]:
        return dict(self._counters)


# {
#   "責務": {"_summarize": "1項目の実測と事前値から返り値を組み立てる"},
#   "処理": [
#     "実測が MIN_SAMPLES 以上なら実測の EWMA と分位点を返す（online）",
#     "実測が少なく事前値があれば、EWMAに事前値を入れ、分位点は未知にする（prior）",
#     "実測が1件以上なら実測のEWMAを返す（online、分位点は未知）",
#     "それ以外は未知にする（unknown）"
#   ],
#   "引数": {"track": "実測の項目", "prior": "期限内の事前値か None", "name": "項目名"},
#   "戻り値": {"MetricSummary": "項目の返り値"}
# }
def _summarize(track: MetricTrack, prior: CostPrior | None, name: str) -> MetricSummary:
    online_ewma = track.ewma
    online_count = track.count
    if online_count >= MIN_SAMPLES:
        return MetricSummary(
            ewma=online_ewma,
            p50=track.percentile(50),
            p95=track.percentile(95),
            online_ewma=online_ewma,
            online_count=online_count,
            source="online",
        )
    if prior is not None and name in prior.values:
        return MetricSummary(
            ewma=float(prior.values[name]),
            p50=None,
            p95=None,
            online_ewma=online_ewma,
            online_count=online_count,
            source="prior",
        )
    if online_count >= 1:
        return MetricSummary(
            ewma=online_ewma,
            p50=None,
            p95=None,
            online_ewma=online_ewma,
            online_count=online_count,
            source="online",
        )
    return MetricSummary(
        ewma=None,
        p50=None,
        p95=None,
        online_ewma=None,
        online_count=0,
        source="unknown",
    )
