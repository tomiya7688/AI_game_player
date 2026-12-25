# Issue #536 友達の発言・Player提案・ホスト制御の版付き型とTTL契約

- Spec-Status: PARTIAL（型・検証・TTLの契約を実装。自然文の解釈、Playerの採否判断、Goal/TaskQueueへの反映は未実装）
- Depends-On: #437（親、解釈の手法）、#436（信頼できるChat入力）、#438（停止タイミングの受け側）、#843（Playerの採否）、#12（Decision Context）
- Parent: #437
- 最終確認日: 2026-12-25

## 要約

- 目的: 友達の発言（FriendMessage）、Playerへの提案（PlayerGoalOffer）、Playerの採否（PlayerDisposition）、ホスト制御（HostControlIntent）を別の版付き型にし、互いに変換できない契約として固定する。
- 状態: 最初のスライス（純粋な型と検証の関数。実行経路へ未接続）。
- 範囲: 型・検証・TTL・上限。自然文から意図を推定する処理は含まない（#437 の解釈層で扱う）。
- 関連:
  - ソース: `src/ai_game_player/friend_message.py`。
  - 試験: `tests/test_friend_message.py`。
  - 権限の正本: [自律Playerと権限分離](../architecture/autonomous_player_goal_authority.md)、[根本目標](../根本目標.md)。

## 賢者ミスクへの寄与

友達が隣から「止まって」と言っても、賢者ミスク本人が遊びを止めるかどうかを決めます。この契約により、友達の発言がゲームの目標やタスクキューを直接書き換えることも、ホストの停止権限を得ることもできなくなります。

## 背景と方針

Issue #536 の仕様修正（2026-11-07）により、旧名 `UserCommand` / `TaskRequest` は「意味を解釈した提案」であり、Playerに強制する権限ではないと定めました。したがって次の4つを分けます。

| 型 | 意味 | 権限 |
|---|---|---|
| `FriendMessage` | 友達のChat発言（認証済み） | なし。発言そのものは命令ではない |
| `PlayerGoalOffer` | 発言から作られたPlayerへの提案 | なし（`authority` は常に `NONE`） |
| `PlayerDisposition` | Playerの採否（ACCEPT / DECLINE / DEFER / CLARIFY） | Playerだけが作る |
| `HostControlIntent` | ホストの Pause / Resume / Stop など | ホストのUI・ホットキー・緊急停止からのみ作る |

方針:

1. Chat由来の文字列から `HostControlIntent` を作る関数を置かない。「止まって」は `PlayerGoalOffer`（停止提案）になる。
2. ゲーム画面のOCR文字列など、Chat以外の出所は `FriendMessage` として受け付けない。
3. 提案は必ず期限（TTL）と、作られた時点の場面世代を持つ。場面が変わった提案、期限切れの提案は採否の対象にしない。
4. 停止のタイミング差（今すぐ、安全な区切り、行動後、課題後、条件後）は失わずに保持し、#438 へ渡せるようにする。
5. 数値は整数（ミリ秒）で扱う。時刻は呼び出し側が単調時刻として渡し、このモジュールは時計を読まない。

## 型と入出力

### FriendMessage（`friend_message/v1`）

- 入力: `message_id`、`text`（1〜500文字）、`provenance`（`FRIEND_CHAT` のみ）、`authenticated`（真でなければ拒否）、`received_at_ms`、`ttl_ms`、`scene_generation`。
- 出力: 検証済みの不変な値。

### PlayerGoalOffer

- 入力: `offer_id`、`source_message_id`、`offer_kind`（`PLAY_STOP_PROPOSAL` / `TASK_PROPOSAL` / `QUERY_RESPONSE`）、`summary`（1〜200文字）、`target_refs`（0〜8件、非空文字列、重複なし）、`constraints`（0〜8件）、`stop_timing`（停止提案のときだけ必須、それ以外は無し）、`confidence`（0〜1 の有限な数）、`created_at_ms`、`expires_at_ms`、`scene_generation`。
- 常に `authority = NONE` と `provenance = FRIEND_CHAT`。

### PlayerDisposition

- 入力: `offer_id`、`decision`（ACCEPT / DECLINE / DEFER / CLARIFY）、`decided_at_ms`、`defer_until_ms`（DEFER のときだけ必須、`decided_at_ms` より後かつ提案の `expires_at_ms` 以下）。
- 検査: 提案が期限切れでないこと、場面世代が一致すること、提案のIDが一致すること。違反は拒否理由つきの `FriendMessageError`。

### HostControlIntent

- 入力: `intent_id`、`kind`（PAUSE / RESUME / STOP_NOW）、`origin`（HOST_UI / HOST_HOTKEY / EMERGENCY_BUTTON のみ）、`issued_at_ms`、`ttl_ms`。
- `FRIEND_CHAT` や `GAME_TEXT` の出所では作れない（`origin` の列挙に含まれないため）。

## TTLと上限

| 項目 | 値 | 超えた時 |
|---|---|---|
| FriendMessage の `ttl_ms` | 1,000 〜 600,000 ms | `invalid_ttl` で拒否 |
| PlayerGoalOffer の有効期間 | 1,000 〜 3,600,000 ms（`expires_at_ms - created_at_ms`） | `invalid_ttl` で拒否 |
| HostControlIntent の `ttl_ms` | 1,000 〜 60,000 ms | `invalid_ttl` で拒否 |
| 発言の文字数 | 1〜500 | `invalid_text` |
| 提案の要約 | 1〜200 | `invalid_text` |
| target_refs / constraints | 各0〜8件 | `too_many_items` |
| 未処理の提案の件数 | 16件まで | `too_many_pending` |

期限切れかどうかは `expires_at_ms <= now_ms` で判定する（期限ちょうどは期限切れ）。

## 失敗時の扱い

- すべての拒否は `FriendMessageError`（`ValueError` の派生）で、`reason` に次のいずれかを入れる: `untrusted_provenance`、`unauthenticated`、`invalid_text`、`invalid_ttl`、`invalid_time`、`invalid_target`、`invalid_confidence`、`invalid_timing`、`invalid_decision`、`invalid_schema`、`too_many_items`、`too_many_pending`、`expired`、`stale_scene`、`unknown_offer`。
- 拒否された入力は提案を作らない。部分的に作られた値を残さない。
- 不明・曖昧な入力（種類が列挙にない、時刻が不正など）は推測せず拒否する。

## 受入条件と試験の対応

| 受入条件（Issue #536） | 試験 |
|---|---|
| Control / Task / Query を単一型に押し込まず表現できる | `test_offer_kinds_are_separate_and_each_is_representable` |
| 停止のタイミング差を保持して #438 へ渡せる | `test_stop_timing_is_preserved_for_each_stop_variant` |
| ゲーム内文字列からユーザー命令が作られない | `test_game_text_provenance_is_rejected`、`test_host_control_cannot_be_built_from_friend_message` |
| 不正な出所・認証なしの発言を拒否する | `test_unauthenticated_message_is_rejected` |
| 不明・曖昧な入力を拒否する | `test_unknown_offer_kind_and_disposition_are_rejected` |
| 不正なTTL・target_refs・候補を拒否する | `test_invalid_ttl_is_rejected`、`test_invalid_target_refs_are_rejected` |
| 提案は採否の前に Goal / TaskQueue を変えない | `test_disposition_check_does_not_mutate_offer` と、本モジュールが Goal・TaskQueue を import しないことの確認 |
| 期限切れ・場面違いの提案を採否しない | `test_expired_offer_cannot_be_disposed`、`test_stale_scene_offer_cannot_be_disposed` |

## テスト

- 実行コマンド: `PYTHONPATH="src;." PYTHONUTF8=1 python -m pytest tests/test_friend_message.py -q`
- 整形・検査: `ruff format` / `ruff check`、`python tools/ci/check_japanese_comments.py --base origin/main --head HEAD`。

## 制約と残件

- 自然文の解釈（「止まって」を停止提案へ分類する処理）は未実装。#437 の解釈層の担当。
- Playerの採否判断（#843）、受諾したGoalの反映、TaskQueueへの投入は未実装。このモジュールはそれらを変更しない。
- 停止タイミングの実行（#438）は未実装。このモジュールは値を保持するだけである。
- Chat入力の信頼境界（#436）は未実装。このモジュールは `authenticated` の真偽を受け取るだけで、認証の方法は検証しない。
- 性能の計測は対象外（純粋なデータ検証のみ）。

## 未決事項

- 提案の件数上限16は仮置き。実際のChat頻度が分かったら #843 で見直す。
