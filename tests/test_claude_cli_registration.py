"""Claude CLIの登録値とログイン事前確認（Issue #1005）の試験。fake CLIだけを使い、実在のclaudeは呼ばない。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from ai_game_player.claude_cli_registration import (
    CLAUDE_JUDGE_SCHEMA,
    CLAUDE_REGISTRATION_ID,
    AUTH_STATUS_ARGV,
    ClaudeAuthChecker,
    build_claude_cli_registration,
    resolve_claude_executable,
)
from ai_game_player.data_class_policy import DataClassPolicy
from ai_game_player.external_agent_registration import (
    ExternalAgentRegistration,
    ExternalAgentRegistry,
    ExternalAgentRequest,
)
from ai_game_player.external_agent_runner import ExternalAgentRunner

NOW = 1_000_000.0
DUMMY_EMAIL = "person@example.invalid"
DATA_CLASS = "decision_context_summary"


# {
#   "責務": "試験用のDataClassPolicyを作る",
#   "処理": ["低感度・opt_inの方針を返す"],
#   "引数": {"data_class": "区分ID"},
#   "戻り値": {"policy": "DataClassPolicy"}
# }
def make_policy(data_class: str) -> DataClassPolicy:
    return DataClassPolicy(
        data_class=data_class,
        sensitivity="low",
        default_persistence="off",
        default_retention_ms=None,
        remote="opt_in",
        contains=(),
        owner_modules=("ai_game_player.claude_cli_registration",),
        implemented=True,
        description="試験用",
    )


# {
#   "責務": "同意あり・方針ありの空の登録簿を作る",
#   "処理": ["判定関数を注入して構築する"],
#   "引数": [],
#   "戻り値": {"registry": "ExternalAgentRegistry"}
# }
def make_registry() -> ExternalAgentRegistry:
    return ExternalAgentRegistry(lambda _c: True, make_policy)


# {
#   "責務": "Pythonを実行ファイルにした登録値を作る（fake CLI用）",
#   "処理": ["sys.executableで登録を組み立てる"],
#   "引数": [],
#   "戻り値": {"registration": "ExternalAgentRegistration"}
# }
def make_fake_registration() -> ExternalAgentRegistration:
    return build_claude_cli_registration(sys.executable)


# {
#   "責務": "ClaudeAuthCheckerの試験の共通準備（一時ディレクトリ・登録簿・fakeスクリプトの置き場）",
#   "フィールド": {"registry": "登録簿", "workdir": "空の作業ディレクトリ", "scripts": "fakeスクリプトの置き場"}
# }
class CheckerTestBase(unittest.TestCase):
    # {
    #   "責務": "一時ディレクトリと登録簿を用意し、fake登録を登録する",
    #   "処理": ["一時ディレクトリを作る", "登録簿へ登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.workdir = root / "work"
        self.workdir.mkdir()
        self.scripts = root / "scripts"
        self.scripts.mkdir()
        self.registry = make_registry()
        self.registry.register(make_fake_registration())

    # {
    #   "責務": "指定の本文を実行するfakeスクリプトで検査器を作る",
    #   "処理": ["スクリプトを書く", "status_argvをそのスクリプトにして構築する"],
    #   "引数": {"body": "Pythonのコード", "runner": "起動部品。省略時は実物", "timeout_s": "期限秒"},
    #   "戻り値": {"checker": "ClaudeAuthChecker"}
    # }
    def make_checker(
        self, body: str, runner=None, timeout_s: float = 20.0
    ) -> ClaudeAuthChecker:
        script = self.scripts / "fake_claude.py"
        script.write_text(body, encoding="utf-8")
        return ClaudeAuthChecker(
            self.registry,
            CLAUDE_REGISTRATION_ID,
            runner or ExternalAgentRunner(),
            self.workdir,
            status_argv=(str(script),),
            timeout_s=timeout_s,
            allow_custom_status_argv=True,
        )

    # {
    #   "責務": "固定のJSONを標準出力へ出すfakeの本文を作る",
    #   "処理": ["json.dumpsしたものをprintするコードを返す"],
    #   "引数": {"payload": "出力するJSON値"},
    #   "戻り値": {"body": "Pythonのコード"}
    # }
    @staticmethod
    def print_json(payload: object) -> str:
        return f"import json\nprint(json.dumps({payload!r}))\n"


# {
#   "責務": "Claude CLIの登録（登録契約・引数の固定化・JSON Schemaの往復・環境変数の許可リスト・データ区分の拒否・実行ファイルの解決）を試験する",
#   "フィールド": {}
# }
class RegistrationTests(unittest.TestCase):
    # {
    #   "責務": "試験1: 登録値が登録契約を通り、固定引数が設計と一致する",
    #   "処理": ["登録する", "固定引数の並びを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_registration_passes_and_argv_matches(self) -> None:
        registration = make_fake_registration()
        make_registry().register(registration)
        argv = registration.argv_template
        self.assertEqual(
            argv[:-1],
            (
                "-p",
                "--model",
                "haiku",
                "--effort",
                "low",
                "--tools=",
                "--disable-slash-commands",
                "--no-session-persistence",
                "--strict-mcp-config",
                "--output-format",
                "json",
                "--json-schema",
            ),
        )
        self.assertEqual(registration.registration_id, CLAUDE_REGISTRATION_ID)
        self.assertEqual(registration.capabilities, frozenset({"judge"}))
        self.assertEqual(registration.permission.data_classes, (DATA_CLASS,))
        self.assertEqual(registration.permission.max_calls_per_hour, 12)
        self.assertEqual(registration.permission.timeout_s, 60.0)

    # {
    #   "責務": "試験2: 引数のJSONがCLAUDE_JUDGE_SCHEMAへ戻せる",
    #   "処理": ["最後の引数をjson.loadsして比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_schema_round_trips(self) -> None:
        argv = make_fake_registration().argv_template
        self.assertEqual(json.loads(argv[-1]), CLAUDE_JUDGE_SCHEMA)
        self.assertNotIn(" ", argv[-1])

    # {
    #   "責務": "試験3: 秘密・個人識別の環境変数名は許可リストに入らない",
    #   "処理": ["既定の許可リストを調べる", "登録値へ入れようとしてValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_env_allowlist_rejects_secret_names(self) -> None:
        registration = make_fake_registration()
        for name in ("CLAUDE_CODE_USER_EMAIL", "ANTHROPIC_API_KEY"):
            self.assertNotIn(name, registration.env_allowlist)
            data = registration.to_dict()
            data["env_allowlist"] = [*registration.env_allowlist, name]
            data["executable"] = registration.executable
            with self.assertRaises(ValueError):
                ExternalAgentRegistration.from_dict(data)

    # {
    #   "責務": "試験4: 画像のprivacy区分は拒否される",
    #   "処理": ["画像区分を渡してValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_image_data_class_rejected(self) -> None:
        for name in ("image", "screenshot_summary", "screen_capture"):
            with self.assertRaises(ValueError):
                build_claude_cli_registration(sys.executable, (name,))

    # {
    #   "責務": "試験5: 実行ファイルの解決（見つかる・無い・相対・存在しない）",
    #   "処理": ["whichを注入して各場合の戻り値を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_resolve_executable(self) -> None:
        found = resolve_claude_executable(lambda _n: sys.executable)
        self.assertEqual(found, sys.executable)
        self.assertIsNone(resolve_claude_executable(lambda _n: None))
        self.assertIsNone(
            resolve_claude_executable(lambda _n: "no_such_dir/claude_missing.exe")
        )
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "claude.exe").write_text("x", encoding="utf-8")
            before = os.getcwd()
            os.chdir(tmp)
            try:
                relative = resolve_claude_executable(lambda _n: "claude.exe")
                self.assertIsNotNone(relative)
                assert relative is not None
                self.assertTrue(Path(relative).is_absolute())
                self.assertTrue(Path(relative).is_file())
            finally:
                os.chdir(before)
        # 先頭の名前が無ければ次の名前を試す
        names = []

        def which(name: str):
            names.append(name)
            return sys.executable if name == "claude" else None

        self.assertEqual(resolve_claude_executable(which), sys.executable)
        self.assertEqual(names, ["claude.exe", "claude"])


# {
#   "責務": "ClaudeAuthCheckerの認証状態の判定（ログイン・未ログイン・失敗・個人情報の非保持・通知の回数・登録の差し替え・例外時の失敗扱い）を試験する",
#   "フィールド": {}
# }
class CheckerTests(CheckerTestBase):
    # {
    #   "責務": "試験6: loggedIn=trueでlogged_in・ok記録・admit許可になる",
    #   "処理": ["確認する", "admitが許可することを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_logged_in(self) -> None:
        checker = self.make_checker(self.print_json({"loggedIn": True}))
        result = checker.check(NOW)
        self.assertEqual(
            (result.status, result.recorded, result.notify), ("logged_in", True, False)
        )
        request = ExternalAgentRequest(
            "req1", CLAUDE_REGISTRATION_ID, "judge", (DATA_CLASS,), {"k": "v"}
        )
        decision = self.registry.admit(request, NOW + 1)
        self.assertTrue(decision.allowed, decision.reason_code)

    # {
    #   "責務": "試験7: loggedIn=falseでnot_authenticatedになりadmitが拒否する",
    #   "処理": ["確認する", "admitの拒否コードを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_not_authenticated(self) -> None:
        checker = self.make_checker(self.print_json({"loggedIn": False}))
        result = checker.check(NOW)
        self.assertEqual(result.status, "not_authenticated")
        self.assertTrue(result.recorded)
        request = ExternalAgentRequest(
            "req1", CLAUDE_REGISTRATION_ID, "judge", (DATA_CLASS,), {}
        )
        decision = self.registry.admit(request, NOW + 1)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, "precheck_unconfirmed")

    # {
    #   "責務": "試験8: 失敗の各形でfailedになり、ok=Falseが記録される",
    #   "処理": ["非0終了・不正JSON・timeout・欠落・文字列trueを順に確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_failures(self) -> None:
        cases = {
            "nonzero": (
                "import sys\nprint('{\"loggedIn\": true}')\nsys.exit(3)\n",
                20.0,
            ),
            "bad_json": ("print('not json')\n", 20.0),
            "timeout": ("import time\ntime.sleep(30)\n", 0.5),
            "missing": (self.print_json({"other": 1}), 20.0),
            "string_true": (self.print_json({"loggedIn": "true"}), 20.0),
        }
        for label, (body, timeout_s) in cases.items():
            with self.subTest(label):
                checker = self.make_checker(body, timeout_s=timeout_s)
                result = checker.check(NOW)
                self.assertEqual(result.status, "failed")
                self.assertTrue(result.recorded)
                ok, _at, detail = self.registry._prechecks[CLAUDE_REGISTRATION_ID]
                self.assertFalse(ok)
                self.assertEqual(detail, "claude_precheck_failed")

    # {
    #   "責務": "試験9: 出力のメール様文字列が結果・detail・登録簿に残らない",
    #   "処理": ["メール入りの出力で確認する", "結果と保持値を文字列化して探す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_no_personal_information_kept(self) -> None:
        body = (
            "import json, sys\n"
            f"print(json.dumps({{'loggedIn': True, 'email': '{DUMMY_EMAIL}'}}))\n"
            f"sys.stderr.write('{DUMMY_EMAIL}')\n"
        )
        for text in (
            body,
            f"import sys\nsys.stderr.write('{DUMMY_EMAIL}')\nprint('{DUMMY_EMAIL}')\n",
        ):
            checker = self.make_checker(text)
            result = checker.check(NOW)
            self.assertNotIn(DUMMY_EMAIL, repr(result))
            self.assertNotIn(DUMMY_EMAIL, repr(self.registry._prechecks))

    # {
    #   "責務": "試験10: 通知は未ログインへ変わった時だけ1回",
    #   "処理": ["not_authenticatedの連続", "logged_inを挟む", "failedを挟む"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_notify_only_on_change(self) -> None:
        bad = self.print_json({"loggedIn": False})
        good = self.print_json({"loggedIn": True})
        broken = "print('not json')\n"
        checker = self.make_checker(bad)
        self.assertTrue(checker.check(NOW).notify)
        self.assertFalse(checker.check(NOW + 1).notify)
        checker = self.rewrite(checker, good)
        self.assertFalse(checker.check(NOW + 2).notify)
        checker = self.rewrite(checker, bad)
        self.assertTrue(checker.check(NOW + 3).notify)
        checker = self.rewrite(checker, broken)
        self.assertFalse(checker.check(NOW + 4).notify)
        checker = self.rewrite(checker, bad)
        # failedを挟んでも、未ログインへ変わったので再び通知する
        self.assertTrue(checker.check(NOW + 5).notify)

    # {
    #   "責務": "同じ検査器のままfakeスクリプトの本文だけ差し替える",
    #   "処理": ["スクリプトを上書きする"],
    #   "引数": {"checker": "検査器", "body": "新しい本文"},
    #   "戻り値": {"checker": "同じ検査器"}
    # }
    def rewrite(self, checker: ClaudeAuthChecker, body: str) -> ClaudeAuthChecker:
        (self.scripts / "fake_claude.py").write_text(body, encoding="utf-8")
        return checker

    # {
    #   "責務": "試験11: 確認中に再登録されたら記録しない",
    #   "処理": ["起動中にunregisterと再登録を行うRunnerで確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stale_revision_not_recorded(self) -> None:
        registry = self.registry

        class ReplacingRunner(ExternalAgentRunner):
            # {
            #   "責務": "実行の途中で登録を差し替える",
            #   "処理": ["unregisterして再登録する", "実物を呼ぶ"],
            #   "引数": {"policy": "起動の制限", "request": "要求"},
            #   "戻り値": {"result": "RunnerResult"}
            # }
            def run(self, policy, request, cancel_event=None):
                registry.unregister(CLAUDE_REGISTRATION_ID)
                registry.register(make_fake_registration())
                return super().run(policy, request, cancel_event)

        checker = self.make_checker(
            self.print_json({"loggedIn": True}), runner=ReplacingRunner()
        )
        result = checker.check(NOW)
        self.assertEqual(result.status, "logged_in")
        self.assertFalse(result.recorded)
        self.assertNotIn(CLAUDE_REGISTRATION_ID, registry._prechecks)

    # {
    #   "責務": "試験12: RunnerがValueErrorを投げてもfailedを返し、ok=Falseを記録する",
    #   "処理": ["例外を投げるRunnerで確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_runner_value_error_is_failed(self) -> None:
        class RaisingRunner:
            # {
            #   "責務": "必ずValueErrorを投げる",
            #   "処理": ["例外を投げる"],
            #   "引数": {"policy": "起動の制限", "request": "要求"},
            #   "戻り値": []
            # }
            def run(self, policy, request, cancel_event=None):
                raise ValueError("実行ファイルが消えた")

        checker = self.make_checker(
            self.print_json({"loggedIn": True}), runner=RaisingRunner()
        )
        result = checker.check(NOW)
        self.assertEqual(result.status, "failed")
        self.assertTrue(result.recorded)
        self.assertFalse(self.registry._prechecks[CLAUDE_REGISTRATION_ID][0])


# {
#   "責務": "status_argvの許可制（既定のauth statusだけを本番で通し、差し替えは試験用フラグが必要）を試験する",
#   "フィールド": {}
# }
class StatusArgvGuardTests(CheckerTestBase):
    # {
    #   "責務": "試験1: 既定と違うstatus_argvを試験用フラグ無しで渡すとValueErrorになる",
    #   "処理": ["既定と違う引数でコンストラクタを呼ぶ", "ValueErrorと文言を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_custom_status_argv_requires_flag(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            ClaudeAuthChecker(
                self.registry,
                CLAUDE_REGISTRATION_ID,
                ExternalAgentRunner(),
                self.workdir,
                status_argv=("--version",),
            )
        self.assertIn("allow_custom_status_argv=True", str(ctx.exception))

    # {
    #   "責務": "試験2: 既定値のauth statusを明示的に渡すのは許可される",
    #   "処理": ["既定値の引数を明示してコンストラクタを呼ぶ", "例外が出ないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_explicit_default_status_argv_is_allowed(self) -> None:
        checker = ClaudeAuthChecker(
            self.registry,
            CLAUDE_REGISTRATION_ID,
            ExternalAgentRunner(),
            self.workdir,
            status_argv=("auth", "status"),
        )
        self.assertIsNotNone(checker)
        self.assertEqual(AUTH_STATUS_ARGV, ("auth", "status"))


if __name__ == "__main__":
    unittest.main()
