"""大きい資源の詳しい記述と、上限つきのfail closedな検査（Issue #448）。

設計: doc/design/issue-448-resource-ref.md
#522の`ResourceRef`は変えず、詳しい記述は`ResourceDescriptor`が持つ。bytesの保持と通信はしない。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from enum import Enum
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_ID_LENGTH,
    DecisionContractError,
    _check_known_keys,
    _require_number,
    _require_text,
    _to_enum,
)
from ai_game_player.inference_task_v2 import (
    PrivacyClass,
    ResourceRef,
    require_int,
)

MIB = 1024 * 1024
# 画像の辺・画素数の上限（展開爆弾の対策）と、shapeの次元数の上限。
MAX_SIDE = 16384
MAX_PIXELS = 40_000_000
MAX_RANK = 8
MAX_CHANNELS = 4
# epochミリ秒として受け付ける上限（JSONで正確に扱える整数）。
MAX_EPOCH_MS = 2**53
# 座標系は、frame全体を0〜1とする1種類だけ。
COORDINATE_SPACE = "frame_normalized"
RAW_MEDIA_TYPE = "application/octet-stream"
# dtypeごとの1要素のbyte数。
DTYPE_SIZES = {
    "bool": 1,
    "uint8": 1,
    "int8": 1,
    "uint16": 2,
    "int16": 2,
    "float16": 2,
    "int32": 4,
    "float32": 4,
    "int64": 8,
    "float64": 8,
}


# {
#   "責務": "資源の種類を表す。AUDIOは将来の予約で、今は値を持たないため拒否される",
#   "フィールド": {"値": "画像・ROI・mask・vector・tensor・text・json・fileの固定8種類"}
# }
class ResourceKind(str, Enum):
    IMAGE = "IMAGE"
    IMAGE_ROI = "IMAGE_ROI"
    MASK = "MASK"
    VECTOR = "VECTOR"
    TENSOR = "TENSOR"
    TEXT_BLOB = "TEXT_BLOB"
    JSON_BLOB = "JSON_BLOB"
    FILE_ARTIFACT = "FILE_ARTIFACT"


_IMAGE_MEDIA = frozenset({"image/png", "image/jpeg", "image/webp", RAW_MEDIA_TYPE})
# kindごとの（許可するmedia type, byte数の上限）。
KIND_RULES: dict[ResourceKind, tuple[frozenset[str], int]] = {
    ResourceKind.IMAGE: (_IMAGE_MEDIA, 64 * MIB),
    ResourceKind.IMAGE_ROI: (_IMAGE_MEDIA, 64 * MIB),
    ResourceKind.MASK: (frozenset({"image/png", RAW_MEDIA_TYPE}), 16 * MIB),
    ResourceKind.VECTOR: (frozenset({RAW_MEDIA_TYPE}), MIB),
    ResourceKind.TENSOR: (frozenset({RAW_MEDIA_TYPE}), 64 * MIB),
    ResourceKind.TEXT_BLOB: (frozenset({"text/plain"}), MIB),
    ResourceKind.JSON_BLOB: (frozenset({"application/json"}), MIB),
    ResourceKind.FILE_ARTIFACT: (frozenset({RAW_MEDIA_TYPE}), 64 * MIB),
}
_PIXEL_KINDS = frozenset(
    {ResourceKind.IMAGE, ResourceKind.IMAGE_ROI, ResourceKind.MASK}
)
_ROI_KINDS = frozenset({ResourceKind.IMAGE_ROI, ResourceKind.MASK})
_ARRAY_KINDS = frozenset({ResourceKind.VECTOR, ResourceKind.TENSOR})
# 内容を分類できるkindだけを、data inventoryの区分IDへ対応させる。
_DATA_CLASSES = {
    ResourceKind.IMAGE: "raw_frame",
    ResourceKind.IMAGE_ROI: "cropped_image",
}


# {
#   "責務": "拒否の例外を短く作る",
#   "処理": ["invalid_valueの例外を作る"],
#   "引数": {"message": "説明（資源の内容は入れない）"},
#   "戻り値": {"DecisionContractError": "送出する例外"}
# }
def _invalid(message: str) -> DecisionContractError:
    return DecisionContractError("invalid_value", message)


# {
#   "責務": "0〜1の正規化した矩形を検査する",
#   "処理": ["4要素か確かめる", "有限の数で0から1の範囲か確かめる", "左上と右下の順か確かめる"],
#   "引数": {"name": "フィールド名", "value": "[x1, y1, x2, y2]の配列"},
#   "戻り値": {"tuple": "検査に通った座標"}
# }
def _check_box(name: str, value: object) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise _invalid(f"{name} は4要素の配列である必要があります")
    x1, y1, x2, y2 = (_require_number(name, item) for item in value)
    if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
        raise _invalid(f"{name} は0以上1以下で、左上と右下の順である必要があります")
    return (x1, y1, x2, y2)


# {
#   "責務": "資源1件の記述を表し、生成時にkindごとの規則で全項目を検査する",
#   "フィールド": {
#     "resource_id": "資源の識別子",
#     "kind": "資源の種類",
#     "media_type": "媒体の種類（kindごとの許可表）",
#     "byte_size": "内容のbyte数",
#     "sha256": "内容のSHA256",
#     "expires_at": "失効する時刻（epochミリ秒）",
#     "privacy_class": "扱い区分の空でない集合",
#     "source_scope": "寿命の単位の識別子",
#     "frame_id": "元のframeの識別子。省略可",
#     "roi": "frame内の正規化矩形。省略可",
#     "coordinate_space": "roiの座標系。省略可",
#     "width": "画素の幅。省略可",
#     "height": "画素の高さ。省略可",
#     "channels": "画素の色数。省略可",
#     "dtype": "配列の要素型。省略可",
#     "shape": "配列の形。省略可"
#   }
# }
@dataclass(frozen=True)
class ResourceDescriptor:
    resource_id: str
    kind: ResourceKind
    media_type: str
    byte_size: int
    sha256: str
    expires_at: int
    privacy_class: tuple[PrivacyClass, ...]
    source_scope: str
    frame_id: str | None = None
    roi: tuple[float, float, float, float] | None = None
    coordinate_space: str | None = None
    width: int | None = None
    height: int | None = None
    channels: int | None = None
    dtype: str | None = None
    shape: tuple[int, ...] | None = None

    # {
    #   "責務": "全項目を検査し、列挙とタプルへ正規化する",
    #   "処理": ["共通項目を検査する", "媒体と大きさをkindの規則で検査する", "座標・画素・配列の項目を検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        kind = _to_enum(ResourceKind, self.kind, "kind")
        object.__setattr__(self, "kind", kind)
        if self.sha256 is None:
            raise _invalid("sha256 は必須です")
        # id・media_type・sha256の形は、#522のResourceRefと同じ検査にする
        ResourceRef(self.resource_id, self.media_type, self.sha256)
        media_types, max_bytes = KIND_RULES[kind]
        if self.media_type not in media_types:
            raise _invalid(f"{kind.value} では使えない media_type です")
        require_int("byte_size", self.byte_size, 1, max_bytes)
        require_int("expires_at", self.expires_at, 1, MAX_EPOCH_MS)
        _require_text("source_scope", self.source_scope, MAX_ID_LENGTH)
        if self.frame_id is not None:
            _require_text("frame_id", self.frame_id, MAX_ID_LENGTH)
        if not isinstance(self.privacy_class, (list, tuple)):
            raise _invalid("privacy_class は配列である必要があります")
        privacy = tuple(
            _to_enum(PrivacyClass, item, "privacy_class") for item in self.privacy_class
        )
        if not privacy or len(set(privacy)) != len(privacy):
            raise _invalid("privacy_class は空でない重複なしの集合である必要があります")
        object.__setattr__(self, "privacy_class", privacy)
        self._check_roi_fields(kind)
        self._check_pixel_fields(kind)
        self._check_array_fields(kind)

    # {
    #   "責務": "矩形と座標系の組と、kindごとの要否を検査する",
    #   "処理": ["組で指定されているか確かめる", "IMAGE_ROIは矩形を必須にする", "矩形があればframeを必須にする", "矩形を持てないkindを拒否する"],
    #   "引数": {"kind": "資源の種類"},
    #   "戻り値": []
    # }
    def _check_roi_fields(self, kind: ResourceKind) -> None:
        if (self.roi is None) != (self.coordinate_space is None):
            raise _invalid("roi と coordinate_space は組で指定してください")
        if self.roi is None:
            if kind is ResourceKind.IMAGE_ROI:
                raise _invalid("IMAGE_ROI には roi が必要です")
            return
        # どのframeの座標か分からない矩形は、古いframeと混同するため拒否する
        if self.frame_id is None:
            raise _invalid("roi には frame_id が必要です")
        if kind not in _ROI_KINDS:
            raise _invalid(f"{kind.value} には roi を指定できません")
        if self.coordinate_space != COORDINATE_SPACE:
            raise _invalid(f"coordinate_space は {COORDINATE_SPACE} だけです")
        object.__setattr__(self, "roi", _check_box("roi", self.roi))

    # {
    #   "責務": "画素の大きさを検査し、rawの内容はbyte数との一致を確かめる",
    #   "処理": ["画像以外の画素項目を拒否する", "幅・高さ・画素数の上限を確かめる", "rawならbyte数を確かめる"],
    #   "引数": {"kind": "資源の種類"},
    #   "戻り値": []
    # }
    def _check_pixel_fields(self, kind: ResourceKind) -> None:
        if kind not in _PIXEL_KINDS:
            if (self.width, self.height, self.channels) != (None, None, None):
                raise _invalid(f"{kind.value} には画素の項目を指定できません")
            return
        width = require_int("width", self.width, 1, MAX_SIDE)
        height = require_int("height", self.height, 1, MAX_SIDE)
        if width * height > MAX_PIXELS:
            raise DecisionContractError("limit_exceeded", "画素数が上限を超えています")
        channels = 1
        if self.channels is not None:
            channels = require_int("channels", self.channels, 1, MAX_CHANNELS)
        if self.media_type != RAW_MEDIA_TYPE:
            return
        if kind is ResourceKind.MASK:
            channels = 1
            if self.channels not in (None, 1):
                raise _invalid("rawのMASKは1色だけです")
        elif self.channels is None:
            raise _invalid("rawの画像には channels が必要です")
        if self.byte_size != width * height * channels:
            raise _invalid("byte_size が画素の大きさと一致しません")

    # {
    #   "責務": "配列の要素型と形を検査し、byte数との一致を確かめる",
    #   "処理": ["配列以外のdtype・shapeを拒否する", "要素型と次元を確かめる", "形と要素型の積がbyte数と同じか確かめる"],
    #   "引数": {"kind": "資源の種類"},
    #   "戻り値": []
    # }
    def _check_array_fields(self, kind: ResourceKind) -> None:
        if kind not in _ARRAY_KINDS:
            if self.dtype is not None or self.shape is not None:
                raise _invalid(f"{kind.value} には dtype・shape を指定できません")
            return
        if not isinstance(self.dtype, str) or self.dtype not in DTYPE_SIZES:
            raise _invalid("dtype が不正です")
        max_rank = 1 if kind is ResourceKind.VECTOR else MAX_RANK
        if (
            not isinstance(self.shape, (list, tuple))
            or not 1 <= len(self.shape) <= max_rank
        ):
            raise _invalid(f"shape は1〜{max_rank}次元である必要があります")
        shape = tuple(
            require_int("shape", item, 1, KIND_RULES[kind][1]) for item in self.shape
        )
        if math.prod(shape) * DTYPE_SIZES[self.dtype] != self.byte_size:
            raise _invalid("byte_size が shape と dtype に一致しません")
        object.__setattr__(self, "shape", shape)

    # {
    #   "責務": "要求や結果に入れる最小の参照を作る",
    #   "処理": ["id・media_type・sha256を写す"],
    #   "引数": [],
    #   "戻り値": {"ResourceRef": "#522の参照"}
    # }
    def to_ref(self) -> ResourceRef:
        return ResourceRef(self.resource_id, self.media_type, self.sha256)

    # {
    #   "責務": "ROI内の正規化矩形を、元のframeの正規化矩形へ戻す",
    #   "処理": ["roiがあるか確かめる", "矩形を検査する", "roiの原点と大きさで座標を変換する"],
    #   "引数": {"bbox": "ROI内を0〜1とする矩形"},
    #   "戻り値": {"tuple": "frame内の矩形"}
    # }
    def to_frame_bbox(self, bbox: object) -> tuple[float, float, float, float]:
        if self.roi is None:
            raise _invalid("roi を持たない資源は座標を変換できません")
        x1, y1, x2, y2 = _check_box("bbox", bbox)
        left, top, right, bottom = self.roi
        width, height = right - left, bottom - top
        return (
            left + x1 * width,
            top + y1 * height,
            min(left + x2 * width, 1.0),
            min(top + y2 * height, 1.0),
        )

    # {
    #   "責務": "記述をJSON用の辞書にする。値の無い省略可の項目は入れない",
    #   "処理": ["値のある項目を順に入れる", "列挙とタプルを文字列と配列へ直す"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if value is None:
                continue
            if item.name == "privacy_class":
                value = [member.value for member in value]
            elif isinstance(value, Enum):
                value = value.value
            elif isinstance(value, tuple):
                value = list(value)
            data[item.name] = value
        return data

    # {
    #   "責務": "JSONの辞書から記述を読み込み、未知の項目・null・必須項目の欠落を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "nullと欠落を拒否する", "生成時の検査を通す"],
    #   "引数": {"data": "記述のJSON辞書"},
    #   "戻り値": {"ResourceDescriptor": "検査済みの記述"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> ResourceDescriptor:
        if not isinstance(data, dict):
            raise _invalid("resource_descriptor は辞書である必要があります")
        _check_known_keys(data, {item.name for item in fields(cls)})
        if any(value is None for value in data.values()):
            raise _invalid("項目は省略するか値を入れてください（null は不可）")
        try:
            return cls(**data)
        except TypeError as error:
            # 必須項目の欠落。型の誤りは各検査が先に拒否する
            raise _invalid("必須の項目がありません") from error


# {
#   "責務": "資源を端末外へ送る判定に使う、data inventoryの区分IDを返す（#226）。送信と同意の確認はしない",
#   "処理": ["期限切れを拒否する", "local_onlyを拒否する", "分類できないkindを拒否する", "区分IDを返す"],
#   "引数": {"descriptor": "資源の記述", "now_ms": "現在時刻（epochミリ秒）"},
#   "戻り値": {"frozenset[str]": "区分ID"}
# }
def remote_data_classes(descriptor: ResourceDescriptor, now_ms: int) -> frozenset[str]:
    if not isinstance(descriptor, ResourceDescriptor):
        raise _invalid("送信判定には ResourceDescriptor が必要です")
    if require_int("now_ms", now_ms, 0, MAX_EPOCH_MS) >= descriptor.expires_at:
        raise _invalid("資源は失効しています")
    if PrivacyClass.LOCAL_ONLY in descriptor.privacy_class:
        raise _invalid("local_only の資源は端末外へ送れません")
    data_class = _DATA_CLASSES.get(descriptor.kind)
    if data_class is None:
        raise _invalid(f"{descriptor.kind.value} は送信区分を判定できません")
    return frozenset({data_class})
