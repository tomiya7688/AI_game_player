Spec-Status: READY
Decision-Gaps: なし
Parent: #407
Last-Checked: 2026-12-12
Depends-On: #553（PR #986、統合済み）、#554（PR #994、統合済み）。

# Issue #555 OCRの手法ごとの寄与を、判断材料と記録へつなぐ

## 要約

#553の信頼度表と#554の統合計算を、実際の判断経路から呼べるようにします。今回はOCRだけを対象にします。OCRの結果を手法ごとの証拠に直し、統合して、「どの手法がどれだけ票になったか」を判断材料（Decision Context）に版付きで載せます。その内容は、既存の判断記録（trace）にそのまま残ります。

統合は**観測と記録だけ**です。候補の一覧、許可、選択は変えません。統合が使えない時は、これまでどおり独立した結果をそのまま使い、使えなかった理由だけを記録します。

## 成果物

- `src/ai_game_player/fusion_context.py`（新規）: OCR結果の変換と、寄与の報告。
- `src/ai_game_player/decision_context.py`: `DecisionContext`へ任意の項目`method_contribution`を足します。
- `src/ai_game_player/engine.py`: 任意の`contribution_adapter`を受け取り、`evaluation_adapter`と同じ位置で適用します。
- `tests/test_fusion_context.py`（新規）と、`tests/test_decision_context.py`・`tests/test_engine.py`の追加分。
- `doc/versions.md`と`generated/repo_map.json`（生成）。

## 現状調査

- OCRは`OcrBatch`（`ocr_provider.py`）が、手法ごとの結果`results`、提供元の状態`statuses`、フォールバック使用の有無を持ちます。`frame_analyzer.analyze`がこれを`features`の`ocr_results`・`ocr_provider_status`・`ocr_fallback_used`へ入れます。したがって、判断側は`ScreenObservation.features`から読めます。
- `OcrResult`は`source`・`model`・`preprocessing`・`confidence`・`bbox`・`text`・`frame_id`・`dangerous`を持ちます。`MethodKey`の`source_id`・`model_id`・`preprocessing_id`にそのまま対応します。`method_version`は持たないため、固定の`"1"`とします（手法の版を持つ項目が増えたら置き換えます）。
- `MethodEvidence`が必要とする`game_id`・`scene_id`・`frame_generation`・`turn`・`captured_at_ns`は、画面観測にありません。呼出し側が`FusionScope`として渡します。
- `engine.step`は、`context_builder.build`の後に`evaluation_adapter.apply`と`knowledge_adapter.apply`で判断材料へ項目を足します。同じ形の`contribution_adapter`を足せば、構築処理を変えずに済みます。
- 判断記録は`context.to_dict(include_knowledge=True, include_evaluation=True)`をJournal（`decision.trace`）へ入れます。新しい項目をこの出力に含めれば、Journalのスキーマ変更なしで記録されます。`EVENT_ENVELOPE_SCHEMA_VERSION`は変えません。
- UI認識（`ui_recognition`）は、実行経路から使われていません（#493の範囲）。複数Frameの変化検出は結果判定の経路だけで、Decision Contextには入っていません（#405の範囲）。この2つは、つなぐ先がまだ無いため、今回の範囲外です。

## 入出力

### 入力

- `FusionScope`（frozen dataclass）: `game_id`、`scene_id`、`frame_generation`、`turn`、`captured_at_ns`。識別子の検査は`MethodEvidence`と同じです。
- `ContributionAdapter(table, policy, scope_provider)`:
  - `table`: `MethodReliabilityTable`。
  - `policy`: `FusionPolicy`。
  - `scope_provider`: 引数なしで`FusionScope`を返す関数。エンジンが画面ごとに呼びます。

### 出力

- `MethodContributionReport`（frozen dataclass、`schema`は`method-contribution/v1`）:
  - `status`: `ok` / `not_applicable` / `fusion_unavailable`。
  - `fallback`: 統合が使えず、独立した結果をそのまま使った時は`true`。
  - `unavailable_reason`: `fusion_unavailable`の時だけ。値は`invalid_input` / `internal_error`。
  - `groups`: 同じ文字の位置ごとの統合結果。各要素は`bbox`（画面座標）と、#554の`FusionResult.to_dict()`です。
  - `provider_states`: `OcrProviderStatus`の写し。
  - `ocr_fallback_used`: OCR側のフォールバックを使ったか。
  - `policy_version`、`table_version`。
- `DecisionContext.method_contribution`: 報告または`None`。`to_dict`は`include_evaluation=True`（ローカル監査）の時だけ出力し、モデルへ送る辞書には含めません。モデルへの送信を増やさないためです。

### 変換の規則

1. `features["ocr_results"]`の各要素を、提供元・モデル・前処理から`MethodKey`、`task=TEXT`の`MethodEvidence`にします。`evidence_id`は`ocr-<連番>`です。`score`は`confidence`、`roi`は`bbox`（正の幅と高さがあれば）です。校正版は付けません（OCRの`confidence`は校正されていないため）。
2. 位置が重なる結果を1つの問いにまとめます。2つの`bbox`のIoU（重なりの割合）が0.5以上なら同じ問いです。連結成分で求め、順序に依存しないよう`bbox`と`evidence_id`で並べます。
3. 問いごとに`fuse_evidence`を呼びます。`value`は`text`を空白で正規化した文字列です（空は除外）。
4. `ocr_provider_status`の`state`が失敗系の手法は、`FusionFailure`にします。`error`は`error`、`timeout`は`timeout`、依存不足は`dependency_missing`、結果なしは`no_result`です。問いごとに全提供元の失敗を渡します。
5. 上限（結果256件、問い64件）を超えたら、`fusion_unavailable`（`invalid_input`）で止め、独立した結果を使います。

### 失敗時（フェイルクローズ）

- 変換や統合で`ValueError`など、どんな例外が起きても、`fusion_unavailable`の報告を返します。判断の続行を妨げません。
- 統合の結果は、候補・許可・選択を変えません。`dangerous`は#554のとおり出力に残すだけで、許可の判断には使いません。安全の判断は既存の経路が担います。

## 手順

```mermaid
flowchart LR
  A[ScreenObservation.features] --> B[ContributionAdapter]
  S[FusionScope] --> B
  T[信頼度表 + 方針] --> B
  B --> C[問いごとにfuse_evidence]
  C --> D[MethodContributionReport]
  D --> E[DecisionContext.method_contribution]
  E --> F[trace / Journal]
  E -.モデルへは送らない.-> G[Provider]
```

1. `engine.step`が、`evaluation_adapter.apply`の直後に`contribution_adapter.apply(context, observation)`を呼びます。未設定なら何もしません（既定）。
2. 適用処理は、OCR結果が無い画面では`not_applicable`の報告を付けます。
3. 報告を`DecisionContext`の新しい項目へ載せた新しい文脈を返します（元の文脈は変えません）。

## 有効化

- 既定では無効です。構成を作る側が`ContributionAdapter`を渡した時だけ動きます。理由は、実測した信頼度の表がまだ無く、宣言値だけで採用条件を決められないためです。
- 構成側（`runtime/session_composition.py`）で、OCRの提供元設定の`weight`から宣言値の表を作る補助`declared_table_from_ocr_configs`を用意します。実際に有効にするのは、この補助で表を作れる構成に限ります。表を作れない構成は無効のままです。

## 代替案と不採用理由

- **`DecisionContextBuilder.build`の引数にする**: 構築処理の引数が増え、既存の呼出し（品質処理など）に影響します。`evaluation_adapter`と同じ後付けの形のほうが影響範囲が小さいため、不採用です。
- **統合した値で候補を置き換える**: 安全の判断と衝突し、#554の「行動や許可は持たない」とも反します。観測と記録だけにします。
- **Journalのスキーマに専用の項目を足す**: 版の更新と移行が要ります。既存の`context`の中に入れれば足りるため、不採用です。
- **モデルへ寄与を送る**: モデルへの送信内容が増え、公開範囲の判断が要ります。今回は送りません。

## テスト

受入条件ごとに、次の試験を置きます。

- 複数OCR手法の結果が、位置ごとに1つの問いにまとまり、相関グループは1票になる（同じ提供元の重複は票を増やさない）。
- 値が割れた時は`conflict`と、次の手順（再観測かフォールバック）が報告に出る。
- 手法ごとの`contribution`、失敗理由（`timeout`・`error`）、OCR側のフォールバック使用が、報告から追える。
- 上限超過、不正な入力、統合中の例外で、`fusion_unavailable`（`fallback`が真）になり、候補・許可・選択は変わらない。
- 順序の入替えで結果が変わらない（決定性）。
- 古い`frame_generation`の結果は`stale`として数えられる。
- `to_dict()`（モデル向け）に寄与が出ず、`include_evaluation=True`だけに出る。
- `engine.step`で、無効（既定）の時は従来の文脈と同一、有効の時は報告がtraceに残る。
- 軽量環境の再現fixtureで、256件の統合時間を計測する（#554の記録と同じ方法。p50・p95を`doc/verification/issue-555-wiring-cost.md`へ残す）。

## 完了条件

- 上のテストがすべて通る。
- `finish_task.bat`が通る。
- 設計書、`doc/versions.md`、機能説明書が更新されている。

## 範囲外・残件

- UI認識の寄与（#493で実行経路へつなぐ時）。
- 複数Frameの時間的一貫性の寄与（#405）。
- 繰り返し判断の一致度（#404）。
- 統合結果を使った再観測・追加計算の実行制御（#406）。
- 実測の信頼度と校正（`MethodReliabilityTable.resolve`の索引化を含む。#554の測定では統合時間の約7割が順次比較です）。
- 宣言値の表が作れない構成での有効化。
- 親Issue #407と、#492・#493の完了条件は、残った範囲を各Issueに書いて維持します。

## 元Issue#407との対応（Method Fidelity）

| 項目 | 今回 |
| --- | --- |
| OCR複数手法の寄与の記録 | 実装（観測と記録のみ） |
| UI・複数Frameの寄与 | 未実装（つなぐ先が未接続のため、上の残件に記載） |
| 実行経路への接続 | `engine.step`にフック。既定は無効で、表を作れる構成だけ有効 |
| 実測の信頼度 | 未実装（宣言値のみ） |
