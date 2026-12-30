# Issue #239 Provider v1のHTTP Clientと参照Server（最小実装）

Spec-Status: PARTIAL（v1の全endpointをloopbackで送受信します。実行経路の置換と実LLMは未実装です）。
Depends-On: #174（v1契約）、#238（transport security）。後続: #240（Adapter適合試験）、#241（process管理）。
Decision-Gaps: (1) 本文を解析する前の失敗（認証・大きさ・JSON不正）の応答形はv1 schemaにありません。今回は`{"error": {...}}`にします。(2) child processのtoken寿命切れ後の再受け渡しは未定です。(3) manifest schemaのauth mode項目は足しません。
Last-Checked: 2026-12-28
Parent: #174。

## 要約

- 目的: v1のschemaを実際のHTTPで送受信し、timeout・cancel・errorの挙動を試験できるようにします。
- 方式: 標準ライブラリだけを使います。迷う入力はすべて拒否します。
- 範囲外: Coreの実行経路の置換、実LLM、vendor adapter、#226の同意gateへの配線。
- 実装: [契約の検査](../../src/ai_game_player/provider_v1_contract.py)、[schemaの写し](../../src/ai_game_player/provider_v1_schemas.py)、[Client](../../src/ai_game_player/provider_v1_client.py)、[参照Server](../../src/ai_game_player/provider_v1_server.py)。試験: [test_provider_v1_http.py](../../tests/test_provider_v1_http.py)。

## 構成

```mermaid
flowchart LR
    C[ProviderClient] -- HTTP と Bearer --> S[ReferenceProviderServer]
    S --> A[SessionTokenManager]
    S --> P[ReferenceDecisionProvider]
    C --> V[provider_v1_contract]
    S --> V
```

## 契約の検査

- `schemas/`はwheelに含まれず、`jsonschema`は開発依存です。そのため、実行時はschemaの写し（Pythonの辞書）を小さな解釈器で検査します。
- 写しと`schemas/inference_provider/v1`の一致は、試験で固定します。解釈器は未知のkeywordを拒否します。
- JSONは、重複キー、NaN・Infinity、不正なUTF-8、深すぎる入れ子を拒否します。
- 整数の欄は`1.0`のような小数表記も拒否します。schemaより厳しい点です。

## Server

- bindは`127.0.0.1`か`::1`だけです。
- すべてのendpointが認証を必要とします。処理の順は、認証、path、method、大きさ、本文、schemaです。
- 本文は`Content-Length`が必須です。`Transfer-Encoding`は拒否し、上限（既定1 MiB）を超える本文は読みません。
- 接続数の上限（既定16）と、要求を読み切る期限（既定10秒）を持ちます。
- 同時実行の上限（既定1）を超える推論は`rate_limited`です。期限切れやcancelの後も、providerが戻るまで枠は空きません。
- 期限は`constraints.deadline_ms`です。超えたら`status=timeout`、`deadline_exceeded`を返し、cancelの合図を出します。
- cancelは`request_id`と`trace_id`の両方が一致した実行中の推論だけを受け付けます。
- 実行中の`request_id`と同じ要求は拒否します。
- providerの結果は、送る前にschemaで検査します。`allowed_action_ids`外は`schema_violation`です。
- request line、header、例外の本文はlogへ出しません。

| 状況 | HTTP | 本文 |
|---|---|---|
| 認証失敗 | 401 | `{"error": auth_failed}` |
| path不明 / method違い | 404 / 405 | `{"error": invalid_request}` |
| 長さ無し / 大きすぎる / JSON・schema不正 | 411 / 413 / 400 | `{"error": ...}` |
| 版の違う要求 | 400 | `{"error": unsupported_protocol}` |
| 検査を通った推論要求の結果（失敗を含む） | 200 | inference response v1 |

## token

- 親processがtokenを作り、子serverのstdinの1行目で渡します。引数、環境変数、URL、log、ファイルには書きません。
- #238の`SessionTokenManager`に、渡されたtokenを受け付ける`adopt`を足しました。長さと文字を検査します。
- 起動は`python -m ai_game_player.provider_v1_server`です。stdoutの1行目に`{"port": N}`を出し、stdinがEOFになると停止します。

## Client

- 接続前に`check_endpoint_url`を通します。base URLのpath・query・fragmentは拒否します。
- `http.client`を直接使います。proxyの環境変数は使わず、redirectは追いません。HTTPSは証明書を検証します。
- 期限は接続から応答の読み切りまでの合計です。推論は`deadline_ms`に1秒の余裕を足します。
- 応答の上限は1 MiBです。
- `remote_direct`の推論は、呼び出し側の`remote_authorizer`がTrueを返し、`remote_transmission_allowed=true`の場合だけ送ります。#226のgateはここへ配線します。
- 応答の`request_id`、`operation`、model、cancelの対象、`selected_action_id`を送った値と照合します。

| `outcome` | 意味 |
|---|---|
| `success` | schemaを通った成功 |
| `error` | serverが返したerror（`error_code`つき） |
| `timeout` | serverの期限切れ |
| `cancelled` | cancelされた |
| `client_timeout` | Client側の期限切れ |
| `transport_error` | 接続失敗、redirect |
| `invalid_response` | 壊れた応答、照合の不一致 |
| `rejected` | 送る前に拒否（要求が不正、同意なし、token無し） |

## Method Fidelity Matrix

| 項目 | 区分 | 内容 |
|---|---|---|
| health / capabilities / models / inference / cancel | 実物 | 127.0.0.1の実HTTPで試験します |
| schema検査 | 代替 | 写しと解釈器です。schemaとの一致と判定の一致を試験します |
| 認証 | 実物 | #238の`SessionTokenManager`を使います |
| tokenの受け渡し | 実物 | 子processのstdinで試験します |
| loopback限定のbind | 実物 | 非loopbackの拒否を試験します |
| IPv6（`::1`） | 実物（手動） | 2026-12-28にWindowsでhealthの往復を1回確認しました。自動試験はしません |
| deadline / cancel | 実物 | 試験のproviderは合図で止まります。止まらない処理の強制終了はしません |
| 要求の上限・接続の期限 | 実物 | 試験します |
| proxy・redirectの拒否 | 実物 | redirectは偽serverで試験します |
| HTTPS・remote_direct | 未検証 | 通信はしません。送る前の拒否だけを試験します |
| 推論 | 代替 | `ReferenceDecisionProvider`は先頭の候補を返します。LLMではありません |
| Coreの実行経路 | 未実装 | 置き換えません |

## 採用しなかった案

- `urllib`の利用: 環境のproxyとredirectの追跡で、tokenが第三者へ渡り得ます。
- 実行時の`jsonschema`依存: 配布の依存が増え、`schemas/`の同梱も必要になります。
- schemaの`.json`を同梱の資産にする案: 写しが同じく二重になり、package-dataとdata inventoryの項目が増えます。

## 試験

`python -m unittest tests.test_provider_v1_http`で実行します。通信は127.0.0.1の一時portだけです。起動したserverと子processは、試験の中で止めます。
