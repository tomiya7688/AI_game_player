# Issue #1019 Windows 計画比較の先頭 episode で、描画準備を初回観測の期限の外に出す

- Spec-Status: READY
- Depends-On: なし（既存の planner 起動待ち `wait_for_reference_2048_planner_ready` の型を全プロバイダへ広げる）
- Decision-Gaps: なし（待ちの信号・上限値・配置は本書で決定。根拠は下記）
- Parent: #795（Windows 長枠比較）、#808（preflight の期限の扱い）

## 要約

- 目的: seed 479 の Windows 計画比較で、先頭 episode（cycling）が冷えたブラウザの初回観測で 45 秒の期限を使い切って失敗する問題を直す。
- 状態: 実装済み（PR #1020）。冷えた Windows runner での効果は未確認（CI の実測で確認する）。
- 最終確認日: 2026-12-14
- 関連: #1019（本件）、#1018（PR で再発）、#795、#808

## 背景と目的

CI の Windows 計画比較（seed 479, `--max-steps 12`）は、cycling・baseline・planner の順に 3 episode を走らせる。各 episode は新しいブラウザ（2048 の参照ゲーム）を起動する。2026-12-14 時点で、次の失敗が 2 回出ている。

- main `defa4eb`（前回の stall の件）
- PR #1018 の 1 回目（run 49247040336、attempt 1）。失敗は `comparison preflight ready deadline expired`、失敗段階は `initial_observation`。

CI ログの数値は、同じ cycling の初回観測です。

| 項目 | 成功 run | 失敗 run（attempt 1） |
|---|---|---|
| capture | 4.9 ms | 12,973 ms |
| board_adaptation | 132 ms | 8,169 ms |
| retry_wait | なし | 23,528 ms |
| heartbeat の renewals | 成功（後続） | 0（判断に到達せず） |

失敗した episode の合計は、観測予算 `SCREEN_READY_TIMEOUT_SECONDS`（45 秒）にほぼ一致する。後続の baseline と planner は同じ run で成功している。

## 現状調査

- `tools/compare_2048_windows_planning.py` の `run_episode` は、planner のときだけ起動待ちをします。
  - 起動待ちは `wait_for_reference_2048_planner_ready` で、`budget = planner_search_budget(episode)` を使います。
  - cycling と baseline には起動待ちがありません。
- その後の `phase = "initial_observation"` で、`ready_deadline = time.monotonic() + SCREEN_READY_TIMEOUT_SECONDS` を置きます。
  - この期限を `capture_preflight` へ渡します。
  - このため冷えた描画の時間が観測予算を消費します。
- `tools/run_2048_campaign.py` の `observe(timeout_seconds=…)` は、盤面が実行可能になるまで再試行します。
  - 再試行の間隔は `SCREEN_READY_POLL_SECONDS` です。
  - 失敗時の `retry_wait` は、盤面が実行可能になるまでの待ち時間を表します。
- planner 用の起動待ちは、planner ワーカーの往復だけを見る。ブラウザの描画は見ていない。
- 失敗時の診断（`reference_game_failure_diagnostics`）では、失敗後の時点で描画の状態が揃っていました。
  - 具体的には `ready_state=complete`、`visible=true`、`focused=true` です。
  - GameManager などのコンストラクタも `true` と観測されています。
- つまり、失敗後には描画は完了していました。

## 代替案と不採用理由

- 45 秒の観測予算を延ばす: 観測の期限を緩めることになり、本当の遅い観測まで隠すため不採用。過去の #808 と f5c47e3 のようにテストの期限を広げる対処も、根本原因を直さないため不採用。
- 先頭 episode だけ起動待ちを入れる: プロバイダごとに前提が変わり、比較の公平性を壊すため不採用。
- 観測ループの `retry_wait` だけを延ばす: 観測の意味（盤面が実行可能になったこと）を変えるため不採用。
- 採用: 入力を送らない描画準備待ちを、全プロバイダ共通で、初回観測の期限より前に置く。上限は新しい定数で持ち、期限切れは専用の例外で報告する。planner の起動待ちと同じ型。

## 成果物

- `tools/reference_game_2048_launcher.py`:
  - `classify_page_frame(frame)`（描画済み・空白の判定）。
  - `probe_page_render(capture=None)`（所有 window の生 frame を 1 枚取る。失敗は `capture_unavailable`）。
- `tools/compare_2048_windows_planning.py`:
  - `page_probe_for(episode)` と `wait_for_comparison_page_ready(probe, deadline_monotonic, ...)`。
  - 定数 `PAGE_READY_TIMEOUT_SECONDS` ほか。
  - `run_episode` の `phase = "page_readiness"` への接続。
- `tests/test_compare_2048_page_readiness.py`: 上記の単体試験。
- 結果ファイル: episode の `page_ready`（`status`・`wait_ms`・`probe`）。

## 入出力

- 新しい定数: `PAGE_READY_TIMEOUT_SECONDS = 60.0`（描画準備の上限。`SCREEN_READY_TIMEOUT_SECONDS` とは別）。
- 新しい関数（`tools/compare_2048_windows_planning.py` 内、または既存の launcher の診断 API を使う）: 描画準備を入力なしで待つ。戻り値は `{"status": "ready" | "timeout", "wait_ms": 数値, "probe": 直近の描画状態}`。
- 結果の記録: episode の結果に `page_ready` を追加する。`wait_ms` は CI で実測できるようにする。
- 例外: 期限切れは `RuntimeError("comparison page readiness deadline expired")`。既存の `ready deadline expired` とは文言を分ける。

## 手順

1. `run_episode` で、`ReferenceGame2048Episode` を作った直後、`phase = "page_readiness"` として描画準備を待つ（全プロバイダ共通。planner の起動待ちは従来どおり）。
2. 待ちは入力を送らない。描画状態の確認だけを行う。
   - 実装では、所有 window の生 frame を 1 枚取る。
   - 標本画素の異なる色数で「描画済み（4色以上）」か「空白（1色）」かを判定する。
   - 関数は `ReferenceGame2048Launcher.probe_page_render` と `classify_page_frame` です。
   - 盤面の認識はしない（それは観測の仕事）。
   - 既存の CDP 診断（`reference_browser_diagnostics.inspect_failed_browser`）は使わない。失敗後に 1 回だけ呼ぶ設計で、デバッグポートを既定経路に持たないため。
   - 描画済みが 2 フレーム連続したら ready とする。ただし、判定の後に上限を過ぎていた場合は ready にせず timeout とする（上限内に 2 フレーム揃った場合だけ ready）。
   - capture_unavailable（キャプチャ取得失敗）が 8 回連続したら capture_unavailable として失敗する（期限を待たない）。
3. 待ちが `ready` になってから、`ready_deadline` を設定して `initial_observation` へ進む。ここで設定する期限は従来の 45 秒のまま。
4. 待ちが `timeout` または `capture_unavailable` なら、例外で止める。観測予算は使わず、失敗段階は `page_readiness` と記録する。
   - `capture_unavailable` の文言は `comparison page readiness capture unavailable` とし、timeout の文言とは分ける。
5. episode の結果へ `page_ready` を記録する（成功・失敗のどちらでも）。

## テスト

- 単体（決定論的）: 描画状態が `ready` になるまで待ち、`ready` で戻る。`timeout` で専用の例外になる。
- 単体: 空白 frame（1色）は描画済みと判定しない。
- 単体: 待ちの間、入力経路（`send_input` 相当）が呼ばれないこと。
- 単体: 全プロバイダ（cycling・baseline・planner）が同じ順序（描画準備 → `initial_observation`）で進むこと。
- 既存: `tests/test_comparison_preflight.py`・`tests/test_preflight_failure_debug.py` が無変更で通ること（期限の意味論を変えていないことの確認）。
- CI: Windows 計画比較（seed 479）で、cycling 初回の `page_ready.wait_ms` と成功を、3 回連続の main run で確認する。

## 完了条件

- 上のテストが通る（単独実行と `finish_task`）。
- 比較ツールの変更後、Windows 計画比較（seed 479）が連続 3 回成功する。失敗時は `page_readiness` か `initial_observation` のどちらで止まったかを記録する。
- 完了報告に、`page_ready.wait_ms` と `observation_stage_ms` の実測を書く。

## 範囲外・残件

- 盤面が実行可能になるまでの遅さ（`retry_wait`）そのものは、本件では直さない。描画準備で解消されない場合は、別 Issue で扱う。
- 再現手段: ローカルでは温まった状態でしか再現できない。冷えた runner の再現は CI 実測で確認する。
- 他の比較（長枠比較、Windows 長 seed 486 など）への横展開は、同じ症状が出た時点で個別に扱う。

## 賢者ミスクへの寄与

本件は、判断機の性能や挙動を変えず、比較の計測が起動の遅さで偽りの失敗を出す問題を直すものです。入力を送らない描画準備だけを待つため、「人の入力に頼らない」の観点を弱めません。判断の期限と観測の期限は変えず、比較の前提をプロバイダ間で揃えるだけです。
