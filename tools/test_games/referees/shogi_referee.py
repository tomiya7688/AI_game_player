# SPDX-License-Identifier: GPL-3.0-or-later（このファイルのライセンス表示）
"""通常の9×9将棋の独立審判。

盤の表現と擬似合法手はGPLの固定版python-shogiを再利用し、自玉の王手放置、打ち歩詰め、
千日手、持将棋、時計、指し直しは審判が判定する。画面や対局用CPUのfixtureには依存しない。
規則の根拠はIssue #737本文で、公式原文との照合は未実施（設計書のDG-1を参照）。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, TextIO

import shogi

# rule profileの正本。
PROTOCOL_PATH = Path(__file__).with_name("shogi_protocol_v1.json")
# 手番の呼び名と、python-shogiの色。
SIDES = {"sente": shogi.BLACK, "gote": shogi.WHITE}
# 結果の種類。
WIN_SENTE = "WIN_SENTE"
WIN_GOTE = "WIN_GOTE"
DRAW = "DRAW"
REPLAY_REQUIRED = "REPLAY_REQUIRED"
INFRA_INVALID = "INFRA_INVALID"
# 駒種ごとの総数の上限（成駒は元の駒として数える）。
PIECE_LIMITS = {"p": 18, "l": 4, "n": 4, "s": 4, "g": 4, "b": 2, "r": 2, "k": 2}
# 持将棋で大駒として数える駒種。
MAJOR_PIECES = (shogi.BISHOP, shogi.ROOK, shogi.PROM_BISHOP, shogi.PROM_ROOK)
# 持駒欄の書式。玉と成駒は持駒にできない。
HAND_PATTERN = re.compile(r"-|(?:(?:[1-9]\d?)?[PLNSGBRplnsgbr])+")


# {
#   "責務": "審判への入力や操作が不正なことを表す例外",
#   "フィールド": "なし（ValueErrorの理由文だけを持つ）"
# }
class ShogiRefereeError(ValueError):
    """審判が受け付けられない入力。"""


# {
#   "責務": "1回の送信に対する審判の受領記録",
#   "フィールド": {
#     "accepted": "送信を受理して対局へ反映したか",
#     "reason": "拒否や反則などの理由。通常の着手は空文字",
#     "position_before": "操作前のSFEN",
#     "position_after": "操作後のSFEN（指し直し時は次の対局の開始局面）",
#     "clock": "先後ごとの残り持ち時間（ミリ秒）",
#     "event_type": "move, refused, forfeit, resign, checkmate, perpetual_check_loss, sennichite_replay, jishogi_offer, jishogi_replay, jishogi_points, unresolved, infra のいずれか"
#   }
# }
@dataclass(frozen=True)
class MoveReceipt:
    accepted: bool
    reason: str
    position_before: str
    position_after: str
    clock: Mapping[str, int]
    event_type: str


# {
#   "責務": "終局したMatchの結果と全棋譜",
#   "フィールド": {
#     "match_id": "Matchの識別子",
#     "pair_id": "元の対局と指し直しをまとめる識別子",
#     "outcome": "WIN_SENTE, WIN_GOTE, DRAW, REPLAY_REQUIRED, INFRA_INVALID のいずれか",
#     "winner": "勝者のプレイヤーID。勝者がなければNone",
#     "reason": "終局の根拠",
#     "unresolved": "規則で決着できずに打ち切ったか",
#     "rule_profile": "rule profileの名前",
#     "rule_version": "rule profileの版",
#     "games": "元の対局と指し直しの、先後割当・開始局面・着手・終了理由",
#     "final_sfen": "最後の局面",
#     "signature": "操作列と結果のSHA-256"
#   }
# }
@dataclass(frozen=True)
class MatchResult:
    match_id: str
    pair_id: str
    outcome: str
    winner: str | None
    reason: str
    unresolved: bool
    rule_profile: str
    rule_version: int
    games: tuple[Mapping[str, Any], ...]
    final_sfen: str
    signature: str


# {
#   "責務": {"load_profile": "protocol JSONからrule profileを読む"},
#   "処理": ["JSONを読み込む", "指定名と一致することを確かめる"],
#   "引数": {"name": "rule profileの名前"},
#   "戻り値": {"profile": "rule profileの辞書"}
# }
def load_profile(name: str) -> dict[str, Any]:
    profile = json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))
    if name != profile["rule_profile"]:
        raise ShogiRefereeError(f"unknown rule profile: {name!r}")
    return profile


# {
#   "責務": {"_is_legal": "擬似合法手が、王手放置と打ち歩詰めを含まないかを判定する"},
#   "処理": ["手を適用する", "自玉に王手が残れば不可", "歩打ちの王手で相手に合法な応手がなければ不可", "手を戻す"],
#   "引数": {"board": "作業用の盤（呼出し後は元の局面に戻る）", "move": "擬似合法手"},
#   "戻り値": {"legal": "合法ならTrue"}
# }
def _is_legal(board: shogi.Board, move: shogi.Move) -> bool:
    board.push(move)
    try:
        if board.was_suicide():
            return False
        if move.drop_piece_type == shogi.PAWN and board.is_check():
            # ライブラリの打ち歩詰め判定は飛び駒の利きとピンを見ないので、応手を実際に調べる。
            return any(
                _is_legal(board, reply) for reply in list(board.pseudo_legal_moves)
            )
        return True
    finally:
        board.pop()


# {
#   "責務": {"legal_moves": "手番の合法手をUSI表記で列挙する"},
#   "処理": ["作業用の盤を複製する", "擬似合法手を審判の条件で絞る", "USI表記で整列する"],
#   "引数": {"board": "対象の盤"},
#   "戻り値": {"moves": "整列したUSI表記のリスト"}
# }
def legal_moves(board: shogi.Board) -> list[str]:
    scratch = shogi.Board(board.sfen())
    return sorted(
        move.usi()
        for move in list(scratch.pseudo_legal_moves)
        if _is_legal(scratch, move)
    )


# {
#   "責務": {"parse_position": "開始局面のSFENを検証して盤を作る"},
#   "処理": [
#     "持駒欄の書式と読込みを確かめる",
#     "玉の枚数と駒の総数を確かめる",
#     "二歩、行き所のない駒、手番でない側の王手、合法手の有無を確かめる"
#   ],
#   "引数": {"sfen": "4欄のSFEN"},
#   "戻り値": {"board": "検証済みの盤"}
# }
def parse_position(sfen: str) -> shogi.Board:
    parts = sfen.split() if isinstance(sfen, str) else []
    if len(parts) != 4 or not HAND_PATTERN.fullmatch(parts[2]):
        raise ShogiRefereeError(f"invalid SFEN: {sfen!r}")
    try:
        board = shogi.Board(sfen)
    except (ValueError, KeyError, IndexError) as error:
        raise ShogiRefereeError(f"invalid SFEN: {sfen!r}") from error

    # 盤上と持駒を合わせた枚数を、成駒を元へ戻して数える。
    total = Counter(c.lower() for c in parts[0] if c.isalpha())
    for count, symbol in re.findall(r"(\d*)([A-Za-z])", parts[2]):
        total[symbol.lower()] += int(count or 1)
    over = [kind for kind, count in total.items() if count > PIECE_LIMITS[kind]]
    if over or parts[0].count("K") != 1 or parts[0].count("k") != 1:
        raise ShogiRefereeError(f"impossible piece counts: {sfen!r}")

    pawn_files: set[tuple[int, int]] = set()
    for square in range(81):
        piece = board.piece_at(square)
        if piece is None:
            continue
        if not shogi.can_move_without_promotion(square, piece.piece_type, piece.color):
            raise ShogiRefereeError(f"piece without a move: {sfen!r}")
        if piece.piece_type == shogi.PAWN:
            key = (piece.color, square % 9)
            if key in pawn_files:
                raise ShogiRefereeError(f"two pawns in a file: {sfen!r}")
            pawn_files.add(key)

    if board.was_suicide():
        raise ShogiRefereeError(f"side not to move is in check: {sfen!r}")
    if not legal_moves(board):
        raise ShogiRefereeError(f"position is already finished: {sfen!r}")
    return board


# {
#   "責務": {"refusal_reason": "合法手でない着手の理由を分類する"},
#   "処理": ["USIとして読めるか確かめる", "打つ手と動かす手に分けて、違反した条件を調べる"],
#   "引数": {"board": "着手前の盤", "usi": "送信されたUSI表記"},
#   "戻り値": {"reason": "反則の理由"}
# }
def refusal_reason(board: shogi.Board, usi: str) -> str:
    try:
        move = shogi.Move.from_usi(usi)
        if move.usi() != usi:
            return "malformed_usi"
    except (ValueError, KeyError, IndexError):
        return "malformed_usi"
    target = board.piece_at(move.to_square)

    if move.drop_piece_type:
        if not board.has_piece_in_hand(move.drop_piece_type, board.turn):
            return "piece_not_in_hand"
        if target is not None:
            return "destination_occupied"
        if not shogi.can_move_without_promotion(
            move.to_square, move.drop_piece_type, board.turn
        ):
            return "piece_without_a_move"
        if board.is_double_pawn(move.to_square, move.drop_piece_type):
            return "two_pawns"
    else:
        piece = board.piece_at(move.from_square)
        if piece is None or piece.color != board.turn:
            return "no_own_piece"
        if not move.promotion and not shogi.can_move_without_promotion(
            move.to_square, piece.piece_type, board.turn
        ):
            return "promotion_required"
        if move not in board.pseudo_legal_moves:
            return "illegal_promotion" if move.promotion else "illegal_movement"

    scratch = shogi.Board(board.sfen())
    scratch.push(move)
    if scratch.was_suicide():
        return "king_left_in_check"
    return "pawn_drop_mate" if move.drop_piece_type else "illegal_movement"


# {
#   "責務": {"jishogi_points": "持将棋の24点法で、一方の点数を数える"},
#   "処理": ["盤上の玉以外の駒を数える", "持駒を加える", "飛角と成駒は大駒の点数にする"],
#   "引数": {"board": "対象の盤", "color": "python-shogiの色", "rule": "profileのjishogi節"},
#   "戻り値": {"points": "点数"}
# }
def jishogi_points(board: shogi.Board, color: int, rule: Mapping[str, int]) -> int:
    pieces = [
        piece.piece_type
        for square in range(81)
        if (piece := board.piece_at(square)) is not None and piece.color == color
    ]
    pieces += list(board.pieces_in_hand[color].elements())
    return sum(
        rule["major_points"] if kind in MAJOR_PIECES else rule["minor_points"]
        for kind in pieces
        if kind != shogi.KING
    )


# {
#   "責務": "1つのMatch（元の対局と指し直し）の状態、時計、棋譜、終局を管理する",
#   "フィールド": {
#     "match_id": "Matchの識別子",
#     "initial_sfen": "開始局面",
#     "players": "現在の対局の先後からプレイヤーIDへの対応",
#     "profile": "rule profile",
#     "time_control": "持ち時間と秒読み",
#     "board": "現在の盤（非公開）",
#     "clock": "先後ごとの残り持ち時間",
#     "games": "公開棋譜（対局ごと）",
#     "_history": "千日手判定用の局面鍵と王手の履歴（非公開）",
#     "_operations": "再生用の操作列（非公開）",
#     "_consent": "持将棋に同意した側",
#     "_ended": "終局時の結果、勝者、根拠、未解決の印。対局中はNone"
#   }
# }
class ShogiMatch:
    """独立審判が管理する1つのMatch。"""

    # {
    #   "責務": "検証済みの入力からMatchを初期化する",
    #   "処理": ["入力を保持する", "最初の対局を始める"],
    #   "引数": {
    #     "match_id": "識別子",
    #     "initial_sfen": "開始局面",
    #     "players": "senteとgoteのID",
    #     "profile": "rule profile",
    #     "time_control": "持ち時間と秒読み"
    #   },
    #   "戻り値": []
    # }
    def __init__(
        self,
        match_id: str,
        initial_sfen: str,
        players: Mapping[str, str],
        profile: Mapping[str, Any],
        time_control: Mapping[str, int],
    ) -> None:
        self.match_id = match_id
        self.initial_sfen = initial_sfen
        self.players = dict(players)
        self._first_players = dict(players)
        self.profile = profile
        self.time_control = dict(time_control)
        self.games: list[dict[str, Any]] = []
        self._operations: list[list[Any]] = []
        self._ended: tuple[str, str | None, str, bool] | None = None
        self._new_game()

    # {
    #   "責務": "入力を検証してMatchを開始する",
    #   "処理": ["識別子、プレイヤー、profile、時計、局面を検証する", "Matchを作る"],
    #   "引数": {
    #     "match_id": "空でない識別子",
    #     "initial_sfen": "開始局面。Noneはprofileの平手",
    #     "players": "senteとgoteの別々のID",
    #     "rule_profile": "rule profileの名前",
    #     "time_control": "main_msとbyoyomi_ms。Noneはprofileの値"
    #   },
    #   "戻り値": {"match": "ShogiMatch"}
    # }
    @classmethod
    def start(
        cls,
        match_id: str,
        initial_sfen: str | None,
        players: Mapping[str, str],
        rule_profile: str = "shogi-24point-v1",
        time_control: Mapping[str, int] | None = None,
    ) -> ShogiMatch:
        if not isinstance(match_id, str) or not match_id:
            raise ShogiRefereeError("match_id is required")
        if (
            not isinstance(players, Mapping)
            or set(players) != set(SIDES)
            or not all(isinstance(p, str) and p for p in players.values())
            or players["sente"] == players["gote"]
        ):
            raise ShogiRefereeError("players must name distinct sente and gote")
        profile = load_profile(rule_profile)
        clock = dict(time_control or profile["time_control"])
        if set(clock) != {"main_ms", "byoyomi_ms"} or not all(
            type(value) is int and value >= 0 for value in clock.values()
        ):
            raise ShogiRefereeError("time_control needs main_ms and byoyomi_ms")
        if not any(clock.values()):
            raise ShogiRefereeError("time_control must give some time")
        sfen = initial_sfen or profile["initial_sfen"]
        parse_position(sfen)
        return cls(match_id, sfen, players, profile, clock)

    # {
    #   "責務": "開始局面から対局（元の対局または指し直し）を始める",
    #   "処理": ["盤と時計と履歴を初期値にする", "公開棋譜に対局を追加する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def _new_game(self) -> None:
        self.board = shogi.Board(self.initial_sfen)
        self.clock = {side: self.time_control["main_ms"] for side in SIDES}
        self._history: list[tuple[str, str | None, bool]] = [
            (self._position_key(), None, False)
        ]
        self._consent: set[str] = set()
        self.games.append(
            {
                "game_id": f"{self.match_id}#g{len(self.games) + 1}",
                "players": dict(self.players),
                "start_sfen": self.initial_sfen,
                "moves": [],
                "end_reason": None,
            }
        )

    # {
    #   "責務": "千日手の比較に使う局面の鍵を作る",
    #   "処理": ["SFENの盤面、手番、持駒の3欄を取り出す"],
    #   "引数": {},
    #   "戻り値": {"key": "手数を含まないSFEN"}
    # }
    def _position_key(self) -> str:
        return " ".join(self.board.sfen().split()[:3])

    # {
    #   "責務": "現在の手番の呼び名を返す",
    #   "処理": ["盤の手番を呼び名へ変える"],
    #   "引数": {},
    #   "戻り値": {"side": "senteまたはgote"}
    # }
    def _turn(self) -> str:
        return "sente" if self.board.turn == shogi.BLACK else "gote"

    # {
    #   "責務": "対局者へ公開する情報を返す。先後で内容は同じ",
    #   "処理": ["手番の呼び名を検証する", "局面、持駒、合法手、時計、棋譜の写しを作る"],
    #   "引数": {"side": "senteまたはgote"},
    #   "戻り値": {"observation": "JSONにできる公開情報"}
    # }
    def public_observation(self, side: str) -> dict[str, Any]:
        self._check_side(side)
        fields = self.board.sfen().split()
        return {
            "match_id": self.match_id,
            "rule_profile": self.profile["rule_profile"],
            "game_id": self.games[-1]["game_id"],
            "players": dict(self.players),
            "sfen": " ".join(fields),
            "board": fields[0],
            "hands": fields[2],
            "side_to_move": self._turn(),
            "legal_moves": [] if self._ended else legal_moves(self.board),
            "clock": dict(self.clock),
            "byoyomi_ms": self.time_control["byoyomi_ms"],
            "record": json.loads(json.dumps(self.games)),
            "finished": self._ended is not None,
        }

    # {
    #   "責務": "手番の呼び名を検証する",
    #   "処理": ["senteかgoteでなければ拒否する"],
    #   "引数": {"side": "呼び名"},
    #   "戻り値": []
    # }
    def _check_side(self, side: str) -> None:
        if side not in SIDES:
            raise ShogiRefereeError(f"unknown side: {side!r}")

    # {
    #   "責務": "受領記録を作る",
    #   "処理": ["現在の局面と時計を添える"],
    #   "引数": {
    #     "event_type": "event種別",
    #     "before": "操作前のSFEN",
    #     "reason": "理由",
    #     "accepted": "受理したか"
    #   },
    #   "戻り値": {"receipt": "MoveReceipt"}
    # }
    def _receipt(
        self, event_type: str, before: str, reason: str = "", accepted: bool = True
    ) -> MoveReceipt:
        return MoveReceipt(
            accepted,
            reason,
            before,
            self.board.sfen(),
            dict(self.clock),
            event_type,
        )

    # {
    #   "責務": "Matchを終局にする",
    #   "処理": ["結果と勝者IDを決める", "対局の終了理由を記録する"],
    #   "引数": {
    #     "outcome": "結果の種類",
    #     "reason": "根拠",
    #     "unresolved": "未解決で打ち切ったか"
    #   },
    #   "戻り値": []
    # }
    def _end(self, outcome: str, reason: str, unresolved: bool = False) -> None:
        winner = {WIN_SENTE: "sente", WIN_GOTE: "gote"}.get(outcome)
        self._ended = (
            outcome,
            self.players[winner] if winner else None,
            reason,
            unresolved,
        )
        self.games[-1]["end_reason"] = reason

    # {
    #   "責務": "指定した側の負けで終局にする",
    #   "処理": ["相手側の勝ちを結果にする"],
    #   "引数": {"side": "負ける側", "reason": "根拠"},
    #   "戻り値": []
    # }
    def _lose(self, side: str, reason: str) -> None:
        self._end(WIN_GOTE if side == "sente" else WIN_SENTE, reason)

    # {
    #   "責務": "先後を入れ替えて指し直す。上限を超えたら未解決にする",
    #   "処理": ["指し直し回数を確かめる", "先後を入れ替えて新しい対局を始める"],
    #   "引数": {"reason": "指し直しの理由"},
    #   "戻り値": {"replayed": "指し直しを始めたらTrue"}
    # }
    def _replay(self, reason: str) -> bool:
        if len(self.games) > self.profile["max_replays"]:
            self._end(REPLAY_REQUIRED, f"replay_limit:{reason}", unresolved=True)
            return False
        self.games[-1]["end_reason"] = reason
        self.players = {"sente": self.players["gote"], "gote": self.players["sente"]}
        self._new_game()
        return True

    # {
    #   "責務": "着手の経過時間を検証し、時間内なら持ち時間を減らす",
    #   "処理": ["整数の経過時間か確かめる", "持ち時間と秒読みの和以上なら時間切れ", "持ち時間を減らす"],
    #   "引数": {"side": "手番", "elapsed_ms": "経過ミリ秒"},
    #   "戻り値": {"in_time": "時間内ならTrue"}
    # }
    def _spend(self, side: str, elapsed_ms: int) -> bool:
        if type(elapsed_ms) is not int or elapsed_ms < 0:
            raise ShogiRefereeError("elapsed_ms must be a non-negative integer")
        if elapsed_ms >= self.clock[side] + self.time_control["byoyomi_ms"]:
            self.clock[side] = 0
            return False
        self.clock[side] = max(0, self.clock[side] - elapsed_ms)
        return True

    # {
    #   "責務": "終局後や手番外の操作を拒否する",
    #   "処理": ["終局、手番の順に調べる"],
    #   "引数": {"side": "送信した側"},
    #   "戻り値": {"refusal": "拒否の受領記録。受け付けるならNone"}
    # }
    def _refusal(self, side: str) -> MoveReceipt | None:
        self._check_side(side)
        if self._ended:
            reason = "match_finished"
        elif side != self._turn():
            reason = "out_of_turn"
        else:
            return None
        return self._receipt("refused", self.board.sfen(), reason, accepted=False)

    # {
    #   "責務": "USIの着手または投了を審判する",
    #   "処理": [
    #     "終局後と手番外を拒否する",
    #     "時間切れ、投了、反則の順に負けを判定する",
    #     "着手を適用して詰みと千日手を判定する"
    #   ],
    #   "引数": {
    #     "side": "送信した側",
    #     "usi": "USI表記またはresign",
    #     "elapsed_ms": "この手に使った時間（入力と通信を含む）"
    #   },
    #   "戻り値": {"receipt": "MoveReceipt"}
    # }
    def submit_usi_move(self, side: str, usi: str, elapsed_ms: int) -> MoveReceipt:
        refusal = self._refusal(side)
        if refusal:
            self._operations.append(["move", side, usi, elapsed_ms])
            return refusal
        if not isinstance(usi, str):
            raise ShogiRefereeError("usi must be a string")
        before = self.board.sfen()
        in_time = self._spend(side, elapsed_ms)
        self._operations.append(["move", side, usi, elapsed_ms])
        if not in_time:
            self._lose(side, "timeout")
            return self._receipt("forfeit", before, "timeout", accepted=False)
        if usi == "resign":
            self._lose(side, "resign")
            return self._receipt("resign", before)
        if usi not in legal_moves(self.board):
            reason = refusal_reason(self.board, usi)
            self._lose(side, f"illegal_move:{reason}")
            return self._receipt("forfeit", before, reason, accepted=False)

        self.board.push(shogi.Move.from_usi(usi))
        self._consent.clear()
        self.games[-1]["moves"].append(
            {"side": side, "usi": usi, "elapsed_ms": elapsed_ms}
        )
        self._history.append((self._position_key(), side, self.board.is_check()))
        return self._judge_position(side, before)

    # {
    #   "責務": "着手後の詰みと千日手を判定する",
    #   "処理": [
    #     "相手に合法手がなければ指した側の勝ち",
    #     "同一局面が規定回数なら、初出からの連続王手を調べる",
    #     "通常の千日手は指し直す"
    #   ],
    #   "引数": {"side": "指した側", "before": "着手前のSFEN"},
    #   "戻り値": {"receipt": "MoveReceipt"}
    # }
    def _judge_position(self, side: str, before: str) -> MoveReceipt:
        if not legal_moves(self.board):
            reason = "checkmate" if self.board.is_check() else "no_legal_move"
            self._lose(self._turn(), reason)
            return self._receipt("checkmate", before, reason)

        keys = [entry[0] for entry in self._history]
        if keys.count(keys[-1]) < self.profile["repetition_count"]:
            return self._receipt("move", before)
        cycle = self._history[keys.index(keys[-1]) + 1 :]
        checkers = [
            color
            for color in SIDES
            if all(checked for _, mover, checked in cycle if mover == color)
        ]
        if len(checkers) == 1:
            self._lose(checkers[0], "perpetual_check")
            return self._receipt("perpetual_check_loss", before, "perpetual_check")
        if checkers:
            self._end(REPLAY_REQUIRED, "mutual_perpetual_check", unresolved=True)
            return self._receipt("unresolved", before, "mutual_perpetual_check")
        replayed = self._replay("sennichite")
        return self._receipt(
            "sennichite_replay" if replayed else "unresolved", before, "sennichite"
        )

    # {
    #   "責務": "入玉宣言を受け付け、条件が未確認のため未解決で打ち切る",
    #   "処理": ["終局後と手番外を拒否する", "時間を確かめる", "勝敗を付けずに終局にする"],
    #   "引数": {"side": "宣言した側", "elapsed_ms": "使った時間"},
    #   "戻り値": {"receipt": "MoveReceipt"}
    # }
    def declare_nyugyoku(self, side: str, elapsed_ms: int) -> MoveReceipt:
        refusal = self._refusal(side)
        if refusal:
            self._operations.append(["declare_nyugyoku", side, elapsed_ms])
            return refusal
        before = self.board.sfen()
        in_time = self._spend(side, elapsed_ms)
        self._operations.append(["declare_nyugyoku", side, elapsed_ms])
        if not in_time:
            self._lose(side, "timeout")
            return self._receipt("forfeit", before, "timeout", accepted=False)
        reason = "nyugyoku_declaration_unsupported"
        self._end(REPLAY_REQUIRED, reason, unresolved=True)
        return self._receipt("unresolved", before, reason)

    # {
    #   "責務": "持将棋への同意を記録し、双方がそろえば24点法で判定する",
    #   "処理": [
    #     "終局後と、双方の玉が敵陣にない場合を拒否する",
    #     "同意を記録する",
    #     "双方の点数で、負け、指し直し、未解決のいずれかにする"
    #   ],
    #   "引数": {"side": "同意した側"},
    #   "戻り値": {"receipt": "MoveReceipt"}
    # }
    def agree_jishogi(self, side: str) -> MoveReceipt:
        self._check_side(side)
        self._operations.append(["agree_jishogi", side])
        before = self.board.sfen()
        if self._ended:
            return self._receipt("refused", before, "match_finished", accepted=False)
        # 敵陣は、先手は上の3段（0〜26）、後手は下の3段（54〜80）。
        if not (
            self.board.king_squares[shogi.BLACK] < 27
            and self.board.king_squares[shogi.WHITE] >= 54
        ):
            return self._receipt("refused", before, "kings_not_entered", accepted=False)
        self._consent.add(side)
        if self._consent != set(SIDES):
            return self._receipt("jishogi_offer", before)

        rule = self.profile["jishogi"]
        short = [
            name
            for name, color in SIDES.items()
            if jishogi_points(self.board, color, rule) < rule["minimum_points"]
        ]
        if len(short) == 1:
            self._lose(short[0], "jishogi_points")
            return self._receipt("jishogi_points", before, "jishogi_points")
        if short:
            self._end(REPLAY_REQUIRED, "jishogi_both_short", unresolved=True)
            return self._receipt("unresolved", before, "jishogi_both_short")
        replayed = self._replay("jishogi")
        return self._receipt(
            "jishogi_replay" if replayed else "unresolved", before, "jishogi"
        )

    # {
    #   "責務": "通信や実行環境の故障でMatchを無効にする。どちらの勝ちにもしない",
    #   "処理": ["対局中なら無効の結果にする"],
    #   "引数": {"reason": "故障の説明（秘密を含めない）"},
    #   "戻り値": {"receipt": "MoveReceipt"}
    # }
    def report_infra_failure(self, reason: str) -> MoveReceipt:
        self._operations.append(["infra_failure", reason])
        before = self.board.sfen()
        if self._ended:
            return self._receipt("refused", before, "match_finished", accepted=False)
        self._end(INFRA_INVALID, f"infra:{reason}")
        return self._receipt("infra", before, reason)

    # {
    #   "責務": "終局したMatchの結果を返す",
    #   "処理": ["対局中なら拒否する", "操作列と結果から署名を作る"],
    #   "引数": {},
    #   "戻り値": {"result": "MatchResult"}
    # }
    def finalize(self) -> MatchResult:
        if self._ended is None:
            raise ShogiRefereeError("match is still in progress")
        outcome, winner, reason, unresolved = self._ended
        final_sfen = self.board.sfen()
        signed = json.dumps(
            [self._header(), self._operations, outcome, winner, reason, final_sfen],
            sort_keys=True,
        )
        return MatchResult(
            self.match_id,
            self.match_id,
            outcome,
            winner,
            reason,
            unresolved,
            self.profile["rule_profile"],
            self.profile["version"],
            tuple(json.loads(json.dumps(self.games))),
            final_sfen,
            hashlib.sha256(signed.encode("utf-8")).hexdigest(),
        )

    # {
    #   "責務": "再生に必要な開始条件をまとめる",
    #   "処理": ["識別子、局面、プレイヤー、profile、時計を辞書にする"],
    #   "引数": {},
    #   "戻り値": {"header": "開始条件の辞書"}
    # }
    def _header(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "initial_sfen": self.initial_sfen,
            "players": dict(self._first_players),
            "rule_profile": self.profile["rule_profile"],
            "time_control": dict(self.time_control),
        }

    # {
    #   "責務": "終局したMatchを、審判側の管理証拠として書き出す",
    #   "処理": ["開始条件、操作列、最終局面、署名をまとめる"],
    #   "引数": {},
    #   "戻り値": {"record": "JSONにできる棋譜"}
    # }
    def export_record(self) -> dict[str, Any]:
        result = self.finalize()
        return {
            **self._header(),
            "operations": json.loads(json.dumps(self._operations)),
            "final_sfen": result.final_sfen,
            "signature": result.signature,
        }


# 再生で呼べる操作と、審判のメソッド名。
_OPERATIONS = {
    "move": "submit_usi_move",
    "declare_nyugyoku": "declare_nyugyoku",
    "agree_jishogi": "agree_jishogi",
    "infra_failure": "report_infra_failure",
}


# {
#   "責務": {"verify_record": "棋譜を最初から再生し、最終局面と署名を照合する"},
#   "処理": ["開始条件からMatchを作る", "操作を順に適用する", "最終SFENと署名を比べる"],
#   "引数": {"record": "export_recordの出力"},
#   "戻り値": {"result": "再生して得たMatchResult"}
# }
def verify_record(record: Mapping[str, Any]) -> MatchResult:
    try:
        match = ShogiMatch.start(
            record["match_id"],
            record["initial_sfen"],
            record["players"],
            record["rule_profile"],
            record["time_control"],
        )
        for name, *arguments in record["operations"]:
            getattr(match, _OPERATIONS[name])(*arguments)
        result = match.finalize()
        expected = (record["final_sfen"], record["signature"])
    except (KeyError, TypeError) as error:
        raise ShogiRefereeError("malformed record") from error
    if (result.final_sfen, result.signature) != expected:
        raise ShogiRefereeError("record does not replay to the same result")
    return result


# {
#   "責務": {"serve": "1行1JSONの要求を処理し、審判を対局者と別のプロセスで使えるようにする"},
#   "処理": [
#     "要求を読んで操作を実行する",
#     "公開情報、受領記録、結果だけを返す",
#     "不正な要求はerrorを返して続ける"
#   ],
#   "引数": {"reader": "要求の入力", "writer": "応答の出力"},
#   "戻り値": []
# }
def serve(reader: TextIO, writer: TextIO) -> None:
    match: ShogiMatch | None = None
    for line in reader:
        try:
            request = dict(json.loads(line))
            operation = request.pop("op")
            if operation == "start" and match is None:
                match = ShogiMatch.start(**request)
                value: Any = {"match_id": match.match_id}
            elif match is None or operation == "start":
                raise ShogiRefereeError("start must be called exactly once")
            elif operation == "observe":
                value = match.public_observation(**request)
            elif operation == "finalize":
                value = asdict(match.finalize())
            else:
                name = _OPERATIONS[operation]
                value = asdict(getattr(match, name)(**request))
            response = {"ok": True, "value": value}
        except (ValueError, KeyError, TypeError) as error:
            response = {"ok": False, "error": str(error)}
        writer.write(json.dumps(response, ensure_ascii=False) + "\n")
        writer.flush()


if __name__ == "__main__":
    serve(sys.stdin, sys.stdout)
