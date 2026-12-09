Spec-Status: IMPLEMENTED
Depends-On: #914（接続の設計。完了）、#917（セーブの書き出しタイミング。完了）、#923（死亡の記録。完了）、#918（ホスト。完了）
Decision-Gaps: 勝利の記録（`win`が真の`rankings.dat`）は実機で未確認。対応する版コードは実機で読めた932（v4.0.3-INDEV）だけ。画面認識との組み合わせは#921。
Parent: #920
Last-Checked: 2026-11-30

# Issue #920 SPDのセーブの読み取りと、認識した値との照合

## 要約

SPDのセーブ（gzip圧縮のJSON）を、読み取り専用で型つきの値にし、画面から認識した値と照合する部品です。セーブは「状態の正解」として使いますが、書き出しは階の生成時とウィンドウを閉じたときだけなので、**書き出しの直後でなければ、変わりうる項目は比較しません**（#917）。ファイルは書き換えません。

## 成果物

- `spd_save_reader.py`: `read_game_state`（`game.dat`）、`read_level_state`（`depth*.dat`）、`read_latest_record`（`rankings.dat`の最後の記録）、`load_json`（圧縮16MB・解凍後64MBまで）。
- `spd_save_models.py`: `SpdGameState`、`SpdLevelState`（`SpdMob`を含む）、`SpdRunRecord`。
- `spd_save_check.py`: `compare_state`、`SpdFieldVerdict`（一致・不一致・比較不能）。
- `spd_save_failure.py`: 失敗の種類。
- 試験: `tests/test_spd_save.py`（合成JSON。実ゲームのセーブはリポジトリに置かない）。

## 利用者の操作

利用者の操作はありません（内部部品です）。`SpdHostSession.data_home`の下の`.shatteredpixel/shattered-pixel-dungeon/game1/`と`rankings.dat`を渡して使います。

## 入出力

- `read_game_state(path)`: `seed`・`depth`・`score`・`amuletObtained`と、`hero`の`class`・`HP`・`HT`・`lvl`・`exp`・`STR`・`pos`・`inventory`（個数）を読む。**欠けた項目・型が違う項目（真偽値や小数を含む）は補わず**`invalid_format`。
- `read_level_state(path)`: `depth*.dat`の`level`から、`width`・`height`・`map`（長さが幅×高さと一致する整数の列）・`mobs`（`__className`と`pos`）・`heaps`（`pos`）を読む。欠け・型違い・長さの不一致は`invalid_format`。
- 版: `game.dat`と`depth*.dat`は整数の`version`（`Game.versionCode`）が必須で、対応は932（実機の値）だけ。無い・整数でない（真偽値・小数・文字列）は`invalid_format`、他の値は`unsupported_version`。`rankings.dat`の記録の`version`は文字列で、`v4.`で始まらなければ`unsupported_version`。
- `read_latest_record(path)`: `latest`の添字が指す1件（`records`はスコア順に並ぶため、末尾ではない。`Rankings.java`で確認）の`win`・`depth`・`level`・`score`・`cause`・`custom_seed`（キーが無ければ`None`。`null`を含む文字列以外は`invalid_format`）・`class`・`version`。記録が空、`latest`が無い・範囲外なら`invalid_format`。日課（daily）の記録は`records`に入らない。`total`・`won`は使わない（カスタムシードの対局は数えられないため。#923）。
- 失敗の種類: `not_found`、`invalidated`（1バイト以下。死亡後の`game.dat`は1バイトになる。#923）、`unreadable`（gzipやJSONとして読めない・途中まで書かれた）、`invalid_format`、`unsupported_version`（`version`が`v4.`で始まらない）、`too_large`。
- `compare_state(state, recognized, fresh=...)`: 項目名→`match`・`mismatch`・`uncheckable`。認識していない項目は`uncheckable`。`fresh`が偽（セーブが書き出し直後でない）のとき、変わりうる項目（階層・HP・HT・レベル・経験値・力・位置・持ち物の数・スコア・アミュレット）は`uncheckable`で、シード・職業だけを比べる（階層は、階の移動の直後にセーブが書かれるかを実機で確かめていないため、変わりうる項目に含める）。値の型も一致を要する（真偽値と整数を取り違えない）。不一致は認識の誤りであり、ゲームの失敗ではない。

## 手順（実機で確かめる）

1. `SpdHost`でINDEV版を起動し、アダプタ（#919）でタイトルから「Start」まで進める。
2. `data_home/.shatteredpixel/shattered-pixel-dungeon/game1/game.dat`を`read_game_state`で読む。
3. 死亡後は`read_game_state`が`invalidated`、`read_latest_record`が記録を返すことを確かめる（#923の手順）。

## 現状調査

実機（2026-11-30、Xvfb 1280×720、`SpdHost`と#919のアダプタで「welcome→warrior→start」とクリック、`custom_seed`は`ABC-DEF-GHI`）で、書き出された`game1/game.dat`を`read_game_state`で読めた: 階層1・HP20/20・レベル1・経験値0・力10・位置762・持ち物4・職業WARRIOR・シード8687205886（#923の記録のシードと一致）。`rankings.dat`の実機での読み取りは、死亡までの操作をしていないため未確認（合成JSONは#923で確かめた構造に基づく）。初回起動（新しい保存先）は、ウェルカム画面の「Enter the Dungeon」（640, 533）を押すとヒーロー選択に進む。キー名は、#910・#923の調査で確かめたもの（`game.dat`の`seed`・`depth`・`score`・`amuletObtained`・`hero`の各項目、`rankings.dat`の`records`）に基づく。

## 代替案と不採用理由

- 欠けた項目を既定値で補う: 認識との照合で誤判定を隠すため不採用（推測で値を補わない）。
- `rankings.dat`の`total`・`won`で成績を数える: カスタムシードの対局が入らないため不採用。

## 範囲外・残件

- 勝利の記録の実機確認。`depth*.dat`のアイテムの中身・敵の状態の読み取り（位置とクラス名だけ読む）。
- 画面認識（#921）との結合。

## テスト

`PYTHONPATH=src python3 -m unittest tests.test_spd_save`。正常・不在・無効化・壊れたgzip・途中切れ・型違い・版違い・大きさ超過・照合の各場合を試験する。

## 完了条件

合成JSONの試験が通り、実機のセーブが読めること（PR本文に記録）。

## 出典

- `doc/design/issue-914-spd-connection-design.md`、`doc/design/issue-917-spd-save-timing.md`、`doc/design/issue-923-spd-death-record.md`。
