# Issue #686 期待と実結果の比較を6状態の決定表で返す

- Spec-Status: READY（依存の #685 は PR #1098、#645 は PR #1109 でマージ済み）
- Depends-On: #685、#645（型を読むだけで、変更しない）
- Decision-Gaps: none（本文に無い点は「未決事項と判断」に記録した）
- Parent: #646 / #680
- 最終確認日: 2026-12-24

## 要約

- 目的: 操作前に固定した予測と、操作後の意味付き差分を、分岐の相関を壊さずに比べる。
- 状態: 実装済み（純粋な比較の層）。予測の生成、実入力、因果の判定、Runtime へは接続しない。
- 関連:
  - ソース: `src/ai_game_player/effect_comparator.py`
  - 試験: `tests/test_effect_comparator.py`
  - 入力の型: [#685](issue-685-expected-effect.md)、[#645](issue-645-semantic-change.md)、[#683](issue-683-outcome-snapshot.md)

## 賢者ミスクへの寄与

賢者ミスクが「思ったとおりになったか」を、操作の前に言ったことだけで答えられるようにします。見えなかった事は「見えなかった」、外れた事は「外れた」と分けて返します。別の分岐の都合のよい部分を寄せ集めて「当たった」とは言いません。予想外の変化は、当たった時にも残します。

## 入出力

```text
compare(expected: ExpectedEffectSnapshot, actual: SemanticChangeBatch, *,
        after: ChangeSnapshot, receipt: ExecutionReceipt,
        now_ns: int) -> EffectComparisonBatch
```

`now_ns` は観測と同じ時計の時刻です。引数の型の違い、bool、負の時刻、差分内の NaN と無限大は `ValueError` です。

| 型 | 項目 |
| --- | --- |
| `PredicateResult` | `id`、`truth`（`TRUE`／`FALSE`／`UNKNOWN`）、`status`、`expected`（述語）、`actual`（前後の値の組か `None`）、`evidence_refs`、`reason` |
| `BranchResult` | `branch_id`、`truth`、`matched_ids`、`contradicted_ids`、`unobserved_ids`、`ambiguous_ids` |
| `EffectComparisonBatch` | `status`、`items`、`branches`、`matched_branch_ids`、`unexpected_changes`、`expected_digest`、`before_ref`、`after_ref`、`reasons` |

`status` は `MATCH`、`PARTIAL`、`CONTRADICTED`、`UNRELATED_CHANGE`、`UNOBSERVABLE`、`UNKNOWN` の6つです。`UNKNOWN` は `FALSE` に変換しません。

述語の `status` は、`TRUE` が `MATCH`、`FALSE` が `CONTRADICTED` です。`UNKNOWN` は理由が `ambiguous` なら `UNKNOWN`、それ以外は `UNOBSERVABLE` です。手順1で止めた時は全て `UNKNOWN` です。

## 処理の流れ

```mermaid
flowchart TD
    A[compare] --> V{型と数値}
    V -- 不正 --> X[ValueError]
    V --> G{手順1の照合}
    G -- 不成立 --> U[UNKNOWN: 値を比べない]
    G --> P[述語ごとに対象を選び判定]
    P --> B[分岐内AND]
    B --> S[決定表で全体の状態]
```

### 手順1: 照合

次の1件でも不成立なら、全体を `UNKNOWN` にして値を比べません。理由は全て `reasons` に残します。

| 照合 | reason |
| --- | --- |
| `execution_status == "executed"` かつ `input_dispatch_started is True` | `receipt_not_executed` |
| `snapshot_id`、`action_id` が予測と一致 | `receipt_mismatch:<項目>` |
| `receipt.action_generation == expected.before.action_generation` | `receipt_mismatch:action_generation` |
| `screen_id`、`state_signature` が `expected.before` と一致 | `receipt_mismatch:<項目>` |
| `actual.before_observation_ref == expected.before` | `ref_mismatch:before` |
| `actual.after_observation_ref == after.ref` | `ref_mismatch:after` |
| 前後の session、target、source、source世代、run世代、時計、座標系、寸法が一致 | `ref_mismatch:<項目>` |
| 前後の時刻が `VERIFIED` | `time_unverified` |
| 後の `captured_ns` と `frame_sequence` が前より大きく、`frame_id` が異なる | `time_not_advanced`、`frame_order_invalid`、`frame_not_advanced` |
| 後の `captured_ns` が予測の `created_ns` 以上 | `after_captured_before_freeze` |
| 予測が `SPECIFIED` | `expected_unknown` |
| `now_ns < deadline_ns`（期限ちょうどは不成立） | `deadline_passed` |

`ObservationRef.action_generation` と `ExecutionReceipt.action_generation` は、どちらも既存の Stop/Rearm 世代です（#683、#687 の本文）。操作ごとの番号ではありません。実行前の固定と、実行後の物理 Frame の時間証明は #687 が host 側で確認します。

### 手順2: 対象の選び方

`element_ref` と `semantic_key` の両方があれば AND です。候補は `deltas` と `observed_fields` の全件から集め、最初の1件を選びません。

- `semantic_key`: #645 が返す別名解決後の正規キーと完全一致。キーを失った矛盾の差分は `alternatives` に一致すれば候補。
- `observed_fields` の `element_ref`: `before_ref` が一致。`after_ref` だけが一致し `before_ref` が違う場合は `ambiguous`。
- `deltas` の `element_ref`: `after_bbox` と完全一致する `after.elements` がちょうど1件で、その ref が一致。同じ bbox が複数あれば `ambiguous`。位置の近さでは対応付けない。
- 候補が2件以上: `ambiguous`。
- `element_ref` が一致する要素の意味キーが述語と違う: 矛盾した根拠として `ambiguous`。
- `element_ref` が無い述語で、`after.elements` に同じ `semantic_key` が2件以上: `ambiguous`。
- 候補が0件: `unobservable`。差分が無い事は、不変や消失の証拠にしない。

次の時は、対象を選ばず全述語を `UNKNOWN` にします。対象を選んでいないので、この場合は `UNRELATED_CHANGE` にしません。

| 条件 | reason |
| --- | --- |
| `actual.status` か `after.status` が `UNKNOWN`（coverage 無し、遮蔽を含む） | `unobservable` |
| 後の観測が要素を捨てた（`element_invalid`、`elements_invalid`、`text_too_long`、`ref_collision`） | `unobservable` |
| 差分に `capacity` の要求がある、`after.reasons` に `capacity` がある、`deltas`、`observed_fields`、その合計、`after.elements` のいずれかが128超 | `capacity` |

### 手順3: 述語の判定

保留された差分は値を読みません。

| 差分の reason | 述語の結果 |
| --- | --- |
| `ambiguous_association`、`key_conflict`、`unit_conflict` | `UNKNOWN`（`ambiguous`） |
| `input_unknown`、`profile_missing`、`element_missing`、`key_too_long`、`observation_unresolved`、`numeric_unparsed`、`numeric_overflow`、`numeric_precision`、未知の reason | `UNKNOWN`（`unobservable`） |

残りの差分と `observed_fields` は次の表で判定します。片側だけの差分は、`before_bbox` が無ければ出現、`after_bbox` が無ければ消失です。#645 の `role_unknown` は、#684 が coverage で証明した出現か消失だけに付くので、根拠にします。

| 操作 | `TRUE` | `FALSE` | それ以外 |
| --- | --- | --- | --- |
| APPEAR | 出現の差分 | 消失、前後にある差分、変化の無い要素 | |
| DISAPPEAR | 消失の差分 | 出現、前後にある差分、変化の無い要素 | |
| EQUALS（数値） | 後の値との絶対差が許容差以下 | 超える | 数値が無ければ `unobservable` |
| EQUALS（文字） | 後の文字が完全一致 | 違う | 文字が無ければ `unobservable` |
| INCREASE／DECREASE | 差の符号が厳密に一致し、絶対差が閉区間内 | 0、逆向き、区間外 | 数値の差が無ければ `unobservable` |
| UNCHANGED | 変化の無い数値、または数値の差が許容差以下 | 数値の差が許容差超、文字の差分 | 文字だけの変化の無い要素、値も文字も無い、移動だけは `unobservable` |

`EQUALS`、`INCREASE`、`DECREASE`、`UNCHANGED` は、出現と消失の差分では `unobservable` です。述語に `unit` がある時、差分の単位が違えば `ambiguous`、単位が分からなければ（`observed_fields` を含む）`unobservable` です。

数値は有理数で比べ、`int` と `float` の混在を丸めません。差は `delta` ではなく前後の値から求めます。`delta` と `observed_fields` の `value` に文字があれば `ValueError` です。

上流は大文字小文字と空白の違いを同じ組にするため、変化の無い要素の文字は前の値が分かりません。`actual` の前の値は `None` にします。

差分にも `observed_fields` にも現れない矛盾した組（`change_refs` の無い `key_conflict`、`unit_conflict`、`key_too_long`）がある時は、`element_ref` の無い述語を `ambiguous` にします（候補がある場合）。`change_refs` の無い要求がある時は `UNRELATED_CHANGE` にしません。

`TRANSITION` は観測参照の `scene_id` を使います。両方既知で異なれば `TRUE`、同じなら `FALSE`、片方でも不明なら `unobservable` です。`element_ref` を併記した場合は `unobservable` です。

### 手順4: 分岐と全体の決定表

分岐内は AND です。1つでも `FALSE` なら `FALSE`、全て `TRUE` なら `TRUE`、それ以外は `UNKNOWN` です。別の分岐の `TRUE` は合成しません。

上から順に、最初に当てはまる行を使います。

| 順 | 条件 | status |
| --- | --- | --- |
| 1 | 手順1が不成立 | `UNKNOWN` |
| 2 | `TRUE` の分岐がある | `MATCH` |
| 3 | 全分岐が `FALSE` | `CONTRADICTED` |
| 4 | `FALSE` でない分岐に `TRUE` の述語がある | `PARTIAL` |
| 5 | `FALSE` でない分岐に `ambiguous` の述語がある | `UNKNOWN` |
| 6 | どの述語にも候補が無く、無関係の変化がある | `UNRELATED_CHANGE` |
| 7 | その他 | `UNOBSERVABLE` |

「候補が無い」には、値も文字も読めない変化の無い要素だけの場合を含みます。

「無関係の変化」は、想定外の差分の中に確定した変化（差が0でない数値、文字、出現、消失、場面）が1件以上あり、保留された差分が1件も無い場合です。保留があれば関係を否定できないので、行7にします。`element_ref` の述語で、後の要素へ結び付かない差分（消失など）がある場合も行7です。

`matched_branch_ids` は `TRUE` の分岐の全件です。

### 想定外の変化

`unexpected_changes` は `change_refs` の順に並べます。

- `TRUE` の分岐がある時: その分岐の述語の候補でない差分。
- 無い時: どの述語の候補でもない差分。

`MATCH` は、許容した予測の分岐が1つ一致した事だけを表します。画面全体の予測、因果、進行の成功は保証しません。

#684 の `compare` は、観測の打ち切り（`capacity`）を理由へ引き継ぎます。前の観測だけが打ち切られた場合も、本層が保留できるようにするためです。

## 上限

述語16件、分岐8件、分岐の参照は延べ128件（#685 の型が保証）。差分の候補は128件です。比較は最大 16×128=2048 回です。

## テストと受入条件

`tests/test_effect_comparator.py`。実時間に依存しません。期待値は手で書きます。

| 受入条件 | 期待 |
| --- | --- |
| A=(x2,y0)、B=(x0,y2)、実際=(x2,y2) | 両分岐 `FALSE`、`CONTRADICTED` |
| 実際=(x2,y0) | `MATCH`（A） |
| 実際=(x2、y 未観測) | `PARTIAL` |
| x、y 不明で timer だけ変化 | `UNRELATED_CHANGE`、各述語は `UNOBSERVABLE` |
| score 100→110、期待 +10 | `MATCH` |
| HP 60→45、増加を期待 | 述語 `FALSE` |
| UNCHANGED、差分なし、coverage なし | `UNOBSERVABLE` |
| 期限ちょうど、古い世代、dry-run、不明 dispatch | `UNKNOWN` |
| 述語と分岐と差分の順序を入れ替える | 同じ結果 |
| score は一致し HP が低下 | `MATCH`、HP の差分を保持 |
| 対象の重複、単位の矛盾、保留の差分 | `UNKNOWN` の述語 |
| 不正な型、NaN | `ValueError` |

回帰は `test_expected_effect.py`、`test_semantic_change.py`、`test_change_snapshot.py`、`test_localized_change.py` です。

## 計測

2026-12-24 に開発機（Windows 10、CPython、1プロセス）で確かめました。時間は試験の合否に使いません。

| 項目 | 値 |
| --- | --- |
| 相関分岐の総当たり（x,y が 0〜2 の9件） | `MATCH` 2件、`CONTRADICTED` 7件。偽 `MATCH` 0件 |
| `compare` の時間（差分128件、述語16件、分岐8件、100回） | p50 0.98ms、p95 1.63ms |
| ピーク（tracemalloc、1回） | 0.011MB |

手書き fixture の結果であり、実画面の UNKNOWN 率や精度は示しません。

## 制約と残件

- `SemanticDelta` は要素の ref を持ちません。`element_ref` は `after` の同じ ref を使うため、認識器が frame をまたいで ref を保つ事が前提です。ref を振り直す認識器では `unobservable` が増え、別の要素へ同じ ref を付け直す場合は誤った対応を検出できない事があります。
- `element_ref` だけを指定した DISAPPEAR は、差分から対応を取れないため `unobservable` です。解消には #645 の差分へ前後の ref を足す必要があります。
- #645 の文字の差分は、文字の `value` を持たない要素の数値を区別しません。数値の述語は `unobservable` です。
- 実画面の UNKNOWN 率、混同行列、性能は未測定です（#691）。
- #647（因果）以外で `VerifiedActionEffect` は作りません。#687 の bind と Runtime への接続は別の作業です。

## 未決事項と判断

| 本文に無い点、食い違い | 判断と理由 |
| --- | --- |
| `actual` に要素の ref が無い | 署名を変えず、`after` の bbox の完全一致と `observed_fields` の `before_ref` だけで対応付ける。推測は偽の一致を生むため |
| `receipt` に source、時計が無い | 観測参照どうしで照合し、receipt は操作、世代、画面、署名を照合する |
| 予測の固定より前に撮った After | `UNKNOWN`。本文の「matched しない古い画面」を落とす安全側の追加 |
| 「関連source曖昧」の範囲 | `FALSE` でない分岐の述語に限る |
| 「期待対象の観測がゼロ」 | 全述語に候補が無い事（値も文字も読めない要素は候補に数えない）。保留の差分があれば `UNRELATED_CHANGE` にしない |
| 出現した要素の値 | #645 が値を持たせないので、値の述語は `unobservable` |
| Spec-Status | 依存がマージ済みのため、本文の BLOCKED は解消と判断した |
