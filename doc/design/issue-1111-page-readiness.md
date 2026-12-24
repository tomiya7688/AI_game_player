# Issue #1111 描画準備の期限切れを、次の失敗で原因が分かる形にする

- Spec-Status: READY
- Depends-On: #1019（描画準備待ち）
- Decision-Gaps: 画面が空白のままになった原因は未確定（次の失敗の診断で判定する）
- Parent: #795
- 最終確認日: 2026-12-24

## 要約

- 目的: seed 479 の `comparison page readiness deadline expired` の原因を、次の失敗の証跡だけで切り分けられるようにする。
- 状態: 診断を追加した。期限、合格条件、入力経路は変えていない。原因は推定にとどまる。

## 原因と根拠

対象は run 51483885276 の attempt 1（planner、seed 479）。同じ SHA の attempt 2 は成功した。

確定したこと:

- planner の描画確認は 60 秒間、単色（`distinct_colors` が 1）のまま終わった。直前の cycling と baseline は約 0.4 秒で描画済みになった。
- header の `invalid_frame` は副次症状である。描画確認は frame を捨てていたため、header は frame なしで検査に落ちた。
- frame がないため、ブラウザの診断（`ready_state` など）も `failure_frame_not_preserved` で省かれた。
- CI のログ行に `page_ready` が含まれていなかった。

推定（確定していない）:

- ページの読み込みが終わっていなかった可能性がある。サーバーの受理接続は、失敗回が 13（要求行なし 1）。成功した episode は 16〜17（要求行なし 0〜1）だった。HTTP/1.0 なので、要求が 3〜4 件少ない。どの資源かは記録がない。
- 取得側の問題も否定できない。失敗時の frame は 904x648 で、GDI 経路の寸法と一致する（WGC の成功時は 892x642）。ただし、静止した空白画面では WGC が timeout して GDI に落ちるため、寸法だけでは区別できない。

## 代替案と不採用理由

- 期限を延ばす: 60 秒の空白は起動の遅さでは説明できず、原因を隠すため不採用。
- ページの再読み込みや browser の再起動: 原因が未確定のまま挙動を変えるため不採用。
- GDI の単色を描画済みにする: 合格条件を緩めるため不採用。

## 変更

`tools/comparison_page_readiness.py` を新設し、描画確認の判定と待ちを移した。
launcher と比較ツールは行数上限（1000 行）の制約があるためである。

| 記録 | 内容 | 分かること |
|---|---|---|
| `probe` | 取得経路、GDI の方式、WGC の失敗理由、単色の色値 | 取得の経路と、白か黒か |
| `probe_count`・`state_counts`・`transitions` | 状態と経路の件数と変化点（最大 8 件） | 待ちの途中で経路が変わったか |
| `context.window` | 可視、最小化、前面、矩形 | window の状態 |
| `context.server_resources`・`page_responses` | 許可された資源名ごとの応答件数 | 要求されなかった資源 |
| `context.browser_exit_code` | browser の終了コード | browser が落ちたか |

- 期限切れの時は、最後の frame を失敗 header に渡す。これで header が出力され、ブラウザの診断も動く。frame は所有する game window だけである。
- `frame` がない場合の header の理由は、`invalid_frame` から `frame_not_captured` に変えた。
- CI のログ行に `page_ready` を追加した。

## 次の失敗での読み方

- `server_resources` に応答のない資源がある: ページの読み込みが止まっている。
- 資源がそろい、`ready_state` が `complete` で frame が単色: 取得側の問題である。
- `transitions` に `wgc` から `gdi` への変化がある: `backend_failure_reason` を確認する。

## 試験

`tests/test_compare_2048_page_readiness.py`（実画面と実入力を使わない単体試験）。

- 単色の色値と取得経路が `probe` に残る。
- 件数と変化点が残り、件数には上限がある。
- 期限切れで `context` が記録される。取得できない項目があっても元の失敗は変わらない。
- `run_episode` の期限切れが、保持した frame を `preflight_board` の header へ渡す。
- 描画準備中の実 episode 型で所有確認を通り、header が出力できる（window probe は fake）。
- 実際の window と CDP 診断は、次の CI 失敗でしか確かめられない。
- frame なしの header の理由は `frame_not_captured`。

## 残件

- 空白の原因は未確定。次の失敗の診断を確認してから修正する。#1111 は閉じない。
- 全 episode の観測は `wgc_future_timestamp` で GDI に落ちている。本件とは別の事象で、ここでは直さない。

## 賢者ミスクへの寄与

判断機の挙動は変えません。起動の失敗を原因ごとに切り分けられるようにし、計測の偽の失敗を減らす土台を作ります。入力を送らない範囲で診断し、人の操作に頼らない検証を保ちます。
