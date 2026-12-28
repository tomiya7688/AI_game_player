"""Reasoner Tier契約と配置判定の試験（Issue #559）。

設計: doc/design/issue-559-reasoner-tier.md
試験は注入した候補と固定の入力だけを使う。ネットワーク・GPU・時計・ファイルには触れない。
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_DEADLINE_MS,
    DecisionContractError,
)
from ai_game_player.inference_capability_v2 import (
    CODE_LIMIT_EXCEEDED,
    CapabilityLocation,
    InferenceCapabilityV2,
)
from ai_game_player.inference_task_v2 import (
    TASK_OUTPUT,
    PrivacyClass,
    TaskKind,
)
from ai_game_player.reasoner_profile import (
    CODE_CAPABILITY_MISSING,
    CODE_UNKNOWN_FIELD,
    CODE_UNSUPPORTED_VERSION,
    ROLE_REQUIREMENTS,
    ModelBilling,
    ModelRegistration,
    ModelVerification,
    ReasonerRole,
)
from ai_game_player.reasoner_tier import (
    CODE_ABOVE_TIERS,
    CODE_CAPABILITY_INSUFFICIENT,
    CODE_CAPABILITY_UNKNOWN,
    CODE_COST_UNKNOWN,
    CODE_DEADLINE_TOO_SHORT,
    CODE_DIFFICULTY_ABOVE_TIERS,
    CODE_DISABLED,
    CODE_DUPLICATE_MODEL,
    CODE_GPU_NOT_ALLOWED,
    CODE_INVALID_VALUE,
    CODE_NO_CANDIDATES,
    CODE_NO_ELIGIBLE,
    CODE_RAM_EXCEEDED,
    CODE_REMOTE_BILLED,
    CODE_REMOTE_DISABLED,
    CODE_REMOTE_UNVERIFIED,
    CODE_VRAM_EXCEEDED,
    TIER_PROFILE_V1,
    EscalationSignal,
    ModelCandidate,
    MIN_P95_SAMPLES,
    ModelCostObservation,
    PlacementStatus,
    ReasonerSignal,
    ReasonerTier,
    RiskLevel,
    TaskDifficulty,
    TierProfile,
    TierSpec,
    classify_candidate,
    group_by_tier,
    parse_tier_profile,
    place_task,
)

# 試験で使う既定の締め切り（ms）。既定の候補のp95より長い値にする。
DEADLINE = 2000
# 試験で使う既定の予算（MB）。既定の候補の使用量より大きい値にする。
BUDGET = 4096


# {
#   "責務": "テスト用の能力宣言を作る（Roleの必要な task・入力・出力を既定で持つ）",
#   "処理": ["Roleの必要なtask・入力を集合にする", "出力はTASK_OUTPUTから求める", "GPUの要否と上限を固定値で埋める"],
#   "引数": {"provider_id": "Modelの識別", "tasks": "task kindの集合（省略時はRoleの既定）", "requires_gpu": "GPUの要否", "location": "LOCALかREMOTE", "role": "能力の対象Role"},
#   "戻り値": ["InferenceCapabilityV2"]
# }
def _capability(
    provider_id: str,
    role: ReasonerRole,
    tasks: frozenset[TaskKind] | None = None,
    requires_gpu: bool = False,
    location: CapabilityLocation = CapabilityLocation.LOCAL,
) -> InferenceCapabilityV2:
    task, input_kind = ROLE_REQUIREMENTS[role]
    task_set = frozenset({task}) if tasks is None else tasks
    return InferenceCapabilityV2(
        provider_id=provider_id,
        task_kinds=task_set,
        output_kinds=frozenset(TASK_OUTPUT[t] for t in task_set),
        input_kinds=frozenset({input_kind}),
        media_types=frozenset(),
        mask_formats=frozenset(),
        coordinate_space="normalized_xyxy",
        max_inputs=4,
        max_candidates=16,
        max_results=16,
        max_text_chars=1000,
        max_vector_dim=128,
        max_deadline_ms=MAX_DEADLINE_MS,
        p95_latency_ms=100,
        requires_gpu=requires_gpu,
        location=location,
        privacy_classes=frozenset({PrivacyClass.PUBLIC}),
        supports_batch=False,
        supports_stream=False,
    )


# {
#   "責務": "テスト用の候補（登録・コスト・能力レベル・有効フラグ）を作る",
#   "処理": ["能力宣言と登録を作る", "コストを測定済みの値で作る", "既定は検証済みで無料のLocal候補にする"],
#   "引数": {"model_id": "識別", "p95": "p95（ms）", "ram": "RAM（MB）", "vram": "VRAM（MB）", "level": "能力レベル（Noneは不明）", "samples": "標本数", "cost": "Falseでコストを未測定にする", "role": "対象Role", "tasks": "task kindの集合", "requires_gpu": "GPUの要否", "enabled": "有効フラグ", "location": "LOCALかREMOTE", "verification": "検証状態", "billing": "課金状態"},
#   "戻り値": ["ModelCandidate"]
# }
def _cand(
    model_id: str,
    *,
    p95: int = 100,
    ram: int = 256,
    vram: int = 0,
    level: int | None = 1,
    samples: int = 10,
    cost: bool = True,
    role: ReasonerRole = ReasonerRole.GENERAL,
    tasks: frozenset[TaskKind] | None = None,
    requires_gpu: bool = False,
    enabled: bool = True,
    location: CapabilityLocation = CapabilityLocation.LOCAL,
    verification: ModelVerification = ModelVerification.VERIFIED,
    billing: ModelBilling = ModelBilling.FREE,
) -> ModelCandidate:
    registration = ModelRegistration(
        model_id=model_id,
        capability=_capability(
            model_id, role, tasks=tasks, requires_gpu=requires_gpu, location=location
        ),
        verification=verification,
        billing=billing,
    )
    observation = (
        ModelCostObservation(
            p50_ms=min(50, p95), p95_ms=p95, ram_mb=ram, vram_mb=vram, samples=samples
        )
        if cost
        else None
    )
    return ModelCandidate(
        registration=registration,
        cost=observation,
        capability_level=level,
        enabled=enabled,
    )


# {
#   "責務": "テスト用の要求を作る（既定はGeneralで、締め切りと予算に余裕がある）",
#   "処理": ["既定値で要求を作る", "指定された項目だけ上書きする"],
#   "引数": {"difficulty": "難しさ", "risk": "リスク", "ambiguity": "あいまい度", "deadline": "締め切り（ms）", "vram": "VRAM予算（MB）", "remote": "Remote許可", "role": "Role"},
#   "戻り値": ["TaskDifficulty"]
# }
def _task(
    *,
    difficulty: int = 1,
    risk: RiskLevel = RiskLevel.LOW,
    ambiguity: int = 0,
    deadline: int = DEADLINE,
    vram: int = BUDGET,
    remote: bool = False,
    role: ReasonerRole = ReasonerRole.GENERAL,
) -> TaskDifficulty:
    return TaskDifficulty(
        role=role,
        difficulty=difficulty,
        importance=0,
        ambiguity=ambiguity,
        risk=risk,
        deadline_ms=deadline,
        ram_budget_mb=BUDGET,
        vram_budget_mb=vram,
        remote_enabled=remote,
    )


# {
#   "責務": "Tier Profileの形・版・検査（未知の版・項目・範囲外・順序・単調性）を確かめる試験",
#   "フィールド": {"試験": "unittestが実行するテストメソッドの集合（状態は持たない）"},
#   "処理": ["既定のProfileの検証と、不正な辞書の拒否を個別のメソッドで確かめる"],
#   "引数": [],
#   "戻り値": []
# }
class TierProfileTest(unittest.TestCase):
    # {
    #   "責務": "既定のTierProfileの形と、Tierごとの上限の単調性を確かめる",
    #   "処理": ["5つのTierが順に並ぶことを確かめる", "上限が単調に増えることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_default_profile_has_five_monotone_tiers(self) -> None:
        tiers = TIER_PROFILE_V1.tiers
        self.assertEqual([t.tier for t in tiers], list(ReasonerTier))
        for lower, upper in zip(tiers, tiers[1:]):
            self.assertLessEqual(lower.max_difficulty, upper.max_difficulty)
            self.assertLessEqual(lower.max_p95_ms, upper.max_p95_ms)
            self.assertLessEqual(lower.max_ram_mb, upper.max_ram_mb)
            self.assertLessEqual(lower.max_vram_mb, upper.max_vram_mb)

    # {
    #   "責務": "Profileの辞書を作る（既定の版の形）",
    #   "処理": ["5つのTierを辞書にする"],
    #   "引数": {"tiers": "Tierの辞書の列（省略時は既定）"},
    #   "戻り値": ["辞書"]
    # }
    def _data(self, tiers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        if tiers is None:
            tiers = [
                {
                    "tier": spec.tier.value,
                    "max_difficulty": spec.max_difficulty,
                    "max_p95_ms": spec.max_p95_ms,
                    "max_ram_mb": spec.max_ram_mb,
                    "max_vram_mb": spec.max_vram_mb,
                }
                for spec in TIER_PROFILE_V1.tiers
            ]
        return {
            "schema": "reasoner_tier_profile/v1",
            "schema_version": 1,
            "profile_version": 1,
            "tiers": tiers,
        }

    def test_parse_accepts_default_profile_data(self) -> None:
        parsed = parse_tier_profile(self._data())
        self.assertEqual(parsed, TIER_PROFILE_V1)

    def test_parse_rejects_unknown_version(self) -> None:
        data = self._data()
        data["schema"] = "reasoner_tier_profile/v2"
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(data)
        self.assertEqual(ctx.exception.code, CODE_UNSUPPORTED_VERSION)

    def test_parse_rejects_unknown_field(self) -> None:
        data = self._data()
        data["model_size"] = "7b"
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(data)
        self.assertEqual(ctx.exception.code, CODE_UNKNOWN_FIELD)

    def test_parse_rejects_out_of_range_profile_version(self) -> None:
        data = self._data()
        data["profile_version"] = 0
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(data)
        self.assertEqual(ctx.exception.code, CODE_LIMIT_EXCEEDED)

    def test_parse_rejects_bool_as_integer(self) -> None:
        data = self._data()
        data["profile_version"] = True
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(data)
        self.assertEqual(ctx.exception.code, CODE_INVALID_VALUE)

    def test_parse_rejects_wrong_tier_count_and_order(self) -> None:
        tiers = self._data()["tiers"]
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(self._data(tiers[:4]))
        self.assertEqual(ctx.exception.code, CODE_INVALID_VALUE)
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(self._data([tiers[1], tiers[0], *tiers[2:]]))
        self.assertEqual(ctx.exception.code, CODE_INVALID_VALUE)

    def test_parse_rejects_non_monotone_ceiling(self) -> None:
        tiers = self._data()["tiers"]
        tiers[2] = dict(tiers[2], max_p95_ms=50)
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(self._data(tiers))
        self.assertEqual(ctx.exception.code, CODE_INVALID_VALUE)

    def test_tier_spec_rejects_negative_ceiling(self) -> None:
        with self.assertRaises(DecisionContractError) as ctx:
            TierSpec(
                tier=ReasonerTier.TIER0,
                max_difficulty=0,
                max_p95_ms=-1,
                max_ram_mb=64,
                max_vram_mb=0,
            )
        self.assertEqual(ctx.exception.code, CODE_LIMIT_EXCEEDED)


# {
#   "責務": "Tierの所属がコストと能力で決まり、Modelのサイズに依らないことを確かめる試験",
#   "フィールド": {"試験": "unittestが実行するテストメソッドの集合（状態は持たない）"},
#   "処理": ["同じコスト・能力ならidに依らず同じTierになること、不明とコスト超過の拒否を確かめる"],
#   "引数": [],
#   "戻り値": []
# }
class ClassifyTest(unittest.TestCase):
    # {
    #   "責務": "Tierの所属がコストと能力で決まり、サイズに依らないことを確かめる",
    #   "処理": ["同じコスト・能力の候補はidが違っても同じTierになることを確かめる", "p95を変えるとTierが変わることを確かめる", "不明・上限超えの理由を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_same_cost_and_level_give_same_tier_regardless_of_id(self) -> None:
        a, _ = classify_candidate(_cand("alpha-model"), TIER_PROFILE_V1)
        b, _ = classify_candidate(_cand("beta-model"), TIER_PROFILE_V1)
        self.assertEqual(a, b)
        self.assertEqual(a, ReasonerTier.TIER1)

    def test_changing_only_p95_changes_tier(self) -> None:
        tier, _ = classify_candidate(_cand("slow-model", p95=3000), TIER_PROFILE_V1)
        self.assertEqual(tier, ReasonerTier.TIER3)

    def test_level_raises_tier_when_it_is_higher_than_cost(self) -> None:
        tier, _ = classify_candidate(_cand("smart-model", level=3), TIER_PROFILE_V1)
        self.assertEqual(tier, ReasonerTier.TIER3)

    def test_unknown_cost_and_zero_samples_are_rejected(self) -> None:
        self.assertEqual(
            classify_candidate(_cand("no-cost", cost=False), TIER_PROFILE_V1),
            (None, CODE_COST_UNKNOWN),
        )
        self.assertEqual(
            classify_candidate(_cand("no-samples", samples=0), TIER_PROFILE_V1),
            (None, CODE_COST_UNKNOWN),
        )

    def test_unknown_level_is_rejected(self) -> None:
        self.assertEqual(
            classify_candidate(_cand("no-level", level=None), TIER_PROFILE_V1),
            (None, CODE_CAPABILITY_UNKNOWN),
        )

    def test_cost_above_every_tier_is_rejected(self) -> None:
        self.assertEqual(
            classify_candidate(_cand("huge", p95=70000), TIER_PROFILE_V1),
            (None, CODE_ABOVE_TIERS),
        )

    def test_two_methods_can_share_one_tier(self) -> None:
        groups, unclassified = group_by_tier(
            [
                _cand("tier1-b", p95=80),
                _cand("tier1-a", p95=50),
                _cand("tier3-x", p95=3000),
            ],
            TIER_PROFILE_V1,
        )
        self.assertEqual(groups[ReasonerTier.TIER1], ("tier1-a", "tier1-b"))
        self.assertEqual(groups[ReasonerTier.TIER3], ("tier3-x",))
        self.assertEqual(unclassified, ())


# {
#   "責務": "配置判定の正常系・不合格の理由コード・不正入力の拒否を確かめる試験",
#   "フィールド": {"試験": "unittestが実行するテストメソッドの集合（状態は持たない）"},
#   "処理": ["最も安い候補の選択、各不合格の理由、候補順序に依らない結果を確かめる"],
#   "引数": [],
#   "戻り値": []
# }
class PlacementTest(unittest.TestCase):
    # {
    #   "責務": "配置判定の正常系と、理由コードつきの不合格を確かめる",
    #   "処理": ["最も安い候補が選ばれることを確かめる", "各不合格の理由コードを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_cheapest_eligible_candidate_is_placed(self) -> None:
        result = place_task(
            _task(difficulty=1),
            [_cand("cheap", p95=100, level=1), _cand("strong", p95=50, level=2)],
        )
        self.assertEqual(result.status, PlacementStatus.PLACED)
        self.assertEqual(result.model_id, "cheap")
        self.assertEqual(result.tier, ReasonerTier.TIER1)
        self.assertEqual(result.required_tier, ReasonerTier.TIER1)
        self.assertGreaterEqual(result.tier, result.required_tier)

    def test_risk_and_ambiguity_raise_effective_difficulty(self) -> None:
        risky = place_task(
            _task(difficulty=1, risk=RiskLevel.HIGH),
            [_cand("level-one", level=1)],
        )
        self.assertEqual(risky.status, PlacementStatus.NOT_PLACED)
        self.assertEqual(risky.effective_difficulty, 2)
        self.assertEqual(risky.rejections[0].code, CODE_CAPABILITY_INSUFFICIENT)
        ambiguous = place_task(
            _task(difficulty=1, ambiguity=3),
            [_cand("level-two", level=2)],
        )
        self.assertEqual(ambiguous.status, PlacementStatus.PLACED)
        self.assertEqual(ambiguous.effective_difficulty, 2)
        self.assertEqual(ambiguous.tier, ReasonerTier.TIER2)

    def test_result_does_not_depend_on_candidate_order(self) -> None:
        candidates = [
            _cand("m-one", p95=80),
            _cand("m-two", p95=60),
            _cand("m-three", p95=300, level=2),
        ]
        forward = place_task(_task(), candidates)
        backward = place_task(_task(), list(reversed(candidates)))
        self.assertEqual(forward, backward)

    def test_disabled_candidate_is_never_selected(self) -> None:
        result = place_task(_task(), [_cand("stopped", enabled=False)])
        self.assertEqual(result.status, PlacementStatus.NOT_PLACED)
        self.assertEqual(result.reason_code, CODE_NO_ELIGIBLE)
        self.assertEqual(result.rejections[0].code, CODE_DISABLED)

    def test_remote_is_rejected_when_not_enabled(self) -> None:
        remote = _cand("remote-one", location=CapabilityLocation.REMOTE)
        result = place_task(_task(remote=False), [remote])
        self.assertEqual(result.rejections[0].code, CODE_REMOTE_DISABLED)

    def test_remote_unverified_or_billed_is_rejected(self) -> None:
        unverified = _cand(
            "remote-a",
            location=CapabilityLocation.REMOTE,
            verification=ModelVerification.UNVERIFIED,
        )
        billed = _cand(
            "remote-b",
            location=CapabilityLocation.REMOTE,
            billing=ModelBilling.UNKNOWN,
        )
        result = place_task(_task(remote=True), [unverified, billed])
        codes = {r.model_id: r.code for r in result.rejections}
        self.assertEqual(codes["remote-a"], CODE_REMOTE_UNVERIFIED)
        self.assertEqual(codes["remote-b"], CODE_REMOTE_BILLED)
        self.assertEqual(result.status, PlacementStatus.NOT_PLACED)

    def test_missing_role_capability_is_rejected(self) -> None:
        result = place_task(
            _task(),
            [_cand("classifier-only", tasks=frozenset({TaskKind.TEXT_CLASSIFY}))],
        )
        self.assertEqual(result.rejections[0].code, CODE_CAPABILITY_MISSING)

    def test_insufficient_or_unknown_capability_is_not_placed(self) -> None:
        low = place_task(_task(difficulty=2), [_cand("low", level=1)])
        self.assertEqual(low.rejections[0].code, CODE_CAPABILITY_INSUFFICIENT)
        unknown = place_task(_task(), [_cand("unknown", level=None)])
        self.assertEqual(unknown.rejections[0].code, CODE_CAPABILITY_UNKNOWN)

    def test_unknown_cost_is_not_placed(self) -> None:
        result = place_task(_task(), [_cand("no-cost", cost=False)])
        self.assertEqual(result.rejections[0].code, CODE_COST_UNKNOWN)
        self.assertEqual(result.status, PlacementStatus.NOT_PLACED)

    def test_deadline_shorter_than_p95_times_out_without_placement(self) -> None:
        result = place_task(_task(deadline=500), [_cand("slow", p95=3000)])
        self.assertEqual(result.rejections[0].code, CODE_DEADLINE_TOO_SHORT)
        self.assertEqual(result.status, PlacementStatus.NOT_PLACED)

    def test_gpu_model_is_rejected_when_no_vram_budget(self) -> None:
        result = place_task(
            _task(vram=0),
            [_cand("gpu-model", requires_gpu=True, vram=2048)],
        )
        self.assertEqual(result.rejections[0].code, CODE_GPU_NOT_ALLOWED)

    def test_ram_and_vram_budget_are_checked(self) -> None:
        ram = place_task(_task(), [_cand("big-ram", ram=9000)])
        self.assertEqual(ram.rejections[0].code, CODE_RAM_EXCEEDED)
        vram = place_task(_task(vram=2048), [_cand("big-vram", vram=4096)])
        self.assertEqual(vram.rejections[0].code, CODE_VRAM_EXCEEDED)

    def test_no_candidates_is_reported(self) -> None:
        result = place_task(_task(), [])
        self.assertEqual(result.status, PlacementStatus.NOT_PLACED)
        self.assertEqual(result.reason_code, CODE_NO_CANDIDATES)

    def test_duplicate_model_id_is_rejected(self) -> None:
        with self.assertRaises(DecisionContractError) as ctx:
            place_task(_task(), [_cand("same"), _cand("same")])
        self.assertEqual(ctx.exception.code, CODE_DUPLICATE_MODEL)

    def test_out_of_range_difficulty_is_rejected(self) -> None:
        with self.assertRaises(DecisionContractError) as ctx:
            place_task(replace(_task(), difficulty=5), [_cand("m")])
        self.assertEqual(ctx.exception.code, CODE_LIMIT_EXCEEDED)


class ReviewFixTest(unittest.TestCase):
    # {
    #   "責務": "レビュー指摘への対応（上限超えの要求、少数標本、不正な型、schema_versionのbool）を確かめる試験",
    #   "フィールド": {"試験": "unittestが実行するテストメソッドの集合（状態は持たない）"},
    #   "処理": ["有効な難しさが4を超える要求は配置しないことを確かめる", "少数標本のp95は使わないことを確かめる", "不正な型は拒否することを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_difficulty_above_top_tier_is_never_placed(self) -> None:
        for task in (
            _task(difficulty=4, risk=RiskLevel.HIGH),
            _task(difficulty=4, ambiguity=3),
        ):
            result = place_task(task, [_cand("top", level=4, p95=100)])
            self.assertEqual(result.status, PlacementStatus.NOT_PLACED)
            self.assertIsNone(result.required_tier)
            self.assertEqual(result.reason_code, CODE_DIFFICULTY_ABOVE_TIERS)
            self.assertEqual(result.rejections[0].code, CODE_DIFFICULTY_ABOVE_TIERS)

    def test_bump_within_top_tier_is_placed_at_tier4(self) -> None:
        result = place_task(
            _task(difficulty=3, risk=RiskLevel.HIGH), [_cand("top", level=4)]
        )
        self.assertEqual(result.status, PlacementStatus.PLACED)
        self.assertEqual(result.tier, ReasonerTier.TIER4)
        self.assertEqual(result.effective_difficulty, 4)

    def test_small_sample_p95_is_treated_as_unknown_cost(self) -> None:
        cand = _cand("few", samples=MIN_P95_SAMPLES - 1)
        self.assertEqual(
            classify_candidate(cand, TIER_PROFILE_V1), (None, CODE_COST_UNKNOWN)
        )
        result = place_task(_task(), [cand])
        self.assertEqual(result.rejections[0].code, CODE_COST_UNKNOWN)
        enough = _cand("enough", samples=MIN_P95_SAMPLES)
        self.assertEqual(classify_candidate(enough, TIER_PROFILE_V1)[1], None)

    def test_non_candidate_and_unhashable_tier_are_invalid_value(self) -> None:
        with self.assertRaises(DecisionContractError) as ctx:
            place_task(_task(), [object()])  # type: ignore[list-item]
        self.assertEqual(ctx.exception.code, CODE_INVALID_VALUE)
        data = {
            "schema": "reasoner_tier_profile/v1",
            "schema_version": 1,
            "profile_version": 1,
            "tiers": [
                {
                    "tier": ["tier0"],
                    "max_difficulty": 0,
                    "max_p95_ms": 10,
                    "max_ram_mb": 64,
                    "max_vram_mb": 0,
                }
            ],
        }
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(data)
        self.assertEqual(ctx.exception.code, CODE_INVALID_VALUE)

    def test_bool_schema_version_is_rejected(self) -> None:
        data = {
            "schema": "reasoner_tier_profile/v1",
            "schema_version": True,
            "profile_version": 1,
            "tiers": [],
        }
        with self.assertRaises(DecisionContractError) as ctx:
            parse_tier_profile(data)
        self.assertEqual(ctx.exception.code, CODE_UNSUPPORTED_VERSION)


# {
#   "責務": "EscalationSignalの必須項目と目標Tierの関係を確かめる試験",
#   "フィールド": {"試験": "unittestが実行するテストメソッドの集合（状態は持たない）"},
#   "処理": ["ESCALATEは上のTierだけを指し、他の信号は目標Tierを持てないことを確かめる"],
#   "引数": [],
#   "戻り値": []
# }
class EscalationSignalTest(unittest.TestCase):
    # {
    #   "責務": "EscalationSignalが信号ごとの必須項目を満たすことを確かめる",
    #   "処理": ["ESCALATEは上のTierだけを指せることを確かめる", "他の信号は目標Tierを持てないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_escalate_requires_higher_target_tier(self) -> None:
        signal = EscalationSignal(
            signal=ReasonerSignal.ESCALATE,
            reason_code="capability_insufficient",
            method_id="tier1-model",
            tier=ReasonerTier.TIER1,
            profile_version=1,
            target_tier=ReasonerTier.TIER3,
        )
        self.assertEqual(signal.target_tier, ReasonerTier.TIER3)
        with self.assertRaises(DecisionContractError):
            EscalationSignal(
                signal=ReasonerSignal.ESCALATE,
                reason_code="capability_insufficient",
                method_id="tier2-model",
                tier=ReasonerTier.TIER2,
                profile_version=1,
                target_tier=ReasonerTier.TIER1,
            )
        with self.assertRaises(DecisionContractError):
            EscalationSignal(
                signal=ReasonerSignal.ESCALATE,
                reason_code="capability_insufficient",
                method_id="tier2-model",
                tier=ReasonerTier.TIER2,
                profile_version=1,
                target_tier=None,
            )

    def test_other_signals_cannot_carry_target_tier(self) -> None:
        with self.assertRaises(DecisionContractError):
            EscalationSignal(
                signal=ReasonerSignal.RESOLVE,
                reason_code="ok",
                method_id="tier1-model",
                tier=ReasonerTier.TIER1,
                profile_version=1,
                target_tier=ReasonerTier.TIER2,
            )


# {
#   "責務": "既定のTier Profileが版つきの型として保持されることを確かめる試験",
#   "フィールド": {"試験": "unittestが実行するテストメソッドの集合（状態は持たない）"},
#   "処理": ["既定の版と件数を確かめる"],
#   "引数": [],
#   "戻り値": []
# }
class TierProfileTypeTest(unittest.TestCase):
    # {
    #   "責務": "TierProfileの型が既定の値をそのまま保持することを確かめる",
    #   "処理": ["既定のProfileの版と件数を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_default_profile_is_versioned(self) -> None:
        self.assertIsInstance(TIER_PROFILE_V1, TierProfile)
        self.assertEqual(TIER_PROFILE_V1.profile_version, 1)
        self.assertEqual(len(TIER_PROFILE_V1.tiers), 5)


if __name__ == "__main__":
    unittest.main()
