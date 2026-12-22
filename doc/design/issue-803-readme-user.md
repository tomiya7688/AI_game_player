# Issue #803 ルートREADMEを利用者向けの導入・操作・制約案内に刷新する

- Spec-Status: READY
- Depends-On: なし（文書のみ。実装・CI・Safety設定は変更しない）
- Decision-Gaps: なし（構成はIssue #803の9節を採用。開発者向け情報は最後の節へ縮小し、リンクで残す）
- Parent: #803

## 要約

- 目的: GitHubで初めてREADMEを開いた利用者が、何をするアプリか、今どこまで動くか、どう安全に起動するかを一読で把握できるようにする。
- 状態: 実装済み（READMEの再構成）。Windows実機での起動確認は未実施（Unverified）。
- 最終確認日: 2026-12-21
- 関連: #803、#801（設計資料リンクの追記）、#596、`doc/guide/README.md`、`doc/guide/safety.md`、`doc/guide/implementation_status.md`

## 現状

旧READMEは、早い段階でソース構造・設計・テスト・Providerの契約・配布方針を並べていました。利用者向けの初回操作は短い文に圧縮されていました。

## 目的

- 現在は開発版であり、汎用的なゲーム自律攻略の完成品ではないと明示する。
- 現在のTkinter/Pythonでの起動と、将来目標のQt/Rustネイティブ配布・モデル同梱1.0を区別する。
- 開発者向けの情報は削除せず、最後の「開発に参加する方へ」からリンクで辿れるようにする。

## 構成

README.mdの節は次の順です。順番も受入条件です。

1. 製品の説明と開発版の明示
2. 現在できる操作
3. Windows向けクイックスタート（公開Releaseなし、Python 3.10、`run_ai_game_player.bat`、標準はOllama不要）
4. GUIの初回操作
5. 操作と安全（`window_message`と`mouse`、停止方法、実入力の保存状態）
6. Ollamaは任意
7. 対応範囲と制約
8. よくあるトラブル
9. 詳細資料・ライセンス、開発に参加する方へ

事実の根拠は次のとおりです。

- 起動: `run_ai_game_player.bat`（`py -3.10 -m ai_game_player`）
- 入力方式の既定: `src/ai_game_player/config.py`（`window_message`）
- OCR: `pyproject.toml`の任意依存`ocr`（Pillow、pytesseract）
- 停止・保存状態: `doc/guide/README.md`、`doc/guide/safety.md`

## 受入条件

- 全相対リンクが実在する。
- 実装済みと将来設計、RuleとOllama、dry-runと実入力を混同しない。
- READMEのみを変更し、実装・CI・Safety設定を変更しない。
- `Check-Docs.ps1`、`tools/check_design_purpose.py`、`tools/generate_docs.py --check`が終了コード0。

## 賢者ミスクへの寄与

本件は文書の変更で、判断機の挙動は変えません。ただし、利用者が「AIが自分でゲームを遊ぶ」ものを、実入力の許可・停止・制約を理解した上で試せるようになります。入力が人の代行マクロではなく、Player自身の判断として扱われることと、実入力が安全境界を通ることを利用者に正しく伝えます。

## 残件

- Windows実機でのpy 3.10起動とGUI操作は、この作業では確認していません（Unverified）。
- #801の設計資料リンクの統合状況は、PR作成時に再取得して差分を調整します。
