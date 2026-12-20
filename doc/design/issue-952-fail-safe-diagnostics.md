# Issue #952 fail-safe 経路で握りつぶされた例外を診断に残す

- Spec-Status: READY
- Depends-On: なし
- Decision-Gaps: なし（記録先・箇所ごとの扱いは本書で決定。根拠は下記「設計判断」）
- Parent: #952（Safety: fail-safe経路の握りつぶし）

## 要約

- 目的: `fail_safe_runtime.py` の `except ...: pass` が、停止・入力解放の失敗を痕跡なしに消している問題を直す。停止処理を失敗させない意図は維持する。
- 状態: 実装中（ブランチ `claude/issue-952-fail-safe-diagnostics`、未push）。
- 最終確認日: 2026-12-19

## 現状調査

`grep -n "except" src/ai_game_player/fail_safe_runtime.py` と `grep -n -B1 "pass$"` の結果、握りつぶしは次の9箇所である。

- 戻り値や終了コードで結果を返す箇所（`except ... return` など）も、失敗を痕跡なしに消すものは診断記録の対象とする（`_release_ledger` の台帳読取が該当）。

## 箇所の一覧と扱い

| # | 関数 | 失敗の内容 | 扱い | 理由 |
| --- | --- | --- | --- | --- |
| 1 | `AtomicJsonStore._write_unlocked`（finally） | 一時ファイル削除 | 行内コメント | 元の保存例外を優先し、残骸は一意名で衝突しない |
| 2 | `FailSafeRuntime._release_inputs` | 入力解放callback | 診断記録 `release_callback` | 入力が戻らない失敗は安全上重要 |
| 3 | `FailSafeRuntime._adopt_persisted_locked` | 読取不能leaseの停止時journal保存 | 診断記録 `adopt_lease_unreadable_journal` | 停止の証拠が失われる |
| 4 | `FailSafeRuntime._write_lease_or_fail`（内側の notify） | 診断observer | 行内コメント | observer自体が診断。二重記録を避ける |
| 5 | `FailSafeRuntime._write_lease_or_fail` | lease保存失敗時のjournal保存 | 診断記録 `lease_failure_journal` | 停止の証拠が失われる |
| 6 | `run_external_watchdog`（lease_unreadable） | journal保存 | 行内コメント | 終了コード2で結果を返す |
| 7 | `run_external_watchdog`（期限切れ等） | lease・journal保存 | 行内コメント | 下記「未解決事項」 |
| 8 | `_release_ledger`（台帳読取） | 台帳読取 | 診断記録 `release_ledger_read` | 解放対象を特定できないため、この周期は何もしない。痕跡を残す |
| 9 | `_release_ledger`（台帳保存） | 台帳保存 | 診断記録 `release_ledger_save` | 保存に失敗しても台帳には期限付きの記録が残るため、期限が過ぎた後の周期で再び解放される（release_all=False の周期判定）。即時の再試行はしない。保存失敗の痕跡を残す |

加えて、握りつぶしに当たる次の箇所に理由コメントを足した。

- `configure_heartbeat_diagnostics`: 診断recorder確保の失敗を診断OFFへ戻す（停止処理に影響させない）。この失敗は診断基盤の初期化失敗のため記録対象外（診断をOFFにして停止処理を守る）。

値の変換の fallback（`except ValueError` で既定値へ戻す箇所など）と、`OSError` を `False` で返す箇所は、握りつぶしではないため変更しない。

## 設計判断

- 記録先は `logging`（標準ライブラリ、logger `ai_game_player.fail_safe_runtime`、WARNING）とした。新しい依存は足さない。
- 記録関数 `_note_suppressed(site, error)` は、自身の失敗を呼出元へ返さない。file I/O・cross-process lockを使わない。
- journal・lease など永続化の失敗を、同じ永続化先へ記録することは行わない（保存が失敗している時に循環するため）。
- 独立プロセスの watchdog は `subprocess.Popen` の stderr が `DEVNULL`（`fail_safe_runtime.py` の起動設定）のため、log出力が見えない。このため箇所6・7は痕跡を残さず、理由コメントで明示した。

## テスト

新規 `tests/test_fail_safe_suppressed_diagnostics.py`（既存テストは変更しない）。

- 台帳保存失敗（`release_ledger_save`）で、WARNINGに `site=release_ledger_save` が1行出て、`_release_ledger` が例外を出さない。
- `release_callback` の失敗で `_note_suppressed("release_callback", RuntimeError)` が1回呼ばれ、`safe_idle` が例外を出さず `SAFE_IDLE` になる。
- 読取不能leaseと失敗journalで `_note_suppressed("adopt_lease_unreadable_journal", ...)` が呼ばれ、戻り値 `False` と `RECOVERY_REQUIRED` が従来どおり。
- `_note_suppressed` が実logへ `site=` と例外型を1行出す。
- logger自体が失敗しても `_note_suppressed` が例外を出さない。

関連テストは `tests/test_fail_safe_*.py`、`test_2048_campaign`、`test_comparison_preflight`、`test_observation_timing`、`test_preflight_failure_debug`、`test_reference_episode_failure_diagnostics`、`test_runtime_modes`、`test_windows_input`、`test_windows_platform_gate` を実行した。

## 制約

- 記録は logging の出力先に依存する。アプリ側でhandlerを設定していない場合、WARNING以上は標準のlastResort handler（stderr）へ出る。
- 独立 watchdog の痕跡は残らない（上記）。

## 未解決事項

- 独立 watchdog の2箇所（表の箇所6・7、`run_external_watchdog` の journal・lease 保存失敗）の痕跡は、未解決事項として残す。stderr を DEVNULL から別の記録先（ファイル等）へ変えるかは、別Issueで判断する。今回の変更範囲（停止処理の挙動）を変えないため、本Issueでは行わない。
- 動的な挙動（実際の Windows 入力解放の失敗）は未実測。

## 賢者ミスクへの寄与

- 観点: 停止・復旧で起きた失敗の痕跡を残す（事後に人間が原因を追えること）。
- 合格の見方: 握りつぶした箇所が、診断 WARNING log か理由コメントのどちらかを持ち、試験が記録の残存を確かめる。
- 反例（差し戻し対象）: 例外が黙って消え、停止の証拠が残らない箇所が1つでもある。
