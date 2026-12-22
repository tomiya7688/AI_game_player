# Issue #1080 並行試験 test_admit_waits_for_a_collect_in_progress を安定させる

- Spec-Status: READY
- Depends-On: なし
- Decision-Gaps: なし
- Parent: 成果物の受入れ（artifact admission）と保持整理（retention）の並行性

## 要約

- 目的: `tests/test_artifact_admission.py` の `ConcurrencyTest.test_admit_waits_for_a_collect_in_progress` が、負荷時に失敗し、その後の一時ディレクトリ削除を `.retention.lock` の `PermissionError` で壊す問題を直す。
- 状態: 実装済み（試験のみの変更。製品コードは変更しない）。最終確認日: 2026-12-23。
- 関連: Issue #1080、記録 `E:/program_files/soft/claude/tmp/ft-pr1076.log`。

## 現状調査

- 全体実行（3301件、約621秒）で、`in_index_write.wait(10)` が False になり失敗した。
- 失敗時は collect スレッドが `release` を待ったままロックを保持し、後片付けの削除が `.retention.lock` で WinError 32 になった。
- 単独実行は3回とも成功する。原因は負荷下での実時間の待ち（10秒）と、失敗時の後片付け順序にある。

## 案の比較

| 項目 | 案A: 待ち時間を延ばすだけ | 案B: イベントで順序を確定し、解放とjoinを後片付けより前に行う |
| --- | --- | --- |
| 負荷時の失敗 | 長い負荷では再発し得る | 待ちは上限付きでも、失敗時にロックを必ず解放する |
| 後片付けの安全 | ロック保持のまま削除する | joinしてから削除する |
| 検査の強さ | 変わらない | 変わらない（検査は緩めない） |

## 採用案と理由

案Bを採用する。順序は `threading.Event` で確定し、admit が collect の解放まで完了しないことを検査する。失敗時も `finally` で `release` を set し、スレッドを join してから後片付けする。

## 変更内容

- `test_admit_waits_for_a_collect_in_progress`: 合図の待ちを 60秒、解放の待ちを 120秒にし、`try/finally` で必ず解放と join を行う。admit の完了を確かめる固定の `sleep(0.4)` を除き、解放前に admit が完了していないことを `is_alive` で検査する。最終状態（旧objectの回収後に80byteだけが残る）の検査は残す。
- `run_in_threads`（同クラス）: バリア待ちを例外でも結果に残し、全スレッドを join してから生存を検査する。待ち上限は 60秒、join は 120秒。
- `test_two_processes_admit_without_exceeding_the_limit`: 子プロセス準備の待ち上限を 30秒から 120秒にする。失敗時は既存の `close_process` が子を止める。
- `LockTimeoutAndTraceTest` の短い timeout は、タイムアウト挙動そのものを検証するため変更しない。

## 賢者ミスクへの寄与

- 賢者ミスクが成果物を保存するときの容量と順序の検査が、負荷時の偶発的な失敗で止まらないようにします。
- 失敗時にロックを残さないため、後続の試験や実行が一時ディレクトリの削除で止まることを防ぎます。
- 検査の内容は変えていないため、並行保存の安全性の保証は弱めていません。

## テスト

- 単体: `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m unittest tests.test_artifact_admission` を20回繰り返し、全て終了コード0。
- 整形と静的検査: `ruff format` と `ruff check` を対象ファイルに実行。
