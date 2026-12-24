"""#684 の局所差分へ、host 登録の profile で分かる範囲の意味を固定規則で付ける。

モデル推定は行わない。分からない事は UNKNOWN と追加要求で残す（#711 の担当）。
設計書: doc/design/issue-645-semantic-change.md
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from math import isfinite
from types import MappingProxyType

from ai_game_player.change_snapshot import (
    ChangeSnapshot,
    CoverageRecord,
    ElementSnapshot,
    ObservationRef,
)
from ai_game_player.localized_change import (
    MAX_ELEMENTS,
    BatchStatus,
    ChangeKind,
    LocalizedChange,
    LocalizedChangeBatch,
)

# fixture 容量の上限（Delta件数、文字数、代替候補数）
MAX_DELTAS = 128
MAX_TEXT = 256
MAX_ALTERNATIVES = 4
# 組み込みで意味が分かる正規キー。category は価値判定ではない
_RESOURCE_KEYS = frozenset(
    {"hp", "health", "lives", "resource", "resources", "currency"}
)
_PROGRESS_KEYS = frozenset({"score", "progress", "level"})
# fallback が数値として読む唯一の書式（ASCII の数字だけ）
_NUMBER = re.compile(r"[-+]?[0-9]+(?:\.[0-9]+)?")
# 前後の観測参照で一致が必要な項目
_SAME_REF_FIELDS = (
    "session_id",
    "target_id",
    "source_id",
    "source_generation",
    "action_generation",
    "clock_id",
    "coordinate_space",
    "width",
    "height",
)


# {
#   "責務": {"ElementRole": "host が登録する要素の役割を示す"},
#   "フィールド": {"DIALOG": "対話画面", "MENU": "選択画面", "TEXT": "文章", "NUMERIC": "数値表示", "UNKNOWN": "不明"}
# }
class ElementRole(str, Enum):
    DIALOG = "dialog"
    MENU = "menu"
    TEXT = "text"
    NUMERIC = "numeric"
    UNKNOWN = "unknown"


# {
#   "責務": {"GoalDirection": "数値をどちらへ動かしたいかを示す"},
#   "フィールド": {"INCREASE": "増加が目標", "DECREASE": "減少が目標", "IGNORE": "価値を判定しない"}
# }
class GoalDirection(str, Enum):
    INCREASE = "INCREASE"
    DECREASE = "DECREASE"
    IGNORE = "IGNORE"


# {
#   "責務": {"Category": "差分の意味の分類を示す。価値の判定ではない"},
#   "フィールド": {"NUMERIC_RESOURCE": "資源の数値", "NUMERIC_PROGRESS": "進捗の数値", "TEXT": "文章", "UI_PRESENCE": "部品の出現と消失", "SCENE": "場面", "UNKNOWN": "不明"}
# }
class Category(str, Enum):
    NUMERIC_RESOURCE = "NUMERIC_RESOURCE"
    NUMERIC_PROGRESS = "NUMERIC_PROGRESS"
    TEXT = "TEXT"
    UI_PRESENCE = "UI_PRESENCE"
    SCENE = "SCENE"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"ValueJudgement": "目標の向きに照らした良し悪しを示す"},
#   "フィールド": {"PROGRESS": "目標の向き", "LOSS": "逆向き", "NEUTRAL": "差が無いか判定しない指定", "UNKNOWN": "判定できない"}
# }
class ValueJudgement(str, Enum):
    PROGRESS = "PROGRESS"
    LOSS = "LOSS"
    NEUTRAL = "NEUTRAL"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"SemanticProfile": "host が登録した意味の事実を読取専用で保持する"},
#   "フィールド": {"role_by_element": "要素refから役割", "semantic_key_aliases": "観測キーから正規キー（完全一致）", "units_by_key": "観測キーまたは正規キーから単位", "goal_direction_by_key": "正規キーから目標の向き"}
# }
@dataclass(frozen=True, slots=True)
class SemanticProfile:
    role_by_element: Mapping[str, ElementRole] = field(default_factory=dict)
    semantic_key_aliases: Mapping[str, str] = field(default_factory=dict)
    units_by_key: Mapping[str, str] = field(default_factory=dict)
    goal_direction_by_key: Mapping[str, GoalDirection] = field(default_factory=dict)

    # {
    #   "責務": {"__post_init__": "登録内容を検査し、読取専用の複製に置き換える"},
    #   "処理": ["キーと単位と別名が空でない256文字以内であること、役割と向きが列挙値であることを確かめて複製する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"型・長さ・列挙値の不正": "ValueError"}
    # }
    def __post_init__(self) -> None:
        checks = (
            ("role_by_element", _role),
            ("semantic_key_aliases", _name),
            ("units_by_key", _name),
            ("goal_direction_by_key", _direction),
        )
        for attribute, convert in checks:
            source = getattr(self, attribute)
            if not isinstance(source, Mapping):
                raise ValueError(f"{attribute} must be a mapping")
            copied = {_name(key): convert(value) for key, value in source.items()}
            object.__setattr__(self, attribute, MappingProxyType(copied))


# {
#   "責務": {"SemanticDelta": "意味を付けた差分1件を不変の値として保持する"},
#   "フィールド": {"category": "分類", "semantic_key": "正規キー", "before_value・after_value": "前後の数値か文字", "delta": "数値の差", "unit": "単位", "before_bbox・after_bbox": "前後の位置", "change_refs": "入力changesの位置", "identity_confidence": "対応の確信度", "interpretation_confidence": "解釈の確信度", "alternatives": "矛盾した候補（4件以内）", "value_judgement": "良し悪し", "reason": "理由"}
# }
@dataclass(frozen=True, slots=True)
class SemanticDelta:
    category: Category
    semantic_key: str | None
    before_value: int | float | str | None
    after_value: int | float | str | None
    delta: int | float | None
    unit: str | None
    before_bbox: tuple[int, int, int, int] | None
    after_bbox: tuple[int, int, int, int] | None
    change_refs: tuple[str, ...]
    identity_confidence: float
    interpretation_confidence: float
    alternatives: tuple[str, ...]
    value_judgement: ValueJudgement
    reason: str

    # {
    #   "責務": {"__post_init__": "代替候補の件数と文字数の上限を守らせる"},
    #   "処理": ["4件と256文字を超えれば拒否する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"上限超過": "ValueError"}
    # }
    def __post_init__(self) -> None:
        if len(self.alternatives) > MAX_ALTERNATIVES or any(
            len(item) > MAX_TEXT for item in self.alternatives
        ):
            raise ValueError("alternatives exceed capacity")


# {
#   "責務": {"ObservedField": "変化の無い可視要素1件を不変の値として保持する"},
#   "フィールド": {"before_ref・after_ref": "前後の要素ID", "semantic_key": "意味キー", "value": "読めた数値（無ければNone）", "text": "文字", "bbox": "位置"}
# }
@dataclass(frozen=True, slots=True)
class ObservedField:
    before_ref: str
    after_ref: str
    semantic_key: str | None
    value: int | float | None
    text: str | None
    bbox: tuple[int, int, int, int]


# {
#   "責務": {"UnresolvedRequest": "追加の推定が必要な事項を後段へ渡す"},
#   "フィールド": {"reason": "理由", "change_refs": "対象の差分（全体の事項は空）"}
# }
@dataclass(frozen=True, slots=True)
class UnresolvedRequest:
    reason: str
    change_refs: tuple[str, ...] = ()


# {
#   "責務": {"SemanticChangeBatch": "1回の解釈結果を不変の値として保持する"},
#   "フィールド": {"before_observation_ref・after_observation_ref": "前後の観測参照", "deltas": "意味付き差分", "observed_fields": "変化の無い可視要素", "before_coverage・after_coverage": "前後の観測範囲", "status": "全体の信頼度", "unresolved_requests": "追加の推定の要求"}
# }
@dataclass(frozen=True, slots=True)
class SemanticChangeBatch:
    before_observation_ref: ObservationRef
    after_observation_ref: ObservationRef
    deltas: tuple[SemanticDelta, ...]
    observed_fields: tuple[ObservedField, ...]
    before_coverage: tuple[CoverageRecord, ...]
    after_coverage: tuple[CoverageRecord, ...]
    status: BatchStatus
    unresolved_requests: tuple[UnresolvedRequest, ...]


# {
#   "責務": {"_Side": "差分の片側で解決した要素の事実を保持する"},
#   "フィールド": {"element": "要素（無い側はNone）", "key": "正規キー", "unit": "単位"}
# }
@dataclass(frozen=True, slots=True)
class _Side:
    element: ElementSnapshot | None
    key: str | None
    unit: str | None


# {
#   "責務": {"interpret": "局所差分に profile で分かる意味を付ける"},
#   "処理": ["観測参照を照合し、不一致なら空のUNKNOWNを返す", "同じ組の差分を1件にまとめて解釈し、上限で打ち切る", "変化の無い可視要素を記録し、要求とstatusを集約する"],
#   "引数": {"changes": "#684の差分一式", "before": "操作前のSnapshot", "after": "操作後のSnapshot", "profile": "host登録の意味。無ければNoneで全てUNKNOWN"},
#   "戻り値": {"SemanticChangeBatch": "意味付き差分"},
#   "エラー": {"引数の型が違う": "ValueError"}
# }
def interpret(
    changes: LocalizedChangeBatch,
    *,
    before: ChangeSnapshot,
    after: ChangeSnapshot,
    profile: SemanticProfile | None,
) -> SemanticChangeBatch:
    if not isinstance(changes, LocalizedChangeBatch):
        raise ValueError("changes must be LocalizedChangeBatch")
    if not isinstance(before, ChangeSnapshot) or not isinstance(after, ChangeSnapshot):
        raise ValueError("before and after must be ChangeSnapshot")
    if profile is not None and not isinstance(profile, SemanticProfile):
        raise ValueError("profile must be SemanticProfile or None")

    if not _refs_match(changes, before, after):
        return _result(
            before,
            after,
            (),
            (),
            BatchStatus.UNKNOWN,
            [UnresolvedRequest("ref_mismatch")],
        )

    untrusted = changes.status is BatchStatus.UNKNOWN
    olds, news = _by_ref(before), _by_ref(after)
    groups: dict[tuple, list[tuple[str, LocalizedChange]]] = {}
    for index, change in enumerate(changes.changes):
        pair = (change.before_ref, change.after_ref)
        groups.setdefault(pair, []).append((f"change:{index}", change))

    scenes = (before.ref.scene_id, after.ref.scene_id)
    unresolved: list[UnresolvedRequest] = []
    if profile is None:
        unresolved.append(UnresolvedRequest("profile_missing"))
    if untrusted:
        unresolved.append(UnresolvedRequest("input_unknown"))
    over_capacity = len(groups) > MAX_DELTAS or "capacity" in changes.reasons
    if over_capacity:
        unresolved.append(UnresolvedRequest("capacity"))

    deltas: list[SemanticDelta] = []
    for items in list(groups.values())[:MAX_DELTAS]:
        delta, reason = _interpret_group(items, olds, news, profile, untrusted, scenes)
        deltas.append(delta)
        if reason is not None:
            unresolved.append(UnresolvedRequest(reason, delta.change_refs))

    observed: tuple[ObservedField, ...] = ()
    if not (
        untrusted
        or over_capacity
        or len(before.elements) > MAX_ELEMENTS
        or len(after.elements) > MAX_ELEMENTS
        or any(c.kind is ChangeKind.SCENE_CHANGED for c in changes.changes)
    ):
        observed, conflicts = _observed(changes, before, after, profile)
        unresolved.extend(conflicts)

    if untrusted:
        status = BatchStatus.UNKNOWN
    elif unresolved or changes.status is BatchStatus.PARTIAL:
        status = BatchStatus.PARTIAL
    else:
        status = BatchStatus.COMPLETE
    return _result(before, after, tuple(deltas), observed, status, unresolved)


# {
#   "責務": {"_result": "観測参照と範囲を添えて結果を組み立てる"},
#   "処理": ["前後のSnapshotから参照とcoverageを写す"],
#   "引数": {"before": "操作前", "after": "操作後", "deltas": "差分", "observed": "変化の無い要素", "status": "信頼度", "unresolved": "要求"},
#   "戻り値": {"SemanticChangeBatch": "結果"}
# }
def _result(
    before: ChangeSnapshot,
    after: ChangeSnapshot,
    deltas: tuple[SemanticDelta, ...],
    observed: tuple[ObservedField, ...],
    status: BatchStatus,
    unresolved: list[UnresolvedRequest],
) -> SemanticChangeBatch:
    return SemanticChangeBatch(
        before.ref,
        after.ref,
        deltas,
        observed,
        before.coverage,
        after.coverage,
        status,
        tuple(unresolved),
    )


# {
#   "責務": {"_refs_match": "差分と前後のSnapshotが同じ観測の組かを照合する"},
#   "処理": ["batchの参照の一致と、前後の対象・source・世代・時計・座標系の一致を確かめる"],
#   "引数": {"changes": "差分", "before": "操作前", "after": "操作後"},
#   "戻り値": {"bool": "一致すればTrue"}
# }
def _refs_match(
    changes: LocalizedChangeBatch, before: ChangeSnapshot, after: ChangeSnapshot
) -> bool:
    return (
        changes.before_observation_ref == before.ref
        and changes.after_observation_ref == after.ref
        and all(
            getattr(before.ref, name) == getattr(after.ref, name)
            for name in _SAME_REF_FIELDS
        )
    )


# {
#   "責務": {"_by_ref": "要素をIDで引けるようにする"},
#   "処理": ["重複するIDはどれか分からないため除く"],
#   "引数": {"snapshot": "観測"},
#   "戻り値": {"dict": "IDから要素"}
# }
def _by_ref(snapshot: ChangeSnapshot) -> dict[str, ElementSnapshot]:
    found: dict[str, ElementSnapshot] = {}
    duplicated: set[str] = set()
    for element in snapshot.elements:
        if element.ref in found:
            duplicated.add(element.ref)
        found[element.ref] = element
    return {ref: item for ref, item in found.items() if ref not in duplicated}


# {
#   "責務": {"_side": "片側の要素の正規キーと単位を解決する"},
#   "処理": ["観測キーを別名の完全一致で正規化し、単位は観測キー、正規キーの順で引く。ラベル文字はキーにしない"],
#   "引数": {"element": "要素かNone", "profile": "登録内容かNone"},
#   "戻り値": {"_Side": "解決結果"}
# }
def _side(element: ElementSnapshot | None, profile: SemanticProfile | None) -> _Side:
    if element is None or element.semantic_key is None:
        return _Side(element, None, None)
    raw = element.semantic_key
    if profile is None:
        return _Side(element, raw, None)
    key = profile.semantic_key_aliases.get(raw, raw)
    return _Side(
        element, key, profile.units_by_key.get(raw, profile.units_by_key.get(key))
    )


# {
#   "責務": {"_role_of": "登録された要素の役割を返す"},
#   "処理": ["未登録や要素なしはUNKNOWNにする"],
#   "引数": {"element": "要素かNone", "profile": "登録内容"},
#   "戻り値": {"ElementRole": "役割"}
# }
def _role_of(element: ElementSnapshot | None, profile: SemanticProfile) -> ElementRole:
    if element is None:
        return ElementRole.UNKNOWN
    return profile.role_by_element.get(element.ref, ElementRole.UNKNOWN)


# {
#   "責務": {"_number": "要素の数値を読む"},
#   "処理": ["型付きのvalueを優先し、無ければ前後の空白を除いた全体が書式に一致する時だけ数値にする。小数はfloatで値が変わらない表記だけを読み、表記は修正しない"],
#   "引数": {"element": "要素かNone"},
#   "戻り値": {"int | float | None": "数値。読めなければNone"}
# }
def _number(element: ElementSnapshot | None) -> int | float | None:
    if element is None:
        return None
    if element.value is not None:
        return element.value
    text = (element.text or "").strip()
    if not _NUMBER.fullmatch(text):
        return None
    if "." not in text:
        return int(text)
    # floatに丸まると異なる表記が同じ値になり、差0と誤るため読まない
    number = float(text)
    if not isfinite(number) or Decimal(repr(number)) != Decimal(text):
        return None
    return number


# {
#   "責務": {"_interpret_group": "同じ組の差分を1件の意味付き差分にする"},
#   "処理": ["解釈できない条件を先に除き、場面、出現と消失、数値、文字、移動の順に判定する"],
#   "引数": {"items": "(参照, 差分)の列", "olds": "前の要素", "news": "後の要素", "profile": "登録内容", "untrusted": "入力全体が信頼できないか", "scenes": "前後の場面ID"},
#   "戻り値": {"tuple": "(差分, 追加要求の理由かNone)"}
# }
def _interpret_group(
    items: list[tuple[str, LocalizedChange]],
    olds: dict[str, ElementSnapshot],
    news: dict[str, ElementSnapshot],
    profile: SemanticProfile | None,
    untrusted: bool,
    scenes: tuple[str | None, str | None],
) -> tuple[SemanticDelta, str | None]:
    refs = tuple(ref for ref, _ in items)
    changes = [change for _, change in items]
    first = changes[0]
    kinds = {change.kind for change in changes}
    reasons = {change.reason for change in changes}
    old = _side(olds.get(first.before_ref), profile)
    new = _side(news.get(first.after_ref), profile)
    identity = min(change.confidence for change in changes)
    if untrusted or ChangeKind.UNKNOWN in kinds:
        identity = 0.0

    # {
    #   "責務": {"make": "この組の共通項目を埋めて差分を作る"},
    #   "処理": ["位置と参照と確信度を埋める。UNKNOWNの解釈の確信度は0にする"],
    #   "引数": {"category": "分類", "reason": "理由", "values": "前後の値", "fields": "個別の項目"},
    #   "戻り値": {"SemanticDelta": "差分"}
    # }
    def make(category, reason, values=(None, None), **fields) -> SemanticDelta:
        data = dict(
            semantic_key=new.key if new.element else old.key,
            delta=None,
            unit=None,
            alternatives=(),
            value_judgement=ValueJudgement.UNKNOWN,
        )
        data.update(fields)
        return SemanticDelta(
            category=category,
            before_value=values[0],
            after_value=values[1],
            before_bbox=first.before_bbox,
            after_bbox=first.after_bbox,
            change_refs=refs,
            identity_confidence=identity,
            interpretation_confidence=0.0 if category is Category.UNKNOWN else identity,
            reason=reason,
            **data,
        )

    # {
    #   "責務": {"held": "解釈を保留した差分と追加要求の理由を作る"},
    #   "処理": ["観測した値か文字をそのまま残してUNKNOWNにする"],
    #   "引数": {"reason": "理由", "fields": "個別の項目"},
    #   "戻り値": {"tuple": "(差分, 理由)"}
    # }
    def held(reason, **fields) -> tuple[SemanticDelta, str]:
        raw = (
            _raw(first.before_value, first.text_before),
            _raw(first.after_value, first.text_after),
        )
        return make(Category.UNKNOWN, reason, raw, **fields), reason

    if untrusted:
        return held("input_unknown")
    if ChangeKind.SCENE_CHANGED in kinds:
        if profile is None:
            return held("profile_missing")
        return make(Category.SCENE, "scene_changed", scenes), None
    if ChangeKind.UNKNOWN in kinds:
        return held("ambiguous_association")
    if (first.before_ref is not None and old.element is None) or (
        first.after_ref is not None and new.element is None
    ):
        return held("element_missing")
    if _too_long(old.key) or _too_long(new.key):
        return held("key_too_long", semantic_key=None)
    # value_unobserved だけは、別名解決後に両側の数値が揃えば下で比較できる
    if any(
        change.kind is ChangeKind.UNOBSERVABLE and change.reason != "value_unobserved"
        for change in changes
    ):
        return held("observation_unresolved")
    if profile is None:
        return held("profile_missing")

    if kinds & {ChangeKind.APPEARED, ChangeKind.DISAPPEARED}:
        appeared = ChangeKind.APPEARED in kinds
        role = _role_of((new if appeared else old).element, profile)
        if role is ElementRole.UNKNOWN:
            return held("role_unknown")
        if role in (ElementRole.DIALOG, ElementRole.MENU):
            reason = f"{role.value}_{'opened' if appeared else 'closed'}"
        else:
            reason = "appeared" if appeared else "disappeared"
        return make(Category.UI_PRESENCE, reason), None

    keyed = old.key is not None or new.key is not None
    numeric_role = ElementRole.NUMERIC in (
        _role_of(old.element, profile),
        _role_of(new.element, profile),
    )
    if keyed or numeric_role:
        if old.key != new.key:
            conflicts = tuple(k for k in (old.key, new.key) if k is not None)
            return held("key_conflict", semantic_key=None, alternatives=conflicts)
        if old.unit != new.unit:
            conflicts = tuple(u for u in (old.unit, new.unit) if u is not None)
            return held("unit_conflict", alternatives=conflicts)
        values = (_number(old.element), _number(new.element))
        if None not in values:
            return _numeric(make, held, old, values, profile)
        # 数値が無い文字だけの要素は、値を持つはずの時だけ未解決にする
        if (
            "value_unobserved" in reasons
            or numeric_role
            or old.key in _RESOURCE_KEYS | _PROGRESS_KEYS
            or old.unit is not None
            or old.key in profile.goal_direction_by_key
        ):
            return held("numeric_unparsed")

    if ChangeKind.TEXT_CHANGED in kinds:
        texts = (first.text_before, first.text_after)
        delta = make(Category.TEXT, "text_changed", texts)
        return delta, "meaning_unknown" if keyed else None
    if "value_unobserved" in reasons:
        return held("observation_unresolved")
    return make(Category.UNKNOWN, "moved_only"), None


# {
#   "責務": {"_numeric": "同じ対象と単位の有限な数値の差と良し悪しを出す"},
#   "処理": ["差が有限でなければ保留し、正規キーで分類し、目標の向きと差の符号で判定する"],
#   "引数": {"make": "差分を作る関数", "held": "保留を作る関数", "side": "解決済みの片側", "values": "前後の数値", "profile": "登録内容"},
#   "戻り値": {"tuple": "(差分, 追加要求の理由かNone)"}
# }
def _numeric(make, held, side: _Side, values: tuple, profile: SemanticProfile):
    try:
        difference = values[1] - values[0]
        finite = isfinite(difference)
    except OverflowError:
        finite = False
    if not finite:
        return held("numeric_overflow")
    # 整数と小数の演算の丸めで、異なる値が差0になる場合は断定しない
    if difference == 0 and values[0] != values[1]:
        return held("numeric_precision")

    key = side.key
    declared = side.unit is not None or key in profile.goal_direction_by_key
    request = None
    if key in _RESOURCE_KEYS:
        category = Category.NUMERIC_RESOURCE
    elif key in _PROGRESS_KEYS:
        category = Category.NUMERIC_PROGRESS
    else:
        category = Category.UNKNOWN
        request = None if declared else "meaning_unknown"

    goal = profile.goal_direction_by_key.get(key)
    if goal is GoalDirection.IGNORE or difference == 0:
        judgement = ValueJudgement.NEUTRAL
    elif goal is None:
        judgement = ValueJudgement.UNKNOWN
    elif (difference > 0) == (goal is GoalDirection.INCREASE):
        judgement = ValueJudgement.PROGRESS
    else:
        judgement = ValueJudgement.LOSS
    delta = make(
        category,
        "numeric_delta",
        values,
        delta=difference,
        unit=side.unit,
        value_judgement=judgement,
    )
    return delta, request


# {
#   "責務": {"_observed": "どの差分にも現れない可視要素を変化の無いフィールドとして記録する"},
#   "処理": ["後の未参照要素と内容が同じ前の未参照要素を探し、正規キーと単位も一致する1件がある時に記録する", "意味が食い違う組と長すぎるキーは記録せず追加要求にする。IDでは対応付けない"],
#   "引数": {"changes": "差分", "before": "操作前", "after": "操作後", "profile": "登録内容"},
#   "戻り値": {"tuple": "(変化の無いフィールド, 追加要求)"}
# }
def _observed(
    changes: LocalizedChangeBatch,
    before: ChangeSnapshot,
    after: ChangeSnapshot,
    profile: SemanticProfile | None,
) -> tuple[tuple[ObservedField, ...], list[UnresolvedRequest]]:
    used_old = {c.before_ref for c in changes.changes}
    used_new = {c.after_ref for c in changes.changes}
    unmatched: dict[tuple, list[ElementSnapshot]] = {}
    for element in before.elements:
        if element.ref not in used_old:
            unmatched.setdefault(_content(element), []).append(element)

    fields: list[ObservedField] = []
    reasons: list[str] = []
    for element in after.elements:
        if element.ref in used_new:
            continue
        candidates = unmatched.get(_content(element), [])
        if not candidates:
            continue
        new = _side(element, profile)
        olds = [_side(item, profile) for item in candidates]
        same = [o for o in olds if (o.key, o.unit) == (new.key, new.unit)]
        if _too_long(new.key) or any(_too_long(o.key) for o in olds):
            reasons.append("key_too_long")
        elif not same:
            keys_differ = all(o.key != new.key for o in olds)
            reasons.append("key_conflict" if keys_differ else "unit_conflict")
        elif len(same) == 1:
            old = same[0].element
            candidates.remove(old)
            fields.append(
                ObservedField(
                    old.ref,
                    element.ref,
                    new.key,
                    _observed_number(element, profile),
                    element.text,
                    element.bbox,
                )
            )
    return tuple(fields), [UnresolvedRequest(r) for r in dict.fromkeys(reasons)]


# {
#   "責務": {"_content": "変化の無い組を照合するための観測内容を作る"},
#   "処理": ["位置・種類・正規化した文字・数値を並べる"],
#   "引数": {"element": "要素"},
#   "戻り値": {"tuple": "比較できる値"}
# }
def _content(element: ElementSnapshot) -> tuple:
    return (
        element.bbox,
        element.kind,
        element.element_type,
        " ".join((element.text or "").casefold().split()),
        element.value,
    )


# {
#   "責務": {"_observed_number": "変化の無い要素の数値を差分と同じ条件で読む"},
#   "処理": ["型付きの数値は保持し、文字から読むのは意味キーかnumericのroleがある要素だけにする"],
#   "引数": {"element": "要素", "profile": "登録内容"},
#   "戻り値": {"int | float | None": "数値。読まない時はNone"}
# }
def _observed_number(
    element: ElementSnapshot, profile: SemanticProfile | None
) -> int | float | None:
    numeric_role = (
        profile is not None and _role_of(element, profile) is ElementRole.NUMERIC
    )
    if element.value is None and element.semantic_key is None and not numeric_role:
        return None
    return _number(element)


# {
#   "責務": {"_too_long": "観測キーが出力の文字数上限を超えるかを判定する"},
#   "処理": ["Noneは超えないとする"],
#   "引数": {"key": "意味キー"},
#   "戻り値": {"bool": "超えればTrue"}
# }
def _too_long(key: str | None) -> bool:
    return key is not None and len(key) > MAX_TEXT


# {
#   "責務": {"_raw": "保留する差分に残す観測値を選ぶ"},
#   "処理": ["数値があれば数値、無ければ文字を返す"],
#   "引数": {"value": "数値", "text": "文字"},
#   "戻り値": {"int | float | str | None": "観測値"}
# }
def _raw(value: int | float | None, text: str | None) -> int | float | str | None:
    return text if value is None else value


# {
#   "責務": {"_name": "登録するキーや単位を検査する"},
#   "処理": ["空でない256文字以内の文字列だけを通す"],
#   "引数": {"value": "検査する値"},
#   "戻り値": {"str": "検査済みの文字列"},
#   "エラー": {"不正": "ValueError"}
# }
def _name(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise ValueError("profile names must be 1 to 256 characters")
    return value


# {
#   "責務": {"_role": "役割の値を列挙へ変換する"},
#   "処理": ["列挙に無い値は拒否する"],
#   "引数": {"value": "役割"},
#   "戻り値": {"ElementRole": "役割"},
#   "エラー": {"不正": "ValueError"}
# }
def _role(value: object) -> ElementRole:
    return ElementRole(value)


# {
#   "責務": {"_direction": "目標の向きの値を列挙へ変換する"},
#   "処理": ["列挙に無い値は拒否する"],
#   "引数": {"value": "向き"},
#   "戻り値": {"GoalDirection": "向き"},
#   "エラー": {"不正": "ValueError"}
# }
def _direction(value: object) -> GoalDirection:
    return GoalDirection(value)
