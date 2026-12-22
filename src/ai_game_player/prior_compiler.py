"""マクロ判断の応答を検証し、合格なら StrategicPrior を作る PriorCompiler と理由コード。

設計書: doc/design/issue-878-strategic-prior.md
応答の本文・reason の自由文は結果にも例外にも残しません。合わない応答は理由コードだけを返して捨てます。
LLM・ネットワーク・ファイルは使いません。呼び出し側（#879）が status を確かめた後の result を渡します。
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ai_game_player.candidate_category import SemanticCategory
from ai_game_player.knowledge_scope import IDENTIFIER_PATTERN
from ai_game_player.strategic_prior import (
    DEFAULT_PRIOR_TTL_MS,
    MAX_CATEGORIES,
    PRIOR_TTL_MAX_MS,
    PRIOR_TTL_MIN_MS,
    MacroBinding,
    StrategicPrior,
    _check_non_negative_int,
)

# 応答の項目名。この4つちょうどだけを受け付ける。
RESPONSE_KEYS = frozenset(
    {"preferred_categories", "avoid_categories", "goal_ref", "reason"}
)
# 応答の1カテゴリ文字列の文字数の上限。
CATEGORY_TEXT_MAX_LENGTH = 64
# reason の文字数の上限。検査の後に捨てる。
REASON_MAX_LENGTH = 500
# 応答の goal_ref の文字数の上限。MacroBinding.goal_ref と同じ128文字。
RESPONSE_GOAL_REF_MAX_LENGTH = 128


# {
#   "責務": {"PriorRejectionCode": "prior を作らなかった理由の固定コード。応答の本文は含まない。"},
#   "フィールド": {
#     "TERMINAL": "終了状態", "EPISODE_MISMATCH": "episode の世代が違う", "STATE_CLASS_MISMATCH": "場面が違う",
#     "GOAL_CHANGED": "提出後に目標が変わった", "TURN_MISMATCH": "手番IDが違う", "EXPIRED": "提出時からの有効時間が切れた",
#     "INVALID_SCHEMA": "応答の形が合わない", "TOO_MANY_CATEGORIES": "カテゴリが9件以上", "CONTRADICTION": "同じカテゴリが優先と回避の両方にある",
#     "EMPTY_PRIOR": "優先と回避が両方とも空", "GOAL_MISMATCH": "応答の goal_ref が要求と違う", "NO_APPLICABLE_CATEGORY": "候補に当たるカテゴリが無い"
#   }
# }
class PriorRejectionCode(Enum):
    TERMINAL = "terminal"
    EPISODE_MISMATCH = "episode_mismatch"
    STATE_CLASS_MISMATCH = "state_class_mismatch"
    GOAL_CHANGED = "goal_changed"
    TURN_MISMATCH = "turn_mismatch"
    EXPIRED = "expired"
    INVALID_SCHEMA = "invalid_schema"
    TOO_MANY_CATEGORIES = "too_many_categories"
    CONTRADICTION = "contradiction"
    EMPTY_PRIOR = "empty_prior"
    GOAL_MISMATCH = "goal_mismatch"
    NO_APPLICABLE_CATEGORY = "no_applicable_category"


# {
#   "責務": {"PriorAdoption": "応答を prior として採用したかの結果。呼び出し側の扱いを決める値。"},
#   "フィールド": {
#     "ADOPTED": "採用した", "REJECTED_BINDING": "結び付けが合わず破棄した", "REJECTED_EXPIRED": "期限切れで破棄した",
#     "REJECTED_INVALID": "形が合わず失敗した", "NOT_APPLICABLE": "応答が ok でないため検査しなかった"
#   }
# }
class PriorAdoption(Enum):
    ADOPTED = "adopted"
    REJECTED_BINDING = "rejected_binding"
    REJECTED_EXPIRED = "rejected_expired"
    REJECTED_INVALID = "rejected_invalid"
    NOT_APPLICABLE = "not_applicable"


# 理由コードごとの採用結果。#882 の macro_decision の記録と同じ値を使う。
_ADOPTION_BY_CODE: dict[PriorRejectionCode, PriorAdoption] = {
    PriorRejectionCode.TERMINAL: PriorAdoption.REJECTED_BINDING,
    PriorRejectionCode.EPISODE_MISMATCH: PriorAdoption.REJECTED_BINDING,
    PriorRejectionCode.STATE_CLASS_MISMATCH: PriorAdoption.REJECTED_BINDING,
    PriorRejectionCode.GOAL_CHANGED: PriorAdoption.REJECTED_BINDING,
    PriorRejectionCode.TURN_MISMATCH: PriorAdoption.REJECTED_BINDING,
    PriorRejectionCode.EXPIRED: PriorAdoption.REJECTED_EXPIRED,
    PriorRejectionCode.INVALID_SCHEMA: PriorAdoption.REJECTED_INVALID,
    PriorRejectionCode.TOO_MANY_CATEGORIES: PriorAdoption.REJECTED_INVALID,
    PriorRejectionCode.CONTRADICTION: PriorAdoption.REJECTED_INVALID,
    PriorRejectionCode.EMPTY_PRIOR: PriorAdoption.REJECTED_INVALID,
    PriorRejectionCode.GOAL_MISMATCH: PriorAdoption.REJECTED_INVALID,
    PriorRejectionCode.NO_APPLICABLE_CATEGORY: PriorAdoption.REJECTED_INVALID,
}


# {
#   "責務": {"PriorRejection": "採用しなかった1件の理由。応答の本文は持たない。"},
#   "フィールド": {"code": "理由コード"}
# }
@dataclass(frozen=True)
class PriorRejection:
    code: PriorRejectionCode

    # {
    #   "責務": "理由コードに対応する採用結果を返す。",
    #   "処理": ["対応表から採用結果を引く"],
    #   "引数": [],
    #   "戻り値": {"PriorAdoption": "破棄・失敗の種類"}
    # }
    @property
    def adoption(self) -> PriorAdoption:
        return _ADOPTION_BY_CODE[self.code]


# {
#   "責務": {"CompileResult": "検証の結果。prior か rejection のどちらか一方だけを持つ。"},
#   "フィールド": {"prior": "採用した StrategicPrior。不採用なら None", "rejection": "不採用の理由。採用なら None"}
# }
@dataclass(frozen=True)
class CompileResult:
    prior: StrategicPrior | None
    rejection: PriorRejection | None

    # {
    #   "責務": "prior と rejection がちょうど一方だけであることを検査する。",
    #   "処理": ["両方ある、または両方無い場合を拒否する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"ValueError": "prior と rejection のどちらも一方だけでない"}
    # }
    def __post_init__(self) -> None:
        if (self.prior is None) == (self.rejection is None):
            raise ValueError("exactly one of prior or rejection must be set")

    # {
    #   "責務": "結果の採用種別を返す。",
    #   "処理": ["prior があれば採用", "無ければ理由の採用結果を返す"],
    #   "引数": [],
    #   "戻り値": {"PriorAdoption": "採用種別"}
    # }
    @property
    def adoption(self) -> PriorAdoption:
        if self.prior is not None:
            return PriorAdoption.ADOPTED
        assert self.rejection is not None
        return self.rejection.adoption


# {
#   "責務": "prior の識別子を乱数で作る。",
#   "処理": ["接頭辞 macro. と16バイトの乱数の16進32桁を連結する"],
#   "引数": [],
#   "戻り値": {"str": "macro. で始まる32桁の16進の識別子"}
# }
def _new_prior_id() -> str:
    return "macro." + secrets.token_hex(16)


# {
#   "責務": "応答の形が、固定の4項目・型・文字数の規則に合うか検査する。",
#   "処理": ["object であることを確かめる", "項目の集合が4つちょうどか確かめる", "2つの配列が list で、各要素が短い str か確かめる", "goal_ref と reason の型と文字数を確かめる"],
#   "引数": {"result": "応答の result"},
#   "戻り値": {"bool": "形が合えば真"}
# }
def _schema_ok(result: Any) -> bool:
    if not isinstance(result, Mapping) or set(result) != RESPONSE_KEYS:
        return False
    for key in ("preferred_categories", "avoid_categories"):
        values = result[key]
        if not isinstance(values, list):
            return False
        for value in values:
            if not isinstance(value, str) or len(value) > CATEGORY_TEXT_MAX_LENGTH:
                return False
    goal_ref = result["goal_ref"]
    if not isinstance(goal_ref, str) or len(goal_ref) > RESPONSE_GOAL_REF_MAX_LENGTH:
        return False
    reason = result["reason"]
    return isinstance(reason, str) and len(reason) <= REASON_MAX_LENGTH


# {
#   "責務": "応答の文字列を、列挙に当たり候補にあるカテゴリだけに絞る。",
#   "処理": ["列挙に無い文字列を捨てる", "unknown を捨てる", "候補に無いカテゴリを捨てる", "同じカテゴリを1つにまとめ、順序を保つ"],
#   "引数": {"values": "応答の配列の文字列", "candidate_categories": "現在の許可候補の意味カテゴリ"},
#   "戻り値": {"tuple": "残ったカテゴリの列"}
# }
def _filter_categories(
    values: list[str], candidate_categories: frozenset[SemanticCategory]
) -> tuple[SemanticCategory, ...]:
    kept: list[SemanticCategory] = []
    for value in values:
        try:
            category = SemanticCategory(value)
        except ValueError:
            continue
        if category is SemanticCategory.UNKNOWN or category not in candidate_categories:
            continue
        if category not in kept:
            kept.append(category)
    return tuple(kept)


# {
#   "責務": "マクロ判断の応答を検証し、合格なら StrategicPrior を、不合格なら理由コードを返す。",
#   "処理": ["request_id を識別子として検査する", "結び付けを検査する（終了・世代・場面・目標・手番）", "期限を検査する", "形、件数、重なり、空、目標、候補の順に検査する", "合格した時だけ StrategicPrior を作る"],
#   "引数": {
#     "request_id": "現行の要求の識別子", "result": "応答の result（status が ok のもの）",
#     "requested": "提出時の MacroBinding", "current": "受理時の MacroBinding",
#     "submitted_at_ms": "提出時の単調時計（ミリ秒）", "now_ms": "受理時の単調時計（ミリ秒）",
#     "candidate_categories": "現在の許可候補が持つ意味カテゴリの集合", "terminal": "終了状態か"
#   },
#   "戻り値": {"CompileResult": "採用した prior、または不採用の理由コード"},
#   "エラー": {"ValueError": "request_id や結び付け、時刻が規則に反する（呼び出し側の誤り）"}
# }
class PriorCompiler:
    # {
    #   "責務": "有効時間と採番関数を設定して、検証器を作る。",
    #   "処理": ["有効時間の範囲を検査する", "採番関数を保持する"],
    #   "引数": {"ttl_ms": "有効時間（ミリ秒、1〜600000）", "id_factory": "prior_id の採番関数。省略時は乱数"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "有効時間が範囲外、または bool"}
    # }
    def __init__(
        self,
        ttl_ms: int = DEFAULT_PRIOR_TTL_MS,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        if isinstance(ttl_ms, bool) or not isinstance(ttl_ms, int):
            raise ValueError("ttl_ms must be an int")
        if not PRIOR_TTL_MIN_MS <= ttl_ms <= PRIOR_TTL_MAX_MS:
            raise ValueError("ttl_ms must be between 1 and 600000")
        self._ttl_ms = ttl_ms
        self._id_factory = id_factory or _new_prior_id

    # {
    #   "責務": "応答を、結び付け・期限・形・件数・重なり・空・目標・候補の順に検査し、合格なら prior を作る。",
    #   "処理": ["request_id と時刻を検査する", "終了と結び付けの4項目を検査する", "期限を検査する", "形を検査する", "件数・重なり・空を検査する", "goal_ref を検査する", "カテゴリを候補に絞る", "絞った結果が空なら不採用、残れば prior を作る"],
    #   "引数": {
    #     "request_id": "現行の要求の識別子", "result": "応答の result",
    #     "requested": "提出時の MacroBinding", "current": "受理時の MacroBinding",
    #     "submitted_at_ms": "提出時の単調時計", "now_ms": "受理時の単調時計",
    #     "candidate_categories": "許可候補の意味カテゴリ", "terminal": "終了状態か"
    #   },
    #   "戻り値": {"CompileResult": "採用結果"},
    #   "エラー": {"ValueError": "request_id、結び付け、時刻が規則に反する"}
    # }
    def compile(
        self,
        request_id: str,
        result: Any,
        requested: MacroBinding,
        current: MacroBinding,
        submitted_at_ms: int,
        now_ms: int,
        candidate_categories: Collection[SemanticCategory],
        terminal: bool,
    ) -> CompileResult:
        if (
            not isinstance(request_id, str)
            or IDENTIFIER_PATTERN.fullmatch(request_id) is None
        ):
            raise ValueError("request_id must be a lowercase identifier")
        if not isinstance(requested, MacroBinding) or not isinstance(
            current, MacroBinding
        ):
            raise ValueError("requested and current must be MacroBinding")
        _check_non_negative_int("submitted_at_ms", submitted_at_ms)
        _check_non_negative_int("now_ms", now_ms)

        # 結び付けの検査。終了状態を最初に見る。
        if terminal:
            return _reject(PriorRejectionCode.TERMINAL)
        if current.episode_generation != requested.episode_generation:
            return _reject(PriorRejectionCode.EPISODE_MISMATCH)
        if current.state_class != requested.state_class:
            return _reject(PriorRejectionCode.STATE_CLASS_MISMATCH)
        if current.goal_ref != requested.goal_ref:
            return _reject(PriorRejectionCode.GOAL_CHANGED)
        if current.turn_id != requested.turn_id:
            return _reject(PriorRejectionCode.TURN_MISMATCH)

        # 期限は提出時から数える。応答が遅いほど有効な時間は短くなる。
        if now_ms >= submitted_at_ms + self._ttl_ms:
            return _reject(PriorRejectionCode.EXPIRED)

        if not _schema_ok(result):
            return _reject(PriorRejectionCode.INVALID_SCHEMA)
        preferred_raw: list[str] = list(result["preferred_categories"])
        avoid_raw: list[str] = list(result["avoid_categories"])
        if len(preferred_raw) > MAX_CATEGORIES or len(avoid_raw) > MAX_CATEGORIES:
            return _reject(PriorRejectionCode.TOO_MANY_CATEGORIES)
        if set(preferred_raw) & set(avoid_raw):
            return _reject(PriorRejectionCode.CONTRADICTION)
        if not preferred_raw and not avoid_raw:
            return _reject(PriorRejectionCode.EMPTY_PRIOR)
        if result["goal_ref"] != requested.goal_ref:
            return _reject(PriorRejectionCode.GOAL_MISMATCH)

        # 残す値は候補の意味カテゴリだけ。reason の本文は使わずに捨てる。
        candidates = frozenset(candidate_categories)
        preferred = _filter_categories(preferred_raw, candidates)
        avoid = _filter_categories(avoid_raw, candidates)
        if not preferred and not avoid:
            return _reject(PriorRejectionCode.NO_APPLICABLE_CATEGORY)
        prior = StrategicPrior(
            prior_id=self._id_factory(),
            request_id=request_id,
            binding=requested,
            expires_at_ms=submitted_at_ms + self._ttl_ms,
            preferred_categories=preferred,
            avoid_categories=avoid,
            forbidden_categories=frozenset(),
        )
        return CompileResult(prior=prior, rejection=None)


# {
#   "責務": "理由コードから不採用の結果を作る。",
#   "処理": ["理由コードを PriorRejection に包む", "CompileResult を作る"],
#   "引数": {"code": "不採用の理由コード"},
#   "戻り値": {"CompileResult": "不採用の結果"}
# }
def _reject(code: PriorRejectionCode) -> CompileResult:
    return CompileResult(prior=None, rejection=PriorRejection(code))
