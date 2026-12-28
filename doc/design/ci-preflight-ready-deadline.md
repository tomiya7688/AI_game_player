# 比較の描画準備は、起動scriptの配信まで確かめる

- Spec-Status: READY
- Depends-On: #1019（描画準備待ち）、#1023（ブラウザlog保存）、#791（起動失敗の相関記録）
- Decision-Gaps: ブラウザが`application.js`の要求を落とした理由は未確定（次回失敗のNetLogで確定する）
- 状態: 実装済み。CIでの再発時の確認は未実施です。
- 最終確認日: 2026-12-28

## 要約

- 目的: CI「Windows planning comparison (seed 481)」が`comparison preflight ready deadline expired`で失敗した原因を直す。対象はPR #1210のrun 52252209225です。
- 結論: 描画の遅さではありません。ゲームが起動していないページを、描画準備が「準備できた」と判定していました。
- 対策: 起動scriptが全部配信されるまでreadyにしません。失敗episodeでもブラウザのstderrとNetLogを残します。
- 対策で直らないもの: ブラウザが要求を出さなかった現象そのものは、この変更では防げません。再発時は`page_readiness`で止まります。
- 関連: [issue-1019](issue-1019-first-observation-readiness.md)、[issue-1023](issue-1023-browser-startup-logs.md)、[issue-791](issue-791-2048-empty-board-diagnosis.md)

## 確認した事実

job logとartifact `windows-planning-comparison-481`で確認しました。

| 項目 | 値 |
|---|---|
| `page_ready` | 408.7 msで`ready`（52色、WGC、2回） |
| 初回観測 | `retry_wait` 30.5秒、`board_adaptation` 12.4秒、`capture` 1.9秒 |
| frame | 直近4回の`raw_frame_sha256`が同一。失敗画像は空の盤面 |
| DOM（失敗後のCDP） | constructorはすべて定義済み、`tile_count`は0 |
| serverの`application_js` | `requests_started`が0。他の10本のscriptは完了 |
| server接続 | 受理15、解析15、要求行なし0、解析失敗0 |
| ブラウザの`application_js` | `response_status` 0、`transfer_size` 0、`response_start`なし |

同じjobのbaselineとplannerは成功しました。

起動相関（#791）の分類は`evidence_incomplete`（不足は`time_order`と`frame_result`）でした。
`_failure_frame_probe`は`_recognition_failure`の中でしか設定されません。比較の期限切れはそこを通りません。
serverの証拠だけなら、分類2の`request_not_observed_by_server`の条件に合います。

## #1019の対策が効かなかった理由

この前の対策（#1019）の判定は「標本画素が4色以上のframeが2回続く」です。`index.html`とCSSだけで、この条件は満たせます。
`application.js`が無いと`GameManager`が作られず、tileが1枚も置かれません。
盤面は実行可能にならないため、待つだけの初回観測が45秒を使い切ります。期限を延ばしても直りません。

## 推定（未確定）

- ブラウザが`application.js`の取得を自分で失敗させた可能性があります。理由は分かりません。
- serverの受理数は合っています。OSのlisten queueに残った接続はserverから見えません。
- `wgc_future_timestamp`によるGDIへの切替は、原因ではないと考えます。captureは合計1.9秒でした。

## 対策

1. 描画準備のprobeは、frameが`rendered`でも、固定10本の起動scriptに「HTTP 200の完了」が無ければ`scripts_unserved`を返します。
   - 不足したscript名を`unserved_scripts`へ残します。
   - 期限切れの文言は`comparison page readiness startup scripts unserved`です。描画の期限切れと区別します。
   - ブラウザはepisodeごとに新しい一時profileを使います。cacheから読まれて未配信に見えることはありません。
   - serverの配信counterがある時だけ働きます（`--save-browser-diagnostics`。CIの比較は指定済み）。
   - 期限（60秒）、観測の期限（45秒）、合格条件は変えません。再読込と再試行は足しません。
2. 失敗episodeの診断で、ブラウザのstderr（末尾256 KiB）とNetLog（先頭8 MiB）をepisodeのフォルダへ複製します。
   - #1023は起動失敗（窓が無い）の時だけ複製していました。今回はprofileと一緒に消えました。
   - 同じopt-in、同じ上限、同じartifactを使います。

## 未確認

- NetLogはブラウザの稼働中に複製します。末尾が閉じていないJSONや、未書き出しの部分があり得ます。
- Windowsで稼働中のlogを読めるかは、実ブラウザで未確認です。
- 次の失敗で、artifactの`netlog.json`が0バイトより大きく、`application.js`の要求があるかを確かめます。

## 代替案

| 案 | 不採用の理由 |
|---|---|
| 期限を延ばす | 起動していないゲームは待っても始まりません |
| 再読込、再試行 | 現象を隠します（#791の手順7） |
| scriptをHTMLへ埋め込む | 固定した参照ゲームの配信byteが変わります。原因が未確定です |
| tileの有無を画像認識で待つ | 描画準備では盤面認識をしない方針です（#1019） |

## テスト

`tests/test_compare_2048_startup_scripts.py`で確かめます。

- 描画済みframeでも`application_js`が未配信なら`ready`にならない。
- 全script配信済みなら`ready`になる。counterが無い時は従来どおり。
- 失敗診断がブラウザlogをepisodeのフォルダへ複製する。

CIでの確認は、次の失敗時にartifactの`netlog.json`から`application.js`の要求の結果を読むことです。
