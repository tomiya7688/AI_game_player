"""Check the shell completion gate's ordering, environment and failure behavior."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


# {
#   "責務": "シェル版の実行順序・環境と失敗時停止を検証する",
#   "フィールド": "なし。検証用の状態は各テスト内で構築する"
# }
@unittest.skipIf(os.name == "nt", "Unix shell integration is exercised on Unix")
class FinishTaskShellTest(unittest.TestCase):
    def test_command_order_and_fail_fast(self):
        source = Path(__file__).resolve().parents[1] / "finish_task.sh"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            root.mkdir()
            shutil.copyfile(source, root / "finish_task.sh")
            format_script = source.parent / "format_code.sh"
            shutil.copyfile(format_script, root / "format_code.sh")
            (root / "format_code.sh").chmod(0o755)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            log = root / "calls"
            fake = """#!/usr/bin/env python3
import os, sys
with open(os.environ['FINISH_LOG'], 'a', encoding='utf-8') as log:
    log.write(os.path.basename(sys.argv[0]) + ' ' + ' '.join(sys.argv[1:]) + '\\n')
    if os.environ.get('PYTHONPATH') != 'src:.':
        sys.exit(7)
if os.environ.get('FINISH_FAIL') and os.environ['FINISH_FAIL'] in ' '.join(sys.argv[1:]):
    sys.exit(9)
"""
            # PATHに模擬コマンドを追加しても模擬スクリプトを実行できるよう、絶対パスを使う。
            fake = fake.replace(
                "#!/usr/bin/env python3", f"#!{shutil.which('python3')}"
            )
            for name in ("python3", "git"):
                executable = fake_bin / name
                executable.write_text(fake, encoding="utf-8")
                executable.chmod(0o755)
            env = {
                **os.environ,
                "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"],
                "FINISH_LOG": str(log),
                "FINISH_FAIL": "",
                "PYTHONPATH": "ignored",
            }
            completed = subprocess.run(
                ["bash", str(root / "finish_task.sh")],
                cwd=temporary,
                env=env,
                check=False,
            )
            self.assertEqual(completed.returncode, 0)
            calls = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                calls,
                [
                    "python3 -c import tkinter",
                    "python3 tools/generate_docs.py",
                    "python3 -m ruff format --check --force-exclude -- tests/test_fail_safe_initial_observation_grace.py",
                    "python3 -m ruff check src tools tests",
                    "python3 -m mypy",
                    "python3 -m coverage run -m unittest discover -s tests -v",
                    "python3 -m coverage report --show-missing",
                    "python3 -m coverage xml",
                    "python3 -m coverage html",
                    "python3 -m compileall -q src tools tests",
                    "python3 tools/check_design_purpose.py --base origin/main",
                    "python3 tools/bug_check.py src tools tests --output build/bug-check/local-report.json",
                    "python3 tools/runtime_boundary_check.py",
                    "python3 tools/performance_check.py --budget-multiplier 1.5 --output build/performance/local-report.json",
                    "python3 tools/workflow_security_check.py .github/workflows",
                    "python3 tools/ruleset_check.py",
                    "git diff --check",
                    "git status --short",
                ],
            )
            self.assertTrue((root / "build" / "coverage").is_dir())
            log.unlink()
            env["FINISH_FAIL"] = "-m mypy"
            failed = subprocess.run(
                ["bash", str(root / "finish_task.sh")],
                cwd=temporary,
                env=env,
                check=False,
            )
            self.assertEqual(failed.returncode, 1)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines()[-1], "python3 -m mypy"
            )
            log.unlink()
            env["FINISH_FAIL"] = "import tkinter"
            failed_preflight = subprocess.run(
                ["bash", str(root / "finish_task.sh")],
                cwd=temporary,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(failed_preflight.returncode, 1)
            self.assertIn("tkinter", failed_preflight.stderr)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                ["python3 -c import tkinter"],
            )


if __name__ == "__main__":
    unittest.main()
