# 実観測と判断結果を未知判定（Unknownness）へLiveで接続する（Issue #497）

## 要約

- 目的: #39の`UnknownnessMonitor`へ、実観測・判断文脈から作った根拠を毎判断1回渡します。
- 状態: 観測専用の接続を実装しました。Policy（#206）への供給とKnowledge scopeは未接続で、残件です。
- 最終確認日: 2026-12-27
- 関連: [実行結果の監視（#496）](issue-496-self-check-wiring.md)、[未知判定と回復（#1014）](issue-1014-unknownness-recovery-wiring.md)、`live_unknownness.py`、`pipeline.py`（`src/ai_game_player/`）、`tests/test_live_unknownness_adapter.py`

## 問題

`UnknownnessMonitor`は単体試験だけで使われ、通常のLive Sessionからは評価されていませんでした。`DecisionPipeline`の既存の未知ゲート（`_evaluate_unknownness`）は、Monitorを明示的に渡した場合だけ動き、瞬間的な未知でも入力を見送ります。既定の構成では未接続でした。

## 方針

- 観測専用にします。既定で有効にし、判定結果をJournalと`last_live_unknownness`へ残すだけにします。入力の可否は既存の判断・Safety・Verifier・Reliabilityが決めます。
- 既存の未知ゲートには接続しません。既存ゲートを既定で有効にすると、OCR確信度が低いだけで実プレイが止まるためです。
- Monitorは`DecisionPipeline`が1個だけ所有します。#496（Self-Check）と同じ形にそろえるためです。Issueは`ManagedSessionRuntime`の所有を挙げていますが、判断の度に呼ぶ経路はPipelineにあるため、Pipelineに置きました。
- 既存のopt-in Monitor（`unknownness_monitor`引数）とは状態を共有しません。同じ観測IDで評価すると`ValueError`になり、平滑化も二重に進むためです。

## 接続点

接続点は`DecisionPipeline.run_and_execute`で、判断の直後・Safetyより前の1か所です。

```mermaid
flowchart LR
  A[観測 capture_metadata] --> B[step_with_candidate]
  B --> C[_observe_live_unknownness]
  C --> D[LiveUnknownnessAdapter.observe]
  D --> E[UnknownnessMonitor.evaluate 1回]
  C --> F[Journal unknownness.result]
  B --> G[Safety]
  G --> H[既存の未知ゲート・Verifier・入力]
```

`DecisionPipeline._decide`（判断だけを行う経路）でも同じ観測関数を呼びます。同じFrameは再送として扱われ、二重には評価されません。

## 根拠の作り方

| scope | 信号 | 元データ | 出所 |
| --- | --- | --- | --- |
| perceptual | 低い認識確信度（`LOW_RECOGNITION_CONFIDENCE`） | 候補の`recognition_confidence`。`1 - 確信度`を不確かさにする | `live_recognition` |
| action | 評価器の結論の不一致（`EVALUATOR_DISAGREEMENT`） | 候補の`evaluator_conflict` | `candidate_evaluators` |

- 有限でない確信度、0から1の外の値は使いません。根拠が1件も作れない場合は「未評価」とし、「未知なし」とは扱いません。
- 同じ表示名の候補は独立した1票とみなさず、最大の不確かさ1件にまとめます（相関の集約）。
- 不一致の候補が無く、2件以上の評価を比べた候補がある場合は、score 0の根拠を1件渡します。これで持続unknownを解除できます。評価していない場合は渡しません。
- 1 Frameの根拠は`max_evidence`（既定32件）までです。超える場合はscopeを交互に残し、理由に`evidence_truncated`と書きます。残らないscopeは`:unassessed=`に書きます。
- Knowledge scope（RETRIEVAL_MISS）とtransition scopeの根拠は、まだ作りません。`KnowledgeProjection`には「検索の不一致」を表す型が無く、判断文脈にも状態遷移の不一致が無いためです。どちらも未評価のまま残ります。

## Frameの同一性と重複

- Frameの同一性は`features["capture_metadata"]["frame_id"]`・`source_id`・`source_generation`で判断します。画素や`screen_id`から作らず、取得できない場合は評価しません（`capture_metadata_unavailable`）。
- 鍵は`(frame_id, source_id, source_generation, epoch)`です。同じ鍵の再送は前回の結果を`reused`で返し、Monitorを呼びません。

## 履歴のreset

次のいずれかで`UnknownnessMonitor.reset()`を呼びます。

- 実行世代（epoch）が変わった（Stop後の再開など）。
- Scene（`screen_id`）が変わった。
- 観測元（`source_id`と`source_generation`）が変わった。
- 直前に評価した観測から`max_sample_gap_seconds`（既定120秒）を超えた、または時刻が逆行した。

## 安全の条件

- Monitorは入力を許可も禁止もしません。結果は観測専用です。
- 例外（Monitor・Journal）は`unknownness.failure`として記録し、判断と入力を続けます。失敗は型名だけを記録します。
- 観測専用の追記は`EventJournal.append(best_effort=True)`で行います。rollback後に未保存と確認できた失敗は、Journalを不健全にしません。必須記録の失敗は従来どおりfail-closedです。
- 無効（`live_unknownness_enabled=False`）なら何もしません。
- Journalへ保存するのは、評価の状態（瞬間・持続）、scope、型、根拠の出所、観測元世代、理由だけです。根拠の説明文と数値の詳細は保存しません。

## 有界性

- 保持するのは、Monitorの平滑化状態（scopeごとに1件の根拠）、直前のFrameの結果1件、直前の区切りの値だけです。
- 1 Frameの根拠は32件までです。

## 性能

合成データで計測しました（[検証記録](../verification/issue-497-unknownness-live-cost.md)）。候補20件でp50が約0.35ms、p95が約0.66msでした。重いModelは使いません。

## データ棚卸し

新しい保存場所は作りません。既存の`EventJournal`へ`unknownness.result`と`unknownness.failure`の種別を追加するだけです。`data_inventory.json`の`ai_game_player.event_journal:EventJournal`（trace）に含まれるため、登録の変更はありません。

## テスト

- `tests/test_live_unknownness_adapter.py`（27件）: 高確信度、1回の誤認識（持続しない）、2回連続の持続と2回の解除、同じFrameの再送（評価は1回）、Scene・epoch・観測元世代・途切れによるreset、capture_metadataなし、判断文脈なし、NaN、相関したOCRの集約、評価器の不一致、根拠の上限、Journal内容、不正な引数。
- 実Pipelineの試験: capture_metadataなしで入力が変わらないこと、実Frameで1回評価されて入力が送られること、Adapterの例外で入力が止まらず`unknownness.failure`が残ること、無効化時に何もしないこと。
- 既存の`test_self_check_wiring`、`test_unknownness_pipeline_wiring`、`test_unknownness`、`test_pipeline`、`test_game_session`、`test_event_journal`、`test_data_inventory`、`test_generate_docs`が通ります。

## 残件

- Policy（#206）への供給はしていません。OBSERVE_MORE等の要求は作らず、結果を`last_live_unknownness`に置くだけです。#206が完成するまで、受入条件「OBSERVE_MORE requestをPolicyへ供給」は満たしていません。
- Knowledge scope（RETRIEVAL_MISS）とtransition scopeの根拠は未接続です。
- `planning`で観測を新しく読み直した後のFrameは評価していません（読み直し前の観測だけを評価します）。
- 実機（Live）の実Frameでの確認はしていません。合成Frameの試験と計測だけです。
- `Closes #497`ではなく`Refs #497`にします。
