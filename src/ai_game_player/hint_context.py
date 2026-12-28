"""#561 版つきStage/Scene/Goal/Outcome Hint ContextとSoft/Hard区別の型・鮮度検査・適用の純粋関数。

設計: doc/design/issue-561-hint-context.md
実行経路（ActionCandidate・planner・run_control）には接続しない。時刻・世代・版はすべて引数で受け取り、関数内で時計を読まない。
Hard制約は決定論的な規則（ROI・明示禁止）だけに限る。Soft Hintは順位づけにだけ使い、候補を除外・復活させない。
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

# Hint Contextの版。版が違う文書は鮮度検査で拒否する。
SCHEMA_VERSION = 1
# 1つのHint Contextに含めるHint項目の上限。超過は切り詰めず拒否する（fail-loud）。
MAX_ITEMS = 32
# テキスト系の値の長さの下限と上限（正規化後の文字数）。screen_condition_model.MAX_HINT_LENGTH と同じ値に揃え、試験で一致を確認する。
MIN_TEXT_LENGTH = 2
MAX_TEXT_LENGTH = 80
# Hint Contextの有効期間（ms）の上限。長い期間の古い観測を使い続けないための上限。
MAX_TTL_MS = 60_000
# 画面座標の上限（pixel）。BoundingBoxはこの範囲に収まる必要がある。
MAX_COORDINATE = 32_768
# Priority項目の上限。0以上この値以下。
MAX_PRIORITY = 100
# この値未満のconfidenceはSoft Priorとしてだけ扱う（Hard制約にできない）。
LOW_CONFIDENCE_THRESHOLD = 0.5
# 世代番号（frame/snapshot/turn/action）の上限。JSONで安全に表せる整数の範囲に限る。
MAX_GENERATION = 2**53 - 1
_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")


# {
#   "責務": ["HintContextError: Hint Contextの型・範囲・組み合わせの検証に失敗したことを表す例外"],
#   "フィールド": []
# }
class HintContextError(ValueError):
    """Hint Contextの型・範囲・組み合わせの検証に失敗したことを表す例外。"""


# {
#   "責務": ["HintScope: Hintが参照する区間（Stage・Scene・Goal・Outcome）を表す"],
#   "フィールド": [
#     "STAGE: Stageの遷移・進行に関するHint",
#     "SCENE: 画面（Scene）の見え方に関するHint",
#     "GOAL: Goalに関するHint。GoalPlanSnapshotの参照（goal_plan_ref）が必須",
#     "OUTCOME: 直前のActionの結果に関するHint"
#   ]
# }
class HintScope(str, Enum):
    STAGE = "stage"
    SCENE = "scene"
    GOAL = "goal"
    OUTCOME = "outcome"


# {
#   "責務": ["HintStrength: Hintの拘束力を表す"],
#   "フィールド": [
#     "SOFT: 順位づけ・重みづけにだけ使う。候補を除外・復活させない",
#     "HARD: 決定論的な制約として候補を除外する。HARD_CAPABLE_KINDSとHARD_SOURCESに限る"
#   ]
# }
class HintStrength(str, Enum):
    SOFT = "soft"
    HARD = "hard"


# {
#   "責務": ["HintSource: Hint項目の出所を表す"],
#   "フィールド": [
#     "HOST_CONFIG: ホスト・ユーザーが明示した設定（HARDの出所として使える）",
#     "DETERMINISTIC_RULE: 決定論的な規則（HARDの出所として使える）",
#     "DETECTOR: 検出器の出力",
#     "OCR: OCRの出力",
#     "MODEL_PROPOSAL: モデルの提案",
#     "GOAL_PLAN: 採用済みのGoalPlanSnapshot由来",
#     "FRIEND_UTTERANCE: GUI Chatの友達の発言。提案として保持し、HARDにもGoalにもしない"
#   ]
# }
class HintSource(str, Enum):
    HOST_CONFIG = "host_config"
    DETERMINISTIC_RULE = "deterministic_rule"
    DETECTOR = "detector"
    OCR = "ocr"
    MODEL_PROPOSAL = "model_proposal"
    GOAL_PLAN = "goal_plan"
    FRIEND_UTTERANCE = "friend_utterance"


# {
#   "責務": ["HintKind: Hint項目の種類を表す。種類ごとに必須フィールドが決まる"],
#   "フィールド": [
#     "ROI: 候補を置く領域。box必須。HARDにできる",
#     "INTERACTIVE_BBOX: 操作可能な要素の領域。box・target_id必須",
#     "TEXT_EXPECTATION: 期待される文字。text必須",
#     "NUMERIC_EXPECTATION: 期待される数値。number必須",
#     "ICON_EXPECTATION: 期待されるアイコン。target_id必須",
#     "PREVIOUS_ACTION: 直前のAction。target_id必須",
#     "PREVIOUS_OUTCOME: 直前のOutcome。text必須",
#     "EXPECTED_TRANSITION: 期待する遷移先。target_id必須",
#     "MODAL: モーダル（前面の重なり）の領域。box必須",
#     "GOAL_REF: Goalへの参照。goal_plan_ref必須でscopeはGOAL",
#     "INCLUDE: 優先的に含める対象。target_id必須",
#     "EXCLUDE: 除外したい対象。target_id必須。HARDにできる",
#     "PRIORITY: 対象の優先度。target_id・priority必須",
#     "ADDITIONAL_FRAME: 追加で要求するFrameの参照。frame_ref必須",
#     "DETECTOR: 使う検出器の参照。detector_ref必須",
#     "FALLBACK_REQUEST: 失敗時の代替要求の理由。text必須",
#     "SCENE_LABEL: Sceneの名称。text必須"
#   ]
# }
class HintKind(str, Enum):
    ROI = "roi"
    INTERACTIVE_BBOX = "interactive_bbox"
    TEXT_EXPECTATION = "text_expectation"
    NUMERIC_EXPECTATION = "numeric_expectation"
    ICON_EXPECTATION = "icon_expectation"
    PREVIOUS_ACTION = "previous_action"
    PREVIOUS_OUTCOME = "previous_outcome"
    EXPECTED_TRANSITION = "expected_transition"
    MODAL = "modal"
    GOAL_REF = "goal_ref"
    INCLUDE = "include"
    EXCLUDE = "exclude"
    PRIORITY = "priority"
    ADDITIONAL_FRAME = "additional_frame"
    DETECTOR = "detector"
    FALLBACK_REQUEST = "fallback_request"
    SCENE_LABEL = "scene_label"


# HARDにできる種類。決定論的な制約（ROIの内外・明示禁止）だけに限る。
HARD_CAPABLE_KINDS = frozenset({HintKind.ROI, HintKind.EXCLUDE})
# HARDの出所として許す源。検出器・OCR・モデル・友達の発言は決定論的でないため不可。
HARD_SOURCES = frozenset({HintSource.HOST_CONFIG, HintSource.DETERMINISTIC_RULE})

# {
#   "責務": ["_REQUIRED_FIELDS: 種類ごとに必ず埋まるべきフィールド名を定義する"],
#   "処理": ["種類をキー、必須フィールド名のタプルを値とする定数表"],
#   "補足": ["HintItem.__post_init__で参照する。表に無い種類は存在しない（Enum全件を網羅する試験で確認）"]
# }
_REQUIRED_FIELDS: dict[HintKind, tuple[str, ...]] = {
    HintKind.ROI: ("box",),
    HintKind.INTERACTIVE_BBOX: ("box", "target_id"),
    HintKind.TEXT_EXPECTATION: ("text",),
    HintKind.NUMERIC_EXPECTATION: ("number",),
    HintKind.ICON_EXPECTATION: ("target_id",),
    HintKind.PREVIOUS_ACTION: ("target_id",),
    HintKind.PREVIOUS_OUTCOME: ("text",),
    HintKind.EXPECTED_TRANSITION: ("target_id",),
    HintKind.MODAL: ("box",),
    HintKind.GOAL_REF: ("goal_plan_ref",),
    HintKind.INCLUDE: ("target_id",),
    HintKind.EXCLUDE: ("target_id",),
    HintKind.PRIORITY: ("target_id",),
    HintKind.ADDITIONAL_FRAME: ("frame_ref",),
    HintKind.DETECTOR: ("detector_ref",),
    HintKind.FALLBACK_REQUEST: ("text",),
    HintKind.SCENE_LABEL: ("text",),
}


# {
#   "責務": ["_require_id: 識別子（opaque ID）の形式を検査する"],
#   "処理": ["文字列であり、英数字始まりで英数字・_.:-の1〜128文字に一致するかを判定する"],
#   "引数": ["value: 検査する値", "name: エラーメッセージに出す項目名"],
#   "戻り値": ["[]"],
#   "エラー": ["HintContextError: 形式が不正な場合"]
# }
def _require_id(value: object, name: str) -> None:
    if type(value) is not str or _ID_PATTERN.fullmatch(value) is None:
        raise HintContextError(
            f"{name}は英数字始まりの1〜128文字の識別子である必要があります"
        )


# {
#   "責務": ["_require_int: 整数（bool除く）が範囲内かを検査する"],
#   "処理": ["型がintそのものであり、low以上high以下かを判定する。boolはintとして受け付けない"],
#   "引数": ["value: 検査する値", "name: 項目名", "low: 下限", "high: 上限"],
#   "戻り値": ["[]"],
#   "エラー": ["HintContextError: 型または範囲が不正な場合"]
# }
def _require_int(value: object, name: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise HintContextError(f"{name}は{low}以上{high}以下の整数である必要があります")


# {
#   "責務": ["_require_real: 有限な実数が範囲内かを検査する"],
#   "処理": ["intまたはfloatであり（bool除く）、NaN・無限大を拒否し、low以上high以下かを判定する"],
#   "引数": ["value: 検査する値", "name: 項目名", "low: 下限", "high: 上限"],
#   "戻り値": ["[]"],
#   "エラー": ["HintContextError: 型・有限性・範囲が不正な場合"]
# }
def _require_real(value: object, name: str, low: float, high: float) -> None:
    if type(value) not in (int, float) or not math.isfinite(float(value)):
        raise HintContextError(f"{name}は有限な数値である必要があります")
    if not low <= float(value) <= high:
        raise HintContextError(f"{name}は{low}以上{high}以下である必要があります")


# {
#   "責務": ["_require_text: 自由文の長さを検査する"],
#   "処理": ["文字列であり、大文字小文字と空白を正規化した後の長さが上限以下・下限以上かを判定する"],
#   "引数": ["value: 検査する値", "name: 項目名"],
#   "戻り値": ["[]"],
#   "エラー": ["HintContextError: 型または長さが不正な場合（切り詰めない）"]
# }
def _require_text(value: object, name: str) -> None:
    if type(value) is not str:
        raise HintContextError(f"{name}は文字列である必要があります")
    normalized = " ".join(value.casefold().split())
    if not MIN_TEXT_LENGTH <= len(normalized) <= MAX_TEXT_LENGTH:
        raise HintContextError(
            f"{name}は正規化後に{MIN_TEXT_LENGTH}〜{MAX_TEXT_LENGTH}文字である必要があります"
        )


# {
#   "責務": ["BoundingBox: 画面座標の矩形（x, y, width, height）を表す"],
#   "フィールド": [
#     "x: 左上のx座標（0以上）",
#     "y: 左上のy座標（0以上）",
#     "width: 幅（1以上）",
#     "height: 高さ（1以上）"
#   ]
# }
@dataclass(frozen=True)
class BoundingBox:
    x: int
    y: int
    width: int
    height: int

    # {
    #   "責務": ["__post_init__: 矩形が画面座標の上限内に収まるかを検査する"],
    #   "処理": ["各値を範囲検査し、x + width と y + height が MAX_COORDINATE 以下であることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"],
    #   "エラー": ["HintContextError: 範囲外の値がある場合"]
    # }
    def __post_init__(self) -> None:
        _require_int(self.x, "x", 0, MAX_COORDINATE)
        _require_int(self.y, "y", 0, MAX_COORDINATE)
        _require_int(self.width, "width", 1, MAX_COORDINATE)
        _require_int(self.height, "height", 1, MAX_COORDINATE)
        if (
            self.x + self.width > MAX_COORDINATE
            or self.y + self.height > MAX_COORDINATE
        ):
            raise HintContextError("BoundingBoxが画面座標の上限を超えています")

    # {
    #   "責務": ["contains: 点が矩形の内側（右端・下端は含まない）にあるかを判定する"],
    #   "処理": ["x以上x+width未満、y以上y+height未満かを比較する"],
    #   "引数": ["point: (x, y) の整数組"],
    #   "戻り値": ["bool: 内側ならTrue"]
    # }
    def contains(self, point: tuple[int, int]) -> bool:
        px, py = point
        return (
            self.x <= px < self.x + self.width and self.y <= py < self.y + self.height
        )


# {
#   "責務": ["HintProvenance: Hint項目の出所（種別と参照ID）を表す"],
#   "フィールド": [
#     "source: HintSourceの値",
#     "source_ref: 出所の参照ID（秘密・個人情報を含まない識別子）"
#   ]
# }
@dataclass(frozen=True)
class HintProvenance:
    source: HintSource
    source_ref: str

    # {
    #   "責務": ["__post_init__: 出所の型と参照IDを検査する"],
    #   "処理": ["sourceがHintSourceであり、source_refが識別子の形式であることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"],
    #   "エラー": ["HintContextError: 型・形式が不正な場合"]
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.source, HintSource):
            raise HintContextError("sourceはHintSourceである必要があります")
        _require_id(self.source_ref, "source_ref")


# {
#   "責務": ["HintGeneration: Hint Contextが対象とする世代（frame・snapshot・turn・action）を表す"],
#   "フィールド": [
#     "frame: Frameの世代番号",
#     "snapshot: Snapshotの世代番号",
#     "turn: Turnの世代番号",
#     "action: Actionの世代番号"
#   ]
# }
@dataclass(frozen=True)
class HintGeneration:
    frame: int
    snapshot: int
    turn: int
    action: int

    # {
    #   "責務": ["__post_init__: 4つの世代番号が上限内の整数かを検査する"],
    #   "処理": ["各値をMAX_GENERATION以下の非負整数として検査する"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"],
    #   "エラー": ["HintContextError: 範囲外・型不正の場合"]
    # }
    def __post_init__(self) -> None:
        for name in ("frame", "snapshot", "turn", "action"):
            _require_int(getattr(self, name), name, 0, MAX_GENERATION)


# {
#   "責務": ["HintItem: Hint Context内の1件の型付きHintを表す"],
#   "フィールド": [
#     "item_id: Hint項目の識別子",
#     "kind: HintKindの値",
#     "strength: SOFTまたはHARD",
#     "scope: HintScopeの値",
#     "confidence: 0以上1以下の信頼度",
#     "priority: 0以上MAX_PRIORITY以下の優先度（PRIORITY以外は既定0）",
#     "provenance: 出所",
#     "target_id: 対象（ボタン・動作・遷移先などの識別子）。任意",
#     "box: 領域。任意",
#     "text: 自由文。任意",
#     "number: 数値。任意",
#     "goal_plan_ref: GoalPlanSnapshotの参照。GOALのscopeでは必須",
#     "frame_ref: 追加Frameの参照。任意",
#     "detector_ref: 検出器の参照。任意"
#   ]
# }
@dataclass(frozen=True)
class HintItem:
    item_id: str
    kind: HintKind
    strength: HintStrength
    scope: HintScope
    confidence: float
    provenance: HintProvenance
    priority: int = 0
    target_id: str | None = None
    box: BoundingBox | None = None
    text: str | None = None
    number: float | None = None
    goal_plan_ref: str | None = None
    frame_ref: str | None = None
    detector_ref: str | None = None

    # {
    #   "責務": ["__post_init__: 種類・強さ・出所・範囲の組み合わせが規則に合うかを検査する"],
    #   "処理": [
    #     "型と識別子を検査し、種類の必須フィールドが埋まっているかを確かめる",
    #     "HARDは HARD_CAPABLE_KINDS・HARD_SOURCES・LOW_CONFIDENCE_THRESHOLD以上に限る",
    #     "GOALのscopeはgoal_plan_refを必須にし、GOAL_REFはGOALのscopeに限る",
    #     "FRIEND_UTTERANCE由来はGOALのscopeとgoal_plan_refを持てない"
    #   ],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"],
    #   "エラー": ["HintContextError: いずれかの規則に違反する場合（黙って補正しない）"]
    # }
    def __post_init__(self) -> None:
        _require_id(self.item_id, "item_id")
        if not isinstance(self.kind, HintKind):
            raise HintContextError("kindはHintKindである必要があります")
        if not isinstance(self.strength, HintStrength):
            raise HintContextError("strengthはHintStrengthである必要があります")
        if not isinstance(self.scope, HintScope):
            raise HintContextError("scopeはHintScopeである必要があります")
        if not isinstance(self.provenance, HintProvenance):
            raise HintContextError("provenanceはHintProvenanceである必要があります")
        _require_real(self.confidence, "confidence", 0.0, 1.0)
        _require_int(self.priority, "priority", 0, MAX_PRIORITY)
        for name in ("target_id", "goal_plan_ref", "frame_ref", "detector_ref"):
            value = getattr(self, name)
            if value is not None:
                _require_id(value, name)
        if self.box is not None and not isinstance(self.box, BoundingBox):
            raise HintContextError("boxはBoundingBoxである必要があります")
        if self.text is not None:
            _require_text(self.text, "text")
        if self.number is not None:
            _require_real(self.number, "number", -math.inf, math.inf)
        for name in _REQUIRED_FIELDS[self.kind]:
            if getattr(self, name) is None:
                raise HintContextError(f"{self.kind.value}には{name}が必要です")
        if self.strength is HintStrength.HARD:
            if self.kind not in HARD_CAPABLE_KINDS:
                raise HintContextError(f"{self.kind.value}はHARDにできません")
            if self.provenance.source not in HARD_SOURCES:
                raise HintContextError(
                    "HARDの出所はホスト設定または決定論的規則に限ります"
                )
            if self.confidence < LOW_CONFIDENCE_THRESHOLD:
                raise HintContextError("低いconfidenceのHintはSOFTとしてだけ扱います")
        if self.kind is HintKind.GOAL_REF and self.scope is not HintScope.GOAL:
            raise HintContextError("GOAL_REFのscopeはGOALである必要があります")
        if self.scope is HintScope.GOAL and self.goal_plan_ref is None:
            raise HintContextError("GOALのHintにはGoalPlanSnapshotの参照が必要です")
        if self.provenance.source is HintSource.FRIEND_UTTERANCE:
            if self.scope is HintScope.GOAL or self.goal_plan_ref is not None:
                raise HintContextError("友達の発言をGoalへ昇格させません")


# {
#   "責務": ["HintContext: 1つのStage・Scene・Goal・Outcomeに対する版つきHint集合を表す"],
#   "フィールド": [
#     "context_id: Hint Contextの識別子",
#     "version: 版番号（1以上）。期待する版と違えば拒否する",
#     "schema_version: 文書の形式版。SCHEMA_VERSIONと違えば拒否する",
#     "envelope_id: 出所のStageEnvelopeの識別子",
#     "scene_id: Sceneの識別子",
#     "scene_confidence: Sceneの信頼度（0以上1以下）",
#     "issued_at_ms: 発行時刻（ms）。外部から注入する",
#     "ttl_ms: 有効期間（ms、1以上MAX_TTL_MS以下）",
#     "generation: 対象の世代",
#     "items: HintItemのtuple（MAX_ITEMS以下、item_idは一意）"
#   ]
# }
@dataclass(frozen=True)
class HintContext:
    context_id: str
    version: int
    envelope_id: str
    scene_id: str
    scene_confidence: float
    issued_at_ms: int
    ttl_ms: int
    generation: HintGeneration
    items: tuple[HintItem, ...] = ()
    schema_version: int = SCHEMA_VERSION

    # {
    #   "責務": ["__post_init__: Hint Context全体の型・件数・一意性・期間を検査する"],
    #   "処理": [
    #     "識別子・版・時刻・期間・信頼度・世代の型と範囲を検査する",
    #     "itemsはtupleで、MAX_ITEMS以下かつitem_idが一意であることを確かめる"
    #   ],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"],
    #   "エラー": ["HintContextError: 件数超過・重複・範囲外など、いずれかに違反する場合（切り詰めない）"]
    # }
    def __post_init__(self) -> None:
        _require_id(self.context_id, "context_id")
        _require_id(self.envelope_id, "envelope_id")
        _require_id(self.scene_id, "scene_id")
        _require_int(self.version, "version", 1, MAX_GENERATION)
        _require_int(self.schema_version, "schema_version", 1, MAX_GENERATION)
        _require_real(self.scene_confidence, "scene_confidence", 0.0, 1.0)
        _require_int(self.issued_at_ms, "issued_at_ms", 0, MAX_GENERATION)
        _require_int(self.ttl_ms, "ttl_ms", 1, MAX_TTL_MS)
        if not isinstance(self.generation, HintGeneration):
            raise HintContextError("generationはHintGenerationである必要があります")
        if type(self.items) is not tuple:
            raise HintContextError("itemsはtupleである必要があります")
        if len(self.items) > MAX_ITEMS:
            raise HintContextError(f"Hint項目は{MAX_ITEMS}件以下である必要があります")
        seen: set[str] = set()
        for item in self.items:
            if not isinstance(item, HintItem):
                raise HintContextError("itemsはHintItemだけを含む必要があります")
            if item.item_id in seen:
                raise HintContextError("item_idは重複できません")
            seen.add(item.item_id)

    # {
    #   "責務": ["expires_at_ms: 有効期限の時刻（ms）を返す"],
    #   "処理": ["issued_at_ms と ttl_ms の和を返す"],
    #   "引数": ["[]"],
    #   "戻り値": ["int: 期限（ms）。この時刻以降は期限切れ"]
    # }
    @property
    def expires_at_ms(self) -> int:
        return self.issued_at_ms + self.ttl_ms


# {
#   "責務": ["FreshnessDecision: Hint Contextを使えるかの鮮度判定の結果を表す"],
#   "フィールド": [
#     "ACCEPTED: 使える",
#     "SCHEMA_MISMATCH: 文書の形式版が違う",
#     "VERSION_MISMATCH: 期待する版と違う",
#     "NOT_YET_VALID: 発行時刻より前の時刻で評価された",
#     "EXPIRED: 有効期限を過ぎている",
#     "GENERATION_MISMATCH: 現在の世代と一致しない"
#   ]
# }
class FreshnessDecision(str, Enum):
    ACCEPTED = "accepted"
    SCHEMA_MISMATCH = "schema_mismatch"
    VERSION_MISMATCH = "version_mismatch"
    NOT_YET_VALID = "not_yet_valid"
    EXPIRED = "expired"
    GENERATION_MISMATCH = "generation_mismatch"


# {
#   "責務": ["check_freshness: Hint Contextが期待する版・時刻・世代で使えるかを判定する"],
#   "処理": [
#     "形式版、版、発行前、期限切れ、世代の順に確かめ、最初に違反したものを返す",
#     "時刻は引数で受け取り、時計を読まない"
#   ],
#   "引数": [
#     "context: 判定するHintContext",
#     "now_ms: 評価時刻（ms）",
#     "expected_version: 期待する版番号",
#     "current: 現在の世代",
#     "expected_schema_version: 期待する形式版（既定はSCHEMA_VERSION）"
#   ],
#   "戻り値": ["FreshnessDecision: 判定結果。使えるならACCEPTED"],
#   "エラー": ["HintContextError: now_ms・currentの型が不正な場合"]
# }
def check_freshness(
    context: HintContext,
    *,
    now_ms: int,
    expected_version: int,
    current: HintGeneration,
    expected_schema_version: int = SCHEMA_VERSION,
) -> FreshnessDecision:
    _require_int(now_ms, "now_ms", 0, MAX_GENERATION)
    if not isinstance(current, HintGeneration):
        raise HintContextError("currentはHintGenerationである必要があります")
    if context.schema_version != expected_schema_version:
        return FreshnessDecision.SCHEMA_MISMATCH
    if context.version != expected_version:
        return FreshnessDecision.VERSION_MISMATCH
    if now_ms < context.issued_at_ms:
        return FreshnessDecision.NOT_YET_VALID
    if now_ms >= context.expires_at_ms:
        return FreshnessDecision.EXPIRED
    if context.generation != current:
        return FreshnessDecision.GENERATION_MISMATCH
    return FreshnessDecision.ACCEPTED


# {
#   "責務": ["CandidateRef: 適用対象になる候補の参照（識別子・対象・画面上の点）を表す"],
#   "フィールド": [
#     "candidate_id: 候補の識別子（一意）",
#     "target_id: 候補が指す対象の識別子。任意",
#     "point: 候補の画面上の点（x, y）。任意。不明ならROI判定を行わない"
#   ]
# }
@dataclass(frozen=True)
class CandidateRef:
    candidate_id: str
    target_id: str | None = None
    point: tuple[int, int] | None = None

    # {
    #   "責務": ["__post_init__: 候補の識別子・対象・点の形式を検査する"],
    #   "処理": ["candidate_idと任意のtarget_idを識別子として検査し、pointは整数の2要素tupleであることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"],
    #   "エラー": ["HintContextError: 形式が不正な場合"]
    # }
    def __post_init__(self) -> None:
        _require_id(self.candidate_id, "candidate_id")
        if self.target_id is not None:
            _require_id(self.target_id, "target_id")
        if self.point is not None:
            if type(self.point) is not tuple or len(self.point) != 2:
                raise HintContextError("pointは(x, y)のtupleである必要があります")
            _require_int(self.point[0], "point.x", -MAX_COORDINATE, MAX_COORDINATE)
            _require_int(self.point[1], "point.y", -MAX_COORDINATE, MAX_COORDINATE)


# {
#   "責務": ["HintApplication: 候補へHintを適用した結果（順位・除外理由・スコア）を表す"],
#   "フィールド": [
#     "ordered_ids: 残った候補の順位（高いものが先）",
#     "excluded: 除外された候補のID対除外理由",
#     "scores: 残った候補のSoft順位スコア"
#   ]
# }
@dataclass(frozen=True)
class HintApplication:
    ordered_ids: tuple[str, ...]
    excluded: dict[str, str]
    scores: dict[str, float]


# {
#   "責務": ["_hard_exclusion_reason: HARD制約により候補を除外する理由があるかを判定する"],
#   "処理": [
#     "HARD EXCLUDEは同じtarget_idの候補を除外する",
#     "HARD ROIは点が判明している候補について、すべてのROIの内側にあることを要求する（複数ROIはAND）",
#     "点が不明な候補はROI判定を行わず、除外もしない"
#   ],
#   "引数": ["candidate: 判定する候補", "items: HintContextの項目"],
#   "戻り値": ["str | None: 除外理由。除外しないならNone"]
# }
def _hard_exclusion_reason(
    candidate: CandidateRef, items: Sequence[HintItem]
) -> str | None:
    for item in items:
        if item.strength is not HintStrength.HARD:
            continue
        if item.kind is HintKind.EXCLUDE and candidate.target_id == item.target_id:
            return "hard_exclude"
    for item in items:
        if item.strength is not HintStrength.HARD or item.kind is not HintKind.ROI:
            continue
        if candidate.point is not None and not item.box.contains(candidate.point):
            return "hard_roi_outside"
    return None


# {
#   "責務": ["_soft_contribution: 1件のSoft Hintが候補の順位スコアへ加える値を求める"],
#   "処理": [
#     "対象（target_id）か点（box）のどちらかが一致しなければ0を返す",
#     "PRIORITYはpriority / MAX_PRIORITY、それ以外は1を重みとし、confidenceを掛ける",
#     "EXCLUDEは減点（負の値）にする。除外はしない"
#   ],
#   "引数": ["item: SOFTのHint項目", "candidate: 候補"],
#   "戻り値": ["float: スコアへ加える値"]
# }
def _soft_contribution(item: HintItem, candidate: CandidateRef) -> float:
    matched = item.target_id is not None and candidate.target_id == item.target_id
    if not matched and item.box is not None and candidate.point is not None:
        matched = item.box.contains(candidate.point)
    if not matched:
        return 0.0
    weight = item.priority / MAX_PRIORITY if item.kind is HintKind.PRIORITY else 1.0
    sign = -1.0 if item.kind is HintKind.EXCLUDE else 1.0
    return sign * weight * item.confidence


# {
#   "責務": ["apply_hints: 候補へHint Contextを適用し、残す候補と順位を決める純粋関数"],
#   "処理": [
#     "safety_blockedに含まれる候補は除外する。Hintはこの除外を覆せない",
#     "HARD制約に違反する候補を除外する（_hard_exclusion_reason）",
#     "残った候補をSOFT Hintのスコアで順位づけする。同点は入力順を保つ。除外・復活はしない"
#   ],
#   "引数": [
#     "candidates: 候補の列（candidate_idは一意）",
#     "safety_blocked: 安全判定でblockされた候補のID集合",
#     "context: 適用するHintContext（鮮度判定は呼び出し側が済ませる）"
#   ],
#   "戻り値": ["HintApplication: 残った順位・除外理由・スコア"],
#   "エラー": ["HintContextError: candidate_idが重複する場合"]
# }
def apply_hints(
    candidates: Sequence[CandidateRef],
    *,
    safety_blocked: frozenset[str],
    context: HintContext,
) -> HintApplication:
    ids = [candidate.candidate_id for candidate in candidates]
    if len(set(ids)) != len(ids):
        raise HintContextError("candidate_idは重複できません")
    excluded: dict[str, str] = {}
    kept: list[tuple[int, CandidateRef]] = []
    for index, candidate in enumerate(candidates):
        if candidate.candidate_id in safety_blocked:
            excluded[candidate.candidate_id] = "safety_blocked"
            continue
        reason = _hard_exclusion_reason(candidate, context.items)
        if reason is not None:
            excluded[candidate.candidate_id] = reason
            continue
        kept.append((index, candidate))
    scores: dict[str, float] = {}
    for _, candidate in kept:
        scores[candidate.candidate_id] = sum(
            _soft_contribution(item, candidate)
            for item in context.items
            if item.strength is HintStrength.SOFT
        )
    ordered = sorted(kept, key=lambda pair: (-scores[pair[1].candidate_id], pair[0]))
    return HintApplication(
        ordered_ids=tuple(candidate.candidate_id for _, candidate in ordered),
        excluded=excluded,
        scores=scores,
    )
