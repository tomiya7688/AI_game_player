# Issue #1015 改善の主経路への接続（起動口）

- Spec-Status: READY
- Depends-On: #870（判断機の宣言の型。main にある）、#170、#171、#173
- Decision-Gaps: 宣言の期限と想定時間は宣言値です。実測は #881 の役割です。
- Parent: #866（D4）、#864
- Last-Checked: 2026-12-24

## 目的

改善の部品（`training_diagnosis`、`challenger_update`、#173 評価、#171 Gate）を、本番 Session の Mode 制御から起動できるようにします。改善は hot path で同期実行せず、LEARN、EVALUATE、PROMOTE の段階に従います。モデルの学習や GPU の処理は実行しません。

## 範囲

- 新規 `src/ai_game_player/improvement_path.py`: 宣言、起動口 `ImprovementPath`、要求、結果。
- `light_session.py`: `SessionLightAdaptation.start_improvement`、改善中の Step 開始の拒否、`close` 時の回収。
- `challenger_promotion.py`: `ChampionRegistry.decide` に公開の直前を挟む `publish_guard`（任意引数）を追加。
- 新規 `tests/test_improvement_path.py`。

`session_composition.py`、UI、CLI、`core/rust`、#645 の `semantic_change` は変更しません。

## metadata（判断機の宣言）

| name | layer | sync_mode | deadline_ms | expected_latency_ms | uses_model |
|---|---|---|---|---|---|
| `training_diagnosis` | improvement | async | 60000 | 5000 | False |
| `challenger_update` | improvement | async | 60000 | 5000 | False |
| `promotion_gate` | improvement | async | 60000 | 1000 | False |

`ImprovementPath` は構築時に3件を `JudgeRegistry.register` で登録します。検証に違反があれば構築に失敗します。`promotion_gate` は、評価（#173）と採否（#171）の段階を表します。

## 入出力

- 入力 `ImprovementRequest`: Experience episode 群、評価症例（`EvaluationCase`）、昇格基準（`PromotionCriteria`）、評価方針（`EvaluationPolicy`）、診断方針と更新方針（任意）。
- 出力 `ImprovementTicket`: `submit` はすぐに返します。`outcome` は完了まで `None`、`wait` で完了を待てます。
- `ImprovementOutcome`: `status`、`reason`（固定コード）、`artifact_id`。

| status | 意味 |
|---|---|
| `refused` | 起動を受け付けなかった（`busy`、`mode_forbids_improvement`、`boundary_not_available`、`start_failed`） |
| `no_proposal` | 更新提案が無い（仮説だけ、診断対象なし） |
| `not_promoted` | 評価の信号が `escalate` でない |
| `rejected` | Gate が却下した |
| `promoted` | Champion を切り替えた |
| `cancelled` | 停止で打ち切った |
| `failed` | 段階の遷移、部品のエラーで打ち切った |

## 手順

```mermaid
flowchart LR
    S[submit] -->|別スレッド| L[LEARN: 診断と Challenger 作成]
    L --> E[EVALUATE: 比較評価と合否の記録]
    E -->|escalate| P[PROMOTE: Gate の採否]
    E -->|それ以外| R[元の段階へ戻す]
    P --> R
```

1. `submit` は検査と起動だけを行います。診断などの計算は呼びません。
2. LEARN: `diagnose_episodes` の対象に登録済みの Champion を集め、`propose_updates` の先頭の提案から `build_challenger` と `save_challenger` を実行します。
3. EVALUATE: `evaluate_candidate` と `save_evaluation_event` を実行し、`record_evaluation(artifact_id, passed)` を呼びます。`passed` は信号が `escalate` の時だけ真です。版の文字列は `+` を含み識別子の規則に合わないため、`artifact_id` を使います。
4. PROMOTE: `ChampionRegistry.decide` が数値から採否を計算します。
5. 終了時は `PAUSED` を経由して、起動前の段階（`IDLE`、`INFER`、`PAUSED`）へ戻します。

## fail-closed

- 起動は、実効 Mode の LEARN で `HEAVY_TRAINING` が許可される場合だけです。既定の軽量適応 Mode と推論のみの Mode は拒否します。
- 段階が `IDLE`、`INFER`、`PAUSED` 以外、Step の実行中、停止中は拒否します。
- 改善の実行中は、`SessionLightAdaptation.begin_step` が `improvement_in_progress` で拒否します。LEARN はゲームを止める段階です（#866 D4）。共有する Controller を軽量適応の公開が動かさないように、公開の前に拒否します。
- 同時に実行する改善は1件です。
- PROMOTE は3つの条件をすべて要求します。評価の信号が `escalate`、Controller の評価済み状態、Gate の数値判定です。
- 状態ファイルの置換は、`run_if_allowed(PROMOTION, epoch)` の中で行います。停止や世代の変更があると置換しません。ロック内で行うのは置換だけで、読込みと一時ファイルの書込みは外で行います。
- 却下の監査の公開も同じ guard を通ります。PROMOTE の許可が失われると、却下の監査も記録されません。
- Champion が未登録の対象は、初期化せずに `no_proposal` にします。
- 停止と例外では昇格しません。段階を戻せない場合は、その段階に残り、推論の Step は開始できません。
- 診断などの計算の途中は中断できません。停止は次の段階の境界で効きます。

## 受入条件ごとの試験（`tests/test_improvement_path.py`）

起動は試験用の関数で受け取り、任意の時点で実行します。時刻と評価の時計は固定値です。

| 受入条件 | 試験 |
|---|---|
| Mode の段階で起動される | LEARN、EVALUATE、PROMOTE を順に通り、起動前の段階へ戻る |
| 宣言が検証を通る | 3件が `validate_declaration` で違反なし、`improvement` と `async` |
| hot path で同期実行されない | `submit` の直後は段階も部品の呼出しも変化しない。既定の起動は呼出し元と別のスレッド |
| 起動の拒否 | Mode、段階、Step 実行中、二重起動 |
| PROMOTE の安全条件 | 不合格の評価は昇格しない、Gate の却下で Champion は不変、置換の直前の停止で不変 |
| 本番 Session | `start_improvement` から起動でき、実行中の `begin_step` は拒否される |

## 残件

- 起動の契機（UI、CLI、定期実行）は未接続です。`start_improvement` を呼ぶ側はまだありません。
- `session_composition` の `run`/`run_and_execute` は `begin_step` の例外を捕まえず呼出し元へ伝えます。起動の契機を接続する側は、プレイのループを止めてから起動するか、`improvement_in_progress` を一時停止として扱う必要があります。
- 本番の Session は、Champion の初回登録と、Champion を読んで判断に反映する処理を持ちません。
- 1回の実行は提案1件だけを扱います。episode と評価症例の収集は呼出し側の責務です。
- 改善の前に作られた軽量適応の公開待ちの候補は、世代の変更で破棄されます。
- 資源の Admission（#425）との結び付けは未実装です。

## 賢者ミスクへの寄与

人は、遊びながら大きく考えを改めるのではなく、手を止めて振り返り、確かめてから身に付けます。改善を LEARN、EVALUATE、PROMOTE の段階に分け、確かめた改善だけを反映することで、操作の遅れと、誤った学習による劣化を防ぎます。
