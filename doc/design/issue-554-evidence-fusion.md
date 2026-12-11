Spec-Status: READY
Decision-Gaps: なし
Parent: #407
Last-Checked: 2026-12-11
Depends-On: #553（PR #986）。

# Issue #554 相関を考慮した証拠の統合と、衝突・再観測の判定

## 要約

複数の認識手法の結果を、1つの値へまとめる計算を追加します。同じ出所の結果は1票にします。まとめた値は確率ではなく相対的な点数です。点数が低い、または値が割れた場合は、再観測かフォールバックを返します。

## 成果物

- `src/ai_game_player/evidence_fusion.py`（新規）
- `tests/test_evidence_fusion.py`（新規）

## 現状調査

- `ocr_provider._element`と`ui_recognition._element`は、`1 - Π(1 - confidence × weight)`で結合します。同じ画面から出た0.6の2件は0.84になります。
- `method_reliability`（#553）が、手法の信頼度の検索と相関グループを提供します。今回はこれを変更せずに使います。
- `ui_recognition`は、統合元のどれかが危険なら危険とします。今回も同じ扱いにします。
- 外部検証器（#43）、複数Frame統合（#405）、再実行の一致度（#404）は、今回の入力にありません。

## 入出力

違反はすべて`ValueError`です。数値の型と範囲の扱いは#553と同じです（`bool`と非有限値は不可）。

### 入力の型（frozen dataclass）

- `FusionInput`は1手法の結果です。項目は次のとおりです。
  - `evidence: MethodEvidence`
  - `value: str`（1〜512文字）
  - `temporal_consistency: float | None = None`（0〜1）
  - `dangerous: bool = False`
- `FusionFailure`: `method: MethodKey`、`reason: FailureReason`。実行したが結果を返せなかった手法です。
- `FailureReason`: `no_result` / `error` / `timeout` / `dependency_missing`。
- `FusionPolicy`の項目は次のとおりです。既定値は測定で決めた値ではありません。2つの閾値は0〜1だけを受け付けます。
  - `version`（識別子）
  - `accept_threshold: float = 0.7`
  - `conflict_margin: float = 0.2`
  - `require_calibrated_support: bool = False`

### 関数

`fuse_evidence(inputs, *, table, policy, current_frame_generation, failures=()) -> FusionResult`

- `inputs`と`failures`は`tuple`で、それぞれ256件までです。
- `inputs`の`task`、`game_id`、`scene_id`は、すべて同じでなければなりません。1回の呼出しは1つの問いを扱います。
- `evidence_id`の重複は`ValueError`です。

### 出力の型

- `FusionStatus`: `accepted` / `conflict` / `low_evidence` / `uncalibrated` / `no_evidence`。
- `NextStep`: `accept` / `reobserve` / `fallback`。
- `ContributionReason`は次の値を持ちます。
  - `counted`: 票になった
  - `correlated`: 同じグループの別の入力が代表
  - `group_tie`: グループ内で値が割れて同点
  - `unknown_reliability` / `no_score` / `zero_strength` / `stale`
- `Contribution`は入力1件の扱いです。項目は次のとおりです。
  - `evidence_id`、`method`、`value`、`reason`
  - `correlation_id: str | None`（staleは`None`）
  - `reliability_kind`、`reliability: float | None`
  - `score: float | None`、`temporal_consistency: float | None`
  - `strength: float`、`calibrated: bool`
- `ValueScore`: `value`、`score`、`group_count`。
- `FusionResult`は`to_dict()`を持ちます。項目は次のとおりです。
  - `status`、`next_step`、`value: str | None`、`score: float | None`
  - `ranking: tuple[ValueScore, ...]`
  - `contributions`（`evidence_id`順）、`failures`
  - `conflict: bool`、`calibrated_support: bool`、`dangerous: bool`
  - `policy_version`、`table_version`

`FusionResult`には、行動や許可を表す項目を持たせません。

## 手順

1. 入力を検査します。
2. `group_evidence`で相関グループとstaleを求めます。
3. staleでない入力ごとに`table.resolve`（task、game_id、scene_id）で信頼度を求め、強さを決めます。
   - 信頼度が不明なら強さ0、理由`unknown_reliability`。
   - `score`が無ければ強さ0、理由`no_score`。
   - それ以外は`強さ = 信頼度 × score × (temporal_consistency、無ければ1)`。強さが0なら理由`zero_strength`。
   - staleの入力は信頼度を引きません。由来は不明、強さは0です。
4. グループごとに、強さが0より大きい入力から、最大の強さを持つ値を1つ選びます。これがグループの1票です。
   - 選出、同点の判定、投票は、強さが正の入力だけで行います。強さ0の入力は値の違いに影響しません。
   - 最大の強さが複数の値で同じなら、そのグループは投票しません。強さが正の全入力の理由は`group_tie`です。
   - 代表の入力は`counted`です。代表は、最大の強さの入力のうち`evidence_id`が最小のものです。強さが正の残りは`correlated`です。
5. 値ごとの点数は、その値に投票したグループの強さ`s`から`1 - Π(1 - s)`で求めます。同じグループの件数は点数を増やしません。
   - 強さと点数は、小数6桁へ丸めた値を、保存と比較の両方に使います。点差も6桁へ丸めてから比べます。
6. `ranking`は点数の降順、同点は値の昇順です。
7. `conflict`は、staleでなく強さが正の入力に、2種類以上の値があれば真です。
8. `calibrated_support`は、1位の値の`counted`の入力が1件以上あり、その全件が校正済みの時だけ真です。それ以外は偽です。
   - 校正済みは、信頼度の由来が`calibrated`で、かつ`evidence.declares_calibration`が真のことです。
9. 状態を、上から順に判定します。点差が`conflict_margin`と等しい場合は衝突にしません。点数が`accept_threshold`と等しい場合は閾値を満たします。
   - `ranking`が空: `no_evidence`、`fallback`。値と点数は`None`。
   - 2位があり、`1位の点数 - 2位の点数 < conflict_margin`: `conflict`、`reobserve`。
   - 1位の点数が`accept_threshold`未満: `low_evidence`、`reobserve`。
   - `require_calibrated_support`が真で`calibrated_support`が偽: `uncalibrated`、`reobserve`。
   - それ以外: `accepted`、`accept`。
10. 項目の`conflict`は、複数の値を観測した事実を表します。状態の`conflict`は、点差が小さいため再観測する状態です。両者は違うことがあります。
11. `value`と`score`は、`no_evidence`以外では1位を入れます。`accepted`以外の値は、採用してはいけない参考値です。
12. `dangerous`は、staleや強さ0を含む全入力のどれかが危険なら真です。点数や多数決は影響しません。

結果は入力の順番に依存しません。`failures`は、手法のキーと理由で並べ替えて返します。

点数は確率ではありません。グループが独立かどうかは検証していないためです。

## テスト

| 受入条件 | 試験 |
|---|---|
| 完全相関の0.6×2件は増えない | 同じ`correlation_id`の2件で点数が0.6。現行の式の0.84と対比します |
| 独立した2グループの一致は強まる | 点数が0.84、`group_count`が2 |
| 問いの種類で重みが変わる | 同じ3手法で、数値は数値OCR、iconはtemplate、sceneはVLMの値が勝ちます |
| 衝突を残す | 接戦は`conflict`と`reobserve`。大差は`accepted`でも`conflict`が真 |
| 欠落を残す | `failures`の4理由と`no_evidence`の`fallback` |
| 信頼度不明、scoreなし | 強さ0。残りが無ければ`fallback` |
| グループ内の同点 | `group_tie`で投票しません |
| stale | 点数に入らず、理由`stale`で残ります |
| 一貫性の低いFrame | `temporal_consistency`で強さが下がります |
| 境界と2つの衝突 | 閾値と点差が等しい場合は`accepted`。`conflict`が真で状態が`low_evidence`の例 |
| 校正の要求 | `uncalibrated`、全件校正済みなら`accepted` |
| Safety | 強い多数が安全でも、弱い1件が危険なら`dangerous`が真 |
| 入力順 | 順番を変えても同じ結果 |
| 不正な入力 | 混在するtaskやscene、重複ID、上限超過、型違反、非有限値 |
| 上限の負荷 | 256件が動くことを試験し、時間とメモリは検証記録に残します |

処理時間とメモリの結果は[検証記録](../verification/issue-554-fusion-cost.md)にあります。

時間の厳しい上限は、単体テストに入れません。負荷の高いCIで不安定になるためです。

## 完了条件

- 上の試験がすべて通ります。
- 256件の処理時間（p50、p95）とメモリの検証記録があります。
- 整形、生成文書の確認が通ります。

## 代替案と不採用理由

- 重み付き平均: 一致しても強まらず、弱い手法の追加で点数が下がります。
- 同じグループの点数の平均: 弱い派生結果を足すと下がります。最大値にします。
- 現行のOCR/UIの式を今回置き換える: フォールバックの閾値が変わります。配線は#555で扱います。
- 校正済みなら確率と名乗る: グループの独立性が未検証のため、結合後は確率になりません。

## 賢者ミスクへの寄与

賢者ミスクが、同じ画面の似た結果を何度も数えて自信を持ちすぎないようにします。分からない時は、もう一度見るか別の方法へ移れます。

## 範囲外・残件

- 現行の`ocr_provider`と`ui_recognition`の結合は変えません。#555で配線するまで、実行経路は0.84のままです。
- 判断の文脈と記録への配線は#555です。この計算はまだ実行経路から呼ばれません。
- 網羅率を使うフォールバックは#499と#500、外部検証器は#43、複数Frame統合は#405、一致度は#404です。
- 時間の一貫性の算出は呼出し側の担当です。今回は値を受け取るだけです。
- 閾値の測定と校正は#187の後です。
