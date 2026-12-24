# Issue #386 Transition Actions: 条件成立時の完了・停止・再起動を安全に実行する

- Spec-Status: READY
- Depends-On: #384（Condition List Coreの`ConditionAction`と`rule_id`）。#385（曖昧な画面条件）の直接利用はありません。Launch Profileと#145の再起動経路は未実装です
- Decision-Gaps: 下の「範囲外・残件」を参照
- Parent: Session Completion Parent
- 最終確認日: 2026-12-25

## 要約

- 目的: 条件判定の行動を、入力の解放と対象の確認を守って実行します。
- 状態: 状態遷移、安全条件、Adapterの契約を実装しました。fakeだけで確認しています。実環境には未接続です。
- 実装: [型と契約](../../src/ai_game_player/session_transition_model.py)、[実行](../../src/ai_game_player/session_transition_executor.py)。
- 試験: [tests/test_session_transition.py](../../tests/test_session_transition.py)。
- 関連: [Condition List Core](issue-384-condition-list.md)。
- 名前の注意: `transition_model.py`は仮想モデル（#479）の別機能です。

## 現状調査

| 既存の部品 | 扱い |
|---|---|
| `ConditionDecision`（#384） | `action`と`rule_id`だけを受け取ります。根拠の文字列は受け取りません。 |
| `EventJournal.append` | 記録先の契約を同じ形にしました。試験で実物へ記録しています。 |
| `GameSessionController` | 再起動の経路がありません。`stop()`はstepの完了待ちの間、runtimeを閉じません。`start()`は入力の許可（`run_control.start()`）を対象の確認より先に行います。このため今回は接続しません。 |
| Launch Profile | 型も保存先もありません。遷移に必要な項目だけを契約にしました。 |
| 入力の解放（`fail_safe_runtime.py`） | 全解放の成否を返す公開の入口がないため、`InputGate`で表します。 |

## 入出力

入力は`execute(action, rule_id)`だけです。`action`は`ConditionAction`の値そのもの（文字列は拒否）、`rule_id`は識別子の形式だけを受け付けます。`action`が`None`なら何もしません。

`profile_id`は、Executorを作る時に利用者の選択で固定します。実行ファイルのpathと引数は、この層の型にありません。保存済みprofileを持つAdapterだけが知ります。

出力は`TransitionResult`（状態、理由コード、入力を許可したか、記録できたか）です。理由コードにpathと例外文を含めません。

| Adapter | 役割 |
|---|---|
| `InputGate` | 遮断、全解放、確認済みwindowへの許可 |
| `SessionAdapter` | Session終了（resource解放の確認）と作成 |
| `ProcessAdapter` | 現在のprocess、同一性確認、終了要求、終了待ち、強制終了、起動 |
| `WindowAdapter` | 現在のwindow、再取得、同一性確認 |
| `LaunchProfileStore` | 保存済みprofileの読込 |
| `TransitionJournal` | 段階ごとの記録 |

## 状態遷移

```mermaid
stateDiagram-v2
    [*] --> 解放 : 行動を受理
    解放 --> 失敗停止 : 解放か終了を確認できない
    解放 --> 完了 : COMPLETE
    解放 --> 停止 : STOP
    解放 --> 再起動準備 : RESTART
    再起動準備 --> 失敗停止 : profile、予算、記録の不備
    再起動準備 --> 対象確認 : RESTART_SESSION
    再起動準備 --> 終了 : RESTART_APP
    終了 --> 起動 : 終了を確認
    終了 --> 失敗停止 : 終了できない
    起動 --> 再取得
    再取得 --> Session作成
    対象確認 --> Session作成
    Session作成 --> 再検証
    再検証 --> 入力許可
    入力許可 --> [*]
```

- 解放は、遮断、押下の全解放、Sessionの終了の順です。全解放に失敗してもSessionの終了は試みます。完了扱いにはしません。
- 終了は、動作中の確認、同一性の確認、終了要求、上限つきの待ちの順です。終了要求が例外でも待ちとfallbackを行います。
- 強制終了は`allow_force_terminate`が真の時だけです。既定は偽です。直前に同一性を確認し直します。
- 終了を確認できなければ起動しません（二重起動を避けます）。終了済みなら起動だけします。
- `RESTART_SESSION`は終了と起動をしません。今のprocessとwindowを確認します。
- 入力の許可は、Session作成後の再検証（動作中、process、選択中window、windowの同一性）が通った時だけです。

## 予算

- 回数: `max_restarts`（時間幅`window_seconds`内、既定3回/600秒）と、総数`max_total_restarts`（既定10回）。最初のprocess操作より前に消費します。両方の再起動で共通です。
- 時間: `restart_timeout_seconds`（既定120秒）。各段階の前と`arm`の後に残り時間を確かめ、Adapterへは段階の上限と残りの短い方を渡します。
- 予算はExecutorが持ちます。Sessionを作り直してもExecutorは作り直さない前提です。processをまたぐ保存はしません。
- Executorは自動で再試行しません。

## 失敗時の挙動

| 事象 | 結果 |
|---|---|
| 解放または終了を確認できない | `failed_safe`。process操作をしません。 |
| profileがない、識別子が違う | `failed_safe`（`launch_profile_unavailable`） |
| 予算の超過、期限切れ | `failed_safe` |
| 同一性の確認、起動、再取得、再検証の失敗 | `failed_safe`。作ったSessionは閉じます。 |
| Adapterの例外 | 段階名だけの理由コードで`failed_safe` |
| 失敗後の遮断を確認できない | `failed_safe`（`input_disarm_failed`）。元の理由はJournalの`disarm`段階に残します。 |
| 割込みなどの`BaseException` | 遮断し、作ったSessionの終了を試みて再送出します。 |
| `cancel()`（利用者の停止） | `stopped`。入力を許可しません。`reset()`まで再起動しません。 |
| 実行中の再呼出し | `rejected`（`busy`） |

- 失敗の後は、利用者が`reset()`するまで再起動を受け付けません。予算は戻しません。
- 起動後に失敗したprocessは、そのまま残します。入力は許可しません。
- 記録の失敗は`journal_ok=False`にします。解放は止めません。`restart_started`を記録できない時だけ、process操作をしません。
- Adapterの呼出しが上限時間を守らずに戻らない場合、Executorは中断できません。上限を守る責任はAdapterにあります。

Journalのeventは`session.transition`です。payloadは`action`、`rule_id`、`phase`、`reason`だけです。`correlation_id`で1回の遷移を結びます。

## テスト（完了条件との対応）

| 完了条件 | 確認 | 状態 |
|---|---|---|
| 4つの行動を区別 | `complete_and_stop`、`restart_session`、`restart_app`の試験 | fakeで確認 |
| 定義済みprofileだけを利用 | 文字列の拒否、profile不備、起動へ渡すobjectの一致 | fakeで確認 |
| 解放してから遷移 | 呼出し順、解放と終了の失敗時にprocess操作なし | fakeで確認 |
| windowの再取得 | 再取得と再検証の順、失敗時に許可なし | 契約とfakeだけ。実windowは未確認 |
| timeoutと回数の予算 | 予算と期限の試験 | 確認 |
| 失敗時に安全に停止 | 各Adapterの失敗、例外、`cancel` | fakeで確認 |
| Journalへの記録 | 実物の`EventJournal`へrule IDと段階を記録 | 確認（Session運用への接続は未） |
| fake Adapterでの単体試験 | 全試験 | 確認 |
| `GameSessionController`の状態遷移の一貫性 | なし | 未実装（残件） |

## 代替案

- `GameSessionController`に再起動を足す案: stepの完了待ちと、許可の順序の変更が必要です。Qtへの移行も予定されているため、今回は独立した部品にしました。
- 根拠やActionの辞書を丸ごと渡す案は、pathの混入を防げないため採りません。
- 時間幅だけの予算: 間隔を空けると無限に続くため、総数の上限も持たせました。

## 範囲外・残件

- 実Adapter（process、window、入力の解放と許可、Session）。
- `GameSessionController`への接続。stepの完了を待ってから`end`が真を返すことと、対象の確認前に入力を許可しないことが条件です。
- Launch Profileの型の統合、保存、UI。
- `ConditionDecision`からExecutorを呼ぶ接続と、失敗理由の画面表示。
- 実アプリでの再起動の確認（#251を含みます）。
