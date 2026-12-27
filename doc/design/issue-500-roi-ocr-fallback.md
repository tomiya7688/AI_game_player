# Issue #500 OCR fallbackを重要ROIごとの不足で判断する

## 要約

- 目的: OCR fallbackの判断を「全要素の最大confidenceが閾値未満か」から「指定した重要ROIごとに、閾値以上の期待要素が揃っているか」へ変える。
- 状態: 実装中（ROI指定時の判定を追加。ROI未指定時は既存挙動のまま）。
- 最終確認日: 2026-12-27
- 関連: #9（Closed、元要求）、#70（既存の融合実装）、#492（Session単位の融合Adapter）、#555（融合配線）、#509（TerminalText）

## 問題

`OcrFusionPipeline._needs_fallback()` は、全要素の `max(confidence)` が `fallback_threshold`（既定0.55）以上なら fallback を実行しません。そのため、画面の無関係な字幕や見出しが高confidenceだと、スコアや選択肢など重要な領域が低confidenceでも fallback が走りません。

## 目標

- 同じFrameに「高confidenceの無関係文字」と「低confidenceの重要ROI」がある時に fallback を実行する。
- ROIごとに、数値か文字か、期待する文字列が見つかるかを判定できる。
- fallback の対象ROI・理由（欠落・低confidence・種別不一致・期待文字列の欠落）を結果へ残す。
- ROIを指定しない呼出しは既存の判定（全体の最大confidence）のまま変えない。

## 非目標

- 時間制限・資源上限・リモート送信同意の設計（#405、#408、#407）は今回の対象外。
- 既存の融合計算（`_fuse`）、IoU、時間支持の計算は変えない。
- 実行時の配線（`live_ocr_fusion.py` や `SessionRuntimeConfiguration`）へROIを渡す変更は今回しない。ROIを渡す呼出し元は今後の作業で追加する。
- 優先度・目標（goal）からROIを自動で決める処理は今回対象外。呼出し元がROIを明示する。

## 構成

- `src/ai_game_player/ocr_provider.py`
  - `OcrRoiRequirement`（新規）: 重要ROIの識別子、矩形、種別（`text` / `numeric`）、期待文字列（任意）を持つ不変データ。
  - `OcrFusionPipeline.__init__` に任意引数 `roi_requirements` を追加する。既定 `None` は既存挙動。
  - `OcrFallbackReason`（新規）: fallback の理由（ROI識別子、理由コード、関連要素の数）。
  - `OcrBatch` に `fallback_reasons` を既定値付きで追加する。既存の位置引数の並びは変えない。
- 判定の流れ:
  1. ROIが無い: 既存の `max(confidence) < fallback_threshold` 判定をそのまま使う。
  2. ROIがある: 各ROIについて、重なりが50%以上の要素を候補にする。候補のうち、閾値以上・種別一致・期待文字列一致の要素が1つでもあればそのROIは満たす。満たさないROIが1つでもあればfallbackする。

## 理由コード

| コード | 意味 |
| --- | --- |
| `missing` | ROIに重なる要素が無い |
| `low_confidence` | 候補はあるが、閾値以上の要素が無い |
| `kind_mismatch` | 閾値以上の候補はあるが、数値ROIで数字を含まない |
| `expected_missing` | 閾値以上の候補はあるが、期待文字列と一致しない |

## テスト方針

- 高confidenceの無関係文字と低confidenceの重要ROIが同じFrameにある時、ROI指定でfallbackし、ROI未指定では既存どおりfallbackしないことを比べる。
- 数値ROIで数字が無い時に `kind_mismatch`、期待文字列が無い時に `expected_missing` になる。
- 要素が無いROIは `missing`、低confidenceのみは `low_confidence` になる。
- fallback失敗（fallback提供元が例外）でも理由と状態が残る。
- OCRエンジンはすべて fake で試験する。実OCRの精度・p95・最終Decisionへの影響は今回測定しない（残件）。

## 未決事項

- 偽陽性・偽陰性、呼出回数、p95、最終Decisionへの影響の比較は、実データと実配線が必要なため残件とする。
- `OcrBatch.fallback_reasons` を `FrameAnalyzer` の `features` とTraceへ載せる配線は、呼出し元の対応と合わせて後続で行う。
