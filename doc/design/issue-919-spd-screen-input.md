Spec-Status: IMPLEMENTED
Depends-On: #914（接続の設計。完了）、#918（ホスト。完了）、#910（画面のみの実機検証。完了）
Decision-Gaps: 実際のSPDの画面でクリック座標とキーの効果を確かめた「座標表の値」は未作成。画面認識は#921、セーブ読取は#920。
Parent: #919
Last-Checked: 2026-11-30

# Issue #919 SPDの画面取得と入力のAdapter

## 要約

Xvfb上のSPDへ、画面（PNG）の取得とクリック・キー・待ちの入力を行うAdapterです。座標とキーの割り当ては設定へ外出しし、実機で確かめていない操作は何も送らずに拒否します。ゲーム内部・セーブには触れません。

## 成果物

- `src/ai_game_player/spd_adapter.py`: `SpdScreenInputAdapter`（`observe`・`act`）、`SpdFrame`、`SpdAction`。
- `src/ai_game_player/spd_x11_driver.py`: ImageMagickの`import`で画面取得、`xdotool`（XTEST）でクリック・キー。シェルを介さず、10秒で打ち切る。
- `src/ai_game_player/spd_ui_layout.py`: `SpdUiLayout`（座標表）。
- `src/ai_game_player/spd_adapter_failure.py`: 失敗の種類。
- 試験: `tests/test_spd_adapter.py`。

## 利用者の操作

利用者の操作はありません（内部部品です）。`SpdHost`が返す`display`を`X11Driver`へ渡して使います。

## 入出力

- 設定（辞書）: `width`・`height`（整数）、`clicks`（`{名前: [x, y]}`、整数・画面内）、`keys`（`{名前: キー名}`、英数字・`_`・`+`のみ）、`confirmed`（名前のリスト）。`clicks`と`keys`の名前は重複不可。小数・文字列の座標、リスト以外の`confirmed`は`invalid_layout`で拒否する。
- `observe()`: PNGと取得秒（`elapsed_s`）を返す。PNGの大きさが表の前提と違う、PNGでない、16MBを超える場合は`capture_failed`。
- `act(SpdAction)`: `click`・`key`は`confirmed`に載る名前だけ送る。`wait`は0〜30秒。未確認は`unconfirmed_operation`、未知の名前・種類は`invalid_action`、入力の失敗は`input_failed`、実行ファイルが無いときは`tool_missing`。

## 手順（実機で確かめる）

1. `SpdHost`でSPDを起動する（#918）。または`Xvfb :91 -screen 0 1280x720x24`だけで取得と入力の経路を確かめる。
2. `SpdScreenInputAdapter(X11Driver(display), SpdUiLayout.from_dict(設定))`を作り、`observe()`と`act()`を呼ぶ。

## 現状調査

- Xvfb 1280×720での取得は約0.055秒（初回は約0.5秒）で、#910の約0.1秒より速い。
- `import`と`xdotool`は、この環境ではaptで入っている。ゲーム画像はリポジトリへ取り込まない。

## 代替案と不採用理由

- Pythonの`python-xlib`で直接取得・入力: 依存を増やすため、既存の外部コマンドで済ませた（必要になれば差し替えられるよう、`X11Driver`に閉じた）。
- `confirmed`を実行時に実機で検証: 画面認識（#921）が無いと判定できないため、現段階は設定の宣言とした。根拠（日付・手順）は設定の運用で残す。

## 範囲外・残件

- 実SPDの座標表の値（画面を見て確かめる作業）。
- 画面認識（#921）、セーブ読取（#920）。

## テスト

`PYTHONPATH=src python3 -m unittest tests.test_spd_adapter`。外部コマンドはfakeに差し替え、実`run_command`の成功・不在・非ゼロ・時間切れ・権限なしも試験する。

## 完了条件

fake試験が通り、Xvfb上で取得と入力が動くこと（確認済み）。

## 出典

- `doc/design/issue-914-spd-connection-design.md`、`doc/design/issue-910-spd-screen-only-feasibility.md`。
