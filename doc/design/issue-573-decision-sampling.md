# Issue #573 同一Snapshotでbounded Decision Sampleを取得・Verifier検査

- Spec-Status: READY（スライス: 同一snapshotへのbounded sampling、#43 Verifierによる検査、打切り時の集約除外。投票と実行経路への接続は含まない）
- Depends-On: #43（Decision Verifier。`src/ai_game_player/decision_verifier.py` に実装済み）、#29（Single Snapshot。`DecisionContext.snapshot_id` を判断の固定点として使う）
- 関連（分担）: #404（親。Self-Consistency Ensemble、Method Fidelity Matrixの原典）、#574（Action Agreement・Weighted Vote・Early Exit。本設計の出力を入力にする）、#406（Redundancy）、#407（Contextual Method Weighting）、#428（sample generation policyのseed・temperature）
- Decision-Gaps: 実Providerへの接続、sampleの投票、Journal記録、seed・temperatureの多様化は未決。残件は下記Matrixに記録する。
- 最終確認日: 2026-12-28

## 要約

- 目的: 同じDecision snapshot・同じ許可候補集合・同じaction epochに対して、判断元を上限つきで複数回呼び、各結果を#43 Verifierで検査する。REJECTや古いsampleを集約へ渡さない。
- 状態: 純粋なサンプラーと試験を追加する。本番Providerには接続せず、実行経路（planner・run_control・Decision Orchestrator）にも配線しない。
- 関連: `src/ai_game_player/decision_sampling.py`、`tests/test_decision_sampling.py`、[Decision Context（#12）](../DecisionContext機能説明書.md)

## 責務の分離

- `DecisionSampler` は、呼出し回数・経過時間・保持件数の上限、取消し信号（stop・rearm・timeout）、action epochの変化を管理する。判断の中身は見ない。
- 判断の正しさは `DecisionVerifier`（#43）が決める。サンプラーは、そのstatusとevidenceの `reject` 項目を読むだけである。
- Provider自身のconfidenceは読まない。`confidence` を含む出力は、Verifierの形式検査で拒否される（試験 `test_high_self_confidence_does_not_bypass_reject`）。
- 集約（投票・合意度・Early Exit）は #574 の責務である。本モジュールは `aggregation_input()` で集約へ渡してよい標本だけを返す。

## 処理の流れ

1. 生成時に、許可候補が空でないこと、注入されたcallableとVerifierの形を確かめる。上限値は `SamplingLimits` が範囲外（呼出し回数1〜16、保持件数1〜16、経過時間0超〜60000ms）を拒否する。
2. 開始時に時刻とaction epochを読む。以降の全sampleは同じ `DecisionContext`（同じsnapshot・同じ許可候補）を受け取る。
3. 各回について、呼出し前に取消し・経過時間・epochを確かめる。停止していれば呼ばない。
4. Providerを呼ぶ。例外は型名だけを記録し、そのsampleを拒否する。
5. 呼出し後に同じ停止条件を確かめる。停止していれば、検査せずにその結果を `DISCARDED` として記録し、打切りで終える。
6. 停止していなければ、`DecisionVerifier.verify` を同じ画面・同じ許可候補で呼ぶ。`reject` 根拠があるか、候補がsnapshotの外、またはsnapshotが一致しない場合は `REJECTED` とする。`TRUST`・`CAUTION`・`VERIFY` は `ACCEPTED` とし、statusを保持する。
7. 検査の後にもう一度停止条件を確かめる。検査に時間がかかって上限を超えた場合は、その標本を `DISCARDED` にして打切る（採用しない）。
8. 全回を終えた後、完了を宣言する直前にも停止条件を確かめる。超過していれば最後の標本を `DISCARDED` に変え、停止理由を返す。超過していなければ `COMPLETED`。集約へ渡す標本は `ACCEPTED` の記録だけである。

## 時間上限の契約

- 時間の判定は `clock()` の値で行い、`経過時間 >= max_total_ms` を超過とみなす（上限ちょうども打切り）。
- Providerの呼出しは同期であり、呼出しの途中で打ち切ることはできない。打切りは「呼出しの前」「呼出しの後」「検査の後」「完了の直前」の4点で行う。超過した呼出しは完了まで待つが、その結果は採用しない。
- Providerへの残り時間の通知は行わない。`provider(context, index)` の契約を変えないためである。Provider側で時限を守る場合は、呼出し元が構築時に自分で渡す（本スライスでは未対応）。
- 時間の計測は注入した時計で行う。実時間の上限は呼出し元の時計が担う。

## 不変条件

- 同一sampleは同じsnapshot・同じ許可候補にbindされる。候補集合はsample間で変えない。
- `REJECTED` と `DISCARDED` は、集約へ渡さない（`aggregation_input()` に含まれない）。
- 打切り（`STOP`・`REARM`・`TIMEOUT`・`EPOCH_CHANGED`・`RETENTION_LIMIT`）では、完了済みのsampleも集約へ渡さない。`COMPLETED` 以外の停止理由では `aggregation_input()` は必ず空になる。部分的な標本の多数決が、完了した判断と誤解されないようにするためである。
- 取消し信号の文字列が未知の値なら `ValueError` にする。黙って続けない。
- 記録には判断文（reason）と例外の本文を保存しない。保存するのは理由コード、Verifierの検査名、status、候補ID、Provider名、assessment_IDである。
- 上限: 呼出し回数は `max_samples`（ハード上限16）、経過時間は `max_total_ms`（ハード上限60000ms）、保持件数は `max_retained_samples`（ハード上限16）。
- 時計・取消し・epochは注入する。試験は手で進める時計と台本のProviderを使い、実時間に依存しない。

## 結果の形（`SamplingResult`）

| 項目 | 内容 |
|---|---|
| `stop_reason` | COMPLETED・TIMEOUT・STOP・REARM・EPOCH_CHANGED・RETENTION_LIMIT |
| `snapshot_id` | 全sampleが結び付いた判断snapshot |
| `allowed_action_ids` | 全sampleで共通の許可候補 |
| `records` | sampleごとの要約（index・outcome・provider・assessment_id・action_id・status・reason_codes・elapsed_ms） |
| `calls_made` | Providerの呼出し回数 |
| `elapsed_ms` | 開始から終了までの時間（注入した時計による） |

sampleのprovenanceは、Provider名、Verifierの検査記録ID、呼出し番号、sampling schema（`decision_sampling/v1`）で残る。seedやtemperatureは未対応である（#428 で扱う）。

## Fidelity Matrix（#404の要件との対比）

| #404の要件 | 状態 | 根拠・残件 |
|---|---|---|
| 同一Decision snapshot / 許可候補へ複数sampleを取得する | 実装・試験 | `test_collects_requested_samples_from_same_snapshot`。本番Providerへの接続は未実施 |
| sample schemaを持つ | 実装・試験 | `SampleRecord`。判断文と例外本文は保存しない |
| #43 ReliabilityResultでsampleをfilterする | 実装・試験 | `test_rejects_outside_stale_and_contradicting_samples`、`test_caution_and_verify_samples_are_kept_with_status`。VERIFYの扱い（追加確認の実行）は未実装で、集約側（#574）が判断する |
| REJECT sampleを最終集約から除外する | 実装・試験 | `aggregation_input()` がACCEPTEDだけを返す。最終集約はまだ無い（#574） |
| maximum samples / timeout / latency budgetを持つ | 実装・試験 | `SamplingLimits`。呼出し1回ごとの遅延予算は未実装で、全体の時間上限のみ |
| Stop / timeout / stale generationで残りsampleを破棄する | 実装・試験 | `test_stop_before_call_never_calls_provider`、`test_stop_during_call_discards_that_sample_and_earlier_samples`、`test_timeout_by_clock_during_call_discards_sample`、`test_timeout_during_verification_discards_sample_not_completed`、`test_timeout_exactly_at_limit_is_not_completed`、`test_epoch_change_during_call_discards_partial_run` |
| sample数・agreement・採用理由をJournalへ記録する | 未実装 | 記録の要約（`to_dict`）はある。Journalへの書込みと合意度の計算は #574 |
| 各sampleの生成policy・seed・temperatureのprovenance | 未実装 | sample多様化の方式は #428 の範囲。本スライスは同一条件の反復だけを扱う |
| 候補評価器とProvider confidenceを唯一の根拠にしない | 実装・試験 | `test_high_self_confidence_does_not_bypass_reject`。重み付けは #574 |
| Action agreement / weighted vote / early exit | 未実装 | #574 |
| 単一sampleの経路を維持する | 実装・試験 | `test_single_sample_matches_direct_verification`（N=1の結果が直接の `verify` と一致する） |
| 本番Providerへの接続 | 未実施 | 本モジュールは注入されたcallableだけを使う。実モデル・ネットワークは使わない |

## 検証（資源・遅延の証拠）

- 試験は `tests/test_decision_sampling.py` の15件。実モデル・ネットワークを使わず、時計・取消し・epochを手で制御する。
- 呼出し回数の上限（N件取得で `calls_made == N`、停止で0または途中まで）と保持件数の上限（`RETENTION_LIMIT` で呼出しが止まる）を、試験の値で確認する。
- 実Providerの遅延、メモリ使用量、実時間での打切りは未計測である。実測は本番接続（#574 以降）の時点で行い、その結果を検証記録へ残す。

## 残件（Open Issueへ）

- 投票・合意度・Early Exit・Journal記録: #574
- seed・temperatureによるsample多様化とprovenance: #428
- 本番Providerへの接続と実時間の計測: #574 以降の接続作業で扱う
