# Issue #526 Fake Decision Model AdapterのGamePlayerEngine・Verifierへの実配線

Spec-Status: IMPLEMENTED（固定値のFakeによる接続を実装しました。実モデル・Registry・Routerは残件です）。
Depends-On: #525（Typed Decision Provider契約。PR #1149でマージ済み）。関連する前提は、#417（親: Decision Provider契約）、#43（Decision Verifier。実装済み）、#174（Provider API v1。実装済み）。
Decision-Gaps: D1〜D5は推奨案で決定しました（「決定事項」の節）。
Last-Checked: 2026-12-26
Parent: #417。関連: #525（契約）、#447・#522（Inference API v2。未実装）。さらに、#441（Provider Registry。未実装）、#161（Realtime Router。未実装）、#162（Background経路。未実装）。

## 要約

- 目的: 非LLMのFake Decision ModelをDecision Providerとして既存の`GamePlayerEngine`に差し込み、Verifierと安全境界を通った場合だけ実行されることを示します。
- 結論1: `engine.py`と`pipeline.py`は変更しません。
  Adapterは既存の`choose_context`の形を持ちます。`GamePlayerEngine`の`provider`引数へ渡すだけで接続できます。
- 結論2: Adapterは`CandidateDecisionRequest`を作り、`CandidateDecisionResult`を#525の`to_action_decision()`で`ActionDecision`へ変換します。Verifierを通すまで実行されません。
- 結論3: 期限・無効化・候補外の応答は、Adapter内で`DecisionWithheld`または`DecisionContractError`にし、実行しません。
- 結論4: #441のRegistry・#161のRouter・#162のBackgroundは実装しません。残件として既存Open Issueに紐づけます。

## 賢者ミスクへの寄与

基盤の変更です。「結果から学ぶ」「操作を自分で見つける」の前提になる、判断元の差し替え口を用意します。LLMを使わない判断モデルも、同じ許可候補とVerifierの境界の中で試せます。ゲームの目的や攻略手順は与えません。実ゲームでの効果は未確認です。

## 利用者の操作

利用者の操作は増えません。既定の動作（`RuleProvider`）は変わりません。Providerを差し替えるには、構成側が`GamePlayerEngine(game_directory, provider=<Adapter>)`を渡します。設定ファイルやCLIによる選択は本Issueの対象外です（残件R2）。

## 現状調査

| 対象 | 場所 | 現状 | 本Issueでの扱い |
|---|---|---|---|
| `GamePlayerEngine.__init__` | `src/ai_game_player/engine.py:62` | `provider`引数を受け、省略時は`RuleProvider()`（同:75） | 変更しません。Adapterを`provider`へ渡します |
| `GamePlayerEngine.step` | `engine.py:129` | 文脈を作り、`provider`を呼び、Verifierを通し、`normalize_decision`で確定します | 変更しません |
| Provider呼出し分岐 | `engine.py:183`（`choose_context`）・`engine.py:185`（`choose`） | `_uses_context_api()`（`engine.py:429`）の判定で分岐します | Adapterは`choose_context`だけを持ちます。`_uses_context_api()`は`choose_context`を持つProviderをContext APIで呼びます |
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

1. `src/ai_game_player/decision_provider_adapter.py`（新規）: Fake Decision Modelの参照Adapter。
   `choose_context`を持ち、`CandidateDecisionRequest`の作成、Providerの呼出し、期限の管理、`to_action_decision()`で変換します。
2. `tests/test_decision_provider_adapter.py`（新規）: 下の受入条件に対応する試験。
3. 固定値を返すFake（`tests/test_decision_provider_adapter.py`内。D5）。
4. 性能測定の記録（p50/p95）。測定は試験ではなく、`tools/benchmark_decision_provider_adapter.py`で行い、結果を[検証記録](../verification/issue-526-adapter-cost.md)に残します（閾値は置きません。D4）。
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
| `clock` | 秒を返す単調時計 | 応答時間の測定 | 試験では手動で進める時計に差し替えます |
| `recorder` | 結果を受け取る関数（省略可） | 確率・latencyの記録先 | `journal_result_recorder(journal)`でSession Journalへ書けます |

### 入力（`choose_context`）

- `context: DecisionContext`（Engineが作成）
- `personality: str`（未使用。受け取って無視します）

### 出力

- 戻り値: `ActionDecision`（`to_action_decision()`の結果。Engineの`raw_decision`として渡されます）。
- 副作用: 検査を通った結果を`recorder`へ渡し、`last_result`に保持します（D3）。`last_result`が`None`になるのは、Adapter内で保留または契約違反になった時だけです。`latency_ms`は、Providerの申告値と観測値の大きい方です。

### エラー

| 条件 | 送出 | Engineでの扱い |
|---|---|---|
| `enabled=False` | `DecisionWithheld`（`decision_provider_disabled`） | 実行せず、非操作結果をtraceへ残す |
| 許可候補が0件 | `DecisionWithheld`（`decision_provider_no_allowed_action`）。Providerは呼ばない | 同上 |
| 期限超過（`latency_ms > deadline_ms`） | `DecisionWithheld`（`decision_provider_deadline_exceeded`） | 同上 |
| Providerの例外（`Exception`） | `DecisionWithheld`（`decision_provider_failed`） | 同上 |
| `DecisionWithheld`・`ExecutionCancelled` | そのまま通す | 停止を保留へ変えない |
| 契約違反（候補外ID・古いsnapshot・turn不一致・確率の不正） | `DecisionContractError`（`ValueError`の派生） | 実行しない。traceには拒否記録が残らない |
| Verifierの`REJECT` | `ValueError` | 実行せず、拒否記録をtraceへ残す |

### 上限

- 候補数: `MAX_CANDIDATES`（256）。
- `reason`: `MAX_TEXT_LENGTH`（200）。
- 期限: 1〜60000 ms。
- 期限を超えた結果は採用しません。呼出しは同期で、戻った後に時間を判定して破棄します。戻らないProviderは中断できません。実Providerの接続では、Provider側のtimeoutが必要です（R6）。

## 処理の流れ

1. Engineが`choose_context(context, personality)`を呼びます。
2. Adapterが`enabled`を確認します。`False`なら`DecisionWithheld`を送出します。
3. `CandidateDecisionRequest.from_decision_context()`で要求を作ります。
   判断の種類は`CANDIDATE_CHOICE`、期限は`deadline_ms`です。
   `turn_id`は`context.snapshot_id`、`request_id`は`req-`を前置した値です。
4. Providerを同期で呼び、時計で応答時間を測ります。期限を超えたら`DecisionWithheld`を送出します。
5. Providerの結果を`validate_result()`で検査します（候補外ID、snapshot・turn・request_idの一致、確率の範囲）。
6. `to_action_decision()`で`ActionDecision`にし、結果を`recorder`へ渡して`last_result`に保持します。
7. Engineが既存の`DecisionVerifier.verify()`（`engine.py:212`）を通します。ここで候補外や安全規則違反が拒否されれば実行されません。

## 受入条件と試験

| 受入条件（#526） | 試験 | 確認の仕方 |
|---|---|---|
| 非LLM Providerを標準Coreに接続し動作可能 | `GamePlayerEngine(provider=Adapter(Fake))`で`step()`を呼び、許可候補のうち固定値の候補が選ばれる。LLMのモデルを起動しない | 試験の終了コード0。`ActionDecision.provider`が`Fake`のIDになる |
| Provider切替時もVerifierとSafety hard ruleを維持 | 危険な候補を返すFakeは、要求の許可一覧に無いためAdapterで拒否される | `DecisionContractError`（`action_not_allowed`）。traceには残らない |
| 同上（Verifier側） | 判断文脈の許可一覧へ危険な候補を混ぜても、Verifierが評価器の許可で拒否する | `ValueError`と、traceの`REJECT`記録 |
| #161/#162連携の未完成部分を既存Open Issueで追跡する | 本文書の残件表と、各Issue番号の実在確認 | `gh issue view`で#161・#162・#441が開いていること（PR時に確認） |
| 元Issue #417 と実装差分のMethod Fidelity MatrixをPRに残す | PR作成時の作業（本設計書は表の枠だけを定義します） | PR本文に表がある |
| 未実施・代替手法は理由とOpen Issueをリンクする | 残件表（R1〜R4）の各行にIssueまたは理由を付ける | 文書検査（Check-Docs） |

補助試験は次のとおりです（Issue本文のTest/Performance/Quality）。

- 候補外の選択を拒否: Fakeが候補外の`selected_action_id`を返すと`DecisionContractError`になり、Engineは実行しない。
- network OFF: 試験中にソケット生成を禁止する（`socket.socket`を差し替えて例外にする）。Adapterが外部通信しないことを確認する。
- disabled: `enabled=False`で`DecisionWithheld`になり、Providerが呼ばれない（呼び出し回数0）。
- timeout: Fakeが手動の時計を`deadline_ms`より進め、`DecisionWithheld`になることを確認する。実時間の待ちはありません。
- p50/p95: 記録用スクリプトで、固定Fakeの判断を同じ回数（N=1000）繰り返し、p50/p95をms単位で記録します。CIの合否閾値は置きません（D4）。

## 代替案と不採用理由

| 案 | 内容 | 採否 | 理由 |
|---|---|---|---|
| A（採用） | Adapterを新規モジュールにし、Engineの既存`provider`引数へ渡す | 採用 | `engine.py`・`pipeline.py`を変えずに済み、#525の「変更禁止」と両立します |
| B | `engine.py`に専用の分岐を追加する | 不採用 | Engineの変更範囲が広がり、既存の拒否・世代管理の試験が増えます |
| C | `pipeline.py`で配線する | 不採用 | `pipeline.py`は#525で変更禁止とされています。また試験の単位が大きくなります |
| D | `ActionDecision`へ確率・latencyの欄を足す | 不採用 | `ActionDecision`の既存利用11ファイルに影響します（#525の決定） |
| E | 期限を`threading.Timer`で強制停止する | 不採用 | Pythonのスレッドは強制停止できず、呼出しごとのスレッドは残り続けます。同期で呼び、超過した結果を破棄します |
| F | Registry（#441）に登録する | 不採用（残件） | Registryが未実装です。本Issueは`provider`引数の注入で足ります |

## テスト方針

- 試験ファイル: `tests/test_decision_provider_adapter.py`。既存の`tests/test_decision_provider_contract.py`と同じ書式にします。
- 実観測の代わりに、既存の試験が使う観測の作り方（`tests/`の共通部品）を流用します。新しいフィクスチャを増やす場合は理由を書きます。
- 完了前に、関連試験・既存の`test_decision_provider_contract.py`・`test_provider_decision.py`を実行し、終了コードを記録します。
- 整形: 変更したファイルだけに既存のformatterを実行します（実装時に`E:/projects/FORMATTER_OPERATIONS.md`を確認）。
- 本文書の検査: `pwsh E:/projects/templates/design-docs/Check-Docs.ps1 -Path doc/design/issue-526-provider-wiring.md`。

## 制約

- 固定Fakeは決定的で、外部通信をしません。
- 期限は`deadline_ms`で与え、Engineの既存の処理時間を変えません。
- Providerの結果を実行へ直接使いません。必ずVerifierを通します。
- 参照Adapterは実モデルを読み込みません。

## 範囲外・残件

| ID | 内容 | 理由 | 追跡 |
|---|---|---|---|
| R1 | 確率・latencyを判断traceの項目へ統合すること（Journalへは`journal_result_recorder`で記録できます）。候補は、Engineが読む`last_planning_audit`の経路です | `ActionDecision`とEngineの変更を避けるため | #417 |
| R2 | 設定ファイルやCLIでのProvider選択 | 本Issueは注入だけです | #441と合わせて追跡 |
| R3 | Provider Registry（#441）への登録 | 未実装 | #441 |
| R4 | Realtime Router（#161）・Background経路（#162） | 別責務 | #161・#162 |
| R5 | Inference API v2（#447・#522）の`DecisionResult` | 未実装。本契約型を正本とします | #447・#522 |
| R6 | 実LLM・実Decision Modelの接続 | 本Issueは固定Fakeのみ | #417の後続子Issue |
| R7 | p50/p95の合否閾値（D4） | 実測の蓄積が必要 | [検証記録](../verification/issue-526-adapter-cost.md) |

## 決定事項

- D1: 空の`reason`は拒否しません。扱いはVerifierに任せます。`reason`が無い応答でも`step()`が成功することを試験で固定しました。
- D2: 保留は`DecisionWithheld`（`PlanningOutcome.ABSTAIN`）です。理由codeは、既存codeと同じsnake_caseで、`decision_provider_`を前置しました。
- D3: `ActionDecision`は変えません。結果全体をAdapter外の記録器（`recorder`）へ渡します。#526の「Trace/Journalへ伝達」は、`journal_result_recorder`による`decision.provider_result`イベントで満たします。構成側がrecorderを渡さない場合は記録しません。
  - イベントは、契約検査を通ったProviderの出力です。Verifierより前に、`commit_guard`の外で記録します。
  - そのため、VerifierがREJECTした応答や停止で取り消された判断も残ります。traceとは`snapshot_id`で照合します。
  - `decision.provider_result`は新しい種別です。`src/`と`schemas/`に同名の利用はなく、種別の登録先もありません。
- D4: p50/p95の閾値は置かず、記録のみとします。
- D5: 参照Adapterは`src/`、固定値のFakeは試験と計測スクリプトに置きます。

## 実装の順番

1. 受入条件ごとの試験を`tests/test_decision_provider_adapter.py`に置きます。
2. `decision_provider_adapter.py`を実装します。
3. 性能を記録し、検証記録を残します。
4. 整形と検査の後に、コミット、pushをして、PRを出します。
