"""Outcome由来の手法品質と校正不確実性を増分推定する（Issue #540）。

代理指標（Verifier・Action Safety・SelfCheck）と遅れて届く実結果（Outcome・手動訂正・Replayラベル）から、
区分（手法・問題種別・game・scene・risk）ごとの品質を推定する。実結果が届いた判断は、
同じ sample_id の代理指標を置き換える。自己申告の信頼度は品質に使わない。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite, sqrt

from ai_game_player.knowledge_scope import validate_identifier
from ai_game_player.method_reliability import MethodKey, TaskCategory

# {
#   "責務": {"定数": "増分推定の既定値と上限を1か所に置く"},
#   "処理": ["整数の固定小数で合計を持ち、増分と再構築の結果を厳密に一致させる"],
#   "フィールド": {"VALUE_SCALE": "値の固定小数の倍率", "ACTUAL_WEIGHT_UNITS": "実結果の重み（倍率1000）", "PROXY_WEIGHT_UNITS": "代理指標の重み（倍率1000）", "PRIOR_STRENGTH": "事前分布の疑似件数", "MAX_BUCKETS": "区分数の上限", "MAX_SAMPLES_PER_BUCKET": "区分内の標本数の上限", "MAX_PENDING": "実結果待ちの代理指標の上限", "PENDING_TTL_TURNS": "実結果を待つ期限（判断の順番の差）"}
# }
SCHEMA_VERSION = "method-quality/v1"
VALUE_SCALE = 1_000_000
ACTUAL_WEIGHT_UNITS = 1000
PROXY_WEIGHT_UNITS = 500
PRIOR_STRENGTH = 4.0
Z_95 = 1.96
MAX_BUCKETS = 64
MAX_SAMPLES_PER_BUCKET = 256
MAX_PENDING = 256
PENDING_TTL_TURNS = 1000
COUNTER_KEYS = (
    "added",
    "duplicate",
    "conflict",
    "replaced_proxy",
    "rejected_bucket_limit",
    "evicted",
    "evicted_pending",
    "expired",
    "actual_without_proxy",
)


# {
#   "責務": {"EvidenceType": "証拠の種類を、実結果か代理指標かの区別と合わせて表す"},
#   "フィールド": {"OUTCOME": "実結果（成功・進展・失敗など）", "MANUAL_CORRECTION": "手動訂正（実結果）", "REPLAY_LABEL": "Replayの正解ラベル（実結果）", "VERIFIER": "Decision Verifierの判定（代理指標）", "ACTION_SAFETY": "Action Safetyの結果（代理指標）", "SELF_CHECK": "SelfCheckの結果（代理指標）"}
# }
class EvidenceType(str, Enum):
    OUTCOME = "outcome"
    MANUAL_CORRECTION = "manual_correction"
    REPLAY_LABEL = "replay_label"
    VERIFIER = "verifier"
    ACTION_SAFETY = "action_safety"
    SELF_CHECK = "self_check"

    # {
    #   "責務": {"is_actual": "この証拠が遅れて届く実結果かを返す"},
    #   "処理": ["実結果の種類の集合に含まれるかを見る"],
    #   "引数": {"self": "証拠の種類"},
    #   "戻り値": {"bool": "実結果なら真、代理指標なら偽"}
    # }
    @property
    def is_actual(self) -> bool:
        return self in _ACTUAL_TYPES


_ACTUAL_TYPES = frozenset(
    {
        EvidenceType.OUTCOME,
        EvidenceType.MANUAL_CORRECTION,
        EvidenceType.REPLAY_LABEL,
    }
)

# {
#   "責務": {"LABEL_SCORES": "既知のラベルを0〜1の成功度へ写す表"},
#   "処理": ["成功1.0・進展0.5・失敗と無効果0.0、TRUST1.0・CAUTION0.5・REJECT0.0"],
#   "フィールド": {"キー": "(証拠の種類, ラベル)", "値": "0〜1の成功度"}
# }
LABEL_SCORES: dict[tuple[EvidenceType, str], float] = {
    (EvidenceType.OUTCOME, "success"): 1.0,
    (EvidenceType.OUTCOME, "progress"): 0.5,
    (EvidenceType.OUTCOME, "failure"): 0.0,
    (EvidenceType.OUTCOME, "no_effect"): 0.0,
    (EvidenceType.VERIFIER, "TRUST"): 1.0,
    (EvidenceType.VERIFIER, "CAUTION"): 0.5,
    (EvidenceType.VERIFIER, "REJECT"): 0.0,
}


# {
#   "責務": {"AddResult": "標本の投入結果を呼び出し側へ返す"},
#   "フィールド": {"ADDED": "新しく保存した", "DUPLICATE": "同じ標本が既にあり結果は変わらない", "CONFLICT": "同じ sample_id で別の値・区分が来た", "REPLACED_PROXY": "代理指標を実結果で置き換えた", "REJECTED_BUCKET_LIMIT": "区分数の上限で拒否した"}
# }
class AddResult(str, Enum):
    ADDED = "added"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"
    REPLACED_PROXY = "replaced_proxy"
    REJECTED_BUCKET_LIMIT = "rejected_bucket_limit"


# {
#   "責務": {"_require_unit": "0以上1以下の有限な実数だけを通す"},
#   "処理": ["bool・非数・無限大・範囲外を拒否する"],
#   "引数": {"value": "検査する値", "name": "エラー文に出す名前"},
#   "戻り値": {"float": "検査を通った値"},
#   "エラー": {"ValueError": "型または範囲が不正"}
# }
def _require_unit(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number")
    number = float(value)
    if not isfinite(number) or number < 0.0 or number > 1.0:
        raise ValueError(f"{name} must be finite and within [0, 1]")
    return number


# {
#   "責務": {"_require_turn": "判断の順番として0以上の整数だけを通す"},
#   "処理": ["bool を除く整数で0以上かを確かめる"],
#   "引数": {"value": "検査する値"},
#   "戻り値": {"int": "検査を通った値"},
#   "エラー": {"ValueError": "整数でない、または負"}
# }
def _require_turn(value: object) -> int:
    if isinstance(value, bool) or type(value) is not int or value < 0:
        raise ValueError("turn must be a non-negative int")
    return value


# {
#   "責務": {"score_for_label": "既知のラベルを0〜1の成功度へ写す"},
#   "処理": ["LABEL_SCORES を引き、未知のラベルは拒否する"],
#   "引数": {"evidence_type": "証拠の種類", "label": "ラベル文字列"},
#   "戻り値": {"float": "成功度"},
#   "エラー": {"ValueError": "表にないラベル"}
# }
def score_for_label(evidence_type: EvidenceType, label: str) -> float:
    try:
        return LABEL_SCORES[(evidence_type, label)]
    except KeyError as error:
        raise ValueError("unknown label for evidence type") from error


# {
#   "責務": {"BucketKey": "品質を分ける区分（手法・問題種別・game・scene・risk）を表す"},
#   "フィールド": {"method": "手法キー（提供元・モデルを含む）", "task": "問題種別", "game_id": "ゲーム", "scene_id": "場面", "risk_class": "リスク区分（既定はnone）"}
# }
@dataclass(frozen=True, slots=True)
class BucketKey:
    method: MethodKey
    task: TaskCategory
    game_id: str
    scene_id: str
    risk_class: str

    # {
    #   "責務": {"sort_key": "区分を決まった順に並べる鍵を返す"},
    #   "処理": ["手法・問題種別・game・scene・riskの順に文字列化する"],
    #   "引数": {"self": "区分"},
    #   "戻り値": {"tuple": "並べ替えの鍵"}
    # }
    def sort_key(self) -> tuple[str, ...]:
        return (
            self.method.method_id,
            self.method.method_version,
            self.method.source_id,
            self.method.model_id or "",
            self.task.value,
            self.game_id,
            self.scene_id,
            self.risk_class,
        )


# {
#   "責務": {"QualitySample": "判断1件の証拠（代理指標または実結果）を表す不変の標本"},
#   "フィールド": {"sample_id": "判断1件のID（代理指標と実結果を結ぶ）", "method": "手法キー", "task": "問題種別", "game_id/scene_id": "区分", "risk_class": "リスク区分", "evidence_type": "証拠の種類", "value": "0〜1の成功度", "turn": "判断の順番", "correlation_id": "同じ出所をまとめるID（省略時はsample_id）", "declared_confidence": "自己申告の信頼度（任意、品質には使わない）"}
# }
@dataclass(frozen=True, slots=True)
class QualitySample:
    sample_id: str
    method: MethodKey
    task: TaskCategory
    game_id: str
    scene_id: str
    evidence_type: EvidenceType
    value: float
    turn: int
    risk_class: str = "none"
    correlation_id: str | None = None
    declared_confidence: float | None = None

    # {
    #   "責務": {"__post_init__": "標本の全項目を検査する"},
    #   "処理": ["識別子・型・0〜1の範囲・判断の順番を確かめる"],
    #   "引数": {"self": "構築中の標本"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・識別子・範囲が不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.sample_id, "sample_id")
        if not isinstance(self.method, MethodKey):
            raise ValueError("method must be a MethodKey")
        if not isinstance(self.task, TaskCategory):
            raise ValueError("task must be a TaskCategory")
        if not isinstance(self.evidence_type, EvidenceType):
            raise ValueError("evidence_type must be an EvidenceType")
        validate_identifier(self.game_id, "game_id")
        validate_identifier(self.scene_id, "scene_id")
        validate_identifier(self.risk_class, "risk_class")
        _require_unit(self.value, "value")
        _require_turn(self.turn)
        if self.correlation_id is not None:
            validate_identifier(self.correlation_id, "correlation_id")
        if self.declared_confidence is not None:
            _require_unit(self.declared_confidence, "declared_confidence")

    # {
    #   "責務": {"bucket_key": "この標本が属する区分を返す"},
    #   "処理": ["標本の区分の項目から BucketKey を作る"],
    #   "引数": {"self": "標本"},
    #   "戻り値": {"BucketKey": "区分"}
    # }
    @property
    def bucket_key(self) -> BucketKey:
        return BucketKey(
            self.method, self.task, self.game_id, self.scene_id, self.risk_class
        )

    # {
    #   "責務": {"group_id": "相関グループのIDを返す"},
    #   "処理": ["correlation_id があればそれ、無ければ sample_id を返す"],
    #   "引数": {"self": "標本"},
    #   "戻り値": {"str": "相関グループのID"}
    # }
    @property
    def group_id(self) -> str:
        return self.correlation_id or self.sample_id

    # {
    #   "責務": {"value_units": "値を固定小数の整数にする"},
    #   "処理": ["VALUE_SCALE 倍して四捨五入し、増分計算を厳密にする"],
    #   "引数": {"self": "標本"},
    #   "戻り値": {"int": "固定小数の値"}
    # }
    @property
    def value_units(self) -> int:
        return round(self.value * VALUE_SCALE)

    # {
    #   "責務": {"weight_units": "証拠の重みを整数で返す"},
    #   "処理": ["実結果は ACTUAL_WEIGHT_UNITS、代理指標は PROXY_WEIGHT_UNITS"],
    #   "引数": {"self": "標本"},
    #   "戻り値": {"int": "重み（倍率1000）"}
    # }
    @property
    def weight_units(self) -> int:
        if self.evidence_type.is_actual:
            return ACTUAL_WEIGHT_UNITS
        return PROXY_WEIGHT_UNITS

    # {
    #   "責務": {"to_dict": "標本を保存できる辞書にする"},
    #   "処理": ["全フィールドを列とJSONで扱える形にする"],
    #   "引数": {"self": "標本"},
    #   "戻り値": {"dict": "標本の辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "sample_id": self.sample_id,
            "method": {
                "method_id": self.method.method_id,
                "method_version": self.method.method_version,
                "source_id": self.method.source_id,
                "model_id": self.method.model_id,
                "preprocessing_id": self.method.preprocessing_id,
            },
            "task": self.task.value,
            "game_id": self.game_id,
            "scene_id": self.scene_id,
            "risk_class": self.risk_class,
            "evidence_type": self.evidence_type.value,
            "value": self.value,
            "turn": self.turn,
            "correlation_id": self.correlation_id,
            "declared_confidence": self.declared_confidence,
        }


# {
#   "責務": {"MethodQualitySnapshot": "区分ごとの品質・不確実性・件数・偏りを別々の欄で保持する"},
#   "フィールド": {"quality": "品質（0〜1）", "uncertainty_sd": "品質の事後標準偏差", "interval_low/high": "約95%区間", "effective_samples": "有効件数（相関グループの重み合計）", "credibility": "有効件数の信頼性", "actual_count/proxy_count": "保存中の実結果・代理指標の件数", "proxy_bias": "代理指標と実結果の不一致率（対が無ければNone）", "calibration_gap": "自己申告信頼度と実結果の平均絶対差（品質には入らない）"}
# }
@dataclass(frozen=True, slots=True)
class MethodQualitySnapshot:
    key: BucketKey
    quality: float
    uncertainty_sd: float
    interval_low: float
    interval_high: float
    effective_samples: float
    credibility: float
    actual_count: int
    proxy_count: int
    proxy_bias: float | None
    calibration_gap: float | None


# {
#   "責務": {"_Bucket": "1区分の標本と、相関グループごとの代表・合計を保持する"},
#   "フィールド": {"key": "区分", "samples": "保存中の標本", "_groups": "相関グループごとの標本", "_contrib": "グループの代表の寄与（固定小数）", "weighted_sum/weight_total": "合計（増分更新）", "pair_count/disagree_count": "代理指標と実結果の対と不一致"}
# }
class _Bucket:
    # {
    #   "責務": {"__init__": "空の区分を作る"},
    #   "処理": ["空の標本・グループ・合計を用意する"],
    #   "引数": {"self": "区分", "key": "区分キー"},
    #   "戻り値": []
    # }
    def __init__(self, key: BucketKey) -> None:
        self.key = key
        self.samples: dict[str, QualitySample] = {}
        self._groups: dict[str, dict[str, QualitySample]] = {}
        self._contrib: dict[str, tuple[int, int]] = {}
        self.weighted_sum = 0
        self.weight_total = 0
        self.pair_count = 0
        self.disagree_count = 0

    # {
    #   "責務": {"add": "標本を保存し、そのグループの代表を更新する"},
    #   "処理": ["グループに入れ、代表の寄与を引いてから新しい寄与を足す"],
    #   "引数": {"self": "区分", "sample": "保存する標本"},
    #   "戻り値": []
    # }
    def add(self, sample: QualitySample) -> None:
        self.samples[sample.sample_id] = sample
        self._groups.setdefault(sample.group_id, {})[sample.sample_id] = sample
        self._refresh(sample.group_id)

    # {
    #   "責務": {"remove": "標本を外し、そのグループの代表を更新する"},
    #   "処理": ["グループから外し、空になったグループの寄与を消す"],
    #   "引数": {"self": "区分", "sample_id": "外す標本のID"},
    #   "戻り値": {"QualitySample": "外した標本"}
    # }
    def remove(self, sample_id: str) -> QualitySample:
        sample = self.samples.pop(sample_id)
        group = self._groups[sample.group_id]
        del group[sample_id]
        self._refresh(sample.group_id)
        return sample

    # {
    #   "責務": {"oldest": "最も古い標本を返す"},
    #   "処理": ["判断の順番、同じなら sample_id が小さい方を選ぶ"],
    #   "引数": {"self": "区分"},
    #   "戻り値": {"QualitySample": "最も古い標本"}
    # }
    def oldest(self) -> QualitySample:
        return min(self.samples.values(), key=lambda s: (s.turn, s.sample_id))

    # {
    #   "責務": {"_refresh": "1グループの代表の寄与を再計算し、合計を増分更新する"},
    #   "処理": ["重み最大、同じなら新しい順番、同じなら sample_id の標本を代表にする", "旧寄与を引き、新寄与を足す"],
    #   "引数": {"self": "区分", "group_id": "相関グループのID"},
    #   "戻り値": []
    # }
    def _refresh(self, group_id: str) -> None:
        old_value, old_weight = self._contrib.pop(group_id, (0, 0))
        self.weighted_sum -= old_value
        self.weight_total -= old_weight
        group = self._groups.get(group_id)
        if not group:
            self._groups.pop(group_id, None)
            return
        representative = max(
            group.values(),
            key=lambda s: (s.weight_units, s.turn, s.sample_id),
        )
        weight = representative.weight_units
        contribution = representative.value_units * weight
        self._contrib[group_id] = (contribution, weight)
        self.weighted_sum += contribution
        self.weight_total += weight


# {
#   "責務": {"MethodQualityLedger": "区分ごとの品質を、上限付きで増分に推定し、実結果で代理指標を補正する"},
#   "フィールド": {"_buckets": "区分ごとの状態", "_locate": "保存中の sample_id から区分への索引", "_pending": "実結果待ちの代理指標（sample_id→判断の順番）", "counters": "追い出し・拒否・期限切れなどの件数"}
# }
class MethodQualityLedger:
    # {
    #   "責務": {"__init__": "空の台帳を作る"},
    #   "処理": ["区分・索引・保留・件数を空で用意する"],
    #   "引数": {"self": "台帳"},
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self._buckets: dict[BucketKey, _Bucket] = {}
        self._locate: dict[str, BucketKey] = {}
        self._pending: dict[str, int] = {}
        self.counters: dict[str, int] = dict.fromkeys(COUNTER_KEYS, 0)

    # {
    #   "責務": {"add_observation": "証拠を1件投入し、実結果なら同じ sample_id の代理指標を置き換える"},
    #   "処理": ["新規は上限を確かめて保存する", "同じ sample_id は冪等・競合・置換を判定する", "件数を counters に記録する"],
    #   "引数": {"self": "台帳", "sample": "投入する標本"},
    #   "戻り値": {"AddResult": "投入の結果"},
    #   "エラー": {"ValueError": "標本の型が不正（QualitySampleの検査を通した標本のみ）"}
    # }
    def add_observation(self, sample: QualitySample) -> AddResult:
        if not isinstance(sample, QualitySample):
            raise ValueError("sample must be a QualitySample")
        existing_key = self._locate.get(sample.sample_id)
        if existing_key is None:
            return self._add_new(sample)
        if existing_key != sample.bucket_key:
            self.counters["conflict"] += 1
            return AddResult.CONFLICT
        bucket = self._buckets[existing_key]
        old = bucket.samples[sample.sample_id]
        if not sample.evidence_type.is_actual:
            self.counters["duplicate"] += 1
            return AddResult.DUPLICATE
        if old.evidence_type.is_actual:
            if old.value_units == sample.value_units:
                self.counters["duplicate"] += 1
                return AddResult.DUPLICATE
            self.counters["conflict"] += 1
            return AddResult.CONFLICT
        return self._replace_proxy(bucket, old, sample)

    # {
    #   "責務": {"_add_new": "保存されていない標本を、上限を守って保存する"},
    #   "処理": ["区分数の上限を確かめる", "区分内の上限を超えたら最も古い標本を追い出す", "代理指標は保留に入れ、保留の上限を守る"],
    #   "引数": {"self": "台帳", "sample": "新しい標本"},
    #   "戻り値": {"AddResult": "ADDEDまたはREJECTED_BUCKET_LIMIT"}
    # }
    def _add_new(self, sample: QualitySample) -> AddResult:
        key = sample.bucket_key
        bucket = self._buckets.get(key)
        if bucket is None:
            if len(self._buckets) >= MAX_BUCKETS:
                self.counters["rejected_bucket_limit"] += 1
                return AddResult.REJECTED_BUCKET_LIMIT
            bucket = _Bucket(key)
            self._buckets[key] = bucket
        if len(bucket.samples) >= MAX_SAMPLES_PER_BUCKET:
            self._forget(bucket.oldest().sample_id, bucket)
            self.counters["evicted"] += 1
        if sample.evidence_type.is_actual:
            self.counters["actual_without_proxy"] += 1
        else:
            if len(self._pending) >= MAX_PENDING:
                self._evict_oldest_pending()
            self._pending[sample.sample_id] = sample.turn
        bucket.add(sample)
        self._locate[sample.sample_id] = key
        self.counters["added"] += 1
        return AddResult.ADDED

    # {
    #   "責務": {"_replace_proxy": "代理指標を実結果で置き換え、代理指標の偏りを数える"},
    #   "処理": ["代理指標を外し、実結果を入れる", "値が同じ側かを数えて偏りに加える", "保留から外す"],
    #   "引数": {"self": "台帳", "bucket": "区分", "old": "代理指標", "actual": "実結果"},
    #   "戻り値": {"AddResult": "REPLACED_PROXY"}
    # }
    def _replace_proxy(
        self, bucket: _Bucket, old: QualitySample, actual: QualitySample
    ) -> AddResult:
        bucket.remove(old.sample_id)
        bucket.add(actual)
        bucket.pair_count += 1
        if (old.value >= 0.5) != (actual.value >= 0.5):
            bucket.disagree_count += 1
        self._pending.pop(actual.sample_id, None)
        self.counters["replaced_proxy"] += 1
        return AddResult.REPLACED_PROXY

    # {
    #   "責務": {"_forget": "保存中の標本を区分と索引から外す"},
    #   "処理": ["区分から外し、索引と保留からも消す"],
    #   "引数": {"self": "台帳", "sample_id": "外す標本のID", "bucket": "区分"},
    #   "戻り値": []
    # }
    def _forget(self, sample_id: str, bucket: _Bucket) -> None:
        bucket.remove(sample_id)
        self._locate.pop(sample_id, None)
        self._pending.pop(sample_id, None)

    # {
    #   "責務": {"_evict_oldest_pending": "保留の上限を守るため、最も古い代理指標を追い出す"},
    #   "処理": ["判断の順番の最小を選び、区分から外して件数を数える"],
    #   "引数": {"self": "台帳"},
    #   "戻り値": []
    # }
    def _evict_oldest_pending(self) -> None:
        sample_id = min(self._pending, key=lambda s: (self._pending[s], s))
        self._forget(sample_id, self._buckets[self._locate[sample_id]])
        self.counters["evicted_pending"] += 1

    # {
    #   "責務": {"expire_pending": "実結果が届かないまま期限を過ぎた代理指標を消し、件数を数える"},
    #   "処理": ["現在の判断の順番との差が PENDING_TTL_TURNS を超えたものを外す"],
    #   "引数": {"self": "台帳", "now_turn": "現在の判断の順番"},
    #   "戻り値": {"int": "期限切れにした件数"}
    # }
    def expire_pending(self, now_turn: int) -> int:
        _require_turn(now_turn)
        stale = [
            sample_id
            for sample_id, turn in self._pending.items()
            if now_turn - turn > PENDING_TTL_TURNS
        ]
        for sample_id in stale:
            self._forget(sample_id, self._buckets[self._locate[sample_id]])
        self.counters["expired"] += len(stale)
        return len(stale)

    # {
    #   "責務": {"snapshot": "1区分の品質・不確実性・件数・偏りを返す"},
    #   "処理": ["固定小数の合計から品質と事後分散を計算する", "実結果・代理指標・校正の差を数える"],
    #   "引数": {"self": "台帳", "key": "区分"},
    #   "戻り値": {"MethodQualitySnapshot | None": "区分が無ければNone"}
    # }
    def snapshot(self, key: BucketKey) -> MethodQualitySnapshot | None:
        bucket = self._buckets.get(key)
        if bucket is None:
            return None
        return _snapshot_of(bucket)

    # {
    #   "責務": {"snapshots": "全区分の品質を決まった順に返す"},
    #   "処理": ["区分の並べ替え鍵で並べて snapshot を作る"],
    #   "引数": {"self": "台帳"},
    #   "戻り値": {"list": "MethodQualitySnapshotの列"}
    # }
    def snapshots(self) -> list[MethodQualitySnapshot]:
        keys = sorted(self._buckets, key=BucketKey.sort_key)
        return [_snapshot_of(self._buckets[key]) for key in keys]

    # {
    #   "責務": {"rebuild": "保存中の標本から区分の合計を全件で計算し直す"},
    #   "処理": ["区分ごとに標本を入れ直し、偏りの件数は保つ"],
    #   "引数": {"self": "台帳"},
    #   "戻り値": []
    # }
    def rebuild(self) -> None:
        for key, bucket in list(self._buckets.items()):
            fresh = _Bucket(key)
            for sample in sorted(bucket.samples.values(), key=lambda s: s.sample_id):
                fresh.add(sample)
            fresh.pair_count = bucket.pair_count
            fresh.disagree_count = bucket.disagree_count
            self._buckets[key] = fresh

    # {
    #   "責務": {"to_dict": "台帳を保存できる辞書にする"},
    #   "処理": ["区分ごとに偏りの件数と標本を決まった順に並べる"],
    #   "引数": {"self": "台帳"},
    #   "戻り値": {"dict": "schema・件数・区分を含む辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        buckets = []
        for key in sorted(self._buckets, key=BucketKey.sort_key):
            bucket = self._buckets[key]
            buckets.append(
                {
                    "key": _key_to_dict(key),
                    "pair_count": bucket.pair_count,
                    "disagree_count": bucket.disagree_count,
                    "samples": [
                        bucket.samples[sid].to_dict() for sid in sorted(bucket.samples)
                    ],
                }
            )
        return {
            "schema": SCHEMA_VERSION,
            "counters": dict(self.counters),
            "buckets": buckets,
        }

    # {
    #   "責務": {"from_dict": "to_dictの出力から台帳を再構築する"},
    #   "処理": ["schemaを確かめ、標本を入れ直して合計を作り、偏りの件数を戻す"],
    #   "引数": {"data": "to_dictの出力"},
    #   "戻り値": {"MethodQualityLedger": "再構築した台帳"},
    #   "エラー": {"ValueError": "schemaや項目が不正"}
    # }
    @classmethod
    def from_dict(cls, data: dict[str, object]) -> MethodQualityLedger:
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
            raise ValueError("unsupported method quality schema")
        ledger = cls()
        for item in data["buckets"]:  # type: ignore[index]
            for raw in item["samples"]:
                result = ledger.add_observation(_sample_from_dict(raw))
                if result is not AddResult.ADDED:
                    raise ValueError("stored samples must be restorable")
            bucket = ledger._buckets[_key_from_dict(item["key"])]
            bucket.pair_count = int(item["pair_count"])
            bucket.disagree_count = int(item["disagree_count"])
        ledger.counters = {k: int(data["counters"][k]) for k in COUNTER_KEYS}  # type: ignore[index]
        return ledger


# {
#   "責務": {"_snapshot_of": "区分の状態から品質の欄を作る"},
#   "処理": ["事前分布と固定小数の合計から品質と事後分散を計算し、校正の差の平均を出す"],
#   "引数": {"bucket": "区分"},
#   "戻り値": {"MethodQualitySnapshot": "区分の品質"}
# }
def _snapshot_of(bucket: _Bucket) -> MethodQualitySnapshot:
    prior = PRIOR_STRENGTH / 2.0
    successes = prior + bucket.weighted_sum / (VALUE_SCALE * ACTUAL_WEIGHT_UNITS)
    total = 2 * prior + bucket.weight_total / ACTUAL_WEIGHT_UNITS
    alpha = successes
    beta = total - successes
    quality = alpha / (alpha + beta)
    variance = alpha * beta / ((alpha + beta) ** 2 * (alpha + beta + 1.0))
    spread = Z_95 * sqrt(variance)
    effective = bucket.weight_total / ACTUAL_WEIGHT_UNITS
    gaps = [
        abs(s.declared_confidence - s.value)
        for s in bucket.samples.values()
        if s.declared_confidence is not None and s.evidence_type.is_actual
    ]
    actual_count = sum(1 for s in bucket.samples.values() if s.evidence_type.is_actual)
    return MethodQualitySnapshot(
        key=bucket.key,
        quality=round(quality, 6),
        uncertainty_sd=round(sqrt(variance), 6),
        interval_low=round(max(0.0, quality - spread), 6),
        interval_high=round(min(1.0, quality + spread), 6),
        effective_samples=round(effective, 6),
        credibility=round(effective / (effective + PRIOR_STRENGTH), 6),
        actual_count=actual_count,
        proxy_count=len(bucket.samples) - actual_count,
        proxy_bias=(
            None
            if bucket.pair_count == 0
            else round(bucket.disagree_count / bucket.pair_count, 6)
        ),
        calibration_gap=None if not gaps else round(sum(gaps) / len(gaps), 6),
    )


# {
#   "責務": {"_key_to_dict": "区分キーを辞書にする"},
#   "処理": ["手法・問題種別・区分の項目を並べる"],
#   "引数": {"key": "区分キー"},
#   "戻り値": {"dict": "区分キーの辞書"}
# }
def _key_to_dict(key: BucketKey) -> dict[str, object]:
    return {
        "method": {
            "method_id": key.method.method_id,
            "method_version": key.method.method_version,
            "source_id": key.method.source_id,
            "model_id": key.method.model_id,
            "preprocessing_id": key.method.preprocessing_id,
        },
        "task": key.task.value,
        "game_id": key.game_id,
        "scene_id": key.scene_id,
        "risk_class": key.risk_class,
    }


# {
#   "責務": {"_key_from_dict": "辞書から区分キーを戻す"},
#   "処理": ["手法・問題種別を列挙型と手法キーに戻す"],
#   "引数": {"data": "区分キーの辞書"},
#   "戻り値": {"BucketKey": "区分キー"}
# }
def _key_from_dict(data: dict[str, object]) -> BucketKey:
    method = data["method"]
    return BucketKey(
        MethodKey(
            method["method_id"],  # type: ignore[index]
            method["method_version"],  # type: ignore[index]
            method["source_id"],  # type: ignore[index]
            method["model_id"],  # type: ignore[index]
            method["preprocessing_id"],  # type: ignore[index]
        ),
        TaskCategory(data["task"]),
        data["game_id"],  # type: ignore[arg-type]
        data["scene_id"],  # type: ignore[arg-type]
        data["risk_class"],  # type: ignore[arg-type]
    )


# {
#   "責務": {"_sample_from_dict": "辞書から標本を戻す"},
#   "処理": ["手法・種別・問題種別を列挙型に戻し、QualitySampleの検査を通す"],
#   "引数": {"data": "標本の辞書"},
#   "戻り値": {"QualitySample": "標本"},
#   "エラー": {"ValueError": "項目が不正"}
# }
def _sample_from_dict(data: dict[str, object]) -> QualitySample:
    method = data["method"]
    return QualitySample(
        sample_id=data["sample_id"],  # type: ignore[arg-type]
        method=MethodKey(
            method["method_id"],  # type: ignore[index]
            method["method_version"],  # type: ignore[index]
            method["source_id"],  # type: ignore[index]
            method["model_id"],  # type: ignore[index]
            method["preprocessing_id"],  # type: ignore[index]
        ),
        task=TaskCategory(data["task"]),
        game_id=data["game_id"],  # type: ignore[arg-type]
        scene_id=data["scene_id"],  # type: ignore[arg-type]
        risk_class=data["risk_class"],  # type: ignore[arg-type]
        evidence_type=EvidenceType(data["evidence_type"]),
        value=data["value"],  # type: ignore[arg-type]
        turn=data["turn"],  # type: ignore[arg-type]
        correlation_id=data["correlation_id"],  # type: ignore[arg-type]
        declared_confidence=data["declared_confidence"],  # type: ignore[arg-type]
    )
