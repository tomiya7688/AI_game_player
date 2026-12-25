"""Issue #762 の型付き式DSLを、手書きの正解と拒否例で確かめます。"""

import ast
import json
import unittest
from pathlib import Path

import jsonschema

from ai_game_player import evaluation_expression as dsl
from ai_game_player.evaluation_axis_registry import EvaluationAxisRegistry
from ai_game_player.evaluation_signals import (
    Availability,
    ConfidenceKind,
    EvaluationSignalV2,
    SignalKind,
)

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = EvaluationAxisRegistry().snapshot()
ACTUAL = dsl.EvaluationKind.ACTUAL
HYPOTHETICAL = dsl.EvaluationKind.HYPOTHETICAL


# {
#   "責務": "const: 定数ノードを作る",
#   "処理": ["値と任意の単位を辞書にする"],
#   "引数": {"value": "値", "unit": "単位。省略可"},
#   "戻り値": {"node": "ノード"}
# }
def const(value, unit=None):
    node = {"op": "constant", "value": value}
    return node if unit is None else {**node, "unit": unit}


# {
#   "責務": "node: 演算子ノードを作る",
#   "処理": ["opとフィールドを辞書にする"],
#   "引数": {"op": "演算子名", "fields": "フィールド"},
#   "戻り値": {"node": "ノード"}
# }
def node(op, **fields):
    return {"op": op, **fields}


HP = node("signal", key="state.health", expected_unit="health_points")
HP_DIFF = node(
    "difference",
    key="state.health",
    before_ref="before",
    after_ref="after",
    expected_unit="health_points",
)
FLAG = node(
    "signal", key="goal.door_opened", expected_unit="none", expected_kind="BOOLEAN"
)


# {
#   "責務": "signal: 試験用の信号を作る",
#   "処理": ["既定値へ指定を上書きする"],
#   "引数": {"value": "値", "overrides": "上書きする項目"},
#   "戻り値": {"signal": "EvaluationSignalV2"}
# }
def signal(value=45, **overrides):
    fields = {
        "key": "state.health",
        "kind": SignalKind.NUMERIC,
        "value": value,
        "availability": Availability.OBSERVED,
        "observation_ref": "obs-1",
        "session_id": "s1",
        "target_id": "t1",
        "source_generation": 1,
        "run_generation": 1,
        "unit": "health_points",
        "confidence_kind": ConfidenceKind.HEURISTIC,
        "confidence": 0.9,
        "producer_id": "ocr",
        "producer_version": "1",
        "evidence_refs": ("frame-1",),
    }
    fields.update(overrides)
    return EvaluationSignalV2(**fields)


# {
#   "責務": "run: 式をコンパイルして評価する",
#   "処理": ["JSONにして変換し、評価する"],
#   "引数": {"tree": "構文木", "signals": "信号の対応", "kind": "評価の種類"},
#   "戻り値": {"result": "ValueResult"}
# }
def run(tree, signals=None, kind=ACTUAL):
    compiled = dsl.compile_expr(json.dumps(tree), REGISTRY)
    return dsl.evaluate(compiled, signals or {}, kind)


# {
#   "責務": "GoldenTest: 手書きの正解値を確かめる",
#   "フィールド": {}
# }
class GoldenTest(unittest.TestCase):
    # {
    #   "責務": "test_arithmetic_goldens: normalize・add・multiplyの正解を確かめる",
    #   "処理": ["定数の式を評価して比較する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_arithmetic_goldens(self):
        for value, expected in ((15, 0.5), (-15, -0.5), (99, 1.0)):
            tree = node("normalize", child=const(value), min=-30, max=30)
            self.assertEqual(expected, run(tree).value)
        unclipped = node("normalize", child=const(60), min=-30, max=30, clip=False)
        self.assertEqual(2.0, run(unclipped).value)
        self.assertEqual(0.25, run(node("add", args=[const(0.5), const(-0.25)])).value)
        self.assertLess(run(node("multiply", args=[const(2), const(-3)])).value, 0)

    # {
    #   "責務": "test_other_operators: 残りの演算子と比較の正解を確かめる",
    #   "処理": ["各演算子を評価して比較する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_other_operators(self):
        pair = [const(2), const(-3)]
        self.assertEqual(-3, run(node("min", args=pair)).value)
        self.assertEqual(2, run(node("max", args=pair)).value)
        self.assertEqual(3, run(node("abs", child=const(-3))).value)
        self.assertEqual(-3, run(node("negate", child=const(3))).value)
        self.assertEqual(1, run(node("clamp", child=const(9), min=0, max=1)).value)
        for operator, expected in zip(
            dsl.COMPARE_OPERATORS, (True, True, False, False, False)
        ):
            tree = node("compare", operator=operator, left=const(2), right=const(1))
            self.assertIs(expected, run(tree).value, operator)

    # {
    #   "責務": "test_difference_and_goal_direction: HPの差と目的ごとの価値の違いを確かめる",
    #   "処理": ["差-15を求め、向きの定数を掛けて符号が変わることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_difference_and_goal_direction(self):
        signals = {"before": signal(60), "after": signal(45)}
        self.assertEqual(-15, run(HP_DIFF, signals).value)
        keep = node("normalize", child=HP_DIFF, min=-30, max=30)
        self.assertEqual(-0.5, run(keep, signals).value)
        spend = node("multiply", args=[keep, const(-1)])
        self.assertEqual(0.5, run(spend, signals).value)

    # {
    #   "責務": "test_condition: 既知の条件はthenとelseを選ぶことを確かめる",
    #   "処理": ["真偽の信号で分岐する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_condition(self):
        tree = node("if", condition=FLAG, then=const(1), **{"else": const(-1)})
        for flag, expected in ((True, 1), (False, -1)):
            opened = signal(
                flag, key="goal.door_opened", kind=SignalKind.BOOLEAN, unit="none"
            )
            self.assertEqual(expected, run(tree, {"goal.door_opened": opened}).value)


# {
#   "責務": "UnknownTest: 欠測と未知を0や成功にしないことを確かめる",
#   "フィールド": {}
# }
class UnknownTest(unittest.TestCase):
    # {
    #   "責務": "test_missing_after_is_unknown: 観測できないafterは差分を未知にする",
    #   "処理": ["欠落と未知の両方を評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_missing_after_is_unknown(self):
        unknown = signal(None, availability=Availability.UNKNOWN)
        hidden = signal(None, availability=Availability.UNOBSERVABLE)
        for signals, availability in (
            ({"before": signal(60)}, Availability.UNKNOWN),
            ({"before": signal(60), "after": unknown}, Availability.UNKNOWN),
            ({"before": signal(60), "after": hidden}, Availability.UNOBSERVABLE),
        ):
            result = run(HP_DIFF, signals)
            self.assertIsNone(result.value)
            self.assertIs(availability, result.availability)
            self.assertIs(dsl.Reason.UNKNOWN_INPUT, result.reason)
            zero = run(node("multiply", args=[const(0), const(1)]), signals)
            self.assertEqual(0, zero.value)

    # {
    #   "責務": "test_unknown_condition: 未知の条件は両分岐が同値の時だけ値を持つことを確かめる",
    #   "処理": ["異なる分岐と同じ分岐を評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_condition(self):
        differ = node("if", condition=FLAG, then=const(1), **{"else": const(-1)})
        result = run(differ)
        self.assertIsNone(result.value)
        self.assertIs(dsl.Reason.UNKNOWN_CONDITION, result.reason)
        nested = run(node("abs", child=differ))
        self.assertIs(dsl.Reason.UNKNOWN_CONDITION, nested.reason)
        same = node("if", condition=FLAG, then=const(1), **{"else": const(1)})
        self.assertEqual(1, run(same).value)

    # {
    #   "責務": "test_select_unknown: 代替値の使用を明示し確信へ格上げしないことを確かめる",
    #   "処理": ["未知と既知のfirstを評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_select_unknown(self):
        tree = node("select_unknown", first=HP, fallback=const(0, "health_points"))
        used = run(tree)
        self.assertEqual(0, used.value)
        self.assertTrue(used.fallback_used)
        self.assertIs(Availability.INFERRED, used.availability)
        self.assertIs(ConfidenceKind.UNASSESSED, used.confidence_kind)
        self.assertIsNone(used.confidence)
        self.assertTrue(run(node("negate", child=tree)).fallback_used)
        known = run(tree, {"state.health": signal(45)})
        self.assertEqual(45, known.value)
        self.assertFalse(known.fallback_used)
        both = run(node("select_unknown", first=HP, fallback=HP))
        self.assertIsNone(both.value)


# {
#   "責務": "ProvenanceTest: 経路・信頼度・根拠・世代の扱いを確かめる",
#   "フィールド": {}
# }
class ProvenanceTest(unittest.TestCase):
    # {
    #   "責務": "test_weakest_provenance_wins: 合成は弱い経路と低い信頼度になる",
    #   "処理": ["観測と推測の和、未評価を含む和を評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_weakest_provenance_wins(self):
        tree = node("add", args=[HP_DIFF, const(1, "health_points")])
        signals = {
            "before": signal(60, confidence=0.4),
            "after": signal(45, availability=Availability.INFERRED),
        }
        result = run(tree, signals)
        self.assertIs(Availability.INFERRED, result.availability)
        self.assertIs(ConfidenceKind.HEURISTIC, result.confidence_kind)
        self.assertEqual(0.4, result.confidence)
        self.assertEqual(("frame-1",), result.evidence_refs)
        signals["before"] = signal(
            60, confidence_kind=ConfidenceKind.UNASSESSED, confidence=None
        )
        self.assertIsNone(run(tree, signals).confidence)
        self.assertIs(Availability.INFERRED, run(const(1)).availability)

    # {
    #   "責務": "test_actual_and_hypothetical: 予測は実結果へ混ぜず、仮定の結果は予測になる",
    #   "処理": ["2種類の評価を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_actual_and_hypothetical(self):
        predicted = {"state.health": signal(45, availability=Availability.PREDICTED)}
        actual = run(HP, predicted)
        self.assertIsNone(actual.value)
        self.assertIs(dsl.Reason.PREDICTED_IN_ACTUAL, actual.reason)
        self.assertIs(
            Availability.PREDICTED, run(HP, predicted, HYPOTHETICAL).availability
        )
        observed = run(HP, {"state.health": signal(45)}, HYPOTHETICAL)
        self.assertIs(Availability.PREDICTED, observed.availability)

    # {
    #   "責務": "test_invalid_signals_fail_closed: 不正な信号は値を作らないことを確かめる",
    #   "処理": ["世代・単位・key・実体・順序・較正の違反を評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_signals_fail_closed(self):
        cases = (
            (dsl.Reason.CROSS_EPOCH, {"source_generation": 2}),
            (dsl.Reason.CROSS_EPOCH, {"run_generation": 2}),
            (dsl.Reason.CROSS_EPOCH, {"session_id": "s2"}),
            (dsl.Reason.CROSS_EPOCH, {"target_id": "t2"}),
            (dsl.Reason.INVALID_UNIT, {"unit": "seconds"}),
            (dsl.Reason.INVALID_SIGNAL, {"key": "state.mana"}),
            (dsl.Reason.INVALID_SIGNAL, {"entity_ref": "enemy"}),
            (dsl.Reason.INVALID_SIGNAL, {"frame_sequence": 1}),
            (
                dsl.Reason.INVALID_SIGNAL,
                {"confidence_kind": ConfidenceKind.CALIBRATED},
            ),
        )
        for reason, overrides in cases:
            signals = {
                "before": signal(60, frame_sequence=2),
                "after": signal(45, **{"frame_sequence": 3, **overrides}),
            }
            result = run(HP_DIFF, signals)
            self.assertIsNone(result.value, overrides)
            self.assertIs(reason, result.reason, overrides)

    # {
    #   "責務": "test_untaken_branch_and_overflow: 使わない分岐の不正と非有限の結果も拒否する",
    #   "処理": ["単位違いの分岐と桁あふれを評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_untaken_branch_and_overflow(self):
        tree = node(
            "if",
            condition=const(False),
            then=HP,
            **{"else": const(1, "health_points")},
        )
        bad = run(tree, {"state.health": signal(1, unit="seconds")})
        self.assertIsNone(bad.value)
        huge = const(1.7e308)
        for overflow in (
            node("add", args=[huge, huge]),
            node("multiply", args=[huge, huge]),
            node("normalize", child=huge, min=-1.7e308, max=-1.6e308),
        ):
            result = run(overflow)
            self.assertIsNone(result.value)
            self.assertIs(dsl.Reason.NUMERIC_OVERFLOW, result.reason)


# {
#   "責務": "RejectTest: 読込時の拒否と上限の境界を確かめる",
#   "フィールド": {}
# }
class RejectTest(unittest.TestCase):
    # {
    #   "責務": "assert_rejected: 式が指定の分類で拒否されることを確かめる",
    #   "処理": ["コンパイルして例外の分類を比べる"],
    #   "引数": {"code": "分類", "text": "式のJSONまたは構文木"},
    #   "戻り値": []
    # }
    def assert_rejected(self, code, text):
        if isinstance(text, dict):
            text = json.dumps(text)
        with self.assertRaises(dsl.ExpressionError) as context:
            dsl.compile_expr(text, REGISTRY)
        self.assertEqual(code, context.exception.code, str(text)[:200])

    # {
    #   "責務": "test_invalid: 不明な演算子・欠けた項目・非有限値・型違いを拒否する",
    #   "処理": ["不正な式を順に確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid(self):
        for text in (
            "",
            "[]",
            '{"op":"loop"}',
            '{"op":"constant"}',
            '{"op":"constant","value":1,"code":"x"}',
            '{"op":"constant","value":NaN}',
            '{"op":"constant","value":Infinity}',
            '{"op":"constant","value":1e999}',
            '{"op":"constant","value":"1"}',
            '{"op":"constant","value":1,"value":2}',
            '{"op":["add"]}',
            json.dumps(const(10**400)),
            json.dumps(node("add", args=[const(1)])),
            json.dumps(node("add", args=[const(1), const(True)])),
            json.dumps(node("normalize", child=const(1), min=1, max=1)),
            json.dumps(node("clamp", child=const(1), min=2, max=1)),
            json.dumps(node("abs", child=FLAG)),
            json.dumps(node("if", condition=const(1), then=HP, **{"else": HP})),
            json.dumps({**HP_DIFF, "after_ref": "before"}),
            json.dumps({**HP, "expected_kind": "VECTOR"}),
            json.dumps({**HP, "key": "__import__('os')"}),
        ):
            self.assert_rejected("INVALID", text)
        with self.assertRaises(dsl.ExpressionError):
            dsl.compile_expr(const(1), REGISTRY)

    # {
    #   "責務": "test_units: 単位の不一致と未登録の単位を拒否する",
    #   "処理": ["HPと秒の加算などを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_units(self):
        seconds = const(1, "seconds")
        for tree in (
            node("add", args=[HP, seconds]),
            node("compare", operator=">", left=HP, right=seconds),
            node("multiply", args=[HP, HP]),
            node("if", condition=const(True), then=HP, **{"else": seconds}),
            node("select_unknown", first=HP, fallback=const(0)),
            const(1, "parsecs"),
            {**HP, "expected_unit": "parsecs"},
        ):
            self.assert_rejected("INVALID_UNIT", tree)

    # {
    #   "責務": "test_capacity: ノード数・深さ・引数・大きさの境界を確かめる",
    #   "処理": ["上限ちょうどは通し、超過は拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_capacity(self):
        # 根1 + 加算7 + 定数56 = 64ノード。
        inner = node("add", args=[const(1)] * 8)
        full = node("add", args=[inner] * 7)
        self.assertEqual(56, run(full).value)
        self.assert_rejected("CAPACITY", node("negate", child=full))
        deep = const(1)
        for _ in range(7):
            deep = node("negate", child=deep)
        self.assertEqual(-1, run(deep).value)
        self.assert_rejected("CAPACITY", node("negate", child=deep))
        self.assert_rejected("CAPACITY", node("add", args=[const(1)] * 9))
        text = json.dumps(const(1))
        padded = text + " " * (dsl.MAX_EXPRESSION_BYTES - len(text))
        dsl.compile_expr(padded, REGISTRY)
        self.assert_rejected("CAPACITY", padded + " ")
        self.assert_rejected("CAPACITY", "[" * 20000)
        self.assert_rejected("CAPACITY", "[" * (dsl.MAX_JSON_NESTING + 1))
        self.assert_rejected("INVALID", "[" * dsl.MAX_JSON_NESTING)
        self.assert_rejected("INVALID", json.dumps({"op": "[" * 40}))

    # {
    #   "責務": "test_step_capacity: 1 stepの式128件と信号128件の上限を確かめる",
    #   "処理": ["上限ちょうどは通し、超過は拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_step_capacity(self):
        compiled = dsl.compile_expr(json.dumps(const(1)), REGISTRY)
        self.assertEqual(128, len(dsl.evaluate_step([compiled] * 128, {}, ACTUAL)))
        with self.assertRaises(dsl.ExpressionError):
            dsl.evaluate_step([compiled] * 129, {}, ACTUAL)
        many = {str(index): signal(1) for index in range(129)}
        self.assertIs(dsl.Reason.CAPACITY, dsl.evaluate(compiled, many, ACTUAL).reason)


# {
#   "責務": "ContractTest: schemaとコードの一致と、コードを実行しないことを確かめる",
#   "フィールド": {}
# }
class ContractTest(unittest.TestCase):
    # {
    #   "責務": "test_schema: schemaが全演算子を受理し不正な形を拒否する",
    #   "処理": ["演算子の一覧を比べ、例を検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_schema(self):
        path = ROOT / "config" / "evaluation_expression_v2.schema.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)
        operators = set()
        for branch in schema["$defs"]["node"]["oneOf"]:
            op = branch["properties"]["op"]
            operators.update(op.get("enum", [op.get("const")]))
        self.assertEqual(set(dsl.NODE_FIELDS), operators)
        valid = node(
            "if",
            condition=node("compare", operator=">", left=HP_DIFF, right=HP),
            then=node("select_unknown", first=const(1), fallback=const(0)),
            **{"else": node("normalize", child=HP, min=0, max=1)},
        )
        self.assertTrue(validator.is_valid(valid))
        dsl.compile_expr(json.dumps(valid), REGISTRY)
        for invalid in ({"op": "loop"}, node("add", args=[const(1)]), {**HP, "x": 1}):
            self.assertFalse(validator.is_valid(invalid), invalid)

    # {
    #   "責務": "test_no_code_execution: モジュールがeval等を呼ばないことを構文木で確かめる",
    #   "処理": ["呼び出し名とimportを調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_no_code_execution(self):
        tree = ast.parse(Path(dsl.__file__).read_text(encoding="utf-8"))
        names = {item.id for item in ast.walk(tree) if isinstance(item, ast.Name)}
        self.assertFalse(names & {"eval", "exec", "compile", "__import__", "getattr"})
        modules = {
            alias.name
            for item in ast.walk(tree)
            if isinstance(item, ast.Import)
            for alias in item.names
        }
        self.assertEqual({"json"}, modules)


if __name__ == "__main__":
    unittest.main()
