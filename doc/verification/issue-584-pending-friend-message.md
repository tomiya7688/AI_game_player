# 保留中の友達メッセージの配達規則の決定論的試験（#584）

- 日付: 2026-12-27
- 結論: 保留・1回だけの配達・期限・場面・セッション・停止中の破棄・上限・リプレイ拒否・出所の固定値を、fake時刻による決定論的な試験15件で確かめた。全件成功（終了コード0）。性能の計測は行っていない。Provider呼び出しへの配線と実ゲームでの検証は未実施。
- データ: 試験内の合成の発言（既定本文「止まって」、「緊急停止」、OCR由来の出所を含む）。実データ・個人情報は使わない。
- コマンド:
  - `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m unittest tests.test_pending_friend_message tests.test_friend_message -v`（終了コード0、35件成功）
  - `ruff format --check` / `ruff check`（対象2ファイル、終了コード0）
- 環境: Windows 10、Python（実行時の既定）、ruff 0.15.22。

| 試験 | 確かめたこと |
|---|---|
| 1回だけ届く | 同じ発言は次の呼び出しで再び届かない |
| 受信順と上限 | 10件保留し、1回目8件・2回目2件、順序どおり |
| 項目の固定値 | 出所`FRIEND_CHAT`、権限`NONE`、本文は解析されず変わらない |
| OCR由来の拒否 | `GAME_TEXT`の出所では`FriendMessage`を作れない |
| 期限 | 受付時点の期限切れは拒否、保留中の期限切れは`EXPIRED`で捨てる |
| セッション・場面 | 別セッションは`SESSION_CHANGED`、場面違いは拒否・`STALE_SCENE` |
| 停止中 | 全件`STOP_IN_PROGRESS`で捨て、届けない |
| 上限 | 16件を超える受付は`queue_full`で拒否し、既存の保留を捨てない |
| 重複・リプレイ | 保留中の重複は`duplicate_message`、届け済みの再投入は`replayed_message` |
| 破棄 | `clear()`は全件を`CLEARED`で返す |
| 不正な引数 | 空のセッションID・負の時刻・上限0は拒否 |
| 依存の境界 | モジュールがGoal・TaskQueue・停止・ホスト・OCR・解析の名前を取り込まない（import文の検査） |

## 制限

- 試験は純粋な関数の単体試験であり、Providerの実呼び出しや実ゲーム画面では確かめていない。
- 性能（p50/p95）は計測していない。保留は最大16件の列の走査だけである。
- 本記録は配線済みの動作を示さない。配線の試験は残件（[設計](../design/issue-584-pending-friend-message.md)）。
