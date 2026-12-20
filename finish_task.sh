#!/usr/bin/env bash
# POSIX-host equivalent of finish_task.bat; keep the checks and order in sync.
set -u
cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1
export PYTHONPATH="src:."

run() {
    "$@" || exit 1
}

python3 -c "import tkinter" 2>/dev/null || {
    echo "[ERROR] python3 に tkinter がありません。GUI系テストを実行できません。" >&2
    echo "        python3-tk を導入するか、未検証として記録してください。" >&2
    exit 1
}

run python3 tools/generate_docs.py
run ./format_code.sh --check tests/test_fail_safe_initial_observation_grace.py
run python3 -m ruff check src tools tests
run python3 -m mypy
run mkdir -p build/coverage
run python3 -m coverage run -m unittest discover -s tests -v
run python3 -m coverage report --show-missing
run python3 -m coverage xml
run python3 -m coverage html
run python3 -m compileall -q src tools tests
run python3 tools/check_design_purpose.py --base origin/main
run python3 tools/bug_check.py src tools tests --output build/bug-check/local-report.json
run python3 tools/runtime_boundary_check.py
run python3 tools/performance_check.py --budget-multiplier 1.5 --output build/performance/local-report.json
run python3 tools/workflow_security_check.py .github/workflows
run python3 tools/ruleset_check.py
run git diff --check
run git status --short
