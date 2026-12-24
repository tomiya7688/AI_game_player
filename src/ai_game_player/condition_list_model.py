"""Session終了・再起動条件のversioned listを表す型と、読込時の検証。

設計: doc/design/issue-384-condition-list.md
読込は fail-loud である。問題のある rule を黙って無視せず、全問題をまとめて ConditionListError で返す。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

# {
#   "責務": "SCHEMA_VERSION: 読込と保存で受け付けるcondition listのschema version"
# }
SCHEMA_VERSION = 1
# 入力JSONの上限（UTF-8のバイト数）。超えた入力は解析せずに拒否する。
MAX_TEXT_BYTES = 65536
# rule数の上限。
MAX_RULES = 64
# rule_id の上限（文字数）。
MAX_ID_LENGTH = 64
# display_name の上限（文字数）。
MAX_DISPLAY_NAME_LENGTH = 80
# outcome_status の値の上限（文字数）。
MAX_STATUS_LENGTH = 32
# priority の範囲。小さいほど先に評価して採用される。
MIN_PRIORITY = 0
MAX_PRIORITY = 1000
DEFAULT_PRIORITY = 500
# persistence_frames と release_frames の範囲。
MAX_FRAMES = 100
# cooldown_seconds と経過時間条件の上限（秒）。
MAX_COOLDOWN_SECONDS = 86400.0
MAX_ELAPSED_SECONDS = 86400.0
# steps_at_least の上限。
MAX_STEPS = 1_000_000_000
# 外部 matcher の既定値。deterministic は確定扱いのため既定 1.0 と 1 フレームにする。
EXTERNAL_DEFAULT_MIN_CONFIDENCE = 0.8
EXTERNAL_DEFAULT_PERSISTENCE_FRAMES = 3
# 曖昧判定（外部 matcher）が COMPLETE / RESTART_APP を発火させるための最小の連続フレーム数。
EXTERNAL_MIN_PERSISTENCE_FOR_TERMINAL_ACTION = 2

# 有効な rule_id の形式（英小文字始まり、英小文字・数字・アンダースコア）。
RULE_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*")


# {
#   "フィールド": "列挙値（COMPLETE、STOP、RESTART_SESSION、RESTART_APP）のみ",
#   "責務": "ConditionAction: 条件成立時に採る行動。COMPLETE と STOP は別の行動として区別する"
# }
class ConditionAction(str, Enum):
    # 目的達成としてSessionを終了する。
    COMPLETE = "COMPLETE"
    # 完了扱いにせずに停止する。
    STOP = "STOP"
    # 同一targetでSession runtimeを作り直す。
    RESTART_SESSION = "RESTART_SESSION"
    # 対象アプリを安全に再起動して新Sessionへ移る。
    RESTART_APP = "RESTART_APP"


# {
#   "フィールド": "列挙値（信号の名前と対応）のみ",
#   "責務": "ConditionKind: 条件の種類。信号の名前と1対1に対応する"
# }
class ConditionKind(str, Enum):
    PROCESS_EXITED = "process_exited"
    WINDOW_LOST = "window_lost"
    OUTCOME_STATUS = "outcome_status"
    ELAPSED_AT_LEAST = "elapsed_at_least"
    STEPS_AT_LEAST = "steps_at_least"
    MANUAL_COMPLETION = "manual_completion"
    MATCHER = "matcher"


# {
#   "責務": "MatchResult: deterministicな判定と外部matcherの判定を同じ形で表す共通契約",
#   "フィールド": {
#     "matched": "一致したか。判定できない時は None",
#     "confidence": "判定の確信度（0以上1以下の有限な数）",
#     "evidence": "判定の根拠の説明（評価時に200文字以内へ切り詰める）"
#   },
#   "補足": "matched が None、または confidence が範囲外・NaN の時は、評価側で不成立として扱う（fail-closed）"
# }
@dataclass(frozen=True)
class MatchResult:
    matched: bool | None
    confidence: float
    evidence: str = ""


# {
#   "責務": "ConditionSpec: 1つの条件の種類と値。種類に必要な値だけを持つ",
#   "フィールド": {
#     "kind": "条件の種類",
#     "status": "outcome_status の一致させる値",
#     "seconds": "elapsed_at_least の秒数",
#     "steps": "steps_at_least の Step 数",
#     "matcher_id": "matcher の識別子",
#     "deterministic": "matcher が確定的な信号か（true なら confidence を 1.0 とみなす）",
#     "expect": "matcher の matched がこの値と一致すれば成立とする"
#   }
# }
@dataclass(frozen=True)
class ConditionSpec:
    kind: ConditionKind
    status: str | None = None
    seconds: float | None = None
    steps: int | None = None
    matcher_id: str | None = None
    deterministic: bool = False
    expect: bool = True


# {
#   "責務": "ConditionRule: 条件、成立時の行動、優先度、連続確認と冷却の設定を1件にまとめた規則",
#   "フィールド": {
#     "rule_id": "規則の一意な識別子",
#     "display_name": "利用者に見せる名前",
#     "enabled": "false なら評価しない",
#     "when": "条件（ConditionSpec）",
#     "then": "成立時の行動（ConditionAction）",
#     "priority": "小さいほど先に採用される",
#     "min_confidence": "matcher の確信度の下限",
#     "persistence_frames": "成立が連続してこの回数に達したら発火する",
#     "release_frames": "発火後に不成立が連続してこの回数に達したら再び発火できる",
#     "cooldown_seconds": "発火後、この秒数は再び発火しない"
#   }
# }
@dataclass(frozen=True)
class ConditionRule:
    rule_id: str
    display_name: str
    enabled: bool
    when: ConditionSpec
    then: ConditionAction
    priority: int
    min_confidence: float
    persistence_frames: int
    release_frames: int
    cooldown_seconds: float


# {
#   "責務": "ConditionList: schema versionつきの順序付きrule一覧",
#   "フィールド": {
#     "schema_version": "読み込んだ schema version（現行は1）",
#     "rules": "入力順の rule 一覧（評価時は priority と入力順で並べ直す）"
#   }
# }
@dataclass(frozen=True)
class ConditionList:
    schema_version: int = SCHEMA_VERSION
    rules: tuple[ConditionRule, ...] = field(default_factory=tuple)


# {
#   "責務": "ConditionListError: condition listの読込・検証で見つかった全問題を利用者へ明示する",
#   "フィールド": {
#     "problems": "見つかった問題の説明（位置を含む）。空にはならない"
#   }
# }
class ConditionListError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        self.problems: tuple[str, ...] = tuple(problems)
        super().__init__("; ".join(self.problems))


# {
#   "責務": "_reject_duplicate_keys: JSONオブジェクトの重複キーを拒否する",
#   "処理": "同じキーが2回出たら ValueError にする。通常のキーは dict にそのまま入れる。",
#   "引数": "pairs: JSONオブジェクトの (キー, 値) の列",
#   "戻り値": "dict[str, Any]: 重複のない辞書"
# }
def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重複したキーです: {key}")
        result[key] = value
    return result


# {
#   "責務": "_is_number: 値が有限な数（bool を除く）かを判定する",
#   "処理": "bool は数として扱わない。int は桁数によらず数として受理する（float へ変換しないので桁あふれしない）。float は NaN と無限大を除く。",
#   "引数": "value: 判定する値",
#   "戻り値": "bool: 有限な数なら True"
# }
def _is_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


# {
#   "責務": "_check_text: 文字列の必須項目を確認し、問題があれば問題一覧へ追加する",
#   "処理": "文字列でなければ、空（前後の空白を除く）なら、上限を超えれば問題を追加する。",
#   "引数": "value: 確認する値, path: 問題の位置, limit: 文字数の上限, problems: 問題一覧",
#   "戻り値": "bool: 問題がなければ True"
# }
def _check_text(value: object, path: str, limit: int, problems: list[str]) -> bool:
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{path}: 空でない文字列が必要です")
        return False
    if len(value) > limit:
        problems.append(f"{path}: {limit} 文字以内にしてください")
        return False
    return True


# {
#   "責務": "_check_keys: オブジェクトのキーが許可された集合に収まるかを確認する",
#   "処理": "必須キーの欠落と、許可されていない追加キーを問題として記録する。",
#   "引数": "raw: 確認するオブジェクト, path: 位置, required: 必須キー, optional: 任意キー, problems: 問題一覧",
#   "戻り値": "bool: 問題がなければ True"
# }
def _check_keys(
    raw: Mapping[str, Any],
    path: str,
    required: frozenset[str],
    optional: frozenset[str],
    problems: list[str],
) -> bool:
    ok = True
    for key in sorted(key for key in required if key not in raw):
        problems.append(f"{path}: 必須キー '{key}' がありません")
        ok = False
    allowed = required | optional
    for key in sorted(str(key) for key in raw if key not in allowed):
        problems.append(f"{path}: 未知のキー '{key}' は使えません")
        ok = False
    return ok


# {
#   "責務": "_parse_when: 条件のオブジェクトを ConditionSpec へ変換し、値を検証する",
#   "処理": "kind ごとに使えるキーを決め、値の範囲を確認する。matcher の既定値は deterministic に応じて決める。",
#   "引数": "raw: 条件のオブジェクト, path: 位置, problems: 問題一覧",
#   "戻り値": "ConditionSpec | None: 問題があれば None"
# }
def _parse_when(raw: object, path: str, problems: list[str]) -> ConditionSpec | None:
    if not isinstance(raw, dict):
        problems.append(f"{path}: オブジェクトが必要です")
        return None
    kind_value = raw.get("kind")
    try:
        kind = ConditionKind(kind_value)
    except ValueError:
        problems.append(f"{path}.kind: 未知の条件種別です: {kind_value!r}")
        return None
    base = frozenset({"kind"})
    if kind in (
        ConditionKind.PROCESS_EXITED,
        ConditionKind.WINDOW_LOST,
        ConditionKind.MANUAL_COMPLETION,
    ):
        if not _check_keys(raw, path, base, frozenset(), problems):
            return None
        return ConditionSpec(kind=kind)
    if kind is ConditionKind.OUTCOME_STATUS:
        if not _check_keys(raw, path, base | {"status"}, frozenset(), problems):
            return None
        if not _check_text(
            raw["status"], f"{path}.status", MAX_STATUS_LENGTH, problems
        ):
            return None
        return ConditionSpec(kind=kind, status=raw["status"])
    if kind is ConditionKind.ELAPSED_AT_LEAST:
        if not _check_keys(raw, path, base | {"seconds"}, frozenset(), problems):
            return None
        seconds = raw["seconds"]
        if not _is_number(seconds) or not 0 <= seconds <= MAX_ELAPSED_SECONDS:
            problems.append(
                f"{path}.seconds: 0 以上 {MAX_ELAPSED_SECONDS} 以下の数が必要です"
            )
            return None
        return ConditionSpec(kind=kind, seconds=float(seconds))
    if kind is ConditionKind.STEPS_AT_LEAST:
        if not _check_keys(raw, path, base | {"steps"}, frozenset(), problems):
            return None
        steps = raw["steps"]
        if type(steps) is not int or not 0 <= steps <= MAX_STEPS:
            problems.append(f"{path}.steps: 0 以上 {MAX_STEPS} 以下の整数が必要です")
            return None
        return ConditionSpec(kind=kind, steps=steps)
    # 外部または確定的な matcher の条件（matcher_id と expect、deterministic）
    optional = frozenset({"deterministic", "expect"})
    if not _check_keys(raw, path, base | {"matcher_id"}, optional, problems):
        return None
    if (
        not isinstance(raw["matcher_id"], str)
        or not RULE_ID_PATTERN.fullmatch(raw["matcher_id"])
        or len(raw["matcher_id"]) > MAX_ID_LENGTH
    ):
        problems.append(f"{path}.matcher_id: 英小文字で始まる識別子が必要です")
        return None
    deterministic = raw.get("deterministic", False)
    expect = raw.get("expect", True)
    if type(deterministic) is not bool or type(expect) is not bool:
        problems.append(f"{path}: deterministic と expect は true か false が必要です")
        return None
    return ConditionSpec(
        kind=kind,
        matcher_id=raw["matcher_id"],
        deterministic=deterministic,
        expect=expect,
    )


# {
#   "責務": "_bounded_int: 整数の任意項目を範囲つきで読み、既定値を入れる",
#   "処理": "キーが無ければ既定値を返す。bool と範囲外は問題として記録し None を返す。",
#   "引数": "raw: 規則のオブジェクト, key: キー, default: 既定値, low: 下限, high: 上限, path: 位置, problems: 問題一覧",
#   "戻り値": "int | None: 値。問題があれば None"
# }
def _bounded_int(
    raw: Mapping[str, Any],
    key: str,
    default: int,
    low: int,
    high: int,
    path: str,
    problems: list[str],
) -> int | None:
    if key not in raw:
        return default
    value = raw[key]
    if type(value) is not int or not low <= value <= high:
        problems.append(f"{path}.{key}: {low} 以上 {high} 以下の整数が必要です")
        return None
    return value


# {
#   "責務": "_parse_rule: 1件の規則を ConditionRule へ変換し、規則内の矛盾を検出する",
#   "処理": "必須・任意のキーを確認し、既定値を決める。曖昧判定（外部 matcher）が COMPLETE / RESTART_APP を一回の一致で発火させる設定は拒否する。",
#   "引数": "raw: 規則のオブジェクト, path: 位置, problems: 問題一覧",
#   "戻り値": "ConditionRule | None: 問題があれば None"
# }
def _parse_rule(raw: object, path: str, problems: list[str]) -> ConditionRule | None:
    if not isinstance(raw, dict):
        problems.append(f"{path}: オブジェクトが必要です")
        return None
    start = len(problems)
    required = frozenset({"rule_id", "when", "then"})
    optional = frozenset(
        {
            "display_name",
            "enabled",
            "priority",
            "min_confidence",
            "persistence_frames",
            "release_frames",
            "cooldown_seconds",
        }
    )
    # キーの誤りがあっても、独立した他の項目の検証を続けて問題を全件集める。
    _check_keys(raw, path, required, optional, problems)
    rule_id_raw = raw.get("rule_id")
    rule_id_ok = (
        isinstance(rule_id_raw, str)
        and RULE_ID_PATTERN.fullmatch(rule_id_raw) is not None
        and len(rule_id_raw) <= MAX_ID_LENGTH
    )
    if not rule_id_ok:
        problems.append(
            f"{path}.rule_id: 英小文字で始まり {MAX_ID_LENGTH} 文字以内の識別子が必要です"
        )
    rule_id = rule_id_raw if rule_id_ok else None
    display_name: str | None
    if "display_name" in raw:
        display_name = (
            raw["display_name"]
            if _check_text(
                raw["display_name"],
                f"{path}.display_name",
                MAX_DISPLAY_NAME_LENGTH,
                problems,
            )
            else None
        )
    else:
        display_name = rule_id
    enabled: bool | None = raw.get("enabled", True)
    if type(enabled) is not bool:
        problems.append(f"{path}.enabled: true か false が必要です")
        enabled = None
    then: ConditionAction | None = None
    if "then" in raw:
        try:
            then = ConditionAction(raw["then"])
        except ValueError:
            problems.append(f"{path}.then: 未知の行動です: {raw['then']!r}")
    spec: ConditionSpec | None = None
    if "when" in raw:
        spec = _parse_when(raw["when"], f"{path}.when", problems)
    is_external = (
        spec is not None
        and spec.kind is ConditionKind.MATCHER
        and not spec.deterministic
    )
    default_confidence = EXTERNAL_DEFAULT_MIN_CONFIDENCE if is_external else 1.0
    default_persistence = EXTERNAL_DEFAULT_PERSISTENCE_FRAMES if is_external else 1
    priority = _bounded_int(
        raw, "priority", DEFAULT_PRIORITY, MIN_PRIORITY, MAX_PRIORITY, path, problems
    )
    persistence = _bounded_int(
        raw, "persistence_frames", default_persistence, 1, MAX_FRAMES, path, problems
    )
    release = _bounded_int(raw, "release_frames", 1, 1, MAX_FRAMES, path, problems)
    min_confidence: float | None = None
    raw_confidence = raw.get("min_confidence", default_confidence)
    if _is_number(raw_confidence) and 0 <= raw_confidence <= 1:
        min_confidence = float(raw_confidence)
    else:
        problems.append(f"{path}.min_confidence: 0 以上 1 以下の数が必要です")
    cooldown: float | None = None
    raw_cooldown = raw.get("cooldown_seconds", 0.0)
    if _is_number(raw_cooldown) and 0 <= raw_cooldown <= MAX_COOLDOWN_SECONDS:
        cooldown = float(raw_cooldown)
    else:
        problems.append(
            f"{path}.cooldown_seconds: 0 以上 {MAX_COOLDOWN_SECONDS} 以下の数が必要です"
        )
    # 曖昧判定の一回だけの一致で、終了や再起動を発火させない（既定の安全側）。
    if (
        is_external
        and then in (ConditionAction.COMPLETE, ConditionAction.RESTART_APP)
        and persistence is not None
        and persistence < EXTERNAL_MIN_PERSISTENCE_FOR_TERMINAL_ACTION
    ):
        problems.append(
            f"{path}.persistence_frames: 外部 matcher で {then.value} を採るには "
            f"{EXTERNAL_MIN_PERSISTENCE_FOR_TERMINAL_ACTION} 以上が必要です"
        )
    if len(problems) > start:
        return None
    if (
        rule_id is None
        or display_name is None
        or enabled is None
        or then is None
        or spec is None
        or priority is None
        or persistence is None
        or release is None
        or min_confidence is None
        or cooldown is None
    ):
        return None
    return ConditionRule(
        rule_id=rule_id,
        display_name=display_name,
        enabled=enabled,
        when=spec,
        then=then,
        priority=priority,
        min_confidence=min_confidence,
        persistence_frames=persistence,
        release_frames=release,
        cooldown_seconds=cooldown,
    )


# {
#   "責務": "parse_condition_list: JSON文字列を ConditionList へ読み込み、全問題を検証する",
#   "処理": "UTF-8のバイト上限・JSON解析（重複キー拒否、深すぎる入れ子の RecursionError も拒否）・schema version・rule数を確認し、各 rule を検証する。rule_id の重複も検出する。問題が1つでもあれば部分結果を返さない。",
#   "引数": "text: condition list のJSON文字列",
#   "戻り値": "ConditionList: 検証済みの list",
#   "エラー": "ConditionListError: 問題を全件含む"
# }
def parse_condition_list(text: str) -> ConditionList:
    if not isinstance(text, str):
        raise ConditionListError(["入力は文字列が必要です"])
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise ConditionListError(["UTF-8として読めない文字があります"]) from error
    if size > MAX_TEXT_BYTES:
        raise ConditionListError(
            [f"入力は UTF-8 で {MAX_TEXT_BYTES} バイト以内にしてください"]
        )
    try:
        document = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except (ValueError, RecursionError) as error:
        raise ConditionListError([f"JSONとして読めません: {error}"]) from error
    problems: list[str] = []
    if not isinstance(document, dict):
        raise ConditionListError(["トップレベルはオブジェクトが必要です"])
    _check_keys(
        document, "root", frozenset({"schema_version", "rules"}), frozenset(), problems
    )
    version = document.get("schema_version")
    if "schema_version" in document and (
        type(version) is not int or version != SCHEMA_VERSION
    ):
        problems.append(
            f"root.schema_version: 未対応の版です（対応は {SCHEMA_VERSION}）"
        )
    raw_rules = document.get("rules")
    if not isinstance(raw_rules, list):
        problems.append("root.rules: 配列が必要です")
        raise ConditionListError(problems)
    if len(raw_rules) > MAX_RULES:
        problems.append(f"root.rules: {MAX_RULES} 件以内にしてください")
    rules: list[ConditionRule] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_rules):
        rule = _parse_rule(raw, f"rules[{index}]", problems)
        if rule is None:
            continue
        if rule.rule_id in seen:
            problems.append(f"rules[{index}].rule_id: 重複しています: {rule.rule_id}")
        seen.add(rule.rule_id)
        rules.append(rule)
    if problems:
        raise ConditionListError(problems)
    return ConditionList(schema_version=SCHEMA_VERSION, rules=tuple(rules))
