"""Issue #539の手法別コスト統計の単体テスト。"""

import unittest

from ai_game_player.method_cost_stats import (
    MAX_BUCKETS,
    MAX_WINDOW,
    MIN_SAMPLES,
    OUTLIER_FACTOR,
    REJECTED_BUCKET_LIMIT,
    RECORDED,
    CostBucketKey,
    CostObservation,
    CostPrior,
    CostStatsTable,
    MetricTrack,
    StartState,
)
from ai_game_player.method_reliability import MethodKey, TaskCategory


# {
#   "責務": {"FakeClock": "テスト用の時計。値を外から進める"},
#   "フィールド": {"now": "現在の時刻（秒）"}
# }
class FakeClock:
    # {
    #   "責務": {"__init__": "時刻0で時計を作る"},
    #   "処理": ["現在の時刻を0にする"],
    #   "引数": {"self": "作成中の時計"},
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.now = 0.0

    # {
    #   "責務": {"__call__": "現在の時刻を返す"},
    #   "処理": ["保持している時刻を返す"],
    #   "引数": {"self": "時計"},
    #   "戻り値": {"float": "現在の時刻（秒）"}
    # }
    def __call__(self) -> float:
        return self.now


# {
#   "責務": {"_key": "テスト用の鍵を作る"},
#   "処理": ["既定の値に引数で指定された項目だけを上書きした鍵を返す"],
#   "引数": {
#     "method_id": "手法ID", "version": "手法の版", "source": "提供元",
#     "model": "バックエンドのモデル", "hardware": "ハードウェア", "scene": "場面",
#     "state": "起動状態"
#   },
#   "戻り値": {"CostBucketKey": "統計の鍵"}
# }
def _key(
    method_id: str = "ocr",
    version: str = "v1",
    source: str = "local",
    model: str | None = "tess",
    hardware: str = "gpu-a",
    scene: str = "stage1",
    state: StartState = StartState.WARM,
) -> CostBucketKey:
    method = MethodKey(method_id, version, source, model, None)
    return CostBucketKey(method, TaskCategory.TEXT, scene, hardware, state)


# {
#   "責務": {"_obs": "テスト用の観測を作る"},
#   "処理": ["鍵と、指定された待ち時間・実行時間だけを持つ観測を返す"],
#   "引数": {"key": "鍵", "wall": "実行時間（ミリ秒）", "queue": "待ち時間（ミリ秒）", "timed_out": "タイムアウトか", "failed": "失敗か"},
#   "戻り値": {"CostObservation": "観測"}
# }
def _obs(
    key: CostBucketKey,
    wall: float | None = 10.0,
    queue: float | None = 1.0,
    timed_out: bool = False,
    failed: bool = False,
) -> CostObservation:
    return CostObservation(
        key=key,
        wall_ms=wall,
        queue_wait_ms=queue,
        timed_out=timed_out,
        failed=failed,
    )


# {
#   "責務": {"CostStatsTableTest": "手法別コスト統計の振る舞いを確かめる"},
#   "フィールド": {}
# }
class CostStatsTableTest(unittest.TestCase):
    # {
    #   "責務": {"test_same_method_split_by_hardware_scene_version": "ハードウェア・場面・版が違えば別の鍵として数える"},
    #   "処理": ["同じ手法で一部だけ違う4つの鍵に観測を入れ、それぞれ件数が1になることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_same_method_split_by_hardware_scene_version(self) -> None:
        table = CostStatsTable(FakeClock())
        keys = [
            _key(),
            _key(hardware="cpu"),
            _key(scene="stage2"),
            _key(version="v2"),
        ]
        for key in keys:
            self.assertEqual(table.record(_obs(key)), RECORDED)
        self.assertEqual(table.bucket_count(), 4)
        for key in keys:
            self.assertEqual(table.estimate(key).observation_count, 1)

    # {
    #   "責務": {"test_cold_and_warm_are_separate": "cold と warm は別の鍵として数える"},
    #   "処理": ["cold に観測を入れ、warm の推定が未知のままであることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_cold_and_warm_are_separate(self) -> None:
        table = CostStatsTable(FakeClock())
        cold = _key(state=StartState.COLD)
        warm = _key(state=StartState.WARM)
        table.record(_obs(cold))
        self.assertEqual(table.estimate(cold).observation_count, 1)
        estimate = table.estimate(warm)
        self.assertEqual(estimate.observation_count, 0)
        self.assertEqual(estimate.metrics["wall_ms"].source, "unknown")

    # {
    #   "責務": {"test_prior_is_used_only_while_samples_are_few": "事前値は少数の時に出どころprior、実測が足りると online に変わる"},
    #   "処理": [
    #     "事前値を登録し、実測0件で prior が返ることを確かめる",
    #     "実測を MIN_SAMPLES 件入れ、online に変わり分位点が出ることを確かめる",
    #     "事前値は実測の EWMA に混ざらないことを確かめる"
    #   ],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_prior_is_used_only_while_samples_are_few(self) -> None:
        clock = FakeClock()
        table = CostStatsTable(clock)
        key = _key()
        prior = CostPrior({"wall_ms": 50.0}, "probe-1", expires_at=100.0)
        self.assertTrue(table.set_prior(key, prior))

        summary = table.estimate(key).metrics["wall_ms"]
        self.assertEqual(
            (summary.source, summary.ewma, summary.p50), ("prior", 50.0, None)
        )
        self.assertEqual(summary.online_count, 0)

        for _ in range(MIN_SAMPLES):
            table.record(_obs(key, wall=10.0))
        summary = table.estimate(key).metrics["wall_ms"]
        self.assertEqual(summary.source, "online")
        self.assertEqual(summary.p50, 10.0)
        self.assertEqual(summary.online_ewma, 10.0)

    # {
    #   "責務": {"test_prior_wins_below_min_samples_and_reports_online_separately": "実測が5件未満で事前値があれば prior を返し、実測は別欄に残す"},
    #   "処理": ["実測を1件から4件入れた時、出どころが prior、EWMA が事前値、online_count が実測件数になることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_prior_wins_below_min_samples_and_reports_online_separately(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        table.set_prior(key, CostPrior({"wall_ms": 50.0}, "probe-1", expires_at=100.0))
        for count in range(1, MIN_SAMPLES):
            table.record(_obs(key, wall=10.0))
            summary = table.estimate(key).metrics["wall_ms"]
            self.assertEqual(
                (summary.source, summary.ewma, summary.p50), ("prior", 50.0, None)
            )
            self.assertEqual((summary.online_count, summary.online_ewma), (count, 10.0))

    # {
    #   "責務": {"test_no_clipping_below_min_samples": "件数5件未満の急変は切り詰めない"},
    #   "処理": ["同じ値を4件入れた後に大きな値を入れ、切り詰めの件数が0で EWMA が生の値に寄ることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_no_clipping_below_min_samples(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        for _ in range(MIN_SAMPLES - 1):
            table.record(_obs(key, wall=10.0))
        table.record(_obs(key, wall=1_000.0))
        self.assertEqual(table.counters()["clipped"], 0)
        self.assertAlmostEqual(
            table.estimate(key).metrics["wall_ms"].ewma, 10.0 + 0.2 * 990.0
        )

    # {
    #   "責務": {"test_prior_values_are_read_only": "事前値の項目は外から書き換えられない"},
    #   "処理": ["事前値の辞書へ代入すると TypeError になり、元の値を渡した辞書の変更も反映されないことを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_prior_values_are_read_only(self) -> None:
        source = {"wall_ms": 5.0}
        prior = CostPrior(source, "probe-1", expires_at=10.0)
        with self.assertRaises(TypeError):
            prior.values["wall_ms"] = 99.0  # type: ignore[index]
        source["wall_ms"] = 77.0
        self.assertEqual(prior.values["wall_ms"], 5.0)

    # {
    #   "責務": {"test_percentile_rejects_out_of_range_percent": "分位点の引数が1〜100の整数以外なら拒否する"},
    #   "処理": ["0、101、小数、bool を渡して ValueError、50 と 100 は通ることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_percentile_rejects_out_of_range_percent(self) -> None:
        track = MetricTrack(keep_window=True)
        for value in range(1, MIN_SAMPLES + 1):
            track.add(float(value), clip=True)
        for bad in (0, 101, 50.0, True):
            with self.assertRaises(ValueError):
                track.percentile(bad)  # type: ignore[arg-type]
        self.assertEqual(track.percentile(100), 5.0)
        self.assertEqual(track.percentile(50), 3.0)

    # {
    #   "責務": {"test_sample_count_boundaries": "件数0・4・5の境界で、分位点と出どころが切り替わる"},
    #   "処理": ["実測を0件、4件、5件入れた時の p50 と出どころを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_sample_count_boundaries(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        self.assertEqual(table.estimate(key).metrics["wall_ms"].source, "unknown")
        for count in range(1, MIN_SAMPLES + 1):
            table.record(_obs(key, wall=float(count)))
            summary = table.estimate(key).metrics["wall_ms"]
            if count < MIN_SAMPLES:
                self.assertEqual((summary.source, summary.p50), ("online", None))
            else:
                self.assertEqual((summary.source, summary.p50), ("online", 3.0))

    # {
    #   "責務": {"test_expired_prior_is_dropped_by_injected_clock": "注入した時計で事前値の期限切れを判定し、取り除く"},
    #   "処理": ["期限の直前は有効、期限の時刻で無効になり、件数が数えられることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_expired_prior_is_dropped_by_injected_clock(self) -> None:
        clock = FakeClock()
        table = CostStatsTable(clock)
        key = _key()
        table.set_prior(key, CostPrior({"wall_ms": 50.0}, "probe-1", expires_at=100.0))
        clock.now = 99.9
        self.assertEqual(table.estimate(key).metrics["wall_ms"].source, "prior")
        clock.now = 100.0
        self.assertEqual(table.estimate(key).metrics["wall_ms"].source, "unknown")
        self.assertEqual(table.counters()["expired_prior"], 1)

    # {
    #   "責務": {"test_invalidate_prior_removes_it": "無効化で事前値が消える"},
    #   "処理": ["事前値を登録して消し、二度目の無効化が偽を返すことを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_invalidate_prior_removes_it(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        table.set_prior(key, CostPrior({"wall_ms": 5.0}, "probe-1", expires_at=10.0))
        self.assertTrue(table.invalidate_prior(key))
        self.assertFalse(table.invalidate_prior(key))
        self.assertEqual(table.estimate(key).metrics["wall_ms"].source, "unknown")

    # {
    #   "責務": {"test_single_outlier_is_clipped_in_ewma_only": "1件の外れ値はEWMAで切り詰められ、分位点の窓には生の値が残る"},
    #   "処理": [
    #     "同じ値を MIN_SAMPLES 件入れ、その後に大きな外れ値を1件入れる",
    #     "EWMA は OUTLIER_FACTOR 倍の上限を超えず、p95 は外れ値を示すことを確かめる",
    #     "切り詰めの件数が1になることを確かめる"
    #   ],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_single_outlier_is_clipped_in_ewma_only(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        for _ in range(MIN_SAMPLES):
            table.record(_obs(key, wall=10.0))
        table.record(_obs(key, wall=10_000.0))
        summary = table.estimate(key).metrics["wall_ms"]
        self.assertLessEqual(
            summary.ewma, 10.0 + 0.2 * (10.0 * OUTLIER_FACTOR - 10.0) + 1e-9
        )
        self.assertEqual(summary.p95, 10_000.0)
        self.assertEqual(table.counters()["clipped"], 1)

    # {
    #   "責務": {"test_window_is_bounded": "直近窓は MAX_WINDOW 件に収まり、古い値が捨てられる"},
    #   "処理": ["MAX_WINDOW の2倍の件数を入れ、p50 が新しい値の範囲になることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_window_is_bounded(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        for value in range(1, 2 * MAX_WINDOW + 1):
            table.record(_obs(key, wall=float(value)))
        summary = table.estimate(key).metrics["wall_ms"]
        self.assertGreater(summary.p50, MAX_WINDOW)
        self.assertEqual(summary.online_count, 2 * MAX_WINDOW)

    # {
    #   "責務": {"test_timeout_excludes_wall_time_but_counts_rate": "タイムアウトの wall_ms は統計に入れず、率だけ数える"},
    #   "処理": ["タイムアウトの観測を入れ、wall_ms の件数が0のままで timeout_rate が1になることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_timeout_excludes_wall_time_but_counts_rate(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        table.record(_obs(key, wall=9_999.0, timed_out=True))
        estimate = table.estimate(key)
        self.assertEqual(estimate.metrics["wall_ms"].online_count, 0)
        self.assertEqual(estimate.timeout_rate, 1.0)
        self.assertEqual(estimate.failure_rate, 0.0)

    # {
    #   "責務": {"test_failure_rate_and_unknown_fields": "失敗率を数え、None の項目は更新しない"},
    #   "処理": ["失敗の観測と、待ち時間だけ不明の観測を入れ、件数と率を確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_failure_rate_and_unknown_fields(self) -> None:
        table = CostStatsTable(FakeClock())
        key = _key()
        table.record(_obs(key, wall=None, queue=4.0, failed=True))
        table.record(_obs(key, wall=20.0, queue=None))
        estimate = table.estimate(key)
        self.assertEqual(estimate.metrics["wall_ms"].online_count, 1)
        self.assertEqual(estimate.metrics["queue_wait_ms"].online_count, 1)
        # 1件目は失敗（1.0）、2件目は成功（0.0）。EWMA は 1.0 + 0.2 × (0.0 − 1.0) = 0.8
        self.assertAlmostEqual(estimate.failure_rate, 0.8)

    # {
    #   "責務": {"test_bucket_limit_is_rejected_and_counted": "鍵の上限を超えた新しい鍵を拒否し、件数を数える"},
    #   "処理": ["上限いっぱいまで鍵を入れ、次の鍵が拒否されて件数が増えることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_bucket_limit_is_rejected_and_counted(self) -> None:
        table = CostStatsTable(FakeClock())
        for index in range(MAX_BUCKETS):
            self.assertEqual(table.record(_obs(_key(method_id=f"m{index}"))), RECORDED)
        self.assertEqual(
            table.record(_obs(_key(method_id="overflow"))), REJECTED_BUCKET_LIMIT
        )
        self.assertEqual(table.bucket_count(), MAX_BUCKETS)
        self.assertEqual(table.counters()["rejected_bucket_limit"], 1)

    # {
    #   "責務": {"test_invalid_inputs_are_rejected": "NaN・負数・bool・不正な識別子・不正な時計を拒否する"},
    #   "処理": ["不正な値の観測・事前値・鍵・時計をそれぞれ生成し、ValueError になることを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_invalid_inputs_are_rejected(self) -> None:
        key = _key()
        with self.assertRaises(ValueError):
            CostObservation(key=key, wall_ms=float("nan"))
        with self.assertRaises(ValueError):
            CostObservation(key=key, ram_mb=-1.0)
        with self.assertRaises(ValueError):
            CostObservation(key=key, cpu_ms=True)
        with self.assertRaises(ValueError):
            CostObservation(key=key, timed_out=1)
        with self.assertRaises(ValueError):
            _key(scene="Bad Scene")
        with self.assertRaises(ValueError):
            _key(hardware="sk-secret")
        with self.assertRaises(ValueError):
            CostPrior({"unknown_metric": 1.0}, "probe-1", expires_at=1.0)
        with self.assertRaises(ValueError):
            CostPrior({"wall_ms": float("inf")}, "probe-1", expires_at=1.0)
        table = CostStatsTable(lambda: float("nan"))
        with self.assertRaises(ValueError):
            table.estimate(key)

    # {
    #   "責務": {"test_estimate_is_deterministic_for_same_input": "同じ観測の列なら同じ推定になる"},
    #   "処理": ["同じ観測列を2つの表に入れ、推定が一致することを確かめる"],
    #   "引数": {"self": "テスト"},
    #   "戻り値": []
    # }
    def test_estimate_is_deterministic_for_same_input(self) -> None:
        key = _key()
        values = [3.0, 7.0, 5.0, 9.0, 4.0, 6.0]
        estimates = []
        for _ in range(2):
            table = CostStatsTable(FakeClock())
            for value in values:
                table.record(_obs(key, wall=value))
            estimates.append(table.estimate(key))
        self.assertEqual(estimates[0], estimates[1])


if __name__ == "__main__":
    unittest.main()
