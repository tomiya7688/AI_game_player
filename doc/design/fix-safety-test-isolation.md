# 安全系試験の順序依存（emergency stop monitor failed）の修正

## 要約

- 目的: 安全系の試験を1プロセスでまとめて実行したときの `test_safety_vocabulary` の失敗を直す。
- 状態: 原因特定と修正済み（試験の隔離）。製品側の安全動作は変更していない。
- 最終確認日: 2026-12-28
- 関連: PR #1205（Refs #518）、`src/ai_game_player/safety_guard.py`、`tests/test_fail_safe_ledger_release.py`

## 再現

PR #1205 の本文にある次のコマンドを、リポジトリ直下で `PYTHONPATH=src;.;tests`、`PYTHONUTF8=1` を付けて実行すると、`test_safety_vocabulary` の1件が失敗しました（終了コード1）。

```text
python -m unittest tests.test_safety_guard tests.test_action_safety tests.test_fail_safe_runtime tests.test_fail_safe_numeric_boundaries tests.test_fail_safe_ledger_release tests.test_fail_safe_lease_renewal tests.test_fail_safe_arming_lease tests.test_app_session_safety tests.test_safety_journal tests.test_safety_log tests.test_safety_vocabulary
```

失敗内容: `SafetyGuard blocked action [emergency_stop]: emergency stop monitor failed`

## 原因

1. `safety_guard.ensure_default_emergency_monitor()` は、Windows で本番相当の実行器を作ると、プロセス内で1つだけ監視スレッドを起動します。このスレッドは終了まで残り、実際の `ctypes.windll.user32.GetAsyncKeyState` を約50msごとに読みます。
2. `tests/test_fail_safe_ledger_release.py` は `ctypes.windll` を `FakeUser32`（`GetAsyncKeyState` を持たない代役）に差し替えます。その区間で監視スレッドが読むと `AttributeError` になります。
3. `EmergencyStopMonitor.poll_once()` は、ポーリングの例外を「監視失敗」として既定の緊急停止を立て、スレッドを終了します（fail-closed の正しい動作）。
4. 既定の緊急停止は解除されないため、後続の `test_safety_vocabulary` の本番相当の実行器が停止状態で拒否されます。

確認: 試験前後の既定の緊急停止を記録すると、`test_release_between_record_and_press_keeps_entry` の中で `before=False after=True reason='emergency stop monitor failed'` に変わりました。同じ代役に対して `EmergencyStopMonitor._windows_f12_pressed()` を呼ぶと `AttributeError: 'FakeUser32' object has no attribute 'GetAsyncKeyState'` になることも確認しました。

## 判定

- 試験の隔離の問題です。製品側の監視が例外時に停止側へ倒れるのは正しい動作です。
- 製品側の緩和（例外を無視する、停止を立てない、試験時に監視を外す等）はしません。

## 修正

- `FakeUser32` に `GetAsyncKeyState(vk)` を追加し、F12 が押されていないこと（0）を返します。実 API と同じ呼出し形にそろえ、共有の監視スレッドが代役の区間でも例外にならないようにします。
- 製品コードは変更しません。

## 未対応（別件）

- `ensure_default_emergency_monitor()` は、既に作られた監視が終了していても同じ（停止したままの）インスタンスを返し、再起動しません。監視が例外で一度止まると、以後の F12 監視が無効のままになります。安全側の挙動を緩めるものではないため、本件では変更せず、別 Issue として扱います。

## 検証

- 再現コマンドを3回連続で実行し、終了コード0を確認する。
- 関連試験と整形・静的検査は完了報告に記録する。
