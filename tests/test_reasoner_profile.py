"""版つきReasonerProfileの型・検証・Routing Snapshotの試験（Issue #585）。

設計: doc/design/issue-585-reasoner-profile.md
試験はfakeの登録とfakeのConsentだけを使う。ネットワーク・GPU・時計・ファイルには触れない。
"""

from __future__ import annotations

import json
import unittest
from typing import Any

from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.inference_capability_v2 import (
    CapabilityLocation,
    InferenceCapabilityV2,
)
from ai_game_player.inference_task_v2 import (
    InputKind,
    OutputKind,
    PrivacyClass,
    TaskKind,
)
from ai_game_player.reasoner_profile import (
    CODE_CAPABILITY_MISSING,
    CODE_DEADLINE_TOO_SHORT,
    CODE_DUPLICATE_ROLE,
    CODE_FALLBACK_CONFLICT,
    CODE_MISSING_ROLE,
    CODE_REMOTE_BILLED,
    CODE_REMOTE_CONSENT_REQUIRED,
    CODE_REMOTE_IN_FALLBACK,
    CODE_REMOTE_UNVERIFIED,
    CODE_SECRET_FIELD_REJECTED,
    CODE_SECRET_VALUE_REJECTED,
    CODE_UNKNOWN_FIELD,
    CODE_UNREGISTERED_MODEL,
    CODE_UNSUPPORTED_VERSION,
    REASONER_REMOTE_DATA_CLASS,
    SCHEMA_REASONER_PROFILE,
    ModelBilling,
    ModelRegistration,
    ModelVerification,
    ReasonerProfile,
    ReasonerRole,
    ReasonerRoutingSnapshot,
    validate_reasoner_profile,
)

# 試験で使う全Roleの既定の締め切り（ms）。p95より長い値にする。
DEADLINE = 2000
# 各Roleの既定の呼び出し上限。
CALLS = 2


class FakeConsent:
    # {
    #   "責務": "同意の判定を固定の組だけ許すfake（#226のConsentStoreと同じ形）",
    #   "処理": ["許可する宛先の集合を保持する", "is_grantedで区分と宛先の組を照合する"],
    #   "引数": {"destinations": "許可する宛先（model_id）の集合"},
    #   "戻り値": []
    # }
    def __init__(self, destinations: frozenset[str]) -> None:
        self.destinations = destinations
        self.calls: list[tuple[str, str]] = []

    # {
    #   "責務": "区分と宛先の組に同意があるかを返す",
    #   "処理": ["問合せを記録する", "宛先が許可集合にあり区分が再利用の区分と一致する時だけTrueにする"],
    #   "引数": {"data_class": "区分", "destination": "宛先（model_id）"},
    #   "戻り値": ["同意の有無（bool）"]
    # }
    def is_granted(self, data_class: str, destination: str) -> bool:
        self.calls.append((data_class, destination))
        return (
            data_class == REASONER_REMOTE_DATA_CLASS
            and destination in self.destinations
        )


# {
#   "責務": "テスト用の能力宣言を作る（必要なtask・入力・出力だけを持つ）",
#   "処理": ["必要なtask・入力を集合にする", "出力は既定でTASK_OUTPUTから求める", "上限と期限を固定値で埋める"],
#   "引数": {"provider_id": "Modelの識別", "tasks": "task kindの集合", "inputs": "入力の集合", "p95": "応答時間のp95（ms）", "outputs": "出力の集合（省略時は導出）"},
#   "戻り値": ["InferenceCapabilityV2"]
# }
def _capability(
    provider_id: str,
    tasks: frozenset[TaskKind],
    inputs: frozenset[InputKind],
    p95: int = 100,
    outputs: frozenset[OutputKind] | None = None,
    location: CapabilityLocation = CapabilityLocation.LOCAL,
) -> InferenceCapabilityV2:
    from ai_game_player.inference_task_v2 import TASK_OUTPUT

    if outputs is None:
        outputs = frozenset(TASK_OUTPUT[t] for t in tasks)
    return InferenceCapabilityV2(
        provider_id=provider_id,
        task_kinds=tasks,
        output_kinds=outputs,
        input_kinds=inputs,
        media_types=frozenset(),
        mask_formats=frozenset(),
        coordinate_space="normalized_xyxy",
        max_inputs=4,
        max_candidates=16,
        max_results=16,
        max_text_chars=1000,
        max_vector_dim=128,
        max_deadline_ms=10_000,
        p95_latency_ms=p95,
        requires_gpu=False,
        location=location,
        privacy_classes=frozenset({PrivacyClass.PUBLIC}),
        supports_batch=False,
        supports_stream=False,
    )


# 各Roleを満たす能力の既定。Roleごとに必要なtask・入力を1件ずつ持つ。
ROLE_NEEDS: dict[ReasonerRole, tuple[TaskKind, InputKind]] = {
    ReasonerRole.SEMANTIC_ENCODER: (TaskKind.TEXT_EMBED, InputKind.INLINE_TEXT),
    ReasonerRole.REALTIME_DECISION: (
        TaskKind.CANDIDATE_DECISION,
        InputKind.CANDIDATE_SET,
    ),
    ReasonerRole.SMALL: (TaskKind.TEXT_CLASSIFY, InputKind.INLINE_TEXT),
    ReasonerRole.GENERAL: (TaskKind.TEXT_REASON, InputKind.INLINE_TEXT),
    ReasonerRole.HEAVY: (TaskKind.STRUCTURED_REASONING, InputKind.INLINE_TEXT),
    ReasonerRole.VISION: (TaskKind.VISUAL_QUESTION_ANSWER, InputKind.RESOURCE_REF),
    ReasonerRole.STRATEGIC_BACKGROUND: (TaskKind.PLAN, InputKind.INLINE_TEXT),
}


# {
#   "責務": "試験用の登録を作る。Roleごとに必要な能力を持つLocal Modelを、Roleと同じ数だけ用意する",
#   "処理": ["Roleごとに必要なtask・入力を持つModelを作る", "Modelの識別はroleの値を使う"],
#   "引数": {"verification": "検証状態", "billing": "課金状態"},
#   "戻り値": ["model_id→ModelRegistrationの辞書"]
# }
def _registry(
    verification: ModelVerification = ModelVerification.VERIFIED,
    billing: ModelBilling = ModelBilling.FREE,
    remote_roles: frozenset[ReasonerRole] = frozenset(),
) -> dict[str, ModelRegistration]:
    registry: dict[str, ModelRegistration] = {}
    for role, (task, inp) in ROLE_NEEDS.items():
        model_id = f"model_{role.value}"
        location = (
            CapabilityLocation.REMOTE
            if role in remote_roles
            else CapabilityLocation.LOCAL
        )
        registry[model_id] = ModelRegistration(
            model_id=model_id,
            capability=_capability(
                model_id, frozenset({task}), frozenset({inp}), location=location
            ),
            verification=verification,
            billing=billing,
        )
    return registry


# {
#   "責務": "全Roleが有効なProfileの辞書を作る。各Roleのprimaryは同名のModelにする",
#   "処理": ["Roleごとに配置を1件ずつ作る", "辞書の形で返す"],
#   "引数": {"overrides": "Role名→配置の差し替え（辞書）"},
#   "戻り値": ["Profileの辞書（JSON化できる形）"]
# }
def _profile_dict(overrides: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    overrides = overrides or {}
    roles: list[dict[str, Any]] = []
    for role in ReasonerRole:
        entry: dict[str, Any] = {
            "role": role.value,
            "enabled": True,
            "primary": f"model_{role.value}",
            "fallbacks": [],
            "deadline_ms": DEADLINE,
            "max_calls": CALLS,
        }
        entry.update(overrides.get(role.value, {}))
        roles.append(entry)
    return {
        "schema": SCHEMA_REASONER_PROFILE,
        "schema_version": 1,
        "profile_id": "stack_main",
        "profile_version": 3,
        "roles": roles,
    }


# {
#   "責務": "試験用の有効なReasonerProfileを作る",
#   "処理": ["辞書から型を作る（検証は含まない）"],
#   "引数": {"overrides": "Role名→配置の差し替え"},
#   "戻り値": ["ReasonerProfile"]
# }
def _profile(overrides: dict[str, dict[str, Any]] | None = None) -> ReasonerProfile:
    return ReasonerProfile.from_dict(_profile_dict(overrides))


class ReasonerProfileShapeTests(unittest.TestCase):
    # {
    #   "責務": "Profileの型と辞書の形（版・往復・項目）を確かめる",
    #   "処理": ["正常な辞書を読む", "to_dictで辞書に戻す", "JSONの往復を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_round_trip_is_json_safe_and_stable(self) -> None:
        profile = _profile()
        data = profile.to_dict()
        text = json.dumps(data, allow_nan=False)
        self.assertEqual(ReasonerProfile.from_dict(json.loads(text)), profile)
        self.assertEqual(data["schema"], SCHEMA_REASONER_PROFILE)
        self.assertEqual(len(data["roles"]), len(ReasonerRole))

    # {
    #   "責務": "未知の版・未知の項目・秘密らしい項目名を拒否する",
    #   "処理": ["版違いを読む", "未知の項目を読む", "秘密らしい名前の項目を読む"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_version_and_fields_are_rejected(self) -> None:
        bad_version = _profile_dict()
        bad_version["schema_version"] = 2
        with self.assertRaises(DecisionContractError) as ctx:
            ReasonerProfile.from_dict(bad_version)
        self.assertEqual(ctx.exception.code, CODE_UNSUPPORTED_VERSION)

        unknown = _profile_dict()
        unknown["extra"] = 1
        with self.assertRaises(DecisionContractError) as ctx:
            ReasonerProfile.from_dict(unknown)
        self.assertEqual(ctx.exception.code, CODE_UNKNOWN_FIELD)

        secret = _profile_dict()
        secret["api_key"] = "x"
        with self.assertRaises(DecisionContractError) as ctx:
            ReasonerProfile.from_dict(secret)
        self.assertEqual(ctx.exception.code, CODE_SECRET_FIELD_REJECTED)

    # {
    #   "責務": "Roleの重複・欠落・無効Roleの配置を型の段階で拒否する",
    #   "処理": ["同じRoleを2回入れる", "1件を取り除く", "無効Roleにprimaryを置く"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_duplicate_and_missing_roles_are_rejected(self) -> None:
        dup = _profile_dict()
        dup["roles"].append(dict(dup["roles"][0]))
        with self.assertRaises(DecisionContractError) as ctx:
            ReasonerProfile.from_dict(dup)
        self.assertEqual(ctx.exception.code, CODE_DUPLICATE_ROLE)

        missing = _profile_dict()
        missing["roles"] = missing["roles"][:-1]
        with self.assertRaises(DecisionContractError) as ctx:
            ReasonerProfile.from_dict(missing)
        self.assertEqual(ctx.exception.code, CODE_MISSING_ROLE)

        disabled_with_primary = _profile_dict({"small": {"enabled": False}})
        with self.assertRaises(DecisionContractError):
            ReasonerProfile.from_dict(disabled_with_primary)

    # {
    #   "責務": "無効のRoleは配置なしで書けることを確かめる",
    #   "処理": ["enabled=falseのprimary無し・fallback無しを読む"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_disabled_role_without_models_is_accepted(self) -> None:
        profile = _profile(
            {"heavy": {"enabled": False, "primary": None, "fallbacks": []}}
        )
        self.assertFalse(
            next(r for r in profile.roles if r.role is ReasonerRole.HEAVY).enabled
        )


class ReasonerProfileValidationTests(unittest.TestCase):
    # {
    #   "責務": "正常なProfileが検証を通り、Routing Snapshotに同じ配置が現れることを確かめる",
    #   "処理": ["全Roleが有効なProfileを検証する", "Snapshotの版・Role数・primaryを確かめる", "Snapshotが不変であることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_valid_profile_builds_immutable_snapshot(self) -> None:
        snapshot = validate_reasoner_profile(_profile(), _registry())
        self.assertIsInstance(snapshot, ReasonerRoutingSnapshot)
        self.assertEqual(snapshot.profile_id, "stack_main")
        self.assertEqual(snapshot.profile_version, 3)
        self.assertEqual(len(snapshot.routes), len(ReasonerRole))
        route = next(r for r in snapshot.routes if r.role is ReasonerRole.SMALL)
        self.assertEqual(route.primary, "model_small")
        self.assertEqual(route.fallbacks, ())
        self.assertEqual(route.deadline_ms, DEADLINE)
        with self.assertRaises(AttributeError):
            route.primary = "other"  # type: ignore[misc]

    # {
    #   "責務": "未登録のModelを拒否する（primaryとfallbackの両方）",
    #   "処理": ["primaryが無い登録で検証する", "fallbackが無い登録で検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unregistered_model_is_rejected(self) -> None:
        profile = _profile({"small": {"primary": "not_registered"}})
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(profile, _registry())
        self.assertEqual(ctx.exception.code, CODE_UNREGISTERED_MODEL)

        profile = _profile({"small": {"fallbacks": ["not_registered"]}})
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(profile, _registry())
        self.assertEqual(ctx.exception.code, CODE_UNREGISTERED_MODEL)

    # {
    #   "責務": "fallbackがprimaryと同じ、または重複する時を拒否する",
    #   "処理": ["fallbackにprimaryを入れる", "同じfallbackを2件入れる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fallback_conflict_is_rejected(self) -> None:
        registry = _registry()
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(
                _profile({"small": {"fallbacks": ["model_small"]}}), registry
            )
        self.assertEqual(ctx.exception.code, CODE_FALLBACK_CONFLICT)

        registry["model_general_2"] = registry["model_general"]
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(
                _profile({"small": {"fallbacks": ["model_general", "model_general"]}}),
                registry,
            )
        self.assertEqual(ctx.exception.code, CODE_FALLBACK_CONFLICT)

    # {
    #   "責務": "Roleが必要とする能力（task・入力・出力）が無いModelを拒否する",
    #   "処理": ["taskが違うModelをsmallへ置く", "入力が違うModelをvisionへ置く"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_missing_capability_is_rejected(self) -> None:
        registry = _registry()
        registry["model_wrong_task"] = ModelRegistration(
            model_id="model_wrong_task",
            capability=_capability(
                "model_wrong_task",
                frozenset({TaskKind.TEXT_REASON}),
                frozenset({InputKind.INLINE_TEXT}),
            ),
            verification=ModelVerification.VERIFIED,
            billing=ModelBilling.FREE,
        )
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(
                _profile({"small": {"primary": "model_wrong_task"}}), registry
            )
        self.assertEqual(ctx.exception.code, CODE_CAPABILITY_MISSING)

        registry["model_text_only"] = ModelRegistration(
            model_id="model_text_only",
            capability=_capability(
                "model_text_only",
                frozenset({TaskKind.VISUAL_QUESTION_ANSWER}),
                frozenset({InputKind.INLINE_TEXT}),
            ),
            verification=ModelVerification.VERIFIED,
            billing=ModelBilling.FREE,
        )
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(
                _profile({"vision": {"primary": "model_text_only"}}), registry
            )
        self.assertEqual(ctx.exception.code, CODE_CAPABILITY_MISSING)

    # {
    #   "責務": "締め切りがModelのp95より短い時を拒否する",
    #   "処理": ["p95が締め切りより長いModelをgeneralへ置く"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_deadline_shorter_than_p95_is_rejected(self) -> None:
        registry = _registry()
        registry["model_slow"] = ModelRegistration(
            model_id="model_slow",
            capability=_capability(
                "model_slow",
                frozenset({TaskKind.TEXT_REASON}),
                frozenset({InputKind.INLINE_TEXT}),
                p95=DEADLINE + 1,
            ),
            verification=ModelVerification.VERIFIED,
            billing=ModelBilling.FREE,
        )
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(
                _profile({"general": {"primary": "model_slow"}}), registry
            )
        self.assertEqual(ctx.exception.code, CODE_DEADLINE_TOO_SHORT)

    # {
    #   "責務": "Remoteの規則（最上位だけ・検証済み・無料・同意あり）を確かめる",
    #   "処理": ["fallbackのRemoteを拒否する", "未検証・課金あり・課金不明を拒否する", "同意なしを拒否する", "同意ありでは通ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_remote_rules_are_fail_closed(self) -> None:
        remote = frozenset({ReasonerRole.HEAVY})
        profile = _profile({"heavy": {"primary": "model_heavy"}})

        registry = _registry(remote_roles=remote)
        # smallのfallbackに、smallの能力を持つRemote Modelを置く（能力の検査の後にRemote規則が効くようにする）
        registry["model_small_remote"] = ModelRegistration(
            model_id="model_small_remote",
            capability=_capability(
                "model_small_remote",
                frozenset({TaskKind.TEXT_CLASSIFY}),
                frozenset({InputKind.INLINE_TEXT}),
                location=CapabilityLocation.REMOTE,
            ),
            verification=ModelVerification.VERIFIED,
            billing=ModelBilling.FREE,
        )
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(
                _profile({"small": {"fallbacks": ["model_small_remote"]}}),
                registry,
                FakeConsent(frozenset({"model_small_remote"})),
            )
        self.assertEqual(ctx.exception.code, CODE_REMOTE_IN_FALLBACK)

        for verification, billing, code in (
            (ModelVerification.UNVERIFIED, ModelBilling.FREE, CODE_REMOTE_UNVERIFIED),
            (ModelVerification.VERIFIED, ModelBilling.BILLED, CODE_REMOTE_BILLED),
            (ModelVerification.VERIFIED, ModelBilling.UNKNOWN, CODE_REMOTE_BILLED),
        ):
            registry = _registry(
                verification=ModelVerification.VERIFIED,
                billing=ModelBilling.FREE,
                remote_roles=remote,
            )
            registry["model_heavy"] = ModelRegistration(
                model_id="model_heavy",
                capability=registry["model_heavy"].capability,
                verification=verification,
                billing=billing,
            )
            with self.assertRaises(DecisionContractError) as ctx:
                validate_reasoner_profile(
                    profile, registry, FakeConsent(frozenset({"model_heavy"}))
                )
            self.assertEqual(ctx.exception.code, code)

        registry = _registry(remote_roles=remote)
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(profile, registry, None)
        self.assertEqual(ctx.exception.code, CODE_REMOTE_CONSENT_REQUIRED)

        consent = FakeConsent(frozenset())
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(profile, registry, consent)
        self.assertEqual(ctx.exception.code, CODE_REMOTE_CONSENT_REQUIRED)
        self.assertEqual(consent.calls, [(REASONER_REMOTE_DATA_CLASS, "model_heavy")])

        snapshot = validate_reasoner_profile(
            profile, registry, FakeConsent(frozenset({"model_heavy"}))
        )
        route = next(r for r in snapshot.routes if r.role is ReasonerRole.HEAVY)
        self.assertEqual(route.primary, "model_heavy")

    # {
    #   "責務": "Localの課金不明は対象外として通ることを確かめる（Remoteだけに課金の規則を置く）",
    #   "処理": ["billing=unknownのLocal Modelを検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_local_unknown_billing_is_not_rejected(self) -> None:
        snapshot = validate_reasoner_profile(
            _profile(), _registry(billing=ModelBilling.UNKNOWN)
        )
        self.assertEqual(len(snapshot.routes), len(ReasonerRole))

    # {
    #   "責務": "秘密らしいmodel_idを拒否する（登録の値に認証情報を持ち込まない）",
    #   "処理": ["token を含むmodel_idを登録して検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_secret_looking_model_id_is_rejected(self) -> None:
        with self.assertRaises(DecisionContractError) as ctx:
            validate_reasoner_profile(
                _profile({"small": {"primary": "model_api_token"}}),
                {**_registry(), "model_api_token": _registry()["model_small"]},
            )
        self.assertEqual(ctx.exception.code, CODE_SECRET_VALUE_REJECTED)


class ModelRegistrationTests(unittest.TestCase):
    # {
    #   "責務": "登録のmodel_idと宣言のprovider_idの不一致、未知の課金状態を拒否する",
    #   "処理": ["provider_idが違う登録を作る", "課金の値に未知の文字列を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mismatch_and_unknown_enum_are_rejected(self) -> None:
        cap = _capability(
            "model_a", frozenset({TaskKind.PLAN}), frozenset({InputKind.INLINE_TEXT})
        )
        with self.assertRaises(DecisionContractError):
            ModelRegistration(
                model_id="model_b",
                capability=cap,
                verification=ModelVerification.VERIFIED,
                billing=ModelBilling.FREE,
            )
        with self.assertRaises(DecisionContractError) as ctx:
            ModelRegistration(
                model_id="model_a",
                capability=cap,
                verification=ModelVerification.VERIFIED,
                billing="cheap",  # type: ignore[arg-type]
            )
        self.assertEqual(ctx.exception.code, "invalid_value")


if __name__ == "__main__":
    unittest.main()
