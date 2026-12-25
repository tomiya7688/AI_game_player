Spec-Status: READY
Depends-On: none
Decision-Gaps:

- DG-1（未確認・Issueを閉じない理由）: 日本将棋連盟の公式原文は読めていません。2026-12-25に、Codex CLIは利用上限（2026-12-27まで）で終了し、直接の取得は接続先の許可リストで拒否されました。本設計はIssue #737本文だけをルールの根拠にします。
- DG-2（決定）: 公式原文が要る事項は「protocol v1の約束」として固定するか、`UNRESOLVED`にします。公式規定とは呼びません。
- Parent: #735 / #710

# Issue #737 設計: 通常9×9将棋の独立審判

署名はTomiyaです。

## 要約

- 目的: 通常将棋の合法手と特殊終局を、対局者の判断コードから独立した審判として判定し、棋譜を再生して同じ結果になることを確かめられるようにします。
- 状態: 審判と試験を実装します。公式原文の照合と対局の実行環境への接続は未達です。
- 最終確認日: 2026-12-25
- 関連: [Issue #737](https://github.com/tomiya7688/AI_game_player/issues/737)、[ゲーム検証用のtest_games](../../tools/test_games/README.md)

## 目的と範囲

配置は次の3つです。

- `tools/test_games/referees/shogi_referee.py`（審判本体）
- `tools/test_games/referees/shogi_protocol_v1.json`（rule profileの正本）
- `tools/test_games/tests/test_shogi_referee.py`（試験）

盤の表現と手の生成は、固定版の`python-shogi==1.1.1`を再利用します。`tools/test_games/games/shogi.py`（画面と1手読みCPUを含むfixture）はimportしません。審判はGPL-3.0のライブラリをimportするため、GPL-3.0-or-laterのfixture側に置き、本体runtime（`src/`）からは参照しません。

範囲外は、GUIとの接続、LLM対局者の実行、対局の統計、棋力の評価です。

## 入出力

| API | 内容 |
|---|---|
| `ShogiMatch.start(match_id, initial_sfen, players, rule_profile, time_control)` | 局面とプレイヤーを検証して開始します。`players`は`sente`と`gote`のIDです |
| `public_observation(side)` | SFEN、持駒、手番、合法手、双方の残時間、公開棋譜を返します。先後で内容は同じです |
| `submit_usi_move(side, usi, elapsed_ms)` | `MoveReceipt`（受理、理由、着手前後の局面、時計、event種別）を返します。`resign`で投了します |
| `declare_nyugyoku(side, elapsed_ms)` | 入玉宣言を受け付け、`UNRESOLVED`で打ち切ります |
| `agree_jishogi(side)` | 持将棋への同意を記録し、双方がそろうと点数で判定します |
| `report_infra_failure(reason)` | `INFRA_INVALID`にします。どちらの勝ちにもしません |
| `finalize()` | 終局後に`MatchResult`を返します。対局中は拒否します |
| `export_record()` / `verify_record(record)` | 操作列を書き出し、再生して最終SFENと署名を照合します |

`MatchResult`の結果は`WIN_SENTE`、`WIN_GOTE`、`DRAW`、`REPLAY_REQUIRED`、`INFRA_INVALID`です。勝者のプレイヤーID、各対局の先後割当、`match_id#gN`の対局ID、pair ID（`match_id`）、rule profileの版、全棋譜を持ちます。指し直しで先後が入れ替わるため、勝者はプレイヤーIDで読みます。このprofileは持将棋と千日手を指し直しにするので、`DRAW`は発生しません。

### プロセス間の利用

`python -m tools.test_games.referees.shogi_referee`は、1行1JSONの要求を標準入力で受け、1行1JSONで応答します。操作は`start`、`observe`、`move`、`declare_nyugyoku`、`agree_jishogi`、`infra_failure`、`finalize`です。非公開の状態履歴は応答に含めません。画面だけを使うUI trackでは、実行側が`observe`の値を対局者へ渡さないことが条件です。この条件の強制は本スライスの範囲外です。

## 処理の流れ

`submit_usi_move`は次の順に判定します。

1. 終局後、または手番外なら拒否します。状態と時計は変えません。
2. `elapsed_ms`が持ち時間の残りと秒読みの和以上なら、時間切れ負けにします。
3. `resign`なら投了負けにします。
4. 合法手でなければ、理由をつけて反則負けにします。
5. 着手を適用し、相手に合法手がなければ指した側の勝ちにします。
6. 同一局面（盤面・持駒・手番）が4回目なら、千日手を判定します。

### 合法手

`python-shogi`の擬似合法手を列挙し、自玉に王手が残る手を除きます。打ち歩詰めは審判が独立に判定します。歩を打って王手になり、相手に合法な応手が1つもない手を除きます。ライブラリの打ち歩詰め判定は、玉の後ろに利く飛び駒と、ピンされた駒を考慮しないためです。

開始局面は、次の条件を検証します。

- 玉は双方1枚で、駒の総数は上限以内です。
- 二歩と、行き所のない駒はありません。
- 手番でない側に王手はかかっていません。
- 手番には合法手があります。

### 千日手

局面の鍵は、SFENの盤面、手番、持駒の3欄です。同じ鍵が4回目になった時、1回目の出現からの着手を調べます。

- 一方の着手がすべて王手なら、その側の負けです。
- どちらも該当しなければ、先後を入れ替えて指し直します。
- 双方が該当する場合は`UNRESOLVED`です。

指し直しは同じMatchに含めます。上限回数を超えたら`REPLAY_REQUIRED`と未解決の印で打ち切り、棋譜は残します。

### 持将棋と入玉宣言

双方が同意し、双方の玉が敵陣3段に入っている時だけ点数を数えます。玉を除く盤上と持駒で、飛・角（成駒を含む）は5点、他は1点です。24点未満の側が負けです。双方が24点以上なら指し直し、双方が24点未満なら`UNRESOLVED`です。片方だけの同意は、次の着手で消えます。

入玉宣言は条件と適用大会が未確認のため、勝敗を付けず、`UNRESOLVED`にします。

## protocol v1の約束（公式規定として確認していない事項）

| 事項 | v1の扱い |
|---|---|
| 秒読みの境界 | 上限ちょうどは時間切れです |
| 秒読み | 持ち時間を使い切った後は、毎手同じ秒数です |
| 指し直しの持ち時間 | 対局開始時の値へ戻します |
| 指し直しの上限 | 3回です |
| 連続王手の調査区間 | 同一局面の1回目から4回目までです |
| 持将棋の成立条件 | 双方の同意と双方の玉の敵陣入りです |
| 王手でなく合法手がない局面 | 手番の負けです |
| 手番外の送信 | 拒否だけにし、反則負けにしません（Issueの受入条件） |
| 持将棋の同意の時間 | 時計に加算しません |
| 最大手数（500手など） | 実装していません |

## テスト

`python -m unittest discover -s tools/test_games/tests -p "test_shogi_referee.py"`で実行します。期待値は審判の出力から作らず、次の独立した根拠を使います。

- 初期局面のperft（深さ1〜3で30、900、25470）という公知の値
- 手で組んだ局面: 王手放置、二歩、打ち歩詰め（ライブラリが合法とする局面を含む）、成りの条件、行き所のない駒
- 千日手（通常と連続王手）、指し直しの上限、持将棋の両成立と片側不足、入玉宣言
- 時計の境界、手番外の拒否、障害の`INFRA_INVALID`
- 棋譜の再生と改ざんの検出、公開情報に非公開値がないこと
- `pygame`をimportしないこと、`src/`が審判と`shogi`をimportしないこと

## 完了条件

- 上の試験が通ります。
- 公式原文の照合が終わるまでは、Issue #737を閉じません。

## 代替案

- ライブラリの`legal_moves`と`is_fourfold_repetition`をそのまま使う案は、打ち歩詰めの判定が不完全で、連続王手を区別しないため採りません。
- 規則を全部自前で実装する案は、Issueが`python-shogi`の再利用を指定するため採りません。
- 入玉宣言を一般に知られる条件で実装する案は、原文を確認できないため採りません。

## 残件

- 日本将棋連盟の原文との照合（千日手、持将棋、入玉宣言、反則、指し直し時の時間、最大手数）
- 入玉宣言の条件と適用大会の固定
- GUIと通常入力を使うUI trackの接続、公開値を遮断する強制
- 実際の対局で使う時計と規則のManifestへの版の記録
