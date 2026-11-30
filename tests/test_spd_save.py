import gzip
import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.spd_save_check import SpdFieldVerdict, compare_state
from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind
from ai_game_player.spd_save_reader import (
    MAX_DECOMPRESSED_BYTES,
    read_game_state,
    read_latest_record,
)

GAME = {
    "seed": 8687205886,
    "depth": 1,
    "score": 0,
    "amuletObtained": False,
    "hero": {"class": "WARRIOR", "HP": 20, "HT": 20, "lvl": 1, "exp": 0, "STR": 10, "pos": 762, "inventory": [{}, {}, {}]},
}
RECORD = {
    "win": False, "depth": 1, "level": 1, "score": 133, "cause": "class x.Hunger",
    "custom_seed": "ABC-DEF-GHI", "class": "WARRIOR", "version": "v4.0.3",
}


class SaveTestCase(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.root = Path(self._directory.name)

    def write_json(self, name, value, mutate=None):
        data = json.loads(json.dumps(value))
        if mutate:
            mutate(data)
        path = self.root / name
        path.write_bytes(gzip.compress(json.dumps(data).encode("utf-8")))
        return path

    def assertFails(self, kind, function, path):
        with self.assertRaises(SpdSaveFailure) as ctx:
            function(path)
        self.assertIs(ctx.exception.kind, kind)


class ReaderTest(SaveTestCase):
    def test_reads_game_state(self):
        state = read_game_state(self.write_json("game.dat", GAME))
        self.assertEqual((state.depth, state.hp, state.ht, state.level, state.inventory_size), (1, 20, 20, 1, 3))
        self.assertEqual(state.hero_class, "WARRIOR")
        self.assertFalse(state.amulet_obtained)

    def test_does_not_modify_file(self):
        path = self.write_json("game.dat", GAME)
        before = path.read_bytes()
        read_game_state(path)
        self.assertEqual(path.read_bytes(), before)

    def test_missing_and_invalidated(self):
        self.assertFails(SpdSaveFailureKind.NOT_FOUND, read_game_state, self.root / "none.dat")
        one = self.root / "game.dat"
        one.write_bytes(b"\x01")
        self.assertFails(SpdSaveFailureKind.INVALIDATED, read_game_state, one)

    def test_unreadable(self):
        bad = self.root / "bad.dat"
        bad.write_bytes(b"this is not gzip")
        self.assertFails(SpdSaveFailureKind.UNREADABLE, read_game_state, bad)
        half = self.root / "half.dat"
        half.write_bytes(gzip.compress(json.dumps(GAME).encode())[:-10])
        self.assertFails(SpdSaveFailureKind.UNREADABLE, read_game_state, half)
        notjson = self.root / "notjson.dat"
        notjson.write_bytes(gzip.compress(b"{not json"))
        self.assertFails(SpdSaveFailureKind.UNREADABLE, read_game_state, notjson)

    def test_invalid_format_never_fills_in(self):
        def drop(key):
            return lambda d: d["hero"].pop(key)

        cases = [
            drop("HP"),
            lambda d: d["hero"].update(HP="20"),
            lambda d: d["hero"].update(HP=True),
            lambda d: d["hero"].update(inventory="x"),
            lambda d: d.update(amuletObtained=1),
            lambda d: d.pop("hero"),
            lambda d: d.update(depth=1.5),
        ]
        for index, mutate in enumerate(cases):
            path = self.write_json(f"g{index}.dat", GAME, mutate)
            self.assertFails(SpdSaveFailureKind.INVALID_FORMAT, read_game_state, path)
        top = self.root / "list.dat"
        top.write_bytes(gzip.compress(b"[1]"))
        self.assertFails(SpdSaveFailureKind.INVALID_FORMAT, read_game_state, top)

    def test_unsupported_version(self):
        path = self.write_json("game.dat", GAME, lambda d: d.update(version="v3.1.0"))
        self.assertFails(SpdSaveFailureKind.UNSUPPORTED_VERSION, read_game_state, path)
        ok = self.write_json("ok.dat", GAME, lambda d: d.update(version="v4.0.3"))
        self.assertEqual(read_game_state(ok).depth, 1)

    def test_too_large(self):
        path = self.root / "big.dat"
        path.write_bytes(gzip.compress(b" " * (MAX_DECOMPRESSED_BYTES + 10)))
        self.assertFails(SpdSaveFailureKind.TOO_LARGE, read_game_state, path)


class RecordTest(SaveTestCase):
    def test_reads_latest_record(self):
        older = dict(RECORD, win=True, score=1)
        path = self.write_json("rankings.dat", {"total": 0, "won": 0, "records": [older, RECORD]})
        record = read_latest_record(path)
        self.assertFalse(record.win)
        self.assertEqual((record.depth, record.score, record.custom_seed), (1, 133, "ABC-DEF-GHI"))
        self.assertTrue(record.cause.endswith("Hunger"))

    def test_win_is_read_as_win(self):
        path = self.write_json("rankings.dat", {"records": [dict(RECORD, win=True, depth=26)]})
        self.assertTrue(read_latest_record(path).win)

    def test_empty_or_bad_records(self):
        for records in ([], "x", [1], [dict(RECORD, win="no")], [dict(RECORD, version="v3.0")]):
            path = self.write_json("rankings.dat", {"records": records})
            with self.assertRaises(SpdSaveFailure):
                read_latest_record(path)


class CompareTest(SaveTestCase):
    def state(self):
        return read_game_state(self.write_json("game.dat", GAME))

    def test_fresh_compares_everything_recognized(self):
        verdicts = compare_state(self.state(), {"depth": 1, "hp": 19, "ht": 20}, fresh=True)
        self.assertIs(verdicts["depth"], SpdFieldVerdict.MATCH)
        self.assertIs(verdicts["hp"], SpdFieldVerdict.MISMATCH)
        self.assertIs(verdicts["ht"], SpdFieldVerdict.MATCH)
        self.assertIs(verdicts["strength"], SpdFieldVerdict.UNCHECKABLE)

    def test_stale_save_does_not_judge_volatile_fields(self):
        verdicts = compare_state(self.state(), {"depth": 2, "hp": 5}, fresh=False)
        self.assertIs(verdicts["hp"], SpdFieldVerdict.UNCHECKABLE)
        self.assertIs(verdicts["depth"], SpdFieldVerdict.MISMATCH)

    def test_type_must_match(self):
        verdicts = compare_state(self.state(), {"depth": True, "hp": "20"}, fresh=True)
        self.assertIs(verdicts["depth"], SpdFieldVerdict.MISMATCH)
        self.assertIs(verdicts["hp"], SpdFieldVerdict.MISMATCH)


if __name__ == "__main__":
    unittest.main()
