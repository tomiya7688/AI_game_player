# Issue #402 Temporal Target Stabilizer（追跡器の最初のスライス）

- Spec-Status: READY（副作用のない追跡器だけを実装した。実行経路への接続と残りは「範囲外・残件」に分けた）
- Depends-On: `DetectedElement`（`models.py`、既存）、`iou`（`candidate_identity.py`、既存）
- Related: #258 Shared Frame Producer（frame_id・単調時刻の供給元）、#392 Click Target Resolver（クリック点の解決）、#390 Smooth Cursor Trajectory（移動中の再計画）、#38 Self-Check、#39 Unknownness
- Decision-Gaps: 「最初のスライス」は、複数frameの検出要素をtrackし、平滑化し、安定性を判定して、クリックしてよいか再観測かを返す純粋な部分に限った。Hungarian割当、Kalman、Trace記録、実入力への接続は今回の判断で範囲外とした（理由は「未決事項と判断」）
- 最終確認日: 2026-12-25

## 要約

- 目的: 同じUI要素を複数frameで対応付け、位置と大きさをEMAで平滑化し、動いている対象を古い矩形でクリックしないよう、クリック前に「押してよいか」「再観測すべきか」を決める。
- 状態: 追跡器と判定関数を実装した。副作用はなく、`windows_input.py`・`app.py`・Engineには接続していない。
- 実装: `src/ai_game_player/temporal_target_tracker.py`。試験は `tests/test_temporal_target_tracker.py`（17件）。

## 現状調査

- `DetectedElement`（`models.py`）は `element_id`・`element_type`・`bbox`（`(x, y, 幅, 高さ)`、幅と高さは正）・`source`・`confidence`（0〜1）・`text`・`kind`・`dangerous` を持つ不変の値。tracker はこれを入力に使い、型を変えない。
- `candidate_identity.iou` が2矩形の重なり率を返す。tracker はこれを再利用し、新たな幾何関数を作らない。
- 各観測の時刻は `frame_id` と単調時刻（秒）で受け取る。Shared Frame Producer（#258）が供給する値を想定し、tracker 自身は時計を読まない。
- 既存の `ClickPointResolver`（#392）は、矩形内の安全な一点を選ぶ。本追跡器はその前段で「矩形が今も正しいか」を判定する役を持つ。

## 入出力

### 入力

- `update(frame_id, monotonic_s, detections)`
  - `frame_id`: 整数（bool を除く）。
  - `monotonic_s`: 有限な数（秒）。
  - `detections`: `DetectedElement` の列。上限は256件。
- 不正な型・有限でない時刻・不正な矩形（浮動小数点を含むものなど）は `ValueError` にする。

### 出力

- `TrackingUpdate`: `frame_id`、`monotonic_s`、`tracks`（`TrackState` の列、`track_id` 昇順）、`reset_reason`（全 track を捨てた理由。捨てなければ `None`）。
- `TrackState`: `track_id`、`element_id`、`element_type`、`status`（`tentative` / `stable` / `moving` / `lost` / `ambiguous`）、`bbox`（最新観測の矩形）、`center`・`size`（EMA）、`velocity_px_s`（EMA）、`matched_frames`、`missed_frames`、`confidence`（EMA）、`frame_id`、`monotonic_s`。
- `decide_click(state)` → `ClickDecision`: `action`（`click` か `observe_more`）、`reason`、`track_id`、`point`（`click` のときだけ）、`bbox`。`state` が `None` なら `no_track` で再観測。
- いずれも `to_dict()` で記録用の辞書にできる（Trace へ残す材料）。

## 判定規則としきい値

対応付け（`update`）:

1. 種別（`element_type`）が違えば対応しない。両方に `text` があり食い違えば対応しない。
2. IoU が `MIN_IOU`（0.3）以上、または中心距離が直前の大きい辺の `MAX_CENTER_RATIO`（0.5）倍以内なら候補にする。スコアは `IoU + 0.5 × (1 − 中心距離 / 大きい辺)`。
3. 候補の中で、同じ検出または同じ track と取り合い、スコア差が `AMBIGUITY_MARGIN`（0.1）以内のものは競合とする。競合に関係する track と検出は、残りの候補も含めて割り当てない。競合に関係する track は `ambiguous`、検出は新しい track にしない。競合の判定はスコア順の隣接比較で行い、候補数の二乗の処理量にしない。
4. 残りの候補をスコア順（同点は track・検出の順）に一対一で割り当てる（決定的な貪欲法。Hungarian は行わない）。

状態の更新:

- 一致した track: 中心の移動量（生の観測どうし）または大きさの変化が `STILL_TOLERANCE_PX`（2px）を超えたら移動あり。移動があれば `matched_frames` を1に戻し、なければ +1。
- 速度は生の中心差を経過時間で割り、EMA（`EMA_ALPHA` = 0.5）で平滑化する。
- 中心・大きさ・信頼度も EMA（0.5）で更新する。
- 一致しなかった track: `missed_frames` を +1 し、`matched_frames` を0にする。`MAX_MISSED_FRAMES`（2）を超えたら捨てる。
- 未一致で競合していない検出: 新しい track（`tentative`）にする。

状態の決定（優先順位順）:

1. 競合していた → `ambiguous`
2. 見失っている → `lost`
3. このフレームで移動あり → `moving`
4. `matched_frames` ≥ `MIN_STABLE_MATCHES`（2） → `stable`
5. それ以外 → `tentative`

判定（`decide_click`）:

- `None` → `observe_more`（`no_track`）
- `ambiguous` → `observe_more`（`ambiguous_identity`）
- `lost` → `observe_more`（`lost`）
- `moving` → `observe_more`（`moving`）
- `tentative` → `observe_more`（`unconfirmed`）
- `stable` だが信頼度が `MIN_CLICK_CONFIDENCE`（0.5）未満 → `observe_more`（`low_confidence`）
- `stable` だが平滑化中心と最新の中心の差が2pxを超える → `observe_more`（`settling`）
- 上記すべてを満たす `stable` → `click`。点は平滑化中心を四捨五入した値。

## fail-closed の扱い

- 追跡が途切れた、順序が崩れた、競合した、上限を超えた、信頼度が低い、のいずれでも `click` にしない。
- 順序が崩れた（`frame_id` か `monotonic_s` が前回以下）→ 全 track を捨て、`reset_reason=non_monotonic_frame`。古い位置を根拠にしない。
- 検出が256件を超える → 全 track を捨て、検出は採用しない（`too_many_detections`）。
- 不正な入力は例外にする。黙って既定値を使わない。

## 安定 UI の遅延

- 静止した要素は2観測（連続した2フレーム）で `stable` になる。3フレーム目を待つ固定の遅延は入れない。
- 移動中は移動が止まり、もう1フレーム一致して初めて `stable` になる。固定の sleep は使わない。

## テスト（完了条件との対応）

| 完了条件 | 試験 |
|---|---|
| 複数frameの同一UI elementをtrackできる | `test_same_element_keeps_track_id`、`test_two_separate_buttons_keep_their_identity` |
| bbox位置/sizeの変化と速度を算出できる | `test_velocity_is_estimated_from_monotonic_time`、`test_size_change_counts_as_motion` |
| stable / moving / lostを区別できる | `test_two_still_frames_are_stable_and_clickable`、`test_animation_is_not_clicked_until_it_rests`、`test_disappearance_is_lost_then_dropped` |
| moving targetを古いbboxでclickしない | `test_animation_is_not_clicked_until_it_rests`、`test_unsettled_smoothed_center_blocks_click` |
| cursor movement中の小さいtarget移動をboundedにretargetできる | 範囲外（#390 で扱う。下記） |
| 大きい移動/identity ambiguityでcancel + re-observeできる | `test_large_jump_starts_new_track`、`test_identical_duplicates_are_ambiguous`、`test_type_mismatch_is_not_associated` |
| frame_id/monotonic timestampを利用する | `test_non_monotonic_frame_resets_tracks`、`test_velocity_is_estimated_from_monotonic_time` |
| track/stability evidenceをTraceへ残せる | `test_trace_dicts_are_json_serializable`（辞書化まで。Trace への書込みは未接続） |
| synthetic animation/layout-shift fixtureのtestがある | `test_animation_is_not_clicked_until_it_rests`、`test_large_jump_starts_new_track` |
| stable UIの通常latencyが不必要に増えない | `test_stable_ui_needs_no_extra_frames` |

低信頼度、上限超過、入力不正の扱いは `test_low_confidence_is_not_clicked`、`test_too_many_detections_resets`、`test_invalid_inputs_are_rejected` で確認する。

## 未決事項と判断

- Hungarian 割当: 今回は行わない。候補数が少ない前提で決定的な貪欲法にし、競合は割り当てず曖昧として扱う。密度が問題になった時に別途測る。
- Kalman フィルタ: 今回は EMA のみ。必要性は実測していない。
- 実行経路への接続（`windows_input.py`、`app.py`）: 今回は行わない。`decide_click` の結果を使う側は後続の Issue で決める。
- Trace・metrics への書込み: 辞書化まで。記録する場所と頻度は後続で決める。

## 範囲外・残件

- 移動中の bounded retarget と cancel（#390 の cursor trajectory 中の再計画）。tracker は移動中を `observe_more` と判定するところまでを担う。
- Unknownness / Self-Check への motion evidence の供給。
- `ClickPointResolver`（#392）への最新の幾何の受け渡し。
- video object tracking、gameplay の追跡、optical flow は対象外。
