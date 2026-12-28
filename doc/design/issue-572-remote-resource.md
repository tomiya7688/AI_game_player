Spec-Status: PARTIAL（送る側とfake Workerの往復だけです。実Worker・認証・encode・実行経路への配線は未実装です）。
Depends-On: #448（資源の記述とstore）、#226（同意と監査event）。どちらも変更しません。#238（認証とTLS）は未実装のため、実Workerは作れません。
Decision-Gaps: none（今回のスライス）。
Last-Checked: 2026-12-28
Parent: #448。関連: #449（LAN上のWorker）、#571（Frame参照）。

# Issue #572 Remote Resource Transfer Adapter（最初のスライス）

## 要約

- 目的: 画像などの大きい資源を、同意と上限の範囲でWorkerへ渡し、同じ内容は再送しません。
- 結論1: 既定は無効です。有効にするには`enabled=True`と、区分×宛先の同意の両方が必要です。
- 結論2: 内容はSHA256で識別します。Workerにある内容は送りません。
- 結論3: 分からない状態は拒否し、途中の失敗では部分的なuploadを消します。

## 利用者の操作

利用者の操作はありません。呼び出し側のcodeもまだありません。送る宛先の同意は、#226の`tools/remote_consent.py`で行います。

## 構成

| file | 役割 |
|---|---|
| `src/ai_game_player/remote_resource_transfer.py` | `ResourceWorker`（契約）・`RemoteResourceTransfer`（送る側）・`TransferRecord` |
| `tests/fake_resource_worker.py` | プロセス内のfake Worker（hash照合・cache・TTL・追い出し・部分uploadの失効） |
| `tests/test_remote_resource_transfer.py` | 往復と拒否の試験 |

`src`には通信の呼出しを置きません。そのため`data_inventory.json`の`transmitters`は変えません。実Workerを実装する時は、送信箇所の登録が必要です。

## Workerの契約

| 操作 | 内容 |
|---|---|
| `destination` | 宛先のホスト名。同意はこの値で確認します |
| `probe(sha256, byte_size, media_type, timeout_ms)` | 同じ内容を持つかを返します |
| `begin(upload_id, sha256, byte_size, media_type, ttl_ms, timeout_ms)` | uploadを始めます |
| `put_chunk(upload_id, offset, chunk, timeout_ms)` | 一部を送ります |
| `commit(upload_id, timeout_ms)` | Workerが計算したSHA256を返します |
| `abort(upload_id, timeout_ms)` | 部分uploadを消します |
| `release(sha256, timeout_ms)` | cacheの内容を消します |

`upload_id`は送る側が発行します。`begin`の応答が失われても消せるようにするためです。送る値はhash・大きさ・媒体・TTLと本体だけです。`resource_id`などの識別子は送りません。

実Workerは、`timeout_ms`を通信の打切りに使う必要があります。Adapterは呼出しを中断できず、戻った後に期限を確かめます。期限切れの部分uploadは、Worker側でも失効させます。

## 処理の流れ

```mermaid
flowchart TD
  A[upload handle] --> B{enabled}
  B -- いいえ --> X[拒否]
  B -- はい --> C{区分・期限・大きさ・同意}
  C -- 不足 --> X
  C -- 満たす --> D[LocalHandleStoreから読む]
  D --> R{追跡の空き}
  R -- 解放できない --> X
  R -- ある --> E{probe}
  E -- ある --> H[cache hit 送信0byte]
  E -- ない --> F{byte予算}
  F -- 超過 --> X
  F -- 範囲内 --> G[begin・chunk・commit]
  G -- 失敗・期限・hash不一致 --> Y[abortしてrelease]
  G -- 一致 --> I[成功]
```

同意の確認は、最初のWorker呼出しより前と、各送信操作（`probe`・`begin`・`put_chunk`・`commit`）の前後に行います。途中で撤回されたら以後は送らず、成功にもせず、後始末の`abort`・`release`は実行します。hashの問合せだけでも、画面の指紋が宛先へ渡るためです。loopbackの免除はありません。

区分は`remote_data_classes`で決め、内包区分まで広げます。そのため、送れるのはIMAGEとIMAGE_ROIだけです。`local_only`は拒否します。

## 上限と寿命

| 項目 | 既定 | 硬い上限 |
|---|---|---|
| 1件の大きさ | 8MiB | 64MiB |
| chunkの大きさ | 256KiB | 4MiB |
| 60秒あたりの送信量 | 64MiB | 1GiB |
| 1件の制限時間（待ちを含む） | 10秒 | 60秒 |
| Worker上のTTL | 60秒 | 1時間 |
| 追跡する内容の件数 | 256 | 4096 |
| 保持する記録の件数 | 256 | 固定 |

- 各送信操作の前後で資源の`expires_at`も確かめます。失効した転送は成功にせず、後始末します。
- Workerは`ttl_ms`を`begin`の処理時点から数え、`commit`で延ばしません。`timeout_ms`を過ぎた要求は破棄します。
- `begin`の制限時間は、資源の残り時間の半分までです。TTLは、既定値と「残り時間からこの制限時間を引いた値」の短いほうです。到着が遅れても、資源の期限を超えて保持しません。そのため、残り時間が短い資源のTTLは残り時間の半分程度になります。
- 同じ内容がWorkerにある場合（cache hit）は、先に上げた資源のTTLのままです。
- 60秒あたりの送信量で、生のframeを流し続けることを防ぎます。失敗したuploadも数えます。窓は、そのuploadの最後の送信試行から数えます。転送は1件ずつなので、転送中に予約は失効しません。
- Workerは容量を超えると、古い順に追い出してかまいません。そのため、Adapterは毎回`probe`します。
- `release(handle)`と`release_scope(scope)`は、その内容を使う寿命の単位が無くなった時にWorkerから消します。`close()`は追跡中の内容をすべて消し、以後のuploadを拒否します。
- 追跡が満杯の場合は、新しい内容を送る前に、最も古い内容を転送の残り時間内で消します。消せない場合は追跡を残し、新しい転送を拒否します。
- 解放に失敗した内容は追跡に残し、再び解放できます。通信が切れたままの場合は、Worker側のTTLで消えます。
- 解放は同意を撤回した後も実行します。送るのはhashだけです。

## 失敗時の扱い

| 理由 | 例外 |
|---|---|
| 同意なし・送れない区分 | #226の`RemoteTransmissionDenied` |
| 区分を判定できない・`local_only`・期限切れ・解放済み | #525の`DecisionContractError` |
| `disabled`・`invalid_destination`・`closed`・`oversize`・`expired`（転送中の失効）・`tracking_full`・`budget_exceeded`・`queue_timeout`・`timeout`・`network`・`bad_digest` | `RemoteTransferError` |

Workerの例外の文は引き継ぎません。部分uploadの消去に失敗した場合は、記録の`cleanup_failed`を立てます。

## 記録

1件ごとに`TransferRecord`を残します。結果・大きさ・送信byte・chunk数・待ち時間・経過時間・cache hit・消去失敗だけで、内容・hash・idは持ちません。`summary()`はp50/p95と送信byteの合計を返します。監査eventは#226と同じ形式で出します。

## 代替案

- #226の`RemoteTransmissionGate.authorize`へbytesを通す: JSONのfield分類器のため、binaryには使えません。
- 前に送った内容は在ると仮定して`probe`を省く: Workerの追い出しと再起動で参照が壊れるため不採用です。
- Workerのcacheを`src`に置く: 使う実Workerがまだ無いため、fakeに置きます。

## テスト

`tests/test_remote_resource_transfer.py`。往復、cacheの再利用、拒否時にWorkerを呼ばないこと、上限、壊れたhash、途中の例外と期限超過、途中の同意撤回と資源の失効、遅れた`begin`、解放の失敗と遅延、予算の窓、解放、TTL失効を確認します。実ネットワークは使いません。

## 制約と残件

- 実Worker・multipartやbinary streamの通信・TLSと認証（#238・#449）。
- ROIの切り出し、encodeと圧縮方式の選択、encode時間の記録。
- 実通信のp50/p95とRAMの計測。今回はfake Workerの往復だけです（[検証記録](../verification/issue-572-transfer-cost.md)）。
- `InputItem`・要求の実行経路・#786の登録簿への配線。
- 同一内容をWorker側で複数の送り手が共有する場合の扱い。解放は他の送り手の内容も消します。
- mask・vector・tensorの送信（区分を判定する方法が無いため）。
