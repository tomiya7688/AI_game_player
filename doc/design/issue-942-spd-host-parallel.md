Spec-Status: IMPLEMENTED
Depends-On: #918（SpdHost。完了）、#941（画面取得の再試行。完了）
Decision-Gaps: なし（初回ビルドとそれ以降でタイムアウトを分ける件は#960）
Parent: #942
Last-Checked: 2026-12-04

# Issue #942 SpdHostの並列実行安全性と停止失敗の記録

## 要約

`SpdHost`（SPDをXvfb上で起動・停止する部品。用語は[用語集](../guide/terms.md)）は、2つを同時に動かすと衝突する作りでした。このIssueで次の4点を直しました。

1. **display（仮想画面の番号）の自動割当**: 設定の`display`に`"auto"`を指定すると、`:90`〜`:99`から空いているものを起動時に選びます。固定値（例 `":90"`）も、他のXサーバーが使用中なら起動前に`DISPLAY_IN_USE`で断ります。
2. **work_dirの排他**: 同じ`work_dir`を2つの`SpdHost`が使うと、互いのdata（保存先）を消し合います。`<work_dir名>.lock`（`work_dir`の隣）をflockで確保し、使用中なら`WORK_DIR_BUSY`で断ります。
3. **停止失敗の記録**: `with`文を抜ける時に止まらないプロセスがあれば、警告のログ（`ai_game_player.spd_host`）に名前を残します。例外にはしません（本文の例外を隠さないため）。止まらないプロセスが残る間は、ロックも手放しません。
4. **誤認の防止**: 他のXサーバーが同じdisplayにいると、自分のXvfbが起動に失敗しても「接続できた」と誤認していました。接続の確認より先にXvfbの終了を見ます。

## 成果物

- [`src/ai_game_player/spd_host_lock.py`](../../src/ai_game_player/spd_host_lock.py)（`FileLock`、flockの薄い包み）
- [`src/ai_game_player/spd_host_display.py`](../../src/ai_game_player/spd_host_display.py)（`display_in_use`・`claim_display`・`display_number`の追加）
- [`src/ai_game_player/spd_host.py`](../../src/ai_game_player/spd_host.py)（ロックの確保と解放、`__exit__`のログ、終了の確認順）、[`spd_host_config.py`](../../src/ai_game_player/spd_host_config.py)（`"auto"`）、[`spd_host_commands.py`](../../src/ai_game_player/spd_host_commands.py)（`"auto"`のままのコマンド・環境を拒否）、[`spd_host_failure.py`](../../src/ai_game_player/spd_host_failure.py)（`DISPLAY_IN_USE`・`WORK_DIR_BUSY`）
- [`tests/test_spd_host.py`](../../tests/test_spd_host.py)（`FileLockTest`・`ClaimDisplayTest`・`HostParallelTest`を追加）、本書、用語集・versions・索引の更新

## 入出力

- 入力: `SpdHostConfig(display="auto")` または固定値。`SpdHost(..., in_use=..., claim_dir=...)`は試験用の差し替え口です。
- 出力: `SpdHostSession.display`に、確定したdisplayが入ります。
- 失敗: `DISPLAY_IN_USE`（使えるdisplayが無い）、`WORK_DIR_BUSY`（同じ`work_dir`を他のホストが使用中）。どちらも何も起動しません。

## 手順（動く順）

1. `start()`が、`work_dir`の隣のロックを確保します（`spd_host.py`の`_acquire_locks`）。
2. displayを確保します（`claim_display`）。他のXサーバーの使用中は`/tmp/.X<番号>-lock`と`/tmp/.X11-unix/X<番号>`で判定し、他のSpdHostとの取り合いは`/tmp/.spd_host_display_<番号>.lock`のflockで防ぎます。
3. 以降は従来どおり（作業領域の準備→Xvfb→ウィンドウマネージャ→ゲーム）。
4. 止める時は、管理中のプロセスが全部止まった場合だけロックを手放します。

## 現状調査

- 旧実装は`display`が固定で、`display_accepts_connections`が接続できれば「準備完了」としていました。
- flockは持ち主のプロセスが落ちるとOSが解放します。PIDファイルのような残骸の掃除が要りません。ロックファイルは消しません（消すと別のファイルをロックし合うため）。
- 実機（Xvfbあり）で、`claim_display("auto")`と本物のXvfbを3回続けて試しました。`:90`・`:91`が確保・起動でき、3つ目は`:92`になり、停止後は`:90`が空きに戻りました（ゲーム抜きの確認です）。

## 代替案と不採用理由

- **PIDファイル**: 異常終了で残骸が残り、掃除と生死確認が要るため不採用。flockはOSが解放します。
- **ロックを`work_dir`の中に置く**: 「目印が無く空でない`work_dir`は拒否」という安全の判定を壊すため不採用（隣に置きます）。
- **`xvfb-run -a`**: displayの自動割当を外部コマンドに任せると、Xvfbのpidとログの扱いが変わるため不採用。
- **WindowsのためにfcntlをWindows用に差し替える**: SpdHost自体がLinux専用（#941）のため範囲外。`fcntl`は確保の時に読み込むので、Windowsでもimportは壊れません。

## テスト

`tests/test_spd_host.py`: ロックの排他と解放（FIFO・シンボリックリンクの拒否を含む）、`:090`と`:90`の同一視、work_dirの別名（シンボリックリンク）の同一視、起動中の中断（Ctrl+C）の後始末、停止関数の例外、`"auto"`のままのコマンド・環境の拒否、autoの割当（他のXサーバー・他のホストの確保を飛ばす）、固定displayの使用中拒否、全て使用中の拒否、同じ`work_dir`の拒否と解放後の再起動、起動失敗時のロック解放、Xvfb終了の優先、停止失敗のログとロック保持。

## 完了条件

2つの`SpdHost`を同時に起動しても衝突しないこと。偽の起動・停止でのテストと、本物のXvfbでのdisplay確保で確認しました。ゲーム本体を2つ同時に動かす実機確認は、SPDのビルドが無いため未実施です。

## 範囲外・残件

- 初回ビルドとそれ以降でタイムアウトを分ける件: ゲームのビルド有無を確実に見分ける方法が未調査のため、Issue #960 に起票しました。
- `ensure_running()`を呼び出し側が呼ぶ必要がある点: 呼び出し側の設計（#918の方針）なので変更しません。
- 次の4つの限界は、Issue #962 で扱います: (1) 外部Xサーバーとの競合窓、(2) 持ち主プロセスが`stop()`なしに終了した時の孤児ゲーム、(3) プロセスグループの子孫が残る間のロック保持、(4) `/tmp`の掃除によるロックファイルの消失。
- 確保の判定とXvfbの起動の間に、SpdHost以外のXサーバーが同じdisplayを取る窓は残ります（flockはSpdHost同士にだけ効く）。その場合はXvfbが終了し、`DISPLAY_NOT_READY`になります。
- Xサーバーが落ちて`/tmp/.X<番号>-lock`だけ残ると、そのdisplayは使用中と見なされます（安全側）。`auto`なら別の番号へ逃げ、固定値なら`DISPLAY_IN_USE`の文言に掃除の手がかりを出します。
