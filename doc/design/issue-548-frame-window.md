# Issue #548 共有captureから新しい有界のFrameWindowを作る

- 目的: `SharedFrameProducer`が既に配った直近のFrameを、上限つきで安全に取り出します。
- 状態: 収集器と単体試験を実装しました。実行経路には未接続です。
- 最終確認日: 2026-12-25
- 関連: #405（親）、#258（共有Producer）、#402、#549（Fusion）、#550（Live接続）

## 目的と範囲

`src/ai_game_player/frame_window.py`の`FrameWindowCollector`が、呼び出し元の持つsubscriptionから届き済みのFrameを読みます。新しいcapture thread、録画、固定のburst待ちは作りません。`LiveObservationService`の1枚経路は変えません。

事前に確認した結果、Live経路にあるのはLATEST subscriptionで1枚を読む処理だけでした。同等の複数Frame収集はありません。

## 入出力と上限

`collect(subscriber=..., current_scope=..., max_frames=3, max_age_seconds=1.0)`は`FrameWindow`を返します。

| 項目 | 内容 |
| --- | --- |
| `FrameWindowScope` | `target_id`、`source_id`、`source_generation`、`action_generation`、`scene_id`、`not_before` |
| `packets` | 古い順の`FramePacket`。frame ID、世代、取得時刻、ROI座標（`capture_geometry`）を保ちます |
| `age_ms` | 最新packetの経過時間（ミリ秒）。0枚ならNone |
| `dropped`、`drop_reasons` | この呼び出しで捨てた枚数と理由別の内訳 |
| `status` | `WINDOW`（2枚以上）、`SINGLE`（1枚）、`UNAVAILABLE`（0枚） |

- subscriberは保持上限5以下が条件です。ORDERED（`max_pending=5`）を想定します。
- 1回に読むのは最大5件です。`get(timeout=0)`だけを使い、待ちません。
- `max_frames`は1から5（既定3）です。超えた分は古い順に捨てます。
- 画素の合計は32MiBまでです。超える時は最新1枚に縮退します。最新1枚でも超える時は`UNAVAILABLE`です。
- 画素はコピーしません。packetの参照をそのまま返します。
- 保持するのは、次回の予備にする最新1枚だけです。

## 鮮度と境界の条件

次に当たるpacketは捨て、理由を数えます。

| 理由 | 条件 |
| --- | --- |
| `source_generation` | packetの世代がscopeと違う |
| `before_boundary` | 取得時刻が`not_before`より前（Action開始やScene切替の前） |
| `future` | 取得時刻が現在より後 |
| `expired` | 経過時間が`max_age_seconds`を超える |
| `duplicate_frame_id` | frame IDが増えていない |
| `time_rollback` | 取得時刻が受理済みより前 |
| `geometry_mismatch` | 寸法かROI座標が最新packetと違う |
| `excess`、`capacity` | 枚数かbyte数の上限超過 |
| `queue_overflow` | subscriptionが満杯で受け取れなかった |

`FramePacket`はtarget、Scene、Actionを持ちません。そのため呼び出し元が`not_before`に境界時刻を入れます。時計は`ScreenFrame.captured_at`と同じmonotonic時計です。scopeのどれかが変わると予備の1枚を捨てます。subscriptionが変わると受理済みの記録も捨てます。

`captured_at`はcapture完了時の時刻です。Actionの前に始まったcaptureが、境界の後の時刻を持つ場合があります。#550では境界時刻に1回のcapture時間分の余裕を持たせます。

新しいFrameが無い時は、同じscopeの予備1枚が期限内の場合だけ`SINGLE`で返します。追加のcaptureはしません。`UNAVAILABLE`の時、呼び出し元は既存の1枚経路を使います。

## 並行時の扱い

`collect`、`reset`、`close`は1つのlockで直列にします。読み取りは非blockingなので、Stopは長く待ちません。1回の読み取りは5件で打ち切るため、Producerが配り続けても終わります。

- `reset()`は予備と未読Frameを捨てます。SessionのStopやtarget切替で呼びます。
- `close()`は`reset()`に加えてsubscriptionを閉じます。以後は`UNAVAILABLE`です。

## 失敗時の扱い（fail-closed）

| 状況 | 結果 |
| --- | --- |
| Producerの例外 | 予備を捨てて`UNAVAILABLE`（`producer_error`） |
| Producerの停止 | 予備を捨てて`UNAVAILABLE`（`producer_closed`） |
| scopeより新しい世代を受信 | scopeが古いとみなし`UNAVAILABLE`。予備も捨てます |
| close済み | `UNAVAILABLE`（`closed`） |
| 引数の型や範囲が不正 | `ValueError` |

## 試験

`tests/test_frame_window.py`です。実画面と実時間の待ちは使いません。時計を注入し、実物の`FrameSubscriber`へpacketを直接入れます。

- 正常、枚数の上限、期限の内外、新旧の世代
- target、Scene、Actionの切替と境界時刻
- 未来時刻、重複ID、時計の逆行、ROIの不一致、満杯
- 予備の1枚、Producerの例外と停止、reset、close
- 画素ノイズ（中身を変えずに渡すこと）
- 32MiB超の縮退と利用不可、ゼロコピー

p50、p95、保持byte数は同ファイルの計測試験が出力します。時間の値は環境で変わるため、合否には使いません。

2026-12-25にWindows PCで1000回計測しました。条件は1回5枚投入、4x1画素（1枚16byte）、注入時計です。

- `collect`のp50は0.045ms、p95は0.157msです。
- 返したWindowの画素は48byte（3枚）です。予備として残すのは16byte（1枚）です。
- 1920x1080の乱数画素でも1000回計測しました。p50は0.037ms、p95は0.143msです。返した画素は24,883,200byte（3枚）で、予備は8,294,400byte（1枚）です。
- 実captureを動かした状態の負荷は未計測です。Live接続（#550）の後に計測します。

## 完了条件

- 上限内の直近Frameをframe ID、時刻、世代つきで返します。
- Action、Scene、Producer世代を跨ぐWindowを返しません。
- Frameが無い時とProducerが使えない時に、1枚経路へ戻れる状態を返します。
- 上の試験と`tests/test_shared_frame_producer.py`が通ります。

## #405との対応と接続段階

親Issueの #405 の手法のうち、本Issueは「既存の共有streamから直近Frameを有界に取り、境界を跨がせない」部分だけです。接続段階は**単体部品（実行経路に未接続）**です。

| 未実装 | 扱い |
| --- | --- |
| 複数Frameの頑健な統合 | #549 |
| Liveへの接続、scopeの供給（Scene、Action世代、境界時刻） | #550 |
| 実captureでの負荷計測 | #550で接続後に計測します |

## 範囲外

Robust Fusion、Live配線、動画の録画、入力操作、安全規則と許可操作の変更です。
