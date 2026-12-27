# Issue #522 InferenceTask v2のRequestと型付きResultの版付きschema

Spec-Status: PARTIAL（Request・型付きResult・検証・JSON往復・拡張の保持を実装します。Provider Adapter・Capability Discovery・Pipelineへの配線・ResourceRefの本体・JSON Schemaファイルは未実装です）。
Depends-On: #447（親）、#174（Provider API v1。実装済み・変更しません）、#525（CandidateDecisionResult。実装済み・再利用します）、#448（ResourceRef本体。未実装）。
Decision-Gaps: (1) ResourceRefは#448の完成まで「id・media_type・任意のsha256」だけの最小型にします（取得処理は持ちません）。(2) JSON Schemaファイルは本PRでは作らず、Python型のfrom_dictを正本にします（残件）。(3) priorityの数値体系は未定のため、3段階の列挙にします。
Last-Checked: 2026-12-27
Parent: #447。関連: #525（判断契約）、Capability Discovery（親#447の範囲。#219は完了済みのCapability Manifestの仕組みで、v2の宣言は未実装）、#448（ResourceRef）。

# Issue #522 InferenceTask v2のRequestと型付きResultの版付きschema

## 要約

- 目的: 視覚・テキスト・判断のInferenceを、Vendorに依存しない1つのRequestと型付きResultで表します。Vendor固有の項目はCoreへ漏らしません。
- 結論1: v1（`inference_provider/v1`、`decision_provider_contract.py`）は変更しません。v2は新しい2モジュールに置きます。
- 結論2: 判断の結果は#525の`CandidateDecisionResult`を再利用し、二重のschemaを作りません。
- 結論3: 検出・領域・埋め込み・テキストの結果は、Actionへ変換する手段を持ちません。Actionへ進むのは判断結果（decision）だけで、その経路は既存の`to_action_decision`（#525）の1本です。
- 結論4: 版は`schema`の文字列と`schema_version`（整数2）で表します。欠落・別の版・未知のトップレベル項目は拒否します。

## 利用者の操作

利用者の操作はありません。Providerの作者とCoreの呼び出し側が、このモジュールの型で要求と結果をやり取りします。

## 現状調査

| 対象 | 状態 | 扱い |
|---|---|---|
| `schemas/inference_provider/v1/` | v1のJSON Schema。変更しない | 対象外 |
| `decision_provider_contract.py`（#525） | `CandidateDecisionRequest`・`CandidateDecisionResult`・`to_action_decision`を提供 | 結果を再利用し、変更しない |
| `ResourceRef`（#448） | 本体は未実装（OPEN） | 最小型を新設し、残件とする |
| 共通の上限 | `MAX_CANDIDATES=256`・`MIN/MAX_DEADLINE_MS` | 同じ値を再利用する |
| 行数上限 | `tools/check_file_size.py` の1000行 | 2モジュールに分ける |

## 対象範囲

- 追加: `src/ai_game_player/inference_task_v2.py`（版・列挙・ResourceRef・Request・入力・検査）。
- 追加: `src/ai_game_player/inference_result_v2.py`（5種の結果と判断の結果の包み・`validate_result_v2`）。
- 追加: `tests/test_inference_task_v2.py`。
- 追加: 本設計書、`doc/verification/issue-522-inference-task-v2.md`、`doc/versions.md`への1項、`generated/`の再生成。
- 対象外: v1の変更、Adapter、Capability Discovery（親#447の範囲）、Pipeline・Safety Guardへの配線、ResourceRefの取得、JSON Schemaファイル、Consent・privacyの強制（別Issue）。

## Task kindと結果型の対応

| task kind | desired_output | 備考 |
|---|---|---|
| TEXT_CLASSIFY | classification | 候補class集合を渡せる |
| TEXT_EMBED | embedding | |
| TEXT_RERANK | classification | ラベルを順位順に並べ、scoreを付ける |
| TEXT_EXTRACT | text | `structured_fields`を使う |
| TEXT_REASON | text | |
| IMAGE_CLASSIFY | classification | 候補class集合を渡せる |
| OBJECT_DETECT | detection | |
| IMAGE_SEGMENT | segmentation | |
| OCR | text | 読んだ文字を`text`に入れる |
| IMAGE_EMBED | embedding | |
| IMAGE_DESCRIBE | text | |
| VISUAL_QUESTION_ANSWER | text | 名称はこの綴りに統一する（#447本文の略称VQAは同じ意味） |
| CANDIDATE_DECISION | decision | 許可候補から1つ選ぶ |
| SCORE_CANDIDATES | decision | `probability_by_action`で表す |
| BINARY_GATE | decision | `probability_by_action`で表す |
| PLAN | text | Actionへ直結しない |
| STRUCTURED_REASONING | text | Actionへ直結しない |

拡張kindは`ext:<namespace>.<name>`の形だけ受け付けます。結果は上の6種のどれかで、desired_outputで型を指定します。

## 入出力

### InferenceTaskRequest（要求）

| フィールド | 型 | 必須 | 意味 |
|---|---|---|---|
| `schema` | 固定文字列 `inference_task/v2` | はい | 版の識別 |
| `schema_version` | 整数 2 | はい | 版 |
| `task_id` | 文字列（1〜128文字） | はい | 要求の識別。結果の`task_id`と一致させる |
| `task_kind` | 列挙またはext形式 | はい | 上の対応表 |
| `inputs` | 入力の配列（0〜16件） | はい | 下の入力種類 |
| `options` | 文字列キーの辞書（0〜32件）。値は真偽・整数・有限の数・文字列 | いいえ | 実行の設定 |
| `desired_output` | 列挙: classification・detection・segmentation・embedding・text・decision | はい | 期待する結果型 |
| `deadline_ms` | 整数 1〜60000 | いいえ | 応答期限（#525と同じ範囲） |
| `priority` | 列挙: background・normal・urgent | いいえ | 優先度（数値体系は未定） |
| `session_id`・`frame_id`・`turn_id` | 文字列（1〜128文字） | いいえ | 束縛。判断の結果では`frame_id`を`snapshot_id`、`turn_id`を`turn_id`へ対応させる（`frame_id`必須） |
| `provenance` | `requester`（1〜128文字）・`source`（0〜128文字）・`parent_task_id`（任意） | はい | 出所 |
| `privacy_class` | 列挙の空でない重複なし集合: public・local_only・user_private | はい | 扱いの区分（強制は別Issue） |
| `extensions` | `namespace.name`形式の鍵（0〜8件）。値は整数・有限の数・文字列・JSON配列・辞書 | いいえ | 名前空間付きの拡張。読まれなくても保持する |

### 入力（InputItem）

| kind | value | 上限・検査 |
|---|---|---|
| `inline_text` | 文字列 | 8000文字以内、空不可 |
| `structured` | JSON互換の辞書 | シリアライズ後16KiB以内、NaN・無限大を拒否 |
| `resource_ref` | `ResourceRef`（`resource_id`・`media_type`・任意の`sha256`） | `sha256`は64桁の16進 |
| `candidate_set` | 許可候補IDの一意な集合 | 256件以内 |
| `class_set` | class名の一意な集合 | 256件以内 |
| `roi_ref` | `[x1, y1, x2, y2]`（0〜1の正規化座標、`x1<x2`・`y1<y2`） | 4要素 |
| `previous_result_ref` | 結果の`result_id` | 128文字以内 |

### 結果（5種の型付き結果と判断の結果）

共通項目: `result_id`・`task_id`・`provider_id`・`model_id`（任意）・`model_version`（任意）・`latency_ms`（0以上・3600000以下の有限の数）・`confidence`（任意・0〜1）・`confidence_calibrated`（真偽）・`frame_id`・`turn_id`・`session_id`（任意）・`provenance`・`warnings`（0〜8件、各200文字以内）・`extensions`。

| 型 | 中身 | 検査 |
|---|---|---|
| ClassificationResult | `labels`・`scores` | 同じ長さ。scoreは0〜1。labelは一意。候補class集合がある時は含まれること |
| DetectionResult | `objects`（class・bbox・score） | 256件以内。bboxは正規化座標で`x1<x2`・`y1<y2` |
| SegmentationResult | `masks`（class任意・score・geometryはmask_ref・polygon・rleの**ちょうど1つ**） | polygonは4096点以内、RLEは65536件以内で0以上の整数、mask_refはresource_id |
| EmbeddingResult | `inline_vector`または`vector_ref`の**ちょうど1つ**・`dimension`・`metric_hint` | inline_vectorは`dimension`と長さが一致し8192以内、有限の数。metric_hintは cosine・dot・l2・none |
| TextResult | `text`・`structured_fields`（任意） | 8000文字以内、structured_fieldsは16KiB以内 |
| DecisionResult | `meta`と`decision`（#525の`CandidateDecisionResult`）。両者の値は生成時に一致を検査 | `decision.request_id`が`task_id`、`snapshot_id`が`frame_id`、`turn_id`が一致すること。選んだIDと確率のキーは候補集合の中であること |

DecisionResultの扱い: 共通項目（`meta`）と包んだ`decision`は同じ値（task_id・provider_id・latency_ms・confidence・calibrated・frame・turn）を持ちます。生成時に一致を検査し、食い違う値は拒否します（JSONでは両方に出るため、読む側は同じ値を期待できます）。

## 処理の流れ

1. `InferenceTaskRequest.from_dict`が版・未知の項目・型・範囲を検査し、要求を作ります。
2. Providerは`InferenceResult`を返します。
3. `validate_result_v2(request, result)`が、task_id・結果型・desired_outputの一致、class・候補の包含、判断の束縛を検査します。
4. 判断の結果だけ`as_candidate_result()`で#525の`CandidateDecisionResult`を取り出し、Coreは既存の`to_action_decision`へ渡します。Vision・テキスト・埋め込みの結果にはこの経路がありません。

## 上限

| 項目 | 上限 |
|---|---|
| 入力件数 | 16 |
| 候補・class・検出・マスクの件数 | 256 |
| options | 32 |
| extensions | 8 |
| warnings | 8 |
| 文字列（ID） | 128文字 |
| テキスト | 8000文字 |
| structured | 16KiB |
| polygon | 4096点 |
| RLE | 65536件 |
| 埋め込み次元 | 8192 |
| 期限 | 1〜60000 ms |

## 拒否規則（失敗時の扱い）

- `ValueError`系は使わず、`DecisionContractError`（#525）を共通の例外として使います（コードで理由を区別するため）。
- 拒否: 版の欠落・別の版、トップレベルの未知項目、bool・NaN・無限大を数値として渡す、範囲外の確率・score・bbox・座標、排他指定の0個と2個、上限超過、拡張の鍵の形式違い、未知のtask kind（ext形式以外）、desired_outputと結果型の不一致、候補・classの集合外の値、task_idの不一致。
- 拒否された結果は実行しません（呼び出し側の責務）。

## 受入条件と試験

試験は`tests/test_inference_task_v2.py`に置きます。

- 全task kindを列挙し、対応表どおりのdesired_outputと結果型を通す（subTest）。対応表に無いkindを追加すると失敗する。
- Requestと各結果のroundtrip（`to_dict`→`json.dumps(allow_nan=False)`→`from_dict`）。
- 拡張キーがroundtripで保持され、未知の`ext:`kindを受け付ける。
- 上限（入力・候補・検出・polygon・RLE・次元・文字数）の境界。
- 不正値・範囲外・NaN・bool数値・排他指定・版違い・未知トップレベル項目の拒否。
- 判断の結果の束縛（request_id・snapshot_id・turn_id・候補集合）。
- Vision・テキスト・埋め込みの結果に`as_candidate_result`も`to_action_decision`も無いこと（Action直結の防止）。

## 代替案と不採用理由

- 単一の汎用dict: 型の検査ができないため不採用。
- 結果型ごとにschemaを作る: 判断の結果は#525と二重になるため不採用。
- v1へのフィールド追加: v1の互換を壊すため不採用。

## 範囲外・残件

- #448: ResourceRefの完全な型（取得・Local Handle・Remote Blob）。本PRは最小型のみ。
- Capability Discovery（supported task kinds・入力・出力型の宣言）。親#447に残し、#219（完了済み）の仕組みとの対応も親で扱う。
- JSON Schemaファイル（`schemas/inference_task/v2/`）。本PRはPython型を正本とする。
- Provider Adapter（v1→v2のbridgeを含む）、Pipelineへの配線（#526）、Consent・privacyの強制、streaming、batchの要求形式。
- priorityの数値体系、校正（calibration）の計測方法。
