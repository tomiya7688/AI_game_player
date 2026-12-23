# Issue #682 Ready検査を自動Issue選択と8k Context Packへ接続する

- Spec-Status: READY
- Depends-On: #681
- Decision-Gaps: なし（未確定だった点は本書の「決定事項」で決めた）
- Parent: #678 / #680

## 要約

- 目的: 実装Packet（Issue本文）が#681のparserで「実行可能なREADY」と判定され、依存が実際に満たされているIssueだけを、自動で1件選ぶ。選んだ本文は8000文字以内のContext Packへ入れる。
- 状態: 設計確定、実装はこのPRで行う。
- 最終確認日: 2026-12-24
- 関連:
  - #681（`tools/spec_readiness.py` の `parse_packet`）
  - `tools/issue_context.py`（`key` / `select_issue` / `fetch_issues` / `fetch_issue`）
  - `tests/test_ready_issue_selection.py`

## 賢者ミスクへの寄与

中立。ゲームのプレイ、賢者ミスクの目標決定、評価の判断には入らない。開発プロセスで「次に着手してよいIssueか」を機械的に確かめ、依存未達の着手や古いpackによる誤着手を防ぐ補助であり、人間の判断を置き換えない。

## 現状

- `tools/issue_context.py` の `select_issue` は番号・タイトル・ラベルだけで候補を選ぶ。本文の状態（READY）、依存の完了、main への取り込みは見ない。
- `render_context` は本文を黙って切る（`TRUNCATED` の契約を持たない）。
- `tools/issue_context.py` は833行あり、上限1000行に対して約167行しか増やせない。

## 目標

- 候補を優先順（`key`）に読み、#681の `parse_packet` が `executable=True` のものだけを対象にする。
- 依存（`Depends-On`）が完了し、その成果が `pinned_main` の祖先にあることを確かめる。
- 読取回数に上限（本文20件、依存20件）を設け、上限に達したら続きを `cursor` で返す。全件無しと断定するのは全候補を見終えた時だけにする。
- 8000文字以内のpackを、temp書込→検証→atomic replaceで作る。失敗時は旧packを使えないことを機械読取manifestに残す。

## 入出力

### 選択

- 関数:

  ```python
  select_ready_issue(
      metadata, read_issue, read_dependency, *, cursor=None, pinned_main,
      repository=REPO, claimed=frozenset(), ancestor_check=None,
  ) -> SelectionReport
  ```

  - 責務: 1起動で読める範囲の中から、着手してよいIssueを1件選ぶか、続きの位置を返す。
  - 引数:
    - `metadata`: open Issueのメタデータ一覧（number, title, state, labels, updated_at）。取得の全ページ完了は呼び出し側が保証する。
    - `read_issue(number)`: 本文と状態を返す。1起動内で同じ番号は1回だけ呼ぶ。
    - `read_dependency(number)`: 依存Issueの事実を返す。項目は次のとおり。
      - `state`、`state_reason`、`title`、`labels`
      - `merged_commits`、`has_unmerged_implementation`
      - `approvals`、`body_sha256`
    - `cursor`: 前回の`next_cursor`（dict）。`None`なら先頭から読む。
    - `pinned_main`: 判定の基準にするmainのコミットSHA。
    - `ancestor_check(commit, pinned_main) -> bool | None`: 祖先判定。`None`を返すか未指定なら検証不能としてUNVERIFIEDにする。
  - 戻り値: `SelectionReport`（下記）。

### SelectionReport（frozen dataclass）

- `selected_issue: int | None`
- `examined_ids: tuple[int, ...]`（本文を読んだ番号）
- `reasons: tuple[str, ...]`（不採用理由、固定の接頭辞付き）
- `completeness: str`（`SELECTED` / `EXHAUSTED` / `INCOMPLETE_SEARCH` / `UNVERIFIED`）
- `next_cursor: dict | None`
- `main_sha: str`
- `issue_updated_at: str | None`
- `body_sha256: str | None`
- `body_reads: int` / `dependency_reads: int`（探索コストの計測値）

### Cursor（JSON）

```json
{"schema": "ready-issue-cursor-v1", "repository": "tomiya7688/AI_game_player", "main_sha": "...", "ordered_metadata_digest": "...", "next_index": 21}
```

- `ordered_metadata_digest`: 候補一覧（作業Issueのみ、number昇順）の `number/title/state/labels名/updated_at` を正規化したJSONのSHA-256。
- `--cursor` で再開する時、`repository` / `main_sha` / digest が一致し、`next_index` が範囲内なら続きから読む。
- 1つでも一致しなければ `STALE_CURSOR` を理由に先頭から読み直す（途中の候補を飛ばさない）。

### Context Pack

- 関数: `render_ready_pack(issue, body, main_sha, max_chars=8000) -> (text, implementation_allowed)`
  - 責務: 選んだIssueの本文と必須のmetadataを、上限内のpackにする。
  - 引数: `issue`（number・title・urlを持つ辞書）、`body`（本文全体）、`main_sha`（判定基準のmain）。
  - 戻り値: 上限内なら本文全体を含み `implementation_allowed=True`。超えたら `TRUNCATED` を含み `implementation_allowed=False`。
- 文字数はUnicode文字数で数える（トークン数ではない）。

### 原子的な書込

- 関数: `write_pack_atomic(out_dir, text, manifest) -> bool`
  - 責務: packとmanifestを書き、旧packを無効にする。
  - 手順は次の順。
    1. manifestを `valid=false` にして旧packを無効にする。
    2. `next_issue.md.tmp` に書き、読み戻して一致を確かめる。
    3. `os.replace` で置き換える。
    4. manifestを `valid=true` にする。
  - 失敗時: `OSError` を投げ、manifestは `valid=false` のまま残る。呼び出し側は旧packを使わない。
- 関数: `invalidate_pack(out_dir, reason) -> bool`: manifestを `valid=false` にし、旧packの削除を試す。削除できたかを返す。削除できなければ `False` を返し、「安全に消えた」とは報告しない。
  - 削除まで行う理由: `--ready` なしの利用者や manifest を読まない利用者は `next_issue.md` を直接読むため、残すと古いpackで着手できてしまう。`next_issue.md` はGit管理下なので、作業ツリーに差分が出る。`SELECTED` 以外の結果と失敗では削除（`D`）、`SELECTED` では変更（`M`）になる。この差分はコミットしない。復元すると古いpackが戻るので、復元もしない。cursor・manifest・一時ファイルは `.gitignore` で除外する。
- 関数: `is_pack_current(manifest, main_sha, issue_updated_at, body_sha256) -> bool`: `valid` と3つの値の一致を確かめる。
- 関数: `exit_code_for(report, implementation_allowed) -> int`: UNVERIFIEDは1、SELECTEDかつpackが実装可能なら0、それ以外は2。
- manifest: `.codex/next_issue.manifest.json`（JSON）。形は次のとおり。

  ```json
  {"schema":"ready-issue-manifest-v1","valid":true,"status":"SELECTED","issue":1,
   "main_sha":"...","body_sha256":"...","issue_updated_at":"..."}
  ```

## 決定事項

| 項目 | 決定 | 理由 |
| --- | --- | --- |
| 実装の置き場所 | 新規 `tools/ready_issue_selection.py` | `issue_context.py` は833行で、ロジックを足すと1000行上限を超える（`check_file_size.py` が落ちる）。コーディングルールは触る作業ごとの責務分割を求める |
| `issue_context.py` の変更 | `QUERY` に `state updatedAt` を足し、GraphQL/RESTの写像に `updated_at` を足すだけ | digestに必要。既存の選択ロジックは変えない |
| `main` の配線 | このPRでは変更しない | 既存CLIの挙動を変えないため。live API readerとCLI配線は後続Issueに分ける（未実装） |
| EXHAUSTEDで選択なし | 終了コード2 | 「Ready確定」ではないため0にしない。API失敗の1とも区別する |
| 終了コード | SELECTED+pack current=0、INCOMPLETE_SEARCH=2、UNVERIFIED=1、DO_NOT_IMPLEMENT=2、TRUNCATED=2 | 仕様どおり |
| trusted承認 | `author_association` が `OWNER` / `MEMBER` のコメントだけを承認として数える | GitHubの権限情報で判定でき、一般コメントの「OK」を除外できる。読取器（呼び出し側）が返す `approvals` に、この判定の入力を入れる |
| 承認の指定 | 候補本文の `Design-Approval: <comment_id> <sha256>` 行（初めの見出しより前） | 承認コメントIDと依存本文のdigestを固定する |
| manifest | `.codex/next_issue.manifest.json` | 機械読取で `valid` を判定できる |
| cursor schema | `ready-issue-cursor-v1` | 形式の版を明示する |
| `pinned_main` | 呼び出し側が `git rev-parse origin/main` を渡す | 選択の判定基準を1起動内で固定する |
| 作業Issueの判定 | 既存 `select_issue([issue])` を使う | #19・Parent題名・Parentラベルの規則を重複させない |

## 手順（選択アルゴリズム）

1. `metadata` から、`select_issue` で作業Issueと判定されるものを、`key`（優先度、番号）で並べる。
2. `cursor` を検証する。一致しなければ `STALE_CURSOR` を理由に `next_index=0` から始める。
3. `next_index` から順に候補を読む。占有中の番号は読み飛ばす。`next_index` は占有を除く前の一覧の位置なので、占有の増減でずれない。
   1. 本文の読取数が20に達していたら、この候補の位置を `next_cursor` にして `INCOMPLETE_SEARCH` で戻る。
   2. `parse_packet` が `executable=False` なら理由を残して次へ。
   3. `Design-Approval` を読む。`Depends-On` の各番号について依存事実を読む（依存の読取数が20に達したら `INCOMPLETE_SEARCH`。この候補の位置を返す）。
   4. 依存がParentなら `NEEDS_DEPENDENCY_REVIEW` で不採用。
   5. 依存が `closed` かつ `state_reason == completed` でなければ不採用（open、not_planned、duplicate、closed非完了）。
   6. 依存の実装PR（下の「実装PRの判定」）に merge 済みのものがあれば、全ての `merged_commits` を `ancestor_check(commit, pinned_main)` で確かめる。1件でも `True` でなければ不採用、`None` なら `UNVERIFIED`。実装PRが未mergeのものだけなら不採用（承認経路へは進まない）。
   7. 実装PRがない（設計のみの依存）場合は、候補の `Design-Approval` が依存の `approvals`（信頼された作者のもの）の `comment_id` と `body_sha256` に一致する必要がある。なければ不採用。
   8. 依存読取で例外が出たら `UNVERIFIED`（`READ_FAILED:<型名>`）。
   9. 全条件を満たしたら `SELECTED`。
4. 最後まで読み終えて選択がなければ `EXHAUSTED`。

### 実装PRの判定

依存Issueを「実装したPR」は、次のどちらかに当たる同一リポジトリのPRだけです。本文やコメントで番号に触れただけのPRは数えません。

- GraphQL の `issue.closedByPullRequestsReferences(includeClosedPrs: true)` に含まれるPR。
- timeline の cross-referenced に現れ、head ブランチが同一リポジトリの `claude/issue-<N>-` か `codex/issue-<N>-` で始まるPR。

複数ある場合は、merge 済みの全ての merge commit を祖先判定します。一部の成果が main にない状態を、満たされたと扱わないためです。
命名規則に合わず、閉じる宣言もないPRは根拠にできないため、満たされていない側へ倒れます。
実データでは、#681 は `claude/issue-681-packet-parser` の #1088（`0116a97`）が選ばれ、本文で触れただけの #959 は選ばれないことを確認しました。

## 実装モジュール

- `tools/ready_issue_selection.py`: I/Oを持たない純粋な部品。
  - 選択器（`select_ready_issue`）とpack（`render_ready_pack`）。
  - 原子的な書込み（`write_pack_atomic`、`invalidate_pack`）。
  - 判定（`is_pack_current`、`exit_code_for`）。
- `tools/ready_issue_live.py`: 実読取器（`LiveReader`）。GitHub APIと git を注入して使う。
  - 本文と依存（実装PRの merge commit、承認コメント）を読む。
  - 祖先を判定し（`git merge-base --is-ancestor`）、origin/main を取得する。
  - 次の場合は一部や空として扱わず、検証不能として止める。一覧がページ上限10を超える、応答が配列でない、GraphQL が `errors` を返す。
- `tools/ready_issue_cli.py`: CLI本体（`run`）。`tools/issue_context.py` の `--ready` と `--cursor` から呼ばれる。既定の挙動（`--ready` なし）は変えない。
- `tools/issue_context.py`: `QUERY` と REST の写像に `state` / `updated_at` を追加し、`--ready` / `--cursor` の引数を足すだけ。

## CLIの手順

1. 最初に旧packを無効にする（途中で落ちても旧packが有効に見えないようにする）。`origin/main` を取得し、SHAを `pinned_main` とする（失敗は終了コード1）。
2. open Issueの一覧と占有番号（branch）を全件取る。`--issue N` なら対象をそのIssueだけに絞る。
3. `--cursor` があれば読む（壊れたJSONは空として扱い、選択器が `STALE_CURSOR` にする）。
4. 選択する。着手コメント（`has_claim_comment`）があれば占有に加えて選び直す（最大5回）。
5. SELECTEDなら、本文・更新時刻・open状態・`origin/main`・占有（branchと着手コメント）を読み直して一致を確かめる。変わっていれば `RECHECK_CHANGED` で旧packを無効にし、終了コード2。
6. 一致すれば pack を原子的に書く。本文が8000字を超えるなら `implementation_allowed=false`（終了コード2）。
7. INCOMPLETE_SEARCH なら `.codex/next_issue.cursor.json` に cursor を書き、旧packを無効にする。
8. 失敗（API・git・ファイル・想定外の例外）は旧packを無効にして終了コード1。無効化や削除ができなければ、その旨を表示して終了コード1。前のpackを使ってはいけない。
9. 要約を表示する: `completeness`・`selected`・`body_reads`・`body_bytes`・`dependency_reads`・理由。

終了コード: 0 は実装可能な pack を書いた時、1 は検証不能（API・git の失敗）、2 は実装不可・続きあり・非Ready（`DO_NOT_IMPLEMENT` を表示）。

## テスト

Issue #682 の「テスト」節と試験の対応（`tests/test_ready_issue_selection.py` は選択器、`tests/test_ready_issue_live.py` は読取器とCLI）。

| Issueのテスト項目 | 試験 |
| --- | --- |
| Parent READY #1 / child READY #2 → #2 | `TestSelection.test_parent_issue_is_not_selected` |
| P1 Blocked / P2 Ready → P2 | `TestSelection.test_blocked_higher_priority_is_skipped` |
| closed非merged → 不可 | `TestSelection.test_closed_non_merged_dependency_is_rejected` |
| 20件目まで非Ready / 21件目Ready → cursor、次回21を選ぶ | `TestCursor.test_limit_returns_cursor_and_next_run_selects_21st`、`TestCli.test_incomplete_search_writes_cursor_and_next_run_continues` |
| 途中Issue更新 → STALE_CURSOR | `TestCursor.test_changed_issue_makes_cursor_stale` |
| Parent依存 → NEEDS_DEPENDENCY_REVIEW | `TestSelection.test_parent_dependency_needs_review` |
| main更新 → pack無効 | `TestCursor.test_changed_main_makes_cursor_stale`、`TestPackAndWrite.test_atomic_write_then_current_check`、`TestCli.test_changed_issue_before_write_invalidates_pack` |
| trusted承認以外のコメント → 無効 | `TestSelection.test_design_dependency_needs_trusted_approval` |
| API失敗 → 終了コード1、旧pack禁止 | `TestSelection.test_read_failure_is_unverified`、`TestCli.test_api_failure_exits_one_and_removes_old_pack`、`TestLiveReader.test_incomplete_pagination_is_refused` |
| 8001字の必須本文 → TRUNCATED / False | `TestPackAndWrite.test_oversized_body_is_truncated`、`TestCli.test_truncated_body_is_not_implementable` |
| 読取callbackを数え、1起動内の重複fetchが0 | `TestSelection.test_dependency_read_once_per_run`、`TestReadCounts.test_body_read_once_per_candidate_in_one_run` |
| 既存の `test_*issue*.py` と #681 の回帰 | `python -m unittest discover -s tests -p 'test_*issue*.py'`、`tests/test_spec_readiness.py` |

追加の試験は次のとおりです。

- 祖先判定と merge commit の取得（`TestLiveReader`）。承認コメントの取得も含みます。
- `--issue` が非Readyの時の `DO_NOT_IMPLEMENT`（`TestCli`）。
- 占有された候補の除外（`TestCli.test_claimed_candidate_is_skipped`）。
- `issue_context.main --ready` の委譲。

## 制約・未決事項

- 実GitHubでは、依存の読取（#681の実装PR）と、出力先を一時ディレクトリにしたCLIの1回（本文20件を読み `INCOMPLETE_SEARCH`、終了コード2）を確認しました。READYの依存を持つ候補を選ぶ経路は、実データでは未到達です。
- 承認コメントは作者関係とIDで判定し、コメント本文の意味は読みません。どのコメントを承認とするかは候補本文の指定に従います。
- 作業中PRの確認は、占有branch（`fetch_claimed_issue_numbers`）と着手コメントだけで行う。PRの存在の直接確認は行わない。
- CI Gate、モデル切替、Issue自動編集、全件の監査はしない。
- 本Issueの本文は `Spec-Status: BLOCKED` だが、依頼により実装した。Issue本文の編集は範囲外。
- `generated/repo_map.json` の差分は、git の既定の差分（Myers）では約3.6万行に見えるが、実際の変更は `git diff --histogram` で約2000行の追加。既定の差分は読みにくいので、レビューでは `--histogram` を使う。
