"""InferenceTask v2の要求（Request）と版付きschemaの検査（Issue #522）。

設計: doc/design/issue-522-inference-task-v2.md
Vendorに依存しない要求を1つの型で表す。v1の契約（inference_provider/v1）と#525の判断契約は変更しない。
結果の型は inference_result_v2.py に置く。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_CANDIDATES,
    MAX_DEADLINE_MS,
    MAX_ID_LENGTH,
    MIN_DEADLINE_MS,
    DecisionContractError,
    _check_known_keys,
    _require_number,
    _require_text,
    _to_enum,
)

# 版の識別子。要求の`schema`と`schema_version`の両方で検査する。
SCHEMA_TASK = "inference_task/v2"
SCHEMA_VERSION = 2
# 入力・オプション・拡張・文字列などの上限。
MAX_INPUTS = 16
MAX_TEXT_INPUT = 8000
MAX_STRUCTURED_BYTES = 16384
MAX_OPTIONS = 32
MAX_EXTENSIONS = 8
MAX_JSON_DEPTH = 8
MAX_SHA256_LENGTH = 64
# 拡張kind・拡張鍵の形式（namespace.name）。
_EXT_NAME = r"[a-z][a-z0-9_]{0,31}\.[a-z][a-z0-9_]{0,63}"
_EXT_KIND_PATTERN = re.compile(r"ext:" + _EXT_NAME)
EXT_KEY_PATTERN = re.compile(_EXT_NAME)
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


# {
#   "責務": "要求が求めるtask kindを表す。標準の17種類を固定し、拡張はext形式の文字列として別に扱う",
#   "フィールド": {"値": "Text 5種・Vision 7種・Decision/Reasoning 5種の固定の列挙"}
# }
class TaskKind(str, Enum):
    TEXT_CLASSIFY = "TEXT_CLASSIFY"
    TEXT_EMBED = "TEXT_EMBED"
    TEXT_RERANK = "TEXT_RERANK"
    TEXT_EXTRACT = "TEXT_EXTRACT"
    TEXT_REASON = "TEXT_REASON"
    IMAGE_CLASSIFY = "IMAGE_CLASSIFY"
    OBJECT_DETECT = "OBJECT_DETECT"
    IMAGE_SEGMENT = "IMAGE_SEGMENT"
    OCR = "OCR"
    IMAGE_EMBED = "IMAGE_EMBED"
    IMAGE_DESCRIBE = "IMAGE_DESCRIBE"
    VISUAL_QUESTION_ANSWER = "VISUAL_QUESTION_ANSWER"
    CANDIDATE_DECISION = "CANDIDATE_DECISION"
    SCORE_CANDIDATES = "SCORE_CANDIDATES"
    BINARY_GATE = "BINARY_GATE"
    PLAN = "PLAN"
    STRUCTURED_REASONING = "STRUCTURED_REASONING"


# {
#   "責務": "期待する結果の型を表す。結果の検査と、判断の結果だけがActionへ進む区別に使う",
#   "フィールド": {"値": "classification・detection・segmentation・embedding・text・decisionの固定6種類"}
# }
class OutputKind(str, Enum):
    CLASSIFICATION = "classification"
    DETECTION = "detection"
    SEGMENTATION = "segmentation"
    EMBEDDING = "embedding"
    TEXT = "text"
    DECISION = "decision"


# {
#   "責務": "要求の入力の種類を表す。入力ごとに形と上限を分けて検査する",
#   "フィールド": {"値": "inline_text・structured・resource_ref・candidate_set・class_set・roi_ref・previous_result_refの7種類"}
# }
class InputKind(str, Enum):
    INLINE_TEXT = "inline_text"
    STRUCTURED = "structured"
    RESOURCE_REF = "resource_ref"
    CANDIDATE_SET = "candidate_set"
    CLASS_SET = "class_set"
    ROI_REF = "roi_ref"
    PREVIOUS_RESULT_REF = "previous_result_ref"


# {
#   "責務": "要求の扱い区分を表す。強制（Consentや送信の可否）は別の仕組みが行い、ここでは区分の宣言だけを保持する",
#   "フィールド": {"値": "public・local_only・user_privateの固定3種類"}
# }
class PrivacyClass(str, Enum):
    PUBLIC = "public"
    LOCAL_ONLY = "local_only"
    USER_PRIVATE = "user_private"


# {
#   "責務": "要求の優先度を表す。数値体系は未定のため、3段階の区分だけを持つ",
#   "フィールド": {"値": "background・normal・urgentの固定3種類"}
# }
class Priority(str, Enum):
    BACKGROUND = "background"
    NORMAL = "normal"
    URGENT = "urgent"


# 標準のtask kindごとに、期待する結果の型を1つに決める対応表。
TASK_OUTPUT: dict[TaskKind, OutputKind] = {
    TaskKind.TEXT_CLASSIFY: OutputKind.CLASSIFICATION,
    TaskKind.TEXT_EMBED: OutputKind.EMBEDDING,
    TaskKind.TEXT_RERANK: OutputKind.CLASSIFICATION,
    TaskKind.TEXT_EXTRACT: OutputKind.TEXT,
    TaskKind.TEXT_REASON: OutputKind.TEXT,
    TaskKind.IMAGE_CLASSIFY: OutputKind.CLASSIFICATION,
    TaskKind.OBJECT_DETECT: OutputKind.DETECTION,
    TaskKind.IMAGE_SEGMENT: OutputKind.SEGMENTATION,
    TaskKind.OCR: OutputKind.TEXT,
    TaskKind.IMAGE_EMBED: OutputKind.EMBEDDING,
    TaskKind.IMAGE_DESCRIBE: OutputKind.TEXT,
    TaskKind.VISUAL_QUESTION_ANSWER: OutputKind.TEXT,
    TaskKind.CANDIDATE_DECISION: OutputKind.DECISION,
    TaskKind.SCORE_CANDIDATES: OutputKind.DECISION,
    TaskKind.BINARY_GATE: OutputKind.DECISION,
    TaskKind.PLAN: OutputKind.TEXT,
    TaskKind.STRUCTURED_REASONING: OutputKind.TEXT,
}

# 判断の結果を要求する時に、候補集合（candidate_set）の入力を必須にする件数。
_DECISION_CANDIDATE_SETS = 1

_REQUEST_KEYS = {
    "schema",
    "schema_version",
    "task_id",
    "task_kind",
    "inputs",
    "options",
    "desired_output",
    "deadline_ms",
    "priority",
    "session_id",
    "frame_id",
    "turn_id",
    "provenance",
    "privacy_class",
    "extensions",
}
_REQUIRED_REQUEST_KEYS = (
    "schema",
    "schema_version",
    "task_id",
    "task_kind",
    "desired_output",
    "provenance",
    "privacy_class",
)


# {
#   "責務": "拡張の形式（ext:namespace.name）を読み、標準のkindか拡張のkindかを区別する",
#   "処理": ["標準のkindに一致するか確かめる", "ext形式に一致するか確かめる", "どちらでもなければ拒否する"],
#   "引数": {"value": "要求のtask kindの値"},
#   "戻り値": {"TaskKind|str": "標準のkindか、検査済みの拡張kindの文字列"}
# }
def parse_task_kind(value: object) -> TaskKind | str:
    if isinstance(value, TaskKind):
        return value
    if isinstance(value, str):
        try:
            return TaskKind(value)
        except ValueError:
            if _EXT_KIND_PATTERN.fullmatch(value):
                return value
    raise DecisionContractError("invalid_value", f"task_kind の値が不正です: {value!r}")


# {
#   "責務": "辞書の値であることを確かめ、そのまま返す",
#   "処理": ["辞書型か確かめる", "辞書でなければ拒否する"],
#   "引数": {"name": "フィールド名", "value": "検査する値"},
#   "戻り値": {"dict": "検査に通った辞書"}
# }
def require_mapping(name: str, value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DecisionContractError(
            "invalid_value", f"{name} は辞書である必要があります"
        )
    return value


# {
#   "責務": "任意項目を辞書から読む。キーが無ければ既定値、キーがあって null なら拒否する（省略と null を区別する）",
#   "処理": ["キーが無ければ既定値を返す", "値が None なら invalid_value で拒否する", "あれば値を返す"],
#   "引数": {"mapping": "読み込み元の辞書", "key": "項目名", "default": "キーが無い時の既定値"},
#   "戻り値": {"Any": "項目の値、または既定値"}
# }
def optional_get(mapping: dict[str, Any], key: str, default: Any = None) -> Any:
    # 省略と null を区別し、null を「省略」と同じ扱いにしない（版付き schema の厳密化）。
    if key not in mapping:
        return default
    value = mapping[key]
    if value is None:
        raise DecisionContractError(
            "invalid_value", f"{key} は省略するか値を入れてください（null は不可）"
        )
    return value


# {
#   "責務": "JSON互換の値を不変な形（読み取り専用の辞書と組）に変える。保持する値を呼出し側の変更から切り離す",
#   "処理": ["辞書を読み取り専用の辞書へ再帰で変える", "配列を組へ再帰で変える", "それ以外はそのまま返す"],
#   "引数": {"value": "検査済みの値"},
#   "戻り値": {"Any": "不変化した値"}
# }
def freeze_json(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_json(item) for item in value)
    return value


# {
#   "責務": "不変化したJSON互換の値を、JSONへ出せる可変の値に戻す",
#   "処理": ["読み取り専用の辞書を辞書へ再帰で戻す", "組を配列へ再帰で戻す", "それ以外はそのまま返す"],
#   "引数": {"value": "不変化した値"},
#   "戻り値": {"Any": "JSON用の可変な値"}
# }
def thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json(item) for item in value]
    return value


# {
#   "責務": "整数フィールドが真偽値でない整数であり、範囲内であることを検査する",
#   "処理": ["真偽値を拒否する", "整数以外を拒否する", "範囲外を拒否する"],
#   "引数": {"name": "フィールド名", "value": "検査する値", "low": "下限", "high": "上限"},
#   "戻り値": {"int": "検査に通った整数"}
# }
def require_int(name: str, value: object, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DecisionContractError(
            "invalid_value", f"{name} は整数である必要があります"
        )
    if not low <= value <= high:
        raise DecisionContractError(
            "limit_exceeded", f"{name} は{low}以上{high}以下にしてください"
        )
    return value


# {
#   "責務": "JSON互換の値を検査し、タプルを配列へ揃えた値を返す。NaNと無限大を拒否する",
#   "処理": ["深さの上限を確かめる", "真偽・整数・文字列・nullを通す", "有限の数だけ通す", "配列と辞書は中身を再帰で検査する", "それ以外は拒否する"],
#   "引数": {"name": "フィールド名", "value": "検査する値", "depth": "現在の入れ子の深さ"},
#   "戻り値": {"Any": "JSON互換に揃えた値"}
# }
def normalize_json(name: str, value: object, depth: int = 0) -> Any:
    if depth > MAX_JSON_DEPTH:
        raise DecisionContractError("limit_exceeded", f"{name} の入れ子が深すぎます")
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DecisionContractError(
                "invalid_value", f"{name} は有限の数である必要があります"
            )
        return value
    if isinstance(value, (list, tuple)):
        return [normalize_json(name, item, depth + 1) for item in value]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise DecisionContractError(
                    "invalid_value", f"{name} の鍵は文字列である必要があります"
                )
            normalized[key] = normalize_json(name, item, depth + 1)
        return normalized
    raise DecisionContractError(
        "invalid_value", f"{name} はJSON互換の値である必要があります"
    )


# {
#   "責務": "JSON互換の辞書のサイズを上限以内に保つ（大きな値の混入を止める）",
#   "処理": ["NaNを許さずJSON文字列にする", "UTF-8のバイト数を数える", "上限を超えたら拒否する"],
#   "引数": {"name": "フィールド名", "value": "検査する辞書"},
#   "戻り値": []
# }
def check_structured_size(name: str, value: dict[str, Any]) -> None:
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise DecisionContractError(
            "invalid_value", f"{name} はJSONにできません"
        ) from error
    if len(encoded.encode("utf-8")) > MAX_STRUCTURED_BYTES:
        raise DecisionContractError(
            "limit_exceeded", f"{name} は{MAX_STRUCTURED_BYTES}バイト以内にしてください"
        )


# {
#   "責務": "一意で空でない文字列の集合を、件数の上限つきで検査する",
#   "処理": ["配列かタプルか確かめる", "件数の上限と空を確かめる", "各要素を文字列として検査する", "重複を拒否する"],
#   "引数": {"name": "フィールド名", "value": "検査する値", "max_count": "件数の上限"},
#   "戻り値": {"tuple[str, ...]": "検査に通った集合"}
# }
def require_unique_texts(name: str, value: object, max_count: int) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise DecisionContractError(
            "invalid_value", f"{name} は配列である必要があります"
        )
    if not value:
        raise DecisionContractError("invalid_value", f"{name} は空にできません")
    if len(value) > max_count:
        raise DecisionContractError(
            "limit_exceeded", f"{name} は{max_count}件以内にしてください"
        )
    texts = tuple(_require_text(name, item, MAX_ID_LENGTH) for item in value)
    if len(set(texts)) != len(texts):
        raise DecisionContractError("invalid_value", f"{name} に重複があります")
    return texts


# {
#   "責務": "オプションと拡張の辞書を検査する。鍵は形式つき、値はJSON互換の有限な値に限る",
#   "処理": ["辞書か確かめる", "件数の上限を確かめる", "鍵の形式を確かめる", "値をJSON互換として検査する"],
#   "引数": {"name": "フィールド名", "value": "検査する辞書", "max_count": "件数の上限", "key_pattern": "鍵の形式の正規表現（Noneなら形式を問わない）"},
#   "戻り値": {"dict": "検査に通った辞書"}
# }
def check_keyed_mapping(
    name: str, value: object, max_count: int, key_pattern: re.Pattern[str] | None
) -> dict[str, Any]:
    mapping = require_mapping(name, value)
    if len(mapping) > max_count:
        raise DecisionContractError(
            "limit_exceeded", f"{name} は{max_count}件以内にしてください"
        )
    result: dict[str, Any] = {}
    for key, item in mapping.items():
        _require_text(f"{name} の鍵", key, MAX_ID_LENGTH)
        if key_pattern is not None and not key_pattern.fullmatch(key):
            raise DecisionContractError(
                "invalid_value",
                f"{name} の鍵は namespace.name 形式である必要があります: {key}",
            )
        result[key] = normalize_json(f"{name}.{key}", item)
    return result


# {
#   "責務": "参照先の資源を指す最小の参照型。取得や中身の読込は行わない（完全な型は#448で定める）",
#   "フィールド": {
#     "resource_id": "資源の識別子（1〜128文字）",
#     "media_type": "媒体の種類（1〜128文字）",
#     "sha256": "内容のSHA256（64桁の小文字の16進）。省略可"
#   }
# }
@dataclass(frozen=True)
class ResourceRef:
    resource_id: str
    media_type: str
    sha256: str | None = None

    # {
    #   "責務": "参照の値を検査する",
    #   "処理": ["識別子と媒体の種類の長さを確かめる", "sha256があれば64桁の16進か確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("resource_id", self.resource_id, MAX_ID_LENGTH)
        _require_text("media_type", self.media_type, MAX_ID_LENGTH)
        if self.sha256 is not None and not (
            isinstance(self.sha256, str)
            and len(self.sha256) == MAX_SHA256_LENGTH
            and _SHA256_PATTERN.fullmatch(self.sha256)
        ):
            raise DecisionContractError(
                "invalid_value", "sha256 は64桁の小文字の16進である必要があります"
            )

    # {
    #   "責務": "参照をJSON用の辞書にする",
    #   "処理": ["必須の2項目を入れる", "sha256があれば入れる"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "resource_id": self.resource_id,
            "media_type": self.media_type,
        }
        if self.sha256 is not None:
            data["sha256"] = self.sha256
        return data

    # {
    #   "責務": "JSONの辞書から参照を読み込み、未知の項目を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "必須項目を読む"],
    #   "引数": {"data": "参照のJSON辞書"},
    #   "戻り値": {"ResourceRef": "検査済みの参照"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> ResourceRef:
        mapping = require_mapping("resource_ref", data)
        _check_known_keys(mapping, {"resource_id", "media_type", "sha256"})
        return cls(
            resource_id=optional_get(mapping, "resource_id"),  # type: ignore[arg-type]
            media_type=optional_get(mapping, "media_type"),  # type: ignore[arg-type]
            sha256=optional_get(mapping, "sha256"),
        )


# {
#   "責務": "入力の種類ごとの値を検査し、要求の入力1件を表す",
#   "フィールド": {
#     "kind": "入力の種類",
#     "value": "入力の値（種類ごとに形が決まる）"
#   }
# }
@dataclass(frozen=True)
class InputItem:
    kind: InputKind
    value: Any

    # {
    #   "責務": "入力の種類と値の組を検査し、値を正規化する",
    #   "処理": ["種類を列挙に揃える", "種類に応じた検査で値を正規化する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        kind = _to_enum(InputKind, self.kind, "input.kind")
        value = _check_input_value(kind, self.value)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "value", value)

    # {
    #   "責務": "入力をJSON用の辞書にする",
    #   "処理": ["種類を文字列にする", "参照と集合を配列・辞書へ直す"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        value: Any = self.value
        if isinstance(value, ResourceRef):
            value = value.to_dict()
        else:
            value = thaw_json(value)
        return {"kind": self.kind.value, "value": value}

    # {
    #   "責務": "JSONの辞書から入力を読み込み、未知の項目を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "種類と値を読む"],
    #   "引数": {"data": "入力のJSON辞書"},
    #   "戻り値": {"InputItem": "検査済みの入力"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> InputItem:
        mapping = require_mapping("input", data)
        _check_known_keys(mapping, {"kind", "value"})
        if "kind" not in mapping or "value" not in mapping:
            raise DecisionContractError(
                "invalid_value", "入力には kind と value が必要です"
            )
        kind = _to_enum(InputKind, mapping["kind"], "input.kind")
        value: Any = mapping["value"]
        if kind is InputKind.RESOURCE_REF:
            value = ResourceRef.from_dict(value)
        return cls(kind=kind, value=value)


# {
#   "責務": "入力の種類ごとに値の形と上限を検査し、正規化した値を返す",
#   "処理": ["テキストは文字数を確かめる", "構造化データはJSONと大きさを確かめる", "参照は型を確かめる", "候補・classは一意で上限内か確かめる", "ROIは0から1の範囲で左上と右下の順か確かめる"],
#   "引数": {"kind": "入力の種類", "value": "検査する値"},
#   "戻り値": {"Any": "正規化した値"}
# }
def _check_input_value(kind: InputKind, value: Any) -> Any:
    if kind is InputKind.INLINE_TEXT:
        return _require_text("inline_text", value, MAX_TEXT_INPUT)
    if kind is InputKind.STRUCTURED:
        normalized = require_mapping("structured", value)
        normalized = normalize_json("structured", normalized)
        check_structured_size("structured", normalized)
        return freeze_json(normalized)
    if kind is InputKind.RESOURCE_REF:
        if isinstance(value, ResourceRef):
            return value
        return ResourceRef.from_dict(value)
    if kind is InputKind.CANDIDATE_SET:
        return require_unique_texts("candidate_set", value, MAX_CANDIDATES)
    if kind is InputKind.CLASS_SET:
        return require_unique_texts("class_set", value, MAX_CANDIDATES)
    if kind is InputKind.ROI_REF:
        return _check_roi(value)
    return _require_text("previous_result_ref", value, MAX_ID_LENGTH)


# {
#   "責務": "領域の座標を検査する。座標は枠に対する0から1の正規化値で、左上と右下の順になっていること",
#   "処理": ["4要素の配列か確かめる", "各値が有限の数で0から1の範囲か確かめる", "x1<x2とy1<y2を確かめる"],
#   "引数": {"value": "[x1, y1, x2, y2]の配列"},
#   "戻り値": {"tuple[float, ...]": "検査に通った座標"}
# }
def _check_roi(value: object) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise DecisionContractError(
            "invalid_value", "roi_ref は4要素の配列である必要があります"
        )
    x1, y1, x2, y2 = (_require_number("roi_ref", item) for item in value)
    for number in (x1, y1, x2, y2):
        if not 0.0 <= number <= 1.0:
            raise DecisionContractError(
                "invalid_value", "roi_ref は0以上1以下の正規化座標である必要があります"
            )
    if not (x1 < x2 and y1 < y2):
        raise DecisionContractError(
            "invalid_value", "roi_ref は左上と右下の順である必要があります"
        )
    return (x1, y1, x2, y2)


# {
#   "責務": "要求の出所（誰が何から作ったか）を保持する",
#   "フィールド": {
#     "requester": "要求した主体の識別子（1〜128文字）",
#     "source": "出所の説明（0〜128文字）",
#     "parent_task_id": "元になった要求の識別子。省略可"
#   }
# }
@dataclass(frozen=True)
class Provenance:
    requester: str
    source: str = ""
    parent_task_id: str | None = None

    # {
    #   "責務": "出所の値を検査する",
    #   "処理": ["主体の識別子の長さを確かめる", "出所の長さを確かめる", "親の識別子があれば長さを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("requester", self.requester, MAX_ID_LENGTH)
        _require_text("source", self.source, MAX_ID_LENGTH, allow_empty=True)
        if self.parent_task_id is not None:
            _require_text("parent_task_id", self.parent_task_id, MAX_ID_LENGTH)

    # {
    #   "責務": "出所をJSON用の辞書にする",
    #   "処理": ["必須項目を入れる", "親の識別子があれば入れる"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"requester": self.requester, "source": self.source}
        if self.parent_task_id is not None:
            data["parent_task_id"] = self.parent_task_id
        return data

    # {
    #   "責務": "JSONの辞書から出所を読み込み、未知の項目を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "各項目を読む"],
    #   "引数": {"data": "出所のJSON辞書"},
    #   "戻り値": {"Provenance": "検査済みの出所"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> Provenance:
        mapping = require_mapping("provenance", data)
        _check_known_keys(mapping, {"requester", "source", "parent_task_id"})
        return cls(
            requester=optional_get(mapping, "requester"),  # type: ignore[arg-type]
            source=optional_get(mapping, "source", ""),
            parent_task_id=optional_get(mapping, "parent_task_id"),
        )


# {
#   "責務": "InferenceTask v2の要求を表す。task kindと期待する結果の型の対応、判断の束縛、上限を検査する",
#   "フィールド": {
#     "task_id": "要求の識別子（結果と一致させる）",
#     "task_kind": "標準または拡張のtask kind",
#     "desired_output": "期待する結果の型",
#     "provenance": "出所",
#     "privacy_class": "扱い区分の空でない集合",
#     "inputs": "入力の配列（0〜16件）",
#     "options": "実行の設定（0〜32件）",
#     "deadline_ms": "応答期限（ミリ秒）。省略可",
#     "priority": "優先度。省略可",
#     "session_id": "セッションの識別子。省略可",
#     "frame_id": "フレームの識別子。判断の結果では必須",
#     "turn_id": "ターンの識別子。判断の結果では必須",
#     "extensions": "名前空間付きの拡張（0〜8件）"
#   }
# }
@dataclass(frozen=True)
class InferenceTaskRequest:
    task_id: str
    task_kind: TaskKind | str
    desired_output: OutputKind
    provenance: Provenance
    privacy_class: tuple[PrivacyClass, ...]
    inputs: tuple[InputItem, ...] = ()
    options: dict[str, Any] = field(default_factory=dict)
    deadline_ms: int | None = None
    priority: Priority | None = None
    session_id: str | None = None
    frame_id: str | None = None
    turn_id: str | None = None
    extensions: dict[str, Any] = field(default_factory=dict)

    # {
    #   "責務": "要求の全項目を検査し、正規化した値を保持する。task kindと結果型の対応、判断に必要な候補・frame・turnを確かめる",
    #   "処理": ["識別子とtask kindを検査する", "task kindに対応する結果型と一致するか確かめる", "出所・扱い区分・入力・オプション・拡張を検査する", "判断の結果なら候補集合・frame・turnを必須にする", "期限と優先度と束縛の識別子を検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("task_id", self.task_id, MAX_ID_LENGTH)
        task_kind = parse_task_kind(self.task_kind)
        desired = _to_enum(OutputKind, self.desired_output, "desired_output")
        if isinstance(task_kind, TaskKind) and TASK_OUTPUT[task_kind] is not desired:
            raise DecisionContractError(
                "invalid_value",
                f"{task_kind.value} の結果型は {TASK_OUTPUT[task_kind].value} です",
            )
        if not isinstance(self.provenance, Provenance):
            raise DecisionContractError(
                "invalid_value", "provenance は Provenance である必要があります"
            )
        privacy = tuple(
            _to_enum(PrivacyClass, item, "privacy_class")
            for item in _as_sequence("privacy_class", self.privacy_class)
        )
        if not privacy or len(set(privacy)) != len(privacy):
            raise DecisionContractError(
                "invalid_value",
                "privacy_class は空でない重複なしの集合である必要があります",
            )
        inputs = tuple(_as_sequence("inputs", self.inputs))
        if len(inputs) > MAX_INPUTS:
            raise DecisionContractError(
                "limit_exceeded", f"inputs は{MAX_INPUTS}件以内にしてください"
            )
        for item in inputs:
            if not isinstance(item, InputItem):
                raise DecisionContractError(
                    "invalid_value", "inputs の要素は InputItem である必要があります"
                )
        candidate_count = sum(
            1 for item in inputs if item.kind is InputKind.CANDIDATE_SET
        )
        if (
            desired is OutputKind.DECISION
            and candidate_count != _DECISION_CANDIDATE_SETS
        ):
            raise DecisionContractError(
                "invalid_value",
                "判断の結果には候補集合（candidate_set）を1つ渡す必要があります",
            )
        if desired is OutputKind.DECISION:
            for name, value in (("frame_id", self.frame_id), ("turn_id", self.turn_id)):
                if value is None:
                    raise DecisionContractError(
                        "invalid_value", f"判断の結果には {name} が必要です"
                    )
        object.__setattr__(self, "task_kind", task_kind)
        object.__setattr__(self, "desired_output", desired)
        object.__setattr__(self, "privacy_class", privacy)
        object.__setattr__(self, "inputs", inputs)
        object.__setattr__(
            self,
            "options",
            freeze_json(
                check_keyed_mapping("options", self.options, MAX_OPTIONS, None)
            ),
        )
        object.__setattr__(
            self,
            "extensions",
            freeze_json(
                check_keyed_mapping(
                    "extensions", self.extensions, MAX_EXTENSIONS, EXT_KEY_PATTERN
                )
            ),
        )
        if self.deadline_ms is not None:
            require_int(
                "deadline_ms", self.deadline_ms, MIN_DEADLINE_MS, MAX_DEADLINE_MS
            )
        if self.priority is not None:
            object.__setattr__(
                self, "priority", _to_enum(Priority, self.priority, "priority")
            )
        for name in ("session_id", "frame_id", "turn_id"):
            value = getattr(self, name)
            if value is not None:
                _require_text(name, value, MAX_ID_LENGTH)

    # {
    #   "責務": "要求をJSON用の辞書にする。省略可の項目は値がある時だけ入れる",
    #   "処理": ["版の2項目を入れる", "列挙と入力を文字列と配列へ直す", "値のある省略可の項目を入れる"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        kind = (
            self.task_kind.value
            if isinstance(self.task_kind, TaskKind)
            else self.task_kind
        )
        data: dict[str, Any] = {
            "schema": SCHEMA_TASK,
            "schema_version": SCHEMA_VERSION,
            "task_id": self.task_id,
            "task_kind": kind,
            "inputs": [item.to_dict() for item in self.inputs],
            "options": thaw_json(self.options),
            "desired_output": self.desired_output.value,
            "provenance": self.provenance.to_dict(),
            "privacy_class": [item.value for item in self.privacy_class],
            "extensions": thaw_json(self.extensions),
        }
        if self.deadline_ms is not None:
            data["deadline_ms"] = self.deadline_ms
        if self.priority is not None:
            data["priority"] = self.priority.value
        for name in ("session_id", "frame_id", "turn_id"):
            value = getattr(self, name)
            if value is not None:
                data[name] = value
        return data

    # {
    #   "責務": "JSONの辞書から要求を読み込む。版・未知の項目・必須項目を確かめてから値を検査する",
    #   "処理": ["辞書か確かめる", "版の文字列と整数を確かめる", "未知の項目を拒否する", "必須項目が揃っているか確かめる", "各項目を読んで検査する"],
    #   "引数": {"data": "要求のJSON辞書"},
    #   "戻り値": {"InferenceTaskRequest": "検査済みの要求"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> InferenceTaskRequest:
        mapping = require_mapping("request", data)
        if mapping.get("schema") != SCHEMA_TASK:
            raise DecisionContractError(
                "unsupported_version", "schema が inference_task/v2 ではありません"
            )
        version = mapping.get("schema_version")
        if isinstance(version, bool) or version != SCHEMA_VERSION:
            raise DecisionContractError(
                "unsupported_version", "schema_version は 2 である必要があります"
            )
        _check_known_keys(mapping, _REQUEST_KEYS)
        missing = [key for key in _REQUIRED_REQUEST_KEYS if key not in mapping]
        if missing:
            raise DecisionContractError(
                "invalid_value", f"必須の項目がありません: {', '.join(missing)}"
            )
        inputs = optional_get(mapping, "inputs", [])
        if not isinstance(inputs, list):
            raise DecisionContractError(
                "invalid_value", "inputs は配列である必要があります"
            )
        return cls(
            task_id=mapping["task_id"],
            task_kind=parse_task_kind(mapping["task_kind"]),
            desired_output=mapping["desired_output"],
            provenance=Provenance.from_dict(mapping["provenance"]),
            privacy_class=tuple(mapping["privacy_class"])
            if isinstance(mapping["privacy_class"], list)
            else mapping["privacy_class"],
            inputs=tuple(InputItem.from_dict(item) for item in inputs),
            options=optional_get(mapping, "options", {}),
            deadline_ms=optional_get(mapping, "deadline_ms"),
            priority=optional_get(mapping, "priority"),
            session_id=optional_get(mapping, "session_id"),
            frame_id=optional_get(mapping, "frame_id"),
            turn_id=optional_get(mapping, "turn_id"),
            extensions=optional_get(mapping, "extensions", {}),
        )


# {
#   "責務": "配列またはタプルであることを確かめ、タプルとして返す",
#   "処理": ["配列かタプルか確かめる", "タプルにして返す"],
#   "引数": {"name": "フィールド名", "value": "検査する値"},
#   "戻り値": {"tuple": "タプル"}
# }
def _as_sequence(name: str, value: object) -> tuple[Any, ...]:
    if not isinstance(value, (list, tuple)):
        raise DecisionContractError(
            "invalid_value", f"{name} は配列である必要があります"
        )
    return tuple(value)
