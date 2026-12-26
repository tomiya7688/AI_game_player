"""汎用評価の型付き式（DSL）を検証して評価します。

設計: doc/design/issue-762-value-dsl.md
式はJSONの構文木で受け取り、読込時に型・単位・上限を検査して命令列へ変換します。
任意コードは実行しません。評価は副作用がなく、入力許可や安全判定には関与しません。
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from math import isfinite

from ai_game_player.evaluation_axis_registry import (
    RegistrySnapshot,
    evaluate_signal_contract,
)
from ai_game_player.evaluation_signals import (
    KEY_PATTERN,
    MAX_SIGNALS_PER_STEP,
    TEXT_MAX_LENGTH,
    UNIT_PATTERN,
    Availability,
    ConfidenceKind,
    EvaluationSignalV2,
    SignalKind,
)

# 1式の構文木ノード数の上限。
MAX_NODES = 64
# 構文木の深さの上限。根を深さ1と数える。
MAX_DEPTH = 8
# 可変長の演算子が取れる引数の数の範囲。
MIN_ARITY = 2
MAX_ARITY = 8
# JSONの配列とobjectの入れ子の上限。各ノードはobjectと引数の配列の2段まで使う。
MAX_JSON_NESTING = MAX_DEPTH * 2
# 1式の命令数の上限。
MAX_INSTRUCTIONS = 512
# 式のJSON（UTF-8）のバイト数の上限。
MAX_EXPRESSION_BYTES = 32 * 1024
# 1 stepで評価できる式の数の上限。
MAX_EXPRESSIONS_PER_STEP = 128
# 無次元を表す単位。normalizeの出力もこの単位になる。
DIMENSIONLESS = "none"

# 比較演算子の一覧。
COMPARE_OPERATORS = (">=", ">", "==", "<", "<=")
# 演算子ごとの (必須フィールド, 任意フィールド)。opは全ノードで必須。
NODE_FIELDS = {
    "constant": (("value",), ("unit",)),
    "signal": (("key", "expected_unit"), ("expected_kind",)),
    "difference": (("key", "before_ref", "after_ref", "expected_unit"), ()),
    "normalize": (("child", "min", "max"), ("clip",)),
    "negate": (("child",), ()),
    "abs": (("child",), ()),
    "clamp": (("child", "min", "max"), ()),
    "add": (("args",), ()),
    "multiply": (("args",), ()),
    "min": (("args",), ()),
    "max": (("args",), ()),
    "compare": (("operator", "left", "right"), ()),
    "if": (("condition", "then", "else"), ()),
    "select_unknown": (("first", "fallback"), ()),
}


# {
#   "責務": "ValueType: 式が返す値の型を区別する",
#   "フィールド": {"NUMBER": "有限の数値", "BOOLEAN": "真偽値"}
# }
class ValueType(Enum):
    NUMBER = "NUMBER"
    BOOLEAN = "BOOLEAN"


# {
#   "責務": "EvaluationKind: 実結果の評価と仮定の評価を区別する",
#   "フィールド": {"ACTUAL": "実結果。予測の入力を拒否する", "HYPOTHETICAL": "候補の仮定。結果は予測になる"}
# }
class EvaluationKind(Enum):
    ACTUAL = "ACTUAL"
    HYPOTHETICAL = "HYPOTHETICAL"


# {
#   "責務": "Reason: 評価結果がその状態になった理由を表す",
#   "フィールド": {
#     "OK": "値が得られた",
#     "UNKNOWN_INPUT": "入力が欠けている、または未知",
#     "UNKNOWN_CONDITION": "条件が未知で、分岐の同値も示せない",
#     "INVALID_SIGNAL": "信号の型・key・実体・順序・契約が不正",
#     "INVALID_UNIT": "信号の単位が式の期待と違う",
#     "CROSS_EPOCH": "session・target・世代が違う信号が混ざった",
#     "PREDICTED_IN_ACTUAL": "実結果の評価に予測の信号が入った",
#     "NUMERIC_OVERFLOW": "計算結果が有限でない",
#     "CAPACITY": "信号の件数が上限を超えた"
#   }
# }
class Reason(Enum):
    OK = "OK"
    UNKNOWN_INPUT = "UNKNOWN_INPUT"
    UNKNOWN_CONDITION = "UNKNOWN_CONDITION"
    INVALID_SIGNAL = "INVALID_SIGNAL"
    INVALID_UNIT = "INVALID_UNIT"
    CROSS_EPOCH = "CROSS_EPOCH"
    PREDICTED_IN_ACTUAL = "PREDICTED_IN_ACTUAL"
    NUMERIC_OVERFLOW = "NUMERIC_OVERFLOW"
    CAPACITY = "CAPACITY"


# {
#   "責務": "ExpressionError: 読込時の式の拒否と、式の件数超過を表す",
#   "フィールド": {"code": "INVALID・INVALID_UNIT・CAPACITYのいずれか"}
# }
class ExpressionError(ValueError):
    # {
    #   "責務": "__init__: 分類コードと説明を持つ例外を作る",
    #   "処理": ["コードを保持する", "コードと説明を例外文にする"],
    #   "引数": {"code": "分類コード", "message": "説明"},
    #   "戻り値": []
    # }
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


# {
#   "責務": "Instruction: 検証済みの後置命令を1件保持する",
#   "フィールド": {"opcode": "演算子名", "arity": "スタックから取る値の数", "operands": "命令の固定値"}
# }
@dataclass(frozen=True, slots=True)
class Instruction:
    opcode: str
    arity: int
    operands: tuple[object, ...] = ()


# {
#   "責務": "CompiledEvaluationExpression: 検証済みの式を不変に保持する",
#   "フィールド": {
#     "instructions": "後置順の命令列",
#     "value_type": "式が返す値の型",
#     "unit": "式が返す値の単位",
#     "signal_requirements": "参照する信号の (ID, key, 単位, 種類) の一覧",
#     "differences": "差分を取る (前のID, 後のID) の一覧",
#     "registry": "読込時に固定したレジストリのスナップショット"
#   }
# }
@dataclass(frozen=True, slots=True)
class CompiledEvaluationExpression:
    instructions: tuple[Instruction, ...]
    value_type: ValueType
    unit: str
    signal_requirements: tuple[tuple[str, str, str, SignalKind], ...]
    differences: tuple[tuple[str, str], ...]
    registry: RegistrySnapshot


# {
#   "責務": "ValueResult: 式の評価結果を根拠とともに不変に保持する",
#   "フィールド": {
#     "value": "数値または真偽値。分からない・不正な場合はNone",
#     "availability": "値の経路。入力の中で最も弱いものより強くしない",
#     "confidence_kind": "信頼度の由来",
#     "confidence": "信頼度。UNASSESSEDならNone",
#     "evidence_refs": "寄与した信号の根拠参照",
#     "reason": "結果の理由",
#     "fallback_used": "select_unknownの代替値を使ったか"
#   }
# }
@dataclass(frozen=True, slots=True)
class ValueResult:
    value: float | bool | None
    availability: Availability
    confidence_kind: ConfidenceKind = ConfidenceKind.UNASSESSED
    confidence: float | None = None
    evidence_refs: tuple[str, ...] = ()
    reason: Reason = Reason.OK
    fallback_used: bool = False


# {
#   "責務": "_reject_constant: JSONのNaNとInfinityを拒否する",
#   "処理": ["常に例外を送出する"],
#   "引数": {"name": "見つかった定数名"},
#   "戻り値": []
# }
def _reject_constant(name: str) -> None:
    raise ExpressionError("INVALID", f"non-finite number: {name}")


# {
#   "責務": "_unique_object: 重複keyを持つJSON objectを拒否する",
#   "処理": ["順に取り込み、既にあるkeyなら例外にする"],
#   "引数": {"pairs": "JSON objectのkeyと値の並び"},
#   "戻り値": {"result": "辞書"}
# }
def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ExpressionError("INVALID", f"duplicate key: {key}")
        result[key] = value
    return result


# {
#   "責務": "_check_nesting: 解析前にJSONの入れ子の深さを制限する",
#   "処理": ["文字列の中を除いて括弧を数える", "上限を超えたら例外にする"],
#   "引数": {"text": "式のJSON文字列"},
#   "戻り値": []
# }
def _check_nesting(text: str) -> None:
    depth = 0
    quoted = False
    escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > MAX_JSON_NESTING:
                raise ExpressionError("CAPACITY", "expression JSON is too deep")
        elif char in "]}":
            depth -= 1


# {
#   "責務": "_parse: 大きさを制限して式のJSONを解析する",
#   "処理": ["型を調べる", "UTF-8のバイト数と入れ子の深さを調べる", "非有限値と重複keyを拒否して解析する"],
#   "引数": {"text": "式のJSON文字列またはbytes"},
#   "戻り値": {"data": "解析した値"}
# }
def _parse(text: str | bytes) -> object:
    if not isinstance(text, (str, bytes)):
        raise ExpressionError("INVALID", "expression must be JSON text or bytes")
    if len(text) > MAX_EXPRESSION_BYTES:
        raise ExpressionError("CAPACITY", "expression JSON exceeds 32KiB")
    try:
        raw = text.encode("utf-8") if isinstance(text, str) else text
        if len(raw) > MAX_EXPRESSION_BYTES:
            raise ExpressionError("CAPACITY", "expression JSON exceeds 32KiB")
        decoded = raw.decode("utf-8")
        _check_nesting(decoded)
        return json.loads(
            decoded,
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_object,
        )
    except ExpressionError:
        raise
    except ValueError as error:
        raise ExpressionError("INVALID", "expression is not valid JSON") from error


# {
#   "責務": "_finite: boolを除く有限の数値をfloatにする",
#   "処理": ["型を調べる", "floatへ変換する", "有限かを調べる"],
#   "引数": {"value": "検査する値", "name": "項目名"},
#   "戻り値": {"number": "有限のfloat"}
# }
def _finite(value: object, name: str) -> float:
    if type(value) not in (int, float):
        raise ExpressionError("INVALID", f"{name} must be a number")
    try:
        number = float(value)
    except OverflowError as error:
        raise ExpressionError("INVALID", f"{name} is out of range") from error
    if not isfinite(number):
        raise ExpressionError("INVALID", f"{name} must be finite")
    return number


# {
#   "責務": "_Compiler: 構文木を型と単位を検査しながら後置命令列へ変換する",
#   "フィールド": {
#     "registry": "単位の照合に使うスナップショット",
#     "nodes": "読んだノード数",
#     "instructions": "出力した命令",
#     "requirements": "参照する信号の要求",
#     "differences": "差分を取るIDの組"
#   }
# }
class _Compiler:
    # {
    #   "責務": "__init__: 空の変換状態を作る",
    #   "処理": ["レジストリを保持し、出力を空にする"],
    #   "引数": {"registry": "レジストリのスナップショット"},
    #   "戻り値": []
    # }
    def __init__(self, registry: RegistrySnapshot) -> None:
        self.registry = registry
        self.nodes = 0
        self.instructions: list[Instruction] = []
        self.requirements: dict[tuple[str, str, str, SignalKind], None] = {}
        self.differences: dict[tuple[str, str], None] = {}

    # {
    #   "責務": "visit: 1ノードを検査して命令を出力する",
    #   "処理": [
    #     "子へ入る前に深さとノード数の上限を調べる",
    #     "演算子名と過不足のないフィールドを調べる",
    #     "子を変換してから型と単位を調べ、命令を足す"
    #   ],
    #   "引数": {"node": "構文木のノード", "depth": "このノードの深さ"},
    #   "戻り値": {"type": "値の型と単位"}
    # }
    def visit(self, node: object, depth: int) -> tuple[ValueType, str]:
        if depth > MAX_DEPTH:
            raise ExpressionError("CAPACITY", "expression depth exceeds 8")
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise ExpressionError("CAPACITY", "expression exceeds 64 nodes")
        if type(node) is not dict or type(node.get("op")) is not str:
            raise ExpressionError("INVALID", "node must be an object with op")
        op = node["op"]
        if op not in NODE_FIELDS:
            raise ExpressionError("INVALID", "unknown operator")
        required, optional = NODE_FIELDS[op]
        fields = set(node) - {"op"}
        if not set(required) <= fields <= set(required) | set(optional):
            raise ExpressionError("INVALID", f"{op} has missing or unknown fields")
        if op == "constant":
            return self._constant(node)
        if op == "signal":
            return self._signal(node)
        if op == "difference":
            return self._difference(node)
        return self._operator(op, node, depth)

    # {
    #   "責務": "_unit: 単位の形式と登録を検査する",
    #   "処理": ["形式を調べる", "レジストリに登録済みかを調べる"],
    #   "引数": {"value": "単位の識別子"},
    #   "戻り値": {"unit": "検査済みの単位"}
    # }
    def _unit(self, value: object) -> str:
        if type(value) is not str or not UNIT_PATTERN.fullmatch(value):
            raise ExpressionError("INVALID_UNIT", "unit has an invalid format")
        if value not in self.registry.units:
            raise ExpressionError("INVALID_UNIT", f"unregistered unit: {value}")
        return value

    # {
    #   "責務": "_constant: 定数ノードを変換する",
    #   "処理": ["真偽値は単位を持たせない", "数値は有限性と単位を調べる"],
    #   "引数": {"node": "constantノード"},
    #   "戻り値": {"type": "値の型と単位"}
    # }
    def _constant(self, node: dict) -> tuple[ValueType, str]:
        value = node["value"]
        if type(value) is bool:
            if "unit" in node:
                raise ExpressionError("INVALID_UNIT", "boolean constant has no unit")
            self.instructions.append(Instruction("constant", 0, (value,)))
            return ValueType.BOOLEAN, DIMENSIONLESS
        number = _finite(value, "constant.value")
        unit = self._unit(node.get("unit", DIMENSIONLESS))
        self.instructions.append(Instruction("constant", 0, (number,)))
        return ValueType.NUMBER, unit

    # {
    #   "責務": "_key: 信号のkeyの形式を検査する",
    #   "処理": ["#761のkey形式と完全一致するかを調べる"],
    #   "引数": {"value": "key"},
    #   "戻り値": {"key": "検査済みのkey"}
    # }
    def _key(self, value: object) -> str:
        if type(value) is not str or not KEY_PATTERN.fullmatch(value):
            raise ExpressionError("INVALID", "signal key has an invalid format")
        return value

    # {
    #   "責務": "_signal: 信号の読み出しノードを変換する",
    #   "処理": ["keyと単位と種類を調べる", "信号の要求を記録して命令を足す"],
    #   "引数": {"node": "signalノード"},
    #   "戻り値": {"type": "値の型と単位"}
    # }
    def _signal(self, node: dict) -> tuple[ValueType, str]:
        key = self._key(node["key"])
        unit = self._unit(node["expected_unit"])
        kind_name = node.get("expected_kind", "NUMERIC")
        if kind_name not in ("NUMERIC", "BOOLEAN"):
            raise ExpressionError("INVALID", "expected_kind must be NUMERIC or BOOLEAN")
        kind = SignalKind(kind_name)
        self.requirements[(key, key, unit, kind)] = None
        self.instructions.append(Instruction("signal", 0, (key,)))
        if kind is SignalKind.BOOLEAN:
            return ValueType.BOOLEAN, unit
        return ValueType.NUMBER, unit

    # {
    #   "責務": "_difference: 2時点の数値信号の差ノードを変換する",
    #   "処理": ["keyと単位と2つの参照IDを調べる", "信号の要求と差分の組を記録する"],
    #   "引数": {"node": "differenceノード"},
    #   "戻り値": {"type": "値の型と単位"}
    # }
    def _difference(self, node: dict) -> tuple[ValueType, str]:
        key = self._key(node["key"])
        unit = self._unit(node["expected_unit"])
        refs = (node["before_ref"], node["after_ref"])
        for ref in refs:
            if type(ref) is not str or not 0 < len(ref) <= TEXT_MAX_LENGTH:
                raise ExpressionError("INVALID", "signal reference is invalid")
        if refs[0] == refs[1]:
            raise ExpressionError("INVALID", "before_ref and after_ref must differ")
        for ref in refs:
            self.requirements[(ref, key, unit, SignalKind.NUMERIC)] = None
        self.differences[refs] = None
        self.instructions.append(Instruction("difference", 0, refs))
        return ValueType.NUMBER, unit

    # {
    #   "責務": "_operator: 子を持つノードを変換して型と単位を検査する",
    #   "処理": ["子を左から順に変換する", "演算子ごとの型と単位の規則を調べる", "命令を足す"],
    #   "引数": {"op": "演算子名", "node": "ノード", "depth": "このノードの深さ"},
    #   "戻り値": {"type": "値の型と単位"}
    # }
    def _operator(self, op: str, node: dict, depth: int) -> tuple[ValueType, str]:
        operands: tuple[object, ...] = ()
        if op in ("add", "multiply", "min", "max"):
            children = node["args"]
            if type(children) is not list or len(children) < MIN_ARITY:
                raise ExpressionError("INVALID", f"{op} needs at least 2 args")
            if len(children) > MAX_ARITY:
                raise ExpressionError("CAPACITY", f"{op} exceeds 8 args")
        else:
            names = {
                "normalize": ("child",),
                "negate": ("child",),
                "abs": ("child",),
                "clamp": ("child",),
                "compare": ("left", "right"),
                "if": ("condition", "then", "else"),
                "select_unknown": ("first", "fallback"),
            }[op]
            children = [node[name] for name in names]
        types = [self.visit(child, depth + 1) for child in children]

        if op == "if":
            if types[0][0] is not ValueType.BOOLEAN:
                raise ExpressionError("INVALID", "if condition must be boolean")
            result = self._same(op, types[1:])
        elif op == "select_unknown":
            result = self._same(op, types)
        else:
            if any(item[0] is not ValueType.NUMBER for item in types):
                raise ExpressionError("INVALID", f"{op} needs numeric operands")
            if op == "multiply":
                # 単位の積は表現できないため、無次元だけを許可する。
                if any(item[1] != DIMENSIONLESS for item in types):
                    raise ExpressionError(
                        "INVALID_UNIT", "multiply needs dimensionless operands"
                    )
                result = types[0]
            else:
                result = self._same(op, types)
            if op == "normalize":
                low, high = self._range(node, strict=True)
                clip = node.get("clip", True)
                if type(clip) is not bool:
                    raise ExpressionError("INVALID", "clip must be boolean")
                operands = (low, high, clip)
                result = (ValueType.NUMBER, DIMENSIONLESS)
            elif op == "clamp":
                operands = self._range(node, strict=False)
            elif op == "compare":
                operator = node["operator"]
                if operator not in COMPARE_OPERATORS:
                    raise ExpressionError("INVALID", "unknown compare operator")
                operands = (operator,)
                result = (ValueType.BOOLEAN, DIMENSIONLESS)
        self.instructions.append(Instruction(op, len(children), operands))
        return result

    # {
    #   "責務": "_same: 全ての値が同じ型と単位かを検査する",
    #   "処理": ["型の一致を調べる", "単位の一致を調べる"],
    #   "引数": {"op": "演算子名", "types": "型と単位の並び"},
    #   "戻り値": {"type": "共通の型と単位"}
    # }
    def _same(
        self, op: str, types: list[tuple[ValueType, str]]
    ) -> tuple[ValueType, str]:
        if len({item[0] for item in types}) != 1:
            raise ExpressionError("INVALID", f"{op} operand types differ")
        if len({item[1] for item in types}) != 1:
            raise ExpressionError("INVALID_UNIT", f"{op} operand units differ")
        return types[0]

    # {
    #   "責務": "_range: minとmaxの範囲を検査する",
    #   "処理": ["有限の数値かを調べる", "大小関係と幅の有限性を調べる"],
    #   "引数": {"node": "ノード", "strict": "min<maxを求めるならTrue"},
    #   "戻り値": {"range": "(min, max)"}
    # }
    def _range(self, node: dict, strict: bool) -> tuple[float, float]:
        low = _finite(node["min"], "min")
        high = _finite(node["max"], "max")
        if low > high or (strict and low == high) or not isfinite(high - low):
            raise ExpressionError("INVALID", "invalid min/max range")
        return low, high


# {
#   "責務": "compile_expr: 式のJSONを検証して評価可能な命令列にする",
#   "処理": ["大きさを制限してJSONを解析する", "型・単位・上限を検査して命令へ変換する"],
#   "引数": {"expression": "式の構文木のJSON文字列またはbytes", "registry": "#761のレジストリスナップショット"},
#   "戻り値": {"compiled": "検証済みの式"},
#   "エラー": {"ExpressionError": "式が不正（INVALID・INVALID_UNIT）または上限超過（CAPACITY）"}
# }
def compile_expr(
    expression: str | bytes, registry: RegistrySnapshot
) -> CompiledEvaluationExpression:
    if not isinstance(registry, RegistrySnapshot):
        raise TypeError("registry must be a RegistrySnapshot")
    compiler = _Compiler(registry)
    value_type, unit = compiler.visit(_parse(expression), 1)
    if len(compiler.instructions) > MAX_INSTRUCTIONS:
        raise ExpressionError("CAPACITY", "expression exceeds 512 instructions")
    return CompiledEvaluationExpression(
        instructions=tuple(compiler.instructions),
        value_type=value_type,
        unit=unit,
        signal_requirements=tuple(compiler.requirements),
        differences=tuple(compiler.differences),
        registry=registry,
    )


# {
#   "責務": "_invalid: 値を持たない拒否結果を作る",
#   "処理": ["値なし・UNKNOWN・理由つきの結果を返す"],
#   "引数": {"reason": "拒否の理由"},
#   "戻り値": {"result": "ValueResult"}
# }
def _invalid(reason: Reason) -> ValueResult:
    return ValueResult(value=None, availability=Availability.UNKNOWN, reason=reason)


# {
#   "責務": "_check_signals: 式が参照する信号を計算前にまとめて検査する",
#   "処理": [
#     "使わない分岐の信号も含め、存在する信号の型・key・単位・契約を調べる",
#     "実結果の評価では予測を拒否する",
#     "session・target・世代の混在を拒否する",
#     "差分の2信号の実体・領域・順序を調べる"
#   ],
#   "引数": {"compiled": "検証済みの式", "signals": "IDから信号への対応", "kind": "評価の種類"},
#   "戻り値": {"reason": "問題があれば理由、なければNone"}
# }
def _check_signals(
    compiled: CompiledEvaluationExpression,
    signals: Mapping[str, EvaluationSignalV2],
    kind: EvaluationKind,
) -> Reason | None:
    epochs: set[tuple[str, str, int, int]] = set()
    for ref, key, unit, signal_kind in compiled.signal_requirements:
        signal = signals.get(ref)
        if signal is None:
            continue
        if not isinstance(signal, EvaluationSignalV2):
            return Reason.INVALID_SIGNAL
        if signal.key != key or signal.kind is not signal_kind:
            return Reason.INVALID_SIGNAL
        if signal.unit != unit:
            return Reason.INVALID_UNIT
        if not evaluate_signal_contract(signal, compiled.registry).accepted:
            return Reason.INVALID_SIGNAL
        if (
            kind is EvaluationKind.ACTUAL
            and signal.availability is Availability.PREDICTED
        ):
            return Reason.PREDICTED_IN_ACTUAL
        epochs.add(
            (
                signal.session_id,
                signal.target_id,
                signal.source_generation,
                signal.run_generation,
            )
        )
    if len(epochs) > 1:
        return Reason.CROSS_EPOCH
    for before_ref, after_ref in compiled.differences:
        before = signals.get(before_ref)
        after = signals.get(after_ref)
        if before is None or after is None:
            continue
        if (before.entity_ref, before.region_ref) != (
            after.entity_ref,
            after.region_ref,
        ):
            return Reason.INVALID_SIGNAL
        if (
            before.frame_sequence is not None
            and after.frame_sequence is not None
            and before.frame_sequence > after.frame_sequence
        ):
            return Reason.INVALID_SIGNAL
    return None


# {
#   "責務": "_from_signal: 1つの信号を計算用の値にする",
#   "処理": ["欠けた信号と未知の信号は値なしにする", "値・経路・信頼度・根拠を引き継ぐ"],
#   "引数": {"signal": "検査済みの信号、または欠けていればNone"},
#   "戻り値": {"result": "ValueResult"}
# }
def _from_signal(signal: EvaluationSignalV2 | None) -> ValueResult:
    if signal is None:
        return _invalid(Reason.UNKNOWN_INPUT)
    if signal.value is None:
        return ValueResult(
            value=None,
            availability=signal.availability,
            evidence_refs=signal.evidence_refs,
            reason=Reason.UNKNOWN_INPUT,
        )
    value = signal.value if type(signal.value) is bool else float(signal.value)
    return ValueResult(
        value=value,
        availability=signal.availability,
        confidence_kind=signal.confidence_kind,
        confidence=signal.confidence,
        evidence_refs=signal.evidence_refs,
    )


# {
#   "責務": "_merge: 寄与した値の経路・信頼度・根拠を弱い側へ合成する",
#   "処理": [
#     "根拠を持たない定数は信頼度の合成から除く",
#     "未知があれば値なしにする",
#     "経路は最も弱いものにする",
#     "信頼度は未評価があれば未評価、それ以外は最小値でHEURISTIC以下にする"
#   ],
#   "引数": {"value": "演算結果。分からなければNone", "parts": "寄与した値", "reason": "値がない時の理由"},
#   "戻り値": {"result": "ValueResult"}
# }
def _merge(
    value: float | bool | None,
    parts: Sequence[ValueResult],
    reason: Reason = Reason.UNKNOWN_INPUT,
) -> ValueResult:
    refs = tuple(dict.fromkeys(ref for part in parts for ref in part.evidence_refs))
    fallback = any(part.fallback_used for part in parts)
    availabilities = {part.availability for part in parts}
    # 定数は経路がNone。
    availabilities.discard(None)
    if value is None:
        only_unobservable = Availability.UNKNOWN not in availabilities and (
            Availability.UNOBSERVABLE in availabilities
        )
        return ValueResult(
            value=None,
            availability=Availability.UNOBSERVABLE
            if only_unobservable
            else Availability.UNKNOWN,
            evidence_refs=refs,
            reason=reason,
            fallback_used=fallback,
        )
    availability = None
    for level in (Availability.PREDICTED, Availability.INFERRED, Availability.OBSERVED):
        if level in availabilities:
            availability = level
            break
    sourced = [part for part in parts if part.availability is not None]
    kind = ConfidenceKind.UNASSESSED
    confidence = None
    if sourced and all(
        part.confidence_kind is not ConfidenceKind.UNASSESSED for part in sourced
    ):
        kind = ConfidenceKind.HEURISTIC
        confidence = min(part.confidence for part in sourced)
    return ValueResult(
        value=value,
        availability=availability,
        confidence_kind=kind,
        confidence=confidence,
        evidence_refs=refs,
        fallback_used=fallback,
    )


# {
#   "責務": "_arithmetic: 値がそろった数値演算と比較を計算する",
#   "処理": ["演算子ごとに計算する"],
#   "引数": {"instruction": "命令", "values": "子の値"},
#   "戻り値": {"value": "計算結果。非有限になり得る"}
# }
def _arithmetic(instruction: Instruction, values: list) -> float | bool:
    opcode = instruction.opcode
    if opcode == "add":
        return sum(values)
    if opcode == "multiply":
        product = 1.0
        for value in values:
            product *= value
        return product
    if opcode == "min":
        return min(values)
    if opcode == "max":
        return max(values)
    if opcode == "negate":
        return -values[0]
    if opcode == "abs":
        return abs(values[0])
    if opcode == "clamp":
        low, high = instruction.operands
        return min(max(values[0], low), high)
    if opcode == "normalize":
        low, high, clip = instruction.operands
        scaled = (values[0] - low) / (high - low) * 2.0 - 1.0
        # clipで非有限値を隠さないよう、有限の時だけ丸める。
        if clip and isfinite(scaled):
            return min(max(scaled, -1.0), 1.0)
        return scaled
    left, right = values
    operator = instruction.operands[0]
    if operator == ">=":
        return left >= right
    if operator == ">":
        return left > right
    if operator == "==":
        return left == right
    if operator == "<":
        return left < right
    return left <= right


# {
#   "責務": "_apply: 子の値へ1命令を適用する",
#   "処理": [
#     "ifは条件で分岐を選び、条件が未知なら両分岐が同じ値の時だけ採用する",
#     "select_unknownは未知の時だけ代替値を使い、低い証拠として印を付ける",
#     "それ以外は未知を伝播し、非有限の結果を拒否する"
#   ],
#   "引数": {"instruction": "命令", "parts": "子の値"},
#   "戻り値": {"result": "ValueResult。非有限ならNone"}
# }
def _apply(instruction: Instruction, parts: list[ValueResult]) -> ValueResult | None:
    if instruction.opcode == "if":
        condition, then, otherwise = parts
        if condition.value is not None:
            chosen = then if condition.value else otherwise
            return _merge(chosen.value, (condition, chosen), chosen.reason)
        same = then.value is not None and then.value == otherwise.value
        return _merge(
            then.value if same else None,
            (then, otherwise) if same else (condition, then, otherwise),
            Reason.UNKNOWN_CONDITION,
        )
    if instruction.opcode == "select_unknown":
        first, fallback = parts
        if first.value is not None:
            return first
        merged = _merge(fallback.value, (first, fallback), fallback.reason)
        if fallback.value is None:
            return merged
        predicted = Availability.PREDICTED in (
            first.availability,
            fallback.availability,
        )
        return ValueResult(
            value=fallback.value,
            availability=Availability.PREDICTED if predicted else Availability.INFERRED,
            evidence_refs=merged.evidence_refs,
            fallback_used=True,
        )
    values = [part.value for part in parts]
    if any(value is None for value in values):
        cause = next(part.reason for part in parts if part.value is None)
        return _merge(None, parts, cause)
    result = _arithmetic(instruction, values)
    if not isfinite(result):
        return None
    return _merge(result, parts)


# {
#   "責務": "evaluate: 検証済みの式を信号に対して副作用なく評価する",
#   "処理": [
#     "件数と参照信号をまとめて検査し、不正なら値なしで返す",
#     "命令列をスタックで順に実行する",
#     "仮定の評価は予測とし、根拠の信号がない実結果は推測とする"
#   ],
#   "引数": {
#     "compiled": "compile_exprの結果",
#     "signals": "IDから信号への対応。signalノードのIDはkeyと同じ",
#     "kind": "ACTUALまたはHYPOTHETICAL"
#   },
#   "戻り値": {"result": "ValueResult。欠測や不正は値がNone"},
#   "エラー": {"TypeError": "引数の型が不正なとき"}
# }
def evaluate(
    compiled: CompiledEvaluationExpression,
    signals: Mapping[str, EvaluationSignalV2],
    kind: EvaluationKind,
) -> ValueResult:
    if not isinstance(compiled, CompiledEvaluationExpression):
        raise TypeError("compiled must be a CompiledEvaluationExpression")
    if not isinstance(signals, Mapping) or not isinstance(kind, EvaluationKind):
        raise TypeError("signals must be a mapping and kind an EvaluationKind")
    if len(signals) > MAX_SIGNALS_PER_STEP:
        return _invalid(Reason.CAPACITY)
    problem = _check_signals(compiled, signals, kind)
    if problem is not None:
        return _invalid(problem)
    stack: list[ValueResult] = []
    for instruction in compiled.instructions:
        if instruction.opcode == "constant":
            stack.append(ValueResult(value=instruction.operands[0], availability=None))
        elif instruction.opcode == "signal":
            stack.append(_from_signal(signals.get(instruction.operands[0])))
        elif instruction.opcode == "difference":
            before, after = (
                _from_signal(signals.get(ref)) for ref in instruction.operands
            )
            value = None
            if before.value is not None and after.value is not None:
                value = after.value - before.value
                if not isfinite(value):
                    return _invalid(Reason.NUMERIC_OVERFLOW)
            stack.append(_merge(value, (before, after)))
        else:
            parts = stack[-instruction.arity :]
            del stack[-instruction.arity :]
            result = _apply(instruction, parts)
            if result is None:
                return _invalid(Reason.NUMERIC_OVERFLOW)
            stack.append(result)
    result = stack[0]
    if result.value is None:
        return result
    availability = result.availability
    if kind is EvaluationKind.HYPOTHETICAL:
        availability = Availability.PREDICTED
    elif availability is None:
        availability = Availability.INFERRED
    return ValueResult(
        value=result.value,
        availability=availability,
        confidence_kind=result.confidence_kind,
        confidence=result.confidence,
        evidence_refs=result.evidence_refs,
        fallback_used=result.fallback_used,
    )


# {
#   "責務": "evaluate_step: 1 stepの複数の式を上限つきで評価する",
#   "処理": ["式の数が上限以内かを調べる", "超えたら一部だけ評価せず例外にする", "順に評価する"],
#   "引数": {"expressions": "検証済みの式の並び", "signals": "IDから信号への対応", "kind": "評価の種類"},
#   "戻り値": {"results": "式と同じ順のValueResult"},
#   "エラー": {"ExpressionError": "式の数が128を超えるとき（CAPACITY）"}
# }
def evaluate_step(
    expressions: Sequence[CompiledEvaluationExpression],
    signals: Mapping[str, EvaluationSignalV2],
    kind: EvaluationKind,
) -> tuple[ValueResult, ...]:
    if len(expressions) > MAX_EXPRESSIONS_PER_STEP:
        raise ExpressionError("CAPACITY", "more than 128 expressions in one step")
    return tuple(evaluate(expression, signals, kind) for expression in expressions)
