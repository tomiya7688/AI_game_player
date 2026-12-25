Spec-Status: READY
Depends-On: none
Decision-Gaps:
  - DG-1（未確認・本Issueでは非ブロッキング）: WOFの公式規則は原典を確認していません。本設計はIssue本文に書かれた規則と、一般に確定したオセロの規則（8方向の挟み、同時反転、合法手が無ければpass、双方打てなければ終局）だけを使います。空きマスが残った終局で空きを石数へ加算するかは、未確認のため石数だけを正本にします。
  - DG-2（決定）: 合法手が無い手番は、審判が自動でpassを記録せず、そのプレイヤーが `pass` を提出します。提出されたpassは受理します。Issue本文の「合法手0でpass→次Player」の試験条件に合わせた判断です。
  - DG-3（決定）: 時計、opening manifest、seed、公開情報の隔離、先後反転の統計は本スライスでは作りません（範囲外の節を参照）。
- Parent: #735 / #710（Issue #736 の最初のスライス）

# Issue #736 設計: WOF準拠の独立審判・棋譜・合法手検証

署名はTomiyaです。

## 要約

- 目的: 8×8の通常オセロを、AI本体の判断コードから独立した審判として再現できるようにします。盤面・合法手・反転・pass・終局・石数を計算し、棋譜を書き出して読み直し、改ざんや不正を型付きで拒否します。
- 状態: 最初のスライスを実装します。時計・対局の実行・統計は未実装です。
- 最終確認日: 2026-12-25
- 関連: [Issue #736](https://github.com/tomiya7688/AI_game_player/issues/736)、[ゲーム検証用のtest_games](../../tools/test_games/README.md)、[用語集](../guide/terms.md)

## 目的と範囲

### 範囲（このスライス）

- 配置: `tools/test_games/referees/othello_referee.py`（審判本体）と `tools/test_games/referees/__init__.py`、試験は `tools/test_games/tests/test_othello_referee.py`。
- 標準ライブラリだけを使います（`hashlib`、`json`、`dataclasses` など）。pygame、`tools.test_games.boards`、`tools.test_games.games` は import しません。
- 盤面、合法手、反転、pass、終局と石数、局面digest、棋譜の書出しと再検証、型付きの拒否。
- 既知値の試験: 初期局面からのperft（深さ1〜5で 4, 12, 56, 244, 1396）。

### 範囲外（未達として残す）

- `OthelloMatch` の時計と時間切れ（10分/人+1手5秒の計上）。
- opening manifest と seed による開始局面の照合、opening変化の再生。
- `public_observation` による公開情報と隠れ状態の分離。
- 人間・LLMのMatch Runner、先後反転の統計、正式200局の実行。
- INFRA_INVALID の扱い。
- `othello_protocol_v1.json`（この作業では作りません）。
- 既存のGPL fixture（`tools/test_games/games/othello.py`）との接続。

## 座標と表記

- 盤面は `board[y * 8 + x]` の1次元の不変なtupleです。各マスは `EMPTY` / `BLACK` / `WHITE` の文字列です。
- 座標 `(x, y)` は、xが列（0=a〜7=h）、yが行（0=1段目〜7=8段目）です。表記は `a1`〜`h8` です。
- 初期局面は、白がd4とe5、黒がe4とd5です。
- 黒の初手の合法手は `d3, c4, f5, e6` の4つで、既存fixtureの `{(3,2),(2,3),(5,4),(4,5)}` と一致します。
- passの表記は `pass` です。

## 入出力と型

| 型・関数 | 内容 |
| --- | --- |
| `Move(x, y)` | 着手。passは `x=None, y=None`。`PASS` という定数を持つ |
| `parse_notation(text) -> Move` | `a1`〜`h8` または `pass` を読む。誤りは `MoveFormatError` |
| `Receipt` | `status`（`accepted` / `refused` / `forfeit`）、`reason`、`move`、`flips`、`next_turn`、`digest`、`result` |
| `MatchResult` | `outcome`（`WIN_BLACK` / `WIN_WHITE` / `DRAW` / `FORFEIT`）、`winner`、石数（黒・白・空き）、着手数、`digest` |
| `OthelloReferee` | `start()`（標準初期局面）、`legal_moves(color)`、`submit(color, move) -> Receipt`、`to_record()`、`result`、`digest` |
| `from_rows(rows, turn)` | 試験用の任意局面。棋譜の起点にはできない |
| `replay(record) -> OthelloReferee` | 棋譜を標準初期局面から再生し、全記録を照合する |
| `to_text(record) -> str` / `from_text(text) -> dict` | JSON文字列との変換。重複キーと1MiBを超える入力を拒否する |
| `perft(board, color, depth) -> int` | 葉の数を数える。passは手番を変えるが深さを減らさない |

### 拒否と違法手の区別

- `refused`（審判は状態を変えない）: `malformed_move`（表記・型の誤り）、`unknown_color`、`out_of_turn`（手番違い）、`match_finished`（終局後）。
- `forfeit`（当該プレイヤーの負け、試合終了）: `out_of_board`、`occupied`、`no_flip`（挟める石が無い）、`pass_with_legal_moves`（合法手があるのにpass）。
- 型付きの例外 `RecordError` は棋譜の再検証で使います。`code` に `format`、`version`、`rules`、`start`、`schema`、`json`、`duplicate_key`、`too_large`、`out_of_turn`、`receipt_mismatch`、`flips_mismatch`、`digest_mismatch`、`result_mismatch`、`after_finish` のいずれかを入れます。

### 局面digest

- 手番と、盤面の64マスを `.` / `B` / `W` で並べた文字列を `|` で連結し、UTF-8で `sha256` を取った16進文字列です。

## 手順

1. 合法手: 空きマスごとに、8方向のそれぞれで相手石が1つ以上続き、その先に自分の石がある場合だけ合法です。反転は全方向の分を同時に確定します。
2. 着手: 合法なら、反転した石を自分の色にして、着手を記録します。
3. 手番の進め方（着手または提出されたpassの後）:
   - 相手に合法手があれば、手番を相手に渡します。
   - 相手に合法手が無く、自分には合法手が残っていれば、手番は相手のままにし、相手は `pass` を提出します（DG-2）。
   - 双方に合法手が無ければ終局します。盤が埋まった場合も同じです。
4. passの提出: 合法手が無い手番だけ受理します。合法手があるのにpassした場合は、当該プレイヤーの負け（`forfeit`）です。
5. 違法な着手（盤外、空きでない、挟めない）は、当該プレイヤーの負け（`forfeit`）です。自動校正やUndoはしません。
6. 終局時の結果: 石数が多い方が勝ち、同数は `DRAW`。forfeitは相手の勝ちです。勝敗は石数で決まり、空きの扱いには依存しません（DG-1）。
7. 棋譜: 次の形のJSONです。

```json
{
  "format": "othello-record",
  "format_version": 1,
  "rules": "wof-8x8-standard",
  "start": "standard",
  "moves": [
    {"color": "black", "move": "d3", "flips": ["d4"], "digest": "..."}
  ],
  "forfeit": null,
  "result": null
}
```

- `forfeit` を書くときは、負けた色・理由・違法手の座標を書きます（`{"color", "reason", "x", "y"}`）。`x` と `y` は座標の整数で、passの場合は両方が `null` です。`x` は列（0=a〜7=h）、`y` は行（0=1段目〜7=8段目）です。
- `result` は終局時だけ書き、石数・結果・digestを含めます。

8. 再検証（`replay`）: 標準初期局面から1手ずつ `submit` し、次を全て照合します。
   - 手番（`out_of_turn`）、受理された手（`receipt_mismatch`）、記録した反転（`flips_mismatch`）、着手後のdigest（`digest_mismatch`）。
   - `forfeit` の理由と違法手の判定（`receipt_mismatch`）、`result` の値（`result_mismatch`）。
   - 終局後の記録（`after_finish`）。

## テスト

`unittest.TestCase` で書きます。実行は次のとおりです。

- `python -m unittest discover -s tools/test_games/tests -p "test_othello_referee.py"`

試験の内容:

- 初期局面: 黒の合法手が `{(3,2),(2,3),(5,4),(4,5)}` で、4手です。
- perft: 深さ1〜5で 4, 12, 56, 244, 1396 です。
- 複数方向の反転: 1手で3方向の石を同時に返します。1方向だけ取り落とした記録は `flips_mismatch` になります。
- 挟まない座標は `no_flip` で、置ける局面でのpassは `pass_with_legal_moves` になります。
- 合法手が無い時のpassは受理され、双方に手が無い局面は終局します。
- 同数の石は `DRAW`、差が1石でも勝ちは石数の多い色です。
- 手番違い、終局後の着手、表記の誤りは `refused` になります。
- 貪欲な手で最後まで指した棋譜は、書き出して読み直すと同じ結果とdigestになります。digestや手を改ざんすると `RecordError` になります。
- 重複キーとサイズ超過のJSONを拒否します。
- 盤の外の座標の着手は `out_of_board` の forfeit です。

## 完了条件

- 上の試験が通り、`Ran N tests` のNが0より大きいこと。
- `ruff format --check`、`ruff check`、`python tools/bug_check.py`、`python tools/generate_docs.py --check` が終了コード0であること。
- `python tools/ci/check_japanese_comments.py --base origin/main --head HEAD` の違反が0であること。
- 目次から本文書へ辿れ、用語集に「オセロ審判」の行があること。

## 賢者ミスクへの寄与

この審判は、ゲームでAIの判断を比べるための正しい結果を、AI本体の判断コードとは別に作ります。棋譜を読み直して結果を確かめられるため、AIの勝敗を誤って数える危険を減らします。ただし、本スライスは実行経路（判断の入力・Runner・統計）には接続しないため、賢者ミスクの判断能力を直接には変えません。
