import unittest

from ai_game_player.candidate_category import SemanticCategory
from ai_game_player.prior_compiler import (
    CompileResult,
    PriorAdoption,
    PriorCompiler,
    PriorRejectionCode,
)
from ai_game_player.strategic_prior import (
    MacroBinding,
    active_evidence,
)


REASON_MARK = "SECRET_REASON_MARK_878"
SUBMITTED_AT_MS = 1_000
TTL_MS = 10_000
ALL_CATEGORIES = frozenset(
    category
    for category in SemanticCategory
    if category is not SemanticCategory.UNKNOWN
)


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
#   "責務": "テスト用の正常な応答を作る。reason には目印の文字列を入れる。",
#   "処理": ["優先・回避・goal_ref・reason の4項目を持つ辞書を作る"],
#   "引数": {"preferred": "優先の配列", "avoid": "回避の配列"},
#   "戻り値": {"dict": "応答の result"}
# }
def _response(preferred: object = None, avoid: object = None) -> dict[str, object]:
    return {
        "preferred_categories": ["advance", "confirm"]
        if preferred is None
        else preferred,
        "avoid_categories": ["back"] if avoid is None else avoid,
        "goal_ref": "g1",
        "reason": f"{REASON_MARK} 本文",
    }


# {
#   "責務": "テスト用の採番関数を作る。毎回同じ値を返す。",
#   "処理": ["固定の prior_id を返す関数を作る"],
#   "引数": [],
#   "戻り値": {"Callable": "固定の識別子を返す関数"}
# }
def _fixed_id() -> str:
    return "macro." + "b" * 32


# {
#   "責務": "テスト用の要求を1回実行し、結果を返す。既定は全候補・正常な時刻・非終了。",
#   "処理": ["既定の値に上書きを足して PriorCompiler.compile を呼ぶ"],
#   "引数": {"result": "応答の result", "overrides": "compile の引数の上書き"},
#   "戻り値": {"CompileResult": "検証の結果"}
# }
def _compile(result: object, **overrides: object) -> CompileResult:
    args: dict[str, object] = {
        "request_id": "req-1",
        "result": result,
        "requested": _binding(),
        "current": _binding(),
        "submitted_at_ms": SUBMITTED_AT_MS,
        "now_ms": SUBMITTED_AT_MS + 1,
        "candidate_categories": ALL_CATEGORIES,
        "terminal": False,
    }
    args.update(overrides)
    return PriorCompiler(ttl_ms=TTL_MS, id_factory=_fixed_id).compile(**args)  # type: ignore[arg-type]


# {
#   "責務": {"PriorCompilerTest": "PriorCompiler の受入試験。応答の採用・不採用の理由コードと、reason の非保持を確かめる。"},
#   "フィールド": {"なし": "unittest.TestCase の既定の状態だけを使う"}
# }
class PriorCompilerTest(unittest.TestCase):
    # {
    #   "責務": "結果が不採用で、理由コードが期待どおりであることを確かめる。",
    #   "処理": ["prior が None であることを確かめる", "理由コードが期待と一致することを確かめる"],
    #   "引数": {"result": "検証の結果", "code": "期待する理由コード"},
    #   "戻り値": []
    # }
    def assertRejected(self, result: CompileResult, code: PriorRejectionCode) -> None:
        self.assertIsNone(result.prior)
        assert result.rejection is not None
        self.assertEqual(result.rejection.code, code)

    def test_valid_response_is_adopted_and_reason_is_not_kept(self) -> None:
        result = _compile(_response())
        self.assertEqual(result.adoption, PriorAdoption.ADOPTED)
        prior = result.prior
        assert prior is not None
        self.assertEqual(prior.prior_id, "macro." + "b" * 32)
        self.assertEqual(prior.request_id, "req-1")
        self.assertEqual(prior.binding, _binding())
        self.assertEqual(prior.expires_at_ms, SUBMITTED_AT_MS + TTL_MS)
        self.assertEqual(
            prior.preferred_categories,
            (SemanticCategory.ADVANCE, SemanticCategory.CONFIRM),
        )
        self.assertEqual(prior.avoid_categories, (SemanticCategory.BACK,))
        self.assertEqual(prior.forbidden_categories, frozenset())
        evidence = active_evidence(prior, _binding(), 2_000, terminal=False)
        self.assertIsNotNone(evidence)
        self.assertNotIn(REASON_MARK, repr(prior))
        self.assertNotIn(REASON_MARK, repr(evidence))

    def test_binding_mismatch_is_rejected_for_each_field(self) -> None:
        cases = [
            (
                PriorRejectionCode.EPISODE_MISMATCH,
                {"current": _binding(episode_generation=2)},
            ),
            (
                PriorRejectionCode.STATE_CLASS_MISMATCH,
                {"current": _binding(state_class="scene-b")},
            ),
            (PriorRejectionCode.GOAL_CHANGED, {"current": _binding(goal_ref="g2")}),
            (PriorRejectionCode.TURN_MISMATCH, {"current": _binding(turn_id="t2")}),
        ]
        for code, overrides in cases:
            with self.subTest(code=code):
                result = _compile(_response(), **overrides)
                self.assertRejected(result, code)
                self.assertEqual(result.adoption, PriorAdoption.REJECTED_BINDING)

    def test_terminal_is_rejected_as_binding(self) -> None:
        result = _compile(_response(), terminal=True)
        self.assertRejected(result, PriorRejectionCode.TERMINAL)
        self.assertEqual(result.adoption, PriorAdoption.REJECTED_BINDING)

    def test_expiry_is_counted_from_submission(self) -> None:
        before = _compile(_response(), now_ms=SUBMITTED_AT_MS + TTL_MS - 1)
        self.assertEqual(before.adoption, PriorAdoption.ADOPTED)
        at_limit = _compile(_response(), now_ms=SUBMITTED_AT_MS + TTL_MS)
        self.assertRejected(at_limit, PriorRejectionCode.EXPIRED)
        self.assertEqual(at_limit.adoption, PriorAdoption.REJECTED_EXPIRED)

    def test_invalid_schema_is_rejected(self) -> None:
        full = _response()
        missing = {key: value for key, value in full.items() if key != "reason"}
        extra = {**full, "extra": "x"}
        bad_list = _response(preferred="advance")
        bad_item = _response(preferred=["advance", 1])
        bool_item = _response(preferred=["advance", True])
        long_item = _response(preferred=["a" * 65])
        bad_goal = {**full, "goal_ref": 3}
        long_reason = {**full, "reason": "r" * 501}
        cases: list[object] = [
            None,
            "text",
            ["advance"],
            missing,
            extra,
            bad_list,
            bad_item,
            bool_item,
            long_item,
            bad_goal,
            long_reason,
        ]
        for case in cases:
            with self.subTest(case=case):
                result = _compile(case)
                self.assertRejected(result, PriorRejectionCode.INVALID_SCHEMA)
                self.assertEqual(result.adoption, PriorAdoption.REJECTED_INVALID)

    def test_too_many_categories_is_rejected(self) -> None:
        nine = [
            "advance",
            "confirm",
            "back",
            "attack",
            "purchase",
            "menu",
            "move",
            "wait",
            "unknown",
        ]
        result = _compile(_response(preferred=nine, avoid=[]))
        self.assertRejected(result, PriorRejectionCode.TOO_MANY_CATEGORIES)

    def test_contradiction_is_rejected_including_unknown(self) -> None:
        for values in (["back"], ["unknown"]):
            with self.subTest(values=values):
                result = _compile(_response(preferred=values, avoid=values))
                self.assertRejected(result, PriorRejectionCode.CONTRADICTION)

    def test_empty_prior_is_rejected(self) -> None:
        result = _compile(_response(preferred=[], avoid=[]))
        self.assertRejected(result, PriorRejectionCode.EMPTY_PRIOR)
        self.assertEqual(result.adoption, PriorAdoption.REJECTED_INVALID)

    def test_goal_mismatch_in_response_is_rejected(self) -> None:
        response = {**_response(), "goal_ref": "other"}
        result = _compile(response)
        self.assertRejected(result, PriorRejectionCode.GOAL_MISMATCH)

    def test_no_applicable_category_cases(self) -> None:
        cases = [
            _response(preferred=["unknown"], avoid=[]),
            _response(preferred=["Purchase"], avoid=[]),
            _response(preferred=["purchase"], avoid=[]),
        ]
        for response in cases:
            with self.subTest(response=response):
                result = _compile(
                    response,
                    candidate_categories=frozenset({SemanticCategory.MOVE}),
                )
                self.assertRejected(result, PriorRejectionCode.NO_APPLICABLE_CATEGORY)

    def test_only_candidate_categories_are_kept(self) -> None:
        response = _response(
            preferred=["advance", "purchase", "advance"], avoid=["back"]
        )
        result = _compile(
            response,
            candidate_categories=frozenset(
                {SemanticCategory.ADVANCE, SemanticCategory.BACK}
            ),
        )
        prior = result.prior
        assert prior is not None
        self.assertEqual(prior.preferred_categories, (SemanticCategory.ADVANCE,))
        self.assertEqual(prior.avoid_categories, (SemanticCategory.BACK,))

    def test_rejected_result_gives_no_evidence(self) -> None:
        result = _compile(None)
        self.assertIsNone(
            active_evidence(result.prior, _binding(), 2_000, terminal=False)
        )

    def test_invalid_caller_input_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            _compile(_response(), request_id="Bad Request")
        with self.assertRaises(ValueError):
            PriorCompiler(ttl_ms=0)
        with self.assertRaises(ValueError):
            PriorCompiler(ttl_ms=600_001)
        with self.assertRaises(ValueError):
            PriorCompiler(ttl_ms=True)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
