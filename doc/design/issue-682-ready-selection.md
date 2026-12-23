# Issue #682 Ready検査を自動Issue選択と8k Context Packへ接続する

- Spec-Status: READY
- Depends-On: #681
- Decision-Gaps: なし（未確定だった点は本書の「決定事項」で決めた）
- Parent: #678 / #680

## 要約

- 目的: 実装Packet（Issue本文）が#681のparserで「実行可能なREADY」と判定され、依存が実際に満たされているIssueだけを、自動で1件選ぶ。選んだ本文は8000文字以内のContext Packへ入れる。
- 状態: 設計確定、実装はこのPRで行う。
- 最終確認日: 2026-12-24
- 関連: #681（`tools/spec_readiness.py` の `parse_packet`）、`tools/issue_context.py`（`key` / `select_issue` / `fetch_issues` / `fetch_issue`）、`tests/test_ready_issue_selection.py`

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

- 関数: `select_ready_issue(metadata, read_issue, read_dependency, *, cursor=None, pinned_main, repository=REPO, claimed=frozenset(), ancestor_check=None) -> SelectionReport`
  - 責務: 1起動で読める範囲の中から、着手してよいIssueを1件選ぶか、続きの位置を返す。
  - 引数:
    - `metadata`: open Issueのメタデータ一覧（number, title, state, labels, updated_at）。取得の全ページ完了は呼び出し側が保証する。
    - `read_issue(number)`: 本文と状態を返す。1起動内で同じ番号は1回だけ呼ぶ。
    - `read_dependency(number)`: 依存Issueの事実（状態、state_reason、title、labels、merged_commit、approvals、body_sha256）を返す。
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
  - 手順: まずmanifestを `valid=false` にして旧packを無効にする → `next_issue.md.tmp` に書き、読み戻して一致を確かめる → `os.replace` で置き換え → manifestを `valid=true` にする。
  - 失敗時: `OSError` を投げ、manifestは `valid=false` のまま残る。呼び出し側は旧packを使わない。
- 関数: `invalidate_pack(out_dir, reason) -> bool`: manifestを `valid=false` にし、旧packの削除を試す。削除できたかを返す。削除できなければ `False` を返し、「安全に消えた」とは報告しない。
- 関数: `is_pack_current(manifest, main_sha, issue_updated_at, body_sha256) -> bool`: `valid` と3つの値の一致を確かめる。
- 関数: `exit_code_for(report, implementation_allowed) -> int`: UNVERIFIEDは1、SELECTEDかつpackが実装可能なら0、それ以外は2。
- manifest: `.codex/next_issue.manifest.json`（JSON）。`{"schema":"ready-issue-manifest-v1","valid":bool,"status":...,"issue":...,"main_sha":...,"body_sha256":...,"issue_updated_at":...}`。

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

1. `metadata` から、`select_issue` で作業Issueと判定され、`claimed` に含まれないものを、`key`（優先度、番号）で並べる。
2. `cursor` を検証する。一致しなければ `STALE_CURSOR` を理由に `next_index=0` から始める。
3. `next_index` から順に候補を読む。
   1. 本文の読取数が20に達していたら、この候補の位置を `next_cursor` にして `INCOMPLETE_SEARCH` で戻る。
   2. `parse_packet` が `executable=False` なら理由を残して次へ。
   3. `Design-Approval` を読む。`Depends-On` の各番号について依存事実を読む（依存の読取数が20に達したら `INCOMPLETE_SEARCH`。この候補の位置を返す）。
   4. 依存がParentなら `NEEDS_DEPENDENCY_REVIEW` で不採用。
   5. 依存が `closed` かつ `state_reason == completed` でなければ不採用（open、not_planned、duplicate、closed非完了）。
   6. 依存に `merged_commit` がある場合は `ancestor_check(merged_commit, pinned_main)` を確かめる。`True` でなければ不採用、`None` なら `UNVERIFIED`。
   7. `merged_commit` がない（設計のみの依存）場合は、候補の `Design-Approval` が依存の `approvals`（信頼された作者のもの）の `comment_id` と `body_sha256` に一致する必要がある。なければ不採用。
   8. 依存読取で例外が出たら `UNVERIFIED`（`READ_FAILED:<型名>`）。
   9. 全条件を満たしたら `SELECTED`。
4. 最後まで読み終えて選択がなければ `EXHAUSTED`。

## テスト

- 正規化: `Depends-On: none` で即READYなら選ばれる。
- 依存: Parent依存は `NEEDS_DEPENDENCY_REVIEW`。closed・非merged・承認なしは不採用。closedでcompleted・merged・祖先ならSELECTED。
- 優先: P1 Blocked / P2 Ready → P2 を選ぶ。
- 上限: 20件目まで非Readyで21件目がReady → 1回目は `INCOMPLETE_SEARCH` と cursor、2回目のcursorで21件目を選ぶ。
- 変動: 途中でIssueの `updated_at` が変わる → `STALE_CURSOR` で先頭から読み直す。
- main更新: `pinned_main` が変わったpackは `is_pack_current` が `False`。
- 承認: 信頼されない作者のコメントは承認として数えない。
- 失敗: 読取で例外 → `UNVERIFIED`。`write_pack_atomic` の失敗で旧packが残らない。
- 上限: 8001文字の本文 → `TRUNCATED` / `implementation_allowed=False`。
- 重複: 1起動内で、同じ番号の `read_issue` / `read_dependency` を2回呼ばない（呼び出し回数を数える）。
- 既存回帰: `python -m unittest discover -s tests -p 'test_*issue*.py'` と `tests/test_spec_readiness.py`。

## 制約・未決事項

- 未実装: live GitHub API reader、git祖先判定の実装、CLI（`main`）への配線、`--issue` 指定時の `DO_NOT_IMPLEMENT`（終了コード2）、`--cursor` のCLI引数。後続で、`fetch_issues` と同じ方法で注入する。
- 作業中の確認: 呼び出し側が `claimed`（占有中の番号の集合）を渡す。着手コメントの確認（`has_claim_comment`）は呼び出し側の読取器で行う。
- 試験は偽の読取器で行う（`tests/test_ready_issue_selection.py`、22件）。
- CI Gate、モデル切替、Issue自動編集、全件の監査はしない。
- 本Issueの本文は `Spec-Status: BLOCKED` だが、依頼により実装する。Issue本文の編集は範囲外。
