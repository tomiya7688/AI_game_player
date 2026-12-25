# Issue #403 Known UI Similarity Cascade（最初のスライス）

- Spec-Status: READY（最初のスライスのみ。SSIM段・速度・同一ゲームfixtureの評価は残件）
- Depends-On: #10 UI Detection / Recognition Memory、既存の `PerceptualHasher`、`UiRecognitionMemory` の4x4明るさfingerprint
- Related: #9 OCR Provider / Fusion、#11 UI Embedding、#204 Native Frame Preprocess、#264 Frame Preprocess Performance Gate
- Decision-Gaps: 段の順序・初期しきい値・「どの段で確定するか」は本文の判断で決めた（下記「未決事項と判断」）。SSIM段の要否は未決
- 最終確認日: 2026-12-25

## 要約

- 目的: 既知UIの再認識で、4x4明るさfingerprintだけに頼らず、安い順に段を重ねて判定する純粋なcascadeを作る。
- 状態: fingerprint段・dHash段・未実装のSSIM段の入口を実装済み。`UiRecognitionMemory` と既存の判定経路には接続しない（振る舞いは変えない）。

## 現状調査

- `UiRecognitionMemory._fingerprint` は bbox 内を4x4の格子中心で標本化し、輝度を16段階に量子化した16文字を作る。`_similarity` は各桁の差の総和で0〜1を返す。
- `PerceptualHasher` は画面全体を9x8で標本化した64bit dHashを作り、Hamming距離で類似度を返す。画面全体専用で、bboxを受けなかった。
- 既存の `ScreenSimilarity` と `LoopGuard` は全体画面の比較に使われ、既知UIの照合には使われていない。
- SSIM相当の実装は repository に無い。新しい依存は追加しない。

## 入出力

### 入力

- `frame`: `ScreenFrame`（BGRA）。
- `bbox`: `(left, top, width, height)`。4個の整数（boolを除く）、幅と高さは1以上、画面の範囲内。
- `reference`: `UiCascadeReference`。`fingerprint`（長さ `grid * grid` の16進）、`dhash`（16桁の16進、任意）、`grid`（2以上、既定4）。

### 出力

- `UiCascadeDecision`。
  - `status`: `match`（一致）、`no_match`（一致しないと確定）、`undecided`（確定できない。呼出し側が既存の汎用検出器・embedding経路へ回す）。
  - `reason`: 判定理由の識別子。
  - `stages`: 実行した段の列。各段は `name`、`score`（未実行はNone）、`decision` を持つ。

## 段としきい値

| 順 | 段 | 処理 | 判定 |
| --- | --- | --- | --- |
| 1 | fingerprint | 4x4明るさfingerprintの類似度 `s_f` | `s_f < 0.80` なら `no_match`（`fingerprint_below_min`）。それ以外は `pass` |
| 2 | dhash | bbox内の9x8 dHashと参照dHashの類似度 `s_d` | `s_d >= 0.90` で `match`（`dhash_accept`）。`s_d <= 0.75` で `no_match`（`dhash_reject`）。中間は `ambiguous` |
| 3 | ssim | 未実装 | `not_implemented`。`undecided`（`ssim_not_implemented`） |

- dHashの参照が無い場合は段2を `skipped` にし、`undecided`（`no_perceptual_reference`）で返す。
- bboxが不正な場合は `undecided`（`invalid_region`）で返す。

## 処理の流れ

1. bboxを検証する。不正なら `undecided` で返す。
2. fingerprint段で `s_f` を求める。下限未満なら即 `no_match`。
3. dHash参照が無ければ `undecided`。
4. dHash段で `s_d` を求め、一致・不一致・中間を判定する。
5. 中間なら SSIM段（未実装）として `undecided` で返す。

## 設計上の判断

- fingerprintだけでは `match` にしない（fail-closed）。明るさの配置が同じ別UIを一致と誤るためで、これが issue の hard-negative の問題である。`match` には必ずdHash段の確認を要求する。
- 完全一致（exact）は要求しない。平行移動や色の微差で fingerprint が1〜数段ずれても、dHashが一致すれば `match` にする。
- `PerceptualHasher` に `hash_region(frame, bbox)` を追加し、`hash(frame)` は画面全体を渡す形へ置き換えた。出力は変わらない（既存試験で確認）。
- 明るさfingerprintは `UiRecognitionMemory._fingerprint` と同じ式を `brightness_fingerprint` に写した。試験で一致を確かめる。
- `undecided` は `no_match` と区別する。確定できないものを一致扱いも不一致扱いもせず、既存の経路へ回す。

## テスト（完了条件との対応）

テストは `tests/test_known_ui_cascade.py`（決定的・合成画面）。

| 完了条件 | 試験 |
| --- | --- |
| 4x4 fingerprint以外のperceptual similarityを利用できる | `test_translated_known_ui_matches_without_exact_fingerprint` がdHash段で `dhash_accept` を返すこと |
| exact一致なしでKnown UIを再認識できる | 同上。fingerprintが参照と一致しない平行移動画像を `match` にする |
| hard-negativeでfingerprint単独より誤一致を減らせる | `test_hard_negative_with_same_fingerprint_is_rejected_by_dhash`。fingerprintは1.0だがdHashで `no_match` |
| ambiguousのみ次段へ送る | `test_ambiguous_dhash_is_undecided_and_recorded_as_ssim_not_implemented` |
| stageごとのscore/provenanceを記録 | 上記試験で `stages` の score と decision を確認 |
| generic detector/embeddingへ安全にfallback | 試験 `undecided` 系（参照なし・不正bbox・SSIM未実装）が `match` にならないこと |
| 既存の全体hashが変わらない | `test_region_hash_of_whole_frame_equals_existing_hash`、`tests/test_perceptual_hasher.py` |
| fingerprint式が既存と一致する | `test_fingerprint_matches_existing_ui_recognition_memory` |

## 範囲外・残件

- SSIM相当（正規化相関・構造類似度）の段。依存追加を避けるため未実装。中間の候補は `undecided` になる。
- 同一ゲームのKnown UI fixtureでの precision / recall の比較。実ゲーム画面が必要で未実施。
- latency 条件（generic detector / embeddingより速いこと）の計測。未実施。
- `UiRecognitionMemory` のサンプルへのdHash保存と、既存の `detect_game` からの接続。振る舞いを変えないため接続しない。
- しきい値（0.80 / 0.90 / 0.75）は合成画面での設定。実画面のfixtureで調整する。

## 未決事項と判断

- 段の順序: 安い fingerprint を先に、dHashを後に置いた。fingerprint段は `match` を出さず、下限未満の除外だけに使う。
- SSIM段: 未実装のまま `undecided` にした。実装を追加するなら、dHashの中間域だけに適用する。
- しきい値: 合成画面で、平行移動1画素は fingerprint 0.93・dHash 1.0、反転行1本は dHash 0.875、反転したhard-negativeは dHash 0.125になることを確かめて決めた。実画面の値ではない。
