from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.frame_stream import FrameCapture
from ai_game_player.screen_capture import ScreenFrame
from dataclasses import replace
from uuid import uuid4


# {
#   "責務": {
#     "CapturedObservationSource": "一つの実capture sourceから認識結果と新Frame参照を生成する"
#   },
#   "フィールド": {
#     "capture_device": "実取得",
#     "analyzer": "認識",
#     "screen_id": "対象表示",
#     "_source_id": "このcapture instance内のscope",
#     "_sequence": "取得順序",
#     "_last": "直近のframe_idと画素"
#   }
# }
class CapturedObservationSource:
    # {
    #   "責務": "実capture deviceとsource識別子を固定する",
    #   "処理": [
    #     "Frameを捏造せず取得順序0で開始する"
    #   ],
    #   "引数": {
    #     "capture": "取得元",
    #     "screen_id": "観測対象名"
    #   },
    #   "戻り値": []
    # }
    def __init__(self, capture: FrameCapture, screen_id: str = "screen") -> None:
        self.capture_device = capture
        self.analyzer = FrameAnalyzer()
        self.screen_id = screen_id
        self._source_id = "capture." + uuid4().hex
        self._sequence = 0
        self._last: tuple[str, ScreenFrame] | None = None

    # {
    #   "責務": "実Frameを一回取得し同じ画素から観測を作る",
    #   "処理": [
    #     "元capture時刻とsource識別をmetadataへ残す",
    #     "frame_forのために直近の画素を保持する"
    #   ],
    #   "引数": [],
    #   "戻り値": {
    #     "tuple": "観測と設定候補無しの一覧"
    #   }
    # }
    def read(self) -> tuple[ScreenObservation, list[ActionCandidate]]:
        frame = self.capture_device.capture()
        observation = self.analyzer.analyze(frame, self.screen_id)
        self._sequence += 1
        frame_id = f"{self._source_id}:0:{self._sequence}"
        self._last = (frame_id, frame)
        return replace(
            observation,
            features={
                **observation.features,
                "capture_metadata": {
                    "source_id": self._source_id,
                    "frame_id": frame_id,
                    "source_generation": 0,
                    "monotonic_ns": round(frame.captured_at * 1_000_000_000),
                },
            },
        ), []

    # {
    #   "責務": "frame_for: 指定の観測を作った画素を返す。",
    #   "処理": ["観測のframe_idが直近の取得と一致する時だけ画素を返す"],
    #   "引数": {"observation": "このsourceが返した観測"},
    #   "戻り値": {"ScreenFrame | None": "一致する画素。古い観測や他のsourceの観測はNone"}
    # }
    def frame_for(self, observation: ScreenObservation) -> ScreenFrame | None:
        metadata = observation.features.get("capture_metadata")
        if self._last is None or not isinstance(metadata, dict):
            return None
        frame_id, frame = self._last
        return frame if metadata.get("frame_id") == frame_id else None

    # {
    #   責務: [read_fresh: cached観測を反復せず同じcapture deviceから実Frameを再取得する]
    #   処理: [通常のsensor取得を一度だけ呼ぶ] 引数: [なし]
    #   戻り値: [tuple: 新しい観測と候補。取得時刻も進まなければ利用側が拒否する]
    # }
    def read_fresh(self) -> tuple[ScreenObservation, list[ActionCandidate]]:
        return self.read()
