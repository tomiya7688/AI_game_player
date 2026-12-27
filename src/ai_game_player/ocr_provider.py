from collections import deque
from dataclasses import dataclass
from hashlib import sha1
from math import isfinite
from typing import Any, Protocol

from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame


@dataclass(frozen=True)
class OcrResult:
    text: str
    bbox: tuple[int, int, int, int]
    confidence: float
    source: str
    model: str
    preprocessing: str = "default"
    frame_id: str = ""
    kind: str = "click"
    dangerous: bool = False

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("OCR text must not be empty")
        if len(self.bbox) != 4 or self.bbox[2] <= 0 or self.bbox[3] <= 0:
            raise ValueError("OCR bbox must be (x, y, positive_width, positive_height)")
        if not isfinite(self.confidence) or not 0 <= self.confidence <= 1:
            raise ValueError("OCR confidence must be between 0 and 1")
        if not self.source.strip():
            raise ValueError("OCR source must not be empty")
        if not self.model.strip():
            raise ValueError("OCR model must not be empty")
        if not self.preprocessing.strip():
            raise ValueError("OCR preprocessing must not be empty")

    @classmethod
    def from_dict(
        cls,
        value: dict[str, Any],
        *,
        source: str,
        model: str,
        preprocessing: str = "default",
        frame_id: str = "",
    ) -> "OcrResult":
        x = int(value.get("x", 0))
        y = int(value.get("y", 0))
        width = int(value.get("width", 0))
        height = int(value.get("height", 0))
        return cls(
            str(value.get("text", "")).strip(),
            (x, y, width, height),
            float(value.get("confidence", 0.0)),
            str(value.get("source", source)),
            str(value.get("model", model)),
            str(value.get("preprocessing", preprocessing)),
            str(value.get("frame_id", frame_id)),
            str(value.get("kind", "click")),
            bool(value.get("dangerous", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class OcrProvider(Protocol):
    name: str
    model: str
    preprocessing: str

    # {
    #   "責務": "1Frameを認識し、OCR結果の一覧を返す",
    #   "処理": "提供元の実装に任せる",
    #   "引数": {"frame": "認識対象の画面", "frame_id": "結果に入れる識別子"},
    #   "戻り値": "OcrResultの一覧"
    # }
    def recognize(self, frame: ScreenFrame, frame_id: str = "") -> list[OcrResult]: ...


class RecognizerOcrProvider:
    """Adapts the existing dict-based OCR recognizers to the provider contract."""

    def __init__(
        self, recognizer: Any, name: str, model: str, preprocessing: str = "default"
    ) -> None:
        self.recognizer = recognizer
        self.name = name
        self.model = model
        self.preprocessing = preprocessing

    def recognize(self, frame: ScreenFrame, frame_id: str = "") -> list[OcrResult]:
        values = self.recognizer.recognize(frame)
        return [
            OcrResult.from_dict(
                value,
                source=self.name,
                model=self.model,
                preprocessing=self.preprocessing,
                frame_id=frame_id,
            )
            for value in values
            if isinstance(value, dict) and str(value.get("text", "")).strip()
        ]


@dataclass(frozen=True)
class OcrProviderConfig:
    provider: OcrProvider
    weight: float = 1.0
    enabled: bool = True
    fallback: bool = False

    def __post_init__(self) -> None:
        if not isfinite(self.weight) or not 0 <= self.weight <= 1:
            raise ValueError("OCR provider weight must be between 0 and 1")


@dataclass(frozen=True)
class OcrProviderStatus:
    provider: str
    model: str
    state: str
    fallback: bool
    result_count: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


# {
#   "責務": "fallbackを必要とした重要ROIの条件と理由を1件分表す",
#   "フィールド": {
#     "roi_id": "理由の対象ROIの識別子（全体判定の時は frame）",
#     "code": "missing・low_confidence・kind_mismatch・expected_missing・max_confidence_below_threshold・no_elements のいずれか",
#     "candidate_count": "ROIに重なった要素の数"
#   }
# }
@dataclass(frozen=True)
class OcrFallbackReason:
    roi_id: str
    code: str
    candidate_count: int = 0

    # {
    #   "責務": "理由を検査用の辞書へ変換する",
    #   "処理": "フィールドをそのまま辞書にする",
    #   "引数": {},
    #   "戻り値": "roi_id・code・candidate_countを持つ辞書"
    # }
    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


# {
#   "責務": "fallbackの判断対象となる重要ROIと、そこに期待する要素の条件を表す",
#   "フィールド": {
#     "roi_id": "ROIの識別子（空不可）",
#     "bbox": "ROIの矩形（x, y, 幅, 高さ）。幅と高さは正の値",
#     "kind": "text（文字）または numeric（数値。数字を含む要素が必要）",
#     "expected_text": "ROIに必ず現れるべき文字列（任意。空白と大文字小文字を無視して比べる）"
#   }
# }
@dataclass(frozen=True)
class OcrRoiRequirement:
    roi_id: str
    bbox: tuple[int, int, int, int]
    kind: str = "text"
    expected_text: str | None = None

    # {
    #   "責務": "ROI条件の値が判定に使える形かを検査する",
    #   "処理": ["識別子・矩形・種別・期待文字列を順に検査する", "不正な値は ValueError にする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not self.roi_id.strip():
            raise ValueError("OCR ROI id must not be empty")
        if len(self.bbox) != 4 or self.bbox[2] <= 0 or self.bbox[3] <= 0:
            raise ValueError(
                "OCR ROI bbox must be (x, y, positive_width, positive_height)"
            )
        if self.kind not in ("text", "numeric"):
            raise ValueError("OCR ROI kind must be 'text' or 'numeric'")
        if self.expected_text is not None and not self.expected_text.strip():
            raise ValueError("OCR ROI expected text must not be blank")


@dataclass(frozen=True)
class OcrBatch:
    frame_id: str
    results: tuple[OcrResult, ...]
    elements: tuple[DetectedElement, ...]
    statuses: tuple[OcrProviderStatus, ...]
    fallback_used: bool
    # fallbackの判定理由。ROIを指定しない時は全体判定の理由が入る（既定は空）
    fallback_reasons: tuple[OcrFallbackReason, ...] = ()

    def to_candidate_dicts(self) -> list[dict[str, Any]]:
        values = []
        for element in self.elements:
            x, y, width, height = element.bbox
            values.append(
                {
                    "action_id": element.element_id,
                    "text": element.text or "",
                    "x": x,
                    "y": y,
                    "width": width,
                    "height": height,
                    "confidence": element.confidence,
                    "source": element.source,
                    "kind": element.kind,
                    "dangerous": element.dangerous,
                }
            )
        return values

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "results": [value.to_dict() for value in self.results],
            "elements": [value.to_dict() for value in self.elements],
            "statuses": [value.to_dict() for value in self.statuses],
            "fallback_used": self.fallback_used,
        }


class OcrFusionPipeline:
    """Runs interchangeable OCR providers and fuses agreeing spatial/text evidence."""

    # {
    #   "責務": "OCR提供元・閾値・重要ROIを受け取り、融合の判定条件を固定する",
    #   "処理": ["閾値・IoU・時間窓の範囲を検査する", "重要ROIが空なら全体判定（既存挙動）にする"],
    #   "引数": {
    #     "providers": "実行するOCR提供元の設定列",
    #     "fallback_threshold": "この値未満の要素をfallback判断の不足とみなす（0から1）",
    #     "iou_threshold": "同じ要素とみなす重なり率（0から1）",
    #     "temporal_window": "時間支持に使う直近Frame数（1以上）",
    #     "roi_requirements": "fallbackを判断する重要ROIの列（任意。Noneなら全体判定）"
    #   },
    #   "戻り値": []
    # }
    def __init__(
        self,
        providers: list[OcrProviderConfig],
        fallback_threshold: float = 0.55,
        iou_threshold: float = 0.4,
        temporal_window: int = 3,
        roi_requirements: list[OcrRoiRequirement] | None = None,
    ) -> None:
        if not 0 <= fallback_threshold <= 1:
            raise ValueError("fallback threshold must be between 0 and 1")
        if not 0 <= iou_threshold <= 1:
            raise ValueError("IoU threshold must be between 0 and 1")
        if temporal_window < 1:
            raise ValueError("temporal window must be positive")
        self.providers = list(providers)
        self.fallback_threshold = fallback_threshold
        self.iou_threshold = iou_threshold
        # 空のROI列は「ROI指定なし」と同じ全体判定にする（既存呼出しの挙動を変えない）
        self.roi_requirements: tuple[OcrRoiRequirement, ...] = tuple(
            roi_requirements or ()
        )
        self._history: deque[tuple[OcrResult, ...]] = deque(
            maxlen=temporal_window - 1 if temporal_window > 1 else 0
        )
        self._frame_index = 0
        self._weights = {
            (
                config.provider.name,
                config.provider.model,
                config.provider.preprocessing,
            ): config.weight
            for config in self.providers
        }

    def recognize(self, frame: ScreenFrame, frame_id: str = "") -> list[dict[str, Any]]:
        return self.recognize_batch(frame, frame_id).to_candidate_dicts()

    # {
    #   "責務": "既に得たOCR結果を既存の融合規則で要素へまとめる",
    #   "処理": "_fuseへ委譲し、提供元の実行や時間履歴は変えない",
    #   "引数": {"results": "融合対象のOcrResult列"},
    #   "戻り値": "同じ文字かつ近い位置の結果を1要素にまとめたDetectedElementの一覧"
    # }
    def fuse_results(self, results: list[OcrResult]) -> list[DetectedElement]:
        return self._fuse(list(results))

    # {
    #   "責務": "1Frameを認識し、時間履歴へ確定せずにOcrBatchを返す",
    #   "処理": ["主系を実行して融合し、必要ならfallbackを実行して再融合する", "履歴は変えない（呼び出し元がcommit_historyで確定する）"],
    #   "引数": {"frame": "認識対象の画面", "frame_id": "空なら連番を作る"},
    #   "戻り値": "OcrBatch（履歴に含まれていない現在Frameを、時間支持に数えない）"
    # }
    def recognize_batch_without_history(
        self, frame: ScreenFrame, frame_id: str = ""
    ) -> OcrBatch:
        self._frame_index += 1
        resolved_frame_id = frame_id or f"frame-{self._frame_index}"
        primary = [config for config in self.providers if not config.fallback]
        fallback = [config for config in self.providers if config.fallback]
        primary_results, statuses = self._run(primary, frame, resolved_frame_id)
        elements = self._fuse(primary_results)
        reasons = self._fallback_reasons(elements)
        fallback_used = bool(fallback) and bool(reasons)
        all_results = list(primary_results)
        if fallback_used:
            fallback_results, fallback_statuses = self._run(
                fallback, frame, resolved_frame_id
            )
            all_results.extend(fallback_results)
            statuses.extend(fallback_statuses)
            elements = self._fuse(all_results)
        else:
            statuses.extend(self._not_run_statuses(fallback))
        return OcrBatch(
            resolved_frame_id,
            tuple(all_results),
            tuple(elements),
            tuple(statuses),
            fallback_used,
            tuple(reasons),
        )

    # {
    #   "責務": "1Frameを認識し、その結果を時間履歴へ確定する",
    #   "処理": ["recognize_batch_without_historyで認識する", "返す結果を履歴へ確定する"],
    #   "引数": {"frame": "認識対象の画面", "frame_id": "空なら連番を作る"},
    #   "戻り値": "OcrBatch"
    # }
    def recognize_batch(self, frame: ScreenFrame, frame_id: str = "") -> OcrBatch:
        batch = self.recognize_batch_without_history(frame, frame_id)
        self.commit_history(batch.results)
        return batch

    # {
    #   "責務": "採用したOCR結果を時間履歴の1世代として確定する",
    #   "処理": ["履歴の上限が0より大きい時だけ、結果の組を末尾に追加する"],
    #   "引数": {"results": "履歴に残すOcrResultの列（採用したものだけ渡す）"},
    #   "戻り値": []
    # }
    def commit_history(self, results) -> None:
        if self._history.maxlen:
            self._history.append(tuple(results))

    def _run(
        self,
        configs: list[OcrProviderConfig],
        frame: ScreenFrame,
        frame_id: str,
    ) -> tuple[list[OcrResult], list[OcrProviderStatus]]:
        results: list[OcrResult] = []
        statuses: list[OcrProviderStatus] = []
        for config in configs:
            provider = config.provider
            if not config.enabled:
                statuses.append(
                    OcrProviderStatus(
                        provider.name, provider.model, "disabled", config.fallback
                    )
                )
                continue
            try:
                provider_results = provider.recognize(frame, frame_id)
                results.extend(provider_results)
                statuses.append(
                    OcrProviderStatus(
                        provider.name,
                        provider.model,
                        "success",
                        config.fallback,
                        len(provider_results),
                    )
                )
            except (
                Exception
            ) as exc:  # 提供元の失敗で、独立した他の提供元を止めないための捕捉
                statuses.append(
                    OcrProviderStatus(
                        provider.name,
                        provider.model,
                        "error",
                        config.fallback,
                        error=str(exc),
                    )
                )
        return results, statuses

    # {
    #   "責務": "実行しなかった提供元の状態を作る",
    #   "処理": "無効なら disabled、有効なら skipped の状態を提供元ごとに作る",
    #   "引数": {"configs": "実行しなかった提供元の設定列"},
    #   "戻り値": "OcrProviderStatusの一覧"
    # }
    def _not_run_statuses(
        self, configs: list[OcrProviderConfig]
    ) -> list[OcrProviderStatus]:
        return [
            OcrProviderStatus(
                config.provider.name,
                config.provider.model,
                "disabled" if not config.enabled else "skipped",
                config.fallback,
            )
            for config in configs
        ]

    # {
    #   "責務": "fallbackを必要とする理由を、ROIの指定の有無で決める",
    #   "処理": [
    #     "ROI未指定なら、要素が無い・全要素の最大confidenceが閾値未満の時に全体の理由を1件返す（既存判定と同じ）",
    #     "ROI指定ありなら、_roi_fallback_reasonsで不足したROIの理由を返す"
    #   ],
    #   "引数": {"elements": "主系の融合後の要素列"},
    #   "戻り値": "OcrFallbackReasonの列（空ならfallback不要）"
    # }
    def _fallback_reasons(
        self, elements: list[DetectedElement]
    ) -> list[OcrFallbackReason]:
        if self.roi_requirements:
            return self._roi_fallback_reasons(elements)
        if not elements:
            return [OcrFallbackReason("frame", "no_elements", 0)]
        if max(element.confidence for element in elements) < self.fallback_threshold:
            return [
                OcrFallbackReason(
                    "frame", "max_confidence_below_threshold", len(elements)
                )
            ]
        return []

    # {
    #   "責務": "重要ROIごとに、閾値以上で条件を満たす要素が揃っているかを判定し、不足を理由として返す",
    #   "処理": [
    #     "ROIと重なり率50%以上の要素を候補にする",
    #     "候補の中に条件を満たす要素が1つも無ければ、候補の状態から理由コードを決める",
    #     "条件を満たす要素があればそのROIは不足なし"
    #   ],
    #   "引数": {"elements": "主系の融合後の要素列"},
    #   "戻り値": "不足したROIごとのOcrFallbackReasonの列",
    #   "補足": {
    #     "理由コードの判定順": "missing → low_confidence → kind_mismatch → expected_missing の順に、最初に当てはまったものを使う。候補の中で最も先の段階まで進んだ状態を表す",
    #     "missing": "候補が1つも無い",
    #     "low_confidence": "候補はあるが、閾値以上の候補が1つも無い",
    #     "kind_mismatch": "閾値以上の候補はあるが、数値ROIで数字を含む候補が無い",
    #     "expected_missing": "閾値以上・数字条件を満たす候補はあるが、期待文字列に一致しない",
    #     "集約規則": "ROIごとに理由は1件だけ作る。複数の不足があれば、roi_requirementsの宣言順に並べて全件返す。同じROIの複数候補は1件の理由に集約する",
    #     "candidate_count": "confidenceに関係なく、ROIと重なり50%以上の要素数"
    #   }
    # }
    def _roi_fallback_reasons(
        self, elements: list[DetectedElement]
    ) -> list[OcrFallbackReason]:
        reasons: list[OcrFallbackReason] = []
        for roi in self.roi_requirements:
            candidates = [
                element for element in elements if self._covers(roi.bbox, element.bbox)
            ]
            if any(self._satisfies(roi, element) for element in candidates):
                continue
            # 閾値以上の候補の状態で理由を分ける（低confidenceのみなら low_confidence）
            strong = [
                element
                for element in candidates
                if element.confidence >= self.fallback_threshold
            ]
            if not candidates:
                code = "missing"
            elif not strong:
                code = "low_confidence"
            elif roi.kind == "numeric" and not any(
                self._has_digit(element.text) for element in strong
            ):
                code = "kind_mismatch"
            else:
                code = "expected_missing"
            reasons.append(OcrFallbackReason(roi.roi_id, code, len(candidates)))
        return reasons

    # {
    #   "責務": "1つの要素が重要ROIの条件（閾値・種別・期待文字列）を満たすかを判定する",
    #   "処理": "confidence・数値種別・期待文字列の3条件をすべて確認する",
    #   "引数": {"roi": "判定対象のROI条件", "element": "ROIに重なる要素"},
    #   "戻り値": "3条件をすべて満たせばTrue"
    # }
    def _satisfies(self, roi: OcrRoiRequirement, element: DetectedElement) -> bool:
        if element.confidence < self.fallback_threshold:
            return False
        if roi.kind == "numeric" and not self._has_digit(element.text):
            return False
        if roi.expected_text is not None and self._normalize(
            element.text or ""
        ) != self._normalize(roi.expected_text):
            return False
        return True

    # {
    #   "責務": "要素の矩形がROIにどれだけ含まれるかを判定する",
    #   "処理": "要素の面積に対する交差面積の割合が0.5以上かを返す",
    #   "引数": {"roi": "ROIの矩形（x, y, 幅, 高さ）", "element": "要素の矩形（x, y, 幅, 高さ）"},
    #   "戻り値": "要素の半分以上がROIに含まれればTrue"
    # }
    def _covers(
        self,
        roi: tuple[int, int, int, int],
        element: tuple[int, int, int, int],
    ) -> bool:
        roi_x, roi_y, roi_width, roi_height = roi
        x, y, width, height = element
        overlap_width = max(0, min(roi_x + roi_width, x + width) - max(roi_x, x))
        overlap_height = max(0, min(roi_y + roi_height, y + height) - max(roi_y, y))
        area = width * height
        return area > 0 and overlap_width * overlap_height * 2 >= area

    # {
    #   "責務": "文字列に数字が1文字以上含まれるかを判定する",
    #   "処理": "各文字のisdigitを調べる",
    #   "引数": {"text": "判定する文字列（Noneは空として扱う）"},
    #   "戻り値": "数字を1文字以上含めばTrue"
    # }
    def _has_digit(self, text: str | None) -> bool:
        return any(character.isdigit() for character in text or "")

    def _fuse(self, results: list[OcrResult]) -> list[DetectedElement]:
        groups: list[list[OcrResult]] = []
        for result in results:
            group = next(
                (value for value in groups if self._same(value[0], result)), None
            )
            if group is None:
                groups.append([result])
            else:
                group.append(result)
        return [self._element(group) for group in groups]

    def _element(self, group: list[OcrResult]) -> DetectedElement:
        evidence: dict[tuple[str, str, str], OcrResult] = {}
        for result in group:
            key = (result.source, result.model, result.preprocessing)
            if key not in evidence or result.confidence > evidence[key].confidence:
                evidence[key] = result
        values = list(evidence.values())
        representative = max(
            values, key=lambda result: result.confidence * self._weight(result)
        )
        remaining = 1.0
        for result in values:
            remaining *= 1.0 - result.confidence * self._weight(result)
        confidence = 1.0 - remaining
        confidence = min(
            1.0, confidence + 0.04 * self._temporal_support(representative)
        )
        sources = "+".join(sorted({result.source for result in values}))
        normalized = self._normalize(representative.text)
        x, y, width, height = representative.bbox
        identity = f"{normalized}|{x // 8}|{y // 8}|{width // 8}|{height // 8}"
        element_id = (
            "ocr-"
            + sha1(identity.encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
        )
        return DetectedElement(
            element_id,
            "text",
            representative.bbox,
            f"ocr_fusion:{sources}",
            round(confidence, 6),
            representative.text,
            representative.kind,
            representative.dangerous,
        )

    def _weight(self, result: OcrResult) -> float:
        return self._weights.get(
            (result.source, result.model, result.preprocessing), 1.0
        )

    def _temporal_support(self, result: OcrResult) -> int:
        support = 0
        for frame_results in self._history:
            if any(self._same(previous, result) for previous in frame_results):
                support += 1
        return support

    def _same(self, left: OcrResult, right: OcrResult) -> bool:
        return (
            self._normalize(left.text) == self._normalize(right.text)
            and self._iou(left.bbox, right.bbox) >= self.iou_threshold
        )

    def _normalize(self, text: str) -> str:
        return " ".join(text.casefold().split())

    # {
    #   "責務": "2つの矩形の重なり率（IoU）を返す",
    #   "処理": "交差面積を和集合面積で割る",
    #   "引数": {"left": "左の矩形（x, y, 幅, 高さ）", "right": "右の矩形（x, y, 幅, 高さ）"},
    #   "戻り値": "0から1の重なり率"
    # }
    def _iou(
        self, left: tuple[int, int, int, int], right: tuple[int, int, int, int]
    ) -> float:
        left_x, left_y, left_width, left_height = left
        right_x, right_y, right_width, right_height = right
        overlap_width = max(
            0, min(left_x + left_width, right_x + right_width) - max(left_x, right_x)
        )
        overlap_height = max(
            0, min(left_y + left_height, right_y + right_height) - max(left_y, right_y)
        )
        overlap = overlap_width * overlap_height
        union = left_width * left_height + right_width * right_height - overlap
        return overlap / union if union else 0.0


@dataclass(frozen=True)
class OcrDecisionImpact:
    recognition_error: bool
    decision_error: bool
    execution_error: bool
    impact: str

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class OcrDecisionImpactEvaluator:
    """Separates OCR mismatch from downstream wrong-decision/wrong-execution impact."""

    def assess(
        self,
        reference_text: str,
        observed_text: str,
        expected_action_id: str | None = None,
        decision_action_id: str | None = None,
        execution_action_id: str | None = None,
    ) -> OcrDecisionImpact:
        recognition_error = self._normalize(reference_text) != self._normalize(
            observed_text
        )
        decision_error = (
            expected_action_id is not None and decision_action_id != expected_action_id
        )
        execution_error = (
            expected_action_id is not None
            and execution_action_id is not None
            and execution_action_id != expected_action_id
        )
        if execution_error:
            impact = "execution_error"
        elif decision_error:
            impact = "decision_error"
        elif recognition_error:
            impact = "recognition_only"
        else:
            impact = "none"
        return OcrDecisionImpact(
            recognition_error, decision_error, execution_error, impact
        )

    def _normalize(self, text: str) -> str:
        return " ".join(text.casefold().split())
