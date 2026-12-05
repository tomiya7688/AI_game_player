import gzip
import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.spd_save_check import SpdFieldVerdict, compare_state
from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind
from ai_game_player.spd_save_reader import (
    MAX_COMPRESSED_BYTES,
    MAX_DECOMPRESSED_BYTES,
    read_game_state,
    read_latest_record,
    read_level_state,
)

GAME = {
    "version": 932,
    "seed": 8687205886,
    "depth": 1,
    "score": 0,
    "amuletObtained": False,
    "hero": {
        "class": "WARRIOR",
        "HP": 20,
        "HT": 20,
        "lvl": 1,
        "exp": 0,
        "STR": 10,
        "pos": 762,
        "inventory": [{}, {}, {}],
    },
}
RECORD = {
    "win": False,
    "depth": 1,
    "level": 1,
    "score": 133,
    "cause": "class x.Hunger",
    "custom_seed": "ABC-DEF-GHI",
    "class": "WARRIOR",
    "version": "v4.0.3",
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
        self.assertEqual(
            (state.depth, state.hp, state.ht, state.level, state.inventory_size),
            (1, 20, 20, 1, 3),
        )
        self.assertEqual(state.hero_class, "WARRIOR")
        self.assertFalse(state.amulet_obtained)

    def test_does_not_modify_file(self):
        path = self.write_json("game.dat", GAME)
        before = path.read_bytes()
        read_game_state(path)
        self.assertEqual(path.read_bytes(), before)

    def test_missing_and_invalidated(self):
        self.assertFails(
            SpdSaveFailureKind.NOT_FOUND, read_game_state, self.root / "none.dat"
        )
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
        corrupt = self.root / "corrupt.dat"
        packed = bytearray(gzip.compress(json.dumps(GAME).encode()))
        packed[12:20] = bytes(8)
        corrupt.write_bytes(bytes(packed))
        self.assertFails(SpdSaveFailureKind.UNREADABLE, read_game_state, corrupt)
        nested = self.root / "nested.dat"
        nested.write_bytes(gzip.compress(b"[" * 100000))
        self.assertFails(SpdSaveFailureKind.UNREADABLE, read_game_state, nested)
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
        for index, version in enumerate((931, 933, 0)):
            path = self.write_json(
                f"v{index}.dat", GAME, lambda d, v=version: d.update(version=v)
            )
            self.assertFails(
                SpdSaveFailureKind.UNSUPPORTED_VERSION, read_game_state, path
            )
        for index, version in enumerate(("v4.0.3", None, 932.0, True)):
            path = self.write_json(
                f"t{index}.dat", GAME, lambda d, v=version: d.update(version=v)
            )
            self.assertFails(SpdSaveFailureKind.INVALID_FORMAT, read_game_state, path)
        missing = self.write_json("missing.dat", GAME, lambda d: d.pop("version"))
        self.assertFails(SpdSaveFailureKind.INVALID_FORMAT, read_game_state, missing)

    def test_too_large(self):
        path = self.root / "big.dat"
        path.write_bytes(gzip.compress(b" " * (MAX_DECOMPRESSED_BYTES + 10)))
        self.assertFails(SpdSaveFailureKind.TOO_LARGE, read_game_state, path)
        raw = self.root / "raw.dat"
        raw.write_bytes(b"0" * (MAX_COMPRESSED_BYTES + 1))
        self.assertFails(SpdSaveFailureKind.TOO_LARGE, read_game_state, raw)


class RecordTest(SaveTestCase):
    def test_latest_index_selects_record_not_last(self):
        best = dict(RECORD, win=True, score=999, depth=26)
        path = self.write_json(
            "rankings.dat",
            {"latest": 1, "records": [best, RECORD, dict(RECORD, score=5)]},
        )
        record = read_latest_record(path)
        self.assertFalse(record.win)
        self.assertEqual(
            (record.depth, record.score, record.custom_seed), (1, 133, "ABC-DEF-GHI")
        )
        self.assertTrue(record.cause.endswith("Hunger"))

    def test_win_is_read_as_win(self):
        path = self.write_json(
            "rankings.dat", {"latest": 0, "records": [dict(RECORD, win=True, depth=26)]}
        )
        self.assertTrue(read_latest_record(path).win)

    def test_optional_fields_are_none_not_filled(self):
        bare = {k: v for k, v in RECORD.items() if k not in ("cause", "custom_seed")}
        record = read_latest_record(
            self.write_json("rankings.dat", {"latest": 0, "records": [bare]})
        )
        self.assertIsNone(record.cause)
        self.assertIsNone(record.custom_seed)

    def test_bad_records(self):
        cases = [
            {"latest": 0, "records": []},
            {"latest": 0, "records": "x"},
            {"latest": 0, "records": [1]},
            {"records": [RECORD]},
            {"latest": 1, "records": [RECORD]},
            {"latest": -1, "records": [RECORD]},
            {"latest": True, "records": [RECORD]},
            {"latest": 0, "records": [dict(RECORD, win="no")]},
            {"latest": 0, "records": [dict(RECORD, version="v3.0")]},
            {"latest": 0, "records": [dict(RECORD, custom_seed=5)]},
            {"latest": 0, "records": [dict(RECORD, cause=5)]},
            {"latest": 0, "records": [dict(RECORD, cause=None)]},
            {"latest": 0, "records": [dict(RECORD, custom_seed=None)]},
        ]
        for index, value in enumerate(cases):
            path = self.write_json(f"r{index}.dat", value)
            with self.assertRaises(SpdSaveFailure):
                read_latest_record(path)


LEVEL = {
    "level": {
        "version": 932,
        "width": 3,
        "height": 2,
        "map": [1, 1, 4, 1, 2, 1],
        "mobs": [{"__className": "x.mobs.Rat", "pos": 4}],
        "heaps": [{"pos": 2}, {"pos": 5}],
    }
}


class LevelTest(SaveTestCase):
    def test_reads_level(self):
        level = read_level_state(self.write_json("depth1.dat", LEVEL))
        self.assertEqual((level.width, level.height, len(level.terrain)), (3, 2, 6))
        self.assertEqual(
            (level.mobs[0].class_name, level.mobs[0].position), ("x.mobs.Rat", 4)
        )
        self.assertEqual(level.heap_positions, (2, 5))

    def test_level_failures(self):
        def edit(function):
            return lambda d: function(d["level"])

        cases = [
            (SpdSaveFailureKind.INVALID_FORMAT, lambda d: d.pop("level")),
            (SpdSaveFailureKind.INVALID_FORMAT, edit(lambda lv: lv.update(map=[1, 2]))),
            (
                SpdSaveFailureKind.INVALID_FORMAT,
                edit(lambda lv: lv.update(map=[1, 1, 4, 1, 2, "1"])),
            ),
            (
                SpdSaveFailureKind.INVALID_FORMAT,
                edit(lambda lv: lv.update(width=0, map=[])),
            ),
            (
                SpdSaveFailureKind.INVALID_FORMAT,
                edit(lambda lv: lv.update(mobs=[{"pos": 1}])),
            ),
            (
                SpdSaveFailureKind.INVALID_FORMAT,
                edit(lambda lv: lv.update(mobs=[{"__className": "x", "pos": "1"}])),
            ),
            (SpdSaveFailureKind.INVALID_FORMAT, edit(lambda lv: lv.update(heaps=[{}]))),
            (SpdSaveFailureKind.INVALID_FORMAT, edit(lambda lv: lv.update(heaps="x"))),
            (
                SpdSaveFailureKind.UNSUPPORTED_VERSION,
                edit(lambda lv: lv.update(version=1)),
            ),
        ]
        for index, (kind, mutate) in enumerate(cases):
            self.assertFails(
                kind, read_level_state, self.write_json(f"d{index}.dat", LEVEL, mutate)
            )
        self.assertFails(
            SpdSaveFailureKind.NOT_FOUND, read_level_state, self.root / "none.dat"
        )


class CompareTest(SaveTestCase):
    def state(self):
        return read_game_state(self.write_json("game.dat", GAME))

    def test_fresh_compares_everything_recognized(self):
        verdicts = compare_state(
            self.state(), {"depth": 1, "hp": 19, "ht": 20}, fresh=True
        )
        self.assertIs(verdicts["depth"], SpdFieldVerdict.MATCH)
        self.assertIs(verdicts["hp"], SpdFieldVerdict.MISMATCH)
        self.assertIs(verdicts["ht"], SpdFieldVerdict.MATCH)
        self.assertIs(verdicts["strength"], SpdFieldVerdict.UNCHECKABLE)

    def test_stale_save_does_not_judge_volatile_fields(self):
        verdicts = compare_state(
            self.state(),
            {"depth": 2, "hp": 5, "seed": 1, "hero_class": "WARRIOR"},
            fresh=False,
        )
        self.assertIs(verdicts["hp"], SpdFieldVerdict.UNCHECKABLE)
        self.assertIs(verdicts["depth"], SpdFieldVerdict.UNCHECKABLE)
        self.assertIs(verdicts["seed"], SpdFieldVerdict.MISMATCH)
        self.assertIs(verdicts["hero_class"], SpdFieldVerdict.MATCH)

    def test_type_must_match(self):
        verdicts = compare_state(self.state(), {"depth": True, "hp": "20"}, fresh=True)
        self.assertIs(verdicts["depth"], SpdFieldVerdict.MISMATCH)
        self.assertIs(verdicts["hp"], SpdFieldVerdict.MISMATCH)


if __name__ == "__main__":
    unittest.main()
