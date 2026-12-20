import dataclasses
import unittest

from ai_game_player.feasibility import (
    FEASIBILITY_DECLARATION,
    Feasibility,
    ObservedElement,
    Operation,
    derive_feasibility,
)
from ai_game_player.judge_layer import JudgeLayer, validate_declaration


# 試験クラス FeasibilityTest は、操作の可否の導出が設計書の受入条件を満たすことを確かめる。


# {
#   "責務": "feasibility の導出の受入条件（宣言・可視性・決定性・不正入力・意味の分離）を試験する。",
#   "フィールド": {},
#   "補足": ["設計書 doc/design/issue-1012-feasibility-layer.md の「テス」表に対応する。"]
# }
class FeasibilityTest(unittest.TestCase):
    # メソッド _element は、試験用の観測要素を作る。

    # {
    #   "責務": "試験で使う観測要素を、既定で可視かつ有効な状態として作る。",
    #   "処理": ["ObservedElement を作る", "visible と enabled は既定で True"],
    #   "引数": {
    #     "element_id": "要素の識別子",
    #     "kind": "要素の種類",
    #     "enabled": "操作を受け付ける状態か（既定 True）",
    #     "visible": "画面に見えているか（既定 True）"
    #   },
    #   "戻り値": {"ObservedElement": "作成した観測要素"},
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def _element(
        self,
        element_id: str,
        kind: str,
        enabled: bool = True,
        visible: bool = True,
    ) -> ObservedElement:
        return ObservedElement(
            element_id=element_id, kind=kind, enabled=enabled, visible=visible
        )

    # メソッド test_declaration_passes_validation は、宣言が既存の検査を違反なしで通ることを確かめる。

    # {
    #   "責務": "FEASIBILITY_DECLARATION が validate_declaration で違反なしになることを確かめる。",
    #   "処理": ["validate_declaration を呼ぶ", "戻り値が [] であり、層が FEASIBILITY であることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_declaration_passes_validation(self) -> None:
        self.assertEqual(validate_declaration(FEASIBILITY_DECLARATION), [])
        self.assertIs(FEASIBILITY_DECLARATION.layer, JudgeLayer.FEASIBILITY)
        self.assertFalse(FEASIBILITY_DECLARATION.uses_model)

    # メソッド test_kind_table_maps_operations は、種類の表どおりに操作が決まることを確かめる。

    # {
    #   "責務": "button・list_item は click、text_field は type_text になることを確かめる。",
    #   "処理": ["3種類の要素を導出する", "各要素の操作を表と比べる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_kind_table_maps_operations(self) -> None:
        result = derive_feasibility(
            [
                self._element("a", "button"),
                self._element("b", "list_item"),
                self._element("c", "text_field"),
            ]
        )
        operations = {item.element_id: item.operation for item in result}
        self.assertEqual(
            operations,
            {"a": Operation.CLICK, "b": Operation.CLICK, "c": Operation.TYPE_TEXT},
        )
        for item in result:
            self.assertEqual(item.preconditions, ("visible", "enabled"))

    # メソッド test_unknown_kind_is_none は、表にない種類が操作を持たないことを確かめる。

    # {
    #   "責務": "表にない種類（kind の値が意味を持たない場合を含む）が NONE になることを確かめる。",
    #   "処理": ["表の外の種類の要素を導出する", "操作が NONE、条件が空であることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": ["kind は見た目の種類であり、表の外の値は意味を持たない扱いにする。"]
    # }
    def test_unknown_kind_is_none(self) -> None:
        result = derive_feasibility([self._element("x", "banner_xyz")])
        self.assertEqual(
            result,
            [Feasibility(element_id="x", operation=Operation.NONE, preconditions=())],
        )

    # メソッド test_invisible_or_disabled_is_excluded は、見えない・無効な要素に操作を出さないことを確かめる。

    # {
    #   "責務": "visible=False と enabled=False の要素が結果に含まれないことを確かめる。",
    #   "処理": ["visible=False の要素だけ・enabled=False の要素だけを導出する", "結果が空であることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_invisible_or_disabled_is_excluded(self) -> None:
        self.assertEqual(
            derive_feasibility([self._element("a", "button", visible=False)]), []
        )
        self.assertEqual(
            derive_feasibility([self._element("a", "button", enabled=False)]), []
        )
        self.assertEqual(
            derive_feasibility(
                [self._element("a", "text_field", enabled=False, visible=False)]
            ),
            [],
        )

    # メソッド test_invisible_or_disabled_mixed_with_visible は、見えない要素が混ざっても可視の要素だけが残ることを確かめる。

    # {
    #   "責務": "非表示・無効の要素を除き、可視かつ有効の要素だけが残ることを確かめる。",
    #   "処理": ["可視・非表示・無効の要素を混ぜて導出する", "残ったのが可視かつ有効の要素だけであることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_invisible_or_disabled_mixed_with_visible(self) -> None:
        result = derive_feasibility(
            [
                self._element("ok", "button"),
                self._element("hidden", "button", visible=False),
                self._element("disabled", "button", enabled=False),
            ]
        )
        self.assertEqual([item.element_id for item in result], ["ok"])

    # メソッド test_output_is_deterministic_regardless_of_order は、入力の並びを変えても出力が同じことを確かめる。

    # {
    #   "責務": "入力の並びを変えても同じ Feasibility の一覧になることを確かめる。",
    #   "処理": ["同じ要素を並びを変えて2回導出する", "結果が等しく、element_id の昇順であることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_output_is_deterministic_regardless_of_order(self) -> None:
        elements = [
            self._element("c", "text_field"),
            self._element("a", "button"),
            self._element("b", "list_item"),
            self._element("d", "banner_xyz"),
        ]
        forward = derive_feasibility(elements)
        backward = derive_feasibility(list(reversed(elements)))
        self.assertEqual(forward, backward)
        self.assertEqual([item.element_id for item in forward], ["a", "b", "c", "d"])

    # メソッド test_empty_element_id_raises は、空の element_id を ValueError で拒否することを確かめる。

    # {
    #   "責務": "element_id が空文字・空白のみの入力が ValueError になることを確かめる。",
    #   "処理": ["空文字と空白だけの element_id で導出する", "ValueError になることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_empty_element_id_raises(self) -> None:
        with self.assertRaises(ValueError):
            derive_feasibility([self._element("", "button")])
        with self.assertRaises(ValueError):
            derive_feasibility([self._element("   ", "button")])

    # メソッド test_duplicate_element_id_raises は、重複した element_id を ValueError で拒否することを確かめる。

    # {
    #   "責務": "element_id が重複する入力が、可視性に関係なく ValueError になることを確かめる。",
    #   "処理": ["同じ element_id の2要素（片方は非表示）で導出する", "ValueError になることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_duplicate_element_id_raises(self) -> None:
        with self.assertRaises(ValueError):
            derive_feasibility(
                [
                    self._element("a", "button"),
                    self._element("a", "button", visible=False),
                ]
            )

    # メソッド test_empty_kind_raises は、空の kind を ValueError で拒否することを確かめる。

    # {
    #   "責務": "kind が空文字・空白のみの入力が ValueError になることを確かめる。",
    #   "処理": ["空文字と空白だけの kind で導出する", "ValueError になることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def test_empty_kind_raises(self) -> None:
        with self.assertRaises(ValueError):
            derive_feasibility([self._element("a", "")])
        with self.assertRaises(ValueError):
            derive_feasibility([self._element("a", "  ")])

    # メソッド test_padded_kind_raises は、前後に空白を含む kind を ValueError で拒否することを確かめる。

    # {
    #   "責務": "kind の前後に空白がある入力が ValueError になることを確かめる。",
    #   "処理": ["前後に空白を含む kind（例 button の後ろに空白）で導出する", "ValueError になることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": ["空白を黙って除去せず拒否する。"]
    # }
    def test_padded_kind_raises(self) -> None:
        with self.assertRaises(ValueError):
            derive_feasibility([self._element("a", "button ")])
        with self.assertRaises(ValueError):
            derive_feasibility([self._element("a", " button")])

    # メソッド test_duplicate_id_with_different_kind_or_enabled_raises は、種類や有効状態が違う重複を ValueError で拒否することを確かめる。

    # {
    #   "責務": "同じ element_id で kind や enabled が異なる重複が、可視性に関係なく ValueError になることを確かめる。",
    #   "処理": ["kind が違う同じ element_id の2要素で導出する", "enabled が違う同じ element_id の2要素で導出する", "ValueError になることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": ["重複の判定は element_id だけで行い、他の項目の違いで回避させない。"]
    # }
    def test_duplicate_id_with_different_kind_or_enabled_raises(self) -> None:
        with self.assertRaises(ValueError):
            derive_feasibility(
                [
                    self._element("a", "button"),
                    self._element("a", "text_field"),
                ]
            )
        with self.assertRaises(ValueError):
            derive_feasibility(
                [
                    self._element("a", "button", enabled=True),
                    self._element("a", "button", enabled=False),
                ]
            )

    # メソッド test_unknown_kinds_order_independent は、表に無い種類が複数あっても入力順で結果が変わらないことを確かめる。

    # {
    #   "責務": "表に無い種類が複数あるとき、入力を逆順にしても element_id 昇順の同じ結果（どちらも NONE）になることを確かめる。",
    #   "処理": ["表に無い種類の2要素（hologram・sparkle）を作る", "正順と逆順で導出し、結果が等しいことを確かめる", "element_id 昇順と操作 NONE を確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": ["element_id と種類を入れ替えて、並び順が種類ではなく element_id で決まることも確かめる。"]
    # }
    def test_unknown_kinds_order_independent(self) -> None:
        elements = [
            self._element("z", "hologram"),
            self._element("y", "sparkle"),
        ]
        forward = derive_feasibility(elements)
        backward = derive_feasibility(list(reversed(elements)))
        self.assertEqual(forward, backward)
        self.assertEqual([item.element_id for item in forward], ["y", "z"])
        self.assertTrue(all(item.operation is Operation.NONE for item in forward))

    # メソッド test_output_has_no_semantic_field は、出力の型に意味カテゴリのフィールドが無いことを確かめる。

    # {
    #   "責務": "Feasibility のフィールドが設計どおり3つだけで、意味カテゴリを持たないことを確かめる。",
    #   "処理": ["Feasibility のフィールド名を集める", "element_id・operation・preconditions だけであることを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": ["意味の分離は #877 の役割と分けるための受入条件。"]
    # }
    def test_output_has_no_semantic_field(self) -> None:
        names = {field.name for field in dataclasses.fields(Feasibility)}
        self.assertEqual(names, {"element_id", "operation", "preconditions"})


if __name__ == "__main__":
    unittest.main()
