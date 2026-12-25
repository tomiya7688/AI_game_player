# SPDX-License-Identifier: GPL-3.0-or-later（このファイルのライセンス表示）
"""オセロ審判（tools/test_games/referees/othello_referee.py）の単体試験。"""

from __future__ import annotations

import copy
import unittest

from tools.test_games.referees import othello_referee as ref
from tools.test_games.referees.othello_referee import (
    BLACK,
    EMPTY,
    PASS,
    WHITE,
    Move,
    OthelloReferee,
    RecordError,
)

# 既知の値。WOF通常オセロの初期局面からのperft。
KNOWN_PERFT = {1: 4, 2: 12, 3: 56, 4: 244, 5: 1396}


# {
#   "責務": "指定したマスだけを置いた8行の局面を作る",
#   "処理": ["全マスを既定値で埋める", "指定のマスを書き換える", "行ごとの文字列にする"],
#   "引数": {"cells": "座標と文字の対応", "default": "既定の文字"},
#   "戻り値": {"rows": "8行の文字列"}
# }
def _rows_with(cells: dict[tuple[int, int], str], default: str = ".") -> list[str]:
    grid = [[default] * 8 for _ in range(8)]
    for (x, y), char in cells.items():
        grid[y][x] = char
    return ["".join(row) for row in grid]


# {
#   "責務": "最後の1マス（h8）だけが空いた局面を作り、黒が打つと終局する形にする",
#   "処理": ["h8を空け、g8の白をf8の黒で挟む形を置く", "残りのマスを黒と白に分けて数を調整する"],
#   "引数": {"extra_black": "残りのマスのうち黒にする数"},
#   "戻り値": {"rows": "8行の局面"}
# }
def _endgame_rows(extra_black: int) -> list[str]:
    cells = {(6, 7): "W", (5, 7): "B", (7, 6): "B", (6, 6): "B"}
    cells[(7, 7)] = "."
    remaining = [(x, y) for y in range(8) for x in range(8) if (x, y) not in cells]
    for index, cell in enumerate(remaining):
        cells[cell] = "B" if index < extra_black else "W"
    return _rows_with(cells)


# {
#   "責務": "各手番で最初の合法手を選び、終局まで指す（試験用の決まった対局）",
#   "処理": ["終局まで繰り返す", "合法手が無ければpassを提出する", "合法手があれば先頭の手を提出する"],
#   "引数": {"referee": "対局"},
#   "戻り値": []
# }
def _play_greedy(referee: OthelloReferee) -> None:
    while referee.status == ref.STATUS_PLAYING:
        color = referee.turn
        moves = referee.legal_moves(color)
        move = Move(*moves[0]) if moves else PASS
        receipt = referee.submit(color, move)
        assert receipt.status == ref.STATUS_ACCEPTED, receipt


class TestInitialPosition(unittest.TestCase):
    """初期局面と合法手の試験。"""

    def test_black_opening_moves(self) -> None:
        referee = OthelloReferee.start()
        self.assertEqual(
            set(referee.legal_moves(BLACK)), {(3, 2), (2, 3), (5, 4), (4, 5)}
        )
        self.assertEqual(len(referee.legal_moves(WHITE)), 4)

    def test_initial_stone_counts(self) -> None:
        board = ref.initial_board()
        self.assertEqual(ref.count_stones(board, BLACK), 2)
        self.assertEqual(ref.count_stones(board, WHITE), 2)

    def test_perft_matches_known_values(self) -> None:
        for depth, expected in KNOWN_PERFT.items():
            with self.subTest(depth=depth):
                self.assertEqual(ref.perft(ref.initial_board(), BLACK, depth), expected)


class TestMoveRules(unittest.TestCase):
    """着手の合法性・反転・拒否の試験。"""

    def test_flip_in_one_direction(self) -> None:
        referee = OthelloReferee.start()
        receipt = referee.submit(BLACK, "f5")
        self.assertEqual(receipt.status, ref.STATUS_ACCEPTED)
        self.assertEqual(receipt.flips, ((4, 4),))
        self.assertEqual(receipt.next_turn, WHITE)

    def test_multi_direction_flips_are_simultaneous(self) -> None:
        rows = _rows_with(
            {
                (3, 2): "W",
                (4, 2): "B",
                (2, 3): "W",
                (2, 4): "B",
                (3, 3): "W",
                (4, 4): "B",
            }
        )
        board = OthelloReferee.from_rows(rows, BLACK).board
        reason, flips = ref.check_place(board, BLACK, 2, 2)
        self.assertIsNone(reason)
        self.assertEqual(flips, ((2, 3), (3, 2), (3, 3)))

    def test_square_without_flip_is_forfeit(self) -> None:
        referee = OthelloReferee.start()
        receipt = referee.submit(BLACK, "a1")
        self.assertEqual(receipt.status, ref.STATUS_FORFEIT)
        self.assertEqual(receipt.reason, "no_flip")
        self.assertEqual(referee.status, ref.STATUS_FINISHED)
        self.assertEqual(referee.result.outcome, ref.OUTCOME_FORFEIT)
        self.assertEqual(referee.result.winner, WHITE)

    def test_occupied_square_is_forfeit(self) -> None:
        receipt = OthelloReferee.start().submit(BLACK, Move(3, 3))
        self.assertEqual(
            (receipt.status, receipt.reason), (ref.STATUS_FORFEIT, "occupied")
        )

    def test_out_of_board_is_forfeit(self) -> None:
        receipt = OthelloReferee.start().submit(BLACK, Move(8, 0))
        self.assertEqual(
            (receipt.status, receipt.reason), (ref.STATUS_FORFEIT, "out_of_board")
        )

    def test_malformed_and_wrong_turn_are_refused_without_state_change(self) -> None:
        referee = OthelloReferee.start()
        before = referee.digest
        self.assertEqual(referee.submit(BLACK, "z9").reason, "malformed_move")
        self.assertEqual(referee.submit(BLACK, 5).reason, "malformed_move")
        self.assertEqual(referee.submit("red", "f5").reason, "unknown_color")
        receipt = referee.submit(WHITE, "f5")
        self.assertEqual(
            (receipt.status, receipt.reason), (ref.STATUS_REFUSED, "out_of_turn")
        )
        self.assertEqual(referee.digest, before)
        self.assertEqual(referee.status, ref.STATUS_PLAYING)

    def test_pass_with_legal_moves_is_forfeit(self) -> None:
        receipt = OthelloReferee.start().submit(BLACK, "pass")
        self.assertEqual(
            (receipt.status, receipt.reason),
            (ref.STATUS_FORFEIT, "pass_with_legal_moves"),
        )

    def test_pass_is_accepted_when_no_legal_move(self) -> None:
        rows = _rows_with({(0, 0): "W", (1, 0): "B"})
        referee = OthelloReferee.from_rows(rows, BLACK)
        self.assertEqual(referee.legal_moves(BLACK), ())
        receipt = referee.submit(BLACK, "pass")
        self.assertEqual(receipt.status, ref.STATUS_ACCEPTED)
        self.assertEqual(receipt.next_turn, WHITE)

    def test_neither_side_can_move_ends_the_game(self) -> None:
        referee = OthelloReferee.from_rows(_rows_with({(0, 0): "W"}), BLACK)
        receipt = referee.submit(BLACK, "pass")
        self.assertEqual(receipt.status, ref.STATUS_ACCEPTED)
        self.assertEqual(referee.status, ref.STATUS_FINISHED)
        self.assertEqual(referee.result.outcome, ref.OUTCOME_WIN_WHITE)
        self.assertEqual(referee.submit(WHITE, "pass").reason, "match_finished")


class TestEndgame(unittest.TestCase):
    """終局と石数の試験。"""

    def test_equal_stones_is_draw(self) -> None:
        referee = OthelloReferee.from_rows(_endgame_rows(27), BLACK)
        receipt = referee.submit(BLACK, "h8")
        self.assertEqual(receipt.status, ref.STATUS_ACCEPTED)
        self.assertEqual(receipt.flips, ((6, 7),))
        result = referee.result
        self.assertEqual(result.outcome, ref.OUTCOME_DRAW)
        self.assertIsNone(result.winner)
        self.assertEqual((result.black_count, result.white_count), (32, 32))
        self.assertEqual(result.empty_count, 0)

    def test_all_stones_black_win(self) -> None:
        referee = OthelloReferee.from_rows(_endgame_rows(59), BLACK)
        referee.submit(BLACK, "h8")
        result = referee.result
        self.assertEqual(result.outcome, ref.OUTCOME_WIN_BLACK)
        self.assertEqual(result.winner, BLACK)
        self.assertEqual((result.black_count, result.white_count), (64, 0))

    def test_real_one_stone_win_for_black(self) -> None:
        # 黒3石・白2石で、空きを残したまま両者とも打てずに終局する局面。
        rows = [
            "BW.....W",
            "........",
            "........",
            "........",
            "........",
            "........",
            "........",
            ".......W",
        ]
        referee = OthelloReferee.from_rows(rows, BLACK)
        receipt = referee.submit(BLACK, "c1")
        self.assertEqual(receipt.flips, ((1, 0),))
        self.assertEqual(receipt.status, ref.STATUS_ACCEPTED)
        result = referee.result
        self.assertEqual(result.outcome, ref.OUTCOME_WIN_BLACK)
        self.assertEqual(result.winner, BLACK)
        self.assertEqual((result.black_count, result.white_count), (3, 2))
        self.assertEqual(result.empty_count, 59)

    def test_real_one_stone_win_for_white(self) -> None:
        # 白3石・黒2石の対称な局面。白番で終局し、勝者は白になる。
        rows = [
            "WB.....B",
            "........",
            "........",
            "........",
            "........",
            "........",
            "........",
            ".......B",
        ]
        referee = OthelloReferee.from_rows(rows, WHITE)
        referee.submit(WHITE, "c1")
        result = referee.result
        self.assertEqual(result.outcome, ref.OUTCOME_WIN_WHITE)
        self.assertEqual(result.winner, WHITE)
        self.assertEqual((result.black_count, result.white_count), (2, 3))

    def test_move_after_finish_is_refused(self) -> None:
        referee = OthelloReferee.from_rows(_endgame_rows(27), BLACK)
        referee.submit(BLACK, "h8")
        self.assertEqual(referee.submit(WHITE, "pass").reason, "match_finished")

    def test_board_square_empty_value(self) -> None:
        self.assertEqual(OthelloReferee.start().board.count(EMPTY), 60)


class TestRecord(unittest.TestCase):
    """棋譜の書出し・読直し・改ざん検出の試験。"""

    # {
    #   "責務": "試験用の終局した棋譜を作る",
    #   "処理": ["貪欲な対局を終局まで指す", "棋譜の辞書を作って返す"],
    #   "引数": [],
    #   "戻り値": {"record": "棋譜の辞書"}
    # }
    def _finished_game(self) -> dict:
        referee = OthelloReferee.start()
        _play_greedy(referee)
        return referee.to_record()

    def test_round_trip_reproduces_result_and_digest(self) -> None:
        referee = OthelloReferee.start()
        _play_greedy(referee)
        text = ref.to_text(referee.to_record())
        replayed = ref.replay(ref.from_text(text))
        self.assertEqual(replayed.result, referee.result)
        self.assertEqual(replayed.digest, referee.digest)
        self.assertEqual(replayed.status, ref.STATUS_FINISHED)

    def test_recorded_multi_flip_move_is_present(self) -> None:
        record = self._finished_game()
        self.assertTrue(any(len(move["flips"]) >= 2 for move in record["moves"]))

    def test_dropped_flip_is_detected(self) -> None:
        record = self._finished_game()
        tampered = copy.deepcopy(record)
        target = next(move for move in tampered["moves"] if len(move["flips"]) >= 2)
        target["flips"] = target["flips"][1:]
        self._assert_record_error(tampered, "flips_mismatch")

    def test_changed_digest_is_detected(self) -> None:
        tampered = copy.deepcopy(self._finished_game())
        tampered["moves"][0]["digest"] = "0" * 64
        self._assert_record_error(tampered, "digest_mismatch")

    def test_wrong_color_is_detected(self) -> None:
        tampered = copy.deepcopy(self._finished_game())
        tampered["moves"][0]["color"] = WHITE
        self._assert_record_error(tampered, "out_of_turn")

    def test_changed_result_is_detected(self) -> None:
        tampered = copy.deepcopy(self._finished_game())
        tampered["result"]["black_count"] += 1
        self._assert_record_error(tampered, "result_mismatch")

    def test_move_after_finish_is_detected(self) -> None:
        tampered = copy.deepcopy(self._finished_game())
        tampered["moves"].append(copy.deepcopy(tampered["moves"][-1]))
        self._assert_record_error(tampered, "after_finish")

    def test_forfeit_record_is_replayed_and_checked(self) -> None:
        referee = OthelloReferee.start()
        referee.submit(BLACK, "a1")
        record = referee.to_record()
        replayed = ref.replay(record)
        self.assertEqual(replayed.result.outcome, ref.OUTCOME_FORFEIT)
        tampered = copy.deepcopy(record)
        tampered["forfeit"]["reason"] = "illegal_move"
        self._assert_record_error(tampered, "receipt_mismatch")

    def test_position_from_rows_cannot_be_recorded(self) -> None:
        referee = OthelloReferee.from_rows(_rows_with({(0, 0): "W"}), BLACK)
        with self.assertRaises(RecordError) as ctx:
            referee.to_record()
        self.assertEqual(ctx.exception.code, "start")

    def test_bad_text_is_rejected_with_a_typed_code(self) -> None:
        cases = {
            '{"format": "a", "format": "b"}': "duplicate_key",
            "{not json": "json",
            "[1, 2]": "schema",
            "x" * (ref.MAX_RECORD_BYTES + 1): "too_large",
        }
        for text, code in cases.items():
            with self.subTest(code=code):
                with self.assertRaises(RecordError) as ctx:
                    ref.from_text(text)
                self.assertEqual(ctx.exception.code, code)

    def test_unknown_version_is_rejected(self) -> None:
        tampered = copy.deepcopy(self._finished_game())
        tampered["format_version"] = 2
        self._assert_record_error(tampered, "version")

    def test_bad_notation_is_schema_error(self) -> None:
        tampered = copy.deepcopy(self._finished_game())
        tampered["moves"][0]["move"] = "z9"
        self._assert_record_error(tampered, "schema")

    # {
    #   "責務": "棋譜の再検証が指定の種類の誤りで拒否することを確かめる",
    #   "処理": ["棋譜を再生する", "RecordErrorのcodeを比べる"],
    #   "引数": {"record": "改ざんした棋譜", "code": "期待する誤りの種類"},
    #   "戻り値": []
    # }
    def test_result_count_types_are_checked(self) -> None:
        # 結果の数は整数だけ受理する。false や 0.0 は値が同じでも拒否する。
        for field, value in (("move_count", False), ("black_count", 32.0)):
            with self.subTest(field=field):
                tampered = copy.deepcopy(self._finished_game())
                tampered["result"][field] = value
                self._assert_record_error(tampered, "schema")

    def test_lone_surrogate_text_is_a_typed_error(self) -> None:
        with self.assertRaises(RecordError) as ctx:
            ref.from_text('{"x": "\ud800"}')
        self.assertEqual(ctx.exception.code, "json")

    def test_deeply_nested_json_is_a_typed_error(self) -> None:
        with self.assertRaises(RecordError) as ctx:
            ref.from_text("[" * 100000)
        self.assertEqual(ctx.exception.code, "json")

    def _assert_record_error(self, record: dict, code: str) -> None:
        with self.assertRaises(RecordError) as ctx:
            ref.replay(record)
        self.assertEqual(ctx.exception.code, code)


if __name__ == "__main__":
    unittest.main()
