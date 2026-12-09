Spec-Status: PARTIAL
Depends-On: #942（SpdHostの並列実行。完了）、#960（起動タイムアウト。完了）
Decision-Gaps: 1番（外部のXサーバーとの競合窓）は、Xvfbの`-displayfd`が要るため残件にしました（下の「残件」）。
Parent: #962
Last-Checked: 2026-12-09

# Issue #962 SpdHostの既知の限界（4項目）を直す

## 要約

`SpdHost`（SPDを仮想画面の中で起動する部品。用語は[用語集](../guide/terms.md)）の並列実行（#942）で、Sourceryが挙げた4つの限界のうち3つを直しました。**持ち主が止まらずに死んでも、ゲームを残さない（番人）**、**グループの孫が残っている間は「止まった」とみなさない**、**ロックを`/tmp`に置かない**の3つです。1つ目（外部のXサーバーとの競合窓）は、Xvfbの`-displayfd`を使う大きな変更になるため残件にしました。

## 成果物

- [`spd_host_process.py`](../../src/ai_game_player/spd_host_process.py): 番人（`_start_watchdog`・`_release_watchdog`）、グループの生存確認（`group_has_live_members`・`_wait_group_gone`）、`stop_process_group`の確認範囲。
- [`spd_host_display.py`](../../src/ai_game_player/spd_host_display.py): `default_claim_dir`（`XDG_RUNTIME_DIR`、無ければ`~/.cache`の下）。
- [`tests/test_spd_host_process_guard.py`](../../tests/test_spd_host_process_guard.py): 実プロセスでの試験（Linuxのみ）。
- [`tests/test_spd_host.py`](../../tests/test_spd_host.py): 目印の置き場所の試験（`ClaimDirTest`）。

## 入出力

- 入力: 変更なし（`start_process_group`・`SpdHost`の呼び方は同じ）。
- 出力の変化: 持ち主が死ぬと、起動したグループ（ゲーム・Xvfb・ウィンドウマネージャ）が番人によって強制停止される。`stop`が成功するのは、グループの生きた子孫（ゾンビを除く）が無くなった時だけ。ロックは`XDG_RUNTIME_DIR/ai_game_player/spd_host_claims`（無ければ`~/.cache/...`）に置く。

## 現状調査

- 2番: 持ち主がPythonごと死ぬと、グループは残りました（ゲームが動き続ける）。
- 3番: `stop_process_group`は、リーダーの終了だけを見ていました。孫が残っても「止まった」と返していました。
- 4番: `CLAIM_DIR`が`/tmp`でした。`/tmp`の掃除で、保持中のロックが消されうる。
- 1番: Xvfbは指定のdisplay（例`:90`）で起動する。空きの確認から起動までの間に外部のXサーバーが取ると、接続確認を誤認しうる。

## 代替案と不採用理由

- **2番: 子にロックのfdを渡す（`pass_fds`）**: 子が生きている間は、ロックを持ち続けられる。ただし子を止める仕組みにはならず、ロックが残るだけなので不採用。
- **2番: `PR_SET_PDEATHSIG`を直接の子に付ける**: 直接の子は止まるが、そのスレッドが終わった時にも子が止まる（スレッドを跨ぐと予期せず止まる）。ゲームの孫（gradleのJava）は止まらない。そのため不採用。
- **2番: 番人（採用）**: 番人は別セッションのPythonで、標準入力が閉じると（持ち主の死）グループを強制停止する。正常な停止の時は`"b"`を送って何もせず終わる。スレッドに依存せず、孫も止まる。
- **4番: `/tmp`のまま、ファイル名を変える**: 掃除の対象であることは変わらないため不採用。

## テスト

- `tests/test_spd_host_process_guard.py`（Linux実機）: 停止後にグループの生きた子が残らないこと。リーダーだけ先に終わっても、孫が残る間は止まったとしないこと。持ち主がSIGKILLで死んだ時、番人がグループを止めること。番人を壊すと最後の試験が落ちることを確認済み。
- `tests/test_spd_host.py` `ClaimDirTest`: 目印の置き場所が`/tmp`の下にならないこと。`config/python_security_profile.json`の`/tmp`の例外（B108）は、もう使わないため削除した。

## 完了条件

2・3・4番を直し、試験で確かめる（達成）。1番は残件として理由を書く（達成）。

## 番人の寿命と限界

- 番人は、正常に停止した時（`stop`の成功）は`"b"`で終わり、何もしません。持ち主が死んだ時、またはPopenの参照を手放した時（番人の書き込み側が閉じる）は、グループを強制停止します。後者は、持ち主が停止せずに子を手放した時も止める意図です。
- 残存リスク: リーダーを回収し、グループが空になった後で番人を終わらせるまでの間に持ち主が死ぬと、その間に同じpidとpgidが別のプロセスへ再利用されていた場合、無関係なグループを止めることがありえます。窓は極めて小さいと考えています（pidの再利用は、この短い間に起きる必要があるため）。
- Windowsでは番人を作りません（SpdHostはLinuxのみ）。
- `CLAIM_DIR`（確保の目印の場所）は、モジュールの読み込み時に一度だけ決まります。実行中に`XDG_RUNTIME_DIR`を変えても反映されません（次の読み込みから）。

## 残件

- 1番（外部のXサーバーとの競合窓）: Xvfbの`-displayfd`で、Xvfbにdisplayを選ばせて確定する。起動の受け渡し（pipeを子へ渡す）と、固定displayの扱いを変える必要があるため、[#971](https://github.com/tomiya7688/AI_game_player/issues/971)にする。
- 孫プロセスの番人の限界: 番人はグループ単位で止める。グループの外へ出たプロセス（`setsid`などで別グループになったもの）は止まらない。
