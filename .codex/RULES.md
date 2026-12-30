# Codex 専用ルール

このファイルは、**Codex だけに適用されるルール**をまとめた正本です。
プロジェクト全体の共通ルール・タスクルーター・完了条件は [AGENTS.md](../AGENTS.md) を参照してください。

## 入口と優先順位

1. 最小コンテキスト入口: [AI_CONTEXT.md](../AI_CONTEXT.md)
2. 共通ルール・タスクルーター: [AGENTS.md](../AGENTS.md)
3. 本ファイル: Codex 固有の運用（`.codex/next_issue.md`、`start_task.bat`、軽量レビュー、効率的な継続進行）
4. コーディング・レビュー詳細: `doc/コーディングルール.md`、`doc/ワークフロー/ワークフロー.md`、`doc/レビュー基準.md`

## `.codex/` ディレクトリの扱い

- `.codex/RULES.md`（本ファイル）: **Git 管理対象**。Codex 固有ルールのみを書く。
- `.codex/next_issue.md` および `.codex/next_issue.*`: `start_task.bat` / `tools/issue_context.py` が生成するローカル文脈ファイル。**コミットしない**。
- 更新に失敗した後の古い `.codex/next_issue.md` は絶対に使用しない。

## Codex での作業開始手順

1. `git fetch origin main` を実行し、古いベースの上に変更を重ねない。
2. 対象 Issue が未指定のときは `start_task.bat` を実行し、メタデータだけで最優先 Issue を選ぶ。
3. 対象 Issue が指定済みのときは `start_task.bat --issue NUMBER` を実行する。
4. `.codex/next_issue.md` を読み、そこから対応するソース・テスト・設計書だけを開く。`Goal / Required / Acceptance` が揃ったら探索を止め、実装と検証に進む。
5. `start_task.bat` は `spec:recognition`、`spec:capture`、`spec:decision`、`spec:execution`、`spec:persistence` ラベルを認識して対応文書を `.codex/next_issue.md` へ出力する。

## ローカル軽量レビュー（Codex 側）

- 自己レビュー後・PR 作成前に、読み取り専用で差分（`git add -N .` の後の `git diff origin/main`）を確認する。
- Codex からの実行:
  - Luna（`gpt-6-luna`、effort `low`）を直接実行する。
  - Haiku は `claude -p`（読み取り専用権限）で実行する。オプション名は `--help` で確認する。
  - 実行できない場合（CLI 未導入、枠切れ、エラー等）は「未実施: 理由」を PR 本文の「Local light review」欄に記録して進める。
- レビュー担当には index や作業ツリーを変更する操作をさせない。

## 効率的な継続進行（「次」の扱い）

- ユーザーから「次」とだけ指示されたら、現在の優先順位と `origin/main` の最新状態を基準に、関連テスト通過・設計書更新・コミット可能な単位まで確認なしで進める。
- PR 作成・更新・定型レビュー対応・CI 失敗修正は `AGENTS.md` の項目 7 に従い、確認待ちで止まらず進めて事後報告する。
- 確認を求める対象は、破壊的操作（未統合ブランチや他者作業の削除・強制 push）、課金、権限・秘密情報・設定の変更、仕様の重大な曖昧さに限定する。
- PR 準備時の通常確認は、変更ファイル一覧・`diff --stat`・コミット要約・検証結果に絞り、不要な全文 diff を貼って文脈を圧迫しない。
- 長い出力や重い処理は対象を絞って実行し、必要な箇所だけ確認する。

## 検証・完了時のコマンド

- 実装後・コミット前: Windows は `finish_task.bat`、Unix は `./finish_task.sh`。
- PR 作成・マージ待機: `gh pr create` と `tools/finish_pr_merge.py`（`finish_pr.bat` は待機できないため使わない）。
- 生成文書更新チェック: `python tools/generate_docs.py --check`。
