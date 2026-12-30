# Claude Code 向け入口

このリポジトリの**共通ルール**の正本は [AGENTS.md](AGENTS.md)、**Claude Code 専用ルール**の正本は [.claude/RULES.md](.claude/RULES.md) です。

作業を始める前に必ず次の2つを読んでください。

1. [AGENTS.md](AGENTS.md) — プロジェクト共通ルール・タスクルーター・完了条件
2. [.claude/RULES.md](.claude/RULES.md) — サブエージェント委譲・モデル配分・ローカル軽量レビュー・クラウド用ルール・Compact Instructions

要点のみ:

- セッション開始時に `git fetch origin main` を実行し、`1 Issue = 1 worktree = 1 branch (claude/issue-番号-要約) = 1 PR` で進める。
- ソースコードの作成・変更は `.claude/RULES.md` に従いサブエージェント（`implementer` / `implementer-sonnet` / `implementer-opus`）へ委譲する。
- 「次」と言われたら、優先順位に沿って設計・実装・テスト通過・文書更新・コミット可能な単位まで確認なしで進める。
