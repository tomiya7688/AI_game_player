from collections.abc import Callable
from dataclasses import replace
from math import isfinite
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from ai_game_player.capture_geometry import crop_screen_frame
from ai_game_player.capture_region import CaptureRegion
from ai_game_player.live_ocr_fusion import LiveOcrFusionConfig, SessionOcrFusionAdapter
from ai_game_player.models import ScreenObservation
from ai_game_player.screen_capture import ScreenFrame, WindowsScreenCapture
from ai_game_player.shared_frame_producer import (
    FrameDeliveryMode,
    FramePacket,
    FrameProducerError,
    FrameSubscriber,
    SharedFrameProducer,
)

if TYPE_CHECKING:
    from ai_game_player.runtime.frame_preprocess_selection import (
        FramePreprocessorSelection,
        FramePreprocessPolicy,
    )
    from ai_game_player.runtime.native import NativeLoadResult

DEFAULT_FRAME_CAPTURE_INTERVAL_SECONDS = 1 / 15
DEFAULT_FRAME_WAIT_TIMEOUT_SECONDS = 2.0
DEFAULT_MAXIMUM_FRAME_AGE_SECONDS = 1.0
NANOSECONDS_PER_SECOND = 1_000_000_000


# {
#   責務: [WindowCaptureSource: 1つのWindows window handleからSharedFrameProducerが使う画面frameを取得する]
#   フィールド: [capture_frame: OSまたはfake capture関数, window_handle: このsourceが取得する対象window]
# }
class WindowCaptureSource:
    # {
    #   責務: [__init__: 対象windowと差替え可能なcapture関数を保持する]
    #   引数: [capture_frame: window handleを受け取りScreenFrameを返すcapture関数, window_handle: frameを取得する対象window。Noneはdesktop]
    #   戻り値: []
    # }
    def __init__(
        self,
        capture_frame: Callable[[int | None], ScreenFrame],
        window_handle: int | None,
    ) -> None:
        self._capture_frame = capture_frame
        self.window_handle = window_handle

    # {
    #   責務: [capture: SharedFrameProducerへ次の対象window frameを同期取得して返す]
    #   戻り値: [ScreenFrame: BGRA画像とcapture時のmonotonic時刻を持つframe]
    # }
    def capture(self) -> ScreenFrame:
        return self._capture_frame(self.window_handle)


# {
#   責務: [FrameAnalyzerFactory: OCR設定を持つ画面frame解析器を生成する境界]
# }
class FrameAnalyzerFactory(Protocol):
    # {
    #   責務: [__call__: OCR recognizerを受け取りframe analyzerを生成する]
    #   処理: [Windows capture frameをObservationへ変換するAnalyzerを返す]
    #   引数: [ocr_recognizer: Analyzerが文字認識に使うoptional recognizer]
    #   戻り値: [FrameAnalyzer: analyze(frame, screen_id)を提供する解析器]
    # }
    def __call__(self, ocr_recognizer: object | None) -> "FrameAnalyzer": ...


# {
#   責務: [FrameAnalyzer: capture frameを画面状態へ変換する契約]
# }
class FrameAnalyzer(Protocol):
    # {
    #   責務: [analyze: frameの画面内容とOCR textをObservationへ変換する]
    #   処理: [呼び出し元が指定したscreen IDを変換後のObservationへ付ける]
    #   引数: [frame: Windows capture backendが取得した画面, screen_id: Observationの識別名]
    #   戻り値: [ScreenObservation: frameから生成した画面状態]
    # }
    def analyze(self, frame: ScreenFrame, screen_id: str) -> ScreenObservation: ...


# {
#   責務: [LiveObservationService: ROI設定に従うbounded shared frame streamから選択画面を解析し、capture根拠付きObservationを返す]
#   フィールド: [capture_frame: 対象windowからraw frameを取得する関数, capture_region: 現在source generationに使うROI設定, _windows_capture: default Windows backendとWGC resource lifetime, analyzer_factory/ocr_factory: frame解析依存, producer/subscriber: Capture cadenceをObservation samplingから分離する共有stream, _ocr_fusion_config: 融合OCRの設定（fusedの時だけSession寿命のAdapterとAnalyzerを保持する）, _fused_adapter: 融合時に1回だけ作るSession資源のAdapter（Analyzer生成に失敗しても保持する）, _fused_analyzer: Adapterから1回だけ作るAnalyzer]
# }
class LiveObservationService:
    # {
    #   責務: [__init__: 差替え可能なcapture・frame analyzer・OCR依存、ROI設定、bounded frame streamの時間条件を初期化する]
    #   処理: [未指定capture依存では1つのWindowsScreenCaptureへcapture regionを設定し、WGC sessionを再利用する。cadenceとfreshness上限も検証する]
    #   引数: [capture_frame: window handleからScreenFrameを取得する関数, analyzer_factory: OCR依存からanalyzerを作る関数, ocr_factory: optional OCR recognizerを作る関数, capture_region: 各frameに適用するscreen/window ROI, capture_interval_seconds: producerがcaptureを繰り返す間隔, frame_wait_timeout_seconds: consumerがframeを待つ上限, maximum_frame_age_seconds: Observationに利用できるframeの最大経過時間, ocr_fusion_config: 融合OCRの設定。Noneまたはsingleは従来の単一OCR経路]
    #   戻り値: []
    # }
    def __init__(
        self,
        capture_frame: Callable[[int | None], ScreenFrame] | None = None,
        analyzer_factory: Callable[[object | None], FrameAnalyzer] | None = None,
        ocr_factory: Callable[[], object | None] | None = None,
        *,
        capture_region: CaptureRegion | None = None,
        capture_interval_seconds: float = DEFAULT_FRAME_CAPTURE_INTERVAL_SECONDS,
        frame_wait_timeout_seconds: float = DEFAULT_FRAME_WAIT_TIMEOUT_SECONDS,
        maximum_frame_age_seconds: float = DEFAULT_MAXIMUM_FRAME_AGE_SECONDS,
        frame_preprocess_policy: "FramePreprocessPolicy | str | None" = None,
        frame_preprocess_discover: "Callable[[], NativeLoadResult] | None" = None,
        ocr_fusion_config: LiveOcrFusionConfig | None = None,
    ) -> None:
        for value, field_name in (
            (capture_interval_seconds, "capture_interval_seconds"),
            (frame_wait_timeout_seconds, "frame_wait_timeout_seconds"),
            (maximum_frame_age_seconds, "maximum_frame_age_seconds"),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{field_name} must be finite and greater than zero")
        if capture_frame is None:
            self._windows_capture = WindowsScreenCapture()
            self.capture_frame = self._windows_capture.capture
        else:
            self._windows_capture = None
            self.capture_frame = capture_frame
        self.analyzer_factory = (
            analyzer_factory
            if analyzer_factory is not None
            else self._create_frame_analyzer
        )
        self._frame_preprocess_policy = frame_preprocess_policy
        self._frame_preprocess_discover = frame_preprocess_discover
        self._frame_preprocess_selection: "FramePreprocessorSelection | None" = None
        self._frame_preprocess_lock = Lock()
        self.ocr_factory = (
            ocr_factory if ocr_factory is not None else self._create_ocr_recognizer
        )
        self.capture_region = capture_region
        self.capture_interval_seconds = capture_interval_seconds
        self.frame_wait_timeout_seconds = frame_wait_timeout_seconds
        self.maximum_frame_age_seconds = maximum_frame_age_seconds
        self._producer: SharedFrameProducer | None = None
        self._subscriber: FrameSubscriber | None = None
        self._window_handle: int | None = None
        self._stream_id: str | None = None
        self._lock = Lock()
        self._closed = False
        self._ocr_fusion_config = ocr_fusion_config
        self._ocr_fusion_lock = Lock()
        # Adapterは生成済みなら保持し、Analyzer生成に失敗しても解放できるように分けて持つ
        self._fused_adapter: SessionOcrFusionAdapter | None = None
        self._fused_analyzer: FrameAnalyzer | None = None
        self._fused_generation: tuple[str, int] | None = None

    # {
    #   責務: [set_capture_region: 次の画面取得に使うROIをcapture backendへ設定し、producer世代を更新する]
    #   引数: [capture_region: 4方式のcapture settingと任意のpixelまたはnormalized ROI]
    #   戻り値: []
    #   エラー: [service終了後またはproducerが置換不能な状態での設定変更: 変更失敗を呼び出し元へ送出]
    # }
    def set_capture_region(self, capture_region: CaptureRegion) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError(
                    "LiveObservationService is closed and cannot change its capture region"
                )
            if self.capture_region == capture_region:
                return
            if self._producer is not None:
                self._producer.replace_source(
                    self._create_capture_source(self._window_handle, capture_region)
                )
            self.capture_region = capture_region

    # {
    #   責務: [capture_observation: 選択windowのfresh frameを共有streamから取得し、live Observationへ変換する]
    #   処理: [latest subscriberからframeを取得し、同じframeの識別子・時刻・適用ROIのsource/confidenceをfeaturesへ保存する]
    #   引数: [window_handle: capture対象のWindows window handle、省略時はcapture backendのdesktop動作]
    #   戻り値: [ScreenObservation: screen状態、frame_id・monotonic_ns、利用時はROI座標変換metadata]
    #   エラー: [capture停止・timeout・stale frame・OCR・解析失敗: 呼び出し元が表示またはSession停止を判断できるよう送出]
    # }
    def capture_observation(self, window_handle: int | None) -> ScreenObservation:
        packet, stream_id = self._get_latest_frame_packet(window_handle)
        if self._ocr_fusion_config is None or not self._ocr_fusion_config.is_fused:
            analyzer = self.analyzer_factory(self.ocr_factory())
            observation = analyzer.analyze(packet.frame, "live")
        else:
            observation = self._analyze_with_session_fusion(packet, stream_id)
        features = dict(observation.features)
        features["capture_metadata"] = {
            "source_id": stream_id,
            "frame_id": f"{stream_id}:{packet.source_generation}:{packet.frame_id}",
            "source_generation": packet.source_generation,
            "monotonic_ns": round(packet.frame.captured_at * NANOSECONDS_PER_SECOND),
        }
        if packet.frame.capture_geometry is not None:
            features["capture_region"] = packet.frame.capture_geometry.to_dict()
        return replace(observation, features=features)

    # {
    #   "責務": "融合OCRのSession資源を使って1Frameを解析する",
    #   "処理": [
    #     "初回だけAdapterとAnalyzerを作り、以後は同じ組を使う",
    #     "frameの世代（stream・source_generation）が変わった時だけ時間履歴をresetする",
    #     "frame識別子をAdapterへ渡して解析し、終わったら識別子の設定を解除する"
    #   ],
    #   "引数": {
    #     "packet": "解析対象のframe packet",
    #     "stream_id": "producerの識別子"
    #   },
    #   "戻り値": "frameを解析したScreenObservation（capture_metadataは呼び出し元で付ける）",
    #   "エラー": {
    #     "closed後・解析失敗": "呼び出し元へ送出する"
    #   }
    # }
    def _analyze_with_session_fusion(
        self, packet: FramePacket, stream_id: str
    ) -> ScreenObservation:
        with self._ocr_fusion_lock:
            if self._closed:
                raise RuntimeError(
                    "LiveObservationService is closed and cannot analyze a frame"
                )
            if self._fused_adapter is None:
                self._fused_adapter = SessionOcrFusionAdapter(self._ocr_fusion_config)
            adapter = self._fused_adapter
            if self._fused_analyzer is None:
                self._fused_analyzer = self.analyzer_factory(adapter)
            analyzer = self._fused_analyzer
            generation = (stream_id, packet.source_generation)
            if (
                self._fused_generation is not None
                and self._fused_generation != generation
            ):
                adapter.reset()
            self._fused_generation = generation
            adapter.begin_frame(
                f"{stream_id}:{packet.source_generation}:{packet.frame_id}"
            )
            try:
                return analyzer.analyze(packet.frame, "live")
            finally:
                adapter.end_frame()

    # {
    #   "責務": "融合OCRのSession資源を解放する",
    #   "処理": [
    #     "Adapterがあれば閉じ、参照を外す",
    #     "次回の解析では新しいAdapterを作らない（closed後は解析を拒否するため）"
    #   ],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {
    #     "提供元の解放失敗": "呼び出し元へ送出する"
    #   }
    # }
    def _close_ocr_fusion(self) -> None:
        with self._ocr_fusion_lock:
            if self._fused_adapter is None:
                return
            adapter = self._fused_adapter
            adapter.close()
            self._fused_adapter = None
            self._fused_analyzer = None
            self._fused_generation = None

    # {
    #   "責務": "融合OCRの時間履歴を捨て、Sceneが変わった後の観測を新しい履歴から始める",
    #   "処理": [
    #     "融合Adapterがまだ無ければ何もしない",
    #     "Adapterがあれば時間履歴のresetを呼び、次のFrameの世代比較も初期化する"
    #   ],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {
    #     "融合Adapterのreset失敗": "呼び出し元へ送出する"
    #   }
    # }
    def reset_ocr_fusion_history(self) -> None:
        with self._ocr_fusion_lock:
            if self._fused_adapter is not None:
                self._fused_adapter.reset()
            self._fused_generation = None

    # {
    #   責務: [subscribe_frames: Observationと同じcapture streamを使う追加consumerへbounded subscriptionを渡す]
    #   処理: [対象windowをproducerへ設定してから、consumer指定のlatestまたはordered queueを登録する]
    #   引数: [window_handle: frameを取得する対象window, mode: latest置換または順序維持の配送方針, max_pending: ORDERED queueの保持上限]
    #   戻り値: [FrameSubscriber: Observationと同じFramePacket列を読むsubscription]
    #   エラー: [service終了後またはproducer停止後に登録した場合: capture不能を呼び出し元へ送出]
    # }
    def subscribe_frames(
        self,
        window_handle: int | None,
        mode: FrameDeliveryMode = FrameDeliveryMode.ORDERED,
        max_pending: int = 8,
    ) -> FrameSubscriber:
        with self._lock:
            if self._closed:
                raise RuntimeError(
                    "LiveObservationService is closed and cannot create a frame subscription"
                )
            self._ensure_frame_producer(window_handle)
            producer = self._producer
            if producer is None:
                raise RuntimeError(
                    "LiveObservationService did not create a frame producer"
                )
            return producer.subscribe(mode, max_pending)

    # {
    #   "責務": {
    #     "_get_latest_frame_packet": "選択windowのbounded latest subscriptionから期限内のframeを得る"
    #   },
    #   "処理": [
    #     "window変更時はproducer sourceを交換する",
    #     "stale frameを捨てながらtimeoutまで最新frameを待つ"
    #   ],
    #   "引数": {
    #     "window_handle": "frameを取得する対象window。省略時はdesktop"
    #   },
    #   "戻り値": {
    #     "tuple[FramePacket, str]": "producer識別子付きframe packet"
    #   },
    #   "エラー": {
    #     "producer停止・capture失敗・期限内にfresh frameなし": "呼び出し元が失敗を処理できるよう送出"
    #   }
    # }
    def _get_latest_frame_packet(
        self, window_handle: int | None
    ) -> tuple[FramePacket, str]:
        with self._lock:
            if self._closed:
                raise RuntimeError(
                    "LiveObservationService is closed and cannot capture another frame"
                )
            self._ensure_frame_producer(window_handle)
            subscriber = self._subscriber
            stream_id = self._stream_id
            if subscriber is None or stream_id is None:
                raise RuntimeError(
                    "LiveObservationService did not create a frame subscription"
                )

            deadline = monotonic() + self.frame_wait_timeout_seconds
            stale_frame_seen = False
            while True:
                remaining_seconds = deadline - monotonic()
                packet = None
                if remaining_seconds > 0:
                    try:
                        packet = subscriber.get(timeout=remaining_seconds)
                    except FrameProducerError:
                        self._stop_frame_producer()
                        raise
                if packet is None:
                    if stale_frame_seen:
                        raise TimeoutError(
                            "観測の待ち時間内に新しい画面frameを取得できませんでした。"
                            "対象ウィンドウを選び直してから画面取得を再試行してください。"
                        )
                    raise TimeoutError(
                        "画面frameを取得できませんでした。対象ウィンドウが有効か確認し、"
                        "画面取得を再試行してください。"
                    )
                frame_age_seconds = monotonic() - packet.frame.captured_at
                if frame_age_seconds < 0:
                    raise ValueError(
                        "画面frameのmonotonic取得時刻が現在時刻より後になっています。"
                        "capture backendのtimestamp実装を確認してください。"
                    )
                if frame_age_seconds > self.maximum_frame_age_seconds:
                    stale_frame_seen = True
                    continue
                return packet, stream_id

    # {
    #   責務: [_ensure_frame_producer: 選択windowへ結び付いたlatest-frame producerとsubscriptionを用意する]
    #   処理: [初回またはcapture失敗後にproducerを開始し、window変更時はsource世代を進めて未読旧frameを捨てる]
    #   引数: [window_handle: 次に配信するframeの対象window、省略時はdesktop]
    #   戻り値: []
    #   エラー: [producerが停止中またはsourceを交換できない場合: capture失敗として呼び出し元へ送出]
    # }
    def _ensure_frame_producer(self, window_handle: int | None) -> None:
        if (
            self._producer is not None
            and self._producer.metrics.error_message is not None
        ):
            self._stop_frame_producer()
        if self._producer is None:
            source = self._create_capture_source(window_handle)
            producer = SharedFrameProducer(
                source, interval_seconds=self.capture_interval_seconds
            )
            subscriber = producer.subscribe(FrameDeliveryMode.LATEST)
            try:
                producer.start()
            except Exception:
                subscriber.close()
                producer.stop()
                raise
            self._producer = producer
            self._subscriber = subscriber
            self._window_handle = window_handle
            self._stream_id = uuid4().hex
            return
        if self._window_handle != window_handle:
            source = self._create_capture_source(window_handle)
            self._producer.replace_source(source)
            self._window_handle = window_handle

    # {
    #   責務: [_create_capture_source: capture modeを固定したsource関数を作り、source切替中の旧ROI混入を防ぐ]
    #   引数: [window_handle: 入力候補座標の対象となる選択HWND、省略時はdesktop, capture_region: このsourceのgenerationに固定するROI。省略時はservice設定]
    #   戻り値: [WindowCaptureSource: 対象windowと同じgenerationでROIを取得するproducer source]
    # }
    def _create_capture_source(
        self,
        window_handle: int | None,
        capture_region: CaptureRegion | None = None,
    ) -> WindowCaptureSource:
        if capture_region is None:
            capture_region = self.capture_region
        if capture_region is None:
            return WindowCaptureSource(self.capture_frame, window_handle)
        source_window_handle = capture_region.capture_handle(window_handle)

        # {
        #   責務: [capture_configured_frame: source generation作成時のROI設定を固定してraw frameから候補用frameを作る]
        #   引数: [ignored_window_handle: WindowCaptureSource契約から渡されるHWND。このclosureはsource生成時のwindow handleを使う]
        #   戻り値: [ScreenFrame: 選択したmodeでROIを適用したframe]
        #   エラー: [native capture、geometry取得、ROI範囲検証失敗: SharedFrameProducerへ理由を送出]
        # }
        def capture_configured_frame(ignored_window_handle: int | None) -> ScreenFrame:
            if self._windows_capture is not None:
                return self._windows_capture.capture(window_handle, capture_region)
            return crop_screen_frame(
                self.capture_frame(source_window_handle),
                capture_region,
            )

        return WindowCaptureSource(capture_configured_frame, window_handle)

    # {
    #   責務: [_stop_frame_producer: latest subscriptionを解除し、capture threadへ停止を要求する]
    #   処理: [queue上の未読frameを破棄し、producerがcapture失敗またはclose時に再利用されない状態へ戻す]
    #   戻り値: [bool: producer threadが停止済みならTrue、thread未生成ならTrue]
    # }
    def _stop_frame_producer(self) -> bool:
        subscriber = self._subscriber
        producer = self._producer
        if subscriber is not None:
            subscriber.close()
        stopped = (
            producer.stop(timeout=self.frame_wait_timeout_seconds)
            if producer is not None
            else True
        )
        if not stopped:
            return False
        self._producer = None
        self._subscriber = None
        self._window_handle = None
        self._stream_id = None
        return True

    # {
    #   "責務": {
    #     "close": "ObservationServiceのframe subscription、capture thread、Native WGC資源、Native前処理runtimeを終了する"
    #   },
    #   "処理": [
    #     "producer停止後にWindowsScreenCaptureのWGC sessionを解放する",
    #     "選択済みのframe前処理（Native runtime）を解放する",
    #     "終了失敗時は後続呼び出しで再試行する"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "bool": "frame producerが期限内に停止した場合はTrue"
    #   },
    #   "エラー": {
    #     "WGC sessionまたはNative runtimeの終了失敗": "次回closeで解放を再試行できる状態を保って送出"
    #   }
    # }
    def close(self) -> bool:
        with self._lock:
            if self._closed:
                stopped = self._producer is None or self._stop_frame_producer()
            else:
                self._closed = True
                stopped = self._stop_frame_producer()
            if stopped and self._windows_capture is not None:
                self._windows_capture.close()
            if stopped:
                self._close_ocr_fusion()
                self._close_frame_preprocess()
            return stopped

    # {
    #   "責務": {
    #     "_create_frame_analyzer": "OCR recognizerと、service寿命で選ばれた前処理器を持つFrameAnalyzerを作る"
    #   },
    #   "処理": [
    #     "FrameAnalyzerを遅延importする",
    #     "初回だけframe前処理backendを選び、以後は同じ選択結果を使う",
    #     "解析器の生成のたびにNative runtimeを読み直さない"
    #   ],
    #   "引数": {
    #     "ocr_recognizer": "frame analyzerへ注入するoptional OCR recognizer"
    #   },
    #   "戻り値": {
    #     "FrameAnalyzer": "frameをScreenObservationへ変換するanalyzer"
    #   },
    #   "エラー": {
    #     "closed後の生成": "RuntimeErrorを送出し、解放済みNative runtimeを再作成しない"
    #   }
    # }
    def _create_frame_analyzer(self, ocr_recognizer: object | None) -> FrameAnalyzer:
        from ai_game_player.frame_analyzer import FrameAnalyzer

        selection = self._ensure_frame_preprocessor()
        return FrameAnalyzer(ocr_recognizer, frame_preprocessor=selection.preprocessor)

    # {
    #   "責務": {
    #     "_ensure_frame_preprocessor": "frame前処理backendを1回だけ選び、service寿命で保持する"
    #   },
    #   "処理": [
    #     "_frame_preprocess_lockの中で未選択なら選択関数を呼ぶ",
    #     "結果を保存して返す",
    #     "closed後は新規選択しない"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "FramePreprocessorSelection": "保持中のbackend選択結果"
    #   },
    #   "エラー": {
    #     "closed後の呼出し": "RuntimeErrorを送出する"
    #   }
    # }
    def _ensure_frame_preprocessor(self) -> "FramePreprocessorSelection":
        with self._frame_preprocess_lock:
            if self._closed:
                raise RuntimeError(
                    "LiveObservationService is closed and cannot select a frame preprocessor"
                )
            if self._frame_preprocess_selection is None:
                from ai_game_player.runtime.frame_preprocess_selection import (
                    select_frame_preprocessor,
                )

                self._frame_preprocess_selection = select_frame_preprocessor(
                    self._frame_preprocess_policy,
                    discover=self._frame_preprocess_discover,
                )
            return self._frame_preprocess_selection

    # {
    #   "責務": {
    #     "frame_preprocess_diagnostics": "選ばれたframe前処理backendと理由を診断用に返す"
    #   },
    #   "処理": [
    #     "未選択ならNoneを返す",
    #     "選択済みなら診断値の辞書を返す"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "dict | None": "選択済みの診断値。未選択ならNone"
    #   }
    # }
    def frame_preprocess_diagnostics(self) -> dict[str, str | None] | None:
        with self._frame_preprocess_lock:
            selection = self._frame_preprocess_selection
        return selection.diagnostics() if selection is not None else None

    # {
    #   "責務": {
    #     "_close_frame_preprocess": "選択済みのNative前処理runtimeを解放する"
    #   },
    #   "処理": [
    #     "選択がなければ何もしない",
    #     "closeに成功したら選択参照を外す"
    #   ],
    #   "引数": {},
    #   "戻り値": [],
    #   "エラー": {
    #     "runtime close失敗": "選択参照を残したまま送出し、次回closeで再試行する"
    #   }
    # }
    def _close_frame_preprocess(self) -> None:
        with self._frame_preprocess_lock:
            selection = self._frame_preprocess_selection
            if selection is None:
                return
            selection.close()
            self._frame_preprocess_selection = None

    # {
    #   責務: [_create_ocr_recognizer: 利用可能なTesseract OCR recognizerをoptionalに生成する]
    #   処理: [Tesseractが未導入または未設定でもframe analysisを続けられる認識器を要求する]
    #   引数: []
    #   戻り値: [object | None: 利用可能なOCR recognizer、未利用ならNone]
    # }
    @staticmethod
    def _create_ocr_recognizer() -> object | None:
        from ai_game_player.ocr_recognizer import TesseractOcrRecognizer

        return TesseractOcrRecognizer.optional()
