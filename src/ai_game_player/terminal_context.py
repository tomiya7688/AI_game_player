from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

# 強い終端として扱える役割の許可リスト。字幕・ボタン・メニュー・本文は含めない。
TERMINAL_ROLES = frozenset({"terminal_overlay", "scene_center"})
# 強い終端に必要な最低確信度。
STRONG_CONFIDENCE = 0.7
# 同じ終端表示が連続して観測された回数の下限。
STABLE_PERSISTENCE = 2


# {
#   "責務": "終端らしい文字が、どの画面領域・どのSceneで・どれだけ安定して見えたかを示す不変の文脈",
#   "フィールド": {
#     "frame_ref": "判定に使った最新フレームのID",
#     "scene_id": "文字が属するScene。不明ならnull",
#     "role": "文字の役割（例: terminal_overlay）。不明ならnull",
#     "roi": "文字のある領域 (x, y, width, height)。不明ならnull",
#     "before_refs": "操作前の参照フレームID一覧",
#     "after_refs": "操作後の参照フレームID一覧",
#     "persistence_count": "同じScene・同じ領域で連続して観測したフレーム数",
#     "independent_state_evidence": "ゲーム状態など画面文字以外の独立した根拠があればtrue",
#     "confidence": "OCRと領域判定を合わせた確信度（0から1）"
#   }
# }
@dataclass(frozen=True)
class TerminalEvidenceContext:
    frame_ref: str
    scene_id: str | None = None
    role: str | None = None
    roi: tuple[int, int, int, int] | None = None
    before_refs: tuple[str, ...] = ()
    after_refs: tuple[str, ...] = ()
    persistence_count: int = 0
    independent_state_evidence: bool = False
    confidence: float = 0.0

    # {
    #   "責務": "文脈の各値が範囲内かを検証し、不正な入力を早く止める",
    #   "処理": [
    #     "frame_refが空でないことを確認する",
    #     "roiが(x, y, width, height)の整数4つで幅と高さが正であることを確認する",
    #     "persistence_countが0以上の整数、confidenceが0から1の有限値であることを確認する"
    #   ],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": "ValueError: 値が範囲外、または型が違う場合"
    # }
    def __post_init__(self) -> None:
        if not self.frame_ref.strip():
            raise ValueError("terminal context frame_ref must not be empty")
        if self.roi is not None:
            if (
                not isinstance(self.roi, tuple)
                or len(self.roi) != 4
                or not all(type(value) is int for value in self.roi)
                or self.roi[2] <= 0
                or self.roi[3] <= 0
            ):
                raise ValueError(
                    "terminal context roi must be (x, y, width, height) with positive size"
                )
        if type(self.persistence_count) is not int or self.persistence_count < 0:
            raise ValueError(
                "terminal context persistence must be a non-negative integer"
            )
        if not isfinite(self.confidence) or not 0.0 <= self.confidence <= 1.0:
            raise ValueError("terminal context confidence must be between 0 and 1")

    # {
    #   "責務": "文字の位置と役割が、終端表示として扱える条件を満たすかを返す",
    #   "処理": "役割が許可リストにあり、ROIとSceneがあり、確信度が下限以上かを確認する",
    #   "引数": [],
    #   "戻り値": "bool: 位置と役割の条件を全て満たす時true"
    # }
    def is_strong_site(self) -> bool:
        return (
            self.role in TERMINAL_ROLES
            and self.roi is not None
            and self.scene_id is not None
            and self.confidence >= STRONG_CONFIDENCE
        )

    # {
    #   "責務": "同じ終端表示が時間的に安定しているか、または独立した状態根拠で支えられているかを返す",
    #   "処理": "連続観測数が下限以上か、独立した状態根拠があるかを確認する",
    #   "引数": [],
    #   "戻り値": "bool: 安定と判断できる時true"
    # }
    def is_stable(self) -> bool:
        return (
            self.persistence_count >= STABLE_PERSISTENCE
            or self.independent_state_evidence
        )

    # {
    #   "責務": "文脈を根拠の詳細として記録できる辞書へ変換する",
    #   "処理": "各フィールドをJSONへ置ける型に変換して返す",
    #   "引数": [],
    #   "戻り値": "dict[str, object]: 文脈の全フィールド"
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "frame_ref": self.frame_ref,
            "scene_id": self.scene_id,
            "role": self.role,
            "roi": list(self.roi) if self.roi is not None else None,
            "before_refs": list(self.before_refs),
            "after_refs": list(self.after_refs),
            "persistence_count": self.persistence_count,
            "independent_state_evidence": self.independent_state_evidence,
            "confidence": self.confidence,
        }
