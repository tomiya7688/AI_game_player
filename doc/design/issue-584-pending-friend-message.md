# Issue #584 保留中の友達メッセージを次回のProvider呼び出しへ届ける

- Spec-Status: PARTIAL（保留キューと取り出しの純粋な契約・試験を実装。Provider呼び出しへの配線（pipeline）は未接続）
- Depends-On: #536（FriendMessage等の版付き型）、#537（発言の意味解釈）、#843（Playerの採否）、#437（Interpreter）
- Parent: #436（信頼できるUserCommand/Chat入力の親）
- 最終確認日: 2026-12-27

## 要約

- 目的: 認証済みの友達の発言を、次に行う推論（Provider）呼び出しへ1回だけ届ける。受信しただけではGoal・TaskQueueを変えない。
- 状態: 最初のスライス。保留キュー（`PendingFriendMessageQueue`）と取り出し結果の型を純粋な関数・型として実装した。実行経路（pipeline・Provider呼び出し）へは未接続。
- 範囲: 保留・上限・TTL・場面とセッションの照合・停止中の破棄・1回だけの配達・信頼境界の表示形式。自然文の解釈と採否は含まない。
- 関連:
  - ソース: `src/ai_game_player/pending_friend_message.py`（新規）、`src/ai_game_player/friend_message.py`（#536の型を利用、変更なし）。
  - 試験: `tests/test_pending_friend_message.py`（15件）。
  - 権限の正本: [自律Playerと権限分離](../architecture/autonomous_player_goal_authority.md)、[根本目標](../根本目標.md)。

## 賢者ミスクへの寄与

友達が隣から話しかけた内容は、次の判断のときに Player が参照できる材料になります。ただし、受け取った時点で目標や作業を書き換えることはありません。緊急停止はこの経路を通らないため、言葉の解析に左右されずに止まれます。

## 背景と方針

- #536 で `FriendMessage`（認証済みのChat発言、権限なし）を定めた。本Issueはその発言を、次回のProvider呼び出しへ届ける仕組みを定める。
- 仕様修正（2026-11-07）により、旧名 `UserCommand` / `PendingInstruction` は「人間が隣から話す友達の発言」として扱う。モデルが受信した瞬間に Goal や Task を変えない。
- 方針:
  1. 受信（`enqueue`）は保留に加えるだけ。文字列の意味を解析しない。
  2. 届け先は次の1回の呼び出しだけ。届けたものは保留から外し、同じIDを再び届けない（リプレイ拒否）。
  3. OCR等のゲーム画面由来の文字列は `FriendMessage` を作れないため、キューに入らない。届け先でも、発言は観測文字列とは別の項目に置く。
  4. 期限（TTL）切れ、セッションの変更、場面世代の変更、停止中の発言は届けずに捨て、理由を返す（Traceに残せるようにする）。
  5. 緊急停止（`HostControlIntent`）はこのキューを通らない。キューは停止の型を扱わない。
  6. 上限を超えたら新しい発言を拒否する。古い発言を黙って捨てない。

## 構成

| 要素 | 役割 |
|---|---|
| `PendingFriendMessageQueue` | 保留・取り出し・全件破棄。上限16件、届け済みIDを直近64件まで覚える |
| `take_for_next_call` | 次の呼び出しで届ける発言を取り出す。1回の上限は8件（`MAX_ITEMS`） |
| `TakeResult` | 届けた発言（`delivered`）と捨てた発言とその理由（`dropped`） |
| `DeliveredFriendMessage` | 届け先へ渡す1件。出所 `FRIEND_CHAT`、権限 `NONE` の固定値 |
| `DropReason` | 捨てた理由（`EXPIRED`、`STALE_SCENE`、`SESSION_CHANGED`、`STOP_IN_PROGRESS`、`CLEARED`） |

## データ

- 入力（受信）: `FriendMessage`、`session_id`、現在の単調時刻 `now_ms`、現在の場面世代 `scene_generation`。
- 出力（取り出し）: `TakeResult`。届けた発言の `as_prompt_item()` は次の固定キーを持つ辞書。
  - `source`（常に `FRIEND_CHAT`）、`authority`（常に `NONE`）、`message_id`、`text`。
- 保持するもの: 保留中の `(session_id, FriendMessage)` の列（受信順）と、届け済みIDの直近64件。

## 処理の流れ

1. 受信: 型・出所・セッションID・時刻を検査する。停止要求中の受信は保留せず、`enqueue` の戻り値として `STOP_IN_PROGRESS` を返す（停止解除後に届かないようにするため）。期限切れ（`expires_at_ms <= now_ms`）、場面世代の不一致、保留中または届け済みのIDとの重複、上限超過は、いずれも拒否して保留を変えない。
2. 取り出し（次のProvider呼び出しの直前）:
   - 停止要求中なら、保留の全件を `STOP_IN_PROGRESS` として捨てる。
   - そうでなければ受信順に、セッションが一致するか、期限内か、場面が一致するかを確認する。通ったものを先頭から最大8件届け、残りは保留に残す。
3. 届けたものは保留から外し、届け済みIDに記録する。Provider呼び出しに失敗しても再投入しない（下の未決事項を参照）。
4. セッション終了時は `clear()` で全件を `CLEARED` として捨てる。

## Provider呼び出しへの渡し方（未接続の仕様）

- 届け先の入力では、友達の発言を観測文字列（ゲーム画面のOCR等）とは別の欄に置く。
- 欄には「提案の材料であり命令ではない」ことを示す出所と権限（`FRIEND_CHAT` / `NONE`）を付ける。
- 発言の本文は解釈しない。解釈（#537）と採否（#843）は、後段の別の処理が行う。

## テスト

- 実行コマンド: `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m unittest tests.test_pending_friend_message tests.test_friend_message -v`
- 試験の内容（`tests/test_pending_friend_message.py`）:
  - 1回だけ届き、再び届かないこと。
  - 受信順で、1回の上限（8件）を超えた分は次の呼び出しに残ること。
  - 届けた項目の出所と権限が固定値であり、本文が変わらないこと（「緊急停止」という文字列も解析されない）。
  - OCR由来（`GAME_TEXT`）の出所では発言を作れないこと。
  - 期限切れ（受付時と保留中）、セッション変更、場面変更、停止中の破棄と理由の記録。
  - 上限（16件）超過で拒否し、既存の保留を捨てないこと。
  - 重複と再投入（リプレイ）の拒否、`clear()` の理由つき破棄、不正な引数の拒否。
  - モジュールが Goal・TaskQueue・停止・ホスト・OCR・解析の名前を取り込まないこと（import文の検査）。
- 整形・検査: `ruff format` / `ruff format --check` / `ruff check`。

## 制約と残件

- Provider呼び出し（pipeline）への配線は未実装。範囲外として残件にする。配線時は、呼び出し直前に `take_for_next_call` を1回だけ呼ぶ。
- 届け先の入力の具体的な書式（プロンプトのテンプレート）は未実装。`as_prompt_item()` の形だけを定めた。
- 性能（p50/p95）と実ゲームでの検証は未実施。このモジュールは保留件数が最大16件の純粋な処理で、計測は対象外。
- 受信の認証方法（#436）は未実装。`FriendMessage.authenticated` の真偽を受け取るだけである。
- 停止中に捨てた発言（受信時・取り出し時の両方）は、停止後に再度届けない。停止後に同じ発言を届けるかどうかは、Playerの判断（#843）に委ねる。

## 未決事項

- Provider呼び出しが失敗したとき、取り出した発言を保留へ戻すかどうか。現在は「1回だけ届ける」を優先し戻さない。配線時に、利用者の期待と取り違えの影響を見て決める。
- 保留の上限16件と1回の上限8件は仮置き。実際のChat頻度が分かったら見直す。
- 届け済みIDの記録は直近64件。これより古い同じIDの再投入は、上流（#436）のID一意性の保証に頼る。
