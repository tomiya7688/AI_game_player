# Issue #988 ActionExecutor 実入力の状態保存先をcwdに依存させない

- Spec-Status: READY
- Depends-On: なし。
- Decision-Gaps: なし。

## 要約

- 目的: 実入力（`dry_run=False` かつ `window_handle` あり、`live_executor` なし）で、fail-safe状態の保存先がカレントディレクトリ（cwd）に依存しないようにします。
- 状態: 設計済み。同じPRで実装します（最終確認日 2026-12-19）。
- 範囲外: fail-safeの状態機械そのものの変更。

## 現状調査

`src/ai_game_player/action_executor.py` の `ActionExecutor.__init__` は、実入力かつ `fail_safe_runtime` 未指定のとき、保存先を次の順で決めていました。

1. `fail_safe_state_directory` があればそれを使う。
2. 無く `safety_log_path` があれば `safety_log_path.parent / "fail_safe"`。
3. どちらも無ければ `Path.cwd() / ".kadoka-fail-safe"`。

3 が問題です。cwdが変わると、障害後の復旧状態を別の場所で探します。

直接呼び出し箇所（`grep -rn "ActionExecutor(" src tools tests` で確認）:

| 箇所 | 実入力の保存先 |
| --- | --- |
| `src/ai_game_player/pipeline.py:181` | `fail_safe_state_directory` を明示。影響なし。 |
| `tools/run_windows_safety_ci.py:195` | `safety_log_path` を渡す。影響なし。 |
| `tools/check_2048_screen_transition.py`、`compare_2048_browser_planning.py`、`probe_browser_game.py` | `live_executor` 指定でブラウザ用。fail-safe runtimeを作らない。影響なし。 |
| `tests/test_fail_safe_runtime.py`、`test_safety_guard.py`、`test_windows_input.py`、`test_action_executor.py` | `live_executor`・`fail_safe_runtime`・`dry_run` のいずれか。影響なし。 |

## 案の比較

| 案 | 内容 | 長所 | 短所 |
| --- | --- | --- | --- |
| A | 実入力で保存先の明示を必須にし、無ければ即座に失敗する | cwdに依存しない。暗黙の保存先が無く、誤配置を作らない。既存の全呼び出しが合致 | 新しい直接呼び出しは保存先を渡す必要がある |
| B | 既定値をプロジェクト固定の場所（設定・環境）へ | 呼び出し側が楽 | 固定先の決定が環境依存になり、複数起動や別プロジェクトで状態が混ざる。設定が無い時の挙動が新たに必要 |

## 採用案と理由

案A（fail-closed）を採用します。

- 安全側の既定値を優先します。保存先が分からないまま実入力を始めるより、構築時に拒否する方が安全です。
- 調査のとおり本番経路と直接呼び出しは既に保存先を渡しているため、挙動が変わる箇所がありません。
- 拒否は `ValueError("fail_safe_state_directory_required: ...")` です。
- dry-run、`live_executor` 指定、`fail_safe_runtime` 指定、`window_handle` なしの経路は従来どおりです。

## テスト

`tests/test_action_executor_state_dir.py`:

- 実入力で保存先も `fail_safe_runtime` も無いと `ValueError`。
- `window_handle` なし、dry-run、`live_executor` ありは従来どおり構築できる。
- cwdを変えても `fail_safe_state_directory` / `safety_log_path` から決まる保存先が変わらない。

## 完了条件

- 実入力の保存先がcwdに依存しないことをテストで示す。
- 直接呼び出し箇所が新しい規則に合っていること（上表）。

## 賢者ミスクへの寄与

- 観点: 実入力の保存先を人間が把握できること（事故時に復旧状態の場所が分かる）。
- 合格の見方: 実入力で保存先が明示されていない構築は ValueError で止まり、cwd の既定値で別の場所へ復旧状態を書かない（試験で確認）。
- 反例（差し戻し対象）: cwd 依存の既定の保存先が、実入力の経路に1つでも残る。
