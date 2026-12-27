"""InferenceTask v2の型付き結果（Result）と要求との束縛の検査（Issue #522）。

設計: doc/design/issue-522-inference-task-v2.md
結果は分類・検出・領域・埋め込み・テキスト・判断の6種類。判断の結果だけが#525の CandidateDecisionResult を包み、
Actionへ進む経路を持つ。それ以外の結果にはActionへ変換する手段を置かない。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, ClassVar

from ai_game_player.decision_provider_contract import (
    MAX_CANDIDATES,
    MAX_ID_LENGTH,
    CandidateDecisionResult,
    DecisionContractError,
    _check_known_keys,
    _require_bool,
    _require_number,
    _require_text,
    _to_enum,
)
from ai_game_player.inference_task_v2 import (
    EXT_KEY_PATTERN,
    MAX_EXTENSIONS,
    SCHEMA_VERSION,
    InferenceTaskRequest,
    InputKind,
    OutputKind,
    Provenance,
    ResourceRef,
    check_keyed_mapping,
    check_structured_size,
    freeze_json,
    normalize_json,
    optional_get,
    require_int,
    require_mapping,
    require_unique_texts,
    thaw_json,
)

# 結果の版の識別子。
SCHEMA_RESULT = "inference_result/v2"
# 結果の上限。
MAX_POLYGON_POINTS = 4096
MAX_RLE_RUNS = 65536
MAX_VECTOR_DIM = 8192
MAX_RESULT_TEXT = 8000
MAX_WARNINGS = 8
MAX_WARNING_LENGTH = 200
MAX_LATENCY_MS = 3600000.0
MAX_MODEL_LENGTH = 128

_RESULT_KEYS = {"schema", "schema_version", "output", "meta", "payload"}
_META_KEYS = {
    "result_id",
    "task_id",
    "provider_id",
    "latency_ms",
    "confidence_calibrated",
    "provenance",
    "confidence",
    "model_id",
    "model_version",
    "frame_id",
    "turn_id",
    "session_id",
    "warnings",
    "extensions",
}
_REQUIRED_META_KEYS = (
    "result_id",
    "task_id",
    "provider_id",
    "latency_ms",
    "confidence_calibrated",
    "provenance",
)


# {
#   "責務": "埋め込みの距離の見方のヒントを表す。実際の計算は行わず、利用側が比較の方法を選ぶための区分",
#   "フィールド": {"値": "cosine・dot・l2・noneの固定4種類"}
# }
class MetricHint(str, Enum):
    COSINE = "cosine"
    DOT = "dot"
    L2 = "l2"
    NONE = "none"


# {
#   "責務": "結果の共通項目を保持する。どの型の結果でも、識別・由来・校正の区別・束縛を同じ形で持つ",
#   "フィールド": {
#     "result_id": "結果の識別子",
#     "task_id": "対応する要求の識別子",
#     "provider_id": "Providerの識別子",
#     "latency_ms": "処理時間（0以上3600000以下のミリ秒）",
#     "confidence_calibrated": "確信度が校正済みか",
#     "provenance": "由来（Provenance）",
#     "confidence": "確信度（0〜1）。省略可",
#     "model_id": "モデルの識別子。省略可",
#     "model_version": "モデルの版。省略可",
#     "frame_id": "フレームの識別子。省略可",
#     "turn_id": "ターンの識別子。省略可",
#     "session_id": "セッションの識別子。省略可",
#     "warnings": "警告（0〜8件）",
#     "extensions": "名前空間付きの拡張（0〜8件）"
#   }
# }
@dataclass(frozen=True)
class ResultMeta:
    result_id: str
    task_id: str
    provider_id: str
    latency_ms: float
    confidence_calibrated: bool
    provenance: Provenance
    confidence: float | None = None
    model_id: str | None = None
    model_version: str | None = None
    frame_id: str | None = None
    turn_id: str | None = None
    session_id: str | None = None
    warnings: tuple[str, ...] = ()
    extensions: dict[str, Any] = field(default_factory=dict)

    # {
    #   "責務": "共通項目の値を検査し、正規化した値を保持する",
    #   "処理": ["識別子と長さを確かめる", "処理時間と確信度の範囲を確かめる", "由来・警告・拡張を検査する", "省略可の識別子は値がある時だけ長さを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("result_id", self.result_id, MAX_ID_LENGTH)
        _require_text("task_id", self.task_id, MAX_ID_LENGTH)
        _require_text("provider_id", self.provider_id, MAX_ID_LENGTH)
        latency = _require_number("latency_ms", self.latency_ms)
        if not 0.0 <= latency <= MAX_LATENCY_MS:
            raise DecisionContractError(
                "limit_exceeded", "latency_ms は0以上3600000以下にしてください"
            )
        _require_bool("confidence_calibrated", self.confidence_calibrated)
        if not isinstance(self.provenance, Provenance):
            raise DecisionContractError(
                "invalid_value", "provenance は Provenance である必要があります"
            )
        if self.confidence is not None:
            _check_unit("confidence", self.confidence)
        for name in ("model_id", "model_version", "frame_id", "turn_id", "session_id"):
            value = getattr(self, name)
            if value is not None:
                _require_text(
                    name,
                    value,
                    MAX_MODEL_LENGTH if name.startswith("model") else MAX_ID_LENGTH,
                )
        warnings = self.warnings
        if not isinstance(warnings, (list, tuple)) or len(warnings) > MAX_WARNINGS:
            raise DecisionContractError(
                "limit_exceeded", f"warnings は{MAX_WARNINGS}件以内の配列にしてください"
            )
        for item in warnings:
            _require_text("warnings の要素", item, MAX_WARNING_LENGTH)
        object.__setattr__(self, "latency_ms", latency)
        object.__setattr__(self, "warnings", tuple(warnings))
        object.__setattr__(
            self,
            "extensions",
            freeze_json(
                check_keyed_mapping(
                    "extensions", self.extensions, MAX_EXTENSIONS, EXT_KEY_PATTERN
                )
            ),
        )

    # {
    #   "責務": "共通項目をJSON用の辞書にする",
    #   "処理": ["必須項目を入れる", "値のある省略可の項目を入れる"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "result_id": self.result_id,
            "task_id": self.task_id,
            "provider_id": self.provider_id,
            "latency_ms": self.latency_ms,
            "confidence_calibrated": self.confidence_calibrated,
            "provenance": self.provenance.to_dict(),
            "warnings": list(self.warnings),
            "extensions": thaw_json(self.extensions),
        }
        for name in (
            "confidence",
            "model_id",
            "model_version",
            "frame_id",
            "turn_id",
            "session_id",
        ):
            value = getattr(self, name)
            if value is not None:
                data[name] = value
        return data

    # {
    #   "責務": "JSONの辞書から共通項目を読み込み、未知の項目と欠落を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "必須項目が揃っているか確かめる", "各項目を読む"],
    #   "引数": {"data": "共通項目のJSON辞書"},
    #   "戻り値": {"ResultMeta": "検査済みの共通項目"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> ResultMeta:
        mapping = require_mapping("meta", data)
        _check_known_keys(mapping, _META_KEYS)
        missing = [key for key in _REQUIRED_META_KEYS if key not in mapping]
        if missing:
            raise DecisionContractError(
                "invalid_value", f"meta の必須項目がありません: {', '.join(missing)}"
            )
        return cls(
            result_id=mapping["result_id"],
            task_id=mapping["task_id"],
            provider_id=mapping["provider_id"],
            latency_ms=mapping["latency_ms"],
            confidence_calibrated=mapping["confidence_calibrated"],
            provenance=Provenance.from_dict(mapping["provenance"]),
            confidence=optional_get(mapping, "confidence"),
            model_id=optional_get(mapping, "model_id"),
            model_version=optional_get(mapping, "model_version"),
            frame_id=optional_get(mapping, "frame_id"),
            turn_id=optional_get(mapping, "turn_id"),
            session_id=optional_get(mapping, "session_id"),
            warnings=optional_get(mapping, "warnings", []),
            extensions=optional_get(mapping, "extensions", {}),
        )


# {
#   "責務": "数値が有限で0以上1以下であることを検査する（確率・score・確信度に共通）",
#   "処理": ["有限の数か確かめる", "0以上1以下か確かめる"],
#   "引数": {"name": "フィールド名", "value": "検査する値"},
#   "戻り値": {"float": "検査に通った値"}
# }
def _check_unit(name: str, value: object) -> float:
    number = _require_number(name, value)
    if not 0.0 <= number <= 1.0:
        raise DecisionContractError(
            "limit_exceeded", f"{name} は0以上1以下にしてください"
        )
    return number


# {
#   "責務": "正規化座標の領域（x1,y1,x2,y2）を検査する。Actionの座標としては扱わない",
#   "処理": ["4要素か確かめる", "各値を0から1の範囲で確かめる", "x1<x2とy1<y2を確かめる"],
#   "引数": {"value": "[x1, y1, x2, y2]"},
#   "戻り値": {"tuple[float, ...]": "検査に通った領域"}
# }
def _check_bbox(value: object) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise DecisionContractError(
            "invalid_value", "bbox は4要素の配列である必要があります"
        )
    x1, y1, x2, y2 = (_check_unit("bbox", item) for item in value)
    if not (x1 < x2 and y1 < y2):
        raise DecisionContractError(
            "invalid_value", "bbox は左上と右下の順である必要があります"
        )
    return (x1, y1, x2, y2)


# {
#   "責務": "正規化座標の点列（多角形）を検査する",
#   "処理": ["配列か確かめる", "3点以上・上限以内か確かめる", "各点が2要素で0から1の範囲か確かめる"],
#   "引数": {"value": "[[x, y], ...]の配列"},
#   "戻り値": {"tuple[tuple[float, float], ...]": "検査に通った点列"}
# }
def _check_polygon(value: object) -> tuple[tuple[float, float], ...]:
    if not isinstance(value, (list, tuple)):
        raise DecisionContractError(
            "invalid_value", "polygon は配列である必要があります"
        )
    if not 3 <= len(value) <= MAX_POLYGON_POINTS:
        raise DecisionContractError(
            "limit_exceeded",
            f"polygon は3点以上{MAX_POLYGON_POINTS}点以内にしてください",
        )
    points: list[tuple[float, float]] = []
    for point in value:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise DecisionContractError(
                "invalid_value", "polygon の点は2要素である必要があります"
            )
        points.append(
            (_check_unit("polygon", point[0]), _check_unit("polygon", point[1]))
        )
    return tuple(points)


# {
#   "責務": "分類結果の1件（ラベルと得点）を表す。得点の大きい順などの並びは呼び出し側が決める",
#   "フィールド": {"labels": "ラベルの配列（一意）", "scores": "得点の配列（0〜1、labelsと同じ長さ）"}
# }
@dataclass(frozen=True)
class ClassificationResult:
    OUTPUT: ClassVar[OutputKind] = OutputKind.CLASSIFICATION
    meta: ResultMeta
    labels: tuple[str, ...]
    scores: tuple[float, ...]

    # {
    #   "責務": "ラベルと得点の組を検査する",
    #   "処理": ["ラベルを一意の文字列として検査する", "得点の件数を揃える", "各得点を0から1で確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        labels = require_unique_texts("labels", self.labels, MAX_CANDIDATES)
        if not isinstance(self.scores, (list, tuple)) or len(self.scores) != len(
            labels
        ):
            raise DecisionContractError(
                "invalid_value", "scores は labels と同じ件数である必要があります"
            )
        scores = tuple(_check_unit("scores", item) for item in self.scores)
        object.__setattr__(self, "labels", labels)
        object.__setattr__(self, "scores", scores)

    # {
    #   "責務": "ペイロードをJSON用の辞書にする",
    #   "処理": ["ラベルと得点を配列にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "ペイロードの辞書"}
    # }
    def payload_to_dict(self) -> dict[str, Any]:
        return {"labels": list(self.labels), "scores": list(self.scores)}

    # {
    #   "責務": "ペイロードの辞書から分類結果を作る",
    #   "処理": ["未知の項目を拒否する", "必須項目を読む"],
    #   "引数": {"meta": "共通項目", "payload": "ペイロードの辞書"},
    #   "戻り値": {"ClassificationResult": "検査済みの結果"}
    # }
    @classmethod
    def payload_from_dict(
        cls, meta: ResultMeta, payload: dict[str, Any]
    ) -> ClassificationResult:
        _check_known_keys(payload, {"labels", "scores"})
        return cls(
            meta=meta,
            labels=optional_get(payload, "labels"),
            scores=optional_get(payload, "scores"),
        )  # type: ignore[arg-type]


# {
#   "責務": "検出された1つの対象（ラベル・正規化領域・得点）を表す。領域はActionの座標として使わない",
#   "フィールド": {"class_label": "ラベル（省略可）", "bbox": "[x1, y1, x2, y2]（0〜1）", "score": "得点（0〜1）"}
# }
@dataclass(frozen=True)
class DetectedObject:
    class_label: str
    bbox: tuple[float, float, float, float]
    score: float

    # {
    #   "責務": "検出対象の値を検査する",
    #   "処理": ["ラベルの長さを確かめる", "領域を検査する", "得点を0から1で確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("class_label", self.class_label, MAX_ID_LENGTH)
        object.__setattr__(self, "bbox", _check_bbox(self.bbox))
        object.__setattr__(self, "score", _check_unit("score", self.score))

    # {
    #   "責務": "検出対象をJSON用の辞書にする",
    #   "処理": ["領域を配列にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "class_label": self.class_label,
            "bbox": list(self.bbox),
            "score": self.score,
        }

    # {
    #   "責務": "JSONの辞書から検出対象を読み込み、未知の項目を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "各項目を読む"],
    #   "引数": {"data": "検出対象のJSON辞書"},
    #   "戻り値": {"DetectedObject": "検査済みの検出対象"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> DetectedObject:
        mapping = require_mapping("object", data)
        _check_known_keys(mapping, {"class_label", "bbox", "score"})
        return cls(
            class_label=optional_get(mapping, "class_label"),
            bbox=optional_get(mapping, "bbox"),
            score=optional_get(mapping, "score"),
        )  # type: ignore[arg-type]


# {
#   "責務": "検出結果を表す。対象は0件でもよい",
#   "フィールド": {"objects": "検出対象の配列（256件以内）"}
# }
@dataclass(frozen=True)
class DetectionResult:
    OUTPUT: ClassVar[OutputKind] = OutputKind.DETECTION
    meta: ResultMeta
    objects: tuple[DetectedObject, ...]

    # {
    #   "責務": "検出対象の件数と型を検査する",
    #   "処理": ["件数の上限を確かめる", "各要素が検出対象か確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        objects = _as_items("objects", self.objects, MAX_CANDIDATES, DetectedObject)
        object.__setattr__(self, "objects", objects)

    # {
    #   "責務": "ペイロードをJSON用の辞書にする",
    #   "処理": ["各対象をJSON用の辞書にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "ペイロードの辞書"}
    # }
    def payload_to_dict(self) -> dict[str, Any]:
        return {"objects": [item.to_dict() for item in self.objects]}

    # {
    #   "責務": "ペイロードの辞書から検出結果を作る",
    #   "処理": ["未知の項目を拒否する", "各対象を読む"],
    #   "引数": {"meta": "共通項目", "payload": "ペイロードの辞書"},
    #   "戻り値": {"DetectionResult": "検査済みの結果"}
    # }
    @classmethod
    def payload_from_dict(
        cls, meta: ResultMeta, payload: dict[str, Any]
    ) -> DetectionResult:
        _check_known_keys(payload, {"objects"})
        items = optional_get(payload, "objects")
        if not isinstance(items, list):
            raise DecisionContractError(
                "invalid_value", "objects は配列である必要があります"
            )
        return cls(
            meta=meta, objects=tuple(DetectedObject.from_dict(item) for item in items)
        )


# {
#   "責務": "1つのマスクを表す。マスクの形は参照・多角形・ランレングスのどれか1つだけで、Actionの座標としては扱わない",
#   "フィールド": {
#     "score": "得点（0〜1）",
#     "class_label": "ラベル（省略可）",
#     "mask_ref": "マスクの参照（ResourceRef）。省略可",
#     "polygon": "正規化座標の点列。省略可",
#     "rle": "ランレングスの配列（0以上の整数）。省略可"
#   }
# }
@dataclass(frozen=True)
class SegmentMask:
    score: float
    class_label: str | None = None
    mask_ref: ResourceRef | None = None
    polygon: tuple[tuple[float, float], ...] | None = None
    rle: tuple[int, ...] | None = None

    # {
    #   "責務": "マスクの値を検査し、形がちょうど1つであることを確かめる",
    #   "処理": ["得点とラベルを検査する", "形の指定が1つだけか確かめる", "各形式の件数と値を検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        object.__setattr__(self, "score", _check_unit("score", self.score))
        if self.class_label is not None:
            _require_text("class_label", self.class_label, MAX_ID_LENGTH)
        given = [item is not None for item in (self.mask_ref, self.polygon, self.rle)]
        if sum(given) != 1:
            raise DecisionContractError(
                "invalid_value",
                "マスクの形は mask_ref・polygon・rle のどれか1つだけにしてください",
            )
        if self.mask_ref is not None:
            if not isinstance(self.mask_ref, ResourceRef):
                raise DecisionContractError(
                    "invalid_value", "mask_ref は ResourceRef である必要があります"
                )
        if self.polygon is not None:
            object.__setattr__(self, "polygon", _check_polygon(self.polygon))
        if self.rle is not None:
            object.__setattr__(self, "rle", _check_rle(self.rle))

    # {
    #   "責務": "マスクをJSON用の辞書にする",
    #   "処理": ["得点を入れる", "ラベルがあれば入れる", "指定された形式だけを入れる"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"score": self.score}
        if self.class_label is not None:
            data["class_label"] = self.class_label
        if self.mask_ref is not None:
            data["mask_ref"] = self.mask_ref.to_dict()
        if self.polygon is not None:
            data["polygon"] = [list(point) for point in self.polygon]
        if self.rle is not None:
            data["rle"] = list(self.rle)
        return data

    # {
    #   "責務": "JSONの辞書からマスクを読み込み、未知の項目を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "形式ごとに読み込む"],
    #   "引数": {"data": "マスクのJSON辞書"},
    #   "戻り値": {"SegmentMask": "検査済みのマスク"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> SegmentMask:
        mapping = require_mapping("mask", data)
        _check_known_keys(
            mapping, {"score", "class_label", "mask_ref", "polygon", "rle"}
        )
        mask_ref = optional_get(mapping, "mask_ref")
        return cls(
            score=optional_get(mapping, "score"),  # type: ignore[arg-type]
            class_label=optional_get(mapping, "class_label"),
            mask_ref=None if mask_ref is None else ResourceRef.from_dict(mask_ref),
            polygon=optional_get(mapping, "polygon"),
            rle=optional_get(mapping, "rle"),
        )


# {
#   "責務": "領域の結果を表す。マスクはActionの座標へ直結させず、利用側が意味を解釈する",
#   "フィールド": {"masks": "マスクの配列（256件以内。0件でもよい）"}
# }
@dataclass(frozen=True)
class SegmentationResult:
    OUTPUT: ClassVar[OutputKind] = OutputKind.SEGMENTATION
    meta: ResultMeta
    masks: tuple[SegmentMask, ...]

    # {
    #   "責務": "マスクの件数と型を検査する",
    #   "処理": ["件数の上限を確かめる", "各要素がマスクか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        object.__setattr__(
            self, "masks", _as_items("masks", self.masks, MAX_CANDIDATES, SegmentMask)
        )

    # {
    #   "責務": "ペイロードをJSON用の辞書にする",
    #   "処理": ["各マスクをJSON用の辞書にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "ペイロードの辞書"}
    # }
    def payload_to_dict(self) -> dict[str, Any]:
        return {"masks": [item.to_dict() for item in self.masks]}

    # {
    #   "責務": "ペイロードの辞書から領域の結果を作る",
    #   "処理": ["未知の項目を拒否する", "各マスクを読む"],
    #   "引数": {"meta": "共通項目", "payload": "ペイロードの辞書"},
    #   "戻り値": {"SegmentationResult": "検査済みの結果"}
    # }
    @classmethod
    def payload_from_dict(
        cls, meta: ResultMeta, payload: dict[str, Any]
    ) -> SegmentationResult:
        _check_known_keys(payload, {"masks"})
        items = optional_get(payload, "masks")
        if not isinstance(items, list):
            raise DecisionContractError(
                "invalid_value", "masks は配列である必要があります"
            )
        return cls(
            meta=meta, masks=tuple(SegmentMask.from_dict(item) for item in items)
        )


# {
#   "責務": "ランレングスの配列を検査する",
#   "処理": ["配列か確かめる", "件数の上限と空を確かめる", "各値を0以上の整数として確かめる"],
#   "引数": {"value": "ランレングスの配列"},
#   "戻り値": {"tuple[int, ...]": "検査に通った配列"}
# }
def _check_rle(value: object) -> tuple[int, ...]:
    if not isinstance(value, (list, tuple)) or not value:
        raise DecisionContractError(
            "invalid_value", "rle は空でない配列である必要があります"
        )
    if len(value) > MAX_RLE_RUNS:
        raise DecisionContractError(
            "limit_exceeded", f"rle は{MAX_RLE_RUNS}件以内にしてください"
        )
    return tuple(require_int("rle", item, 0, 2**53) for item in value)


# {
#   "責務": "埋め込みの値の結果を表す。ベクトルは直接の値か参照のどちらか1つ",
#   "フィールド": {
#     "dimension": "次元数（1〜8192）",
#     "metric_hint": "距離の見方のヒント",
#     "inline_vector": "直接のベクトル（有限の数、次元数と同じ件数）。参照と排他",
#     "vector_ref": "ベクトルの参照（ResourceRef）。直接と排他"
#   }
# }
@dataclass(frozen=True)
class EmbeddingResult:
    OUTPUT: ClassVar[OutputKind] = OutputKind.EMBEDDING
    meta: ResultMeta
    dimension: int
    metric_hint: MetricHint
    inline_vector: tuple[float, ...] | None = None
    vector_ref: ResourceRef | None = None

    # {
    #   "責務": "次元とベクトルの形を検査する。ベクトルは直接か参照のどちらか1つだけ",
    #   "処理": ["次元の範囲を確かめる", "距離のヒントを列挙にする", "直接と参照が1つだけか確かめる", "直接の値は次元と件数の一致と有限性を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        require_int("dimension", self.dimension, 1, MAX_VECTOR_DIM)
        object.__setattr__(
            self, "metric_hint", _to_enum(MetricHint, self.metric_hint, "metric_hint")
        )
        if (self.inline_vector is None) == (self.vector_ref is None):
            raise DecisionContractError(
                "invalid_value",
                "ベクトルは inline_vector と vector_ref のどちらか1つだけにしてください",
            )
        if self.inline_vector is not None:
            if (
                not isinstance(self.inline_vector, (list, tuple))
                or len(self.inline_vector) != self.dimension
            ):
                raise DecisionContractError(
                    "invalid_value",
                    "inline_vector の件数は dimension と一致させてください",
                )
            values = tuple(
                _require_number("inline_vector", item) for item in self.inline_vector
            )
            if not all(math.isfinite(item) for item in values):
                raise DecisionContractError(
                    "invalid_value", "inline_vector は有限の数である必要があります"
                )
            object.__setattr__(self, "inline_vector", values)
        if self.vector_ref is not None and not isinstance(self.vector_ref, ResourceRef):
            raise DecisionContractError(
                "invalid_value", "vector_ref は ResourceRef である必要があります"
            )

    # {
    #   "責務": "ペイロードをJSON用の辞書にする",
    #   "処理": ["次元と距離のヒントを入れる", "直接か参照のどちらかを入れる"],
    #   "引数": [],
    #   "戻り値": {"dict": "ペイロードの辞書"}
    # }
    def payload_to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "dimension": self.dimension,
            "metric_hint": self.metric_hint.value,
        }
        if self.inline_vector is not None:
            data["inline_vector"] = list(self.inline_vector)
        if self.vector_ref is not None:
            data["vector_ref"] = self.vector_ref.to_dict()
        return data

    # {
    #   "責務": "ペイロードの辞書から埋め込み結果を作る",
    #   "処理": ["未知の項目を拒否する", "参照があれば読む", "各項目を読む"],
    #   "引数": {"meta": "共通項目", "payload": "ペイロードの辞書"},
    #   "戻り値": {"EmbeddingResult": "検査済みの結果"}
    # }
    @classmethod
    def payload_from_dict(
        cls, meta: ResultMeta, payload: dict[str, Any]
    ) -> EmbeddingResult:
        _check_known_keys(
            payload, {"dimension", "metric_hint", "inline_vector", "vector_ref"}
        )
        ref = optional_get(payload, "vector_ref")
        return cls(
            meta=meta,
            dimension=optional_get(payload, "dimension"),  # type: ignore[arg-type]
            metric_hint=optional_get(payload, "metric_hint"),  # type: ignore[arg-type]
            inline_vector=optional_get(payload, "inline_vector"),
            vector_ref=None if ref is None else ResourceRef.from_dict(ref),
        )


# {
#   "責務": "テキストの結果を表す。OCR・説明・抽出・推論の結果を含む",
#   "フィールド": {
#     "text": "テキスト（8000文字以内。空でもよい）",
#     "structured_fields": "構造化された項目（JSON互換の辞書、16KiB以内）。省略可"
#   }
# }
@dataclass(frozen=True)
class TextResult:
    OUTPUT: ClassVar[OutputKind] = OutputKind.TEXT
    meta: ResultMeta
    text: str
    structured_fields: dict[str, Any] | None = None

    # {
    #   "責務": "テキストと構造化項目を検査する",
    #   "処理": ["テキストの長さを確かめる", "構造化項目があればJSON互換と大きさを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("text", self.text, MAX_RESULT_TEXT, allow_empty=True)
        if self.structured_fields is not None:
            fields = normalize_json(
                "structured_fields",
                require_mapping("structured_fields", self.structured_fields),
            )
            check_structured_size("structured_fields", fields)
            object.__setattr__(self, "structured_fields", fields)

    # {
    #   "責務": "ペイロードをJSON用の辞書にする",
    #   "処理": ["テキストを入れる", "構造化項目があれば入れる"],
    #   "引数": [],
    #   "戻り値": {"dict": "ペイロードの辞書"}
    # }
    def payload_to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"text": self.text}
        if self.structured_fields is not None:
            data["structured_fields"] = self.structured_fields
        return data

    # {
    #   "責務": "ペイロードの辞書からテキストの結果を作る",
    #   "処理": ["未知の項目を拒否する", "各項目を読む"],
    #   "引数": {"meta": "共通項目", "payload": "ペイロードの辞書"},
    #   "戻り値": {"TextResult": "検査済みの結果"}
    # }
    @classmethod
    def payload_from_dict(cls, meta: ResultMeta, payload: dict[str, Any]) -> TextResult:
        _check_known_keys(payload, {"text", "structured_fields"})
        return cls(
            meta=meta,
            text=optional_get(payload, "text"),
            structured_fields=optional_get(payload, "structured_fields"),
        )  # type: ignore[arg-type]


# {
#   "責務": "判断の結果を表す。#525のCandidateDecisionResultを包み、Actionへ進められる唯一の型",
#   "フィールド": {
#     "meta": "共通項目（decisionと同じ値を持ち、生成時に一致を検査する）",
#     "decision": "#525の判断の結果"
#   }
# }
@dataclass(frozen=True)
class DecisionResult:
    OUTPUT: ClassVar[OutputKind] = OutputKind.DECISION
    meta: ResultMeta
    decision: CandidateDecisionResult

    # {
    #   "責務": "判断の結果と共通項目が同じ値を持つことを検査する",
    #   "処理": ["判断の結果の型を確かめる", "識別子・Provider・処理時間・確信度・校正の区別が一致するか確かめる", "frameとturnの束縛が一致するか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.decision, CandidateDecisionResult):
            raise DecisionContractError(
                "invalid_value",
                "decision は CandidateDecisionResult である必要があります",
            )
        pairs = (
            (self.meta.task_id, self.decision.request_id, "task_id"),
            (self.meta.provider_id, self.decision.provider_id, "provider_id"),
            (self.meta.latency_ms, self.decision.latency_ms, "latency_ms"),
            (self.meta.confidence, self.decision.confidence, "confidence"),
            (
                self.meta.confidence_calibrated,
                self.decision.confidence_calibrated,
                "confidence_calibrated",
            ),
            (self.meta.frame_id, self.decision.snapshot_id, "frame_id と snapshot_id"),
            (self.meta.turn_id, self.decision.turn_id, "turn_id"),
        )
        for left, right, name in pairs:
            if left != right:
                raise DecisionContractError(
                    "invalid_value", f"{name} が判断の結果と一致しません"
                )

    # {
    #   "責務": "判断の結果をActionへ渡すための取り出し口。Vision・テキスト・埋め込みの結果にはこの取り出し口を置かない",
    #   "処理": ["包んだ#525の結果をそのまま返す"],
    #   "引数": [],
    #   "戻り値": {"CandidateDecisionResult": "包んでいる判断の結果"}
    # }
    def as_candidate_result(self) -> CandidateDecisionResult:
        return self.decision

    # {
    #   "責務": "ペイロードをJSON用の辞書にする",
    #   "処理": ["判断の結果をJSON用の辞書にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "ペイロードの辞書"}
    # }
    def payload_to_dict(self) -> dict[str, Any]:
        return {"decision": self.decision.to_dict()}

    # {
    #   "責務": "ペイロードの辞書から判断の結果を作る",
    #   "処理": ["未知の項目を拒否する", "判断の結果を#525の型で読む"],
    #   "引数": {"meta": "共通項目", "payload": "ペイロードの辞書"},
    #   "戻り値": {"DecisionResult": "検査済みの結果"}
    # }
    @classmethod
    def payload_from_dict(
        cls, meta: ResultMeta, payload: dict[str, Any]
    ) -> DecisionResult:
        _check_known_keys(payload, {"decision"})
        return cls(
            meta=meta,
            decision=CandidateDecisionResult.from_dict(
                require_mapping("decision", optional_get(payload, "decision"))
            ),
        )


# 出力の種類から結果の型を引く対応表。
_PAYLOAD_TYPES: dict[OutputKind, Any] = {
    OutputKind.CLASSIFICATION: ClassificationResult,
    OutputKind.DETECTION: DetectionResult,
    OutputKind.SEGMENTATION: SegmentationResult,
    OutputKind.EMBEDDING: EmbeddingResult,
    OutputKind.TEXT: TextResult,
    OutputKind.DECISION: DecisionResult,
}

# 結果の型の和。
InferenceResult = (
    ClassificationResult
    | DetectionResult
    | SegmentationResult
    | EmbeddingResult
    | TextResult
    | DecisionResult
)
# 結果の型の組。isinstance の検査に使う。
_RESULT_TYPES = (
    ClassificationResult,
    DetectionResult,
    SegmentationResult,
    EmbeddingResult,
    TextResult,
    DecisionResult,
)


# {
#   "責務": "同じ型の要素の配列を件数の上限つきで検査する",
#   "処理": ["配列かタプルか確かめる", "件数の上限を確かめる", "各要素が指定の型か確かめる"],
#   "引数": {"name": "フィールド名", "value": "検査する値", "max_count": "件数の上限", "item_type": "要素の型"},
#   "戻り値": {"tuple": "検査に通った要素の組"}
# }
def _as_items(
    name: str, value: object, max_count: int, item_type: type
) -> tuple[Any, ...]:
    if not isinstance(value, (list, tuple)):
        raise DecisionContractError(
            "invalid_value", f"{name} は配列である必要があります"
        )
    if len(value) > max_count:
        raise DecisionContractError(
            "limit_exceeded", f"{name} は{max_count}件以内にしてください"
        )
    for item in value:
        if not isinstance(item, item_type):
            raise DecisionContractError("invalid_value", f"{name} の要素の型が不正です")
    return tuple(value)


# {
#   "責務": "結果をJSON用の辞書にする。版・出力の種類・共通項目・ペイロードを同じ形で入れる",
#   "処理": ["版の2項目を入れる", "出力の種類を文字列にする", "共通項目とペイロードを入れる"],
#   "引数": {"result": "結果"},
#   "戻り値": {"dict": "JSON用の辞書"}
# }
def result_to_dict(result: InferenceResult) -> dict[str, Any]:
    return {
        "schema": SCHEMA_RESULT,
        "schema_version": SCHEMA_VERSION,
        "output": result.OUTPUT.value,
        "meta": result.meta.to_dict(),
        "payload": result.payload_to_dict(),
    }


# {
#   "責務": "JSONの辞書から結果を読み込む。版・出力の種類・未知の項目を確かめてから型を選ぶ",
#   "処理": ["辞書か確かめる", "版の文字列と整数を確かめる", "未知の項目を拒否する", "出力の種類から型を選ぶ", "共通項目とペイロードを型に渡す"],
#   "引数": {"data": "結果のJSON辞書"},
#   "戻り値": {"InferenceResult": "検査済みの結果"}
# }
def result_from_dict(data: object) -> InferenceResult:
    mapping = require_mapping("result", data)
    if mapping.get("schema") != SCHEMA_RESULT:
        raise DecisionContractError(
            "unsupported_version", "schema が inference_result/v2 ではありません"
        )
    version = mapping.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise DecisionContractError(
            "unsupported_version", "schema_version は 2 である必要があります"
        )
    _check_known_keys(mapping, _RESULT_KEYS)
    if "output" not in mapping or "meta" not in mapping or "payload" not in mapping:
        raise DecisionContractError("invalid_value", "output・meta・payload が必要です")
    output = _to_enum(OutputKind, mapping["output"], "output")
    meta = ResultMeta.from_dict(mapping["meta"])
    payload = require_mapping("payload", mapping["payload"])
    return _PAYLOAD_TYPES[output].payload_from_dict(meta, payload)


# {
#   "責務": "結果が要求に束縛されているかを検査する。task・出力の型・frame・turn・候補・classの一致を確かめる",
#   "処理": ["要求の型を確かめる", "task_idと出力の型が要求と一致するか確かめる", "frame・turn・sessionの束縛を確かめる", "class_setの入力があればラベルを包含で確かめる", "判断の結果は候補集合の中の選択と確率だけを許す"],
#   "引数": {"request": "要求", "result": "結果"},
#   "戻り値": []
# }
def validate_result_v2(request: InferenceTaskRequest, result: InferenceResult) -> None:
    if not isinstance(request, InferenceTaskRequest):
        raise DecisionContractError(
            "invalid_value", "request は InferenceTaskRequest である必要があります"
        )
    if not isinstance(result, _RESULT_TYPES):
        raise DecisionContractError(
            "invalid_value", "result は推論の結果の型である必要があります"
        )
    if result.OUTPUT is not request.desired_output:
        raise DecisionContractError(
            "invalid_value", "結果の型が要求の desired_output と一致しません"
        )
    if result.meta.task_id != request.task_id:
        raise DecisionContractError("invalid_value", "task_id が要求と一致しません")
    for name in ("frame_id", "turn_id", "session_id"):
        expected = getattr(request, name)
        actual = getattr(result.meta, name)
        if expected is not None and actual != expected:
            raise DecisionContractError("invalid_value", f"{name} が要求と一致しません")
    class_names = _union_inputs(request, InputKind.CLASS_SET)
    if class_names is not None:
        _check_within("class", _labels_of(result), class_names)
    if isinstance(result, DecisionResult):
        candidates = _union_inputs(request, InputKind.CANDIDATE_SET)
        if candidates is None:
            raise DecisionContractError(
                "invalid_value", "判断の結果には候補集合の入力が必要です"
            )
        if result.decision.selected_action_id not in candidates:
            raise DecisionContractError("invalid_value", "選んだ候補が候補集合の外です")
        probabilities = result.decision.probability_by_action
        if probabilities is not None:
            if not isinstance(probabilities, dict):
                raise DecisionContractError(
                    "invalid_value", "probability_by_action は辞書である必要があります"
                )
            _check_within("probability_by_action", tuple(probabilities), candidates)


# {
#   "責務": "要求の同じ種類の入力の値を集めて1つの集合にする。入力が無ければNoneを返す",
#   "処理": ["同じ種類の入力を探す", "無ければNoneを返す", "値を集合にまとめる"],
#   "引数": {"request": "要求", "kind": "入力の種類"},
#   "戻り値": {"frozenset[str] | None": "集めた値、または入力が無いことを示すNone"}
# }
def _union_inputs(
    request: InferenceTaskRequest, kind: InputKind
) -> frozenset[str] | None:
    collected: set[str] = set()
    found = False
    for item in request.inputs:
        if item.kind is kind:
            found = True
            collected.update(item.value)
    return frozenset(collected) if found else None


# {
#   "責務": "結果が持つラベル（分類・検出・マスク）を集める",
#   "処理": ["結果の型ごとにラベルを読む", "無いものは含めない"],
#   "引数": {"result": "結果"},
#   "戻り値": {"tuple[str, ...]": "ラベルの組"}
# }
def _labels_of(result: InferenceResult) -> tuple[str, ...]:
    if isinstance(result, ClassificationResult):
        return result.labels
    if isinstance(result, DetectionResult):
        return tuple(item.class_label for item in result.objects)
    if isinstance(result, SegmentationResult):
        return tuple(
            item.class_label for item in result.masks if item.class_label is not None
        )
    return ()


# {
#   "責務": "値の組がすべて許可された集合に含まれることを確かめる（範囲外を拒否する）",
#   "処理": ["各値が集合にあるか確かめる", "1つでも無ければ拒否する"],
#   "引数": {"name": "項目名", "values": "確かめる値の組", "allowed": "許可された集合"},
#   "戻り値": []
# }
def _check_within(name: str, values: tuple[str, ...], allowed: frozenset[str]) -> None:
    for value in values:
        if value not in allowed:
            raise DecisionContractError(
                "invalid_value", f"{name} が入力の集合の外です: {value}"
            )
