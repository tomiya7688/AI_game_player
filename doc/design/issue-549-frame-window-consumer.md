Spec-Status: 実装済み・未接続（Issue本文の値はBLOCKED。前提の#548はマージ済み。PR #1141のAPIを照合した）
Decision-Gaps: 7件（G1〜G7。下の「未決事項」）。既定値は本書が根拠つきで決めており、実装を止めるものは0件。G1とG2は上流担当者の確認を推奨する。
Parent: #405
Last-Checked: 2026-12-27
Depends-On: #548（FrameWindow。マージ済み）、#407（相関）。#402は入力に使わない。

# Issue #549 複数認識EvidenceのElement対応付けと頑健な統合

## 要約

- 目的: #548 が集めた直近のFrame（最大5枚）に出た同じUI要素を対応付け、位置と存在を頑健に統合する純粋計算部品を作ります。
- 状態: 純粋計算部品を実装しました。実行経路には未接続です（#550）。
- 最終確認日: 2026-12-27
- 関連: #405（親。手法の正本）、#548（入力のFrameWindow）、#550（Live接続。本Issueの後）、#407・#554（相関の考え方）

## 目的と範囲

同じ画面を複数Frameで見て、1枚だけの誤検出、一時的な重なり、文字の欠落を減らします。全要素を平均しません。Sceneやtargetが違うFrameは混ぜません。

本Issueの範囲は次の3点です。

1. 複数Frameの要素を同じ要素として結ぶ（対応付け）。
2. 結んだ要素の存在と位置を、選んだ方式で統合する（Fusion）。
3. 根拠（使ったFrame、元の要素、外れ値、対応付けの失敗）を結果に残す。

範囲外は「範囲外・残件」にまとめます。

## 現状調査

調査は2026-12-25に行い、2026-12-27に `origin/main`（0dfd0f5）と照合しました。下の参照先の型は変わっていません。

| 対象 | 場所 | 内容 |
| --- | --- | --- |
| FrameWindow | `src/ai_game_player/frame_window.py:68` | `packets`、`source_generation`、`source_id`、`scene_id`、`action_generation`、`age_ms`、`dropped`、`status`（WINDOW/SINGLE/UNAVAILABLE）、`drop_reasons`。画素はコピーせず参照です。 |
| FrameWindowCollector | `frame_window.py:84`、`collect` は `:108` | 世代・境界・期限・寸法の不一致を捨て、最大5枚を古い順に返します。#548 の試験は36件通過（`tests/test_frame_window.py` と `tests/test_shared_frame_producer.py`、2026-12-25）。 |
| FramePacket | `src/ai_game_player/frame_stream.py:37` | `frame_id`（単調増加）、`source_generation`、`frame`（ScreenFrame）。 |
| ScreenFrame | `src/ai_game_player/screen_capture.py:45` | `width`、`height`、`bgra`、`captured_at`（monotonic秒）、`frame_id`、`capture_geometry`。 |
| DetectedElement | `src/ai_game_player/models.py:32` | `element_id`、`element_type`、`bbox`（x, y, 幅, 高さ）、`source`、`confidence`（0〜1）、`text`、`kind`、`dangerous`。正規化bboxや`track_id`、相関IDはありません。 |
| TrackState | `src/ai_game_player/temporal_target_tracker.py:107` | `track_id`（int）を持ちます。ただし要素の一覧には付いていません。 |
| 既存の融合 | `src/ai_game_player/evidence_fusion.py:121`、`:172`、`:197`、`:401` | `FusionInput`、`FusionPolicy`（`version`、`accept_threshold` など）、`Contribution.correlation_id`、`fuse_evidence`。値の文字列を融合する仕組みで、要素の位置は扱いません。`FusionPolicy` という名前が既にあります。 |
| 交差判定 | `src/ai_game_player/candidate_identity.py:154` | `iou(left, right)`。公開関数で、再利用します。 |
| 文字正規化 | `src/ai_game_player/fusion_context.py:184` | `_normalize_text`（非公開）。同じ1行の処理を本モジュールに書きます。非公開関数は import しません。 |
| 重複実装 | `src/ai_game_player/ui_recognition.py:159`、`:457` | `_iou` が2箇所にあります。今回は使いません。 |

実装前は `temporal_element_fusion.py`、その試験、fixtureはありませんでした。

## 成果物

- `src/ai_game_player/temporal_element_fusion.py`（新規）: `FusedElement`、`FusionPolicy`、`FusionReport`、`TemporalElementFusion.fuse`。
- `tests/test_temporal_element_fusion.py`（新規）、`tests/fixtures/temporal_fusion.json`（新規）。
- 本書の状態欄（実装後に「実装済み・未接続」へ更新）。

変更しないもの: `frame_window.py`、`evidence_fusion.py`、`DetectedElement`、Live経路、Action・Safetyの判定です。

## 入出力

```text
TemporalElementFusion.fuse(
    frame_window: FrameWindow,
    elements_by_frame: Mapping[int, tuple[DetectedElement, ...]],  # キーは FramePacket.frame_id
    policy: FusionPolicy,
) -> FusionReport
```

### FusionPolicy（frozen）

| フィールド | 型と既定値 | 意味 |
| --- | --- | --- |
| `policy_id` | str（識別子） | 結果に残す版。 |
| `mode` | enum `FusionMode` | 下の5方式のいずれか。 |
| `iou_threshold` | float = 0.5 | 対応付けのIoU下限。 |
| `center_distance_ratio` | float = 0.25 | 中心距離の上限（要素の短辺に対する比）。 |
| `outlier_z` | float = 3.5 | 修正Z値（MAD）の除外閾値。 |

値の範囲は `__post_init__` で検査し、外れは `ValueError` にします。

### 5方式（FusionMode）

| 方式 | 存在の判定 | 位置（bbox） | confidence |
| --- | --- | --- | --- |
| `MAJORITY_PRESENCE` | 支持Frame数が `floor(n/2)+1` 以上 | 中央値 | 支持割合 × 相関群ごとの最大値の平均 |
| `TOP_CONFIDENCE_2` | 多数決と同じ | confidence上位2要素の平均 | 相関群ごとの最大値の上位2件の平均 |
| `BEST_OF_BURST` | 多数決と同じ | その1件のbbox | その1件のconfidence |
| `MEDIAN_GEOMETRY` | 多数決と同じ | 中央値（全件） | 多数決と同じ |
| `TRIMMED_MEAN_GEOMETRY` | 多数決と同じ | 各座標の最小・最大を1件ずつ除いた平均（N<3は平均） | 多数決と同じ |

`n` は使ったFrameの枚数です。n=3なら2枚以上、n=2なら2枚、n=5なら3枚が必要です。存在は支持した異なるFrameの数で数え、相関群では数えません。相関群はconfidenceの集約にだけ使います。同じconfidenceでは新しいFrameを先にします。

### FusedElement（frozen）

| フィールド | 型 | 内容 |
| --- | --- | --- |
| `element_ref` | str | 決定的なID。最新の支持Frameの `"{frame_id}:{element_id}"`。同じFrame内で `element_id` が重複した場合は、2件目以降に `#1` などを付けます。 |
| `type` | str | `element_type`。 |
| `kind` | str | `kind`。 |
| `normalized_bbox` | tuple[float, float, float, float] | 基準Frameの幅・高さで割った値（0〜1）。 |
| `bbox` | tuple[int, int, int, int] | 基準Frameのピクセル座標。四捨五入（0.5は切り上げ）し、Frame内に収めます。 |
| `source_frame_ids` | tuple[int, ...] | 支持したframe_id。古い順。 |
| `evidence_ref` | tuple[str, ...] | 元要素の `"{frame_id}:{element_id}"`。 |
| `correlation_group` | str | 代表メンバーの `source`。 |
| `confidence` | float（0〜1） | 方式ごとの式で求める。掛け算はしない。 |
| `uncertainty` | float（0〜1） | `1 - confidence`。 |
| `status` | enum | `FUSED`、`LOW_CONFIDENCE`（支持不足。捨てない）、`UNKNOWN`（対応付けの衝突、外れ値の判定不能）。 |
| `dangerous` | bool | 含む全元要素の `dangerous` の OR。落とさない。 |

### FusionReport（frozen）

| フィールド | 内容 |
| --- | --- |
| `status` | `OK`、`UNAVAILABLE`（Windowが使えない）、`OVERFLOW`（上限超過）。 |
| `policy_id` | 使った方針。 |
| `used_frames` | 使ったframe_id（古い順）。 |
| `dropped_frames` | `(frame_id, reason)` の組。理由は `source_generation`、`geometry_mismatch`、`no_elements`。 |
| `dropped_elements` | `(element_ref, "bad_geometry")` の組。 |
| `match_errors` | 対応付けが曖昧で結べなかった件数。 |
| `outliers` | 外れ値として除いた `(element_ref, 外れた軸)` の列。軸は `center_x`、`center_y`、`width`、`height`。 |
| `elements` | `FusedElement` の列。`confidence` 降順、同点は `element_ref` 昇順。 |

### 上限と失敗時の扱い

- 1枚あたりの要素は最大128件、Windowは最大5枚です（#548 の上限に合わせます）。
- 対応付けの比較は最大81,920回（5×128×128）です。結べない要素は新しい代表になるため、全要素が不一致だと比較は163,840回になります。実際の回数を数え、超えたら `OVERFLOW` にします。
- 上限を超えた場合、`OVERFLOW` で `elements=()` を返します。単一Frameの経路へ戻すのは呼び出し元（#550）の役目です。
- `FrameWindow.status` が `UNAVAILABLE` なら、`UNAVAILABLE` で空の結果を返します。
- `SINGLE` なら、1枚の要素を `FUSED` または `UNKNOWN` に変換して返します。`policy_id` は使った方針のままです。
- `elements_by_frame` にないframe_idは、検出していないFrameとして `no_elements` にし、枚数に数えません。空のtupleは「要素なし」を検出したFrameとして枚数に数えます。Windowにないキーは無視します。
- scene・Action・targetの境界は #548 のWindow収集が切ります。`fuse` がFrame単位で確かめるのは `source_generation`、寸法、ROIだけです。
- 寸法やROIがWindowの最新Frameと違うFrameは `geometry_mismatch` で捨てます。bboxがFrame外、または幅・高さが0以下の要素は `bad_geometry` で捨てます。
- `ValueError`: 方針の型・範囲、`frame_window` や `elements_by_frame` の型が不正な場合。それ以外の不具合（対応付けの衝突、外れ値の判定不能）は例外にせず、`UNKNOWN` または `match_errors` で表します。

## 手順

1. 入力の確認。方針と型を検査します。Windowの状態が `UNAVAILABLE` なら空の結果を返します。
2. Frameごとの確認。新しい順に見て、寸法とROIを最新Frameに揃えます。要素数が128を超えたら `OVERFLOW` で終えます。
3. 対応付け（貪欲な一対一）。
   - 最新Frameの要素から代表（クラスタ）を作ります。以後のFrameは、各要素を既存の代表（クラスタで最も新しい要素）と比べます。
   - 同じ `element_type` と `kind` だけを比べます。
   - 条件は「IoU が 0.5 以上」か、「中心距離が短辺（2要素の小さい方）の 0.25 以下で、正規化した text が同じで空でない」のどちらかです。同じ `element_id` や文言だけでは結びません。
   - 候補を IoU 降順、中心距離昇順で処理し、要素とクラスタは1回のFrameで一度だけ結びます。
   - 同じ順位の候補が、同じ要素か同じクラスタを取り合う場合は結びません。要素は単独の `UNKNOWN` にして `match_errors` に数え、取り合ったクラスタも `UNKNOWN` にします。
4. 外れ値の除外（クラスタごと、3件以上）。中心の横・縦、幅、高さごとに中央値と MAD を求めます。中央値からのずれが許容値を超え、かつ「MAD が0」または「`0.6745 × ずれ ÷ MAD` が 3.5 超」の要素を除きます。許容値は `max(2px, 短辺の中央値 × 0.25)` です。静止したUIではMADが0になりやすいため、中央値距離だけでも判定します。全件が外れる場合は除かず `UNKNOWN` にします。
   - 2件の場合は外れ値を判定できません。許容値以内で一致すれば通常どおり統合し、食い違えば `UNKNOWN` にして最新Frameの矩形を使います。
5. 統合。方式ごとの式で `bbox` と `confidence` を求めます（表の定義どおり）。
6. 相関群。confidenceは同じ `source` の要素の最大値を1つの根拠にします。群のconfidenceを掛け合わせません。
7. 存在判定。支持Frame数が過半数未満なら `LOW_CONFIDENCE` として残します。`UNKNOWN` を優先します。
8. 結果の組み立て。`FusedElement` を作り、`element_ref` と `evidence_ref` を決定的な順に並べます。

## 受入条件と試験

Issueの完了条件5項目と、Issue本文のGoldensを1対1で対応させます。

| 完了条件・Golden | 試験（`tests/test_temporal_element_fusion.py`） | 合否の内容 |
| --- | --- | --- |
| C1 方式をfixtureで再現 | `test_majority_two_of_three`、`test_top_two_confidence`、`test_best_of_burst`、`test_median_geometry_two_disagree_is_unknown`、`test_trimmed_mean`、`test_bbox_outlier_excluded` | `bbox` は期待値の ±1 px。`source_frame_ids`、`uncertainty`、`status`、`outliers` を assert する。 |
| C2 似たUIで誤対応付けしない | `test_duplicate_buttons_not_merged`、`test_crossing_elements_unknown` | 同名のbuttonが2つのとき、2件として残る。交差して追跡できないものは `UNKNOWN`。 |
| C3 相関を独立confidenceにしない | `test_correlated_group_counts_once` | 同じ `source` の3票の結果が、群の最大値と一致する。掛け算で増えない。 |
| C4 negative fixtureと計測 | `test_text_missing_is_not_joined_without_overlap`・`test_text_missing_with_overlap_is_joined`（noise）、`test_scene_action_target_boundary_rejected`・`test_geometry_mismatch_and_missing_frame_dropped`（stale・世代）、`test_zero_and_overflow_unknown`（error・上限）、`test_bad_geometry_dropped`（error）、`test_fuse_never_reads_pixels` | 理由と件数を assert。画素へのアクセスで失敗する番兵を渡し、tracemalloc のピークが閾値以下であることを確認する。 |
| C4 計測 | `python tests/test_temporal_element_fusion.py --measure`（合否に使わない） | 結果は [検証記録](../verification/issue-549-temporal-fusion.md)。 |
| C5 Method Fidelity・接続段階 | 試験なし。本書の「#405との対応」と「範囲外・残件」で確認する | 文書検査（`Check-Docs.ps1`）と完了報告で確認する。 |

Goldensの一覧（fixture `tests/fixtures/temporal_fusion.json`）は次のとおりです。

- 3枚中2枚で一致。
- 1枚だけ文字が欠落し、位置もずれてIoUが下がる（中心距離の条件では結ばない。IoU 0.5以上なら文字が無くても結ぶ）。
- bboxの外れ値を除外。
- top2の選択。
- best singleの選択。
- 同名のbuttonが2つ。
- 要素が交差して追跡できない。
- 同じ相関群の3票。
- Scene・Action・targetの切替（境界の前のFrameを混ぜない）。
- 0件と上限超過。
- 不正な幾何（Frame外、幅0）。

回帰として、`tests/test_frame_window.py` と `tests/test_shared_frame_producer.py` を通します。

## 代替案

| 案 | 採否 | 理由 |
| --- | --- | --- |
| `evidence_fusion.py` に組み込む | 採用しない | こちらは値の文字列の融合が目的で、位置を扱いません。#554 の契約を変えるリスクがあります。 |
| `fusion_context.py` のOCR用関数を再利用する | 採用しない | OCR結果に限られ、UI検出の要素に使えません。非公開関数の import もなくします。 |
| 全組み合わせ（C(5,2)×128²）で比較する | 採用しない | 163,840回で、上限81,920を超えます。貪欲な代表法にします。 |
| 結べない要素は捨てる | 採用しない | Issueが「未観測の真の候補を過度にhard dropしない」と求めています。`LOW_CONFIDENCE` か `UNKNOWN` で残します。 |
| confidenceを掛けて合成する | 採用しない | 同じ出所の根拠を独立票として扱うことになり、#407が禁じています。 |
| 信頼度による重み付き平均 | 今回は採用しない | 残件にします（下記）。 |

## 未決事項（Decision-Gaps）

| ID | 論点 | 既定（本書の決定） | 根拠 |
| --- | --- | --- | --- |
| G1 | 相関鍵の供給元。`DetectedElement` に相関IDがない | `source` を相関鍵にする。上流が写像を持つ場合の拡張は #550 以降 | `source` は要素が持つ唯一の出所情報です。#407 の相関IDは別の入力で、今は接続されていません。 |
| G2 | `track_id` の入力。#402 の `TrackState` は要素の一覧に付いていない | v1 では使わない | `DetectedElement` に項目がなく、`TrackState` は対象単位の値です。追加すると入力の契約が変わります。 |
| G3 | `FusionPolicy` の名前が `evidence_fusion.py` と同じ | 本モジュール内の別クラスとし、互いに import しない | 名前は Issue の指定どおりです。 |
| G4 | `normalized_bbox` の基準 | 基準Frame（最新）の幅と高さで割る | Frame間で寸法が揃っているため、一意に決まります。 |
| G5 | 2件だけの外れ値判定 | 除かない。食い違う場合だけ `UNKNOWN`（bboxは最新Frameの値） | 一致する2件まで `UNKNOWN` にすると「3枚中2枚一致」が成立しません。 |
| G6 | 上限超過の扱い | `OVERFLOW` で空の結果を返す（単一Frameへの戻しは #550） | 上限は「unknown か単一Frame fallback」で、fuse 側は計算結果だけを返す形にします。 |
| G7 | `dangerous` の扱い | 含む全元要素の OR | Safety の境界を上書きしないため。落とすと危険な要素が安全に見えます。 |

## 範囲外・残件

- 範囲外: Live配線と scope の供給（#550）、#402 の `track_id` 統合（G2）、Action・Safety の判定、単一Frameの検出器、長期の追跡（#402）、画素の読み取り、OCRの内部の時間融合の再実装。
- 残件（#405 にあるが、#549 の方式表にない）: 信頼度による重み付き平均（weighted bbox）、OCR provider の融合。親の #405（Open）で扱います。
- 残件（`track_id`）: #402（Open）の要素単位の `track_id` が供給されるまで使いません。
- 制限: 2要素が互いの位置へ入れ替わる交差は、幾何だけでは検出できません。同点になる衝突だけを `UNKNOWN` にします。
- 残件（計測・性能）: 128要素×5枚の合成入力は p50 約0.23秒です。毎stepで使うには遅いため、実captureの負荷と合わせて #550（Open）で測ります。

## #405との対応と接続段階

| #405 の手法 | 本Issueの扱い |
| --- | --- |
| 複数Frameの対応付け（IoU・中心距離・種類・文言） | 実装する（G1・G2 の既定を含む）。 |
| presence voting | `MAJORITY_PRESENCE`。 |
| confidence上位subset | `TOP_CONFIDENCE_2`、`BEST_OF_BURST`。 |
| median / trimmed mean | `MEDIAN_GEOMETRY`、`TRIMMED_MEAN_GEOMETRY`。 |
| 外れ値の除外 | MAD による修正Z値。 |
| scene・source世代の変化でreset | FrameWindow の境界で行う（#548）。fuse は受け取った Window だけを扱う。 |
| 利用Frame IDと根拠の保持 | `source_frame_ids`、`evidence_ref`、`dropped_frames`。 |
| 単一Frameの経路 | 呼び出し元が保持する（`UNAVAILABLE`、`OVERFLOW`、`SINGLE` の扱い）。 |
| synthetic noise試験 | 上の受入条件 C4。 |
| latency計測 | 試験の計測（合否には使わない）。 |

接続段階: 単体部品（純粋計算）です。実行経路には未接続で、#550 で Live に入れます。実ゲームでの効果は未確認です。

## 関連ファイル

- `doc/design/issue-548-frame-window.md`（入力の仕様）
- `doc/design/issue-554-evidence-fusion.md`（相関の考え方）
