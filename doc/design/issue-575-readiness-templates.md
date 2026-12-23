# Issue #575 実装者が設計選択を繰り返さないIssue FormとPR Templateを作る

- Spec-Status: READY
- Depends-On: なし
- Decision-Gaps: なし（判定の強制は #576 に委譲し、本書で決定）
- Parent: #508（Method Fidelity Matrix）/ #19（優先度・Scope・Parent分割）

## 要約

- 目的: 実装者が設計選択を繰り返さずに済むよう、Issue Formに実装Packet（9欄と `spec_status`）を、PR Templateに Method Fidelity 表を追加する。
- 状態: 実装済み（テンプレートと文書の追加。機械的なCI強制は #576 の範囲）。最終確認日: 2026-12-24。
- 関連: Issue #575、Issue #508、Issue #576、`.github/ISSUE_TEMPLATE/standard.yml`、`.github/pull_request_template.md`、`doc/ワークフロー/ワークフロー.md`、`doc/contributor/implementation_readiness.md`、`tests/test_implementation_readiness_templates.py`。

## 賢者ミスクへの寄与

実装者が設計の未決事項を毎回の作業で決め直すと、実装の判断がぶれ、人間が説明できない変更が増えます。READY の条件を Issue Form に固定すると、実装者は必要な判断を Issue 側で済ませた状態から作業でき、人間が判断の根拠を追えます。

## 現状

- `standard.yml` は種別・概要・目的・完了条件などを持ちますが、実装者が読むだけで実装できるかを示す欄（状態、成果物の境界、入出力、採用手法、fixture、予算・安全）がありません。
- `pull_request_template.md` は受入条件の表と Self-review を持ちますが、元の手法と実装の対応を1対1で追う欄がありません。
- 既存のツール（`tools/spec_readiness.py`、`tools/pr_workflow_evidence.py`、`tools/finish_pr_merge.py`）は、Issue Form・PR Template の欄を読んでいません。したがって、欄を追加しても既存ツールの判定は変わりません。
- YAML の解析用ライブラリはプロジェクトの依存に含まれていません。試験は標準ライブラリだけで `standard.yml` を読みます。

## 入出力

- 入力: `.github/ISSUE_TEMPLATE/standard.yml`、`.github/pull_request_template.md`、`doc/ワークフロー/ワークフロー.md`、`doc/contributor/implementation_readiness.md`。
- 出力: 追加・更新した上の4ファイル。試験は、これらの構造と参照関係を検査し、結果を終了コードで返します。
- Issue Form の追加欄:
  - `spec_status`（dropdown、必須）: `READY` / `DESIGN_NEEDED` / `RESEARCH` / `BLOCKED`。初期値は `DESIGN_NEEDED`。
  - `packet_deliverable` ～ `packet_acceptance_deferred`（textarea、必須）: 次の9欄。
    1. `packet_deliverable`: 成果物（1PR・1主要成果物、Done と非対象の境界）
    2. `packet_source_of_truth`: 元Issue・設計のanchor、固定commitまたは current main の対象API参照
    3. `packet_target_paths`: 変更予定の既存moduleと作成予定ファイル、呼出元とowner
    4. `packet_inputs_outputs`: 型、schema version、単位、ID・epoch・TTL、不正入力時の戻り値
    5. `packet_chosen_method`: 採用手法、処理順、判断規則、副作用と例外
    6. `packet_dependencies`: 必要な先行Issue・PR、Readyを許す条件、fallback
    7. `packet_fixtures`: positive 2件以上、negative 2件以上、故障・境界1件以上（具体値と期待値）
    8. `packet_budgets_security`: CPU・RAM・IO・latency・回数の上限、安全・privacy・resourceの不変条件、計測手段
    9. `packet_acceptance_deferred`: Core・Runtime・Real-play のどこまでを完了とするか、未達要件の引継ぎ先Open Issue
- PR Template の追加節 `## Method Fidelity`: 要件ID、元手法、実装path・entrypoint、実際のruntime利用・検査、到達段階、deferred Issue、証拠SHAの表。到達段階は `Implemented` / `required-deferred` / `optional-unverified` / `explicit-out-of-scope` / `superseded` の5種。

## 処理の流れ

1. Issue を作る人が `spec_status` を選ぶ。初期値は `DESIGN_NEEDED`。
2. `READY` にする場合は、9欄すべてに空欄・「未定」を残さない。適用不可の欄は理由を付ける。
3. 実装者は `READY` のIssueだけを実装キューに入れる。`DESIGN_NEEDED` は実装キューから除外する（自動除外の実装は #143 と #576）。
4. PR では Method Fidelity 表で、元手法と実装・検査の対応を1行ずつ書く。自己申告の「OK」だけでは受入にしない。
5. 過去のOpen PRへの一括記入は求めない。cutover 以後に新規実装するIssueから段階的に適用する。

## テスト

- `tests/test_implementation_readiness_templates.py` を追加する。
- 検査内容:
  - `standard.yml` の `spec_status` が必須の dropdown で、4種の値と初期値 `DESIGN_NEEDED` を持つこと。
  - 9欄の id が必須の textarea として存在し、既存の欄 id（`dependencies` など）と重複しないこと。
  - `pull_request_template.md` の既存の節（Summary、Validation、Acceptance criteria、Documentation consistency、Self-review、Local light review、AI review、Regression coverage）が残り、`## Method Fidelity` を持つこと。
  - `ワークフロー.md` が `implementation_readiness.md` の見出しへの anchor 付きリンクを持ち、リンク先の見出しが実在すること。
  - `implementation_readiness.md` に Ready例と Design Needed例があること。
- 実行: `PYTHONPATH="src;." PYTHONUTF8=1 python -m pytest -q tests/test_implementation_readiness_templates.py`（終了コード0）。

## 制約

- 機械的なCI強制（欄の空欄検査、PR欄の検査）は #576 の範囲であり、本書では入れない。
- 既存の `tools/` と既存試験の判定を変えない。
- YAML の解析に新しい依存を足さない。
- 既存Issueの内容と他エージェントのPR本文を一括で書き換えない。

## 完了条件

- 新試験が成功し、関連試験（`tests/test_spec_readiness.py`、`tests/test_finish_pr_merge*.py`、`tests/test_pr_workflow_evidence*.py` など）が成功する。
- `ruff format` と `ruff check` が通る。
- `tools/check_file_size.py` と `tools/check_design_purpose.py` が、`--base origin/main` で通る。

## 未決事項

- なし。CI強制の具体的な検査規則は #576 で決める。
