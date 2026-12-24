# 停止を優先する常駐Core（Issue 699）

- 目的: 認証済みCommandを有界queueへ流し、停止を別経路で先に効かせるFakeBackendだけの常駐Coreを、単独で起動できるようにします。
- 状態: 実装済み（FakeBackendだけです。OS入力、Qtのclient、本番のlauncher、worker用の接続は未実装です）。
- 最終確認日: 2026-12-24
- 関連: Issue #699（親 #665 / #680）、[core-ipc/v1](issue-695-core-ipc.md)、[状態機械](issue-696-runtime-state.md)、[Named Pipe](issue-697-ipc-named-pipe.md)、[認証](issue-698-ipc-auth.md)、[実装](../../core/rust/src/runtime.rs)、[実行file](../../core/rust/src/main.rs)、[試験](../../core/rust/tests/runtime_faults.rs)。

## 賢者ミスクへの寄与

人間の「止めて」を、ほかの指示の渋滞や固まった処理より先に効かせます。
停止の受付と解放の完了を別の通知にするので、「止まった」と「放した」を取り違えません。
再起動や再接続で、勝手に動き出すことはありません。
ゲームの判断は変えません。実際のキーやマウスは扱わず、`input_authorized`は常にfalseです。

## 範囲

含むもの: `runtime.rs`、`main.rs`、`tests/runtime_faults.rs`、`ipc_windows.rs`の受信済みbyte数の確認（`available`）、CIのWindows試験の追加です。

含まないもの: Qt、OS入力、Python、Planner、新しいwireのtype、新しい依存です。

## 構成

```mermaid
flowchart LR
  C["control thread"] -->|認可済みCommand| Q["queue 128"]
  Q --> O["owner thread"]
  S["stop thread"] -->|1: 停止番号を先に進める| A["atomic stop_epoch"]
  S -->|2: queueを空にする| Q
  S -->|3: latch| K["State（Mutex）"]
  O -->|確定の直前にepochを再確認| K
  O --> B["FakeBackend"]
  C -->|GET_STATUS| N["最新snapshot 1件"]
```

| 部品 | 内容 |
|---|---|
| `Runtime::run(AuthenticatedPipePair, FakeBackend, Clock)` | 3つのthreadを起動し、どれかが終わったら停止して閉じます（Windows） |
| `AuthenticatedPipePair::accept` | controlとstopを順に受け、同じCONTROL sessionであることを確認します |
| 通常queue | 容量128。満杯は`COMMAND_REJECTED`（`busy`）で、再送はしません |
| snapshot | 最新1件。`GET_STATUS`はowner、queue、I/Oを待ちません |
| outbox | ownerの応答。上限256。超えたら切断します |
| `Backend` | `start`と`release`だけです。`start`は待たない実装に限ります |

`Stateのlock`は、純粋な遷移とFakeの開始の間だけ持ちます。pipeのI/O、解放、待機の間は持ちません。

`PipeChannel`は1つのthreadが読み書きします。control threadは受信済みのbyteがある時だけ読み、無い時はownerの応答を書きます。

## 状態と経路

状態は[#696](issue-696-runtime-state.md)の状態機械をそのまま使います。1 process は 1 session です。

| 経路 | 手順 |
|---|---|
| 起動 | launcherからbootstrapを受け取り、2本のpipeを認証し、`SafeIdle`・latch・未armで始めます。保存した`Running`は読みません |
| 普通Command | 認可 → epochを記録してqueueへ → ownerが遷移 → epochを再確認 → 確定と`FakeStart` |
| Stop | 認可 → boot、session、role、channelの確認 → `stop_epoch`を進める → queueを空にする → latch → 受付の応答 → 解放 → 解放完了の応答 |
| 切断 | 現在のCONTROL sessionの切断だけを、Stopと同じ順で反映して解放します |
| workerの失敗 | `worker_failed`がStopと同じ順でlatchします。接続の状態は変えません |
| 終了 | latch → queueを閉じる → 解放 → pipeの中断 → 2秒までthreadの終了を待つ → handleを閉じる |

### 応答の対応

新しいwireのtypeは足しません。

| 意味 | wireの応答 |
|---|---|
| STOP_ACCEPTED（受付） | `COMMAND_ACCEPTED`と`STOP_LATCHED` |
| BACKEND_RELEASED（解放完了） | 別の`BACKEND_RELEASED` |
| Rearm、Startの受理 | `COMMAND_ACCEPTED` |
| ticketの発行 | `TICKET` |
| 拒否 | `COMMAND_REJECTED`（#696の`reason_code`、`busy`、`stopped`、`shutting_down`） |
| `PING` | `COMMAND_ACCEPTED` |
| `GET_STATUS`、`SUBSCRIBE_STATUS` | `STATUS`（`input_authorized=false`、`backend_kind=fake`） |

`SUBSCRIBE_STATUS`は1回の`STATUS`を返すだけです。変化の配信はしません。

## 失敗時の挙動

| 条件 | 挙動 |
|---|---|
| queueが満杯 | `busy`で拒否します。状態は変えません |
| Stopより前に受けた普通Command | queueから消して`stopped`で拒否します。取り出し済みなら確定の直前に捨てます |
| 親期限の超過 | 普通Commandは`command_expired`です。Stopは期限で拒否しません |
| 重複Stop | 同じ応答を返します。世代は増やしません |
| 世代の溢れ | `Error`にして`error_state`を返します |
| boot、session、role、channelの違うStop | 拒否します。queueもlatchも変えません |
| 認証していない接続 | 接続を閉じ、processは非0で終了します |
| 認可の失敗（役割外、古い連番） | 接続を閉じて停止します |
| 停止系のframeが途中で止まる | 接続が開いている間は待ち続け、切断もlatchもしません。controlの終了で停止系を中断します |
| 解放の失敗 | `BACKEND_RELEASED`を返しません。Rearmは`not_released`です。終了コードは1です |
| 認可の状態のlockが壊れた | 認可を拒否して切断し、停止します |
| threadが2秒以内に終わらない | 安全な完了とは扱わず、終了コードは1です |

終了コードは、0が解放とjoinの完了、1が未解放かjoinの失敗、2が引数、bootstrap、pipe、認証の失敗です。

停止の受付より前に許可された`FakeStart` 1回は取り消せません。その呼び出しは確定と同じlockの中で行うので、後の解放が必ず続きます。

## 判断と理由

- 1 process 1 sessionにします。切断後の再接続は受けず、新しいbootで起動し直します。古いticket、命令、解放状態を持ち越す経路が無くなります。
- 停止番号は`State`のlockより先にatomicで進めます。ownerがlockを持っていても、停止の意思が失われません。
- ownerは確定の直前に、受付時のepoch、現在のepoch、反映済みのepochを比べます。停止がatomicだけ進んでlock待ちの間は、その後に積んだCommandも含めて開始やRearmを通しません。
- 解放の呼出しは専用のlockで1つずつにします。同じ停止番号を2回解放しないためです。
- 停止系はframeを実質無期限で待ち、終了は中断で伝えます。短い期限では、分かれて届いたframeで接続が切れるためです。
- 受信の確認は`PeekNamedPipe`にします。短い期限で読むと、frameの途中で期限が切れて接続を壊すためです。
- 応答の待ちは1 msの条件変数です。Windowsの時計の刻みにより、controlの往復は十数msになり得ます。stop系はblocking readなので影響しません。
- queueはpipeの受信順を保ち、ownerは1件ずつ処理します。

## テスト

```bash
cd core/rust
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo test --locked --test runtime_faults -- --ignored --nocapture measure
```

| 受入条件 | 試験 |
|---|---|
| 起動、SAFE_IDLE、Rearm、Start、Stop、2段の応答、`input_authorized=false` | `boot_rearm_start_stop` |
| queue 128満杯、ownerが固まった状態でのStop、FakeStart 0 | `full_queue_and_hung_owner_do_not_delay_stop` |
| 停止番号の再確認 | `fenced_start_and_rearm_are_dropped` |
| Stop/Rearm/Startの15通りの順序を1000回 | `thousand_interleavings_never_start_after_stop` |
| fenceの後に積んだStart | `start_sent_after_fence_is_dropped_until_stop_is_applied` |
| 並行する解放が1回 | `concurrent_release_calls_backend_once` |
| controlの送信が詰まった時のStop | `stop_is_accepted_while_control_is_clogged` |
| 分かれて届くStop | `split_stop_frame_is_still_accepted` |
| controlの切断を検知したthreadでの解放 | `control_disconnect_releases_on_the_serving_thread` |
| 期限100、now100 | `expired_command_is_rejected_but_stop_is_accepted` |
| 違う相手のStop、workerの結果 | `foreign_stop_and_worker_result_change_nothing` |
| 切断、workerの失敗、再起動後の旧命令 | `disconnect_latches_and_restart_rejects_old_ticket` |
| 解放の失敗、終了後のCommand | `failed_release_is_never_reported_safe` |
| Windowsの実processで認証、Rearm、Start、Stop、切断後の正常終了、未認証Stopの拒否 | `resident_process_smoke` |
| 100回の計測（手動、CI対象外） | `measure_boot_rss_rtt_stop` |

`fenced_start_and_rearm_are_dropped`は、確定の直前の再確認を外すと失敗することを確認します。

世代の溢れは、状態機械の試験`overflow_enters_error_without_input`（#696）で確認します。

## 計測

2026-12-24に、開発機のWindows 10で`measure_boot_rss_rtt_stop`を100回実行しました。debug buildです。結果は下の表です。

| 項目 | p50 | p95 | p99 | 最大 | timeout |
|---|---|---|---|---|---|
| 起動から2系統の認証完了（ms） | 23 | 38 | 49 | 49 | 0 |
| 待機中のworking set（KiB） | 5560 | 5584 | 5592 | 5592 | 0 |
| `GET_STATUS`の往復（µs） | 8429 | 15217 | 15883 | 17954 | 0 |
| Stopから`COMMAND_ACCEPTED`（µs） | 435 | 1051 | 1754 | 7224 | 0 |

これはFakeBackendの値です。実入力の停止時間は示しません。CPU使用率は測っていません。

## 残件

- worker用の接続はありません。pipeは系統ごとに1 instanceです。`Runtime`はworkerの結果と失敗を受ける口だけを持ち、実processには接続しません。
- 切断後の再接続は未対応です。起動し直します。
- `STATUS`の変化の配信、`DISPATCH_FENCED`、`RELEASE_SUBMITTED`の送信は未実装です。FakeBackendの解放は同期で終わります。
- 本番のlauncher、Qtのclient、実OS入力の安全（#667の子）は後続です。
- 停止系のframeが途中で止まった場合の打ち切りはありません。以前の1秒の期限は、分かれて届いた正しいStopも切断するため外しました。
- `Backend`の呼び出しが戻らない場合の打ち切りはありません。実backendを足す時に扱います。
- OS境界の独立レビューはPull Requestで行います。

## 完了条件

上の試験、`fmt`、`clippy`が終了コード0になり、停止の独立性とqueueの容量を試験で示せることです。

## 未決事項

ありません。
