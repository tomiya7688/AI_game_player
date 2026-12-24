Spec-Status: READY（今回のスライス）
Depends-On: #389（Input Motion Profile、完了）、#390（Smooth Cursor Trajectory、origin/main の PR #1126 で完了）、#392（Click Target Resolver、完了）。#388 は親。
Decision-Gaps: a（切片）と b（傾き）の既定値は実機で測る前の暫定値です。実ゲームでの体感の調整、マスク・多角形の有効幅の契約、自動学習は決めていません。
Parent: #388
Last-Checked: 2026-12-25

# Issue #401 Fitts-law Movement Timing（距離と対象の有効幅から移動時間を決める）

## 要約

マウス移動の時間を、距離 D と移動方向に沿った対象の有効幅 W から Fitts の式 `MT = a + b * log2(1 + D / W)` で決められるようにします。対象の大きさが無い・不正な時は既存の距離比例の時間に戻します。既定では無効にし、`MouseMotionProfile` の設定で有効化します。時間は既存の最短と最長の範囲に収めます。移動中の停止確認の間隔は変えません。

## 現状調査

| 対象 | 状態 | 今回の扱い |
|---|---|---|
| `src/ai_game_player/input_motion_profile.py` | `mouse_travel_seconds` が距離を速さで割って最短と最長に収める。`expand_action` の `_expand_click` が移動段階の長さに使う | 既存の関数は変えない。Fitts の計算を追加し、`_expand_click` で有効時だけ使う |
| `src/ai_game_player/cursor_trajectory.py`（#390） | `step.duration_seconds` を経路の全長として使う。移動の長さを決めない | 変更しない。`MOVE_CURSOR` の段階の長さが Fitts の結果になるため自動的に接続される |
| `src/ai_game_player/click_target_resolver.py`（#392） | `bbox` から操作点を1つ決める | 変更しない。`ActionCandidate.bbox` を有効幅の入力として読む |
| `src/ai_game_player/models.py` | `ActionCandidate.bbox` は `(x, y, 幅, 高さ)` で、x・y と同じ座標系 | 読むだけ |
| `src/ai_game_player/windows_input.py` | `_execute_mouse_click` が、window内の座標へ x・y を平行移動してから `expand_action` を呼ぶ。`bbox` は移動していない | `bbox` も同じ量だけ平行移動する（座標系を揃えるため） |

## 式と上下限

- 距離 `D = hypot(目標 - 出発)`（px）。
- 有効幅 `W`: 出発から目標への単位方向 `u` に沿い、目標点を通る直線が `bbox` の内側に作る線分の長さ（px）。矩形の中心に目標がある時は、方向に沿った対象の全幅になる。
  - 目標点が `bbox` の内側（左右上下とも `[左, 左+幅)`）にない、`W` が0以下、または有限でない時は「不明」とする。
- 指数 `ID = log2(1 + D / W)`。
- 所要時間 `MT = a + b * ID`。ただし `D = 0` の時は移動なしとして `0` を返す（既存と同じ）。
- 上下限: `MT` を既存の `min_travel_seconds` と `max_travel_seconds` に収める。`max_travel_seconds` は既に `max_action_seconds` 以下に検査されているため、1操作の総時間の上限を超えない。
- 設定の範囲: `fitts_a_seconds` は `[0, ACTION_SECONDS_LIMIT_S]`、`fitts_b_seconds_per_bit` は `[0, 1]`。有効化の `fitts_enabled` は真偽値のみ。

## 失敗時の挙動（既存の距離比例へ戻す）

| 条件 | 結果 | `source` |
|---|---|---|
| `fitts_enabled` が偽（既定） | 既存の `mouse_travel_seconds` と同じ値 | `distance` |
| 有効だが `bbox` が無い | 既存の値 | `fallback` |
| 有効だが目標が `bbox` の外、または `W` が不正 | 既存の値 | `fallback` |
| 距離 `D = 0` | 0秒（移動なし） | `distance` |

不正な設定（範囲外、型違い）は `MouseMotionProfile` の生成時に `ValueError` にする。実行時の不正な値で動作を止めることはしない。

## 記録（根拠の確認）

`MovementTiming`（距離、有効幅、ID、解決した所要時間、`source`）を作る。`InputPlan.movement` に入れ、`expand_action` の結果から読めるようにする。Trace（Event）への書出しは残件（下記）。

## 変更するファイル

- `src/ai_game_player/input_motion_profile.py`: 設定3項目、`effective_target_width`、`fitts_index_of_difficulty`、`mouse_travel_timing`、`MovementTiming`、`_expand_click` の接続
- `src/ai_game_player/windows_input.py`: window内の座標へ移すときに `bbox` も平行移動する
- `tests/test_input_motion_profile.py`: 単体試験を追加
- `doc/versions.md`、`doc/design/issue-401-fitts-timing.md`（本書）

## テスト（完了条件との対応）

| 完了条件 | テスト |
|---|---|
| 距離と有効幅から移動時間を算出できる | `test_fitts_duration_uses_distance_and_chord_width` |
| 同距離なら小さい対象の方が長い | `test_smaller_target_takes_longer_at_same_distance` |
| 同じ対象の大きさなら遠い方が長い | `test_farther_target_takes_longer_at_same_width` |
| Profileごとに a・b を変えられる | `test_fitts_parameters_are_profile_settings` |
| 上下限に収まる | `test_fitts_duration_is_clamped_to_travel_bounds` |
| 大きさ不明で安全なfallback | `test_missing_or_invalid_target_size_falls_back_to_distance` |
| 既定（無効）で既存の値と同じ | `test_fitts_disabled_keeps_legacy_duration` |
| 移動段階の長さへ接続される | `test_expand_click_uses_fitts_duration_for_move_step` |
| 目標の矩形から有効幅を得る（縦・横の方向） | `test_effective_width_follows_movement_axis` |
| 決定的（時計を注入） | 既存の `FakeScheduler` で `run_input_plan` の時刻を確認する試験 |
| 根拠（距離・幅・ID・時間）を読める | `test_movement_timing_records_inputs` |

## 範囲外・残件

- マスクや多角形の有効幅（Resolverからの契約）は今回は作らない。矩形の `bbox` だけを扱う。
- Trace（Event）への書出しと、`WindowsInputExecutor` の実機試験は残件。今回は `InputPlan.movement` まで。
- 既定の `a` と `b` の値の実測、賢者ミスク向けの値、自動学習は行わない。
- 実マウス入力での確認は行わない。
