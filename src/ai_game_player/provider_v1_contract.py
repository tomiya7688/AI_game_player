"""Provider API v1の本文を、厳しいJSON解析とschemaの写しで検査する（Issue #239）。

設計: doc/design/issue-239-provider-client.md
schemaで使うkeywordだけを解釈し、未知のkeywordは拒否する。通信と保存はしない。
"""

from __future__ import annotations

from datetime import datetime
import json
import math
import re

from ai_game_player.provider_v1_schemas import SCHEMAS

HEALTH_PATH = "/kadoka/v1/health"
CAPABILITIES_PATH = "/kadoka/v1/capabilities"
MODELS_PATH = "/kadoka/v1/models"
INFERENCE_PATH = "/kadoka/v1/inference"
CANCEL_PATH = "/kadoka/v1/cancel"
MAX_MESSAGE_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 64
ERROR_CODES = frozenset(
    SCHEMAS["inference_response"]["properties"]["error"]["properties"]["code"]["enum"]
)

_KEYWORDS = frozenset(
    "$defs $ref additionalProperties allOf const contentEncoding enum exclusiveMinimum"
    " format if items maxItems maxLength maximum minItems minLength minimum not oneOf"
    " pattern properties required then type uniqueItems".split()
)
_DATE_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-](?:[01]\d|2[0-3]):[0-5]\d)"
)


# {
#   "責務": "本文が契約に合わないことを表す。値そのものは文言に含めない",
#   "フィールド": {}
# }
class ContractViolation(ValueError):
    pass


# {
#   "責務": "UTF-8のJSON本文を厳しく解析する",
#   "処理": ["重複キーと非有限の数を拒否する", "深すぎる入れ子を拒否する"],
#   "引数": {"raw": "本文のbytes"},
#   "戻り値": {"value": "解析した値。不正ならContractViolation"}
# }
def parse_json(raw: bytes) -> object:
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_number,
            parse_float=_finite_float,
        )
    except (ValueError, RecursionError):
        raise ContractViolation("JSONが不正です") from None
    pending = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if depth > MAX_JSON_DEPTH:
            raise ContractViolation("JSONの入れ子が深すぎます")
        if isinstance(item, (dict, list)):
            children = item.values() if isinstance(item, dict) else item
            pending.extend((child, depth + 1) for child in children)
    return value


# {
#   "責務": "値をJSONの本文にする",
#   "処理": ["非有限の数とJSONでない型を拒否する"],
#   "引数": {"value": "値"},
#   "戻り値": {"raw": "UTF-8のbytes。不正ならContractViolation"}
# }
def encode_json(value: object) -> bytes:
    try:
        text = json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
        return text.encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise ContractViolation("JSONにできない値です") from None


# {
#   "責務": "本文がv1の指定の種類に合うかを検査する",
#   "処理": ["schemaの写しで検査する"],
#   "引数": {"kind": "schema名（例: inference_request）", "data": "解析した値"},
#   "戻り値": []
# }
def validate_message(kind: str, data: object) -> None:
    schema = SCHEMAS[kind]
    _check(schema, data, schema)


# {
#   "責務": "重複キーのないobjectを作る",
#   "処理": ["キーの重複を調べる"],
#   "引数": {"pairs": "キーと値の組"},
#   "戻り値": {"object": "辞書"}
# }
def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ContractViolation("キーが重複しています")
    return result


# {
#   "責務": "NaNとInfinityを拒否する",
#   "処理": ["常に例外にする"],
#   "引数": {"text": "定数の表記"},
#   "戻り値": []
# }
def _reject_number(text: str) -> None:
    raise ContractViolation("非有限の数は使えません")


# {
#   "責務": "有限の小数だけを受け付ける",
#   "処理": ["変換して有限かを調べる"],
#   "引数": {"text": "数の表記"},
#   "戻り値": {"number": "有限の小数"}
# }
def _finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ContractViolation("非有限の数は使えません")
    return number


# {
#   "責務": "値がJSON Schemaの型に合うかを判定する",
#   "処理": ["boolは数として扱わない", "小数は整数として扱わない"],
#   "引数": {"name": "型名", "value": "値"},
#   "戻り値": {"matched": "合えばTrue"}
# }
def _is_type(name: str, value: object) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name in ("integer", "number"):
        kinds = int if name == "integer" else (int, float)
        return isinstance(value, kinds) and not isinstance(value, bool)
    return isinstance(value, {"object": dict, "array": list, "string": str}[name])


# {
#   "責務": "部分schemaに合うかを真偽で返す",
#   "処理": ["検査して例外を真偽にする"],
#   "引数": {"schema": "部分schema", "value": "値", "root": "参照の起点"},
#   "戻り値": {"matched": "合えばTrue"}
# }
def _matches(schema: dict, value: object, root: dict) -> bool:
    try:
        _check(schema, value, root)
    except ContractViolation:
        return False
    return True


# {
#   "責務": "1つの値を部分schemaで検査する",
#   "処理": ["組合せのkeywordを調べる", "型ごとの制約を調べる", "子をたどる"],
#   "引数": {"schema": "部分schema", "value": "値", "root": "参照の起点"},
#   "戻り値": []
# }
def _check(schema: dict, value: object, root: dict) -> None:
    if not _KEYWORDS.issuperset(schema):
        raise ContractViolation("未対応のschemaのkeywordです")
    if "$ref" in schema:
        _check(root["$defs"][schema["$ref"].rsplit("/", 1)[-1]], value, root)
    types = schema.get("type")
    if types is not None:
        names = [types] if isinstance(types, str) else types
        if not any(_is_type(name, value) for name in names):
            raise ContractViolation("型が違います")
    # constとenumは型も一致させる（Trueと1を区別する）
    allowed = [schema["const"]] if "const" in schema else schema.get("enum")
    if allowed is not None and not any(
        type(value) is type(item) and value == item for item in allowed
    ):
        raise ContractViolation("許されない値です")
    for child in schema.get("allOf", ()):
        _check(child, value, root)
    if "oneOf" in schema:
        if sum(_matches(child, value, root) for child in schema["oneOf"]) != 1:
            raise ContractViolation("oneOfに合いません")
    if "not" in schema and _matches(schema["not"], value, root):
        raise ContractViolation("禁止された組合せです")
    if "if" in schema and _matches(schema["if"], value, root):
        _check(schema.get("then", {}), value, root)
    if isinstance(value, dict):
        _check_object(schema, value, root)
    elif isinstance(value, list):
        _check_array(schema, value, root)
    elif isinstance(value, str):
        _check_string(schema, value)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if (
            ("minimum" in schema and value < schema["minimum"])
            or ("maximum" in schema and value > schema["maximum"])
            or ("exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"])
        ):
            raise ContractViolation("範囲外の数です")


# {
#   "責務": "objectの必須・追加キー・子を検査する",
#   "処理": ["必須キーを調べる", "追加キーの可否を調べる", "子をたどる"],
#   "引数": {"schema": "部分schema", "value": "辞書", "root": "参照の起点"},
#   "戻り値": []
# }
def _check_object(schema: dict, value: dict, root: dict) -> None:
    if any(key not in value for key in schema.get("required", ())):
        raise ContractViolation("必須のキーがありません")
    properties = schema.get("properties", {})
    if schema.get("additionalProperties") is False and set(value) - set(properties):
        raise ContractViolation("未知のキーがあります")
    for key, child in properties.items():
        if key in value:
            _check(child, value[key], root)


# {
#   "責務": "arrayの件数・重複・要素を検査する",
#   "処理": ["件数を調べる", "重複を調べる", "要素をたどる"],
#   "引数": {"schema": "部分schema", "value": "配列", "root": "参照の起点"},
#   "戻り値": []
# }
def _check_array(schema: dict, value: list, root: dict) -> None:
    if (
        not schema.get("minItems", 0)
        <= len(value)
        <= schema.get("maxItems", len(value))
    ):
        raise ContractViolation("件数が範囲外です")
    if schema.get("uniqueItems"):
        if len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            raise ContractViolation("要素が重複しています")
    if "items" in schema:
        for item in value:
            _check(schema["items"], item, root)


# {
#   "責務": "文字列の長さ・形・日時を検査する",
#   "処理": ["長さを調べる", "patternは全体一致で調べる", "date-timeを解析する"],
#   "引数": {"schema": "部分schema", "value": "文字列"},
#   "戻り値": []
# }
def _check_string(schema: dict, value: str) -> None:
    if (
        not schema.get("minLength", 0)
        <= len(value)
        <= schema.get("maxLength", len(value))
    ):
        raise ContractViolation("文字列の長さが範囲外です")
    pattern = schema.get("pattern")
    if pattern and not re.fullmatch(pattern.removeprefix("^").removesuffix("$"), value):
        raise ContractViolation("文字列の形が違います")
    if schema.get("format") == "date-time":
        try:
            if not _DATE_TIME.fullmatch(value):
                raise ValueError
            datetime.fromisoformat(value[:19])
        except ValueError:
            raise ContractViolation("日時の形が違います") from None
