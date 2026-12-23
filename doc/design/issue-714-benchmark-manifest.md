# Issue #714 能力評価Manifestと比較集計器

- **目的**：能力比較の条件（seed、比較相手、比較条件、判定の幅）を版付きManifestに事前登録し、記録から再現可能な比較報告を作ります。
- **状態**：実装済み（このPRのスライス）。残件は後述の「残件」を参照してください。
- **最終確認日**：2026-12-23
- **関連**：[能力評価の全体設計](../architecture/gameplay_capability_benchmark.md)、Issue [#714](https://github.com/tomiya7688/AI_game_player/issues/714)（親 #710、正式Gateは #735 / #740）。

## 目的

賢者ミスクの能力を測るとき、比較の条件を結果の後から変えられないようにします。Manifestで seed、比較相手、判定の幅、bootstrap の seed を先に固定します。記録は、その範囲に限って受け付けます。

集計器は、ゲームやモデルを実行しません。入力を検査して結果を集計するだけの純粋な関数です。

## 賢者ミスクへの寄与

賢者ミスクは、未知のゲームでも人間に近い手触りで遊べることを目指します。能力比較が条件の後出しで有利になると、この目標の達成を誤って示してしまいます。

本設計は、比較の条件（Manifest）と結果の扱い（欠測、失敗、比較不可、未知ゲーム）を先に決めます。これにより、「最高峰」と見せかけた点数への丸め込みや、欠けた記録を0点とする扱いを防ぎます。

## 範囲

今回のスライスに含めるものは次のとおりです。

| 区分 | 内容 |
|---|---|
| 版付き契約 | `config/gameplay_capability_benchmark.schema.json`（`gameplay-capability-benchmark/v1`、`gameplay-match/v1`） |
| 集計器 | `tools/gameplay_capability_report.py`（検査、汎用報告、対戦報告、CLI） |
| 試験 | `tests/test_gameplay_capability_report.py`（25件） |

今回は含めないもの（残件）は次のとおりです。

- ゲーム実行・モデル実行・対人対戦の Runner（#567、#173、#250、#691 などの各Issueの責務）。
- 審判（Referee）の判定そのもの（#736〜#740）。
- 6セルの正式Gate（#735 の最低値、#740）。
- 能力表の全カバレッジ表（手順7）と、A→B→A の忘却の集計。
- ゲーム単位の bootstrap（今回はseed単位・クラスタ単位だけ）。

## 入出力

入力は JSON です。トップに `kind` を置きます。

- `generic`: `manifest`（Manifest）と `episodes`（Episode記録の配列）。
- `match`: `matches`（対戦記録の配列）と `bootstrap_seed`。

出力は `report_schema` を持つ JSON です。

- 汎用報告 `gameplay-capability-benchmark-report/v1`:
  `claim_status`、`comparable_conditions`、`per_game_results`、`paired_deltas`、`missing_cells`、`failures`、`claim_scope`。
- 対戦報告 `gameplay-match-report/v1`: `claim_status`、`tracks`（ゲーム・モード・checkpoint・持ち時間・入力方式ごと）。

### 検査の規則

- 未定義のキーは拒否します。個人名などの混入を防ぐためです。
- NaN と無限大は拒否します。未測定は `null` で書き、0 で代用しません。
- ID（episode_id、match_id、seed、相手ID）の重複は拒否します。
- holdout を学習に使った記録（`trained_on_splits` に `holdout`）は拒否します（漏洩）。
- 審判記録のダイジェストが空の対戦は拒否します。
- 失敗・timeout の記録には理由が必要です。

## 処理の流れ

### 汎用報告

1. Manifest と記録を検査します。
2. （ゲーム、seed、相手）の対応表を作ります。Manifest に無いものは拒否します。
3. 相手ごとに、期待する seed 数を母数として完了率、得点平均、資源の既知件数を集計します。
4. Manifest の `comparisons` ごとに、同じ seed の組で差（候補 − 基準）を取ります。
5. 比較条件が違う組は `NON_COMPARABLE` にします。記録が欠けた seed は `missing_cells` へ残し、`INCOMPLETE` にします。
6. 差の平均を求め、固定seed（`bootstrap_seed`）の再標本化で 95% 区間を求めます。単位数が 10 未満なら `INTERVAL_UNRELIABLE` にし、区間を出しません。
7. 区間の下限が正の幅（`margin`）を超えれば `CANDIDATE_BETTER`、上限が負の幅を下回れば `BASE_BETTER`、それ以外は `UNDECIDED` にします。

### 対戦報告

1. 対戦記録を検査します。
2. ゲーム、mist_mode、checkpoint、持ち時間、入力方式でトラックに分けます。これらが違う結果は混ぜません。
3. 同じ相手モデルが A と B の両方にあるトラックは `NON_COMPARABLE` にします。
4. `INFRA_INVALID` と `UNRESOLVED` は母数に入れません。勝ち点は WIN=1、DRAW=0.5、LOSS=0 です。
5. 先後を入れ替えた組（同じ `paired_opening_id`）は 1 クラスタとして平均し、クラスタ単位で区間を求めます。

## テスト

`python -m unittest discover -s tests -p test_gameplay_capability_report.py` で実行します。

| 試験 | 確かめること |
|---|---|
| 20seed 対応差 | 入力の順番を入れ替えても報告が同じ。差の平均は 0.5、判定は `CANDIDATE_BETTER` |
| 欠けた timeout | `missing_cells` に出て、`INCOMPLETE` になる |
| timeout 記録 | 失敗として母数 20 に残る |
| GPU・学習時間・観測API の違い | `NON_COMPARABLE` |
| 同じゲームの別seed | `unseen_game` が False |
| 新しい holdout ゲーム | `unseen_game` が True |
| 全件 abstain | `NO_QUALITY_CLAIM` |
| 20 中 2 失敗 | 母数 20、完了率 0.9 |
| NaN・重複ID | 拒否 |
| 未測定メモリ | 0 として扱わない（既知件数 0、平均 None） |
| holdout の学習混入 | 拒否 |
| 固定seed区間 | 同じ入力で同じ区間。1 seed は `INTERVAL_UNRELIABLE` |
| 未定義キー（個人名） | 拒否 |
| 先後の組 | 1 クラスタ |
| 同一モデルの A・B 両方 | `NON_COMPARABLE` |
| 審判記録なし | 拒否 |
| W・D・L | 勝ち点 1.5 / 3 |
| INFRA_INVALID | 勝ちにせず、別に数える |
| 個人名の非出力 | 公開報告に個人名が出ない |
| checkpoint・持ち時間・入力方式・mist_mode の違い | 別トラック |
| JSON Schema との一致 | 必須キーと列挙値が検査コードと一致。`jsonschema` が入っていれば例の検証も行う |

## 制約

- 標準ライブラリだけで動きます（検査と集計）。`jsonschema` は dev 依存で、テストの一部だけで使います。
- 区間推定は固定seedで再現します。seed を結果を見て変えないことは、Manifest の事前登録で保証します。
- 1ファイルは 1000 行以下にします（`tools/check_file_size.py` の上限）。

## 代替案

- **1つの「最高峰」点数へ丸める案**：採用しません。能力の種類（勝率、完了率、未知ゲーム）が別の問いであるため、丸めると誤った結論を招きます。
- **欠測を0点とする案**：採用しません。欠測と失敗は別の状態で報告します。
- **jsonschema だけで検査する案**：採用しません。標準ライブラリで動かし、比較不可・漏洩などの業務規則は Python 側で検査するためです。

## 残件

- 手順7の coverage 表（長期戦略、部分観測、リアルタイム、新ルール、複数目標、再学習）と、A→B→A の忘却集計。
- ゲーム単位の bootstrap（現状はseedとクラスタの単位だけ）。
- 対戦の正式Gate（#735 の 6セル、95%下限 > 0.5）は #740 で扱います。
- 各Runner（#567 など）から記録を出す責務は、各Issue側で行います。
