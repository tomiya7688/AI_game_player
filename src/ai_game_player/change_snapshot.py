from dataclasses import asdict, dataclass, field
from enum import Enum
from heapq import nsmallest
from json import dumps
from math import isfinite
from typing import Any, Iterable

from ai_game_player.models import DetectedElement, ScreenObservation

# 文字列ID・署名・文字の上限（設計書 issue-683-outcome-snapshot.md の入出力節に対応）
MAX_ID_BYTES = 256
MAX_SIGNATURE_BYTES = 512
MAX_TEXT_CHARS = 256
# 要素・数値の上限件数
MAX_ITEMS = 128
# 変換結果全体（JSON表現のUTF-8バイト数）の上限
MAX_SNAPSHOT_BYTES = 64 * 1024
# 信頼して扱う唯一の座標系
COORDINATE_SPACE_SCREEN = "screen"


# {
#   "責務": {"CoverageStatus": "観測範囲が完全に確認できたかを示す3値"},
#   "フィールド": {"COMPLETE": "能力と遮蔽なしを確認した範囲", "PARTIAL": "一部だけ確認", "UNKNOWN": "確認できない"}
# }
class CoverageStatus(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"TimingStatus": "時刻・順序が検証済みかを示す"},
#   "フィールド": {"VERIFIED": "clock_id・captured_ns・frame_sequenceが揃っている", "UNKNOWN": "欠落を補わず不明とする"}
# }
class TimingStatus(str, Enum):
    VERIFIED = "VERIFIED"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"SnapshotStatus": "変換結果の全体的な信頼度を示す"},
#   "フィールド": {"COMPLETE": "全coverageが完全で捨てた事実が無い", "PARTIAL": "一部の事実を捨てたかcoverageが一部", "UNKNOWN": "署名・座標系・寸法・coverageが空か全件不明・全体の上限超過で判断できない"}
# }
class SnapshotStatus(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"ObservationRef": "host が決める観測の参照を不変の値として保持する"},
#   "フィールド": {"session_id・target_id・source_id": "観測元の識別子", "source_generation・action_generation": "既存のStop/Rearm世代と操作世代（操作毎の番号は別）", "frame_id": "frameの文字列ID（順序の推測に使わない）", "frame_sequence": "frame順序の整数。不明ならNone", "screen_id・state_signature": "画面IDと状態の照合値", "captured_ns・clock_id": "取得時刻と時計ID。不明ならNone", "timing_status": "時刻・順序が検証済みか", "scene_id": "場面ID。不明ならNone", "coordinate_space・width・height": "座標系と画面寸法"}
# }
@dataclass(frozen=True, slots=True)
class ObservationRef:
    session_id: str
    target_id: str
    source_id: str
    source_generation: int
    action_generation: int
    frame_id: str
    frame_sequence: int | None
    screen_id: str
    state_signature: str
    captured_ns: int | None
    clock_id: str | None
    timing_status: TimingStatus
    scene_id: str | None
    coordinate_space: str
    width: int
    height: int

    # {
    #   "責務": {"__post_init__": "参照の型・値域を検査し、不正なhost入力を拒否する"},
    #   "処理": ["文字列IDの長さ、非負整数、寸法の正値を確認し、VERIFIEDなのに時刻・順序が欠けていれば拒否する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"型・値域の不正、VERIFIEDでclock_id・captured_ns・frame_sequenceのいずれかがNoneの時": "ValueError"}
    # }
    def __post_init__(self) -> None:
        _require_id("session_id", self.session_id)
        _require_id("target_id", self.target_id)
        _require_id("source_id", self.source_id)
        _require_id("frame_id", self.frame_id)
        _require_id("screen_id", self.screen_id)
        _require_id("coordinate_space", self.coordinate_space)
        _require_bytes("state_signature", self.state_signature, MAX_SIGNATURE_BYTES)
        _require_non_negative_int("source_generation", self.source_generation)
        _require_non_negative_int("action_generation", self.action_generation)
        _optional_non_negative_int("frame_sequence", self.frame_sequence)
        _optional_non_negative_int("captured_ns", self.captured_ns)
        if self.clock_id is not None:
            _require_id("clock_id", self.clock_id)
        if self.scene_id is not None:
            _require_id("scene_id", self.scene_id)
        if not isinstance(self.timing_status, TimingStatus):
            raise ValueError("timing_status must be a TimingStatus")
        _require_positive_int("width", self.width)
        _require_positive_int("height", self.height)
        if self.timing_status is TimingStatus.VERIFIED and (
            self.clock_id is None
            or self.captured_ns is None
            or self.frame_sequence is None
        ):
            raise ValueError(
                "VERIFIED timing requires clock_id, captured_ns and frame_sequence"
            )

    # {
    #   "責務": {"to_dict": "参照をJSON化しやすい辞書へ写す"},
    #   "処理": ["全フィールドを辞書へ複製する"],
    #   "引数": [],
    #   "戻り値": {"dict": "フィールド名と値の対応"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# {
#   "責務": {"ElementSnapshot": "変換後の要素1件を不変の値として保持する"},
#   "フィールド": {"ref": "要素ID", "kind": "操作の種類", "element_type": "要素の型", "bbox": "(x, y, w, h)", "text": "文字（256文字以内、無ければNone）", "value": "型付きの数値（無ければNone）", "semantic_key": "意味キー（無ければNone）", "confidence": "0から1の確信度", "source": "検出元", "correlation_group": "対応付けのグループ（無ければNone）"}
# }
@dataclass(frozen=True, slots=True)
class ElementSnapshot:
    ref: str
    kind: str
    element_type: str
    bbox: tuple[int, int, int, int]
    text: str | None
    value: int | float | None
    semantic_key: str | None
    confidence: float
    source: str
    correlation_group: str | None

    # {
    #   "責務": {"__post_init__": "要素の値域を検査する"},
    #   "処理": ["IDの長さ、bboxの正値、確信度の有限性と範囲、文字数、数値の有限性を確認する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"範囲外の値": "ValueError"}
    # }
    def __post_init__(self) -> None:
        _require_id("ref", self.ref)
        _require_id("element_type", self.element_type)
        _require_id("source", self.source)
        _require_bbox_shape(self.bbox)
        _require_unit_float("confidence", self.confidence)
        if self.text is not None and len(self.text) > MAX_TEXT_CHARS:
            raise ValueError("element text exceeds 256 characters")
        if self.value is not None:
            _require_number("value", self.value)

    # {
    #   "責務": {"to_dict": "要素を辞書へ写す"},
    #   "処理": ["全フィールドを複製する"],
    #   "引数": [],
    #   "戻り値": {"dict": "フィールド名と値の対応"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# {
#   "責務": {"ObservedScalar": "観測された数値1件を不変の値として保持する"},
#   "フィールド": {"key": "数値のキー", "value": "有限の数値", "element_ref": "元の要素ID（不明ならNone）", "bbox": "元の位置（不明ならNone。画面全体を捏造しない）", "source": "出所", "evidence_ref": "根拠の参照"}
# }
@dataclass(frozen=True, slots=True)
class ObservedScalar:
    key: str
    value: int | float
    element_ref: str | None
    bbox: tuple[int, int, int, int] | None
    source: str
    evidence_ref: str

    # {
    #   "責務": {"__post_init__": "数値の有限性と文字列の長さを検査する"},
    #   "処理": ["valueがbool以外の有限な数であることと、各文字列IDの長さを確認する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"値が不正": "ValueError"}
    # }
    def __post_init__(self) -> None:
        _require_id("key", self.key)
        _require_id("source", self.source)
        _require_id("evidence_ref", self.evidence_ref)
        _require_number("value", self.value)
        if self.element_ref is not None:
            _require_id("element_ref", self.element_ref)
        if self.bbox is not None:
            _require_bbox_shape(self.bbox)

    # {
    #   "責務": {"to_dict": "数値を辞書へ写す"},
    #   "処理": ["全フィールドを複製する"],
    #   "引数": [],
    #   "戻り値": {"dict": "フィールド名と値の対応"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# {
#   "責務": {"CoverageRecord": "観測した範囲1件を不変の値として保持する"},
#   "フィールド": {"bbox": "範囲の(x, y, w, h)", "status": "COMPLETE・PARTIAL・UNKNOWN", "capability_id": "能力ID（COMPLETEでは必須）", "evidence_ref": "根拠の参照（COMPLETEでは必須）", "occlusion": "遮蔽の有無（不明ならNone、COMPLETEではFalse必須）"}
# }
@dataclass(frozen=True, slots=True)
class CoverageRecord:
    bbox: tuple[int, int, int, int]
    status: CoverageStatus
    capability_id: str | None
    evidence_ref: str | None
    occlusion: bool | None

    # {
    #   "責務": {"__post_init__": "COMPLETEの条件を検査し、確認していない完全性を拒否する"},
    #   "処理": ["bboxの形を確認し、COMPLETEなら能力ID・根拠・遮蔽なし（False）が揃うことを求める"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"COMPLETEで条件が欠ける、または遮蔽ありの時": "ValueError"}
    # }
    def __post_init__(self) -> None:
        _require_bbox_shape(self.bbox)
        if not isinstance(self.status, CoverageStatus):
            raise ValueError("coverage status must be a CoverageStatus")
        if self.capability_id is not None:
            _require_id("capability_id", self.capability_id)
        if self.evidence_ref is not None:
            _require_id("evidence_ref", self.evidence_ref)
        if self.occlusion is not None and not isinstance(self.occlusion, bool):
            raise ValueError("occlusion must be bool or None")
        if self.status is CoverageStatus.COMPLETE:
            if self.capability_id is None or self.evidence_ref is None:
                raise ValueError(
                    "COMPLETE coverage requires capability_id and evidence_ref"
                )
            if self.occlusion is not False:
                raise ValueError("COMPLETE coverage requires occlusion to be False")

    # {
    #   "責務": {"to_dict": "範囲を辞書へ写す"},
    #   "処理": ["全フィールドを複製する"],
    #   "引数": [],
    #   "戻り値": {"dict": "フィールド名と値の対応"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# {
#   "責務": {"ChangeSnapshot": "変更前後の1観測を、後から変わらない形で保持する"},
#   "フィールド": {"ref": "観測参照", "elements": "要素の列", "scalars": "数値の列", "coverage": "範囲の列", "status": "全体の信頼度", "reasons": "不足・捨てた事実の理由の列"}
# }
@dataclass(frozen=True, slots=True)
class ChangeSnapshot:
    ref: ObservationRef
    elements: tuple[ElementSnapshot, ...]
    scalars: tuple[ObservedScalar, ...]
    coverage: tuple[CoverageRecord, ...]
    status: SnapshotStatus
    reasons: tuple[str, ...] = field(default_factory=tuple)

    # {
    #   "責務": {"to_dict": "スナップショット全体を辞書へ写す"},
    #   "処理": ["参照・要素・数値・範囲を入れ子の辞書にし、列挙はその値へ変換する"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON化可能な辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref.to_dict(),
            "elements": [element.to_dict() for element in self.elements],
            "scalars": [scalar.to_dict() for scalar in self.scalars],
            "coverage": [record.to_dict() for record in self.coverage],
            "status": self.status.value,
            "reasons": list(self.reasons),
        }


# {
#   "責務": {"freeze_observation": "ScreenObservationを不変のChangeSnapshotへ正規化する"},
#   "処理": ["署名・座標系・寸法を照合し、要素・数値・coverageを上限と検証に従って写す。coverageは全件COMPLETEならCOMPLETE、空か全件UNKNOWNならUNKNOWN、それ以外の混在はPARTIAL（coverage_partial）。欠けた情報は補わずreasonsへ残す"],
#   "引数": {"observation": "変換元の観測", "ref": "host が決める観測の参照", "coverage": "観測範囲の列（既定は空。空はUNKNOWN）"},
#   "戻り値": {"ChangeSnapshot": "元の辞書やlistの変更に影響されない結果"},
#   "エラー": {"observationやrefの型・値域が不正": "ValueError"}
# }
def freeze_observation(
    observation: ScreenObservation,
    ref: ObservationRef,
    *,
    coverage: Iterable[CoverageRecord] = (),
) -> ChangeSnapshot:
    if not isinstance(observation, ScreenObservation):
        raise ValueError("observation must be a ScreenObservation")
    if not isinstance(ref, ObservationRef):
        raise ValueError("ref must be an ObservationRef")

    # 不明（UNKNOWN）へ落とす理由と、一部を捨てたことを示す理由を分けて集める
    unknown_reasons: list[str] = []
    partial_reasons: list[str] = []
    features = observation.features

    if features.get("signature") != ref.state_signature:
        unknown_reasons.append("signature_mismatch")
    if ref.coordinate_space != COORDINATE_SPACE_SCREEN:
        unknown_reasons.append("coordinate_space_unknown")
    if (ref.width, ref.height) != (observation.width, observation.height):
        unknown_reasons.append("dimension_mismatch")

    elements = _freeze_elements(
        features.get("detected_elements", []), ref, partial_reasons
    )
    scalars = _freeze_scalars(features.get("state", {}), elements, ref, partial_reasons)
    records = _freeze_coverage(coverage, ref, partial_reasons)

    # 確認できた範囲が1件も無ければ不明、COMPLETE以外が混ざれば一部として扱う
    if all(record.status is CoverageStatus.UNKNOWN for record in records):
        unknown_reasons.append("coverage_unknown")
    elif any(record.status is not CoverageStatus.COMPLETE for record in records):
        partial_reasons.append("coverage_partial")

    snapshot = ChangeSnapshot(
        ref=ref,
        elements=tuple(elements),
        scalars=tuple(scalars),
        coverage=tuple(records),
        status=SnapshotStatus.UNKNOWN,
        reasons=(),
    )
    # 全体の表現がJSONで64KiBを超えるなら、大きさの上限としてUNKNOWNにする
    encoded_size = len(
        dumps(snapshot.to_dict(), ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    if encoded_size > MAX_SNAPSHOT_BYTES:
        unknown_reasons.append("capacity")

    if unknown_reasons:
        status = SnapshotStatus.UNKNOWN
    elif partial_reasons:
        status = SnapshotStatus.PARTIAL
    else:
        status = SnapshotStatus.COMPLETE

    return ChangeSnapshot(
        ref=ref,
        elements=tuple(elements),
        scalars=tuple(scalars),
        coverage=tuple(records),
        status=status,
        reasons=tuple(_unique(unknown_reasons + partial_reasons)),
    )


# {
#   "責務": {"_freeze_elements": "検出済みの要素辞書を検証して不変のElementSnapshotの列へ写す"},
#   "処理": ["件数上限で切り、DetectedElement.from_dictで検査し、範囲外・文字超過を捨てる。同じrefで位置が違うものは双方捨てる"],
#   "引数": {"raw": "要素辞書の列", "ref": "観測参照", "partial_reasons": "捨てた事実の理由を追記する列"},
#   "戻り値": {"list[ElementSnapshot]": "採用された要素"}
# }
def _freeze_elements(
    raw: Any, ref: ObservationRef, partial_reasons: list[str]
) -> list[ElementSnapshot]:
    if not isinstance(raw, (list, tuple)):
        partial_reasons.append("elements_invalid")
        return []
    if len(raw) > MAX_ITEMS:
        partial_reasons.append("capacity")
    accepted: list[ElementSnapshot] = []
    for item in raw[:MAX_ITEMS]:
        try:
            detected = DetectedElement.from_dict(item)
            _require_in_screen(detected.bbox, ref.width, ref.height)
            if detected.text is not None and len(detected.text) > MAX_TEXT_CHARS:
                raise ValueError("text_too_long")
            accepted.append(_element_from(detected, item))
        except ValueError as error:
            partial_reasons.append(
                "text_too_long" if str(error) == "text_too_long" else "element_invalid"
            )

    by_ref: dict[str, list[ElementSnapshot]] = {}
    for element in accepted:
        by_ref.setdefault(element.ref, []).append(element)
    result: list[ElementSnapshot] = []
    for element in accepted:
        group = by_ref[element.ref]
        if all(other.bbox == group[0].bbox for other in group):
            if element.ref not in {kept.ref for kept in result}:
                result.append(element)
        else:
            partial_reasons.append("ref_collision")
    return result


# {
#   "責務": {"_element_from": "検証済みのDetectedElementと元の辞書から要素の不変表現を作る"},
#   "処理": ["型付きのvalueは数値のみ採用し、semantic_keyとcorrelation_groupは文字列のみ採用する"],
#   "引数": {"detected": "検証済みの要素", "item": "元の辞書"},
#   "戻り値": {"ElementSnapshot": "変換後の要素"}
# }
def _element_from(detected: DetectedElement, item: dict[str, Any]) -> ElementSnapshot:
    value = item.get("value")
    if not _is_number(value):
        value = None
    semantic_key = item.get("semantic_key")
    correlation_group = item.get("correlation_group")
    return ElementSnapshot(
        ref=detected.element_id,
        kind=detected.kind,
        element_type=detected.element_type,
        bbox=detected.bbox,
        text=detected.text,
        value=value,
        semantic_key=semantic_key
        if isinstance(semantic_key, str) and semantic_key.strip()
        else None,
        confidence=detected.confidence,
        source=detected.source,
        correlation_group=correlation_group
        if isinstance(correlation_group, str) and correlation_group.strip()
        else None,
    )


# {
#   "責務": {"_freeze_scalars": "状態の数値と要素の数値を不変のObservedScalarの列へ写す"},
#   "処理": ["状態の有限な数値をキー昇順、続けて意味キー付き要素の数値を採用順に並べ、上限件数の候補だけを生成する（不正な候補も枠を使う）。同じキーの値が異なれば両方残して競合を記録する"],
#   "引数": {"state": "状態の辞書", "elements": "採用済みの要素", "ref": "観測参照", "partial_reasons": "捨てた事実の理由を追記する列"},
#   "戻り値": {"list[ObservedScalar]": "採用された数値"}
# }
def _freeze_scalars(
    state: Any,
    elements: list[ElementSnapshot],
    ref: ObservationRef,
    partial_reasons: list[str],
) -> list[ObservedScalar]:
    scalars: list[ObservedScalar] = []
    # 生成前に候補を上限件数へ絞る。辞書の挿入順に依存しないようキー昇順にする
    candidates: list[
        tuple[str, Any, str | None, tuple[int, int, int, int] | None, str]
    ] = []
    state_count = 0
    if isinstance(state, dict):
        state_keys = [
            key
            for key, value in state.items()
            if isinstance(key, str) and _is_number(value)
        ]
        state_count = len(state_keys)
        for key in nsmallest(MAX_ITEMS, state_keys):
            candidates.append((key, state[key], None, None, "state"))
    element_candidates = [
        (
            element.semantic_key,
            element.value,
            element.ref,
            element.bbox,
            element.source,
        )
        for element in elements
        if element.semantic_key is not None and element.value is not None
    ]
    if state_count + len(element_candidates) > MAX_ITEMS:
        partial_reasons.append("capacity")
    candidates.extend(element_candidates[: MAX_ITEMS - len(candidates)])
    for key, value, element_ref, bbox, source in candidates:
        try:
            evidence = (
                ref.frame_id
                if element_ref is None
                else f"{ref.frame_id}:element:{element_ref}"
            )
            scalars.append(
                ObservedScalar(key, value, element_ref, bbox, source, evidence)
            )
        except ValueError:
            partial_reasons.append("scalar_invalid")

    values_by_key: dict[str, set[int | float]] = {}
    for scalar in scalars:
        values_by_key.setdefault(scalar.key, set()).add(scalar.value)
    if any(len(values) > 1 for values in values_by_key.values()):
        partial_reasons.append("scalar_conflict")
    return scalars


# {
#   "責務": {"_freeze_coverage": "観測範囲の列を検証し、不正なものを捨てる"},
#   "処理": ["CoverageRecordだけを採用し、画面外の範囲は捨てて理由を残す"],
#   "引数": {"coverage": "観測範囲の列", "ref": "観測参照", "partial_reasons": "捨てた事実の理由を追記する列"},
#   "戻り値": {"list[CoverageRecord]": "採用された範囲"}
# }
def _freeze_coverage(
    coverage: Iterable[CoverageRecord],
    ref: ObservationRef,
    partial_reasons: list[str],
) -> list[CoverageRecord]:
    records: list[CoverageRecord] = []
    for record in coverage:
        if not isinstance(record, CoverageRecord):
            partial_reasons.append("coverage_invalid")
            continue
        try:
            _require_in_screen(record.bbox, ref.width, ref.height)
        except ValueError:
            partial_reasons.append("coverage_invalid")
            continue
        records.append(record)
    return records


# {
#   "責務": {"_require_id": "空でない文字列IDがUTF-8で256バイト以内であることを確かめる"},
#   "処理": ["str型・空白のみでないこと・バイト長を検査する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_id(name: str, value: Any) -> None:
    _require_bytes(name, value, MAX_ID_BYTES)


# {
#   "責務": {"_require_bytes": "空でない文字列が指定のバイト数以内であることを確かめる"},
#   "処理": ["str型・空白のみでないこと・UTF-8の長さを検査する"],
#   "引数": {"name": "項目名", "value": "検査する値", "max_bytes": "上限バイト数"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_bytes(name: str, value: Any, max_bytes: int) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    if len(value.encode("utf-8")) > max_bytes:
        raise ValueError(f"{name} exceeds {max_bytes} bytes")


# {
#   "責務": {"_is_number": "boolを除く有限な整数・小数かを判定する"},
#   "処理": ["bool・非数・無限大を除外する"],
#   "引数": {"value": "判定する値"},
#   "戻り値": {"bool": "有限な数値ならTrue"}
# }
def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not isinstance(value, float) or isfinite(value)


# {
#   "責務": {"_require_number": "有限な数値であることを確かめる"},
#   "処理": ["_is_numberで判定し、不正なら拒否する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_number(name: str, value: Any) -> None:
    if not _is_number(value):
        raise ValueError(f"{name} must be a finite number")


# {
#   "責務": {"_require_unit_float": "0以上1以下の有限な確信度であることを確かめる"},
#   "処理": ["有限性と範囲を検査する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"範囲外": "ValueError"}
# }
def _require_unit_float(name: str, value: Any) -> None:
    if not _is_number(value) or not 0.0 <= float(value) <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1")


# {
#   "責務": {"_require_non_negative_int": "0以上の整数（boolを除く）であることを確かめる"},
#   "処理": ["型と下限を検査する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_non_negative_int(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int")


# {
#   "責務": {"_optional_non_negative_int": "NoneまたはNon-negative intであることを確かめる"},
#   "処理": ["Noneを許し、それ以外は_require_non_negative_intで検査する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _optional_non_negative_int(name: str, value: Any) -> None:
    if value is not None:
        _require_non_negative_int(name, value)


# {
#   "責務": {"_require_positive_int": "1以上の整数（boolを除く）であることを確かめる"},
#   "処理": ["型と下限を検査する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_positive_int(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive int")


# {
#   "責務": {"_require_bbox_shape": "bboxが(x, y, w, h)の整数で幅と高さが正であることを確かめる"},
#   "処理": ["長さ4・整数（boolを除く）・w,hの正値を検査する"],
#   "引数": {"bbox": "検査する範囲"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _require_bbox_shape(bbox: Any) -> None:
    if not isinstance(bbox, tuple) or len(bbox) != 4:
        raise ValueError("bbox must be a 4-tuple")
    if any(isinstance(part, bool) or not isinstance(part, int) for part in bbox):
        raise ValueError("bbox values must be int")
    if bbox[2] <= 0 or bbox[3] <= 0:
        raise ValueError("bbox width and height must be positive")


# {
#   "責務": {"_require_in_screen": "bboxが画面の内側に収まることを確かめる"},
#   "処理": ["左上が0以上、右下が画面寸法以下であることを検査する"],
#   "引数": {"bbox": "検査する範囲", "width": "画面幅", "height": "画面高さ"},
#   "戻り値": [],
#   "エラー": {"画面外": "ValueError"}
# }
def _require_in_screen(bbox: Any, width: int, height: int) -> None:
    _require_bbox_shape(bbox)
    x, y, w, h = bbox
    if x < 0 or y < 0 or x + w > width or y + h > height:
        raise ValueError("bbox is outside the screen")


# {
#   "責務": {"_unique": "順序を保ったまま重複する理由を取り除く"},
#   "処理": ["既に見た値を除き、初出の順序で返す"],
#   "引数": {"items": "理由の列"},
#   "戻り値": {"list[str]": "重複のない理由の列"}
# }
def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result
