# Issue #1169: Windows比較jobのOCRインストール停止を上限時間つきで打ち切る

## 要約

- 目的: Windows比較jobで `choco install tesseract --force` が止まり、job が `timeout-minutes: 20` で取り消される問題を、原因の分かる失敗に変える。
- 状態: 実装・試験済み。CIでの再実行による最終確認は、PRのCIで行う。
- 最終確認日: 2026-12-27
- 関連: Issue #1169、Issue #1166（eng確認）、`tools/ci/ensure_tesseract_eng.ps1`、`tools/ci/invoke_with_timeout.ps1`

## 1. 現象と調査（ジョブログの確認）

対象は check-run 160765658944（language-ci.yml の Windows planning comparison、seed 479）。`gh api repos/tomiya7688/AI_game_player/actions/jobs/160765658944/logs` の内容は次のとおりです。

| 時刻（UTC） | 出来事 |
| --- | --- |
| 19:38:55 | step 開始。`python -m pip install -e ".[ocr,browser-validation]" psutil==7.1.0` |
| 19:39:04 | pip は成功（数秒で完了） |
| 19:39:08〜19:39:23 | 1回目の `choco install tesseract --no-progress --yes` は成功（v5.5.3.20260724） |
| 19:39:23 | `ensure_tesseract_eng.ps1` が eng 無しを検出し、`choco install tesseract --force` を1回実行 |
| 19:39:30 | 「Installing 64-bit tesseract...」の後、ログが途絶える |
| 19:58:41 | job の timeout（20分）で `The operation was canceled.` |

後処理では、残っていた `tesseract-ocr-w64-setup-5.5.3.20260724` と `tesseract-uninstall` のプロセスが見つかりました。

**結論**: 止まったコマンドは、eng確認後の `choco install tesseract --force`（tesseract インストーラの実行中）です。pip と1回目の choco は正常終了しています。インストーラが止まった理由（旧版の削除、確認待ちなど）は、ログからは特定できません。上限時間で止め、再試行で回復するかを確認する方針にしました。

## 2. 目的と範囲

- 目的: 停止しうる `choco install tesseract`（初回と `--force` の再インストール）に上限時間を付け、超過時はプロセス木を止めて1回だけ再試行する。全試行が失敗したら、タイムアウトか終了コードを含むエラーで終える。
- 範囲: `tools/ci/` の新スクリプト、`tools/ci/ensure_tesseract_eng.ps1`、`language-ci.yml` と `windows-long-comparison.yml` の該当 step、試験。
- 対象外: pip の呼出し（ログで6秒で完了しており、停止していないため）。job の `timeout-minutes` の変更（延長しない）。検査の中身の変更。

## 3. 構成

- `tools/ci/invoke_with_timeout.ps1`: 上限時間つきの実行ラッパー。引数は `-Name`、`-FilePath`、`-ArgumentList`、`-TimeoutSec`（既定240）、`-Retries`（既定1）。
- `tools/ci/ensure_tesseract_eng.ps1`: `--force` の再インストールをラッパー経由で実行する（上限240秒、再試行1回）。eng 判定は変えない。
- 両 workflow: 初回の `choco install tesseract` をラッパー経由にする（上限240秒、再試行1回）。その直後の eng 確認の呼出し位置は変えない。
- 試験: `tests/test_ci_invoke_with_timeout.py`（偽のコマンドを使う）、`tests/test_tesseract_eng_check_workflow.py`（呼出し形の検査を新しい形に更新）。

## 4. 処理の流れ

1. ラッパーが、試行番号と上限秒を標準出力に出して、外部コマンドを起動する。
2. 上限内に終了し、終了コードが0なら成功として0で終える。
3. 上限を超えたら、プロセス木を `Process.Kill($true)` で止め、10秒まで終了を待つ。非0で終了した場合は、その終了コードを原因として残す。
4. 停止命令が例外になった、または停止後も終了を確認できなかった場合は、`timeout` として記録し、停止未確認（`StopConfirmed = false`）とする。例外のうちプロセスが既に終了していた場合は停止済みとみなす。
5. 停止未確認なら、再試行せず `::error::` で PID と理由（残存の可能性）を出して終了コード1で終える。残存プロセスと重なる再試行を防ぐためである。
6. 停止を確認できた超過・非0終了は、試行回数が残っていれば同じコマンドを再試行する（合計は最大2回）。
7. 全試行が失敗したら、`::error::` の原因付きメッセージを標準エラーに出し、終了コード1で終える。

試験用の停止失敗の再現: 環境変数 `CI_INVOKE_WITH_TIMEOUT_TEST_STOP_FAILURE=1` のとき、停止命令を出さずに例外にする。運用では設定しない。

## 5. 時間予算

- choco の最悪ケースは、初回 2×240秒 と `--force` 2×240秒で、合計960秒（16分）。
- job の上限は20分のままで、pip（通常6秒）と checkout・setup の時間を含めても、通常の失敗経路で上限を超えないようにした。
- pip 側は上限を付けていない。pip が止まる事例は今回のログにないため。

## 6. テスト

`tests/test_ci_invoke_with_timeout.py`（pwsh が無い環境では省略）:

- 終了コード0の偽コマンドは1回で成功する。
- 60秒眠る偽コマンドは、上限1秒で止まり、2回試行して終了コード1で失敗する（経過時間は60秒未満）。
- 終了コード3の偽コマンドは、再試行の後に「終了コード 3」を原因として残す。
- 1回目だけ超過し、2回目で成功する場合は全体が成功する。
- 停止を確認できない超過（試験用の環境変数で停止命令を出さない）は、再試行せず残存の旨を出して終了コード1になる。

すべて偽のコマンドを使い、ネットワークは使いません。

## 7. 制約と未決事項

- インストーラが止まった根本原因は未特定です。上限と再試行で、CIが無限に止まらないことを保証します。
- 孤立した子プロセス（親が先に終了したインストーラ）は、`Kill($true)` の木をたどれないことがあります。その場合は後処理に任せます。
- PRのCIでの実際の再現・回復は、次回のCI実行で確認します。
- 既存のOCR導入の代替手段（インストーラの静音化など）は採用していません。
