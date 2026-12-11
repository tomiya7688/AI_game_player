Spec-Status: PARTIAL
Depends-On: #942（SpdHostの並列実行。完了）、#945（画面の大きさ固定。完了）
Decision-Gaps: 目印を置く`desktop/build`が、実機のSPDのgradle出力の場所と合っているかは未確認です（合わない場合は目印が作られず、常に長く待つだけで安全です）。
Parent: #960
Last-Checked: 2026-12-05

# Issue #960 SpdHostの起動タイムアウトを、初回ビルドとそれ以降で分ける

## 要約

`SpdHostConfig`（SPDを起動する設定。用語は[用語集](../guide/terms.md)）の`startup_timeout_s`（既定120秒）は、Xvfb（見えない仮想画面）の待機と、ゲームの描画待ちの両方に使われていました。SPDは初回だけgradleでビルドするため長く、2回目以降は短いので、1つの値では初回に足りなくなります。

このIssueでは、**ゲームの描画待ちだけ**に使う`first_build_timeout_s`を足しました。SPDが未ビルドに見える時だけ、この値（`startup_timeout_s`より短くはならない）で待ちます。既定は`None`で、従来と同じ動作です。

## 成果物

- [`spd_host_config.py`](../../src/ai_game_player/spd_host_config.py): `first_build_timeout_s`（Noneか、`startup_timeout_s`以上600秒以下。0・短すぎる値は`INVALID_CONFIG`）。
- [`spd_host_commands.py`](../../src/ai_game_player/spd_host_commands.py): `spd_revision`・`spd_is_built`・`mark_spd_built`（ホストが、ゲームの描画まで起動できた時に`desktop/build/spd_host_ready`へ今のコミットIDを書く。今の版と同じなら「ビルド済み」）。
- [`spd_host.py`](../../src/ai_game_player/spd_host.py): `_wait_for_game_ready`が上限を決める。`is_built`は差し替え可能。
- [`tests/test_spd_host.py`](../../tests/test_spd_host.py): 初回の遅い起動の再現（`ready_at`）と、既定が従来どおりであること。

## 入出力

- 入力: `SpdHostConfig(first_build_timeout_s=...)`。
- 出力: 未ビルドに見える時は、描画の目印をこの秒数まで待つ。ビルド済み、または`None`の時は`startup_timeout_s`まで待つ。Xvfbの待機は常に`startup_timeout_s`。

## 現状調査

- `_wait_for_display`と`_wait_for_game_ready`が、同じ`startup_timeout_s`を使っていました。
- ゲームは`gradlew :desktop:debug`で起動する（`game_command`）ため、初回はビルドが入ります。

## 代替案と不採用理由

- **`startup_timeout_s`を大きくする**: 異常時（ゲームが起動しない）の検出が、常に遅くなるため不採用。
- **ビルドを別の手順に分ける**: 利用者に手順を足すことになり、「実行とGUIだけで動く」方針に反するため不採用。

## テスト

`tests/test_spd_host.py`: 目印が10秒後に出る偽の世界で、未ビルド（上限30秒）は成功し、ビルド済み（上限1秒）は`GAME_NOT_READY`になること。`first_build_timeout_s`が`None`なら従来どおりであること。範囲外（0・601）と、`startup_timeout_s`より短い値の拒否。Xvfbの待機が`startup_timeout_s`のままであること。途中で失敗したビルドの出力だけが残っても「ビルド済み」にならず、起動に成功して初めて目印ができること。SPDの版が変わると目印が古いとみなされること。分離HEAD・書けない場合。

## 完了条件

初回と2回目以降で、それぞれ適切な待ち時間になること。実機（SPDのビルドあり）で確認する。→ **仕組みと試験は完了、実機の確認は未了**（このため`Spec-Status`は`PARTIAL`）。

## ビルド済みの見分け方

ビルド出力（`desktop/build/classes`など）の有無では、途中で失敗・中断したビルドの残りを「ビルド済み」と誤判定します。また、目印だけでは、SPDを更新（git pullなど）した後の再ビルドを「ビルド済み」と誤判定します。このため、次のようにしました。

- ホスト自身が成功を記録します。ゲームの描画の目印が出て起動に成功した時に、`desktop/build/spd_host_ready`へ、**その時のSPDのコミットID**（`.git/HEAD`から読む）を書きます。
- 「ビルド済み」は、目印の中身が**今のコミットIDと同じ時だけ**です。目印が無い、読めない、版が違う（SPDを更新した）、今の版が決められない（gitのチェックアウトでない・packed-refsだけの参照など）時は、未ビルドとして長く待ちます（安全側）。
- 目印に書く版は、**起動前**に読んだ版です。起動中にSPDが更新された（今の版が起動前と違う）時は、目印を残しません。目印の中身が不正なUTF-8でも、未ビルド扱いです。
- 書き込みに失敗しても起動は成功のままで、次回も長く待つだけです。
- 限界: コミットされていない変更は検知しません（その場合は、前の版のビルドと同じ上限で待ちます）。

## 範囲外・残件

- `desktop/build`が実機のgradle出力の場所と合っているかの確認と、初回の実測時間に基づく既定値: SPDのビルドがある環境で行う（Issue #960は開いたままにします）。
