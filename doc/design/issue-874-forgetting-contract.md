# Issue #874 蒸留後の原本の忘却契約と、Champion履歴・不採用Challenger・Knowledge Storeの保持

- Spec-Status: READY（設計）。実装は #165 の後
- Depends-On: なし（Champion 履歴と旧版 Model artifact の保持は先行なし。忘却の契約は #165 の後に実装）
- Decision-Gaps: Champion 世代の上限（#171 の 32）と、parameter の保持期限の既定値は、#171 と #532 の評価で確定します。
- Parent: #866（子Issue D・E、D6）
- Last-Checked: 2026-12-21

## 目的

蒸留（原本から Knowledge を作ること）の後で、原本をどこまで忘れてよいかを契約として決めます。
あわせて、Champion の履歴、不採用の Challenger、Knowledge Store、旧版の Model artifact の保持範囲を決めます。
原則は fail-closed です。消してよいと確かめられない限り、消しません。

## 成果物

- 忘却の契約（削除の条件・manifest・冪等な再開）。
- 保持の範囲（Champion 履歴・不採用 Challenger・Knowledge Store・旧版 Model artifact）。
- 本書の「テスト」に対応する試験の設計。実装は #165 の後に行います。

## 利用者の操作

利用者からは見えません。ただし、削除の理由と保持の理由は記録に残ります。

## 入出力

### 忘却の契約（原本）

- source-range manifest: 範囲（range）、hash、watermark、件数を持ちます。これは出所の記録です。manifest だけでは原本を守れません。
- 保護の対象: Knowledge が再構成のために必要と宣言した範囲（retention hold）と、`retention_core` の Protected、外部参照。
- 削除の条件（全てを満たす時だけ）: Builder が消費済みで、hold と Protected のどちらにも該当せず、再構成が不要。

### 保持の範囲

| 対象 | 保持する範囲 |
|---|---|
| Champion 履歴 | 直近 N 世代と rollback 履歴（上限は #171 の 32 を基準に確定） |
| 不採用の Challenger | 評価の証跡を残します。parameter 本体は保持期限の後に削除します |
| Knowledge / promotion / challenger の各 Store | Session root の対象外（#788）。別の root に retention policy を定めます |
| 旧版の Model artifact | 現在の Champion、rollback 履歴、進行中の Session が使うものだけ。それ以外は `retention_core` の計画に従って削除します |

## 手順

1. 削除の候補を、`retention_core` の計画から取ります。
2. 削除の条件（上の3つ）を全て確かめます。1つでも確かめられなければ、削除せず理由を記録します。
3. manifest を durable に保存してから、原本を削除します。
4. 削除が途中で止まったら、次回は同じ手順を冪等に再開します。
5. retention hold の設定と削除は、互いに排他にします。
6. 旧版の Model artifact は、取得中・load 中のものを削除しません。実際の削除は Model Artifact Manager（#242）が行います。

## 代替案と不採用理由

- **manifest の記録だけで原本を消す案**: 採りません。出所の記録は保護になりません。
- **全ての原本を一律に拒否する案**: 採りません。消費済みで保護対象でない範囲も残り続け、保持量が増え続けるためです。試験の正例（消せるものは消える）を満たせなくなります。

## テスト

- 正例: Builder が消費済みで、hold と Protected が付いていない範囲は実際に削除され、manifest だけが残ること。
- 負例: hold のある範囲は削除されないこと。Builder が未消費の範囲は削除されないこと。
- 旧版の Model artifact は、Champion と rollback 履歴の参照を残して削除されること。load 中のモデルは削除されないこと。
- 途中で止まった削除を再開しても、結果が同じになること（冪等）。
- hold の設定と削除が同時に起きても、どちらか一方だけが成功すること（相互排他）。

## 賢者ミスクへの寄与

- 観点「結果から学ぶ」を前に進めます。不採用の Challenger の評価の証跡を残すため、失敗から次の判断に使えます。
- 基盤の変更です。Champion 履歴と rollback の参照を保持し、保持の範囲を明文化します。

## 完了条件

- 上の「テスト」の各項目に対応する試験が設計されていること。
- 保持の既定値（世代数・保持期限）は、#171 と #532 の評価で確定すると本書に明記されていること。
- #165 の後の実装 Issue が、この契約を前提にできること。

## 範囲外・残件

- 忘却の契約の実装は #165 の後です。
- 保持の既定値の確定は #171 と #532 の評価で行います。
- Model artifact の実際の削除は #242 の範囲です。
