"""操作前の予測（Before仮説）を、生成後に変えられない ExpectedEffectSnapshot として固定する。

予測モデル・比較・Sessionは作らない。実行前に呼び出し側が与えた予測の型・上限・相関・時刻を検査し、
不正なら ValueError で拒否する。時刻が検証できない時は補完せず UNKNOWN にする。
"""

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from json import dumps
from math import fsum, isfinite
from typing import Any

from ai_game_player.change_snapshot import ObservationRef, TimingStatus

# 直列化の版。実装・永続化後に形を変える時は版を上げる（設計書の版管理節を参照）。
SCHEMA_VERSION = "expected-effect/v1"
# 予測の上限件数（設計書の上限節に対応）
MAX_PREDICATES = 16
MAX_BRANCHES = 8
MAX_REFS_PER_BRANCH = 16
# 文字列IDの上限（UTF-8バイト）
MAX_ID_BYTES = 256
# digest対象のcanonical JSONの上限（バイト）
MAX_DIGEST_PAYLOAD_BYTES = 64 * 1024
# 分岐確率の総和と1の差の許容値
PROBABILITY_SUM_TOLERANCE = 1e-9
# TRANSITIONが対象とする意味キー
SCENE_SEMANTIC_KEY = "scene"
# 時刻が検証できない時の理由
REASON_TIME_UNVERIFIED = "time_unverified"
# 予測が1件も無い時の理由
REASON_NO_PREDICATE = "no_prediction"


# {
#   "責務": {"ExpectedOperation": "予測する述語の操作の種類を表す"},
#   "フィールド": {"APPEAR": "対象が現れる", "DISAPPEAR": "対象が消える", "INCREASE": "数値が指定の絶対差の範囲で増える", "DECREASE": "数値が指定の絶対差の範囲で減る", "EQUALS": "値が一致する", "UNCHANGED": "値が変わらない", "TRANSITION": "場面が変わる（semantic_key='scene'）"}
# }
class ExpectedOperation(str, Enum):
    APPEAR = "APPEAR"
    DISAPPEAR = "DISAPPEAR"
    INCREASE = "INCREASE"
    DECREASE = "DECREASE"
    EQUALS = "EQUALS"
    UNCHANGED = "UNCHANGED"
    TRANSITION = "TRANSITION"


# {
#   "責務": {"ExpectedStatus": "予測の成立状態を表す"},
#   "フィールド": {"SPECIFIED": "予測が有り、時刻も検証できている", "UNKNOWN": "予測が無い、または時刻が検証できない（理由はreasonsに残す）"}
# }
class ExpectedStatus(str, Enum):
    SPECIFIED = "SPECIFIED"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"is_finite_number": "boolを除く有限な整数・小数かを判定する"},
#   "処理": ["bool・非数・無限大を除外する"],
#   "引数": {"value": "判定する値"},
#   "戻り値": {"bool": "有限な数値ならTrue"}
# }
def is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not isinstance(value, float) or isfinite(value)


# {
#   "責務": {"_require_id": "空でなく、UTF-8で上限バイト以内の文字列IDを確かめる"},
#   "処理": ["str型・空白のみでないこと・UTF-8の長さ（surrogateを含む場合も拒否）を検査する"],
#   "引数": {"name": "項目名（エラー文に使う）", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_id(name: str, value: Any) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"{name} must be valid UTF-8") from error
    if len(encoded) > MAX_ID_BYTES:
        raise ValueError(f"{name} exceeds {MAX_ID_BYTES} bytes")


# {
#   "責務": {"_optional_id": "Noneまたは有効なIDであることを確かめる"},
#   "処理": ["Noneなら何もしない。値があれば_require_idで検査する"],
#   "引数": {"name": "項目名", "value": "検査する値（Noneを許す）"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _optional_id(name: str, value: Any) -> None:
    if value is not None:
        _require_id(name, value)


# {
#   "責務": {"_require_number": "有限な数値（bool除外）であることを確かめる"},
#   "処理": ["is_finite_numberで判定し、不正なら拒否する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_number(name: str, value: Any) -> None:
    if not is_finite_number(value):
        raise ValueError(f"{name} must be a finite number")


# {
#   "責務": {"_require_probability": "Noneまたは[0,1]の有限な確率値であることを確かめる"},
#   "処理": ["Noneは許し、値があれば有限な数値で0以上1以下かを検査する"],
#   "引数": {"name": "項目名", "value": "検査する値（Noneを許す）"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_probability(name: str, value: Any) -> None:
    if value is None:
        return
    _require_number(name, value)
    if not 0 <= value <= 1:
        raise ValueError(f"{name} must be within [0, 1]")


# {
#   "責務": {"_require_non_negative_int": "0以上の整数（bool除外）であることを確かめる"},
#   "処理": ["型が正確にintで、0以上かを検査する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_non_negative_int(name: str, value: Any) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")


# {
#   "責務": {"_to_tuple": "リストまたはタプルを、元のデータと切り離したタプルにする"},
#   "処理": ["list・tupleならtupleへ複製し、それ以外はValueErrorにする"],
#   "引数": {"name": "項目名", "items": "変換する値"},
#   "戻り値": {"tuple": "要素を並べ替えずに複製したタプル"},
#   "エラー": {"不正": "ValueError"}
# }
def _to_tuple(name: str, items: Any) -> tuple:
    if not isinstance(items, (list, tuple)):
        raise ValueError(f"{name} must be a list or tuple")
    return tuple(items)


# {
#   "責務": {"ExpectedPredicate": "操作前に予測する述語1件を不変の値として保持する"},
#   "フィールド": {"id": "述語ID（同じ予測内で一意）", "element_ref": "対象要素の参照（無ければNone）", "semantic_key": "意味キー（無ければNone）。TRANSITIONでは'scene'", "operation": "予測する操作の種類", "value": "EQUALSの比較値（数値または文字列、無ければNone）", "low": "INCREASE/DECREASEの絶対差の下限（無ければNone）", "high": "INCREASE/DECREASEの絶対差の上限（無ければNone）", "unit": "数値の単位（無ければNone）", "abs_tolerance": "EQUALS（数値）とUNCHANGEDの絶対許容差。0以上"}
# }
@dataclass(frozen=True, slots=True)
class ExpectedPredicate:
    id: str
    element_ref: str | None
    semantic_key: str | None
    operation: ExpectedOperation
    value: Any = None
    low: Any = None
    high: Any = None
    unit: str | None = None
    abs_tolerance: Any = 0

    # {
    #   "責務": {"__post_init__": "述語の型・操作ごとの必須項目・不要項目を検査し、不正な予測を拒否する"},
    #   "処理": ["IDと対象（element_ref・semantic_keyの少なくとも一方）を検査し、操作ごとに必要な値・禁止される値・許容差の範囲を確かめる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"不正な型・値域・操作と値の組み合わせ": "ValueError"}
    # }
    def __post_init__(self) -> None:
        _require_id("predicate id", self.id)
        _optional_id("element_ref", self.element_ref)
        _optional_id("semantic_key", self.semantic_key)
        if self.element_ref is None and self.semantic_key is None:
            raise ValueError("predicate requires element_ref or semantic_key")
        if not isinstance(self.operation, ExpectedOperation):
            raise ValueError("operation must be an ExpectedOperation")
        _optional_id("unit", self.unit)
        operation = self.operation
        if operation is ExpectedOperation.TRANSITION:
            _require_scene_transition(self)
        elif operation in (ExpectedOperation.APPEAR, ExpectedOperation.DISAPPEAR):
            _require_absent(self, "value", "low", "high", "unit")
            _require_zero_tolerance(self.abs_tolerance)
        elif operation in (ExpectedOperation.INCREASE, ExpectedOperation.DECREASE):
            _require_absent(self, "value")
            _require_zero_tolerance(self.abs_tolerance)
            _require_range(self.low, self.high)
        elif operation is ExpectedOperation.EQUALS:
            _require_equals(self)
        else:
            _require_unchanged(self)


# {
#   "責務": {"_require_absent": "操作に不要な項目がNoneであることを確かめる"},
#   "処理": ["指定の属性を順に見て、値が入っていればValueErrorにする"],
#   "引数": {"predicate": "検査する述語", "names": "Noneであるべき属性名"},
#   "戻り値": [],
#   "エラー": {"値が入っている": "ValueError"}
# }
def _require_absent(predicate: ExpectedPredicate, *names: str) -> None:
    for name in names:
        if getattr(predicate, name) is not None:
            raise ValueError(f"{predicate.operation.value} must not set {name}")


# {
#   "責務": {"_require_zero_tolerance": "許容差を使わない操作で、abs_toleranceが0であることを確かめる"},
#   "処理": ["abs_toleranceが0でなければValueErrorにする"],
#   "引数": {"tolerance": "検査する許容差"},
#   "戻り値": [],
#   "エラー": {"0以外": "ValueError"}
# }
def _require_zero_tolerance(tolerance: Any) -> None:
    _require_number("abs_tolerance", tolerance)
    if tolerance != 0:
        raise ValueError("abs_tolerance is only allowed for EQUALS and UNCHANGED")


# {
#   "責務": {"_require_range": "絶対差の閉区間が0以上で、下限が上限以下であることを確かめる"},
#   "処理": ["low・highが有限な数値か確かめ、0<=low<=highを検査する。符号（増減の向き）は判定しない"],
#   "引数": {"low": "下限", "high": "上限"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_range(low: Any, high: Any) -> None:
    _require_number("low", low)
    _require_number("high", high)
    if not 0 <= low <= high:
        raise ValueError("low and high must satisfy 0 <= low <= high")


# {
#   "責務": {"_require_scene_transition": "TRANSITIONの述語が場面の変化として正しく指定されていることを確かめる"},
#   "処理": ["semantic_keyが'scene'であることと、値・範囲・単位・許容差が無いことを検査する"],
#   "引数": {"predicate": "検査するTRANSITION述語"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_scene_transition(predicate: ExpectedPredicate) -> None:
    if predicate.semantic_key != SCENE_SEMANTIC_KEY:
        raise ValueError("TRANSITION requires semantic_key 'scene'")
    _require_absent(predicate, "value", "low", "high", "unit")
    _require_zero_tolerance(predicate.abs_tolerance)


# {
#   "責務": {"_require_equals": "EQUALS述語の比較値と許容差の組み合わせを確かめる"},
#   "処理": ["valueは有限な数値または文字列IDで必須とし、文字列なら許容差は0に限る。数値なら許容差は0以上とする"],
#   "引数": {"predicate": "検査するEQUALS述語"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_equals(predicate: ExpectedPredicate) -> None:
    _require_absent(predicate, "low", "high")
    value = predicate.value
    if isinstance(value, str):
        _require_id("value", value)
        _require_zero_tolerance(predicate.abs_tolerance)
        return
    if not is_finite_number(value):
        raise ValueError("EQUALS requires a finite number or a string value")
    _require_number("abs_tolerance", predicate.abs_tolerance)
    if predicate.abs_tolerance < 0:
        raise ValueError("abs_tolerance must be >= 0")


# {
#   "責務": {"_require_unchanged": "UNCHANGED述語に比較値や範囲が無く、許容差だけが0以上であることを確かめる"},
#   "処理": ["value・low・highがNoneであることと、abs_toleranceが0以上の有限数であることを検査する"],
#   "引数": {"predicate": "検査するUNCHANGED述語"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_unchanged(predicate: ExpectedPredicate) -> None:
    _require_absent(predicate, "value", "low", "high")
    _require_number("abs_tolerance", predicate.abs_tolerance)
    if predicate.abs_tolerance < 0:
        raise ValueError("abs_tolerance must be >= 0")


# {
#   "責務": {"ExpectedBranch": "予測の1つの世界（分岐）を、参照する述語IDの集合として保持する"},
#   "フィールド": {"branch_id": "分岐ID（同じ予測内で一意）", "predicate_ids": "この分岐が成り立つ条件。分岐内はAND、順序は与えられた通り"}
# }
@dataclass(frozen=True, slots=True)
class ExpectedBranch:
    branch_id: str
    predicate_ids: tuple

    # {
    #   "責務": {"__post_init__": "分岐IDと参照IDを検査し、参照列を不変のタプルにする"},
    #   "処理": ["IDを検査し、参照列をタプルへ複製する。空・16件超・重複の参照を拒否する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"空・上限超過・重複・不正なID": "ValueError"}
    # }
    def __post_init__(self) -> None:
        _require_id("branch_id", self.branch_id)
        ids = _to_tuple("predicate_ids", self.predicate_ids)
        if not ids:
            raise ValueError("branch requires at least one predicate id")
        if len(ids) > MAX_REFS_PER_BRANCH:
            raise ValueError(
                f"branch references exceed {MAX_REFS_PER_BRANCH} predicates"
            )
        for predicate_id in ids:
            _require_id("branch predicate id", predicate_id)
        if len(set(ids)) != len(ids):
            raise ValueError("branch references the same predicate twice")
        object.__setattr__(self, "predicate_ids", ids)


# {
#   "責務": {"ForecastMetadata": "予測の来歴（誰が・どの版で・どの確信度で作ったか）を保持する。観測や因果の保証ではない"},
#   "フィールド": {"goal_id": "予測の目的となるGoalの参照", "producer_version": "予測を作った側の版", "confidence": "全体の確信度（0から1、無ければNone）", "calibration_ref": "校正の参照（無ければNone）", "distribution": "分岐ごとの確率の組（無ければNone）"}
# }
@dataclass(frozen=True, slots=True)
class ForecastMetadata:
    goal_id: str
    producer_version: str
    confidence: float | None = None
    calibration_ref: str | None = None
    distribution: tuple | None = None

    # {
    #   "責務": {"__post_init__": "来歴の型と確率分布の整合（有限・総和・校正参照）を検査する"},
    #   "処理": ["IDと確信度を検査し、分布を複製してタプルにする。各確率が有限で0から1、分岐IDが重複せず、総和が1に近く、校正参照が非空であることを確かめる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"不正な型・値域・総和・校正参照の欠落": "ValueError"}
    # }
    def __post_init__(self) -> None:
        _require_id("goal_id", self.goal_id)
        _require_id("producer_version", self.producer_version)
        _require_probability("confidence", self.confidence)
        _optional_id("calibration_ref", self.calibration_ref)
        if self.distribution is None:
            return
        pairs = []
        for item in _to_tuple("distribution", self.distribution):
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError("distribution entries must be (branch_id, p) pairs")
            branch_id, probability = item
            _require_id("distribution branch_id", branch_id)
            # 分布の確率はNoneを許さない（_require_probabilityはNoneを通すため、数値を先に確かめる）
            _require_number("distribution probability", probability)
            if not 0 <= probability <= 1:
                raise ValueError("distribution probability must be within [0, 1]")
            pairs.append((branch_id, probability))
        if not pairs:
            raise ValueError("distribution must not be empty")
        if len({branch_id for branch_id, _ in pairs}) != len(pairs):
            raise ValueError("distribution branch ids must be unique")
        if abs(fsum(p for _, p in pairs) - 1) > PROBABILITY_SUM_TOLERANCE:
            raise ValueError("distribution must sum to 1")
        if self.calibration_ref is None:
            raise ValueError("distribution requires a calibration_ref")
        object.__setattr__(self, "distribution", tuple(pairs))


# {
#   "責務": {"ExpectedEffectSnapshot": "操作前に固定した予測を、生成後に変えられない不変の値として保持する"},
#   "フィールド": {"before": "操作前の観測参照", "snapshot_id": "判断のスナップショットID", "action_id": "操作ID", "predicates": "述語の組（順序は与えられた通り）", "branches": "分岐の組（順序は与えられた通り）", "source_id": "予測の出所ID", "source_version": "予測の出所の版", "created_ns": "予測を固定した時刻（ns）", "deadline_ns": "予測の期限（ns）", "forecast": "予測の来歴（無ければNone）", "status": "SPECIFIEDまたはUNKNOWN", "reasons": "UNKNOWNの理由（固定文字列の組）", "content_digest": "上記内容のSHA-256（16進）。認証や因果の証明ではない"}
# }
@dataclass(frozen=True, slots=True)
class ExpectedEffectSnapshot:
    before: ObservationRef
    snapshot_id: str
    action_id: str
    predicates: tuple
    branches: tuple
    source_id: str
    source_version: str
    created_ns: int
    deadline_ns: int
    forecast: ForecastMetadata | None
    status: ExpectedStatus
    reasons: tuple
    content_digest: str

    # {
    #   "責務": {"__post_init__": "直接構築されたSnapshotも、freeze_expectedと同じ不変条件（型・タプル・status/reasonsの整合・digest一致）を満たすか確かめる"},
    #   "処理": ["型とタプル性を検査し、時刻の検証状態と述語・分岐の有無から期待されるstatus/reasonsを再計算して一致を確かめる。最後に内容からdigestを再計算して content_digest と比べる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"型・タプル性・status/reasons・digestの不一致": "ValueError"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.before, ObservationRef):
            raise ValueError("before must be an ObservationRef")
        # 可変リストを持たせないため、タプルであることを必須にする
        for name in ("predicates", "branches", "reasons"):
            if type(getattr(self, name)) is not tuple:
                raise ValueError(f"{name} must be a tuple")
        if not all(isinstance(item, ExpectedPredicate) for item in self.predicates):
            raise ValueError("predicates must contain ExpectedPredicate items")
        if not all(isinstance(item, ExpectedBranch) for item in self.branches):
            raise ValueError("branches must contain ExpectedBranch items")
        if self.forecast is not None and not isinstance(
            self.forecast, ForecastMetadata
        ):
            raise ValueError("forecast must be a ForecastMetadata or None")
        if not isinstance(self.status, ExpectedStatus):
            raise ValueError("status must be an ExpectedStatus")
        if type(self.content_digest) is not str:
            raise ValueError("content_digest must be a str")

        # freeze_expectedと同じ規則で、期待されるreasonsとstatusを再計算する
        expected_reasons: list[str] = []
        if self.before.timing_status is not TimingStatus.VERIFIED:
            expected_reasons.append(REASON_TIME_UNVERIFIED)
        if not self.predicates and not self.branches:
            expected_reasons.append(REASON_NO_PREDICATE)
        expected_status = (
            ExpectedStatus.UNKNOWN if expected_reasons else ExpectedStatus.SPECIFIED
        )
        if (
            self.status is not expected_status
            or tuple(expected_reasons) != self.reasons
        ):
            raise ValueError("status and reasons do not match the snapshot content")

        # 内容からdigestを再計算し、保持している値と一致することを確かめる
        recomputed = _compute_digest(
            before=self.before,
            snapshot_id=self.snapshot_id,
            action_id=self.action_id,
            predicates=self.predicates,
            branches=self.branches,
            source_id=self.source_id,
            source_version=self.source_version,
            created_ns=self.created_ns,
            deadline_ns=self.deadline_ns,
            forecast=self.forecast,
            status=self.status,
            reasons=self.reasons,
        )
        if recomputed != self.content_digest:
            raise ValueError("content_digest does not match the snapshot content")


# {
#   "責務": {"freeze_expected": "操作前の予測を検査し、不変のExpectedEffectSnapshotを作る"},
#   "処理": ["観測参照・時刻・IDを検査し、述語と分岐の上限・参照整合・未使用を確かめる。分布を分岐に照合し、時刻が検証できない時はUNKNOWNにする。最後に内容のdigestを計算する"],
#   "引数": {"before": "操作前の観測参照（ObservationRef）", "snapshot_id": "判断のID", "action_id": "操作ID", "predicates": "ExpectedPredicateの列（最大16）", "branches": "ExpectedBranchの列（最大8）", "source_id": "予測の出所ID", "source_version": "予測の出所の版", "created_ns": "固定時刻（ns）", "deadline_ns": "期限（ns、created_nsより後）", "forecast": "ForecastMetadataまたはNone"},
#   "戻り値": {"ExpectedEffectSnapshot": "不変の予測。statusはSPECIFIEDかUNKNOWN"},
#   "エラー": {"型・上限・参照・時刻の矛盾": "ValueError（fail-closedで拒否し、部分的な結果は返さない）"}
# }
def freeze_expected(
    before: ObservationRef,
    snapshot_id: str,
    action_id: str,
    predicates: Any,
    branches: Any,
    source_id: str,
    source_version: str,
    created_ns: int,
    deadline_ns: int,
    forecast: ForecastMetadata | None = None,
) -> ExpectedEffectSnapshot:
    if not isinstance(before, ObservationRef):
        raise ValueError("before must be an ObservationRef")
    _require_id("snapshot_id", snapshot_id)
    _require_id("action_id", action_id)
    _require_id("source_id", source_id)
    _require_id("source_version", source_version)
    _require_non_negative_int("created_ns", created_ns)
    _require_non_negative_int("deadline_ns", deadline_ns)
    if created_ns >= deadline_ns:
        raise ValueError("created_ns must be before deadline_ns")
    if forecast is not None and not isinstance(forecast, ForecastMetadata):
        raise ValueError("forecast must be a ForecastMetadata or None")

    predicate_tuple = _checked_predicates(predicates)
    branch_tuple = _checked_branches(branches, predicate_tuple)
    _check_forecast_coverage(forecast, branch_tuple)

    reasons: list[str] = []
    if before.timing_status is TimingStatus.VERIFIED:
        if before.captured_ns > created_ns:
            raise ValueError("before.captured_ns must not be after created_ns")
    else:
        reasons.append(REASON_TIME_UNVERIFIED)
    if not predicate_tuple and not branch_tuple:
        reasons.append(REASON_NO_PREDICATE)
    status = ExpectedStatus.UNKNOWN if reasons else ExpectedStatus.SPECIFIED

    content_digest = _compute_digest(
        before=before,
        snapshot_id=snapshot_id,
        action_id=action_id,
        predicates=predicate_tuple,
        branches=branch_tuple,
        source_id=source_id,
        source_version=source_version,
        created_ns=created_ns,
        deadline_ns=deadline_ns,
        forecast=forecast,
        status=status,
        reasons=tuple(reasons),
    )
    return ExpectedEffectSnapshot(
        before=before,
        snapshot_id=snapshot_id,
        action_id=action_id,
        predicates=predicate_tuple,
        branches=branch_tuple,
        source_id=source_id,
        source_version=source_version,
        created_ns=created_ns,
        deadline_ns=deadline_ns,
        forecast=forecast,
        status=status,
        reasons=tuple(reasons),
        content_digest=content_digest,
    )


# {
#   "責務": {"_checked_predicates": "述語の列を件数上限とID一意性の面から検査し、タプルにする"},
#   "処理": ["タプル化し、16件以下、型、ID重複無しを確かめる"],
#   "引数": {"predicates": "検査する述語の列"},
#   "戻り値": {"tuple": "検査済みの述語の組"},
#   "エラー": {"不正": "ValueError"}
# }
def _checked_predicates(predicates: Any) -> tuple:
    items = _to_tuple("predicates", predicates)
    if len(items) > MAX_PREDICATES:
        raise ValueError(f"predicates exceed {MAX_PREDICATES}")
    for item in items:
        if not isinstance(item, ExpectedPredicate):
            raise ValueError("predicates must contain ExpectedPredicate items")
    if len({item.id for item in items}) != len(items):
        raise ValueError("predicate ids must be unique")
    return items


# {
#   "責務": {"_checked_branches": "分岐の列を件数上限・参照整合・未使用述語の面から検査する"},
#   "処理": ["分岐を16件・8件の上限、ID一意性で確かめ、各参照が定義済みの述語を指すかを検査する。どの分岐からも参照されない述語があれば拒否する。両方とも空なら空のまま返す"],
#   "引数": {"branches": "検査する分岐の列", "predicates": "検査済みの述語の組"},
#   "戻り値": {"tuple": "検査済みの分岐の組"},
#   "エラー": {"不正・未定義参照・未使用述語": "ValueError"}
# }
def _checked_branches(branches: Any, predicates: tuple) -> tuple:
    items = _to_tuple("branches", branches)
    if len(items) > MAX_BRANCHES:
        raise ValueError(f"branches exceed {MAX_BRANCHES}")
    for item in items:
        if not isinstance(item, ExpectedBranch):
            raise ValueError("branches must contain ExpectedBranch items")
    if len({item.branch_id for item in items}) != len(items):
        raise ValueError("branch ids must be unique")
    defined = {predicate.id for predicate in predicates}
    used: set[str] = set()
    for branch in items:
        for predicate_id in branch.predicate_ids:
            if predicate_id not in defined:
                raise ValueError("branch references an undefined predicate")
            used.add(predicate_id)
    if defined - used:
        raise ValueError("predicate is not used by any branch")
    return items


# {
#   "責務": {"_check_forecast_coverage": "確率分布の分岐IDが、分岐の集合と一致することを確かめる"},
#   "処理": ["分布が無ければ何もしない。分布のIDと分岐のIDを比べ、不足・余分のどちらも拒否する"],
#   "引数": {"forecast": "来歴（分布を含む場合がある）", "branches": "検査済みの分岐の組"},
#   "戻り値": [],
#   "エラー": {"分岐IDと分布が一致しない": "ValueError"}
# }
def _check_forecast_coverage(
    forecast: ForecastMetadata | None, branches: tuple
) -> None:
    if forecast is None or forecast.distribution is None:
        return
    distribution_ids = {branch_id for branch_id, _ in forecast.distribution}
    branch_ids = {branch.branch_id for branch in branches}
    if distribution_ids != branch_ids:
        raise ValueError("distribution must cover exactly the branch ids")


# {
#   "責務": {"_compute_digest": "予測の内容をcanonical JSONにし、SHA-256の16進文字列を作る"},
#   "処理": ["スキーマ版を含む辞書を作り、キー順・UTF-8・NaN禁止で直列化する。上限を超えたらValueErrorにする"],
#   "引数": {"before": "観測参照", "snapshot_id": "ID", "action_id": "ID", "predicates": "述語の組", "branches": "分岐の組", "source_id": "ID", "source_version": "ID", "created_ns": "固定時刻", "deadline_ns": "期限", "forecast": "来歴またはNone", "status": "ExpectedStatus", "reasons": "理由の組"},
#   "戻り値": {"str": "64文字の16進SHA-256"},
#   "エラー": {"直列化できない・上限超過": "ValueError"}
# }
def _compute_digest(
    *,
    before: ObservationRef,
    snapshot_id: str,
    action_id: str,
    predicates: tuple,
    branches: tuple,
    source_id: str,
    source_version: str,
    created_ns: int,
    deadline_ns: int,
    forecast: ForecastMetadata | None,
    status: ExpectedStatus,
    reasons: tuple,
) -> str:
    payload = {
        "schema": SCHEMA_VERSION,
        "before": _observation_payload(before),
        "snapshot_id": snapshot_id,
        "action_id": action_id,
        "predicates": [_predicate_payload(item) for item in predicates],
        "branches": [
            {"branch_id": item.branch_id, "predicate_ids": list(item.predicate_ids)}
            for item in branches
        ],
        "source_id": source_id,
        "source_version": source_version,
        "created_ns": created_ns,
        "deadline_ns": deadline_ns,
        "forecast": _forecast_payload(forecast),
        "status": status.value,
        "reasons": list(reasons),
    }
    encoded = dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    if len(encoded) > MAX_DIGEST_PAYLOAD_BYTES:
        raise ValueError("expected effect payload exceeds the digest size limit")
    return sha256(encoded).hexdigest()


# {
#   "責務": {"_observation_payload": "観測参照をJSONに写せる辞書へ変換する"},
#   "処理": ["ObservationRefの全項目を複製し、TimingStatusを文字列の値へ変える"],
#   "引数": {"before": "観測参照"},
#   "戻り値": {"dict": "フィールド名と値の対応（列挙は文字列）"},
#   "エラー": []
# }
def _observation_payload(before: ObservationRef) -> dict[str, Any]:
    data = before.to_dict()
    data["timing_status"] = before.timing_status.value
    return data


# {
#   "責務": {"_predicate_payload": "述語をJSONに写せる辞書へ変換する"},
#   "処理": ["全項目を辞書へ写し、操作の列挙を文字列の値へ変える"],
#   "引数": {"predicate": "述語"},
#   "戻り値": {"dict": "述語の全項目"},
#   "エラー": []
# }
def _predicate_payload(predicate: ExpectedPredicate) -> dict[str, Any]:
    return {
        "id": predicate.id,
        "element_ref": predicate.element_ref,
        "semantic_key": predicate.semantic_key,
        "operation": predicate.operation.value,
        "value": predicate.value,
        "low": predicate.low,
        "high": predicate.high,
        "unit": predicate.unit,
        "abs_tolerance": predicate.abs_tolerance,
    }


# {
#   "責務": {"_forecast_payload": "来歴をJSONに写せる辞書へ変換する"},
#   "処理": ["Noneならそのまま返す。値があれば分布を配列の組へ変える"],
#   "引数": {"forecast": "来歴またはNone"},
#   "戻り値": {"dict": "来歴の項目。来歴が無ければNone"},
#   "エラー": []
# }
def _forecast_payload(forecast: ForecastMetadata | None) -> dict[str, Any] | None:
    if forecast is None:
        return None
    distribution = None
    if forecast.distribution is not None:
        distribution = [[branch_id, p] for branch_id, p in forecast.distribution]
    return {
        "goal_id": forecast.goal_id,
        "producer_version": forecast.producer_version,
        "confidence": forecast.confidence,
        "calibration_ref": forecast.calibration_ref,
        "distribution": distribution,
    }
