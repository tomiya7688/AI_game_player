Spec-Status: PARTIAL（資源の記述型・上限つき検査・メモリ上のLocal Handle store・送信区分の対応を実装します。Remote upload、cache、Frame共有、実行経路への配線は未実装です）。
Depends-On: #522（`ResourceRef`・`PrivacyClass`。再利用し、変更しません）、#226（送信の関門。変更しません）。
Decision-Gaps: none（今回のスライス）。`coordinate_space`は`frame_normalized`だけにします。pixel座標は#571で扱います。
Last-Checked: 2026-12-28
Parent: #448。関連: #570（[版つき封筒と寿命](issue-570-resource-ref.md)）、#571（Frame・共有buffer）、#572（Remote upload）。

# Issue #448 ResourceRefのschemaとLocal Handle（最初のスライス）

## 要約

- 目的: 画像などの大きいdataをJSONへ埋め込まず、検査済みの記述と参照で渡します。
- 結論1: #522の`ResourceRef`（id・media_type・sha256）とwire形式は変えません。詳しい記述は新しい`ResourceDescriptor`が持ち、`to_ref()`で`ResourceRef`を返します。
- 結論2: 本体のbytesはプロセス内の`LocalHandleStore`だけが持ちます。ファイル保存と通信はしません。
- 結論3: 分からない値は拒否します（fail closed）。

## 利用者の操作

利用者の操作はありません。呼び出し側のcodeが使います。

## 現状調査

| 対象 | 状態 | 扱い |
|---|---|---|
| `inference_task_v2.ResourceRef` | 最小型。要求の入力とmask・vectorの参照に使用中 | 再利用し、変更しない |
| `runtime/resource_lifecycle.py`（#786） | 資源のlease登録と解放順序。bytesは持たない | storeは`close()`を持ち、`ClosableOwnerAdapter`で登録できる形にする（配線は残件） |
| `artifact_store.py`・`artifact_admission.py` | 永続保存用 | 使わない（新しい永続保存は範囲外） |
| `remote_transmission.py`（#226） | 規則に無いfieldは`unclassified_field`で拒否 | 変更しない |
| `data_inventory.json` | `raw_frame`・`cropped_image`などの区分 | 区分IDを参照するだけで変更しない |

## 構成

| file | 役割 |
|---|---|
| `src/ai_game_player/inference_resource.py` | `ResourceKind`・`ResourceDescriptor`・`remote_data_classes` |
| `src/ai_game_player/local_handle_store.py` | `LocalHandle`・`LocalHandleStore` |
| `tests/test_inference_resource.py` | 上の2つの試験 |

## データ

### ResourceDescriptor

| field | 必須 | 検査 |
|---|---|---|
| `resource_id` | はい | 1〜128文字 |
| `kind` | はい | 下の表の8種類。`AUDIO`は将来の予約で、今は拒否します |
| `media_type` | はい | kindごとの許可表 |
| `byte_size` | はい | 1以上、kindごとの上限以内の整数 |
| `sha256` | はい | 64桁の小文字の16進 |
| `expires_at` | はい | epochからのミリ秒（整数） |
| `privacy_class` | はい | #522の`PrivacyClass`の空でない重複なし集合 |
| `source_scope` | はい | 寿命の単位（task idやsession idなど）。1〜128文字 |
| `frame_id` | `roi`があれば必須 | 1〜128文字 |
| `roi`・`coordinate_space` | IMAGE_ROIは必須、MASKは任意 | 組で指定。`[x1,y1,x2,y2]`の0〜1で`x1<x2`・`y1<y2`。座標系は`frame_normalized`だけ |
| `width`・`height` | 画像とMASKは必須 | 各1〜16384。画素数は4000万以内（展開爆弾の対策） |
| `channels` | rawのIMAGEは必須 | 1〜4 |
| `dtype`・`shape` | VECTOR・TENSORは必須 | dtypeは固定の一覧。shapeは1〜8次元の正の整数（VECTORは1次元）。`byte_size`はshapeとdtypeの積に一致 |

`from_dict`は未知の項目と`null`を拒否します。kindに関係のないfieldも拒否します。

### kindごとの媒体と上限

| kind | media_type | 上限 |
|---|---|---|
| IMAGE・IMAGE_ROI | `image/png`・`image/jpeg`・`image/webp`・`application/octet-stream`（raw） | 64MiB |
| MASK | `image/png`・`application/octet-stream`（1画素1byte） | 16MiB |
| VECTOR | `application/octet-stream` | 1MiB |
| TENSOR | `application/octet-stream` | 64MiB |
| TEXT_BLOB | `text/plain` | 1MiB |
| JSON_BLOB | `application/json` | 1MiB |
| FILE_ARTIFACT | `application/octet-stream` | 64MiB |

rawの画像とMASKは、`byte_size`が`width*height*channels`（MASKは`width*height`）に一致する必要があります。

ROI内の結果の座標は、`to_frame_bbox`で元のframeの座標へ戻します。

## 処理の流れ

```mermaid
flowchart TD
  A[呼び出し側がdescriptorとbytesを用意] --> B[LocalHandleStore.put]
  B --> C{期限・大きさ・hash・id・容量}
  C -- 不一致 --> X[拒否]
  C -- 一致 --> D[bytesへ複写してhandleを返す]
  D --> E[get: 生きているhandleだけ読む]
  D --> F[release / release_scope / 期限切れ / close]
  F --> G[以後の参照は拒否]
```

### Local Handleの規則

- 件数と総量に上限があります（既定256件・256MiB）。上限を超える登録は拒否します。生きている資源は黙って追い出しません。
- 期限切れの資源は、登録・読み出し・解放・使用量の確認のたびに取り除きます。壁時計と単調時計のどちらかが期限に達したら失効です。
- 登録できる期限は、今から1時間以内です。
- handleは通し番号を持ちます。通し番号は再利用しないため、同じ`resource_id`を登録し直しても古いhandleは読めません。
- 生きている`resource_id`の再登録は拒否します。複数のtaskは同じhandleか`ResourceRef`で読み直して再利用します。
- `resolve(ref)`は、要求に入る`ResourceRef`から読みます。`sha256`の無い参照と、`media_type`か`sha256`が登録内容と違う参照は拒否します。
- 受け取ったbytesは複写します。呼び出し側の書き換えは反映されません。

### 送信区分（#226との接続点）

`remote_data_classes(descriptor, now_ms)`は、送信の判定に使うinventoryの区分IDを返します。

| 条件 | 結果 |
|---|---|
| IMAGE | `raw_frame` |
| IMAGE_ROI | `cropped_image` |
| ほかのkind | 拒否（内容を分類できないため） |
| `local_only`を含む | 拒否 |
| 期限切れ | 拒否 |

返した区分は、送る側が`effective_classes`・`remote_eligible_classes`・宛先別の同意で確認します。`public`でも同意は省略しません。今回は送信する側を作らないため、`data_inventory.json`の送信箇所は増やしません。

## 失敗時の扱い

例外は#525の`DecisionContractError`だけを使います。形の誤りは`invalid_value`、上限超過は`limit_exceeded`、未知の項目は`unknown_field`です。例外の文にbytesの内容は入れません。

## テスト

`tests/test_inference_resource.py`で、往復、各拒否条件、上限の境界、失効、解放、古いhandle、hashの不一致、実inventoryの区分との対応を確認します。実ネットワークは使いません。

## 制約と残件

- 画像の`width`・`height`は申告値です。encode済みbytesの中身とは照合しません（decodeする側の#571・#572で確認します）。
- Frameの共有・再captureの回避は#571です。
- 1つのtaskが解放すると、ほかのtaskも読めなくなります。参照カウントやleaseは#786の登録簿への配線で扱います。
- Remote upload、content-addressed cache、同意の実施、計測（encode・upload時間など）は#572です。
- `InputItem`への`ResourceDescriptor`の接続、#786の登録簿への配線、実行経路への接続は未実装です。
