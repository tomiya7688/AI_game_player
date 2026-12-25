# Issue #509 TerminalText の部分一致による誤判定の防止

## 要約

- 目的: 画面上の単語の部分一致だけで成功・失敗を確定しない。
- 状態: 実装中（2026-12-25）。
- 関連: #34（Outcome Evidence）、#645（意味解釈）、#383〜#385（Session完了規則）。

## 現状

- `src/ai_game_player/outcome_detectors.py` の `TerminalTextDetector.detect` は、`ocr_text` を空白で結合して大文字化し、`term in text` の部分一致で `success` / `failure` の `terminal` 根拠を作る。
- 例: `CLEAR CACHE` ボタン、`GAME OVER攻略` の見出し、`SUCCESS rate` の表示、`セーブデータをクリア` の説明文でも成功・失敗の根拠になる。
- `src/ai_game_player/outcome_fusion.py` の `DeterministicOutcomeFusion.fuse` は `terminal_success > 0` だけで成功を返すため、誤った単語が即座に終端結果になる。
- 実ゲームで誤終了したログは未確認。静的コードから成立する False Positive として扱う。

## 入出力

- 入力: `ScreenObservation`（`ocr_text` の行一覧、`features`）と、任意の `TerminalEvidenceContext`。
- 出力: `OutcomeEvidence` の一覧。
  - 文脈あり・全条件を満たす時だけ `signal="terminal"`、`value` は `success` か `failure`。
  - それ以外は `signal="terminal_candidate"` の弱い根拠、または根拠なし。
- `TerminalEvidenceContext` は、`OutcomeDetector.detect` が観測の実証拠から組み立てる（`terminal_context_from_observations`）。明示された文脈があればそれを優先する。`engine.py` は変更不要（内部の `OutcomeDetector.detect` を通るため）。

## 判定規則

1. 行の正規化: NFKC で全角半角を揃え、空白・記号を除いて大文字化する。英字と日本語のどちらにも同じ規則を使う。
2. 行一致: 正規化した行が、終端語（例: `CLEAR`、`GAME OVER`、`ゲームクリア`）と完全に一致する時だけ候補にする。語を含むが他の語を含む行（`CLEAR CACHE`、`GAME OVER攻略`、`SUCCESS rate`、`GAME OVERボタン`、`セーブデータをクリア`）は候補にしない。
3. 否定・説明文: 行一致の条件で既に除外される。`NOT`、`UNLESS` などを含む行も一致しない。
4. 文脈なし: 行一致した語を `terminal_candidate` として返す。`terminal` の根拠は作らない。
5. 文脈あり（強い終端）: 次を全て満たす時だけ `terminal` を返す。
   - `role` が許可リスト（`terminal_overlay`、`scene_center`）にある。字幕・ボタン・メニュー・本文の役割は不可。
   - `roi` が設定されている。
   - `scene_id` が設定されている。
   - `persistence_count >= 2`、または `independent_state_evidence` が真。
   - `confidence >= 0.7`。
   - 成功と失敗の一方だけが一致する。両方一致は矛盾として `unknown`。
   - 失敗は `independent_state_evidence` が真の時だけ強い終端にする（画面の「ゲームオーバー」表示だけでは確定しない）。
6. 文脈あり・条件未達: `terminal_candidate` を返す。
7. Fail-closed: 文脈が無い、Scene不一致、不安定、矛盾、低確信、複数行の多重一致は、いずれも `terminal` を返さない。

## 融合規則

- `DeterministicOutcomeFusion.fuse` は `terminal` の signal だけを終端結果に使う。`terminal_candidate` は終端として数えない。
- `terminal_candidate` は `abstained` を立てない。意味評価器のフォールバックを止めないため、候補だけでは意味評価器を省略しない（既存の規則と同じ）。
- 同じ値の根拠は1件にまとめる。
- `status=changed`、`state_changed`、`status=success` は別項目として残す。

## fail-closed

- 終端根拠が不確かな時は `unknown` と `abstained` を返す。
- Safety、RunController、入力許可の停止条件は変えない。
- 終端判定を見る `runtime_evaluation_adapter` は、`detector=terminal_text`、`signal=terminal`、`provenance=terminal_text/v1` の根拠だけを使う。新しい根拠も同じ provenance を使うため、この経路は変えない。

## 受入条件ごとの試験（`tests/test_terminal_context.py` と既存テスト）

| 受入条件 | 試験 |
| --- | --- |
| `CLEAR CACHE`、`GAME OVER攻略`、`SUCCESS rate`、`セーブデータをクリア`、`GAME OVERボタン`、`終わったふりの字幕` は終端にしない | 文脈なし・完全な文脈の両方で `terminal` が無いことを確認する |
| 明示的 victory overlay と2フレーム継続で成功 | 文脈ありで `success` |
| GAME OVER overlay と独立した状態根拠で失敗 | 文脈ありで `failure` |
| 初回フレームのみ、scene移行、同源OCR二票、低確信、偽の本文テキストは `unknown` | 各fixtureで `terminal` が無いことを確認する |
| 文脈なしの `CLEAR` 単独行は候補のみ | `terminal_candidate` があり、`terminal` が無い |
| 融合で候補を終端として数えない | `DeterministicOutcomeFusion` で `terminal_candidate` だけの時は成功にならない |
| 既存の正しい判定（矛盾の保持、semantic fallbackの省略）を壊さない | `tests/test_outcome_fusion.py` を文脈付きで通す |

## テスト方法

- 試験はネットワーク・実Tkを使わない。
- 旧版が失敗する最小fixtureを、修正前に `tests/test_terminal_context.py` として記録する（修正前の終了コードは実装ログに残す）。
- p50/p95、precision、false terminal は合成fixtureだけで測る。実ゲームでの測定は未実施。

## 修正前の再現（修正前のコードで確認）

- `OutcomeDetector().detect` へ `ScreenObservation` のOCR行だけを渡すと、`CLEAR CACHE`、`GAME OVER攻略`、`SUCCESS rate`、`セーブデータをクリア`、`GAME OVERボタン` が全て成功または失敗（信頼度0.855）になった。
- `tests/test_terminal_context.py` を修正前のコードで実行すると、`ai_game_player.terminal_context` が無いため終了コード1（ImportError）。

## 検証結果（合成fixtureのみ）

- 試験: `tests.test_terminal_context`、`tests.test_outcome_detectors`、`tests.test_outcome_fusion`、`tests.test_runtime_modes`、`tests.test_runtime_evaluation_adapter`、`tests.test_decision_context`、`tests.test_data_inventory` は全て終了コード0。
- `tests/test_decision_context.py` の終端テストは、文脈の無い1フレームが結果を確定しないことを確認する形に直した（旧期待値は単発文字列の成功扱い）。
- `tests/test_execution_outcome_attribution.py` の終了画面の入力は、文字だけの観測から本番の形式（中央の単語単位の `ocr_results`）へ直した。文字だけの観測は判定規則4により候補止まりになるため。行動への帰属の検査は変えていない。
- precision、false terminal、p50/p95、実ゲームでの再観測数は未測定。

## 単語単位のOCRと標準経路（レビュー指摘への対応）

- Tesseract（`ocr_recognizer.py`）は単語単位で結果を返す。`GAME` と `OVER` が別項目になるため、`ocr_results` の単語を同じ行にまとめてから行全体で一致させる。行は、縦の重なりが十分で、横の隙間が文字高さの1.5倍以内の単語どうしを左から結ぶ。部分一致には戻さない。
- 同じ文字・同じ位置（IoU 0.5以上）の結果は、提供元が複数でも1件に数える。これにより一致の件数が二重に数えられない。
- 標準経路（`TesseractOcrRecognizer` は `recognize` のみで `recognize_batch` を持たない）では、`frame_analyzer.py` が `ocr_candidates` から `ocr_results`（text・bbox・confidence・source・model・frame_id）を作る。bboxを持つ候補だけを使う。
- `TerminalTextDetector` は、`ocr_results` がある観測では行の一覧で照合する。無い観測は従来どおり `ocr_text` の要素で照合する。

## 本番経路（実OCR Adapterの形式）

- 実OCR Adapter（`frame_analyzer.py` → `features["ocr_results"]`）は、1行ごとに `text`・`bbox`（x, y, 幅, 高さ、画面座標）・`confidence`・`source`・`model`・`frame_id` を出す。役割（role）やScene IDの専用項目は無い。
- 文脈の組立て（`terminal_context_from_observations`）:
  - 成功語か失敗語のどちらか一方だけに、行全体が一致する `ocr_results` 項目が1件ある時だけ作る。無い・矛盾・複数は作らない（UNKNOWN）。
  - `bbox` が正の整数4つでなければ作らない。`confidence` が有限の数でなければ作らない。
  - `role` は、矩形の中心が画面の25%〜75%にあり、幅が画面幅の20%以上の時だけ `scene_center`。それ以外は空（強い終端にならない）。位置の規則は本件の推定であり、実ゲームでの誤検出は未確認。
  - `scene_id` は観測の `screen_id`。`persistence_count` は、後続観測（`temporal_observations`）が同じ `screen_id` で同じ語を IoU 0.5 以上の位置に持つ連続数（1から数える）。
  - `independent_state_evidence` は、状態差分（`state_delta` の `changed_fields`）が空でない時にTrue。
- 本番で終端が出る条件: 中央の大きな行に成功語または失敗語が一致し、かつ（同じ行が後続観測で2フレーム続く、または状態差分がある）。失敗は状態差分が必須。
- 出ない条件: `ocr_results` が無い、位置が中央帯の外（角の文字など）、語が行全体と一致しない（`CLEAR CACHE` 等）、単独フレームで状態差分が無い、後続観測のSceneが違う。
- 現在の `engine.py` は後続観測を渡さないため、単独フレームで成功を出すには状態差分が必要。後続観測の供給（delayed outcome）は未実装。

## 追加の遅延（合成入力、Python 3・同一プロセス・3000回）

| 入力 | p50 | p95 |
| --- | --- | --- |
| `ocr_results` 無し（文脈を作らない） | 135.7 µs | 2368.7 µs |
| 中央の `ocr_results` 1件（状態差分あり） | 243.7 µs | 3519.1 µs |
| 同、後続観測1件あり | 290.1 µs | 3768.5 µs |

- 合成入力のみ。実OCRの負荷・実機のCPUでは未測定。p95はこの実行環境の揺れを含む参考値。

## 残件

- 後続観測（delayed outcome）を engine が渡す仕組みは未実装。単独フレームの成功は状態差分が無いと出ない。
- `scene_center` の位置規則は推定。実ゲームでの誤検出（中央のボタン）と precision は未測定。
- `session_composition.py` の `assess_locally` は別の `outcome_evaluator` を使うため、本件の変更対象外。そこに別の部分一致規則があるか未確認。
- 語の版付きprofile（言語・ゲーム別）は未実装。
- 取りこぼし: `src` には構造化状態（`features["state"]` や `score` などの数値）を設定する処理が見当たらない（文字列検索で確認）。状態を供給しない構成では、ゲームオーバー表示が出ても失敗は確定しない。
- 解消済み（旧: 非同期OCRは `ocr_text` だけを足し `ocr_results` を作らなかった）。非同期OCR（`perception_stage.py` の `apply()`）も、位置と確信度つきのOCR要素を `ocr_results`（text・bbox・confidence・source・model・preprocessing・frame_id・dangerous）へ足す。bboxは観測と同じ画面座標、frame_idは観測のscreen_id、modelは `ocr_fusion` とする。既存の `ocr_results` とは文字とbboxが同じものを重複させずに合わせ、合計は `MAX_INPUTS`（256件）までにする。文字が空・bboxの幅か高さが正でない要素は入れない。`ocr_results` を作れない観測は従来どおり `ocr_text` だけになり、候補にとどまる。試験は `tests/test_perception_stage.py` の `AsyncTerminalPathTest`（非同期の結果だけで GAME OVER が本番の `OutcomeDetector.detect` で failure になる）。
- 取りこぼし: `observation_source.py` のJSON入力など、`ocr_text` だけを持つ観測は候補にとどまる。
