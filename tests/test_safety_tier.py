"""安全機能の階層分類とPolicy契約の試験（Issue #518）。実入力と実ウィンドウは使わない。"""

from __future__ import annotations

import ast
import copy
import dataclasses
import json
import unittest
from collections.abc import Callable
from pathlib import Path

from ai_game_player import safety_tier
from ai_game_player.fail_safe_runtime import FailSafeConfig
from ai_game_player.flow_profile import FlowProfileError
from ai_game_player.flow_profile_validator import (
    REQUIRED_SAFETY,
    FlowComponent,
    FlowComponentCatalog,
)
from ai_game_player.plugin_capability_manifest import FORBIDDEN_PERMISSIONS
from ai_game_player.safety_guard import SafetyGuard, SafetyGuardConfig
from ai_game_player.safety_tier import (
    GUARDED_CONDITIONS,
    SAFETY_TIER_TABLE,
    PolicyAuthority,
    PolicyChange,
    PolicyCondition,
    PolicyOperation,
    PolicyProfile,
    SafetyTier,
    SafetyTierError,
    SafetyTierTable,
    capability_for_surface,
    check_table_upgrade,
    decode_policy_profile,
    decode_safety_tier_table,
    validate_policy_profile,
)

SOURCE = Path(safety_tier.__file__).parent
EXPERT = PolicyAuthority.EXPERT
F12 = "safety_guard.key:F12"


# {
#   "責務": "source_tree: 実装fileの構文木を返す",
#   "処理": "UTF-8で読んで解析する",
#   "引数": {"name": "file名"},
#   "戻り値": "ast.Module"
# }
def source_tree(name: str) -> ast.Module:
    return ast.parse((SOURCE / name).read_text(encoding="utf-8"))


# {
#   "責務": "call_codes: 指定した関数の呼出しに書かれたcodeの文字列を集める",
#   "処理": "第1引数か、codeまたはcheckの名前つき引数を読む。文字列定数として読めない呼出しは照合漏れとして失敗させる",
#   "引数": {"tree": "実装の構文木", "function": "関数名かmethod名"},
#   "戻り値": "文字列の集合"
# }
def call_codes(tree: ast.Module, function: str) -> set[str]:
    codes = set()
    for item in ast.walk(tree):
        if not isinstance(item, ast.Call):
            continue
        called = getattr(item.func, "attr", getattr(item.func, "id", None))
        if called != function:
            continue
        found = item.args[:1] or [
            key.value for key in item.keywords if key.arg in {"code", "check"}
        ]
        # 条件式は両方の枝を集める。
        values = [
            branch
            for code in found
            for branch in (
                (code.body, code.orelse) if isinstance(code, ast.IfExp) else (code,)
            )
        ]
        if not values:
            raise AssertionError(f"line {item.lineno} has no code")
        for value in values:
            if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                raise AssertionError(f"line {item.lineno} is not a literal code")
            codes.add(value.value)
    return codes


# {
#   "責務": "watchdog_reasons: 外部watchdogが使う停止理由を集める",
#   "処理": "run_external_watchdog内のreasonへの空でない文字列の代入を取り出す",
#   "引数": [],
#   "戻り値": "停止理由の集合"
# }
def watchdog_reasons() -> set[str]:
    function = next(
        item
        for item in ast.walk(source_tree("fail_safe_runtime.py"))
        if isinstance(item, ast.FunctionDef) and item.name == "run_external_watchdog"
    )
    return {
        item.value.value
        for item in ast.walk(function)
        if isinstance(item, ast.Assign)
        and any(getattr(target, "id", None) == "reason" for target in item.targets)
        and isinstance(item.value, ast.Constant)
        and isinstance(item.value.value, str)
        and item.value.value
    }


# {
#   "責務": "field_names: dataclassの設定項目名を返す",
#   "処理": "宣言されたfieldの名前を集める",
#   "引数": {"config": "dataclass"},
#   "戻り値": "項目名の集合"
# }
def field_names(config: type) -> set[str]:
    return {item.name for item in dataclasses.fields(config)}


# {
#   "責務": "table_document: 組み込みの表の変更できる写しを返す",
#   "処理": "to_dictの結果をdeep copyする",
#   "引数": [],
#   "戻り値": "表のdict"
# }
def table_document() -> dict:
    return copy.deepcopy(SAFETY_TIER_TABLE.to_dict())


# {
#   "責務": "entry: 表の文書から1項目を取り出す",
#   "処理": "capability_idが一致する項目を探す",
#   "引数": {"document": "表のdict", "capability_id": "項目ID"},
#   "戻り値": "項目のdict（元の文書の一部）"
# }
def entry(document: dict, capability_id: str) -> dict:
    return next(
        item
        for item in document["capabilities"]
        if item["capability_id"] == capability_id
    )


# {
#   "責務": "profile: 1件の変更を持つProfileを作る",
#   "処理": "現在のgenerationで型を組み立てる",
#   "引数": {"capability_id": "項目ID", "operation": "操作"},
#   "戻り値": "PolicyProfile"
# }
def profile(
    capability_id: str, operation: PolicyOperation = PolicyOperation.DISABLE
) -> PolicyProfile:
    return PolicyProfile(
        SAFETY_TIER_TABLE.generation,
        (PolicyChange(capability_id, operation, "test"),),
    )


# {
#   "責務": "SafetyTierTests: 分類表の正しさと拒否側の動作を確かめる",
#   "フィールド": []
# }
class SafetyTierTests(unittest.TestCase):
    # {
    #   "責務": "assert_code: 呼出しが指定codeで拒否されることを確かめる",
    #   "処理": "SafetyTierErrorを受け、codeを比べる",
    #   "引数": {"code": "期待するcode", "call": "呼出し対象", "args/kwargs": "引数"},
    #   "戻り値": []
    # }
    def assert_code(
        self, code: str, call: Callable[..., object], *args: object, **kwargs: object
    ) -> None:
        with self.assertRaises(SafetyTierError) as caught:
            call(*args, **kwargs)
        self.assertEqual(code, caught.exception.code)

    def test_table_matches_the_implemented_checks_exactly(self):
        actual = {
            "safety_guard.code": call_codes(source_tree("safety_guard.py"), "_block")
            | {"guard_exception"},
            "safety_guard.config": field_names(SafetyGuardConfig),
            "safety_guard.key": set(SafetyGuard.DENIED_KEY_LABELS),
            "fail_safe.code": call_codes(source_tree("fail_safe_runtime.py"), "_block"),
            "fail_safe.config": field_names(FailSafeConfig),
            "fail_safe.watchdog": watchdog_reasons(),
            "decision_verifier.check": call_codes(
                source_tree("decision_verifier.py"), "add_evidence"
            ),
            "action_safety.check": call_codes(source_tree("action_safety.py"), "add"),
            "plugin.permission": set(FORBIDDEN_PERMISSIONS),
            "flow.component": set(REQUIRED_SAFETY.values()),
        }
        classified: dict[str, set[str]] = {}
        modules = set()
        for item in SAFETY_TIER_TABLE.capabilities:
            for surface in item.surfaces:
                source, name = surface.split(":")
                if source == "module":
                    modules.add(name)
                else:
                    classified.setdefault(source, set()).add(name)
        self.assertEqual(actual, classified)
        for name in modules:
            module, symbol = name.split(".")
            names = {getattr(x, "name", None) for x in source_tree(f"{module}.py").body}
            self.assertIn(symbol, names)

    def test_code_collection_reads_keywords_and_rejects_unreadable_calls(self):
        tree = ast.parse("f('a'); f(code='b'); x.f(check='c' if y else 'd', z=1)")
        self.assertEqual({"a", "b", "c", "d"}, call_codes(tree, "f"))
        for source in ("f()", "f(**v)", "f(*v)", "f(code=v)", "f(other='a')"):
            with self.subTest(source), self.assertRaises(AssertionError):
                call_codes(ast.parse(source), "f")

    def test_expected_tiers(self):
        expected = {
            "safety_guard.code:emergency_stop": SafetyTier.LOCKED,
            "safety_guard.code:target_pid_changed": SafetyTier.LOCKED,
            "safety_guard.key:ALT+TAB": SafetyTier.LOCKED,
            "safety_guard.config:max_hold_seconds": SafetyTier.LOCKED,
            "safety_guard.config:require_target": SafetyTier.LOCKED,
            "fail_safe.code:stale_epoch": SafetyTier.LOCKED,
            "fail_safe.config:hold_ttl_seconds": SafetyTier.LOCKED,
            "decision_verifier.check:allowed_candidate_grounding": SafetyTier.LOCKED,
            "action_safety.check:target_scope": SafetyTier.LOCKED,
            "action_safety.check:semantic_risk": SafetyTier.GUARDED,
            "decision_verifier.check:reason_action_consistency": SafetyTier.GUARDED,
            "safety_guard.code:rate_limit": SafetyTier.GUARDED,
            "module:temporal_target_tracker.TemporalTargetTracker": SafetyTier.GUARDED,
            F12: SafetyTier.GUARDED,
            "module:self_check.SelfCheckMonitor": SafetyTier.OPTIONAL,
        }
        for surface, tier in expected.items():
            with self.subTest(surface):
                self.assertIs(tier, capability_for_surface(surface).tier)
        self.assert_code("unknown_surface", capability_for_surface, "safety_guard.x:y")
        self.assert_code("unknown_surface", capability_for_surface, [])

    def test_table_round_trip(self):
        text = json.dumps(SAFETY_TIER_TABLE.to_dict(), ensure_ascii=False)
        self.assertEqual(SAFETY_TIER_TABLE, decode_safety_tier_table(text))
        self.assertEqual(SAFETY_TIER_TABLE, decode_safety_tier_table(text.encode()))

    def test_every_locked_capability_resists_removal_and_downgrade(self):
        locked = [
            item.capability_id
            for item in SAFETY_TIER_TABLE.capabilities
            if item.tier is SafetyTier.LOCKED
        ]
        self.assertEqual(9, len(locked))
        for name in locked:
            with self.subTest(name):
                removed = table_document()
                removed["capabilities"].remove(entry(removed, name))
                self.assert_code(
                    "capability_removed", decode_safety_tier_table, json.dumps(removed)
                )
                for source in ("guard.rate_limit", "optional.self_check"):
                    lowered = table_document()
                    target = entry(lowered, name)
                    for key in (
                        "tier",
                        "authority",
                        "operations",
                        "required_conditions",
                    ):
                        target[key] = entry(lowered, source)[key]
                    self.assert_code(
                        "misclassified", decode_safety_tier_table, json.dumps(lowered)
                    )
                for operation in PolicyOperation:
                    self.assert_code(
                        "locked",
                        validate_policy_profile,
                        profile(name, operation),
                        authority=EXPERT,
                        host_verified={name: frozenset(PolicyCondition)},
                    )

    def test_table_documents_cannot_weaken_or_misclassify(self):
        # {
        #   "責務": "move_surface: 項目間でsurfaceを移す変更を作る",
        #   "処理": "元の項目から外し、先の項目へ加える関数を返す",
        #   "引数": {"surface": "移すsurface", "source": "元のID", "target": "先のID"},
        #   "戻り値": "文書を変更する関数"
        # }
        def move_surface(
            surface: str, source: str, target: str
        ) -> Callable[[dict], None]:
            # {
            #   "責務": "apply: 文書へ移動を適用する",
            #   "処理": "listから外して別のlistへ加える",
            #   "引数": {"document": "表のdict"},
            #   "戻り値": []
            # }
            def apply(document: dict) -> None:
                entry(document, source)["surfaces"].remove(surface)
                entry(document, target)["surfaces"].append(surface)

            return apply

        guard = "guard.rate_limit"
        rate = "safety_guard.code:rate_limit"
        stale = "fail_safe.code:stale_epoch"
        freshness = "kernel.command_freshness"
        cases: list[tuple[str, Callable[[dict], object]]] = [
            # 鍵を緩い階層へ移す誤分類
            ("tier_weakened", move_surface(stale, freshness, guard)),
            ("tier_weakened", move_surface(rate, guard, "optional.self_check")),
            # 停止キーをLOCKEDとして扱う誤分類（#435）
            (
                "misclassified",
                lambda d: entry(d, "kernel.os_escape_keys")["surfaces"].append(F12),
            ),
            ("misclassified", lambda d: entry(d, guard).update(tier="locked")),
            ("misclassified", lambda d: entry(d, guard).update(authority="user")),
            ("misclassified", lambda d: entry(d, guard).update(required_conditions=[])),
            (
                "misclassified",
                lambda d: entry(d, guard)["operations"].append("remove"),
            ),
            (
                "misclassified",
                lambda d: entry(d, freshness)["operations"].append("relax"),
            ),
            (
                "tier_weakened",
                lambda d: entry(d, "guard.stop_hotkey_key").update(
                    required_conditions=[item.value for item in GUARDED_CONDITIONS]
                ),
            ),
            (
                "tier_weakened",
                lambda d: entry(d, guard).update(
                    tier="optional",
                    authority="user",
                    required_conditions=[],
                    operations=["disable"],
                ),
            ),
            ("capability_removed", lambda d: d["capabilities"].pop()),
            (
                "unknown_capability",
                lambda d: entry(d, guard).update(capability_id="guard.new"),
            ),
            ("unknown_surface", lambda d: entry(d, guard)["surfaces"].append("new:x")),
            ("duplicate", lambda d: entry(d, guard)["surfaces"].append(stale)),
            ("duplicate", lambda d: d["capabilities"].append(entry(d, guard))),
            ("malformed", lambda d: entry(d, guard).update(tier="unknown")),
            ("malformed", lambda d: entry(d, guard).update(tier=["locked"])),
            ("malformed", lambda d: entry(d, guard).update(surfaces="x:y")),
            ("malformed", lambda d: entry(d, guard).update(surfaces=[])),
            ("malformed", lambda d: entry(d, guard).update(extra=1)),
            ("malformed", lambda d: entry(d, guard).pop("evidence")),
            ("malformed", lambda d: d.update(override=True)),
            ("malformed", lambda d: d.update(capabilities={})),
            (
                "limit_exceeded",
                lambda d: d.update(capabilities=d["capabilities"] * 20),
            ),
        ]
        for index, (code, mutate) in enumerate(cases):
            with self.subTest(index=index, code=code):
                document = table_document()
                mutate(document)
                self.assert_code(code, decode_safety_tier_table, json.dumps(document))

    def test_versions_and_json_are_strict(self):
        plain = {"schema_version": 1, "generation": 1, "changes": []}
        for decode, base in (
            (decode_safety_tier_table, table_document()),
            (decode_policy_profile, plain),
        ):
            for version in (0, 2, -1):
                self.assert_code(
                    "unsupported_version",
                    decode,
                    json.dumps({**base, "schema_version": version}),
                )
            for version in (True, 1.0, "1", None):
                self.assert_code(
                    "malformed", decode, json.dumps({**base, "schema_version": version})
                )
            for generation in (0, True, "1"):
                self.assert_code(
                    "malformed", decode, json.dumps({**base, "generation": generation})
                )
            for data in (
                "",
                "[]",
                "{",
                "NaN",
                b"\xff",
                '{"schema_version":1,"schema_version":1}',
                "[" * 5000,
                None,
            ):
                self.assert_code("malformed", decode, data)
            self.assert_code("limit_exceeded", decode, " " * 300_000)
        self.assert_code(
            "generation_mismatch",
            decode_safety_tier_table,
            json.dumps({**table_document(), "generation": 2}),
        )

    def test_table_upgrade_only_keeps_or_strengthens(self):
        base = SAFETY_TIER_TABLE
        parts = base.capabilities

        # {
        #   "責務": "upgraded: 次のgenerationの表を作る",
        #   "処理": "渡された項目で型を組み立てる",
        #   "引数": {"items": "項目の列", "generation": "世代"},
        #   "戻り値": "SafetyTierTable"
        # }
        def upgraded(items: tuple, generation: int = 2) -> SafetyTierTable:
            return SafetyTierTable(generation, items)

        by_id = {item.capability_id: item for item in parts}
        rate = by_id["guard.rate_limit"]
        others = tuple(item for item in parts if item is not rate)
        new = dataclasses.replace(
            rate, capability_id="guard.new", surfaces=("module:new.New",)
        )
        check_table_upgrade(base, upgraded((*parts, new)))
        narrower = dataclasses.replace(
            rate, operations=frozenset({PolicyOperation.TIGHTEN})
        )
        check_table_upgrade(base, upgraded((*others, narrower)))
        self.assert_code(
            "generation_mismatch", check_table_upgrade, base, upgraded(parts, 1)
        )
        self.assert_code(
            "capability_removed", check_table_upgrade, base, upgraded(others)
        )
        self.assert_code(
            "capability_removed",
            check_table_upgrade,
            base,
            upgraded(
                tuple(i for i in parts if i.capability_id != "kernel.runtime_lease")
            ),
        )
        lost = dataclasses.replace(rate, surfaces=rate.surfaces[1:])
        self.assert_code(
            "tier_weakened", check_table_upgrade, base, upgraded((*others, lost))
        )
        # 狭めた表から元へ戻すと、許す操作が増えるため拒否する。
        self.assert_code(
            "tier_weakened",
            check_table_upgrade,
            upgraded((*others, narrower)),
            upgraded(parts, 3),
        )
        self.assert_code("malformed", check_table_upgrade, base, base.to_dict())

    def test_surface_cannot_move_to_another_capability(self):
        by_id = {item.capability_id: item for item in SAFETY_TIER_TABLE.capabilities}

        # {
        #   "責務": "swapped: 2項目の先頭のsurfaceを入れ替えた表を作る",
        #   "処理": "両方の項目とsurfaceの総数は保ち、所属だけを変える",
        #   "引数": {"first/second": "項目ID", "generation": "世代"},
        #   "戻り値": "SafetyTierTable"
        # }
        def swapped(first: str, second: str, generation: int) -> SafetyTierTable:
            one, two = by_id[first], by_id[second]
            changed = {
                first: dataclasses.replace(
                    one, surfaces=(two.surfaces[0], *one.surfaces[1:])
                ),
                second: dataclasses.replace(
                    two, surfaces=(one.surfaces[0], *two.surfaces[1:])
                ),
            }
            return SafetyTierTable(
                generation, tuple(changed.get(k, v) for k, v in by_id.items())
            )

        # F12が追加条件のない同じ階層へ移ると、停止キーの確認なしに外せてしまう。
        for first, second in (
            ("guard.stop_hotkey_key", "guard.rate_limit"),
            ("kernel.runtime_lease", "kernel.command_freshness"),
        ):
            with self.subTest(first):
                self.assert_code(
                    "tier_weakened",
                    check_table_upgrade,
                    SAFETY_TIER_TABLE,
                    swapped(first, second, 2),
                )
                self.assert_code(
                    "tier_weakened",
                    decode_safety_tier_table,
                    json.dumps(swapped(first, second, 1).to_dict()),
                )

    def test_strong_new_home_does_not_hide_a_downgrade(self):
        rate = next(
            item
            for item in SAFETY_TIER_TABLE.capabilities
            if item.capability_id == "guard.rate_limit"
        )
        check = next(
            item
            for item in SAFETY_TIER_TABLE.capabilities
            if item.tier is SafetyTier.OPTIONAL
        )
        lowered = dataclasses.replace(
            check, capability_id=rate.capability_id, surfaces=("module:new.New",)
        )
        moved = dataclasses.replace(rate, capability_id="guard.moved")
        others = tuple(i for i in SAFETY_TIER_TABLE.capabilities if i is not rate)
        self.assert_code(
            "tier_weakened",
            check_table_upgrade,
            SAFETY_TIER_TABLE,
            SafetyTierTable(2, (*others, lowered, moved)),
        )

    def test_guarded_change_requires_expert_and_every_condition(self):
        name = "guard.rate_limit"
        full = {name: GUARDED_CONDITIONS}
        accepted = validate_policy_profile(
            profile(name), authority=EXPERT, host_verified=full
        )
        self.assertEqual((name,), tuple(item.capability_id for item in accepted))
        self.assert_code("authority_denied", validate_policy_profile, profile(name))
        self.assert_code(
            "authority_denied",
            validate_policy_profile,
            profile(name),
            authority=PolicyAuthority.USER,
            host_verified=full,
        )
        for missing in GUARDED_CONDITIONS:
            self.assert_code(
                "condition_missing",
                validate_policy_profile,
                profile(name),
                authority=EXPERT,
                host_verified={name: GUARDED_CONDITIONS - {missing}},
            )
        # 別の項目で得た確認は使えない。
        self.assert_code(
            "condition_missing",
            validate_policy_profile,
            profile(name),
            authority=EXPERT,
            host_verified={"guard.repetition": GUARDED_CONDITIONS},
        )
        self.assert_code(
            "operation_denied",
            validate_policy_profile,
            profile(name, PolicyOperation.REMOVE),
            authority=EXPERT,
            host_verified=full,
        )

    def test_stop_hotkey_key_waits_for_verified_origin(self):
        name = "guard.stop_hotkey_key"
        self.assert_code(
            "condition_missing",
            validate_policy_profile,
            profile(name),
            authority=EXPERT,
            host_verified={name: GUARDED_CONDITIONS},
        )
        validate_policy_profile(
            profile(name),
            authority=EXPERT,
            host_verified={
                name: GUARDED_CONDITIONS | {PolicyCondition.STOP_ORIGIN_VERIFIED}
            },
        )
        # 実行部は今までどおりF12を拒否する。
        self.assertIn("F12", SafetyGuard.DENIED_KEY_LABELS)

    def test_optional_is_free_for_the_user_only(self):
        for operation in PolicyOperation:
            validate_policy_profile(
                profile("optional.self_check", operation),
                authority=PolicyAuthority.USER,
            )
        self.assert_code(
            "authority_denied", validate_policy_profile, profile("optional.self_check")
        )

    def test_invalid_profiles_are_rejected_as_a_whole(self):
        change = {
            "capability_id": "optional.self_check",
            "operation": "disable",
            "reason": "bench",
        }
        base = {"schema_version": 1, "generation": 1, "changes": [change]}
        decoded = decode_policy_profile(json.dumps(base))
        self.assertEqual(base, decoded.to_dict())
        for changes in (
            [{**change, "operation": "bypass"}],
            [{**change, "reason": " "}],
            [{**change, "reason": "x" * 513}],
            [{**change, "reason": "a\nb"}],
            [{**change, "reason": "a\ud800b"}],
            [{**change, "reason": "a\udfffb"}],
            [{**change, "capability_id": "Bad Id"}],
            [{**change, "authority": "expert"}],
            [{**change, "satisfied": ["expert_confirmed"]}],
            ["optional.self_check"],
            None,
        ):
            self.assert_code(
                "malformed",
                decode_policy_profile,
                json.dumps({**base, "changes": changes}),
            )
        self.assert_code(
            "duplicate",
            decode_policy_profile,
            json.dumps({**base, "changes": [change, change]}),
        )
        unknown = PolicyChange("guard.unknown", PolicyOperation.DISABLE, "x")
        locked = PolicyChange("kernel.emergency_stop", PolicyOperation.DISABLE, "x")
        for code, bad in (("unknown_capability", unknown), ("locked", locked)):
            self.assert_code(
                code,
                validate_policy_profile,
                PolicyProfile(1, (*decoded.changes, bad)),
                authority=EXPERT,
            )
        self.assert_code(
            "generation_mismatch",
            validate_policy_profile,
            PolicyProfile(2, decoded.changes),
            authority=EXPERT,
        )

    def test_untyped_host_values_are_rejected(self):
        name = "guard.rate_limit"
        for call in (
            lambda: PolicyChange(name, "disable", "x"),  # type: ignore[arg-type]
            lambda: PolicyProfile(1, [profile(name).changes[0]]),  # type: ignore[arg-type]
            lambda: SafetyTierTable(1, ("kernel.x",)),  # type: ignore[arg-type]
            lambda: dataclasses.replace(
                SAFETY_TIER_TABLE.capabilities[0],
                tier="locked",  # type: ignore[arg-type]
            ),
            lambda: validate_policy_profile({}),  # type: ignore[arg-type]
            lambda: validate_policy_profile(
                profile(name),
                authority="expert",  # type: ignore[arg-type]
            ),
            lambda: validate_policy_profile(
                profile(name),
                authority=EXPERT,
                host_verified={name: "expert_confirmed"},  # type: ignore[dict-item]
            ),
            lambda: validate_policy_profile(
                profile(name),
                authority=EXPERT,
                host_verified=[name],  # type: ignore[arg-type]
            ),
        ):
            self.assert_code("malformed", call)

    def test_kernel_ids_are_already_rejected_by_flows(self):
        for item in SAFETY_TIER_TABLE.capabilities:
            if item.tier is not SafetyTier.LOCKED:
                continue
            component = FlowComponent(
                item.capability_id,
                "1",
                "hook",
                "ext.x",
                ("frame.v1", 1),
                ("frame.v1", 1),
            )
            with self.assertRaises(FlowProfileError) as caught:
                FlowComponentCatalog([component])
            self.assertEqual("locked_kernel", caught.exception.code)


if __name__ == "__main__":
    unittest.main()
