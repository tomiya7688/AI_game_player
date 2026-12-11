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
- `OcrResult`は`source`・`model`・`preprocessing`・`confidence`・`bbox`・`text`・`frame_id`・`dangerous`を持ちます。`MethodKey`の`source_id`・`model_id`・`preprocessing_id`にそのまま対応します。`method_version`は持たないため、固定の`"1"`とします。`MethodKey`の識別子は小文字英数字などに限られるため、提供元名・モデル名・前処理名は、前後の空白を除いた名前がそのまま使える形（小文字英数字と`_.:-`、先頭は英数字、128文字以内）ならそのまま使います。そうでない名前は、小文字にして使えない文字を`_`へ置き換えた後に、元の名前のSHA-256の先頭12桁を`.`で付けます。これで`a/b`と`a_b`のように別の名前が同じキーに潰れず、別手法の票が1票になりません。同じ名前は常に同じキーです（`ocr_method_key`）。`method_id`は`ocr.<提供元>`です。`frame_id`は証拠へ渡しません（渡すと同じ画面の別手法が1つの出所として束ねられるため）。同じ手法キー（提供元・モデル・前処理が同一）の重複だけが1票になります。`provider_states`には`error`の文面を写しません（手法の版を持つ項目が増えたら置き換えます）。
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
- `DecisionContext.method_contribution`: 報告または`None`。`to_dict`は`include_evaluation=True`（ローカル監査）の時だけ出力します。判断記録（`decision_context.py`のtrace作成の3か所）は常に`include_evaluation=True`で呼ぶため記録され、モデルへ送る呼出しは既定の`False`のため含まれません。モデルへの送信を増やしません。

### 変換の規則

1. `features["ocr_results"]`の各要素を、提供元・モデル・前処理から`MethodKey`、`task=TEXT`の`MethodEvidence`にします。`evidence_id`は`ocr-<連番>`です。`score`は`confidence`、`roi`は`bbox`（正の幅と高さがあれば）です。校正版は付けません（OCRの`confidence`は校正されていないため）。
2. 位置が重なる結果を1つの問いにまとめます。問いは「画面上の1か所で何と読めるか」で、読んだ文字列が違えば、同じ問いの中で値が割れた（`conflict`）ことになります。2つの`bbox`のIoU（重なりの割合）が0.5以上なら同じ問いで、連結成分で求めます。A–BとB–Cが0.5以上ならAとCも同じ問いです（推移的に結合する）。意図した動作です。`OcrResult`が`bbox`の4要素と正の幅・高さを保証するため、欠落や不正な値はここへ来ません。離れた場所の同じ文字列は別の問いです。IoUがちょうど0.5なら同じ問いです。問いの`bbox`は含まれる結果の外接矩形で、順序に依存しないよう`bbox`と`evidence_id`で並べます。
3. 問いごとに`fuse_evidence`を呼びます。`value`は`text`を空白で正規化した文字列です（空は除外）。
4. `ocr_provider_status`の`state`が失敗系の手法は、`FusionFailure`にします。`error`は`error`、`timeout`は`timeout`、依存不足は`dependency_missing`、実行して結果なしは`no_result`です。`OcrProviderStatus.state`の実在値は`success`・`error`・`disabled`・`skipped`の4つです。`error`は`error`、`success`で結果が0件なら`no_result`にし、`disabled`と`skipped`は失敗にしません。`timeout`と`dependency_missing`は、今の提供元が出さないため、同名の値が来た時だけ同名の失敗にします。未知の値は`invalid_input`で`fusion_unavailable`にします。この対応表はテストで固定しています。失敗は位置を持たず画面全体の失敗なので、すべての問いへ同じ失敗を渡します。#554では失敗は票にならず、次の手順の判断にだけ使うため、問いが複数あっても票は重複しません。失敗は`provider_states`にも1回だけ記録します。
5. 上限（結果256件。#554の入力上限と同じ。問いは結果数以下なので別の上限は置かない）を超えたら、`fusion_unavailable`（`invalid_input`）で止めます。
6. 空の場合の状態: `ocr_results`が無い、または正規化後に使える結果が0件なら`not_applicable`です。全提供元が失敗していても結果が0件なら`not_applicable`で、失敗は`provider_states`に残ります。

### 失敗時（フェイルクローズ）

- 変換や統合で例外が起きたら、途中までの結果は捨て、`groups`が空の`fusion_unavailable`報告を返します。判断の続行を妨げません。例外は隠さず、`unavailable_reason`（`invalid_input`は`ValueError`、それ以外は`internal_error`）と例外の型名だけを`error_type`に残します。例外の文面は、画面の文字を含むおそれがあるため記録しません。
- 「独立した結果を使う」とは、`observation.features`の`ocr_candidates`など既存の項目を、統合を通さずそのまま消費する、という意味です。アダプターは`observation`も候補も書き換えないため、統合の成否にかかわらず既存の経路は同じ入力を受け取ります。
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
- 構成側（`runtime/session_composition.py`）で、OCRの提供元設定の`weight`から宣言値の表を作る補助`declared_table_from_ocr_configs`を用意します。表は`(name, model, preprocessing)`ごとに1つの宣言値（`weight`）を持ちます。`weight`が範囲外、または同じ組が重複している、有効な設定が0件の場合は表を作らず（`None`）、アダプターを有効にしません。この表は記録のための宣言値で、統合結果は候補・許可・選択に使いません。したがって、宣言値だけでも判断は変わらず、「観測と記録だけ」の保証と矛盾しません。

## 賢者ミスクへの寄与

人間に近さの判定基準の「観測」を、判断の場で使える形にします。賢者ミスクが、どの読み取り手法の結果をどれだけ当てにしたか、どの手法が使えなかったかを、判断の文脈で分かるようにします。分からない時は「分からない」と扱えるので、もう一度見る、別の方法へ移る、といった選択につなげられます。内部状態の裏口、利用者入力のGoal化、特定ゲーム専用の分岐は導入しません。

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
- 問いの分け方: 同じ位置で別の文字列は1つの問いで`conflict`、離れた同じ文字列は別の問い、IoUがちょうど0.5は同じ問い、推移的な結合、`bbox`が不正なら`OcrResult`の時点で拒否される。
- 空の場合: 結果なし、正規化後に空、全提供元が失敗のそれぞれで`not_applicable`になり、失敗が`provider_states`に残る。
- 統合の入力は、現在の画面の結果なので、`frame_generation`は`FusionScope`の値と一致する（古い世代の扱いは#554のテストが担う）。
- 統合中に例外が出ると`fusion_unavailable`と型名だけが残り、`observation`と候補が変わらない。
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
- セッション構成からの有効化。現在、`OcrFusionPipeline`と`OcrProviderConfig`は`src`の他の場所から使われず、`SessionRuntimeConfiguration`にOCR設定が無いため、今回は補助関数`declared_table_from_ocr_configs`とテストまでです。OCR構成が実行経路に入る時に有効化します。
- 親Issue #407と、#492・#493の完了条件は、残った範囲を各Issueに書いて維持します。

## 元Issue#407との対応（Method Fidelity）

| 項目 | 今回 |
| --- | --- |
| OCR複数手法の寄与の記録 | 実装（観測と記録のみ） |
| UI・複数Frameの寄与 | 未実装（つなぐ先が未接続のため、上の残件に記載） |
| 実行経路への接続 | `engine.step`にフック（実装・テスト済み）。既定は無効。セッション構成からの有効化は、OCR構成が実行経路に未接続のため未実装 |
| 実測の信頼度 | 未実装（宣言値のみ） |
