Spec-Status: IMPLEMENTED
Depends-On: #919（画面取得と入力。完了）、#914（接続の設計。完了）
Decision-Gaps: Windows用のドライバは作りません。WSL2上でSPDとXvfbが動くかは未確認です（確認する場合は別Issueにします）。
Parent: #941
Last-Checked: 2026-12-04

# Issue #941 SPDの画面取得の再試行と失敗分類、Windows方針

## 要約

画面取得（ImageMagickの`import`）は、一時的に失敗することがあります。これまでは、1回の失敗がそのまま呼び出し側に出ていました。このIssueで次の3点を決め、実装しました。

1. **失敗の分類**: `SpdAdapterFailure`に`retryable`（もう一度試す価値があるか）を足しました。コマンドの時間切れ・非ゼロ終了・PNGでない出力・途切れたPNGは一時的な失敗（`retryable=True`）です。道具が無い・実行権限が無い・画面の大きさが座標表と違う・PNGが大きすぎる、は恒久的な失敗（`False`）です。
2. **再試行**: `SpdScreenInputAdapter.observe`は、一時的な失敗だけを、間隔0.2秒で最大3回まで試します。恒久的な失敗は即座に返します。入力（クリック・キー）は再試行しません。送った操作が重複するとゲームの状態が変わるためです。
3. **差し替え口と方針**: `SpdScreenDriver`（Protocol、`src/ai_game_player/spd_screen_driver.py`）を足し、アダプタはこの約束だけに依存します。Linuxの`X11Driver`がその実装です。**Windowsは対象外**とし、理由と代替を下に書きます。

## 成果物

- `src/ai_game_player/spd_screen_driver.py`（`SpdScreenDriver`、差し替え口）
- `src/ai_game_player/spd_adapter_failure.py`（`retryable`の追加）、`spd_x11_driver.py`（分類）、`spd_adapter.py`（再試行）
- `tests/test_spd_adapter.py`、本書、README・用語集・versions・索引の更新

## 入出力

- 入力: `SpdScreenInputAdapter(driver, layout, capture_attempts=3)`。`capture_attempts`は整数で、既定3、1以上（1未満は`ValueError`）。上限は設けません（呼び出し側の責任）。
- 出力: `observe()`は`SpdFrame`を返します。失敗は`SpdAdapterFailure`で、`retryable`は種類がCAPTURE_FAILEDの時だけ真になります。

## 手順（observeの流れ）

1. 画面を1回取る（`_observe_once`）。
2. 大きすぎる（恒久）→ 失敗。24バイト未満・終端（IEND）なし・PNGでない（一時）→ 再試行可の失敗。画面の大きさが座標表と違う（恒久）→ 失敗。
3. 一時的な失敗なら0.2秒待って1へ。試行回数が`capture_attempts`に達したら、最後の失敗をそのまま送出する。恒久的な失敗は待たずに即送出する。

## 現状調査

- `spd_x11_driver.py`は、ImageMagickの`import -window root`と`xdotool`を、PATHを固定して実行します。
- `spd_host.py`はWindowsで`unsupported_platform`を返し、`spd_host_display.py`は`/tmp/.X11-unix`に固定です。仮想画面（Xvfb）がLinux前提のためです。
- 以前の`observe`は、失敗をそのまま`capture_failed`で返していました。

## Windowsの方針（対象外）

- 対象外とする理由: SPDを入れる仮想画面（Xvfb）、画面取得（`import`）、入力（`xdotool`）が全てX11前提で、Windows用の代わりを作る費用が、現在の目的（賢者ミスクが画面だけで遊ぶ検証）に見合わないためです。
- 代替: WSL2（WindowsでLinuxを動かす仕組み）の中で動かす方法が考えられますが、**未確認**です。
- 将来Windows用のドライバを作る場合は、`SpdScreenDriver`を満たす実装を足し、`SpdHost`の起動側も別に対応します。アダプタ側の変更は要りません。

## 代替案と不採用理由

| 案 | 不採用の理由 |
|---|---|
| 入力も再試行する | クリックやキーが二重に送られ、ゲームの状態が変わるため。 |
| 全ての取得失敗を再試行する | 道具が無い・大きさ違いは、待っても直らず、原因の発見が遅れるため。 |
| Windowsのドライバを今作る | 実機が無く検証できないため。 |

## テスト

`tests/test_spd_adapter.py`の`ObserveRetryTest`: 一時失敗の後の成功、上限での失敗、恒久失敗は再試行しない、大きさ違いは再試行しない、試行回数が0以下はValueError、途切れたPNG（24バイト未満・終端なし）と非PNGは再試行可能、恒久的な種類（道具なし等）は再試行可と指定されても不可に正規化。`RunCommandTest`は時間切れ・非ゼロ終了が再試行可能、実行権限なしが不可であることも確認。`RunCommandTest`は既存の失敗分類を確認します。

## 完了条件

方針を本書に決める（済）、再試行と分類を実装する（済）、試験が通る（済）。

## 範囲外・残件

- 起動側（`SpdHost`）の失敗の記録・並列の扱い: #942。
- Windows用ドライバ、WSL2での動作確認: 必要になった時に起票します（現在は未起票）。
