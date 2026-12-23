"""マクロ判断の応答から作る、短命で助言だけの StrategicPrior と、ミクロ層へ渡す一時 evidence。

設計書: doc/design/issue-878-strategic-prior.md
ここには LLM・ネットワーク・ファイルを使いません。Action、候補、allowed_action_ids、Safety は変更しません。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ai_game_player.candidate_category import SemanticCategory
from ai_game_player.knowledge_scope import IDENTIFIER_PATTERN

# 応答から作る prior の既定の有効時間（ミリ秒）。仮値で、確定は #881。
DEFAULT_PRIOR_TTL_MS = 120_000
# 有効時間として受け付ける最小値（ミリ秒）。#882 の規則。
PRIOR_TTL_MIN_MS = 1
# 有効時間として受け付ける最大値（ミリ秒）。#882 の規則。
PRIOR_TTL_MAX_MS = 600_000
# 助言として「優先する」カテゴリに与える正の重み。範囲 [-1, 1] の中間。仮値で、確定は #881。
PREFERRED_WEIGHT = 0.5
# 助言として「避ける」カテゴリに与える負の重み。仮値で、確定は #881。
AVOID_WEIGHT = -0.5
# カテゴリの一覧の上限件数。unknown を除く意味カテゴリは8件で、これを超えない。
MAX_CATEGORIES = 8
# state_class の文字数の上限。#877 の値の長さ。
STATE_CLASS_MAX_LENGTH = 64
# goal_ref の文字数の上限。不透明な参照。
GOAL_REF_MAX_LENGTH = 128
# prior_id の形式。接頭辞 macro. と、乱数の32桁の16進。
PRIOR_ID_PATTERN = re.compile(r"^macro\.[0-9a-f]{32}$")
# provenance の固定値。マクロ判断由来であることを示す。
MACRO_PROVENANCE = "macro"


# {
#   "責務": "整数の項目が、bool を除く0以上の int であることを検査する。",
#   "処理": ["bool を拒否する", "int でなければ拒否する", "負の値を拒否する"],
#   "引数": {"name": "項目名（エラー文に使う）", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"ValueError": "bool、int でない、または負の値"}
# }
def _check_non_negative_int(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int")


# {
#   "責務": "識別子が小文字の識別子の規則（128文字まで）に合うことを検査する。",
#   "処理": ["str であることを確かめる", "knowledge_scope の IDENTIFIER_PATTERN で照合する"],
#   "引数": {"name": "項目名（エラー文に使う）", "value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"ValueError": "str でない、または規則に合わない"}
# }
def _check_identifier(name: str, value: Any) -> None:
    if not isinstance(value, str) or IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{name} must be a lowercase identifier")


# {
#   "責務": "state_class の値が、1〜64文字の文字列であることを検査する。",
#   "処理": ["str であることを確かめる", "文字数の範囲を検査する"],
#   "引数": {"value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"ValueError": "str でない、または文字数が範囲外"}
# }
def _check_state_class(value: Any) -> None:
    if not isinstance(value, str) or not 1 <= len(value) <= STATE_CLASS_MAX_LENGTH:
        raise ValueError("state_class must be a 1-64 character string")


# {
#   "責務": "goal_ref の値が、128文字までの文字列であることを検査する。空文字は許す。",
#   "処理": ["str であることを確かめる", "文字数の上限を検査する"],
#   "引数": {"value": "検査する値"},
#   "戻り値": [],
#   "エラー": {"ValueError": "str でない、または文字数が上限を超える"}
# }
def _check_goal_ref(value: Any) -> None:
    if not isinstance(value, str) or len(value) > GOAL_REF_MAX_LENGTH:
        raise ValueError("goal_ref must be a string of at most 128 characters")


# {
#   "責務": "カテゴリの一覧が、unknown を含まず重複せず8件以内の SemanticCategory であることを検査する。",
#   "処理": ["タプルであることを確かめる", "件数を検査する", "各要素の型と unknown を検査する", "重複を検査する"],
#   "引数": {"name": "項目名（エラー文に使う）", "values": "検査するカテゴリのタプル"},
#   "戻り値": [],
#   "エラー": {"ValueError": "タプルでない、件数超過、型違い、unknown、重複"}
# }
def _check_category_tuple(name: str, values: Any) -> None:
    if not isinstance(values, tuple) or len(values) > MAX_CATEGORIES:
        raise ValueError(f"{name} must be a tuple of at most 8 categories")
    for value in values:
        if not isinstance(value, SemanticCategory) or value is SemanticCategory.UNKNOWN:
            raise ValueError(f"{name} must not contain unknown or non-category values")
    if len(set(values)) != len(values):
        raise ValueError(f"{name} must not contain duplicates")


# {
#   "責務": "禁止カテゴリの集合が、unknown を含まず8件以内の frozenset であることを検査する。",
#   "処理": ["frozenset であることを確かめる", "件数と各要素の型・unknown を検査する"],
#   "引数": {"values": "検査する禁止カテゴリの集合"},
#   "戻り値": [],
#   "エラー": {"ValueError": "frozenset でない、件数超過、型違い、unknown"}
# }
def _check_forbidden(values: Any) -> None:
    if not isinstance(values, frozenset) or len(values) > MAX_CATEGORIES:
        raise ValueError(
            "forbidden_categories must be a frozenset of at most 8 categories"
        )
    for value in values:
        if not isinstance(value, SemanticCategory) or value is SemanticCategory.UNKNOWN:
            raise ValueError(
                "forbidden_categories must not contain unknown or non-category values"
            )


# {
#   "責務": {"MacroBinding": "マクロ判断を結び付ける場面・世代・目標・手番の組。prior の照合と、一致の判定に使う。"},
#   "フィールド": {
#     "state_class": "確定した場面の種類（1〜64文字）", "episode_generation": "episode の世代（0以上）",
#     "goal_ref": "Goal への不透明な参照（128文字まで、空可）", "turn_id": "手番ID（小文字の識別子）。手番のないゲームは None"
#   }
# }
@dataclass(frozen=True)
class MacroBinding:
    state_class: str
    episode_generation: int
    goal_ref: str
    turn_id: str | None = None

    # {
    #   "責務": "生成時に各項目の上限と規則を検査する。",
    #   "処理": ["state_class を検査する", "episode_generation を検査する", "goal_ref を検査する", "turn_id があれば識別子として検査する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "いずれかの項目が規則に反する"}
    # }
    def __post_init__(self) -> None:
        _check_state_class(self.state_class)
        _check_non_negative_int("episode_generation", self.episode_generation)
        _check_goal_ref(self.goal_ref)
        if self.turn_id is not None:
            _check_identifier("turn_id", self.turn_id)


# {
#   "責務": {"StrategicPrior": "マクロ判断の応答から作った、短命で助言だけの優先情報。ミクロ層へは active_evidence を経由してのみ渡す。"},
#   "フィールド": {
#     "prior_id": "macro. と32桁の16進の識別子", "request_id": "要求の識別子（小文字、128文字まで）",
#     "binding": "作成時の MacroBinding", "expires_at_ms": "失効する単調時計の時刻（ミリ秒）",
#     "preferred_categories": "優先するカテゴリの列（8件まで）", "avoid_categories": "避けるカテゴリの列（8件まで）",
#     "forbidden_categories": "禁止フラグの集合（v1 の応答 schema では常に空）"
#   }
# }
@dataclass(frozen=True)
class StrategicPrior:
    prior_id: str
    request_id: str
    binding: MacroBinding
    expires_at_ms: int
    preferred_categories: tuple[SemanticCategory, ...]
    avoid_categories: tuple[SemanticCategory, ...]
    forbidden_categories: frozenset[SemanticCategory]

    # {
    #   "責務": "生成時に識別子・結び付け・期限・カテゴリの規則を検査する。",
    #   "処理": ["prior_id の形式を検査する", "request_id を識別子として検査する", "binding の型と期限を検査する", "優先と回避のカテゴリを検査し、重なりを拒否する", "禁止の集合を検査する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "いずれかの項目が規則に反する"}
    # }
    def __post_init__(self) -> None:
        if (
            not isinstance(self.prior_id, str)
            or PRIOR_ID_PATTERN.fullmatch(self.prior_id) is None
        ):
            raise ValueError("prior_id must be macro. followed by 32 hex digits")
        _check_identifier("request_id", self.request_id)
        if not isinstance(self.binding, MacroBinding):
            raise ValueError("binding must be a MacroBinding")
        _check_non_negative_int("expires_at_ms", self.expires_at_ms)
        _check_category_tuple("preferred_categories", self.preferred_categories)
        _check_category_tuple("avoid_categories", self.avoid_categories)
        if set(self.preferred_categories) & set(self.avoid_categories):
            raise ValueError("preferred and avoid categories must not overlap")
        _check_forbidden(self.forbidden_categories)


# {
#   "責務": {"EphemeralEvidence": "ミクロ層の Knowledge 投影へ一時的に渡す証拠。永続化しない。goal_ref はメモリ上だけに置く。"},
#   "フィールド": {
#     "prior_id": "元の StrategicPrior の識別子", "request_id": "要求の識別子", "provenance": "macro 固定",
#     "category_weights": "カテゴリごとの重み（[-1, 1]、8件まで、重複なし）", "forbidden_categories": "禁止フラグの集合（8件まで）",
#     "state_class": "場面の種類", "episode_generation": "episode の世代", "goal_ref": "Goal への不透明な参照",
#     "turn_id": "手番ID。手番のないゲームは None", "expires_at_ms": "失効する単調時計の時刻（ミリ秒）"
#   }
# }
@dataclass(frozen=True)
class EphemeralEvidence:
    prior_id: str
    request_id: str
    provenance: str
    category_weights: tuple[tuple[SemanticCategory, float], ...]
    forbidden_categories: frozenset[SemanticCategory]
    state_class: str
    episode_generation: int
    goal_ref: str
    turn_id: str | None
    expires_at_ms: int

    # {
    #   "責務": "生成時に識別子・重み・禁止・結び付けの規則を検査する。",
    #   "処理": ["prior_id と provenance を検査する", "category_weights の型・範囲・重複を検査する", "禁止の集合と結び付けを検査する", "期限を検査する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "いずれかの項目が規則に反する"}
    # }
    def __post_init__(self) -> None:
        if (
            not isinstance(self.prior_id, str)
            or PRIOR_ID_PATTERN.fullmatch(self.prior_id) is None
        ):
            raise ValueError("prior_id must be macro. followed by 32 hex digits")
        _check_identifier("request_id", self.request_id)
        if self.provenance != MACRO_PROVENANCE:
            raise ValueError("provenance must be macro")
        if (
            not isinstance(self.category_weights, tuple)
            or len(self.category_weights) > MAX_CATEGORIES
        ):
            raise ValueError("category_weights must be a tuple of at most 8 items")
        seen: set[SemanticCategory] = set()
        for item in self.category_weights:
            if not isinstance(item, tuple) or len(item) != 2:
                raise ValueError("category_weights items must be (category, weight)")
            category, weight = item
            if (
                not isinstance(category, SemanticCategory)
                or category is SemanticCategory.UNKNOWN
            ):
                raise ValueError(
                    "category_weights must not contain unknown or non-category values"
                )
            if (
                isinstance(weight, bool)
                or not isinstance(weight, (int, float))
                or not -1 <= weight <= 1
            ):
                raise ValueError("category weight must be a number in [-1, 1]")
            if category in seen:
                raise ValueError("category_weights must not contain duplicates")
            seen.add(category)
        _check_forbidden(self.forbidden_categories)
        _check_state_class(self.state_class)
        _check_non_negative_int("episode_generation", self.episode_generation)
        _check_goal_ref(self.goal_ref)
        if self.turn_id is not None:
            _check_identifier("turn_id", self.turn_id)
        _check_non_negative_int("expires_at_ms", self.expires_at_ms)


# {
#   "責務": "prior を、現在の結び付けと時刻で照合し、期限内で一致する時だけミクロ層へ渡す一時 evidence を返す。",
#   "処理": ["prior か current が無い、または終了状態なら None", "結び付けが4項目とも一致するか確かめる", "期限を過ぎていれば None", "優先は正の重み、回避は負の重みにして EphemeralEvidence を作る"],
#   "引数": {"prior": "作成済みの StrategicPrior。無ければ None", "current": "現在の MacroBinding。未確定なら None", "now_ms": "現在の単調時計（ミリ秒）", "terminal": "終了状態か"},
#   "戻り値": {"EphemeralEvidence|None": "反映できる一時 evidence。反映しない時は None"},
#   "エラー": {"ValueError": "now_ms が整数でない、または負"}
# }
def active_evidence(
    prior: StrategicPrior | None,
    current: MacroBinding | None,
    now_ms: int,
    terminal: bool,
) -> EphemeralEvidence | None:
    _check_non_negative_int("now_ms", now_ms)
    if prior is None or current is None or terminal:
        return None
    if prior.binding != current:
        return None
    if now_ms >= prior.expires_at_ms:
        return None
    weights = tuple(
        (category, PREFERRED_WEIGHT) for category in prior.preferred_categories
    )
    weights += tuple((category, AVOID_WEIGHT) for category in prior.avoid_categories)
    return EphemeralEvidence(
        prior_id=prior.prior_id,
        request_id=prior.request_id,
        provenance=MACRO_PROVENANCE,
        category_weights=weights,
        forbidden_categories=prior.forbidden_categories,
        state_class=current.state_class,
        episode_generation=current.episode_generation,
        goal_ref=current.goal_ref,
        turn_id=current.turn_id,
        expires_at_ms=prior.expires_at_ms,
    )
