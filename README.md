# AI Game Player

ゲーム画面を見て、次の操作を自分で選び、結果を確かめる実験用のゲームプレイヤーです。**現在は開発版です。** どんなゲームでも自律的に攻略できる完成品ではありません。

> **スローガン：このアプリは、世界で最も人間に近いゲームプレイヤーである賢者ミスクを作ることが目的です。**

賢者ミスクは、利用者の代行マクロではありません。ゲームを自分で遊ぶ独立したPlayerです。詳しくは[根本目標](doc/根本目標.md)を読んでください。

## 現在できること

- 起動中のWindowsの一覧を取得し、対象ウィンドウを選べます。
- 対象の画面を取得し、文字認識（OCR）と画像から操作候補を探せます。
- 規則（Rule）または Ollama で、候補から次の操作を選べます。
- 実入力を送らない確認運転（dry-run）、1ステップ実行、連続実行ができます。
- 停止し、判断と結果の記録を残せます。

「入力を送れたこと」と「ゲーム内で成果が出たこと」は別です。次の画面を観測して確かめます。

## クイックスタート（Windows）

公開済みのRelease・インストーラーは、現時点でありません。ソースから起動します。

1. Python 3.10 を入れ、`py -3.10 --version` が動くことを確認します。
2. このリポジトリを取得します。
3. リポジトリの直下で `run_ai_game_player.bat` を実行します。

PowerShellから起動する場合は、次のとおりです。

```powershell
$env:PYTHONPATH = "src;."
py -3.10 -m ai_game_player
```

標準の判断は、ローカルの規則です。Ollama は不要です。OCRを使う場合だけ、任意の依存（Pillow、pytesseract）と Tesseract が要ります。

## GUIの初回操作

1. 対象のゲームを起動します。
2. 「一覧更新」を押し、「対象ウィンドウ」でゲームを選びます。
3. 「画面取得（Windows）」を押します。
4. 「Automation候補JSON」は任意です。不要なら `[]` のままにします。
5. 「実入力を許可」がOFFであることを確認してから、「1ステップ判断（操作は実行しない）」か、実入力がOFFの状態での実行（dry-run）を試します。
6. 結果を確認します。問題がなければ、必要なときだけ「実入力を許可」をONにします。

**起動時に、「実入力を許可」のチェックと対象ウィンドウを必ず確認してください。** 初期設定の実入力はOFFです。ただし、以前に許可した状態は保存され、次の起動で復元されることがあります。

## 操作と安全

- 入力方式は `window_message`（既定）と `mouse` です。ゲームがWindowsメッセージを無視する場合は `mouse` が必要です。`mouse` は対象ウィンドウが前面にある必要があります。
- 停止の入り口は、停止ボタン、`Esc`、`F12`、連続実行中の手動マウス移動です。
- `Esc` は、このアプリにフォーカスがあるときだけ使えます。マウス移動による停止は連続実行中だけです。
- **停止が即時に効くとは保証しません。** すでに送られた入力は取り消せません。
- 停止後は「再開」を押すまで、新しい判断や連続実行は始まりません。ゲーム操作は自動では始まりません。

安全の仕組みは[安全の説明](doc/guide/safety.md)を読んでください。

## Ollama は任意です

- モデルの同梱や自動取得は、未実装です。使う場合は、利用者が `ollama serve` を起動し、モデルを取得します。
- 外部の Endpoint を指定すると、画面由来の状態、候補、目的、履歴が相手へ送られます。HTTPは暗号化されません。送信先と管理者を確認してください。
- 「モデル」欄の名前は初期値です。そのモデルが必ず動くという意味ではありません。

## 対応範囲と制約

- 対象はWindowsです。
- OCRは任意の依存です。入っていなければ使えません。
- 候補が足りない場合は、操作を拒否します。
- ゲームを問わず攻略を完了できるわけではありません。
- Windows実機・実ゲームでの動作は、環境ごとの確認が必要です。
- 配布版と、Qt/Rust による恒久構成は未実装です。現在はTkinter/Pythonです。[移行方針](doc/architecture/qt_rust_migration.md)は目標です。
- Shattered Pixel Dungeon への接続はLinux専用で、Windowsでは使えません。

現在の機能は[現在の機能と制約](key_info.md)、実装状況は[場所ごとの実装状況](doc/guide/implementation_status.md)で確認できます。

## よくあるトラブル

| 症状 | 確認すること |
|---|---|
| 起動しない | `py -3.10 --version` を確認します。`run_ai_game_player.bat` をリポジトリ直下で実行します。 |
| 対象が一覧にない | ゲームを起動してから「一覧更新」を押します。 |
| 候補が出ない・拒否される | 画面取得をやり直します。OCR依存の有無を確認します。候補欄は `[]` でも使えます。 |
| 入力が効かない | 入力方式を `mouse` に切り替えます。ゲームを前面にします。実入力の許可を確認します。 |
| Ollama に接続できない | `ollama serve` が動いているか、Endpoint とモデル名を確認します。 |

## 詳しい資料

- [初めて読む人向けの日本語案内](doc/guide/README.md)
- [用語集](doc/guide/terms.md)
- [1.0受入れ・配布方針](doc/release_1_0.md)
- 利用条件は [LICENSE](LICENSE)、[素材の扱い](ASSET_LICENSES.md)、[第三者の権利表記](THIRD_PARTY_NOTICES.md)で確認してください。[ライセンス設計の理由](doc/licensing_rationale.md)と[ライセンスの意図](LICENSE_INTENT.md)は説明文です。

## 開発に参加する方へ

[AGENTS.md](AGENTS.md)、[Contributing](.github/CONTRIBUTING.md)、[Python実装の索引](src/ai_game_player/README.md)、[設計の入口](doc/architecture/README.md)、[参加領域とレビュー先](doc/contributor/subsystem_ownership_map.md)、[セキュリティ脅威モデル](doc/security/threat_model.md)、[クラス図](doc/class_diagram.mmd)、[シーケンス図](doc/sequence_diagram.mmd)、[評価指標](doc/評価指標機能説明書.md)、[Inference Provider設計](doc/architecture/inference_provider_api.md)、[独立テストゲーム](tools/test_games/README.md)から読めます。テストは `py -3.10 -m unittest discover -s tests -v`、完了チェックは `finish_task.bat`（設計は[こちら](doc/design/finish-task-shell.md)）です。
