import os
import tempfile
import unittest
from pathlib import Path

from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind
from ai_game_player.spd_save_freshness import SpdSaveFreshness, file_mtime_ns


class SpdSaveFreshnessTests(unittest.TestCase):
    def test_without_baseline_is_never_fresh(self):
        freshness = SpdSaveFreshness()
        self.assertFalse(freshness.is_fresh(100))
        with self.assertRaises(SpdSaveFailure) as raised:
            freshness.require_fresh(100)
        self.assertIs(raised.exception.kind, SpdSaveFailureKind.STALE)
        self.assertIn("no baseline", raised.exception.detail)

    def test_fresh_right_after_the_save_is_written(self):
        freshness = SpdSaveFreshness()
        freshness.mark_saved(100)
        self.assertTrue(freshness.is_fresh(100))
        freshness.require_fresh(100)

    def test_any_input_makes_the_save_stale(self):
        freshness = SpdSaveFreshness()
        freshness.mark_saved(100)
        freshness.note_input()
        self.assertFalse(freshness.is_fresh(100))
        with self.assertRaises(SpdSaveFailure) as raised:
            freshness.require_fresh(100)
        self.assertIn("1 input", raised.exception.detail)

    def test_a_changed_file_is_not_fresh(self):
        freshness = SpdSaveFreshness()
        freshness.mark_saved(100)
        self.assertFalse(freshness.is_fresh(101))
        self.assertFalse(freshness.is_fresh(99))
        with self.assertRaises(SpdSaveFailure) as raised:
            freshness.require_fresh(101)
        self.assertIn("changed", raised.exception.detail)

    def test_marking_again_after_a_new_write_restores_freshness(self):
        freshness = SpdSaveFreshness()
        freshness.mark_saved(100)
        freshness.note_input()
        freshness.mark_saved(200)
        self.assertTrue(freshness.is_fresh(200))
        self.assertFalse(freshness.is_fresh(100))

    def test_input_before_any_baseline_does_not_become_fresh_later(self):
        freshness = SpdSaveFreshness()
        freshness.note_input()
        freshness.mark_saved(100)
        self.assertTrue(freshness.is_fresh(100))

    def test_mark_saved_requires_a_newer_mtime_than_the_previous_one(self):
        freshness = SpdSaveFreshness()
        with self.assertRaises(SpdSaveFailure) as raised:
            freshness.mark_saved(100, previous_mtime_ns=100)
        self.assertIs(raised.exception.kind, SpdSaveFailureKind.STALE)
        self.assertFalse(freshness.is_fresh(100))  # 失敗した呼び出しは基準を作らない
        freshness.mark_saved(101, previous_mtime_ns=100)
        self.assertTrue(freshness.is_fresh(101))

    def test_non_positive_mtime_is_rejected(self):
        with self.assertRaises(ValueError):
            SpdSaveFreshness().mark_saved(0)

    def test_file_mtime_ns_reads_the_modification_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "game.dat"
            path.write_bytes(b"x")
            os.utime(path, ns=(5_000_000_000, 7_000_000_000))
            self.assertEqual(file_mtime_ns(path), 7_000_000_000)

    def test_file_mtime_ns_reports_a_missing_file_as_not_found(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(SpdSaveFailure) as raised:
                file_mtime_ns(Path(folder) / "missing.dat")
        self.assertIs(raised.exception.kind, SpdSaveFailureKind.NOT_FOUND)


if __name__ == "__main__":
    unittest.main()
