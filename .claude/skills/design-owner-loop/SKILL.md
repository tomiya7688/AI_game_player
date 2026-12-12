---
name: design-owner-loop
description: AI_game_playerの設計担当として、毎サイクル最新のmainからブランチを切り、コードベースを単位ごとに精読して指摘をIssueにし、PRでレビューを受けてmainへマージし、次のサイクルを自動で予約して止まらずに回し続ける。
---

# 設計担当の自律レビューループ

正本は `doc/ワークフロー/設計担当ループ.md`、状態は `doc/設計担当/台帳.md`。この文書は毎サイクルの順序だけを示す。矛盾したら正本が優先する。

依頼: $ARGUMENTS

## 毎サイクルの順序

1. **mainを取り込み、ブランチを切る**（必ず行う）
   `git fetch origin main && git rev-parse --verify --quiet claude/design-cycle-<NNN>-<短い名前>`（存在すれば止めて台帳に書く）→ `git checkout -b claude/design-cycle-<NNN>-<短い名前> origin/main`
   作業ツリーの未コミット変更は台帳に記録してから退避する。`-B`は使わない（未pushのコミットが消えるため）。
2. **基準テストを確認する**
   `PYTHONPATH="src:." python -m unittest discover -s tests` と `python -m compileall -q src`。環境要因の失敗（台帳の「既知の環境要因」）は除外し、新しい失敗は変更による悪化として扱う。
3. **台帳を読む**：現在の周、次の単位、未対応・要判断の指摘、運用Issue（#987）を確認する。
4. **単位を精読する**：約1,500行以内。`generated/module_index.md`で責務を先に確認し、必要な`doc/`だけ読む。根拠は`ファイル:行`で控える。推測は「推定」と明記する。
5. **分類し、Issueを作る**：A バグ、B 設計の漏れ、C 改善、D 手法、E 新機能。指摘1件につきIssueを1件作る（REST: `gh api repos/tomiya7688/AI_game_player/issues -X POST`、ラベルは原則`P2`、本文はIssueテンプレートの見出し）。E は `doc/設計担当/提案/` に提案書を書き、そのリンクをIssueに入れる。
6. **修正する**：Issueに方針が明記されているものだけを実装する。種別だけを理由に実装しない。バグは再現テストを先に書いて落ちることを確認してから直す。挙動が変わる改善・設計変更は、Issueで方針が決まるまで実装しない。
7. **台帳を更新する**：単位の状態、指摘のIssue番号、実行ログ。コードを変えたら `doc/versions.md` に1行追記する。
8. **コミットしてpushする**：`git diff --check` を通し、変更したパスを明示して`git add`する（`git add -A`は使わない）。サイクルのブランチへpushする。`main`へ直接pushしない。
9. **PRを作る**：`main`宛て。本文は `.github/pull_request_template.md` の見出しに従う（REST: `gh api repos/tomiya7688/AI_game_player/pulls -X POST`）。対応Issueは完了なら`Closes #N`、途中なら`Refs #N`。末尾に `🤖 Generated with [Claude Code](https://claude.com/claude-code)` を付ける。
10. **レビューを受ける**：PRテンプレートの「Local light review」に従い、Claude Haiku（`code-reviewer`、低い推論レベル）とChatGPT 6 Lunaの2つで、差分だけを読ませる。ChatGPTに渡してよいのは公開されるPRの差分だけ（秘密情報・個人情報・絶対パス・未公開の情報を含めない）。使えなければ「not run: 理由」と書く。指摘は修正して再確認する。結果を本文と台帳に書く。
11. **CIを待ってマージする**：必須チェックが全て成功し、未解決のレビュースレッドが無く、レビューの指摘が全て記録済み（修正または却下の理由つき）で、Local light review の2者の結果がPR本文にあるとき、squash でマージする（REST: `gh api repos/tomiya7688/AI_game_player/pulls/<番号>/merge -X PUT -f merge_method=squash`）。保護ルールで拒否されたら理由を台帳に書き、次サイクルで再試行する。チェックの無効化や保護ルールの迂回はしない。
12. **マージ後**：台帳にPR番号と結果を書き、対応Issueの状態を確認する。
13. **次のサイクルを予約する**：`ScheduleWakeup` を呼ぶ。`prompt` は `<<autonomous-loop-dynamic>>`、`delaySeconds` は通常 1200〜1800、`reason` は次の単位名を含む具体的な一文にする。

## 守ること

- ライブ入力を送らない。実ゲームやOSの入力を動かす検証はしない。
- 外部サービスへ、秘密情報・個人情報・絶対パスを送らない、書かない。
- 強制push、履歴の書き換え、他者のコミットの破棄をしない。
- 優先度（P0〜P4）は変えない。
- 外部サービスへ送るのは、公開されるPRの差分だけ。
- 「完了」で止まらない。全単位を見終えたら、台帳の「現在の周」を進めて次の観点で回し直す（第2周はバグの再検出、第3周は手法と性能、第4周は新機能の提案）。
- 進められない障害は台帳とIssueに記録し、次サイクルで再試行する。ユーザーへの質問で止まらない。
