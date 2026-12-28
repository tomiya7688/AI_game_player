# Issue #1209 既定の緊急停止監視の再起動（fail-closed）

## 要約

- 目的: 既定の緊急停止監視（F12）のスレッドが停止・異常終了した後も、`ensure_default_emergency_monitor()` が「監視あり」として成功しないようにする。
- 状態: 実装済み（Issue #1209、ブランチ `claude/issue-1209-monitor-restart`）。
- 最終確認日: 2026-12-28
- 関連: [安全ガード](../../src/ai_game_player/safety_guard.py)、[Issue #1209](https://github.com/tomiya7688/AI_game_player/issues/1209)、PR #1208（原因調査の発端）

## 問題

- 旧実装は `_DEFAULT_MONITOR` が作られていれば、そのまま返していた。
- 監視スレッドは `poll_once` が例外を出すと緊急停止を立てて終了し、F12 を検出した時も終了する。その後の呼出しは死んだ監視を返すだけで、再起動しなかった。
- 呼出元（`ActionExecutor` の構築）は戻り値を見ていない。監視が無いまま以後の呼出しが成功して見える状態だった。

## 目標

- 監視スレッドが動いていなければ、呼出しは作り直す。
- 作り直しに失敗したら、既定の緊急停止を立てて `None` を返す（fail-closed）。
- 既に立った緊急停止は、再起動で解除しない。解除は従来どおり `rearm_default_emergency_stop()` の明示呼出しだけが行う。
- 非Windowsの挙動（`None` を返す）は変えない。

## 処理の流れ

```mermaid
flowchart TD
    A[ensure_default_emergency_monitor] --> B{os.name が nt か}
    B -- いいえ --> N[None]
    B -- はい --> C{既存の監視が動いている}
    C -- はい --> M[既存の監視を返す]
    C -- いいえ --> D[新しい監視を作って start]
    D -- 例外 --> F[緊急停止を立てる]
    D -- 成功 --> E{スレッドが動いている}
    E -- はい --> G[監視を保持して返す]
    E -- いいえ --> F
    F --> N
```

## 実装の方針

- `EmergencyStopMonitor.is_running()` を追加する。スレッドが存在し生きているかだけを返す。
- `ensure_default_emergency_monitor()` は上の流れで動く。
- 緊急停止を立てる時は、既に立っていれば理由を上書きしない（F12 や監視失敗の理由を残すため）。
- `rearm_default_emergency_stop()` は変更しない。

## テスト

- `tests/test_safety_default_monitor_restart.py` で、実キー入力と実画面を使わずに試験する。
  - OS判定は `safety_guard.os` を差し替えて `nt` にする。
  - 監視クラスは poller を注入した実スレッドに差し替える。
  - 既定の緊急停止と `_DEFAULT_MONITOR` は各試験の前後に保存・復元する。
- 試験する点: 停止済みの監視が再起動されること、再起動で既存の緊急停止が解除されないこと、再起動に失敗した時に緊急停止が立ち `None` になること、F12 が押されたままの時に再起動後も緊急停止が立つこと。

## 制約・未決事項

- 監視スレッドのハングは検出しない（スレッドが生きていれば監視ありとみなす）。
- 実機の F12 押下での挙動は未確認。実装は実キー入力を使わない試験だけで確認する。
- 呼出元は戻り値を使わず、緊急停止の判定で実行を止める。戻り値 `None` を呼出元で例外にする変更は今回の範囲外。
