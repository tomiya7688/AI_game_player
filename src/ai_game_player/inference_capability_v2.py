"""InferenceTask v2のCapability Discoveryと送信前・受信後の境界検査（Issue #523）。

設計: doc/design/issue-523-capability-discovery.md
Providerの能力を版付きの宣言で表し、要求を送る前と結果を受け取った後に互換性と境界を検査する。
要求と結果の型は #522 の inference_task_v2.py・inference_result_v2.py を再利用する。
ネットワーク・GPU・時計には触れない。文脈（現在の世代・GPU許可・Remote許可）は引数で受け取る。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_ID_LENGTH,
    MAX_DEADLINE_MS,
    MIN_DEADLINE_MS,
    DecisionContractError,
    _check_known_keys,
    _require_bool,
    _require_text,
    _to_enum,
)
from ai_game_player.inference_result_v2 import (
    MAX_LATENCY_MS,
    MAX_VECTOR_DIM,
    ClassificationResult,
    DetectionResult,
    EmbeddingResult,
    InferenceResult,
    SegmentationResult,
    validate_result_v2,
)
from ai_game_player.inference_task_v2 import (
    MAX_INPUTS,
    MAX_TEXT_INPUT,
    TASK_OUTPUT,
    InferenceTaskRequest,
    InputKind,
    OutputKind,
    PrivacyClass,
    TaskKind,
    parse_task_kind,
    require_int,
)

# 能力宣言の版の識別子。要求の版（inference_task/v2）とは別の版として扱う。
SCHEMA_CAPABILITY = "inference_capability/v2"
# 能力宣言の整数の版。要求の版（inference_task_v2.SCHEMA_VERSION）と独立して更新できるように別の定数にする。
CAPABILITY_SCHEMA_VERSION = 2
# 宣言が受け付ける座標系。これ以外の値は拒否する（座標の取り違えを防ぐ）。
COORDINATE_SPACE = "normalized_xyxy"
# 返せるマスクの形式の全体。
MASK_FORMATS = frozenset({"mask_ref", "polygon", "rle"})
# media typeの宣言件数の上限。
MAX_MEDIA_TYPES = 32
# 件数系の上限（候補・検出・マスク）。#522の候補上限と同じ値を使う。
MAX_CAPABILITY_COUNT = 256
# 宣言の必須項目。
_CAPABILITY_REQUIRED = (
    "provider_id",
    "task_kinds",
    "output_kinds",
    "input_kinds",
    "media_types",
    "mask_formats",
    "coordinate_space",
    "max_inputs",
    "max_candidates",
    "max_results",
    "max_text_chars",
    "max_vector_dim",
    "max_deadline_ms",
    "p95_latency_ms",
    "requires_gpu",
    "location",
    "privacy_classes",
    "supports_batch",
    "supports_stream",
)
_CAPABILITY_KEYS = set(_CAPABILITY_REQUIRED) | {"schema", "schema_version"}


# {
#   "責務": "Providerの実行場所を表す。Remoteは送信の許可（Consent）の検査対象になる",
#   "フィールド": {"値": "local・remoteの固定2種類"}
# }
class CapabilityLocation(str, Enum):
    LOCAL = "local"
    REMOTE = "remote"


# {
#   "責務": "検査の拒否理由を表す文字列コードの一覧を固定する。呼び出し側が理由を区別するために使う",
#   "フィールド": {"値": "拒否理由コードの定数（DecisionContractErrorのcodeに入る）"}
# }
CODE_UNSUPPORTED_VERSION = "unsupported_version"
CODE_UNSUPPORTED_TASK_KIND = "unsupported_task_kind"
CODE_UNSUPPORTED_OUTPUT = "unsupported_output"
CODE_UNSUPPORTED_INPUT = "unsupported_input"
CODE_UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
CODE_UNSUPPORTED_MASK_FORMAT = "unsupported_mask_format"
CODE_LIMIT_EXCEEDED = "limit_exceeded"
CODE_DEADLINE_TOO_SHORT = "deadline_too_short"
CODE_STALE_BINDING = "stale_binding"
CODE_STALE_RESULT = "stale_result"
CODE_GPU_NOT_ALLOWED = "gpu_not_allowed"
CODE_PRIVACY_NOT_ALLOWED = "privacy_not_allowed"
CODE_REMOTE_CONSENT_REQUIRED = "remote_consent_required"
CODE_RESULT_PROVIDER_MISMATCH = "result_provider_mismatch"
CODE_RESULT_LATENCY_EXCEEDED = "result_latency_exceeded"


# {
#   "責務": "Providerが受け付けられる要求と返せる結果の範囲を、版付きの機械可読な宣言として表す",
#   "フィールド": {
#     "provider_id": "Providerの識別。結果のprovider_idと一致させる",
#     "task_kinds": "受け付けるtask kindの集合（標準の列挙またはext形式）",
#     "output_kinds": "返せる結果型の集合",
#     "input_kinds": "受け付ける入力の種類の集合",
#     "media_types": "受け付けるResourceRefのmedia typeの集合（完全一致）",
#     "mask_formats": "返せるマスクの形式の集合",
#     "coordinate_space": "座標の系（normalized_xyxyだけ）",
#     "max_inputs": "入力件数の上限",
#     "max_candidates": "候補集合・class集合の件数の上限",
#     "max_results": "検出・マスクの件数の上限",
#     "max_text_chars": "テキスト入力の文字数の上限",
#     "max_vector_dim": "埋め込みの次元の上限",
#     "max_deadline_ms": "受け付ける期限の上限",
#     "p95_latency_ms": "応答時間のp95。これより短い期限の要求は受け付けない",
#     "requires_gpu": "GPUを使うか。使う時は文脈のGPU許可が必要",
#     "location": "実行場所（local・remote）",
#     "privacy_classes": "扱えるprivacy区分の集合",
#     "supports_batch": "まとめ処理の可否（宣言のみ。要求の形式は未実装）",
#     "supports_stream": "逐次応答の可否（宣言のみ）"
#   }
# }
@dataclass(frozen=True)
class InferenceCapabilityV2:
    provider_id: str
    task_kinds: frozenset[TaskKind | str]
    output_kinds: frozenset[OutputKind]
    input_kinds: frozenset[InputKind]
    media_types: frozenset[str]
    mask_formats: frozenset[str]
    coordinate_space: str
    max_inputs: int
    max_candidates: int
    max_results: int
    max_text_chars: int
    max_vector_dim: int
    max_deadline_ms: int
    p95_latency_ms: int
    requires_gpu: bool
    location: CapabilityLocation
    privacy_classes: frozenset[PrivacyClass]
    supports_batch: bool
    supports_stream: bool

    # {
    #   "責務": "宣言の値を型と範囲で検査し、列挙と集合の形へ正規化する",
    #   "処理": ["文字列の識別子を検査する", "task kindと列挙を変換する", "件数と期限の範囲を検査する", "標準のtask kindと出力型の矛盾を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("provider_id", self.provider_id, MAX_ID_LENGTH)
        object.__setattr__(
            self,
            "task_kinds",
            _normalize_set(self.task_kinds, _parse_kind, "task_kinds"),
        )
        object.__setattr__(
            self,
            "output_kinds",
            _normalize_set(
                self.output_kinds,
                lambda v: _to_enum(OutputKind, v, "output_kinds"),
                "output_kinds",
            ),
        )
        object.__setattr__(
            self,
            "input_kinds",
            _normalize_set(
                self.input_kinds,
                lambda v: _to_enum(InputKind, v, "input_kinds"),
                "input_kinds",
            ),
        )
        object.__setattr__(
            self,
            "privacy_classes",
            _normalize_set(
                self.privacy_classes,
                lambda v: _to_enum(PrivacyClass, v, "privacy_classes"),
                "privacy_classes",
            ),
        )
        object.__setattr__(
            self,
            "media_types",
            _normalize_set(
                self.media_types,
                lambda v: _require_text("media_types", v, 128),
                "media_types",
                max_count=MAX_MEDIA_TYPES,
                allow_empty=True,
            ),
        )
        object.__setattr__(
            self,
            "mask_formats",
            _normalize_set(
                self.mask_formats,
                lambda v: _check_mask_format(v),
                "mask_formats",
                allow_empty=True,
            ),
        )
        if self.coordinate_space != COORDINATE_SPACE:
            raise DecisionContractError(
                "invalid_value", f"coordinate_space は {COORDINATE_SPACE} だけです"
            )
        object.__setattr__(
            self, "location", _to_enum(CapabilityLocation, self.location, "location")
        )
        _check_ranges(self)
        _check_standard_outputs(self)
        _require_bool("requires_gpu", self.requires_gpu)
        _require_bool("supports_batch", self.supports_batch)
        _require_bool("supports_stream", self.supports_stream)

    # {
    #   "責務": "宣言を機械可読な辞書へ変換する。集合は並べ替えて決定論的な形にする",
    #   "処理": ["版と識別子を入れる", "集合を並べ替えた値へ変換する", "数値と真偽はそのまま入れる"],
    #   "引数": [],
    #   "戻り値": {"dict[str, Any]": "JSONへ書ける宣言の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_CAPABILITY,
            "schema_version": CAPABILITY_SCHEMA_VERSION,
            "provider_id": self.provider_id,
            "task_kinds": sorted(_kind_value(kind) for kind in self.task_kinds),
            "output_kinds": sorted(kind.value for kind in self.output_kinds),
            "input_kinds": sorted(kind.value for kind in self.input_kinds),
            "media_types": sorted(self.media_types),
            "mask_formats": sorted(self.mask_formats),
            "coordinate_space": self.coordinate_space,
            "max_inputs": self.max_inputs,
            "max_candidates": self.max_candidates,
            "max_results": self.max_results,
            "max_text_chars": self.max_text_chars,
            "max_vector_dim": self.max_vector_dim,
            "max_deadline_ms": self.max_deadline_ms,
            "p95_latency_ms": self.p95_latency_ms,
            "requires_gpu": self.requires_gpu,
            "location": self.location.value,
            "privacy_classes": sorted(p.value for p in self.privacy_classes),
            "supports_batch": self.supports_batch,
            "supports_stream": self.supports_stream,
        }

    # {
    #   "責務": "辞書から宣言を作る。版の違い・未知の項目・必須項目の欠落を拒否する（fail closed）",
    #   "処理": ["辞書であることを確かめる", "未知の項目を拒否する", "版を確かめる", "必須項目の欠落を拒否する", "各項目をコンストラクタへ渡す"],
    #   "引数": {"data": "宣言の辞書"},
    #   "戻り値": {"InferenceCapabilityV2": "検査済みの宣言"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> InferenceCapabilityV2:
        mapping = _as_mapping("capability", data)
        _check_known_keys(mapping, _CAPABILITY_KEYS)
        if (
            mapping.get("schema") != SCHEMA_CAPABILITY
            or mapping.get("schema_version") != CAPABILITY_SCHEMA_VERSION
            or isinstance(mapping.get("schema_version"), bool)
        ):
            raise DecisionContractError(
                CODE_UNSUPPORTED_VERSION, "能力宣言の版が対応外です"
            )
        missing = [key for key in _CAPABILITY_REQUIRED if key not in mapping]
        if missing:
            raise DecisionContractError(
                "invalid_value", f"必須の項目がありません: {missing[0]}"
            )
        return cls(**{key: mapping[key] for key in _CAPABILITY_REQUIRED})


# {
#   "責務": "要求を送る時の現在の文脈を表す。世代の一致・GPUとRemoteの明示許可を、時計や環境に頼らず引数で受け取る",
#   "フィールド": {
#     "session_id": "現在のsession（Noneなら検査しない）",
#     "frame_id": "現在のframe（Noneなら検査しない）",
#     "turn_id": "現在のturn（Noneなら検査しない）",
#     "allow_gpu": "GPUを使うProviderを受け付けるか。既定は拒否",
#     "remote_consent": "Remoteへ送信する明示許可（#226の代わり）。既定は拒否"
#   }
# }
@dataclass(frozen=True)
class InferenceContextV2:
    session_id: str | None = None
    frame_id: str | None = None
    turn_id: str | None = None
    allow_gpu: bool = False
    remote_consent: bool = False

    # {
    #   "責務": "文脈の真偽値を型として検査する",
    #   "処理": ["許可の値が真偽値か確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_bool("allow_gpu", self.allow_gpu)
        _require_bool("remote_consent", self.remote_consent)


# {
#   "責務": "候補の選択の結果を表す。互換なProviderと、除外したProviderの理由を分けて持つ",
#   "フィールド": {
#     "compatible": "互換なprovider_idの列（provider_idの順）",
#     "rejected": "除外したprovider_idと拒否理由コードの列"
#   }
# }
@dataclass(frozen=True)
class ProviderSelection:
    compatible: tuple[str, ...]
    rejected: tuple[tuple[str, str], ...]


# {
#   "責務": "要求を、Providerの宣言と文脈に照らして送信前に検査する。互換でなければ理由コード付きで拒否する",
#   "処理": ["要求と宣言の型を確かめる", "task kindと出力型が宣言にあるか確かめる", "入力・media typeが宣言にあるか確かめる", "件数・期限の上限を確かめる", "束縛（世代）を確かめる", "GPUとprivacyとRemoteの許可を確かめる"],
#   "引数": {"request": "検査する要求", "capability": "Providerの宣言", "context": "現在の文脈"},
#   "戻り値": []
# }
def check_request_v2(
    request: InferenceTaskRequest,
    capability: InferenceCapabilityV2,
    context: InferenceContextV2,
) -> None:
    if not isinstance(request, InferenceTaskRequest):
        raise DecisionContractError(
            "invalid_value", "request は要求の型である必要があります"
        )
    if not isinstance(capability, InferenceCapabilityV2):
        raise DecisionContractError(
            "invalid_value", "capability は宣言の型である必要があります"
        )
    if not isinstance(context, InferenceContextV2):
        raise DecisionContractError(
            "invalid_value", "context は文脈の型である必要があります"
        )
    if request.task_kind not in capability.task_kinds:
        raise DecisionContractError(
            CODE_UNSUPPORTED_TASK_KIND, "task kind が宣言にありません"
        )
    if request.desired_output not in capability.output_kinds:
        raise DecisionContractError(CODE_UNSUPPORTED_OUTPUT, "出力型が宣言にありません")
    _check_inputs(request, capability)
    _check_limits(request, capability)
    _check_bindings(request, context)
    if capability.requires_gpu and not context.allow_gpu:
        raise DecisionContractError(
            CODE_GPU_NOT_ALLOWED, "GPUを使うProviderには文脈のGPU許可が必要です"
        )
    _check_privacy(request, capability, context)


# {
#   "責務": "結果を、要求と宣言と文脈に照らして受信後に検査する。引数の型を確かめた後、validate_result_v2を先にする",
#   "処理": ["引数の型を確かめ、不正なら invalid_value で拒否する", "#522の検査を先に呼ぶ", "Providerの識別を確かめる", "出力型とマスク形式を宣言と照合する", "件数と次元の上限を確かめる", "期限を確かめる", "現在の世代と一致するか確かめる"],
#   "引数": {"request": "要求", "capability": "Providerの宣言", "context": "現在の文脈", "result": "受け取った結果"},
#   "戻り値": []
# }
def check_result_v2(
    request: InferenceTaskRequest,
    capability: InferenceCapabilityV2,
    context: InferenceContextV2,
    result: InferenceResult,
) -> None:
    # 属性へアクセスする前に引数の型を確かめ、他の境界検査と同じ DecisionContractError で拒否する。
    if not isinstance(request, InferenceTaskRequest):
        raise DecisionContractError(
            "invalid_value", "request は要求の型である必要があります"
        )
    if not isinstance(capability, InferenceCapabilityV2):
        raise DecisionContractError(
            "invalid_value", "capability は宣言の型である必要があります"
        )
    if not isinstance(context, InferenceContextV2):
        raise DecisionContractError(
            "invalid_value", "context は文脈の型である必要があります"
        )
    validate_result_v2(request, result)
    meta = result.meta
    if meta.provider_id != capability.provider_id:
        raise DecisionContractError(
            CODE_RESULT_PROVIDER_MISMATCH, "結果の provider_id が宣言と一致しません"
        )
    if result.OUTPUT not in capability.output_kinds:
        raise DecisionContractError(
            CODE_UNSUPPORTED_OUTPUT, "結果の型が宣言にありません"
        )
    if isinstance(result, SegmentationResult):
        for mask in result.masks:
            if _mask_format(mask) not in capability.mask_formats:
                raise DecisionContractError(
                    CODE_UNSUPPORTED_MASK_FORMAT,
                    "宣言にないマスク形式は受け付けません（領域への暗黙の昇格を防ぐ）",
                )
        _check_count(len(result.masks), capability.max_results)
    if isinstance(result, DetectionResult):
        _check_count(len(result.objects), capability.max_results)
    if isinstance(result, ClassificationResult):
        _check_count(len(result.labels), capability.max_candidates)
    if isinstance(result, EmbeddingResult) and result.inline_vector is not None:
        _check_count(len(result.inline_vector), capability.max_vector_dim)
    budget = (
        capability.max_deadline_ms
        if request.deadline_ms is None
        else request.deadline_ms
    )
    if meta.latency_ms > budget:
        raise DecisionContractError(
            CODE_RESULT_LATENCY_EXCEEDED, "結果の応答時間が期限を超えています"
        )
    if context.session_id is not None and meta.session_id != context.session_id:
        raise DecisionContractError(CODE_STALE_RESULT, "session が現在と一致しません")
    if context.frame_id is not None and meta.frame_id != context.frame_id:
        raise DecisionContractError(CODE_STALE_RESULT, "frame が現在と一致しません")
    if context.turn_id is not None and meta.turn_id != context.turn_id:
        raise DecisionContractError(CODE_STALE_RESULT, "turn が現在と一致しません")


# {
#   "責務": "要求を互換なProviderへ振り分ける。互換が無い時は空の結果を返し、不適合なProviderへは落とさない",
#   "処理": ["宣言の識別子が重複しないか確かめる", "provider_idの順に並べる", "各宣言を送信前の検査にかける", "通った宣言と拒否の理由を分けて集める"],
#   "引数": {"request": "要求", "capabilities": "宣言の列", "context": "現在の文脈"},
#   "戻り値": {"ProviderSelection": "互換なprovider_idの列と、除外した理由の列"}
# }
def select_providers_v2(
    request: InferenceTaskRequest,
    capabilities: Sequence[InferenceCapabilityV2],
    context: InferenceContextV2,
) -> ProviderSelection:
    ids = [capability.provider_id for capability in capabilities]
    if len(set(ids)) != len(ids):
        raise DecisionContractError("invalid_value", "provider_id が重複しています")
    compatible: list[str] = []
    rejected: list[tuple[str, str]] = []
    for capability in sorted(capabilities, key=lambda item: item.provider_id):
        try:
            check_request_v2(request, capability, context)
        except DecisionContractError as error:
            rejected.append((capability.provider_id, error.code))
            continue
        compatible.append(capability.provider_id)
    return ProviderSelection(compatible=tuple(compatible), rejected=tuple(rejected))


# {
#   "責務": "宣言の値を集合へ正規化する。空・重複・型違いを拒否する",
#   "処理": ["列か集合であるか確かめる", "各値を変換する", "件数の上限を確かめる", "空を許すかどうかを確かめる"],
#   "引数": {"value": "宣言の値", "convert": "1件を変換する関数", "name": "項目名", "max_count": "件数の上限", "allow_empty": "空を許すか"},
#   "戻り値": {"frozenset": "変換済みの集合"}
# }
def _normalize_set(
    value: object,
    convert: Any,
    name: str,
    *,
    max_count: int = MAX_CAPABILITY_COUNT,
    allow_empty: bool = False,
) -> frozenset[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(
        value, (list, tuple, set, frozenset)
    ):
        raise DecisionContractError(
            "invalid_value", f"{name} は配列である必要があります"
        )
    converted = [convert(item) for item in value]
    if len(converted) != len(set(converted)):
        raise DecisionContractError("invalid_value", f"{name} に重複があります")
    if len(converted) > max_count:
        raise DecisionContractError(
            CODE_LIMIT_EXCEEDED, f"{name} の件数が上限を超えています"
        )
    if not converted and not allow_empty:
        raise DecisionContractError("invalid_value", f"{name} は1件以上必要です")
    return frozenset(converted)


# {
#   "責務": "task kindの宣言を標準の列挙またはext形式へ変換する",
#   "処理": ["列挙かext形式かを#522の解析へ任せる"],
#   "引数": {"value": "宣言のtask kind"},
#   "戻り値": {"TaskKind | str": "標準の列挙または拡張の文字列"}
# }
def _parse_kind(value: object) -> TaskKind | str:
    return parse_task_kind(value)


# {
#   "責務": "マスク形式の宣言を、許可された形式だけに限る",
#   "処理": ["文字列であるか確かめる", "許可された形式の集合にあるか確かめる"],
#   "引数": {"value": "マスク形式の値"},
#   "戻り値": {"str": "検査済みのマスク形式"}
# }
def _check_mask_format(value: object) -> str:
    if not isinstance(value, str) or value not in MASK_FORMATS:
        raise DecisionContractError("invalid_value", "mask_formats の値が対応外です")
    return value


# {
#   "責務": "件数・次元・期限・テキストの数値の範囲を検査する",
#   "処理": ["各整数を範囲内か確かめる", "期限の範囲を確かめる"],
#   "引数": {"capability": "検査する宣言"},
#   "戻り値": []
# }
def _check_ranges(capability: InferenceCapabilityV2) -> None:
    require_int("max_inputs", capability.max_inputs, 1, MAX_INPUTS)
    require_int("max_candidates", capability.max_candidates, 1, MAX_CAPABILITY_COUNT)
    require_int("max_results", capability.max_results, 1, MAX_CAPABILITY_COUNT)
    require_int("max_text_chars", capability.max_text_chars, 1, MAX_TEXT_INPUT)
    require_int("max_vector_dim", capability.max_vector_dim, 1, MAX_VECTOR_DIM)
    require_int(
        "max_deadline_ms", capability.max_deadline_ms, MIN_DEADLINE_MS, MAX_DEADLINE_MS
    )
    require_int("p95_latency_ms", capability.p95_latency_ms, 0, int(MAX_LATENCY_MS))


# {
#   "責務": "標準のtask kindが宣言の出力型と矛盾しないかを確かめる（#522の対応表との矛盾を拒否する）",
#   "処理": ["標準のtask kindごとに対応する出力型を取る", "宣言の出力型に無ければ拒否する"],
#   "引数": {"capability": "検査する宣言"},
#   "戻り値": []
# }
def _check_standard_outputs(capability: InferenceCapabilityV2) -> None:
    for kind in capability.task_kinds:
        if (
            isinstance(kind, TaskKind)
            and TASK_OUTPUT[kind] not in capability.output_kinds
        ):
            raise DecisionContractError(
                CODE_UNSUPPORTED_OUTPUT,
                f"{kind.value} の出力型が output_kinds にありません",
            )


# {
#   "責務": "要求の入力が宣言の種類・media type・件数の範囲にあるかを確かめる",
#   "処理": ["入力の種類が宣言にあるか確かめる", "resource_refのmedia typeを確かめる"],
#   "引数": {"request": "要求", "capability": "宣言"},
#   "戻り値": []
# }
def _check_inputs(
    request: InferenceTaskRequest, capability: InferenceCapabilityV2
) -> None:
    for item in request.inputs:
        if item.kind not in capability.input_kinds:
            raise DecisionContractError(
                CODE_UNSUPPORTED_INPUT, "入力の種類が宣言にありません"
            )
        if (
            item.kind is InputKind.RESOURCE_REF
            and item.value.media_type not in capability.media_types
        ):
            raise DecisionContractError(
                CODE_UNSUPPORTED_MEDIA_TYPE, "media type が宣言にありません"
            )


# {
#   "責務": "要求の件数・テキスト長・期限が宣言の上限内か、期限が応答時間より短くないかを確かめる",
#   "処理": ["入力件数を確かめる", "候補・classの件数を確かめる", "テキストの長さを確かめる", "期限の上限と下限を確かめる"],
#   "引数": {"request": "要求", "capability": "宣言"},
#   "戻り値": []
# }
def _check_limits(
    request: InferenceTaskRequest, capability: InferenceCapabilityV2
) -> None:
    if len(request.inputs) > capability.max_inputs:
        raise DecisionContractError(CODE_LIMIT_EXCEEDED, "入力件数が上限を超えています")
    for item in request.inputs:
        if item.kind in (InputKind.CANDIDATE_SET, InputKind.CLASS_SET):
            _check_count(len(item.value), capability.max_candidates)
        if item.kind is InputKind.INLINE_TEXT:
            _check_count(len(item.value), capability.max_text_chars)
    if request.deadline_ms is not None:
        if request.deadline_ms > capability.max_deadline_ms:
            raise DecisionContractError(
                CODE_LIMIT_EXCEEDED, "期限が宣言の上限を超えています"
            )
        if request.deadline_ms < capability.p95_latency_ms:
            raise DecisionContractError(
                CODE_DEADLINE_TOO_SHORT, "期限が応答時間のp95より短いため受け付けません"
            )


# {
#   "責務": "件数が上限以下かを確かめる",
#   "処理": ["件数と上限を比べる", "上限を超えれば拒否する"],
#   "引数": {"count": "件数", "limit": "上限"},
#   "戻り値": []
# }
def _check_count(count: int, limit: int) -> None:
    if count > limit:
        raise DecisionContractError(CODE_LIMIT_EXCEEDED, "件数が上限を超えています")


# {
#   "責務": "要求が束縛（session・frame・turn）を持つ時に、文脈の現在の世代と一致するかを確かめる（古い世代を拒否する）",
#   "処理": ["要求の束縛を1つずつ見る", "文脈の現在値があり、一致しなければ拒否する"],
#   "引数": {"request": "要求", "context": "現在の文脈"},
#   "戻り値": []
# }
def _check_bindings(request: InferenceTaskRequest, context: InferenceContextV2) -> None:
    pairs = (
        (request.session_id, context.session_id),
        (request.frame_id, context.frame_id),
        (request.turn_id, context.turn_id),
    )
    for requested, current in pairs:
        if requested is not None and current is not None and requested != current:
            raise DecisionContractError(
                CODE_STALE_BINDING, "要求の世代が現在と一致しません"
            )


# {
#   "責務": "要求のprivacy区分が宣言で扱えるか、Remoteへの送信が許可されているかを確かめる",
#   "処理": ["要求の区分がすべて宣言にあるか確かめる", "Remoteならlocal_onlyを拒否する", "Remoteなら明示許可を確かめる"],
#   "引数": {"request": "要求", "capability": "宣言", "context": "文脈"},
#   "戻り値": []
# }
def _check_privacy(
    request: InferenceTaskRequest,
    capability: InferenceCapabilityV2,
    context: InferenceContextV2,
) -> None:
    for privacy in request.privacy_class:
        if privacy not in capability.privacy_classes:
            raise DecisionContractError(
                CODE_PRIVACY_NOT_ALLOWED, "privacy 区分が宣言で扱えません"
            )
    if capability.location is not CapabilityLocation.REMOTE:
        return
    if PrivacyClass.LOCAL_ONLY in request.privacy_class:
        raise DecisionContractError(
            CODE_PRIVACY_NOT_ALLOWED, "local_only の要求はRemoteへ送りません"
        )
    if not context.remote_consent:
        raise DecisionContractError(
            CODE_REMOTE_CONSENT_REQUIRED, "Remoteへの送信には明示許可が必要です"
        )


# {
#   "責務": "マスクの形式（mask_ref・polygon・rle）を1つに決める",
#   "処理": ["mask_refがあればmask_refとする", "polygonがあればpolygonとする", "それ以外はrleとする"],
#   "引数": {"mask": "マスク"},
#   "戻り値": {"str": "マスク形式の名前"}
# }
def _mask_format(mask: Any) -> str:
    if mask.mask_ref is not None:
        return "mask_ref"
    if mask.polygon is not None:
        return "polygon"
    return "rle"


# {
#   "責務": "task kindを宣言の文字列へ変換する",
#   "処理": ["標準の列挙なら値を取る", "拡張の文字列はそのまま返す"],
#   "引数": {"kind": "task kind"},
#   "戻り値": {"str": "宣言に書く文字列"}
# }
def _kind_value(kind: TaskKind | str) -> str:
    return kind.value if isinstance(kind, TaskKind) else kind


# {
#   "責務": "辞書であることを確かめて返す",
#   "処理": ["Mappingか確かめる", "辞書へ変換する"],
#   "引数": {"name": "項目名", "value": "値"},
#   "戻り値": {"dict[str, Any]": "辞書"}
# }
def _as_mapping(name: str, value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise DecisionContractError(
            "invalid_value", f"{name} は辞書である必要があります"
        )
    return dict(value)
