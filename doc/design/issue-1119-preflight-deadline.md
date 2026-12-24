# Issue #1119 比較の事前確認の期限を実時間から切り離す

- Spec-Status: READY
- Depends-On: #1111（描画準備の期限と診断）
- Decision-Gaps: なし（試験側の修正で完結する）
- 最終確認日: 2026-12-25

## 要約

- 目的: `tests/test_comparison_preflight.py` の `test_already_active_and_same_handle_foreign_pid_cannot_preflight` が、高負荷の全件実行で `2048 board did not become actionable within 45 seconds` により失敗する問題を直す。
- 状態: 試験の時計を固定時計へ差し替えて修正した。製品コードは変更していない。
- 関連: `tools/run_2048_campaign.py`（`capture_playable_state`、`SCREEN_READY_TIMEOUT_SECONDS`、`capture_preflight`、`activate_preflight`）。

## 現状調査

- 試験の `setUp` は `self.deadline = time.monotonic() + 30` で実時計の期限を作っていた。
- 単独の試験は約5秒で終わるが、高負荷では最初の `preflight()` と `activate()` だけで30秒を超えることがある。
- 期限を過ぎた状態で2回目の `preflight()` を呼ぶと、期限内で盤面を待つ経路に入り、試験が期待する `RuntimeError` ではなく `CampaignFailure` が出る。
- 同じ `setUp` を使う試験は全件が同じ依存を持つ。`test_preflight_failure_debug.py` と `test_reference_episode_failure_diagnostics.py` も同じ `ComparisonPreflightTests` の `setUp` を使う。
- 期限の上限は `SCREEN_READY_TIMEOUT_SECONDS`（45秒）で、`_check_preflight_deadline` が `now < deadline <= now + 45` を確認する。この上限は製品の既定値であり、変更しない。

## 手順

1. 試験の `setUp` で、`tools.run_2048_campaign.time.monotonic` と `monotonic_ns` を `_FrozenClock` に差し替える（`addCleanup` で戻す）。
2. 期限は固定時刻 `100.0` の+30秒に置く。実時間で進まない。
3. 固定時計は、取得ごとに1ミリ秒進めてからフレームの `captured_at` を付ける。鮮度判定は「直前より新しい」を要求するため、同じ時刻の再取得を拒否しないようにする。
4. 期限切れの試験（`test_late_source_return...` など）は、既存の個別の時計差し替えをそのまま使う。期限切れを確認する意味は変えない。

## テスト

- 通常の確認: `PYTHONPATH="src;.;tools;tests" PYTHONUTF8=1 python -m unittest test_comparison_preflight` の終了コードが0であること（Windows の Git Bash 向け。Linux では区切りをコロンにして `src:.:tools:tests` とします）。
- 依存の確認: `test_preflight_failure_debug` と `test_reference_episode_failure_diagnostics` も終了コード0であること。
- 負荷の模擬: `time.monotonic` を呼ぶたびに実時間へ60秒ずつ加える補助実行（試験の外で差し替える）を使う。修正前の `setUp` では `ValueError: preflight requires the existing bounded ready deadline` で失敗し、修正後は全件が成功する。

## 制約

- 製品コード（`tools/run_2048_campaign.py`）の期限、合格条件、入力経路は変えない。
- 時計の差し替えは試験内だけに閉じる。

## 完了条件

- 通常実行と負荷模擬の両方で `test_comparison_preflight` が成功する。
- 変更した宣言に日本語のJSON風コメントがあり、`tools/ci/check_japanese_comments.py` の違反が0である。
