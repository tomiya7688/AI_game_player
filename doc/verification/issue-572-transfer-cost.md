# Issue #572 fake Workerへの転送の測定記録

- 目的: 送る側の処理時間と追加のRAMの目安を確かめます。
- 状態: プロセス内のfake Workerで測定しました。実通信は未測定です。
- 最終確認日: 2026-12-28
- 関連: [設計](../design/issue-572-remote-resource.md)

## データと方法

- データ: 1920x1080・3色のraw画像30枚（各6,220,800 bytes、内容は合成の繰り返し）。
- 環境: Windows 10、Python 3.14.11、CPUのみ。ほかの処理と共有するPCです。
- 方法: chunkは既定の256KiB、60秒の予算は1GiBへ広げました。1枚ごとにuploadし、続けて同じhandleをuploadしました。時間は`TransferRecord.elapsed_ms`、RAMは初回uploadの間の`tracemalloc`の最大値です。

## 結果

| 条件 | p50 | p95 |
|---|---|---|
| 初回のupload | 36.98ms | 52.49ms |
| cache hit | 0.092ms | 0.239ms |

- 送信量は186,624,000 bytes（30枚分）で、cache hitは0 bytesでした。
- 追加のRAMの最大は13,053,841 bytes（内容の約2.1倍）でした。

## 考察

- RAMの増加は、fake Workerが受信用と保持用に2回複写するためと推定します（内訳は測っていません）。送る側はchunkを`memoryview`で切り出し、本体を複写しません。
- 通信が無いため、時間は実Workerの目安になりません。実通信のp50/p95とRAMは、実Workerの実装後に測ります。
