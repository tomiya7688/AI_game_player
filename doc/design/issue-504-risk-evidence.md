# 多言語・構造化リスクEvidence（Issue #504）

- 目的: 危険操作の意味判定が英語の固定句だけに依存する状態をやめます。
- 状態: 実装済み（本番の signal 供給と実ゲーム評価は残件）。
- 最終確認日: 2026-12-26
- 関連: [Action Safety Evaluator](../ActionSafetyEvaluator機能説明書.md)、Issue #22 / #207 / #447 / #504

## 現状調査

- `action_safety.py` は `action_id + label` を英語の固定句だけで照合します。
- 「セーブデータを削除」「購入を確定」、空ラベルの click は SAFE になります（監査記録 #797）。
- `candidate_merger.py` は文字が無い要素のラベルに要素種別（`button` など）を使います。
- `pipeline.py` は `verification_requests` が1件でもあると実入力を止めます。

## 目標と非目標

- 目標: 日本語と英語を同じ分類にします。判定できない click を SAFE にしません。構造化Evidenceを受け取ります。
- 非目標: SafetyGuard・FailSafeRuntime・Verifier の変更、重いモデルの常時実行。

## 構成

| 部品 | 役割 |
| --- | --- |
| `semantic_risk.py` | Typed Semantic Risk Evidence Adapter。辞書照合と構造化Evidenceの統合 |
| `assets/safety/semantic_risk_lexicon.json` | 英日の危険句・曖昧語・既知の安全語・目標語。Core のコードに語彙を置きません |
| `action_safety.py` | 分類結果を risk_score・verification へ反映します |

## 入出力

- 入力: ラベル、action_id、操作種別、画面の OCR 文字（Scene）、`SafetyEvaluationContext` の `expected_effect` と `risk_signals`。
- `RiskSignal`: `category`（4つの危険分類、`ambiguous`、`benign`）、`source`（`known_ui`、`scene`、`game_profile`、`expected_effect`、`past_outcome`、`verifier`）、`confidence`、`detail`。
- ゲームProfileは `SemanticRiskLexicon.extended()` で安全語を足すか、`game_profile` の signal を渡します。
- 出力: 危険分類、不明理由、`SafetyEvidence`。辞書由来の confidence は0.6です。

## 判定

| 結果 | 条件 | Safety への反映 |
| --- | --- | --- |
| 確定リスク | 辞書の危険句、または危険分類の signal | 従来の分類ごとの risk_score と確認要求 |
| 既知の安全語 | ラベルの全語が辞書の安全語 | SAFE（他の検査が無い場合） |
| 不明・曖昧 | click / double_click で、空、未知の語・言語、曖昧語 | SUSPICIOUS、`identify_action_semantics` と `independent_safety_evidence` |

- 危険句の照合は全ての操作種別に適用します。従来の英語句はすべて辞書に残します。
- 不明判定は click だけです。key はキー名、wait は待機秒数で自然言語ではないためです。
- 不明・曖昧な場合だけ、OCR 文字の危険句で分類を足します。
- `benign` の signal（confidence 0.9以上）は「不明」だけを解消します。曖昧語・危険句・`dangerous`・BLOCK は下げません。
- 任意の検証器（`SemanticRiskEscalator`）は不明・曖昧の時だけ呼びます。#207 / #447 の接続先です。

## 上限

- 照合するラベルは200文字まで、OCR は200行・1行200文字まで、signal は32件までです。
- ラベルまたは signal が上限を超えた場合は不明にします。危険句の照合はラベル全体に行います。

## 失敗時の扱い

- 辞書が読めない・形式が違う場合は例外にして、評価器を作りません（実入力は始まりません）。
- 検証器の例外は不明のままにし、`verification_requests` を残します。時間制限は検証器の実装が持ちます。

## 代替案

- 辞書に一致しないラベルを SAFE のままにする案: 別言語（フランス語など）が SAFE になるため不採用です。
- 全操作種別を不明判定する案: キー入力のゲームが実入力できなくなるため不採用です。

## 受入条件ごとの試験

| 受入条件 | 試験（`tests/test_semantic_risk.py`） |
| --- | --- |
| 日英で同じ分類 | 同じ分類の組の比較 |
| 空・未知言語を SAFE と断定しない | 不明の click が SUSPICIOUS |
| action_id に危険句が無くても独立証拠を使う | signal・expected_effect・OCR |
| 曖昧な例は確認要求 | 曖昧語 |
| FALSE BLOCK / FALSE SAFE | `tests/fixtures/semantic_risk_cases.json` の集計 |
| 既存の安全条件を緩めない | 旧規則と新規則の status・risk_score の比較 |
| p50 / p95 と escalation の追加時間 | `tools/benchmark_semantic_risk.py` |

## 制約と残件

- 安全語に無いラベルの click は実入力で止まります。意図した変化ですが、実ゲームでは停止が増えます。
- `pipeline.py` は `risk_signals` と `expected_effect` を設定しません。known UI・過去 Outcome・Profile の本番接続は残件です（#1143 の変更と重なるため）。
- 本番の OCR 文字（Scene）と目標は現在の経路で使えます。
- 実ゲームでの FALSE BLOCK / FALSE SAFE は未測定です。fixture の数値は設計した例への一致であり、実ゲームの精度ではありません。
- 測定結果は[検証記録](../verification/issue-504-semantic-risk.md)にあります。
- 日本語の目標語は持ちません。日本語の目標では目標確認の要求を残します（緩和を避けるためです）。
- サンプルゲームの `ADVANCE` は `tools/run_windows_e2e.py` のProfile語彙で許可します。
- 英日以外の語彙はありません。英日以外の click は不明になります。
