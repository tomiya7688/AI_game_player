"""ExpressionEventの型・検証とTemplate文言の試験（Issue #587）。Modelと実画面は使わない。"""

from __future__ import annotations

import copy
import dataclasses
import unittest

from ai_game_player.expression_event import (
    EXPRESSION_EVENT_SCHEMA,
    MAX_PROVENANCE_ITEMS,
    ExpressionEvent,
    ExpressionKind,
    ExpressionMode,
    expression_event_from_dict,
)
from ai_game_player.expression_template import (
    DEFAULT_PROFILE,
    ExpressionTemplateProfile,
    render_template_message,
)


# {
#   "責務": "試験用の有効なExpressionEventを作る",
#   "処理": [
#     "1: 既定値の辞書を作る",
#     "2: 指定された項目で既定値を置き換える",
#     "3: ExpressionEventを作って返す"
#   ],
#   "引数": {"overrides": "置き換える項目"},
#   "戻り値": {"result": "作成したExpressionEvent"}
# }
def _event(**overrides: object) -> ExpressionEvent:
    values: dict[str, object] = {
        "kind": ExpressionKind.INTENT,
        "snapshot_id": "snap-1",
        "turn": 3,
        "action": "move_left",
        "uncertainty": 0.2,
        "goal": "reach_exit",
        "expected_outcome": "door_open",
        "provenance": ("decision_a", "evidence_b"),
    }
    values.update(overrides)
    return ExpressionEvent(**values)  # type: ignore[arg-type]


# {
#   "責務": "ExpressionEventの型・検証の試験",
#   "フィールド": {"試験": "往復変換・拒否・上限の確認"}
# }
class ExpressionEventValidationTest(unittest.TestCase):
    def test_four_kinds_round_trip_through_versioned_dict(self) -> None:
        for kind in ExpressionKind:
            event = _event(kind=kind)
            data = event.to_dict()
            self.assertEqual(data["schema"], EXPRESSION_EVENT_SCHEMA)
            self.assertEqual(expression_event_from_dict(data), event)

    def test_event_is_read_only(self) -> None:
        event = _event()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            event.action = "other"  # type: ignore[misc]

    def test_unknown_kind_is_rejected(self) -> None:
        data = _event().to_dict()
        data["kind"] = "CONFESSION"
        with self.assertRaises(ValueError):
            expression_event_from_dict(data)

    def test_non_mapping_input_raises_value_error(self) -> None:
        for bad in (None, [], "expression-event/v1", 3):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    expression_event_from_dict(bad)  # type: ignore[arg-type]

    def test_kind_of_wrong_type_raises_value_error(self) -> None:
        for bad in (None, 1, [], {}, b"intent"):
            with self.subTest(kind=bad):
                data = _event().to_dict()
                data["kind"] = bad
                with self.assertRaises(ValueError):
                    expression_event_from_dict(data)

    def test_kind_accepts_string_value_and_enum_member(self) -> None:
        data = _event().to_dict()
        data["kind"] = "reaction"
        self.assertEqual(expression_event_from_dict(data).kind, ExpressionKind.REACTION)
        data["kind"] = ExpressionKind.HESITATION
        self.assertEqual(
            expression_event_from_dict(data).kind, ExpressionKind.HESITATION
        )

    def test_unknown_schema_and_extra_fields_are_rejected(self) -> None:
        data = _event().to_dict()
        data["schema"] = "expression-event/v2"
        with self.assertRaises(ValueError):
            expression_event_from_dict(data)
        extra = _event().to_dict()
        extra["raw_text"] = "Game Over"
        with self.assertRaises(ValueError):
            expression_event_from_dict(extra)

    def test_screen_text_and_uppercase_identifiers_are_rejected(self) -> None:
        for bad in ("Game Over", "MoveLeft", "move-left", "", "1move", "a" * 65):
            with self.subTest(action=bad):
                with self.assertRaises(ValueError):
                    _event(action=bad)

    def test_provenance_limit_and_items_are_checked(self) -> None:
        too_many = tuple(f"p{i}" for i in range(MAX_PROVENANCE_ITEMS + 1))
        with self.assertRaises(ValueError):
            _event(provenance=too_many)
        with self.assertRaises(ValueError):
            _event(provenance=["list_not_tuple"])
        with self.assertRaises(ValueError):
            _event(provenance=("Bad Item",))

    def test_uncertainty_must_be_finite_in_unit_range(self) -> None:
        for bad in (float("nan"), float("inf"), -0.1, 1.5, True):
            with self.subTest(uncertainty=bad):
                with self.assertRaises(ValueError):
                    _event(uncertainty=bad)

    def test_turn_and_snapshot_id_are_bounded(self) -> None:
        with self.assertRaises(ValueError):
            _event(turn=-1)
        with self.assertRaises(ValueError):
            _event(turn=True)
        with self.assertRaises(ValueError):
            _event(snapshot_id="snap 1/../x")


# {
#   "責務": "Template文言生成の試験",
#   "フィールド": {"試験": "OFF・TEMPLATE・段階・profileの確認"}
# }
class TemplateMessageTest(unittest.TestCase):
    def test_off_returns_none_and_does_not_change_event(self) -> None:
        event = _event()
        before = copy.copy(event)
        self.assertIsNone(render_template_message(event, ExpressionMode.OFF))
        self.assertEqual(event, before)

    def test_template_renders_each_kind_without_model(self) -> None:
        for kind in ExpressionKind:
            with self.subTest(kind=kind):
                text = render_template_message(
                    _event(kind=kind), ExpressionMode.TEMPLATE
                )
                self.assertIsInstance(text, str)
                self.assertTrue(text.strip())

    def test_text_contains_only_identifiers_and_level(self) -> None:
        text = render_template_message(
            _event(kind=ExpressionKind.HESITATION, uncertainty=0.9),
            ExpressionMode.TEMPLATE,
        )
        self.assertIn("high", text)
        self.assertNotIn("0.9", text)
        intent = render_template_message(_event(), ExpressionMode.TEMPLATE)
        self.assertIn("move_left", intent)
        self.assertIn("reach_exit", intent)

    def test_uncertainty_levels_cover_low_mid_high(self) -> None:
        levels = {
            render_template_message(
                _event(kind=ExpressionKind.HESITATION, uncertainty=value)
            )
            for value in (0.0, 0.5, 1.0)
        }
        self.assertEqual(len(levels), 3)

    def test_profile_missing_a_kind_is_rejected(self) -> None:
        templates = dict(DEFAULT_PROFILE.templates)
        del templates[ExpressionKind.REACTION]
        with self.assertRaises(ValueError):
            ExpressionTemplateProfile(version="x", templates=templates)

    def test_non_event_input_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            render_template_message({"action": "x"})  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
