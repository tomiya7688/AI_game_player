# SPDX-License-Identifier: GPL-3.0-or-later（このファイルのライセンス表示）
"""将棋の独立審判の試験。期待値は公知のperftと手で組んだ局面から決める。"""

import io
import json
import subprocess
import sys
import unittest
from pathlib import Path

import shogi

from tools.test_games.referees import shogi_referee as referee

ROOT = Path(__file__).resolve().parents[3]
PLAYERS = {"sente": "alice", "gote": "bob"}
# 同じ局面へ戻る4手（飛車を往復させ、王手はしない）。
SHUFFLE = ["2h3h", "8b7b", "3h2h", "7b8b"]
# 先手の飛車が王手し続ける局面と4手。
CHECKING_SFEN = "4k4/9/4R4/9/9/9/9/9/K8 w - 1"
CHECKING_CYCLE = ["5a4a", "5c4c", "4a5a", "4c5c"]
# 相入玉の局面。持駒は呼出し側が指定する。
ENTERED = "9/4K4/9/9/9/9/9/4k4/9 b {hands} 1"


# {
#   "責務": {"start": "試験用のMatchを開始する"},
#   "処理": ["固定のプレイヤーで審判を開始する"],
#   "引数": {"sfen": "開始局面", "time_control": "持ち時間"},
#   "戻り値": {"match": "ShogiMatch"}
# }
def start(sfen=None, time_control=None):
    return referee.ShogiMatch.start("m1", sfen, PLAYERS, time_control=time_control)


# {
#   "責務": {"play": "手番の側から順に着手を送る"},
#   "処理": ["現在の手番を読み、1手ずつ送る"],
#   "引数": {"match": "対象", "moves": "USI表記の列"},
#   "戻り値": {"receipt": "最後の受領記録"}
# }
def play(match, moves):
    receipt = None
    for usi in moves:
        side = match.public_observation("sente")["side_to_move"]
        receipt = match.submit_usi_move(side, usi, 10)
    return receipt


# {
#   "責務": "将棋の審判の受入条件を確かめる",
#   "フィールド": "なし"
# }
class ShogiRefereeTest(unittest.TestCase):
    def test_perft_from_the_initial_position(self):
        # {
        #   "責務": {"count": "指定した深さの局面数を数える"},
        #   "処理": ["審判の合法手を再帰でたどる"],
        #   "引数": {"board": "盤", "depth": "残りの深さ"},
        #   "戻り値": {"nodes": "局面数"}
        # }
        def count(board, depth):
            moves = referee.legal_moves(board)
            if depth == 1:
                return len(moves)
            total = 0
            for usi in moves:
                board.push(shogi.Move.from_usi(usi))
                total += count(board, depth - 1)
                board.pop()
            return total

        self.assertEqual(
            [count(shogi.Board(), depth) for depth in (1, 2, 3)], [30, 900, 25470]
        )

    def test_illegal_moves_forfeit_with_a_reason(self):
        initial = None
        pinned = "k3r4/9/9/9/9/9/9/4G4/4K4 b - 1"
        cases = [
            (initial, "7g7x", "malformed_usi"),
            (initial, "P*5e", "piece_not_in_hand"),
            (initial, "7g7f+", "illegal_promotion"),
            (initial, "7g7e", "illegal_movement"),
            (initial, "3c3d", "no_own_piece"),
            ("4k4/9/9/9/9/9/4P4/9/4K4 b P 1", "P*5e", "two_pawns"),
            ("k8/9/9/9/9/9/9/9/4K4 b P 1", "P*5a", "piece_without_a_move"),
            ("k8/4P4/9/9/9/9/9/9/4K4 b - 1", "5b5a", "promotion_required"),
            (pinned, "5h4h", "king_left_in_check"),
            # 王手されている手番が、王手を外さない手を指す。
            ("k3r4/9/9/9/9/9/9/9/4K4 b P 1", "P*7e", "king_left_in_check"),
        ]
        for sfen, usi, reason in cases:
            with self.subTest(usi=usi, reason=reason):
                match = start(sfen)
                receipt = match.submit_usi_move("sente", usi, 10)
                self.assertFalse(receipt.accepted)
                self.assertEqual(receipt.reason, reason)
                self.assertEqual(receipt.position_before, receipt.position_after)
                self.assertEqual(match.finalize().outcome, referee.WIN_GOTE)
                self.assertEqual(match.finalize().winner, "bob")

    def test_mandatory_and_optional_promotion(self):
        forced = start("k8/4P4/9/9/9/9/9/9/4K4 b - 1")
        self.assertTrue(forced.submit_usi_move("sente", "5b5a+", 10).accepted)
        optional = "k8/9/9/4P4/9/9/9/9/4K4 b - 1"
        moves = start(optional).public_observation("sente")["legal_moves"]
        self.assertIn("5d5c", moves)
        self.assertIn("5d5c+", moves)

    def test_pawn_drop_mate_is_refused_even_when_the_defender_is_pinned(self):
        # 後手の銀は5筋ではなく1段目の飛車にピンされ、1二の歩を取れない。
        sfen = "R6sk/9/8G/9/9/9/9/9/4K4 b P 1"
        # ライブラリはこの打ち歩詰めを合法とするので、審判の独立判定を確かめる。
        self.assertIn(shogi.Move.from_usi("P*1b"), shogi.Board(sfen).legal_moves)
        receipt = start(sfen).submit_usi_move("sente", "P*1b", 10)
        self.assertEqual(receipt.reason, "pawn_drop_mate")
        # 飛車がなければ銀で歩を取れるので、歩打ちの王手は合法。
        unpinned = start("7sk/9/8G/9/9/9/9/9/4K4 b P 1")
        self.assertTrue(unpinned.submit_usi_move("sente", "P*1b", 10).accepted)

    def test_checkmate_by_a_gold_drop_is_a_win(self):
        match = start("4k4/9/4P4/9/9/9/9/9/4K4 b G 1")
        receipt = match.submit_usi_move("sente", "G*5b", 10)
        self.assertEqual(receipt.event_type, "checkmate")
        self.assertEqual(match.finalize().outcome, referee.WIN_SENTE)
        self.assertEqual(match.finalize().winner, "alice")

    def test_repetition_is_replayed_with_colors_swapped_until_the_limit(self):
        match = start()
        self.assertEqual(play(match, SHUFFLE * 2 + SHUFFLE[:3]).event_type, "move")
        receipt = play(match, SHUFFLE[3:])
        self.assertEqual(receipt.event_type, "sennichite_replay")
        observed = match.public_observation("sente")
        self.assertEqual(observed["players"], {"sente": "bob", "gote": "alice"})
        self.assertEqual(observed["clock"], {"sente": 900000, "gote": 900000})
        self.assertFalse(observed["finished"])
        with self.assertRaises(referee.ShogiRefereeError):
            match.finalize()
        self.assertEqual(play(match, SHUFFLE * 9).event_type, "unresolved")
        result = match.finalize()
        self.assertEqual(result.outcome, referee.REPLAY_REQUIRED)
        self.assertTrue(result.unresolved)
        self.assertIsNone(result.winner)
        self.assertEqual(
            [game["game_id"] for game in result.games],
            ["m1#g1", "m1#g2", "m1#g3", "m1#g4"],
        )
        self.assertEqual(result.pair_id, "m1")
        self.assertEqual([len(game["moves"]) for game in result.games], [12] * 4)

    def test_perpetual_check_is_a_loss_for_the_checking_side(self):
        match = start(CHECKING_SFEN)
        self.assertEqual(
            play(match, CHECKING_CYCLE * 2 + CHECKING_CYCLE[:3]).event_type, "move"
        )
        self.assertEqual(
            play(match, CHECKING_CYCLE[3:]).event_type, "perpetual_check_loss"
        )
        self.assertEqual(match.finalize().outcome, referee.WIN_GOTE)
        self.assertEqual(match.finalize().reason, "perpetual_check")

    def test_jishogi_points_decide_or_replay(self):
        both = ENTERED.format(hands="2R2B4G4s4n4l18p")
        match = start(both)
        self.assertEqual(match.agree_jishogi("sente").event_type, "jishogi_offer")
        self.assertEqual(match.agree_jishogi("gote").event_type, "jishogi_replay")
        self.assertEqual(match.games[0]["end_reason"], "jishogi")

        short = start(ENTERED.format(hands="2R2B3G1g4s4n4l18p"))
        short.agree_jishogi("sente")
        self.assertEqual(short.agree_jishogi("gote").event_type, "jishogi_points")
        self.assertEqual(short.finalize().outcome, referee.WIN_GOTE)

        # 盤上の成駒も大駒の5点として数える。
        promoted = "9/4K4/+R8/9/9/9/9/4k4/9 b R2B4G4s4n4l18p 1"
        board = shogi.Board(promoted)
        rule = referee.load_profile("shogi-24point-v1")["jishogi"]
        self.assertEqual(referee.jishogi_points(board, shogi.BLACK, rule), 24)
        self.assertEqual(referee.jishogi_points(board, shogi.WHITE, rule), 30)

        unknown = start(ENTERED.format(hands="P"))
        unknown.agree_jishogi("sente")
        unknown.agree_jishogi("gote")
        self.assertEqual(unknown.finalize().outcome, referee.REPLAY_REQUIRED)
        self.assertTrue(unknown.finalize().unresolved)

    def test_jishogi_needs_entered_kings_and_a_move_cancels_the_offer(self):
        refused = start().agree_jishogi("sente")
        self.assertEqual(refused.reason, "kings_not_entered")
        match = start(ENTERED.format(hands="2R2B4G4s4n4l18p"))
        match.agree_jishogi("sente")
        self.assertTrue(play(match, ["5b4b"]).accepted)
        self.assertEqual(match.agree_jishogi("gote").event_type, "jishogi_offer")

    def test_entering_king_declaration_is_never_a_win(self):
        match = start(ENTERED.format(hands="2R2B4G4s4n4l18p"))
        receipt = match.declare_nyugyoku("sente", 10)
        self.assertEqual(receipt.event_type, "unresolved")
        result = match.finalize()
        self.assertEqual(result.outcome, referee.REPLAY_REQUIRED)
        self.assertTrue(result.unresolved)
        self.assertIsNone(result.winner)

    def test_clock_boundary(self):
        control = {"main_ms": 1000, "byoyomi_ms": 500}
        match = start(time_control=control)
        self.assertTrue(match.submit_usi_move("sente", "7g7f", 1499).accepted)
        self.assertTrue(match.submit_usi_move("gote", "3c3d", 10).accepted)
        self.assertEqual(match.public_observation("sente")["clock"]["sente"], 0)
        self.assertTrue(match.submit_usi_move("sente", "2g2f", 499).accepted)
        self.assertTrue(match.submit_usi_move("gote", "8c8d", 10).accepted)
        receipt = match.submit_usi_move("sente", "2f2e", 500)
        self.assertEqual(receipt.reason, "timeout")
        self.assertEqual(match.finalize().outcome, referee.WIN_GOTE)
        exact = start(time_control=control)
        self.assertEqual(exact.submit_usi_move("sente", "7g7f", 1500).reason, "timeout")

    def test_out_of_turn_and_finished_submissions_are_refused(self):
        match = start()
        before = match.public_observation("gote")
        receipt = match.submit_usi_move("gote", "3c3d", 10)
        self.assertEqual(receipt.reason, "out_of_turn")
        self.assertEqual(match.public_observation("gote"), before)
        match.submit_usi_move("sente", "resign", 10)
        self.assertEqual(match.finalize().outcome, referee.WIN_GOTE)
        late = match.submit_usi_move("gote", "3c3d", 10)
        self.assertEqual(late.reason, "match_finished")

    def test_infrastructure_failure_has_no_winner(self):
        match = start()
        match.report_infra_failure("provider unavailable")
        self.assertEqual(match.finalize().outcome, referee.INFRA_INVALID)
        self.assertIsNone(match.finalize().winner)

    def test_record_replays_to_the_same_position_and_signature(self):
        match = start()
        match.submit_usi_move("gote", "3c3d", 10)
        play(match, SHUFFLE * 3 + ["7g7f", "resign"])
        record = json.loads(json.dumps(match.export_record()))
        result = referee.verify_record(record)
        self.assertEqual(result, match.finalize())
        record["operations"][1][2] = "7g7f"
        with self.assertRaises(referee.ShogiRefereeError):
            referee.verify_record(record)
        with self.assertRaises(referee.ShogiRefereeError):
            referee.verify_record({"match_id": "m1"})

    def test_invalid_positions_and_inputs_are_rejected(self):
        for sfen in (
            "4k4/9/9/9/9/9/4P4/4P4/4K4 b - 1",
            "4k4/9/9/9/9/9/9/9/4K4 b K 1",
            "4k4/9/9/9/9/9/9/9/9 b - 1",
            "4k4/9/9/9/9/9/9/9/4K4 b 3R 1",
            "4k4/4R4/9/9/9/9/9/9/4K4 b - 1",
            "4k4/4G4/4P4/9/9/9/9/9/4K4 w - 1",
            "4P3k/9/9/9/9/9/9/9/4K4 b - 1",
            "not a position",
        ):
            with self.subTest(sfen=sfen), self.assertRaises(referee.ShogiRefereeError):
                start(sfen)
        for players in ({"sente": "a", "gote": "a"}, {"sente": "a"}):
            with self.assertRaises(referee.ShogiRefereeError):
                referee.ShogiMatch.start("m1", None, players)
        with self.assertRaises(referee.ShogiRefereeError):
            start().submit_usi_move("sente", "7g7f", -1)

    def test_hand_order_does_not_change_the_repetition_key(self):
        template = "4k4/9/9/9/9/9/9/9/4K4 b {} 1"
        first = shogi.Board(template.format("BPr"))
        second = shogi.Board(template.format("rPB"))
        self.assertEqual(first.sfen(), second.sfen())

    def test_observation_is_identical_and_hides_referee_state(self):
        match = start()
        play(match, ["7g7f"])
        observed = match.public_observation("sente")
        self.assertEqual(observed, match.public_observation("gote"))
        self.assertEqual(len(observed["legal_moves"]), 30)
        # 平手の開始後1手では、どちらも持駒がない。
        self.assertEqual(observed["hands"], "-")
        self.assertEqual(start().public_observation("sente")["hands"], "-")
        self.assertFalse([key for key in observed if key.startswith("_")])
        self.assertNotIn("operations", observed)
        observed["record"][0]["moves"].clear()
        self.assertEqual(len(match.games[0]["moves"]), 1)

    def test_line_protocol_serves_a_match(self):
        requests = [
            {"op": "observe", "side": "sente"},
            {"op": "start", "match_id": "m1", "initial_sfen": None, "players": PLAYERS},
            {"op": "move", "side": "sente", "usi": "resign", "elapsed_ms": 1},
            {"op": "finalize"},
            {"op": "unknown"},
        ]
        writer = io.StringIO()
        referee.serve(io.StringIO("\n".join(map(json.dumps, requests))), writer)
        replies = [json.loads(line) for line in writer.getvalue().splitlines()]
        self.assertEqual(
            [reply["ok"] for reply in replies], [False, True, True, True, False]
        )
        self.assertEqual(replies[3]["value"]["outcome"], referee.WIN_GOTE)

    def test_referee_loads_without_the_gui_fixture(self):
        code = (
            "import sys, tools.test_games.referees.shogi_referee\n"
            "assert 'pygame' not in sys.modules\n"
            "assert 'tools.test_games.games.shogi' not in sys.modules\n"
        )
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)

    def test_runtime_sources_do_not_import_gpl_fixtures(self):
        for path in (ROOT / "src").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(
                text, r"(?m)^\s*(import|from)\s+(shogi|tools\.test_games)\b", str(path)
            )


if __name__ == "__main__":
    unittest.main()
