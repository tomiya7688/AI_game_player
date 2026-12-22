# Issue #1013: 高度な認識（ui_recognition / ui_embedding / ocr_provider）の主経路への接続

Spec-Status: READY

Depends-On: #870（判断機の宣言と検証。`judge_layer.py` は main にあります）

Decision-Gaps: なし（接続点と上限は本書で決めます）

Parent: #864

## 目的

次の3部品を、主経路（`DecisionPipeline`）から呼べるようにします。

- `UiDetectionPipeline`（`ui_recognition.py`）
- `OcrFusionPipeline`（`ocr_provider.py`）
- `EmbeddingPipeline`（`ui_embedding.py`）

重い認識は非同期に実行し、結果は作成元の snapshot に一致する時だけ取り込みます。

## 現状調査

- 3部品は、主経路と tools のどちらからも使われていません。
- どれも画素（`ScreenFrame`）が必要です。`DecisionPipeline` が持つのは画素の無い `ScreenObservation` です。
- `FrameAnalyzer` は、OCR を渡すと `source.read()` の中で同期に呼びます。この経路は接続点に使いません。
- 非同期の仕組みは、`frame_stream`（画面取得専用）と `light_adaptation`（知識の更新専用）にあります。
- どちらも用途が固定です。汎用の job 実行部品はありません。
- `CapturedObservationSource` の `frame_id` は読むたびに変わります。画素の `signature` は同じ画面なら同じ値です。

## 採用案

新しい部品 `perception_stage.py` の `PerceptionStage` を、`DecisionPipeline` の任意引数 `perception` で注入します。
worker の形は `light_adaptation` に合わせます。daemon thread は1本、待ち行列は1件、停止は Event と期限付き join です。

### 代替案と不採用理由

| 案 | 不採用理由 |
|---|---|
| `FrameAnalyzer` に部品を渡す | `source.read()` の中の同期呼出しになり、受入条件に反します |
| 呼出しごとに thread を作る | 本数の上限がありません |
| `frame_id` で結果を照合する | 次の読取りで必ず変わり、結果が一度も取り込まれません |
| `perceptual_hash` で照合する | 小さな違いを同じ画面と扱い、古い座標を押すおそれがあります |
| 全部品を新しい process で動かす | 今回の範囲には大きすぎます。停止できない provider の対策として残件にします |

## 判断機の宣言

設定した部品だけを `JudgeRegistry` に登録し、登録時に検証します。

| 名前 | 層 | 同期方式 | 期限 | 想定 | モデル使用 |
|---|---|---|---|---|---|
| `ui_recognition` | recognition | async | 500ms | 200ms | あり |
| `ocr_fusion` | recognition | async | 2000ms | 1000ms | あり |
| `ui_embedding` | recognition | async | 2000ms | 500ms | あり |

期限と想定は宣言の目安で、実測値ではありません。モデル使用は、注入される provider に合わせて安全側にします。

## 入出力と上限

- 入力: 観測と、その観測を作った `ScreenFrame`。frame は `frame_provider(observation)` から受け取ります。
- `CapturedObservationSource.frame_for` は、観測の `frame_id` が直近の取得と一致する時だけ frame を返します。
- 照合の key: `screen_id`、`features["signature"]`、frame の幅と高さ。
- 出力: 認識した要素（UI と OCR は各64件まで）、OCR の文字列、埋め込み（先頭16要素まで）。
- 保持: 実行中の job は1件、待ちは0件、結果は最新の1件です。
- 要素は ROI 内の座標で保持し、取り込む時の `capture_geometry` で座標へ変換します。
- 埋め込みは `PerceptionResult.embeddings` に保持します。候補や provider の入力には加えません。

## 処理の流れ

```mermaid
flowchart TD
    A[sourceから観測を取得] --> B{keyが一致する結果があるか}
    B -- ある --> C[要素を候補へ統合し文字をocr_textへ追加]
    B -- ない --> D{workerが空いているか}
    D -- はい --> E[frameを渡して非同期に開始]
    D -- いいえ --> F[今回は捨てる]
    E --> G[従来の候補で判断を続ける]
    F --> G
```

- hot path は、key の照合と投入だけをします。待ちません。
- 取り込んだ観測には `features["perception"]` に key と部品の状態を記録します。
- 追加した文字は Action Safety の判定にも使われます。

## 失敗時の挙動

- `perception` が未指定なら、従来と同じ動きです。
- `signature` か frame が無い観測では、何もしません。
- 部品が例外を出した場合、その部品の状態を `error` にします。他の部品は続けます。
- 失敗した画面は、同じ key の間は再実行しません。
- 画面が変わった後に届いた結果は、key が一致しないため取り込みません。
- provider が戻らない場合、後続の投入は捨てます。thread は増えません。
- `DecisionPipeline.close` は worker を停止します。停止後に届いた結果は保存しません。
- join が期限を超えた場合、`close` は False を返します。daemon thread は process の終了で止まります。
- 鮮度確認の再読取りの直前に結果が届くと、候補が変わります。その回は planner の検証で保留になることがあります。

## 統合済み候補を返す source

`candidates_are_merged` が真の source では、認識を投入せず、結果を取り込みません。画面準備で外した候補を戻さないためです。

## テストと受入条件の対応

`tests/test_perception_stage.py` で、fake の部品を使って確かめます。ネットワークと GPU は使いません。

| 受入条件 | 試験 |
|---|---|
| 主経路から呼ばれる | `run_and_execute` で認識が実行され、次の回で候補が選べる |
| 宣言が検証を通る | 3宣言の `validate_declaration` が空で、登録できる |
| hot path で同期呼出ししない | 認識を止めたまま判断が戻り、認識は別 thread で動く |
| 古い snapshot の結果を捨てる | 画面が変わると取り込まない |
| 上限と停止 | 実行中の投入は捨てられ、`close` 後に thread が残らない |
| 既定の挙動を保つ | 未指定と統合済み source では、観測と候補が変わらない |

## 範囲外と残件

- GUI と tools で、具体的な provider を組み立てて注入する作業。
- `FrameAnalyzer` の同期 OCR 経路の非同期化。
- 埋め込みを使った要素の同一性判定（`EmbeddingMemory` との接続）。
- 認識結果を未知の検出（#1014）の根拠にする作業。
- 画面が動き続けるゲームでの取り込み。画素が完全一致しないと結果は使われません。
- 戻らない provider を強制終了する process 分離と、期限の実測（#881）。

## 賢者ミスクへの寄与

画面の文字と部品を読み取る力を、操作を遅らせずに加えます。
人が画面を見続けながら手を動かすように、読み取りは裏で進めます。
古い画面の読み取りは使わないので、見間違いによる誤操作を防げます。
