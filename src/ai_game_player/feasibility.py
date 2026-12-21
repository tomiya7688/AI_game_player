from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from ai_game_player.judge_layer import JudgeDeclaration, JudgeLayer, SyncMode


# 操作の種類（Operation）。画面の要素に対してできる操作を表す。


# {
#   "責務": {"Operation": "要素に対してできる操作の種類を定義する。"},
#   "フィールド": {
#     "CLICK": "クリックする（click）",
#     "TYPE_TEXT": "文字を入力する（type_text）",
#     "DRAG": "ドラッグする（drag）",
#     "NONE": "操作を出さない（none）"
#   },
#   "補足": ["意味（それが何を意味するか）は表さない。意味は段階4（#877）の役割。"]
# }
class Operation(Enum):
    CLICK = "click"
    TYPE_TEXT = "type_text"
    DRAG = "drag"
    NONE = "none"


# 観測された要素（ObservedElement）。画面認識の結果を写して渡す、1要素の観測値。


# {
#   "責務": "観測された画面要素1件の識別子・見た目の種類・状態を不変の値として保持する。",
#   "フィールド": {
#     "element_id": "要素の識別子（空文字は不可）",
#     "kind": "要素の種類の観測値（例: button、list_item、text_field）。意味カテゴリではない",
#     "enabled": "操作を受け付ける状態か",
#     "visible": "画面に見えているか"
#   },
#   "補足": ["frozen dataclassのため生成後は変更できない。", "入力の検査は導出の関数が行う。"]
# }
@dataclass(frozen=True)
class ObservedElement:
    element_id: str
    kind: str
    enabled: bool
    visible: bool


# 操作の可否（Feasibility）。1要素について、できる操作とその条件を保持する。


# {
#   "責務": "要素1件について、できる操作の種類と、その操作の条件を不変の値として保持する。",
#   "フィールド": {
#     "element_id": "対象の要素の識別子",
#     "operation": "できる操作の種類（Operation）。操作が無い場合は NONE",
#     "preconditions": "その操作の条件の一覧（例: visible、enabled）。NONE の場合は空の一覧"
#   },
#   "補足": ["意味のフィールドは持たない（#877 の意味カテゴリの役割と分けるため）。"]
# }
@dataclass(frozen=True)
class Feasibility:
    element_id: str
    operation: Operation
    preconditions: tuple[str, ...]


# 種類から操作への対応表。表にない種類は NONE になる。
_OPERATION_BY_KIND: dict[str, Operation] = {
    "button": Operation.CLICK,
    "list_item": Operation.CLICK,
    "text_field": Operation.TYPE_TEXT,
}

# 操作が有効になるための条件。操作が NONE の場合は条件を付けない。
_PRECONDITIONS_FOR_OPERATION: tuple[str, ...] = ("visible", "enabled")


# 関数 _validate_elements は、観測された要素の入力を検査し、違反があれば ValueError にする。


# {
#   "責務": "導出の前に、要素の識別子と種類の入力が不正でないかを検査する。",
#   "処理": ["element_id が空（空白のみを含む）なら ValueError", "element_id が重複したら ValueError", "kind が空（空白のみを含む）なら ValueError", "kind の前後に空白があれば ValueError"],
#   "引数": {"elements": "検査する観測された要素の一覧（ObservedElement の列）"},
#   "戻り値": [],
#   "副作用": [],
#   "エラー": {"ValueError": "element_id の空・重複、kind の空・前後の空白"},
#   "補足": ["非表示・無効の要素も検査対象にする。"]
# }
def _validate_elements(elements: list[ObservedElement]) -> None:
    seen_ids: set[str] = set()
    for element in elements:
        # 空の識別子は要素を特定できないため拒否する。
        if not element.element_id or not element.element_id.strip():
            raise ValueError("element_id が空の要素があります。")
        # 同じ識別子の重複は、どの要素の操作かを決められないため拒否する。
        if element.element_id in seen_ids:
            raise ValueError(f"element_id が重複しています: {element.element_id!r}")
        seen_ids.add(element.element_id)
        # 空の種類は表で操作を決められないため拒否する。
        if not element.kind or not element.kind.strip():
            raise ValueError(f"kind が空です（element_id={element.element_id!r}）。")
        # 前後に空白がある種類は表の照合で別の種類として扱われるため、黙って直さず拒否する。
        if element.kind != element.kind.strip():
            raise ValueError(
                f"kind の前後に空白があります（element_id={element.element_id!r}）。"
            )


# 関数 derive_feasibility は、観測された要素から、できる操作の一覧を決定的に導く。


# {
#   "責務": "操作できる要素の一覧を、観測から決定的に導く。",
#   "処理": ["入力を検査する", "visible かつ enabled の要素だけ残す", "種類の表で操作を決める（表に無い種類は NONE）", "element_id の昇順で返す"],
#   "引数": {"elements": "観測された要素の一覧（ObservedElement の反復可能な値）"},
#   "戻り値": {"Feasibility の一覧": "element_id の昇順に並んだ、可視かつ有効な要素の操作の可否"},
#   "副作用": [],
#   "エラー": {"ValueError": "element_id の空・重複、kind の空"},
#   "補足": ["決定的な処理であり、モデルを使わない。入力の並びに依存しない。"]
# }
def derive_feasibility(elements: Iterable[ObservedElement]) -> list[Feasibility]:
    # 反復可能な入力を一度だけ読み、検査と導出の両方で使えるようにする。
    items = list(elements)
    _validate_elements(items)

    results: list[Feasibility] = []
    for element in items:
        # 見えない・操作を受け付けない要素は、操作を出さない。
        if not (element.visible and element.enabled):
            continue
        # 表に無い種類は操作を持たないため NONE にする。
        operation = _OPERATION_BY_KIND.get(element.kind, Operation.NONE)
        preconditions = (
            () if operation is Operation.NONE else _PRECONDITIONS_FOR_OPERATION
        )
        results.append(
            Feasibility(
                element_id=element.element_id,
                operation=operation,
                preconditions=preconditions,
            )
        )

    # 入力の並びに関係なく同じ出力になるよう、element_id の昇順に並べる。
    results.sort(key=lambda item: item.element_id)
    return results


# 判断機の宣言（FEASIBILITY_DECLARATION）。feasibility.derive の層・同期方式・期限・モデル使用の有無を保持する。


# {
#   "責務": "操作の可否の導出を判断機として宣言し、既存の検査（validate_declaration）に通す。",
#   "フィールド": {
#     "name": "判断機の識別名（feasibility.derive）",
#     "layer": "判断の層（JudgeLayer.FEASIBILITY）",
#     "sync_mode": "SyncMode.SYNC（hot path で同期に呼ぶ）",
#     "deadline_ms": "5（既定値。実測で確定する）",
#     "expected_latency_ms": "1（宣言値）",
#     "uses_model": "False（モデルを使わない）"
#   },
#   "補足": ["値は設計書 doc/design/issue-1012-feasibility-layer.md の宣言に合わせる。"]
# }
FEASIBILITY_DECLARATION = JudgeDeclaration(
    name="feasibility.derive",
    layer=JudgeLayer.FEASIBILITY,
    sync_mode=SyncMode.SYNC,
    deadline_ms=5,
    expected_latency_ms=1,
    uses_model=False,
)
