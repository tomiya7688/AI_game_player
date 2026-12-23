# Issue #731 test_live_input_tooltip をWindows runnerで決定論的にする

- Spec-Status: READY
- Depends-On: なし（#94、PR #730で一時的に除外した経緯あり）。
- Decision-Gaps: hosted Windows runnerのPR #730初回runのログは取得できなかったため、原因はコードと手元の再現で特定しました。Windows runnerでのcommit後の実行結果で最終確認します。

## 要約

- 目的: `tests/test_live_input_tooltip.py` の試験を、Windows runnerの画面サイズに左右されず、tooltipの表示・非表示を毎回同じ結果で確かめられるようにします。
- 状態: 原因を再現して特定済み。試験の窓サイズ固定と表示前提の明示を実装しました（最終確認日 2026-12-23）。
- 関連: `tests/test_live_input_tooltip.py`、`src/ai_game_player/ui/tooltip.py`、`src/ai_game_player/app.py`。
- 関連（運用）: `tools/run_windows_platform_gate.py`、`doc/Windows安全統合ゲート.md`。
- 範囲外: `ToolTip`の表示規則、`app.py`のボタン配置（幅が狭い窓で末尾ボタンが隠れる件は別課題）。

## 原因

試験は`root.geometry("1120x760+30000+30000")`で窓を画面外に置き、`<Enter>`/`<FocusIn>`を`event_generate`します。`ToolTip`は実際のhoverやfocusを見ていません。`ToolTip.show()`は、対象が`winfo_viewable()`でない場合に何もしません。

hosted runnerでは、Tkの既定の窓の上限（`wm maxsize`、画面サイズ由来）が指定の幅より狭くなる場合があります。Tkのpackは置ききれない末尾の子を非表示にします。`app.py`の操作行は、ボタンを左から順に並べています。再開ボタンはその最後に置かれるため、最初に隠れます。

手元の再現として、窓の幅の上限を変えて各ボタンの表示を測定しました。

| 窓の幅の上限 | 再開ボタン | 1ステップ判断ボタン | 更新ボタン |
|---|---|---|---|
| 1024px | 表示 | 表示 | 表示 |
| 960px | 表示（幅44px） | 表示 | 表示 |
| 900px | 非表示 | 表示 | 表示 |
| 800px | 非表示 | 非表示 | 表示 |

窓の幅が約900px未満になると、末尾の再開ボタンだけが隠れます。これは#731で報告された「再開ボタンの試験だけが失敗する」現象と一致します。`show()`は非表示の対象に説明窓を作らないため、試験の`popup`は`None`になり、`assertIsNotNone`で失敗します。hoverやfocusを得られないことが原因ではありません。

## 対処

1. 試験の窓を`_place_test_window(root, width, height)`で作ります。ここでは`wm_maxsize`を指定サイズへ置き換えてから`geometry`を設定し、`update`で配置を確定します。既定の画面上限に依存しません。
2. 各試験で、検証対象のボタンや対象が`winfo_viewable()`であることを先に確認します。失敗時は窓幅を含む説明を出し、原因を後から判断できるようにします。
3. 回帰試験`test_test_window_keeps_trailing_resume_button_mapped_under_narrow_default_cap`を追加します。既定の上限を800x600に狭めた状態で、再開ボタンが表示されることを確かめます。ヘルパーを外すと失敗することを確認済みです。
4. `tools/run_windows_platform_gate.py`の`GATE_TEST_MODULES`へ`test_live_input_tooltip`を戻します。`doc/Windows安全統合ゲート.md`の既知の除外を削除します。

`ToolTip`本体、`app.py`のボタン配置、試験の期待する文言は変更しません。`assert`を弱めたり、`skip`で回避したりもしません。

## テスト

- 対象試験を10回繰り返し、すべて終了コード0であること（ローカルWindows）。
- 回帰試験が、ヘルパーを外した場合に失敗すること（確認済み）。
- `python -m ruff format --check` と `python -m ruff check` が通ること。
- `tests/test_windows_platform_gate.py` が通ること。
- Windows runnerのgate（`Windows platform gate`）で合格すること。これは実際のrunnerでのみ確認できるため、PRのCI結果で確認します。

## 完了条件

- 上の対処が入り、対象試験の繰り返しが全て終了コード0で戻ること。
- gateの対象へ戻り、既知の除外の記述が消えていること。
- PRのCIで`Windows platform gate`が合格すること。合格していない場合は、未確認として報告します。

## 賢者ミスクへの寄与

- 観点: 直接の寄与はありません。Windows gateの試験を決定論的にし、利用者向け説明（tooltip）の回帰をCIで検出できるようにします。
- 合格の見方: gateでtooltip試験が合格し、窓の幅の上限を変えても結果が変わらないこと（回帰試験で確認）。
- 反例（差し戻し対象）: 試験を`skip`したり期待値を緩めたりして通すこと。
