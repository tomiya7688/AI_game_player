# F12背景監視の再武装後の継続（Issue #556）

## 要約

- 目的: `EmergencyStopMonitor` の背景threadが、最初のF12検出後に終了し、`rearm` 後にF12が効かなくなる不具合を直す。
- 状態: 実装済み。
- 最終確認日: 2026-12-26
- 関連: 監査記録 `doc/verification/issue-798-audit-runtime-safety.md`、Issue #556、PR #1143（本PRの前提）

## 問題

`EmergencyStopMonitor._run` は `poll_once()` が真を返した時点で `return` していた。そのため、F12検出後にthreadが終了した。`EmergencyStop.rearm()` で停止を解除しても、監視threadは残っておらず、以後のF12では停止しなかった。

## 方針

| 項目 | 決定 |
| --- | --- |
| 監視threadの寿命 | `stop()` が呼ばれるまで動き続ける。検出では終了しない |
| 押下時の停止 | 共有 `EmergencyStop` が停止中でなければ停止する。押しっぱなしの間は停止中に再triggerしない |
| rearm後も押下中 | 次の確認で再び停止する（安全側） |
| pollerの例外 | 停止扱い（`emergency stop monitor failed`）にし、監視threadは継続する |
| 停止条件 | `EmergencyStop` の停止条件は変更しない |
| 再起動 | `start()` は起動ごとに停止Eventを作り直す。`stop()` 後の `start()` で旧threadと混ざらない |
| 呼び出し側 | `ensure_default_emergency_monitor()` は `ActionExecutor` の初期化（実入力時）からだけ呼ばれる。呼ばれるたびに `start()` で死んだthreadを起動し直す |

## テスト

`tests/test_safety_guard.py` で次を決定論的に確かめます。

- 押下中は1回だけ停止し、解除後に再押下すると再停止する。
- rearm後もまだ押下中なら再停止する。
- 検出後もthreadが動き続け、`stop()` で終了する（Eventで待つ。固定時間の待ちに依存しない）。
- pollerが例外を出しても停止扱いになり、threadは継続する。
- `stop()` 後に `start()` すると再び動く。

## 未決事項

- `app.py` の `_poll_global_stop`（GUI側のF12監視）は本件の対象外です。GUIのイベントループ側の挙動は変えていません。
- `GetAsyncKeyState` の最下位ビットだけを見る判定は既存の挙動のままです。
