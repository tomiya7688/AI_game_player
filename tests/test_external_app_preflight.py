"""External App Profileのpreflight（Issue #589）の試験。実ウィンドウには触れず、fakeの観測値だけを使う。"""

from __future__ import annotations

import ast
import copy
import time
import unittest
from pathlib import Path

from ai_game_player.data_class_policy import DataClassPolicy
from ai_game_player.external_app_preflight import (
    PreflightObservation,
    PreflightStatus,
    run_preflight,
)
from ai_game_player.external_app_profile import ExternalAppProfile
from test_external_app_profile import valid_profile_dict

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "ai_game_player"
    / "external_app_preflight.py"
)


# {
#   "責務": "判定に使う有効なProfileを作る",
#   "処理": ["valid_profile_dictから検証済みProfileを作る"],
#   "引数": [],
#   "戻り値": ["ExternalAppProfile: 検証済みProfile"]
# }
def make_profile() -> ExternalAppProfile:
    return ExternalAppProfile.from_dict(valid_profile_dict())


# {
#   "責務": "全項目が揃った観測値を作り、一部だけ上書きできるようにする",
#   "処理": ["既定の観測値へ上書きを適用する"],
#   "引数": {"overrides": "上書きする項目"},
#   "戻り値": ["PreflightObservation: 観測値"]
# }
def good_observation(**overrides: object) -> PreflightObservation:
    values: dict[str, object] = {
        "app_version": "2.1.0",
        "process_image_name": "sample.exe",
        "window_class": "SampleMainWindow",
        "window_title": "Sample App",
        "screen": "main",
        "valid_selector_ids": frozenset({"input_box"}),
        "game_window_active": False,
        "structured_transport_available": False,
    }
    values.update(overrides)
    return PreflightObservation(**values)  # type: ignore[arg-type]


# {
#   "責務": "すべての区分に同意がある判定関数を返す",
#   "処理": ["常にTrueを返す"],
#   "引数": {"_data_class": "区分ID（使わない）"},
#   "戻り値": ["bool: 同意あり"]
# }
def allow_consent(_data_class: str) -> bool:
    return True


# {
#   "責務": "試験用の区分方針を作る",
#   "処理": ["DataClassPolicyを指定の感度と送信方針で作る"],
#   "引数": {"sensitivity": "感度", "remote": "送信方針"},
#   "戻り値": ["DataClassPolicy: 試験用の方針"]
# }
def make_policy(sensitivity: str = "low", remote: str = "opt_in") -> DataClassPolicy:
    return DataClassPolicy(
        data_class="prompt_text",
        sensitivity=sensitivity,
        default_persistence="never" if sensitivity == "forbidden" else "off",
        default_retention_ms=None,
        remote=remote,
        contains=(),
        owner_modules=("ai_game_player.external_app_preflight",),
        implemented=True,
        description="試験用",
    )


# {
#   "責務": "低感度の区分方針を返す判定関数を作る",
#   "処理": ["make_policyで低感度の方針を作る"],
#   "引数": {"_data_class": "区分ID（使わない）"},
#   "戻り値": ["DataClassPolicy: 低感度の方針"]
# }
def allow_policy(_data_class: str) -> DataClassPolicy:
    return make_policy()


# {
#   "責務": "preflightがpassになる条件を試験する",
#   "フィールド": {"テスト": "unittestのテストケースを束ねる"}
# }
class PreflightPassTest(unittest.TestCase):
    # {
    #   "責務": "全部の前提が揃った時だけpassになることを確かめる",
    #   "処理": ["正しい観測値で判定する", "status=passと理由なしを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_all_conditions_met_returns_pass(self) -> None:
        result = run_preflight(
            make_profile(), good_observation(), allow_consent, allow_policy
        )
        self.assertEqual(result.status, PreflightStatus.PASS)
        self.assertEqual(result.reasons, ())


# {
#   "責務": "preflightの理由コードごとの拒否を試験する",
#   "フィールド": {"テスト": "unittestのテストケースを束ねる"}
# }
class PreflightFailTest(unittest.TestCase):
    # {
    #   "責務": "理由コードごとに、拒否されることと理由を確かめる",
    #   "処理": ["観測値を1項目だけ変える", "期待する理由が含まれることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def assert_fail_with(
        self,
        reason: str,
        observation: PreflightObservation,
        consent=allow_consent,
        policy=allow_policy,
    ) -> None:
        result = run_preflight(make_profile(), observation, consent, policy)
        self.assertEqual(result.status, PreflightStatus.FAIL)
        self.assertIn(reason, result.reasons)

    def test_app_version_mismatch(self) -> None:
        self.assert_fail_with(
            "app_version_mismatch", good_observation(app_version="3.0.0")
        )

    def test_process_mismatch(self) -> None:
        self.assert_fail_with(
            "process_mismatch", good_observation(process_image_name="other.exe")
        )

    def test_window_identity_mismatch(self) -> None:
        self.assert_fail_with(
            "window_identity_mismatch", good_observation(window_title="Other")
        )
        self.assert_fail_with(
            "window_identity_mismatch", good_observation(window_class="Other")
        )

    def test_selector_stale_when_absent_from_valid_set(self) -> None:
        self.assert_fail_with(
            "selector_stale", good_observation(valid_selector_ids=frozenset())
        )

    def test_selector_stale_when_selector_version_differs(self) -> None:
        # Selectorは2.0.0で検証されたが、観測した版は2.1.0なので失効として拒否する
        data = valid_profile_dict()
        data["selectors"][0]["app_version"] = "2.0.0"
        data["app"]["allowed_versions"] = ["2.0.0", "2.1.0"]
        stale_profile = ExternalAppProfile.from_dict(data)
        result = run_preflight(
            stale_profile, good_observation(), allow_consent, allow_policy
        )
        self.assertEqual(result.status, PreflightStatus.FAIL)
        self.assertIn("selector_stale", result.reasons)

    def test_revoked_selector_is_stale(self) -> None:
        data = valid_profile_dict()
        data["selectors"][0]["status"] = "revoked"
        profile = ExternalAppProfile.from_dict(data)
        result = run_preflight(profile, good_observation(), allow_consent, allow_policy)
        self.assertEqual(result.status, PreflightStatus.FAIL)
        self.assertIn("selector_stale", result.reasons)

    def test_game_window_conflict(self) -> None:
        self.assert_fail_with(
            "game_window_conflict", good_observation(game_window_active=True)
        )

    def test_structured_transport_declines_gui_fallback(self) -> None:
        self.assert_fail_with(
            "structured_transport_available",
            good_observation(structured_transport_available=True),
        )

    def test_data_class_not_declared_and_forbidden(self) -> None:
        self.assert_fail_with(
            "data_class_not_declared", good_observation(), policy=lambda _c: None
        )

        self.assert_fail_with(
            "data_class_forbidden",
            good_observation(),
            policy=lambda _c: make_policy("forbidden", "never"),
        )

    def test_consent_missing_and_consent_exception(self) -> None:
        self.assert_fail_with(
            "consent_missing", good_observation(), consent=lambda _c: False
        )

        def raising(_c: str) -> bool:
            raise OSError("consent store unavailable")

        self.assert_fail_with("consent_missing", good_observation(), consent=raising)

    def test_policy_exception_is_rejected(self) -> None:
        def raising(_c: str) -> DataClassPolicy:
            raise OSError("policy unavailable")

        self.assert_fail_with(
            "data_class_not_declared", good_observation(), policy=raising
        )


# {
#   "責務": "観測値の欠落時にfail-closedになることを試験する",
#   "フィールド": {"テスト": "unittestのテストケースを束ねる"}
# }
class PreflightMissingObservationTest(unittest.TestCase):
    # {
    #   "責務": "観測値が欠けた時に安全側（fail）へ倒れることを確かめる",
    #   "処理": ["判定に必要な観測値をNoneにする", "observation_missingが出ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_missing_observation_fails_closed(self) -> None:
        for field in (
            "app_version",
            "process_image_name",
            "window_class",
            "window_title",
            "valid_selector_ids",
            "game_window_active",
            "structured_transport_available",
        ):
            with self.subTest(field=field):
                observation = good_observation(**{field: None})
                result = run_preflight(
                    make_profile(), observation, allow_consent, allow_policy
                )
                self.assertEqual(result.status, PreflightStatus.FAIL)
                self.assertIn("observation_missing", result.reasons)

    def test_unknown_screen_fails_closed(self) -> None:
        result = run_preflight(
            make_profile(),
            good_observation(screen="unknown"),
            allow_consent,
            allow_policy,
        )
        self.assertEqual(result.status, PreflightStatus.FAIL)
        self.assertIn("observation_missing", result.reasons)

        result = run_preflight(
            make_profile(), good_observation(screen=None), allow_consent, allow_policy
        )
        self.assertEqual(result.status, PreflightStatus.FAIL)
        self.assertIn("observation_missing", result.reasons)


# {
#   "責務": "ログイン・権限画面のneeds_userを試験する",
#   "フィールド": {"テスト": "unittestのテストケースを束ねる"}
# }
class PreflightNeedsUserTest(unittest.TestCase):
    # {
    #   "責務": "ログイン・権限画面はNEEDS_USERになり、自動で同意しないことを確かめる",
    #   "処理": ["screenをlogin・permissionにする", "needs_userと理由を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_login_screen_needs_user(self) -> None:
        result = run_preflight(
            make_profile(),
            good_observation(screen="login"),
            allow_consent,
            allow_policy,
        )
        self.assertEqual(result.status, PreflightStatus.NEEDS_USER)
        self.assertEqual(result.reasons, ("login_required",))

    def test_permission_screen_needs_user(self) -> None:
        result = run_preflight(
            make_profile(),
            good_observation(screen="permission"),
            allow_consent,
            allow_policy,
        )
        self.assertEqual(result.status, PreflightStatus.NEEDS_USER)
        self.assertEqual(result.reasons, ("permission_required",))

    def test_fail_takes_precedence_over_needs_user(self) -> None:
        result = run_preflight(
            make_profile(),
            good_observation(screen="login", app_version="3.0.0"),
            allow_consent,
            allow_policy,
        )
        self.assertEqual(result.status, PreflightStatus.FAIL)
        self.assertIn("app_version_mismatch", result.reasons)
        self.assertIn("login_required", result.reasons)


# {
#   "責務": "preflightの副作用のなさと計測を試験する",
#   "フィールド": {"テスト": "unittestのテストケースを束ねる"}
# }
class PreflightBoundaryTest(unittest.TestCase):
    # {
    #   "責務": "preflightが実ウィンドウ・Windows API・window_selectorに依存しないことを確かめる",
    #   "処理": ["モジュールの構文木でimportを集める", "禁止モジュールが無いことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_module_does_not_touch_windows_or_real_window_api(self) -> None:
        tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        forbidden = {
            "ctypes",
            "ai_game_player.window_selector",
            "ai_game_player.windows_input",
            "ai_game_player.windows_abi",
            "ai_game_player.frame_window",
        }
        self.assertFalse(
            imported & forbidden, f"forbidden imports: {imported & forbidden}"
        )

    # {
    #   "責務": "preflightの入力と結果が呼び出し元のProfileを変更しないことを確かめる",
    #   "処理": ["Profileのdictを複製して比較する", "判定後も同じことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_preflight_does_not_mutate_profile(self) -> None:
        profile = make_profile()
        before = copy.deepcopy(valid_profile_dict())
        run_preflight(profile, good_observation(), allow_consent, allow_policy)
        self.assertEqual(valid_profile_dict(), before)

    # {
    #   "責務": "preflightの1回の時間を計測し、p50とp95を記録できることを確かめる（fake入力のみ）",
    #   "処理": ["200回判定して経過時間を集める", "p50とp95を算出する", "例外なく完了することを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_latency_is_measured_with_fake_inputs(self) -> None:
        profile = make_profile()
        observation = good_observation()
        samples: list[float] = []
        for _ in range(200):
            start = time.perf_counter()
            run_preflight(profile, observation, allow_consent, allow_policy)
            samples.append((time.perf_counter() - start) * 1000.0)
        samples.sort()
        p50 = samples[len(samples) // 2]
        p95 = samples[int(len(samples) * 0.95) - 1]
        self.assertGreaterEqual(p95, p50)
        print(
            f"\n[measure] external_app_preflight p50={p50:.4f}ms p95={p95:.4f}ms (n=200, fake inputs)"
        )


if __name__ == "__main__":
    unittest.main()
