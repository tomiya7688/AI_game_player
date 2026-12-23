## Summary

<!-- What changed and why? -->

## Validation

<!-- List the relevant commands and results. -->

## Acceptance criteria (close check)

<!-- Split each Issue completion/acceptance item into one row. Use "満たした" or "後続 #番号で移管". Do not write Closes when any row is moved. Details: doc/ワークフロー/ワークフロー.md の「Issueを閉じる前の確認」. -->

| 受け入れ条件（Issueの項目） | 結果 | 後続Issue（移管の場合） |
|---|---|---|
| | 満たした / 移管 | |

- Issue closing: `Closes #番号`（全項目を満たした場合のみ） / `Refs #番号`（移管がある場合）

## Method Fidelity

<!-- One row per Issue requirement ID from the Issue's 実装Packet (9欄) and the original method. Stage must be one of: Implemented / required-deferred / optional-unverified / explicit-out-of-scope / superseded. Required methods that are not Implemented need a deferred Open Issue number. A self-declared "OK" alone is not acceptance. Details: doc/contributor/implementation_readiness.md -->

| 要件ID | 元手法（Issue・設計のanchor） | 実装path・entrypoint | 実際のruntime利用・検査 | 到達段階 | deferred Issue | 証拠SHA |
|---|---|---|---|---|---|---|
| | | | | | | |

- Deferred追跡: 上の表で `required-deferred` または `optional-unverified` の行は、移管先のOpen Issue番号を書きます。移管がなければ `なし` と書きます。
- 欠けた依存・追加設計・Scope超過が見つかった場合は、ここに書き、元IssueのPacketへ遡って直します。

## Documentation consistency

<!-- For code or documentation changes, follow doc/contributor/documentation_update_guide.md. Mark not applicable with a reason. -->

- [ ] Updated affected reader diagrams, feature documents, model/method references, and generated indexes, or explained why no update is needed.
- [ ] Distinguished supported / selected / executed and Core / Runtime / Real-play; recorded the evidence commit and unverified conditions.
- [ ] Checked local links and generated-document freshness. Separately recorded rendered diagram and Japanese readability checks.
- [ ] Linked deferred required deliverables to Open Issues; did not treat closed Issues or passing static checks as runtime evidence.

## Self-review

<!-- Read the change (`git add -N .` then `git diff origin/main`, see the workflow doc "差分の取得") and record each of the 8 points in doc/コーディングルール.md ("自己レビューの観点"): "OK" or "finding and fix". Write "unverified" for anything not checked. -->

1. Correctness:
2. Safety:
3. Responsibility (class/file/function rules):
4. Naming:
5. Structured comments:
6. Tests:
7. Docs and doc/versions.md:
8. Purpose (賢者ミスクへの寄与, see doc/根本目標.md 人間に近さの判定基準): which criterion this change moves, or neutral with the reason; no counter-example of the criteria:

## Local light review

<!-- After your own self-review and before the PR. Run BOTH Claude Haiku (lowest effort) and ChatGPT 6 Luna (lowest effort), read-only. Per model: findings, fixed, rejected with reason, or "not run: reason" (model id unconfirmed / CLI missing / quota / error). Never a substitute for Self-review. -->

- Claude Haiku (lowest effort):
- ChatGPT 6 Luna (lowest effort):

## AI review (CodeRabbit / GitHub Copilot)

<!-- Per bot: findings count, fixed, rejected (with reason), or "not run: quota/no response". Free tiers may be exhausted; that is not a blocker. -->

- CodeRabbit:
- GitHub Copilot:

## Regression coverage (bug fixes)

- Related issue:
- Reproduction test (file::test):
- Confirmed failing before the fix: yes / no / not reproducible
- If not reproducible, explain the limitation and alternative verification:
