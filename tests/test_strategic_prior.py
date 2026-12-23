import ast
import unittest
from pathlib import Path

from ai_game_player.candidate_category import SemanticCategory
from ai_game_player.strategic_prior import (
    AVOID_WEIGHT,
    DEFAULT_PRIOR_TTL_MS,
    PREFERRED_WEIGHT,
    EphemeralEvidence,
    MacroBinding,
    StrategicPrior,
    active_evidence,
)


SOURCE = Path(__file__).resolve().parents[1] / "src" / "ai_game_player"
PRIOR_ID = "macro." + "a" * 32
SUBMITTED_AT_MS = 1_000


# {
#   "責務": "テスト用の結び付けを作る。既定値は場面A・世代1・目標g1・手番なし。",
#   "処理": ["既定の項目に上書きを足して MacroBinding を作る"],
#   "引数": {"overrides": "上書きする項目の辞書"},
#   "戻り値": {"MacroBinding": "テスト用の結び付け"}
# }
def _binding(**overrides: object) -> MacroBinding:
    values: dict[str, object] = {
        "state_class": "scene-a",
        "episode_generation": 1,
        "goal_ref": "g1",
        "turn_id": None,
    }
    values.update(overrides)
    return MacroBinding(**values)  # type: ignore[arg-type]


# {
#   "責務": "テスト用の StrategicPrior を作る。優先は advance と confirm、回避は back。",
#   "処理": ["既定の結び付けと期限で StrategicPrior を作る"],
#   "引数": {"binding": "結び付け", "expires_at_ms": "失効する時刻"},
#   "戻り値": {"StrategicPrior": "テスト用の prior"}
# }
def _prior(binding: MacroBinding, expires_at_ms: int = 5_000) -> StrategicPrior:
    return StrategicPrior(
        prior_id=PRIOR_ID,
        request_id="req-1",
        binding=binding,
        expires_at_ms=expires_at_ms,
        preferred_categories=(SemanticCategory.ADVANCE, SemanticCategory.CONFIRM),
        avoid_categories=(SemanticCategory.BACK,),
        forbidden_categories=frozenset(),
    )


# {
#   "責務": {"StrategicPriorTest": "StrategicPrior・EphemeralEvidence・active_evidence の受入試験。結び付け、期限、型の規則を確かめる。"},
#   "フィールド": {"なし": "unittest.TestCase の既定の状態だけを使う"}
# }
class StrategicPriorTest(unittest.TestCase):
    def test_bound_and_fresh_prior_maps_to_exact_evidence(self) -> None:
        binding = _binding(turn_id="t1")
        prior = _prior(binding)
        evidence = active_evidence(prior, binding, 4_999, terminal=False)
        self.assertEqual(
            evidence,
            EphemeralEvidence(
                prior_id=PRIOR_ID,
                request_id="req-1",
                provenance="macro",
                category_weights=(
                    (SemanticCategory.ADVANCE, PREFERRED_WEIGHT),
                    (SemanticCategory.CONFIRM, PREFERRED_WEIGHT),
                    (SemanticCategory.BACK, AVOID_WEIGHT),
                ),
                forbidden_categories=frozenset(),
                state_class="scene-a",
                episode_generation=1,
                goal_ref="g1",
                turn_id="t1",
                expires_at_ms=5_000,
            ),
        )

    def test_any_binding_field_change_returns_none(self) -> None:
        prior = _prior(_binding(turn_id="t1"))
        changed = [
            _binding(turn_id="t1", episode_generation=2),
            _binding(turn_id="t1", state_class="scene-b"),
            _binding(turn_id="t1", goal_ref="g2"),
            _binding(turn_id="t2"),
        ]
        for current in changed:
            with self.subTest(current=current):
                self.assertIsNone(
                    active_evidence(prior, current, 1_000, terminal=False)
                )

    def test_expiry_boundary_is_exclusive(self) -> None:
        binding = _binding()
        prior = _prior(binding, expires_at_ms=5_000)
        self.assertIsNotNone(active_evidence(prior, binding, 4_999, terminal=False))
        self.assertIsNone(active_evidence(prior, binding, 5_000, terminal=False))

    def test_missing_prior_current_or_terminal_returns_none(self) -> None:
        binding = _binding()
        prior = _prior(binding)
        self.assertIsNone(active_evidence(None, binding, 1_000, terminal=False))
        self.assertIsNone(active_evidence(prior, None, 1_000, terminal=False))
        self.assertIsNone(active_evidence(prior, binding, 1_000, terminal=True))

    def test_default_ttl_is_within_allowed_range(self) -> None:
        self.assertTrue(1 <= DEFAULT_PRIOR_TTL_MS <= 600_000)

    def test_invalid_binding_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _binding(episode_generation=True)
        with self.assertRaises(ValueError):
            _binding(episode_generation=-1)
        with self.assertRaises(ValueError):
            _binding(state_class="")
        with self.assertRaises(ValueError):
            _binding(goal_ref="x" * 129)
        with self.assertRaises(ValueError):
            _binding(turn_id="Bad Turn")

    def test_invalid_prior_is_rejected(self) -> None:
        binding = _binding()
        base = {
            "prior_id": PRIOR_ID,
            "request_id": "req-1",
            "binding": binding,
            "expires_at_ms": 5_000,
            "preferred_categories": (SemanticCategory.ADVANCE,),
            "avoid_categories": (SemanticCategory.BACK,),
            "forbidden_categories": frozenset(),
        }
        bad_overrides: list[dict[str, object]] = [
            {"prior_id": "macro.XYZ"},
            {"request_id": "Bad Request"},
            {"expires_at_ms": True},
            {"preferred_categories": (SemanticCategory.UNKNOWN,)},
            {
                "preferred_categories": (
                    SemanticCategory.ADVANCE,
                    SemanticCategory.ADVANCE,
                )
            },
            {"avoid_categories": (SemanticCategory.ADVANCE,)},
            {"forbidden_categories": frozenset({SemanticCategory.UNKNOWN})},
            {"preferred_categories": ("advance",)},
        ]
        for override in bad_overrides:
            with self.subTest(override=override):
                values = {**base, **override}
                with self.assertRaises(ValueError):
                    StrategicPrior(**values)  # type: ignore[arg-type]

    def test_invalid_evidence_is_rejected(self) -> None:
        base = {
            "prior_id": PRIOR_ID,
            "request_id": "req-1",
            "provenance": "macro",
            "category_weights": ((SemanticCategory.ADVANCE, 0.5),),
            "forbidden_categories": frozenset(),
            "state_class": "scene-a",
            "episode_generation": 1,
            "goal_ref": "",
            "turn_id": None,
            "expires_at_ms": 5_000,
        }
        bad_overrides: list[dict[str, object]] = [
            {"provenance": "other"},
            {"category_weights": ((SemanticCategory.ADVANCE, 1.5),)},
            {"category_weights": ((SemanticCategory.ADVANCE, True),)},
            {
                "category_weights": (
                    (SemanticCategory.ADVANCE, 0.1),
                    (SemanticCategory.ADVANCE, 0.2),
                )
            },
            {"category_weights": ((SemanticCategory.UNKNOWN, 0.1),)},
            {"category_weights": ((SemanticCategory.ADVANCE,),)},
            {"episode_generation": -1},
        ]
        for override in bad_overrides:
            with self.subTest(override=override):
                values = {**base, **override}
                with self.assertRaises(ValueError):
                    EphemeralEvidence(**values)  # type: ignore[arg-type]

    def test_new_modules_do_not_import_engine_provider_executor_or_safety(self) -> None:
        for name in ("strategic_prior.py", "prior_compiler.py"):
            with self.subTest(module=name):
                tree = ast.parse((SOURCE / name).read_text(encoding="utf-8"))
                modules: list[str] = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        modules.extend(alias.name for alias in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        modules.append(node.module)
                for module in modules:
                    for forbidden in ("engine", "provider", "executor", "safety"):
                        self.assertNotIn(forbidden, module)


if __name__ == "__main__":
    unittest.main()
