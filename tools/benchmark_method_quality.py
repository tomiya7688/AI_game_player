"""CPUだけで手法品質台帳の追加・補正・保存の時間と保存量を計測する（Issue #540）。

上限いっぱいの台帳に対して、代理指標の追加と実結果の補正を繰り返し、
p50/p95（マイクロ秒）と保存辞書の大きさをJSONで出力する。
"""

import argparse
import json
import platform
import statistics
import sys
import time

from ai_game_player.method_quality import (
    MAX_BUCKETS,
    MAX_SAMPLES_PER_BUCKET,
    EvidenceType,
    MethodQualityLedger,
    QualitySample,
)
from ai_game_player.method_reliability import MethodKey, TaskCategory


# {
#   "責務": {"_build_full_ledger": "上限いっぱいの台帳を作る"},
#   "処理": ["区分数と区分内の件数を上限まで埋め、代理指標を入れる"],
#   "引数": {"ledger": "投入先の台帳"},
#   "戻り値": {"int": "投入した件数"}
# }
def _build_full_ledger(ledger: MethodQualityLedger) -> int:
    count = 0
    for bucket in range(MAX_BUCKETS):
        for index in range(MAX_SAMPLES_PER_BUCKET):
            ledger.add_observation(
                QualitySample(
                    sample_id=f"fill_{bucket}_{index}",
                    method=MethodKey("ocr", "v1", "local", None, None),
                    task=TaskCategory.SCENE,
                    game_id="bench_game",
                    scene_id=f"scene_{bucket}",
                    evidence_type=EvidenceType.VERIFIER,
                    value=(index % 10) / 10.0,
                    turn=index,
                )
            )
            count += 1
    return count


# {
#   "責務": {"_percentile": "昇順の値から百分位を取り出す"},
#   "処理": ["統計の分位点で指定の百分位を返す"],
#   "引数": {"values": "計測値の列", "percent": "百分位"},
#   "戻り値": {"float": "百分位の値"}
# }
def _percentile(values: list[float], percent: int) -> float:
    if len(values) == 1:
        return values[0]
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return cuts[percent - 1]


# {
#   "責務": {"main": "計測を実行しJSONを標準出力へ出す"},
#   "処理": ["上限いっぱいの台帳に代理指標の追加と実結果の補正を交互に入れ、時間を測る"],
#   "引数": {"argv": "コマンドライン引数"},
#   "戻り値": {"int": "終了コード"}
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--operations", type=int, default=2000)
    args = parser.parse_args(argv)
    ledger = MethodQualityLedger()
    _build_full_ledger(ledger)
    durations_us: list[float] = []
    for index in range(args.operations):
        scene = f"scene_{index % MAX_BUCKETS}"
        if index % 2 == 0:
            sample = QualitySample(
                sample_id=f"bench_p_{index}",
                method=MethodKey("ocr", "v1", "local", None, None),
                task=TaskCategory.SCENE,
                game_id="bench_game",
                scene_id=scene,
                evidence_type=EvidenceType.VERIFIER,
                value=0.8,
                turn=index + MAX_SAMPLES_PER_BUCKET,
            )
        else:
            sample = QualitySample(
                sample_id=f"bench_p_{index - 1}",
                method=MethodKey("ocr", "v1", "local", None, None),
                task=TaskCategory.SCENE,
                game_id="bench_game",
                scene_id=f"scene_{(index - 1) % MAX_BUCKETS}",
                evidence_type=EvidenceType.OUTCOME,
                value=0.0,
                turn=index - 1 + MAX_SAMPLES_PER_BUCKET,
            )
        started = time.perf_counter()
        ledger.add_observation(sample)
        durations_us.append((time.perf_counter() - started) * 1_000_000)
    stored = len(ledger.to_dict()["buckets"])  # type: ignore[arg-type]
    result = {
        "schema": "benchmark-method-quality/v1",
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "operations": args.operations,
        "p50_us": round(_percentile(durations_us, 50), 2),
        "p95_us": round(_percentile(durations_us, 95), 2),
        "buckets": stored,
        "max_samples_per_bucket": MAX_SAMPLES_PER_BUCKET,
        "counters": dict(ledger.counters),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
