"""有界Table計算（Issue #776 最初のスライス）の決定的な試験。"""

import unittest
from fractions import Fraction

from ai_game_player.bounded_table import (
    ORIGIN_HYPOTHETICAL,
    Column,
    TableError,
    TableLimits,
    TableSnapshot,
    expectation,
    finite_bellman_backup,
    group_by_agg,
    lookup_exact,
    lookup_interval,
)


# {
#   "責務": "x・yの2列（fraction、yは欠損可）の有界Tableをテスト用に作る",
#   "処理": [
#     "行の値をFractionに直して表を作る",
#     "origin・epoch・limitsが指定されていれば渡す"
#   ],
#   "引数": {
#     "rows": "(x, y)の列（yはNone可）",
#     "origin": "出所",
#     "epoch": "世代",
#     "limits": "上限（任意）"
#   },
#   "戻り値": "TableSnapshot"
# }
def _pairs_table(rows, *, origin="OBSERVED", epoch=0, limits=None):
    # 列: x（fraction）・y（fraction）の表を作るテスト用の補助。
    kwargs = {"origin": origin, "epoch": epoch}
    if limits is not None:
        kwargs["limits"] = limits
    return TableSnapshot(
        table_id="pairs",
        columns=(
            Column("x", "fraction"),
            Column("y", "fraction", missing_allowed=True),
        ),
        rows=tuple((Fraction(x), None if y is None else Fraction(y)) for x, y in rows),
        **kwargs,
    )


class TestBoundedTableLookupTest(unittest.TestCase):
    def test_exact_lookup_returns_value(self):
        table = _pairs_table([(1, 10), (2, 20), (3, 30)])
        result = lookup_exact(table, "x", "y", Fraction(2))
        self.assertEqual(result.status, "FOUND")
        self.assertEqual(result.value, 20)

    def test_exact_lookup_missing_key_is_not_zero(self):
        table = _pairs_table([(1, 10), (2, 20)])
        result = lookup_exact(table, "x", "y", Fraction(9))
        self.assertEqual(result.status, "NOT_FOUND")
        self.assertIsNone(result.value)

    def test_duplicate_key_is_ambiguous(self):
        table = _pairs_table([(2, 20), (2, 21)])
        result = lookup_exact(table, "x", "y", Fraction(2))
        self.assertEqual(result.status, "AMBIGUOUS")
        self.assertIsNone(result.value)

    def test_missing_value_is_reported_not_filled(self):
        table = _pairs_table([(1, None)])
        self.assertEqual(
            lookup_exact(table, "x", "y", Fraction(1)).status, "MISSING_VALUE"
        )

    def test_key_type_must_match_column_kind(self):
        table = TableSnapshot(
            table_id="names",
            columns=(Column("name", "text"), Column("v", "int")),
            rows=(("a", 1),),
        )
        with self.assertRaises(TableError) as raised:
            lookup_exact(table, "name", "v", 1)
        self.assertEqual(raised.exception.code, "INVALID")
        self.assertEqual(lookup_exact(table, "name", "v", "a").value, 1)

    def test_interval_interpolates_linearly(self):
        table = _pairs_table([(1, 10), (2, 20), (3, 30)])
        result = lookup_interval(table, "x", "y", Fraction(5, 2))
        self.assertEqual(result.status, "FOUND")
        self.assertEqual(result.value, 25)

    def test_interval_out_of_range_is_not_extrapolated(self):
        table = _pairs_table([(1, 10), (2, 20), (3, 30)])
        result = lookup_interval(table, "x", "y", Fraction(4))
        self.assertEqual(result.status, "OUT_OF_RANGE")
        self.assertIsNone(result.value)

    def test_interval_with_missing_neighbour_is_unknown(self):
        table = _pairs_table([(1, 10), (2, None), (3, 30)])
        self.assertEqual(
            lookup_interval(table, "x", "y", Fraction(5, 2)).status, "MISSING_VALUE"
        )

    def test_result_carries_origin_epoch_and_hash(self):
        table = _pairs_table([(1, 10)], origin=ORIGIN_HYPOTHETICAL, epoch=3)
        result = lookup_exact(table, "x", "y", Fraction(1), expected_epoch=3)
        self.assertEqual(result.origin, ORIGIN_HYPOTHETICAL)
        self.assertEqual(result.epoch, 3)
        self.assertEqual(result.content_hash, table.content_hash)

    def test_stale_epoch_is_rejected(self):
        table = _pairs_table([(1, 10)], epoch=3)
        with self.assertRaises(TableError) as raised:
            lookup_exact(table, "x", "y", Fraction(1), expected_epoch=2)
        self.assertEqual(raised.exception.code, "STALE")


class TestBoundedTableAggregateTest(unittest.TestCase):
    # {
    #   "責務": "group（text）とreward（fraction、欠損可）の表をテスト用に作る",
    #   "処理": [
    #     "与えられた行をそのまま表にする"
    #   ],
    #   "引数": {
    #     "rows": "(group, reward)の列"
    #   },
    #   "戻り値": "TableSnapshot"
    # }
    def _reward_table(self, rows):
        return TableSnapshot(
            table_id="rewards",
            columns=(
                Column("group", "text"),
                Column("reward", "fraction", missing_allowed=True),
            ),
            rows=tuple(rows),
        )

    def test_group_by_sum_and_mean(self):
        table = self._reward_table([("a", Fraction(10)), ("a", Fraction(20))])
        sums = group_by_agg(table, "group", "reward", "SUM")
        means = group_by_agg(table, "group", "reward", "MEAN")
        self.assertEqual(sums.groups["a"], 30)
        self.assertEqual(means.groups["a"], 15)

    def test_group_by_counts_missing_separately(self):
        table = self._reward_table([("a", Fraction(4)), ("a", None), ("b", None)])
        result = group_by_agg(table, "group", "reward", "SUM")
        self.assertEqual(result.groups["a"], 4)
        self.assertEqual(result.missing["a"], 1)
        self.assertIsNone(result.groups["b"])
        self.assertEqual(result.missing["b"], 1)

    def test_group_by_count_and_min_max(self):
        table = self._reward_table(
            [("a", Fraction(3)), ("a", Fraction(7)), ("a", None)]
        )
        self.assertEqual(group_by_agg(table, "group", "reward", "COUNT").groups["a"], 2)
        self.assertEqual(group_by_agg(table, "group", "reward", "MIN").groups["a"], 3)
        self.assertEqual(group_by_agg(table, "group", "reward", "MAX").groups["a"], 7)

    def test_group_key_limit_is_capacity(self):
        limits = TableLimits(max_group_keys=1)
        table = TableSnapshot(
            table_id="keys",
            columns=(Column("group", "text"), Column("reward", "int")),
            rows=(("a", 1), ("b", 2)),
            limits=limits,
        )
        with self.assertRaises(TableError) as raised:
            group_by_agg(table, "group", "reward", "SUM")
        self.assertEqual(raised.exception.code, "CAPACITY")

    def test_operation_limit_is_capacity(self):
        limits = TableLimits(max_operations=1)
        table = TableSnapshot(
            table_id="ops",
            columns=(Column("group", "text"), Column("reward", "int")),
            rows=(("a", 1), ("a", 2)),
            limits=limits,
        )
        with self.assertRaises(TableError) as raised:
            group_by_agg(table, "group", "reward", "SUM")
        self.assertEqual(raised.exception.code, "CAPACITY")


class TestBoundedTableSnapshotTest(unittest.TestCase):
    def test_snapshot_rejects_float_and_bad_types(self):
        columns = (Column("v", "fraction"),)
        with self.assertRaises(TableError):
            TableSnapshot(table_id="t", columns=columns, rows=((0.5,),))
        bool_int = (Column("v", "int"),)
        with self.assertRaises(TableError):
            TableSnapshot(table_id="t", columns=bool_int, rows=((True,),))

    def test_snapshot_rejects_invalid_utf8_text(self):
        columns = (Column("t", "text"),)
        with self.assertRaises(TableError):
            TableSnapshot(table_id="t", columns=columns, rows=(("\ud800",),))

    def test_snapshot_capacity_limits(self):
        columns = (Column("v", "int"),)
        with self.assertRaises(TableError) as raised:
            TableSnapshot(
                table_id="t",
                columns=columns,
                rows=((1,), (2,)),
                limits=TableLimits(max_rows=1),
            )
        self.assertEqual(raised.exception.code, "CAPACITY")
        with self.assertRaises(TableError) as raised:
            TableSnapshot(
                table_id="t",
                columns=columns,
                rows=((1,), (2,)),
                limits=TableLimits(max_cells=1),
            )
        self.assertEqual(raised.exception.code, "CAPACITY")

    def test_snapshot_hash_is_content_based(self):
        columns = (Column("v", "int"),)
        first = TableSnapshot(table_id="t", columns=columns, rows=((1,),))
        same = TableSnapshot(table_id="t", columns=columns, rows=((1,),))
        other = TableSnapshot(table_id="t", columns=columns, rows=((2,),))
        self.assertEqual(first.content_hash, same.content_hash)
        self.assertNotEqual(first.content_hash, other.content_hash)
        self.assertEqual(len(first.content_hash), 64)


class TestBoundedExpectationTest(unittest.TestCase):
    def test_expectation_weighted(self):
        value = expectation([(1, Fraction(1, 5)), (0, Fraction(4, 5))])
        self.assertEqual(value, Fraction(1, 5))

    def test_expectation_rejects_bad_probability(self):
        with self.assertRaises(TableError):
            expectation([(1, Fraction(1, 5))])
        with self.assertRaises(TableError):
            expectation([(1, 0.2), (0, 0.8)])
        with self.assertRaises(TableError):
            expectation([(1, Fraction(3, 2)), (0, Fraction(-1, 2))])


class TestBoundedBellmanTest(unittest.TestCase):
    # {
    #   "責務": "2状態・2行動の有限MDPの遷移表をテスト用に返す",
    #   "処理": [
    #     "s0のa・bとs1のa・bの遷移を固定値で返す"
    #   ],
    #   "引数": {},
    #   "戻り値": "(状態,行動)から(遷移先,確率,報酬)の列への写像"
    # }
    def _two_state_transitions(self):
        # s0: a→s1（報酬1）、b→s0（報酬0）。s1: a→s1（報酬0）、b→s0（報酬2）。
        return {
            ("s0", "a"): (("s1", Fraction(1), Fraction(1)),),
            ("s0", "b"): (("s0", Fraction(1), Fraction(0)),),
            ("s1", "a"): (("s1", Fraction(1), Fraction(0)),),
            ("s1", "b"): (("s0", Fraction(1), Fraction(2)),),
        }

    def test_bellman_one_step_matches_hand_computed_value(self):
        result = finite_bellman_backup(
            ["s0", "s1"], self._two_state_transitions(), Fraction(1), 1
        )
        self.assertEqual(result.values["s0"], 1)
        self.assertEqual(result.values["s1"], 2)
        self.assertEqual(result.best_action["s1"], "b")

    def test_bellman_two_steps_matches_hand_computed_value(self):
        result = finite_bellman_backup(
            ["s0", "s1"], self._two_state_transitions(), Fraction(1), 2
        )
        self.assertEqual(result.values["s0"], 3)
        self.assertEqual(result.values["s1"], 3)

    def test_bellman_discount_is_applied(self):
        result = finite_bellman_backup(
            ["s0", "s1"], self._two_state_transitions(), Fraction(1, 2), 2
        )
        # 手計算: V1(s0)=1、V1(s1)=2。V2(s0)は2、V2(s1)は5/2になる。
        self.assertEqual(result.values["s0"], 2)
        self.assertEqual(result.values["s1"], Fraction(5, 2))

    def test_bellman_rejects_invalid_inputs(self):
        transitions = self._two_state_transitions()
        with self.assertRaises(TableError):
            finite_bellman_backup(["s0", "s1"], transitions, Fraction(1), 17)
        with self.assertRaises(TableError):
            finite_bellman_backup(["s0", "s1"], transitions, Fraction(3, 2), 1)
        with self.assertRaises(TableError):
            finite_bellman_backup(["s0", "s1"], transitions, 1.0, 1)
        partial = dict(transitions)
        partial[("s1", "b")] = (("s0", Fraction(1, 2), Fraction(2)),)
        with self.assertRaises(TableError):
            finite_bellman_backup(["s0", "s1"], partial, Fraction(1), 1)
        missing_action = {k: v for k, v in transitions.items() if k[0] == "s0"}
        with self.assertRaises(TableError) as raised:
            finite_bellman_backup(["s0", "s1"], missing_action, Fraction(1), 1)
        self.assertEqual(raised.exception.code, "INVALID")

    def test_bellman_unknown_next_state_is_rejected(self):
        transitions = {("s0", "a"): (("ghost", Fraction(1), Fraction(0)),)}
        with self.assertRaises(TableError):
            finite_bellman_backup(["s0"], transitions, Fraction(1), 1)

    def test_bellman_operation_limit_is_capacity(self):
        with self.assertRaises(TableError) as raised:
            finite_bellman_backup(
                ["s0", "s1"],
                self._two_state_transitions(),
                Fraction(1),
                2,
                limits=TableLimits(max_operations=3),
            )
        self.assertEqual(raised.exception.code, "CAPACITY")


if __name__ == "__main__":
    unittest.main()
