"""汎用評価の信号 v2 の契約を定義します。

ゲーム名に依存せず、測った値・出所・確からしさを検証して保持します。
良し悪しの判断は持たせません。判断は後続の評価・判断機が行います。
"""

import re
from dataclasses import dataclass
from enum import Enum
from math import isfinite

# 信号と軸の識別子の形式です。fullmatch で使い、末尾の改行も拒否します。
KEY_PATTERN = re.compile(r"[a-z][a-z0-9_.-]{1,127}")
# 単位の識別子の形式です。
UNIT_PATTERN = re.compile(r"[a-z][a-z0-9_.-]{1,63}")
# CATEGORY の値の形式です。空白や改行を含まないため、生テキストを命令として通しません。
CATEGORY_PATTERN = re.compile(r"[a-z0-9_.-]{1,128}")
# 文字列項目の最大の長さです。
TEXT_MAX_LENGTH = 256
# VECTOR の要素数の上限です。
MAX_VECTOR_LENGTH = 16
# evidence_refs の件数の上限です。
MAX_EVIDENCE_REFS = 16
# 1 step に入れる信号の件数の上限です。超えたら切り捨てず例外にします。
MAX_SIGNALS_PER_STEP = 128
# 生の入力データ（JSON）の大きさの上限です（64KiB）。
MAX_RAW_PAYLOAD_BYTES = 64 * 1024


# {
#   "責務": {"SignalKind": "信号の値の種類を表す"},
#   "フィールド": {"NUMERIC": "有限の数値", "BOOLEAN": "真偽値", "CATEGORY": "識別子の文字列", "VECTOR": "有限の数値のtuple"}
# }
class SignalKind(Enum):
    """信号の値の種類を表します。"""

    NUMERIC = "NUMERIC"
    BOOLEAN = "BOOLEAN"
    CATEGORY = "CATEGORY"
    VECTOR = "VECTOR"


# {
#   "責務": {"Availability": "値がどの経路で得られたかを表す"},
#   "フィールド": {"OBSERVED": "観測した値", "INFERRED": "推測した値", "PREDICTED": "予測した値", "UNKNOWN": "未知（値はNone）", "UNOBSERVABLE": "観測できない（値はNone）"}
# }
class Availability(Enum):
    """値がどの経路で得られたかを表します。"""

    OBSERVED = "OBSERVED"
    INFERRED = "INFERRED"
    PREDICTED = "PREDICTED"
    UNKNOWN = "UNKNOWN"
    UNOBSERVABLE = "UNOBSERVABLE"


# {
#   "責務": {"ConfidenceKind": "信頼度の由来を表す"},
#   "フィールド": {"UNASSESSED": "評価していない（信頼度はNone）", "HEURISTIC": "経験則による", "CALIBRATED": "較正済み（較正 producer が必要）"}
# }
class ConfidenceKind(Enum):
    """信頼度の由来を表します。"""

    UNASSESSED = "UNASSESSED"
    HEURISTIC = "HEURISTIC"
    CALIBRATED = "CALIBRATED"


# {
#   "責務": {"EvaluationCapacityError": "容量超過を表す例外。切り捨てず、分割して再評価が必要なことを伝える"},
#   "フィールド": {"reason": "例外の理由の識別子。固定値 capacity_exceeded"}
# }
class EvaluationCapacityError(ValueError):
    """容量超過の例外です。"""

    reason = "capacity_exceeded"


# {
#   "責務": {"ValidationResult": "契約検査の合否と理由を不変に保持する"},
#   "フィールド": {
#     "accepted": "合格ならTrue",
#     "reasons": "不合格の理由の文字列タプル。合格なら空"
#   }
# }
@dataclass(frozen=True, slots=True)
class ValidationResult:
    """契約検査の結果です。"""

    accepted: bool
    reasons: tuple[str, ...] = ()


# {
#   "責務": {"_is_finite_number": "bool を除く有限の実数かを判定する"},
#   "処理": ["型が int か float かを調べる（bool は型が bool なので除かれる）", "有限かを調べる"],
#   "引数": {"value": "検査する値"},
#   "戻り値": {"ok": "有限の int/float ならTrue"}
# }
def _is_finite_number(value: object) -> bool:
    """有限の数値かを判定します。"""
    return type(value) in (int, float) and isfinite(value)


# {
#   "責務": {"_check_text": "文字列項目の必須・形式・長さを検査する"},
#   "処理": ["str かを調べる", "必須なら空でないかを調べる", "正規表現で完全一致を調べる", "長さを調べる"],
#   "引数": {
#     "name": "項目名（エラー文に使う）",
#     "value": "検査する値",
#     "pattern": "完全一致させる正規表現。None なら形式を問わない",
#     "required": "Noneを禁止するならTrue"
#   },
#   "戻り値": []
# }
def _check_text(
    name: str, value: object, pattern: re.Pattern[str] | None, required: bool
) -> None:
    """文字列項目を検査し、違反があれば ValueError にします。"""
    if value is None and not required:
        return
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    if len(value) > TEXT_MAX_LENGTH:
        raise ValueError(f"{name} is too long")
    if pattern is not None and not pattern.fullmatch(value):
        raise ValueError(f"{name} has an invalid format")


# {
#   "責務": {"_check_int": "非負の整数項目を検査する"},
#   "処理": ["bool を除く int かを調べる", "0以上かを調べる", "Noneを許すかを見る"],
#   "引数": {
#     "name": "項目名（エラー文に使う）",
#     "value": "検査する値",
#     "required": "Noneを禁止するならTrue"
#   },
#   "戻り値": []
# }
def _check_int(name: str, value: object, required: bool) -> None:
    """非負の整数項目を検査し、違反があれば ValueError にします。"""
    if value is None and not required:
        return
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")


# {
#   "責務": {"_check_value": "信号の種類に合う値かを検査する"},
#   "処理": [
#     "Noneなら検査を終える",
#     "NUMERICは有限の数値（bool除く）かを調べる",
#     "BOOLEANはbool型かを調べる",
#     "CATEGORYは識別子の文字種かを調べる",
#     "VECTORはtupleで長さ1から16の有限の数値かを調べる"
#   ],
#   "引数": {"kind": "信号の種類", "value": "検査する値"},
#   "戻り値": []
# }
def _check_value(kind: SignalKind, value: object) -> None:
    """信号の値を種類に従って検査し、違反があれば ValueError にします。"""
    if value is None:
        return
    if kind is SignalKind.NUMERIC:
        if not _is_finite_number(value):
            raise ValueError("NUMERIC value must be a finite number (bool is rejected)")
    elif kind is SignalKind.BOOLEAN:
        if type(value) is not bool:
            raise ValueError("BOOLEAN value must be bool")
    elif kind is SignalKind.CATEGORY:
        if not isinstance(value, str) or not CATEGORY_PATTERN.fullmatch(value):
            raise ValueError("CATEGORY value must match the enum-like pattern")
    elif kind is SignalKind.VECTOR:
        if type(value) is not tuple or not 1 <= len(value) <= MAX_VECTOR_LENGTH:
            raise ValueError("VECTOR value must be a tuple of 1 to 16 items")
        if not all(_is_finite_number(item) for item in value):
            raise ValueError("VECTOR items must be finite numbers (bool is rejected)")


# {
#   "責務": {"_check_confidence": "信頼度の種類と値の組み合わせを検査する"},
#   "処理": ["UNASSESSEDなら値がNoneかを調べる", "それ以外は有限で0から1の数かを調べる"],
#   "引数": {"kind": "信頼度の由来", "value": "信頼度の値"},
#   "戻り値": []
# }
def _check_confidence(kind: ConfidenceKind, value: object) -> None:
    """信頼度を検査し、違反があれば ValueError にします。"""
    if kind is ConfidenceKind.UNASSESSED:
        if value is not None:
            raise ValueError("UNASSESSED confidence must be None")
        return
    if not _is_finite_number(value) or not 0.0 <= value <= 1.0:
        raise ValueError("confidence must be a finite number between 0 and 1")


# {
#   "責務": {"_check_refs": "根拠参照の件数と各要素を検査する"},
#   "処理": ["tupleかを調べる", "件数の上限を調べる", "各要素が空でない文字列かを調べる"],
#   "引数": {"refs": "根拠参照のtuple"},
#   "戻り値": []
# }
def _check_refs(refs: object) -> None:
    """根拠参照を検査し、違反があれば ValueError にします。"""
    if type(refs) is not tuple or len(refs) > MAX_EVIDENCE_REFS:
        raise ValueError("evidence_refs must be a tuple of at most 16 items")
    for ref in refs:
        _check_text("evidence_ref", ref, None, required=True)


# {
#   "責務": {"EvaluationSignalV2": "1件の測定値を、型・値域・出所・世代つきで不変に保持する"},
#   "フィールド": {
#     "key": "名前空間つき識別子（例 state.health）",
#     "kind": "値の種類",
#     "value": "値。数値・bool・文字列・有限数のtuple。未知・非観測は None",
#     "availability": "値の経路（OBSERVED・INFERRED・PREDICTED・UNKNOWN・UNOBSERVABLE）",
#     "observation_ref": "ホストが付与する観測の参照",
#     "session_id": "ホストが付与するセッション識別子",
#     "target_id": "ホストが付与する対象の識別子",
#     "source_generation": "入力源の世代（0以上）",
#     "run_generation": "実行の世代（0以上）",
#     "unit": "単位の識別子",
#     "confidence_kind": "信頼度の由来",
#     "producer_id": "測定した処理の識別子",
#     "producer_version": "測定した処理の版",
#     "frame_sequence": "フレーム番号（任意、0以上）",
#     "clock_id": "時計の識別子（任意）",
#     "captured_ns": "取得時刻のナノ秒（任意、0以上）",
#     "entity_ref": "対象の実体の参照（任意）",
#     "region_ref": "画面の領域の参照（任意）",
#     "confidence": "信頼度（0から1）。UNASSESSED のときは None",
#     "correlation_group": "同じ元データ由来の信号をまとめる識別子（任意）",
#     "evidence_refs": "根拠参照のtuple（16件まで）"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvaluationSignalV2:
    """測定値1件の契約です。生成時に全項目を検査し、違反があれば ValueError にします。"""

    key: str
    kind: SignalKind
    value: object
    availability: Availability
    observation_ref: str
    session_id: str
    target_id: str
    source_generation: int
    run_generation: int
    unit: str
    confidence_kind: ConfidenceKind
    producer_id: str
    producer_version: str
    frame_sequence: int | None = None
    clock_id: str | None = None
    captured_ns: int | None = None
    entity_ref: str | None = None
    region_ref: str | None = None
    confidence: float | None = None
    correlation_group: str | None = None
    evidence_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """全項目を検査します。値は書き換えず、検証だけを行います。"""
        _check_text("key", self.key, KEY_PATTERN, required=True)
        _check_text("unit", self.unit, UNIT_PATTERN, required=True)
        _check_text("observation_ref", self.observation_ref, None, required=True)
        _check_text("session_id", self.session_id, None, required=True)
        _check_text("target_id", self.target_id, None, required=True)
        _check_text("producer_id", self.producer_id, None, required=True)
        _check_text("producer_version", self.producer_version, None, required=True)
        _check_text("clock_id", self.clock_id, None, required=False)
        _check_text("entity_ref", self.entity_ref, None, required=False)
        _check_text("region_ref", self.region_ref, None, required=False)
        _check_text("correlation_group", self.correlation_group, None, required=False)
        if not isinstance(self.kind, SignalKind):
            raise ValueError("kind must be a SignalKind")
        if not isinstance(self.availability, Availability):
            raise ValueError("availability must be an Availability")
        if not isinstance(self.confidence_kind, ConfidenceKind):
            raise ValueError("confidence_kind must be a ConfidenceKind")
        _check_int("source_generation", self.source_generation, required=True)
        _check_int("run_generation", self.run_generation, required=True)
        _check_int("frame_sequence", self.frame_sequence, required=False)
        _check_int("captured_ns", self.captured_ns, required=False)
        _check_value(self.kind, self.value)
        if self.availability in (Availability.UNKNOWN, Availability.UNOBSERVABLE):
            if self.value is not None:
                raise ValueError("UNKNOWN and UNOBSERVABLE must have value None")
        elif self.value is None:
            raise ValueError("OBSERVED, INFERRED and PREDICTED must have a value")
        _check_confidence(self.confidence_kind, self.confidence)
        _check_refs(self.evidence_refs)


# {
#   "責務": {"signal_identity": "同じ値を区別する識別子を作る。観測と予測は別の識別子になる"},
#   "処理": ["key・availability・producer・対象・実体・領域を組にする"],
#   "引数": {"signal": "識別子を作る信号"},
#   "戻り値": {"identity": "識別子のタプル"}
# }
def signal_identity(signal: EvaluationSignalV2) -> tuple[object, ...]:
    """信号の識別子を返します。"""
    return (
        signal.key,
        signal.availability,
        signal.producer_id,
        signal.target_id,
        signal.entity_ref,
        signal.region_ref,
    )


# {
#   "責務": {"SignalStep": "1 step の信号をまとめ、世代・frame・容量の違反を拒否して保持する"},
#   "フィールド": {"signals": "信号のtuple（128件まで）。同じ世代・同じframeに揃える"}
# }
@dataclass(frozen=True, slots=True)
class SignalStep:
    """1 step の信号の集まりです。切り捨てず、違反は例外にします。"""

    signals: tuple[EvaluationSignalV2, ...]

    def __post_init__(self) -> None:
        """容量・型・世代・frame・識別子の重複を検査します。"""
        if type(self.signals) is not tuple:
            raise ValueError("signals must be a tuple")
        if len(self.signals) > MAX_SIGNALS_PER_STEP:
            raise EvaluationCapacityError(
                "signals per step exceed 128; split and re-evaluate"
            )
        if not all(isinstance(signal, EvaluationSignalV2) for signal in self.signals):
            raise ValueError("signals must contain EvaluationSignalV2 only")
        if len({signal.source_generation for signal in self.signals}) > 1:
            raise ValueError("source_generation differs within one step")
        if len({signal.run_generation for signal in self.signals}) > 1:
            raise ValueError("run_generation differs within one step")
        if len({signal.frame_sequence for signal in self.signals}) > 1:
            raise ValueError("frame_sequence differs within one step")
        identities = [signal_identity(signal) for signal in self.signals]
        if len(set(identities)) != len(identities):
            raise ValueError("duplicate signal identity within one step")

    # {
    #   "責務": {"frame_sequence": "step の frame 番号を返す"},
    #   "処理": ["信号があれば先頭の frame 番号を返す", "信号がなければ None を返す"],
    #   "引数": [],
    #   "戻り値": {"frame": "frame 番号。信号がなければ None"}
    # }
    def frame_sequence(self) -> int | None:
        """step の frame 番号を返します。信号がなければ None を返します。"""
        return self.signals[0].frame_sequence if self.signals else None


# {
#   "責務": {"check_frame_order": "step の frame 番号が直前より戻っていないかを検査する"},
#   "処理": ["直前の番号がNoneなら受け入れる", "step の番号がNoneなら受け入れる", "直前より小さければ拒否する"],
#   "引数": {
#     "last_frame_sequence": "保存済みの直前の frame 番号。未保存なら None",
#     "step": "検査する step"
#   },
#   "戻り値": {"result": "合格の ValidationResult"},
#   "エラー": {"ValueError": "frame 番号が逆行したとき"}
# }
def check_frame_order(
    last_frame_sequence: int | None, step: SignalStep
) -> ValidationResult:
    """frame の逆行を拒否し、問題がなければ合格を返します。"""
    current = step.frame_sequence()
    if last_frame_sequence is None or current is None:
        return ValidationResult(accepted=True)
    if current < last_frame_sequence:
        raise ValueError("frame_sequence regressed; the step is not saved")
    return ValidationResult(accepted=True)


# {
#   "責務": {"correlation_key": "同じ元データ由来の信号を見分ける識別子を作る"},
#   "処理": ["correlation_group が無ければ None を返す", "観測・実体・frame・グループの組を返す"],
#   "引数": {"signal": "識別子を作る信号"},
#   "戻り値": {"key": "識別子。独立に数えない場合は None"}
# }
def correlation_key(signal: EvaluationSignalV2) -> tuple[object, ...] | None:
    """同一根拠の判定に使う識別子を返します。"""
    if signal.correlation_group is None:
        return None
    return (
        signal.observation_ref,
        signal.entity_ref,
        signal.frame_sequence,
        signal.correlation_group,
    )


# {
#   "責務": {"deduplicate_signals": "同一根拠の信号を1件にまとめ、先に来た信号を残す"},
#   "処理": ["順に信号を見る", "相関グループが無い信号は残す", "同じ識別子が既にあれば捨てる"],
#   "引数": {"signals": "信号のtuple"},
#   "戻り値": {"kept": "残した信号のtuple"}
# }
def deduplicate_signals(
    signals: tuple[EvaluationSignalV2, ...],
) -> tuple[EvaluationSignalV2, ...]:
    """同一根拠の重複を除きます。別モデルの同源 OCR も1件として数えます。"""
    seen: set[tuple[object, ...]] = set()
    kept: list[EvaluationSignalV2] = []
    for signal in signals:
        key = correlation_key(signal)
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        kept.append(signal)
    return tuple(kept)


# {
#   "責務": {"independent_evidence_count": "重複を除いた後の独立した根拠の件数を返す"},
#   "処理": ["deduplicate_signals で重複を除く", "残った件数を返す"],
#   "引数": {"signals": "信号のtuple"},
#   "戻り値": {"count": "独立した根拠の件数"}
# }
def independent_evidence_count(signals: tuple[EvaluationSignalV2, ...]) -> int:
    """独立した根拠の件数を返します。"""
    return len(deduplicate_signals(signals))


# {
#   "責務": {"check_raw_payload_size": "生の入力データの大きさが上限以下かを検査する"},
#   "処理": ["bytesかを調べる", "64KiB以下かを調べる"],
#   "引数": {"payload": "生の入力データ（bytes）"},
#   "戻り値": [],
#   "エラー": {"EvaluationCapacityError": "上限を超えたとき。分割して再評価が必要"}
# }
def check_raw_payload_size(payload: bytes) -> None:
    """生データの大きさを検査し、超えたら例外にします。"""
    if type(payload) is not bytes:
        raise ValueError("payload must be bytes")
    if len(payload) > MAX_RAW_PAYLOAD_BYTES:
        raise EvaluationCapacityError(
            "raw payload exceeds 64KiB; split and re-evaluate"
        )
