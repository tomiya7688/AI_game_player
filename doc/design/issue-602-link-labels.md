# Issue #602 角括弧を含むリンクラベルを相対リンク検査の対象にする

- Spec-Status: READY
- Depends-On: なし
- Decision-Gaps: なし
- Parent: 公開ガイドの相対リンク検査（PR #366 / Issue #357）

## 要約

- 目的: 角括弧を含むラベル（入れ子のラベル）のリンクも、リンク先の欠落を検出できることを回帰試験で固定する。
- 状態: 実装済み（試験の追加のみ。検査本体 `tools/documentation_check.py` は変更しない）。最終確認日: 2026-12-23。
- 関連: Issue #602、Issue #357、PR #366、`tools/documentation_check.py`、`tests/test_source_navigation.py`。

## 賢者ミスクへの寄与

公開ガイドのリンク切れを機械的に検出し、利用者が案内を辿って迷わないようにします。文書の信頼性を保つことは、人間に近い判断を説明できる文書を維持するための前提です。

## 現状調査

- Issue #602 の元の指摘は、旧テストの正規表現 `\[[^\]]+\]\(([^)]+)\)` が角括弧入りラベルを読めない、という内容でした。
- 旧正規表現は、入れ子の角括弧を含むラベルのリンクに一致しないことを確認しました（一致結果は空）。
- 現在の `tools/documentation_check.py` は、角括弧の深さを数えるリンク解析（コミット 3219874、PR #614）に置き換わっています。現行実装は、入れ子のラベルを持つ欠落リンクを `missing path` として検出します。次の例で確認しました。

```markdown
[Python [current]](missing.md)
```

- そのため、本件の作業は「現行の解析が将来も角括弧入りラベルを検査し続けること」を試験で固定することです。

## 入出力

- 入力: Markdown本文（ページのパス、リポジトリ根、本文テキスト）。
- 出力: `relative_link_errors` が返す誤りの一覧（空なら成功）。
- 対象: 角括弧を含むインラインリンクと参照リンク定義。外部URLとページ内見出しは従来どおり検査対象外です。

## 手順

1. 一時ディレクトリに存在するリンク先 `target.md` と、存在しないリンク先（名前を `missing.md`、`absent.md` とする）を用意する。
2. 角括弧入りラベル（インラインのタイトル有無、山括弧付きの宛先、参照リンク定義）を含む本文を `relative_link_errors` に渡す。
3. 存在するリンク先は誤りなし、欠落したリンク先は誤りとして報告されることを確認する。

## テスト

- `tests/test_source_navigation.py::SourceNavigationTests::test_bracketed_link_labels_are_checked` を追加する。
- 実行: `python -m pytest -q tests/test_source_navigation.py`（終了コード0）。
- 旧正規表現では欠落リンクが見つからないことを、上の現状調査で確認済み。

## 制約

- 製品コード（検査本体）は変更しない。現行の解析で足りるため、新たな解析は追加しない。
- 公開ガイドの本文は変更しない。

## 完了条件

- 追加した試験が成功し、既存の `tests/test_source_navigation.py` が全件成功する。
- 整形（`ruff format` / `ruff check`）が通る。
- 本書の検査（`Check-Docs.ps1`）が通る。

## 未決事項

- なし。
