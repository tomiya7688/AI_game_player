"""曖昧な画面条件（ScreenCondition）の入力契約、判定結果、意味判定Providerの境界を定義する。

設計: doc/design/issue-385-fuzzy-condition.md
入力は作成時に検証して不正なら拒否する（fail-loud）。判定は screen_condition_matcher が行う。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from ai_game_player.condition_list_model import (
    MAX_ID_LENGTH,
    RULE_ID_PATTERN,
    MatchResult,
)
from ai_game_player.models import ScreenObservation
from ai_game_player.perceptual_hasher import PerceptualHasher
from ai_game_player.screen_capture import ScreenFrame

# 自然文の上限（文字数）。
MAX_DESCRIPTION_LENGTH = 500
# 画面例の件数の上限。
MAX_EXAMPLES = 8
# 各種hintの件数の上限。
MAX_HINTS = 16
# hint 1件の長さの下限と上限（正規化後の文字数）。1文字のhintは誤一致しやすいため拒否する。
MIN_HINT_LENGTH = 2
MAX_HINT_LENGTH = 80
# 画面例と現在画面のperceptual hashに必要な、立っているbit数の下限。
# 単色に近い画面はhashがほぼ0になり、別の単色画面と一致してしまうため使わない。
MIN_HASH_BITS = 8
_HASH_CHARACTERS = frozenset("0123456789abcdef")


# {
#   "責務": "is_usable_hash: perceptual hashが比較に使える形式と情報量かを判定する",
#   "処理": "16桁の小文字16進数で、立っているbitがMIN_HASH_BITS以上なら使えるとする。",
#   "引数": "value: 検査する値",
#   "戻り値": "bool: 使えるなら True"
# }
def is_usable_hash(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 16
        and set(value) <= _HASH_CHARACTERS
        and bin(int(value, 16)).count("1") >= MIN_HASH_BITS
    )


# {
#   "責務": "normalize_text: hintとOCR文字を同じ規則で正規化する",
#   "処理": "大文字小文字の差をなくし、連続する空白を1つにする。",
#   "引数": "value: 正規化する文字列",
#   "戻り値": "str: 正規化した文字列"
# }
def normalize_text(value: str) -> str:
    return " ".join(value.casefold().split())


# {
#   "責務": "ScreenExample: 利用者が示した画面例を、perceptual hashだけで保持する（画像は保持しない）",
#   "フィールド": {
#     "reference_id": "画面例の識別子",
#     "perceptual_hash": "PerceptualHasherと同じ形式の16桁hash"
#   }
# }
@dataclass(frozen=True)
class ScreenExample:
    reference_id: str
    perceptual_hash: str

    # {
    #   "責務": "__post_init__: 画面例の識別子とhashを検査する",
    #   "処理": "識別子の形式と、hashの形式・情報量を確かめる。",
    #   "引数": "self: 構築中の画面例",
    #   "戻り値": [],
    #   "エラー": "ValueError: 識別子が不正、またはhashが不正・単色に近い"
    # }
    def __post_init__(self) -> None:
        _require_identifier(self.reference_id, "reference_id")
        if not is_usable_hash(self.perceptual_hash):
            raise ValueError(
                "perceptual_hash must be 16 lowercase hex characters with enough detail"
            )

    # {
    #   "責務": "from_frame: screenshotのframeから画面例を作る",
    #   "処理": "PerceptualHasherでhashを計算する。画素は保持しない。",
    #   "引数": "reference_id: 画面例の識別子, frame: 画面例のframe",
    #   "戻り値": "ScreenExample: 作成した画面例",
    #   "エラー": "ValueError: 単色に近く比較に使えない"
    # }
    @classmethod
    def from_frame(cls, reference_id: str, frame: ScreenFrame) -> ScreenExample:
        return cls(reference_id, PerceptualHasher().hash(frame))


# {
#   "責務": "ScreenCondition: 利用者が指定する曖昧な画面条件の入力契約。手がかりはすべて任意で、最低1種類が必要",
#   "フィールド": {
#     "condition_id": "条件の識別子（condition listのmatcher_idに対応させる）",
#     "description": "自然文の条件。意味判定は未接続のため、単独では判定できない",
#     "examples": "画面例（ScreenExample）の組",
#     "ocr_hints": "画面に出る文字の候補。いずれか1つが見つかれば正の根拠",
#     "scene_hints": "期待するScene/Presetの識別子の候補",
#     "ui_hints": "期待する検出要素のelement_typeの候補（補助の根拠）",
#     "roi": "OCRと検出要素を絞る矩形 (x, y, width, height)。観測の座標系。画面例とは併用できない"
#   }
# }
@dataclass(frozen=True)
class ScreenCondition:
    condition_id: str
    description: str | None = None
    examples: tuple[ScreenExample, ...] = ()
    ocr_hints: tuple[str, ...] = ()
    scene_hints: tuple[str, ...] = ()
    ui_hints: tuple[str, ...] = ()
    roi: tuple[int, int, int, int] | None = None

    # {
    #   "責務": "__post_init__: 条件の型・上限・組合せを検査する",
    #   "処理": "識別子、自然文、画面例、hint、ROIを確かめ、手がかりが無い条件を拒否する。",
    #   "引数": "self: 構築中の条件",
    #   "戻り値": [],
    #   "エラー": "ValueError: 型・上限・組合せが不正"
    # }
    def __post_init__(self) -> None:
        _require_identifier(self.condition_id, "condition_id")
        if self.description is not None and (
            type(self.description) is not str
            or not self.description.strip()
            or len(self.description) > MAX_DESCRIPTION_LENGTH
        ):
            raise ValueError("description must be a non-empty string within the limit")
        if type(self.examples) is not tuple or len(self.examples) > MAX_EXAMPLES:
            raise ValueError("examples must be a tuple within the limit")
        if any(not isinstance(item, ScreenExample) for item in self.examples):
            raise ValueError("examples must contain ScreenExample only")
        if len({item.reference_id for item in self.examples}) != len(self.examples):
            raise ValueError("duplicate reference_id")
        for name in ("ocr_hints", "scene_hints", "ui_hints"):
            _require_hints(getattr(self, name), name)
        if self.roi is not None:
            if (
                type(self.roi) is not tuple
                or len(self.roi) != 4
                or any(type(value) is not int for value in self.roi)
                or min(self.roi[0], self.roi[1]) < 0
                or min(self.roi[2], self.roi[3]) <= 0
            ):
                raise ValueError("roi must be (x, y, positive_width, positive_height)")
            # 画面全体のhashしか観測に無いため、ROIを画面例へ適用できない
            if self.examples:
                raise ValueError("roi cannot be combined with examples")
        if not (
            self.description
            or self.examples
            or self.ocr_hints
            or self.scene_hints
            or self.ui_hints
        ):
            raise ValueError("condition requires at least one clue")


# {
#   "責務": "SceneCandidate: 外部のScene判定が返した候補。Scene Matcher（#215）は本moduleで実装しない",
#   "フィールド": {"scene_id": "Scene/Presetの識別子", "confidence": "確信度（0以上1以下）"}
# }
@dataclass(frozen=True)
class SceneCandidate:
    scene_id: str
    confidence: float

    # {
    #   "責務": "__post_init__: Scene候補の値を検査する",
    #   "処理": "識別子が空でなく、確信度が0以上1以下の有限値かを確かめる。",
    #   "引数": "self: 構築中の候補",
    #   "戻り値": [],
    #   "エラー": "ValueError: 値が不正"
    # }
    def __post_init__(self) -> None:
        if type(self.scene_id) is not str or not self.scene_id.strip():
            raise ValueError("scene_id must not be empty")
        if (
            type(self.confidence) not in (int, float)
            or not math.isfinite(self.confidence)
            or not 0 <= self.confidence <= 1
        ):
            raise ValueError("confidence must be between 0 and 1")


# {
#   "責務": "MatchStatus: 条件の判定結果の3値（成立・未成立・不明）",
#   "フィールド": "列挙値（MATCHED、NOT_MATCHED、UNKNOWN）のみ"
# }
class MatchStatus(str, Enum):
    MATCHED = "matched"
    NOT_MATCHED = "not_matched"
    UNKNOWN = "unknown"


# {
#   "責務": "EvidencePolarity: 根拠1件が判定へ与える向き",
#   "フィールド": "列挙値（POSITIVE、NEGATIVE、NEUTRAL、UNAVAILABLE）のみ"
# }
class EvidencePolarity(str, Enum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    # 確認できたが、成立とも反証とも言えない。
    NEUTRAL = "neutral"
    # 観測に情報が無いか壊れていて、確認できない。
    UNAVAILABLE = "unavailable"


# {
#   "責務": "ScreenEvidence: 根拠1件の種類・向き・強さ・出所を保持する（画面の生の文字は含めない）",
#   "フィールド": {
#     "source": "根拠の種類（ocr、perceptual、scene、ui、semantic）",
#     "polarity": "判定へ与える向き",
#     "strength": "0以上1以下の強さ（向きがNEUTRAL/UNAVAILABLEなら0）",
#     "detail": "理由の説明",
#     "provenance": "読んだ観測の項目や参照ID"
#   }
# }
@dataclass(frozen=True)
class ScreenEvidence:
    source: str
    polarity: EvidencePolarity
    strength: float
    detail: str
    provenance: str

    # {
    #   "責務": "to_dict: 根拠をJSONへ直列化できる辞書にする",
    #   "処理": "全項目を値だけの辞書へ移す。",
    #   "引数": "self: 根拠",
    #   "戻り値": "dict[str, Any]: 辞書"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "polarity": self.polarity.value,
            "strength": self.strength,
            "detail": self.detail,
            "provenance": self.provenance,
        }


# {
#   "責務": "ScreenMatch: 1回の判定の結果、確信度、根拠を保持する（行動や許可は持たない）",
#   "フィールド": {
#     "condition_id": "判定した条件",
#     "status": "成立・未成立・不明",
#     "confidence": "statusの確信度（不明は0.0）",
#     "reason": "判定の理由コード",
#     "evidence": "正負の根拠の組",
#     "profile_version": "使った閾値profileの版",
#     "screen_id": "判定した観測のscreen_id"
#   }
# }
@dataclass(frozen=True)
class ScreenMatch:
    condition_id: str
    status: MatchStatus
    confidence: float
    reason: str
    evidence: tuple[ScreenEvidence, ...]
    profile_version: str
    screen_id: str

    # {
    #   "責務": "to_match_result: Condition List Core（#384）の共通契約へ射影する",
    #   "処理": "成立はTrue、未成立はFalse、不明はNoneにし、理由と根拠の向きを短い文字列にする。",
    #   "引数": "self: 判定結果",
    #   "戻り値": "MatchResult: 複数frameの確定は呼出し側のcondition listが行う"
    # }
    def to_match_result(self) -> MatchResult:
        matched = {
            MatchStatus.MATCHED: True,
            MatchStatus.NOT_MATCHED: False,
            MatchStatus.UNKNOWN: None,
        }[self.status]
        parts = ",".join(
            f"{item.source}:{item.polarity.value}" for item in self.evidence
        )
        return MatchResult(matched, self.confidence, f"{self.reason} [{parts}]")

    # {
    #   "責務": "to_dict: 判定結果をtrace用の辞書にする",
    #   "処理": "全項目と根拠を値だけの辞書へ移す。",
    #   "引数": "self: 判定結果",
    #   "戻り値": "dict[str, Any]: JSONへ直列化できる辞書"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "condition_id": self.condition_id,
            "status": self.status.value,
            "confidence": self.confidence,
            "reason": self.reason,
            "evidence": [item.to_dict() for item in self.evidence],
            "profile_version": self.profile_version,
            "screen_id": self.screen_id,
        }


# {
#   "責務": "SemanticScreenProvider: 自然文の意味判定を行う外部Providerの境界。今回は実装も呼出しもしない",
#   "フィールド": []
# }
class SemanticScreenProvider(Protocol):
    # {
    #   "責務": "judge: 自然文の条件が観測の画面に当てはまるかを判定する",
    #   "処理": "実装側が行う。自己申告の確信度だけで成立にしない扱いは、接続する側で定める。",
    #   "引数": "condition: 条件, observation: 観測",
    #   "戻り値": "ScreenEvidence: source が semantic の根拠1件"
    # }
    def judge(
        self, condition: ScreenCondition, observation: ScreenObservation
    ) -> ScreenEvidence: ...


# {
#   "責務": "_require_identifier: 識別子が#384のrule_idと同じ形式かを検査する",
#   "処理": "型、長さ、文字の形式を確かめる。",
#   "引数": "value: 検査する値, name: 項目名",
#   "戻り値": [],
#   "エラー": "ValueError: 形式が不正"
# }
def _require_identifier(value: object, name: str) -> None:
    if (
        type(value) is not str
        or len(value) > MAX_ID_LENGTH
        or not RULE_ID_PATTERN.fullmatch(value)
    ):
        raise ValueError(f"{name} must match [a-z][a-z0-9_]* within the limit")


# {
#   "責務": "_require_hints: hintの組の型・件数・長さを検査する",
#   "処理": "tupleであること、件数の上限、各要素の正規化後の長さを確かめる。",
#   "引数": "values: hintの組, name: 項目名",
#   "戻り値": [],
#   "エラー": "ValueError: 型・件数・長さが不正"
# }
def _require_hints(values: object, name: str) -> None:
    if type(values) is not tuple or len(values) > MAX_HINTS:
        raise ValueError(f"{name} must be a tuple within the limit")
    for value in values:
        if (
            type(value) is not str
            or len(value) > MAX_HINT_LENGTH
            or len(normalize_text(value)) < MIN_HINT_LENGTH
        ):
            raise ValueError(f"{name} entries must be strings within the length limit")
