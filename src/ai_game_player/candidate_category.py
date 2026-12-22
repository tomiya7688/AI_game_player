from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


# {
#   "責務": {"SemanticCategory": "候補の戦略上の意味の値を定義する。操作の種類（kind）とは別。"},
#   "フィールド": {
#     "PURCHASE": "購入", "ATTACK": "攻撃", "BACK": "戻る・取消し", "ADVANCE": "進む・開始",
#     "CONFIRM": "決定", "MENU": "メニュー・設定", "MOVE": "方向の操作", "WAIT": "待機", "UNKNOWN": "不明"
#   }
# }
class SemanticCategory(Enum):
    PURCHASE = "purchase"
    ATTACK = "attack"
    BACK = "back"
    ADVANCE = "advance"
    CONFIRM = "confirm"
    MENU = "menu"
    MOVE = "move"
    WAIT = "wait"
    UNKNOWN = "unknown"


# {
#   "責務": {"CategorizableCandidate": "分類に必要な候補の項目。ActionCandidate と CandidateDecisionContext の両方が満たす。"},
#   "フィールド": {"action_id": "候補の識別子", "kind": "操作の種類", "label": "表示名"}
# }
class CategorizableCandidate(Protocol):
    # {
    #   "責務": "候補の識別子を返す。",
    #   "処理": ["属性を参照する"],
    #   "引数": [],
    #   "戻り値": {"str": "action_id"}
    # }
    @property
    def action_id(self) -> str: ...

    # {
    #   "責務": "操作の種類を返す。",
    #   "処理": ["属性を参照する"],
    #   "引数": [],
    #   "戻り値": {"str": "kind"}
    # }
    @property
    def kind(self) -> str: ...

    # {
    #   "責務": "表示名を返す。",
    #   "処理": ["属性を参照する"],
    #   "引数": [],
    #   "戻り値": {"str": "label"}
    # }
    @property
    def label(self) -> str: ...


# {
#   "責務": {"CandidateCategory": "候補1件の操作の種類と意味カテゴリを、別の項目として保持する。"},
#   "フィールド": {"action_id": "候補の識別子", "kind": "操作の種類", "category": "意味カテゴリ"}
# }
@dataclass(frozen=True)
class CandidateCategory:
    action_id: str
    kind: str
    category: SemanticCategory


# 照合の順に並べた (カテゴリ, 英単語, 日本語の部分一致) の表。上の行ほど優先する。
_KEYWORD_RULES: tuple[tuple[SemanticCategory, frozenset[str], tuple[str, ...]], ...] = (
    (
        SemanticCategory.PURCHASE,
        frozenset({"buy", "purchase", "shop", "store"}),
        ("購入", "買う", "ショップ"),
    ),
    (
        SemanticCategory.ATTACK,
        frozenset({"attack", "fight"}),
        ("攻撃", "戦う", "たたかう"),
    ),
    (
        SemanticCategory.BACK,
        frozenset({"back", "return", "cancel", "close", "exit", "quit"}),
        ("戻る", "もどる", "キャンセル", "閉じる", "終了"),
    ),
    (
        SemanticCategory.ADVANCE,
        frozenset({"next", "continue", "start", "play", "retry", "restart"}),
        ("次へ", "進む", "すすむ", "開始", "スタート", "続ける", "もう一度"),
    ),
    (
        SemanticCategory.CONFIRM,
        frozenset({"ok", "yes", "confirm", "accept", "apply"}),
        ("決定", "確認", "はい"),
    ),
    (
        SemanticCategory.MENU,
        frozenset({"menu", "settings", "options", "config", "pause"}),
        ("メニュー", "設定", "オプション", "一時停止"),
    ),
)
# 方向の操作は、他の語を含まないよう label 全体の一致だけで判定する。
_DIRECTION_LABELS = frozenset(
    {"up", "down", "left", "right", "上", "下", "左", "右", "↑", "↓", "←", "→"}
)


# {
#   "責務": "操作の種類と表示名から意味カテゴリを決定的に選ぶ。",
#   "処理": ["kind が wait なら WAIT", "label を NFKC と小文字にする", "規則の順に英単語と日本語を照合する", "方向の名前なら MOVE、どれでもなければ UNKNOWN"],
#   "引数": {"kind": "操作の種類", "label": "表示名"},
#   "戻り値": {"SemanticCategory": "意味カテゴリ"}
# }
def categorize(kind: str, label: str) -> SemanticCategory:
    if kind.strip().casefold() == SemanticCategory.WAIT.value:
        return SemanticCategory.WAIT
    text = unicodedata.normalize("NFKC", label).casefold().strip()
    words = frozenset(re.findall(r"[a-z]+", text))
    for category, english, japanese in _KEYWORD_RULES:
        if words & english or any(part in text for part in japanese):
            return category
    if text in _DIRECTION_LABELS:
        return SemanticCategory.MOVE
    return SemanticCategory.UNKNOWN


# {
#   "責務": "候補の一覧に意味カテゴリを付け、action_id で引ける対応表を作る。",
#   "処理": ["候補ごとに categorize を呼ぶ", "action_id をキーにする"],
#   "引数": {"candidates": "ActionCandidate または CandidateDecisionContext の一覧"},
#   "戻り値": {"dict": "action_id から CandidateCategory への対応"}
# }
def categorize_candidates(
    candidates: Iterable[CategorizableCandidate],
) -> dict[str, CandidateCategory]:
    return {
        candidate.action_id: CandidateCategory(
            candidate.action_id,
            candidate.kind,
            categorize(candidate.kind, candidate.label),
        )
        for candidate in candidates
    }
