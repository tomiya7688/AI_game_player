Spec-Status: BLOCKED（Issue本文の値。本書は設計のみ。#1141のマージ後にAPIを照合してから実装する）
Decision-Gaps: 7件（G1〜G7。下の「未決事項」）。既定値は本書が根拠つきで決めており、実装を止めるものは0件。G1とG2は上流担当者の確認を推奨する。
Parent: #405
Last-Checked: 2026-12-25
Depends-On: #548（FrameWindow。PR #1141はOPEN）、#407（相関）。#402は入力に使わない。

# Issue #549 複数認識EvidenceのElement対応付けと頑健な統合

## 要約

- 目的: #548 が集めた直近のFrame（最大5枚）に出た同じUI要素を対応付け、位置と存在を頑健に統合する純粋計算部品を作ります。
- 状態: 設計のみです。コードは書きません。
- 最終確認日: 2026-12-25
- 関連: #405（親。手法の正本）、#548（入力のFrameWindow）、#550（Live接続。本Issueの後）、#407・#554（相関の考え方）

## 目的と範囲

同じ画面を複数Frameで見て、1枚だけの誤検出、一時的な重なり、文字の欠落を減らします。全要素を平均しません。Sceneやtargetが違うFrameは混ぜません。

本Issueの範囲は次の3点です。

1. 複数Frameの要素を同じ要素として結ぶ（対応付け）。
2. 結んだ要素の存在と位置を、選んだ方式で統合する（Fusion）。
3. 根拠（使ったFrame、元の要素、外れ値、対応付けの失敗）を結果に残す。

範囲外は「範囲外・残件」にまとめます。

## 現状調査

調査は2026-12-25、ブランチ `claude/issue-549-frame-window-consumer`（8ecf93f）で行いました。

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

未存在を確認しました。`temporal_element_fusion.py`、`tests/test_temporal_element_fusion.py`、`tests/fixtures/temporal_fusion.json` は、このブランチにありません。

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
| `TOP_CONFIDENCE_2` | 相関群の重複を除き、confidence上位2件 | 上位2件の平均 | 上位2件の平均 |
| `BEST_OF_BURST` | 最高confidenceの1件だけ | その1件のbbox | その1件のconfidence |
| `MEDIAN_GEOMETRY` | 多数決と同じ | 中央値（全件） | 多数決と同じ |
| `TRIMMED_MEAN_GEOMETRY` | 多数決と同じ | 各座標の最小・最大を1件ずつ除いた平均（N<3は平均） | 多数決と同じ |

`n` は使ったFrameの枚数です。n=3なら2枚以上、n=2なら2枚、n=5なら3枚が必要です。

### FusedElement（frozen）

| フィールド | 型 | 内容 |
| --- | --- | --- |
| `element_ref` | str | 決定的なID。最新の支持Frameの `"{frame_id}:{element_id}"`。 |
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
| `dropped_frames` | `(frame_id, reason)` の組。理由は `source_generation`、`geometry_mismatch`、`no_elements`、`bad_geometry` など。 |
| `match_errors` | 対応付けが曖昧で結べなかった件数。 |
| `outliers` | 外れ値として除いた `element_ref` の列。 |
| `elements` | `FusedElement` の列。`confidence` 降順、同点は `element_ref` 昇順。 |

### 上限と失敗時の扱い

- 1枚あたりの要素は最大128件、Windowは最大5枚です（#548 の上限に合わせます）。
- 対応付けの比較は最大81,920回です。内訳は、各Frameの要素（最大128）と代表（最大128）の組（16,384）を5枚分にした上限です。比較回数が上限を超えたら `OVERFLOW` にします。
- 上限を超えた場合、`OVERFLOW` で `elements=()` を返します。単一Frameの経路へ戻すのは呼び出し元（#550）の役目です。
- `FrameWindow.status` が `UNAVAILABLE` なら、`UNAVAILABLE` で空の結果を返します。
- `SINGLE` なら、1枚の要素を `FUSED` または `UNKNOWN` に変換して返します。`policy_id` は使った方針のままです。
- `elements_by_frame` にないframe_idは、要素0件として `no_elements` にします。キーのうち Window にないものは無視します。
- 寸法やROIがWindowの最新Frameと違うFrameは `geometry_mismatch` で捨てます。bboxがFrame外、または幅・高さが0以下の要素は `bad_geometry` で捨てます。
- `ValueError`: 方針の型・範囲、`frame_window` や `elements_by_frame` の型が不正な場合。それ以外の不具合（対応付けの衝突、外れ値の判定不能）は例外にせず、`UNKNOWN` または `match_errors` で表します。

## 手順

1. 入力の確認。方針と型を検査します。Windowの状態が `UNAVAILABLE` なら空の結果を返します。
2. Frameごとの確認。新しい順に見て、寸法とROIを最新Frameに揃えます。要素数が128を超えたら `OVERFLOW` で終えます。
3. 対応付け（貪欲な一対一）。
   - 最新Frameの要素から代表（クラスタ）を作ります。以後のFrameは、各要素を既存の代表と比べます。
   - 同じ `element_type` と `kind` だけを比べます。
   - 比べる条件は「IoU が 0.5 以上」か、「中心距離が要素短辺の 0.25 以下 かつ 正規化した text が同じ かつ text が空でない」のどちらかです。同じ `element_id` や文言だけでは結びません。
   - 候補を IoU 降順、中心距離昇順、`element_ref` 昇順に並べ、1つの要素を同じクラスタへ1回だけ結びます。同じFrameの要素を2回結ぶこともしません。
   - 同点の候補が2つ以上ある要素は結ばず、`match_errors` を1つ増やします。その要素は `UNKNOWN` とし、次の判定へ回します。
   - 比べた回数を数え、81,920を超えたら `OVERFLOW` にします。
4. 外れ値の除外（クラスタごと）。中心の横位置、中心の縦位置、幅、高さの各値について、中央値と MAD を求めます。修正Z値 `0.6745 × (値 − 中央値) ÷ MAD` の絶対値が 3.5 を超える件を除き、`outliers` へ入れます。MAD が0なら除きません。件数が3未満なら除きません。件数が2のときは除かず、`UNKNOWN` にします。
5. 統合。方式ごとの式で `bbox` と `confidence` を求めます（表の定義どおり）。
6. 相関群。同じ `source` の要素は1票として数えます。群の `confidence` は群内の最大値です。群の数を掛け合わせません。
7. 存在判定。方式の条件を満たさないものは `LOW_CONFIDENCE` として残します。
8. 結果の組み立て。`FusedElement` を作り、`element_ref` と `evidence_ref` を決定的な順に並べます。

フォーマットと試験の前に、変更した宣言にJSON風コメント（日本語）を付けます。

## 受入条件と試験

Issueの完了条件5項目と、Issue本文のGoldensを1対1で対応させます。

| 完了条件・Golden | 試験（`tests/test_temporal_element_fusion.py`） | 合否の内容 |
| --- | --- | --- |
| C1 方式をfixtureで再現 | `test_majority_two_of_three`、`test_top_two_confidence`、`test_best_of_burst`、`test_median_geometry`、`test_bbox_outlier_excluded` | `bbox` は期待値の ±1 px。`source_frame_ids`、`uncertainty`、`status`、`outliers` を assert する。 |
| C2 似たUIで誤対応付けしない | `test_duplicate_buttons_not_merged`、`test_crossing_elements_unknown` | 同名のbuttonが2つのとき、2件として残る。交差して追跡できないものは `UNKNOWN`。 |
| C3 相関を独立confidenceにしない | `test_correlated_group_counts_once` | 同じ `source` の3票の結果が、群の最大値と一致する。掛け算で増えない。 |
| C4 negative fixtureと計測 | `test_noise_text_missing_single_frame`（noise）、`test_scene_action_target_boundary_rejected`（stale・世代）、`test_zero_and_overflow_unknown`（error・上限）、`test_bad_geometry_dropped`（error）、`test_fuse_never_reads_pixels` | 理由と件数を assert。`test_fuse_never_reads_pixels` は、画素の入った ScreenFrame を渡し、`bgra` にアクセスさせず、tracemalloc のピークが閾値以下であることを確認する。 |
| C4 計測 | 同ファイルの計測（合否に使わない） | p50、p95、ピークのメモリ量、単一Frameより改善・悪化した件数、誤対応付けの件数を記録する。 |
| C5 Method Fidelity・接続段階 | 試験なし。本書の「#405との対応」と「範囲外・残件」で確認する | 文書検査（`Check-Docs.ps1`）と完了報告で確認する。 |

Goldensの一覧（fixture `tests/fixtures/temporal_fusion.json`）は次のとおりです。

- 3枚中2枚で一致。
- 1枚だけ文字が欠落（`LOW_CONFIDENCE` ではなく、`text` 欠落で結ばれない扱いを確かめる）。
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
| G3 | `FusionPolicy` の名前が `evidence_fusion.py` と同じ | 本モジュール内の別クラスとし、互いに import しない | 名前は Issue の指定どおり。試験は `temporal_element_fusion.FusionPolicy` とモジュール名で書きます。 |
| G4 | `normalized_bbox` の基準 | 基準Frame（最新）の幅と高さで割る | Frame間で寸法が揃っているため、一意に決まります。 |
| G5 | 2件だけの外れ値判定 | 除かず、`UNKNOWN` にする。bboxは最新Frameの値 | Issue が「小Nでは除外せず unknown」と定めています。 |
| G6 | 上限超過の扱い | `OVERFLOW` で空の結果を返す（単一Frameへの戻しは #550） | 上限は「unknown か単一Frame fallback」で、fuse 側は計算結果だけを返す形にします。 |
| G7 | `dangerous` の扱い | 含む全元要素の OR | Safety の境界を上書きしないため。落とすと危険な要素が安全に見えます。 |

## 範囲外・残件

- 範囲外: Live配線と scope の供給（#550）、#402 の `track_id` 統合（G2）、Action・Safety の判定、単一Frameの検出器、長期の追跡（#402）、画素の読み取り、OCRの内部の時間融合の再実装。
- 残件（#405 にあるが、#549 の方式表にない）: 信頼度による重み付き平均、OCR provider の融合。今後の Issue で扱います。
- 残件（計測）: 実captureを流した状態の負荷は未計測です。#550 で測ります。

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

接続段階: 単体部品（純粋計算）です。実行経路には未接続で、#550 で Live に入れます。

## 関連ファイル

- `doc/design/issue-548-frame-window.md`（入力の仕様）
- `doc/design/issue-554-evidence-fusion.md`（相関の考え方）
