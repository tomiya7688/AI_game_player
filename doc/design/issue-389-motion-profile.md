Spec-Status: READY（今回のスライス）
Depends-On: #391（キーの時間構造。完了）、#392（クリック点の解決。完了）、#33（SafetyGuard）、#40（Fail-safe Runtime）、#367（Windows入力の失敗処理）。#401（Fitts則）は未実装で、今回は扱わない。
Decision-Gaps: 既定値（速さ、移動時間の下限と上限、クリックの押下時間など）は、実機で測る前の暫定値です。経路の形の生成、賢者ミスク向けの具体値、慎重プロファイルの値は決めていません。
Parent: #388
Last-Checked: 2026-12-25

# Issue #389 Player Input Motion Profile（共通契約と時間列への展開）

## 要約

マウスとキーボードの操作感（速さ、加減速、押下時間、連打の間隔）を、1つの版付きの設定にまとめる契約を作ります。意味Action（click、double_click、key）を、時刻つきの入力計画（InputPlan）へ展開する純粋な関数を作ります。時計と待ちは注入するため、テストは実時間の待ちなしで決定的に行えます。実際の入力送信と`WindowsInputExecutor`への接続は、このスライスでは行いません。

## 現状調査

| 対象 | 状態 | 今回の扱い |
|---|---|---|
| `src/ai_game_player/key_timing.py` | #391で追加。`KeyTimingProfile`（tap、間隔、repeat、上限）、`plan_key_action`（キー解析、禁止組合せ、時間の検査）、`KeyPlan` | キー部分は再利用する。修飾キーの順と禁止組合せの検査を重複させない |
| `src/ai_game_player/spd_motion.py` | SPD用の`MotionSettings`と、揺らぎのある経路`plan_mouse_path`。範囲定数（速さ、揺らぎ、キーの押下、連打）を持つ | 範囲定数だけを再利用する。`MotionSettings`とSPD経路は変更しない |
| `src/ai_game_player/windows_input.py` | `WindowsInputExecutor.execute`が`click`・`double_click`・`key`・`wait`を扱う。二重クリックの間隔0.05秒、クリックの押下は即時 | 今回は変更しない。接続は残件 |
| `src/ai_game_player/click_target_resolver.py`（#392） | bboxから操作点を1つ決める。位置の読取はしない | 呼出し側が点を渡す形にする |
| `src/ai_game_player/models.py` | `ActionCandidate`（kind、label、x、y、bbox、hold_seconds） | 読むだけで変更しない |

## 今回のスライス

- 新規`src/ai_game_player/input_motion_profile.py`
  - `MouseMotionProfile`: マウス移動の速さ、最短と最長の移動時間、加減速（`Easing`）、経路の形（`PathStyle`）、横ずれの上限、更新間隔、クリックの押下時間、二重クリックの間隔。
  - `InputMotionProfile`: 版（1のみ）、マウス、キー（`KeyTimingProfile`をそのまま使う）、1操作の総時間の上限。
  - `load_input_motion_profile`: 辞書から版付きの設定を作る。未知の項目と不正な列挙は拒否する。
  - `mouse_travel_seconds`: 距離を速さで割り、最短と最長に収める。
  - `expand_action`: click・double_clickは移動・押下・保持・離すの列、keyは修飾キーの押下・主キーの押下・保持・離す・修飾キーの逆順の離す、の列にする。
  - `run_input_plan`: 注入した`MotionScheduler`（now、sleep、should_stop）で段階を開始時刻どおりに渡す。停止要求や例外の時は、押したままの入力を逆順に離す。
- 新規`tests/test_input_motion_profile.py`（16件、Fakeの時計だけを使う）。

## 設定の検査

| 項目 | 範囲・条件 | 出典 |
|---|---|---|
| 速さ | 10〜2000 px/秒 | `spd_motion.SPEED_RANGE_PX_PER_S` |
| 横ずれ | 0〜40 px。`direct`は0 | `spd_motion.WOBBLE_RANGE_PX` |
| 押下時間（クリック） | 0.01〜2秒 | `spd_motion.KEY_HOLD_RANGE_S` |
| 移動時間 | 最短0〜5秒、最長は正で5秒以下、最短は最長以下 | `key_timing.ACTION_SECONDS_LIMIT_S` |
| 更新間隔 | 0.01〜1秒（0は無限ループの原因になるため拒否） | 新規の範囲定数 |
| 二重クリックの間隔 | 0.01〜1秒 | 新規の範囲定数 |
| 1操作の総時間の上限 | 0.01〜5秒。キーの上限以上、マウスの（最長移動＋押下）以上 | 矛盾する設定を構築時に拒否する |
| 版 | 1だけ受理 | 設計上の固定値 |

値の型は、`bool`、文字列、有限でない数を拒否します。丸めはしません。

## 入出力

- 入力: `ActionCandidate`（click・double_clickはx、yが必須）、現在のカーソル位置（呼出し側が渡す）、`InputMotionProfile`、台帳の期限、定義済みキー名、打鍵回数。
- 出力: `InputPlan`。段階（`InputStep`）は開始時刻、長さ、種類、キー名、移動の出発点と目標、加減速、経路の形、更新間隔、横ずれを持つ。点の列は持たない。

## 手順（処理の流れ）

1. `expand_action`がkindで分岐する。click・double_clickはクリックの展開、keyはキーの展開。他の種類は拒否する。
2. クリックは、距離が0より大きい時だけ移動を入れる。移動時間は`mouse_travel_seconds`で決める。その後、押下・保持・離すを入れる。二重クリックは間に間隔を入れる。
3. キーは`plan_key_action`で検査済みの`KeyPlan`を作り、打鍵ごとに修飾キーを押し、主キーを押して保持し、主キーを離し、修飾キーを逆順に離す。打鍵の間に繰り返し間隔を入れる。
4. 総時間が上限を超えたら拒否する。
5. `run_input_plan`は段階ごとに停止要求を確かめながら待つ。待ちは0.02秒ごとに区切る。停止要求や例外の時は、押したままの入力を逆順に離す。

## 安全性

- 押下の途中で台帳の期限が切れるクリックは拒否する（`click_down_seconds`が`hold_ttl_seconds`以上）。
- キーの禁止組合せ（ALT+F4など）と未定義キーは、`key_timing`の検査で拒否する。
- 計画は必ず離す段階で終わる。途中で止まっても、押したままの入力を離す。
- 実際の送信をしないため、この段階では実入力は起きない。

## テスト

`tests/test_input_motion_profile.py`（16件、実時間の待ちなし）

- 既定値が検査を通り、版が1であること。
- 範囲外、型違い、矛盾する設定（最短が最長より長い、DIRECTに横ずれ、キーの上限が共通の上限を超える、マウスの合計が上限を超える）を拒否すること。
- 辞書からの読込: 既知の項目を受理し、未知の項目、不正な列挙、版違いを拒否すること。
- 移動時間の計算: 距離0、中間、最短未満、最長超え。
- クリックの展開（順序と時刻、移動なし、二重クリック、座標なし、押下が台帳期限以上、未対応の種類）。
- キーの展開（tap、明示のhold、修飾キーの順と逆順、繰り返しの間隔と総時間、禁止組合せ、未定義キー、回数の上限）。
- 停止時の解放（クリック、修飾キー付き）、emitの例外時の解放と再送出。

## 完了条件（今回のスライス）

- [x] 版付きで検査される入力の設定がある（`InputMotionProfile`、`load_input_motion_profile`）。
- [x] マウス移動の時間を距離から決められる（`mouse_travel_seconds`）。
- [x] 加減速と更新間隔を指定できる（`MouseMotionProfile.easing`、`update_cadence_seconds`）。
- [x] 経路の形、横ずれを設定として指定できる（検査まで。点の生成は残件）。
- [x] キーの tap・hold・間隔・repeatを指定できる（`KeyTimingProfile`を再利用）。
- [x] 総時間の上限がある。
- [x] Fakeの時計で決定的に試験できる（`run_input_plan`）。
- [x] 不正・危険な設定を拒否できる（テストで確認）。
- [ ] マウスとキーボードの両方がProfileを使うこと（Executorへの接続は残件）。
- [ ] 緩いcurve・meanderの点の生成（残件）。

## 範囲外・残件

- `WindowsInputExecutor`とX11の実行への接続。`click`・`key`を計画に従って送るのは次の段階。
- 経路の点の生成（`gentle_curve`・`meander`）。既存の`spd_motion.plan_mouse_path`の再利用可否は、接続時に決める。
- `ActionCandidate`からのrepeat指定（今は`expand_action`の引数だけ）。
- #401のFitts則による移動時間、seedによる再現可能な揺らぎ（anti-cheat回避のランダム性は非対象）。
- 実機での既定値の測定、賢者ミスク向けの具体的な値。
- SafetyGuardとの結線（意味Actionを評価し、計画中のFail-safe不変条件を維持する）。
