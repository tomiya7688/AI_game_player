from collections.abc import Callable

from ai_game_player.execution_receipt import ExecutionObservation
from ai_game_player.self_check import SelfCheckMonitor
from ai_game_player.self_check_models import (
    SelfCheckConfig,
    SelfCheckEvent,
    SelfCheckSample,
)


# {
#   "責務": "SelfCheckSessionAdapter: 1 Sessionの実行結果をSelfCheckMonitorへ渡し、履歴を区切る",
#   "フィールド": {
#     "monitor": "有限履歴を持つ検出器",
#     "expected_outcome_provider": "実行結果から期待statusを返す任意の関数",
#     "max_sample_gap_seconds": "この秒数を超えて結果が途切れた場合は履歴を捨てる",
#     "_clock": "monotonic時刻の取得関数",
#     "_last_result": "二重投入を防ぐための直前の実行結果（1件だけ）",
#     "_generation・_scene_id": "履歴を区切る実行世代とScene",
#     "_scene_started・_last_seen": "Scene開始と直前の投入の時刻",
#     "_unidentified": "画面の識別子が無い結果の通し番号"
#   }
# }
class SelfCheckSessionAdapter:
    # {
    #   "責務": "__init__: 検出器と区切りの状態を初期化する",
    #   "処理": ["途切れの上限を検証する", "Monitorと状態を用意する"],
    #   "引数": {"config": "検出設定", "clock": "monotonic時刻の取得関数", "expected_outcome_provider": "期待statusを返す任意の関数", "max_sample_gap_seconds": "履歴を捨てる途切れの秒数"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "途切れの上限が正でない場合"}
    # }
    def __init__(
        self,
        config: SelfCheckConfig | None,
        clock: Callable[[], float],
        expected_outcome_provider: Callable[[ExecutionObservation], str | None]
        | None = None,
        max_sample_gap_seconds: float = 120.0,
    ) -> None:
        if not max_sample_gap_seconds > 0:
            raise ValueError("max sample gap must be positive")
        self.monitor = SelfCheckMonitor(config)
        self.expected_outcome_provider = expected_outcome_provider
        self.max_sample_gap_seconds = max_sample_gap_seconds
        self._clock = clock
        self._last_result: ExecutionObservation | None = None
        self._generation: int | None = None
        self._scene_id: str | None = None
        self._scene_started = 0.0
        self._last_seen = 0.0
        self._unidentified = 0

    # {
    #   "責務": "observe: 実操作1回の結果を一度だけ検出器へ渡し、新しいイベントを返す",
    #   "処理": [
    #     "直前と同じ結果オブジェクトは二重投入として無視する",
    #     "実行世代・Scene・長い途切れで履歴とScene時計を初期化する",
    #     "画面の識別子が無い場合は毎回別の値にして反復と誤認しない",
    #     "Monitorへ1件渡す"
    #   ],
    #   "引数": {"result": "受領記録と対応する操作後のOutcome"},
    #   "戻り値": {"events": "今回新しく成立したイベント"},
    #   "エラー": {"ValueError": "期待statusなどの入力が不正な場合"}
    # }
    def observe(self, result: ExecutionObservation) -> tuple[SelfCheckEvent, ...]:
        if result is self._last_result:
            return ()
        self._last_result = result
        now = self._clock()
        generation = result.receipt.action_generation
        scene_id = result.after_screen_id.strip() or "unknown"
        if (
            generation != self._generation
            or scene_id != self._scene_id
            or now - self._last_seen > self.max_sample_gap_seconds
        ):
            self.monitor.reset()
            self._generation = generation
            self._scene_id = scene_id
            self._scene_started = now
        self._last_seen = now
        signature = result.after_signature
        if not signature.strip():
            self._unidentified += 1
            signature = f"unidentified#{self._unidentified}"
        expected = (
            self.expected_outcome_provider(result)
            if self.expected_outcome_provider is not None
            else None
        )
        return self.monitor.observe(
            SelfCheckSample(
                result.outcome,
                signature,
                expected_outcome=expected,
                scene_id=scene_id,
                scene_elapsed_seconds=max(0.0, now - self._scene_started),
            )
        )
