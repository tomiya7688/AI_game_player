# 設計: Runtime不変条件のProperty-based試験（Issue #266）

- 状態: 最初の縦切りを実装済み（試験のみ。実装の挙動は変えない）
- 最終確認日: 2026-12-28
- 関連: #89（親の方針）、#33、#40、#145、[観測lease（#794）](issue-794-observation-lease.md)、[lease単調時計（#1159）](issue-1159-lease-monotonic.md)、[台帳の解放（#1092）](issue-1092-ledger-release.md)

## 目的

順序依存の不具合は単一fixtureでは見つけにくい。安全・状態・寿命（SafetyGuard相当のFailSafeRuntime、lease、入力台帳）の操作列を自動生成し、各操作の後に不変条件を検査する。

- 無効な状態遷移を探索する。
- 不変条件を明文化する。
- 失敗した操作列を seed と最小化した操作列で再現できるようにする。

## 範囲

- 対象: `ai_game_player.fail_safe_runtime.FailSafeRuntime` と `InputLedger`（台帳の押下・解放）。
- 操作: `advance`（時刻を進める）、`observe`（観測）、`heartbeat`、`rearm`（明示再開）、`command`（fresh・別target・古い観測・期限切れ・古いepoch・別session）、`replay`（同じcommandの再提出）、`hold_key`/`release_key`/`hold_mouse`/`release_mouse`、`close`。
- 今回の非対象: crash/recovery（プロセス強制終了の再現）、artifact/job lifecycle、schema fuzz、実OSへの入力。
- 実OSは使わない。`_release_key_os`・`_release_mouse_os` は記録のない no-op に置き換え、`_start_heartbeat_locked` は起動しない。時計はfake（`_FakeClock`）を使う。

## 構成

| 部品 | 役割 |
| --- | --- |
| `generate_sequence(seed, length)` | seed固定の`random.Random`で操作列を作る。同じseedは同じ列を返す |
| `_Harness` | Runtimeへ操作を適用し、各操作の前後で不変条件を検査する |
| `run_sequence(ops)` | 一時ディレクトリに新しいRuntimeを作り、操作列を流す。違反があれば`(違反名, 説明)`を返す |
| `minimize_sequence(ops, name)` | 同じ違反名のまま再現する最小の操作列を、削除の二分探索で求める |
| 試験 `tests/test_fail_safe_runtime_invariant.py` | 生成列の検査、判定codeの到達確認、seedの再現性、注入した不具合の検出（試験の自己検証） |

## 不変条件

違反名は失敗時の報告に使う。

| 違反名 | 内容 | 根拠（実装） |
| --- | --- | --- |
| `no_input_when_not_active` | ACTIVE以外の状態で許可判定を返さない | `check_command` の先頭の状態確認 |
| `stale_epoch_accepted` | 現在のepochと違うcommandを許可しない | `check_command` の `stale_epoch` |
| `duplicate_or_stale_sequence_accepted` | 同じepochで既に受理したsequence以下を許可しない（replayを含む） | `check_command` の `stale_sequence` |
| `target_mismatch_accepted` | 再開時の対象と違うcommandを許可しない | `check_command` の `target_changed` |
| `target_change_not_recovered` | 先行する拒否条件（ACTIVE、lease・観測の期限、epoch、発行時刻、観測、sequence）を満たした対象違いのcommandは、返却codeに関係なく RECOVERY_REQUIRED へ移る | `check_command` の `target_changed` |
| `lease_expired_renewed` | 期限切れのleaseを、観測・heartbeatで延長して成功させない | `record_observation`・`heartbeat`（`_extend_lease_locked`の期限検査） |
| `hold_not_recorded` | ACTIVE中の押下・マウス保持は、直後に台帳へ記録されている | `InputLedger.hold_key`・`hold_mouse` |
| `stale_session_accepted` | 現在のsessionと違うcommandを許可しない | `check_command` の `stale_session` |
| `stale_observation_accepted` | 最新の観測から作られていないcommandを許可しない | `check_command` の `stale_observation` |
| `stale_command_accepted` | 発行から`max_command_age_seconds`を超えたcommandを許可しない（-0.05秒の未来許容を除く） | `check_command` の `stale_command` |
| `lease_expired_accepted` | lease（最後の延長から`lease_timeout_seconds`）を過ぎて許可しない | `_extend_lease_locked` |
| `observation_expired_accepted` | 観測の有効期間（`observation_timeout_seconds`）を過ぎて許可しない | `check_command` の `observation_stale` |
| `hold_not_released_on_stop` | ACTIVEから停止へ移った操作で、解放callbackが呼ばれ、台帳の押下が残らない | `_transition` が `release_callback` を呼ぶ |
| `activated_without_rearm` | 停止状態からACTIVEへ戻るのは明示的な `rearm` だけ | `rearm` の唯一の経路 |

許可判定（`allowed=True`）は、上の検査をすべて通ったときだけ返すこととする。

## 網羅範囲と対象外

この試験は、上の不変条件の検査に限られる。仕様上の全項目を網羅したとは扱わない。

- 網羅する: `check_command` の許可・拒否の判定（状態、epoch、sequence、target、session、観測、発行時刻、observation/lease期限）と、停止・有効化の遷移、台帳の押下の解放（release callback経由）。
- 対象外（未検査）: 許可後の実入力の副作用（executor・windows_inputの送信）、台帳の書込失敗・保存失敗（`storage_failure`系）、外部watchdog（別プロセス）、heartbeat診断、複数threadの競合（arm/stopの交錯）、crash後の復元、Artifact/Job lifecycle、schema fuzz。
- 再開の拒否（RuntimeError）は、単一threadの試験では起きない前提とし、握りつぶさず違反として報告する。

## 判定と報告

- 各操作の後に、違反がないことを確認する。違反があれば、その操作番号と違反名を報告する。
- 失敗時は、seed・違反名・操作番号・説明・最小化した操作列（JSON）を報告に入れる。操作番号は操作列の添字で、列の長さは終了処理を指す。`FAIL_SAFE_PROPERTY_SAVE_DIR` が設定されていれば、最小化列を `<違反名>-seed<seed>.json` として保存する。
- 操作の途中で想定外の例外が出た場合は `unexpected_exception` として同様に報告する。
- 明示 `rearm` が停止後の再開として `RuntimeError` を返す場合は、想定内の拒否として扱う。

## 実行方法

| 目的 | コマンド |
| --- | --- |
| 既定（40 seed、1 seedあたり45操作） | `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m unittest tests.test_fail_safe_runtime_invariant -v` |
| case数を増やす（Deep CI向け） | 環境変数 `FAIL_SAFE_PROPERTY_CASES=500` を付ける |
| 失敗seedの再現 | `FAIL_SAFE_PROPERTY_SEED=<seed>` と `FAIL_SAFE_PROPERTY_CASES=1` を付ける |
| 最小化列の保存 | `FAIL_SAFE_PROPERTY_SAVE_DIR=<保存先>` を付ける |

外部パッケージ（hypothesis等）は追加しない。乱数は標準ライブラリの `random.Random(seed)` だけを使う。

## 試験の自己検証

次の4つの不具合を注入し、試験がそれぞれの違反名で検出し、最小化列が同じ違反を再現することを確認する（試験の`test_fault_*`）。

| 注入 | 期待する違反名 |
| --- | --- |
| 停止後の判定を許可へ変える | `no_input_when_not_active` |
| 延長の期限検査を削除する | `lease_expired_renewed` |
| 台帳の保持を何もしない | `hold_not_recorded` |
| 先行条件を満たした対象変更を、状態を変えず別codeで拒否する | `target_change_not_recovered` |

## 未決事項・制限

- CIへの接続は、Deep CIのジョブ定義（case数の増加）と合わせて別途行う。今回は試験ファイルとしてunittestの既定実行に入る。
- crash/recovery（プロセス強制終了後の状態復元）は、別の縦切りで扱う。
- 不具合を見つけた場合、この縦切りでは実装を直さず、試験が検出した違反を報告する（現状の挙動を検査する）。
