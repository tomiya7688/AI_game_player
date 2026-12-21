# Issue #1027 BazaarLink 接続口を判断機（#443）のフォールバックへ組み込む

- Spec-Status: IMPLEMENTED（DG-1・DG-2 は本文で確定しました。DG-3 の課金ゼロ確認だけは利用者のアカウント操作です）
- Depends-On: #1017（接続口。マージ済み）、#568（登録契約。マージ済み）、#1005（Claude CLI 登録。マージ済み）、#226（同意の強制。実体は未実装）、#806（送信データ区分）、#443（判断機の全体設計）
- Decision-Gaps: DG-1（同意の粒度）、DG-2（送ってよいデータ区分）、DG-3（課金ゼロの担保）。2026-12-19 に「残件と判断事項」で決定し、DG-3 の実キー確認だけを利用者へ残しました。
- Parent: #443、#1017

## 要約

- 目的: #1017 で作った BazaarLink 接続口を、判断機のフォールバック順（Claude CLI、BazaarLink、降格）へ実際に配線します。既定は無効のままで、無料モデルだけを使い、課金は発生させません。
- 状態: 実装済みです（`judge_fallback.py`・`bazaarlink_settings.py`・`consent_store.py`・登録契約の拡張）。DG-1〜DG-3 は決定済みで、実キーでの接続確認は利用者の手動操作です。
- 最終確認日: 2026-12-19
- 関連: [#1017 接続口の設計](issue-1017-bazaarlink-openai-compatible-fallback.md)、[#443 判断機の設計](issue-443-claude-cli-judge.md)、[#1005 Claude CLI 登録](issue-1005-claude-cli-registration.md)、[#568 外部エージェント登録](issue-568-external-agent-registration.md)、[Privacy Data Inventory](../architecture/privacy_data_inventory.md)、[#806 送信データ区分](issue-806-provider-wire-data-classes.md)

## 成果物

1. `TransportKind.PROVIDER_API` と `ExternalAgentRegistration.deployment_kind`（`local` / `remote_direct`）。`ExternalAgentRegistry.admit` が `provider_api` かつ `remote_direct` の登録を扱えるようにします（#568 の契約拡張）。
2. `AuthKind.ENV_VAR` と登録の `auth_env_name`。APIキーの値は持たず、環境変数名だけを登録します。
3. `judge_fallback.py` の `JudgeFallbackChain`。フォールバック順（`FALLBACK_ORDER`）を実際に実行する唯一の場所です。
4. `bazaarlink_settings.py` の設定読込口。有効フラグ、ベースURL、モデルの許可リスト、上限を読みます。既定は無効です。
5. 同意の実体 `ConsentStore`（#226 の最小実装）。`consent_lookup` と、要求の `privacy.remote_transmission_allowed` の両方へ値を供給します。
6. `privacy.data_classes` の列挙。DG-1・DG-2 の決定どおり、利用者が同意した「区分 × 宛先」の組だけを列挙します。

## 入出力

### 型

| 名前 | 内容 |
|---|---|
| `JudgeStageResult` | 1段の結果。`stage`（`claude_cli` / `bazaarlink` / `demote`）、`status`（固定コード）、`decision`（`ok` の時だけ `ActionDecision`）。 |
| `JudgeFallbackOutcome` | 連鎖の最終結果。`decision`（または `None`）、`final_stage`、`trail`（通った段と各 `status` の並び）。本文・キーは持ちません。 |
| `ConsentStore` | `is_granted(data_class, destination) -> bool`（組ごと）と `is_granted_for_any_destination(data_class)`（登録検問の第一層用）。保存先は利用者の同意ファイル `config/consent.json`（`{"grants": [{"data_class": ..., "destination": ...}]}`。Git へは入れません）です。未設定・読込失敗・形式不正（1件でも不正なら全体）は `False` です。書込口は持ちません。 |
| `JudgeFallbackRequest` | 判断依頼。`wanted_data_classes`（判断機が送りたい区分）、`summary`（区分→要約）、`allowed_action_ids`、`deadline`。 |
| `JudgeStage` | 連鎖が呼ぶ段の契約（`name`・`destination`・`registration_id`・`capability`・`advance_statuses`・`is_enabled`・`denial_status`・`run`）。`ClaudeCliStage`（判断本体は注入。#443 の子Issueが差し込みます）と `BazaarLinkStage` があります。 |

### 設定ファイル（非秘密）

`config/bazaarlink.json`（利用者のローカル設定。Git へは雛形 `config/bazaarlink.example.json` だけ入れます）。

| 項目 | 型 | 既定 | 上限・制約 |
|---|---|---|---|
| `enabled` | bool | `false` | `true` 以外（文字列 `"true"` を含む）は無効です。 |
| `billing_free_confirmed` | bool | `false` | 利用者が課金ゼロを確認したら `true` にします。`true` 以外は BazaarLink 段を呼ばず降格します（キーがあっても通信しません）。DG-3 を参照。 |
| `base_url` | string | `https://api.bazaarlink.ai/v1` | https、または loopback の http だけです。認証情報入りURLは拒否します。 |
| `model` | string | 許可リストの先頭 | 許可リスト内、かつコード側の定数 `FREE_MODEL_ALLOWLIST` 内だけです。 |
| `model_allowlist` | string[] | 既定の6件 | コード側の定数の部分集合だけです（設定で無料外のモデルを足せません）。 |
| `rpm` | int | 10 | 1〜10。コード側の上限を超える値は拒否します。 |
| `daily_units` | int | 50 | 1〜50。同上です。 |
| `timeout_s` | float | 20.0 | 0 より大きく 60 以下です。 |

秘密は環境変数 `BAZAARLINK_API_KEY` だけです。設定に秘密名のキーがあれば拒否します（`BazaarLinkConfig.from_dict` の既存の挙動を維持します）。

### エラーコード

- BazaarLink 段の `status` は、#1017 の `RESULT_CODES` をそのまま使います。
  - `ok` / `disabled` / `no_consent` / `no_key` / `model_rejected`
  - `rate_limited` / `deadline_exceeded` / `invalid_response` / `transport_error` / `no_candidates`
  - 連鎖が足す `admission_denied`（登録検問の拒否。同意なしは `no_consent`、回数は `rate_limited`）
- 連鎖の trail には、段が未設定の時の `not_configured` も入ります。`disabled`（段が無効で呼ばなかった）の段は、失敗ではなく飛ばして次へ進みます。
- Claude 段の `status` は、次の固定コードです。
  - `claude_not_authenticated` / `claude_precheck_failed` / `claude_usage_limit`
  - `claude_timeout` / `claude_invalid_response` / `claude_admission_denied`
- 入場拒否は #568 の `REASON_CODES` をそのまま使います。ここへ `provider_api` 用の新コードは足しません（`transport_unsupported` の条件を緩めるだけです）。Claude 段では、可用性の拒否（未登録・無効・実行ファイル無し・事前確認なし／期限切れ）を `claude_precheck_failed`、回数・同時実行を `claude_usage_limit`、それ以外（同意・方針・payload）を `claude_admission_denied` へ直します。
- `provider_api` の登録は、ログイン確認（事前確認）を持たないため `admit` の事前確認を免除します（有効フラグ・キー・上限は接続口が検査します）。`argv` は空、`auth_env_name` は大文字の環境変数名の形だけを許します。

### 上限

- 1回の応答本文は #1017 と同じ最大 1,000,000 バイトまで、`max_tokens` は 256 です。送る要約の上限は別に、Claude CLI の定数を共有します。要約本文の上限は Claude CLI と同じ値を共有します（実装時に `ClaudeCandidateProvider` の定数を参照し、二重定義しません）。
- 連鎖全体の期限（deadline）は呼出し側から受け取ります。各段は残り時間で打ち切り、遅れて届いた応答は採用しません。

## 手順

### 責務境界

```mermaid
flowchart TD
    A[判断依頼 deadline・privacy・summary] --> B[JudgeFallbackChain]
    B --> C{claude_cli 段}
    C -->|ok| Z[判断を返す]
    C -->|可用性の失敗| D{bazaarlink 段}
    C -->|内容・時間の失敗| X[降格]
    D -->|ok| Z
    D -->|失敗| X
    X --> Y[何もしない または lease 期限切れの回復]
```

- `JudgeFallbackChain`: 段の順序と「次へ進む条件」だけを持ちます。通信と同意の判断は行いません。
- `ExternalAgentRegistry.admit`: 登録・capability・データ区分・方針・同意・回数・同時実行の関門です。通信の前に、両方の段が必ずここを通ります。
- `BazaarLinkProvider.choose`: 通信の直前の最終検査（多層防御）と、1回だけの POST です。判断機の関門を信頼しきらず、有効フラグ・同意・キー・許可リスト・上限を自分でも検査します（#1017 の挙動を維持）。
- 降格: 連鎖は例外を投げません。降格は「判断なし」を返し、判断機の上位（#870 の宣言、#443 の失敗時の動作表）が既定の安全側へ落とします。

### 段の遷移と、次へ進む条件

| 現在の段 | 結果 | 次 | 理由 |
|---|---|---|---|
| `claude_cli` | `ok` | 返す | 判断が得られたため。 |
| `claude_cli` | `claude_not_authenticated`、`claude_precheck_failed`、`claude_usage_limit`（利用枠の上限・レート制限） | `bazaarlink` | Claude 側が使えないという可用性の失敗だけが、この連鎖の存在理由です。 |
| `claude_cli` | `claude_timeout` | 降格 | 期限を使い切っており、次の段へ回す時間がありません。 |
| `claude_cli` | `claude_invalid_response` | 降格 | 内容の失敗です。同じ要約を別の外部へ再送しません（送信回数と露出を増やさないため）。 |
| `claude_cli` | `claude_admission_denied`（同意なし・方針違反） | 降格 | 同意なしは BazaarLink にも当てはまります。BazaarLink 段は自分の入場判定を再度行うので、同意があれば進めますが、Claude 側の拒否理由が `consent_missing` / `remote_not_allowed` / `data_class_*` の時は最初から降格し、無駄な判定を省きます。 |
| `bazaarlink` | `ok` | 返す | |
| `bazaarlink` | その他すべて | 降格 | 再試行しません。429 を含みます。 |

- 次の段へ進む前に、残り時間が `claude_cli` で使った分を引いても正であることを確認します。残りがなければ降格します。
- 同じ判断依頼で、各段は最大1回しか呼びません。
- 連鎖は呼ばれるたびに先頭（`claude_cli`）から始めます。前回の失敗を覚えて `claude_cli` を飛ばす最適化は、本Issueでは行いません（状態を持たないほうが fail-closed を保ちやすいため）。#443 の不応期・未ログイン通知の「1回だけ」は Claude 側の責務で、そのまま維持します。

### 通信前の検査と、その実施箇所

| # | 検査 | 実施箇所 | 失敗時の status |
|---|---|---|---|
| 1 | 有効フラグが `true`（bool）であること | `JudgeFallbackChain`（段へ入る前）と `choose`（二重化） | `disabled`（ネットワーク・入場判定ともに呼ばない） |
| 2 | 登録が存在し、`provider_api` / `remote_direct` で、capability `decision` を持つこと | `admit` | `unknown_registration` ほか |
| 3 | 送るデータ区分が登録の宣言の部分集合で、方針が `forbidden` / `never` でないこと | `admit` | `data_class_*`、`remote_not_allowed` |
| 4 | 区分ごとの同意（宛先 `bazaarlink` に対する同意） | `admit` の `consent_lookup`（`ConsentStore`） | `consent_missing` |
| 5 | 要求の `privacy.remote_transmission_allowed is True` | `choose`（既存）と連鎖 | `no_consent` |
| 6 | payload に画像・秘密が無いこと | `admit` の `_payload_is_clean` | `payload_rejected` |
| 7 | 回数（登録の `max_calls_per_hour`・同時実行） | `admit` | `rate_limited` / `concurrency_exceeded` |
| 8 | APIキーが環境変数にあること（値は呼出し直前にだけ読む） | `choose` | `no_key` |
| 9 | モデルが設定の許可リストとコード定数の両方にあること | 設定読込（起動時に拒否）と `choose`（毎回） | `model_rejected` |
| 10 | ベースURLが安全であること | 設定読込と `choose` | `transport_error` |
| 11 | 期限が残っていること、毎分・1日の上限内であること | `choose` | `deadline_exceeded` / `rate_limited` |

4 と 5 は両方を満たした時だけ送ります（AND）。入場が許可された後、判断の完了・失敗・打切りのどれでも `release(request_id, lease_id)` を呼び、lease を閉じます。

### 無料モデル限定の強制箇所（三重）

1. 設定読込: `model` と `model_allowlist` が、コード側定数 `FREE_MODEL_ALLOWLIST` の部分集合でなければ設定全体を拒否します。
2. `choose`: 毎回、設定の許可リストとコード定数の両方に含まれることを確認します（既存）。
3. 通信: 毎回 `X-Free-Fallback: false` を付けます（既存）。付与は `choose` 内に固定し、設定で外せません。

無料の一覧が変わった時は、コード定数を公式で確認し直して更新します。設定だけでは増やせません。

### 同意（#226）の扱い

- 同意は「データ区分」と「宛先」の組に対して取ります。Claude CLI（利用者のアプリアカウント経由）と BazaarLink（上流の複数提供者へ転送されうる）は、露出する相手が異なるためです。この粒度は DG-1 で確定します。判断が出るまでの既定は、安全側の「宛先ごとに別の同意」です。
- 同意の宛先は、Claude 段が `claude_cli`、BazaarLink 段が `base_url` のホスト名（小文字）です。登録検問（`admit`）の `consent_lookup` には区分単位の第一層として `is_granted_for_any_destination` を渡し、組ごとの検査は連鎖が段へ入る前に行います（両方を満たした時だけ送ります）。
- `ConsentStore` は利用者設定ファイルから同意を読む最小実装です。未設定、読込失敗、形式不正はすべて「同意なし」です。例外は呼出し元へ出さず、`False` を返します（`admit` の既存の fail-closed と一致します）。
- 同意の付与は利用者の明示操作だけで行います。エージェントやCIが書き込む経路は作りません。
- 要求の `privacy.remote_transmission_allowed` は、`ConsentStore` が有効な同意を持つ時にだけ、判断機が `True` にして渡します。呼出し側が任意に `True` を入れる経路を作りません（同意の実体が単一の入口になります）。

### 失敗時の挙動と fail-closed

- 設定の不備（ファイル無し・破損・未知キー・上限超過）は、無効として扱い通信しません。起動は止めません。
- 同意の適用: 送る区分のすべてについて、宛先（`base_url` のホスト名）別の同意を送信直前に検査します。未同意の区分は送りません。区分が空になったら BazaarLink 段を呼ばず降格します。同意には有効期限を設けません。撤回は設定ファイルを次に読んだ時から即時に効きます。
- 連鎖の途中で例外が出た場合: その段を `transport_error`（Claude 側は `claude_precheck_failed`）として扱い、本文・例外文を記録せずに次の規則へ進みます。キーは例外文に出しません。
- 例外による段の失敗は、遷移表の status と同じ扱いで次へ進みます（例: `claude_precheck_failed` は `bazaarlink` へ進みます）。例外の扱いと遷移表は、この1つの規則だけです。
- 判断できない（どの段も ok でない）: 降格です。何もしないか、lease 期限切れの回復へ落ち、課金・別経路への迂回はしません。
- ログは、時刻・段・モデルID・結果の種類・要約のバイト数だけです。プロンプト本文、応答本文、キーは記録しません。

### 状態遷移

1回の判断依頼ごとに、`start` → `claude_cli` → `bazaarlink` → `done` の一方向です。戻りません。永続する状態は、BazaarLink の毎分・1日の呼出し記録（プロセス内。再起動で消える点は #1017 と同じ）と、同意の設定ファイルだけです。

## テスト

実ネットワークは使いません。HTTP層は fake に差し替えます。

| 受入条件 | 試験 |
|---|---|
| 既定で無効。設定なしでは `admit` も POST も0回 | `test_default_disabled_no_admit_no_network` |
| 設定の `enabled` が文字列・数値なら無効 | `test_enabled_must_be_bool` |
| 設定の許可リストにコード定数外のモデルがあれば設定全体を拒否 | `test_settings_reject_non_free_model` |
| 上限値（rpm・daily_units）がコード側の上限を超えると拒否 | `test_settings_reject_quota_above_cap` |
| 設定に秘密名キー・未知キーがあれば拒否 | `test_settings_reject_unknown_and_secret_keys` |
| `provider_api` / `remote_direct` の登録が `admit` を通る。`remote_direct` でない `provider_api` は拒否 | `test_admit_provider_api_remote_direct`、`test_admit_provider_api_requires_remote_direct` |
| `auth_env_name` に値を入れられない。名前だけ許す | `test_registration_env_name_only_never_value` |
| 順序が `FALLBACK_ORDER` と一致（Claude で ok なら BazaarLink を呼ばない） | `test_chain_order_matches_fallback_order`、`test_claude_ok_skips_bazaarlink` |
| 未ログイン・利用枠上限・事前確認失敗では BazaarLink へ進む | `test_claude_availability_failure_advances` |
| timeout・不正応答では BazaarLink へ進まず降格 | `test_claude_timeout_and_invalid_demote_without_bazaarlink` |
| 同意なしの拒否理由では降格し、BazaarLink へ通信しない | `test_consent_denied_demotes_no_network` |
| 宛先別の同意（Claude への同意だけでは BazaarLink へ送らない） | `test_consent_is_per_destination` |
| 同意の読込失敗・形式不正は「同意なし」 | `test_consent_store_fail_closed` |
| `remote_transmission_allowed` は同意が有効な時だけ `True` | `test_privacy_flag_derived_from_consent_only` |
| 各段は最大1回。再試行しない | `test_each_stage_called_at_most_once` |
| 残り時間が無ければ次の段へ進まない。遅着の応答は採用しない | `test_no_time_left_demotes`、`test_late_response_discarded_in_chain` |
| どの終わり方でも `release` が呼ばれる（lease が残らない） | `test_lease_released_on_every_exit_path` |
| 無料外モデル・`X-Free-Fallback: false` 欠落が通信前に止まる | `test_paid_model_never_sent`、`test_free_fallback_header_always_present`（#1017 の既存試験を維持） |
| キー・本文がログ・例外・trail に出ない | `test_key_and_body_never_in_log_or_trail` |
| 送信区分の列挙が `data_inventory` の `remote: opt_in` の区分の部分集合 | `test_registered_data_classes_are_remote_eligible` |
| 設計書の順序と実装が一致 | 上の `test_chain_order_matches_fallback_order`（`FALLBACK_ORDER` を単一の定義元とする） |
| `doc/class_diagram.mmd`・`repo_map.json` の再生成後に CI が通る | 実装PRの完了条件（コミット前に再生成） |

実際の BazaarLink への接続確認は利用者の手動操作で、CI の対象外です。

## 完了条件

- 上の試験がすべて通り、既定で無効であることが試験で確認されている。
- フォールバック順が設計書と実装で一致している（`FALLBACK_ORDER` を連鎖が参照する）。
- 無料モデル限定が設定読込・`choose`・ヘッダの3箇所で強制されている。
- 同意の実体が `admit` と要求の `privacy` の両方へ配線されている。同意なしの通信が0回であることを、試験で確認している。
- `privacy.data_classes` の実区分が列挙され、`data_inventory` と一致している（DG-2 の判断済みであること）。
- 秘密が Git・設定・ログのどこにも現れないことを、検査で確認している。
- 整形・関連試験・docs 検査（`Check-Docs.ps1`）・実装PRのレビューが完了している。

## 現状調査

確認日 2026-12-18。確かめた事実は次のとおりです。

- `FALLBACK_ORDER = ("claude_cli", "bazaarlink", "demote")` は `bazaarlink_provider.py` に定義されているだけで、どこからも参照されていません。順序の実行体はありません。
- `TransportKind` は `cli_exec` ほか6種で、`provider_api` はありません。`admit` は `transport_kind is not CLI_EXEC` なら `transport_unsupported` で拒否します。`deployment_kind` の項目もありません。
- `AuthKind` は `none` と `app_account` だけです。`registration_descriptor`（#1017）が書く `"auth": {"kind": "env", ...}` は、現行の `ExternalAgentRegistration.from_dict` の契約に合いません。#568 の契約拡張が先に必要です。
- `ExternalAgentRegistry` の `consent_lookup` は注入関数です。本体側に同意の実体は無く、`remote_transmission_allowed` を設定する実装も `src` にありません（#226 は未実装）。
- Claude CLI 側は、登録値と事前確認（#1005）だけがあり、`ClaudeCandidateProvider`・`ClaudeMacroWorker` は未実装です（#443 の子Issue）。連鎖の Claude 段は、実装時点で存在する口に合わせます。未実装の間は、連鎖へ渡す Claude 段の部品を差し替え可能にし、試験は fake の段で行います。
- `data_inventory` で `remote: opt_in` の区分は、次の8件です。
  - `raw_frame`・`cropped_image`・`ocr_text`・`ui_metadata`
  - `decision_context`・`model_output`・`history`・`trace`
- Claude CLI と同じ要約は主に `decision_context` に当たり、機微度は `high` です。
- `knowledge` 区分は `remote: never` ですが、現行の `OllamaProvider` の送信には `candidates[].knowledge[]` が入りうる既知の差分があります（#806 DG-3）。BazaarLink へは、この差分を持ち込みません。

## 代替案と不採用理由

| 案 | 内容 | 採否 |
|---|---|---|
| A. 各段が自分で次の段を呼ぶ | Claude 段の失敗処理から直接 BazaarLink を呼ぶ | 不採用。順序が分散し、順序と設計の一致を試験で保証できない。 |
| B. 連鎖を1か所に置く（本案） | `JudgeFallbackChain` が順序と進行条件だけを持つ | 採用。 |
| C. すべての失敗で BazaarLink へ進む | timeout・不正応答でも進める | 不採用。同じ要約を別の外部へ再送し、露出と時間を増やす。期限も残らない。 |
| D. 同意を区分だけで取り、宛先を問わない | 1回の同意で全宛先へ送れる | 不採用（暫定）。BazaarLink は上流の複数提供者へ入力が渡るため、Claude と同じ同意の範囲にできない。DG-1 で確定する。 |
| E. BazaarLink を判断機の第一候補にする | 無料枠を主経路にする | 不採用。無料枠の上限が低く、上流へ送る範囲が広がる。 |
| F. `choose` の検査だけに任せ、`admit` を通さない | 登録契約を拡張しない | 不採用。回数・同時実行・区分・同意の関門が Claude 段と二重になり、抜けが出る。 |
| G. 設定で無料モデルを追加できる | 一覧の更新を設定だけで行う | 不採用。誤設定で有料モデルへ送る恐れがある。コード定数との照合を維持する。 |

## 範囲外

- 実際の BazaarLink への接続確認（利用者の手動操作）。
- Claude 側の `ClaudeCandidateProvider`・`ClaudeMacroWorker` の実装（#443 の子Issue。本設計は差し替え可能な段として扱う）。
- 有料モデルの利用・チャージ・課金が発生する設定（永続的に対象外）。
- 上流提供者ごとのデータ保持・学習利用の条件の確認（一次情報の再確認が済むまで「保存しない」と断定しません）。
- 同意の操作画面（UI）。本Issueは設定ファイルの読込口までです。
- 前回の失敗を覚えて段を飛ばす最適化。

## 残件と判断事項

2026-12-19 時点の判断結果です。利用者の質問に沿って、技術的に決まる部分は設計側で決めました。

- DG-1 同意の粒度（決定: データ区分と宛先の組ごと）: 同意は「データ区分 × 宛先」の組に対して取ります。Claude CLI（利用者のアプリアカウント経由）と BazaarLink（上流の複数提供者へ転送されうる）は露出先が違うため、区分だけの同意では露出先を示せないからです。組ごとに「未同意」が既定です。
- DG-2 送ってよいデータ区分（決定: 仕組み。値は利用者の同意で決める）: 送信する区分を判断機（賢者ミスク）が自動で決めることはしません。送ってよい範囲は利用者の同意（DG-1 の組）が上限で、判断機は必要な区分をその範囲から絞るだけであり、同意の外へ広げることはありません。同意の既定は空（送信区分なし）です。暫定案の「`decision_context` のみ、画像・`knowledge` は除外」は、利用者が同意を設定する時の推奨値として残します。
- DG-3 課金ゼロの担保（決定: 確認手順を利用者が実行できる形にする。実際の確認は利用者）: コードでは課金状態を確認できないため、次の手順にします。
  1. 利用者が BazaarLink のアカウント画面で、チャージ残高と支払手段が無いことを確認します（利用者が行う操作）。
  2. `config/bazaarlink.json` の `billing_free_confirmed` を `true` に変えます（既定は `false`）。
  3. `false` の間は、キーを入れていても BazaarLink へ通信しません（降格します）。
  - この切替は保証ではなく、利用者が確認したことの記録です。課金の発生は BazaarLink 側のアカウント状態と無料専用設定に依存し、コードでは検証できません。そのため、既定は `false` のままです。
  - 設定雛形 `config/bazaarlink.example.json` は、設定の読込口が未知キーを拒否するため JSON のコメントを持たず、各項目の意味と既定値は上の「設定ファイル」の表が正本です。利用者は雛形を `config/bazaarlink.json` にコピーして編集します（`config/bazaarlink.json` と `config/consent.json` は Git 管理外です）。
  - 上限値の食い違い（50 か 60 units など）が残るため、既定は低い値のままです。

実装の範囲は次のとおりです。(a) `TransportKind.PROVIDER_API`・`deployment_kind`・`AuthKind.ENV_VAR` の契約拡張。(b) 設定の読込口。(c) `ConsentStore`（#226 の最小実装。実体が無いため、本 Issue で作ります）。(d) `JudgeFallbackChain`。

Claude 段は、#1005 で登録済みの Claude CLI 判断を呼ぶ既存の経路を使います。Claude 側の判断機そのものは #443 の範囲に残します。

未確認（検証手段が現時点で無いもの）: 公式の無料枠の上限値の食い違いの解消、APIキー側の無料専用設定の有無。いずれも利用者のアカウント操作を伴うため、実装前に止めて報告します。

## 賢者ミスクへの寄与

賢者ミスクの判断機が、Claude CLI で判断できない時に BazaarLink の無料モデルへ安全に回せるようにします。同意・課金確認・上限の検査を通った時だけ送り、判断が得られなければ降格します。これにより判断機の可用性が上がり、利用者の同意と課金ゼロの前提は崩しません。
