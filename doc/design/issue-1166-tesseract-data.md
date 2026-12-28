# Issue #1166 Tesseract の eng 言語データの確認

- Spec-Status: READY
- Depends-On: なし
- Parent: #1146（PR の run 51773387187、seed 480 の job で発生）

## 要約

- 目的: Windows の比較 job の間欠障害を防ぎます。`choco install tesseract` は成功扱いでも、`tessdata/eng.traineddata` を使えず OCR が全件失敗する障害です。
- 状態: 実装済み。検査は緩めていません。
- 最終確認日: 2026-12-27
- 関連: `tools/ci/ensure_tesseract_eng.ps1`、`.github/workflows/language-ci.yml`、`.github/workflows/windows-long-comparison.yml`
- 後続: [Issue #1169の設計](issue-1169-ci-ocr-install-hang.md)

## 処理の流れ

1. `choco install tesseract` の直後に `tools/ci/ensure_tesseract_eng.ps1 -OcrPath $ocr` を呼びます。
2. スクリプトは `tesseract --list-langs` を実行し、`eng` の完全一致行があるかを見ます。
3. 無ければ固定版の `eng.traineddata` を SHA256 照合して配置し、再確認します（Issue #1169 で `--force` の再インストールから変更）。
   - 取得元は主（raw.githubusercontent.com）と予備（cdn.jsdelivr.net、同じ commit）の2つです。主が失敗（503 など）または SHA256 不一致の時だけ予備を試します。どちらも SHA256 が一致しなければ配置しません。
   - 取得の総上限は `-TotalTimeoutSec`（既定 480 秒）です。主と予備で共有します。choco 導入の上限 480 秒と合わせて、`language-ci.yml` の job（20 分）の時間内に収めます。
   - `language-ci.yml` と `windows-long-comparison.yml` は同じ `actions/cache`（同じ版・同じキー）で、SHA256 検証済みの取得物を復元してから確認します（PR #1189 の windows-long 側の設定を language-ci 側へ揃えた）。
4. それでも無ければ、`tessdata/eng.traineddata` が使えないことを示すメッセージで throw して終了コード1にします。

## 制約

- 2か所の同じ処理を1つのスクリプトにまとめています。既存の `Comparison OCR executable` の検査はそのまま残しています。
- 取得元ごとの curl 再試行（503 など一時障害と途中切断）と上限は、スクリプト冒頭のコメントに書いてあります。choco の再試行は Issue #1169 の設計を参照します。
- 確認方法: `tests/test_tesseract_eng_check_workflow.py` が偽の `tesseract` と `file://` の取得元で、配置・キャッシュ・予備への切替え・不一致時の失敗を確かめます。ネットワークは使いません。
- 未確認: 実際の CI で主の 503 が起きた時に予備で成功するか、キャッシュ復元の効果は、CI の実行で確かめるまで未確認です。

## 未決事項

- なし。
