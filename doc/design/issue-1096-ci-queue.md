# Issue #1096 CI の停止と順番待ちを防ぐ

## 要約

- 目的: 試験が止まって runner を占有し続けることと、古い実行で順番待ちが伸びることを防ぎます。
- 状態: 実装済み。最終確認日: 2026-12-23。
- 関連: Issue #1096、`tools/pr_workflow_evidence.py`、`tests/test_workflow_limits.py`。

## 賢者ミスクへの寄与

CI が止まると、人間に近い判断を作る変更の検証が進みません。検証の待ちを有限にし、安全性の試験結果を早く受け取れるようにします。GC の停止も直すため、長時間のプレイで Session の終了が固まりません。

## 原因

- tests.yml の Python 3.10 job（run 51227340186）が約3時間終わりませんでした。ログの最後の成功は `test_t7_conditions_not_met_are_not_due` です。次の試験は `test_t7_request_does_not_block_the_caller` でした。
- `RuntimeRetentionAdapter.maybe_collect` は、非再入の `_state_lock` を持ったまま `_count_skip` を呼んでいました。`_count_skip` は同じ lock を取るため、自己 deadlock します。
- 背景 worker が要求を取り出した直後に `close_session` が状態を変えると、この経路に入ります。`close_session` も `_state_lock` で止まります。
- close 後の `maybe_collect` を呼ぶと、修正前は必ず止まることを手元で確かめました（`faulthandler` の stack で確認）。
- 全 workflow が push と pull_request の両方で全ブランチ起動し、古い実行も残っていました。順番待ちは170件を超えました。

## 設計

### deadlock の修正

`_state_lock` 内では状態を読むだけにします。skip の計数は lock を放してから行います。回帰試験は close 後の呼出しを daemon thread で行い、5秒以内の終了を確かめます。後片付けが同じ lock で止まらないように、この試験の adapter は cleanup を登録しません。

### job の時間上限

全 job に `timeout-minutes` を付けます。直近の成功実行の最大時間に余裕を足した値です。

| 対象 | 直近の最大時間 | 上限 |
| --- | --- | --- |
| 短い検査の job | 90秒以下 | 10分 |
| tests.yml の python-coverage と unit-tests | 189秒 | 20分 |
| language-ci の windows-app-bundle | 112秒 | 15分 |
| windows-long-comparison の plan と aggregate | 13秒 | 15分 |

既に上限がある job は値を変えません。

### 同時実行

全 workflow の group は workflow、event、ref です。`cancel-in-progress` は main 以外だけ true です。event を含むため、push の実行と pull_request の実行は互いを取り消しません。

マージゲートは、PR head の push と pull_request のそれぞれで最新の実行を読みます。取り消されるのは同じ ref の古い実行だけです。トリガーと必須チェックは変えません。

手動起動の windows-long-comparison も、main 以外の同じ ref で続けて起動すると前の測定を取り消します。

main では実行中の run を取り消しません。ただし GitHub は同じ group の待機 run を1件だけ残します。main へのマージが続くと、間の待機 run は cancelled になります。最新の commit の検証は残ります。

## テスト

- `tests/test_workflow_limits.py`: 全 job の `timeout-minutes` と全 workflow の concurrency を固定します。
- `tests/test_runtime_retention_adapter.py`: close 後の呼出しが止まらないことを固定します。

## 制約と未決事項

- `test_run_control` の `test_stop_returns_while_guarded_commit_is_blocked_in_io` は、同じログで thread 内の `TimeoutError` を出して成功しています。停止の原因ではないため、本 Issue では扱いません。
