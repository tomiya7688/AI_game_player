from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from threading import Lock
from time import monotonic

from ai_game_player.evidence_fusion import MAX_INPUTS
from ai_game_player.ocr_provider import (
    OcrBatch,
    OcrFusionPipeline,
    OcrProviderConfig,
    OcrProviderStatus,
)
from ai_game_player.screen_capture import ScreenFrame

# 融合の監査項目（OcrProviderStatus）に付ける提供元名。既存の提供元名と衝突しない値にする。
FUSION_STATUS_PROVIDER = "live_ocr_fusion"
MODE_SINGLE = "single"
MODE_FUSED = "fused"
DEFAULT_MAX_RESULTS = 128
DEFAULT_MAX_LATENCY_MS = 250.0


# {
#   "責務": "LiveOcrFusionConfigの1提供元を識別するキーを返す",
#   "処理": "提供元名・モデル・前処理の組を返し、重複判定に使う",
#   "引数": {"config": "判定対象のOCR提供元設定"},
#   "戻り値": "(提供元名, モデル, 前処理) の組"
# }
def _provider_key(config: OcrProviderConfig) -> tuple[str, str, str]:
    provider = config.provider
    return (provider.name, provider.model, provider.preprocessing)


# {
#   "責務": "Session単位のOCR融合の設定を保持し、不正な組み合わせを生成時に拒否する",
#   "フィールド": {
#     "mode": "single（既定、従来の単一OCR経路）またはfused（融合経路）",
#     "providers": "呼び出し側が渡すOCR提供元の設定列。Remote提供元はこのモジュールで作らない",
#     "max_results": "融合要素の上限。超えた時は信頼度の高い順に切り、truncatedを監査に残す",
#     "max_latency_ms": "1回の融合の期限（ミリ秒）。超過時は主系の結果だけに戻す"
#   }
# }
@dataclass(frozen=True)
class LiveOcrFusionConfig:
    mode: str = MODE_SINGLE
    providers: tuple[OcrProviderConfig, ...] = ()
    max_results: int = DEFAULT_MAX_RESULTS
    max_latency_ms: float = DEFAULT_MAX_LATENCY_MS

    # {
    #   "責務": "設定値の範囲と提供元の一意性を検証する",
    #   "処理": [
    #     "modeがsingleかfusedかを確かめる",
    #     "fusedの時は提供元が1件以上あり、(名前,モデル,前処理)が重複しないことを確かめる",
    #     "max_resultsとmax_latency_msが正の値であることを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if self.mode not in (MODE_SINGLE, MODE_FUSED):
            raise ValueError("OCR fusion mode must be 'single' or 'fused'")
        providers = tuple(self.providers)
        object.__setattr__(self, "providers", providers)
        if isinstance(self.max_results, bool) or not isinstance(self.max_results, int):
            raise ValueError("max_results must be an integer")
        if self.max_results < 1:
            raise ValueError("max_results must be at least 1")
        if self.max_results > MAX_INPUTS:
            raise ValueError(f"max_results must not exceed {MAX_INPUTS}")
        if (
            isinstance(self.max_latency_ms, bool)
            or not isinstance(self.max_latency_ms, (int, float))
            or not isfinite(self.max_latency_ms)
            or self.max_latency_ms <= 0
        ):
            raise ValueError("max_latency_ms must be finite and greater than zero")
        if self.mode == MODE_FUSED:
            if not providers:
                raise ValueError("fused OCR mode requires at least one provider")
            keys = [_provider_key(config) for config in providers]
            if len(set(keys)) != len(keys):
                raise ValueError(
                    "OCR providers must have unique name, model and preprocessing"
                )

    # {
    #   "責務": "融合経路を使うかを返す",
    #   "処理": "modeがfusedかどうかを比較して返す",
    #   "引数": [],
    #   "戻り値": "融合を使う時True"
    # }
    @property
    def is_fused(self) -> bool:
        return self.mode == MODE_FUSED


# {
#   "責務": "1つのLiveObservationService Sessionが所有するOCR融合の窓口。OcrFusionPipelineを1回だけ組み立て、Frameごとに使い回す",
#   "フィールド": {
#     "_config": "検証済みの融合設定",
#     "_pipeline": "既存のOcrFusionPipeline。reset時だけ作り直す（提供元は作り直さない）",
#     "_frame_id": "次の融合に使うcapture frame識別子。未設定時は呼び出し元の値を使う",
#     "_closed": "closeの後はTrue"
#   }
# }
class SessionOcrFusionAdapter:
    # {
    #   "責務": "融合設定を保持し、既存のOcrFusionPipelineを組み立てる",
    #   "処理": [
    #     "融合modeでない設定は拒否する",
    #     "期限判定に使う時計を受け取る（試験で差し替えるため）",
    #     "パイプラインを1回組み立てる"
    #   ],
    #   "引数": {
    #     "config": "fusedの融合設定",
    #     "clock": "秒を返す単調時計。既定はmonotonic"
    #   },
    #   "戻り値": []
    # }
    def __init__(
        self,
        config: LiveOcrFusionConfig,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if not config.is_fused:
            raise ValueError("SessionOcrFusionAdapter requires fused OCR mode")
        self._config = config
        self._clock = clock
        self._lock = Lock()
        self._closed = False
        self._frame_id: str | None = None
        self._primary_keys = {
            _provider_key(item) for item in config.providers if not item.fallback
        }
        self._pipeline = self._build_pipeline()

    # {
    #   "責務": "融合パイプラインを作る",
    #   "処理": "設定の提供元列を既存のOcrFusionPipelineへ渡す",
    #   "引数": [],
    #   "戻り値": "新しいOcrFusionPipeline（時間履歴は空）"
    # }
    def _build_pipeline(self) -> OcrFusionPipeline:
        return OcrFusionPipeline(list(self._config.providers))

    # {
    #   "責務": "次の融合結果に紐づけるcapture frame識別子を設定する",
    #   "処理": "閉じていなければ識別子を保存する",
    #   "引数": {"frame_id": "LiveObservationServiceのcapture_metadata.frame_idと同じ値"},
    #   "戻り値": [],
    #   "エラー": {"closed後の呼び出し": "RuntimeErrorを送出する"}
    # }
    def begin_frame(self, frame_id: str) -> None:
        with self._lock:
            self._ensure_open()
            self._frame_id = frame_id

    # {
    #   "責務": "frame識別子の設定を解除する",
    #   "処理": "保存中の識別子を消す",
    #   "引数": [],
    #   "戻り値": []
    # }
    def end_frame(self) -> None:
        with self._lock:
            self._frame_id = None

    # {
    #   "責務": "1つのFrameを既存のOcrFusionPipelineで認識し、期限と上限を適用したOcrBatchを返す",
    #   "処理": [
    #     "begin_frameで設定した識別子があれば、それを優先して使う",
    #     "パイプラインを実行し、経過時間を測る",
    #     "期限超過なら主系の結果だけに戻し、deadline_exceededを監査に残す",
    #     "fallbackの判定理由（fallback_reasons）は作り直すバッチへそのまま引き継ぐ",
    #     "要素数が上限を超えたら信頼度の高い順に切り、truncatedを監査に残す"
    #   ],
    #   "引数": {
    #     "frame": "認識対象の画面",
    #     "frame_id": "識別子が未設定の時に使う値"
    #   },
    #   "戻り値": "既存型のOcrBatch（statusesに融合の監査項目を含むことがある）",
    #   "エラー": {"closed後の呼び出し": "RuntimeErrorを送出する"}
    # }
    def recognize_batch(self, frame: ScreenFrame, frame_id: str = "") -> OcrBatch:
        with self._lock:
            self._ensure_open()
            resolved_frame_id = self._frame_id or frame_id
            started = self._clock()
            batch = self._pipeline.recognize_batch_without_history(
                frame, resolved_frame_id
            )
            elapsed_ms = (self._clock() - started) * 1000.0
            statuses = list(batch.statuses)
            results = batch.results
            elements = batch.elements
            fallback_used = batch.fallback_used
            if elapsed_ms > self._config.max_latency_ms:
                results = tuple(
                    result
                    for result in batch.results
                    if (result.source, result.model, result.preprocessing)
                    in self._primary_keys
                )
                elements = tuple(self._pipeline.fuse_results(list(results)))
                fallback_used = False
                statuses = [
                    OcrProviderStatus(
                        item.provider, item.model, "skipped", item.fallback, 0
                    )
                    if item.fallback and item.state == "success"
                    else item
                    for item in statuses
                ]
                statuses.append(
                    OcrProviderStatus(
                        FUSION_STATUS_PROVIDER,
                        "adapter",
                        "deadline_exceeded",
                        False,
                        len(results),
                    )
                )
            # 採用する結果だけを履歴へ確定する（期限超過で返さないfallback結果は残さない）
            self._pipeline.commit_history(results)
            ordered_results = sorted(results, key=lambda result: -result.confidence)
            if len(results) > self._config.max_results:
                statuses.append(
                    OcrProviderStatus(
                        FUSION_STATUS_PROVIDER,
                        "adapter",
                        "truncated_results",
                        False,
                        len(results),
                    )
                )
                results = tuple(ordered_results[: self._config.max_results])
            if len(elements) > self._config.max_results:
                ordered = sorted(elements, key=lambda element: -element.confidence)
                statuses.append(
                    OcrProviderStatus(
                        FUSION_STATUS_PROVIDER,
                        "adapter",
                        "truncated",
                        False,
                        len(elements),
                    )
                )
                elements = tuple(ordered[: self._config.max_results])
            # fallbackの判定理由は、上流で記録された分（no_elementsなど）を含めて引き継ぐ
            return OcrBatch(
                batch.frame_id,
                tuple(results),
                tuple(elements),
                tuple(statuses),
                fallback_used,
                batch.fallback_reasons,
            )

    # {
    #   "責務": "時間方向の履歴を捨て、新しい世代の融合を始められるようにする",
    #   "処理": "同じ提供元の設定でパイプラインを作り直す（提供元そのものは作り直さない）",
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"closed後の呼び出し": "RuntimeErrorを送出する"}
    # }
    def reset(self) -> None:
        with self._lock:
            self._ensure_open()
            self._pipeline = self._build_pipeline()

    # {
    #   "責務": "所有するOCR提供元を1回だけ解放する",
    #   "処理": [
    #     "2回目以降は何もしない",
    #     "提供元のclose（存在する場合）を、同じobjectは1回だけ呼ぶ",
    #     "解放中に例外が起きても残りの提供元の解放を続け、最後に例外を送出する"
    #   ],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"提供元のclose失敗": "全提供元を試した後に最初の例外を送出する"}
    # }
    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._frame_id = None
            first_error: BaseException | None = None
            closed_ids: set[int] = set()
            for item in self._config.providers:
                provider = item.provider
                if id(provider) in closed_ids:
                    continue
                closed_ids.add(id(provider))
                close_method = getattr(provider, "close", None)
                if not callable(close_method):
                    continue
                try:
                    close_method()
                except BaseException as exc:  # 残りの提供元を解放してから送出する。
                    if first_error is None:
                        first_error = exc
            if first_error is not None:
                raise first_error

    # {
    #   "責務": "閉じた後の利用を拒否する",
    #   "処理": "closedならRuntimeErrorを送出する",
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"closed": "RuntimeErrorを送出する"}
    # }
    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("SessionOcrFusionAdapter is closed")
