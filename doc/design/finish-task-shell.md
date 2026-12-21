# Unix向け完了チェック

## 賢者ミスクへの寄与

開発者がLinuxでも一連の完了チェックを実行でき、ミスク本体の変更を品質検査した上で共有しやすくする。これは開発フローの改善であり、プレイヤーの能力そのものを検証するものではない。

## 目的と対象

Windows用 `finish_task.bat` と同じ完了チェックをLinux・macOS等から実行する。`finish_task.sh` はbashと `python3`、Git、および既存の開発依存を使用し、追加のゲーム実行時依存を持たない。Windowsの動作や `finish_task.bat` 自体は変更しない。

## 入出力と処理

呼び出し元の場所にかかわらずスクリプトのあるリポジトリ直下に移動し、`PYTHONPATH=src:.` を子プロセスに渡す。Linux向けの既存スクリプトにあるtkinterの事前確認を維持する。batと同じ順序で生成文書、指定ファイルのruff format、ruff、mypy、coverage unit testとレポート、compileall、設計目的、bug、runtime boundary、性能、workflow security、ruleset、差分、状態を確認する。coverage出力先も同じ。いずれかのコマンドが失敗したら終了コード1で直ちに停止する。成功時は0。コマンドは引数として実行し、文字列の再評価を行わない。

実行は開発依存を有効にした上で `./finish_task.sh`。`origin/main` の参照が設計目的チェックに必要。既存の `format_code.sh` を使い、batにチェックを追加・変更した際はshellと対応テストも同時に更新する。

## 検証と限界

`tests/test_finish_task_shell.py` は模擬コマンドを使い、順序、引数、作業ディレクトリ、環境、停止を検査する。模擬成功は実際の各チェックの成功を意味しない。実環境での実行結果を別途報告する。OS固有のテスト結果は異なり得るため、Linuxで成功してもWindowsのCI・実機検証の代わりにはならない。

最終確認: 2026-12-20。
