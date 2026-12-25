# Issue #499 カバレッジ対応のUIカスケード（汎用検出の呼出し判定）

## 目的・状態

- 目的: 軽量検出で高信頼の要素が1件でもあると画面全体の汎用検出を飛ばす欠陥を直す。既知のボタンだけが高信頼でも、未説明の領域（新しいダイアログ、未学習のボタン）があれば汎用検出を呼ぶ。
- 状態: 実装済み（残件は末尾の「残件」節）。
- 最終確認日: 2026-12-25
- 関連: Issue #499、#10（UI Cascade）、#493（Runtime wiring）、`src/ai_game_player/ui_recognition.py` の `UiDetectionPipeline.detect_batch()`

## 欠陥

`detect_batch()` の旧判定は次の1行だった。

```python
generic_used = not lightweight_elements or max(element.confidence for element in lightweight_elements) < self.known_threshold
```

高信頼の既知要素が1件でもあると、画面のどこに未知のUIがあっても汎用検出を呼ばない。#10の「未知UIでは汎用検出、既知UIだけ軽量化」に反する。

## 範囲

- 含む: `UiDetectionPipeline.detect_batch()` の呼出し判定、判定理由の記録、画面の粗い変化検出、既存試験の書換え、単体試験、計測。
- 含まない: `perception_stage.py`、`safety_guard.py`、`pipeline.py`（別の未マージPRが変更中のため触らない）。ROI限定の汎用検出（providerはframe全体しか受け取らないため。残件）。
- 含まない: シーン・行動のepochを自動で作る仕組み。呼出し側（#493の配線）が `UiAdmissionContext` で渡す。

## 入出力

- 入力: `detect_batch(frame, *, context: UiAdmissionContext | None = None)`。`context` を省略した場合は汎用検出を呼ぶ（安全側）。
- `UiAdmissionContext`:
  - `scene_epoch`: 現在の画面世代（呼出し側が決める文字列）
  - `generic_epoch`: 前回の汎用検出を実行したときの世代（未実行なら `None`）
  - `required_rois`: 説明が必要な領域（呼出し側が前回の汎用検出結果から作る）
  - `reference_fingerprint`: 前回の汎用検出を実行したときの `fingerprint(frame)`
- 出力: `UiDetectionBatch` に末尾の既定値付きフィールドを追加する。
  - `admission_reason: str`（判定理由）
  - `fingerprint: str | None`（今回の画面指紋。汎用検出を呼んだときだけ値を入れる。呼出し側はこれを次回の `reference_fingerprint` にする）
- 既存フィールド（`elements`、`statuses`、`generic_used`）と `to_dict()` の既存キーは変えない。

## 判定表

上から順に評価し、最初に当てはまった行で決める。

| 順 | 条件 | 結果 | `admission_reason` |
|---|---|---|---|
| 1 | `context` が `None` | 呼ぶ | `no_context` |
| 2 | `generic_epoch` が `None` または `scene_epoch` と違う | 呼ぶ | `epoch_changed` |
| 3 | 軽量providerに error がある | 呼ぶ（低信頼扱い） | `provider_error` |
| 4 | `reference_fingerprint` が `None` | 呼ぶ | `no_reference` |
| 5 | `required_rois` のどれかが、閾値以上の成功した軽量要素とIoU一致していない | 呼ぶ | `unexplained_roi` |
| 6 | 説明済み領域の内側を含む画面全体で、グリッド輝度が参照と閾値を超えて違うセルが1つでもある | 呼ぶ | `outside_change` |
| 7 | 上のどれにも当てはまらない | 省略 | `explained` |

- 閾値（`known_threshold`）未満の要素は「説明」に数えない。
- 閾値以上の要素は、`required_rois` を説明する根拠になる。
- 説明済み領域は、閾値以上の軽量要素のbbox。説明済み領域は、5番の `required_rois` の照合にだけ使う。6番の変化検出では除外しない（理由は下の「画面指紋」節）。

## 画面指紋（変化検出）

- 画面を `GRID × GRID`（既定 8×8）に分け、各セル中心の1画素の輝度（BGRA から `(R*299+G*587+B*114)//1000`）を取る。
- 6番の判定では、説明済み領域の内側も含む全セルを参照指紋と比べる。差が `CHANGE_TOLERANCE`（既定 24、0〜255）を超えるセルが1つでもあれば呼ぶ。
- 内側を除外しない理由: 既知要素のbboxが画面の大部分を覆うと、その内側に出た新規UI（新しいダイアログ等）が除外され、`explained` で汎用検出が省略される。これは本Issueの欠陥と同じ見逃しになる。安全側（呼ぶ側を既定）に寄せ、内側の変化も汎用検出の呼出し理由にする。別の基準（内側だけ別の差分閾値を使う等）は今回採らない。
- 代償: 既知要素の見た目が変わる（ホバー、アニメーション、点滅）と、説明済みでも汎用検出を呼ぶ。静止した画面では省略が保たれる。
- 制約: セルごとに1画素しか見ない。1セルより小さい変化（小さな overlay、1セル内の一部だけの新UI）は見逃す可能性がある。内側でも同じ制約が効く（残件に書く）。

## 旧挙動との差

- 既定（`context` 無し）は常に汎用検出を呼ぶ。これまでは高信頼の既知要素があれば省略していた。`perception_stage.py` は `context` を渡さないため、実運用の汎用検出呼出しは増える。省略の効果は #493 の配線で `context` を渡すまで出ない。
- 汎用providerが失敗した画面は `fingerprint` を `None` で返す（呼出し側がそのまま保存しても、次回は `no_reference` となり汎用検出が再実行される）。失敗を成功として保存して省略する経路を作らない。
- 既存試験 `test_known_ui_skips_generic_detector` は、既知要素が1件あれば省略する旧挙動を検証していた。この挙動が #499 の欠陥そのものなので、削除せず `context`（同じ世代、`required_rois` 説明済み、指紋一致）を渡す形に書き換えた。

## テスト（完了条件との対応）

| 完了条件 | 試験 |
|---|---|
| 既知が1件あっても未説明の新規UIで汎用検出を呼ぶ | mixed known/unknown dialog（既知ボタン＋別位置の新規ダイアログ） |
| 世代・epoch・coverageで判定する | epoch変化、required_rois未説明、指紋一致時の省略 |
| 説明済みなら高価な検出を省略できる | 同世代・説明済み・指紋一致で呼び出し回数0 |
| 低信頼・出所不明で未知領域を硬く除外しない | provider error で呼ぶ、閾値未満の要素は説明に数えない |
| mixed / overlay / scene change / false-high-confidence | 各 fixture を1つずつ（overlay: 説明済み外の変化、scene change: epoch変化、false-high: 高信頼だがbboxが別位置） |
| Provider timeout/unsupported と Safety の区別 | error ステータスは `provider_error` として呼ぶ理由にだけ使い、Safety側の処理は変えない |
| 既知bboxの内側に出た新規UIで汎用検出を呼ぶ | change inside explained region（既知bboxの内側だけが変化） |
| 汎用providerの失敗は指紋を返さない | failed generic detection returns no fingerprint（次回は no_reference） |

## 計測（完了条件6）

- 方式: 旧 max-confidence、常時汎用、新方式（context あり）の3つ。
- 指標: 汎用検出の呼出し回数、見逃し率（`UiTransferEvaluator` の recall）、p50/p95（`perf_counter`、各方式 N 回）。
- 数値は `doc/design/issue-499-coverage-cascade.md` の「計測結果」節に、条件（フレームサイズ、N、汎用provider）と一緒に書く。
- 実ゲーム画面での数値は未確認。fake provider の数値は方策の上乗せ時間として読む。

## 代替案

- 画面全体の面積カバー率で判定する案: ゲーム画面は大半がUIではないため、省略がほぼ起きない。不採用。
- 軽量検出の信頼度を上げて閾値を調整する案: 未知UIの見逃しは閾値では直らない。不採用。
- 毎回汎用検出を呼ぶ案: 安全だがコストが増える。既定として採用（`context` 無し時）。

## 残件

- ROI限定の汎用検出（provider Protocol の変更が必要）。
- 呼出し側（#493）で `UiAdmissionContext` を組み立てる配線。
- 1画素サンプリングの限界（小さな overlay、1セル内の一部だけの新UIの見逃し）。説明済み領域の内側でも同じ。
- 既知要素の動的な変化による汎用検出の増加（静止画面では発生しない）。
- 実ゲーム画面でのカバレッジ・見逃し率の測定。

## 計測結果

- 条件: 320×180のフレーム、各方式 N=30（`perf_counter`、p50/p95はms）。軽量providerは固定要素を返すfake、汎用providerは `BrightRegionDetector(min_pixels=9)`。計測スクリプトは作業用の一時ファイルで、リポジトリには含めない。
- 方式: `old_max_confidence`（旧判定の再現: 軽量の最大信頼度が0.8未満なら汎用を呼ぶ）、`always_generic`（`context` 無し）、`new_context`（説明済み文脈を渡す）。

| シナリオ | 方式 | p50 ms | p95 ms | 汎用を呼んだか |
|---|---|---|---|---|
| explained（既知ボタンが全て説明） | old_max_confidence | 0.246 | 5.804 | いいえ |
| explained | always_generic | 153.442 | 357.877 | はい |
| explained | new_context | 0.297 | 2.335 | いいえ |
| mixed_dialog（既知＋別位置の新規ダイアログ） | old_max_confidence | 0.203 | 0.721 | いいえ（見逃し） |
| mixed_dialog | always_generic | 158.801 | 378.451 | はい |
| mixed_dialog | new_context | 163.275 | 353.626 | はい |

- 読み取り: mixed_dialog では旧判定が汎用を省略し、新規ダイアログを見逃す（Issue #499の欠陥を再現）。新判定は汎用を呼んで見逃さない。explained では新判定が汎用を省略し、汎用1回分（約150ms、このfake条件）を節約する。
- 呼出し回数: 汎用検出の呼出しは、explained で 0回（新判定）、mixed_dialog で 1回（新判定）。
- 見逃し率: 同一フィクスチャで、mixed_dialog の新規ダイアログは旧判定で0件、新判定で汎用providerが検出する。実ゲーム画面での見逃し率は未確認。
- 未確認: 実ゲーム画面の数値、実機のキャプチャ経路での時間。上の数値は fake 軽量provider と `BrightRegionDetector` での比較で、方策の上乗せ時間として読む。
- 注意: `perception_stage.py` は `context` を渡さないため、#493で配線するまで実運用では常に汎用検出が走る（約150ms/フレームの増加。この条件での数値）。
- 内側比較の追加後の再計測: 未実施。計測条件の explained は静止画面（参照と同一）のため、内側を比べても省略判定は変わらない（試験 `test_known_ui_skips_generic_detector_only_when_explained` で確認）。動的な既知要素での数値は未確認。
