# Issue #1166 Tesseract の eng 言語データの確認

- Spec-Status: READY
- Depends-On: なし
- Parent: #1146（PR の run 51773387187、seed 480 の job で発生）

## 要約

- 目的: Windows の比較 job で `choco install tesseract` が成功扱いでも `tessdata/eng.traineddata` が使えない場合があります。OCR が全件失敗する、この間欠障害を防ぎます。
- 状態: 実装済み。検査は緩めていません。
- 最終確認日: 2026-12-27
- 関連: `tools/ci/ensure_tesseract_eng.ps1`、`.github/workflows/language-ci.yml`、`.github/workflows/windows-long-comparison.yml`、[Issue #1169の設計](issue-1169-ci-ocr-install-hang.md)

## 処理の流れ

1. `choco install tesseract` の直後に `tools/ci/ensure_tesseract_eng.ps1 -OcrPath $ocr` を呼びます。
2. スクリプトは `tesseract --list-langs` を実行し、`eng` の完全一致行があるかを見ます。
3. 無ければ固定版の `eng.traineddata` を SHA256 照合して配置し、再確認します（Issue #1169 で `--force` の再インストールから変更）。
4. それでも無ければ、`tessdata/eng.traineddata` が使えないことを示すメッセージで throw して終了コード1にします。

## 制約

- 2か所の同じ処理を1つのスクリプトにまとめています。既存の `Comparison OCR executable` の検査はそのまま残しています。
- 取得の再試行は1回だけです。詳細は Issue #1169 の設計を参照します。
- 確認方法: `tests/test_tesseract_eng_check_workflow.py` が偽の `tesseract` と `file://` の取得元で、配置と不一致時の失敗を確かめます。

## 未決事項

- なし。
