import dataclasses
import unittest

from ai_game_player.models import ScreenObservation
from ai_game_player.observation_freshness import ObservationFreshness


# {
#   "責務": "capture_metadataを持つテスト用の画面観測を作る",
#   "処理": "指定metadataを特徴量へ入れたScreenObservationを返す",
#   "引数": ["metadata: capture_metadataの辞書"],
#   "戻り値": ["ScreenObservation: テスト用の観測"]
# }
def capture_observation(metadata):
    return ScreenObservation("screen", 10, 10, features={"capture_metadata": metadata})


class TestObservationFreshness(unittest.TestCase):
    def test_keeps_explicit_capture_reference(self):
        reference = ObservationFreshness("src", "src:1:7", 1, 100)
        self.assertEqual(reference.source_id, "src")
        self.assertEqual(reference.frame_id, "src:1:7")
        self.assertEqual(reference.source_generation, 1)
        self.assertEqual(reference.captured_at_ns, 100)

    def test_is_frozen(self):
        reference = ObservationFreshness("src", "src:1:7", 1, 100)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            reference.frame_id = "other"

    def test_length_boundaries_for_source_and_frame(self):
        ObservationFreshness("s" * 256, "f", 0, 1)
        ObservationFreshness("s", "f" * 512, 0, 1)
        with self.assertRaises(ValueError):
            ObservationFreshness("s" * 257, "f", 0, 1)
        with self.assertRaises(ValueError):
            ObservationFreshness("s", "f" * 513, 0, 1)

    def test_rejects_empty_and_wrong_typed_fields(self):
        invalid = (
            ("", "f", 0, 1),
            ("s", "", 0, 1),
            (1, "f", 0, 1),
            ("s", 2, 0, 1),
            ("s", "f", True, 1),
            ("s", "f", -1, 1),
            ("s", "f", 0, True),
            ("s", "f", 0, 0),
            ("s", "f", 0, -5),
        )
        for args in invalid:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ObservationFreshness(*args)

    def test_generation_zero_and_time_one_are_accepted(self):
        ObservationFreshness("s", "f", 0, 1)

    def test_from_observation_reads_explicit_metadata(self):
        observation = capture_observation(
            {
                "frame_id": "src:1:7",
                "source_id": "src",
                "source_generation": 1,
                "monotonic_ns": 100,
            }
        )
        self.assertEqual(
            ObservationFreshness.from_observation(observation),
            ObservationFreshness("src", "src:1:7", 1, 100),
        )

    def test_from_observation_derives_source_from_frame_id_when_absent(self):
        observation = capture_observation(
            {"frame_id": "cam:2:9", "source_generation": 2, "monotonic_ns": 5}
        )
        reference = ObservationFreshness.from_observation(observation)
        self.assertEqual(reference.source_id, "cam")

    def test_from_observation_rejects_missing_or_mismatched_source(self):
        mismatched_generation = capture_observation(
            {"frame_id": "cam:3:9", "source_generation": 2, "monotonic_ns": 5}
        )
        non_numeric_tail = capture_observation(
            {"frame_id": "cam:2:x", "source_generation": 2, "monotonic_ns": 5}
        )
        with self.assertRaisesRegex(ValueError, "source identity"):
            ObservationFreshness.from_observation(mismatched_generation)
        with self.assertRaisesRegex(ValueError, "source identity"):
            ObservationFreshness.from_observation(non_numeric_tail)

    def test_from_observation_rejects_missing_metadata(self):
        with self.assertRaisesRegex(ValueError, "unavailable"):
            ObservationFreshness.from_observation(ScreenObservation("s", 1, 1))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            ObservationFreshness.from_observation(
                ScreenObservation("s", 1, 1, features={"capture_metadata": "bad"})
            )

    def test_from_observation_rejects_invalid_metadata_values(self):
        valid = {
            "frame_id": "src:1:7",
            "source_id": "src",
            "source_generation": 1,
            "monotonic_ns": 100,
        }
        broken_variants = (
            {"frame_id": ""},
            {"frame_id": "f" * 513},
            {"source_generation": True},
            {"source_generation": -1},
            {"monotonic_ns": 0},
            {"monotonic_ns": True},
        )
        for change in broken_variants:
            with self.subTest(change=change):
                metadata = dict(valid, **change)
                with self.assertRaisesRegex(
                    ValueError, "invalid fresh capture metadata"
                ):
                    ObservationFreshness.from_observation(capture_observation(metadata))

    def test_from_observation_rejects_non_string_or_oversized_source(self):
        non_string = dict(
            frame_id="src:1:7", source_id=5, source_generation=1, monotonic_ns=100
        )
        oversized = dict(
            frame_id="src:1:7",
            source_id="s" * 257,
            source_generation=1,
            monotonic_ns=100,
        )
        for metadata in (non_string, oversized):
            with self.subTest(metadata=metadata):
                with self.assertRaisesRegex(ValueError, "source identity"):
                    ObservationFreshness.from_observation(capture_observation(metadata))

    def test_is_newer_when_id_changes_and_time_increases(self):
        previous = ObservationFreshness("src", "src:1:7", 1, 100)
        current = ObservationFreshness("src", "src:1:8", 1, 101)
        self.assertTrue(current.is_newer_than(previous))

    def test_same_frame_id_is_not_newer(self):
        previous = ObservationFreshness("src", "src:1:7", 1, 100)
        current = ObservationFreshness("src", "src:1:7", 1, 200)
        self.assertFalse(current.is_newer_than(previous))

    def test_equal_or_older_time_is_not_newer(self):
        previous = ObservationFreshness("src", "src:1:7", 1, 100)
        equal_time = ObservationFreshness("src", "src:1:8", 1, 100)
        older_time = ObservationFreshness("src", "src:1:8", 1, 99)
        self.assertFalse(equal_time.is_newer_than(previous))
        self.assertFalse(older_time.is_newer_than(previous))

    def test_source_or_generation_change_is_not_newer(self):
        previous = ObservationFreshness("src", "src:1:7", 1, 100)
        other_source = ObservationFreshness("other", "other:1:8", 1, 200)
        other_generation = ObservationFreshness("src", "src:2:8", 2, 200)
        self.assertFalse(other_source.is_newer_than(previous))
        self.assertFalse(other_generation.is_newer_than(previous))
