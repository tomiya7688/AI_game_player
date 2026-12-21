# Issue #1023 2048 起動失敗時にブラウザの stderr と NetLog を保存する

- Spec-Status: READY
- Depends-On: #1019（描画準備待ち。PR #1020 でマージ済み）
- Decision-Gaps: なし（保存先・上限・有効条件は本書で決定）
- Parent: #795（Windows 長枠比較）

## 要約

- 目的: Windows 計画比較の起動失敗（窓が見つからない）で、ブラウザが local server に届いたかを CI の artifact で確定する。
- 状態: 設計確定。実装は未着手。
- 最終確認日: 2026-12-15
- 関連: #1023（本件）、#1019、PR #1020、run 49345223256（seed 481 の失敗）

## 賢者ミスクへの寄与

賢者ミスクの本体（判断・操作）は変えません。比較の計測基盤の診断を補い、起動失敗の原因を特定できるようにします。判断の遅延やメモリの増加は生じません（opt-in 時だけ、上限つきで保存します）。

## 背景と目的

main の seed 481（run 49345223256）で、cycling は成功しましたが、baseline と planner は「2048 の窓が見つからない」で失敗しました。保存された窓の画像は、タイトルが `127.0.0.1/` のままの読込中の白画面でした。起動ごとのページ応答数（`game_page_http_200=0, game_page_http_other=0`）も 0 件です。

つまり、ブラウザが local server にページを要求できていないか、要求しても応答が届いていません。現在の診断は「サーバーが応答を生成したか」しか記録しないため、ブラウザ側の理由を区別できません。

## 現状調査

- `tools/reference_game_2048_launcher.py` の `BrowserWindowSession.start` は、ブラウザを `subprocess.Popen` で起動します。stdout と stderr は `DEVNULL` です。
- 起動引数には `--app=<url>`、`--user-data-dir=<一時プロファイル>` などがあります。ログの引数はありません。
- 起動失敗時は `StartupFailureEvidence.save` が `startup-failure-*/` に `manifest.json` と窓の画像を保存します。その後、`close()` がプロファイルを削除します。
- `post_failure_render_diagnostics` は、CDP 用の `--remote-debugging-port` を付ける既存の opt-in です。今回の変更とは独立です。
- CI の artifact（`windows-planning-comparison-<seed>`）は、比較の出力ディレクトリ全体を含みます。そのため、startup-failure ディレクトリに置いたファイルは追加設定なしで保存されます。

## 代替案と不採用理由

- CI ワークフローに新しいステップを足す: 既存の artifact で足りるため不採用。
- ブラウザを常にデバッグポートで起動する: 既定の経路にデバッグポートを持つことになるため不採用（既存の方針に反する）。
- 成功時もログを保存する: 容量と処理時間が増えるため不採用。失敗時だけ保存する。

## 成果物

- `tools/reference_game_2048_launcher.py`:
  - `BrowserWindowSession.start` で、診断 opt-in 時に次の起動引数を付ける: `--enable-logging=stderr`、`--v=1`、`--log-net-log=<プロファイル内の netlog.json>`。
  - stderr は `<プロファイル内の browser-stderr.log>` へ書く。
  - 起動失敗時、`failure_evidence.save` の直後に、2 つのファイルを startup-failure ディレクトリへコピーする。
- `tests/`: 追加する単体試験（下記テスト節）。
- 生成物: `generated/repo_map.json` は整形と生成コマンドで更新する。

## 入出力

- 入力: 既存の `save_browser_diagnostics`（CI の `--save-browser-diagnostics`）。新しい入力は追加しない。
  - 起動失敗時のログを保存するには、--save-failure-evidence も必要です。保存器がないと複製は行われず、その後の close() が一時プロファイルを削除します。
- 出力（失敗時のみ）: startup-failure ディレクトリ内の
  - `browser-stderr.log`: 末尾 256 KiB まで。
  - `netlog.json`: 先頭 8 MiB まで。
- 上限を超えた場合は、切り詰めを示す行を manifest に残す（`browser_logs` キーに、各ファイルのバイト数と切り詰めの有無を記録する）。
- ログはブラウザが出力したものを加工せず保存する。
  - NetLog はブラウザの通信イベントを記録します。ローカル server 以外への通信も記録され得るため、外部の URL が含まれることがあります。
  - ログは一時プロファイル内に作られ、失敗時にだけ証跡フォルダへ複製されます。成功時には保存しません。
  - 複製されたログは CI の artifact になり、GitHub の保存領域に置かれます。秘密・認証情報・利用者の非公開データを、起動引数や通信に含めないでください。

## 手順

1. `BrowserWindowSession.start` の起動前に、`self._profile` 配下のパスを決める。
2. 診断 opt-in（`post_failure_render_diagnostics` が真）のときだけ、起動引数を追加する。
   - 追加する引数: `--enable-logging=stderr`、`--v=1`、`--log-net-log=<netlog.json>`。
3. stderr を `DEVNULL` から `browser-stderr.log` のファイルへ変える。ハンドルは子プロセスの終了後に閉じる。
4. 起動失敗時、`failure_evidence.save` の後に、2 つのファイルを manifest と同じディレクトリへ上限つきでコピーする。コピーの失敗は元の起動失敗を置き換えない（既存の方針と同じ）。
5. 成功時は何も保存しない。プロファイルは従来どおり削除する。

## テスト

- 単体（決定論的・ネットワーク不要）: opt-in 無効のとき、起動引数に `--log-net-log` と `--enable-logging` が含まれないこと。
- 単体: opt-in 有効のとき、引数に 3 つが含まれ、stderr のファイルが開かれること（Popen は fake で置き換える）。
- 単体: コピーは上限を守る。上限超過時は切り詰めを manifest に記録する。
- 単体: コピーが失敗しても、元の起動例外が保たれること。
- 既存: `tests/test_compare_2048_page_readiness.py` などの起動関連の試験が通ること。
- CI: 次の main の Windows 計画比較で、失敗時に `browser-stderr.log` と `netlog.json` が artifact に入ることを確認する（失敗が再現した場合）。

## 完了条件

- 上のテストが通る（unittest の終了コード 0）。
- 整形（ruff）と generate_docs --check が終了コード 0。
- 設計書の検査（Check-Docs）が終了コード 0。
- PR の CI が通り、マージされる。

## 範囲外・残件

- 起動失敗の根本原因の修正は、このログを見てから別 Issue で扱う。
- NetLog の中身の解析（どの要求が届かなかったか）は、失敗が再現した後に行う。
