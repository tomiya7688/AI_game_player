"""依存インベントリ（Issue #267）の試験。

実リポジトリの宣言と、一時ディレクトリに作った合成ファイルの両方で確かめる。
skip は使わない。Python 3.10 でも動くこと。
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tools import dependency_inventory as inventory

REPO_ROOT = Path(__file__).resolve().parents[1]


# {"責務": "試験用の合成ファイルを一時ディレクトリに書く。", "処理": ["親ディレクトリを作る", "UTF-8 で書く"], "引数": {"root": "一時ディレクトリの根", "rel": "相対パス", "text": "書く本文"}, "戻り値": []}
def _write(root: Path, rel: str, text: str) -> None:
    """一時ディレクトリに UTF-8 のファイルを作る。

    root: 一時ディレクトリの根。rel: 相対パス。text: 本文。
    """
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# {"責務": "出力の依存一覧から名前と出所が一致する1件を探す。", "処理": ["一致する件を集める", "ちょうど1件であることを確かめて返す"], "引数": {"deps": "依存の辞書の一覧", "name": "依存名", "source": "出所"}, "戻り値": "一致した依存の辞書", "エラー": {"AssertionError": "0件または2件以上"}}
def _find(deps: list[dict], name: str, source: str) -> dict:
    """名前と出所で依存を1件探す。

    deps: 依存の辞書の一覧。name: 依存名。source: 相対パス。
    """
    hits = [d for d in deps if d["name"] == name and d["source"] == source]
    assert len(hits) == 1, (name, source, hits)
    return hits[0]


# {"責務": {"RealRepositoryTest": "実リポジトリの宣言から作った依存インベントリを確かめる試験群。"}, "フィールド": {}}
class RealRepositoryTest(unittest.TestCase):
    """実リポジトリの宣言から依存インベントリを作る試験。"""

    # {"責務": "実リポジトリの既知の宣言が正しい scope と License で出ることを確かめる。", "処理": ["インベントリを作る", "optional の Pillow が ocr と spd の2件あることを確かめる", "requirements の bandit の固定版を確かめる", "Rust 直接依存 serde の License を確かめる", "ローカル package が入っていないことを確かめる"], "引数": {}, "戻り値": []}
    def test_real_repository_declarations_are_listed(self) -> None:
        """実リポジトリの pyproject・requirements・Cargo.lock・notices を読めること。"""
        data = inventory.build_inventory(REPO_ROOT)
        deps = data["dependencies"]
        scopes = {d["scope"] for d in deps if d["name"] == "Pillow"}
        self.assertEqual(scopes, {"optional:ocr", "optional:spd"})
        bandit = _find(deps, "bandit", "tools/python_security_requirements.txt")
        self.assertEqual(bandit["version"], "1.9.4")
        serde = _find(deps, "serde", "core/rust/Cargo.lock")
        self.assertEqual(serde["scope"], "direct")
        self.assertEqual(serde["license"], "MIT OR Apache-2.0")
        self.assertEqual(serde["license_source"], "THIRD_PARTY_NOTICES.md")
        names = {d["name"] for d in deps if d["ecosystem"] == "rust"}
        self.assertNotIn("ai-game-player-core", names)

    # {"責務": "出力の決定性と並び順を確かめる。", "処理": ["2回作って JSON を比べる", "並びのキーを比べる"], "引数": {}, "戻り値": []}
    def test_output_is_deterministic_and_sorted(self) -> None:
        """2回の実行で同じ JSON になり、並びが (ecosystem, name, version, source) の昇順であること。"""
        first = json.dumps(inventory.build_inventory(REPO_ROOT), ensure_ascii=False)
        second = json.dumps(inventory.build_inventory(REPO_ROOT), ensure_ascii=False)
        self.assertEqual(first, second)
        deps = json.loads(first)["dependencies"]
        keys = [
            (d["ecosystem"], d["name"], d["version"] or "", d["source"]) for d in deps
        ]
        self.assertEqual(keys, sorted(keys))

    # {"責務": "出力に絶対パスや利用者の場所を含めないことを確かめる。", "処理": ["出力の全 source を見る", "絶対パスでないことを確かめる", "リポジトリの絶対パスの文字列が無いことを確かめる"], "引数": {}, "戻り値": []}
    def test_output_has_no_absolute_paths(self) -> None:
        """出力に利用者のパスや絶対パスが入らないこと。"""
        text = json.dumps(inventory.build_inventory(REPO_ROOT), ensure_ascii=False)
        self.assertNotIn(str(REPO_ROOT), text)
        for dep in json.loads(text)["dependencies"]:
            self.assertFalse(Path(dep["source"]).is_absolute(), dep["source"])
            self.assertNotIn("\\", dep["source"])


# {"責務": {"SyntheticSourceTest": "一時ディレクトリの合成ファイルで各解析器を確かめる試験群。"}, "フィールド": {}}
class SyntheticSourceTest(unittest.TestCase):
    """一時ディレクトリの合成ファイルで各解析器を確かめる試験。"""

    # {"責務": "宣言が無いリポジトリで0件を返すことを確かめる。", "処理": ["空の一時ディレクトリを作る", "インベントリを作る", "件数が0であることを確かめる"], "引数": {}, "戻り値": []}
    def test_empty_repository_has_no_dependencies(self) -> None:
        """宣言が無ければ0件になること（未検出を推測で埋めない）。"""
        with tempfile.TemporaryDirectory() as tmp:
            data = inventory.build_inventory(Path(tmp))
        self.assertEqual(data["dependency_count"], 0)
        self.assertEqual(data["dependencies"], [])

    # {"責務": "pyproject の TOML 配列の読み取りを確かめる。", "処理": ["複数行の dependencies を読む", "コメントと角括弧つきの extras を読む", "マーカーを捨てる", "optional の名前ごとに scope を付ける"], "引数": {}, "戻り値": []}
    def test_pyproject_arrays_comments_and_markers(self) -> None:
        """pyproject の複数行配列、コメント、extras、マーカーを正しく読むこと。"""
        text = (
            "[project]\n"
            'name = "x"\n'
            "dependencies = [\n"
            "  # 実行時の依存\n"
            '  "requests>=2.31",\n'
            "  \"colorama==0.4.6 ; sys_platform == 'win32'\",\n"
            "]\n"
            "\n"
            "[project.optional-dependencies]\n"
            'dev = ["jsonschema[format]==4.26.0", "ruff==0.15.22"]\n'
            'ocr = ["Pillow"]\n'
            "\n"
            "[tool.other]\n"
            'x = ["not-a-dependency"]\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp), "pyproject.toml", text)
            deps = inventory.parse_pyproject(
                Path(tmp) / "pyproject.toml", "pyproject.toml"
            )
        by_name = {(d.name, d.scope): d for d in deps}
        self.assertEqual(by_name[("requests", "runtime")].version_spec, ">=2.31")
        self.assertIsNone(by_name[("requests", "runtime")].version)
        colorama = by_name[("colorama", "runtime")]
        self.assertEqual(colorama.version, "0.4.6")
        self.assertEqual(colorama.version_spec, "==0.4.6")
        self.assertEqual(by_name[("jsonschema", "optional:dev")].version, "4.26.0")
        self.assertEqual(by_name[("Pillow", "optional:ocr")].version_spec, "")
        self.assertNotIn("not-a-dependency", {d.name for d in deps})

    # {"責務": "単一引用符の TOML 文字列が依存として取りこぼされないことを確かめる。", "処理": ["単一引用符と二重引用符を混ぜた配列を読む", "末尾カンマを許すことを確かめる", "依存が1件も欠けないことを確かめる"], "引数": {}, "戻り値": []}
    def test_pyproject_single_quoted_strings_are_read(self) -> None:
        """単一引用符の requirement も二重引用符と同じく依存1件として読むこと。"""
        text = (
            "[project]\n"
            "dependencies = ['requests>=2', \"rich==13.7.1\"]\n"
            "\n"
            "[project.optional-dependencies]\n"
            "dev = [\n"
            "  'ruff==0.15.22',\n"
            "  'jsonschema[format]==4.26.0',\n"
            "]\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp), "pyproject.toml", text)
            deps = inventory.parse_pyproject(
                Path(tmp) / "pyproject.toml", "pyproject.toml"
            )
        by_name = {(d.name, d.scope): d for d in deps}
        self.assertEqual(len(deps), 4)
        self.assertEqual(by_name[("requests", "runtime")].version_spec, ">=2")
        self.assertEqual(by_name[("rich", "runtime")].version, "13.7.1")
        self.assertEqual(by_name[("ruff", "optional:dev")].version, "0.15.22")
        self.assertEqual(by_name[("jsonschema", "optional:dev")].version, "4.26.0")

    # {"責務": "読めない配列の要素や値があるとき、黙って飛ばさず InventoryError にすることを確かめる。", "処理": ["三重引用符・裸の名前・表・数値の要素を作る", "各場合で InventoryError になることを確かめる"], "引数": {}, "戻り値": []}
    def test_pyproject_unreadable_array_items_raise(self) -> None:
        """三重引用符、裸の名前、インラインテーブル、数値の要素はエラーになること。"""
        cases = [
            '[project]\ndependencies = """\nrequests\n"""\n',
            "[project]\ndependencies = [requests]\n",
            '[project]\ndependencies = [{ name = "x" }]\n',
            "[project]\ndependencies = [1]\n",
            '[project]\ndependencies = ["a\\"b"]\n',
        ]
        for text in cases:
            with self.subTest(text=text):
                with tempfile.TemporaryDirectory() as tmp:
                    _write(Path(tmp), "pyproject.toml", text)
                    with self.assertRaises(inventory.InventoryError):
                        inventory.parse_pyproject(
                            Path(tmp) / "pyproject.toml", "pyproject.toml"
                        )

    # {"責務": "依存の配列が配列でない値を、黙って飛ばさずエラーにすることを確かめる。", "処理": ["dependencies が文字列の場合を作る", "extras が文字列の場合を作る", "各場合で InventoryError になることを確かめる"], "引数": {}, "戻り値": []}
    def test_pyproject_non_array_dependency_values_raise(self) -> None:
        """dependencies や extras の値が配列でなければエラーになること。"""
        cases = [
            '[project]\ndependencies = "requests"\n',
            '[project.optional-dependencies]\nocr = "Pillow"\n',
        ]
        for text in cases:
            with self.subTest(text=text):
                with tempfile.TemporaryDirectory() as tmp:
                    _write(Path(tmp), "pyproject.toml", text)
                    with self.assertRaises(inventory.InventoryError):
                        inventory.parse_pyproject(
                            Path(tmp) / "pyproject.toml", "pyproject.toml"
                        )

    # {"責務": "引用符つきの extras 名を読み、[[ ]] の表でテーブルが区切られることを確かめる。", "処理": ["二重引用符の extras キーを読む", "[[tool.x]] の配列が extras に混ざらないことを確かめる"], "引数": {}, "戻り値": []}
    def test_pyproject_quoted_extra_key_and_array_of_tables_boundary(self) -> None:
        """引用符つきの extras 名を読み、[[ ]] の後の配列を依存に混ぜないこと。"""
        text = (
            "[project.optional-dependencies]\n"
            '"dev-tools" = ["ruff==0.15.22"]\n'
            "\n"
            "[[tool.x]]\n"
            'lint = ["not-a-dependency"]\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp), "pyproject.toml", text)
            deps = inventory.parse_pyproject(
                Path(tmp) / "pyproject.toml", "pyproject.toml"
            )
        self.assertEqual(
            [(d.name, d.scope) for d in deps], [("ruff", "optional:dev-tools")]
        )

    # {"責務": "Cargo.toml の直接依存の書き方（ドット形式・表形式）を取りこぼさないことを確かめる。", "処理": ["serde.workspace と [dependencies.tokio] を書く", "[[bin]] の後の鍵は直接依存にしないことを確かめる", "直接依存の印を確かめる"], "引数": {}, "戻り値": []}
    def test_cargo_direct_dependency_forms(self) -> None:
        """ドット形式と表形式の直接依存を direct とし、[[bin]] の鍵は direct にしないこと。"""
        toml = (
            '[package]\nname = "app-core"\n\n'
            "[dependencies]\nserde.workspace = true\n\n"
            '[dependencies.tokio]\nversion = "1"\n\n'
            '[[bin]]\nbin_only = "1"\n'
        )
        lock = "".join(
            f'[[package]]\nname = "{name}"\nversion = "1.0.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n\n'
            for name in ["serde", "tokio", "bin_only"]
        )
        notices = "## Rust crates (core/rust)\n\n| Crate | Version | License |\n|---|---|---|\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "core/rust/Cargo.lock", lock)
            _write(root, "core/rust/Cargo.toml", toml)
            _write(root, "THIRD_PARTY_NOTICES.md", notices)
            deps = inventory.build_inventory(root)["dependencies"]
        self.assertEqual(
            _find(deps, "serde", "core/rust/Cargo.lock")["scope"], "direct"
        )
        self.assertEqual(
            _find(deps, "tokio", "core/rust/Cargo.lock")["scope"], "direct"
        )
        self.assertEqual(
            _find(deps, "bin_only", "core/rust/Cargo.lock")["scope"], "transitive"
        )

    # {"責務": "requirements 形式の読み取りを確かめる。", "処理": ["オプション行と空行を飛ばす", "行末コメントを除く", "constraint の名前は scope を分ける"], "引数": {}, "戻り値": []}
    def test_requirements_skip_options_and_comments(self) -> None:
        """requirements の空行、オプション行、コメントを飛ばし、制約ファイルの scope を分けること。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "requirements/base.txt",
                "# 先頭コメント\n-r other.txt\n\nbandit==1.9.4  # 固定\nrich\n",
            )
            _write(root, "requirements/pins-constraints.txt", "pip>=26.2.2\n")
            data = inventory.build_inventory(root)
        deps = data["dependencies"]
        self.assertEqual(sorted(d["name"] for d in deps), ["bandit", "pip", "rich"])
        bandit = _find(deps, "bandit", "requirements/base.txt")
        self.assertEqual(
            (bandit["version"], bandit["scope"]), ("1.9.4", "requirements")
        )
        pip = _find(deps, "pip", "requirements/pins-constraints.txt")
        self.assertEqual(pip["scope"], "constraint")
        self.assertIsNone(pip["version"])

    # {"責務": "Cargo.lock 解析の直接依存と License の付け方を確かめる。", "処理": ["直接依存と推移依存の scope を確かめる", "版が一致する License だけ付くことを確かめる", "source の無い local package を除くことを確かめる"], "引数": {}, "戻り値": []}
    def test_cargo_lock_direct_flag_and_notices_license(self) -> None:
        """Cargo.lock の直接依存の印と、notices の版一致による License を付けること。"""
        lock = (
            "version = 4\n\n"
            "[[package]]\n"
            'name = "app-core"\n'
            'version = "0.1.0"\n'
            'dependencies = [\n "serde",\n]\n\n'
            "[[package]]\n"
            'name = "serde"\n'
            'version = "1.0.230"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n\n'
            "[[package]]\n"
            'name = "serde_core"\n'
            'version = "1.0.230"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n\n'
            "[[package]]\n"
            'name = "zzz"\n'
            'version = "9.9.9"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
        )
        toml = '[package]\nname = "app-core"\n\n[dependencies]\nserde = "1"\n'
        notices = (
            "## Rust crates (core/rust)\n\n"
            "| Crate | Version | License |\n"
            "|---|---|---|\n"
            "| serde | 1.0.230 | MIT OR Apache-2.0 |\n\n"
            "## Reference games\n\n"
            "| x | 1 | MIT |\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "core/rust/Cargo.lock", lock)
            _write(root, "core/rust/Cargo.toml", toml)
            _write(root, "THIRD_PARTY_NOTICES.md", notices)
            deps = inventory.build_inventory(root)["dependencies"]
        serde = _find(deps, "serde", "core/rust/Cargo.lock")
        self.assertEqual(
            (serde["scope"], serde["license"]), ("direct", "MIT OR Apache-2.0")
        )
        core = _find(deps, "serde_core", "core/rust/Cargo.lock")
        self.assertEqual((core["scope"], core["license"]), ("transitive", "unknown"))
        zzz = _find(deps, "zzz", "core/rust/Cargo.lock")
        self.assertEqual(zzz["license_source"], "unknown")
        self.assertNotIn("app-core", {d["name"] for d in deps})

    # {"責務": "native の CMake 宣言から外部依存の名前を読むことを確かめる。", "処理": ["find_package と FetchContent の名前を集める", "重複を1件にする", "版は None のままにする"], "引数": {}, "戻り値": []}
    def test_native_cmake_names_are_listed(self) -> None:
        """find_package と FetchContent_Declare の名前を重複なく declared として出すこと。"""
        cmake = (
            "find_package(Threads REQUIRED)\n"
            "FetchContent_Declare(\n  zlib\n  GIT_TAG v1\n)\n"
            "find_package(Threads)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp), "native/CMakeLists.txt", cmake)
            deps = inventory.build_inventory(Path(tmp))["dependencies"]
        self.assertEqual(
            [(d["name"], d["scope"], d["version"]) for d in deps],
            [("Threads", "declared", None), ("zlib", "declared", None)],
        )


# {"責務": {"CliTest": "コマンドラインの終了コードと出力ファイルを確かめる試験群。"}, "フィールド": {}}
class CliTest(unittest.TestCase):
    """コマンドラインの終了コードと出力ファイルを確かめる試験。"""

    # {"責務": "不正な入力で終了コード2と行番号つきの報告になることを確かめる。", "処理": ["不正な requirement を置く", "main を実行する", "終了コードと標準エラーを確かめる"], "引数": {}, "戻り値": []}
    def test_invalid_requirement_exits_2_with_line_number(self) -> None:
        """形式が不正な行は終了コード2になり、行番号を標準エラーに出すこと。"""
        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp), "requirements/bad.txt", "ok==1.0\n!!bad\n")
            err = io.StringIO()
            with (
                contextlib.redirect_stderr(err),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code = inventory.main(["--repo-root", tmp])
        self.assertEqual(code, 2)
        self.assertIn("requirements/bad.txt:2", err.getvalue())

    # {"責務": "出力ファイルの内容が build_inventory の結果と一致することを確かめる。", "処理": ["--output 付きで main を実行する", "戻り値0を確かめる", "ファイルの内容を比べる"], "引数": {}, "戻り値": []}
    def test_output_file_matches_stdout_inventory(self) -> None:
        """--output で書いたファイルが、インベントリの JSON と一致すること。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "requirements/a.txt", "rich==13.0.0\n")
            out = root / "out" / "inventory.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = inventory.main(["--repo-root", tmp, "--output", str(out)])
            self.assertEqual(code, 0)
            written = json.loads(out.read_text(encoding="utf-8"))
            # 一時ディレクトリが生きている間に、同じ入力からの結果と比べる。
            self.assertEqual(written, inventory.build_inventory(root))
        self.assertEqual(written["schema_version"], 1)
        self.assertEqual(written["dependency_count"], 1)


if __name__ == "__main__":
    unittest.main()
