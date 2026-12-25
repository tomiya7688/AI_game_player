# Issue #526 Fake Decision Model AdapterのGamePlayerEngine・Verifierへの実配線

Spec-Status: DRAFT（設計のみです。実装は本Issueの後続作業で行います。#525の契約型は実装済みです）。
Depends-On: #525（Typed Decision Provider契約。PR未マージ・このブランチに含まれます）、#417（親: Decision Provider契約）、#43（Decision Verifier。実装済み）、#174（Provider API v1。実装済み）。
Decision-Gaps: (D1) 空の`reason`の扱い（推奨: 拒否せずVerifierの`CAUTION`とする）。(D2) 期限超過時の理由codeと例外型（推奨: `DecisionWithheld`）。(D3) latency・確率分布をTrace/Journalへ残す方法（`ActionDecision`を変えないため、推奨: Adapter外の記録器へ渡す）。(D4) p50/p95の合否閾値（本設計では閾値を置かず、数値の記録のみとします）。(D5) 固定スコアのFakeを`src/`へ置くか`tests/`へ置くか（推奨: 参照Adapterは`src/`、Fakeの固定値は`tests/`）。
Last-Checked: 2026-12-25
Parent: #417。関連: #525（契約）、#447・#522（Inference API v2。未実装）、#441（Provider Registry。未実装）、#161（Realtime Router。未実装）、#162（Background経路。未実装）。

## 要約

- 目的: 非LLMのFake Decision ModelをDecision Providerとして既存の`GamePlayerEngine`に差し込み、Verifierと安全境界を通った場合だけ実行されることを示します。
- 結論1: `engine.py`と`pipeline.py`は変更しません。Adapterが既存の`choose_context(context, personality)`の形を持つため、`GamePlayerEngine`の`provider`引数（`engine.py:75`）へ渡すだけで接続できます。
- 結論2: Adapterは`CandidateDecisionRequest`を作り、`CandidateDecisionResult`を#525の`to_action_decision()`で`ActionDecision`へ変換します。Verifierを通すまで実行されません。
- 結論3: 期限・無効化・候補外の応答は、Adapter内で`DecisionWithheld`または`DecisionContractError`にし、実行しません。
- 結論4: #441のRegistry・#161のRouter・#162のBackgroundは実装しません。残件として既存Open Issueに紐づけます。

## 利用者の操作

利用者の操作は増えません。既定の動作（`RuleProvider`）は変わりません。Providerを差し替えるには、構成側が`GamePlayerEngine(game_directory, provider=<Adapter>)`を渡します。設定ファイルやCLIによる選択は本Issueの対象外です（残件R2）。

## 現状調査

| 対象 | 場所 | 現状 | 本Issueでの扱い |
|---|---|---|---|
| `GamePlayerEngine.__init__` | `src/ai_game_player/engine.py:62`付近 | `provider`引数を受け、省略時は`RuleProvider()`（同:75） | 変更しません。Adapterを`provider`へ渡します |
| `GamePlayerEngine.step` | `engine.py:129` | 文脈を作り、`provider`を呼び、Verifierを通し、`normalize_decision`で確定します | 変更しません |
| Provider呼出し分岐 | `engine.py:183`（`choose_context`）・`engine.py:185`（`choose`） | `_uses_context_api()`（`engine.py:429`）の判定で分岐します | Adapterは`choose_context`だけを持ちます。`_uses_context_api()`の判定は実装時に原文で確認します |
| Verifier呼出し | `engine.py:212` | `decision_verifier.verify(raw, context, observation, evaluator_allowed_action_ids=...)`。`REJECT`なら`ValueError`（`engine.py:232`） | 変更しません。候補外IDの拒否をここで受けます |
| 正規化 | `engine.py:234` | `decision_verifier.normalize_decision(raw_decision)` | 変更しません |
| Verifier | `src/ai_game_player/decision_verifier.py:40`（クラス）・`:60`（`verify`） | 空の`reason`は`caution`の証拠として扱います（#525の現状調査） | 変更しません。D1で扱います |
| 判断の文脈 | `src/ai_game_player/decision_context.py:381`（`DecisionContextBuilder`）・`:414`（`build`） | `snapshot_id`・候補・許可ID・目標を持ちます | Adapterは読むだけです |
| `ActionDecision` | `src/ai_game_player/models.py:146` | `action_id`・`reason`（必須）・`provider`・`snapshot_id`等。確率・latencyのフィールドはありません | 変更しません（#525の制約） |
| 契約（#525） | `src/ai_game_player/decision_provider_contract.py`（713行） | `ProviderCapability`・`CandidateDecisionRequest.from_decision_context()`（`:432`）・`CandidateDecisionResult`・`validate_result()`（`:619`）・`to_action_decision()`（`:702`） | 再利用します。新しい結果型は作りません |
| 判断の拒否例外 | `src/ai_game_player/decision_withheld.py:15`（`DecisionDisposition`）・`:75`（`DecisionWithheld`） | 非操作結果を`ValueError`互換で送出します | 期限・無効化の経路で使います（D2） |
| 既存のProvider | `provider.py:21`（`RuleProvider`）・`baseline_provider.py:178`・`planner_provider.py:38`・`bazaarlink_provider.py:247` | `ActionDecision`を返します | 変更しません |
| Fake Decision Model | 参照なし | `src/`にも`tests/`の共通部品にも、固定スコアを返す専用のFakeはありません | 新規に作ります（D5） |
| Registry（#441） | リポジトリ内に該当する実装なし | 未実装 | 本Issueでは作りません（R3） |

## 成果物

1. `src/ai_game_player/decision_provider_adapter.py`（新規）: Fake Decision Modelの参照Adapter。`choose_context`を持ち、`CandidateDecisionRequest`の作成、Providerの呼出し、期限の管理、`to_action_decision()`による変換を行います。
2. `tests/test_decision_provider_adapter.py`（新規）: 下の受入条件に対応する試験。
3. `tests/` 配下のFake（固定値を返す最小のProvider。D5）。
4. 性能測定の記録（p50/p95）。測定は試験ではなく、記録用の小さなスクリプトで行い、結果を`docs/verification/`の検証記録に残します（閾値は置きません。D4）。
5. 本設計書の更新と、`doc/versions.md`への1項。

対象外: `engine.py`・`pipeline.py`・`decision_verifier.py`・`models.py`・`decision_provider_contract.py`の変更（#525の決定を維持します）。

## 入出力

### 入力（Adapterのコンストラクタ）

| 引数 | 型 | 意味 | 制限 |
|---|---|---|---|
| `provider` | `Callable[[CandidateDecisionRequest], CandidateDecisionResult]`相当 | 固定値を返すFake | 例外を投げることがある |
| `capability` | `ProviderCapability` | 宣言。`provider_kind=decision_model`、`decision_capability=candidate_choice`を想定 | `ProviderCapability.__post_init__`の検査に従う |
| `deadline_ms` | `int` | 1回の判断の期限 | `MIN_DEADLINE_MS`（1）〜`MAX_DEADLINE_MS`（60000）（#525の定数） |
| `enabled` | `bool` | 無効化スイッチ | 既定は`True` |
| `clock` | 単調時計の関数 | 測定用 | 試験では固定値に差し替えます |

### 入力（`choose_context`）

- `context: DecisionContext`（Engineが作成）
- `personality: str`（未使用。受け取って無視します）

### 出力

- 戻り値: `ActionDecision`（`to_action_decision()`の結果。Engineの`raw_decision`として渡されます）。
- 副作用: 最後の判断の`latency_ms`・`probability_by_action`を`last_result`として保持します（D3）。

### エラー

| 条件 | 送出 | Engineでの扱い |
|---|---|---|
| `enabled=False` | `DecisionWithheld`（理由code: 無効化） | 実行しない |
| 期限超過（`latency_ms > deadline_ms`、または待機が期限を超えた） | `DecisionWithheld`（理由code: 期限超過。D2） | 実行しない |
| 契約違反（候補外ID・古いsnapshot・turn不一致・確率の不正） | `DecisionContractError`（`ValueError`の派生） | `choose_context`から外へ出て、Engineの例外として扱われます。実行しません |
| Providerの例外 | 元の例外を`DecisionWithheld`へ包む（理由code: Provider失敗） | 実行しない |
| Verifierの`REJECT` | `ValueError`（`engine.py:232`） | 実行しない |

### 上限

- 候補数: `MAX_CANDIDATES`（256）。
- `reason`: `MAX_TEXT_LENGTH`（200）。
- 期限: 1〜60000 ms。
- 期限を超えた結果は採用しません。Pythonのスレッドは強制停止できないため、超過後に返った結果は破棄します（副作用を持たない固定Fakeに限って許します。実Providerの扱いは後続）。

## 処理の流れ

1. Engineが`choose_context(context, personality)`を呼びます。
2. Adapterが`enabled`を確認します。`False`なら`DecisionWithheld`を送出します。
3. `CandidateDecisionRequest.from_decision_context(context, request_id=..., turn_id=..., decision_capability=CANDIDATE_CHOICE, deadline_ms=...)`で要求を作ります。`request_id`と`turn_id`は`context.snapshot_id`から決定的に作ります（同じ入力で同じ値）。
4. 期限付きでProviderを呼びます。期限を超えたら`DecisionWithheld`を送出します。
5. Providerの結果を`validate_result()`で検査します（候補外ID、snapshot・turn・request_idの一致、確率の範囲）。
6. `to_action_decision()`で`ActionDecision`にし、`last_result`へ`latency_ms`・`probability_by_action`を保存します。
7. Engineが既存の`DecisionVerifier.verify()`（`engine.py:212`）を通します。ここで候補外や安全規則違反が拒否されれば実行されません。

## 受入条件と試験

| 受入条件（#526） | 試験 | 確認の仕方 |
|---|---|---|
| 非LLM Providerを標準Coreに接続し動作可能 | `GamePlayerEngine(provider=Adapter(Fake))`で`step()`を呼び、許可候補のうち固定値の候補が選ばれる。LLMのモデルを起動しない | 試験の終了コード0。`ActionDecision.provider`が`Fake`のIDになる |
| Provider切替時もVerifierとSafety hard ruleを維持 | 同じ観測で`RuleProvider`と`Adapter`を切り替え、Verifierの判定が同じ規則で動く。hard ruleで除外された候補を固定値で返すと拒否される | 拒否時に`ValueError`、trace の拒否記録が残る |
| #161/#162連携の未完成部分を既存Open Issueで追跡する | 本文書の残件表と、各Issue番号の実在確認 | `gh issue view`で#161・#162・#441が開いていること（PR時に確認） |
| 元Issue #417 と実装差分のMethod Fidelity MatrixをPRに残す | PR作成時の作業（本設計書は表の枠だけを定義します） | PR本文に表がある |
| 未実施・代替手法は理由とOpen Issueをリンクする | 残件表（R1〜R4）の各行にIssueまたは理由を付ける | 文書検査（Check-Docs） |

補助試験（Issue本文のTest/Performance/Quality）:

- 候補外の選択を拒否: Fakeが候補外の`selected_action_id`を返すと`DecisionContractError`になり、Engineは実行しない。
- network OFF: 試験中にソケット生成を禁止する（`socket.socket`を差し替えて例外にする）。Adapterが外部通信しないことを確認する。
- disabled: `enabled=False`で`DecisionWithheld`になり、Providerが呼ばれない（呼び出し回数0）。
- timeout: 固定Fakeを`deadline_ms`より長く待たせ、`DecisionWithheld`になることを確認する。試験時間は短い期限（数十ms）で行い、待ちは試験用の同期点で作ります。
- p50/p95: 記録用スクリプトで、固定Fakeの判断を同じ回数（N=1000）繰り返し、p50/p95をms単位で記録します。CI の合否閾値は置きません（D4）。

## 代替案と不採用理由

| 案 | 内容 | 採否 | 理由 |
|---|---|---|---|
| A（採用） | Adapterを新規モジュールにし、Engineの既存`provider`引数へ渡す | 採用 | `engine.py`・`pipeline.py`を変えずに済み、#525の「変更禁止」と両立します |
| B | `engine.py`に専用の分岐を追加する | 不採用 | Engineの変更範囲が広がり、既存の拒否・世代管理の試験が増えます |
| C | `pipeline.py`で配線する | 不採用 | `pipeline.py`は#525で変更禁止とされています。また試験の単位が大きくなります |
| D | `ActionDecision`へ確率・latencyの欄を足す | 不採用 | `ActionDecision`の既存利用11ファイルに影響します（#525の決定） |
| E | 期限を`threading.Timer`で強制停止する | 不採用 | Pythonのスレッドは強制停止できません。期限後の結果を破棄する方式にします |
| F | Registry（#441）に登録する | 不採用（残件） | Registryが未実装です。本Issueは`provider`引数の注入で足ります |

## テスト方針

- 試験ファイル: `tests/test_decision_provider_adapter.py`。既存の`tests/test_decision_provider_contract.py`と同じ書式にします。
- 実観測の代わりに、既存の試験が使う観測の作り方（`tests/`の共通部品）を流用します。新しいフィクスチャを増やす場合は理由を書きます。
- 完了前に、関連試験・既存の`test_decision_provider_contract.py`・`test_provider_decision.py`を実行し、終了コードを記録します。
- 整形: 変更したファイルだけに既存のformatterを実行します（実装時に`E:/projects/FORMATTER_OPERATIONS.md`を確認）。
- 本文書の検査: `python E:/projects/templates/design-docs/Check-Docs.ps1 -Path docs`（実装時に対象の`docs/`を確認。本文書は`doc/design/`にあるため、必要なら対象を明示します）。

## 制約

- 固定Fakeは決定的で、外部通信をしません。
- 期限は`deadline_ms`で与え、Engineの既存の処理時間を変えません。
- Providerの結果を実行へ直接使いません。必ずVerifierを通します。
- 参照Adapterは実モデルを読み込みません。

## 範囲外・残件

| ID | 内容 | 理由 | 追跡 |
|---|---|---|---|
| R1 | Trace・Journalへの確率・latencyの永続化（D3） | `ActionDecision`の変更を避けるため | 記録の設計をOpen Issue化（PR時に番号を記入） |
| R2 | 設定ファイルやCLIでのProvider選択 | 本Issueは注入だけです | #441と合わせて追跡 |
| R3 | Provider Registry（#441）への登録 | 未実装 | #441 |
| R4 | Realtime Router（#161）・Background経路（#162） | 別責務 | #161・#162 |
| R5 | Inference API v2（#447・#522）の`DecisionResult` | 未実装。本契約型を正本とします | #447・#522 |
| R6 | 実LLM・実Decision Modelの接続 | 本Issueは固定Fakeのみ | #417の後続子Issue |
| R7 | p50/p95の合否閾値（D4） | 実測の蓄積が必要 | 検証記録（`docs/verification/`） |

## 未決事項（Decision-Gaps の詳細）

- D1: 空の`reason`。#525の決定どおりVerifierで`CAUTION`とし拒否しません（推奨）。拒否にする場合は#526で別途決めます。
- D2: 期限超過と無効化の理由code。`decision_withheld.py`の既存の理由code一覧に合う語があればそれを使い、なければ新しいcodeを追加する案を実装前に原文で確認します。
- D3: 確率・latencyの保存先。推奨は、Adapterが`last_result`を保持し、Engineの呼出し元が記録器へ渡す案です。`EventJournal`へ直接書く案は、既存のイベント種別を確認してから決めます。
- D4: p50/p95の閾値。閾値は置かず、記録のみとします。
- D5: Fakeの配置。参照Adapterは`src/`、固定値のFakeは`tests/`に置きます。

## 手順（実装時の順番）

1. `doc/design/`の本書と#525の設計書を読み、残件と決定を確認します。
2. `tests/test_decision_provider_adapter.py`に、上の受入条件ごとの試験を先に書きます（失敗することを確認）。
3. `decision_provider_adapter.py`を書き、試験を通します。
4. 性能の記録スクリプトを実行し、結果を検証記録に残します。
5. 整形、関連試験、既存試験を実行し、終了コードを記録します。
6. 本書の残件とIssue番号を更新し、`doc/versions.md`へ1項を書きます。
7. ローカルでコミットします（pushとPRは依存PRのマージ後）。
