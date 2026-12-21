"""#555: ContributionAdapter の統合時間(p50/p95)を、軽量環境の再現データで測る。"""

import platform
import statistics
import sys
import time

from ai_game_player.evidence_fusion import FusionPolicy
from ai_game_player.fusion_context import (
    ContributionAdapter,
    FusionScope,
    ocr_method_key,
)
from ai_game_player.method_reliability import (
    MethodReliabilityProfile,
    MethodReliabilityTable,
    TaskCategory,
)
from ai_game_player.models import ScreenObservation

REPEAT = 200


# {
#   "責務": {"build_case": "提供元数と位置数から、決定的な再現データ（観測と信頼度表）を作る"},
#   "処理": ["提供元ごとに宣言値のプロファイルを作る", "位置ごとに全提供元が少しずらした矩形で同じ文字を読んだ結果を並べる"],
#   "引数": {"providers": "提供元の数", "places": "位置の数"},
#   "戻り値": {"tuple": "(信頼度表, 画面観測, 結果件数)"}
# }
def build_case(providers: int, places: int):
    profiles = tuple(
        MethodReliabilityProfile(
            ocr_method_key(f"p{index}", "model", "default"), TaskCategory.TEXT, 0.6
        )
        for index in range(providers)
    )
    results = [
        {
            "text": f"T{place % 7}",
            "bbox": (place * 40 + provider, 10, 30, 20),
            "confidence": 0.5 + (provider % 4) * 0.1,
            "source": f"p{provider}",
            "model": "model",
            "preprocessing": "default",
            "frame_id": "f1",
            "dangerous": False,
        }
        for place in range(places)
        for provider in range(providers)
    ]
    observation = ScreenObservation(
        "screen", 20000, 100, [], {"ocr_results": results, "ocr_provider_status": []}
    )
    return MethodReliabilityTable("t1", profiles), observation, len(results)


# {
#   "責務": {"main": "条件ごとにREPEAT回の統合時間を測り、p50/p95を標準出力へ書く"},
#   "処理": ["条件ごとにアダプターを作り、reportの所要時間をperf_counterで測る", "statistics.quantilesでp50とp95を求める"],
#   "引数": [],
#   "戻り値": {"int": "終了コード0"}
# }
def main() -> int:
    scope = FusionScope("game-a", "scene-a", 1, 1, 1)
    for providers, places in ((1, 8), (2, 4), (4, 64), (16, 16), (1, 256)):
        table, observation, count = build_case(providers, places)
        adapter = ContributionAdapter(table, FusionPolicy("p1"), lambda: scope)
        times = []
        for _ in range(REPEAT):
            start = time.perf_counter()
            report = adapter.report(observation)
            times.append((time.perf_counter() - start) * 1000)
        if report.status != "ok":
            print(f"unexpected status {report.status}", file=sys.stderr)
            return 1
        quantiles = statistics.quantiles(times, n=100)
        print(
            f"results={count} providers={providers} groups={len(report.groups)} "
            f"p50={quantiles[49]:.2f}ms p95={quantiles[94]:.2f}ms"
        )
    print(platform.python_version(), platform.processor())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
