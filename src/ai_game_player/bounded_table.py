"""有界の型付きTableに対する検索・集計・期待値・有限遷移DPを行う純粋な計算。

外部入力を式・SQL・ファイル読込として解釈せず、副作用を持たない。
数値は Fraction で正確に計算し、float は拒否する。設計は doc/design/issue-776-tables.md を参照する。
"""

from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping, Sequence

ORIGIN_OBSERVED = "OBSERVED"
ORIGIN_HYPOTHETICAL = "HYPOTHETICAL"
_ORIGINS = frozenset({ORIGIN_OBSERVED, ORIGIN_HYPOTHETICAL})
_KINDS = frozenset({"int", "fraction", "text", "bool"})
_AGGREGATES = frozenset({"SUM", "MEAN", "COUNT", "MIN", "MAX"})
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


# {
#   "責務": "有界Table計算の拒否理由を、機械可読なcodeつきで呼出し元へ伝える",
#   "フィールド": {
#     "code": "INVALID（入力不正）/ CAPACITY（上限超過）/ STALE（世代不一致）のいずれか"
#   }
# }
class TableError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        # {
        #   責務: [TableError.__init__: codeとメッセージを保持する]
        #   処理: [メッセージへcodeを前置して例外文字列を作る]
        #   引数: [code: 拒否の種別, message: 日本語の説明] 戻り値: [なし] エラー: [なし]
        # }
        super().__init__(f"{code}: {message}")
        self.code = code


# {
#   "責務": "表・集計・DP・計算回数の上限を保持し、計算の有界性を宣言する",
#   "フィールド": {
#     "max_rows": "行数",
#     "max_columns": "列数",
#     "max_cells": "セル数",
#     "max_row_bytes": "1行の文字列バイト数",
#     "max_group_keys": "集計キー数",
#     "max_horizon": "DPの段数",
#     "max_operations": "1回の計算の反復上限"
#   }
# }
@dataclass(frozen=True, slots=True)
class TableLimits:
    max_rows: int = 16384
    max_columns: int = 32
    max_cells: int = 262144
    max_row_bytes: int = 8192
    max_group_keys: int = 4096
    max_horizon: int = 16
    max_operations: int = 2_000_000

    def __post_init__(self) -> None:
        # {
        #   責務: [__post_init__: 上限が全て正の整数であることを確かめる]
        #   処理: [各上限の型と値を検査し、違反ならINVALIDで拒否する]
        #   引数: [self: 構築中の上限] 戻り値: [なし] エラー: [TableError: 上限が不正]
        # }
        for name in (
            "max_rows",
            "max_columns",
            "max_cells",
            "max_row_bytes",
            "max_group_keys",
            "max_horizon",
            "max_operations",
        ):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise TableError("INVALID", f"{name} は正の整数である必要があります")


DEFAULT_TABLE_LIMITS = TableLimits()


# {
#   "責務": "列の名前・型・欠損の可否を宣言する",
#   "フィールド": {
#     "name": "識別子（英字かアンダースコアで始まる64字以内）",
#     "kind": "int/fraction/text/bool",
#     "missing_allowed": "欠損（None）を許すか"
#   }
# }
@dataclass(frozen=True, slots=True)
class Column:
    name: str
    kind: str
    missing_allowed: bool = False

    def __post_init__(self) -> None:
        # {
        #   責務: [__post_init__: 列定義の名前・型・フラグを検査する]
        #   処理: [名前の書式、kindの許可値、missing_allowedの型を確かめる]
        #   引数: [self: 構築中の列定義] 戻り値: [なし] エラー: [TableError: 列定義が不正]
        # }
        if not isinstance(self.name, str) or not _NAME.match(self.name):
            raise TableError("INVALID", f"列名が不正です: {self.name!r}")
        if self.kind not in _KINDS:
            raise TableError("INVALID", f"列の型が不正です: {self.kind!r}")
        if type(self.missing_allowed) is not bool:
            raise TableError("INVALID", "missing_allowed は bool である必要があります")


# {
#   "責務": "列の型へ1つの値を照らし、正規化した値を返す",
#   "処理": [
#     "Noneは列が許す時だけ通す",
#     "int列はint、fraction列はintとFractionを厳密に受ける",
#     "float・bool混入・型違い・UTF-8にできない文字列は拒否する"
#   ],
#   "引数": {
#     "column": "照合する列",
#     "value": "入力の値"
#   },
#   "戻り値": "正規化した値（int、Fraction、str、bool、None）",
#   "エラー": "TableError: 型違い・欠損不可・UTF-8不正"
# }
def _normalize_value(column: Column, value: object) -> object:
    if value is None:
        if column.missing_allowed:
            return None
        raise TableError("INVALID", f"列 {column.name} は欠損を許しません")
    if column.kind == "bool" and isinstance(value, bool):
        return value
    if column.kind == "int" and type(value) is int:
        return value
    if column.kind == "fraction":
        if isinstance(value, Fraction):
            return value
        if type(value) is int:
            return Fraction(value)
    if column.kind == "text" and isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise TableError(
                "INVALID", f"列 {column.name} の文字列がUTF-8にできません"
            ) from exc
        return value
    raise TableError(
        "INVALID", f"列 {column.name} の型 {column.kind} と値の型が一致しません"
    )


# {
#   "責務": "1セルを型の印つきの安定した表現へ変換する",
#   "処理": [
#     "None・bool・int・Fraction・strを型名と値の組にする",
#     "同じ数値でも型が違えば別表現にする"
#   ],
#   "引数": {
#     "value": "正規化済みのセル値"
#   },
#   "戻り値": "型の印と文字列値のリスト"
# }
def _canonical_cell(value: object) -> list[str]:
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", "true" if value else "false"]
    if isinstance(value, int):
        return ["int", str(value)]
    if isinstance(value, Fraction):
        return ["fraction", f"{value.numerator}/{value.denominator}"]
    return ["text", str(value)]


# {
#   "責務": "1時点の有界な型付きTableを不変に保持し、内容hashで同一性を示す",
#   "フィールド": {
#     "table_id": "識別子",
#     "columns": "列定義の並び",
#     "rows": "正規化済みの行（不変のtuple）",
#     "origin": "OBSERVED（実観測）またはHYPOTHETICAL（推定）",
#     "epoch": "世代（古い結果の流用防止）",
#     "limits": "適用する上限",
#     "content_hash": "列・行・出所・世代のSHA-256（自動計算）"
#   }
# }
@dataclass(frozen=True, slots=True)
class TableSnapshot:
    table_id: str
    columns: tuple[Column, ...]
    rows: tuple[tuple[object, ...], ...]
    origin: str = ORIGIN_OBSERVED
    epoch: int = 0
    limits: TableLimits = field(default_factory=TableLimits)
    content_hash: str = field(default="", init=False, compare=False)

    def __post_init__(self) -> None:
        # {
        #   責務: [__post_init__: Tableの全体を検証し、正規化した行とhashを確定する]
        #   処理: [識別子・出所・世代を検査し、列数・行数・セル数・1行のバイト数の上限を確かめ、
        #     全セルを列の型へ照らして正規化し、列・行・出所・世代からSHA-256を作る]
        #   引数: [self: 構築中のTable] 戻り値: [なし]
        #   エラー: [TableError: 入力不正（INVALID）または上限超過（CAPACITY）]
        # }
        if not isinstance(self.table_id, str) or not _NAME.match(self.table_id):
            raise TableError("INVALID", f"table_id が不正です: {self.table_id!r}")
        if self.origin not in _ORIGINS:
            raise TableError("INVALID", f"origin が不正です: {self.origin!r}")
        if type(self.epoch) is not int or self.epoch < 0:
            raise TableError("INVALID", "epoch は0以上の整数である必要があります")
        if not isinstance(self.limits, TableLimits):
            raise TableError("INVALID", "limits は TableLimits である必要があります")
        columns = tuple(self.columns)
        if not columns or len(columns) > self.limits.max_columns:
            raise TableError("CAPACITY", "列数が上限の範囲外です")
        if len({column.name for column in columns}) != len(columns):
            raise TableError("INVALID", "列名が重複しています")
        rows = tuple(tuple(row) for row in self.rows)
        if len(rows) > self.limits.max_rows:
            raise TableError("CAPACITY", "行数が上限を超えました")
        if len(rows) * len(columns) > self.limits.max_cells:
            raise TableError("CAPACITY", "セル数が上限を超えました")
        normalized: list[tuple[object, ...]] = []
        for row in rows:
            if len(row) != len(columns):
                raise TableError("INVALID", "行の要素数が列数と一致しません")
            values = tuple(
                _normalize_value(column, value) for column, value in zip(columns, row)
            )
            row_bytes = sum(
                len(v.encode("utf-8")) for v in values if isinstance(v, str)
            )
            if row_bytes > self.limits.max_row_bytes:
                raise TableError("CAPACITY", "1行のバイト数が上限を超えました")
            normalized.append(values)
        object.__setattr__(self, "columns", columns)
        object.__setattr__(self, "rows", tuple(normalized))
        object.__setattr__(
            self, "content_hash", self._compute_hash(columns, tuple(normalized))
        )

    # {
    #   "責務": "Tableの内容・出所・世代から安定したSHA-256を作る",
    #   "処理": [
    #     "列定義・型の印つきの行・出所・世代をソート済みJSONにする",
    #     "そのSHA-256を返す"
    #   ],
    #   "引数": {
    #     "columns": "正規化済みの列定義",
    #     "rows": "正規化済みの行"
    #   },
    #   "戻り値": "64桁の16進文字列"
    # }
    def _compute_hash(
        self, columns: tuple[Column, ...], rows: tuple[tuple[object, ...], ...]
    ) -> str:
        # {
        #   責務: [_compute_hash: Tableの内容・出所・世代から安定したSHA-256を作る]
        #   処理: [列定義・型の印つきの行・出所・世代をソート済みJSONにし、そのSHA-256を返す]
        #   引数: [columns: 正規化済みの列定義, rows: 正規化済みの行] 戻り値: [64桁の16進文字列]
        # }
        payload = {
            "table_id": self.table_id,
            "origin": self.origin,
            "epoch": self.epoch,
            "columns": [[c.name, c.kind, c.missing_allowed] for c in columns],
            "rows": [[_canonical_cell(v) for v in row] for row in rows],
        }
        text = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )
        return hashlib.sha256(text.encode("ascii")).hexdigest()


# {
#   "責務": "1回の計算の反復数を数え、上限を超えたら止める",
#   "フィールド": {
#     "_limit": "上限回数",
#     "spent": "使った回数"
#   }
# }
class _Budget:
    def __init__(self, limit: int) -> None:
        # {
        #   責務: [_Budget.__init__: 上限を保持し、使用回数を0にする]
        #   処理: [limitを保存し、spentを0にする]
        #   引数: [limit: 反復の上限] 戻り値: [なし] エラー: [なし]
        # }
        self._limit = limit
        self.spent = 0

    # {
    #   "責務": "反復を加算し、上限を超えたらCAPACITYで止める",
    #   "処理": [
    #     "spentへamountを足し、上限と比べる"
    #   ],
    #   "引数": {
    #     "amount": "今回の反復数"
    #   },
    #   "戻り値": "なし",
    #   "エラー": "TableError: 上限超過（CAPACITY）"
    # }
    def spend(self, amount: int) -> None:
        # {
        #   責務: [spend: 反復を加算し、上限を超えたらCAPACITYで止める]
        #   処理: [spentへamountを足し、上限と比べる]
        #   引数: [amount: 今回の反復数] 戻り値: [なし] エラー: [TableError: 上限超過（CAPACITY）]
        # }
        self.spent += amount
        if self.spent > self._limit:
            raise TableError("CAPACITY", "計算の反復数が上限を超えました")


# {
#   "責務": "列名から列の位置と定義を探す",
#   "処理": [
#     "列定義を走査し、一致する最初の位置と定義を返す",
#     "無ければINVALIDで拒否する"
#   ],
#   "引数": {
#     "table": "対象のTable",
#     "name": "列名"
#   },
#   "戻り値": "(位置, 列定義)",
#   "エラー": "TableError: 列が無い"
# }
def _column(table: TableSnapshot, name: str) -> tuple[int, Column]:
    for index, column in enumerate(table.columns):
        if column.name == name:
            return index, column
    raise TableError("INVALID", f"列がありません: {name}")


# {
#   "責務": "結果を求めた世代と現在のTableの世代が一致するかを確かめる",
#   "処理": [
#     "expected_epochが指定されていて現在の世代と違えばSTALEで拒否する"
#   ],
#   "引数": {
#     "table": "対象のTable",
#     "expected_epoch": "期待する世代（Noneは検査しない）"
#   },
#   "戻り値": "なし",
#   "エラー": "TableError: 世代不一致（STALE）"
# }
def _check_epoch(table: TableSnapshot, expected_epoch: int | None) -> None:
    if expected_epoch is not None and expected_epoch != table.epoch:
        raise TableError("STALE", "期待する世代と一致しないため拒否します")


# {
#   "責務": "検索の結果と、結果の出所・世代・反復数を保持する",
#   "フィールド": {
#     "status": "FOUND/NOT_FOUND/AMBIGUOUS/MISSING_VALUE/OUT_OF_RANGE",
#     "value": "見つかった値（無ければNone）",
#     "table_id/origin/epoch/content_hash": "元のTableの出所",
#     "operations": "使った反復数"
#   }
# }
@dataclass(frozen=True, slots=True)
class LookupResult:
    status: str
    value: object
    table_id: str
    origin: str
    epoch: int
    content_hash: str
    operations: int


# {
#   "責務": "キーの完全一致で値を1つ探す。無いキーを0にせず、複数一致は曖昧として返す",
#   "処理": [
#     "キー列の型へ照らしたキーと一致する行を数える",
#     "0件はNOT_FOUND、2件以上はAMBIGUOUS、1件で値がNoneならMISSING_VALUE、それ以外はFOUND"
#   ],
#   "引数": {
#     "table": "対象のTable",
#     "key_column": "キー列名",
#     "value_column": "値列名",
#     "key": "検索キー",
#     "expected_epoch": "期待する世代（Noneは検査しない）"
#   },
#   "戻り値": "LookupResult",
#   "エラー": "TableError: 列・型・世代・反復上限の違反"
# }
def lookup_exact(
    table: TableSnapshot,
    key_column: str,
    value_column: str,
    key: object,
    expected_epoch: int | None = None,
) -> LookupResult:
    _check_epoch(table, expected_epoch)
    key_index, key_def = _column(table, key_column)
    value_index, _ = _column(table, value_column)
    if key is None:
        raise TableError("INVALID", "検索キーに欠損は使えません")
    normalized_key = _normalize_value(key_def, key)
    budget = _Budget(table.limits.max_operations)
    matches: list[object] = []
    for row in table.rows:
        budget.spend(1)
        if row[key_index] is not None and row[key_index] == normalized_key:
            matches.append(row[value_index])
    if not matches:
        status, value = "NOT_FOUND", None
    elif len(matches) > 1:
        status, value = "AMBIGUOUS", None
    elif matches[0] is None:
        status, value = "MISSING_VALUE", None
    else:
        status, value = "FOUND", matches[0]
    return _lookup_result(table, status, value, budget.spent)


# {
#   "責務": "検索結果に元Tableの出所を付けて返す",
#   "処理": [
#     "table_id・origin・epoch・content_hashを結果へ写す"
#   ],
#   "引数": {
#     "table": "元のTable",
#     "status": "結果の状態",
#     "value": "値",
#     "operations": "使った反復数"
#   },
#   "戻り値": "LookupResult"
# }
def _lookup_result(
    table: TableSnapshot, status: str, value: object, operations: int
) -> LookupResult:
    return LookupResult(
        status=status,
        value=value,
        table_id=table.table_id,
        origin=table.origin,
        epoch=table.epoch,
        content_hash=table.content_hash,
        operations=operations,
    )


# {
#   "責務": "単調なx列の2点間を線形補間し、範囲外は外挿せずに拒否する",
#   "処理": [
#     "x列と値列がfractionであることを確かめ、x順に並べる",
#     "xの重複はAMBIGUOUS、範囲外はOUT_OF_RANGE、一致する点はその値を返す",
#     "間の点は隣接2点が有効な時だけ線形補間する"
#   ],
#   "引数": {
#     "table": "対象のTable",
#     "x_column": "x列名",
#     "value_column": "値列名",
#     "x": "検索点（Fraction）",
#     "expected_epoch": "期待する世代（Noneは検査しない）"
#   },
#   "戻り値": "LookupResult",
#   "エラー": "TableError: 列の型・世代・反復上限の違反"
# }
def lookup_interval(
    table: TableSnapshot,
    x_column: str,
    value_column: str,
    x: object,
    expected_epoch: int | None = None,
) -> LookupResult:
    _check_epoch(table, expected_epoch)
    x_index, x_def = _column(table, x_column)
    value_index, value_def = _column(table, value_column)
    if x_def.kind != "fraction" or value_def.kind != "fraction":
        raise TableError(
            "INVALID", "補間にはx列と値列がどちらもfraction型である必要があります"
        )
    if x is None:
        raise TableError("INVALID", "補間点に欠損は使えません")
    point = _normalize_value(x_def, x)
    budget = _Budget(table.limits.max_operations)
    points: list[tuple[Fraction, object]] = []
    for row in table.rows:
        budget.spend(1)
        if row[x_index] is not None:
            points.append((row[x_index], row[value_index]))
    if not points:
        return _lookup_result(table, "NOT_FOUND", None, budget.spent)
    points.sort(key=lambda item: item[0])
    for before, after in zip(points, points[1:]):
        if before[0] == after[0]:
            return _lookup_result(table, "AMBIGUOUS", None, budget.spent)
    xs = [item[0] for item in points]
    if point < xs[0] or point > xs[-1]:
        return _lookup_result(table, "OUT_OF_RANGE", None, budget.spent)
    index = bisect_left(xs, point)
    if xs[index] == point:
        y = points[index][1]
        status = "MISSING_VALUE" if y is None else "FOUND"
        return _lookup_result(table, status, y, budget.spent)
    low_x, low_y = points[index - 1]
    high_x, high_y = points[index]
    if low_y is None or high_y is None:
        return _lookup_result(table, "MISSING_VALUE", None, budget.spent)
    value = low_y + (high_y - low_y) * (point - low_x) / (high_x - low_x)
    return _lookup_result(table, "FOUND", value, budget.spent)


# {
#   "責務": "キー別の集計結果と、欠損・キー無し行の数、結果の出所を保持する",
#   "フィールド": {
#     "groups": "キーから集計値への写像（値が無い時はNone）",
#     "missing": "キーから欠損値の数への写像",
#     "unkeyed_rows": "キーが欠損の行数",
#     "table_id/origin/epoch/content_hash": "元のTableの出所",
#     "operations": "反復数"
#   }
# }
@dataclass(frozen=True, slots=True)
class GroupResult:
    groups: Mapping[object, object]
    missing: Mapping[object, int]
    unkeyed_rows: int
    table_id: str
    origin: str
    epoch: int
    content_hash: str
    operations: int


# {
#   "責務": "キー別にSUM・MEAN・COUNT・MIN・MAXを求める。欠損は補完せず別に数える",
#   "処理": [
#     "キーごとに非欠損の件数・合計・最小・最大を1回の走査で累積する",
#     "集計キーが上限を超えたらCAPACITYで止める",
#     "値が1つも無いグループのSUM・MEAN・MIN・MAXはNone、COUNTは0を返す"
#   ],
#   "引数": {
#     "table": "対象のTable",
#     "key_column": "キー列名",
#     "value_column": "値列名（COUNTだけは任意の型）",
#     "aggregate": "SUM/MEAN/COUNT/MIN/MAXのいずれか",
#     "expected_epoch": "期待する世代（Noneは検査しない）"
#   },
#   "戻り値": "GroupResult",
#   "エラー": "TableError: 集計名・列の型・世代・上限の違反"
# }
def group_by_agg(
    table: TableSnapshot,
    key_column: str,
    value_column: str,
    aggregate: str,
    expected_epoch: int | None = None,
) -> GroupResult:
    _check_epoch(table, expected_epoch)
    if aggregate not in _AGGREGATES:
        raise TableError("INVALID", f"集計名が不正です: {aggregate}")
    key_index, _ = _column(table, key_column)
    value_index, value_def = _column(table, value_column)
    if aggregate != "COUNT" and value_def.kind not in ("int", "fraction"):
        raise TableError("INVALID", "SUM・MEAN・MIN・MAXは数値列にだけ使えます")
    budget = _Budget(table.limits.max_operations)
    # 各キーの [非欠損の件数, 合計, 最小, 最大] を1回の走査で積む。
    accumulators: dict[object, list[object]] = {}
    missing: dict[object, int] = {}
    unkeyed = 0
    for row in table.rows:
        budget.spend(1)
        key = row[key_index]
        if key is None:
            unkeyed += 1
            continue
        if key not in accumulators:
            if len(accumulators) >= table.limits.max_group_keys:
                raise TableError("CAPACITY", "集計キー数が上限を超えました")
            accumulators[key] = [0, Fraction(0), None, None]
            missing[key] = 0
        cell = row[value_index]
        if cell is None:
            missing[key] += 1
            continue
        slot = accumulators[key]
        slot[0] = int(slot[0]) + 1
        if aggregate != "COUNT":
            # COUNT以外は値列が数値型だと検証済みなので、Fractionへ厳密に変換できる。
            number = Fraction(cell)
            slot[1] = Fraction(slot[1]) + number
            slot[2] = number if slot[2] is None or number < slot[2] else slot[2]
            slot[3] = number if slot[3] is None or number > slot[3] else slot[3]
    groups: dict[object, object] = {}
    for key, (count, total, low, high) in accumulators.items():
        groups[key] = _aggregate_value(aggregate, count, total, low, high)
    return GroupResult(
        groups=groups,
        missing=missing,
        unkeyed_rows=unkeyed,
        table_id=table.table_id,
        origin=table.origin,
        epoch=table.epoch,
        content_hash=table.content_hash,
        operations=budget.spent,
    )


# {
#   "責務": "累積値から1グループの集計結果を決める",
#   "処理": [
#     "COUNTは件数を返す",
#     "それ以外は件数が0ならNone、あれば指定の集計値を返す"
#   ],
#   "引数": {
#     "aggregate": "集計名",
#     "count": "非欠損の件数",
#     "total": "合計",
#     "low": "最小",
#     "high": "最大"
#   },
#   "戻り値": "集計値（Fraction、int、None）"
# }
def _aggregate_value(
    aggregate: str, count: int, total: object, low: object, high: object
) -> object:
    if aggregate == "COUNT":
        return count
    if count == 0:
        return None
    if aggregate == "SUM":
        return total
    if aggregate == "MEAN":
        return Fraction(total) / count
    if aggregate == "MIN":
        return low
    return high


# {
#   "責務": "入力を正確な有理数へ変換し、floatや真偽値を拒否する",
#   "処理": [
#     "int（bool以外）とFractionだけを受け、Fractionへ変換する"
#   ],
#   "引数": {
#     "value": "入力の数",
#     "label": "エラー表示用の名前"
#   },
#   "戻り値": "Fraction",
#   "エラー": "TableError: 数でない、またはfloat・bool"
# }
def _exact_number(value: object, label: str) -> Fraction:
    if type(value) is int or isinstance(value, Fraction):
        return Fraction(value)
    raise TableError("INVALID", f"{label} は int か Fraction である必要があります")


# {
#   "責務": "確率つきの値の期待値を正確に求める。確率の合計が1でなければ拒否する",
#   "処理": [
#     "各組の値と確率を有理数にし、確率が0〜1かを確かめる",
#     "確率の合計が厳密に1なら値×確率の総和を返す",
#     "合計が1でない時は未知の質量を0にせず拒否する"
#   ],
#   "引数": {
#     "outcomes": "(値, 確率)の列",
#     "limits": "上限"
#   },
#   "戻り値": "期待値（Fraction）",
#   "エラー": "TableError: 空・上限超過・型違い・確率の範囲外・合計不一致"
# }
def expectation(
    outcomes: Sequence[tuple[object, object]],
    limits: TableLimits = DEFAULT_TABLE_LIMITS,
) -> Fraction:
    if not outcomes:
        raise TableError("INVALID", "期待値の入力が空です")
    if len(outcomes) > limits.max_rows:
        raise TableError("CAPACITY", "期待値の入力数が上限を超えました")
    total_probability = Fraction(0)
    total = Fraction(0)
    for value, probability in outcomes:
        number = _exact_number(value, "値")
        weight = _exact_number(probability, "確率")
        if weight < 0 or weight > 1:
            raise TableError("INVALID", "確率は0以上1以下である必要があります")
        total_probability += weight
        total += number * weight
    if total_probability != 1:
        raise TableError("INVALID", "確率の合計が厳密に1ではありません")
    return total


# {
#   "責務": "有限遷移DPの結果（段数後の状態価値と最後の段の最良行動）を保持する",
#   "フィールド": {
#     "values": "状態から価値への写像（Fraction）",
#     "best_action": "状態から最後の段の最良行動への写像",
#     "horizon": "計算した段数",
#     "operations": "使った反復数"
#   }
# }
@dataclass(frozen=True, slots=True)
class BellmanResult:
    values: Mapping[str, Fraction]
    best_action: Mapping[str, str]
    horizon: int
    operations: int


# {
#   "責務": "有限の状態・行動・遷移について、h段の後ろ向きBellman更新を正確に行う",
#   "処理": [
#     "入力を検証する（識別子、遷移先が状態集合内、各(状態,行動)の確率合計が厳密に1、各状態に行動が1つ以上）",
#     "V_0=0から V_h(s)=max_a sum p(r+γV_{h-1}(s')) を段数だけ繰り返す",
#     "同点は行動名の昇順で先のものを選ぶ"
#   ],
#   "引数": {
#     "states": "状態識別子の列",
#     "transitions": "(状態,行動)から(遷移先,確率,報酬)の列への写像",
#     "gamma": "割引率（0以上1以下）",
#     "horizon": "段数（1以上max_horizon以下）",
#     "limits": "上限"
#   },
#   "戻り値": "BellmanResult",
#   "エラー": "TableError: 入力不正・上限超過"
# }
def finite_bellman_backup(
    states: Sequence[str],
    transitions: Mapping[tuple[str, str], Sequence[tuple[str, object, object]]],
    gamma: object,
    horizon: int,
    limits: TableLimits = DEFAULT_TABLE_LIMITS,
) -> BellmanResult:
    state_list = list(states)
    if not state_list or len(state_list) > limits.max_rows:
        raise TableError("INVALID", "状態の数が不正です")
    if len(set(state_list)) != len(state_list):
        raise TableError("INVALID", "状態識別子が重複しています")
    for state in state_list:
        _check_identifier(state, "状態")
    state_set = set(state_list)
    discount = _exact_number(gamma, "gamma")
    if discount < 0 or discount > 1:
        raise TableError("INVALID", "gamma は0以上1以下である必要があります")
    if type(horizon) is not int or horizon < 1 or horizon > limits.max_horizon:
        raise TableError("INVALID", "段数が1以上の上限以下ではありません")
    normalized = _normalize_transitions(transitions, state_set)
    actions_by_state: dict[str, list[str]] = {state: [] for state in state_list}
    for state, action in normalized:
        actions_by_state[state].append(action)
    for state in state_list:
        if not actions_by_state[state]:
            raise TableError("INVALID", f"行動の無い状態があります: {state}")
        actions_by_state[state].sort()
    entry_count = sum(len(entries) for entries in normalized.values())
    budget = _Budget(limits.max_operations)
    values: dict[str, Fraction] = {state: Fraction(0) for state in state_list}
    best: dict[str, str] = {}
    for _ in range(horizon):
        budget.spend(entry_count)
        next_values: dict[str, Fraction] = {}
        best = {}
        for state in state_list:
            chosen_value: Fraction | None = None
            chosen_action = ""
            for action in actions_by_state[state]:
                q = Fraction(0)
                for next_state, probability, reward in normalized[(state, action)]:
                    q += probability * (reward + discount * values[next_state])
                if chosen_value is None or q > chosen_value:
                    chosen_value = q
                    chosen_action = action
            next_values[state] = (
                chosen_value if chosen_value is not None else Fraction(0)
            )
            best[state] = chosen_action
        values = next_values
    return BellmanResult(
        values=values, best_action=best, horizon=horizon, operations=budget.spent
    )


# {
#   "責務": "状態・行動の識別子が英数字の書式かを確かめる",
#   "処理": [
#     "書式に合わない識別子はINVALIDで拒否する"
#   ],
#   "引数": {
#     "value": "識別子",
#     "label": "エラー表示用の種類名"
#   },
#   "戻り値": "なし",
#   "エラー": "TableError: 書式不正"
# }
def _check_identifier(value: object, label: str) -> None:
    if not isinstance(value, str) or not _NAME.match(value):
        raise TableError("INVALID", f"{label}の識別子が不正です: {value!r}")


# {
#   "責務": "遷移の表を検証し、確率と報酬を正確な有理数にそろえる",
#   "処理": [
#     "(状態,行動)の形・状態の所属・遷移先の所属・確率0〜1を確かめる",
#     "各(状態,行動)の確率合計が厳密に1かを確かめる"
#   ],
#   "引数": {
#     "transitions": "入力の遷移表",
#     "state_set": "状態集合"
#   },
#   "戻り値": "(状態,行動)から(遷移先,確率,報酬)の列への写像",
#   "エラー": "TableError: 形・所属・確率の不正"
# }
def _normalize_transitions(
    transitions: Mapping[tuple[str, str], Sequence[tuple[str, object, object]]],
    state_set: set[str],
) -> dict[tuple[str, str], tuple[tuple[str, Fraction, Fraction], ...]]:
    normalized: dict[tuple[str, str], tuple[tuple[str, Fraction, Fraction], ...]] = {}
    for key, entries in transitions.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise TableError("INVALID", "遷移のキーは(状態, 行動)である必要があります")
        state, action = key
        if state not in state_set:
            raise TableError("INVALID", f"遷移元が状態集合にありません: {state}")
        _check_identifier(action, "行動")
        if not entries:
            raise TableError("INVALID", "遷移の列が空です")
        rows: list[tuple[str, Fraction, Fraction]] = []
        total = Fraction(0)
        for entry in entries:
            if not isinstance(entry, tuple) or len(entry) != 3:
                raise TableError(
                    "INVALID", "遷移の要素は(遷移先, 確率, 報酬)である必要があります"
                )
            next_state, probability, reward = entry
            if next_state not in state_set:
                raise TableError(
                    "INVALID", f"遷移先が状態集合にありません: {next_state}"
                )
            weight = _exact_number(probability, "確率")
            if weight < 0 or weight > 1:
                raise TableError("INVALID", "確率は0以上1以下である必要があります")
            total += weight
            rows.append((next_state, weight, _exact_number(reward, "報酬")))
        if total != 1:
            raise TableError(
                "INVALID", f"確率の合計が厳密に1ではありません: {state}/{action}"
            )
        normalized[(state, action)] = tuple(rows)
    return normalized
