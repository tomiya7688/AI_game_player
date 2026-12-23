# 停止を最優先にするCoreの純粋状態機械（Issue 696）

- 目的: Start、Rearm、Stop、ticket、世代、再観測の回数を、I/Oなしの状態機械で固定します。
- 状態: 実装済み（純粋な状態機械とFake効果だけです。pipe、認証、実入力は未実装です）。
- 最終確認日: 2026-12-24
- 関連: Issue #696（親 #665 / #680）、[core-ipc/v1 codec](issue-695-core-ipc.md)、後続 #697 / #698 / #699。

## 賢者ミスクへの寄与

人間の「止めて」が、古い指示や重複した通知に負けないようにする土台です。
止めた後は、人間が明示して再armするまで、開始の効果を一切出しません。
ゲームの判断は変えません。実際の入力の停止と解放は後続の層が担い、この変更では保証しません。

## 範囲

含むもの: `core/rust/src/runtime_state.rs`、`core/rust/tests/runtime_state.rs`、`lib.rs`の公開宣言です。

含まないもの: ネットワーク、Win32、thread、時計の読み取り、認証の計算、実入力です。
時刻は呼び出し側が同じ原点のms（`CoreTick`）で渡します。

## データ

| 名前 | 内容 |
|---|---|
| `State` | boot/session、`run_generation`、`stop_sequence`、`mode`、`armed`、`stop_latched`、`backend_phase`、channel接続、channelごとの最終`sequence`、ticket、correlation cache、停止episode、再観測episode |
| `AuthorizedCommand` | auth層が確認したrole、channel、boot、session、run世代、sequence、correlation、親期限、命令 |
| `Ticket` | ID、用途、発行時のrun世代と`stop_sequence`、期限、使用済み |
| `Transition` | 次の`State`、通知（`Event`）、Fake効果（`FakeStart` / `FakeStop`） |

`mode`は`SafeIdle`、`Running`、`Stopped`、`Error`です。
`backend_phase`は`Fenced`、`ReleasePending`、`Released`です。

上限は、ticketが32件、correlation cacheが32件、ticket期限が10000 ms、再取得が2回と合計3000 msです。

## 処理の流れ

```mermaid
stateDiagram-v2
  [*] --> SafeIdle_latched: 起動
  SafeIdle_latched --> SafeIdle_armed: Rearm成功
  SafeIdle_armed --> Running: Start成功
  SafeIdle_armed --> Stopped: Stop
  Running --> Stopped: Stop / 切断
  Stopped --> SafeIdle_armed: 解放完了後のRearm成功
  Running --> Error: u64の溢れ
  SafeIdle_latched --> Error: u64の溢れ
  SafeIdle_armed --> Error: u64の溢れ
  Stopped --> Error: u64の溢れ
```

起動時は`SafeIdle`、`armed=false`、`stop_latched=true`、`Released`です。

### 状態遷移表

| 入力 | 条件 | 次の状態 | 通知と効果 |
|---|---|---|---|
| REQUEST_TICKET | CONTROL/control、普通commandの検査に合格、ticketに空きがある | ticketを追加 | `TicketIssued` |
| REQUEST_REARM | latch中、両channel接続、`Released`、REARM ticketが有効、`expected_stop_sequence`が一致 | `SafeIdle`、armed、latch解除、run世代+1、ticket全削除 | `Rearmed` |
| REQUEST_START | `SafeIdle`、armed、latchなし、両channel接続、`Released`、START ticketが有効 | `Running`、ticket使用済み | `StartAccepted`、`FakeStart` |
| REQUEST_STOP（未latch） | CONTROL/stop、boot/session一致 | `Stopped`、armed=false、latch、run世代と`stop_sequence`を+1、`Fenced`、ticket全削除 | `StopAccepted`、`StopLatched`、`FakeStop` |
| REQUEST_STOP（latch中） | 同上 | 世代は変えず、未使用ticketを全削除 | `StopAccepted`だけ |
| 切断 | どちらかのchannel | 未latchならStopと同じ。ticket全削除 | 未latchなら`StopLatched`、`FakeStop` |
| DISPATCH_FENCED | latch中、`stop_sequence`一致、`Fenced` | 変化なし | `DispatchFenced` |
| RELEASE_SUBMITTED | latch中、`stop_sequence`一致、未`Released` | `ReleasePending` | `ReleaseSubmitted` |
| TARGET_CONFIRMED | latch中、`stop_sequence`一致 | 変化なし | `TargetConfirmed` |
| BACKEND_RELEASED | latch中、`stop_sequence`一致、未`Released` | `Released` | `BackendReleased` |
| u64の溢れ | 世代、`stop_sequence`、ticket番号、期限の加算 | `Error`、armed=false、latch | `Errored`。`Running`中、またはStopの受付で溢れた時は`FakeStop` |

表の条件を満たさない入力は、固定の理由を持つ`Rejected`を返し、権限を増やしません。

### 普通commandの検査順

1. boot/sessionが一致すること。
2. roleがCONTROL、channelがcontrolであること。
3. 同じcorrelationがcacheにあれば、同じ内容は保存した通知を返し（効果は0件）、違う内容は`conflict`にします。
4. `sequence`が最終値より大きいこと。
5. `Error`でないこと、run世代が現在値であること、親期限内であること。

「同じ内容」は、role、channel、run世代、命令の一致です。`sequence`と親期限は含めません。
再送を受け直しても、最初の応答を返すため、ticketの期限は延びません。

### Stopの扱い

Stopは、boot/sessionとCONTROL/stopだけを確認します。
run世代、`sequence`、correlation cache、ticket、期限では拒否しません。
再armの後に届いた古いStopも、もう一度停止します。

停止の受付と、dispatchの遮断、解放の送信、対象の確認、解放の完了は別の通知です。
受付より前に許可された単発の呼び出しが0件だった、とは主張しません。

### 再観測

1. `begin_step`は`Running`中だけ、前より大きいstep番号を受け付けます。予算は2回、3000 msです。
2. `observe_more`は、新しいframeが無くても1回消費します。`evidence_count`は、前より新しいframeの時だけ増えます。
3. 2回目で新しいframeが無い、3回目の要求、3000 ms経過のいずれかで`Abstained`にし、episodeを閉じます。
4. Stop、Rearm、`Error`、scene切替でepisodeは失効します。

`ABSTAIN`と`OBSERVE_MORE`は入力なし（効果0件）であり、Stopではありません。

## 判断と理由

- latch中の重複Stopでも未使用ticketを削除します。Stopの後で届く遅いRearmを通さないためです。世代は増やしません。
- latchしていない状態のRearmは拒否します。`Running`中にFakeStopなしで待機へ戻る経路を作らないためです。
- Stopの受付で`Fenced`にします。Coreは以後の開始を許さない、という意味です。backend側の遮断の確認は`DispatchFenced`です。
- 失敗したStartとRearmはticketを使用済みにしません。権限は増えず、解放完了後に同じticketで再要求できます。
- ticketの発行のたびに、使用済み、期限切れ、旧世代のticketを消します。それでも32件ある時は`ticket_capacity`で拒否します。
- 両channelの接続は`State`の値にし、接続と切断の関数で更新します。切断はStopと同じに扱います。
- `State`は1 sessionに1つです。新しいsessionは新しい`State`を作ります。
- `AuthorizedCommand`は、結合テストから作るためにfieldを公開しています。型だけではauth層への限定を強制できません。#698で可視性を見直します。
- 「型不正は`Err`」は、命令でないmessageを`Command::from_message`が`Err`にすることで満たします。他の値は型で不正を作れません。

## テスト

```bash
cargo test --manifest-path core/rust/Cargo.toml --locked --test runtime_state -j 4
```

| 受入条件 | 試験 |
|---|---|
| 起動直後のStart拒否 | `initial_start_is_rejected` |
| Rearm、新run、Start | `rearm_then_new_start_ticket_runs` |
| Stop後のStart拒否と10連打 | `stop_blocks_start_and_repeated_stop_keeps_one_episode` |
| 遅配Stop | `delayed_stop_after_rearm_stops_again` |
| 期限と予算 | `ticket_expiry_is_fixed_at_issue` |
| 解放前のRearm拒否 | `rearm_requires_release_of_current_episode` |
| 旧run、role違い | `stale_run_is_rejected_but_stop_is_accepted` |
| correlationの重複と衝突 | `duplicate_start_runs_once` |
| ticketの再使用と世代違い | `ticket_cannot_be_reused_or_cross_stop_sequence` |
| 再観測 | `reobserve_is_bounded_without_fresh_frames` |
| 溢れ | `overflow_enters_error_without_input` |
| 1000件の生成列 | `generated_sequences_never_start_after_stop_without_rearm` |

## 制約

- 実OSの遮断、解放、時間の性能は、この試験では保証しません（#705 / #706の受入です）。
- 通知の配送順と信頼性は、transport層の責務です。

## 完了条件

上の試験、protocolの回帰、`fmt`、`clippy`が終了コード0になることです。

## 未決事項

ありません。
