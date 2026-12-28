"""INTENT・HESITATION・EXPECTATION・REACTIONの版つきExpressionEventの型と検証（Issue #587）。

Eventは読み取り専用の記録であり、判断・実行の権限を持たない。画面の生テキストや
内部の推論は受け取らず、識別子と有界な数値だけを持つ。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
import re
from typing import Mapping

# {
#   "責務": "ExpressionEventのschema版",
#   "用途": "保存・表示時の版の照合に使う"
# }
EXPRESSION_EVENT_SCHEMA = "expression-event/v1"

# {
#   "責務": "1件のEventが持つprovenanceの上限",
#   "用途": "根拠の列が無制限に膨らむのを防ぐ"
# }
MAX_PROVENANCE_ITEMS = 8

# {
#   "責務": "Eventの最大ターン番号",
#   "用途": "不正な大きな値を拒否する"
# }
MAX_TURN = 1_000_000

# {
#   "責務": "識別子（action・goal・expected_outcome・provenance）の形式",
#   "用途": "画面の文字や自由文が文言へ入るのを防ぐ。小文字・数字・_のみ、先頭は英小文字"
# }
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# {
#   "責務": "snapshot識別子の形式",
#   "用途": "英数字・_・-のみの64字以下に限る"
# }
_SNAPSHOT_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


# {
#   "責務": "Eventの種類（message type）を表す",
#   "フィールド": {
#     "INTENT": "次に選ぼうとしている行動",
#     "HESITATION": "判断に迷っている状態",
#     "EXPECTATION": "行動の後に期待する結果",
#     "REACTION": "結果を見た後の反応"
#   }
# }
class ExpressionKind(Enum):
    INTENT = "intent"
    HESITATION = "hesitation"
    EXPECTATION = "expectation"
    REACTION = "reaction"


# {
#   "責務": "文言生成の動作モードを表す",
#   "フィールド": {
#     "OFF": "文言を作らない（Game Decision/Actionへ影響しない）",
#     "TEMPLATE": "固定Templateから文言を作る（Modelは使わない）"
#   }
# }
class ExpressionMode(Enum):
    OFF = "off"
    TEMPLATE = "template"


# {
#   "責務": "identifierの形式を検証する",
#   "処理": [
#     "1: 文字列でなければ拒否する",
#     "2: 識別子の形式に一致しなければ拒否する"
#   ],
#   "引数": {
#     "name": "検証する項目名（エラー文に使う）",
#     "value": "検証する値"
#   },
#   "戻り値": "検証済みの値",
#   "エラー": "形式が不正なら ValueError"
# }
def _check_identifier(name: str, value: object) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{name} must be a lowercase identifier")
    return value


# {
#   "責務": "ExpressionEventを1件表す読み取り専用の記録",
#   "フィールド": {
#     "kind": "message typeであるExpressionKind",
#     "snapshot_id": "判断時のsnapshotの識別子",
#     "turn": "ゲーム内のターン番号（0以上）",
#     "action": "選択されたActionの識別子",
#     "uncertainty": "不確かさ（0以上1以下の有限値）",
#     "goal": "目標の識別子",
#     "expected_outcome": "期待する結果の識別子",
#     "provenance": "根拠の識別子の列（上限あり）"
#   }
# }
@dataclass(frozen=True)
class ExpressionEvent:
    kind: ExpressionKind
    snapshot_id: str
    turn: int
    action: str
    uncertainty: float
    goal: str
    expected_outcome: str
    provenance: tuple[str, ...]

    # {
    #   "責務": "作成直後の値の完全性を検証する",
    #   "処理": [
    #     "1: kindの型を確認する",
    #     "2: snapshot_idとturnを確認する",
    #     "3: 識別子とprovenanceの形式と個数を確認する",
    #     "4: uncertaintyが有限の0〜1かを確認する"
    #   ],
    #   "引数": {"self": "検証対象のEvent"},
    #   "戻り値": [],
    #   "エラー": "いずれかが不正なら ValueError"
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.kind, ExpressionKind):
            raise ValueError("kind must be an ExpressionKind")
        if not isinstance(self.snapshot_id, str) or not _SNAPSHOT_ID.fullmatch(
            self.snapshot_id
        ):
            raise ValueError("snapshot_id must be a short safe identifier")
        if (
            isinstance(self.turn, bool)
            or not isinstance(self.turn, int)
            or not 0 <= self.turn <= MAX_TURN
        ):
            raise ValueError("turn must be an integer in range")
        _check_identifier("action", self.action)
        _check_identifier("goal", self.goal)
        _check_identifier("expected_outcome", self.expected_outcome)
        if (
            isinstance(self.uncertainty, bool)
            or not isinstance(self.uncertainty, (int, float))
            or not math.isfinite(self.uncertainty)
            or not 0.0 <= self.uncertainty <= 1.0
        ):
            raise ValueError("uncertainty must be a finite value in [0, 1]")
        if not isinstance(self.provenance, tuple):
            raise ValueError("provenance must be a tuple")
        if len(self.provenance) > MAX_PROVENANCE_ITEMS:
            raise ValueError("provenance exceeds the item limit")
        for item in self.provenance:
            _check_identifier("provenance item", item)

    # {
    #   "責務": "Eventを保存・表示用の版つき辞書へ変換する",
    #   "処理": [
    #     "1: 列挙値を文字列に変換する",
    #     "2: schemaと全フィールドを辞書に入れる"
    #   ],
    #   "引数": {"self": "変換対象のEvent"},
    #   "戻り値": {"result": "expression-event/v1の辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "schema": EXPRESSION_EVENT_SCHEMA,
            "kind": self.kind.value,
            "snapshot_id": self.snapshot_id,
            "turn": self.turn,
            "action": self.action,
            "uncertainty": float(self.uncertainty),
            "goal": self.goal,
            "expected_outcome": self.expected_outcome,
            "provenance": list(self.provenance),
        }


# {
#   "責務": "版と項目が揃った辞書からExpressionEventを作る（未知の値は拒否する）",
#   "処理": [
#     "1: schema版が一致するか確認する",
#     "2: 必須項目だけを許可し、余分な項目を拒否する",
#     "3: kindを列挙値へ変換する（未知の値は拒否）",
#     "4: ExpressionEventを作り、その検証に任せる"
#   ],
#   "引数": {"data": "to_dictの形式の辞書"},
#   "戻り値": {"result": "検証済みのExpressionEvent"},
#   "エラー": "Mappingでない・版・項目・値が不正なら ValueError"
# }
def expression_event_from_dict(data: Mapping[str, object]) -> ExpressionEvent:
    if not isinstance(data, Mapping):
        raise ValueError("expression event must be a mapping")
    expected_keys = {
        "schema",
        "kind",
        "snapshot_id",
        "turn",
        "action",
        "uncertainty",
        "goal",
        "expected_outcome",
        "provenance",
    }
    if set(data.keys()) != expected_keys:
        raise ValueError("expression event has missing or extra fields")
    if data["schema"] != EXPRESSION_EVENT_SCHEMA:
        raise ValueError("unsupported expression event schema")
    try:
        kind = ExpressionKind(data["kind"])
    except (TypeError, ValueError) as error:
        raise ValueError("unknown expression kind") from error
    provenance = data["provenance"]
    if not isinstance(provenance, list):
        raise ValueError("provenance must be a list")
    return ExpressionEvent(
        kind=kind,
        snapshot_id=data["snapshot_id"],  # type: ignore[arg-type]
        turn=data["turn"],  # type: ignore[arg-type]
        action=data["action"],  # type: ignore[arg-type]
        uncertainty=data["uncertainty"],  # type: ignore[arg-type]
        goal=data["goal"],  # type: ignore[arg-type]
        expected_outcome=data["expected_outcome"],  # type: ignore[arg-type]
        provenance=tuple(provenance),
    )
