# Issue #447 v1とInferenceTask v2の変換の検証記録

- 目的: v1の判断の要求・応答と#525の判断契約を、v2と意味を変えずに往復できるかを確かめます。
- 状態: 自動試験に合格しました。性能は測定していません。
- 最終確認日: 2026-12-28
- 関連: [設計](../design/issue-447-inference-task-v2.md)

## データと方法

- データ: `schemas/inference_provider/v1/examples/`の判断の要求・応答と、偽Providerの固定の結果です。
- 環境: Windows 10、CPUのみ。ネットワーク・GPU・OS入力は使いません。
- 実行: `PYTHONPATH="src;.;tests" python -m unittest tests.test_inference_v1_bridge`

## 結果

- 15件の試験が合格しました。うち5件はPR #1190のレビュー指摘の再発防止です。修正前は失敗することを確かめました。
- v1の要求の往復で変わる項目は、整数の`turn_id`が文字列になる点だけでした。
- 変換後のv1の要求・応答は、v1のJSON Schemaに適合しました（`jsonschema` 4.26.0）。

## 考察

実VendorのAdapterと実モデルでの確認はしていません。偽Providerは契約の形だけを確かめます。
