# Issue #1166 Tesseract の eng 言語データの確認

- Spec-Status: READY
- Depends-On: なし
- Parent: #1146（PR の run 51773387187、seed 480 の job で発生）

## 要約

- 目的: Windows の比較 job で `choco install tesseract` が成功扱いでも `tessdata/eng.traineddata` が使えず、OCR が全件失敗する間欠障害を防ぎます。
- 状態: 実装済み。検査は緩めていません。
- 最終確認日: 2026-12-26
- 関連: `tools/ci/ensure_tesseract_eng.ps1`、`.github/workflows/language-ci.yml`、`.github/workflows/windows-long-comparison.yml`

## 処理の流れ

1. `choco install tesseract` の直後に `tools/ci/ensure_tesseract_eng.ps1 -OcrPath $ocr` を呼びます。
2. スクリプトは `tesseract --list-langs` を実行し、`eng` の完全一致行があるかを見ます。
3. 無ければ `choco install tesseract --no-progress --yes --force` を1回だけ実行し、再確認します。
4. それでも無ければ、`tessdata/eng.traineddata` が使えないことを示すメッセージで throw して終了コード1にします。

## 制約

- 2か所の同じ処理を1つのスクリプトにまとめています。既存の `Comparison OCR executable` の検査はそのまま残しています。
- 入れ直しは1回だけです。再試行や別のインストール経路は使いません。
- 確認方法: 偽の `tesseract`（eng の有無を切り替える）と偽の `choco` で、eng あり（終了コード0、choco を呼ばない）、無し→入れ直しで回復（終了コード0）、無し→入れ直しても無し（終了コード1）の3通りを実行して確認しました。実 Tesseract の CI 実行は PR の CI で確認します。

## 未決事項

- なし。
