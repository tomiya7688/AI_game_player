# Issue #267 設計: Dependency Audit / SBOM（最初のスライス: 依存インベントリ）

- Spec-Status: 最初のスライスのみ実装中。脆弱性DB照会・SBOM出力・リリース接続は未実装。
- 最終確認日: 2026-12-25
- Parent: #90（Supply Chain）。関連: #112、#228（License inventory連携）、#125。
- 既存の土台: #114 の `tools/python_security_check.py`（pip-audit報告の評価と `dependency_audit.mode`）、#514 の `requirements/python-trust-constraints.txt`。

## 1. 目的

多言語・runtime・model の依存が増えると手作業の追跡では漏れが出る。リポジトリ内の宣言と lock ファイルから依存を機械的に一覧化し、後続の脆弱性検査・SBOM・License 検査の共通入力にする。

## 2. 最初のスライスの範囲

- 入力: リポジトリ内のファイルだけ（ネットワークに接続しない）。
  - Python: `pyproject.toml` の `[project].dependencies` と `[project.optional-dependencies]`。`requirements/*.txt` と `tools/*requirements*.txt` の `name==version` 行。
  - Rust: `core/rust/Cargo.lock` の `[[package]]`（名前・版・source）。直接依存は `core/rust/Cargo.toml` の `[dependencies]` で印を付ける。
  - Native: `native/CMakeLists.txt` の `find_package` / `FetchContent_Declare`（現時点では0件を正しく出す）。
  - License: `THIRD_PARTY_NOTICES.md` の「Rust crates」表から、名前と版が一致した行だけ採用する。それ以外は `unknown`。
- 出力: 決定論的な JSON（キー順・並び順を固定、時刻・絶対パス・利用者名を含めない）。標準出力、または `--output` で指定したファイルへ書く。
- 実行: `python tools/dependency_inventory.py [--repo-root <dir>] [--output <file>]`。

## 3. 出力の形

```json
{
  "schema_version": 1,
  "dependency_count": 0,
  "dependencies": [
    {
      "ecosystem": "python|rust|native",
      "name": "Pillow",
      "version": "18.0.0 または null",
      "version_spec": "宣言された制約（未固定は空文字）",
      "scope": "runtime|optional:<extra>|requirements|constraint|direct|transitive|declared",
      "source": "リポジトリ相対パス",
      "license": "SPDX風の文字列、不明は unknown",
      "license_source": "THIRD_PARTY_NOTICES.md、または unknown"
    }
  ]
}
```

- 並びは `(ecosystem, name, version, source)` の昇順。同じ依存が複数の宣言に現れても、宣言ごとに1行にする。
- `version` が決められない（範囲指定のみ）場合は `null` にし、推測で埋めない。

## 4. 処理の流れ

1. リポジトリ根を決める（引数、既定はこのスクリプトの親の親）。
2. 各 source を読む。ファイルが無ければその source は0件として扱い、一覧に「未検出」を出さない。
3. 形式に合わない行は、行番号つきの `ValueError` で終了コード2にする（黙って捨てない）。
4. 並べ替え・JSON化して出力する。

## 5. テスト

- `tests/test_dependency_inventory.py`（unittest、Python 3.10 と 3.14 の両方で実行。skip は使わない）。
  - 一時ディレクトリに作った合成 source で、Python/Rust/native/notices の解析を検証する。
  - 実リポジトリに対し、`serde` 1.0.230 が Rust 直接依存として License 付きで出ること、`pyproject.toml` の `Pillow` が optional の `ocr` と `spd` として出ることを確認する。
  - 出力が決定論的（2回の実行で同一バイト列）であること。
  - 形式エラーが終了コード2になること。
- 実行: `PYTHONPATH="src;." PYTHONUTF8=1 python -m unittest tests.test_dependency_inventory`。
- scope の意味: `runtime`（pyproject の dependencies）、`optional:<extra>`（optional-dependencies の各 extra）、`requirements`（requirements/・tools/ の固定版ファイル）、`constraint`（制約ファイル。下限のみで依存を増やさない）、`direct` / `transitive`（Cargo.lock。直接依存は Cargo.toml の dependencies 系に名前がある）、`declared`（native の CMake 宣言）。

## 6. 制約

- 標準ライブラリだけで動かす。`tomllib` は Python 3.11 以降のため使わず、対象ファイルの決まった形だけを読む小さな解析器にする。
- 3.10 の CI で動くこと。
- ネットワーク送信なし。個人情報（利用者のパス・メール）を出力しない。

## 7. 残件（このスライスでは実装しない）

- 脆弱性DBの照会（pip-audit / cargo-audit 等）と severity policy。既存の `dependency_audit.mode`（`advisory` / `blocking`）へ接続する。
- SBOM 形式（CycloneDX か SPDX）の生成と release artifact への添付。
- License の完全な判定（#228）。Python 側の License は現在すべて `unknown`。
- 推移的依存の Python 側（lock 無し）。
- GitHub Actions の pinning、外部モデルのマルウェア検査は非対象。
- ワークフローやリポジトリ設定の変更は今回行わない。

## 8. 未決事項

- SBOM の正式形式（CycloneDX 1.6 か SPDX 2.3）は次スライスで決める。
- pip-audit の実行環境（専用の依存セット）は `tools/python_security_requirements.txt` の方針に合わせる。
