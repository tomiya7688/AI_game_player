# Issue #506: GUI操作ループの固定1000msをCadence Policyへ置き換える

Spec-Status: READY（一部は残件。下記「残件」を参照）

Depends-On: なし（#475 は closed を確認済み）。

Decision-Gaps: UI選択・永続化は app.py の行数上限（後述）により本PRでは行わない。残件として記録する。

Parent: #19 / #161 / #409 / #411 / #425 / #44（関連）

## 目的

連続実行（GUI の「連続実行」ボタン）の操作間隔は `app.py` の `LOOP_STEP_DELAY_MS = 1000` で全ゲーム共通に固定されている。ターン制ゲームの既定としては妥当でも、FPS 等の高速ゲームでは操作頻度が足りず、逆に軽いゲームでは無駄に待つ。間隔を「ゲーム・Scene・測定値に応じて選べる Policy」へ分離し、既定値は現状と同じ 1000ms のままにする。

## 現状調査

- `src/ai_game_player/app.py` L49: `LOOP_STEP_DELAY_MS = 1000`。L1319: `self.session_controller.start_loop("execute", LOOP_STEP_DELAY_MS)` で固定値を渡している。
- `src/ai_game_player/game_session.py` `GameSessionController.start_loop(command, interval_ms=1000)`: `interval_ms <= 0` を拒否し、`_schedule_next` で `interval_ms` の遅延を予約する。
  - 次の step は前 step の `complete_step`（非同期）または同期判定の完了後に予約される。前 step が終わるまで次は予約されないため、操作の重複と queue の蓄積は起きない。
  - `has_pending_step` と `_loop_generation` により、stop・rearm・古い callback を無効化している。
- `app.py` の上限: `tools/check_file_size.py` は 1,000 行を超えるファイルの増加を違反にする（`judge`）。`app.py` は現在 1,482 行のため、本PRで `app.py` の行数を増やせない。
- UI の連続実行に Profile 選択は無い。Headless の連続実行入口は `src` に見当たらない（`rg -i headless src` の結果は設定・テスト用の名前のみ）。
- 既存テスト: `tests/test_game_session.py` の `FakeScheduler` は `delays` を記録する。`tests/test_live_execution_validation.py` の fake は `start_loop(command, interval_ms=1000)` の形を使う。

## 入出力

- 入力: `CadenceProfile`（`fixed` / `turn_based` / `fast_realtime` / `auto`）、`fixed_interval_ms`（fixed の値、既定 1000）、`measured_critical_path_p95_ms`（auto 用、任意）。
- 出力: `CadenceDecision`（`interval_ms: int`、`source: str`（`profile` / `clamped_min` / `clamped_max` / `fallback_default`））。
- 計測（別途、`GameSessionController` 内）: スケジュール待ち（予約時刻から実行時刻までの遅れ）と実効の critical path（loop 発火から次の予約までの時間）を、有界の窓（最新 200 件）に保存し、p50 / p95 を返す。

## 上限と既定値

| 項目 | 値 | 根拠 |
| --- | --- | --- |
| 既定（fixed / auto fallback） | 1000ms | 現状の挙動を維持する（後方互換） |
| turn_based | 1000ms | ターン制の既定と同じ |
| fast_realtime | 200ms | 高速ゲームの短い操作間隔。下限より大きく、既存の停止確認（100ms）より遅い |
| 下限 | 100ms | `app.py` の `GLOBAL_STOP_POLL_INTERVAL_MS`（100ms）と同じ値。これより短いと停止・ループ判定が追いつかず、busy-spin に近づくため。`action_cadence.py` は `app.py` を import しないため同じ値を別定数で持つ |
| 上限 | 60000ms | 連続実行が事実上止まって見える値を防ぐ |
| 計測窓 | 200件 | 有界。メモリを増やさない |

下限は緩めない。Policy を通した場合（`start_loop(profile=...)` を指定した時）は、100ms 未満を下限へ上げ、`source` を `clamped_min` にする。0 以下は `ValueError` とする（現行の `start_loop` と同じ）。

`start_loop` の `profile` を省略した時は、従来どおり `interval_ms` をそのまま使う。既存の呼出し元とテストの間隔（1ms 等）を変えないためである。GUI（`app.py`）は `profile` を渡さず、現行の 1000ms を使う。

## 処理の流れ

```mermaid
flowchart LR
    A[GUI/Headless の Profile] --> B[resolve_loop_interval_ms]
    B -->|interval_ms| C[GameSessionController.start_loop]
    C --> D[_schedule_next: 予約時刻を記録]
    D --> E[_run_loop_step: 遅れを計測]
    E --> F[step 実行・complete_step]
    F --> G[critical path を計測]
    G --> D
```

- `auto` は計測の p95 が与えられた時だけ `clamp(p95, 下限, 上限)` を使い、無ければ 1000ms に戻す（`fallback_default`）。
- 実効間隔は「予約間隔＋step の処理時間」であり、step の処理時間を含めて次の予約をしない（待ちを縮めるだけで、重複は起きない）。

## 失敗時の扱い

- 不正な profile・0 以下の間隔: `ValueError`。`start_loop` は開始せず、GUI は既存のエラーダイアログ経路で通知する。
- 下限未満: 下限へ丸め、`source` に記録する。エラーにはしない。
- 計測値が空・負・非数: 計測を捨て、`fallback_default` にする。
- 安全境界（Stop、入力権限、observation freshness、hold TTL、safety lease）は変更しない。最速の fast_realtime でも `ensure_running` と stop/rearm の経路を通る。

## 受入条件ごとの試験

| 受入条件 | 試験 | 種別 |
| --- | --- | --- |
| UI/Headless で Profile を選択・保存できる | 残件（下記）。`start_loop(profile=...)` の API のみ実装 | 未実装（GUI） |
| 現行 1000ms を後方互換の既定にできる | `resolve(FIXED)` が 1000 を返す。`profile` 省略時は `interval_ms` を変えない（`tests/test_action_cadence.py`） | 単体 |
| fast profile で独立した短い間隔を選べる（下限以上） | `resolve(FAST_REALTIME)` が 200、fixed 50 は 100 に丸まる | 単体 |
| step 処理中に次の操作が重複しない | deferred step の保留中は次の予約が作られず、完了後に1回だけ予約される（fast 間隔でも） | 単体（game_session） |
| stop / cancel / rearm、capture freshness / phase 変化の回帰 | 既存の `tests/test_game_session.py` と `tests/test_app_stop_paths.py` を fast 間隔で実行 | 回帰 |
| scheduling wait と critical path の p50/p95 を分離測定 | fake clock で遅れ50ms・処理20msを与え、2つの窓の p50 が分かれて記録されること。窓の上限と不正値の除外も確認 | 単体（決定的。実時間の計測はしない） |
| FPS / turn-based / fallback fixture で Policy の動作を検証 | FPS 相当（fast 200ms）、ターン制（1000ms）、計測なし auto（1000ms fallback）、計測あり auto の上下限を検証 | 単体 |

実時間のベンチマークは CI の揺れが大きいため、本PRの試験は fake clock で決定的に行う。実ゲームでの p50/p95 の改善効果は残件とする。

## 残件

- UI の Profile 選択・保存、Headless の入口と保存先（設定の永続化）は未実装。`start_loop(profile=...)` は用意済みで、GUI から渡すだけで接続できる。理由: `app.py` が 1,000 行上限を超えており、行数を増やせない（`tools/check_file_size.py`）。UI 部品は `app.py` 外へ分割してから追加する必要がある。
- 実ゲームでの fast profile の効果（p50/p95 の実測、Action 精度への影響）は未確認。
- auto の実測 profile（#409 / #425 の Budget 連携）は未接続。本PRは p95 を引数で受けるだけとする。
- 関連する #475 は closed 済み。
