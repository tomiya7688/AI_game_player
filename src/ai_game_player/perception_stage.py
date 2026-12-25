"""高度な認識（UI認識・OCR融合・埋め込み）を非同期に実行し、snapshotに結び付けて返す段階です。"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from queue import Empty, Queue
from typing import Any

from ai_game_player.evidence_fusion import MAX_INPUTS
from ai_game_player.frame_analyzer import _transform_detected_elements
from ai_game_player.judge_layer import (
    JudgeDeclaration,
    JudgeLayer,
    JudgeRegistry,
    SyncMode,
)
from ai_game_player.models import DetectedElement, ScreenObservation
from ai_game_player.ocr_provider import OcrFusionPipeline, OcrProviderStatus
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_embedding import EmbeddingBatch, EmbeddingPipeline
from ai_game_player.ui_recognition import UiDetectionPipeline, UiProviderStatus

# 認識の宣言。期限と想定の所要時間は目安で、実測値ではない。
UI_RECOGNITION_DECLARATION = JudgeDeclaration(
    "ui_recognition", JudgeLayer.RECOGNITION, SyncMode.ASYNC, 500, 200, True
)
OCR_FUSION_DECLARATION = JudgeDeclaration(
    "ocr_fusion", JudgeLayer.RECOGNITION, SyncMode.ASYNC, 2000, 1000, True
)
UI_EMBEDDING_DECLARATION = JudgeDeclaration(
    "ui_embedding", JudgeLayer.RECOGNITION, SyncMode.ASYNC, 2000, 500, True
)

# 1回の認識で保持する要素数と、埋め込みを作る要素数の上限。
MAX_ELEMENTS_PER_PART = 64
MAX_EMBEDDED_ELEMENTS = 16

# 結果を作成元の画面に結び付けるkey（screen_id、画素のsignature、frameの幅と高さ）。
PerceptionKey = tuple[str, str, int, int]


# {
#   "責務": "非同期OCRの要素を、終端判定が読むocr_results形式（text・bbox・confidence・source・model・preprocessing・frame_id・dangerous）へ変換し、既存のocr_resultsと重複を除いて合わせる",
#   "処理": [
#     "文字が空・bboxの幅か高さが正でない要素は入れない",
#     "既存の項目と同じ文字かつ同じbboxの要素は入れない",
#     "合計がMAX_INPUTSを超える分は入れない（evidence_fusionの上限を超えないため）",
#     "既存の項目は変えずに先頭に残す"
#   ],
#   "引数": {
#     "elements": "座標変換済みのOCR要素（画面またはwindow座標）",
#     "existing": "観測の既存のocr_results（無ければ空の一覧）",
#     "frame_id": "観測のscreen_id"
#   },
#   "戻り値": "list[dict[str, Any]]: 既存の項目に新しい項目を足した一覧。新しい項目が無ければ既存の内容をそのまま返す"
# }
def _merge_ocr_results(
    elements: Iterable[DetectedElement],
    existing: list[dict[str, Any]],
    frame_id: str,
) -> list[dict[str, Any]]:
    merged = [dict(item) for item in existing]
    seen = {
        (" ".join(str(item.get("text", "")).split()), tuple(item.get("bbox", ())))
        for item in merged
    }
    for element in elements:
        text = " ".join((element.text or "").split())
        x, y, width, height = (int(value) for value in element.bbox)
        if not text or width <= 0 or height <= 0:
            continue
        if len(merged) >= MAX_INPUTS:
            break
        key = (text, (x, y, width, height))
        if key in seen:
            continue
        seen.add(key)
        merged.append(
            {
                "text": text,
                "bbox": [x, y, width, height],
                "confidence": float(element.confidence),
                "source": element.source,
                "model": "ocr_fusion",
                "preprocessing": "default",
                "frame_id": frame_id,
                "dangerous": bool(element.dangerous),
            }
        )
    return merged


# {
#   "責務": "部品内のproviderの状態から、部品全体の状態を決める。",
#   "処理": ["1件も成功せずerrorがある場合だけerrorにする"],
#   "引数": {"statuses": "stateを持つprovider状態の列"},
#   "戻り値": {"str": "success または error"}
# }
def _part_state(statuses: Iterable[UiProviderStatus | OcrProviderStatus]) -> str:
    states = {status.state for status in statuses}
    return "error" if "error" in states and "success" not in states else "success"


# {
#   "責務": {"PerceptionResult": "1つの画面に対する認識結果を不変の値として保持する。"},
#   "フィールド": {
#     "key": "作成元の画面を表すkey",
#     "ui_elements": "UI認識の要素（ROI内の座標）",
#     "ocr_elements": "OCR融合の要素（ROI内の座標）",
#     "embeddings": "要素IDと埋め込みの組",
#     "statuses": "部品名と状態（success または error）の組"
#   }
# }
@dataclass(frozen=True)
class PerceptionResult:
    key: PerceptionKey
    ui_elements: tuple[DetectedElement, ...] = ()
    ocr_elements: tuple[DetectedElement, ...] = ()
    embeddings: tuple[tuple[str, EmbeddingBatch], ...] = ()
    statuses: tuple[tuple[str, str], ...] = ()


# {
#   "責務": {"PerceptionStage": "重い認識を上限付きのworkerで実行し、画面が一致する結果だけを返す。"},
#   "フィールド": {
#     "frame_provider": "観測を作ったScreenFrameを返す関数。無ければNoneを返す",
#     "ui / ocr / embedding": "注入された認識部品。Noneの部品は実行しない",
#     "registry": "設定した部品の宣言を登録した登録簿",
#     "dropped": "実行中などの理由で投入を捨てた回数",
#     "_queue": "workerへ渡す1件の待ち行列",
#     "_result": "最新の認識結果1件",
#     "_busy": "jobが実行中かを表すflag",
#     "_stop / _lock / _worker": "停止の合図、状態の保護、daemon thread"
#   }
# }
class PerceptionStage:
    # {
    #   "責務": "部品を受け取り、宣言を検証して登録する。threadは最初の投入まで作らない。",
    #   "処理": ["部品を保持する", "設定した部品の宣言をJudgeRegistryへ登録する"],
    #   "引数": {
    #     "frame_provider": "観測からScreenFrameを返す関数",
    #     "ui": "UI認識部品",
    #     "ocr": "OCR融合部品",
    #     "embedding": "埋め込み部品。UIかOCRの要素が入力になる"
    #   },
    #   "戻り値": []
    # }
    def __init__(
        self,
        frame_provider: Callable[[ScreenObservation], ScreenFrame | None],
        *,
        ui: UiDetectionPipeline | None = None,
        ocr: OcrFusionPipeline | None = None,
        embedding: EmbeddingPipeline | None = None,
    ) -> None:
        self.frame_provider = frame_provider
        self.ui = ui
        self.ocr = ocr
        self.embedding = embedding
        self.registry = JudgeRegistry()
        for part, declaration in (
            (ui, UI_RECOGNITION_DECLARATION),
            (ocr, OCR_FUSION_DECLARATION),
            (embedding, UI_EMBEDDING_DECLARATION),
        ):
            if part is not None:
                self.registry.register(declaration)
        self.dropped = 0
        self._queue: Queue[tuple[PerceptionKey, ScreenFrame]] = Queue(maxsize=1)
        self._result: PerceptionResult | None = None
        self._busy = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    # {
    #   "責務": "直近の認識結果を返す。",
    #   "処理": ["lock内で参照を読む"],
    #   "引数": [],
    #   "戻り値": {"PerceptionResult | None": "最新の結果。まだ無ければNone"}
    # }
    @property
    def last_result(self) -> PerceptionResult | None:
        with self._lock:
            return self._result

    # {
    #   "責務": "現在の画面に一致する認識結果を観測へ反映する。無ければ非同期の認識を始める。待たない。",
    #   "処理": [
    #     "signatureとframeが無い観測は何もしない",
    #     "keyが一致する結果があれば、要素を現在の座標へ変換し、OCR文字と状態を観測へ足す。位置と確信度つきのOCR要素はocr_resultsへも足す（終端判定が読むため）",
    #     "一致する結果が無ければworkerへ投入する"
    #   ],
    #   "引数": {"observation": "今読んだ画面の観測"},
    #   "戻り値": {"tuple[ScreenObservation, list[DetectedElement]]": "観測と、候補へ統合する要素。結果が無ければ入力の観測と空の一覧"}
    # }
    def apply(
        self, observation: ScreenObservation
    ) -> tuple[ScreenObservation, list[DetectedElement]]:
        signature = observation.features.get("signature")
        if self._stop.is_set() or not isinstance(signature, str) or not signature:
            return observation, []
        frame = self.frame_provider(observation)
        if frame is None:
            return observation, []
        key = (observation.screen_id, signature, frame.width, frame.height)
        result = self.last_result
        if result is None or result.key != key:
            self._submit(key, frame)
            return observation, []
        ocr_elements = _transform_detected_elements(
            result.ocr_elements, frame.capture_geometry
        )
        elements = (
            _transform_detected_elements(result.ui_elements, frame.capture_geometry)
            + ocr_elements
        )
        texts = list(observation.ocr_text)
        for element in ocr_elements:
            if element.text and element.text not in texts:
                texts.append(element.text)
        features = {
            **observation.features,
            "perception": {"signature": signature, "statuses": dict(result.statuses)},
        }
        # 終端判定は ocr_results を読むため、非同期OCRの位置つき文字も同じ形式で足す。無ければ既存の形式を変えない。
        existing = features.get("ocr_results")
        if ocr_elements or isinstance(existing, list):
            features["ocr_results"] = _merge_ocr_results(
                ocr_elements,
                existing if isinstance(existing, list) else [],
                observation.screen_id,
            )
        return replace(observation, ocr_text=texts, features=features), elements

    # {
    #   "責務": "workerが空いている時だけ認識jobを1件投入する。",
    #   "処理": ["停止中か実行中なら捨てて数える", "threadが無ければ起動する", "待ち行列へ入れる"],
    #   "引数": {"key": "画面のkey", "frame": "認識する画素"},
    #   "戻り値": []
    # }
    def _submit(self, key: PerceptionKey, frame: ScreenFrame) -> None:
        with self._lock:
            if self._stop.is_set() or self._busy:
                self.dropped += 1
                return
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run, name="perception-stage", daemon=True
                )
                self._worker.start()
            self._busy = True
            self._queue.put_nowait((key, frame))

    # {
    #   "責務": "停止の合図までjobを順に処理するworker本体。",
    #   "処理": ["jobを短い間隔で待つ", "認識して停止前なら結果を保存する", "必ず実行中flagを戻す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                key, frame = self._queue.get(timeout=0.1)
            except Empty:
                continue
            try:
                result = self._recognize(key, frame)
                with self._lock:
                    if not self._stop.is_set():
                        self._result = result
            finally:
                with self._lock:
                    self._busy = False

    # {
    #   "責務": "1枚の画面へ設定した部品を順に適用する。部品の失敗は他へ広げない。",
    #   "処理": ["UI認識とOCR融合を実行して要素を上限で切る", "先頭の要素だけ埋め込む", "部品ごとの状態を記録する"],
    #   "引数": {"key": "画面のkey", "frame": "認識する画素"},
    #   "戻り値": {"PerceptionResult": "認識結果。失敗した部品はerrorの状態になる"}
    # }
    def _recognize(self, key: PerceptionKey, frame: ScreenFrame) -> PerceptionResult:
        statuses: list[tuple[str, str]] = []
        ui_elements: tuple[DetectedElement, ...] = ()
        ocr_elements: tuple[DetectedElement, ...] = ()
        embeddings: list[tuple[str, EmbeddingBatch]] = []
        if self.ui is not None:
            try:
                found = self.ui.detect_batch(frame)
                ui_elements = found.elements[:MAX_ELEMENTS_PER_PART]
                statuses.append(("ui_recognition", _part_state(found.statuses)))
            except Exception:  # 部品ごとに独立した失敗として扱う
                statuses.append(("ui_recognition", "error"))
        if self.ocr is not None:
            try:
                batch = self.ocr.recognize_batch(frame, key[1][:16])
                ocr_elements = batch.elements[:MAX_ELEMENTS_PER_PART]
                statuses.append(("ocr_fusion", _part_state(batch.statuses)))
            except Exception:
                statuses.append(("ocr_fusion", "error"))
        if self.embedding is not None:
            try:
                for element in (ui_elements + ocr_elements)[:MAX_EMBEDDED_ELEMENTS]:
                    if self._stop.is_set():
                        break
                    embeddings.append(
                        (element.element_id, self.embedding.embed(frame, element))
                    )
                statuses.append(("ui_embedding", "success"))
            except Exception:
                statuses.append(("ui_embedding", "error"))
        return PerceptionResult(
            key, ui_elements, ocr_elements, tuple(embeddings), tuple(statuses)
        )

    # {
    #   "責務": "workerを停止し、期限内に終わったかを返す。",
    #   "処理": ["停止を先に立てる", "期限付きでjoinする"],
    #   "引数": {"timeout": "joinの上限秒"},
    #   "戻り値": {"bool": "threadが残っていなければTrue"}
    # }
    def close(self, timeout: float = 2.0) -> bool:
        self._stop.set()
        with self._lock:
            worker = self._worker
        if worker is None:
            return True
        worker.join(timeout)
        return not worker.is_alive()
