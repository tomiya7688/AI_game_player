# 実装準備（Implementation Packet）の記入と移行

<a id="implementation-readiness"></a>

- 目的: 実装者が設計選択を繰り返さずに、Issueだけで実装と正負テストを始められるようにします。
- 状態: 有効。Issue Formの `spec_status` と9欄、PR Templateの Method Fidelity 表を使います。最終確認日: 2026-12-24。
- 関連: [設計](../design/issue-575-readiness-templates.md)、`.github/ISSUE_TEMPLATE/standard.yml`、`.github/pull_request_template.md`、[ワークフロー](../ワークフロー/ワークフロー.md)。機械的なCI強制は #576 の範囲です。

## spec_status の選び方

| 値 | 使う場合 |
|---|---|
| `READY` | 下の9欄すべてに、空欄・「未定」が1つも残っていない。適用不可の欄は理由を書いた。 |
| `DESIGN_NEEDED` | 検証器・基準・手法のいずれかが未定。初期値。 |
| `RESEARCH` | 調査結果を待つ。実装方針は決めていない。 |
| `BLOCKED` | 先行Issue・PRが未マージで、Readyにできない。 |

`DESIGN_NEEDED` のIssueは実装キューに入れません（自動除外は #143 と #576）。

## 9欄の記入規則

1. `deliverable`: 1PR・1主要成果物。Doneと非対象の境界を書きます。
2. `source_of_truth`: 元Issue・設計のanchor。固定commit、または current main の対象API参照を書きます。
3. `target_paths`: 変更予定の既存moduleと作成予定ファイル。呼出元とownerを書きます。
4. `inputs_outputs`: 型、schema version、単位、ID・epoch・TTL、不正入力時の戻り値を書きます。
5. `chosen_method`: 採用手法、処理順、判断規則、副作用と例外を書きます。複数候補を並べただけは不可です。
6. `dependencies`: 必要な先行Issue・PR、Readyを許す条件、fallbackを書きます。必須の先行が未マージなら隠しません。
7. `fixtures`: positive 2件以上、negative 2件以上、故障・境界1件以上を、具体値と期待値つきで書きます。
8. `budgets_security`: CPU・RAM・IO・latency・回数の上限、Safety・Privacy・Resourceの不変条件、計測手段を書きます。
9. `acceptance_deferred`: Core・Runtime・Real-playのどこまでを完了とするか。未達要件の引継ぎ先Open Issueを書きます。

## 記入例1: READY

Issue本文の要点（抜粋）:

- spec_status: READY
- deliverable: 数値入力の検証を1関数に集約する。非対象は表示の変更。
- chosen_method: `math.isfinite` で NaN と無限大を拒否し、拒否時は `ValueError` を送出する。
- fixtures: 正例 `1.0`、`-2.5`。負例 `float("nan")`、`float("inf")`。境界 `-0.0` は正例として扱う。
- budgets_security: 入力1件あたり O(1)。外部入力を記録しない。

## 記入例2: DESIGN_NEEDED

Issue本文の要点（抜粋）:

- spec_status: DESIGN_NEEDED
- deliverable: 未知ゲームの因果学習。未定。
- chosen_method: 未定。検証器と基準を決めてから書く。
- fixtures: 未定。
- dependencies: 検証器の設計 Issue が未作成。

## PR側の記入

PRの「Method Fidelity」表には、Issueの要件IDごとに次を書きます。

- 元手法（Issue・設計のanchor）と、実装path・entrypoint。
- 実際のruntime利用または検査（テスト名、コマンド、終了コード）。
- 到達段階: `Implemented` / `required-deferred` / `optional-unverified` / `explicit-out-of-scope` / `superseded` のいずれか。
- `required-deferred` と `optional-unverified` には、移管先のOpen Issue番号を書きます。
- 証拠のcommit SHA。

自己申告の「OK」だけでは受入にしません。

## 移行手順

1. 既存のOpen PRや既存Issueへ、一括で記入を求めません。
2. cutover 以後に新規に作る実装Issueから、`spec_status` と9欄を使います。
3. 既存Issueを実装に入れる時は、その作業の中で該当Issueの本文に9欄を書き足します。
4. Issue Formで作れない場合（APIや別ツールで作る場合）も、同じ9欄の見出しで本文に記入し、#576 の検査が読める形にします。
