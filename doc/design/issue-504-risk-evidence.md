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
| `safety_vocabulary.py` | 利用者がゲームごとに許可した表示の保存・読込と CLI |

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
- click / double_click は、表示が安全語でも OCR 文字の危険句で分類を足します。削除確認の「次へ」を見逃さないためです。
- `benign` の signal（confidence 0.9以上）は「不明」だけを解消します。曖昧語・危険句・上限超過・`dangerous`・BLOCK は下げません。
- 任意の検証器（`SemanticRiskEscalator`）は不明・曖昧の時だけ呼びます。#207 / #447 の接続先です。

## 上限

- 照合するラベルは200文字まで、OCR は1000行・1行1000文字まで、signal は `risk_signals` と検証器の返却の合計で32件までです。
- 超過は `label_too_long`、`ocr_limit_exceeded`、`too_many_signals` にします。許可や `benign` では解消できません。危険句の照合はラベル全体に行います。

## 利用者の許可

`judge_layer.GameProfile`、`LaunchProfile`、`EvaluationProfile`、`ConfigStore` には許可語彙の設定がありません。そのため `<ゲームディレクトリ>/safety_vocabulary.json` を追加します。

```mermaid
flowchart LR
  A[実入力が停止] --> B[利用者が画面の対象を確認] --> C[CLI allow] --> D[次の Session で読込]
```

- 書くのは利用者の CLI 操作だけです。pipeline は読むだけです。
- 解消できるのは「不明」だけです。危険分類、曖昧語、上限超過、BLOCK は解消できません。
- 照合は正規化後の表示の完全一致です。`--action-id` を付けると、その候補に限ります。
- 要素種別（`region`、`button` など）の表示は `--action-id` が必須です。検出順の番号の ID（`bright-region-0` など）は拒否します。
- 許可を使った判定は、監査記録に `semantic_risk/user_profile` の根拠を残します。
- ファイルの形式が違う場合は例外にします。

### 利用手順

1. 実入力が `identify_action_semantics` で止まると、エラーに `action_id` と `label` が出ます。
2. 画面の対象が安全だと確認します。
3. 次のコマンドで許可します。標準の画面（app）のゲームディレクトリは `data/games/sandbox` です。

```powershell
$env:PYTHONPATH = "src"
python -m ai_game_player.safety_vocabulary allow --game-dir data/games/sandbox --label "こうげき魔法"
python -m ai_game_player.safety_vocabulary allow --game-dir data/games/sandbox --label region --action-id ui-0123456789
python -m ai_game_player.safety_vocabulary show --game-dir data/games/sandbox
python -m ai_game_player.safety_vocabulary revoke --game-dir data/games/sandbox --label "こうげき魔法"
```

4. Session を開始し直します。

## メニュー項目の宣言

「データ削除」のような削除や購入の文言は、ボタンと確認画面の見出しを情報から区別できません。そのため既定では他の click も止めます。利用者は、ゲームごとに「この文言はメニュー項目である」と宣言できます。

宣言した文言と OCR の行が正規化後に完全一致する場合、その行を他の click の判定から除きます。次の場合は除きません。

- 画面の候補か OCR の行に、確認や取消の操作（`dialog_controls`）があります。
- 画面の OCR の行に、問いの目印（辞書の `question_marks`）があります。

項目自体の click と BLOCK は、宣言があっても止まります。宣言がなければ挙動は変わりません。

**利用者の責任範囲:** 確認や取消の操作も問いの目印もない「見出し（宣言した文言）+次へ」の画面は、宣言すると「次へ」が通ります。同じ文言の確認画面があるゲームでは宣言しないでください。

### 宣言の手順

1. 停止理由に「画面の文言が原因です」と出たら、画面を見て、その文言がメニュー項目だと確認します。
2. 次のコマンドで宣言し、Session を開始し直します。

```powershell
$env:PYTHONPATH = "src"
python -m ai_game_player.safety_vocabulary allow-menu --game-dir data/games/sandbox --label "データ削除"
python -m ai_game_player.safety_vocabulary show --game-dir data/games/sandbox
python -m ai_game_player.safety_vocabulary revoke-menu --game-dir data/games/sandbox --label "データ削除"
```

宣言は `safety_vocabulary.json` の `menu_labels` に保存します。問いの目印を含む文言は宣言できません。

## 画面の文言の区別

click の候補が判定できる場合は、OCR の行のうち「別のボタンの表示そのもの」を画面の危険句の走査から除きます。次の条件をすべて満たす行だけを除きます。

- 同じ画面の、評価中ではない click 候補の表示と、正規化後に完全一致します。除くのは一致する候補の数までです。
- 危険分類が終了（`session_control`）だけです。
- 文や問いの目印（辞書の `sentence_marks`。句読点、「ますか」「ください」、`are you sure` など）がありません。
- 画面の候補に、確認や取消の操作（辞書の `dialog_controls`。「はい」「OK」「キャンセル」など）がありません。

どれかを満たさない行は、画面の文言として止めます。評価中の候補自身の表示は、従来どおり判定します。`main` は OCR の文字を判定に使わないため、この除外で `main` より緩くはなりません。

根拠: 終了のボタンはタイトル画面に常に並びます。終了は、削除や購入と違い、失う可能性があるのが主に未保存の進行です。

限界は次のとおりです。

- OCR の行はほぼすべて click 候補になります。一致だけではボタンと見出しを区別できません。そのため終了以外の危険は、宣言がなければ除きません。
- 「ゲームを終了」という見出しがある画面で、確認の操作も文の目印もない場合は、他の click を通します。
- OCR が行を分割・誤認して候補と一致しない場合は止まります。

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
| 許可の有無での実行と停止 | `tests/test_safety_vocabulary.py` |
| p50 / p95 と escalation の追加時間 | `tools/benchmark_semantic_risk.py` |

## 制約と残件

- 安全語にも許可にも無いラベルの click は実入力で止まります。
- 画面の危険句で、他の安全な click が止まることがあります。「画面の文言の区別」で除けるのは、終了だけを表すボタンの表示です。「データ削除」や「課金」のメニューが並ぶタイトル画面では「続ける」も止まります。`allow` では解除できず、「メニュー項目の宣言」が必要です。
- key の決定操作（Enter など）は、画面の危険句を調べません。
- `bright-region-N` だけの対象は許可できません。
- `pipeline.py` は `risk_signals` と `expected_effect` を設定しません。known UI・過去 Outcome・Profile の本番接続は残件です（#1143 の変更と重なるため）。
- 本番の OCR 文字（Scene）と目標は現在の経路で使えます。
- 実ゲームでの FALSE BLOCK / FALSE SAFE は未測定です。fixture の数値は設計した例への一致であり、実ゲームの精度ではありません。
- 測定結果は[検証記録](../verification/issue-504-semantic-risk.md)にあります。
- 日本語の目標語は持ちません。日本語の目標では目標確認の要求を残します（緩和を避けるためです）。
- サンプルゲームの `ADVANCE` は `tools/run_windows_e2e.py` のProfile語彙で許可します。
- 英日以外の語彙はありません。英日以外の click は不明になります。
