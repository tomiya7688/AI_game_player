Spec-Status: PARTIAL（同一プロセス内の不変Frame参照、lease、stale拒否、計数を実装します）。
Spec-Note: shared memory・一時ファイル・ROIの切り出し・実行経路への配線・実画面での実測は未実装です。
Depends-On: #448（`ResourceDescriptor`・`LocalHandleStore`。再利用し、変更しません）。
Depends-Also: #258（`SharedFrameProducer`。読み取り専用の`live_frame_window`を追加します）、#786（`ClosableOwnerAdapter`。変更しません）。
Decision-Gaps: none（今回のスライス）。
Last-Checked: 2026-12-28
Parent: #448。関連: #571（本書）、#264（parity・性能）、#787（長時間の漏れ検証）。

# Issue #571 同一FrameのImmutable Frame Ref（最初のスライス）

## 要約

- 目的: 1回captureしたFrameを、OCR・分類・埋め込み・VQAが再captureせずに共有します。
- 結論1: 参照は#448の`ResourceRef`です。本体は`SharedFrameProducer`の`bytes`をそのまま`LocalHandleStore`が持ち、複写しません。
- 結論2: 所有者は`FrameRefAdapter`（作ったsession側）です。利用者はleaseを1つずつ取り、返します。
- 結論3: source切替・解像度変更・producer停止・解放・失効の後の参照は拒否します。

## 利用者の操作

利用者の操作はありません。呼び出し側のcodeが使います。

## 現状調査

| 対象 | 状態 | 扱い |
|---|---|---|
| `shared_frame_producer.py` | `FramePacket`（`frame_id`・`source_generation`・`ScreenFrame`）を配る。解像度変更では世代が変わらない | `live_frame_window`と、有効範囲の追跡（`replace_source`とcapture loop）を追加する。配送の動きは変えない |
| `local_handle_store.py`（#448） | 上限・TTL・SHA256照合・解放つきのbytes保管 | Adapterが専有のstoreを持つ。変更しない |
| `inference_resource.py`（#448） | `ResourceDescriptor`・`to_frame_bbox` | 記述の型として使う |
| `runtime/resource_lifecycle.py`（#786） | 資源のleaseと解放順 | Adapter全体を`ClosableOwnerAdapter`で登録できる |

## 構成

| file | 役割 |
|---|---|
| `src/ai_game_player/frame_ref_adapter.py` | `FrameRefAdapter`・`FrameLease`・`FrameRefBackend`・`FrameRefMetrics` |
| `src/ai_game_player/shared_frame_producer.py` | `live_frame_window`（生きているframeの範囲） |
| `tests/test_frame_ref_adapter.py` | 上の2つの試験（fakeのcapture。実画面は使いません） |

## データ

記述は`kind=IMAGE`、`media_type=application/octet-stream`（BGRA）、`channels=4`、`frame_id`は`FramePacket.frame_id`の文字列です。`resource_id`はAdapterの識別子・世代・`frame_id`を含みます。`source_scope`はAdapterの識別子と世代です。`privacy_class`の既定は`local_only`です。このため#448の送信区分の判定は拒否します。

ROIは、Frame全体を0〜1とする#448の`frame_normalized`だけを使います。今回発行する記述はFrame全体で`roi`を持たないため、`to_frame_bbox`は使えません。将来の`IMAGE_ROI`では、ROI内の結果を`to_frame_bbox`で戻し、pixel座標は`width`・`height`を掛けて求めます。ROIのpixelの切り出しは未実装です。

backendは`SAME_PROCESS`だけです。`SHARED_MEMORY`と`TEMP_FILE`は指定すると拒否します。

## 寿命の所有者

```mermaid
flowchart TD
  P[SharedFrameProducer] -->|FramePacket| A[FrameRefAdapter]
  A -->|初回だけ登録| S[LocalHandleStore 専有]
  A -->|FrameLease| T[OCR・分類などのtask]
  T -->|ResourceRefで読む| A
  T -->|release| A
  O[Sessionの所有者 / #786の登録簿] -->|close| A
```

- `acquire(packet)`: 同じFrameは1回だけ登録し、2回目以降はleaseを増やします。
- `resolve(ref)`: 読み取り専用の`memoryview`を返します。leaseが1つ以上あるFrameだけが読めます。
- `release(lease)`: 最後のleaseを返すと、本体を解放します。二重の解放はFalseです。
- `close()`: すべて解放し、以後の操作を拒否します。
- TTLは登録時からで、既定5秒、最大60秒です。leaseを増やしても延びません。失効したFrameと、それより古いFrameは登録し直せません。
- 解放済みのFrameは、有効範囲内なら登録し直せます。TTLは新しい登録から数えます。
- `ScreenFrame.captured_at`はTTLに使いません。WGCの時刻とPythonの単調時計は原点が同じと確認できないためです。

## stale拒否

`SharedFrameProducer.live_frame_window()`は`(世代, 最初の有効frame_id, 最後のframe_id)`を返します。停止要求・停止・capture失敗の後は`None`です。`replace_source`と解像度の変化で、最初の有効`frame_id`を進めます。Adapterはすべての操作でこの範囲を確かめ、外れたFrameを解放します。

## 失敗時の扱い

例外は`DecisionContractError`だけです。範囲外・失効・解放後・内容の不一致は`invalid_value`、件数・総量・lease数の超過は`limit_exceeded`です。生きているleaseのFrameは、上限のために追い出しません。

上限の既定はFrame 8件、総量128MiB、lease 64件です。

## 計測

`metrics()`は登録回数、再利用回数、複写の回数とbytes、SHA256の計算bytes、登録にかかった時間の合計、保持中の件数とbytes、拒否理由ごとの件数を返します。合成Frameでの測定は[検証記録](../verification/issue-571-frame-ref-cost.md)にあります。

## テスト

`tests/test_frame_ref_adapter.py`で、複数leaseの共有と複写0回を確認します。拒否の試験は、解放後、失効、source切替、解像度変更、producer停止、close後、改変した参照、別の内容の同じ`frame_id`、上限超過、二重解放、別Adapterのleaseです。#786の登録簿からの解放も確認します。

## 制約と残件

- shared memory・一時ファイルのbackend（別プロセスへの受け渡し）は未実装です。
- ROIの切り出しと、その複写量の計測は未実装です。
- 登録1回でSHA256を2回計算します（記述の作成とstoreの照合）。合成の1920x1080では初回の登録が中央値46.9ms、複写1回が2.0msでした。配線の前に見直します。
- 渡した`memoryview`は解放後も内容を指し続けます。参照が残る間、実際のRAMは`metrics()`の保持bytesより大きくなります。失効を確かめるには`resolve`を呼び直します。
- 範囲の確認の直後にsourceが切り替わる競合は防げません。内容は不変なので、古いFrameの内容が返るだけです。
- 窓の移動（大きさが同じ）はstaleにしません。画面座標への変換は、そのFrameの`capture_geometry`を使う側の責任です。
- 1つの`Adapter`は1つのproducerだけに対応します。
- `ObservationService`などの実行経路への配線、#786の登録簿への実際の登録、実画面での測定、長時間の漏れ検証（#787）は未実装です。
