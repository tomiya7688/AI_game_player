# Issue #447 標準Multimodal Task v2の全体像とv1互換の変換

Spec-Status: PARTIAL（v2のschemaと検査はマージ済みです。本書の範囲でv1との変換を追加します。実Provider、送信経路、Pipelineへの接続は未実装です）。
Depends-On: #522、#523、#174、#525、#226、#448。状態は下の「#447の完了条件との対応」と「残件」に書きます。
Decision-Gaps: (1) v1の応答には校正の区別が無いため、v2へは未校正として写します。(2) v1の応答には世代の束縛が無いため、`request_id`で要求へ結び付け、frame・turnは要求の値を使います。(3) v1の`remote_transmission_allowed`は同意の代わりにしません。
Last-Checked: 2026-12-28
Parent: #447。子: #522、#523、#524（本書の変換と偽Providerの契約試験）。

## 要約

- 目的: 視覚・テキスト・判断の推論を、Vendorに依存しない1つの要求と型付き結果で扱います。
- 現状: 要求・結果・能力宣言・境界検査は`inference_task_v2.py`・`inference_result_v2.py`・`inference_capability_v2.py`にあります。これらは作り直しません。
- 今回: `inference_v1_bridge.py`で、v1の判断の要求・応答と#525の判断契約をv2へ変換します。
- 原則: 変換できない情報は拒否します。値の切り詰めや補完はしません。
- 通信: ネットワーク・OS入力・時計・保存を使いません。

## 利用者の操作

利用者の操作はありません。Provider Adapterの作者とCoreの呼び出し側が使います。

## 構成と流れ

```mermaid
flowchart LR
  R1[v1 request] -->|task_from_v1_request| T[InferenceTaskRequest]
  D[CandidateDecisionRequest] -->|task_from_decision_request| T
  T -->|v1_request_from_task| R1
  T -->|decision_request_from_task| D
  S1[v1 response] -->|result_from_v1_response| S2[DecisionResult]
  S2 -->|v1_response_from_result| S1
  S2 -->|as_candidate_result| A[#525 to_action_decision]
```

Actionへ進む経路は、従来どおり#525の`to_action_decision`の1本だけです。

## 変換の規則

### 要求（v1 → v2）

| v1 | v2 | 備考 |
|---|---|---|
| `request_id` | `task_id` | |
| `operation=decision` | `CANDIDATE_DECISION` | 他の操作は`unsupported_operation` |
| `input.allowed_action_ids` | `candidate_set`の入力1件 | |
| `input.decision_context` | `structured`の入力1件 | 16KiB以内 |
| `context.frame_id`・`turn_id` | `frame_id`・`turn_id` | 必須。整数は10進の文字列にし、真偽値とnullは拒否 |
| `context.session_id` | `session_id` | nullは省略と同じ |
| `constraints.deadline_ms` | `deadline_ms` | |
| `privacy` | `privacy_class` | 下の表。機微の印は拡張`kadoka.v1_sensitive_data_present`にも保ちます |
| `model`・`trace_id`・`created_at`・`max_output_tokens`・`stop`・`sampling`・`privacy`・`extensions` | `V1RequestEnvelope` | v2の要求には入れず、並べて返す |

`input.messages`（画像を含みます）は拒否します。画像の参照は#448の完成後に扱います。

### Privacyの写し方

| `remote_transmission_allowed` | `sensitive_data_present` | `privacy_class` |
|---|---|---|
| false | false | `local_only` |
| false | true | `local_only`、`user_private` |
| true | どちらでも | `user_private` |

`public`へは写しません。`local_only`は#523の送信前検査がRemoteを拒否します。`remote_transmission_allowed=true`は`InferenceContextV2.remote_consent`を真にしません。

### 要求（v2 → v1）

v1に無い値は`V1RequestEnvelope`で明示して渡します。既定値は作りません。次の要求は拒否します。

- `CANDIDATE_DECISION`以外のtask kind。
- 候補集合1件と構造化入力1件以外の入力。
- `options`・`priority`・機微の印以外の`extensions`を持つ要求（v1で失われるためです）。
- 期限の無い要求。
- privacyが緩む要求。次のいずれかです。
  - `local_only`なのに、envelopeが外部送信を許可している。
  - 機微の印が真なのに、envelopeが機微なしにしている。
  - `user_private`で、envelopeが機微なし。ただし印が偽で外部送信を許可する組は、元の要求と同じなので通します。

`created_at`は時差つきのdate-timeだけを受け付けます。

整数だった`turn_id`・`frame_id`は、文字列のまま出ます。`provenance`はCore側の要求が保持し、v1へは出しません。

### #525の判断契約との変換

| task kind | `DecisionCapability` |
|---|---|
| `CANDIDATE_DECISION` | `candidate_choice` |
| `SCORE_CANDIDATES` | `score` |
| `BINARY_GATE` | `binary_gate` |

- `freeform_reasoning`と拡張kindは拒否します。
- `goal`は`inline_text`の入力1件、`strategic_prior_id`は拡張`kadoka.strategic_prior_id`にします。
- #525の要求は画面の状態を持ちません。`structured`の入力がある要求は拒否します。呼び出し側が状態を保持する時は`state_retained_by_caller=True`を指定します。
- `priority`、`options`、上記以外の拡張と入力は拒否します。
- `privacy_class`・`provenance`・`session_id`は#525の要求に項目がありません。Core側の要求が保持します。
- `task_from_decision_request`の`privacy_class`と`provenance`は、呼び出し側が必ず指定します。

### 応答

- `status`が`success`でない応答は結果にしません。`timeout`は`deadline_exceeded`、`cancelled`は`provider_cancelled`、`error`は`provider_error`で拒否します。例外にはv1の定義済みのエラーコードだけを含め、message本文は含めません。
- 要求は`CANDIDATE_DECISION`だけです。`SCORE_CANDIDATES`と`BINARY_GATE`へは束縛しません。
- `request_id`の不一致は`stale_or_mismatched_binding`です。
- `latency_ms`は`timing.total_ms`です。`result_id`は`request_id`と同じ値です。
- `usage`と応答の`extensions`は写しません。
- v2 → v1では、`model_id`の無い結果は拒否します。`provider_version`は引数で受け取ります。
- `probability_by_action`、校正済みの確信度、`warnings`、結果の`extensions`を持つ結果は、v1の応答にしません。読み戻せないためです。

### 上限の食い違い

| 項目 | v1 | v2・#525 | 扱い |
|---|---|---|---|
| 期限 | 600000ms | 60000ms | 超過は拒否 |
| 候補ID | 256文字・件数の上限なし | 128文字・256件 | 超過は拒否 |
| `provider_id`・`provider_version` | 64文字 | 128文字 | v1へ出す時に超過は拒否 |
| `model_id` | 256文字 | 128文字 | 超過は拒否 |
| `reason` | 8192文字 | 200文字 | 超過は拒否 |

## データと保存

新しい保存箇所はありません。`data_inventory`への登録は不要です。

## テスト

- `tests/test_inference_v1_bridge.py`: v1の正式な例の往復、負例、上限、Privacy、v1 schemaでの検証（`jsonschema`がある場合）。
- 偽Providerの契約試験（同ファイル）: 物体検出・OCR・画像埋め込み・VQA・判断を、送信前検査・JSON往復・受信後検査に通します。判断は`to_action_decision`まで通します。

## #447の完了条件との対応

| 完了条件 | 担当 | 状態 |
|---|---|---|
| InferenceTask v2 schema | #522 | 実装済み（Python型が正本。JSON Schemaファイルは残件） |
| Text/Vision/Decision task kind | #522 | 実装済み |
| 型付き結果 | #522 | 実装済み |
| capability discovery | #523 | 実装済み（#219との整合は別の型） |
| class set・candidate setの上限 | #522 | 実装済み |
| 能力不一致の拒否 | #523 | 実装済み |
| v1 Decision APIを壊さないbridge | #524（本書） | 実装済み |
| Vendor Adapterがcanonical型へ変換できる | #524（本書） | v1と偽Providerまで。実VendorのAdapterは残件 |
| frame・turn・provenanceの保持 | #522・本書 | 実装済み（v1の応答はframe・turnを持たない） |
| 偽Multimodal Providerの契約試験 | #524（本書） | 実装済み |
| Remote送信時の#226 consent checkへの接続 | 残件 | 未接続 |

## 残件

- #226: `RemoteTransmissionGate`はv2の要求のfieldを分類していないため、そのまま送ると未分類で拒否されます。送信経路（#239・#449）を作る時に分類と`remote_consent`をつなぎます。
- #448: ResourceRef本体と、v1の画像入力の変換。
- #523: 結果側のprivacy区分。
- #161のRouter、#526のPipeline配線、実Vendor・実ModelのAdapter、Batch・Stream、JSON Schemaファイル。

## 代替案と不採用理由

- v1のfieldをv2の`extensions`へ詰める: 拡張の形式と上限に縛られ、要求の意味が曖昧になるため不採用です。
- 超過した値の切り詰め: 判断の意味が変わるため不採用です。
