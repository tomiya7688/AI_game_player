# Issue #500 OCR fallback判定の検証記録

## 要約

- 目的: 無関係な高confidence文字があるFrameで、重要ROIが低confidenceの時にOCR fallbackが走るかを確かめる。
- 状態: 単体試験の範囲で確認済み。実OCRの精度・性能・最終Decisionへの影響は未検証（残件）。
- 最終確認日: 2026-12-27
- 関連: [設計書](../design/issue-500-roi-ocr-fallback.md)、[機能の版履歴](../versions.md)

## いつ・何を

- 日時: 2026-12-27。ブランチ `claude/issue-500-roi-ocr-fallback`（origin/main から作成）。
- 対象: `OcrFusionPipeline` の fallback 判定（`src/ai_game_player/ocr_provider.py`）。

## データ

- 実画像は使わず、`ScreenFrame`（200×130のBGRA）と fake OCR提供元（`FakeProvider`）の固定結果を使った。
- 代表ケース: 無関係な見出し「HOME MENU」（0.95、ROI外）と、スコア領域（ROI内）の「SCORE 120」（主系0.3、fallback 0.9）。

## 試験結果

| 観点 | 試験 | 結果 |
| --- | --- | --- |
| 高confidence無関係文字＋低confidence重要ROI | `test_low_confidence_important_roi_triggers_fallback_despite_high_unrelated_text` | fallback実行（1回）、理由 low_confidence |
| ROI未指定の既存挙動 | `test_without_roi_the_same_frame_keeps_global_max_behavior` | fallbackしない（回帰なし） |
| 空のROI列 | `test_empty_roi_list_is_the_same_as_no_roi` | 全体判定と同じ |
| ROIが満たされる | `test_satisfied_roi_skips_fallback` | fallbackしない |
| 数値ROIに数字が無い | `test_numeric_roi_without_digits_reports_kind_mismatch` | kind_mismatch |
| 期待文字列が無い | `test_expected_text_missing_reports_expected_missing` | expected_missing |
| 期待文字列の正規化 | `test_expected_text_matches_after_normalization` | 大文字小文字・空白を無視して一致 |
| 要素が無いROI | `test_roi_without_any_element_reports_missing` | missing |
| fallback提供元の失敗 | `test_fallback_failure_keeps_reasons_and_error_status` | 理由を保持、状態 error、主系要素は残る |
| 全体判定の理由記録 | `test_global_fallback_records_reason_when_no_roi` | max_confidence_below_threshold |
| 不正な入力 | `test_invalid_roi_requirement_is_rejected` | ValueError |

関連試験: `tests/test_ocr_provider.py`（21件）、`tests/test_live_ocr_fusion.py`、`tests/test_perception_stage.py`、`tests/test_ocr_detector.py`、`tests/test_ocr_recognizer.py` を合わせて64件、すべて成功。

## 分析と解釈

- 旧判定は全要素の最大confidenceだけを見るため、高confidenceの無関係文字があると重要ROIの低confidenceを見逃す。新判定はROIごとに閾値以上・種別・期待文字列の条件を見るため、この見逃しを防ぐ。
- ROI未指定の挙動は変えていない。既存の呼出し元（`live_ocr_fusion.py`、`perception_stage.py`）はROIを渡していないため、実行時の判断結果は今回の変更で変わらない。

## 未検証・残件

- 偽陽性・偽陰性、呼出回数、p95、最終Decisionへの影響: 実OCR・実画面・実データが必要なため未測定。
- 呼出し元からのROI指定（実行時配線）は未実施。ROIを渡すまで実行時の挙動は変わらない。
- `OcrBatch.fallback_reasons` を `FrameAnalyzer` の features・Traceへ載せる作業は未実施。
- 時間制限・資源上限・リモート送信同意（#405、#408、#407）は今回の対象外。
- レビュー7者（Codex Luna、Antigravity、Jules、Continue、Qwen、Grok、Claude）と PR時の CodeRabbit は、この作業の範囲では未実施（後述の報告を参照）。
