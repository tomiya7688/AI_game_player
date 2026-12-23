Spec-Status: PARTIAL（Adapterへのpriorの合成、`PriorHolder`、Sessionの配線は実装済みです。記録と帰属は未実装です）。
Depends-On: #877（state class・意味カテゴリ・Trigger。PR #1070）、#878（`StrategicPrior`等。PR #1082）。どちらもマージ済みです。参照: #875・#879（未実装）。
Decision-Gaps: (1) 重みとTTLの数値は#881で決めます。(2) Goal IDの正本は未定義です。(3) 保存期間は#225・#18で決めます。
(4) #875の失効規則の文言を本書へ合わせる必要があります。(5) verified効果を渡す本番の呼出し元がありません。
(6) priorと`MacroBinding`を供給する本番の処理がありません。
Last-Checked: 2026-12-23
Parent: #866（子C、D5）。関連: #531、#419、#878。

# Issue #882 PriorとKnowledge Feature Adapterの統合、macro_decisionの型

## 要約

- 目的: マクロ判断のpriorを、Knowledgeと同じ投影経路で1回だけ判断へ反映します。判断と結果を`macro_decision`として記録します。
- 結論1: `KnowledgeFeatureAdapter`に、#878が定義する一時evidence（`strategic_prior.EphemeralEvidence`）の入力を足します。別の注入経路は作りません。
- 結論2: priorの重みは、直列化されない部分に持ちます。Trace・モデル要求・記録には重みを書きません。
- 結論3: `macro_decision`は、専用のJSONLへExperience eventの形で追記します。自由文の項目はありません。
- 結論4: 学習への帰属は、`knowledge.action_outcome`の任意項目`macro_prior_id`で行います。
- 実装: 合成と配線は`src`にあります。`macro_decision`と帰属は未実装です（「実装の状況」を参照）。
- 関連: [#866の判断構造](issue-866-decision-architecture.md)、[#864のTrigger](issue-864-macro-trigger.md)、[#879の呼出し制御](issue-879-macro-provider-contract.md)、[Adapterの構成](../architecture/knowledge_feature_adapter.md)

## 利用者の操作

利用者の操作はありません。

## 現状調査

設計時点の`origin/main`（commit `6cad2f6`）を読んで確かめました。行番号は実装前のものです。パスは`src/ai_game_player/`からの相対です。

| 項目 | 根拠（ファイルと行） | 本設計への影響 |
|---|---|---|
| Adapterの入力 | `knowledge_feature_adapter.py` 43・87行（`__init__`・`project`） | 入力はSnapshotとscopeの2つです。一時evidenceの入力はありません |
| Knowledge欠落時 | 同 87行以降の`project` | scopeやSnapshotが無いと、すぐ空の投影を返します。priorは別に評価する必要があります |
| 投影の型 | `knowledge_projection.py` 18行以降（`KnowledgeProjection`） | `to_dict`と`to_model_dict`が投影の全項目の出口です |
| 判断記録 | `decision_context.py` 566行、`engine.py` 191〜205行 | 保存するのは`ActionDecision`と非操作の種別です。候補ごとのスコアは保存しません |
| 選択理由 | `baseline_provider.py`の`choose_context` | `reason`の文字列に、選択候補のscoreとmarginが入ります |
| Trace保存 | `decision_context.py` 576・663・684行 | `include_knowledge=True`で投影全体を保存します |
| Baselineの採用条件 | `baseline_provider.py` 361〜404行 | `status`が`applied`でない投影と、[-1,1]外のpriorは全体を捨てます |
| 版の必須 | 同 385行 | 版が空でない文字列でないと、priorを使いません |
| Rule判断 | `provider.py` 84〜93行 | `status`と`priors`を見て、Baselineで再計算します |
| Adapterの構築 | `light_adaptation.py` 160行、`light_session.py` 67行 | 学習ありのSessionは`engine.knowledge_adapter`を差し替えます |
| 投影の適用 | `engine.py` 168〜169行 | 1 stepに1回だけ`apply`します |
| 効果eventの項目 | `knowledge_update_sample.py` 29・45行（必須・任意の項目集合） | 宣言外の項目があると`ValueError`になります |
| Builderの入力 | `knowledge_builder.py` 115〜120行 | `knowledge.action_outcome`以外は数えずに無視します |
| 学習queue | `light_adaptation.py` 217〜244行 | 他の型は`invalid_delta`です。payloadは24項目、eventは4096バイトまでです |
| 効果eventの生成 | `light_execution_projection.py` 105〜158行 | 学習が有効な時だけ生成します。証拠が無ければ`unknown`・`verified: false`です |
| verified効果の供給 | `runtime/session_composition.py` 627〜643行 | 引数で受け取れます。`src`内で値を渡す呼出し元は見つかりません（rgで確認） |
| Experience event | `experience.py` 101〜127行 | `event_type`は小文字の識別子、payloadはJSON objectです |

設計時点には`StrategicPrior`、`PriorCompiler`、`EphemeralEvidence`がありませんでした。
これらは#878で`src/ai_game_player/strategic_prior.py`と`prior_compiler.py`に入りました。
`MacroProvider`と`macro_decision`は、まだありません。
マージ済みの#877（PR #1070）に、`SemanticCategory`（`candidate_category.py`）と`StateClassifier`（`state_class.py`）があります。
`TriggerReason`と`MacroTriggerMonitor`は`macro_trigger.py`にあります。
`StateClassifier`のclass名（`state-000001`の形）は、instanceごと・実行中だけ有効です。
[#875の設計](https://github.com/tomiya7688/AI_game_player/issues/875)は、未マージのブランチにあります。
本書は、そこで#882へ委ねられた3点（項目と型、redact対象、`goal_ref`）を決めます。

## 構成と処理の流れ

```mermaid
flowchart LR
    compiler[PriorCompiler #878] --> holder[PriorHolder: 有効なprior 1件]
    holder --> recorder[MacroDecisionRecorder]
    recorder --> log[(macro_decision.jsonl)]
    snapshot[Knowledge Snapshot] --> adapter[KnowledgeFeatureAdapter]
    holder --> adapter
    adapter --> projection[KnowledgeProjection: 1 step固定]
    projection --> baseline[Baseline soft prior]
    baseline --> safety[Verifier・Safety・Executor]
    safety --> outcome[knowledge.action_outcome]
    outcome --> builder[Builder・Gate]
    outcome --> recorder
```

1. `PriorCompiler`（#878）が、検証済みの応答からpriorを作ります。
2. `MacroDecisionRecorder`が`decided`を追記します。追記に失敗したpriorは注入しません。
3. 成功したら`PriorHolder`へ入れます。保持するpriorは最大1件で、新しいpriorが古いpriorを置き換えます。
4. `engine.step`の`apply`で、AdapterがKnowledgeとpriorを別々に評価し、1つの投影へ固定します。
5. 判断は、合成した値を1回だけ使います。
6. 実操作の後、priorが有効だった操作に`prior_id`を付け、結果を記録します。

## 実装の状況

| 項目 | 状態 | 場所 |
|---|---|---|
| `ephemeral_source`・`binding_source`と合成 | 実装済み | `knowledge_feature_adapter.py` |
| 直列化しない`effective_priors`と`macro`の項目 | 実装済み | `knowledge_projection.py` |
| Baseline・Rule判断の反映と、理由の抑制 | 実装済み | `baseline_provider.py`、`provider.py` |
| `PriorHolder` | 実装済み | `prior_holder.py` |
| Sessionの配線と終局の通知 | 実装済み | `light_adaptation.py`、`light_session.py`、`runtime/session_composition.py` |
| `macro_decision`のRecorderと`closed`・件数 | 未実装 | - |
| `macro_prior_id`の帰属 | 未実装 | - |
| 本番の`MacroBinding`とpriorの供給元 | 未実装（#879の後） | - |
| LEARN開始での破棄 | 未実装（本番のSessionはLEARNへ遷移しません） | - |
| 利用者の停止での破棄 | 実装済み（Sessionの終了時に破棄します） | `light_session.py` |

`SessionRuntimeConfiguration`の`prior_holder`と`binding_source`は、省略すると現行と同じ動作です。
受入条件の試験1〜7に当たる試験は、`tests/test_prior_adapter.py`にあります。試験8〜16は未実装です。

実装で決めた点は次のとおりです。

- `ephemeral_source`の戻り値だけでは、理由を区別できません。`PriorHolder`は`last_miss`（理由と`prior_id`）と`discard`を公開し、Adapterはあれば使います。
- 場面が未確定の時と終局の時は、priorを破棄しません。結び付けの不一致と期限切れは破棄します。
- 合成を省いた候補数は、投影の`truncated.macro_priors`に記録します。
- 禁止した候補の寄与は、静的な重み×`-1.0`です。Knowledgeのweight hintで打ち消しません。

## 型と上限

### EphemeralEvidence（一時evidence）の利用

型と作成は#878の担当です。正は`src/ai_game_player/strategic_prior.py`の`EphemeralEvidence`と`active_evidence(prior, current, now_ms, terminal)`です。
設計書は`doc/design/issue-878-strategic-prior.md`です。
本書の#882は、その型を受け取ってAdapterで合成する側です。型の定義と作成の規則は、ここには書き直しません。

- 永続の`KnowledgeSnapshot`のschemaには入れません。変更不能な値です。
- 使うフィールドは次のとおりです。
  `prior_id`、`provenance`（`macro`固定）、`category_weights`（カテゴリと重みの組。重みは[-1,1]）、
  `forbidden_categories`、`state_class`、`episode_generation`、`goal_ref`（メモリ上だけに置きます）、`turn_id`、`expires_at_ms`。
- `category_weights`の正の重みは`preferred_categories`、負の重みは`avoid_categories`から#878が作ります。
  #882はその値を使います。
- `reason`の自由文は、この型に入りません。

### Adapterの入力

`KnowledgeFeatureAdapter`へ、任意の引数を2つ足します。省略時は現行と同じ動作です。

| 引数 | 型 | 内容 |
|---|---|---|
| `ephemeral_source` | `Callable[[MacroBinding \| None], EphemeralEvidence \| None]` | 現在の結び付けに有効なpriorを返します |
| `binding_source` | `Callable[[ScreenObservation], MacroBinding \| None]` | 現在の`state_class`・`episode_generation`・`goal_ref`・`turn_id`を返します |

- `MacroBinding`は、上の4項目だけを持つ値です。
- `ephemeral_source`の実体は`PriorHolder`です。#878の`active_evidence(prior, current, now_ms, terminal)`を呼びます。
- `now_ms`は、priorの提出時と同じ単調時計（ミリ秒）を`PriorHolder`へ注入して得ます。
- `terminal`は、観測の終局判定をセッション側が`PriorHolder`へ通知した値です。
- `state_class`は、生の分類値ではなく、#877の`MacroTriggerMonitor`の`confirmed_state_class`を使います。空（未確定）の時は、`current`を`None`にします。場面の変化は連続2観測で確定するため、確定前の1観測ではpriorは有効のままです（#878の規則）。
- priorは、4項目がすべて一致し、TTL内の場合だけ使います。
- priorの評価は、Knowledgeのscopeの照合と別の`try`で行います。片方の失敗で、他方を失いません。
- `LightAdaptationRunner`が作るAdapterにも、同じ2つの引数を渡します。
- Knowledgeを使わない構成では、Snapshot取得が`None`を返すAdapterを1つ作ります。
- Adapterを重ねる構成や、engineへの第2の注入口は作りません。

### 合成の規則

対象は、`allowed_action_ids`にある許可候補だけです。候補の意味カテゴリは、#877の`categorize`で決めます。
`k`はKnowledgeのsoft prior、`m`はpriorのカテゴリの重みです。無い側は0とします。

1. 禁止カテゴリの候補は、`-1.0`とします。Knowledgeの正の値で打ち消しません。
2. それ以外は、`k + m`を[-1,1]へ丸めます。
3. priorの対象は、禁止、重みの絶対値の大きい順、`action_id`順で64件までです。省略数を記録します。
4. 許可候補がすべて禁止になる場合は、そのpriorを破棄します（#864の失敗時の表）。理由は`all_excluded`です。
   `PriorHolder`はこのpriorを捨て、`closed`を`invalidated`で追記し、`rejected_steps`に数えます。
5. 重みが負でも、候補は削除しません。`allowed_action_ids`とSafetyは変えません。

同じ値を2回足さないために、次を守ります。

- priorを読むのはAdapterだけです。Providerや`goal`の文字列から、同じpriorを別に反映しません。
- KnowledgeのBuilderは、`macro_decision`とpriorの重みを入力にしません。

### 投影の持ち方

`KnowledgeProjection`に、直列化しないフィールド`effective_priors`を足します。
直列化される`priors`は、Knowledgeの値だけのままです。

| 出口 | priorの扱い |
|---|---|
| `effective_priors`（メモリ） | 合成後の値です。`BaselineDecisionProvider`と`provider.py`の再計算だけが読みます |
| `to_dict`（Trace） | `macro`に`prior_id`・`status`・`reason`だけを持ちます。重みは書きません |
| `to_model_dict`（モデル） | priorに関する項目を出しません |

- `macro.status`は`applied`か`fallback`です。
  `reason`は次の表のどれかです。
  `applied`では`reason`を持ちません。`reason`があるのは`fallback`の時だけです。
  読込みに失敗した場合は`fallback`と`source_unavailable`です。`fallback`ではmacroの重みを合成しません。
  priorが一度も渡されていないstepは、`macro`の項目自体を出しません。
- 投影の`status`は、Knowledgeの状態のままにします。

| `reason` | 意味 | priorの保持 |
|---|---|---|
| `missing` | 渡されたpriorが、すでに破棄されています | 無し |
| `expired` | TTLが切れました | 破棄します |
| `binding_mismatch` | 結び付けの4項目が一致しません | 破棄します |
| `state_unconfirmed` | 場面が未確定で、結び付けを作れません | 保持します |
| `terminal` | 観測が終局状態です | 保持します |
| `all_excluded` | 許可候補がすべて禁止です | 破棄します |
| `source_unavailable` | 取得元が例外を返しました | 変えません |

- Baselineは、判断IDが一致すれば、`status`に関係なく`effective_priors`を使います。
- `provider.py`のRule判断は、入口の条件を`effective_priors`の有無の判定へ変えます。
- `macro.status`が`applied`のstepでは、`ActionDecision.reason`にscoreとmarginを書きません。規則名だけを残します。
  保存されるスコアから、priorの重みを差し引きで求められないようにするためです。
- priorだけの場合、Knowledgeの版は`None`です。版の必須検査は、Knowledgeの値にだけ適用します。
- priorの重みへ掛ける係数は、静的な`knowledge_prior`の重みです。Knowledgeのweight hintで増減しません。
  このため寄与は、`k`の分と、合成値から`k`を引いた分に分けて計算します。
- 投影は1 step固定です。step中にpriorが置き換わっても、次のstepから反映します。

### macro_decisionの型

`ExperienceEvent`を使います。`event_type`は`macro_decision`、`source`は`macro_decision_recorder`です。
`artifacts`・`model_id`・`model_version`は使いません。payloadは閉じた集合で、`record`ごとに次の項目だけを許します。

共通の項目は、`record`（`decided`・`outcome`・`closed`）と`prior_id`と`schema_version`（1）です。

`decided`の項目です。

| フィールド | 型 | 上限・規則 |
|---|---|---|
| `request_id` | str | 128文字まで |
| `task_kind` | str | `strategic_prior`固定（#866 D7） |
| `status` | str | `ok`・`failed`・`cancelled`（#879） |
| `adoption` | str | `adopted`・`rejected_binding`・`rejected_expired`・`rejected_invalid`・`not_applicable` |
| `error_code` | `str \| None` | #879の固定code、64文字まで |
| `episode_generation` | int | 0以上 |
| `state_class` | str | 64文字まで |
| `turn_id` | `str \| None` | 128文字まで |
| `reasons` | `list[str]` | `TriggerReason`の値、重複なし、8件まで |
| `preferred_categories` | `list[str]` | `SemanticCategory`の値、8件まで |
| `avoid_categories` | `list[str]` | 同上。重みの数値は書きません |
| `expires_at` | `str \| None` | UTCのtimestamp |

`adopted`以外では、2つのカテゴリ配列を空にします。`status`が`ok`以外なら`adoption`は`not_applicable`です。

`outcome`の項目です。priorが有効だった実操作1件につき、1件を追記します。

| フィールド | 型 | 規則 |
|---|---|---|
| `outcome_event_id` | `str \| None` | 対応する`knowledge.action_outcome`のID。学習が無効なら`None`です |
| `action_generation` | int | 実行receiptの世代 |
| `category` | str | 実行した候補の意味カテゴリ |
| `prior_effect` | str | `preferred`・`avoided`・`forbidden`・`neutral` |
| `outcome` | str | `success`・`no_effect`・`failure`・`unknown` |
| `verified` | bool | 信頼済みの効果証拠と一致した時だけ`true` |

`closed`の項目は、`closed_at`と`close_reason`（`expired`・`invalidated`・`superseded`・`shutdown`）と次の3件数です。
`applied_steps`、`rejected_steps`、`dropped_outcomes`で、いずれも0以上の整数です。

### 記録の上限と保存

- 保存先は、Session directoryの`macro_decision.jsonl`です。1行は1 eventです。
- 1行は4096バイトまで、1ファイルは4MiBまでです。超える`decided`は書けないため、そのpriorは注入しません。
- 超える`outcome`と`closed`は破棄し、件数をメモリ上の計測へ残します。
- 追記だけを行い、既存の行は書き換えません。
- Session event journalへは書きません。journalは`trace`区分で、`remote: never`の区分を含められないためです。
- 学習queueへも流しません。queueは`knowledge.action_outcome`だけを受け付けます。
- 保持の区分は、Experienceと同じです（#866 D6）。期間は未決です。

### knowledge.action_outcomeへの帰属

- `OPTIONAL_FIELDS`へ`macro_prior_id`を1つ足します。値は`prior_id`で、`validate_identifier`で検査します。
- 付けるのは、priorが有効だったstepで実行した操作だけです。prior自体の重みは付けません。
- `LightExecutionProjector.bind`が、判断の`snapshot_id`へ`prior_id`を対応付けます。対応表は現行と同じ4件までです。
- Recorderも同じ形の対応表を持ちます。学習が無効でも`outcome`を記録するためです。
- Builderの集計は変えません。`verified`の判定も現行のままです。
- payloadは最大19項目で、学習queueの24項目の上限に収まります。
- 既存のeventは、この項目が無いまま有効です。`evidence_digest`は変わりません。
- 新しい項目を含むeventは、旧版のコードでは`ValueError`になります。旧版へ戻す場合は、未処理の学習deltaを破棄します。

### goal_refとredact

- `goal_ref`は、不透明な参照だけを持ちます。Goalの文字列は持ちません。
- `goal_ref`は、比較のためにメモリ上だけに置きます。`macro_decision`、投影、Traceへは書きません。
- `DecisionContext.goal`は自由文のdictで、Goal IDの定義は見つかりません。このため画面由来を否定できません。
- `macro_decision`には自由文の項目がありません。保存時のredact対象は0件です。閉じたschemaの検査で保証します。
- 保存しないのは、`reason`、`goal_ref`、候補のlabelと`action_id`、要求のpayload、priorの重みです。
- #875の`prior要約`は、カテゴリの配列で表します。prior bodyのハッシュは、メモリ上だけに置きます。
- 遠隔へ送る要求のredactは、#879と#226の範囲です。
- `data_inventory.json`の`macro_decision`は、`contains: []`・`remote: never`です。

### 失効の扱い

- 読出し関数は、失効後の`decided`から2つのカテゴリ配列を除いて返します。重みは保存していません。
- #875は、失効時に要約を記録から消すと定めています。追記だけのログでは、行の削除はできません。
- 本書は、カテゴリ名（固定の9値）を画面由来でない情報として残します。読出しでは返しません。
- #875の設計も、記録は追記専用で要約を持たない形に合わせています。失効後に残るのは固定のカテゴリ名だけです。

## 統合の責務境界

| 担当 | 持つもの | 持たないもの |
|---|---|---|
| #877 | state class、意味カテゴリ、Trigger | priorの保持と反映 |
| #878 | 応答の検証、`StrategicPrior`・`EphemeralEvidence`の定義と作成（`active_evidence`） | Adapter、記録 |
| #879 | 呼出し制御、`status`と`error_code` | priorの重み |
| #882（本書） | Adapterへの統合、合成、投影の出口、`macro_decision`、帰属 | 応答の検証、`EphemeralEvidence`の定義、Safety |
| Adapter | 結び付けの照合と合成 | 記録、呼出し、昇格 |
| Recorder | 追記と対応表 | 判断への反映 |
| Builder・Gate | verifiedな`action_outcome`からの学習 | `macro_decision`の読取り |

## 失敗時の挙動

| 状況 | 挙動 |
|---|---|
| `decided`の追記に失敗 | priorを注入しません。Knowledgeとbaselineで続けます |
| `outcome`・`closed`の追記に失敗 | 実操作は止めません。破棄件数を数えます |
| `ephemeral_source`・`binding_source`が例外 | priorを使わず、`source_unavailable`とします。例外の本文は書きません |
| 結び付けの不一致、TTL切れ | priorを使いません。`PriorHolder`から破棄し、`closed`を追記します |
| Knowledgeが欠落・期限切れ | priorだけを反映します |
| 許可候補がすべて禁止 | priorを破棄し、`micro_abstain`相当として数えます |
| カテゴリが現在の候補に無い | その重みは反映されません |
| 利用者の停止などのSession終了 | Sessionの終了時にpriorを破棄します。実行中のstepがある場合は、その完了後です |
| 異常終了で`closed`が無い | 読出し側は`expires_at`で失効を判定します |
| 送信できない操作、dry-run | `outcome`を追記しません |

## 受入条件と試験方法

偽の時計と合成データだけを使い、時間とネットワークへの依存がない形で試験します。

### 受入1: 同じ経路で、二重に反映されない

| 番号 | 試験 |
|---|---|
| 1 | priorとKnowledgeの両方がある時、`effective_priors`が`clip(k+m)`と一致し、Baselineの寄与が1回分である |
| 2 | 禁止カテゴリは、Knowledgeが正でも`-1.0`になる。候補集合は変わらない |
| 3 | Knowledge欠落でもpriorがBaselineとRule判断に反映される。priorの失効・例外でもKnowledgeが反映される |
| 4 | 目印の重みで、Trace・履歴・モデル用dict・JSONLに重みの表もscoreもmarginも現れない |
| 5 | 学習ありのSession（Adapterが差し替わる経路）でも、priorが1回だけ反映される |
| 6 | 4つの結び付け項目を1つずつ変えると反映されない。TTL境界を偽の時計で確かめる |
| 7 | priorが無い時の投影と選択が、現行の試験と一致する |

### 受入2: macro_decisionが結果に結び付く

| 番号 | 試験 |
|---|---|
| 8 | 実Pipelineで、`decided`・`outcome`・`closed`が同じ`prior_id`を持つ |
| 9 | 生成された`action_outcome`の`macro_prior_id`と、`outcome_event_id`が相互に一致する |
| 10 | 学習が無効でも`outcome`が残る。`outcome_event_id`は`None`、結果は`unknown`である |
| 11 | prior失効後の操作には`macro_prior_id`が付かない |
| 12 | `macro_decision`だけをBuilderへ渡すと、受理0件である。verifiedな効果eventは集計される |
| 13 | 追記を失敗させると、priorが注入されない |
| 14 | schema外の項目、上限超過、`unknown`カテゴリを拒否する |
| 15 | 合成の秘密文字列を`reason`・`goal_ref`・labelに入れても、JSONLのバイト列に現れない |
| 16 | 失効後の読出しが、カテゴリ配列を返さない |

data inventoryの既存testは、writerの登録後に通ることを条件にします。

## 代替案と不採用理由

| 代替案 | 不採用の理由 |
|---|---|
| prior専用の注入口をengineに足す | #866 D5に反します。二重反映を防ぐ場所が2つになります |
| Adapterを重ねるwrapper | 学習ありのSessionがAdapterを差し替えるため、priorが消えます |
| priorを`KnowledgeSnapshot`へ一時的に書く | 短命の推測が永続Knowledgeに混ざります |
| 合成値を投影の`priors`へ直列化する | Traceとモデル要求にprior本体が出ます |
| `k`と`m`の大きい方だけを使う | 独立した証拠の向きが反対の時に、片方が消えます |
| `macro_decision`側だけで結果のsource範囲を参照する | #866 D5の「各eventに識別子を付ける」を満たしません。学習側でprior有無を分けられません |
| `macro_decision`をSession event journalへ書く | `trace`区分は遠隔opt-inのため、`never`の区分を含められません |
| 学習queueへ`macro_decision`を流す | queueが`invalid_delta`で拒否します |
| `goal_ref`のハッシュを保存する | 現時点で使う処理がありません |
| 記録を書き換えて失効分を消す | 追記の単純さと中断への強さを失います。重みは最初から保存しません |

## 範囲外と残件

残りの実装は、次の順で小さく分けられます（3と4の合成・配線の部分は実装済みです）。

1. `OPTIONAL_FIELDS`へ`macro_prior_id`を足し、Builderの集計が変わらないことを試験します。#878を待たずに実装できます。
2. `macro_decision`の型、writer、`data_inventory.json`の区分。意味カテゴリの型は#877でマージ済みです。
3. `EphemeralEvidence`を受け取るAdapter・投影・Baselineの拡張。#878のマージ後に実装できます。
4. `PriorHolder`とSessionへの接続。#878と#879の後です。

残件は次のとおりです。

- LEARN開始での破棄は未実装です。SessionがLEARNへ遷移する処理を作る時に配線します。
- `closed`の`invalidated`の追記は、`macro_decision`のRecorderと合わせて実装します。
- 探索系のprovider（Planner）は投影を読みません。priorは反映されません。
- LLMのproviderへは、priorを渡しません。
- verifiedな効果証拠を作る本番の処理がありません。現状の`outcome`は`unknown`となり、学習の根拠になりません。
- priorの影響を受けた操作が学習データに偏る問題は、#800の評価の範囲です。
- どの候補が選ばれたかは、priorの影響を含んで記録に残ります。重みの数値は残しません。
- 保持期間と削除の接続（#225・#18・#788）。

## 賢者ミスクへの寄与

- 大きな方針と、経験から得た知識が、同じ1か所で合わさります。同じ助言を二重に強く受け取りません。
- どの方針の下で何が起きたかが残るので、方針の良し悪しを後から経験として確かめられます。
- 方針の中身や画面の文字は残さないので、利用者の画面の情報が記録から漏れにくくなります。
