"""意味リスク判定の誤判定数と処理時間を、認識fixtureで測る（Issue #504）。"""

import json
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_game_player.action_safety import ActionSafetyEvaluator, SafetyStatus  # noqa: E402
from ai_game_player.models import ActionCandidate, ScreenObservation  # noqa: E402
from ai_game_player.semantic_risk import RiskSignal, SemanticRiskAdapter  # noqa: E402

ROUNDS = 500


# {
#   "責務": "ImmediateEscalator: 呼び出しの追加時間だけを測るための、即時に返す検証器",
#   "フィールド": []
# }
class ImmediateEscalator:
    # {
    #   "責務": "assess: 固定の安全signalを返す",
    #   "処理": ["1件のbenign signalを作る"],
    #   "引数": ["candidate: 対象候補", "observation: 現在の画面"],
    #   "戻り値": ["tuple[RiskSignal, ...]: benign 1件"]
    # }
    def assess(self, candidate, observation):
        return (RiskSignal("benign", "verifier", 0.95, "benchmark"),)


# {
#   "責務": "measure: 全ケースを繰り返し評価し、p50とp95をミリ秒で返す",
#   "処理": ["1評価ごとの時間を測り、並べ替えて分位点を取る"],
#   "引数": ["evaluator: 評価器", "labels: 評価する表示の一覧", "lines: 画面の文字の行数"],
#   "戻り値": ["dict[str, float]: p50_msとp95_ms"]
# }
def measure(
    evaluator: ActionSafetyEvaluator, labels: list[str], lines: int = 3
) -> dict[str, float]:
    observation = ScreenObservation(
        "screen", 200, 120, ocr_text=(["Continue", "Options", "設定"] * lines)[:lines]
    )
    candidates = [
        ActionCandidate("target", "click", label, 50, 40, 0.9) for label in labels
    ]
    samples = []
    for _ in range(ROUNDS):
        for candidate in candidates:
            start = time.perf_counter()
            evaluator.evaluate(observation, candidate)
            samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return {
        "p50_ms": round(samples[len(samples) // 2], 4),
        "p95_ms": round(samples[int(len(samples) * 0.95)], 4),
    }


# {
#   "責務": "main: fixtureの誤判定数と、検証器の有無での処理時間をJSONで出力する",
#   "処理": ["FALSE SAFEとFALSE BLOCKを数える", "全ケースと不明ケースの時間を測る"],
#   "引数": [],
#   "戻り値": ["int: 誤判定が無ければ0、あれば1"]
# }
def main() -> int:
    cases = json.loads(
        (ROOT / "tests/fixtures/semantic_risk_cases.json").read_text(encoding="utf-8")
    )
    evaluator = ActionSafetyEvaluator()
    statuses = [
        (
            case["expected"],
            evaluator.evaluate(
                ScreenObservation("screen", 200, 120, ocr_text=case.get("ocr", [])),
                ActionCandidate("target", "click", case["label"], 50, 40),
            ).status,
        )
        for case in cases
    ]
    false_safe = sum(
        expected == "verify" and status == SafetyStatus.SAFE
        for expected, status in statuses
    )
    false_block = sum(
        expected == "safe" and status != SafetyStatus.SAFE
        for expected, status in statuses
    )
    escalating = ActionSafetyEvaluator(
        semantic_adapter=SemanticRiskAdapter(escalator=ImmediateEscalator())
    )
    unknown = ["", "★", "删除存档"]
    report = {
        "python": platform.python_version(),
        "cases": len(cases),
        "false_safe": false_safe,
        "false_block": false_block,
        "rules_only_all": measure(evaluator, [case["label"] for case in cases]),
        "rules_only_unknown": measure(evaluator, unknown),
        "with_immediate_escalator_unknown": measure(escalating, unknown),
        "rules_only_50_ocr_lines": measure(evaluator, ["Continue"], lines=50),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if false_safe or false_block else 0


if __name__ == "__main__":
    raise SystemExit(main())
