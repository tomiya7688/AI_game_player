# Issue #684 局所要素の対応付けとBefore/After差分を固定規則で返す

- Spec-Status: READY
- Depends-On: #683（PR #1089 でマージ済み。`change_snapshot.py` の型を読むだけで、変更しない）
- Decision-Gaps: none（本文に無い点は「未決事項と判断」に記録した）
- Parent: #644 / #680
- 最終確認日: 2026-12-24

## 要約

- 目的: 操作の前後の `ChangeSnapshot` を固定規則で比べ、どの要素が、どう変わったかを不変の値で返す。
- 状態: 実装済み。純粋な比較層だけを作り、認識器・OCR・学習・OS入力・Live配線へは接続しない。
- 関連:
  - #683: 入力の型。
  - #645: 本層の型の利用側。
  - #549: 同一性の判定。`candidate_identity.iou` と `valid_bbox` を共用する。
  - ソース: `src/ai_game_player/localized_change.py`、`tests/test_localized_change.py`。

## 賢者ミスクへの寄与

賢者ミスクが操作の後に「画面のどこが変わったか」を、見えた事実だけで言えるようにします。見えていない範囲を「消えた」と言わず、同じ名前の部品が並んで区別できない時は勝手に片方を選びません。分からないことを分からないと残すことで、思い込みで次の手を打つことを防ぎます。

## 背景と目的

画面全体の類似度や状態の差だけでは、どの部品が動いたかを説明できません。部品を ID で対応付けると、認識のたびに ID が変わる場合や、別の部品に同じ ID が付く場合に誤ります。そのため、位置と文字の証拠だけで対応付け、判断できない時は `UNKNOWN` か `UNOBSERVABLE` を返します。

代替案は、ID 一致を優先する方式と、割当の総和を最適化する方式です。前者は上の誤りを起こします。後者は競合を勝者として隠すため、採用しません。

## 入出力

`compare(before: ChangeSnapshot, after: ChangeSnapshot) -> LocalizedChangeBatch`

- `LocalizedChange`（frozen）は差分1件です。項目は次のとおりで、無い側の項目は `None` です。
  - `kind`、`semantic_key`、`evidence_refs`、`confidence`、`reason`。
  - `before_ref`、`after_ref`、`before_bbox`、`after_bbox`。
  - `before_value`、`after_value`、`text_before`、`text_after`。
- `ChangeKind`: `MOVED`、`TEXT_CHANGED`、`VALUE_CHANGED`、`APPEARED`、`DISAPPEARED`、`SCENE_CHANGED`、`UNOBSERVABLE`、`UNKNOWN`。
- `LocalizedChangeBatch`（frozen）は比較1回の結果です。
  - `before_observation_ref`、`after_observation_ref`、`changes`（tuple）。
  - `status`（`COMPLETE`／`PARTIAL`／`UNKNOWN`）、`reasons`（tuple）。
- 引数が `ChangeSnapshot` でなければ `ValueError`。

空の `changes` は、`status` が `COMPLETE` の時だけ「変化なし」と読めます。それ以外は「操作が無効だった」という根拠になりません。成功・失敗・因果は出力しません。

## 処理の流れ

```mermaid
flowchart TD
    A[比較の前提を検査] -->|不成立| U[Batch UNKNOWN、changes空]
    A -->|成立| S{sceneが両側既知で異なる}
    S -->|はい| SC[SCENE_CHANGEDを1件]
    S -->|いいえ| C[候補pairを作る]
    C --> G[競合成分をUNKNOWNにする]
    G --> M[残りをgreedyで一対一対応]
    M --> D[対応した組の差分と未対応の判定]
```

### 1. 比較の前提

次のいずれかなら、`changes` を空にして `UNKNOWN` と理由を返します。

| 条件 | reason |
| --- | --- |
| session、target、source_id、source_generation、action_generation、clock_id、coordinate_space、寸法が異なる | `ref_mismatch:<項目名>` |
| どちらかの `timing_status` が `VERIFIED` でない | `time_unverified` |
| after の `captured_ns` が before 以下 | `time_not_advanced` |
| after の `frame_sequence` が before 以下 | `frame_order_invalid` |
| `frame_id` が同一 | `frame_not_advanced` |
| どちらかの Snapshot に `signature_mismatch`、`coordinate_space_unknown`、`dimension_mismatch` がある | `before_untrusted`／`after_untrusted` |

### 2. scene

両側の `scene_id` が既知で異なる時は `SCENE_CHANGED` を1件だけ返し、要素を対応付けません。どちらかが不明な時は、scene の変化を作らず `PARTIAL`（`scene_unknown`）にして対応付けを続けます。

### 3. 候補

同じ `kind` かつ同じ `element_type` の組だけを調べます。次のどちらかで候補になります。

- IoU が 0.5 以上。
- 正規化した文字（casefold と空白の連結）が空でなく一致し、中心距離が両 bbox の幅と高さの最小値の 1/4 以下。

ID は使いません。

### 4. 競合と一対一対応

候補を辺とするグラフの連結成分ごとに判定します。各要素の1位の候補は、IoU の降順、中心距離の昇順で決めます。成分内のどれかの要素で、1位と別の候補の IoU の差が 0.05 以下かつ中心距離の差が 1px 以下の時は、成分の全要素を `UNKNOWN`（`ambiguous_association`）にします。それ以外は、IoU の降順、中心距離の昇順、要素の正準キーの順で greedy に対応させます。閾値は初期の工程値で、認識精度の保証ではありません。

### 5. 対応した組の差分

| 条件 | kind |
| --- | --- |
| bbox が異なる | `MOVED` |
| 両側に文字があり、正規化した文字が異なる | `TEXT_CHANGED` |
| 片側だけ文字がある | `UNOBSERVABLE`（`text_unobserved`） |
| 数値と `semantic_key` が両側で一致する（両方 `None` を含む） | 出さない |
| 同じ `semantic_key` で両側に数値があり、値が異なる | `VALUE_CHANGED` |
| 数値が片側だけ、または値か `semantic_key` が異なり意味が揃わない | `UNOBSERVABLE`（`value_unobserved`） |

1組から複数の change を出せます。`confidence` は元の2要素の小さい方です。

### 6. 未対応の要素

`DISAPPEARED` は、次の全てを満たす時だけ出します。

- 両 Snapshot が `COMPLETE` で、上限超過が無い。
- after 側の `COMPLETE` な `CoverageRecord` 1件が、消えた要素の bbox を完全に含む。

`APPEARED` は before 側で同じ判定をします。それ以外は `UNOBSERVABLE`（`absence_unproven`）です。複数の範囲を合わせた判定はしません。

### 7. 上限

| 項目 | 上限 | 超過時 |
| --- | --- | --- |
| 要素（片側） | 128 | 正準キー順の先頭128件だけを比べる |
| pair | 16384 | 要素の上限で常に守られる |
| changes | 128 | 先頭128件だけを返す |

超過した時は `PARTIAL`（`capacity`）にし、`APPEARED` と `DISAPPEARED` を出さず `UNOBSERVABLE` にします。切り捨てた要素が競合相手だった場合、対応が一意に見えることがあるため、`PARTIAL` の結果を確定の証拠にしないでください。

### 8. status

| status | 条件 |
| --- | --- |
| `UNKNOWN` | 前提の不成立、またはどちらかの Snapshot が `UNKNOWN`（`before_unknown`／`after_unknown`） |
| `PARTIAL` | 上記以外で、Snapshot が `PARTIAL`（`before_partial`／`after_partial`）、`scene_unknown`、`capacity`、`state_scalars_not_compared`、`UNKNOWN`／`UNOBSERVABLE` の change のいずれか |
| `COMPLETE` | 上記のどれも無い |

coverage が不明な Snapshot は `UNKNOWN` なので、Batch も `UNKNOWN` です。要素の change は参考として残します。

出力の並びと切り詰めは、bbox、element_type、kind、文字などの正準キーで決め、入力の順序に依存しません。

## テスト

`tests/test_localized_change.py`。実時間に依存しません。

| 受入条件 | 確かめ方 |
| --- | --- |
| 移動 | bbox (0,0,20,20) から (2,0,20,20) で `MOVED` |
| 数値 | 同じ bbox で score 100 から 110 で `VALUE_CHANGED` |
| 文字 | Start から Pause で `TEXT_CHANGED` |
| 競合 | 同名ボタン2つが同点で `UNKNOWN` |
| ID 単独の禁止 | 同じ ID で (0,0,10,10) から (80,80,10,10) は対応なし |
| 消失 | coverage が `UNKNOWN` なら `UNOBSERVABLE`、`COMPLETE` なら `DISAPPEARED` |
| 前提 | 時計、世代などの不一致、時刻の逆行、同じ frame で `UNKNOWN` |
| 上限 | 128件は `COMPLETE`、129件は `PARTIAL`（`capacity`） |
| 安定性 | 入力順を入れ替えても結果が同じ |
| 境界値 | IoU 0.5、距離の閾値ちょうど |
| 無効操作の誤認防止 | coverage 不明の同一画面は、changes が空でも `COMPLETE` にならない |

## 計測

2026-12-24 に開発機（Windows 10、CPython、1プロセス）で測りました。100回反復、片側128件、pair 比較は16384回です。時間は試験の合否に使いません。

| 条件 | p50 | p95 | ピーク（tracemalloc） | 結果 |
| --- | --- | --- | --- | --- |
| 格子状の128件が2px移動 | 121ms | 178ms | 0.06MB | 128件の `MOVED`、`COMPLETE` |
| 同一位置の128件（全て競合） | 181ms | 245ms | 8.5MB | changes は128件で打切り、`PARTIAL` |

手書き fixture では、対応してはいけない組を対応させた件数（false association）は0件でした。対応すべき組の未対応も0件でした。実画面での値は未測定です。

## 制約と残件

- 認識精度と閾値の妥当性は、手書きの fixture では保証できません。
- 要素に紐づかない状態の数値（`features["state"]`）は比べません。値が異なる時は `state_scalars_not_compared` を残します。状態の差は既存の `outcome_detectors.py` が扱います。
- パイプラインへの接続と、#645 での利用は別の作業です。

## 未決事項と判断

| 本文に無い点 | 判断と理由 |
| --- | --- |
| 時刻が検証できない | `UNKNOWN`（`time_unverified`）。前後の順序を確かめられないため |
| `frame_sequence` の逆行 | `UNKNOWN`。検証済みの順序と矛盾するため |
| 片側だけ文字や数値が無い | `UNOBSERVABLE`。読み取り漏れを変化と断定しないため |
| 文字差分の比較 | 候補と同じ正規化で比べる。大文字小文字と空白の揺れを変化にしないため |
| 競合の判定単位 | 連結成分。一部だけ確定させると残りの割当が ID や順序で決まるため |
| 不在の証明 | 要素が無い側の coverage で判定する |
