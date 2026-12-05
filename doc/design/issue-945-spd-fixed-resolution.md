Spec-Status: IMPLEMENTED
Depends-On: #918（SpdHost。完了）、#932（HUD認識。完了）
Decision-Gaps: 将来、他の解像度・UI倍率を読めるようにする案は未着手（下の「範囲外・残件」）
Parent: #945
Last-Checked: 2026-12-05

# Issue #945 SPDの画面の大きさを1280×720に固定する

## 要約

`SpdHostConfig`（SPDを起動する設定。用語は[用語集](../guide/terms.md)）は、画面の幅・高さを320〜4096で受け付けていました。一方、画面の文字を読むHUD認識（`spd_hud_*`）は、1280×720の画像しか受け付けず、読む場所も1280×720専用の座標で決め打ちです。そのため、設定で別の大きさを選ぶと、起動はできても、最初の認識で必ず`size_mismatch`になり、原因が分かりにくい状態でした。

このIssueでは、当面の対策として、**画面の大きさを1280×720だけに限定**しました。他の値は、起動前に`SpdHostFailure(INVALID_CONFIG)`で、理由つきで断ります。

## 成果物

- [`src/ai_game_player/spd_host_config.py`](../../src/ai_game_player/spd_host_config.py)（`SUPPORTED_WIDTH`・`SUPPORTED_HEIGHT`、`__post_init__`の検査）
- [`tests/test_spd_host.py`](../../tests/test_spd_host.py)（`ConfigTest`に1920×1080などの拒否を追加）
- 本書、[versions](../versions.md)・[用語集](../guide/terms.md)・[索引](../architecture/README.md)の更新

大きさの値は、HUD認識の`spd_hud_glyphs.py`の`SCREEN_WIDTH`・`SCREEN_HEIGHT`をそのまま使います。HUD側の値を将来変えても、ホストの設定が自動で追従し、二重管理で食い違うことがありません。

## 入出力

- 入力: `SpdHostConfig(width=..., height=...)`。省略時は1280×720です。
- 出力: 1280×720なら従来どおり。それ以外は`INVALID_CONFIG`で、メッセージ（英語）に「width must be 1280 (HUD recognition supports only 1280x720; see Issue #945)」のように、値と理由が出ます。何も起動しません。

## 現状調査

- `spd_host_config.py`: 幅・高さは整数で320〜4096なら通していました。
- `spd_hud_image.py`の`decode_png`は1280×720以外を`size_mismatch`で拒否します。`spd_hud_glyphs.py`の読む場所は絶対座標です。
- `spd_ui_layout.py`は座標を設定で持てますが、HUD側は設定化されておらず、方式が二重になっています。
- 同じ解像度でも、SPDのUI倍率で座標が変わる可能性があります（未確認）。

## 代替案と不採用理由

- **座標を解像度・UI倍率のプロファイルへ外出しする**: 正しい方向ですが、実機の画面で各倍率の座標を測る必要があり、SPDのビルドが無い環境では確認できません。測っていない座標を入れると、読めたつもりの誤認になるため、今回は不採用です（残件として残します）。
- **認識側で大きさを変換して読む（拡大縮小）**: 字の細部が変わり、#929・#932で測った確信度が使えなくなるため不採用。
- **何もしない（認識側の`size_mismatch`に任せる）**: 起動後に毎回失敗し、原因が設定にあると気付きにくいため不採用。

## テスト

`tests/test_spd_host.py`の`ConfigTest`: 幅100、1920×1080、高さだけ1080、型違い（文字列）が`INVALID_CONFIG`になること。既定値は通ること。

## 完了条件

別の解像度を指定すると、起動前に分かりやすい失敗になることをテストで固定しました。

## 範囲外・残件

- 他の解像度・UI倍率を正しく読む（HUD領域のプロファイル化と、既知の目印による起動時の自己診断）: 実機の測定が必要なため、先送りです。Issue #945 の「将来」の項に当たります。
