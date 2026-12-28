"""Issue #539: 手法別コスト統計の追加時間を上限いっぱいの状態で測る簡易ベンチマーク。

使い方: PYTHONPATH=src python tools/benchmark_method_cost_stats.py [--repeat N]
出力: 1行のJSON（件数・1件あたりの平均・p50・p95のマイクロ秒）。閾値による合否は付けない。
"""

import argparse
import json
import statistics
import time

from ai_game_player.method_cost_stats import (
    MAX_BUCKETS,
    MAX_WINDOW,
    CostBucketKey,
    CostObservation,
    CostStatsTable,
    StartState,
)
from ai_game_player.method_reliability import MethodKey, TaskCategory


# {
#   "責務": {"_fake_clock": "時計の注入に使う固定の時刻を返す"},
#   "処理": ["常に0.0を返す（時間の変化は測定対象にしない）"],
#   "引数": {},
#   "戻り値": {"float": "0.0"}
# }
def _fake_clock() -> float:
    return 0.0


# {
#   "責務": {"_fill_table": "上限いっぱい（鍵の数・各窓の件数）まで観測を入れた表を作る"},
#   "処理": [
#     "鍵を MAX_BUCKETS 個作り、各鍵に MAX_WINDOW 件の観測を入れる",
#     "作った表と、次に入れる観測の鍵を返す"
#   ],
#   "引数": {},
#   "戻り値": {"tuple[CostStatsTable, CostBucketKey]": "満杯の表と既存の鍵"}
# }
def _fill_table() -> tuple[CostStatsTable, CostBucketKey]:
    table = CostStatsTable(_fake_clock)
    first_key: CostBucketKey | None = None
    for index in range(MAX_BUCKETS):
        method = MethodKey(f"method{index}", "v1", "local", "tess", None)
        key = CostBucketKey(
            method, TaskCategory.TEXT, "stage1", "gpu-a", StartState.WARM
        )
        if first_key is None:
            first_key = key
        for sample in range(MAX_WINDOW):
            table.record(
                CostObservation(key=key, wall_ms=float(sample + 1), queue_wait_ms=1.0)
            )
    assert first_key is not None
    return table, first_key


# {
#   "責務": {"main": "追加と推定の時間を測り、JSONで出す"},
#   "処理": [
#     "満杯の表に、同じ鍵への観測を繰り返し入れて1件あたりの時間（マイクロ秒）を測る",
#     "推定の時間も同じ方法で測る",
#     "件数と、平均・p50・p95を1行のJSONで標準出力に書く"
#   ],
#   "引数": {"argv": "コマンドライン引数（--repeat で繰り返し回数）"},
#   "戻り値": {"int": "終了コード（0）"}
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="手法別コスト統計の追加時間を測る")
    parser.add_argument("--repeat", type=int, default=2000)
    args = parser.parse_args(argv)
    table, key = _fill_table()
    record_us: list[float] = []
    estimate_us: list[float] = []
    for _ in range(args.repeat):
        observation = CostObservation(key=key, wall_ms=12.5, queue_wait_ms=0.5)
        start = time.perf_counter()
        table.record(observation)
        record_us.append((time.perf_counter() - start) * 1_000_000)
        start = time.perf_counter()
        table.estimate(key)
        estimate_us.append((time.perf_counter() - start) * 1_000_000)
    report = {
        "buckets": table.bucket_count(),
        "window": MAX_WINDOW,
        "repeat": args.repeat,
        "record_us": _summary(record_us),
        "estimate_us": _summary(estimate_us),
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


# {
#   "責務": {"_summary": "時間の列から平均・p50・p95を求める"},
#   "処理": ["平均、中央値、95パーセンタイルを小数3桁に丸めて辞書にする"],
#   "引数": {"values": "時間の列（マイクロ秒）"},
#   "戻り値": {"dict[str, float]": "平均・p50・p95"}
# }
def _summary(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    p95_index = min(len(ordered) - 1, int(0.95 * len(ordered)))
    return {
        "mean": round(statistics.fmean(values), 3),
        "p50": round(statistics.median(ordered), 3),
        "p95": round(ordered[p95_index], 3),
    }


if __name__ == "__main__":
    raise SystemExit(main())
