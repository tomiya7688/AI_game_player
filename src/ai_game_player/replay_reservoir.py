"""固定容量のReplay Reservoirを、保存価値・下限・上限・bytesから決定論的に選ぶ（Issue #796）。

#793のRetentionValueVectorをversioned policyで投影し、同じdigestの群、強制条件、大きい成果物を先に分けたうえで、
class下限、残容量のgreedyの順に選ぶ。履歴全体は読まず、呼出元が渡した候補だけを扱う。
score・diversity・storage costは別の軸として並べ、unknownの候補は価値0にせず順位づけ専用のpriorで並べる。
"""

from __future__ import annotations

import hashlib
import math
from bisect import insort
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from ai_game_player.retention_value import (
    DEFAULT_RETENTION_VALUE_POLICY,
    HardProtection,
    RetentionCost,
    RetentionValueError,
    RetentionValuePolicy,
    RetentionValueVector,
    project_retention_value,
)

REPLAY_RESERVOIR_SCHEMA_VERSION = 1
REPLAY_CLASSES = (
    "failure_recovery",
    "disagreement",
    "regression",
    "rare_event",
    "ordinary_success",
    "unknown",
)
MAX_RESERVOIR_ITEMS = 100_000
MAX_ID_LENGTH = 256
MAX_BYTES_LIMIT = 10**15
DEFAULT_UNKNOWN_SCORE_PRIOR = 0.5
_FRACTION_EPSILON = 1e-9


# {
#   "責務": "Replay Reservoirの入力・policyが契約外であることを呼出元へ通知する",
#   "フィールド": "なし: RetentionValueErrorの理由文だけを持つ"
# }
class ReplayReservoirError(RetentionValueError):
    """Replay Reservoirの入力またはpolicyが契約外であることを示す。"""


# {
#   "責務": "空でない文字列で、長さの上限以下の識別子を検査する",
#   "処理": ["文字列であることと空白のみでないことを確認する", "長さが上限以下か確認する"],
#   "引数": {"name": "エラー文に出す項目名", "value": "検査する値"},
#   "戻り値": "検査済みの文字列"
# }
def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ID_LENGTH:
        raise ReplayReservoirError(
            f"{name} は空でない文字列で、{MAX_ID_LENGTH}文字以下である必要があります"
        )
    return value


# {
#   "責務": "0以上1以下の有限なfloatだけを受け付ける（割合・prior）",
#   "処理": ["boolと非数値を拒否する", "NaN・無限大・範囲外を拒否する"],
#   "引数": {"name": "エラー文に出す項目名", "value": "検査する値"},
#   "戻り値": "検査済みのfloat"
# }
def _unit(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReplayReservoirError(f"{name} は数値である必要があります")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ReplayReservoirError(f"{name} は0以上1以下の有限な値である必要があります")
    return number


# {
#   "責務": "件数・bytesの整数を、範囲つきで検査する",
#   "処理": ["boolと非整数を拒否する", "下限と上限の範囲を確認する"],
#   "引数": {"name": "エラー文に出す項目名", "value": "検査する値", "low": "下限", "high": "上限"},
#   "戻り値": "検査済みのint"
# }
def _count(name: str, value: object, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReplayReservoirError(f"{name} は整数である必要があります")
    if not low <= value <= high:
        raise ReplayReservoirError(f"{name} は{low}以上{high}以下である必要があります")
    return value


# {
#   "責務": "class名が固定表にあることを確認する",
#   "処理": ["文字列か確認する", "REPLAY_CLASSESに含まれるか確認する"],
#   "引数": {"value": "class名"},
#   "戻り値": "検査済みのclass名"
# }
def _class_name(value: object) -> str:
    if not isinstance(value, str) or value not in REPLAY_CLASSES:
        raise ReplayReservoirError(
            f"class_name は {list(REPLAY_CLASSES)} のいずれかである必要があります"
        )
    return value


# {
#   "責務": "class別の設定を、固定表の全classを持つ読み取り専用の辞書にそろえる",
#   "処理": ["辞書であることを確認する", "未知のclass名を拒否する", "未指定のclassは既定値で埋める", "各値を変換関数で検査する"],
#   "引数": {
#     "name": "エラー文に出す項目名",
#     "value": "class名をキーにした辞書",
#     "default": "未指定classの既定値",
#     "convert": "各値の検査関数"
#   },
#   "戻り値": "全classを持つ読み取り専用の辞書"
# }
def _class_map(
    name: str, value: object, default: Any, convert: Any
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ReplayReservoirError(f"{name} は辞書である必要があります")
    unknown = sorted(str(key) for key in value if key not in REPLAY_CLASSES)
    if unknown:
        raise ReplayReservoirError(f"{name} に未知のclassがあります: {unknown}")
    return MappingProxyType(
        {
            cls: convert(f"{name}[{cls}]", value[cls]) if cls in value else default
            for cls in REPLAY_CLASSES
        }
    )


# {
#   "責務": "Replay Reservoirの容量・割合・value policyの版・seedをまとめて固定する",
#   "フィールド": [
#     "max_items: 保持する件数の上限（1以上100000以下）",
#     "max_bytes: 保持するbytesの上限（1以上）",
#     "max_item_bytes: 1件のbytesの上限。超える成果物は予算対象から外して報告する",
#     "min_items_by_class: class別の下限件数（既定0）",
#     "max_fraction_by_class: class別の上限割合（既定1）。件数上限はfloor(割合×max_items)",
#     "max_fraction_by_game: game別の上限割合。件数上限はfloor(割合×max_items)",
#     "max_fraction_by_scene: scene別の上限割合。件数上限はfloor(割合×max_items)",
#     "unknown_score_prior: 価値がunknownの候補を並べる時の順位づけ専用の値（0〜1、既定0.5）。価値そのものではない",
#     "value_policy_ref: 投影に使うRetentionValuePolicyのversion",
#     "seed: 同点の決定的なtie-breakに使う文字列"
#   ]
# }
@dataclass(frozen=True)
class ReplayReservoirPolicy:
    max_items: int
    max_bytes: int
    max_item_bytes: int
    max_fraction_by_game: float
    max_fraction_by_scene: float
    value_policy_ref: str
    seed: str
    min_items_by_class: Mapping[str, int] = field(default_factory=dict)
    max_fraction_by_class: Mapping[str, float] = field(default_factory=dict)
    unknown_score_prior: float = DEFAULT_UNKNOWN_SCORE_PRIOR

    # {
    #   "責務": "各項目を検証し、class別の設定を読み取り専用に固定する",
    #   "処理": ["容量・割合・prior・version・seedを検査する", "class別の辞書を全classへそろえる", "下限が上限件数を超えないか、下限の合計がmax_itemsを超えないかを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        max_items = _count("max_items", self.max_items, 1, MAX_RESERVOIR_ITEMS)
        max_bytes = _count("max_bytes", self.max_bytes, 1, MAX_BYTES_LIMIT)
        max_item_bytes = _count("max_item_bytes", self.max_item_bytes, 1, max_bytes)
        mins = _class_map(
            "min_items_by_class",
            self.min_items_by_class,
            0,
            lambda name, value: _count(name, value, 0, max_items),
        )
        fractions = _class_map(
            "max_fraction_by_class", self.max_fraction_by_class, 1.0, _unit
        )
        object.__setattr__(self, "max_items", max_items)
        object.__setattr__(self, "max_bytes", max_bytes)
        object.__setattr__(self, "max_item_bytes", max_item_bytes)
        object.__setattr__(self, "min_items_by_class", mins)
        object.__setattr__(self, "max_fraction_by_class", fractions)
        object.__setattr__(
            self,
            "max_fraction_by_game",
            _unit("max_fraction_by_game", self.max_fraction_by_game),
        )
        object.__setattr__(
            self,
            "max_fraction_by_scene",
            _unit("max_fraction_by_scene", self.max_fraction_by_scene),
        )
        object.__setattr__(
            self,
            "unknown_score_prior",
            _unit("unknown_score_prior", self.unknown_score_prior),
        )
        object.__setattr__(
            self, "value_policy_ref", _text("value_policy_ref", self.value_policy_ref)
        )
        seed = _text("seed", self.seed)
        try:
            # 同点のtie-breakはUTF-8の文字列に対するsha256で作るため、変換できないseedは最初に拒否する。
            seed.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ReplayReservoirError(
                "seed は UTF-8 に変換できる必要があります"
            ) from exc
        object.__setattr__(self, "seed", seed)
        for cls in REPLAY_CLASSES:
            if mins[cls] > self.class_item_cap(cls):
                raise ReplayReservoirError(
                    f"{cls} の下限件数が、上限割合で決まる件数上限を超えています"
                )
        if sum(mins.values()) > max_items:
            raise ReplayReservoirError("下限件数の合計が max_items を超えています")

    # {
    #   "責務": "class別の上限件数を求める",
    #   "処理": ["上限割合×max_itemsを求め、誤差を吸収して下へ丸める"],
    #   "引数": {"class_name": "class名"},
    #   "戻り値": {"件数": "上限件数（0以上max_items以下）"}
    # }
    def class_item_cap(self, class_name: str) -> int:
        return _fraction_cap(self.max_fraction_by_class[class_name], self.max_items)

    # {
    #   "責務": "game別の上限件数を求める",
    #   "処理": ["上限割合×max_itemsを求め、誤差を吸収して下へ丸める"],
    #   "引数": {},
    #   "戻り値": {"件数": "上限件数（0以上max_items以下）"}
    # }
    def game_item_cap(self) -> int:
        return _fraction_cap(self.max_fraction_by_game, self.max_items)

    # {
    #   "責務": "scene別の上限件数を求める",
    #   "処理": ["上限割合×max_itemsを求め、誤差を吸収して下へ丸める"],
    #   "引数": {},
    #   "戻り値": {"件数": "上限件数（0以上max_items以下）"}
    # }
    def scene_item_cap(self) -> int:
        return _fraction_cap(self.max_fraction_by_scene, self.max_items)

    # {
    #   "責務": "policyをschema（config/replay_reservoir_policy_v1.schema.json）に合う辞書へ変換する",
    #   "処理": ["全classの下限と割合を並べる", "schema_versionを付ける"],
    #   "引数": {},
    #   "戻り値": {"辞書": "JSONへ出せる値のみを持つpolicyの表現"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REPLAY_RESERVOIR_SCHEMA_VERSION,
            "max_items": self.max_items,
            "max_bytes": self.max_bytes,
            "max_item_bytes": self.max_item_bytes,
            "min_items_by_class": dict(self.min_items_by_class),
            "max_fraction_by_class": dict(self.max_fraction_by_class),
            "max_fraction_by_game": self.max_fraction_by_game,
            "max_fraction_by_scene": self.max_fraction_by_scene,
            "unknown_score_prior": self.unknown_score_prior,
            "value_policy_ref": self.value_policy_ref,
            "seed": self.seed,
        }


# {
#   "責務": "割合と件数から上限件数を決める（誤差で1件減らないように吸収する）",
#   "処理": ["割合×件数に微小な誤差を足して下へ丸める"],
#   "引数": {"fraction": "0〜1の割合", "items": "max_items"},
#   "戻り値": {"件数": "0以上items以下の整数"}
# }
def _fraction_cap(fraction: float, items: int) -> int:
    return min(items, math.floor(fraction * items + _FRACTION_EPSILON))


# {
#   "責務": "Replay Reservoirに入れる1件の候補（Experience）を表す",
#   "フィールド": [
#     "stable_id: 候補の安定した識別子（決定的なtie-breakに使う）",
#     "digest: 同じ内容を表すdigest（同じ値の候補は重複として扱う）",
#     "class_name: 固定表のclass名",
#     "game_id: gameの識別子",
#     "scene_id: sceneの識別子",
#     "vector: #793のRetentionValueVector",
#     "cost: #793のRetentionCost（storage_cost_bytesを使う）",
#     "protection: #793のHardProtection。Noneは保護なし"
#   ]
# }
@dataclass(frozen=True)
class ReservoirCandidate:
    stable_id: str
    digest: str
    class_name: str
    game_id: str
    scene_id: str
    vector: RetentionValueVector
    cost: RetentionCost
    protection: HardProtection | None = None

    # {
    #   "責務": "候補の各項目の型と範囲を検証する",
    #   "処理": ["識別子・digest・game・sceneを空でない文字列として検査する", "class名を固定表で検査する", "vector・cost・protectionの型を確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        for name in ("stable_id", "digest", "game_id", "scene_id"):
            _text(name, getattr(self, name))
        _class_name(self.class_name)
        if not isinstance(self.vector, RetentionValueVector):
            raise ReplayReservoirError(
                "vector は RetentionValueVector である必要があります"
            )
        if not isinstance(self.cost, RetentionCost):
            raise ReplayReservoirError("cost は RetentionCost である必要があります")
        if self.protection is not None and not isinstance(
            self.protection, HardProtection
        ):
            raise ReplayReservoirError(
                "protection は HardProtection または None である必要があります"
            )


# {
#   "責務": "候補の投影結果と順位キーを、索引と参照版で同じ形に保つ",
#   "フィールド": [
#     "candidate: 元の候補",
#     "projection: #793の投影結果（forced_actionを含む）",
#     "score: 順位づけに使う値（既知はscore、unknownはprior）",
#     "score_source: scoreの出どころ（value または prior）",
#     "key: 決定的な順位キー（小さいほど先）"
#   ]
# }
@dataclass(frozen=True)
class _Entry:
    candidate: ReservoirCandidate
    projection: Any
    score: float
    score_source: str
    key: tuple[Any, ...]


# {
#   "責務": "候補1件の投影と順位キーを作る",
#   "処理": ["#793のproject_retention_valueで投影する", "scoreがunknownならpriorを使う", "score・diversity・bytes・seedの決定的なハッシュ・stable_idの順のキーを作る"],
#   "引数": {
#     "candidate": "候補",
#     "policy": "Replay Reservoirのpolicy",
#     "value_policy": "投影に使うRetentionValuePolicy"
#   },
#   "戻り値": {"entry": "投影と順位キーを持つ_Entry"}
# }
def _build_entry(
    candidate: ReservoirCandidate,
    policy: ReplayReservoirPolicy,
    value_policy: RetentionValuePolicy,
) -> _Entry:
    projection = project_retention_value(
        candidate.vector,
        value_policy,
        protection=candidate.protection,
        cost=candidate.cost,
    )
    if projection.score is None:
        score, source = policy.unknown_score_prior, "prior"
    else:
        score, source = projection.score, "value"
    diversity = candidate.vector.diversity_contribution
    if diversity is None:
        diversity_key: tuple[int, float] = (1, 0.0)
    else:
        diversity_key = (0, -diversity)
    tie = hashlib.sha256(
        f"{policy.seed}\x00{candidate.stable_id}".encode("utf-8")
    ).hexdigest()
    key = (
        -score,
        diversity_key[0],
        diversity_key[1],
        candidate.cost.storage_cost_bytes,
        tie,
        candidate.stable_id,
    )
    return _Entry(candidate, projection, score, source, key)


# {
#   "責務": "policyとvalue policyの版が一致することを確認する",
#   "処理": ["型を確認する", "value_policy_refとversionが一致するか確認する"],
#   "引数": {"policy": "Replay Reservoirのpolicy", "value_policy": "RetentionValuePolicy"},
#   "戻り値": []
# }
def _check_pair(policy: object, value_policy: object) -> None:
    if not isinstance(policy, ReplayReservoirPolicy):
        raise ReplayReservoirError(
            "policy は ReplayReservoirPolicy である必要があります"
        )
    if not isinstance(value_policy, RetentionValuePolicy):
        raise ReplayReservoirError(
            "value_policy は RetentionValuePolicy である必要があります"
        )
    if value_policy.version != policy.value_policy_ref:
        raise ReplayReservoirError(
            "value_policy の version が value_policy_ref と一致しません"
        )


# {
#   "責務": "候補の一覧から、stable_idが重複しない投影済みの索引を作る（参照版の入口）",
#   "処理": ["stable_idの重複を拒否する", "候補ごとに_Entryを作る"],
#   "引数": {"candidates": "候補の列", "policy": "policy", "value_policy": "value policy"},
#   "戻り値": {"entries": "stable_idから_Entryへの辞書"}
# }
def _entries_for(
    candidates: Iterable[ReservoirCandidate],
    policy: ReplayReservoirPolicy,
    value_policy: RetentionValuePolicy,
) -> dict[str, _Entry]:
    entries: dict[str, _Entry] = {}
    for candidate in candidates:
        if not isinstance(candidate, ReservoirCandidate):
            raise ReplayReservoirError("候補は ReservoirCandidate である必要があります")
        if candidate.stable_id in entries:
            raise ReplayReservoirError(
                f"stable_id が重複しています: {candidate.stable_id}"
            )
        entries[candidate.stable_id] = _build_entry(candidate, policy, value_policy)
    return entries


# {
#   "責務": "同じclass・game・sceneの件数と、bytesの合計を数える（偏りの報告用）",
#   "処理": ["候補ごとにclass・game・sceneの件数とbytesを足す", "名前順の辞書にそろえる"],
#   "引数": {"candidates": "数える候補の列"},
#   "戻り値": {"構成": "軸名→名前→{count, bytes}の辞書"}
# }
def _composition(
    candidates: Iterable[ReservoirCandidate],
) -> dict[str, dict[str, dict[str, int]]]:
    result: dict[str, dict[str, dict[str, int]]] = {
        "class": {},
        "game": {},
        "scene": {},
    }
    for candidate in candidates:
        axes = (
            ("class", candidate.class_name),
            ("game", candidate.game_id),
            ("scene", candidate.scene_id),
        )
        for axis, name in axes:
            bucket = result[axis].setdefault(name, {"count": 0, "bytes": 0})
            bucket["count"] += 1
            bucket["bytes"] += candidate.cost.storage_cost_bytes
    return {axis: dict(sorted(buckets.items())) for axis, buckets in result.items()}


# {
#   "責務": "選択の結果と、なぜそうなったかの報告をまとめて返す",
#   "フィールド": [
#     "selected_ids: 予算内で選んだ候補（選択順）",
#     "protected_ids: 強制保持の候補（予算の外、stable_idの昇順）",
#     "decisions: (stable_id, action, reason)の列（stable_idの昇順）",
#     "report: 偏り・bytes・除外理由の報告"
#   ]
# }
@dataclass(frozen=True)
class ReservoirResult:
    selected_ids: tuple[str, ...]
    protected_ids: tuple[str, ...]
    decisions: tuple[tuple[str, str, str], ...]
    report: ReservoirReport


# {
#   "責務": "選択結果の偏り・bytes・除外理由を報告する",
#   "フィールド": [
#     "value_policy_ref・max_items・max_bytes: 使った条件",
#     "reservoir_bytes・protected_bytes: 予算内・強制保持のbytes",
#     "before・after: class・game・sceneごとの件数とbytes（入力全体と保持後）",
#     "reason_counts: 行動理由ごとの件数",
#     "floor_shortfall: class下限を満たせなかった件数",
#     "prior_selected: priorで順位づけされて選ばれた件数"
#   ]
# }
@dataclass(frozen=True)
class ReservoirReport:
    value_policy_ref: str
    max_items: int
    max_bytes: int
    reservoir_bytes: int
    protected_bytes: int
    before: Mapping[str, Mapping[str, Mapping[str, int]]]
    after: Mapping[str, Mapping[str, Mapping[str, int]]]
    reason_counts: Mapping[str, int]
    floor_shortfall: Mapping[str, int]
    prior_selected: int

    # {
    #   "責務": "報告を辞書へ変換する（JSONへ出せる値だけ）",
    #   "処理": ["各フィールドを辞書にする"],
    #   "引数": {},
    #   "戻り値": {"辞書": "報告の表現"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "value_policy_ref": self.value_policy_ref,
            "max_items": self.max_items,
            "max_bytes": self.max_bytes,
            "reservoir_bytes": self.reservoir_bytes,
            "protected_bytes": self.protected_bytes,
            "before": {axis: dict(names) for axis, names in self.before.items()},
            "after": {axis: dict(names) for axis, names in self.after.items()},
            "reason_counts": dict(self.reason_counts),
            "floor_shortfall": dict(self.floor_shortfall),
            "prior_selected": self.prior_selected,
        }


# {
#   "責務": "予算内の選択中に、件数・bytes・class/game/sceneの上限を管理する",
#   "フィールド": [
#     "chosen: 選んだ(_Entry, 理由)の列",
#     "chosen_ids: 選んだstable_idの集合",
#     "used_bytes: 予算内で使ったbytes",
#     "class_count・game_count・scene_count: 選んだ件数"
#   ]
# }
class _Ledger:
    # {
    #   "責務": "選択の台帳を、policyの上限と結びつけて作る",
    #   "処理": ["空の台帳を作る"],
    #   "引数": {"policy": "Replay Reservoirのpolicy"},
    #   "戻り値": []
    # }
    def __init__(self, policy: ReplayReservoirPolicy) -> None:
        self._policy = policy
        self.chosen: list[tuple[_Entry, str]] = []
        self.chosen_ids: set[str] = set()
        self.used_bytes = 0
        self._class_count: Counter[str] = Counter()
        self._game_count: Counter[str] = Counter()
        self._scene_count: Counter[str] = Counter()

    # {
    #   "責務": "候補を入れると予算と上限を越えないかを確かめる",
    #   "処理": ["件数・bytesの上限を確認する", "class・game・sceneの上限を確認する"],
    #   "引数": {"entry": "入れたい候補"},
    #   "戻り値": {"可否": "入れられるならtrue"}
    # }
    def fits(self, entry: _Entry) -> bool:
        candidate = entry.candidate
        policy = self._policy
        return (
            len(self.chosen) < policy.max_items
            and self.used_bytes + candidate.cost.storage_cost_bytes <= policy.max_bytes
            and self._class_count[candidate.class_name]
            < policy.class_item_cap(candidate.class_name)
            and self._game_count[candidate.game_id] < policy.game_item_cap()
            and self._scene_count[candidate.scene_id] < policy.scene_item_cap()
        )

    # {
    #   "責務": "候補を選択に加え、台帳の数を更新する",
    #   "処理": ["選択一覧と集合に入れる", "bytesとclass・game・sceneの件数を足す"],
    #   "引数": {"entry": "選ぶ候補", "reason": "floor または greedy"},
    #   "戻り値": []
    # }
    def take(self, entry: _Entry, reason: str) -> None:
        candidate = entry.candidate
        self.chosen.append((entry, reason))
        self.chosen_ids.add(candidate.stable_id)
        self.used_bytes += candidate.cost.storage_cost_bytes
        self._class_count[candidate.class_name] += 1
        self._game_count[candidate.game_id] += 1
        self._scene_count[candidate.scene_id] += 1


# {
#   "責務": "予算内の候補を、class下限、残容量の順に選ぶ",
#   "処理": ["REPLAY_CLASSESの順に、各classの下限件数まで順位の高い候補を入れる", "足りない分をshortfallとして記録する", "残りを順位の高い順にgreedyで入れる（入らないものは飛ばす）"],
#   "引数": {"ranked": "順位の高い順の、予算対象の_Entryの列", "policy": "Replay Reservoirのpolicy"},
#   "戻り値": {"選択": "(選んだ台帳, class別の下限の不足件数)"}
# }
def _choose(
    ranked: Sequence[_Entry], policy: ReplayReservoirPolicy
) -> tuple[_Ledger, dict[str, int]]:
    ledger = _Ledger(policy)
    shortfall: dict[str, int] = {}
    for cls in REPLAY_CLASSES:
        need = policy.min_items_by_class[cls]
        got = 0
        for entry in ranked:
            if got >= need:
                break
            if (
                entry.candidate.class_name == cls
                and entry.candidate.stable_id not in ledger.chosen_ids
                and ledger.fits(entry)
            ):
                ledger.take(entry, "floor")
                got += 1
        if got < need:
            shortfall[cls] = need - got
    for entry in ranked:
        if entry.candidate.stable_id not in ledger.chosen_ids and ledger.fits(entry):
            ledger.take(entry, "greedy")
    return ledger, shortfall


# {
#   "責務": "投影済みの候補と順位から、強制条件・重複・大きい成果物を先に外し、残りを選ぶ",
#   "処理": ["同じdigestの群を作り、削除の強制がある群は群ごと除外する", "保持の強制は予算の外に置き、同じ群の他の候補は重複として除外する", "大きい成果物を予算対象から外す", "残りを順位の順に_chooseで選ぶ", "各候補の理由と報告を作る"],
#   "引数": {
#     "entries": "stable_idから_Entryへの辞書",
#     "order": "順位キーの昇順の列",
#     "policy": "Replay Reservoirのpolicy"
#   },
#   "戻り値": {"結果": "ReservoirResult"}
# }
def _select(
    entries: Mapping[str, _Entry],
    order: Sequence[tuple[Any, ...]],
    policy: ReplayReservoirPolicy,
) -> ReservoirResult:
    decisions: dict[str, tuple[str, str]] = {}
    groups: dict[str, list[_Entry]] = defaultdict(list)
    for entry in entries.values():
        groups[entry.candidate.digest].append(entry)
    for members in groups.values():
        members.sort(key=lambda item: item.candidate.stable_id)
        if any(m.projection.forced_action == "delete" for m in members):
            keep_ids = [
                m.candidate.stable_id
                for m in members
                if m.projection.forced_action == "keep"
            ]
            if keep_ids:
                # 保持と削除の強制が同じ内容に同時に立つ時は、どちらも覆さず拒否する（#793と同じ扱い）。
                delete_ids = [
                    m.candidate.stable_id
                    for m in members
                    if m.projection.forced_action == "delete"
                ]
                raise ReplayReservoirError(
                    f"同じdigestに保持と削除の強制が同時にあります: digest={members[0].candidate.digest}"
                    f" keep={keep_ids} delete={delete_ids}"
                )
            for m in members:
                reason = (
                    "forced_delete"
                    if m.projection.forced_action == "delete"
                    else "digest_group_delete"
                )
                decisions[m.candidate.stable_id] = ("excluded", reason)
            continue
        keeps = [m for m in members if m.projection.forced_action == "keep"]
        if keeps:
            for m in members:
                if m.projection.forced_action == "keep":
                    decisions[m.candidate.stable_id] = ("protected", "protected_kept")
                else:
                    decisions[m.candidate.stable_id] = ("excluded", "duplicate_digest")
        else:
            for m in members[1:]:
                decisions[m.candidate.stable_id] = ("excluded", "duplicate_digest")

    eligible: list[_Entry] = []
    for key in order:
        stable_id = key[-1]
        if stable_id in decisions:
            continue
        entry = entries[stable_id]
        if entry.candidate.cost.storage_cost_bytes > policy.max_item_bytes:
            decisions[stable_id] = ("excluded", "oversized")
        else:
            eligible.append(entry)

    ledger, shortfall = _choose(eligible, policy)
    for entry, reason in ledger.chosen:
        decisions[entry.candidate.stable_id] = ("selected", reason)
    for entry in eligible:
        if entry.candidate.stable_id not in ledger.chosen_ids:
            decisions[entry.candidate.stable_id] = ("dropped", "not_selected")

    selected_ids = tuple(entry.candidate.stable_id for entry, _ in ledger.chosen)
    protected = sorted(
        (
            e
            for e in entries.values()
            if decisions[e.candidate.stable_id][0] == "protected"
        ),
        key=lambda item: item.candidate.stable_id,
    )
    protected_ids = tuple(e.candidate.stable_id for e in protected)
    retained = [entry.candidate for entry, _ in ledger.chosen] + [
        e.candidate for e in protected
    ]
    report = ReservoirReport(
        value_policy_ref=policy.value_policy_ref,
        max_items=policy.max_items,
        max_bytes=policy.max_bytes,
        reservoir_bytes=ledger.used_bytes,
        protected_bytes=sum(e.candidate.cost.storage_cost_bytes for e in protected),
        before=_composition(e.candidate for e in entries.values()),
        after=_composition(retained),
        reason_counts=dict(
            sorted(Counter(reason for _, reason in decisions.values()).items())
        ),
        floor_shortfall=dict(sorted(shortfall.items())),
        prior_selected=sum(
            1 for entry, _ in ledger.chosen if entry.score_source == "prior"
        ),
    )
    rows = tuple(
        (stable_id, action, reason)
        for stable_id, (action, reason) in sorted(decisions.items())
    )
    return ReservoirResult(selected_ids, protected_ids, rows, report)


# {
#   "責務": "候補全体から固定容量のReplay集合を、全件を毎回sortして選ぶ（参照実装）",
#   "処理": ["候補を投影し、stable_idの重複を拒否する", "全候補の順位キーを毎回sortする", "_selectで選ぶ"],
#   "引数": {
#     "candidates": "候補の列",
#     "policy": "Replay Reservoirのpolicy",
#     "value_policy": "投影に使うRetentionValuePolicy（version は policy.value_policy_ref と一致が必要）"
#   },
#   "戻り値": {"結果": "ReservoirResult"}
# }
def select_replay_reservoir(
    candidates: Iterable[ReservoirCandidate],
    policy: ReplayReservoirPolicy,
    value_policy: RetentionValuePolicy = DEFAULT_RETENTION_VALUE_POLICY,
) -> ReservoirResult:
    _check_pair(policy, value_policy)
    entries = _entries_for(candidates, policy, value_policy)
    order = sorted(entry.key for entry in entries.values())
    return _select(entries, order, policy)


# {
#   "責務": "候補を1件ずつ加え、順位を保った索引から選択できるようにする（増分版）",
#   "フィールド": [
#     "_policy: Replay Reservoirのpolicy",
#     "_value_policy: 投影に使うvalue policy",
#     "_entries: stable_idから_Entryへの辞書",
#     "_order: 順位キーを二分挿入で保つ昇順の列",
#     "_actions: digestから、その群に入っている強制action（keep・delete）の集合への辞書"
#   ]
# }
class ReplayReservoirIndex:
    # {
    #   "責務": "空の索引を、policyとvalue policyの組で作る",
    #   "処理": ["版の組を検査する", "空の辞書と列を作る"],
    #   "引数": {"policy": "Replay Reservoirのpolicy", "value_policy": "RetentionValuePolicy"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        policy: ReplayReservoirPolicy,
        value_policy: RetentionValuePolicy = DEFAULT_RETENTION_VALUE_POLICY,
    ) -> None:
        _check_pair(policy, value_policy)
        self._policy = policy
        self._value_policy = value_policy
        self._entries: dict[str, _Entry] = {}
        self._order: list[tuple[Any, ...]] = []
        self._actions: dict[str, set[str]] = {}

    # {
    #   "責務": "候補を1件加え、順位の位置へ二分挿入する（全件sortしない）。同じdigestに保持と削除の強制が同時に立つ候補は索引に入れない",
    #   "処理": ["stable_idの重複を拒否する", "投影して順位キーを作る", "同じdigestの群に保持と削除の強制が同時に立つなら拒否する", "順位の列へ二分挿入し、群の強制actionを記録する"],
    #   "引数": {"candidate": "加える候補"},
    #   "戻り値": []
    # }
    def add(self, candidate: ReservoirCandidate) -> None:
        if not isinstance(candidate, ReservoirCandidate):
            raise ReplayReservoirError("候補は ReservoirCandidate である必要があります")
        if candidate.stable_id in self._entries:
            raise ReplayReservoirError(
                f"stable_id が重複しています: {candidate.stable_id}"
            )
        entry = _build_entry(candidate, self._policy, self._value_policy)
        action = entry.projection.forced_action
        group = self._actions.get(candidate.digest, set())
        # 衝突する候補は索引に入れず拒否する。拒否後も索引の状態は変わらない（_selectの拒否と同じ扱い）。
        if action in ("keep", "delete") and {"keep", "delete"} <= (group | {action}):
            raise ReplayReservoirError(
                f"同じdigestに保持と削除の強制が同時にあるため追加できません: digest={candidate.digest} stable_id={candidate.stable_id}"
            )
        self._entries[candidate.stable_id] = entry
        insort(self._order, entry.key)
        if action in ("keep", "delete"):
            self._actions.setdefault(candidate.digest, set()).add(action)

    # {
    #   "責務": "policyとvalue policyを替えて、保存済みの候補から索引を作り直す。失敗時は元の索引を残す",
    #   "処理": ["版の組を検査する（value_policy_refとvalue_policy.versionが一致しない時は拒否）", "一時的な索引を作り、全候補を新しいpolicyで投影し直して加える", "成功した時だけpolicyと索引をまとめて置き換える"],
    #   "引数": {"policy": "新しいpolicy（value_policy_refがvalue_policy.versionと一致している必要がある）", "value_policy": "新しいvalue policy"},
    #   "戻り値": []
    # }
    def rebuild(
        self, policy: ReplayReservoirPolicy, value_policy: RetentionValuePolicy
    ) -> None:
        _check_pair(policy, value_policy)
        staged = ReplayReservoirIndex(policy, value_policy)
        for entry in self._entries.values():
            staged.add(entry.candidate)
        self._policy = staged._policy
        self._value_policy = staged._value_policy
        self._entries = staged._entries
        self._order = staged._order
        self._actions = staged._actions

    # {
    #   "責務": "保持している順位から、現在の固定容量の集合を選ぶ",
    #   "処理": ["順位の列を使って_selectで選ぶ（sortしない）"],
    #   "引数": {},
    #   "戻り値": {"結果": "ReservoirResult"}
    # }
    def select(self) -> ReservoirResult:
        return _select(self._entries, self._order, self._policy)

    # {
    #   "責務": "索引に入っている候補の件数を返す",
    #   "処理": ["辞書の件数を返す"],
    #   "引数": {},
    #   "戻り値": {"件数": "候補の件数"}
    # }
    def __len__(self) -> int:
        return len(self._entries)
