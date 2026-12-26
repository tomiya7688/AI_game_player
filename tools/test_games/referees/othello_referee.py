# SPDX-License-Identifier: GPL-3.0-or-later（このファイルのライセンス表示）
"""WOF準拠の8×8オセロの独立審判。

AIの判断コードや描画・入力のfixtureに依存せず、盤面・合法手・反転・pass・終局・石数を計算する。
棋譜は局面digestと反転一覧つきで書き出し、標準初期局面から読み直して全記録を照合する。
標準ライブラリだけを使う。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

# 盤の一辺のマス数。WOFの通常オセロは8×8。
SIZE = 8
# マスの状態。
EMPTY = "empty"
BLACK = "black"
WHITE = "white"
COLORS = (BLACK, WHITE)
# 盤面は、index = y * SIZE + x の1次元の不変なtuple。
Board = tuple[str, ...]
# 座標は (x, y)。xは列（0=a〜7=h）、yは行（0=1段目〜7=8段目）。
Cell = tuple[int, int]
# 挟みの判定に使う8方向。
DIRECTIONS = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1))
# 棋譜の書式の識別子と版。
RECORD_FORMAT = "othello-record"
RECORD_VERSION = 1
RULES_ID = "wof-8x8-standard"
START_ID = "standard"
# 棋譜JSONの上限（バイト）。
MAX_RECORD_BYTES = 1024 * 1024
# 対局の状態。
STATUS_PLAYING = "playing"
STATUS_FINISHED = "finished"
# 結果の辞書のキーと、そのうち整数であるべきキー。
_RESULT_KEYS = (
    "outcome",
    "winner",
    "black_count",
    "white_count",
    "empty_count",
    "move_count",
    "digest",
)
_RESULT_COUNT_KEYS = ("black_count", "white_count", "empty_count", "move_count")
# 結果の種類。
OUTCOME_WIN_BLACK = "WIN_BLACK"
OUTCOME_WIN_WHITE = "WIN_WHITE"
OUTCOME_DRAW = "DRAW"
OUTCOME_FORFEIT = "FORFEIT"
# 着手の受理結果。
STATUS_ACCEPTED = "accepted"
STATUS_REFUSED = "refused"
STATUS_FORFEIT = "forfeit"
# 表記の列（a〜h）。
COLUMNS = "abcdefgh"


# {
#   "責務": "審判の入力や棋譜の誤りを表す基底の例外",
#   "フィールド": "なし（ValueErrorの理由文だけを持つ）"
# }
class RefereeError(ValueError):
    """審判への入力が不正なことを表す。"""


# {
#   "責務": "棋譜の再検証で見つかった誤りを、種類（code）つきで伝える",
#   "フィールド": {
#     "code": "誤りの種類。format, version, rules, start, schema, json, duplicate_key, too_large, out_of_turn, receipt_mismatch, flips_mismatch, digest_mismatch, result_mismatch, after_finish のいずれか",
#     "message": "人が読む説明"
#   }
# }
class RecordError(RefereeError):
    """棋譜が書式または内容の上で正しくないことを表す。"""

    def __init__(self, code: str, message: str) -> None:
        # {
        #   "責務": "誤りの種類と説明を保持して例外を作る",
        #   "処理": ["説明文に種類を前置して基底の例外へ渡す", "種類をcodeへ保存する"],
        #   "引数": {"code": "誤りの種類", "message": "説明"},
        #   "戻り値": []
        # }
        super().__init__(f"{code}: {message}")
        self.code = code


# {
#   "責務": "表記（a1〜h8、pass）の読み取りに失敗したことを表す",
#   "フィールド": "なし（ValueErrorの理由文だけを持つ）"
# }
class MoveFormatError(RefereeError):
    """着手の表記が a1〜h8 または pass の形でないことを表す。"""


# {
#   "責務": "1手の着手を表す。passはx・yともNone",
#   "フィールド": {
#     "x": "列の番号（0=a〜7=h）。passはNone",
#     "y": "行の番号（0=1段目〜7=8段目）。passはNone"
#   }
# }
@dataclass(frozen=True)
class Move:
    """着手（配置またはpass）。"""

    x: int | None = None
    y: int | None = None

    @property
    def is_pass(self) -> bool:
        return self.x is None and self.y is None

    # {
    #   "責務": "着手を表記（a1〜h8またはpass）へ変える",
    #   "処理": ["passならpassを返す", "盤内の座標なら列の文字と行の番号を連結する"],
    #   "引数": [],
    #   "戻り値": {"text": "表記。盤外の座標は呼ばない前提"}
    # }
    def notation(self) -> str:
        if self.is_pass:
            return "pass"
        return cell_notation((self.x, self.y))  # type: ignore[arg-type]


# {
#   "責務": "passを表す着手の定数",
#   "フィールド": "なし（Move(None, None)と同じ）"
# }
PASS = Move(None, None)


# {
#   "責務": "1手の記録。色・着手・反転した石・着手後の局面digestを持つ",
#   "フィールド": {
#     "color": "着手した色（黒または白）",
#     "move": "着手。passはMove.PASSと同じ値",
#     "flips": "反転した石の座標（昇順）",
#     "digest": "着手後の局面digest"
#   }
# }
@dataclass(frozen=True)
class MoveEntry:
    """棋譜の1手。"""

    color: str
    move: Move
    flips: tuple[Cell, ...]
    digest: str


# {
#   "責務": "対局の結果。勝敗、石数、着手数、終局時の局面digestを固定する",
#   "フィールド": {
#     "outcome": "WIN_BLACK, WIN_WHITE, DRAW, FORFEITのいずれか",
#     "winner": "勝者の色。DRAWならNone",
#     "black_count": "黒の石数",
#     "white_count": "白の石数",
#     "empty_count": "空きマスの数（石数の判定には使わない）",
#     "move_count": "記録された手の数（passを含む）",
#     "digest": "終局時の局面digest"
#   }
# }
@dataclass(frozen=True)
class MatchResult:
    """対局の結果。"""

    outcome: str
    winner: str | None
    black_count: int
    white_count: int
    empty_count: int
    move_count: int
    digest: str

    # {
    #   "責務": "結果を棋譜へ書ける辞書に変える",
    #   "処理": ["全フィールドを同じ名前のキーへ写す"],
    #   "引数": [],
    #   "戻り値": {"result": "結果の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "winner": self.winner,
            "black_count": self.black_count,
            "white_count": self.white_count,
            "empty_count": self.empty_count,
            "move_count": self.move_count,
            "digest": self.digest,
        }


# {
#   "責務": "着手の提出に対する審判の応答。受理・拒否・負けのどれかと理由を返す",
#   "フィールド": {
#     "status": "accepted, refused, forfeitのいずれか",
#     "reason": "拒否・負けの理由コード。受理ならNone",
#     "move": "提出された着手",
#     "flips": "反転した石の座標（昇順）",
#     "next_turn": "次の手番の色。終局ならNone",
#     "digest": "応答後の局面digest",
#     "result": "終局したら結果。続くならNone"
#   }
# }
@dataclass(frozen=True)
class Receipt:
    """着手の応答。"""

    status: str
    reason: str | None
    move: Move | None
    flips: tuple[Cell, ...]
    next_turn: str | None
    digest: str
    result: MatchResult | None


# {
#   "責務": "表記（a1〜h8、pass）を着手へ読む。形の誤りは型付きで拒否する",
#   "処理": ["passなら着手を返す", "長さ2・列a〜h・行1〜8を確かめる", "座標へ変えて着手を返す"],
#   "引数": {"text": "着手の表記"},
#   "戻り値": {"move": "読み取った着手"},
#   "エラー": {"MoveFormatError": "表記が上の形でない"}
# }
def parse_notation(text: object) -> Move:
    if not isinstance(text, str):
        raise MoveFormatError("表記は文字列にしてください")
    if text == "pass":
        return PASS
    cell = parse_cell(text)
    return Move(cell[0], cell[1])


# {
#   "責務": "マスの表記（a1〜h8）を座標へ読む",
#   "処理": ["長さ2か確かめる", "列の文字がa〜hか確かめる", "行の文字が1〜8か確かめる", "座標へ変える"],
#   "引数": {"text": "マスの表記"},
#   "戻り値": {"cell": "座標 (x, y)"},
#   "エラー": {"MoveFormatError": "表記が a1〜h8 の形でない"}
# }
def parse_cell(text: str) -> Cell:
    if (
        not isinstance(text, str)
        or len(text) != 2
        or text[0] not in COLUMNS
        or text[1] not in "12345678"
    ):
        raise MoveFormatError(f"マスの表記が不正です: {text!r}")
    return (COLUMNS.index(text[0]), int(text[1]) - 1)


# {
#   "責務": "座標を表記（a1〜h8）へ変える",
#   "処理": ["列の文字を選ぶ", "行を1始まりにして連結する"],
#   "引数": {"cell": "座標 (x, y)。盤内を前提とする"},
#   "戻り値": {"text": "マスの表記"}
# }
def cell_notation(cell: Cell) -> str:
    x, y = cell
    return f"{COLUMNS[x]}{y + 1}"


# {
#   "責務": "通常の初期局面を作る。白がd4とe5、黒がe4とd5",
#   "処理": ["空の盤を作る", "中央4マスに石を置く", "不変なtupleとして返す"],
#   "引数": [],
#   "戻り値": {"board": "初期局面"}
# }
def initial_board() -> Board:
    cells = [EMPTY] * (SIZE * SIZE)
    cells[_index(3, 3)] = WHITE
    cells[_index(4, 4)] = WHITE
    cells[_index(4, 3)] = BLACK
    cells[_index(3, 4)] = BLACK
    return tuple(cells)


# {
#   "責務": "色の相手を返す",
#   "処理": ["色を確かめる", "黒なら白、白なら黒を返す"],
#   "引数": {"color": "黒または白"},
#   "戻り値": {"opponent": "相手の色"},
#   "エラー": {"RefereeError": "色が黒でも白でもない"}
# }
def opponent(color: str) -> str:
    _require_color(color)
    return WHITE if color == BLACK else BLACK


# {
#   "責務": "1つの配置が合法かを判定し、理由と反転する石を返す",
#   "処理": ["盤外なら拒否する", "空きでなければ拒否する", "8方向の挟みを数え、挟めなければ拒否する", "合法なら反転する石を返す"],
#   "引数": {"board": "局面", "color": "置く色", "x": "列", "y": "行"},
#   "戻り値": {"check": "(理由, 反転した石)。合法なら理由はNone"}
# }
def check_place(
    board: Board, color: str, x: int, y: int
) -> tuple[str | None, tuple[Cell, ...]]:
    _require_color(color)
    if not _in_board(x, y):
        return "out_of_board", ()
    if board[_index(x, y)] != EMPTY:
        return "occupied", ()
    flips = _flips(board, color, x, y)
    if not flips:
        return "no_flip", ()
    return None, flips


# {
#   "責務": "手番の色の合法手を、座標の昇順で返す",
#   "処理": ["全マスを行ごとに確かめる", "合法なマスを集める"],
#   "引数": {"board": "局面", "color": "手番の色"},
#   "戻り値": {"moves": "合法手の座標のtuple"}
# }
def legal_moves(board: Board, color: str) -> tuple[Cell, ...]:
    found: list[Cell] = []
    for y in range(SIZE):
        for x in range(SIZE):
            reason, _ = check_place(board, color, x, y)
            if reason is None:
                found.append((x, y))
    return tuple(found)


# {
#   "責務": "合法な配置を適用した新しい局面を返す",
#   "処理": ["盤のコピーを作る", "置いた石と反転する石を色で塗り替える"],
#   "引数": {"board": "元の局面", "color": "置く色", "x": "列", "y": "行", "flips": "反転する石の座標"},
#   "戻り値": {"board": "適用後の局面"}
# }
def apply_place(
    board: Board, color: str, x: int, y: int, flips: Sequence[Cell]
) -> Board:
    cells = list(board)
    cells[_index(x, y)] = color
    for fx, fy in flips:
        cells[_index(fx, fy)] = color
    return tuple(cells)


# {
#   "責務": "指定した色の石の数を数える",
#   "処理": ["全マスを見て一致する数を数える"],
#   "引数": {"board": "局面", "color": "数える色"},
#   "戻り値": {"count": "石の数"}
# }
def count_stones(board: Board, color: str) -> int:
    return sum(1 for cell in board if cell == color)


# {
#   "責務": "局面と手番から、変更を検出する短い指紋を作る",
#   "処理": ["手番と64マスを.B Wの文字で並べる", "UTF-8のsha256の16進を返す"],
#   "引数": {"board": "局面", "turn": "手番の色。終局はNone"},
#   "戻り値": {"digest": "16進の指紋"}
# }
def position_digest(board: Board, turn: str | None) -> str:
    symbols = {EMPTY: ".", BLACK: "B", WHITE: "W"}
    text = f"{turn or '-'}|" + "".join(symbols[cell] for cell in board)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# {
#   "責務": "指定の深さまでの葉の数を数える。盤の正しさを既知の値で確かめるために使う",
#   "処理": ["深さ0なら1を返す", "双方に合法手が無ければ1を返す", "合法手が無い側はpassとして手番を変える（深さは減らさない）", "各合法手を適用して再帰し、合計する"],
#   "引数": {"board": "局面", "color": "手番の色", "depth": "数える深さ"},
#   "戻り値": {"count": "葉の数"}
# }
def perft(board: Board, color: str, depth: int) -> int:
    if depth == 0:
        return 1
    moves = legal_moves(board, color)
    if not moves:
        if not legal_moves(board, opponent(color)):
            return 1
        return perft(board, opponent(color), depth)
    total = 0
    for x, y in moves:
        _, flips = check_place(board, color, x, y)
        total += perft(
            apply_place(board, color, x, y, flips), opponent(color), depth - 1
        )
    return total


# {
#   "責務": "オセロの対局を審判する。盤面、手番、棋譜、結果を所有し、着手を検証して進める",
#   "フィールド": {
#     "_board": "現在の局面",
#     "_turn": "手番の色。終局ならNone",
#     "_history": "受理された手の記録（昇順）",
#     "_status": "playingまたはfinished",
#     "_result": "終局時の結果。続く間はNone",
#     "_forfeit": "負けた時の（色, 着手, 理由）。無ければNone",
#     "_standard_start": "標準初期局面から始まったか。棋譜にできるのはTrueだけ"
#   }
# }
class OthelloReferee:
    """WOF準拠の8×8オセロを審判する対局。"""

    def __init__(self) -> None:
        # {
        #   "責務": "標準初期局面から、黒番の対局を始める",
        #   "処理": ["初期局面、黒番、playing、結果なしの状態を設定する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        self._board: Board = initial_board()
        self._turn: str | None = BLACK
        self._history: list[MoveEntry] = []
        self._status = STATUS_PLAYING
        self._result: MatchResult | None = None
        self._forfeit: tuple[str, Move, str] | None = None
        self._standard_start = True

    # {
    #   "責務": "標準初期局面の新しい対局を作る",
    #   "処理": ["既定の初期化を行う"],
    #   "引数": [],
    #   "戻り値": {"referee": "新しい審判"}
    # }
    @classmethod
    def start(cls) -> OthelloReferee:
        return cls()

    # {
    #   "責務": "試験用に任意の局面から審判を作る。この局面は棋譜の起点にできない",
    #   "処理": ["8行・各8文字・文字が.BWだけか確かめる", "手番の色を確かめる", "局面を置き、標準初期局面ではない印を付ける", "終局していなければplayingにする"],
    #   "引数": {"rows": "1段目から8段目の文字列（.は空き、Bは黒、Wは白）", "turn": "手番の色"},
    #   "戻り値": {"referee": "局面の審判"},
    #   "エラー": {"RefereeError": "行の数・文字・手番が不正"}
    # }
    @classmethod
    def from_rows(cls, rows: Sequence[str], turn: str) -> OthelloReferee:
        if len(rows) != SIZE or any(len(row) != SIZE for row in rows):
            raise RefereeError("局面は8行・各8文字で指定してください")
        symbols = {".": EMPTY, "B": BLACK, "W": WHITE}
        cells: list[str] = []
        for row in rows:
            for char in row:
                if char not in symbols:
                    raise RefereeError(f"局面の文字が不正です: {char!r}")
                cells.append(symbols[char])
        _require_color(turn)
        referee = cls()
        referee._board = tuple(cells)
        referee._turn = turn
        referee._standard_start = False
        return referee

    # {
    #   "責務": "現在の局面を読み取り専用で返す",
    #   "処理": ["内部の不変な局面を返す"],
    #   "引数": [],
    #   "戻り値": {"board": "局面"}
    # }
    @property
    def board(self) -> Board:
        return self._board

    @property
    def turn(self) -> str | None:
        return self._turn

    @property
    def status(self) -> str:
        return self._status

    @property
    def result(self) -> MatchResult | None:
        return self._result

    @property
    def history(self) -> tuple[MoveEntry, ...]:
        return tuple(self._history)

    @property
    def digest(self) -> str:
        return position_digest(self._board, self._turn)

    # {
    #   "責務": "指定の色の現在の合法手を返す",
    #   "処理": ["色を確かめる", "局面から合法手を計算する"],
    #   "引数": {"color": "色"},
    #   "戻り値": {"moves": "合法手の座標"},
    #   "エラー": {"RefereeError": "色が不正"}
    # }
    def legal_moves(self, color: str) -> tuple[Cell, ...]:
        _require_color(color)
        return legal_moves(self._board, color)

    # {
    #   "責務": "1手の提出を審判し、受理・拒否・負けのどれかを返す",
    #   "処理": ["終局後と色・手番を確かめ、拒否なら状態を変えずに返す", "表記なら読み、形が不正なら拒否する", "passは合法手が無い時だけ受理する", "配置は合法なら反転して記録する。違法なら負けにする", "次の手番か終局を決める"],
    #   "引数": {"color": "提出する色", "move": "着手（Moveまたは表記の文字列）"},
    #   "戻り値": {"receipt": "応答"}
    # }
    def submit(self, color: object, move: object) -> Receipt:
        if self._status == STATUS_FINISHED:
            return self._refuse("match_finished", move)
        if not isinstance(color, str) or color not in COLORS:
            return self._refuse("unknown_color", move)
        if color != self._turn:
            return self._refuse("out_of_turn", move)
        if isinstance(move, str):
            try:
                move = parse_notation(move)
            except MoveFormatError:
                return self._refuse("malformed_move", move)
        if not isinstance(move, Move):
            return self._refuse("malformed_move", move)
        if move.is_pass:
            if legal_moves(self._board, color):
                return self._forfeit_now(color, move, "pass_with_legal_moves")
            return self._advance(color, move, ())
        if not (_is_int(move.x) and _is_int(move.y)):
            return self._refuse("malformed_move", move)
        reason, flips = check_place(self._board, color, move.x, move.y)  # type: ignore[arg-type]
        if reason is not None:
            return self._forfeit_now(color, move, reason)
        self._board = apply_place(self._board, color, move.x, move.y, flips)  # type: ignore[arg-type]
        return self._advance(color, move, flips)

    # {
    #   "責務": "標準初期局面からの対局を、読み直せる棋譜の辞書にする",
    #   "処理": ["標準初期局面か確かめる", "各手を色・表記・反転・digestで書く", "負けの記録と結果を書く"],
    #   "引数": [],
    #   "戻り値": {"record": "棋譜の辞書"},
    #   "エラー": {"RecordError": "標準初期局面以外から始まった"}
    # }
    def to_record(self) -> dict[str, Any]:
        if not self._standard_start:
            raise RecordError("start", "試験用の局面は棋譜にできません")
        moves = [
            {
                "color": entry.color,
                "move": entry.move.notation(),
                "flips": [cell_notation(cell) for cell in entry.flips],
                "digest": entry.digest,
            }
            for entry in self._history
        ]
        forfeit = None
        if self._forfeit is not None:
            color, move, reason = self._forfeit
            forfeit = {"color": color, "reason": reason, "x": move.x, "y": move.y}
        return {
            "format": RECORD_FORMAT,
            "format_version": RECORD_VERSION,
            "rules": RULES_ID,
            "start": START_ID,
            "moves": moves,
            "forfeit": forfeit,
            "result": self._result.to_dict() if self._result is not None else None,
        }

    # {
    #   "責務": "状態を変えずに、提出を拒否した応答を作る",
    #   "処理": ["拒否の理由と現在の状態を応答に入れる"],
    #   "引数": {"reason": "拒否の理由コード", "move": "提出された着手"},
    #   "戻り値": {"receipt": "拒否の応答"}
    # }
    def _refuse(self, reason: str, move: object) -> Receipt:
        return Receipt(
            status=STATUS_REFUSED,
            reason=reason,
            move=move if isinstance(move, Move) else None,
            flips=(),
            next_turn=self._turn,
            digest=self.digest,
            result=self._result,
        )

    # {
    #   "責務": "違法な手や不正なpassの当該プレイヤーの負けを確定する",
    #   "処理": ["負けの記録を残す", "状態を終局にする", "相手を勝者とする結果を作る"],
    #   "引数": {"color": "負けた色", "move": "違法な着手", "reason": "理由コード"},
    #   "戻り値": {"receipt": "負けの応答"}
    # }
    def _forfeit_now(self, color: str, move: Move, reason: str) -> Receipt:
        self._forfeit = (color, move, reason)
        self._status = STATUS_FINISHED
        self._turn = None
        self._result = self._make_result(OUTCOME_FORFEIT, opponent(color))
        return Receipt(
            status=STATUS_FORFEIT,
            reason=reason,
            move=move,
            flips=(),
            next_turn=None,
            digest=self.digest,
            result=self._result,
        )

    # {
    #   "責務": "受理した手の後に、次の手番か終局を決める",
    #   "処理": ["相手に合法手があれば手番を渡す", "相手に無く自分に有れば相手がpassする番にする", "双方に無ければ終局の結果を作る"],
    #   "引数": {"last": "着手した色", "move": "着手", "flips": "反転した石"},
    #   "戻り値": {"receipt": "受理の応答"}
    # }
    def _advance(self, last: str, move: Move, flips: tuple[Cell, ...]) -> Receipt:
        nxt = opponent(last)
        finished = not legal_moves(self._board, nxt) and not legal_moves(
            self._board, last
        )
        self._turn = None if finished else nxt
        self._history.append(MoveEntry(last, move, flips, self.digest))
        if finished:
            self._status = STATUS_FINISHED
            self._result = self._make_result(None, None)
        return Receipt(
            status=STATUS_ACCEPTED,
            reason=None,
            move=move,
            flips=flips,
            next_turn=self._turn,
            digest=self.digest,
            result=self._result if finished else None,
        )

    # {
    #   "責務": "現在の石数から結果を作る。outcomeがNoneなら石数で勝敗を決める",
    #   "処理": ["黒と白の石数と空きを数える", "outcomeが無ければ石数の多い色を勝ちとし、同数はDRAWにする"],
    #   "引数": {"outcome": "確定済みの結果。無ければNone", "winner": "確定済みの勝者"},
    #   "戻り値": {"result": "対局の結果"}
    # }
    def _make_result(self, outcome: str | None, winner: str | None) -> MatchResult:
        black = count_stones(self._board, BLACK)
        white = count_stones(self._board, WHITE)
        if outcome is None:
            if black > white:
                outcome, winner = OUTCOME_WIN_BLACK, BLACK
            elif white > black:
                outcome, winner = OUTCOME_WIN_WHITE, WHITE
            else:
                outcome, winner = OUTCOME_DRAW, None
        return MatchResult(
            outcome=outcome,
            winner=winner,
            black_count=black,
            white_count=white,
            empty_count=count_stones(self._board, EMPTY),
            move_count=len(self._history),
            digest=self.digest,
        )


# {
#   "責務": "棋譜を標準初期局面から再生し、記録のすべてを照合して審判の状態を返す",
#   "処理": ["書式・版・ルール・起点を確かめる", "各手について手番・表記・反転・digestを審判の計算と照合する", "負けの記録と結果を照合する", "一致した審判を返す"],
#   "引数": {"record": "棋譜の辞書"},
#   "戻り値": {"referee": "再生した審判"},
#   "エラー": {"RecordError": "書式・内容が棋譜と一致しない（codeで種類を示す）"}
# }
def replay(record: Mapping[str, Any]) -> OthelloReferee:
    _check_header(record)
    referee = OthelloReferee()
    moves = record["moves"]
    if not isinstance(moves, list):
        raise RecordError("schema", "movesはlistにしてください")
    for index, entry in enumerate(moves):
        _replay_move(referee, index, entry)
    forfeit = record["forfeit"]
    if forfeit is not None:
        _replay_forfeit(referee, forfeit)
    _check_result(referee, record["result"])
    return referee


# {
#   "責務": "棋譜の先頭の書式・版・ルール・起点を確かめる",
#   "処理": ["必須キーだけがあるか確かめる", "形式・版・ルール・起点の値を確かめる"],
#   "引数": {"record": "棋譜の辞書"},
#   "戻り値": []
# }
def _check_header(record: Mapping[str, Any]) -> None:
    keys = {"format", "format_version", "rules", "start", "moves", "forfeit", "result"}
    if not isinstance(record, Mapping) or set(record) != keys:
        raise RecordError("schema", "棋譜のキーが想定と違います")
    if record["format"] != RECORD_FORMAT:
        raise RecordError("format", "棋譜の形式が違います")
    if record["format_version"] != RECORD_VERSION or isinstance(
        record["format_version"], bool
    ):
        raise RecordError("version", "棋譜の版が対応外です")
    if record["rules"] != RULES_ID:
        raise RecordError("rules", "ルールの識別子が違います")
    if record["start"] != START_ID:
        raise RecordError("start", "起点は標準初期局面だけ対応します")


# {
#   "責務": "棋譜の1手を審判に通し、記録と照合する",
#   "処理": ["キーと型を確かめる", "終局後の手を拒否する", "色が手番か確かめる", "表記を読んで審判に提出する", "受理・反転・digestを記録と照合する"],
#   "引数": {"referee": "再生中の審判", "index": "手の番号", "entry": "棋譜の1手"},
#   "戻り値": []
# }
def _replay_move(referee: OthelloReferee, index: int, entry: Any) -> None:
    if not isinstance(entry, Mapping) or set(entry) != {
        "color",
        "move",
        "flips",
        "digest",
    }:
        raise RecordError("schema", f"{index}手目のキーが想定と違います")
    if referee.status == STATUS_FINISHED:
        raise RecordError("after_finish", f"{index}手目は終局の後にあります")
    if entry["color"] != referee.turn:
        raise RecordError("out_of_turn", f"{index}手目の手番が一致しません")
    if not isinstance(entry["move"], str) or not isinstance(entry["flips"], list):
        raise RecordError("schema", f"{index}手目の型が不正です")
    try:
        move = parse_notation(entry["move"])
        flips = sorted(parse_cell(text) for text in entry["flips"])
    except MoveFormatError as exc:
        raise RecordError("schema", f"{index}手目の表記が不正です: {exc}") from exc
    receipt = referee.submit(entry["color"], move)
    if receipt.status != STATUS_ACCEPTED:
        raise RecordError(
            "receipt_mismatch", f"{index}手目が受理されません: {receipt.reason}"
        )
    if flips != sorted(receipt.flips):
        raise RecordError(
            "flips_mismatch", f"{index}手目の反転が審判の計算と一致しません"
        )
    if entry["digest"] != receipt.digest:
        raise RecordError("digest_mismatch", f"{index}手目の局面digestが一致しません")


# {
#   "責務": "記録された負けを、審判で同じ理由の違法手として再現する",
#   "処理": ["キーと型を確かめる", "手番が記録の色か確かめる", "着手を審判に提出する", "負けと理由が一致するか確かめる"],
#   "引数": {"referee": "再生中の審判", "forfeit": "負けの記録"},
#   "戻り値": []
# }
def _replay_forfeit(referee: OthelloReferee, forfeit: Any) -> None:
    if not isinstance(forfeit, Mapping) or set(forfeit) != {
        "color",
        "reason",
        "x",
        "y",
    }:
        raise RecordError("schema", "負けの記録のキーが想定と違います")
    if referee.status == STATUS_FINISHED:
        raise RecordError("after_finish", "負けの記録が終局の後にあります")
    if forfeit["color"] != referee.turn:
        raise RecordError("out_of_turn", "負けの手番が一致しません")
    move = Move(forfeit["x"], forfeit["y"])
    receipt = referee.submit(forfeit["color"], move)
    if receipt.status != STATUS_FORFEIT or receipt.reason != forfeit["reason"]:
        raise RecordError("receipt_mismatch", "負けの理由が審判の判定と一致しません")


# {
#   "責務": "記録された結果と、再生した審判の結果を照合する",
#   "処理": ["終局の有無を照合する", "終局していれば結果の辞書を照合する"],
#   "引数": {"referee": "再生後の審判", "result": "記録された結果またはNone"},
#   "戻り値": []
# }
def _check_result(referee: OthelloReferee, result: Any) -> None:
    if result is None:
        if referee.status == STATUS_FINISHED:
            raise RecordError("result_mismatch", "終局しているのに結果がありません")
        return
    if not isinstance(result, Mapping) or set(result) != set(_RESULT_KEYS):
        raise RecordError("result_mismatch", "結果のキーが想定と違います")
    for key in _RESULT_COUNT_KEYS:
        if not _is_int(result[key]):
            raise RecordError("schema", f"結果の {key} は整数にしてください")
    if referee.result is None or result != referee.result.to_dict():
        raise RecordError(
            "result_mismatch", "記録された結果と再生した結果が一致しません"
        )


# {
#   "責務": "棋譜の辞書を整った文字列にする",
#   "処理": ["UTF-8の文字列としてJSONに書く", "キー順を揃え、末尾に改行を付ける"],
#   "引数": {"record": "棋譜の辞書"},
#   "戻り値": {"text": "JSON文字列"}
# }
def to_text(record: Mapping[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


# {
#   "責務": "JSON文字列を棋譜の辞書へ読む。サイズ超過・重複キー・壊れたJSONを拒否する",
#   "処理": ["サイズの上限を確かめる", "重複キーを拒否しながらJSONとして読む", "トップレベルが辞書か確かめる"],
#   "引数": {"text": "JSON文字列"},
#   "戻り値": {"record": "棋譜の辞書"},
#   "エラー": {"RecordError": "サイズ超過・重複キー・JSONの誤り（codeで種類を示す）"}
# }
def from_text(text: str) -> dict[str, Any]:
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise RecordError("json", "UTF-8にできない文字があります") from exc
    if size > MAX_RECORD_BYTES:
        raise RecordError("too_large", "棋譜が上限を超えています")
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except RecordError:
        raise
    except RecursionError as exc:
        raise RecordError("json", "入れ子が深すぎます") from exc
    except ValueError as exc:
        raise RecordError("json", f"JSONとして読めません: {exc}") from exc
    if not isinstance(data, dict):
        raise RecordError("schema", "棋譜はJSONのオブジェクトにしてください")
    return data


# {
#   "責務": "JSONのオブジェクトで同じキーが2回以上出るものを拒否する",
#   "処理": ["キーの重複を調べる", "重複が無ければ辞書にする"],
#   "引数": {"pairs": "(キー, 値)の並び"},
#   "戻り値": {"data": "辞書"},
#   "エラー": {"RecordError": "同じキーが複数ある"}
# }
def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for key, value in pairs:
        if key in data:
            raise RecordError("duplicate_key", f"キーが重複しています: {key}")
        data[key] = value
    return data


# {
#   "責務": "色が黒か白かを確かめ、違えば拒否する",
#   "処理": ["COLORSに含まれるか調べる"],
#   "引数": {"color": "色"},
#   "戻り値": []
# }
def _require_color(color: object) -> None:
    if color not in COLORS:
        raise RefereeError(f"色は黒か白にしてください: {color!r}")


# {
#   "責務": "座標が盤内かを判定する",
#   "処理": ["0以上SIZE未満か確かめる"],
#   "引数": {"x": "列", "y": "行"},
#   "戻り値": {"inside": "盤内ならTrue"}
# }
def _in_board(x: int, y: int) -> bool:
    return 0 <= x < SIZE and 0 <= y < SIZE


# {
#   "責務": "座標を盤面の添字へ変える",
#   "処理": ["y * SIZE + x を返す"],
#   "引数": {"x": "列", "y": "行"},
#   "戻り値": {"index": "添字"}
# }
def _index(x: int, y: int) -> int:
    return y * SIZE + x


# {
#   "責務": "値が整数（boolを除く）かを判定する",
#   "処理": ["intであり、boolでないか確かめる"],
#   "引数": {"value": "判定する値"},
#   "戻り値": {"is_int": "整数ならTrue"}
# }
def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# {
#   "責務": "1つの配置で反転する石を8方向について求める",
#   "処理": ["各方向に相手の石を辿る", "その先が自分の石なら辿った石を反転候補にする", "全方向の候補を昇順にまとめる"],
#   "引数": {"board": "局面", "color": "置く色", "x": "列", "y": "行"},
#   "戻り値": {"flips": "反転する石の座標（昇順）"}
# }
def _flips(board: Board, color: str, x: int, y: int) -> tuple[Cell, ...]:
    enemy = opponent(color)
    found: list[Cell] = []
    for dx, dy in DIRECTIONS:
        line: list[Cell] = []
        cx, cy = x + dx, y + dy
        while _in_board(cx, cy) and board[_index(cx, cy)] == enemy:
            line.append((cx, cy))
            cx += dx
            cy += dy
        if line and _in_board(cx, cy) and board[_index(cx, cy)] == color:
            found.extend(line)
    return tuple(sorted(found))
