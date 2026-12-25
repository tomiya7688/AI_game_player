Spec-Status: READY
Decision-Gaps: なし
Parent: #406
Last-Checked: 2026-12-25
Depends-On: #553（PR #986）、#554（EvidenceFusion）。#552は本Issueの後に別PRで適用する。

# Issue #551 EvidencePlanの型付き契約とCheap-first Policy

## 要約

1つのStepで「追加のFrame」「追加の推論」「optional verifier」「追加の軽量Method」のどれを、どれだけ使うかを決める純粋な契約を追加します。入力は実画面にも実モデルにも依存せず、判断の材料をtyped dataclassで受けます。既定はdeterministicな1-passで、不確実性の種類ごとに最も安い候補を先に選びます。予算を超える時は`ABSTAIN` / `OBSERVE_MORE` / `STOP`を返します。行動の許可・安全規則の上書きは返しません。

## 成果物

- `src/ai_game_player/evidence_plan.py`（新規）: 型、入力検査、policy本体
- `tests/test_evidence_plan.py`（新規）: 受入条件ごとの試験とnegative fixture
- `doc/design/issue-551-evidence-plan.md`（本文書）
- `doc/versions.md` に1項

実行経路（`pipeline.py`、`perception_stage.py`、`safety_guard.py`、`ui_recognition.py`）は変更しません。適用は#552です。

## 現状調査

- 親#406は「通常は1-passで進み、不確実な時だけ追加Evidenceへ予算を増やす」方針です。子#551は、その契約とpolicyだけを扱います。
- 既存の語彙を再利用します。
  - `method_reliability.TaskCategory`（作業の種類）、`MethodKey`、`validate_identifier`（`knowledge_scope`）
  - `decision_reliability.ReliabilityStatus`（TRUST / CAUTION / VERIFY / REJECT）
  - `action_safety.SafetyStatus`（SAFE / SUSPICIOUS / BLOCK）
  - `planning_outcome.PlanningOutcome`（SELECT / OBSERVE_MORE / ABSTAIN / ESCALATE）。新しい同義のenumは作りません。
  - `unknownness`の低confidence・persistentの語彙。判定値は本モジュールで閾値として持ちます。
- 既存の`evidence_fusion.py`（#554）は、Frame世代（`frame_generation`）とstale判定を持ちます。今回はstale判定を新設せず、入力のboolとして受けます。
- #409 utility・#411 policy gate・#441 registryは、正本の実装がまだありません。そのため、コスト・品質の見積もりは呼出し側が渡す値として受けます。存在しない機能を実装済みとはしません。
- `PlanningOutcome`に`STOP`はありません。停止（deadline超過）は、結果の`stop`フラグで表します。

## 入出力

違反はすべて`ValueError`です。数値の検査は#554の`_require_unit`と同じ規則（`bool`・非有限値を拒否）です。

### 入力

- `EvidenceScope`（frozen）: `task: TaskCategory`、`scene_id: str`（`validate_identifier`）、`roi_id: str | None`、`coverage: float`（0〜1）
- `EvidenceSignals`（frozen）: 1Stepの判断材料です。
  - `scope: EvidenceScope`
  - `recognition_confidence: float | None`（0〜1、未取得は`None`）
  - `candidate_margin: float | None`（0〜1、上位2候補の差）
  - `observation_noise: float | None`（0〜1）
  - `unknownness_persistent: bool`
  - `recognition_error: bool`
  - `frame_generation_mismatch: bool`（Frame世代が現在と違う＝stale）
  - `decision_disagreement: bool`
  - `reliability: ReliabilityStatus | None`
  - `safety: SafetyStatus | None`
  - `high_risk: bool`（高リスク・不可逆な行動）
  - `recent_failure: bool`
- `EvidenceOption`（frozen）: 呼出し側が登録する追加Evidenceの候補です。
  - `option_id: str`（`validate_identifier`）
  - `addresses: EvidenceNeed`（VISION / DECISION / VERIFY）
  - `frames: int`（VISIONのみ3か5、他は1）
  - `samples: int`（DECISIONのみ3か5、他は1）
  - `verifier: bool`（VERIFYのみtrue）
  - `cheap: bool`（非ML・定数時間〜限定時間の方法か）
  - `compute_units: int`（1〜64）
  - `latency_ms: float`（0以上・上限60000）
- `EvidenceBudget`（frozen）: 1Stepの上限です。
  - `max_frames: int`（1、3、5のいずれか）
  - `max_samples: int`（1、3、5のいずれか）
  - `max_compute_units: int`（1〜256）
  - `max_escalations: int`（0〜3、追加Evidenceを選べる件数）
  - `deadline_ms: float`（0以上・上限60000）

### 関数

`plan_evidence(signals, *, budget, options) -> EvidencePlanResult`

- `options`は`tuple`で、256件までです。`option_id`の重複は`ValueError`です。

### 出力

- `EvidenceNeed`: `VISION` / `DECISION` / `VERIFY`
- `EvidencePlan`（frozen）
  - `observation_frames: int`（1 / 3 / 5）
  - `decision_samples: int`（1 / 3 / 5）
  - `semantic_verifier: bool`
  - `required_agreement: float`（0.6〜1.0。既定0.6、不一致時0.8、高リスク時1.0）
  - `method_ids: tuple[str, ...]`（選んだoptionのIDを、選んだ順に）
  - `early_exit: bool`（必要がなく1-passで終える時true）
  - `deadline_ms: float`
  - `compute_units: int`（基本1に、選んだoptionの`compute_units`を足した値）
  - `escalation_ceiling: int`（`budget.max_escalations`）
- `EvidencePlanResult`（frozen）
  - `plan: EvidencePlan`
  - `decision: PlanningOutcome | None`（`None`は計画どおり進めてよい。`OBSERVE_MORE`または`ABSTAIN`）
  - `stop: bool`（deadlineを超えて追加Evidenceを払えない時true）
  - `reasons: tuple[str, ...]`（発火したtriggerの固定語彙）
  - `unmet: tuple[EvidenceNeed, ...]`（予算内で満たせなかった需要）
  - `budget_exhausted: bool`
  - `to_dict()`: JSON化できる辞書（Journal用）

行動・許可・安全の上書きを表す項目は持ちません。

## Trigger と需要の対応

| Trigger（reasons） | 条件 | 需要 |
| --- | --- | --- |
| `low_recognition_confidence` | confidence < 0.5 | VISION |
| `noisy_observation` | noise ≥ 0.5 | VISION |
| `candidate_close` | margin < 0.1 | VISION |
| `low_roi_coverage` | coverage < 0.5 | VISION |
| `recognition_error` | true | VISION |
| `stale_frame` | frame世代の不一致 | VISION |
| `recent_failure` | true | VISION |
| `unknownness_persistent` | true | VISION |
| `decision_disagreement` | true | DECISION |
| `reliability_caution` | CAUTION | DECISION |
| `reliability_verify` | VERIFY / REJECT | DECISION と VERIFY |
| `safety_suspicious` | SUSPICIOUS | VERIFY |
| `high_risk_action` | true | DECISION |
| `safety_block` | BLOCK | 追加なし。`ABSTAIN` |

閾値（0.5、0.5、0.1、0.5）は既定値です。測定で決めた値ではありません。#409のutilityで差し替える候補として、定数に名前を付けます。

## 手順

1. 入力を検査します。不正なら`ValueError`です。
2. `safety == BLOCK`なら、追加を選ばず`ABSTAIN`を返します（安全規則を上書きしない）。
3. triggerから需要の集合を作ります。需要がなければ`early_exit=True`の1-passを返します。
4. 需要ごとに、`cheap`を先にして、次に`compute_units`、`latency_ms`、`option_id`の順で候補を並べます。
5. 予算（`max_compute_units`、`max_escalations`、`deadline_ms`）に入る最初の候補を選びます。入らなければ需要を`unmet`にします。
6. 結果を組み立てます。
   - 未達で終わった需要が、`deadline_ms`を超えて候補を捨てていた → `stop=True`、`decision=ABSTAIN`（時間超過は需要ごとに記録し、代替候補で解決した需要や、時間以外の予算で入らない候補は含めない）
   - DECISIONまたはVERIFYの需要が残る → `decision=ABSTAIN`
   - VISIONだけが残る → `decision=OBSERVE_MORE`（追加の方法は使わず、観測を1回だけ取り直す）
   - 需要がすべて満たされた → `decision=None`

## 上限

- `options`は256件までです。
- `reasons`は固定語彙で最大12件です。VISIONの8条件に、判断不一致・reliability（CAUTIONか、VERIFY/REJECTのどちらか一方。同時には発火しない）・SUSPICIOUS・高リスクが加わります。
- `unmet`は需要の種類（VISION・DECISION・VERIFY）の数に従い、最大3件です。
- `frames`は1・3・5のどれか、`samples`も1・3・5のどれかです。
- `compute_units`は1〜64、`max_compute_units`は1〜256です。
- `latency_ms`・`deadline_ms`は0〜60000です。
- 追加の選択は`max_escalations`（0〜3）を超えません。

## 失敗時の扱い

- 入力の型・範囲・識別子の不正は`ValueError`で拒否します。黙って既定値に直しません。
- 候補が無い、または予算に入らないと、需要は`unmet`になります。既存のbaseline（1-pass）は必ず残します。
- 未知・未検証の方法は候補にしません（`option_id`が登録されていなければ使いません）。
- `SafetyStatus.BLOCK`は、どの予算でも追加Evidenceを選ばず、`ABSTAIN`にします。
- `SUSPICIOUS`は、verifierの候補が無い時に`ABSTAIN`へ落ちます（既定の判断を強めません）。

## 受入条件ごとの試験

`tests/test_evidence_plan.py`で次を確かめます。

| 受入条件 | 試験 |
| --- | --- |
| easy caseを1 frame / 1 inferenceで早期終了 | `test_easy_case_is_one_pass_early_exit` |
| 曖昧なVisionと不一致Decisionで異なる追加Methodを選ぶ | `test_vision_and_decision_choose_different_methods` |
| 高リスクでagreementを上げる | `test_high_risk_raises_required_agreement` |
| budget exhaustionでABSTAIN / OBSERVE_MORE / STOPを返す | `test_budget_exhaustion_maps_to_abstain_observe_more_stop` |
| cheap-firstで非MLの方法を先に選ぶ | `test_cheap_method_is_preferred` |
| SafetyのBLOCKは追加を選ばない | `test_safety_block_adds_no_compute` |
| negative fixture: success / noise / error / stale / frame generation | `test_negative_fixtures_*` |
| 入力の不正を拒否 | `test_rejects_invalid_inputs` |
| 結果をJSON化できる | `test_result_to_dict_is_json_serializable` |

性能（p50 / p95）は、試験ではなく計測として記録します。wall-clock時間の上限は試験で固定しません（負荷に依存するため）。

計測（2026-12-25、Windows 10、CPython、同一入力で`plan_evidence`を2000回）: p50 0.053 ms、p95 0.164 ms、最大 19.8 ms（1回だけ外れ値）。入力は、観測・判断・高リスクの3需要が同時に出て候補4件が登録された場合です（候補256件の場合は未計測）。Frame取得や推論を含まない純粋な計算のコストです。資源負荷（メモリ）は、この契約が数値と小さなタプルしか持たないため、追加のmeasurementを行っていません。

## Method Fidelity（親#406との対応）

| #406の手法・出典 | 本Issueでの扱い |
| --- | --- |
| 1-pass baseline・early exit | 実装（`early_exit`） |
| 追加frame（#405） | 契約のみ。frame数の選択と上限を実装。実取得は未接続 |
| Decision sample（#404） | 契約のみ。sample数と合意閾値を実装。実推論は未接続 |
| optional semantic verifier（#207） | 契約のみ。on/offを選ぶ。実行は未接続 |
| cheap non-ML method（#492、#493、#408等） | 候補ID・`cheap`の優先順を実装。実装の登録は未接続 |
| Safety hard rule | BLOCKで追加なし。hard ruleは選択対象外 |
| #411 policy gate・#409 utility | 未実装。見積もりは入力として受けるのみ |
| #441 registry | 未実装。`option_id`は呼出し側が渡す |

## 残件

- #552: `EvidencePlan`を各Stageへ適用し、deadline停止・Quality/Cost Traceを記録する（未着手）。
- #409 utilityによる閾値と見積もりの置換（未実装）。
- #411 policy gateへの接続（未実装）。
- 実機での追加frame・追加推論の計測（p50 / p95、資源負荷）は#552で行います。
- 親#406の完了条件のうち、Journal記録（plan・actual cost・final result）は#552の範囲です。
