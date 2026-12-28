# Issue #238 Provider APIのtransport security（session認証・redaction・HTTPS検査）

Spec-Status: PARTIAL（契約と検査を実装します。HTTPサーバー・クライアントは#239で実装し、実行経路へは未配線です）。
Depends-On: #174（Provider API v1）。後続: #239（Client/参照Server）、#240（Adapter適合試験）。
Decision-Gaps: (1) v1のmanifest schemaへauth modeの項目を足すか（今回はschemaを変えません）。(2) 寿命の既定値3600秒の妥当性（実サーバーで未確認）。(3) token寿命切れ後の再受け渡し。
Last-Checked: 2026-12-28
Parent: #174。関連: #123、#175、#806。

## 要約

- 目的: 同じPCの別processからの無断requestを拒否し、秘密をlogへ出さず、remoteをHTTPSへ制限する契約を決めます。
- 結論1: 認証の版は`kadoka.inference.transport-auth/1`です。未知の版・未知のキー・未知のmodeは拒否します。
- 結論2: 認証失敗は、理由にかかわらず同じ応答（HTTP 401、`auth_failed`、再試行不可）を返します。理由コードは内部だけで使います。
- 結論3: 平文HTTPは、IPリテラルのloopbackだけに許します。
- 実装: [provider_transport_security.py](../../src/ai_game_player/provider_transport_security.py)。試験: [test_provider_transport_security.py](../../tests/test_provider_transport_security.py)。

## 問題と目標

localhostのHTTPだけでは、同じPCの別processが推論サービスを呼べます。
また、remoteへ平文で送ると、判断の文脈と資格情報が漏れます。
外部通信なしで試験できる契約を先に固定し、#239のサーバーとクライアントが同じ規則を使えるようにします。

## 認証mode

| mode | 意味 | 使えるdeployment |
|---|---|---|
| `session_bearer` | この起動で生成したsession token | `bundled_local`、`local_external` |
| `external_bearer` | hostが別の経路で用意した資格情報 | `remote_direct`、`local_external` |
| `none` | 認証なし | `local_external`だけ |

`bundled_local`は`session_bearer`以外を拒否します。
`external_bearer`の資格情報の保存と画面は、この設計の対象外です。

## session token

- 生成は`secrets.token_urlsafe(32)`（256 bit）です。
- 寿命は1〜86400秒で、既定は3600秒です。注入できるmonotonicの時計で判定します。
- rotationをすると、古いtokenはすぐ無効になります。猶予は置きません。実行中のrequestを持つクライアントは、`auth_failed`を受けたら新しいtokenを受け取り直します。
- 取り消し（`revoke`）の後と、発行前は、すべて拒否します。
- 照合は、両方のSHA-256同士を`hmac.compare_digest`で比べます。
- `Authorization`ヘッダは1個だけで、形は`Bearer <token>`だけです。schemeの大小文字は区別しません。
- 重複（大小文字違いの名前を含みます）、`,`で結合した値、空のtokenは、tokenの状態を見る前のヘッダ段階で`malformed_credentials`にします。
- 照合と寿命の判定はlockの中で行い、rotationと取り消しに直列化します。
- `SessionToken`の`repr`と`str`は値を出しません。pickleと複製はできません。値は`reveal()`だけで取り出します。

```mermaid
flowchart LR
    R[request] --> H{Authorizationは1個でBearer形式か}
    H -- いいえ --> X[401 auth_failed]
    H -- はい --> T{有効なtokenと一致するか}
    T -- いいえ --> X
    T -- はい --> E{寿命内か}
    E -- いいえ --> X
    E -- はい --> OK[受け付ける]
```

## tokenの受け渡し（#239で実装済み）

- 親processから子サービスへ、stdinのpipeか継承handleで渡します。#239でstdinの受け渡しを実装し、受け側は`SessionTokenManager.adopt`を使います（[#239の設計](issue-239-provider-client.md)）。
- コマンドライン引数では渡しません。他の利用者やprocessから見えるためです。
- ファイル・manifest・trace・replayへは書きません。
- serviceはloopback（`127.0.0.1`か`::1`）だけへbindします。

HTTP層（#239）は、重複した`Authorization`を1個に選んだり捨てたりせず、すべて`authenticate`へ渡すか、同じ401で拒否します。

## redaction

| 対象 | 置き換え |
|---|---|
| 発行中のtokenなど、呼び出し側が渡す既知の値 | `***` |
| `Authorization`・`Cookie`の名前と`:`か`=`の後 | 方式や引用符を解釈せず、行末と字下げした折り返し行まで`***` |
| 名前と値の2要素の組（`items()`の結果） | 名前が秘密らしければ値全体を`***` |
| 自由文中の`Bearer`・`Basic`の後の値 | schemeを残して`***` |
| URLのuserinfo | `***@` |
| `token=`・`api_key:`などの代入の値（空白まで） | `***` |
| dictの秘密らしいキー（authorization、cookie、apikey、password、secret、credential、末尾がtoken） | 値全体を`***`（真偽値と`None`は残します） |

- `redact_value`は元の値を変えず、複製を返します。深さ上限と循環参照は固定の文字列にします。
- `RedactingLogFilter`は、本文・引数・例外のtracebackを置き換えます。処理に失敗した場合は、本文を固定の文字列にします。
- Filterはhandlerへ付けます。`extra`で足した属性は対象外です。
- 自由文の秘密は、形が分からないと見つけられません。token値そのものを`secrets`で渡してください。

## endpoint URLの検査

| deployment | scheme | host |
|---|---|---|
| `bundled_local` | httpだけ | `127.0.0.1`か`[::1]` |
| `local_external` | http | loopbackのIPリテラル |
| `local_external` | https | loopbackのIPリテラルか`localhost` |
| `remote_direct` | httpsだけ | loopbackと`localhost`系を除くhost |

すべてのdeploymentで次を拒否します。

- userinfo（空の`@`を含みます）、空白・制御文字・backslash・非ASCII、percent符号化したhost、zone id。
- 未指定アドレス（`0.0.0.0`、`[::]`）、multicast、IPv4-mapped IPv6。
- 正規でない数値表記（`127.1`、`2130706433`、`0x7f000001`）、末尾ドット。
- port 0、範囲外のport、http・https以外のscheme。

`http://localhost`は拒否します。名前解決の結果を検査できないためです。
`bundled_local`のhostの条件は、manifest schemaのpatternと同じです。schemeの大小文字は区別せず、pathのない`?`や`#`もこの検査では拒否しません。patternより緩い点です。

HTTP clientは、検査したURLだけを使い、redirectを追わない必要があります（#239で守ります）。
名前で指定したhostが内部アドレスへ解決されるかは、この検査では分かりません。

## 採用しなかった案

- v1 manifest schemaへ`auth`を足す案: `additionalProperties: false`のため、古い検査器が新しいmanifestを拒否します。サーバーを作る#239で決めます。
- rotationに猶予を置く案: 漏れたtokenが使える時間が延びます。
- mTLS: #238の非対象です。

## 残件

- Coreの実行経路への配線（HTTPサーバー・クライアント・token受け渡しは#239で実装）。
- manifest schemaのauth mode項目。`remote_direct`のpatternはuserinfoを許しますが、この実装は拒否します。
- 既存の3か所のloopback判定（`bazaarlink_provider`、`external_agent_registration`、`remote_transmission`）は変えていません。`http://localhost`や空のuserinfoの扱いに差があります。

## 試験

追加試験はネットワークを使いません。`python -m unittest tests.test_provider_transport_security`で実行します。
認証失敗の本文は、`inference_response.schema.json`の`error`と照合します。
