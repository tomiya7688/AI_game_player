# Issue #1192 手動マウス操作の検出の診断

- Spec-Status: READY
- Depends-On: なし
- Parent: #390（連続カーソル移動）

## 要約

- 目的: CIのWindows E2Eで起きた手動操作の誤検出を、次の再発で特定できるようにします。
- 状態: 診断を実装済みです。原因は未特定です。
- 最終確認日: 2026-12-28
- 関連: `src/ai_game_player/manual_mouse_diagnostics.py`、`src/ai_game_player/windows_input.py`、`src/ai_game_player/e2e_runner.py`

## 問題

job「Windows sample loop and 2048 campaign E2E」が、step 22で停止しました。runnerに利用者はいません。

## 分かっていること

- sample gameのボタン位置は4手で一巡します。step 22と同じ移動は、step 6・10・14・18で成功しています。座標に固有の原因は考えにくいです。
- `src`でカーソルを動かすのは、移動の`SetCursorPos`だけです。`mouse_event`は押下と解放だけで、移動の指定はありません。
- エラーとトレースには位置がありません。反映の遅れと、外部の移動を区別できません。

## 採用案

検出の条件と許容幅は変えません。例外`ManualMouseDetected`に診断を持たせます。E2Eのerrorイベントへ`input_diagnostics`として書きます。

許容幅の拡大、再読込での見逃し、検出の無効化は採用しません。利用者の手動操作を止める機能が弱くなるためです。

## 診断の項目

座標は対象ウィンドウの左上からの相対値です。タイトル・PID・パスは含めません。

| 項目 | 内容 |
| --- | --- |
| `stage` | `move`（移動中）または`pre_click`（押下直前） |
| `coordinates` | `window`または`screen` |
| `sent_count` / `planned_count` | 送れた点の数と、移動の点の総数 |
| `expected` / `actual` / `delta` | あるべき位置、判定に使った読み値、差（px） |
| `reread` | 検出後の読み直し。判定には使いません |
| `previous` | 直近の送信より前の位置 |
| `readback_after_send` | 直近の`SetCursorPos`直後の読み値 |
| `ms_since_send` | 直近の送信からの時間（ms） |
| `ms_since_own_button` | 自分が最後にボタン入力を送ってからの時間（ms）。同じexecutorの直前のクリックを含みます |
| `last_input_age_ms` | OSが最後に入力を受けてからの時間（ms）。読めなければ`null` |

## 次の再発での読み方

| 観測 | 疑う原因 |
| --- | --- |
| `readback_after_send`が`expected`と違う | `SetCursorPos`が反映されていない、または位置が制限された |
| `actual`が`previous`に一致し、`reread`が`expected` | 反映の遅れ |
| `last_input_age_ms`が`ms_since_own_button`より明らかに短い | 自分のボタン入力の後に別の入力があった（runner側の移動の疑い） |

`SetCursorPos`がOSの最終入力時刻を更新するかは未確認です。最後の行は、`ms_since_send`と比べて解釈します。

## テスト

- `tests/test_cursor_trajectory.py`: 移動中と押下直前の診断を、fakeのWin32で検証します。
- `tests/test_e2e_runner.py`: 診断がerrorイベントへ残ることを検証します。
