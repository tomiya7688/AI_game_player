# Capability DiscoveryとTask/Result Boundary Validatorの試験記録（#523）

## 結論

InferenceTask v2の能力宣言（`inference_capability/v2`）、送信前の検査、受信後の検査、Providerの決定論的な選択を、fakeの宣言と合成の要求・結果による試験35件で検査しました。試験はすべて通りました。実Provider・Remote・GPUへの接続や性能は未測定です。

## 条件

- 日付: 2026-12-27
- 環境: Windows 10、Python 3.14、ruff 0.15.22（`pyproject.toml`の固定版）。
- 入力: 試験の中で作るfakeの宣言・合成の要求・合成の結果だけです。ネットワーク・GPU・時計・実ゲームは使っていません。
- 対象: `src/ai_game_player/inference_capability_v2.py`、`tests/test_inference_capability_v2.py`。#522・#525の型は変更していません。

## 実行

| コマンド | 結果 |
|---|---|
| `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m unittest tests.test_inference_capability_v2` | 35件 OK |
| `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m unittest tests.test_inference_task_v2 tests.test_decision_provider_contract` | 52件 OK（既存の#522・#525の回帰） |
| `ruff check`（変更した2ファイル） | All checks passed |
| `ruff format --check`（変更した2ファイル） | 2 files already formatted |

## 試験の内訳

- 宣言: roundtrip（`allow_nan=False`）、未知の版・未知の項目・必須項目の欠落・未知の列挙・不正なtask kind、標準のtask kindと出力型の矛盾、座標系の不一致、bool・NaNの数値の拒否、未知のマスク形式。
- 送信前: 能力不足（task kind・出力型・入力・media type）、上限超過（入力・候補・テキスト・期限）、期限がp95より短い場合、古い世代（stale binding）、GPUの既定拒否、privacy区分の宣言外、Remoteでのlocal_onlyの拒否（許可があっても）、Remoteの明示許可の既定拒否。
- 選択: 決定論的な並び、理由の保持、全滅時に不適合なProviderへ落ちないこと、宣言の重複の拒否、宣言が無い時に空になること。
- 受信後: #522の検査が先に働くこと、Provider不一致、宣言外の出力型（領域の暗黙の昇格の拒否）、宣言外のマスク形式、件数・次元の上限、結果の遅延、古いframeの結果。
- Actionへの経路: 分類・検出・埋め込み・テキストの結果に`as_candidate_result`も`to_action_decision`も無いこと。

## 未確認・未実施

- 性能（検査の所要時間）は測定していません。
- 実Providerへの接続、Pipelineへの配線（#526）は未実施です。
- Remote Consentの本体（#226）、ResourceRefの本体（#448）、Routerによる選択（#161）は未実装で、本PRは許可の注入と決定論的な互換判定だけです。
- 結果へのprivacy区分の付与は#522に項目が無いため検査していません。

設計: [issue-523-capability-discovery.md](../design/issue-523-capability-discovery.md)。
