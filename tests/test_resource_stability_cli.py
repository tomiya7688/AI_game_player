"""resource_stability CLI・scenario・schemaの試験(Issue #787 T1-T4,T6-T10,T14,T15,T20-T22,T24,T25,T29)。"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock


from ai_game_player.runtime import resource_stability as rs
from tools import resource_stability_scenarios as sc
from tools import run_resource_stability as cli

HAS_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None
REPO = Path(__file__).resolve().parents[1]
REPORT_SCHEMA = json.loads(
    (REPO / "config" / "resource_stability_report.schema.json").read_text(
        encoding="utf-8"
    )
)
SAMPLE_SCHEMA = json.loads(
    (REPO / "config" / "resource_stability_sample.schema.json").read_text(
        encoding="utf-8"
    )
)


def validate_schema(instance: Any, schema: dict[str, Any]) -> None:
    # jsonschemaは開発依存。無い環境ではSchemaTestがskipされ、ここは何もしない
    if HAS_JSONSCHEMA:
        import jsonschema

        jsonschema.validate(instance, schema)


def run_cli(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


class ScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profile = cli.load_profile(cli.DEFAULT_PROFILE)
        cls.cfg = cls.profile["layers"]["fast"]["run_profiles"]["fast"]
        cls.tmp = tempfile.TemporaryDirectory()
        cls.work = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def report(
        self, name: str, behavior: sc.Behavior | None = None, seed: int = 1
    ) -> dict[str, Any]:
        rows = sc.build_rows(
            name,
            behavior or sc.get_behavior(name),
            self.cfg,
            "fast",
            seed,
            sc.host_profile_id(),
            self.work,
        )
        return rs.evaluate_rows(self.profile, rows, cli.environment_info())

    def test_pass_scenarios_pass_and_measure_all_required(self) -> None:
        for name in sc.SCENARIOS:
            with self.subTest(name):
                report = self.report(name)
                self.assertEqual(report["verdict"], "pass", report["reasons"])
                self.assertEqual(report["coverage"]["unsupported_required"], [])

    def test_every_canary_fails_with_expected_code(self) -> None:
        for name, behavior in sc.CANARIES.items():
            with self.subTest(name):
                report = self.report(name)
                self.assertEqual(report["verdict"], "fail")
                self.assertTrue(
                    set(behavior.expected_codes)
                    <= {r["code"] for r in report["reasons"]},
                    report["reasons"],
                )

    def test_deterministic_and_seed_independent_pass(self) -> None:
        def stable(report: dict[str, Any]) -> dict[str, Any]:
            return {
                k: v
                for k, v in report.items()
                if k not in ("generated_at_utc", "code", "runtime")
            }

        self.assertEqual(stable(self.report("clean")), stable(self.report("clean")))
        self.assertEqual(self.report("clean", seed=99)["verdict"], "pass")

    def test_bounded_cache_pass_but_same_final_value_leak_fails(self) -> None:
        report = self.report("bounded_cache_plateau")
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(
            report["metrics"]["registry.active_leases"]["declared_ceiling"], 400
        )
        leak = self.report(
            "bounded_cache_plateau",
            sc.with_behavior("bounded_cache_plateau", leak_lease_per_step=1),
        )
        self.assertIn("tail_growth", {r["code"] for r in leak["reasons"]})

    def test_pinned_cache_declared_passes_undeclared_or_excess_fails(self) -> None:
        self.assertEqual(self.report("pinned_model_cache")["verdict"], "pass")
        undeclared = self.report(
            "pinned_model_cache",
            sc.with_behavior("pinned_model_cache", declare_pinned=False),
        )
        self.assertIn("not_reclaimed", {r["code"] for r in undeclared["reasons"]})
        excess = self.report(
            "pinned_model_cache", sc.with_behavior("pinned_model_cache", pinned_extra=1)
        )
        self.assertIn("not_reclaimed", {r["code"] for r in excess["reasons"]})

    def test_stop_and_error_clean_pass_but_leaving_resources_is_not_reclaimed(
        self,
    ) -> None:
        for good, bad in (
            ("stop_mid_step_clean", "stop_leaves_resource"),
            ("error_mid_step_clean", "error_leaves_resource"),
        ):
            self.assertEqual(self.report(good)["verdict"], "pass")
            self.assertIn(
                "not_reclaimed", {r["code"] for r in self.report(bad)["reasons"]}
            )

    def test_report_matches_schema_and_has_issue_evidence(self) -> None:
        report = self.report("clean")
        validate_schema(report, REPORT_SCHEMA)
        for key in (
            "runtime",
            "code",
            "host",
            "run",
            "warmup",
            "sampling",
            "metrics",
            "sessions",
            "coverage",
            "reasons",
        ):
            self.assertIn(key, report)
        for metric in report["metrics"].values():
            self.assertIn("source", metric)
        self.assertEqual(report["metrics"]["os.handle_count"]["source"], "synthetic")
        rows = sc.build_rows(
            "clean", sc.get_behavior("clean"), self.cfg, "fast", 1, "linux", self.work
        )
        for row in rows:
            validate_schema(row, SAMPLE_SCHEMA)

    def test_report_and_samples_have_no_environment_values_or_paths(self) -> None:
        report = self.report("clean")
        text = json.dumps(report) + json.dumps(
            sc.build_rows(
                "clean",
                sc.get_behavior("clean"),
                self.cfg,
                "fast",
                1,
                "linux",
                self.work,
            )
        )
        for needle in (
            os.environ.get("USERNAME", ""),
            os.environ.get("USER", ""),
            str(REPO),
            str(REPO).replace("\\", "/"),
            os.environ.get("TEMP", ""),
        ):
            if len(needle) > 3:
                self.assertNotIn(needle, text)
        self.assertIsNone(re.search(r"[A-Za-z]:[\\/]", text))

    def test_evaluate_round_trip_from_saved_samples(self) -> None:
        rows = sc.build_rows(
            "leak_handle",
            sc.get_behavior("leak_handle"),
            self.cfg,
            "fast",
            1,
            "linux",
            self.work,
        )
        with tempfile.TemporaryDirectory() as tmp:
            samples = Path(tmp) / "s.jsonl"
            cli._write_rows(samples, rows)
            out = Path(tmp) / "r.json"
            code, _ = run_cli(
                "evaluate", "--samples", str(samples), "--output", str(out)
            )
            saved = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        direct = rs.evaluate_rows(self.profile, rows)
        self.assertEqual(saved["verdict"], direct["verdict"])
        self.assertEqual(saved["reasons"], direct["reasons"])
        self.assertEqual(saved["metrics"]["os.handle_count"]["source"], "synthetic")

    def test_real_hardware_samples_use_same_judge_and_required_gpu_blocks(self) -> None:
        rows = sc.build_rows(
            "clean", sc.get_behavior("clean"), self.cfg, "fast", 1, "linux", self.work
        )
        rows[0].update(
            layer="real_hardware", run_profile="deep", scenario="harness_250"
        )
        rows[0]["metrics"]["gpu.process_vram_bytes"] = {
            "source": "external",
            "class": "bytes",
            "unit": "bytes",
            "status": "unsupported",
            "unsupported_reason": "tool_missing",
        }
        for row in rows[1:]:
            if row["kind"] == "sample":
                row["values"]["gpu.process_vram_bytes"] = None
        report = rs.evaluate_rows(
            cli.load_profile(cli.DEFAULT_PROFILE), rows, cli.environment_info()
        )
        validate_schema(report, REPORT_SCHEMA)
        self.assertEqual(report["run"]["layer"], "real_hardware")
        self.assertIn(
            "gpu.process_vram_bytes", report["coverage"]["unsupported_required"]
        )
        self.assertEqual(
            report["metrics"]["gpu.process_vram_bytes"]["unsupported_reason"],
            "tool_missing",
        )

    def test_header_declarations_drive_the_judgement(self) -> None:
        rows = sc.build_rows(
            "pinned_model_cache",
            sc.get_behavior("pinned_model_cache"),
            self.cfg,
            "fast",
            1,
            "linux",
            self.work,
        )
        self.assertEqual(
            rs.evaluate_rows(self.profile, rows, cli.environment_info())["verdict"],
            "pass",
        )
        rows[0]["declarations"]["declared_retained"] = {}
        self.assertEqual(
            rs.evaluate_rows(self.profile, rows, cli.environment_info())["verdict"],
            "fail",
        )


@unittest.skipUnless(HAS_JSONSCHEMA, "jsonschema is a development dependency")
class SchemaTest(unittest.TestCase):
    def test_schemas_are_valid_and_reject_broken_documents(self) -> None:
        import jsonschema

        jsonschema.Draft202012Validator.check_schema(REPORT_SCHEMA)
        jsonschema.Draft202012Validator.check_schema(SAMPLE_SCHEMA)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(
                {"schema": "resource-stability-report/v1"}, REPORT_SCHEMA
            )
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"kind": "sample"}, SAMPLE_SCHEMA)
        header = sc.build_rows(
            "clean",
            sc.get_behavior("clean"),
            {
                "sessions": 4,
                "steps_per_session": 4,
                "sample_every_steps": 1,
                "warmup_steps": 0,
            },
            "fast",
            1,
            "linux",
            Path(tempfile.gettempdir()),
        )[0]
        header["metrics"]["os.handle_count"] = {
            "source": "synthetic",
            "class": "count",
            "unit": "count",
            "status": "unsupported",
        }
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(header, SAMPLE_SCHEMA)


class SettleTest(unittest.TestCase):
    class Gauge:
        def __init__(self, values: list[dict[str, int | None]]) -> None:
            self.values = values

        def read(self) -> dict[str, int | None]:
            return self.values.pop(0) if len(self.values) > 1 else self.values[0]

    def test_stable_value_is_returned_without_timeout(self) -> None:
        gauge = self.Gauge(
            [{"temp.file_count": 9}, {"temp.file_count": 1}, {"temp.file_count": 1}]
        )
        value, timeout = cli._settle(gauge, 5.0)  # type: ignore[arg-type]
        self.assertEqual((value, timeout), ({"temp.file_count": 1}, False))

    def test_unstable_value_times_out_and_is_still_returned(self) -> None:
        counter = iter(range(100))

        class Moving:
            def read(self) -> dict[str, int | None]:
                return {"temp.file_count": next(counter)}

        value, timeout = cli._settle(Moving(), 0.35)  # type: ignore[arg-type]
        self.assertTrue(timeout)
        self.assertIsNotNone(value["temp.file_count"])


class SettleMissingValueTest(unittest.TestCase):
    def test_missing_values_are_not_a_stable_reading(self) -> None:
        readings = [
            {"temp.file_count": None},
            {"temp.file_count": None},
            {"temp.file_count": 2},
            {"temp.file_count": 2},
        ]

        class Recovering:
            def read(self) -> dict[str, int | None]:
                return readings.pop(0) if len(readings) > 1 else readings[0]

        value, timeout = cli._settle(Recovering(), 5.0)  # type: ignore[arg-type]
        self.assertEqual((value, timeout), ({"temp.file_count": 2}, False))

    def test_persistent_missing_values_time_out_as_missing(self) -> None:
        class Broken:
            def read(self) -> dict[str, int | None]:
                return {"temp.file_count": None}

        value, timeout = cli._settle(Broken(), 0.3)  # type: ignore[arg-type]
        self.assertEqual((value, timeout), ({"temp.file_count": None}, True))


class CliContractTest(unittest.TestCase):
    def test_exit_codes_for_invalid_inputs(self) -> None:
        self.assertEqual(run_cli("run", "--layer", "fast", "--run-profile", "pr")[0], 2)
        self.assertEqual(
            run_cli(
                "run", "--layer", "fast", "--run-profile", "fast", "--scenario", "nope"
            )[0],
            2,
        )
        with tempfile.TemporaryDirectory() as tmp:
            bad = json.loads(cli.DEFAULT_PROFILE.read_text(encoding="utf-8"))
            bad["enforcement"]["fast"] = "observe"
            path = Path(tmp) / "p.json"
            path.write_text(json.dumps(bad), encoding="utf-8")
            self.assertEqual(
                run_cli(
                    "run",
                    "--layer",
                    "fast",
                    "--run-profile",
                    "fast",
                    "--profile-file",
                    str(path),
                )[0],
                2,
            )
            empty = Path(tmp) / "empty.jsonl"
            empty.write_text("", encoding="utf-8")
            self.assertEqual(
                run_cli(
                    "evaluate",
                    "--samples",
                    str(empty),
                    "--output",
                    str(Path(tmp) / "o.json"),
                )[0],
                2,
            )

    def test_no_relaxation_arguments_exist(self) -> None:
        with self.assertRaises(SystemExit):
            run_cli(
                "run", "--layer", "fast", "--run-profile", "fast", "--mode", "observe"
            )
        help_text = (
            cli._build_parser().format_help()
            + cli._build_parser()
            ._subparsers._group_actions[0]
            .choices["run"]
            .format_help()
        )
        self.assertNotIn("multiplier", help_text.lower())
        self.assertNotIn("--mode", help_text)
        self.assertNotIn("--budget", help_text)

    def test_list_scenarios_lists_canaries(self) -> None:
        code, out = run_cli("list-scenarios")
        self.assertEqual(code, 0)
        self.assertIn("canary\tleak_lease_per_step", out)
        self.assertIn("pass\tclean", out)

    def test_run_fast_writes_reports_and_returns_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.json"
            code, text = run_cli(
                "run",
                "--layer",
                "fast",
                "--run-profile",
                "fast",
                "--scenario",
                "clean",
                "--scenario",
                "leak_lease_per_step",
                "--output",
                str(out),
                "--samples",
                str(Path(tmp) / "s.jsonl"),
            )
            self.assertEqual(code, 0, text)
            self.assertEqual(
                json.loads(out.read_text(encoding="utf-8"))["verdict"], "pass"
            )
            suite = json.loads((Path(tmp) / "suite.json").read_text(encoding="utf-8"))
            self.assertTrue(suite["ok"])

    def test_loosened_judge_is_reported_as_canary_not_detected(self) -> None:
        profile = cli.load_profile(cli.DEFAULT_PROFILE)
        real_judge = rs.evaluate_run

        def lenient(*args: Any, **kwargs: Any) -> dict[str, Any]:
            report = real_judge(*args, **kwargs)
            return {**report, "verdict": "pass", "reasons": []}

        with tempfile.TemporaryDirectory() as tmp:
            suite, _ = cli.run_fast(
                profile, "fast", ["leak_handle"], 1, Path(tmp), judge=lenient
            )
        self.assertFalse(suite["ok"])
        self.assertEqual(suite["scenarios"][0]["code"], "canary_not_detected")
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(rs, "evaluate_run", lenient),
        ):
            code, _ = run_cli(
                "run",
                "--layer",
                "fast",
                "--run-profile",
                "fast",
                "--scenario",
                "leak_handle",
                "--output",
                str(Path(tmp) / "r.json"),
                "--samples",
                str(Path(tmp) / "s.jsonl"),
            )
        self.assertEqual(code, 1)

    def test_exit_code_priority_and_observe_mode(self) -> None:
        fail = {
            "verdict": "fail",
            "reasons": [{"code": "tail_growth"}],
            "run": {"gate_effective": False},
        }
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli._exit_for(fail, 0), 0)
            self.assertIn("::warning::", buf.getvalue())
        self.assertEqual(cli._exit_for(fail, 3), 1)  # 観測対象の失敗はobserveでも1
        self.assertEqual(cli._exit_for({**fail, "run": {"gate_effective": True}}, 0), 1)
        self.assertEqual(cli._exit_for({**fail, "verdict": "pass"}, 0), 0)


@unittest.skipUnless(
    sys.platform == "win32", "integration tree observation is verified on Windows"
)
class IntegrationObservationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profile = cli.load_profile(cli.DEFAULT_PROFILE)
        # 短い試験用の実行profile(hard limitは変えない)。32標本 = 8秒 + warmup 1秒
        cfg = cls.profile["layers"]["integration"]["run_profiles"]["pr"]
        cfg.update(warmup_seconds=1.0, interval_seconds=0.25)
        cls.cfg = cfg
        cls.tmp = tempfile.TemporaryDirectory()
        cls.work = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    # {
    #   "責務": "子スクリプトを外部観測して報告と末尾行を返す",
    #   "処理": ["スクリプトを書く", "観測して各行と報告をschema検証する", "観測の終了コードが0か調べる"],
    #   "引数": {"script": "子のコード", "args": "子への引数", "timeout": "停止しない子を打ち切る秒数"},
    #   "戻り値": {"result": "(報告, 末尾行)"}
    # }
    def observe(
        self, script: str, *args: str, timeout: float = 60
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        path = self.work / "child.py"
        path.write_text(textwrap.dedent(script), encoding="utf-8")
        rows, exit_code = cli.observe_command(
            self.cfg,
            "pr",
            [sys.executable, str(path), *args],
            self.work,
            1,
            timeout=timeout,
        )
        for row in rows:
            validate_schema(row, SAMPLE_SCHEMA)
        report = rs.evaluate_rows(self.profile, rows, cli.environment_info())
        validate_schema(report, REPORT_SCHEMA)
        self.assertEqual(exit_code, 0)
        return report, rows[-1]

    # {
    #   "責務": "判定に必要な標本数を返す",
    #   "処理": ["区間数×最小標本数に、warmupへ入りうる最大数と余裕を足す"],
    #   "引数": [],
    #   "戻り値": {"count": "取る標本数"}
    # }
    def wanted_samples(self) -> int:
        needed = int(self.cfg["segments"]) * int(self.cfg["min_samples_per_segment"])
        warmup = int(self.cfg["warmup_seconds"] / self.cfg["interval_seconds"]) + 1
        return needed + warmup + 3

    # {
    #   "責務": "子の寿命を固定秒でなく標本数で決めて外部観測する",
    #   "処理": ["作業場所を作る", "子の起動完了後に標本を取る", "lockstepでは標本ごとに子の応答を待つ", "必要数に達したら停止ファイルを作る"],
    #   "引数": {"script": "子のコード。argv[1]が作業場所", "wanted": "停止させる標本数", "lockstep": "標本ごとにtickを出しackを待つか"},
    #   "戻り値": {"result": "(報告, 末尾行, 標本数, 作業場所)"}
    # }
    def observe_until_sampled(
        self, script: str, wanted: int, lockstep: bool = False
    ) -> tuple[dict[str, Any], dict[str, Any], int, Path]:
        work = Path(tempfile.mkdtemp(dir=self.work))
        ready = work / "ready"
        stop = work / "stop"
        reads: list[int] = []

        # {
        #   "責務": "ファイルができるまで上限つきで待つ",
        #   "処理": ["短く待って存在を調べる"],
        #   "引数": {"path": "待つファイル"},
        #   "戻り値": []
        # }
        def wait_for_file(path: Path) -> None:
            deadline = time.monotonic() + 30
            while not path.exists() and time.monotonic() < deadline:
                time.sleep(0.05)

        # {
        #   "責務": "標本を数え、必要数で子へ停止を指示する観測器",
        #   "フィールド": {},
        #   "補足": "読取り値は本物のProcessTreeGaugesのまま。lockstepでは標本ごとに子の応答を待つ"
        # }
        class CountingGauges(cli.resource_probes.ProcessTreeGauges):
            # {
            #   "責務": "子の起動完了を待ってから1標本を読む",
            #   "処理": ["初回は準備完了ファイルを上限つきで待つ", "本物の値を読む", "lockstepならtickを出してackを待つ", "必要数に達したら停止ファイルを作る"],
            #   "引数": [],
            #   "戻り値": {"values": "本物の標本値"}
            # }
            def read(self) -> dict[str, int | None]:
                if not reads:
                    wait_for_file(ready)
                values = super().read()
                reads.append(1)
                if len(reads) >= wanted:
                    stop.touch()
                elif lockstep:
                    (work / f"tick{len(reads)}").touch()
                    wait_for_file(work / f"ack{len(reads)}")
                return values

        with mock.patch.object(
            cli.resource_probes, "ProcessTreeGauges", CountingGauges
        ):
            report, footer = self.observe(script, str(work), timeout=600)
        return report, footer, len(reads), work

    # {
    #   "責務": "資源が増えない子を外部観測するとpassになることを、負荷に左右されない標本数で確かめる",
    #   "処理": ["子は停止ファイルができるまで待つ", "必要数の標本を取る", "判定と標本数を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_steady_child_passes(self) -> None:
        wanted = self.wanted_samples()
        report, _, reads, _ = self.observe_until_sampled(
            """
            import pathlib, sys, time
            work = pathlib.Path(sys.argv[1])
            (work / "ready").touch()
            end = time.time() + 300  # 観測側が壊れた時の上限
            while not (work / "stop").exists() and time.time() < end:
                time.sleep(0.1)
            """,
            wanted,
        )
        self.assertGreaterEqual(reads, wanted)
        self.assertEqual(report["verdict"], "pass", report["reasons"])
        self.assertEqual(report["metrics"]["os.handle_count"]["source"], "external")

    # {
    #   "責務": "handleが増え続ける子は判定に失敗するがobserveでは終了コード0であることを確かめる",
    #   "処理": ["子は標本1回ごとに3個開く", "必要数の標本を取る", "tail_growthと終了コードを調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_handle_leaking_child_fails_and_observe_mode_exits_zero(self) -> None:
        wanted = self.wanted_samples()
        report, _, reads, _ = self.observe_until_sampled(
            """
            import os, pathlib, sys, time
            work = pathlib.Path(sys.argv[1])
            held = []
            tick = 1
            (work / "ready").touch()
            end = time.time() + 300  # 観測側が壊れた時の上限
            while not (work / "stop").exists() and time.time() < end:
                if (work / f"tick{tick}").exists():
                    held += [open(os.devnull, "rb") for _ in range(3)]
                    (work / f"ack{tick}").touch()
                    tick += 1
                else:
                    time.sleep(0.02)
            """,
            wanted,
            lockstep=True,
        )
        self.assertGreaterEqual(reads, wanted)
        self.assertIn(
            "tail_growth",
            {
                r["code"]
                for r in report["reasons"]
                if r.get("metric") == "os.handle_count"
            },
        )
        self.assertFalse(report["run"]["gate_effective"])
        self.assertEqual(report["run"]["enforcement"], "observe")
        self.assertEqual(cli._exit_for(report, 0), 0)
        enforcing = {**report, "run": {**report["run"], "gate_effective": True}}
        self.assertEqual(cli._exit_for(enforcing, 0), 1)

    # {
    #   "責務": "親終了後に残る子孫が孤児として報告されることを確かめる",
    #   "処理": ["子は孫を起動してから準備完了にする", "2標本取った後に子を終了させる", "孤児の件数と理由を調べる", "孫を終了させる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_descendant_left_after_exit_is_orphan(self) -> None:
        script = """
            import pathlib, subprocess, sys, time
            work = pathlib.Path(sys.argv[1])
            grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
            (work / "orphan.pid").write_text(str(grandchild.pid))
            (work / "ready").touch()
            end = time.time() + 300  # 観測側が壊れた時の上限
            while not (work / "stop").exists() and time.time() < end:
                time.sleep(0.1)
        """
        try:
            report, footer, _, _ = self.observe_until_sampled(script, 2)
        finally:
            for pid_file in self.work.glob("*/orphan.pid"):
                with contextlib.suppress(OSError, ValueError):
                    os.kill(int(pid_file.read_text()), 15)
        self.assertGreaterEqual(footer["orphan_count"], 1)
        self.assertIn("orphan_process", {r["code"] for r in report["reasons"]})


if __name__ == "__main__":
    unittest.main()
