# Reasoner Profile（版つきStackとRole配置の検証）の設計（Issue #585）

Spec-Status: PARTIAL（版つきReasonerProfileの型、登録Model・Consentを注入する検証、検証済みの不変なRouting Snapshotを実装します。保存・実行経路への配線・#440 Cascadeの読込・Role設定UIは未実装です）。
Depends-On: #523（InferenceCapabilityV2を再利用・変更しません）、#522（TaskKind・OutputKind・InputKind・TASK_OUTPUT）、#525（DecisionContractErrorを再利用）、#226（Consentの判定を注入します）。
Decision-Gaps: (1) 登録Modelの元となる#441 Registryは未実装（OPEN）のため、検証の入力として最小の`ModelRegistration`を定義します。#441の実装時にそのまま差し替えます。(2) 課金・検証状態は`InferenceCapabilityV2`に無いため、`ModelRegistration`に持たせます。`billing=unknown`は課金ありとして扱います（fail-closed）。(3) 同意は#226の`ConsentStore.is_granted`と同じ形の注入口（`RemoteConsentChecker`）にします。区分は`reasoner_request`、宛先はModelの`model_id`とします。(4) 「最上位だけRemote可能」は、Remote ModelをRoleのprimaryにだけ置けると解釈します。fallbackのRemoteは拒否します。(5) 7つのRoleはすべて明示が必要です。使わないRoleは`enabled: false`と書きます。(6) 課金・未検証の判定はRemoteだけに適用します。Localは課金の概念が無いため対象外です。
Last-Checked: 2026-12-28
Parent: #442（元Issue。#441の登録を参照して配置する）。関連: #559（Tier契約・未実装）、#440（Reasoner Cascade。読込側）、#441（Registry・OPEN）、#226（Consent）、#523（Capability）、#433（Lineage）。出典: [Tier/Roleの契約](../architecture/adaptive_compute_reliability.md)の#585の項。

## 要約

- 目的: 利用者が組むReasonerのstack（Roleごとのprimary・fallback・締め切り・呼び出し上限）を、版付きの型として表し、保存や実行の前に検証します。
- 結論1: 型は`reasoner_profile/v1`の1種類です。未知の版・未知の項目・秘密らしい名前の項目は拒否します（fail closed）。
- 結論2: 検証は登録されたModel・Consentの判定を引数で受け取ります。ネットワーク・GPU・時計・ファイルには触れません。
- 結論3: 検証が通ったstackは、不変の`ReasonerRoutingSnapshot`になります。#440はこの表だけを読みます。
- 結論4: 理由は`DecisionContractError`のコードで区別します。新しい例外型は作りません。

## 利用者の操作

利用者の操作はありません。この段階では、型と検証の関数だけを提供します。Profileの編集画面・保存先・読込は後続のIssueで扱います。

## 範囲

- 追加: `src/ai_game_player/reasoner_profile.py`（型、検証、Routing Snapshot）。
- 追加: `tests/test_reasoner_profile.py`（fakeの登録・fakeのConsentだけを使います）。
- 追加・更新: 本設計書、`doc/versions.md`の1項、`generated/`の再生成。
- 対象外: 保存・読込（Store）、実行経路への配線、#440のCascade、#441の登録本体、#559のTier契約、設定UI、秘密値の扱い（Profileには秘密を持たせません）。
- 変更しない: `inference_capability_v2.py`・`inference_task_v2.py`・`decision_provider_contract.py`・`consent_store.py`、安全Kernel、許可対象。

## データ

### ModelRegistration（注入される登録）

| フィールド | 型 | 意味 |
|---|---|---|
| `model_id` | 識別子（`[a-z][a-z0-9_-]{0,63}`） | 登録Modelの識別。`capability.provider_id`と一致させます |
| `capability` | `InferenceCapabilityV2` | 受け付けるtask・入力・出力・p95の宣言（#523の型をそのまま使います） |
| `verification` | `verified` / `unverified` | 実測または確認の状態 |
| `billing` | `free` / `billed` / `unknown` | 課金の有無。`unknown`は`billed`として扱います |

### ReasonerProfile（利用者のstack）

| フィールド | 型 | 必須 | 意味 |
|---|---|---|---|
| `schema` | 固定文字列 `reasoner_profile/v1` | はい | 版の識別 |
| `schema_version` | 整数 1 | はい | 版 |
| `profile_id` | 識別子 | はい | Profileの識別 |
| `profile_version` | 整数 1〜1000000 | はい | Profileの版（利用者が上げる整数） |
| `roles` | 配列（ちょうど7件、Roleが1件ずつ） | はい | Roleごとの配置 |

### RoleAssignment（Roleごとの配置）

| フィールド | 型 | 意味 |
|---|---|---|
| `role` | 列挙（下表の7種類） | Role |
| `enabled` | 真偽 | 使うか。`false`の時、`primary`は無く`fallbacks`は空です |
| `primary` | 識別子または無し | 最初に使うModel |
| `fallbacks` | 識別子の配列（0〜2件） | primaryが使えない時の順番。Localだけ |
| `deadline_ms` | 整数 1〜60000 | このRoleの締め切り（#523の`MAX_DEADLINE_MS`と同じ範囲） |
| `max_calls` | 整数 1〜8 | このRoleで1手番に呼べる上限 |

## Roleの必要capability

| Role | 必要なtask kind | 必要な入力 | 出力（`TASK_OUTPUT`から求める） |
|---|---|---|---|
| `semantic_encoder` | `TEXT_EMBED` | `INLINE_TEXT` | `EMBEDDING` |
| `realtime_decision` | `CANDIDATE_DECISION` | `CANDIDATE_SET` | `DECISION` |
| `small` | `TEXT_CLASSIFY` | `INLINE_TEXT` | `CLASSIFICATION` |
| `general` | `TEXT_REASON` | `INLINE_TEXT` | `TEXT` |
| `heavy` | `STRUCTURED_REASONING` | `INLINE_TEXT` | `TEXT` |
| `vision` | `VISUAL_QUESTION_ANSWER` | `RESOURCE_REF` | `TEXT` |
| `strategic_background` | `PLAN` | `INLINE_TEXT` | `TEXT` |

Modelは、Roleの必要taskを`task_kinds`に、`TASK_OUTPUT[task]`を`output_kinds`に、必要な入力を`input_kinds`に持つ必要があります。

## 処理の流れ（validate_reasoner_profile）

入力: `ReasonerProfile`、`Mapping[model_id, ModelRegistration]`、`RemoteConsentChecker | None`。最初に失敗した理由で拒否します。

| 順 | 検査 | コード |
|---|---|---|
| 1 | 辞書の項目名に秘密らしい名前（`is_secret_name`）が無いか | `secret_field_rejected` |
| 2 | schema・版・未知の項目・未知の列挙値 | `unsupported_version`・`unknown_field`・`invalid_value` |
| 3 | Roleが重複していないか | `duplicate_role` |
| 4 | 7つのRoleがすべて現れるか | `missing_role` |
| 5 | 使うRoleのprimaryがあり、無効のRoleに配置が無いか | `invalid_value` |
| 6 | primary・fallbackがRegistryに登録されているか。`model_id`が秘密らしい名前でないか | `unregistered_model`・`secret_value_rejected` |
| 7 | fallbackがprimaryと同じ、または重複していないか | `fallback_conflict` |
| 8 | Modelが、そのRoleの必要task・入力・出力を持つか | `capability_missing` |
| 9 | 締め切りがp95以上か（短い締め切りは拒否） | `deadline_too_short` |
| 10 | Remoteのfallbackが無いか（Remoteはprimaryだけ） | `remote_in_fallback` |
| 11 | Remoteが検証済みか | `remote_unverified` |
| 12 | Remoteが無料か（`billed`・`unknown`は拒否） | `remote_billed` |
| 13 | Remoteへの同意が注入されているか（既定は拒否） | `remote_consent_required` |

戻り値は`ReasonerRoutingSnapshot`です。各Roleの`primary`・`fallbacks`（model_idの列）・締め切り・上限と、Profileの`profile_id`・`profile_version`を持ちます。すべて不変です。

## 制約

- 秘密値・認証情報は型に持たせません。Profileの項目は識別子と数値だけです。
- 保存は行いません。「保存前に拒否する」は、この検証関数が保存の前に呼べることを指します。
- `to_dict`は`json.dumps(allow_nan=False)`で往復できる形にします。
- ネットワーク・GPU・時計・ファイルには触れません。

## テスト

`tests/test_reasoner_profile.py`（fakeの登録とfakeのConsentだけを使います）。

- 正常系: 7 Roleの配置が検証を通り、Snapshotに同じ配置が現れること。`to_dict`の往復。
- 版・未知の項目・未知の列挙値・秘密らしい項目名の拒否。
- Roleの重複・欠落・無効Roleの配置の拒否。
- 未登録Model、fallbackの重複、primaryとの重複の拒否。
- 必要capabilityの欠落（task・入力・出力）の拒否。
- 締め切りの範囲外、p95より短い締め切りの拒否。
- Remoteのfallbackの拒否、未検証・課金ありまたは不明の拒否、同意なしの拒否、同意ありで通ること。
- Localの課金不明は対象外として通ること。

## 代替案と不採用理由

- Roleを辞書で表す: JSONの重複キーは黙って後の値になるため、重複を検出できません。配列にしました。
- #441の登録を今すぐ実装する: 本Issueの範囲を超えるため不採用。注入口で受けます。
- Consentを真偽値で渡す: 区分と宛先を区別できないため不採用。#226の判定と同じ形の注入口にしました。

## 残件

- #441: Model登録本体（この検証の入力を差し替えます）。
- #559: Tier契約（Tierの意味と、Modelの配置の判定）。
- 保存・読込（Store）、実行経路への配線、#440 Cascadeの読込。
- 版の管理（profile_versionの自動付与）、設定UI（#442の残り）。
- 同一Profileの再検証（登録やConsentが変わった時の再検査）。
