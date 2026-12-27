# 自己送信入力の印と起源分類の確認（#557）

## 結論

fakeでは、AIが送るF12とESCは自己入力、同じキーの物理入力は停止と分類されました。実機のhookでは確かめていません。停止監視は未配線で、F12の拒否は維持しています。

## 条件

- 日付: 2026-12-27
- 環境: Windows 10、Python 3.14.11、開発PC
- 方法: fakeの`user32`で送信引数を記録し、分類関数へ渡しました。実際の入力APIとhookは動かしていません。

## 結果

- `tests.test_input_origin` と関連する8つの試験moduleの計119件が成功しました（1件skip）。
- `classify_keyboard_event` の処理時間は、p50が約0.8µs、p95が約1.2µsでした。1000回の平均を200標本とった値です。hook全体の遅延ではありません。

## 再現

```text
PYTHONPATH="src;.;tests" python -m unittest tests.test_input_origin tests.test_windows_input tests.test_fail_safe_ledger_release tests.test_key_timing tests.test_safety_guard tests.test_cursor_trajectory tests.test_windows_input_sentinel tests.test_windows_abi tests.test_app_stop_paths
```

## 未確認

[設計](../design/issue-557-self-input-marker.md)の「未確認」を参照してください。
