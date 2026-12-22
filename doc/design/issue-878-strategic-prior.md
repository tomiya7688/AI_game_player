Spec-Status: READY
Depends-On: #877（state class・意味カテゴリ・Trigger。マージ済み）、#882（`EphemeralEvidence`の型。設計は未マージ）。参照: #879（呼出し制御。未実装）と#443。
Decision-Gaps: なし。重みとTTLは仮値で、#881で確定します。
Last-Checked: 2026-12-23
Parent: #864、#866（D5）。

# Issue #878 StrategicPrior型・PriorCompiler・ミクロ層への反映点

## 要約

- 目的: マクロ判断の応答を、LLMを使わずに検証し、短命で助言だけの`StrategicPrior`にします。
- 結論1: `PriorCompiler`は、固定schemaに合う応答だけからpriorを作ります。合わない応答は、理由コードを返して捨てます。
- 結論2: ミクロ層への出口は、関数`active_evidence`の1つです。失効・世代違い・state class違いでは`None`を返します。
- 結論3: Knowledge Feature Adapterでの合成は、#882が実装します。本Issueは、その入力の型と作り方を定めます。
- 状態: 今回のスライスを実装済み（最終確認日 2026-12-23）。`strategic_prior.py`と`prior_compiler.py`は主経路に未接続です。接続は#882と#879が行います。
- 関連: [MacroTriggerの親設計](issue-864-macro-trigger.md)、[統合設計](issue-866-decision-architecture.md)、[state classとTrigger](issue-877-macro-trigger.md)、[呼出し制御](issue-879-macro-provider-contract.md)、[判断機の出力schema](issue-443-claude-cli-judge.md)。
- 関連（未マージ）: #882の設計書`doc/design/issue-882-prior-adapter.md`。ブランチ`claude/issue-882-prior-adapter-design`の`12cc2f16875f4b1973f724e510ffd949596f7748`を読みました。

## 利用者の操作

利用者の操作はありません。画面の動きも変わりません。

## 現状調査

`origin/main`の`b6321f2`を読んで確かめました。パスは`src/ai_game_player/`からの相対です。

| 項目 | 根拠 | 本設計への影響 |
|---|---|---|
| priorの型 | `StrategicPrior`、`PriorCompiler`、`EphemeralEvidence`はありません | 新しく作ります |
| 結び付けの元 | `macro_trigger.py` 77行の`MacroTrigger` | `state_class`、`episode_generation`、`goal_ref`、`turn_id`、`now_ms`を持ちます |
| 確定した場面 | `macro_trigger.py` 138行の`confirmed_state_class` | priorの照合に使う値です（#877） |
| 意味カテゴリ | `candidate_category.py` 18行の`SemanticCategory` | 閉じた9値です。`unknown`はpriorに使いません |
| 応答の形 | `claude_cli_registration.py` 34〜43行の`CLAUDE_JUDGE_SCHEMA` | 4項目が必須で、追加の項目は不可です。禁止の項目はありません |
| 投影の入口 | `knowledge_feature_adapter.py` 74行（`apply`）、87行（`project`） | 一時evidenceの入力は、まだありません |

## 成果物

| ファイル | 内容 |
|---|---|
| `src/ai_game_player/strategic_prior.py` | `MacroBinding`、`StrategicPrior`、`EphemeralEvidence`、`active_evidence`、仮値の定数 |
| `src/ai_game_player/prior_compiler.py` | `PriorCompiler`と理由コード |
| `tests/test_strategic_prior.py`、`tests/test_prior_compiler.py` | 受入条件の試験 |

どのモジュールも、Action、候補、`allowed_action_ids`、Safetyを変更しません。LLM、ネットワーク、ファイルを使いません。

## 構成と処理の流れ

```mermaid
flowchart LR
    trigger[MacroTrigger #877] --> request[要求時の結び付け]
    response[応答のresult #879] --> compiler[PriorCompiler]
    request --> compiler
    compiler -->|合格| prior[StrategicPrior]
    compiler -->|不合格| code[理由コード: priorなし]
    prior --> gate[active_evidence]
    now[現在のMacroBinding] --> gate
    gate -->|一致かつ期限内| evidence[EphemeralEvidence]
    gate -->|それ以外| none[None]
    evidence --> adapter[KnowledgeFeatureAdapter #882]
    adapter --> micro[Baseline soft prior]
    micro --> safety[Verifier・Safety・Executor]
```

## 入出力

### 型

すべて変更不能な値です。生成時に上限を検査し、違反は`ValueError`にします。上限は#882と同じです。
「小文字の識別子」は、既存の`knowledge_scope.py`の`IDENTIFIER_PATTERN`（`^[a-z0-9][a-z0-9_.:-]{0,127}$`）を使います。新しい規則は作りません。

`MacroBinding`は、現在または要求時点の結び付けです。

| フィールド | 型 | 上限・規則 |
|---|---|---|
| `state_class` | str | 1〜64文字 |
| `episode_generation` | int | 0以上。boolは不可 |
| `goal_ref` | str | 0〜128文字。不透明な参照です |
| `turn_id` | `str \| None` | 小文字の識別子、128文字まで |

`StrategicPrior`と、`EphemeralEvidence`への写し方です。

| `StrategicPrior` | 型と上限 | `EphemeralEvidence`への写し方 |
|---|---|---|
| `prior_id` | `macro.`と32桁の16進 | そのまま |
| `request_id` | 小文字の識別子、128文字まで | そのまま |
| `binding` | `MacroBinding` | 4項目を展開します |
| `expires_at_ms` | int。単調時計 | そのまま |
| `preferred_categories` | `tuple[SemanticCategory, ...]`、8件まで | `category_weights`の正の値 |
| `avoid_categories` | 同上 | `category_weights`の負の値 |
| `forbidden_categories` | `frozenset[SemanticCategory]`、8件まで | `forbidden_categories` |

- `EphemeralEvidence`の型と作成は、この設計の担当です。項目は`strategic_prior.py`の定義が正本です。`provenance`は`macro`固定です。
- `preferred_categories`と`avoid_categories`は重なりを許しません。`unknown`も許しません。このため`category_weights`は8件を超えません。
- `prior_id`は`PriorCompiler`が乱数で採番します。試験では採番関数を差し替えます。
- `reason`の自由文は、どちらの型にも持ちません。
- `preferred`と`avoid`を別の項目で持つのは、#882の`macro_decision`が両方の配列を記録するためです。

### 仮値

| 定数 | 仮値 | 根拠 |
|---|---|---|
| `DEFAULT_PRIOR_TTL_MS` | 120000 | 応答は約23秒、timeoutは60秒です（#443）。届いた後にも有効な時間が残ります |
| `PREFERRED_WEIGHT` | 0.5 | 範囲[-1,1]の中間です。Knowledgeを単独で打ち消しません |
| `AVOID_WEIGHT` | -0.5 | 同上 |

TTLは1〜600000msだけを受け付けます（#882）。禁止の重み-1.0は、#882の合成の規則が与えます。

### PriorCompiler

入力は次のとおりです。

| 引数 | 内容 |
|---|---|
| `request_id` | 現行の要求のID。一致の検査は#879が先に行います |
| `result` | `MacroResponse.result`の値。`status`が`ok`の時だけ呼びます |
| `requested` | 提出時の`MacroBinding` |
| `current` | 受理時の`MacroBinding` |
| `submitted_at_ms`、`now_ms` | 提出時刻と受理時刻（単調時計） |
| `candidate_categories` | 現在の許可候補が持つ意味カテゴリの集合 |
| `terminal` | 終了状態かどうか |

出力は`CompileResult`です。`prior`か`rejection`のどちらか一方だけを持ちます。

応答の形は、`preferred_categories`、`avoid_categories`、`goal_ref`、`reason`の4項目ちょうどです。

| 項目 | 規則 |
|---|---|
| 2つのカテゴリ配列 | 文字列の配列で、各8件まで。1件は64文字まで |
| `goal_ref` | 128文字までの文字列。`requested.goal_ref`と完全一致します |
| `reason` | 500文字までの文字列。検査の後に捨てます |

### 理由コード

閉じた列挙です。上から順に検査し、最初に当たった1つを返します。`adoption`は#882の記録の値です。

| 理由コード | 条件 | `adoption` |
|---|---|---|
| `terminal` | 終了状態 | `rejected_binding` |
| `episode_mismatch` | 世代が違います | `rejected_binding` |
| `state_class_mismatch` | state classが違います | `rejected_binding` |
| `goal_changed` | 現在の`goal_ref`が提出時と違います | `rejected_binding` |
| `turn_mismatch` | 手番IDが違います | `rejected_binding` |
| `expired` | `now_ms >= submitted_at_ms + TTL` | `rejected_expired` |
| `invalid_schema` | objectではない、項目の過不足、型の違い、文字数の超過 | `rejected_invalid` |
| `too_many_categories` | 配列が9件以上です | `rejected_invalid` |
| `contradiction` | 同じ文字列が2つの配列にあります | `rejected_invalid` |
| `empty_prior` | 2つの配列がどちらも空です | `rejected_invalid` |
| `goal_mismatch` | 応答の`goal_ref`が要求と違います | `rejected_invalid` |
| `no_applicable_category` | 候補のカテゴリに当たるものがありません | `rejected_invalid` |

- 合格は`adopted`です。
- `status`が`failed`か`cancelled`の呼出しは、`PriorCompiler`を呼びません。`adoption`は`not_applicable`、`error_code`は#879の固定codeです。
- 理由コードは応答の本文を含みません。件数だけを数えます。

呼び出し側（#879）は、不合格を次の2通りに分けて扱います。どちらもミクロ層はBaselineで続けます。

| `adoption` | #879での扱い | 根拠 |
|---|---|---|
| `rejected_invalid` | 失敗として消費します。同じ消費キーでは再呼出ししません | #879の手順6、#864のスキーマ違反の行 |
| `rejected_binding`・`rejected_expired` | 破棄として記録し、連続破棄の数に入れます。追従の呼出しは最大1回です | #879の手順5・8、#864の結果の破棄 |

## 手順

### 作成

1. 理由コードの表の順に、結び付けとTTLを検査します。
2. 応答の形を検査します。1つでも違反があれば、応答全体を捨てます。部分的なpriorは作りません。
3. 重複する要素を1つにまとめます。
4. 候補に無いカテゴリ、列挙に無い文字列、`unknown`を捨てます（#443の「候補外は捨てる」）。
5. 残りが0件なら`no_applicable_category`とします。
6. `expires_at_ms = submitted_at_ms + TTL`で`StrategicPrior`を作ります。

TTLは提出時から数えます。#879の手順5は、受理時点でTTLが切れていないことを求めるためです。応答が遅いほど、有効な時間は短くなります。

### 反映

`active_evidence(prior, current, now_ms, terminal)`は、次をすべて満たす時だけ`EphemeralEvidence`を返します。

1. `prior`が`None`ではありません。
2. 終了状態ではありません。
3. `current`が`None`ではなく、`prior.binding`と4項目すべてが一致します。
4. `now_ms < prior.expires_at_ms`です。

- `confirmed_state_class`が空の時（未確定）は、呼び出し側は`current`を`None`にします。
- `current.state_class`には`confirmed_state_class`を入れます（#877）。場面の変化は、連続2観測で確定します。確定前の1観測では、priorは有効のままです。
- 呼び出し側は、`MacroTriggerMonitor.observe`の後に`current`を作ります。
- `None`の場合、ミクロ層はKnowledgeとBaselineだけで判断します。
- 有効なpriorがある時に次の応答が不合格でも、有効なpriorは期限まで残ります。

### Safety

- priorは候補の重みだけです。Action ID、座標、操作の種類を持てません。
- 禁止フラグも軟らかい証拠です。候補の削除や`allowed_action_ids`の変更はしません。
- Verifier、Safety、Executorは、投影の後で現行どおりに動きます。priorはこれらを緩めません。
- 許可候補がすべて禁止になるpriorは、#882の合成の規則が破棄します。

### 禁止フラグの出所

`CLAUDE_JUDGE_SCHEMA`には禁止の項目がありません。v1の`PriorCompiler`が作る`forbidden_categories`は常に空です。
`avoid_categories`を禁止へ格上げしません。型と写し方は用意し、schemaに項目を足す時に使います。

## 代替案と不採用理由

| 代替案 | 不採用の理由 |
|---|---|
| `avoid`を禁止として扱う | 応答は「避ける」としか言っていません。助言が強制に近づきます |
| 不正な項目だけを捨て、残りでpriorを作る | 壊れた応答の一部を信用することになります |
| 応答の`goal_ref`で別のGoalへ切り替える | Goalの正本が未定義です。priorはGoalを変えません（#864） |
| TTLを応答の到着時刻から数える | 古い画面への応答ほど長く残ります |
| 型を#882の実装で作る | #878の受入（失効・世代違いを反映しない）を確かめる場所がありません |
| Adapterの拡張も本Issueで実装する | #882の実装範囲と重複します。二重の反映点ができるおそれがあります |

## テスト

偽の時計と合成データだけを使います。

### 受入1: 失効・世代違い・state class違いのpriorが反映されない

1. 結び付けが一致し期限内なら、`active_evidence`が写し方の表のとおりの値を返す。
2. `episode_generation`、`state_class`、`goal_ref`、`turn_id`を1つずつ変えると`None`になる。
3. `now_ms`が`expires_at_ms - 1`なら返し、`expires_at_ms`以上なら`None`になる。
4. 終了状態と`current`が`None`の場合は`None`になる。

### 受入2: 不正出力は破棄され、Baselineへ降格する

1. 理由コードの表の各行で、`prior`が`None`で、そのコードが返る。
2. 非object、`None`、項目の不足と追加、文字列でない要素、boolの混入で、例外が出ない。
3. 不合格の結果を`active_evidence`へ渡すと`None`になる。
4. 合格の場合も、`reason`の目印の文字列が`prior`と`EphemeralEvidence`に現れない。

### 受入3: priorが無くてもミクロ層が動く

1. `active_evidence(None, ...)`は`None`を返す。
2. priorを持たない実Pipelineの選択が、現行の試験と一致する（既存の試験を全件通す）。
3. 2つの新モジュールが、engine、provider、executor、safetyをimportしない。

投影での合成と二重反映の試験は、#882の試験1〜7が担います。本書では繰り返しません。

## 今回のスライスと残件

今回は、成果物の表の2モジュールと試験を実装します。主経路には接続しません。

| 残件 | 担当 |
|---|---|
| Adapter・投影・Baselineの拡張と、`engine.step`で反映されることの確認 | #882 |
| `PriorHolder`、Sessionへの接続、`macro_decision`の記録 | #882（#879の後） |
| 呼出し制御と`request_id`の検査 | #879 |
| 禁止の項目を持つ応答schema | 別Issue（#443の出力schemaの版を上げる時） |
| 重みとTTLの実測 | #881 |

Issue #878の本文は、`PriorCompiler`と型付きの`EphemeralEvidence`を同じ内容に挙げています。このため型は本Issueで定義します。

次の2点を#882へ引き継ぎます。

- `EphemeralEvidence`と`MacroBinding`は、`strategic_prior.py`の型を使います。
- `MacroBinding.state_class`は、`classify`の生の値ではなく`confirmed_state_class`です。

## 賢者ミスクへの寄与

- 人間は、大きな方針を決めても、場面が変われば古い方針を捨てます。本設計は、場面・目標・手番が変わるか時間が経つと、方針を使いません。
- 考える役が壊れた答えを返しても、手元の判断は止まらず続きます。
- 方針は助言だけなので、安全の確認は方針より常に優先されます。
