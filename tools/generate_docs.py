"""Generate or verify code-derived project documentation."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Callable

try:
    from .analyze_repo import RepositoryMapGenerator
    from .generate_class_diagram import render_class_diagram
    from .generate_doc_index import render_doc_index
    from .generate_module_index import render_module_index
    from .generate_sequence_diagram import render_sequence_diagram
    from .status_freshness import check_status_freshness, run_git
except ImportError:  # Direct execution: python tools/generate_docs.py
    from status_freshness import check_status_freshness, run_git
    from analyze_repo import RepositoryMapGenerator
    from generate_class_diagram import render_class_diagram
    from generate_doc_index import render_doc_index
    from generate_module_index import render_module_index
    from generate_sequence_diagram import render_sequence_diagram


@dataclass(frozen=True)
class GeneratedDocument:
    path: Path
    content: str
    publisher: Callable[[str], None] | None = None


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def load_config(config_path: Path) -> dict:
    with config_path.open(encoding="utf-8") as config_file:
        return json.load(config_file)


def generated_documents(root: Path, config: dict) -> list[GeneratedDocument]:
    paths = config["paths"]
    documents: list[GeneratedDocument] = []
    if config["docs"].get("class_diagram", False):
        documents.append(
            GeneratedDocument(
                root / paths["class_diagram"],
                render_class_diagram(root / paths["source"]),
            )
        )
    if config["docs"].get("sequence_diagram", False):
        sequence = config["sequence"]
        documents.append(
            GeneratedDocument(
                root / paths["sequence_diagram"],
                render_sequence_diagram(
                    root / sequence["source_file"],
                    sequence["class_name"],
                    sequence["method_name"],
                ),
            )
        )
    repository_map_config = config.get("repository_map")
    if repository_map_config is not None:
        generator = RepositoryMapGenerator(root, Path(repository_map_config["config"]))
        repository_map_text = generator.render()
        documents.append(
            GeneratedDocument(
                generator.output_path(),
                repository_map_text,
                generator.publish,
            )
        )
        if config["docs"].get("module_index", False):
            documents.append(
                GeneratedDocument(
                    root / paths["module_index"],
                    render_module_index(root, repository_map_text),
                )
            )
    if config["docs"].get("doc_index", False):
        documents.append(
            GeneratedDocument(root / paths["doc_index"], render_doc_index(root))
        )
    return documents


def write_documents(documents: list[GeneratedDocument]) -> None:
    for document in documents:
        document.path.parent.mkdir(parents=True, exist_ok=True)
        if document.publisher is None:
            document.path.write_text(document.content, encoding="utf-8")
        else:
            document.publisher(document.content)


def stale_documents(documents: list[GeneratedDocument]) -> list[Path]:
    return [
        document.path
        for document in documents
        if not document.path.exists()
        or document.path.read_text(encoding="utf-8") != document.content
    ]


# {
#   "責務": {"status_freshness_problems": "実装状況の正本の鮮度検査を行い、問題の一覧を返す"},
#   "処理": ["設定にstatus_freshnessが無ければ検査しない", "設定が辞書でない・documentが空でない文字列でなければ問題として返す", "documentが絶対パス・ドライブ・UNC・..を含む場合は問題として返す", "解決後のパスがルート配下でなければ問題として返す","文書が無ければ問題として返す", "check_status_freshnessで判定する"],
#   "引数": {"root": "プロジェクトのルート", "config": "読み込んだ設定"},
#   "戻り値": {"list[str]": "問題の説明。空なら問題なし"}
# }
def status_freshness_problems(root: Path, config: dict) -> list[str]:
    settings = config.get("status_freshness")
    if settings is None:
        return []
    if not isinstance(settings, dict):
        return ["status_freshnessの設定が辞書ではありません"]
    name = settings.get("document")
    if not isinstance(name, str) or not name.strip():
        return ["status_freshness.documentが空でない文字列ではありません"]
    # リポジトリ外を読ませないため、相対パスで「..」を含まないものに限る
    relative = Path(name)
    windows = PureWindowsPath(name)
    bad_path_message = [
        f"status_freshness.documentはリポジトリ内の相対パスで指定してください: {name}"
    ]
    if (
        relative.is_absolute()
        or name.startswith(("/", "\\"))
        or windows.is_absolute()
        or windows.drive
        or windows.root
        or ".." in relative.parts
        or ".." in windows.parts
    ):
        return bad_path_message
    document = root / relative
    # 二重の防御: 解決後（シンボリックリンク含む）もルート配下であることを確かめる
    try:
        document.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return bad_path_message
    if not document.exists():
        return [f"{name}がありません"]
    result = check_status_freshness(
        document.read_text(encoding="utf-8"), lambda args: run_git(root, args)
    )
    return list(result.problems)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate or verify code-derived Mermaid documentation"
    )
    parser.add_argument(
        "--check", action="store_true", help="fail if generated files are stale"
    )
    parser.add_argument(
        "--config", type=Path, help="configuration path relative to the project root"
    )
    args = parser.parse_args()

    root = project_root()
    config_path = args.config or root / "tools" / "completion_config.json"
    if not config_path.is_absolute():
        config_path = root / config_path
    config = load_config(config_path)
    documents = generated_documents(root, config)
    if args.check:
        stale = stale_documents(documents)
        freshness = status_freshness_problems(root, config)
        for problem in freshness:
            print(f"stale status document: {problem}")
        if freshness:
            return 1
        if stale:
            for path in stale:
                print(f"stale generated document: {path.relative_to(root)}")
            return 1
        print("generated documentation is current")
        return 0

    write_documents(documents)
    print(f"generated {len(documents)} document(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
