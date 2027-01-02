Spec-Status: PARTIAL
Parent: #947
Last-Checked: 2027-01-02
Depends-On: #918、#919、#932
Decision-Gaps: 実機は未確認です（残件）。

# Issue #947 SPD部品を標準Sessionへ接続する

## 目的

SPDの部品を、Playerの標準の操作経路（観察→判断→操作）へつなぎます。
2つのスライスに分けます。どちらも代役を使った試験までが対象です。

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

ホスト起動からの組立てとCLIの入口は、後の「2つ目のスライス」で作ります。残りはGUIの入口と実機の周回です。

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

## 2つ目のスライス：起動口とHUD字形の保存

Last-Checked: 2027-01-02

最初のスライスの部品を、1つのコマンドで組み立てます。実機は未確認のままです。

### 作るもの

- HUD認識部の字形を、ファイルへ保存して読み込めるようにします。形式はJSONで、版番号を持ちます。
- `python -m ai_game_player.spd_run_cli learn-hud`は、画面PNGとセーブから字形を覚えます。
- `python -m ai_game_player.spd_run_cli run`は、ホスト起動、画面取得、HUD認識、Session、停止を順に行います。

### 入出力

| 引数 | 内容 |
|---|---|
| `--hud-templates` | 字形の保存ファイル。両方の命令で必須です。 |
| `--screen`、`--save` | `learn-hud`の画面PNGと`game.dat`です。 |
| `--spd-root`、`--work-dir`、`--layout` | `run`のゲーム、作業場所、座標表のJSONです。 |
| `--allow` | 送ってよい操作名です。1つ以上を指定します。 |
| `--steps` | 周回の回数です。既定は1、上限は50です。 |
| `--execute` | 指定した時だけ実際にキーを送ります。既定は送りません。 |
| `--window-title` | 送る前に確かめる題名です。既定は`Shattered Pixel Dungeon`で、実機では未確認です。 |
| `--display` | `run`のXvfbの番号です。既定は`:90`、`auto`も指定できます。 |

判断は、外部通信をしない「ローカル規則」を使います。Sessionの記録は`--work-dir`の下の`session`へ残します。

実装は[spd_run_cli.py](../../src/ai_game_player/spd_run_cli.py)と[spd_hud_store.py](../../src/ai_game_player/spd_hud_store.py)です。

### 安全条件と失敗時の挙動

- 字形の保存ファイルが無い、壊れている、版が違う、大きすぎる時は、ホストを起動せず終了コード1にします。
- 座標表の誤り、許可できない操作名、範囲外の`--steps`も、ホストを起動せず終了コード1にします。
- 座標表の幅と高さがホストの固定解像度（1280×720）と違う時も、ホストを起動せず終了コード1にします。
- `--spd-root`と`--work-dir`は、絶対パスに直してからホストへ渡します。ゲームは`--spd-root`を作業ディレクトリにして起動するためです。
- 字形の保存前に、全件へ読込側と同じ検査をかけます。不正な字があれば、既存の保存ファイルを置き換えずに失敗します。
- `run`は、失敗や中断（Ctrl+C）があっても必ずホストを停止します。SIGTERMなどで止めた場合は、ホストの番人がゲームを止めます。
- 操作を見送った回があれば、その場で停止して終了コード1にします。
- `learn-hud`で1項目も覚えられない時は、何も保存せず終了コード1にします。壊れた保存ファイルは上書きしません。
- 操作の確認（許可キー、対象の題名、停止確認）は、最初のスライスの実行器をそのまま使います。
- `learn-hud`は、画面とセーブが同じ時点かを確かめられません。セーブが書き出された直後の画面を使ってください。

### 受入条件の試験

- 保存して読み込んだ認識部が、同じ画面を同じ値に読みます。壊れた保存ファイルは拒否します。
- 代役のホストと画面で、`--execute`が無い時は入力0回、有る時は許可キーだけが届きます。
- 途中で例外が起きても、ホストの停止が1回呼ばれます。

[tests/test_spd_run_cli.py](../../tests/test_spd_run_cli.py)で確かめます。ホスト・画面・入力・復号はすべて代役です。

## 残件

- 実SPDの座標表（キーの割り当てと`confirmed`）を実機で確かめます。
- ウィンドウの題名と`xdotool getwindowfocus getwindowname`の動作を実機で確かめます。
- 起動口と字形の保存は代役の試験までです。実機での起動と字形の学習は未確認です。
- タイトルやメニューから階1へ入る操作は扱いません。HUDが読めず、クリックも無いためです。別のスライスにします。
- 階1の周回を実機のログつきで確かめ、この文書へ記録します。#947は閉じません。

## 賢者ミスクへの寄与

- 観点: 画面を見て判断し、決めたキーだけを押す経路を作ります。
- 合格の見方: 代役の試験で、許可キーは1回届き、停止・対象違い・読み取り不能では0回です。
- 反例（差し戻し対象）: 停止後や別のウィンドウへ1回でもキーが届く、または読めない画面で入力します。
