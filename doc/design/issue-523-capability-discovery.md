# Issue #523 InferenceTask v2のCapability DiscoveryとTask/Result Boundary Validator

Spec-Status: PARTIAL（Providerの能力宣言、送信前の検査、受信後の検査、決定論的な選択を実装します。Provider Adapter・Pipelineへの配線・Remote Consentの本体・Batch/Streamの要求形式・Privacy区分の結果への付与は未実装です）。
Depends-On: #447（親）、#522（InferenceTask v2の要求と型付き結果。マージ済み・再利用します）、#525（判断の結果。再利用します）。
Decision-Gaps: (1) 能力宣言の形式は#219の学習用Manifestとは別の型にします（#219は学習機能の依存を宣言する仕組みで、推論Providerの入力・出力型は扱いません）。(2) Remote Consentは#226が未実装のため、許可を引数で注入し既定は拒否にします。(3) 数値の上限（p95・次元など）はProviderが宣言する値を使い、Coreは固定値を持ちません。(4) 結果に書く出所・privacy区分は#522に項目が無いため、本PRでは検査対象にしません（残件）。
Last-Checked: 2026-12-27
Parent: #447。関連: #522（要求と結果の型）、#525（判断契約）、#219（完了済みの学習Manifest。別概念）、#220（完了済みのResolver。別概念）、#226（Remote Consent・OPEN）、#448（ResourceRef本体・OPEN）、#161（Router・OPEN）。

## 要約

- 目的: Providerが何を受け付け何を返せるかを機械可読な宣言にし、要求を送る前と結果を受け取った後に、互換性と境界を検査します。
- 結論1: 宣言は`inference_capability/v2`という版付きの型にします。未知の版・未知の項目・未知の列挙値は拒否します（fail closed）。
- 結論2: 送信前の検査は時計・GPU検出・ネットワークに触れません。文脈（現在の世代、GPUの許可、Remote Consentの許可）は引数で受け取ります。
- 結論3: 互換性がないProviderは理由コード付きで除外し、別の型へ読み替えたり近い能力へ落としたりしません。
- 結論4: 受信後は#522の`validate_result_v2`を先に呼び、その後に宣言との照合（Provider・出力型・マスク形式・件数・次元・期限・世代）を行います。

## 利用者の操作

利用者の操作はありません。Provider Adapterの作者とCoreの呼び出し側が、宣言・要求・結果を型でやり取りします。

## 現状調査

| 対象 | 状態 | 扱い |
|---|---|---|
| #522 `inference_task_v2.py`・`inference_result_v2.py` | マージ済み。`TaskKind`・`OutputKind`・`InputKind`・`PrivacyClass`・`TASK_OUTPUT`・`validate_result_v2`を提供 | 再利用し、変更しない |
| #525 `decision_provider_contract.py` の `ProviderCapability` | 判断Providerの宣言。`DecisionCapability`等を持つ | 判断用の宣言として残し、変更しない。推論v2の宣言とは別の型にする |
| #219 Capability Manifest（`learning.py`の`LearningCapabilityManifest`） | 完了済み。学習機能の依存を宣言する | 推論の入力・出力型を持たないため再利用しない（Decision-Gaps (1)） |
| #220 Composition Resolver | 完了済み。Capabilityから機能Providerを選ぶ | 推論の型検査とは別の層。本PRでは接続しない |
| #226 Remote Consent | OPEN。`consent_store.py`にRemote向けの許可は無い | 許可を引数で注入し、既定は拒否（Decision-Gaps (2)） |
| #448 ResourceRef本体 | OPEN | #522の最小型のまま使う |

## 対象範囲

- 追加: `src/ai_game_player/inference_capability_v2.py`（能力宣言、文脈、送信前の検査、受信後の検査、Providerの選択）。
- 追加: `tests/test_inference_capability_v2.py`（fakeの宣言のみを使う。ネットワーク・GPU・時計を使わない）。
- 追加: 本設計書、`doc/verification/issue-523-capability-discovery.md`、`doc/verification/README.md`と`doc/versions.md`への各1項、`generated/`の再生成。
- 対象外: v1（`inference_provider/v1`）の変更、#522・#525の型の変更、Provider Adapter、Pipelineへの配線（#526）、Remote Consentの本体（#226）、ResourceRefの取得（#448）、Batch・Streamの要求形式、JSON Schemaファイル。
- 保存箇所: 新しい保存箇所は作りません。宣言は呼び出し側がメモリ上で扱うため、data_inventoryへの登録は不要です。

## 能力宣言（InferenceCapabilityV2）

| フィールド | 型 | 必須 | 意味 |
|---|---|---|---|
| `schema` | 固定文字列 `inference_capability/v2` | はい | 版の識別 |
| `schema_version` | 整数 2 | はい | 版 |
| `provider_id` | 文字列（1〜128文字） | はい | Providerの識別。結果の`provider_id`と一致させる |
| `task_kinds` | 配列（1件以上） | はい | 受け付けるtask kind（標準の列挙またはext形式） |
| `output_kinds` | 配列（1件以上） | はい | 返せる結果型。標準のtask kindは#522の`TASK_OUTPUT`と矛盾してはならない |
| `input_kinds` | 配列（1件以上） | はい | 受け付ける入力の種類 |
| `media_types` | 配列（0〜32件） | はい | 受け付けるResourceRefのmedia type（完全一致） |
| `mask_formats` | 配列（0〜3件）。`mask_ref`・`polygon`・`rle`の部分集合 | はい | 返せるマスクの形式 |
| `coordinate_space` | 固定文字列 `normalized_xyxy` | はい | 座標の系。他の値は拒否 |
| `max_inputs` | 整数 1〜16 | はい | 入力の件数の上限（#522の上限以下） |
| `max_candidates` | 整数 1〜256 | はい | 候補集合・class集合の件数の上限 |
| `max_results` | 整数 1〜256 | はい | 検出・マスクの件数の上限 |
| `max_text_chars` | 整数 1〜8000 | はい | テキスト入力の上限 |
| `max_vector_dim` | 整数 1〜8192 | はい | 埋め込みの次元の上限 |
| `max_deadline_ms` | 整数 1〜60000 | はい | 受け付ける期限の上限（#525と同じ範囲） |
| `p95_latency_ms` | 整数 0〜3600000 | はい | 応答時間のp95。これより短い期限の要求は受け付けない |
| `requires_gpu` | 真偽 | はい | GPUを使うか。使う場合は文脈のGPU許可が必要 |
| `location` | 列挙 `local`・`remote` | はい | 実行場所 |
| `privacy_classes` | 配列（1〜3件、重複なし） | はい | 扱えるprivacy区分。宣言に無い区分の要求は拒否 |
| `supports_batch` | 真偽 | はい | まとめ処理の可否（宣言のみ。要求の形式は未実装） |
| `supports_stream` | 真偽 | はい | 逐次応答の可否（宣言のみ） |

宣言の検査: 版の違い・未知の項目・未知の列挙値・ext形式でない拡張kind・`TASK_OUTPUT`と矛盾する出力・空の集合・`True`を数値とみなす値（bool）・NaN・無限大を拒否します。`to_dict`は`json.dumps(allow_nan=False)`で往復できる形にします。

## 文脈（InferenceContextV2）

| フィールド | 既定 | 意味 |
|---|---|---|
| `session_id`・`frame_id`・`turn_id` | None | 現在の世代。要求・結果がこれらを持つ時に一致を確かめる |
| `allow_gpu` | False | GPUを使う宣言のProviderを受け付けるか |
| `remote_consent` | False | Remoteへの送信の明示許可（#226の代わり）。既定は拒否 |

## 送信前の検査（check_request_v2）

処理の順序は次のとおりです。最初に失敗した理由のコードで拒否します。

| 順 | 検査 | 失敗コード |
|---|---|---|
| 1 | task kindが宣言にあるか（完全一致。近い種類への読み替えはしない） | `unsupported_task_kind` |
| 2 | desired_outputが宣言の`output_kinds`にあるか | `unsupported_output` |
| 3 | 入力の種類がすべて宣言にあるか | `unsupported_input` |
| 4 | resource_refのmedia typeが宣言にあるか | `unsupported_media_type` |
| 5 | 入力件数・候補件数・テキスト長・期限が上限内か | `limit_exceeded` |
| 6 | 期限がp95より短くないか | `deadline_too_short` |
| 7 | 要求の束縛（session・frame・turn）が文脈の現在値と一致するか（要求が束縛を持つ時だけ） | `stale_binding` |
| 8 | `requires_gpu`の宣言に対して文脈のGPU許可があるか | `gpu_not_allowed` |
| 9 | 要求のprivacy区分がすべて宣言にあるか | `privacy_not_allowed` |
| 10 | Remoteの場合、local_onlyを含む要求は許可があっても拒否する | `privacy_not_allowed` |
| 11 | Remoteの場合、文脈のRemote許可があるか | `remote_consent_required` |

- 宣言が無い・空の集合のProviderは、どの要求にも互換としません（fail closed）。
- 互換でない時は`DecisionContractError`を送り、`code`で拒否の理由を区別します。Providerの選択では`select_providers_v2`がその例外を捕まえて理由を集めます。

## Providerの選択（select_providers_v2）

- 入力: 要求、宣言の列、文脈。宣言の`provider_id`が重複すれば例外にします。
- 処理: `provider_id`の順に並べ、各宣言を`check_request_v2`で検査します。
- 戻り値: 互換なProviderの`provider_id`の列と、除外したProviderの`(provider_id, reason)`の列。
- 互換が無い時は空の列を返します。不適合なProviderへ落とす（fallback）ことはしません。

## 受信後の検査（check_result_v2）

1. `validate_result_v2(request, result)`を先に呼びます（task_id・出力型・frame/turn/session・class・候補・判断の束縛）。
2. 結果の`provider_id`が宣言と一致するか（`result_provider_mismatch`）。
3. 出力型が宣言の`output_kinds`にあるか（`unsupported_output`）。
4. マスクの形式（mask_ref・polygon・rle）が宣言の`mask_formats`にあるか（`unsupported_mask_format`）。宣言に無い形式のマスクを返すVLMは、SEGMENTの結果として受け付けません。検出や分類を領域へ暗黙に昇格しません。
5. 検出・マスクの件数が`max_results`以下か、埋め込みの次元が`max_vector_dim`以下か（`limit_exceeded`）。
6. 結果の`latency_ms`が要求の`deadline_ms`以下か（要求に期限が無ければ宣言の`max_deadline_ms`）（`result_latency_exceeded`）。
7. 文脈が現在の世代を持つ時、結果の`frame_id`・`turn_id`が一致するか（`stale_result`）。古いframeの結果はActionへ進めません。

判断の結果を含め、結果はActionへ直接変換しません。Actionへ進むのは#522の`DecisionResult`が包む#525の判断だけで、その経路は既存の`to_action_decision`の1本です。

## 拒否規則

- すべての拒否は`DecisionContractError`（#525）を使い、`code`で理由を区別します。
- 版の不一致・未知の項目・未知の列挙値は、宣言の読込時に拒否します（`unsupported_version`・`unknown_field`・`invalid_value`）。
- 不正なmask・bboxは#522の型の構築時に拒否されます（既存の試験で確かめます）。
- 拒否された要求は送信しません（呼び出し側の責務）。

## 試験

試験は`tests/test_inference_capability_v2.py`に置きます。すべてfakeの宣言とfakeの結果を使い、ネットワーク・GPU・時計を使いません。

- 宣言のroundtrip（`allow_nan=False`）、未知の版・未知の項目・未知の列挙値・bool数値・NaN・`TASK_OUTPUT`との矛盾の拒否。
- 能力不足（task kind・出力型・入力・media type）の各負例が、送信前の検査で拒否されること。
- 上限超過（入力・候補・テキスト・期限）、期限がp95より短い場合の拒否。
- 束縛の不一致（古いframe）による`stale_binding`。
- GPUの既定拒否、Remoteの既定拒否、local_onlyのRemote送信の拒否（許可があっても）。
- 空の宣言・宣言の重複。
- 選択が`provider_id`順で決定論的であること、全滅時に不適合なProviderへ落ちないこと（fallbackの負例）。
- 受信後: Provider不一致、宣言に無いマスク形式（SEGMENTの暗黙の昇格）、件数・次元の上限、期限超過、古い結果。
- 受信後の検査を通った結果でも、分類・検出・領域・埋め込み・テキストの結果に`as_candidate_result`も`to_action_decision`も無いこと。

## Method Fidelity Matrix（元Issue #447 と実装の対応）

| #447の手法 | 本PRの扱い | 理由・残件 |
|---|---|---|
| Providerの能力をmachine readableに宣言する | 実装（`InferenceCapabilityV2`） | - |
| 宣言とv2の型（task kind・modalities・output）を整合させる | 実装（`TASK_OUTPUT`との矛盾を拒否） | #219の学習Manifestとは別の型（Decision-Gaps (1)） |
| 送信前にTaskとProviderの互換性を検査する | 実装（`check_request_v2`） | - |
| ResourceRefのmedia typeとcoordinate spaceの検査 | 実装（media typeの完全一致、座標系の固定値） | ResourceRefの本体は#448（OPEN） |
| session・frame・turnの世代（stale generation）の検査 | 実装（送信前と受信後） | - |
| time budget（期限）の検査 | 実装（上限・p95・受信後の超過） | 実測のp95の取得は未実装（宣言の値を使う） |
| Remote consentの明示許可がなければ拒否 | 代替: 許可を引数で注入し既定は拒否 | #226（OPEN）の本体は未実装。#226へ残す |
| Precision maskが返せないVLMをSEGMENTへ暗黙に昇格しない | 実装（宣言に無いマスク形式を拒否） | - |
| 結果の型・座標・入力世代・Privacy境界の検証 | 型・座標・世代は実装。Privacy境界は要求側のみ | 結果へのprivacy区分の付与は#522に無い（残件） |
| GPU/Remoteの自動有効化なし | 実装（既定拒否、引数の許可） | - |
| fake capabilityの試験 | 実装（ネットワーク・GPU・時計を使わない） | 実Providerでの接続試験は#526以降 |
| fallbackの負例 | 実装（互換なしの時は空の結果） | Routerによる選択（#161、OPEN）は未実装 |

## 代替案と不採用理由

- #219の学習Manifestを再利用: 推論の入力・出力・privacyを表せないため不採用。
- Remote Consentを既定で許可: 送信の境界を外すため不採用。
- 互換判定を戻り値で表す: 検査の途中で多くの拒否理由が起きるため、例外に理由コードを載せて1か所で集める形にしました。

## 残件

- #226: Remote Consentの本体（opt-inと実行時の検証）。
- #448: ResourceRefの本体（取得・Local Handle・Remote Blob）。
- #161: 能力・コスト・信頼度によるRouter（本PRの選択は決定論的な互換判定だけ）。
- 結果へのprivacy区分・出所の付与（#522の拡張）。
- Batch・Streamの要求形式（宣言の項目だけ持つ）。
- JSON Schemaファイル（Python型を正本とする）。
- 実測のp95（宣言の値を使う）。
