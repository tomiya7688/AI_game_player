"""Issue #540の手法品質の増分推定と、実結果による代理指標の補正の単体テスト。"""

import unittest

from ai_game_player.method_quality import (
    MAX_BUCKETS,
    MAX_PENDING,
    MAX_SAMPLES_PER_BUCKET,
    PENDING_TTL_TURNS,
    PRIOR_STRENGTH,
    AddResult,
    BucketKey,
    EvidenceType,
    MethodQualityLedger,
    MethodQualitySnapshot,
    QualitySample,
    score_for_label,
)
from ai_game_player.method_reliability import MethodKey, TaskCategory


# {
#   "責務": {"_key": "テスト用の手法キーを作る"},
#   "処理": ["固定の提供元で手法キーを作る"],
#   "引数": {"method_id": "手法ID"},
#   "戻り値": {"MethodKey": "手法キー"}
# }
def _key(method_id: str = "ocr") -> MethodKey:
    return MethodKey(method_id, "v1", "local", None, None)


# {
#   "責務": {"_sample": "テスト用の標本を作る"},
#   "処理": ["既定の区分と証拠の種類で標本を作り、引数で指定した項目だけ上書きする"],
#   "引数": {"sample_id": "判断ID", "value": "0〜1の成功度", "evidence_type": "証拠の種類", "turn": "判断の順番", "game_id": "ゲーム", "scene_id": "場面", "correlation_id": "相関ID", "confidence": "自己申告の信頼度"},
#   "戻り値": {"QualitySample": "テスト用の標本"}
# }
def _sample(
    sample_id: str,
    value: float,
    evidence_type: EvidenceType = EvidenceType.VERIFIER,
    turn: int = 0,
    game_id: str = "game_a",
    scene_id: str = "scene_a",
    correlation_id: str | None = None,
    confidence: float | None = None,
) -> QualitySample:
    return QualitySample(
        sample_id=sample_id,
        method=_key(),
        task=TaskCategory.SCENE,
        game_id=game_id,
        scene_id=scene_id,
        evidence_type=evidence_type,
        value=value,
        turn=turn,
        correlation_id=correlation_id,
        declared_confidence=confidence,
    )


# {
#   "責務": {"_snap": "区分の品質のスナップショットを1つ取り出す"},
#   "処理": ["指定の区分のスナップショットを返し、無ければ失敗させる"],
#   "引数": {"ledger": "台帳", "game_id": "ゲーム", "scene_id": "場面"},
#   "戻り値": {"MethodQualitySnapshot": "区分のスナップショット"}
# }
def _snap(
    ledger: MethodQualityLedger, game_id: str = "game_a", scene_id: str = "scene_a"
) -> MethodQualitySnapshot:
    key = BucketKey(_key(), TaskCategory.SCENE, game_id, scene_id, "none")
    snapshot = ledger.snapshot(key)
    assert snapshot is not None
    return snapshot


# {
#   "責務": {"MethodQualityTest": "手法品質の増分推定と補正、上限、拒否の振る舞いを検証する"},
#   "フィールド": {"対象": "MethodQualityLedgerとQualitySample"}
# }
class MethodQualityTest(unittest.TestCase):
    # {
    #   "責務": {"test_actual_outcome_corrects_past_proxy": "実結果が過去の代理指標の推定を修正することを確かめる"},
    #   "処理": ["代理指標を肯定で入れ、同じ判断の実結果（失敗）で置き換え、品質と偏りを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_actual_outcome_corrects_past_proxy(self) -> None:
        ledger = MethodQualityLedger()
        for index in range(6):
            ledger.add_observation(_sample(f"p{index}", 1.0, turn=index))
        before = _snap(ledger)
        for index in range(6):
            result = ledger.add_observation(
                _sample(f"p{index}", 0.0, EvidenceType.OUTCOME, turn=index)
            )
            self.assertIs(result, AddResult.REPLACED_PROXY)
        after = _snap(ledger)
        self.assertLess(after.quality, before.quality)
        self.assertEqual(after.proxy_bias, 1.0)
        self.assertEqual(after.actual_count, 6)
        self.assertEqual(after.proxy_count, 0)
        self.assertEqual(ledger.counters["replaced_proxy"], 6)

    # {
    #   "責務": {"test_correlated_samples_count_once": "同じ相関IDの標本を1件として数えることを確かめる"},
    #   "処理": ["同じ相関IDで10件入れ、有効件数が1件分の重みのままであることを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_correlated_samples_count_once(self) -> None:
        ledger = MethodQualityLedger()
        for index in range(10):
            ledger.add_observation(
                _sample(f"c{index}", 1.0, turn=index, correlation_id="frame_1")
            )
        snapshot = _snap(ledger)
        self.assertEqual(snapshot.effective_samples, 0.5)
        self.assertEqual(snapshot.proxy_count, 10)

    # {
    #   "責務": {"test_single_outlier_moves_quality_within_bound": "1件の外れ値の変化が理論上の上限以下であることを確かめる"},
    #   "処理": ["実結果を20件入れてから外れ値の実結果を1件入れ、変化量と上限を比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_single_outlier_moves_quality_within_bound(self) -> None:
        ledger = MethodQualityLedger()
        for index in range(20):
            ledger.add_observation(
                _sample(f"a{index}", 1.0, EvidenceType.OUTCOME, turn=index)
            )
        before = _snap(ledger)
        ledger.add_observation(_sample("outlier", 0.0, EvidenceType.OUTCOME, turn=20))
        after = _snap(ledger)
        total = PRIOR_STRENGTH + before.effective_samples
        self.assertLessEqual(before.quality - after.quality, 1.0 / (total + 1.0) + 1e-5)

    # {
    #   "責務": {"test_self_reported_confidence_does_not_change_quality": "自己申告の信頼度だけでは品質が変わらないことを確かめる"},
    #   "処理": ["同じ値で信頼度だけ変えた2台帳を比べ、品質が同じで校正の差だけ変わることを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_self_reported_confidence_does_not_change_quality(self) -> None:
        low = MethodQualityLedger()
        high = MethodQualityLedger()
        for index in range(5):
            low.add_observation(
                _sample(f"x{index}", 1.0, EvidenceType.OUTCOME, index, confidence=0.1)
            )
            high.add_observation(
                _sample(f"x{index}", 1.0, EvidenceType.OUTCOME, index, confidence=0.9)
            )
        self.assertEqual(_snap(low).quality, _snap(high).quality)
        self.assertNotEqual(_snap(low).calibration_gap, _snap(high).calibration_gap)

    # {
    #   "責務": {"test_incremental_matches_rebuild_and_round_trip": "増分の結果が再構築と保存の往復で一致することを確かめる"},
    #   "処理": ["代理指標と実結果を混ぜて入れ、rebuildの前後と辞書の往復で全区分の結果を比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_incremental_matches_rebuild_and_round_trip(self) -> None:
        ledger = MethodQualityLedger()
        for index in range(12):
            ledger.add_observation(
                _sample(
                    f"m{index}",
                    (index % 3) / 2.0,
                    turn=index,
                    correlation_id=f"g{index % 4}",
                )
            )
        for index in range(0, 12, 2):
            ledger.add_observation(
                _sample(
                    f"m{index}",
                    0.5,
                    EvidenceType.REPLAY_LABEL,
                    turn=index,
                    correlation_id=f"g{index % 4}",
                )
            )
        before = ledger.snapshots()
        ledger.rebuild()
        self.assertEqual(ledger.snapshots(), before)
        restored = MethodQualityLedger.from_dict(ledger.to_dict())
        self.assertEqual(restored.snapshots(), before)
        self.assertEqual(restored.to_dict(), ledger.to_dict())

    # {
    #   "責務": {"test_duplicate_and_conflict_are_handled": "冪等な再投入と、値が違う競合を分けて扱うことを確かめる"},
    #   "処理": ["同じ標本の再投入はDUPLICATE、同じ実結果で値の違うものはCONFLICTになり、結果が変わらないことを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_duplicate_and_conflict_are_handled(self) -> None:
        ledger = MethodQualityLedger()
        ledger.add_observation(_sample("d1", 1.0, EvidenceType.OUTCOME))
        before = _snap(ledger)
        self.assertIs(
            ledger.add_observation(_sample("d1", 1.0, EvidenceType.OUTCOME)),
            AddResult.DUPLICATE,
        )
        self.assertIs(
            ledger.add_observation(_sample("d1", 0.0, EvidenceType.OUTCOME)),
            AddResult.CONFLICT,
        )
        self.assertIs(
            ledger.add_observation(_sample("d1", 0.0, EvidenceType.VERIFIER)),
            AddResult.DUPLICATE,
        )
        self.assertEqual(_snap(ledger), before)
        self.assertEqual(ledger.counters["duplicate"], 2)
        self.assertEqual(ledger.counters["conflict"], 1)

    # {
    #   "責務": {"test_invalid_inputs_are_rejected": "不正な値・ラベル・型を拒否することを確かめる"},
    #   "処理": ["NaN・無限大・bool・範囲外・未知のラベルを渡して ValueError になることを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_invalid_inputs_are_rejected(self) -> None:
        for bad in (float("nan"), float("inf"), True, -0.1, 1.5):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                _sample("bad", bad)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            score_for_label(EvidenceType.OUTCOME, "unknown")
        with self.assertRaises(ValueError):
            _sample("confidence", 0.5, confidence=float("nan"))

    # {
    #   "責務": {"test_game_and_scene_buckets_stay_separate": "ゲームや場面の区分が互いに混ざらないことを確かめる"},
    #   "処理": ["別ゲームの標本を入れ、もう一方の区分の件数と品質が変わらないことを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_game_and_scene_buckets_stay_separate(self) -> None:
        ledger = MethodQualityLedger()
        ledger.add_observation(
            _sample("g1", 1.0, EvidenceType.OUTCOME, game_id="game_a")
        )
        before = _snap(ledger, game_id="game_a")
        ledger.add_observation(
            _sample("g2", 0.0, EvidenceType.OUTCOME, game_id="game_b")
        )
        self.assertEqual(_snap(ledger, game_id="game_a"), before)
        self.assertEqual(len(ledger.snapshots()), 2)

    # {
    #   "責務": {"test_expired_pending_proxies_are_counted": "実結果が届かない代理指標が期限切れとして数えられることを確かめる"},
    #   "処理": ["代理指標を入れ、期限を過ぎた判断の順番で expire_pending を呼び、件数と台帳の状態を確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_expired_pending_proxies_are_counted(self) -> None:
        ledger = MethodQualityLedger()
        ledger.add_observation(_sample("e1", 1.0, turn=0))
        self.assertEqual(ledger.expire_pending(PENDING_TTL_TURNS), 0)
        self.assertEqual(ledger.expire_pending(PENDING_TTL_TURNS + 1), 1)
        self.assertEqual(ledger.counters["expired"], 1)
        self.assertEqual(ledger.snapshots()[0].proxy_count, 0)

    # {
    #   "責務": {"test_bucket_limit_rejects_new_buckets": "区分数の上限で新しい区分を拒否し、件数を数えることを確かめる"},
    #   "処理": ["上限と同じ数の区分を作り、もう1つ入れて拒否されることを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_bucket_limit_rejects_new_buckets(self) -> None:
        ledger = MethodQualityLedger()
        for index in range(MAX_BUCKETS):
            result = ledger.add_observation(
                _sample(f"b{index}", 1.0, EvidenceType.OUTCOME, scene_id=f"s{index}")
            )
            self.assertIs(result, AddResult.ADDED)
        result = ledger.add_observation(
            _sample("overflow", 1.0, EvidenceType.OUTCOME, scene_id="s_over")
        )
        self.assertIs(result, AddResult.REJECTED_BUCKET_LIMIT)
        self.assertEqual(ledger.counters["rejected_bucket_limit"], 1)
        self.assertEqual(len(ledger.snapshots()), MAX_BUCKETS)

    # {
    #   "責務": {"test_sample_and_pending_limits_evict_and_count": "区分内の標本数と保留の上限で古いものを追い出し、件数を数えることを確かめる"},
    #   "処理": ["区分の上限を超える標本を入れて追い出しを確かめ、保留の上限を超える代理指標でも追い出しを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_sample_and_pending_limits_evict_and_count(self) -> None:
        ledger = MethodQualityLedger()
        for index in range(MAX_SAMPLES_PER_BUCKET + 1):
            ledger.add_observation(_sample(f"s{index}", 1.0, turn=index))
        self.assertEqual(ledger.counters["evicted"], 1)
        self.assertEqual(_snap(ledger).proxy_count, MAX_SAMPLES_PER_BUCKET)
        pending_ledger = MethodQualityLedger()
        for index in range(MAX_PENDING + 1):
            pending_ledger.add_observation(
                _sample(f"q{index}", 1.0, turn=index, scene_id=f"p{index % 2}")
            )
        self.assertGreaterEqual(pending_ledger.counters["evicted_pending"], 1)
        self.assertLessEqual(len(pending_ledger._pending), MAX_PENDING)

    # {
    #   "責務": {"test_actual_without_proxy_is_counted": "対応する代理指標のない実結果を件数として数えることを確かめる"},
    #   "処理": ["代理指標なしで実結果を入れ、件数が増え、標本として保存されることを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_actual_without_proxy_is_counted(self) -> None:
        ledger = MethodQualityLedger()
        ledger.add_observation(_sample("r1", 1.0, EvidenceType.REPLAY_LABEL))
        self.assertEqual(ledger.counters["actual_without_proxy"], 1)
        self.assertEqual(_snap(ledger).actual_count, 1)


if __name__ == "__main__":
    unittest.main()
