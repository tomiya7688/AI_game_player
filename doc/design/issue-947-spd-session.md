Spec-Status: PARTIAL
Parent: #947
Last-Checked: 2026-12-22
Depends-On: #918、#919、#932
Decision-Gaps: 実機は未確認です（残件）。

# Issue #947 SPD部品を標準Sessionへ接続する

## 目的

SPDの部品を、Playerの標準の操作経路（観察→判断→操作）へつなぎます。
今回は最初のスライスで、代役を使った試験までを対象にします。

## 現状調査

- `spd_*.py`の画面・HUDの部品は、Sessionの経路から使われていませんでした。
- 標準Sessionは`RuntimeComposition`が`DecisionPipeline`を作ります。観測は`ObservationSource`から読みます。
- 操作は`ActionExecutor`が行います。実入力の担当は`live_executor`で差し替えられます。
- 指定が無い場合の実入力はWindows用のため、XvfbのSPDには使えません。
- HUD認識（`spd_hud_recognizer.py`）はPR #1068が変更中のため、今回は編集しません。

## 今回のスライスと残り

今回作るのは[spd_session.py](../../src/ai_game_player/spd_session.py)の4つです。既存のコードは変更しません。

| 部品 | 役割 |
|---|---|
| `SpdObservationSource` | 画面とHUDを観測にし、許可キーを行動候補にします。 |
| `SpdLiveExecutor` | 確認がすべて通った時だけ、許可キーを1回送ります。 |
| `SpdFocusCheck` | 入力フォーカスのウィンドウの題名を確かめます。 |
| `spd_pipeline_factory` | `RuntimeComposition`へ上の実行器を差し込みます。 |

残りは、ホストの起動からの一括の組立て、GUI・CLIの入口、実機の周回です。

```mermaid
flowchart LR
    A[SpdObservationSource] --> B[DecisionPipeline]
    B --> C[Safety・Verifier]
    C --> D[ActionExecutor]
    D --> E[SpdLiveExecutor]
    E --> F[SpdScreenInputAdapter]
```

## 入出力

- 入力は、画面Adapter、座標表、HUD認識部、許可する操作名、対象確認の関数です。
- 観測の`screen_id`は`spd`です。`features`には次の値を入れます。
  - `signature`: 画面PNGのSHA-256です。PNG本体は入れません。
  - `spd_hud`: 読めた値と確信度です。
  - `capture_metadata`: 取得系列の識別子、取得順、取得時刻です。
- 行動候補のIDは`spd:key:操作名`、種類は`key`、表示名はキー名です。
- 出力は標準の`ExecutionResult`です。

## 使い方

```python
def make_executor():
    return SpdLiveExecutor(adapter, layout, allowed, SpdFocusCheck(display, title))

composition = RuntimeComposition(pipeline_factory=spd_pipeline_factory(make_executor))
runtime = composition.create_session_runtime(
    configuration,
    source=SpdObservationSource(adapter, layout, hud, allowed),
    controller=controller,
)
```

`configuration.dry_run`が真なら、何も送りません。`hud`は学習済みの認識部を渡します。

## 安全条件

- 対象ウィンドウ: 送る直前に、入力フォーカスのウィンドウの題名が完全一致することを確かめます。
  - 題名は呼び出し側が指定します。プロセスIDや画面の内容までは保証しません。
  - 確認と送信の間にフォーカスが移る可能性は残ります。専用のXvfbで使う前提です。
- 許可したキーだけ: 座標表にあり、実機で確認済み（`confirmed`）で、許可した操作名だけを扱います。
  - クリックと待ちは扱いません。ID・種類・キー名が表と違う候補は拒否します。
  - `SafetyGuard`の予約キーの拒否と、Verifier・Action Safetyの判定はそのまま通ります。
- 停止要求: 停止、再開前の古い実行、緊急停止を、対象確認の前後で確かめます。停止中は送りません。
  最後の停止確認と実際の送信の間の隙間は残ります。確認と送信は分かれているためです。
  - F12の監視はWindowsだけです。Xvfbでの停止は`RunController`と`EmergencyStop`を使います。
- fail-closed: 次の場合は何も送りません。
  - Sessionへ接続していない実行器を呼んだ場合です。
  - 画面の取得か対象の確認に失敗した場合です。
  - HUDの`depth`か`hp`が読めない場合です。候補が空になります。

## 受入条件の試験

[tests/test_spd_session.py](../../tests/test_spd_session.py)で確かめます。画面・入力・ゲームはすべて代役です。

| 受入条件 | 試験 |
|---|---|
| 標準Sessionから許可キーが1回届く | `test_standard_session_sends_the_allowed_key_once` |
| 既定のdry-runでは送らない | `test_dry_run_session_sends_nothing` |
| 対象が違う・確認に失敗すれば送らない | `test_wrong_target_window_sends_nothing`、`test_failing_target_check_sends_nothing` |
| 停止要求では送らない | `test_stop_during_target_check_sends_nothing` |
| HUDや画面が読めなければ送らない | `test_unreadable_hud_session_sends_nothing`、`test_capture_failure_is_not_replaced_by_a_guess` |
| 許可外の候補は送らない | `test_executor_refuses_unbound_and_altered_candidates` |

## 代替案

- `DecisionPipeline`へ引数を追加する案: `RuntimeComposition`はその引数を渡さないため、工場の差し込みにしました。
- `WindowsInputExecutor`を使う案: XvfbはLinuxで動くため、使えません。
- HUDが読めなくても入力する案: ゲーム中の画面か判断できないため、採りません。

## 範囲外

- 実機での周回、実際の画面取得とキー入力、ゲームの起動は行っていません。
- HUD認識の学習と変更は扱いません。

## 残件

- 実SPDの座標表（キーの割り当てと`confirmed`）を実機で確かめます。
- ウィンドウの題名と`xdotool getwindowfocus getwindowname`の動作を実機で確かめます。
- `SpdHost`の起動から停止までを含む起動口と、学習済みHUD認識部の用意をします。
- タイトルやメニューから階1へ入る操作は扱いません。HUDが読めず、クリックも無いためです。別のスライスにします。
- 階1の周回を実機のログつきで確かめ、この文書へ記録します。#947は閉じません。

## 賢者ミスクへの寄与

- 観点: 画面を見て判断し、決めたキーだけを押す経路を作ります。
- 合格の見方: 代役の試験で、許可キーは1回届き、停止・対象違い・読み取り不能では0回です。
- 反例（差し戻し対象）: 停止後や別のウィンドウへ1回でもキーが届く、または読めない画面で入力します。
