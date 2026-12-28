"""版つきExternal App Profileの型と検証（Issue #589）の試験。実機・実ネットワークは使わない。"""

from __future__ import annotations

import copy
import unittest

from ai_game_player.external_app_profile import (
    PROFILE_SCHEMA_VERSION,
    ExternalAppProfile,
    ProfileError,
    StepKind,
)


# {
#   "責務": "試験用の正しい版1のProfile dictを作る",
#   "処理": ["固定の値でdictを組み立てる"],
#   "引数": [],
#   "戻り値": ["dict: Profileのdict"]
# }
def valid_profile_dict() -> dict:
    return {
        "schema_version": 1,
        "profile_id": "sample_app",
        "provenance": "user_installed",
        "app": {
            "app_id": "sample_app",
            "process_image_name": "sample.exe",
            "allowed_versions": ["2.1.0"],
        },
        "window": {
            "process_image_name": "sample.exe",
            "window_class": "SampleMainWindow",
            "title": "Sample App",
        },
        "selectors": [
            {
                "selector_id": "input_box",
                "app_version": "2.1.0",
                "revision": 1,
                "status": "valid",
            },
        ],
        "steps": [
            {"step_id": "s1", "kind": "activate", "timeout_ms": 5000},
            {"step_id": "s2", "kind": "window_wait", "timeout_ms": 5000},
            {
                "step_id": "s3",
                "kind": "focus",
                "selector_id": "input_box",
                "timeout_ms": 2000,
            },
            {
                "step_id": "s4",
                "kind": "text_submit",
                "selector_id": "input_box",
                "timeout_ms": 2000,
            },
            {
                "step_id": "s5",
                "kind": "wait_completion",
                "selector_id": "input_box",
                "timeout_ms": 60000,
            },
            {
                "step_id": "s6",
                "kind": "result_extraction",
                "selector_id": "input_box",
                "timeout_ms": 5000,
            },
            {"step_id": "s7", "kind": "focus_restore", "timeout_ms": 2000},
        ],
        "permission": {"data_classes": ["prompt_text"], "login_handling": "needs_user"},
    }


# {
#   "責務": "Profileの読み込みと検証の規則を試験する",
#   "フィールド": {"テスト": "unittestのテストケースを束ねる"}
# }
class ExternalAppProfileParseTest(unittest.TestCase):
    # {
    #   "責務": "正しい版1のdictから不変のProfileを作れることを確かめる",
    #   "処理": ["from_dictで読み込む", "版・識別・Step数を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_valid_version_one_profile_is_accepted(self) -> None:
        profile = ExternalAppProfile.from_dict(valid_profile_dict())
        self.assertEqual(PROFILE_SCHEMA_VERSION, 1)
        self.assertEqual(profile.schema_version, 1)
        self.assertEqual(len(profile.steps), 7)
        self.assertEqual(profile.steps[0].kind, StepKind.ACTIVATE)
        self.assertEqual(profile.app.allowed_versions, ("2.1.0",))

    # {
    #   "責務": "版が1以外（古い版・新しい版・bool・文字列）のProfileを拒否することを確かめる",
    #   "処理": ["schema_versionを差し替える", "schema_version_unsupportedが出ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unsupported_schema_versions_are_rejected(self) -> None:
        for bad in (0, 2, 99, True, "1", None):
            with self.subTest(value=bad):
                data = valid_profile_dict()
                data["schema_version"] = bad
                with self.assertRaises(ProfileError) as ctx:
                    ExternalAppProfile.from_dict(data)
                self.assertEqual(ctx.exception.reason, "schema_version_unsupported")

    # {
    #   "責務": "既知以外のキーと実行系のキーを、raw scriptとして拒否することを確かめる",
    #   "処理": ["Profile・Step・Windowへ余分なキーを入れる", "reasonを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_and_script_keys_are_rejected(self) -> None:
        data = valid_profile_dict()
        data["script"] = "powershell -c x"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "raw_script_rejected")

        for key in ("command", "exec"):
            with self.subTest(key=key):
                data = valid_profile_dict()
                data["steps"][0][key] = "cmd"
                with self.assertRaises(ProfileError) as ctx:
                    ExternalAppProfile.from_dict(data)
                self.assertEqual(ctx.exception.reason, "raw_script_rejected")

        data = valid_profile_dict()
        data["unexpected"] = 1
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "unknown_key")

    # {
    #   "責務": "列挙外のStep種別を拒否することを確かめる",
    #   "処理": ["kindを未知の値にする", "unknown_step_kindを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_step_kind_is_rejected(self) -> None:
        data = valid_profile_dict()
        data["steps"][2]["kind"] = "paste_text"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "unknown_step_kind")

    # {
    #   "責務": "Stepの順序規則違反を拒否することを確かめる",
    #   "処理": ["先頭・末尾・提出後の順序を崩す", "step_order_invalidを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_step_order_violations_are_rejected(self) -> None:
        cases = {
            "first_not_activate": lambda steps: steps.insert(0, steps.pop(1)),
            "last_not_focus_restore": lambda steps: steps.append(steps.pop(0)),
            "no_wait_completion": lambda steps: steps.pop(4),
            "extraction_before_completion": lambda steps: steps.insert(4, steps.pop(5)),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                data = valid_profile_dict()
                mutate(data["steps"])
                with self.assertRaises(ProfileError) as ctx:
                    ExternalAppProfile.from_dict(data)
                self.assertEqual(ctx.exception.reason, "step_order_invalid")

    # {
    #   "責務": "timeoutの境界値と非有限値を確かめる",
    #   "処理": ["600000は通す", "600001・0・NaN・無限大・bool・文字列は拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_timeout_bounds_and_non_finite_values(self) -> None:
        data = valid_profile_dict()
        data["steps"][1]["timeout_ms"] = 600000
        ExternalAppProfile.from_dict(data)

        for bad in (600001, 0, -1, float("nan"), float("inf"), True, "5000"):
            with self.subTest(value=bad):
                data = valid_profile_dict()
                data["steps"][1]["timeout_ms"] = bad
                with self.assertRaises(ProfileError) as ctx:
                    ExternalAppProfile.from_dict(data)
                self.assertEqual(ctx.exception.reason, "invalid_value")

    # {
    #   "責務": "Windowの実行ファイル名がAppと違うProfileを拒否することを確かめる",
    #   "処理": ["window.process_image_nameを変える", "identity_mismatchを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_window_process_must_match_app(self) -> None:
        data = valid_profile_dict()
        data["window"]["process_image_name"] = "other.exe"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "identity_mismatch")

    # {
    #   "責務": "Selectorの参照切れ・重複・版の不一致・失効の形を拒否することを確かめる",
    #   "処理": ["存在しないselector_idを参照する", "同じIDを2回定義する", "allowed_versionsに無い版のSelectorを置く", "statusを不明な値にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_selector_reference_and_shape_errors(self) -> None:
        data = valid_profile_dict()
        data["steps"][2]["selector_id"] = "missing"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "selector_missing")

        data = valid_profile_dict()
        data["selectors"].append(copy.deepcopy(data["selectors"][0]))
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "duplicate_id")

        data = valid_profile_dict()
        data["selectors"][0]["app_version"] = "9.9.9"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "invalid_value")

        data = valid_profile_dict()
        data["selectors"][0]["status"] = "maybe"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "invalid_value")

    # {
    #   "責務": "login_handlingの固定値・秘密らしい値・区分ID形式の違反を拒否することを確かめる",
    #   "処理": ["login_handlingをautoにする", "sk-で始まる値を入れる", "区分IDに大文字を使う"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_permission_and_secret_checks(self) -> None:
        data = valid_profile_dict()
        data["permission"]["login_handling"] = "auto"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "invalid_value")

        data = valid_profile_dict()
        data["window"]["title"] = "sk-abcdef123456"
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "secret_like_value")

        data = valid_profile_dict()
        data["permission"]["data_classes"] = ["Prompt"]
        with self.assertRaises(ProfileError) as ctx:
            ExternalAppProfile.from_dict(data)
        self.assertEqual(ctx.exception.reason, "invalid_value")

    # {
    #   "責務": "Profileの不変性（構築後に値を変えられないこと）を確かめる",
    #   "処理": ["stepsへ代入する", "FrozenInstanceErrorが出ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_profile_is_immutable(self) -> None:
        profile = ExternalAppProfile.from_dict(valid_profile_dict())
        with self.assertRaises(AttributeError):
            profile.steps = ()  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
