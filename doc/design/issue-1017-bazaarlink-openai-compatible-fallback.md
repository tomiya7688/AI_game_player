# Issue #1017 BazaarLink（OpenAI互換）フォールバック接続口を、既定無効・無料枠のみで用意する

- Spec-Status: READY
- Depends-On: #568（外部エージェント登録契約）、#226（同意の強制）、#806（送信データのclass）、#870（判断機の層の宣言）
- Decision-Gaps: なし（既定無効・無料枠のみ・課金なしは利用者の指示で確定）
- Parent: #443（Claude CLI判断機のフォールバック候補の節を実装可能にしたもの）

## 要約

- 目的: Claude CLIが使えない時（未ログイン、利用枠の上限）の代替として、BazaarLinkへ接続できる口を用意する。
- 状態: 設計のみ。実装は本設計の承認後に、サブエージェントで行う。
- 最終確認日: 2026-12-16
- 関連: [判断機の設計 #443](issue-443-claude-cli-judge.md)、[Inference Provider API v1](../architecture/inference_provider_api.md)、[Privacy Data Inventory](../architecture/privacy_data_inventory.md)

## 背景と目的

Claude CLI（haiku, low）が判断機の第一候補です。CLIが未ログイン、または利用枠の上限に達すると、判断機は止まります。そこで、代替として BazaarLink を接続できるようにします。

利用者は課金を望みません。そのため、本設計は次を守ります。

- 既定では呼び出しません。
- 無料枠のモデルだけを使います。
- 手元の開発では使いません。接続できること（口があること）を確保することが目的です。

## 現状調査

- Codex CLI（gpt-6-luna、medium、read-only、2026-12-12）に公式資料の調査を依頼しました。投稿（X）本文は取得できず、投稿固有の主張は確認していません。
- 公式資料（[API仕様](https://bazaarlink.ai/en/docs/api)、[モデル・無料枠](https://bazaarlink.ai/en/docs)、[モデル一覧・料金](https://bazaarlink.ai/en/docs/models-api)、[利用規約](https://bazaarlink.ai/en/terms)）による事実は次のとおりです。
  - 複数社のモデルを1つのAPIから呼べます。Chat CompletionsはOpenAI互換です。
  - 選択制の無料モデルには毎分（RPM）と1日の上限があります。上限後に有料へ切り替わる場合があります。無料運用では有料フォールバックを無効にする設定が必要です。
  - 有料モデルは公式価格相当ですが、チャージ時に手数料がかかります。
  - 入力は上流のモデル提供者へ送られます。成功した通常のリクエストは製品データとして保存しないとされていますが、失敗時や安全確認では入力の一部または全部を保持する場合があります。上流提供者ごとの利用条件は別です。
- 実装着手前の確認（2026-12-16、Codex CLI gpt-6-luna medium、read-only。根拠は公式ドキュメント）:
  - ベースURL: `https://api.bazaarlink.ai/v1`。Chat Completionsは `POST /chat/completions`（[公式APIドキュメント](https://bazaarlink.ai/en/docs)）。
  - 認証: `Authorization: Bearer <APIキー>`。
  - 無料モデルID（[無料モデル一覧](https://bazaarlink.ai/free)）は次の6件です。一覧は変わりうるため、許可リストとして設定ファイルで管理します。
    - `deepseek/deepseek-flash-free`、`qwen/qwen3.7-flash`、`stealth/glyph-cluster`
    - `reflection/beam-contributor`、`nvidia/nemotron-3.5-lightning-free`、`deepseek/deepseek-v4-flash-0731free`
  - 無料枠の上限: 無クレジット10 RPM・1日60 units、クレジットあり20 RPM・1日120 units（無料モデル一覧）。
  - 公式ドキュメントの別箇所には50/100 unitsの記載があり、食い違いが未解決です。そのため、保守的に低い方（10 RPM・1日50 units）を既定にします。
  - 有料への自動切替: 無料枠超過後、残高があれば有料で継続する仕組みがあります。無効化はリクエストヘッダ `X-Free-Fallback: false` です（[無料枠ルール](https://bazaarlink.ai/en/docs)）。APIキー側の設定名は未確認のため、ヘッダを毎回付けることで対応します。
- 既存の関連:
  - `src/ai_game_player/provider.py`、`ocr_provider.py` などの判断・OCRのプロバイダ実装。
  - [外部エージェント登録 #568](issue-443-claude-cli-judge.md)、`src/ai_game_player/external_agent_registration.py`、`external_agent_runner.py`（登録契約と実行部）。
  - Inference Provider API v1 の `OpenAI-compatible Adapter`（[アーキテクチャ](../architecture/inference_provider_api.md)）。Adapter の責務と、送信データの宣言（`privacy.may_transmit_off_device` と `declared_data_classes`）が定められています。

## 代替案と不採用理由

| 案 | 内容 | 採否 |
|---|---|---|
| A. Ollama経由の判断 | 手元でローカルモデルを動かす | 不採用。利用者の指示で、この環境は計算資源に余裕がないため。 |
| B. BazaarLinkを既定で有効 | 上限到達時に自動で有料も含めて呼ぶ | 不採用。課金が発生する。 |
| C. 無効のまま口だけ用意（本案） | 既定無効、無料枠のみ、同意必須 | 採用。接続可能性を残し、課金と送信を止める。 |
| D. ブラウザで利用する | Web画面から手動で使う | 不採用。判断機の自動化に組み込めない。 |

## 入出力

- 登録（#568）: `transport_kind` は `provider_api`（Kadoka が HTTPS で直接呼ぶ）。`deployment_kind` は `remote_direct`。`privacy.may_transmit_off_device` は `true`。
- 設定（非秘密）: 有効フラグ（既定 `false`）、ベースURL（公式で確認した値を記録）、モデルID（無料枠の許可リスト）、無料枠の上限（RPMと1日あたり、保守的な値）。
- 秘密: APIキーは環境変数から読みます。変数名は `BAZAARLINK_API_KEY` とし、設定ファイル・ログ・Git・トレースへ書きません。
- 入力: Claude CLI と同じ要約のみ（画像・画面の生データ・個人識別情報を含めません）。送信するclassは、実装時に `privacy.data_classes` へ列挙します。
- 出力: 既存の判断応答スキーマ（候補のaction_id以外を返さない）へ、そのまま検証して変換します。検証に失敗した応答は捨てます。

## 手順

1. 既定無効: 有効フラグが無い、または `false` の時は、ネットワークを呼ばず「無効」を返します。
2. 同意の確認: 送信前に、要求の `privacy.remote_transmission_allowed` が `true` であることを確認します（#226）。`false` または未指定なら呼びません。
3. 秘密の確認: `BAZAARLINK_API_KEY` が無ければ無効扱いにします。値は、呼出し直前にだけ読み、例外メッセージやログへ出しません。
4. 無料枠の確認: 要求するモデルは、許可リストにあり無料と確認済みのものだけにします。有料切替を無効にするヘッダ `X-Free-Fallback: false` は、リクエストごとに必ず付けます。許可リスト外は拒否します。
5. 上限の管理: 毎分と1日の回数を、プロセス内で数えます。上限に近づいたら呼ばず降格します。HTTP 429 などの上限超過応答では、再試行せず降格します。
6. 期限: 判断の期限（deadline）内に応答が無ければ、打ち切って降格します。遅れて届いた応答は採用しません（#568・#569の契約に従う）。
7. 降格: 無効・同意なし・秘密なし・上限・期限超過・検証失敗のいずれでも、判断機は既定の安全側（何もしない、またはlease期限切れの回復）へ落ちます。判断機の上位（#870）の宣言に従います。
8. ログ: 呼出しの事実（時刻・モデルID・結果の種類・要約のバイト数）だけを記録します。プロンプト本文・応答本文・キーは記録しません。

## テスト

| 受入条件 | 試験 |
|---|---|
| 既定（有効フラグ無し）では、ネットワークを一切呼ばない | `test_disabled_by_default_makes_no_network_call`（HTTP層をfakeに差し替えて呼出し0回を確認） |
| 同意が無い時は呼ばない | `test_no_consent_no_call` |
| キーが無い時は無効扱い。キーがログ・例外に出ない | `test_missing_key_disables_and_never_logs_key`、`test_key_never_in_exception_or_log` |
| 許可リスト外のモデルは拒否 | `test_non_allowlisted_model_rejected` |
| 有料切替を無効にする設定が毎回付く | `test_paid_fallback_disabled_on_every_request` |
| 上限超過・429で再試行しない | `test_rate_limit_demotes_without_retry` |
| 期限超過の遅延応答を採用しない | `test_late_response_after_deadline_discarded`（#568・#569と同じ方式） |
| 検証に失敗した応答を捨てる、候補外のaction_idを返さない | `test_invalid_response_discarded`、`test_action_id_outside_candidates_rejected` |
| 実ネットワークを使うテストは無い | CIでは loopback のfake HTTPサーバーだけを使う。実際の接続確認は利用者の手動操作（ネット接続を要するため、CIの対象外） |

## 完了条件

- 上記の試験がすべて通り、既定で無効であることが試験で確認されている。
- 設定の既定値（有効=false）、無料枠の許可リスト、ベースURLは、公式ドキュメントの確認日付きで記録されている（確認できない項目は未確認として明記）。
- 秘密（APIキー）は、Git・設定ファイル・ログのどこにも現れないことを、検査で確認している。
- 判断機（#443）のフォールバック順（Claude CLI → BazaarLink → 降格）が、設計書と実装で一致している。

## 範囲外・残件

- 実際のBazaarLinkへの接続確認（利用者の手動操作。ネット接続が必要で、CIでは行いません）。
- 上流提供者ごとの利用条件（データの保持・学習利用の扱い）は、規約の確認が必要です。本設計では、保持されうる前提で送信データを最小化するだけです。公式の記述を一次情報で再確認するまで、「保存しない」と断定しません。
- 投稿（X）の本文の確認は未了です。取得できなかったため、投稿固有の主張は扱いません。
- Ollama経由の判断（利用者の指示により対象外）。
- 課金が発生する利用（有料モデル、チャージ）は本設計の対象外です。

## 賢者ミスクへの寄与

本設計は判断機の代替経路（外部のLLM API）の口を定めるもので、観点の前提を直接は変えません。「人の入力に頼らない」の観点について、利用者が有効化するまでは呼出しせず、利用者の入力を判断や評価の命令として使わないことを、設計の制約として守ります。判断の中身は、既存の判断機（#443）と同じく、画面と操作結果を入力にする要約だけを送ります。ゲーム内部のメモリや座標表は送りません。
