"""リポジトリ内の依存宣言と lock から、依存インベントリを決定論的な JSON で出す（Issue #267）。

設計の正本: doc/design/issue-267-dependency-audit.md

使い方（リポジトリ直下で実行する）:
  python tools/dependency_inventory.py [--repo-root <dir>] [--output <file>]

入力はリポジトリ内のファイルだけで、ネットワークには接続しない。
標準ライブラリだけを使い、Python 3.10 でも動くよう tomllib は使わない。
対象ファイルの決まった形（pyproject の配列、Cargo.lock の [[package]]、
requirements の name==version 行）だけを読む。形が合わない行は黙って捨てず、
行番号つきのエラーにする。

終了コード:
  0: 出力を書いた
  2: 入力の形式が不正（行番号つきで報告）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
UNKNOWN = "unknown"

# pip の requirement 行の名前部分（extras は捨てる）。PEP 508 の簡易版。
_REQUIREMENT_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?P<spec>.*)$"
)
# 比較演算子で始まる版指定だけを受け付ける（空も可）。
_SPEC_RE = re.compile(r"^(?:===|==|!=|~=|>=|<=|>|<)")
# 完全固定（==版）の版文字列。
_EXACT_RE = re.compile(r"^==\s*(?P<version>[A-Za-z0-9][A-Za-z0-9._+!-]*)$")
# TOML のテーブル見出し。[[ ]] の配列テーブルも区切りとして扱う（中身を前のテーブルに混ぜない）。
_TABLE_RE = re.compile(r"^\s*\[\[?(?P<name>[^\[\]]+)\]\]?\s*(?:#.*)?$")
# TOML の key = value の行（key は裸・単一引用符・二重引用符のいずれか）。
_KEY_VALUE_RE = re.compile(
    r"^\s*(?P<key>\"[^\"]*\"|'[^']*'|[A-Za-z0-9_.-]+)\s*=\s*(?P<value>.*)$"
)
# CMake の find_package / FetchContent_Declare の名前。
_CMAKE_FIND_RE = re.compile(r"find_package\(\s*([A-Za-z0-9_]+)")
_CMAKE_FETCH_RE = re.compile(r"FetchContent_Declare\(\s*([A-Za-z0-9_]+)")
# THIRD_PARTY_NOTICES.md の表の1行（| 名前 | 版 | License |）。
_NOTICE_ROW_RE = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$")


# {"責務": {"Dependency": "依存1件の情報を保持し、JSON の辞書へ変換できるようにする。"}, "フィールド": {"ecosystem": "python/rust/native", "name": "依存名", "version": "固定版か None", "version_spec": "宣言された制約（lock 由来は空）", "scope": "宣言の種類", "source": "リポジトリ相対パス", "license": "License か unknown", "license_source": "License の出所か unknown"}}
@dataclass(frozen=True)
class Dependency:
    """1つの宣言から得た依存の1行。JSON へそのまま出す値を持つ。"""

    ecosystem: str
    name: str
    version: str | None
    version_spec: str
    scope: str
    source: str
    license: str = UNKNOWN
    license_source: str = UNKNOWN

    # {"責務": "JSON 出力の項目順を固定して辞書を返す。", "処理": ["フィールドを決まった順に並べる"], "引数": {}, "戻り値": "出力用の辞書"}
    def as_dict(self) -> dict[str, Any]:
        """依存1件を出力用の辞書にする。"""
        return {
            "ecosystem": self.ecosystem,
            "name": self.name,
            "version": self.version,
            "version_spec": self.version_spec,
            "scope": self.scope,
            "source": self.source,
            "license": self.license,
            "license_source": self.license_source,
        }


# {"責務": {"InventoryError": "宣言の形式が合わず、依存インベントリを作れないことを示す例外。"}, "フィールド": {}}
class InventoryError(ValueError):
    """入力の形式が合わず、インベントリを作れないことを示す。"""


# {"責務": "エラー表示に使う 相対パス:行番号 の文字列を作る。", "処理": ["行番号が無ければファイル名だけにする", "あれば 相対パス:行番号 にする"], "引数": {"source": "リポジトリ相対パス", "line_no": "行番号、不明なら None"}, "戻り値": "エラー表示用の文字列"}
def _location(source: str, line_no: int | None) -> str:
    """エラー表示用の場所（ファイル名と、分かれば行番号）を作る。

    source: リポジトリ相対パス。line_no: 行番号。不明なら None。
    """
    return source if line_no is None else f"{source}:{line_no}"


# {"責務": "name[extras] ver_spec ; marker 形式の文字列を依存1件にする。", "処理": ["marker を捨てる", "名前と版の制約を分ける", "==版なら版を取り出す"], "引数": {"text": "requirement 文字列", "source": "リポジトリ相対パス", "line_no": "行番号（不明なら None）", "scope": "宣言の種類"}, "戻り値": "依存1件", "エラー": {"InventoryError": "名前が読めない、または版の制約の形が不正"}}
def _parse_requirement(
    text: str, source: str, line_no: int | None, scope: str
) -> Dependency:
    """requirement 1行（PEP 508 の簡易形）を依存1件にする。

    text: requirement 文字列。source: 相対パス。line_no: 行番号（不明なら None）。scope: 宣言の種類。
    """
    # 環境マーカー（; 以降）は依存の有無に関わるだけなので、ここでは捨てる。
    body = text.split(";", 1)[0].strip()
    match = _REQUIREMENT_RE.match(body)
    if match is None:
        raise InventoryError(
            f"{_location(source, line_no)}: 依存名を読めません: {text!r}"
        )
    spec = match.group("spec").strip()
    if spec and not _SPEC_RE.match(spec):
        raise InventoryError(
            f"{_location(source, line_no)}: 版の制約の形が不正です: {text!r}"
        )
    exact = _EXACT_RE.match(spec)
    return Dependency(
        ecosystem="python",
        name=match.group("name"),
        version=exact.group("version") if exact else None,
        version_spec=spec,
        scope=scope,
        source=source,
    )


# {"責務": "requirements の行から # 以降のコメントを除く。", "処理": ["# を探す", "前の部分だけ残して空白を整える"], "引数": {"line": "1行の文字列"}, "戻り値": "コメントを除いた文字列"}
def _strip_comment(line: str) -> str:
    """行末の # コメントを取り除く。

    line: 1行の文字列。
    """
    # 行頭の # はコメント行、途中の # は直前が空白の時だけコメントとみなす（URL 等を壊さない）。
    index = line.find("#")
    while index >= 0:
        if index == 0 or line[index - 1].isspace():
            return line[:index].strip()
        index = line.find("#", index + 1)
    return line.strip()


# {"責務": "requirements ファイル1つを読み、依存の一覧を返す。", "処理": ["行ごとにコメントを除く", "空行と -r や -c の行を飛ばす", "requirement 行を依存にする"], "引数": {"path": "読むファイル", "rel": "リポジトリ相対パス"}, "戻り値": "依存の一覧（ファイル順）", "エラー": {"InventoryError": "形式が不正な行がある"}}
def parse_requirements_file(path: Path, rel: str) -> list[Dependency]:
    """requirements 形式のファイルを読み、依存の一覧にする。

    path: 読むファイル。rel: 出力に使うリポジトリ相対パス。
    """
    # 制約ファイル（constraint）は依存の追加ではなく下限なので、scope を分けて区別する。
    scope = "constraint" if "constraint" in path.name else "requirements"
    deps: list[Dependency] = []
    text = path.read_text(encoding="utf-8")
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = _strip_comment(raw)
        # 空行・オプション行（-r、-c、--hash 等）は依存ではないので飛ばす。
        if not line or line.startswith("-"):
            continue
        deps.append(_parse_requirement(line, rel, line_no, scope))
    return deps


# {"責務": "TOML 本文を [テーブル名] ごとの本文に分ける。", "処理": ["テーブル見出しを探す", "次の見出しまでを本文にする", "見出しの無い先頭部分は空のテーブル名にする"], "引数": {"text": "TOML の本文"}, "戻り値": "テーブル名から本文への辞書"}
def _toml_sections(text: str) -> dict[str, str]:
    """TOML 本文をテーブル名ごとの本文に分ける。

    text: TOML 本文。
    """
    sections: dict[str, list[str]] = {"": []}
    current = ""
    for line in text.splitlines():
        match = _TABLE_RE.match(line)
        if match is not None:
            current = match.group("name").strip()
            sections.setdefault(current, [])
            continue
        sections[current].append(line)
    return {name: "\n".join(lines) for name, lines in sections.items()}


# {"責務": "単一行の文字列だけを含む TOML 配列を読み、閉じ括弧の位置を返す。", "処理": ["空白・改行・カンマ・行末の # コメントを読み飛ばす", "単一引用符と二重引用符の文字列を読む（単一引用符はエスケープなし）", "三重引用符・エスケープ・文字列以外の要素はエラーにする", "閉じ括弧で止める"], "引数": {"body": "TOML 本文", "start": "開き括弧の次の位置"}, "戻り値": "文字列の一覧と閉じ括弧の次の位置", "エラー": {"InventoryError": "閉じ括弧が無い、文字列が閉じていない、または解釈できない要素がある"}}
def _toml_string_array(body: str, start: int) -> tuple[list[str], int]:
    """TOML の文字列配列を、開き括弧の次の位置から読む。

    body: TOML 本文。start: 開き括弧 [ の次の添字。
    """
    values: list[str] = []
    index = start
    while index < len(body):
        char = body[index]
        if char == "]":
            return values, index + 1
        if char in " \t\r\n,":
            index += 1
            continue
        if char == "#":
            # 行末までコメント。
            newline = body.find("\n", index)
            index = len(body) if newline < 0 else newline
            continue
        if body.startswith('"""', index) or body.startswith("'''", index):
            raise InventoryError("TOML の三重引用符の文字列は対応していません")
        if char in "\"'":
            end = body.find(char, index + 1)
            if end < 0:
                raise InventoryError("TOML の文字列が閉じていません")
            text = body[index + 1 : end]
            if "\n" in text:
                raise InventoryError("TOML の文字列が1行で閉じていません")
            if char == '"' and "\\" in text:
                raise InventoryError("TOML のエスケープを含む文字列は対応していません")
            values.append(text)
            index = end + 1
            continue
        line_end = body.find("\n", index)
        rest = body[index : len(body) if line_end < 0 else line_end].strip()
        raise InventoryError(f"文字列以外の配列要素は対応していません: {rest!r}")
    raise InventoryError("TOML の配列が閉じていません")


# {"責務": "テーブル本文の文字列配列を、キー名から文字列の一覧へ写す。", "処理": ["key = [ の行を探す", "配列を閉じ括弧まで読む", "キーの引用符を外してキーごとに文字列の一覧を入れる", "配列でない値は must_be_array の対象なら エラーにする"], "引数": {"section": "テーブル本文", "must_be_array": "配列であることを求めるキーの集合。None なら全キー"}, "戻り値": "キー名から文字列の一覧への辞書", "エラー": {"InventoryError": "対象のキーの値が配列でない、または配列の中身が解釈できない"}}
def _toml_arrays(
    section: str, must_be_array: set[str] | None = None
) -> dict[str, list[str]]:
    """テーブル本文にある key = [ ... ] の配列を、キーごとに読む。

    section: テーブル本文。must_be_array: 配列であることを求めるキー（None なら全キー）。
    """
    arrays: dict[str, list[str]] = {}
    position = 0
    while position < len(section):
        line_end = section.find("\n", position)
        if line_end < 0:
            line_end = len(section)
        line = section[position:line_end]
        match = _KEY_VALUE_RE.match(line)
        if match is None:
            position = line_end + 1
            continue
        key = match.group("key").strip("\"'")
        if not match.group("value").startswith("["):
            if must_be_array is None or key in must_be_array:
                raise InventoryError(f"配列であるべき値が配列ではありません: {key}")
            position = line_end + 1
            continue
        # 値の [ の位置を行頭からの相対で求め、本文の添字に直す。
        start = position + match.start("value") + 1
        values, after = _toml_string_array(section, start)
        arrays[key] = values
        position = after
    return arrays


# {"責務": "pyproject.toml の runtime 依存と optional 依存を依存の一覧にする。", "処理": ["[project] の dependencies を runtime とする", "[project.optional-dependencies] の各 extra を optional:<extra> とする", "各 requirement を依存にする"], "引数": {"path": "pyproject.toml のパス", "rel": "リポジトリ相対パス"}, "戻り値": "依存の一覧", "エラー": {"InventoryError": "配列や requirement の形が不正"}}
def parse_pyproject(path: Path, rel: str) -> list[Dependency]:
    """pyproject.toml の [project] と optional-dependencies から依存を読む。

    path: pyproject.toml。rel: 出力に使うリポジトリ相対パス。
    """
    sections = _toml_sections(path.read_text(encoding="utf-8"))
    deps: list[Dependency] = []
    # [project] の dependencies は配列でなければならない（他のキーは name 等の文字列でよい）。
    runtime = _toml_arrays(sections.get("project", ""), {"dependencies"}).get(
        "dependencies", []
    )
    for text in runtime:
        deps.append(_parse_requirement(text, rel, None, "runtime"))
    # optional-dependencies の値はすべて配列でなければならない。
    extras = _toml_arrays(sections.get("project.optional-dependencies", ""))
    for extra in sorted(extras):
        for text in extras[extra]:
            deps.append(_parse_requirement(text, rel, None, f"optional:{extra}"))
    return deps


# {"責務": "Rust crates の表だけを読み、名前と版の組から License への対応を作る。", "処理": ["Rust crates の節を見つける", "次の見出しまでの表の行を読む", "区切り行と見出し行を飛ばす"], "引数": {"notices": "THIRD_PARTY_NOTICES.md の本文"}, "戻り値": "(名前, 版) から License への辞書"}
def _notice_licenses(notices: str) -> dict[tuple[str, str], str]:
    """THIRD_PARTY_NOTICES.md の Rust crates 表から、(名前, 版) と License の対応を作る。

    notices: THIRD_PARTY_NOTICES.md の本文。
    """
    licenses: dict[tuple[str, str], str] = {}
    in_section = False
    for line in notices.splitlines():
        if line.startswith("## "):
            in_section = line.strip() == "## Rust crates (core/rust)"
            continue
        if not in_section:
            continue
        match = _NOTICE_ROW_RE.match(line)
        if match is None:
            continue
        name, version, license_text = match.groups()
        # 見出し行（Crate）と区切り行（---）は対象外。
        if name == "Crate" or set(name) <= {"-", ":"}:
            continue
        licenses[(name, version)] = license_text
    return licenses


# {"責務": "Cargo.lock の外部 crate を依存の一覧にし、直接依存と既知の License を付ける。", "処理": ["Cargo.toml の依存名を直接依存として集める", "lock の [[package]] を1件ずつ読む", "source の無いローカル package は除く", "THIRD_PARTY_NOTICES に名前と版が一致する License を付ける"], "引数": {"lock_path": "Cargo.lock のパス", "toml_path": "Cargo.toml のパス", "notices_path": "THIRD_PARTY_NOTICES.md のパス", "rel_lock": "lock の相対パス", "rel_notices": "notices の相対パス"}, "戻り値": "依存の一覧", "エラー": {"InventoryError": "lock の [[package]] の形が不正"}}
def parse_cargo(
    lock_path: Path,
    toml_path: Path,
    notices_path: Path,
    rel_lock: str,
    rel_notices: str,
) -> list[Dependency]:
    """Cargo.lock の依存を読み、直接依存の印と THIRD_PARTY_NOTICES の License を付ける。

    lock_path: Cargo.lock。toml_path: Cargo.toml。notices_path: THIRD_PARTY_NOTICES.md。rel_lock・rel_notices: 出力に使う相対パス。
    """
    direct = _cargo_direct_names(toml_path.read_text(encoding="utf-8"))
    notices = _notice_licenses(notices_path.read_text(encoding="utf-8"))
    packages = _cargo_packages(lock_path.read_text(encoding="utf-8"), rel_lock)
    deps: list[Dependency] = []
    for package in packages:
        name = package["name"]
        version = package["version"]
        # source が無いのはローカルの package（このリポジトリ自身）なので依存に入れない。
        if "source" not in package:
            continue
        license_text = notices.get((name, version))
        deps.append(
            Dependency(
                ecosystem="rust",
                name=name,
                version=version,
                version_spec="",
                scope="direct" if name in direct else "transitive",
                source=rel_lock,
                license=license_text if license_text else UNKNOWN,
                license_source=rel_notices if license_text else UNKNOWN,
            )
        )
    return deps


# {"責務": "Cargo.toml の [dependencies] 系の節にある依存名を集める。", "処理": ["見出しが dependencies で終わる節を選ぶ", "key = の行の名前（ドット形式は先頭の名前）を取り出す", "[dependencies.<name>] の見出しは <name> を直接依存にする"], "引数": {"toml_text": "Cargo.toml の本文"}, "戻り値": "直接依存の名前の集合"}
def _cargo_direct_names(toml_text: str) -> set[str]:
    """Cargo.toml の dependencies 系の節から直接依存の名前を集める。

    toml_text: Cargo.toml の本文。
    """
    names: set[str] = set()
    in_dependencies = False
    # 名前は裸・引用符つきのどちらも可。ドット形式（serde.workspace = true）は先頭の名前を使う。
    key_re = re.compile(r"^\s*[\"']?([A-Za-z0-9_-]+)[\"']?\s*(?:\.[^=]*)?=")
    # [dependencies.<name>] の表形式は、その <name> を直接依存にする。
    table_entry_re = re.compile(r"dependencies\.[\"']?([A-Za-z0-9_-]+)[\"']?$")
    for line in toml_text.splitlines():
        table = _TABLE_RE.match(line)
        if table is not None:
            table_name = table.group("name").strip()
            entry = table_entry_re.search(table_name)
            if entry is not None:
                names.add(entry.group(1))
                in_dependencies = False
            else:
                in_dependencies = table_name.endswith("dependencies")
            continue
        if in_dependencies:
            key = key_re.match(line)
            if key is not None:
                names.add(key.group(1))
    return names


# {"責務": "Cargo.lock の [[package]] の各 name・version・source を辞書の一覧にする。", "処理": ["[[package]] の見出しで区切る", "name・version・source の行を読む", "name か version が無い塊はエラーにする"], "引数": {"lock_text": "Cargo.lock の本文", "rel_lock": "エラー表示用の相対パス"}, "戻り値": "package の辞書の一覧", "エラー": {"InventoryError": "name か version が欠けている"}}
def _cargo_packages(lock_text: str, rel_lock: str) -> list[dict[str, str]]:
    """Cargo.lock の [[package]] 1件ごとに name・version・source を読む。

    lock_text: Cargo.lock の本文。rel_lock: エラー表示用の相対パス。
    """
    packages: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    field_re = re.compile(r'^(name|version|source)\s*=\s*"([^"]*)"\s*$')
    for line_no, line in enumerate(lock_text.splitlines(), start=1):
        if line.strip() == "[[package]]":
            if current is not None:
                packages.append(_finish_package(current, rel_lock))
            current = {}
            continue
        if current is None:
            continue
        match = field_re.match(line)
        if match is not None:
            current[match.group(1)] = match.group(2)
    if current is not None:
        packages.append(_finish_package(current, rel_lock))
    return packages


# {"責務": "package の塊に name と version があることを確かめる。", "処理": ["name と version の有無を調べる", "欠けていればエラーにする"], "引数": {"package": "読み取った辞書", "rel_lock": "エラー表示用の相対パス"}, "戻り値": "同じ辞書", "エラー": {"InventoryError": "name か version が無い"}}
def _finish_package(package: dict[str, str], rel_lock: str) -> dict[str, str]:
    """1件の package が name と version を持つことを確かめて返す。

    package: 読み取った package の辞書。rel_lock: エラー表示用の相対パス。
    """
    if "name" not in package or "version" not in package:
        raise InventoryError(f"{rel_lock}: [[package]] に name か version がありません")
    return package


# {"責務": "native のビルド定義から宣言された外部依存の名前を依存の一覧にする。", "処理": ["find_package の名前を集める", "FetchContent_Declare の名前を集める", "重複を除いて名前順にする"], "引数": {"cmake_path": "CMakeLists.txt のパス", "rel": "リポジトリ相対パス"}, "戻り値": "依存の一覧（版は不明のため None）"}
def parse_native(cmake_path: Path, rel: str) -> list[Dependency]:
    """native の CMakeLists.txt から find_package と FetchContent の依存名を読む。

    cmake_path: CMakeLists.txt。rel: 出力に使うリポジトリ相対パス。
    """
    text = cmake_path.read_text(encoding="utf-8")
    names = set(_CMAKE_FIND_RE.findall(text)) | set(_CMAKE_FETCH_RE.findall(text))
    return [
        Dependency(
            ecosystem="native",
            name=name,
            version=None,
            version_spec="",
            scope="declared",
            source=rel,
        )
        for name in sorted(names)
    ]


# {"責務": "リポジトリ内の宣言と lock から、決定論的な依存インベントリの辞書を作る。", "処理": ["Python の pyproject と requirements を読む", "Rust の Cargo.lock を読む", "native の CMakeLists を読む", "宣言が無いファイルは0件として扱う", "並びを (ecosystem, name, version, source) の昇順にする"], "引数": {"repo_root": "リポジトリの根"}, "戻り値": "schema_version・dependency_count・dependencies を持つ辞書", "エラー": {"InventoryError": "宣言の形式が不正"}}
def build_inventory(repo_root: Path) -> dict[str, Any]:
    """リポジトリ内の宣言から依存インベントリの辞書を作る。

    repo_root: リポジトリの根ディレクトリ。
    """
    deps: list[Dependency] = []
    pyproject = repo_root / "pyproject.toml"
    if pyproject.is_file():
        deps.extend(parse_pyproject(pyproject, "pyproject.toml"))
    requirement_files = sorted(
        list((repo_root / "requirements").glob("*.txt"))
        + list((repo_root / "tools").glob("*requirements*.txt"))
    )
    for path in requirement_files:
        rel = path.relative_to(repo_root).as_posix()
        deps.extend(parse_requirements_file(path, rel))
    lock = repo_root / "core" / "rust" / "Cargo.lock"
    if lock.is_file():
        deps.extend(
            parse_cargo(
                lock,
                repo_root / "core" / "rust" / "Cargo.toml",
                repo_root / "THIRD_PARTY_NOTICES.md",
                "core/rust/Cargo.lock",
                "THIRD_PARTY_NOTICES.md",
            )
        )
    cmake = repo_root / "native" / "CMakeLists.txt"
    if cmake.is_file():
        deps.extend(parse_native(cmake, "native/CMakeLists.txt"))
    ordered = sorted(
        deps, key=lambda d: (d.ecosystem, d.name, d.version or "", d.source)
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "dependency_count": len(ordered),
        "dependencies": [dep.as_dict() for dep in ordered],
    }


# {"責務": "コマンドライン引数を解析する。", "処理": ["リポジトリの根と出力先を受け取る"], "引数": {"argv": "引数の一覧。None なら sys.argv"}, "戻り値": "解析済みの引数"}
def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """コマンドライン引数を読む。

    argv: 引数の一覧。None なら sys.argv。
    """
    parser = argparse.ArgumentParser(description="依存インベントリを JSON で出す")
    default_root = Path(__file__).resolve().parent.parent
    parser.add_argument("--repo-root", type=Path, default=default_root)
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args(argv)


# {"責務": "依存インベントリを作って JSON を出力し、終了コードを返す。", "処理": ["引数を読む", "インベントリを作る", "キー順を固定して JSON を書く", "形式エラーは行番号つきで標準エラーへ出す"], "引数": {"argv": "引数の一覧。None なら sys.argv"}, "戻り値": "終了コード（0 は成功、2 は入力の形式が不正）", "副作用": {"出力先": "JSON を書き出す（--output 指定時はそのファイル）"}, "エラー": {"InventoryError": "宣言の形式が不正なら終了コード2"}}
def main(argv: list[str] | None = None) -> int:
    """依存インベントリを作り、標準出力または指定ファイルへ書く。

    argv: 引数の一覧。None なら sys.argv。
    """
    args = parse_args(argv)
    try:
        inventory = build_inventory(args.repo_root)
    except InventoryError as error:
        print(f"依存インベントリを作れません: {error}", file=sys.stderr)
        return 2
    text = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with open(args.output, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
