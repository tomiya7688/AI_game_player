import json
from dataclasses import dataclass
from hashlib import sha1
from math import floor, isfinite
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame


class UiDetectorProvider(Protocol):
    name: str

    # {
    #   "責務": "汎用・軽量の検出providerの共通の形を定義する。",
    #   "処理": [
    #     "frameから要素を検出する"
    #   ],
    #   "引数": {
    #     "frame": "検出する画面"
    #   },
    #   "戻り値": {
    #     "list[DetectedElement]": "検出した要素の列"
    #   }
    # }
    def detect(self, frame: ScreenFrame) -> list[DetectedElement]: ...


class DetectorProviderAdapter:
    """Adapts existing detectors such as BrightRegionDetector to a UI provider."""

    def __init__(self, name: str, detector: Any) -> None:
        self.name = name
        self.detector = detector

    def detect(self, frame: ScreenFrame) -> list[DetectedElement]:
        return list(self.detector.detect(frame))


@dataclass(frozen=True)
class UiProviderConfig:
    provider: UiDetectorProvider
    weight: float = 1.0
    enabled: bool = True
    generic: bool = True

    def __post_init__(self) -> None:
        if not isfinite(self.weight) or not 0 <= self.weight <= 1:
            raise ValueError("UI provider weight must be between 0 and 1")


@dataclass(frozen=True)
class UiProviderStatus:
    provider: str
    state: str
    generic: bool
    result_count: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


# {
#   "責務": "1回の画面認識の結果（要素・providerの状態・汎用検出の実行有無・判定理由・画面指紋）を保持する。",
#   "フィールド": {
#     "elements": "融合後の検出要素",
#     "statuses": "providerごとの実行状態",
#     "generic_used": "汎用検出を実行したかどうか",
#     "admission_reason": "汎用検出を呼んだ（または省略した）理由。explainedなら省略",
#     "fingerprint": "汎用検出を実行したときの画面指紋。省略時はNone"
#   }
# }
@dataclass(frozen=True)
class UiDetectionBatch:
    elements: tuple[DetectedElement, ...]
    statuses: tuple[UiProviderStatus, ...]
    generic_used: bool
    admission_reason: str = "no_context"
    fingerprint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "elements": [element.to_dict() for element in self.elements],
            "statuses": [status.to_dict() for status in self.statuses],
            "generic_used": self.generic_used,
            "admission_reason": self.admission_reason,
            "fingerprint": self.fingerprint,
        }


# {
#   "責務": "汎用検出の呼出し判定に必要な、呼出し側が管理する前回状態（画面世代・説明すべき領域・前回の指紋）を運ぶ。",
#   "フィールド": {
#     "scene_epoch": "現在の画面世代（呼出し側が決める）",
#     "generic_epoch": "前回の汎用検出を実行したときの画面世代。未実行ならNone",
#     "required_rois": "説明が必要な領域（x, y, width, height）の列",
#     "reference_fingerprint": "前回の汎用検出を実行したときのfingerprint()の値。無ければNone"
#   }
# }
@dataclass(frozen=True)
class UiAdmissionContext:
    scene_epoch: str
    generic_epoch: str | None = None
    required_rois: tuple[tuple[int, int, int, int], ...] = ()
    reference_fingerprint: str | None = None


# {
#   "責務": "軽量検出を先に実行し、説明されていない領域がある時だけ汎用検出を呼ぶパイプラインを表す。",
#   "フィールド": {
#     "providers": "検出providerの設定列",
#     "known_threshold": "説明に数える最小信頼度",
#     "iou_threshold": "同一要素とみなす最小IoU",
#     "grid": "変化検出の格子の一辺",
#     "change_tolerance": "変化とみなす輝度差"
#   }
# }
class UiDetectionPipeline:
    """Runs lightweight known-UI providers first and generic providers only when the known evidence leaves gaps."""

    # {
    #   "責務": "軽量providerを先に実行し、説明されていない領域がある時だけ汎用providerを実行する。",
    #   "処理": ["閾値・格子の設定を検証する", "軽量providerの結果を融合する", "判定条件を順に評価する", "必要な時だけ汎用providerを実行する"],
    #   "引数": {"providers": "検出providerの設定列", "known_threshold": "説明に数える最小信頼度", "iou_threshold": "同一要素とみなす最小IoU", "grid": "変化検出の格子の一辺", "change_tolerance": "変化とみなす輝度差（0〜255）"},
    #   "戻り値": "なし"
    # }
    def __init__(
        self,
        providers: list[UiProviderConfig],
        known_threshold: float = 0.8,
        iou_threshold: float = 0.5,
        grid: int = 8,
        change_tolerance: int = 24,
    ) -> None:
        if not 0 <= known_threshold <= 1:
            raise ValueError("known threshold must be between 0 and 1")
        if not 0 <= iou_threshold <= 1:
            raise ValueError("IoU threshold must be between 0 and 1")
        if grid < 2:
            raise ValueError("grid must be at least 2")
        if not 0 <= change_tolerance <= 255:
            raise ValueError("change tolerance must be between 0 and 255")
        self.providers = list(providers)
        self.known_threshold = known_threshold
        self.iou_threshold = iou_threshold
        self.grid = grid
        self.change_tolerance = change_tolerance

    def detect(self, frame: ScreenFrame) -> list[DetectedElement]:
        return list(self.detect_batch(frame).elements)

    # {
    #   "責務": "1枚の画面に対して軽量検出と必要時の汎用検出を行い、判定理由付きの結果を返す。",
    #   "処理": ["軽量providerを実行して融合する", "判定理由を求める", "explainedなら汎用providerを呼ばない", "それ以外は汎用providerを実行し指紋を付ける"],
    #   "引数": {"frame": "認識する画面", "context": "前回状態。Noneなら汎用検出を呼ぶ（安全側）"},
    #   "戻り値": {"UiDetectionBatch": "融合した要素、providerの状態、汎用検出の実行有無、判定理由、指紋"}
    # }
    def detect_batch(
        self, frame: ScreenFrame, *, context: UiAdmissionContext | None = None
    ) -> UiDetectionBatch:
        lightweight = [config for config in self.providers if not config.generic]
        generic = [config for config in self.providers if config.generic]
        evidence, statuses = self._run(lightweight, frame)
        lightweight_elements = self._fuse(evidence)
        reason = self._admission_reason(context, lightweight_elements, statuses, frame)
        if reason == "explained":
            statuses.extend(self._skipped(generic))
            return UiDetectionBatch(
                tuple(lightweight_elements), tuple(statuses), False, reason, None
            )
        generic_evidence, generic_statuses = self._run(generic, frame)
        evidence.extend(generic_evidence)
        statuses.extend(generic_statuses)
        # 汎用検出が失敗した画面は「実行済み」ではないので指紋を返さない（次回は no_reference で再実行される）
        generic_failed = any(status.state == "error" for status in generic_statuses)
        return UiDetectionBatch(
            tuple(self._fuse(evidence)),
            tuple(statuses),
            True,
            reason,
            None if generic_failed else self.fingerprint(frame),
        )

    # {
    #   "責務": "汎用検出を呼ぶかどうかを判定表の上から順に決め、理由を返す。",
    #   "処理": ["contextが無ければ呼ぶ", "画面世代の不一致を確認する", "軽量providerのerrorを確認する", "指紋の有無を確認する", "required_roisの説明を確認する", "説明済み領域の内側を含む画面全体の変化を確認する"],
    #   "引数": {"context": "前回状態", "lightweight_elements": "軽量検出の融合結果", "statuses": "軽量providerの状態", "frame": "今回の画面"},
    #   "戻り値": {"str": "explainedなら省略、それ以外は汎用検出を呼ぶ理由"}
    # }
    def _admission_reason(
        self,
        context: UiAdmissionContext | None,
        lightweight_elements: list[DetectedElement],
        statuses: list[UiProviderStatus],
        frame: ScreenFrame,
    ) -> str:
        if context is None:
            return "no_context"
        if (
            context.generic_epoch is None
            or context.generic_epoch != context.scene_epoch
        ):
            return "epoch_changed"
        if any(status.state == "error" for status in statuses):
            return "provider_error"
        if context.reference_fingerprint is None:
            return "no_reference"
        # 閾値未満の要素は低信頼として説明に数えない
        explained = [
            element.bbox
            for element in lightweight_elements
            if element.confidence >= self.known_threshold
        ]
        for roi in context.required_rois:
            if not any(self._iou(roi, box) >= self.iou_threshold for box in explained):
                return "unexplained_roi"
        if self._changed_since_reference(frame, context.reference_fingerprint):
            return "outside_change"
        return "explained"

    # {
    #   "責務": "画面を格子で標本化した輝度の指紋を作る。汎用検出の結果と照合する変化検出に使う。",
    #   "処理": ["各セル中心の1画素の輝度を取る", "2桁の16進数として連結する"],
    #   "引数": {"frame": "指紋を作る画面"},
    #   "戻り値": {"str": "セルごとに2桁の16進数を連結した文字列"}
    # }
    def fingerprint(self, frame: ScreenFrame) -> str:
        return "".join(format(luma, "02x") for _, _, luma in self._cells(frame))

    # {
    #   "責務": "説明済み領域の内側も含めた全セルで、参照指紋から輝度が変わったセルがあるかを判定する。",
    #   "処理": ["指紋の長さが格子と合わなければ変化ありとする", "全セル中心の輝度を参照と比べる", "輝度差が許容値を超えるセルが1つでもあれば変化ありとする"],
    #   "引数": {"frame": "今回の画面", "reference": "前回の指紋"},
    #   "戻り値": {"bool": "画面のどこかに変化があればTrue"}
    # }
    def _changed_since_reference(self, frame: ScreenFrame, reference: str) -> bool:
        cells = self._cells(frame)
        if len(reference) != 2 * len(cells):
            return True
        for index, (_, _, luma) in enumerate(cells):
            previous = int(reference[2 * index : 2 * index + 2], 16)
            if abs(previous - luma) > self.change_tolerance:
                return True
        return False

    # {
    #   "責務": "格子の各セル中心の座標と輝度を並べる。",
    #   "処理": ["セル中心の座標を画面内に収める", "BGRAから輝度（0〜255）を計算する"],
    #   "引数": {"frame": "標本化する画面"},
    #   "戻り値": {"list[tuple[int, int, int]]": "(x, y, 輝度)の列"}
    # }
    def _cells(self, frame: ScreenFrame) -> list[tuple[int, int, int]]:
        cells: list[tuple[int, int, int]] = []
        for grid_y in range(self.grid):
            y = min(
                frame.height - 1, ((2 * grid_y + 1) * frame.height) // (2 * self.grid)
            )
            for grid_x in range(self.grid):
                x = min(
                    frame.width - 1, ((2 * grid_x + 1) * frame.width) // (2 * self.grid)
                )
                offset = (y * frame.width + x) * 4
                blue, green, red = frame.bgra[offset : offset + 3]
                cells.append(
                    (x, y, min(255, (red * 299 + green * 587 + blue * 114) // 1000))
                )
        return cells

    # {
    #   "責務": "指定したproviderを順に実行し、検出結果と状態を集める。providerごとの失敗は他へ広げない。",
    #   "処理": [
    #     "providerごとに検出を実行する",
    #     "成功は要素数、失敗はエラーとして記録する",
    #     "無効なproviderは無効として記録する"
    #   ],
    #   "引数": {
    #     "configs": "実行するprovider設定の列",
    #     "frame": "検出する画面"
    #   },
    #   "戻り値": {
    #     "tuple": "(重み付きの検出結果の列, providerごとの状態の列)"
    #   }
    # }
    def _run(
        self, configs: list[UiProviderConfig], frame: ScreenFrame
    ) -> tuple[list[tuple[DetectedElement, float]], list[UiProviderStatus]]:
        evidence: list[tuple[DetectedElement, float]] = []
        statuses: list[UiProviderStatus] = []
        for config in configs:
            if not config.enabled:
                statuses.append(
                    UiProviderStatus(config.provider.name, "disabled", config.generic)
                )
                continue
            try:
                elements = config.provider.detect(frame)
                evidence.extend((element, config.weight) for element in elements)
                statuses.append(
                    UiProviderStatus(
                        config.provider.name, "success", config.generic, len(elements)
                    )
                )
            except Exception as exc:  # Providers are independent failure domains.
                statuses.append(
                    UiProviderStatus(
                        config.provider.name, "error", config.generic, error=str(exc)
                    )
                )
        return evidence, statuses

    def _skipped(self, configs: list[UiProviderConfig]) -> list[UiProviderStatus]:
        return [
            UiProviderStatus(
                config.provider.name,
                "disabled" if not config.enabled else "skipped",
                config.generic,
            )
            for config in configs
        ]

    # {
    #   "責務": "同じ要素とみなせる検出を1要素ごとのグループにまとめる。",
    #   "処理": [
    #     "既存のグループと同一判定できれば追加する",
    #     "なければ新しいグループを作る"
    #   ],
    #   "引数": {
    #     "evidence": "(検出要素, 重み)の列"
    #   },
    #   "戻り値": {
    #     "list[DetectedElement]": "グループごとに融合した要素"
    #   }
    # }
    def _fuse(
        self, evidence: list[tuple[DetectedElement, float]]
    ) -> list[DetectedElement]:
        groups: list[list[tuple[DetectedElement, float]]] = []
        for item in evidence:
            group = next(
                (group for group in groups if self._same(group[0][0], item[0])), None
            )
            if group is None:
                groups.append([item])
            else:
                group.append(item)
        return [self._element(group) for group in groups]

    def _element(self, group: list[tuple[DetectedElement, float]]) -> DetectedElement:
        representative, _ = max(group, key=lambda item: item[0].confidence * item[1])
        remaining = 1.0
        for element, weight in group:
            remaining *= 1.0 - element.confidence * weight
        confidence = round(1.0 - remaining, 6)
        sources = "+".join(sorted({element.source for element, _ in group}))
        left, top, width, height = representative.bbox
        identity = f"{representative.element_type}|{self._normalize(representative.text)}|{left}|{top}|{width}|{height}"
        return DetectedElement(
            "ui-"
            + sha1(identity.encode("utf-8"), usedforsecurity=False).hexdigest()[:10],
            representative.element_type,
            representative.bbox,
            f"ui_fusion:{sources}",
            confidence,
            representative.text,
            representative.kind,
            any(element.dangerous for element, _ in group),
        )

    def _same(self, left: DetectedElement, right: DetectedElement) -> bool:
        if (
            left.element_type != right.element_type
            or self._iou(left.bbox, right.bbox) < self.iou_threshold
        ):
            return False
        left_text = self._normalize(left.text)
        right_text = self._normalize(right.text)
        return not left_text or not right_text or left_text == right_text

    def _normalize(self, text: str | None) -> str:
        return " ".join(text.casefold().split()) if text else ""

    # {
    #   "責務": "2つのbboxの重なり率（IoU）を計算する。",
    #   "処理": [
    #     "重なりの面積と和の面積を求める",
    #     "和が0なら0を返す"
    #   ],
    #   "引数": {
    #     "left": "bbox（x, y, 幅, 高さ）",
    #     "right": "bbox（x, y, 幅, 高さ）"
    #   },
    #   "戻り値": {
    #     "float": "0以上1以下のIoU"
    #   }
    # }
    def _iou(
        self, left: tuple[int, int, int, int], right: tuple[int, int, int, int]
    ) -> float:
        lx, ly, lw, lh = left
        rx, ry, rw, rh = right
        overlap_width = max(0, min(lx + lw, rx + rw) - max(lx, rx))
        overlap_height = max(0, min(ly + lh, ry + rh) - max(ly, ry))
        overlap = overlap_width * overlap_height
        union = lw * lh + rw * rh - overlap
        return overlap / union if union else 0.0


# {
#   "責務": "2つの画素bboxの重なり率（IoU）を0から1で返す。近傍候補が別位置かを判定するために使う。",
#   "処理": [
#     "重なる幅と高さを求める",
#     "和の面積で割る"
#   ],
#   "引数": {
#     "left": "1つ目のbbox（左上x、左上y、幅、高さ）",
#     "right": "2つ目のbbox"
#   },
#   "戻り値": {
#     "float": "重なり率。面積が0なら0.0"
#   }
# }
def _bbox_overlap_ratio(
    left: tuple[int, int, int, int], right: tuple[int, int, int, int]
) -> float:
    overlap_width = max(
        0, min(left[0] + left[2], right[0] + right[2]) - max(left[0], right[0])
    )
    overlap_height = max(
        0, min(left[1] + left[3], right[1] + right[3]) - max(left[1], right[1])
    )
    overlap = overlap_width * overlap_height
    union = left[2] * left[3] + right[2] * right[3] - overlap
    return overlap / union if union else 0.0


@dataclass(frozen=True)
class UiRecognitionSample:
    sample_id: str
    game_id: str
    visual_id: str
    element_type: str
    bbox_norm: tuple[float, float, float, float]
    source: str
    confidence: float
    sample_kind: str
    text: str | None = None
    interaction_id: str | None = None
    transition_id: str | None = None

    def __post_init__(self) -> None:
        if self.sample_kind not in {"positive", "hard_negative"}:
            raise ValueError("sample kind must be positive or hard_negative")

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "UiRecognitionSample":
        return cls(
            str(value["sample_id"]),
            str(value["game_id"]),
            str(value["visual_id"]),
            str(value["element_type"]),
            tuple(float(part) for part in value["bbox_norm"]),
            str(value["source"]),
            float(value["confidence"]),
            str(value["sample_kind"]),
            str(value["text"]) if value.get("text") is not None else None,
            str(value["interaction_id"])
            if value.get("interaction_id") is not None
            else None,
            str(value["transition_id"])
            if value.get("transition_id") is not None
            else None,
        )

    def to_dict(self) -> dict[str, Any]:
        value = self.__dict__.copy()
        value["bbox_norm"] = list(self.bbox_norm)
        return value


# 横断昇格の検証条件（操作結果の一致と否定例の不在）を満たしたprototypeの印
TRANSITION_SHARED_VALIDATION = "transition_shared_v1"


@dataclass(frozen=True)
class UiPrototype:
    # {
    #   "責務": "ゲームをまたいで共有する部品（横断prototype）の位置・指紋・出所を保持する。",
    #   "フィールド": {
    #     "validation": "昇格時の検証条件の印。旧版で作られたprototypeは無い（None）"
    #   }
    # }
    prototype_id: str
    visual_id: str
    element_type: str
    bbox_norm: tuple[float, float, float, float]
    source_games: tuple[str, ...]
    confidence: float
    text: str | None = None
    validation: str | None = None

    # {
    #   "責務": "保存JSONの1件からprototypeを作る。validationが無い旧データも読めるようにする。",
    #   "処理": [
    #     "必須項目を型に変換する",
    #     "validationが無ければNoneにする"
    #   ],
    #   "引数": {
    #     "value": "保存JSONの1件"
    #   },
    #   "戻り値": {
    #     "UiPrototype": "読み込んだprototype"
    #   }
    # }
    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "UiPrototype":
        return cls(
            str(value["prototype_id"]),
            str(value["visual_id"]),
            str(value["element_type"]),
            tuple(float(part) for part in value["bbox_norm"]),
            tuple(str(game) for game in value["source_games"]),
            float(value["confidence"]),
            str(value["text"]) if value.get("text") is not None else None,
            str(value["validation"]) if value.get("validation") is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        value = self.__dict__.copy()
        value["bbox_norm"] = list(self.bbox_norm)
        value["source_games"] = list(self.source_games)
        return value


class UiRecognitionMemory:
    """Persists game-specific samples separately from validated cross-game prototypes."""

    def __init__(self, path: Path, fingerprint_grid: int = 4) -> None:
        if fingerprint_grid < 2:
            raise ValueError("fingerprint grid must be at least 2")
        self.path = path
        self.fingerprint_grid = fingerprint_grid

    def record(
        self,
        game_id: str,
        frame: ScreenFrame,
        element: DetectedElement,
        *,
        sample_kind: str = "positive",
        interaction_id: str | None = None,
        transition_id: str | None = None,
    ) -> UiRecognitionSample:
        sample = UiRecognitionSample(
            uuid4().hex,
            game_id,
            self._fingerprint(frame, element.bbox),
            element.element_type,
            self._normalize_bbox(frame, element.bbox),
            element.source,
            element.confidence,
            sample_kind,
            element.text,
            interaction_id,
            transition_id,
        )
        data = self._read()
        data["samples"].append(sample.to_dict())
        self._write(data)
        return sample

    def samples(self, game_id: str | None = None) -> list[UiRecognitionSample]:
        values = [
            UiRecognitionSample.from_dict(value) for value in self._read()["samples"]
        ]
        return [
            value for value in values if game_id is None or value.game_id == game_id
        ]

    def prototypes(self) -> list[UiPrototype]:
        return [UiPrototype.from_dict(value) for value in self._read()["prototypes"]]

    # {
    #   "責務": "ゲーム固有の記憶から、正例サンプルと一致する要素を検出する。",
    #   "処理": [
    #     "対象ゲームの正例を取り出す",
    #     "指紋の類似度が閾値以上のものを要素にする"
    #   ],
    #   "引数": {
    #     "frame": "検出する画面",
    #     "game_id": "ゲームID",
    #     "similarity_threshold": "一致とみなす類似度"
    #   },
    #   "戻り値": {
    #     "list[DetectedElement]": "一致した要素の列"
    #   }
    # }
    def detect_game(
        self, frame: ScreenFrame, game_id: str, similarity_threshold: float = 0.88
    ) -> list[DetectedElement]:
        return self._detect_samples(
            frame,
            [
                sample
                for sample in self.samples(game_id)
                if sample.sample_kind == "positive"
            ],
            similarity_threshold,
            f"ui_memory:{game_id}",
        )

    # {
    #   "責務": "同じ見た目と同じ操作結果を持つ要素だけを、ゲーム横断のprototypeへ昇格する。",
    #   "処理": [
    #     "正例を（visual_id, element_type）ごとに集める",
    #     "同じ見た目の否定例がある組は昇格しない",
    #     "transition_idごとに一致するゲーム数を数え、min_games以上のtransitionだけ使う",
    #     "使うtransitionの正例だけで位置・信頼度・文字を平均し、検証印を付けて保存する"
    #   ],
    #   "引数": {
    #     "min_games": "昇格に必要な異なるゲーム数（2以上）"
    #   },
    #   "戻り値": {
    #     "list[UiPrototype]": "今回昇格したprototypeの列（保存済み）"
    #   },
    #   "補足": "4x4輝度の一致だけでは昇格しない。transition_idが空の正例は根拠に数えない。"
    # }
    def promote_cross_game(self, min_games: int = 2) -> list[UiPrototype]:
        if min_games < 2:
            raise ValueError("cross-game prototype requires at least two games")
        all_samples = self.samples()
        negative_visuals = {
            sample.visual_id
            for sample in all_samples
            if sample.sample_kind == "hard_negative"
        }
        groups: dict[tuple[str, str], list[UiRecognitionSample]] = {}
        for sample in all_samples:
            if sample.sample_kind == "positive":
                groups.setdefault((sample.visual_id, sample.element_type), []).append(
                    sample
                )
        promoted: list[UiPrototype] = []
        for (visual_id, element_type), group in groups.items():
            if visual_id in negative_visuals:
                continue
            games_by_transition: dict[str, set[str]] = {}
            for sample in group:
                if sample.transition_id:
                    games_by_transition.setdefault(sample.transition_id, set()).add(
                        sample.game_id
                    )
            shared = {
                transition: games
                for transition, games in games_by_transition.items()
                if len(games) >= min_games
            }
            if not shared:
                continue
            samples = [sample for sample in group if sample.transition_id in shared]
            games = tuple(sorted({sample.game_id for sample in samples}))
            bbox = tuple(
                sum(sample.bbox_norm[index] for sample in samples) / len(samples)
                for index in range(4)
            )
            confidence = sum(sample.confidence for sample in samples) / len(samples)
            text = next((sample.text for sample in samples if sample.text), None)
            identity = (
                f"{visual_id}|{element_type}|{'+'.join(sorted(shared))}|"
                f"{'|'.join(games)}"
            )
            promoted.append(
                UiPrototype(
                    "prototype-"
                    + sha1(identity.encode("utf-8"), usedforsecurity=False).hexdigest()[
                        :10
                    ],
                    visual_id,
                    element_type,
                    bbox,
                    games,
                    round(confidence, 6),
                    text,
                    TRANSITION_SHARED_VALIDATION,
                )
            )
        data = self._read()
        data["prototypes"] = [prototype.to_dict() for prototype in promoted]
        self._write(data)
        return promoted

    # {
    #   "責務": "ゲーム間で共有する部品（prototype）と一致する要素を検出する。",
    #   "処理": [
    #     "各prototypeの位置を画面に合わせる",
    #     "指紋の類似度が閾値以上なら要素にする"
    #   ],
    #   "引数": {
    #     "frame": "検出する画面",
    #     "similarity_threshold": "一致とみなす類似度"
    #   },
    #   "戻り値": {
    #     "list[DetectedElement]": "一致した要素の列"
    #   }
    # }
    def detect_prototypes(
        self, frame: ScreenFrame, similarity_threshold: float = 0.92
    ) -> list[DetectedElement]:
        result: list[DetectedElement] = []
        for prototype in self.prototypes():
            # 検証印が無い旧版のprototypeは、操作結果の一致を確かめていないため転用しない
            if prototype.validation != TRANSITION_SHARED_VALIDATION:
                continue
            saved = self._denormalize_bbox(frame, prototype.bbox_norm)
            match = self._best_match(
                frame, saved, prototype.visual_id, similarity_threshold
            )
            if match is None:
                continue
            bbox, similarity = match
            result.append(
                DetectedElement(
                    prototype.prototype_id,
                    prototype.element_type,
                    bbox,
                    "ui_cross_game_prototype",
                    round(min(1.0, prototype.confidence * similarity), 6),
                    prototype.text,
                )
            )
        return result

    # {
    #   "責務": "サンプル群を画面と照合し、指紋の類似度が閾値以上の要素を作る。",
    #   "処理": [
    #     "各サンプルの位置を画面に合わせる",
    #     "同じ保存位置と指紋の照合は1回の呼び出し内で再利用する",
    #     "指紋の類似度を計算する",
    #     "閾値以上なら要素を作る"
    #   ],
    #   "引数": {
    #     "frame": "検出する画面",
    #     "samples": "照合するサンプルの列",
    #     "threshold": "一致とみなす類似度",
    #     "source": "要素の出所名"
    #   },
    #   "戻り値": {
    #     "list[DetectedElement]": "一致した要素の列"
    #   }
    # }
    def _detect_samples(
        self,
        frame: ScreenFrame,
        samples: list[UiRecognitionSample],
        threshold: float,
        source: str,
    ) -> list[DetectedElement]:
        result: list[DetectedElement] = []
        # 操作のたびに同じUIが記録されるため、同じ画素領域と指紋の探索は繰り返さない
        matches: dict[
            tuple[tuple[int, int, int, int], str],
            tuple[tuple[int, int, int, int], float] | None,
        ] = {}
        for sample in samples:
            saved = self._denormalize_bbox(frame, sample.bbox_norm)
            key = (saved, sample.visual_id)
            if key not in matches:
                matches[key] = self._best_match(
                    frame, saved, sample.visual_id, threshold
                )
            match = matches[key]
            if match is None:
                continue
            bbox, similarity = match
            result.append(
                DetectedElement(
                    "known-" + sample.sample_id[:10],
                    sample.element_type,
                    bbox,
                    source,
                    round(min(1.0, sample.confidence * similarity), 6),
                    sample.text,
                )
            )
        return result

    # {
    #   "責務": "保存位置の近傍を探索し、指紋が最も近い位置を1つ確定する。曖昧なら確定しない。",
    #   "処理": [
    #     "保存bboxの周囲（幅・高さの25%）を一辺の1/4刻みで候補にする",
    #     "参照指紋を整数列にし、閾値を満たせる輝度差の合計の上限を求める",
    #     "各候補の輝度差を足し、上限を超えた時点でその候補を捨てる",
    #     "残った候補の類似度を求め、最大の候補を選ぶ",
    #     "閾値以上の候補が無ければ確定しない",
    #     "重ならない別位置に、最大と0.01以内の閾値以上の候補があれば曖昧として確定しない"
    #   ],
    #   "引数": {
    #     "frame": "検出する画面",
    #     "saved": "保存時の画素単位のbbox",
    #     "visual_id": "参照の4x4輝度指紋",
    #     "threshold": "一致とみなす類似度"
    #   },
    #   "戻り値": {
    #     "tuple[tuple[int, int, int, int], float] | None": "確定した位置と類似度。確定しない時はNone"
    #   },
    #   "補足": "均一な背景など同じ見た目が広がる場合は曖昧として確定しない（fail-closed）"
    # }
    def _best_match(
        self,
        frame: ScreenFrame,
        saved: tuple[int, int, int, int],
        visual_id: str,
        threshold: float,
    ) -> tuple[tuple[int, int, int, int], float] | None:
        left, top, width, height = self._clamp_bbox(frame, saved)
        margin_x = max(1, round(width * 0.25))
        margin_y = max(1, round(height * 0.25))
        step = max(1, min(width, height) // 8)
        offsets_x = sorted(set(range(-margin_x, margin_x + 1, step)) | {0})
        offsets_y = sorted(set(range(-margin_y, margin_y + 1, step)) | {0})
        cells = self.fingerprint_grid * self.fingerprint_grid
        comparable = len(visual_id) == cells
        reference = [int(digit, 16) for digit in visual_id] if comparable else []
        # 上限は_similarityと同じ式で決め、境界の丸め誤差で判定が変わらないようにする
        limit = -1
        if comparable:
            for distance in range(15 * cells + 1):
                if 1.0 - distance / (15 * cells) < threshold:
                    break
                limit = distance
        points: dict[tuple[int, int], list[tuple[int, int]]] = {}
        # 閾値未満の候補は、確定・中心化・曖昧判定のどれにも使わないので保持しない
        candidates: dict[tuple[int, int, int, int], float] = {}
        for dy in offsets_y:
            for dx in offsets_x:
                candidate = self._clamp_bbox(
                    frame, (left + dx, top + dy, width, height)
                )
                if candidate in candidates:
                    continue
                if not comparable:
                    # 格子数が違う指紋は類似度0として扱う（_similarityと同じ）
                    if threshold <= 0.0:
                        candidates[candidate] = 0.0
                    continue
                size = candidate[2:]
                if size not in points:
                    points[size] = self._sample_points(*size)
                distance = self._distance_within(
                    frame, candidate, points[size], reference, limit
                )
                if distance is not None:
                    candidates[candidate] = 1.0 - distance / (15 * cells)
        if not candidates:
            return None
        best_similarity = max(candidates.values())
        # 指紋の解像度（格子の間隔）内では同点の位置が並ぶため、最大の並びの中心を採る
        plateau = [
            candidate
            for candidate, similarity in candidates.items()
            if best_similarity - similarity <= 1e-9
        ]
        center = self._plateau_center(candidates, plateau)
        for candidate, similarity in candidates.items():
            # 中心から離れた別位置にも同程度に一致する候補があれば、位置を決められないので確定しない
            if (
                similarity >= threshold
                and best_similarity - similarity <= 0.01
                and _bbox_overlap_ratio(candidate, center) < 0.5
            ):
                return None
        return center, best_similarity

    # {
    #   "責務": "最大類似度の候補群の中心を、画素単位のbboxとして返す。",
    #   "処理": [
    #     "同点（最大類似度）の候補を集める",
    #     "左上の座標の平均を四捨五入する",
    #     "幅と高さは候補の先頭に合わせる"
    #   ],
    #   "引数": {
    #     "candidates": "候補bboxと類似度の対応",
    #     "plateau": "中心を求める候補の列。省略時は最大類似度の候補"
    #   },
    #   "戻り値": {
    #     "tuple[int, int, int, int]": "中心のbbox"
    #   },
    #   "補足": "中心化で1px未満の偏りを抑える。指紋の解像度を超える精度は出ない"
    # }
    def _plateau_center(
        self,
        candidates: dict[tuple[int, int, int, int], float],
        plateau: list[tuple[int, int, int, int]] | None = None,
    ) -> tuple[int, int, int, int]:
        if plateau is None:
            best = max(candidates.values())
            plateau = [key for key, value in candidates.items() if value == best]
        count = len(plateau)
        left = floor(sum(item[0] for item in plateau) / count + 0.5)
        top = floor(sum(item[1] for item in plateau) / count + 0.5)
        return left, top, plateau[0][2], plateau[0][3]

    # {
    #   "責務": "指紋の各区画で読む画素の、bbox左上からの位置を返す。",
    #   "処理": ["区画の中心を_fingerprintと同じ整数式で求め、同じ順に並べる"],
    #   "引数": {
    #     "width": "bboxの幅",
    #     "height": "bboxの高さ"
    #   },
    #   "戻り値": {
    #     "list[tuple[int, int]]": "（横, 縦）の位置の列"
    #   }
    # }
    def _sample_points(self, width: int, height: int) -> list[tuple[int, int]]:
        cells = 2 * self.fingerprint_grid
        return [
            (
                ((2 * grid_x + 1) * width) // cells,
                ((2 * grid_y + 1) * height) // cells,
            )
            for grid_y in range(self.fingerprint_grid)
            for grid_x in range(self.fingerprint_grid)
        ]

    # {
    #   "責務": "候補と参照指紋の輝度差の合計を求め、上限を超えたら打ち切る。",
    #   "処理": [
    #     "区画ごとに画素の輝度を16段階にし、参照との差を足す",
    #     "合計が上限を超えた時点で終える"
    #   ],
    #   "引数": {
    #     "frame": "検出する画面",
    #     "bbox": "画面内に収めた候補の位置",
    #     "points": "_sample_pointsが返した画素の位置",
    #     "reference": "参照指紋の整数列",
    #     "limit": "許す輝度差の合計の上限"
    #   },
    #   "戻り値": {
    #     "int | None": "輝度差の合計。上限を超える場合はNone"
    #   }
    # }
    def _distance_within(
        self,
        frame: ScreenFrame,
        bbox: tuple[int, int, int, int],
        points: list[tuple[int, int]],
        reference: list[int],
        limit: int,
    ) -> int | None:
        if limit < 0:
            return None
        left, top = bbox[0], bbox[1]
        pixels = frame.bgra
        stride = frame.width
        distance = 0
        for (x, y), expected in zip(points, reference):
            offset = ((top + y) * stride + left + x) * 4
            brightness = (
                pixels[offset + 2] * 299
                + pixels[offset + 1] * 587
                + pixels[offset] * 114
            ) // 1000
            distance += abs(expected - (brightness >> 4))
            if distance > limit:
                return None
        return distance

    def _fingerprint(self, frame: ScreenFrame, bbox: tuple[int, int, int, int]) -> str:
        left, top, width, height = self._clamp_bbox(frame, bbox)
        values: list[str] = []
        for grid_y in range(self.fingerprint_grid):
            y = min(
                frame.height - 1,
                top + ((2 * grid_y + 1) * height) // (2 * self.fingerprint_grid),
            )
            for grid_x in range(self.fingerprint_grid):
                x = min(
                    frame.width - 1,
                    left + ((2 * grid_x + 1) * width) // (2 * self.fingerprint_grid),
                )
                offset = (y * frame.width + x) * 4
                blue, green, red = frame.bgra[offset : offset + 3]
                brightness = (red * 299 + green * 587 + blue * 114) // 1000
                values.append(format(min(15, brightness // 16), "x"))
        return "".join(values)

    def _similarity(self, left: str, right: str) -> float:
        if len(left) != len(right) or not left:
            return 0.0
        distance = sum(abs(int(a, 16) - int(b, 16)) for a, b in zip(left, right))
        return 1.0 - distance / (15 * len(left))

    # {
    #   "責務": "bboxを画面サイズで割り、0から1の正規化した値にする。",
    #   "処理": [
    #     "bboxを画面内に収める",
    #     "幅と高さで割る"
    #   ],
    #   "引数": {
    #     "frame": "基準の画面",
    #     "bbox": "画素単位のbbox"
    #   },
    #   "戻り値": {
    #     "tuple": "正規化したbbox"
    #   }
    # }
    def _normalize_bbox(
        self, frame: ScreenFrame, bbox: tuple[int, int, int, int]
    ) -> tuple[float, float, float, float]:
        left, top, width, height = self._clamp_bbox(frame, bbox)
        return (
            left / frame.width,
            top / frame.height,
            width / frame.width,
            height / frame.height,
        )

    # {
    #   "責務": "正規化されたbboxを画面の画素単位に戻す。",
    #   "処理": [
    #     "画面サイズを掛けて丸める",
    #     "幅と高さは1以上にする",
    #     "画面内に収める"
    #   ],
    #   "引数": {
    #     "frame": "基準の画面",
    #     "bbox": "正規化したbbox"
    #   },
    #   "戻り値": {
    #     "tuple": "画素単位のbbox"
    #   }
    # }
    def _denormalize_bbox(
        self, frame: ScreenFrame, bbox: tuple[float, float, float, float]
    ) -> tuple[int, int, int, int]:
        left = round(bbox[0] * frame.width)
        top = round(bbox[1] * frame.height)
        width = max(1, round(bbox[2] * frame.width))
        height = max(1, round(bbox[3] * frame.height))
        return self._clamp_bbox(frame, (left, top, width, height))

    # {
    #   "責務": "bboxを画面内に収め、幅と高さを1以上にする。",
    #   "処理": [
    #     "左上を画面内に収める",
    #     "幅と高さを画面の残りに収める"
    #   ],
    #   "引数": {
    #     "frame": "基準の画面",
    #     "bbox": "画素単位のbbox"
    #   },
    #   "戻り値": {
    #     "tuple": "画面内に収めたbbox"
    #   }
    # }
    def _clamp_bbox(
        self, frame: ScreenFrame, bbox: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int]:
        left, top, width, height = bbox
        left = min(max(0, left), frame.width - 1)
        top = min(max(0, top), frame.height - 1)
        width = max(1, min(width, frame.width - left))
        height = max(1, min(height, frame.height - top))
        return left, top, width, height

    def _read(self) -> dict[str, list[dict[str, Any]]]:
        if not self.path.exists():
            return {"samples": [], "prototypes": []}
        value = json.loads(self.path.read_text(encoding="utf-8"))
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("samples"), list)
            or not isinstance(value.get("prototypes"), list)
        ):
            raise ValueError(
                "UI recognition memory must contain samples and prototypes arrays"
            )
        return value

    def _write(self, value: dict[str, list[dict[str, Any]]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(f".{uuid4().hex}.tmp")
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(self.path)


class KnownUiDetector:
    name = "known_ui"

    def __init__(
        self,
        memory: UiRecognitionMemory,
        game_id: str,
        similarity_threshold: float = 0.88,
    ) -> None:
        self.memory = memory
        self.game_id = game_id
        self.similarity_threshold = similarity_threshold

    def detect(self, frame: ScreenFrame) -> list[DetectedElement]:
        return self.memory.detect_game(frame, self.game_id, self.similarity_threshold)


class CrossGamePrototypeDetector:
    name = "cross_game_prototype"

    def __init__(
        self, memory: UiRecognitionMemory, similarity_threshold: float = 0.92
    ) -> None:
        self.memory = memory
        self.similarity_threshold = similarity_threshold

    def detect(self, frame: ScreenFrame) -> list[DetectedElement]:
        return self.memory.detect_prototypes(frame, self.similarity_threshold)


@dataclass(frozen=True)
class UiTransferMetrics:
    reference_count: int
    detected_count: int
    true_positive: int
    false_positive: int
    missed: int
    precision: float
    recall: float


class UiTransferEvaluator:
    def __init__(self, iou_threshold: float = 0.5) -> None:
        self.iou_threshold = iou_threshold

    # {
    #   "責務": "検出結果を基準の要素と照合し、再現率・適合率などの指標を計算する。",
    #   "処理": [
    #     "基準の要素ごとに未使用の検出とIoU一致を探す",
    #     "一致数から指標を計算する"
    #   ],
    #   "引数": {
    #     "reference": "基準の要素",
    #     "detected": "検出した要素"
    #   },
    #   "戻り値": {
    #     "UiTransferMetrics": "一致数・誤検出・見逃し・適合率・再現率"
    #   }
    # }
    def evaluate(
        self, reference: list[DetectedElement], detected: list[DetectedElement]
    ) -> UiTransferMetrics:
        matched: set[int] = set()
        true_positive = 0
        for expected in reference:
            index = next(
                (
                    index
                    for index, actual in enumerate(detected)
                    if index not in matched and self._same(expected, actual)
                ),
                None,
            )
            if index is not None:
                matched.add(index)
                true_positive += 1
        false_positive = len(detected) - true_positive
        missed = len(reference) - true_positive
        precision = (
            true_positive / len(detected)
            if detected
            else (1.0 if not reference else 0.0)
        )
        recall = true_positive / len(reference) if reference else 1.0
        return UiTransferMetrics(
            len(reference),
            len(detected),
            true_positive,
            false_positive,
            missed,
            precision,
            recall,
        )

    def _same(self, left: DetectedElement, right: DetectedElement) -> bool:
        if left.element_type != right.element_type:
            return False
        if (
            left.text
            and right.text
            and " ".join(left.text.casefold().split())
            != " ".join(right.text.casefold().split())
        ):
            return False
        return self._iou(left.bbox, right.bbox) >= self.iou_threshold

    # {
    #   "責務": "2つのbboxの重なり率（IoU）を計算する。",
    #   "処理": [
    #     "重なりの面積と和の面積を求める",
    #     "和が0なら0を返す"
    #   ],
    #   "引数": {
    #     "left": "bbox（x, y, 幅, 高さ）",
    #     "right": "bbox（x, y, 幅, 高さ）"
    #   },
    #   "戻り値": {
    #     "float": "0以上1以下のIoU"
    #   }
    # }
    def _iou(
        self, left: tuple[int, int, int, int], right: tuple[int, int, int, int]
    ) -> float:
        lx, ly, lw, lh = left
        rx, ry, rw, rh = right
        overlap_width = max(0, min(lx + lw, rx + rw) - max(lx, rx))
        overlap_height = max(0, min(ly + lh, ry + rh) - max(ly, ry))
        overlap = overlap_width * overlap_height
        union = lw * lh + rw * rh - overlap
        return overlap / union if union else 0.0


@dataclass(frozen=True)
class UiDetectionImpact:
    recall: float
    decision_error: bool
    execution_error: bool


class UiDetectionImpactEvaluator:
    def __init__(self, transfer_evaluator: UiTransferEvaluator | None = None) -> None:
        self.transfer_evaluator = transfer_evaluator or UiTransferEvaluator()

    def assess(
        self,
        reference: list[DetectedElement],
        detected: list[DetectedElement],
        expected_action_id: str | None = None,
        decision_action_id: str | None = None,
        execution_action_id: str | None = None,
    ) -> UiDetectionImpact:
        metrics = self.transfer_evaluator.evaluate(reference, detected)
        decision_error = (
            expected_action_id is not None and decision_action_id != expected_action_id
        )
        execution_error = (
            expected_action_id is not None
            and execution_action_id is not None
            and execution_action_id != expected_action_id
        )
        return UiDetectionImpact(metrics.recall, decision_error, execution_error)
