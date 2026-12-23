import unittest
from unittest.mock import patch
from dataclasses import FrozenInstanceError

from ai_game_player.change_snapshot import (
    CoverageRecord,
    CoverageStatus,
    ObservationRef,
    SnapshotStatus,
    TimingStatus,
    freeze_observation,
)
from ai_game_player.models import ScreenObservation

SIGNATURE = "sig-abc"


# {
#   "責務": {"make_ref": "試験用の観測参照を作る"},
#   "処理": ["既定値へ指定の値を上書きして生成する"],
#   "引数": {"overrides": "上書きする項目"},
#   "戻り値": {"ObservationRef": "観測参照"}
# }
def make_ref(**overrides):
    values = dict(
        session_id="session-1",
        target_id="target-1",
        source_id="source-1",
        source_generation=0,
        action_generation=0,
        frame_id="f-1",
        frame_sequence=0,
        screen_id="screen-1",
        state_signature=SIGNATURE,
        captured_ns=0,
        clock_id="clock-1",
        timing_status=TimingStatus.VERIFIED,
        scene_id=None,
        coordinate_space="screen",
        width=32,
        height=32,
    )
    values.update(overrides)
    return ObservationRef(**values)


# {
#   "責務": {"make_observation": "試験用の観測を作る"},
#   "処理": ["署名と指定の要素・状態をfeaturesへ入れる"],
#   "引数": {"elements": "要素一覧", "state": "数値の辞書", "signature": "画像の署名"},
#   "戻り値": {"ScreenObservation": "32x32の観測"}
# }
def make_observation(elements=None, state=None, signature=SIGNATURE):
    features = {"signature": signature}
    if elements is not None:
        features["detected_elements"] = elements
    if state is not None:
        features["state"] = state
    return ScreenObservation("screen-1", 32, 32, [], features)


# {
#   "責務": {"make_element": "試験用の要素辞書を作る"},
#   "処理": ["既定の要素へ追加の項目を上書きする"],
#   "引数": {"element_id": "要素ID", "bbox": "要素の範囲", "extra": "追加の項目"},
#   "戻り値": {"dict": "要素辞書"}
# }
def make_element(element_id="e-1", bbox=(1, 2, 10, 10), **extra):
    item = {
        "element_id": element_id,
        "element_type": "button",
        "bbox": list(bbox),
        "source": "ocr",
        "confidence": 0.9,
    }
    item.update(extra)
    return item


# {
#   "責務": {"complete_coverage": "画面全体を確認済みの範囲を作る"},
#   "処理": ["能力ID・根拠・遮蔽なしを指定して生成する"],
#   "引数": {},
#   "戻り値": {"CoverageRecord": "COMPLETEの範囲"}
# }
def complete_coverage():
    return CoverageRecord(
        (0, 0, 32, 32), CoverageStatus.COMPLETE, "cap-1", "ev-1", False
    )


# {
#   "責務": {"ChangeSnapshotTest": "ChangeSnapshotへの正規化の受入条件と境界を確かめる"},
#   "フィールド": {}
# }
class ChangeSnapshotTest(unittest.TestCase):
    def test_keeps_bbox_and_reference_values(self):
        snapshot = freeze_observation(
            make_observation([make_element()]),
            make_ref(),
            coverage=[complete_coverage()],
        )
        self.assertEqual(snapshot.elements[0].bbox, (1, 2, 10, 10))
        self.assertEqual(snapshot.ref.width, 32)
        self.assertEqual(snapshot.status, SnapshotStatus.COMPLETE)

    def test_zero_generation_time_and_sequence_are_valid(self):
        ref = make_ref(
            source_generation=0, action_generation=0, captured_ns=0, frame_sequence=0
        )
        self.assertEqual(ref.captured_ns, 0)

    def test_missing_clock_is_unknown_timing_and_verified_without_values_is_rejected(
        self,
    ):
        ref = make_ref(
            clock_id=None,
            captured_ns=None,
            frame_sequence=None,
            timing_status=TimingStatus.UNKNOWN,
        )
        self.assertIs(ref.timing_status, TimingStatus.UNKNOWN)
        with self.assertRaises(ValueError):
            make_ref(clock_id=None)

    def test_string_frame_id_without_sequence_stays_none(self):
        ref = make_ref(
            frame_id="99",
            frame_sequence=None,
            captured_ns=None,
            clock_id=None,
            timing_status=TimingStatus.UNKNOWN,
        )
        self.assertIsNone(ref.frame_sequence)
        self.assertEqual(ref.frame_id, "99")

    def test_invalid_bbox_and_nan_confidence_are_rejected(self):
        observation = make_observation(
            [
                make_element("bad-box", bbox=(-1, 0, 5, 5)),
                make_element("nan", confidence=float("nan")),
            ]
        )
        snapshot = freeze_observation(
            observation, make_ref(), coverage=[complete_coverage()]
        )
        self.assertEqual(snapshot.elements, ())
        self.assertEqual(snapshot.status, SnapshotStatus.PARTIAL)
        self.assertIn("element_invalid", snapshot.reasons)

    def test_element_limit_boundary_128_ok_129_partial_capacity(self):
        at_limit = [make_element(f"e-{i}") for i in range(128)]
        snapshot = freeze_observation(
            make_observation(at_limit), make_ref(), coverage=[complete_coverage()]
        )
        self.assertEqual(len(snapshot.elements), 128)
        self.assertEqual(snapshot.status, SnapshotStatus.COMPLETE)

        over_limit = [make_element(f"e-{i}") for i in range(129)]
        snapshot = freeze_observation(
            make_observation(over_limit), make_ref(), coverage=[complete_coverage()]
        )
        self.assertEqual(len(snapshot.elements), 128)
        self.assertEqual(snapshot.status, SnapshotStatus.PARTIAL)
        self.assertIn("capacity", snapshot.reasons)

    def test_signature_mismatch_is_unknown(self):
        snapshot = freeze_observation(
            make_observation([make_element()], signature="other"),
            make_ref(),
            coverage=[complete_coverage()],
        )
        self.assertEqual(snapshot.status, SnapshotStatus.UNKNOWN)
        self.assertIn("signature_mismatch", snapshot.reasons)

    def test_source_mutation_after_freeze_does_not_change_snapshot(self):
        elements = [make_element()]
        state = {"score": 1}
        observation = make_observation(elements, state)
        snapshot = freeze_observation(
            observation, make_ref(), coverage=[complete_coverage()]
        )
        elements[0]["bbox"] = [9, 9, 9, 9]
        state["score"] = 999
        self.assertEqual(snapshot.elements[0].bbox, (1, 2, 10, 10))
        self.assertEqual(snapshot.scalars[0].value, 1)
        with self.assertRaises(FrozenInstanceError):
            snapshot.status = SnapshotStatus.COMPLETE

    def test_same_ref_at_different_positions_drops_both(self):
        observation = make_observation(
            [
                make_element("dup", bbox=(0, 0, 5, 5)),
                make_element("dup", bbox=(10, 10, 5, 5)),
            ]
        )
        snapshot = freeze_observation(
            observation, make_ref(), coverage=[complete_coverage()]
        )
        self.assertEqual(snapshot.elements, ())
        self.assertIn("ref_collision", snapshot.reasons)
        self.assertEqual(snapshot.status, SnapshotStatus.PARTIAL)

    def test_global_scalar_without_position_and_conflicting_typed_element(self):
        observation = make_observation(
            [make_element("score-el", semantic_key="score", value=110)],
            state={"score": 100},
        )
        snapshot = freeze_observation(
            observation, make_ref(), coverage=[complete_coverage()]
        )
        global_scalars = [
            scalar for scalar in snapshot.scalars if scalar.element_ref is None
        ]
        self.assertEqual(global_scalars[0].bbox, None)
        self.assertEqual({scalar.value for scalar in snapshot.scalars}, {100, 110})
        self.assertEqual(snapshot.status, SnapshotStatus.PARTIAL)
        self.assertIn("scalar_conflict", snapshot.reasons)

    def test_missing_coverage_is_unknown(self):
        snapshot = freeze_observation(make_observation([make_element()]), make_ref())
        self.assertEqual(snapshot.status, SnapshotStatus.UNKNOWN)
        self.assertIn("coverage_unknown", snapshot.reasons)

    def test_complete_coverage_with_occlusion_is_rejected(self):
        with self.assertRaises(ValueError):
            CoverageRecord(
                (0, 0, 32, 32), CoverageStatus.COMPLETE, "cap-1", "ev-1", True
            )

    def test_raw_pixels_are_not_in_snapshot(self):
        observation = ScreenObservation(
            "screen-1", 32, 32, [], {"signature": SIGNATURE, "bgra": b"\x00" * 16}
        )
        snapshot = freeze_observation(
            observation, make_ref(), coverage=[complete_coverage()]
        )
        self.assertNotIn("bgra", str(snapshot.to_dict()))
        self.assertFalse(
            any(isinstance(value, bytes) for value in snapshot.to_dict().values())
        )

    def test_oversized_snapshot_is_unknown_capacity(self):
        # 上限値を小さく差し替え、JSON表現が上限を超えた時にUNKNOWNになることを確かめる
        observation = make_observation([make_element("e-1", text="a" * 200)])
        with patch("ai_game_player.change_snapshot.MAX_SNAPSHOT_BYTES", 100):
            snapshot = freeze_observation(
                observation, make_ref(), coverage=[complete_coverage()]
            )
        self.assertEqual(snapshot.status, SnapshotStatus.UNKNOWN)
        self.assertIn("capacity", snapshot.reasons)

    def test_coverage_aggregation(self):
        def record(status):
            return CoverageRecord((0, 0, 32, 32), status, None, None, None)

        complete = complete_coverage()
        partial = record(CoverageStatus.PARTIAL)
        unknown = record(CoverageStatus.UNKNOWN)
        cases = (
            ([complete, unknown], SnapshotStatus.PARTIAL, ("coverage_partial",)),
            ([partial, partial], SnapshotStatus.PARTIAL, ("coverage_partial",)),
            ([unknown, unknown], SnapshotStatus.UNKNOWN, ("coverage_unknown",)),
        )
        for records, status, reasons in cases:
            with self.subTest(records=records):
                snapshot = freeze_observation(
                    make_observation(), make_ref(), coverage=records
                )
                self.assertEqual(snapshot.status, status)
                self.assertEqual(snapshot.reasons, reasons)

    def test_text_limit_boundary_256_ok_257_too_long(self):
        for text in ("a" * 256, "あ" * 256):
            snapshot = freeze_observation(
                make_observation([make_element(text=text)]),
                make_ref(),
                coverage=[complete_coverage()],
            )
            self.assertEqual(snapshot.elements[0].text, text)
            self.assertEqual(snapshot.status, SnapshotStatus.COMPLETE)

        snapshot = freeze_observation(
            make_observation([make_element(text="a" * 257)]),
            make_ref(),
            coverage=[complete_coverage()],
        )
        self.assertEqual(snapshot.elements, ())
        self.assertEqual(snapshot.reasons, ("text_too_long",))
        self.assertEqual(snapshot.status, SnapshotStatus.PARTIAL)

    def test_unknown_coordinate_space_and_dimension_mismatch(self):
        cases = (
            ({"coordinate_space": "window"}, "coordinate_space_unknown"),
            ({"width": 64}, "dimension_mismatch"),
            ({"height": 64}, "dimension_mismatch"),
        )
        for overrides, reason in cases:
            with self.subTest(overrides=overrides):
                snapshot = freeze_observation(
                    make_observation(),
                    make_ref(**overrides),
                    coverage=[complete_coverage()],
                )
                self.assertEqual(snapshot.status, SnapshotStatus.UNKNOWN)
                self.assertEqual(snapshot.reasons, (reason,))

    def test_scalar_limit_boundary_is_deterministic(self):
        keys = [f"k-{i:03d}" for i in range(129)]
        for count, status, reasons in (
            (128, SnapshotStatus.COMPLETE, ()),
            (129, SnapshotStatus.PARTIAL, ("capacity",)),
        ):
            # 挿入順を逆にしても、キー昇順の先頭128件が残る
            state = {key: 1 for key in reversed(keys[:count])}
            snapshot = freeze_observation(
                make_observation(state=state),
                make_ref(),
                coverage=[complete_coverage()],
            )
            self.assertEqual([s.key for s in snapshot.scalars], keys[:128])
            self.assertEqual(snapshot.status, status)
            self.assertEqual(snapshot.reasons, reasons)

    def test_elements_of_wrong_type_are_invalid(self):
        for elements in ({"element_id": "e-1"}, "e-1"):
            snapshot = freeze_observation(
                make_observation(elements),
                make_ref(),
                coverage=[complete_coverage()],
            )
            self.assertEqual(snapshot.elements, ())
            self.assertEqual(snapshot.reasons, ("elements_invalid",))
            self.assertEqual(snapshot.status, SnapshotStatus.PARTIAL)


if __name__ == "__main__":
    unittest.main()
