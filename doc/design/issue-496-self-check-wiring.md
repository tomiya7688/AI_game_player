# Self-CheckをLiveの実行結果へ接続する（Issue #496）

## 要約

- 目的: #38の検出部品`SelfCheckMonitor`を、実際に入力した操作とその結果（Outcome）で動かします。
- 状態: 実装済みです。一部の完了条件は残件です（末尾）。
- 関連: [未知判定と回復の接続](issue-1014-unknownness-recovery-wiring.md)、`self_check_session_adapter.py`、`pipeline.py`（`src/ai_game_player/`）、`tests/test_self_check_wiring.py`

## 問題

`SelfCheckMonitor`は単体試験だけで使われ、通常のSessionからは呼ばれていませんでした。このため、実ゲームで反復や進行なしに気付けませんでした。

## 接続点

接続点は`DecisionPipeline.complete_execution_observation`の戻り値の1か所です。
GUIの連続実行（`GameSessionController`）、次stepの`run_and_execute`、headlessの`e2e_runner`は、すべてここを通ります。

```mermaid
flowchart LR
  A[実入力の受領記録] --> B[操作後の観測]
  B --> C[complete_execution_observation]
  C --> D[SelfCheckSessionAdapter]
  D --> E[Journal self_check.event]
  D --> F[last_self_check_events]
  D --> G[recovery_adapter があれば handle_event]
```

## 入力の作り方

| Monitorの入力 | 取得元 |
| --- | --- |
| action・結果 | `ExecutionObservation.outcome` |
| 状態識別子 | 操作後の画面の`signature`。空の場合は毎回別の値にし、反復と誤認しません |
| Scene | 操作後の画面の`screen_id` |
| Scene経過時間 | そのSceneを最初に観測してからの`monotonic_clock`の差 |
| 期待結果 | `expected_outcome_provider`を指定した場合だけ使います |

同じ受領記録の完了は2回呼ばれます。
2回目は同じ`ExecutionObservation`オブジェクトが返るため、直前の1件との同一性で除外します。保持するのはその1件だけです。

## 履歴のreset

次のいずれかで、Monitorの履歴とScene時計を全て初期化します。

- 実行世代（Stop後の再開）が変わった場合。古い世代の結果は使いません。
- `screen_id`が変わった場合。Issueの指定に従います。Sceneをまたぐ反復は検出できません。
- 直前の結果から`max_sample_gap_seconds`（既定120秒）を超えた場合。古い履歴を今の状況とつなげません。

## 安全の条件

- MonitorはOSへ入力しません。候補、Safety、Reliability、送信直前の検査は変更しません。
- Monitor・Journal・回復Adapterの例外はPipeline内で止め、`self_check.failure`として記録します。判断と入力の順序は変わりません。
- 監視が失敗しても実プレイを続けます。理由は、監視が補助であり、入力の可否を決めるのは既存の判断・Safety・Reliability・送信直前の検査だからです。監視は入力を許可する役割を持たないため、失敗で入力を止めると監視の不調だけでプレイが止まります。安全確認は別経路で従来どおり行われ、この変更で弱まりません。
- 失敗した1 stepの検出は捨てます。次のstepは通常どおり監視し、`tests/test_self_check_wiring.py`の`test_monitor_recovers_on_the_step_after_a_failure`が、失敗後に反復・停滞が再び検出されることを確認します。
- 1つのstepで複数のイベントが出た場合、1件の公開（Journal・回復Adapter）が失敗しても、残りのイベントを1件ずつ公開します（`test_failed_recovery_for_one_event_does_not_drop_later_events`）。
- `recovery_adapter`の`REQUEST_STOP`は、Adapterの停止要求で止めます。次の`ensure_running`が入力を拒否します。`REOBSERVE`と`REDECIDE`は入力を起こしません。
- 停止された場合、`GameSessionController`は同じ周期の次stepを始めません。
- `self_check_enabled=False`では、従来どおり何もしません。
- 回復Adapterは未知判定（#206）と共用するため、渡すstep番号は小さくならないようにします。

## 有界性

保持するのは、Monitorの履歴（`history_limit`、既定20件）、直前の結果1件、直前のstepのイベント（最大5件）だけです。

## テスト

`tests/test_self_check_wiring.py`が、実際の`DecisionPipeline`へ入力backendの代役を差し込んで確認します。

## 残件

- dry-runには実Outcomeがないため、Monitorは動きません。
- 期待結果を作る部品はまだありません。このため、既定の構成では期待と実際の不一致は検出しません。
- 評価器の対立（evaluator disagreement）の入力は接続していません。
- 保存先はJournalだけです。Profilerへの保存はありません。
- 既定の構成は`recovery_adapter`を持たないため、検出は記録と`last_self_check_events`までです。
- `screen_id`が固定の画面取得では、Scene時間はSession開始かresetからの時間になります。
- 実機の2048での確認はしていません。同じ画面・同じ操作の合成fixtureで確認しました。
