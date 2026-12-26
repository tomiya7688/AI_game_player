# Issue #525 非LLMを含む型付きcandidate Decision Providerの契約と境界検証

Spec-Status: PARTIAL（契約の型・JSON往復・境界検証・既存`ActionDecision`への橋渡しを実装します。Pipeline・Perception・Safety Guardへの配線は#526の範囲で未実装です）。
Depends-On: #417（親: Decision Provider契約）、#447（Inference API v2・親）、#522（#447の子。未実装）、#43（Decision Verifier。実装済み）、#174（Provider API v1。実装済み）。
Decision-Gaps: (1) 空の`reason`の扱い（Verifierは`CAUTION`とする。拒否にするかは#526で決めます）。(2) latency等級の数値（例示のみ。固定仕様にしません）。(3) `binary_gate`・`score`の専用の結果形（本Issueでは`probability_by_action`で表します）。
Last-Checked: 2026-12-25
Parent: #417。関連: #447、#522、#866（D7 Provider APIへの載せ方）、#161（Router。未実装）、#162（Background。未実装）。

# Issue #525 非LLMを含む型付きcandidate Decision Providerの契約と境界検証

## 要約

- 目的: LLM・Decision Model・classifier・deterministicのどれでも、同じ`candidate-only`の判断契約で接続できるようにします。
- 結論1: 自然言語の`reason`を必須にしません。非LLMのProviderは、`selected_action_id`だけで応答できます。
- 結論2: 新しい型は`CandidateDecisionResult`です。#447 v2の`DecisionResult`の`selected_action_id`・`probability_by_action`と同じ名前で、#522はこの型を再利用します。二重のschemaは作りません。
- 結論3: Verifierと実行境界は変えません。結果は`to_action_decision()`で既存の`ActionDecision`へ変換し、既存の`DecisionVerifier`を通します。`ActionDecision`本体と`decision_verifier.py`は変更しません。
- 結論4: 境界で拒否する対象は、候補外のID、古いsnapshot・turn、期限超過、自由座標、範囲外の確率です。拒否は`DecisionContractError`で表し、呼び出し側は実行しません（失敗時は動作しない）。
- 関連: [#866の判断構造](issue-866-decision-architecture.md)、[Decision Verifier（実装）](../../src/ai_game_player/decision_verifier.py)。

## 利用者の操作

利用者の操作はありません。Providerの作者が契約を満たす実装を書き、Core（#526で配線）が検証を呼び出します。

## 現状調査

| 対象 | 現状 | 本Issueでの扱い |
|---|---|---|
| `ActionDecision`（`src/ai_game_player/models.py`） | `action_id`・`reason`（必須の`str`）・`provider`・画面参照を持つ。11ファイルが使う | 変更しません。`reason`が必須のため、非LLMの応答をそのまま表せません。結果から`to_action_decision()`で変換します |
| `DecisionVerifier`（`src/ai_game_player/decision_verifier.py`） | 空の`reason`は`caution`の証拠になり、拒否にはなりません（251行目付近）。候補外IDの拒否などは既存の検査で行う | 変更しません。空の`reason`の扱いは#526の残件です |
| `DecisionContext`（`src/ai_game_player/decision_context.py`） | `snapshot_id`・`candidates`・`allowed_action_ids`・`goal`を持つ | `CandidateDecisionRequest.from_decision_context()`で組み立てます。並行する要求型は作りません |
| `AgentCapabilities`（`external_agent_registration.py`） | 外部Agentの`capabilities`・`modalities`の集合 | 別領域の宣言です。本Issueの`ProviderCapability`は判断用の宣言で、Agentの登録契約とは独立させます |
| #447 v2・#522（Inference Task v2の`DecisionResult`） | 未実装（Issueはopen） | 同じフィールド名で本型を正本にします |
| `BaselineDecisionProvider`・`PlannerDecisionProvider`・`BazaarLinkProvider` | 既存のProvider。`ActionDecision`を返す | 変更しません。配線は#526です |

## 対象範囲

- 追加: `src/ai_game_player/decision_provider_contract.py`（`ProviderCapability`、`CandidateDecisionRequest`、`CandidateDecisionResult`、`DecisionContractError`、検証関数、JSON往復、`ActionDecision`への変換）。
- 追加: `tests/test_decision_provider_contract.py`。
- 追加: 本設計書、`doc/versions.md`への1項、`generated/`の再生成。
- 対象外: `pipeline.py`・`perception_stage.py`・`safety_guard.py`（変更禁止）。Routerと配線（#161・#526）。Background結果の扱い（#162）。Inference Task v2全体（#447・#522）。

## 入出力

### ProviderCapability（Providerが宣言する能力）

| フィールド | 型 | 必須 | 意味 |
|---|---|---|---|
| `provider_kind` | 列挙: `generative_llm`・`decision_model`・`classifier`・`deterministic` | はい | Providerの種類 |
| `provider_id` | 文字列（1〜128文字） | はい | 同じ種類の中の識別子 |
| `model_version` | 文字列（0〜128文字） | いいえ | モデルとバージョン |
| `input_modalities` | 列挙の集合: `structured_state`・`text`・`image`・`multimodal` | はい | 受け付ける入力 |
| `decision_capabilities` | 列挙の集合: `candidate_choice`・`score`・`binary_gate`・`freeform_reasoning` | はい | 扱える判断の種類 |
| `latency_class` | 列挙: `realtime`・`interactive`・`background` | はい | 応答の等級（数値は固定しません） |
| `supports_probability_distribution` | 真偽 | はい | `probability_by_action`を返せるか |
| `supports_calibrated_confidence` | 真偽 | はい | 校正済みの`confidence`を返せるか |
| `supports_batch` | 真偽 | はい | 複数要求をまとめて処理できるか |
| `supports_parallel_questions` | 真偽 | はい | 複数の質問を並列に扱えるか |
| `local_or_remote` | 列挙: `local`・`remote` | はい | 実行場所 |

### CandidateDecisionRequest（Coreが渡す要求）

| フィールド | 型 | 必須 | 意味 |
|---|---|---|---|
| `request_id` | 文字列（1〜128文字） | はい | 要求の識別子 |
| `snapshot_id` | 文字列（1〜128文字） | はい | 判断元の観測のID |
| `turn_id` | 文字列（1〜128文字） | はい | 判断の手番 |
| `decision_capability` | 列挙（`decision_capabilities`と同じ） | はい | 求める判断の種類 |
| `allowed_action_ids` | 文字列のタプル（1〜256件、重複なし） | はい | 応答してよい候補ID。ここに無い候補は返せない |
| `goal` | 文字列（0〜200文字） | いいえ | 目的の短い表示 |
| `deadline_ms` | 整数（1〜60000） | はい | 応答期限（ミリ秒） |
| `strategic_prior_id` | 文字列（0〜128文字） | いいえ | 戦略priorの参照ID（値そのものは持たない） |

自由座標（`x`・`y`など）のフィールドは持ちません。`from_dict()`は未知のキーを拒否するため、座標を含む入力は境界で止まります。

### CandidateDecisionResult（Providerが返す応答）

| フィールド | 型 | 必須 | 意味 |
|---|---|---|---|
| `request_id` | 文字列 | はい | 対応する要求のID（要求と一致が必要） |
| `snapshot_id` | 文字列 | はい | 要求のsnapshotと一致が必要 |
| `turn_id` | 文字列 | はい | 要求のturnと一致が必要 |
| `provider_id` | 文字列 | はい | 応答したProviderのID（`ProviderCapability`と一致が必要） |
| `selected_action_id` | 文字列 | はい | 選んだ候補。`allowed_action_ids`の要素であること |
| `probability_by_action` | 文字列→浮動小数の辞書 | いいえ | 候補ごとの確率。`supports_probability_distribution`が真の時だけ可 |
| `confidence` | 浮動小数（0〜1） | いいえ | 確信度 |
| `confidence_calibrated` | 真偽 | はい | `confidence`が校正済みか。真は`supports_calibrated_confidence`が真の時だけ可 |
| `reason` | 文字列（0〜200文字） | いいえ | 文章の理由。無くてよい |
| `latency_ms` | 浮動小数（0以上・有限） | はい | 観測した応答時間。`deadline_ms`を超えると拒否 |

### 検証関数

- `validate_result(capability, request, result) -> None`: 下記の拒否規則を順に検査し、違反があれば`DecisionContractError`を送出します。
- `to_action_decision(capability, request, result) -> ActionDecision`: 内部で`validate_result`を行い、通った場合だけ`selected_action_id`・`reason`（無ければ空文字）・`provider_id`・`snapshot_id`を`ActionDecision`へ写します。結果の`probability`や`confidence`は`ActionDecision`に入れません（記録は別の経路）。

## 処理の流れ

1. Providerは`ProviderCapability`を宣言します（`to_dict()`でJSON化、`from_dict()`で読み込み）。
2. Coreは`CandidateDecisionRequest`を作ります（`from_decision_context()`で`DecisionContext`から作れます）。
3. Providerは要求を受けて`CandidateDecisionResult`を返します。
4. Coreは`validate_result()`で検査します。失敗なら実行せず、拒否として記録します（#526）。
5. 成功なら`to_action_decision()`で`ActionDecision`にし、既存の`DecisionVerifier`を通します。Verifierを通らない限り実行しません。

## 上限

| 項目 | 上限 | 超過時 |
|---|---|---|
| `allowed_action_ids`の件数 | 256件 | 要求の生成で拒否 |
| 候補ID・snapshot・turn・request・provider_id・model_versionの長さ | 128文字 | 拒否 |
| `goal`・`reason` | 200文字 | 拒否 |
| `deadline_ms` | 1〜60000 | 範囲外は拒否 |
| `probability_by_action`の件数 | 256件（候補数を超えない） | 拒否 |
| 確率の合計の誤差 | 1e-6以内 | 拒否 |

## 拒否規則（失敗時の扱い）

Coreは拒否された応答を実行しません。拒否は`DecisionContractError`の`code`で区別します。

| 規則 | `code` |
|---|---|
| 要求の`request_id`・`snapshot_id`・`turn_id`が一致しない | `stale_or_mismatched_binding` |
| 選んだ候補が`allowed_action_ids`に無い | `action_not_allowed` |
| `probability_by_action`のキーが候補に無い | `probability_key_not_allowed` |
| 確率が有限でない・0未満・1超 | `probability_out_of_range` |
| 確率の合計が1から1e-6を超えてずれる | `probability_sum_mismatch` |
| `probability_by_action`を、能力が無いのに返した | `capability_mismatch` |
| `confidence_calibrated`が真なのに、能力が無い | `capability_mismatch` |
| 要求の判断種類を、Providerが宣言していない | `capability_mismatch` |
| `provider_id`が能力と一致しない | `capability_mismatch` |
| `latency_ms`が`deadline_ms`を超える | `deadline_exceeded` |
| 数値が有限でない・型が違う（真偽値を数値として扱うなど） | `invalid_value` |
| 未知のキー（自由座標を含む） | `unknown_field` |
| 上限超過 | `limit_exceeded` |

失敗時の扱いは、ゲームの操作を行わず、判断を無効として記録することです。安全側の既定値は「動作しない」です。

## 受入条件と試験

| 受入条件（Issue #525） | 試験（`tests/test_decision_provider_contract.py`） |
|---|---|
| non-LLM Providerが自然言語`reason`なしでcandidate-only返答できる | `test_deterministic_result_without_reason_is_accepted`・`test_classifier_result_without_reason_is_accepted` |
| 共通Resultがconfidence・確率分布・provenanceを適切に表せる | `test_probability_distribution_is_accepted_when_supported`・`test_probability_rejected_when_capability_lacks_it`・`test_calibrated_confidence_requires_capability`・`test_provider_kind_round_trip_for_all_kinds`（provider_id・model_versionを含む往復） |
| 各ActionがVerifier/Safetyのallowsetへ戻る | `test_to_action_decision_keeps_selected_action_for_verifier`・`test_candidate_outside_allowed_is_rejected`・`test_probability_key_outside_allowed_is_rejected` |
| 古いsnapshot・turnを拒否 | `test_stale_snapshot_is_rejected`・`test_mismatched_turn_is_rejected` |
| 期限超過を拒否 | `test_latency_over_deadline_is_rejected` |
| 自由座標・未知キーを拒否 | `test_unknown_field_such_as_coordinates_is_rejected` |
| 数値の境界（NaN・負・1超・合計のずれ） | `test_nan_negative_and_over_one_probability_are_rejected`・`test_probability_sum_mismatch_is_rejected` |
| 上限（候補数・長さ・deadline） | `test_allowed_ids_duplicates_and_limits_are_rejected`・`test_deadline_out_of_range_is_rejected`・`test_freeform_reason_is_optional_and_bounded` |
| provider種別ごとの往復（4種） | `test_provider_kind_round_trip_for_all_kinds` |
| `DecisionContext`からの要求生成 | `test_request_from_decision_context_uses_snapshot_and_allowed_ids` |

## 代替案と不採用理由

- `ActionDecision.reason`を任意にする: 既存の11ファイルと履歴の記録形式に影響します。本Issueでは既存の型を変えず、変換で橋渡しします。
- `reason`にダミー文を入れる: 禁止事項の回避になるため採用しません。空文字は既存Verifierで`caution`になります。
- #447 v2の`DecisionResult`を先に作る: #447・#522は未実装です。本型を正本として、後で#522が再利用する方針にしました。

## テスト方針

- 単体試験は`tests/test_decision_provider_contract.py`に置きます。Pipeline・実機・外部Providerは使いません。
- 往復試験は、4種のProvider種別それぞれで`to_dict()`→`from_dict()`の結果が元と等しいことを確かめます。

## 範囲外・残件

- #526: Pipelineへの配線、`DecisionVerifier`へ渡す経路、空の`reason`を`caution`のまま扱うか拒否するかの判断。
- #161: Routerによる選択（latency・capability・confidenceの利用）。
- #162: Background LLM結果の束縛（snapshot・TTL）。
- #447・#522: Inference Task v2の全体。本型を`DecisionResult`の正本として参照します。
- `score`・`binary_gate`の専用の結果形。現時点は`probability_by_action`で表します。
- 校正（calibration）の計測方法は本Issueでは定めません。
