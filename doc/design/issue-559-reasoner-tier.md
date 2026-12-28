# Reasoner Tier契約（Tier/Role/Capability/Task Difficultyの型と決定論的な配置判定）の設計（Issue #559）

Spec-Status: PARTIAL（Tierの定義、型つきEscalationSignal、登録Modelの配置判定を型と決定論的な関数として実装します。実行経路への配線、実測のp50/p95、#441のRegistry・#539のCostStatsの本体は未実装です）。
Last-Checked: 2026-12-28
Depends-On: #585（`ReasonerRole`・`ROLE_REQUIREMENTS`・`ModelRegistration`を再利用します）、#523（`InferenceCapabilityV2`を再利用します）、#522（`TaskKind`・`TASK_OUTPUT`・`InputKind`を再利用します）、#525（`DecisionContractError`を再利用します）。
Parent: #440（Reasoner Cascade。元Issueの手法を分割した成果物の1つ）。関連: #441（Registry・未実装）、#442（User Role Tier・未実装）、#439（Text Gate・未実装）、#417（typed Decision）、#539（CostStats・未実装）、#560（Cascade・未実装）、#585（Stack Profile）。出典: [Tier/Roleの契約](../architecture/adaptive_compute_reliability.md)の第10節。

## 要約

- 目的: Tier0〜4の意味を、Modelの大きさではなくcapability・コスト・Roleで定義し、登録Modelを決定論的に配置する判定を作ります。
- 結論1: Tierは固定の5段階（`tier0`〜`tier4`）です。各Tierは「扱える難しさの上限」と「コストの上限（p95・RAM・VRAM）」を持ちます。
- 結論2: Modelの所属Tierは、コスト（p95・RAM・VRAM）から決まるTierと、宣言された能力レベルから決まるTierの大きい方です。Modelのサイズ（パラメータ数など）は型に持ちません。
- 結論3: 配置判定は、要求（Role・難しさ・リスク・締め切り・予算・Remote許可）と候補の集合を受け取り、能力不足・不明・コスト不明、および最上位のTierを超える要求は配置しません（fail closed）。理由コードを候補ごとに返します。
- 結論4: 同じTierに複数のModelを置けます。配置は、要件を満たす候補のうち最も安い（Tierが低く、p95が短い）候補を1件選びます。
- 結論5: 新しい例外型は作りません。不正な入力は`DecisionContractError`で拒否し、判定の不合格は理由コードの結果として返します。

## 利用者の操作

利用者の操作はありません。型と判定関数だけを提供します。Tier設定のUI、保存、実行経路への配線は後続のIssueで扱います。

## 範囲

- 追加: `src/ai_game_player/reasoner_tier.py`（Tier定義、版つきTierProfile、入力・候補・結果の型、配置判定、EscalationSignalの型）。
- 追加: `tests/test_reasoner_tier.py`（注入した候補と固定の入力だけを使います。ネットワーク・GPU・時計・ファイルには触れません）。
- 追加・更新: 本設計書、`doc/versions.md`の1項、`generated/`の再生成。
- 対象外: 実行経路への配線、#440のCascade（昇格ループ）、EscalationSignalの発行、#441のRegistry本体、#539のCostStats本体、#442のUser Role Tier UI、#439の本体、実機でのp50/p95の測定、#585の検証への接続。
- 変更しない: `reasoner_profile.py`、`inference_capability_v2.py`、`inference_task_v2.py`、`inference_result_v2.py`、`decision_provider_contract.py`、安全Kernel、許可対象。

## Decision-Gaps（判断の記録）

| # | 論点 | 採用した判断 | 理由 |
|---|---|---|---|
| 1 | #441 Registryが未実装 | 判定の入力として`ModelCandidate`（`ModelRegistration`＋コスト＋能力レベル＋有効フラグ）を注入します | #585と同じ方法。#441の実装時に差し替えます |
| 2 | #539 CostStatsが未実装（mainに該当型なし） | `ModelCostObservation`（p50・p95・RAM・VRAM・標本数）を注入します。標本数が`MIN_P95_SAMPLES`（10）未満、またはコストが無い時は`cost_unknown`で配置しません | 少数標本のp95は代表性が無いため使わない。実測の値を推測で埋めないため（fail closed） |
| 3 | 能力レベルの出所 | Registryが宣言する`capability_level`（0〜4、難しさの上限）を注入します。無い時は`capability_unknown`で配置しません | `InferenceCapabilityV2`にはTierに対応する能力の欄が無いため。Modelの大きさから推定しない |
| 4 | `ESCALATE`の扱い | 既存の`PlanningOutcome.ESCALATE`（planner段階の語彙）は再利用しません。本Issueは、Reasoner Cascade段階の`ReasonerSignal`（RESOLVE・ABSTAIN・ESCALATE・REQUEST_MORE_CONTEXT）を新設します。`ESCALATE`は送信の許可を意味しません | 段階が違うため。`PlanningOutcome`の既存の不変条件（送信の許可ではない）を保ちます |
| 5 | 難しさの要素（#439） | 有効な難しさ＝`difficulty + リスク加点 + あいまい加点`（上限で丸めない）。リスク`high`で+1、あいまい度3以上で+1。有効な難しさが4を超えたら、どの候補も配置しません（理由`difficulty_above_tiers`）。 | 上限4へ丸めると、最上位の要求が加点の分だけ弱くなり、fail closedに反するため。最上位のTierを超える要求は、Tierの定義上どのModelも保証できません。ABSTAIN・ESCALATEの発行は後続（未決事項） |
| 10 | 少数標本のp95（レビュー指摘） | p95を判定に使うには標本数が`MIN_P95_SAMPLES`（10）以上であることを要求します。未満は`cost_unknown`です | 標本数が少ないとp95が代表性を持たないため。閾値10は設計上の値で、#539の実測で見直します |
| 6 | 資源の予算 | 作業ごとのRAM・VRAM予算を`TaskDifficulty`に整数で持ちます。`resource_budget.ResourceBudget`は操作の予算向けの別の型なので再利用しません | 意味が違うため（作業の予算と運用の予算）。混ぜると意味が曖昧になります |
| 7 | Remote | 候補が`REMOTE`の時だけ、要求の`remote_enabled`・検証済み・無料を要求します（順に`remote_disabled`・`remote_unverified`・`remote_billed`）。#585と同じ規則です | 「Remote disabledを選ばない」を満たすため。#585の規則と食い違わせないため |
| 8 | Tierの数値 | 下表の値を既定の`TIER_PROFILE_V1`にします。根拠は設計上の上限で、実測で決めた値ではありません | 実測（#539）が無いため。実測後に版を上げて変えます |
| 9 | 要求の難しさの範囲外 | 範囲外の整数・不正な型は`DecisionContractError`（`invalid_value`）で拒否します | 不正な入力を配置の不合格と混同しないため |

## データ

### TierSpec（Tierごとの上限）

| Tier | 扱える難しさの上限（max_difficulty） | p95上限（ms） | RAM上限（MB） | VRAM上限（MB） |
|---|---|---|---|---|
| `tier0`（決定的な規則・決定木） | 0 | 10 | 64 | 0 |
| `tier1`（encoder・classifier） | 1 | 100 | 512 | 0 |
| `tier2`（小さなreasoner） | 2 | 1000 | 2048 | 2048 |
| `tier3`（中規模） | 3 | 5000 | 8192 | 8192 |
| `tier4`（戦略・重い） | 4 | 60000 | 16384 | 24576 |

検証: 5件そろい、Tierの順に、難しさ・p95・RAM・VRAMの上限が単調に増えること（同じ値は可）。違反は拒否します。

### TierProfile（版つき）

| フィールド | 型 | 必須 | 意味 |
|---|---|---|---|
| `schema` | 固定文字列 `reasoner_tier_profile/v1` | はい | 版の識別 |
| `schema_version` | 整数 1 | はい | 版 |
| `profile_version` | 整数 1〜1000000 | はい | Profileの版 |
| `tiers` | TierSpecの配列（ちょうど5件、tier0〜tier4の順） | はい | Tierの定義 |

未知の版・未知の項目・範囲外の値は拒否します（fail closed）。

### ModelCostObservation（注入される実測）

| フィールド | 型 | 意味 |
|---|---|---|
| `p50_ms` | 整数 ≥0 | 応答時間の中央値 |
| `p95_ms` | 整数 ≥ p50_ms | 応答時間のp95 |
| `ram_mb` | 整数 ≥0 | 必要なRAM |
| `vram_mb` | 整数 ≥0 | 必要なVRAM（0はGPUを使わない） |
| `samples` | 整数 ≥0 | 標本数。`MIN_P95_SAMPLES`（10）未満は少数標本として未測定扱いで、配置しません |

### ModelCandidate（注入される候補）

| フィールド | 型 | 意味 |
|---|---|---|
| `registration` | `ModelRegistration`（#585） | 識別・能力宣言・検証状態・課金 |
| `cost` | `ModelCostObservation`または無し | 無しは未測定 |
| `capability_level` | 整数 0〜4または無し | 宣言された能力（扱える難しさの上限）。無しは不明 |
| `enabled` | 真偽 | 利用可否（登録の有効フラグ）。偽は選びません |

### TaskDifficulty（要求）

| フィールド | 型 | 意味 |
|---|---|---|
| `role` | `ReasonerRole` | 必要なRole（#585のROLE_REQUIREMENTSで能力を確認します） |
| `difficulty` | 整数 0〜4 | 難しさ（#439） |
| `importance` | 整数 0〜4 | 重要度。記録のみ（配置には使いません） |
| `ambiguity` | 整数 0〜4 | あいまい度（3以上で有効な難しさを1上げます） |
| `risk` | `low`・`medium`・`high` | リスク（highで有効な難しさを1上げます） |
| `deadline_ms` | 整数 `MIN_DEADLINE_MS`〜`MAX_DEADLINE_MS` | 締め切り |
| `ram_budget_mb` | 整数 ≥0 | RAM予算 |
| `vram_budget_mb` | 整数 ≥0 | VRAM予算（0はGPUを使わない） |
| `remote_enabled` | 真偽 | Remoteの利用が許可されているか（同意の結果） |

### 理由コード（追加分）

`duplicate_model`・`difficulty_above_tiers`・`capability_unknown`・`capability_insufficient`・`cost_unknown`・`cost_above_tiers`・`disabled`・`remote_disabled`・`deadline_too_short`・`gpu_not_allowed`・`ram_budget_exceeded`・`vram_budget_exceeded`・`no_candidates`・`no_eligible_candidate`。
既存の`capability_missing`・`remote_unverified`・`remote_billed`・`deadline_too_short`・`invalid_value`は#585の値をそのまま使います。

## 処理の流れ

### Tierの所属（classify_tier）

1. コストが無い、または標本数が`MIN_P95_SAMPLES`未満なら`cost_unknown`。
2. コストのTier＝p95・RAM・VRAMの3つすべてに収まる最小のTier。どれも収まらなければ`cost_above_tiers`。
3. 能力のTier＝宣言された能力レベル以上の難しさを扱える最小のTier。能力レベルが無ければ`capability_unknown`。
4. 所属Tier＝2と3の大きい方。

Modelのサイズは入力に無く、所属はコストと能力だけで決まります。

### 配置判定（place_task）

1. 候補を`model_id`の昇順に並べます。同じ`model_id`が2件あれば`duplicate_model`で拒否します（不正な入力）。
2. 有効な難しさ＝`difficulty + (1 if risk=="high") + (1 if ambiguity>=3)`（丸めない）。有効な難しさが4を超えるなら、全候補を`difficulty_above_tiers`で拒否して終わります。必要Tier＝有効な難しさを扱える最小のTier。
3. 各候補を次の順で検査し、最初に失敗した理由を記録します。
   1. `enabled`が偽 → `disabled`
   2. Remote候補のみ: `remote_enabled`が偽 → `remote_disabled`、未検証 → `remote_unverified`、課金あり・不明 → `remote_billed`
   3. Roleの能力（task・入力・出力）が無い → `capability_missing`
   4. 能力レベルが無い → `capability_unknown`。有効な難しさより低い → `capability_insufficient`
   5. コストが無い・標本数が`MIN_P95_SAMPLES`未満 → `cost_unknown`
   6. p95 > 締め切り → `deadline_too_short`
   7. `requires_gpu`の候補でVRAM予算が0 → `gpu_not_allowed`
   8. RAM > 予算 → `ram_budget_exceeded`。VRAM > 予算 → `vram_budget_exceeded`
   9. 所属Tierが無い → `cost_above_tiers`
4. 通った候補の中から、（所属Tier、p95、model_id）の順で最小の候補を1件選びます。
5. 候補が無ければ`no_candidates`。全件が不合格なら`no_eligible_candidate`で、全件の理由を返します。

所属Tierは必要Tier以上になります（能力レベル≥有効な難しさのため）。これを試験で確かめます。

### 同じTierの一覧（group_by_tier）

所属を判定できた候補を、Tierごとに`model_id`の昇順で並べます。同じTierに複数のModelを置けることを示す関数です。判定できない候補は`unclassified`として理由と一緒に返します。

### EscalationSignal（型のみ）

`ReasonerSignal`（RESOLVE・ABSTAIN・ESCALATE・REQUEST_MORE_CONTEXT）、理由コード、出所（`model_id`・Tier・Profileの版）、`target_tier`を持ちます。`target_tier`はESCALATEの時だけ必須で、現在のTierより高いことを検査します。この段階では発行しません。

## 完了条件の対応（#440の元の完了条件）

| 元の完了条件 | 対応 | 状態 |
|---|---|---|
| 同じTierに2以上のMethodを登録できる | `group_by_tier`の試験 | 実装・試験済み |
| Model sizeでなくcapability/costでTierを決定できる | `ModelCandidate`にサイズの欄が無い。サイズを変えてもTierが変わらない試験、p95だけを変えるとTierが変わる試験 | 実装・試験済み |
| unregistered・remote disabledを選択しない | 候補の有効フラグ・Remote許可の試験 | 実装・試験済み（unregisteredは候補に入らないことで表す） |
| Negative fixture・failure・error・timeout・stop | 不正なProfile・範囲外・締め切り超過（timeout相当）・無効化（stop相当）・コスト不明の試験 | 実装・試験済み |
| p50/p95や実機要件の検証 | 注入した値での判定のみ。実機の測定は行わない | 後回し（#539の実測後に行う） |
| 元#440との対応表をPRに記載する | 下表 | 本PRで記載 |

## Fidelity Matrix（元#440に対する実装・検証・後回し）

| 項目 | 状態 | 根拠・後回しの理由 |
|---|---|---|
| Tier0〜4の定義（capability・コスト） | 実装・試験済み | `TIER_PROFILE_V1`（既定の表）。実測値ではない |
| 型つきEscalationSignal | 型のみ実装・試験済み。発行は後回し | 発行はCascade（#560）の役割 |
| 同じTierへの複数Method登録 | 実装・試験済み | `group_by_tier` |
| Modelサイズに依らない判定 | 実装・試験済み | 候補型にサイズの欄が無い |
| #441 Registry登録 | 後回し | 候補は注入。Registry本体はOPEN |
| #442 User Role Tierの配置 | 後回し | UIと保存は範囲外 |
| #439 difficulty・importance・ambiguity・risk | difficulty・ambiguity・riskは実装。importanceは記録のみ | importanceを配置に使う根拠が未確定（未決事項） |
| RAM・VRAM・締め切り・可用性 | 実装・試験済み | 予算と候補の値は注入 |
| p50・p95の実測 | 後回し | #539のCostStatsが未実装。実機の測定をしていない |
| 元#440の実行経路（昇格・Cascade） | 後回し | #560の範囲 |
| #417 typed Decision | 別型で実装 | `PlanningOutcome`はplanner段階の語彙のため再利用しない（Decision-Gaps 4） |
| #585 Stack Profileの検証への接続 | 後回し | 本Issueは配置判定まで。接続は別Issue |

## 制約

- 判定は決定論的です。同じ入力なら、候補の渡す順序に依らず同じ結果を返します。
- ネットワーク・GPU・時計・ファイルには触れません。
- 秘密値・認証情報は型に持たせません。
- 不正な入力は`DecisionContractError`、判定の不合格は理由コードで返します。

## テスト

`tests/test_reasoner_tier.py`（注入した候補だけを使います）。

- 正常系: 同じTierに2件以上の候補が並ぶこと。最も安い候補が選ばれること。有効な難しさ（リスク・あいまい度）の加点。
- 判定の不変: 候補の順序を変えても結果が同じこと。Modelのサイズの欄が無いこと。`model_id`だけを変えてもTierが変わらないこと。
- 不合格の理由: 無効化、Remote許可なし・未検証・課金あり、能力の欠落、能力レベル不明・不足、コスト不明・少数標本、最上位を超える要求、締め切り超過、GPU予算0、RAM・VRAM超過、Tier上限超え。
- 不正な入力: Profileの未知の版・未知の項目・範囲外・Tierの順序違反・単調でない上限、重複`model_id`、範囲外の難しさ、締め切りの範囲外。
- EscalationSignal: ESCALATEの`target_tier`が必須で、現在より高いこと。他の信号で`target_tier`を持てないこと。

## 未決事項

- 重要度（importance）を配置へ使うかどうか（#439の本体で決めます）。
- 実機のp50・p95での検証と、Tierの上限値の見直し（#539のCostStatsの後）。
- 配置の結果をCascade（#560）と#585のStack Profileへ接続する方法。
- 能力レベルの出所（#441のRegistryが宣言する方法）。
