"""観測の軽量な根拠を統合して、ScreenConditionを成立・未成立・不明の3値で判定する純粋な処理。

設計: doc/design/issue-385-fuzzy-condition.md
根拠が足りない・衝突する・確認できない場合は不明にする（fail-closed）。意味判定Providerは呼ばない。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ai_game_player.models import ScreenObservation
from ai_game_player.perceptual_hasher import PerceptualHasher
from ai_game_player.screen_condition_model import (
    EvidencePolarity,
    MatchStatus,
    SceneCandidate,
    ScreenCondition,
    ScreenEvidence,
    ScreenMatch,
    is_usable_hash,
    normalize_text,
)


# {
#   "責務": "MatchProfile: 利用者が数値調整しなくても使える既定の閾値と強さ（実ゲームでは未検証）",
#   "フィールド": {
#     "version": "profileの版",
#     "accept_confidence": "成立に必要な確信度（#384の外部matcher既定0.8に合わせる）",
#     "similar_at_least": "画面例と一致とみなすhash類似度の下限",
#     "different_at_most": "画面例と別の画面とみなすhash類似度の上限",
#     "different_confidence": "画面例と別の画面だった時の未成立の確信度",
#     "ocr_strength": "OCR hintが一致した時の強さ（OCR自体の確信度を掛ける）",
#     "ocr_text_only_strength": "OCRの確信度が分からない文字だけで一致した時の強さ",
#     "ui_strength": "UI hintが一致した時の強さ（要素の確信度を掛ける。単独では成立しない）",
#     "scene_contradiction_at_least": "別のSceneを反証とするのに必要な確信度",
#     "corroboration_bonus": "別の種類の正の根拠1件ごとに足す値"
#   }
# }
@dataclass(frozen=True)
class MatchProfile:
    version: str = "screen-match-v1"
    accept_confidence: float = 0.8
    similar_at_least: float = 0.9
    different_at_most: float = 0.65
    different_confidence: float = 0.8
    ocr_strength: float = 0.9
    ocr_text_only_strength: float = 0.8
    ui_strength: float = 0.6
    scene_contradiction_at_least: float = 0.8
    corroboration_bonus: float = 0.05

    # {
    #   "責務": "__post_init__: 閾値と強さの範囲を検査し、根拠なしで成立するprofileを拒否する",
    #   "処理": [
    #     "版が空でないことを確かめる",
    #     "判定の閾値と未成立の確信度は0より大きく1以下、強さと加点は0以上1以下を要求する",
    #     "別の画面とみなす上限は、一致とみなす下限より小さいことを要求する"
    #   ],
    #   "引数": "self: 構築中のprofile",
    #   "戻り値": [],
    #   "エラー": "ValueError: 型・範囲・大小関係が不正"
    # }
    def __post_init__(self) -> None:
        if type(self.version) is not str or not self.version.strip():
            raise ValueError("version must not be empty")
        for name in (
            "accept_confidence",
            "similar_at_least",
            "different_confidence",
            "scene_contradiction_at_least",
        ):
            if not _unit(getattr(self, name)):
                raise ValueError(f"{name} must be greater than 0 and at most 1")
        for name in (
            "different_at_most",
            "ocr_strength",
            "ocr_text_only_strength",
            "ui_strength",
            "corroboration_bonus",
        ):
            if _unit(getattr(self, name)) is None:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.different_at_most >= self.similar_at_least:
            raise ValueError("different_at_most must be below similar_at_least")


# {
#   "責務": "ScreenConditionMatcher: 1観測と1条件を照合して、確信度と根拠つきの判定を返す",
#   "フィールド": {"profile": "閾値profile", "hasher": "画面例の類似度に使うPerceptualHasher"}
# }
class ScreenConditionMatcher:
    # {
    #   "責務": "__init__: profileとhasherを保持する",
    #   "処理": "指定が無ければ既定値を使う。",
    #   "引数": "profile: 閾値profile, hasher: 類似度の計算器",
    #   "戻り値": []
    # }
    def __init__(
        self,
        profile: MatchProfile | None = None,
        hasher: PerceptualHasher | None = None,
    ) -> None:
        self.profile = profile or MatchProfile()
        self.hasher = hasher or PerceptualHasher()

    # {
    #   "責務": "match: 観測が条件に当てはまるかを判定する",
    #   "処理": [
    #     "条件に指定された種類の根拠だけを集める",
    #     "正と負の両方があれば不明にする",
    #     "正の根拠の最大値に裏付けの加点をして閾値以上なら成立にする",
    #     "指定した全種類の根拠が反証の時だけ未成立にする",
    #     "それ以外は不明にする"
    #   ],
    #   "引数": "condition: 条件, observation: 観測, scene: 外部のScene候補（無ければ None）",
    #   "戻り値": "ScreenMatch: 判定結果。複数frameの確定は呼出し側が行う"
    # }
    def match(
        self,
        condition: ScreenCondition,
        observation: ScreenObservation,
        scene: SceneCandidate | None = None,
    ) -> ScreenMatch:
        evidence: list[ScreenEvidence] = []
        if condition.examples:
            evidence.append(self._perceptual(condition, observation))
        if condition.ocr_hints:
            evidence.append(self._ocr(condition, observation))
        if condition.ui_hints:
            evidence.append(self._ui(condition, observation))
        if condition.scene_hints:
            evidence.append(self._scene(condition, scene))
        if condition.description is not None:
            evidence.append(
                _item(
                    "semantic",
                    EvidencePolarity.UNAVAILABLE,
                    "semantic_provider_not_connected",
                    "condition.description",
                )
            )

        positive = [e for e in evidence if e.polarity is EvidencePolarity.POSITIVE]
        negative = [e for e in evidence if e.polarity is EvidencePolarity.NEGATIVE]
        status, confidence = MatchStatus.UNKNOWN, 0.0
        if positive and negative:
            reason = "conflicting_evidence"
        elif positive:
            score = min(
                1.0,
                max(e.strength for e in positive)
                + self.profile.corroboration_bonus * (len(positive) - 1),
            )
            if score >= self.profile.accept_confidence:
                status, confidence = MatchStatus.MATCHED, score
                reason = "positive_evidence"
            else:
                reason = "weak_evidence"
        # 手がかりはORのため、全ての根拠が反証の時だけ未成立にする
        elif len(negative) == len(evidence):
            status = MatchStatus.NOT_MATCHED
            confidence = max(e.strength for e in negative)
            reason = "negative_evidence"
        elif condition.description is not None:
            reason = "semantic_judgement_required"
        else:
            reason = "insufficient_evidence"
        return ScreenMatch(
            condition.condition_id,
            status,
            confidence,
            reason,
            tuple(evidence),
            self.profile.version,
            observation.screen_id,
        )

    # {
    #   "責務": "_perceptual: 画面例との知覚類似度を根拠にする",
    #   "処理": "現在のhashが使えれば全画面例との最大類似度を求め、閾値で正・負・中立に分ける。",
    #   "引数": "condition: 条件, observation: 観測",
    #   "戻り値": "ScreenEvidence: perceptualの根拠"
    # }
    def _perceptual(
        self, condition: ScreenCondition, observation: ScreenObservation
    ) -> ScreenEvidence:
        where = "observation.features.perceptual_hash"
        current = observation.features.get("perceptual_hash")
        if not is_usable_hash(current):
            return _item(
                "perceptual", EvidencePolarity.UNAVAILABLE, "hash_unusable", where
            )
        similarity, reference_id = max(
            (
                self.hasher.similarity(example.perceptual_hash, current),
                example.reference_id,
            )
            for example in condition.examples
        )
        detail = f"similarity={similarity:.3f}"
        where = f"{where} vs example:{reference_id}"
        if similarity >= self.profile.similar_at_least:
            return _item(
                "perceptual", EvidencePolarity.POSITIVE, detail, where, similarity
            )
        if similarity <= self.profile.different_at_most:
            return _item(
                "perceptual",
                EvidencePolarity.NEGATIVE,
                detail,
                where,
                self.profile.different_confidence,
            )
        return _item("perceptual", EvidencePolarity.NEUTRAL, detail, where)

    # {
    #   "責務": "_ocr: OCR hintが観測の文字に含まれるかを根拠にする",
    #   "処理": [
    #     "ROI内のOCR候補を読み、候補が無くROIも無い時はocr_textを使う",
    #     "文字が無ければ確認不能、見つからなければ中立（読み落としがあるため反証にしない）"
    #   ],
    #   "引数": "condition: 条件, observation: 観測",
    #   "戻り値": "ScreenEvidence: ocrの根拠"
    # }
    def _ocr(
        self, condition: ScreenCondition, observation: ScreenObservation
    ) -> ScreenEvidence:
        where = "observation.features.ocr_candidates"
        texts: list[tuple[str, float]] = []
        for item in _items_in_roi(observation, "ocr_candidates", condition.roi):
            confidence = _unit(item.get("confidence"))
            text = item.get("text")
            if type(text) is str and confidence is not None:
                texts.append(
                    (normalize_text(text), self.profile.ocr_strength * confidence)
                )
        if "ocr_candidates" not in observation.features and condition.roi is None:
            where = "observation.ocr_text"
            texts = [
                (normalize_text(str(text)), self.profile.ocr_text_only_strength)
                for text in observation.ocr_text
            ]
        texts = [(text, strength) for text, strength in texts if text]
        if not texts:
            return _item("ocr", EvidencePolarity.UNAVAILABLE, "no_text", where)
        found = [
            (strength, hint)
            for hint in condition.ocr_hints
            for text, strength in texts
            if normalize_text(hint) in text
        ]
        if not found:
            return _item("ocr", EvidencePolarity.NEUTRAL, "hint_not_found", where)
        strength, hint = max(found)
        return _item(
            "ocr", EvidencePolarity.POSITIVE, f"hint_found={hint}", where, strength
        )

    # {
    #   "責務": "_ui: 期待する種類の検出要素があるかを根拠にする",
    #   "処理": "ROI内の検出要素のelement_typeを比べる。無いことは反証にしない。",
    #   "引数": "condition: 条件, observation: 観測",
    #   "戻り値": "ScreenEvidence: uiの根拠"
    # }
    def _ui(
        self, condition: ScreenCondition, observation: ScreenObservation
    ) -> ScreenEvidence:
        where = "observation.features.detected_elements"
        elements = _items_in_roi(observation, "detected_elements", condition.roi)
        if not elements:
            return _item("ui", EvidencePolarity.UNAVAILABLE, "no_elements", where)
        hints = {normalize_text(hint) for hint in condition.ui_hints}
        strengths = [
            self.profile.ui_strength * confidence
            for element in elements
            if normalize_text(str(element.get("element_type", ""))) in hints
            and (confidence := _unit(element.get("confidence"))) is not None
        ]
        if not strengths:
            return _item("ui", EvidencePolarity.NEUTRAL, "type_not_found", where)
        return _item(
            "ui",
            EvidencePolarity.POSITIVE,
            f"matched_elements={len(strengths)}",
            where,
            max(strengths),
        )

    # {
    #   "責務": "_scene: 外部のScene候補がhintと合うかを根拠にする",
    #   "処理": "一致は候補の確信度を強さにする（0は中立）。確信度の高い別Sceneだけを反証にする。",
    #   "引数": "condition: 条件, scene: Scene候補",
    #   "戻り値": "ScreenEvidence: sceneの根拠"
    # }
    def _scene(
        self, condition: ScreenCondition, scene: SceneCandidate | None
    ) -> ScreenEvidence:
        where = "scene_candidate"
        if scene is None:
            return _item("scene", EvidencePolarity.UNAVAILABLE, "no_scene", where)
        hints = {normalize_text(hint) for hint in condition.scene_hints}
        if normalize_text(scene.scene_id) in hints:
            return _item(
                "scene",
                EvidencePolarity.POSITIVE,
                "scene_hint_matched",
                where,
                float(scene.confidence),
            )
        if scene.confidence >= self.profile.scene_contradiction_at_least:
            return _item(
                "scene",
                EvidencePolarity.NEGATIVE,
                "other_scene",
                where,
                float(scene.confidence),
            )
        return _item("scene", EvidencePolarity.NEUTRAL, "scene_uncertain", where)


# {
#   "責務": "_item: 根拠1件を作る",
#   "処理": "引数をScreenEvidenceへ詰める。強さ0の正・負の根拠は中立にし、件数に数えさせない。",
#   "引数": "source: 種類, polarity: 向き, detail: 理由, provenance: 出所, strength: 強さ",
#   "戻り値": "ScreenEvidence: 根拠"
# }
def _item(
    source: str,
    polarity: EvidencePolarity,
    detail: str,
    provenance: str,
    strength: float = 0.0,
) -> ScreenEvidence:
    counted = (EvidencePolarity.POSITIVE, EvidencePolarity.NEGATIVE)
    if polarity in counted and strength <= 0:
        polarity = EvidencePolarity.NEUTRAL
    return ScreenEvidence(source, polarity, strength, detail, provenance)


# {
#   "責務": "_unit: 値を0以上1以下の有限な数として取り出す",
#   "処理": "bool・数以外・範囲外・NaNは None にする。",
#   "引数": "value: 検査する値",
#   "戻り値": "float | None: 使える値"
# }
def _unit(value: object) -> float | None:
    if type(value) not in (int, float) or not 0 <= value <= 1:
        return None
    return float(value)


# {
#   "責務": "_items_in_roi: 観測の辞書列から、ROI内に中心がある項目を取り出す",
#   "処理": [
#     "listでない値と辞書でない要素は捨てる",
#     "ROIがある時は、幅と高さが正のbboxまたはx/y/width/heightを持つ項目の中心だけを判定する"
#   ],
#   "引数": "observation: 観測, key: featuresのキー, roi: 矩形（無ければ全件）",
#   "戻り値": "list[dict[str, Any]]: 対象の項目"
# }
def _items_in_roi(
    observation: ScreenObservation,
    key: str,
    roi: tuple[int, int, int, int] | None,
) -> list[dict[str, Any]]:
    raw = observation.features.get(key)
    if not isinstance(raw, list):
        return []
    items = [item for item in raw if isinstance(item, dict)]
    if roi is None:
        return items
    left, top, width, height = roi
    result = []
    for item in items:
        box = item.get("bbox") or tuple(
            item.get(name) for name in ("x", "y", "width", "height")
        )
        if (
            not isinstance(box, (list, tuple))
            or len(box) != 4
            or any(
                type(value) not in (int, float) or not math.isfinite(value)
                for value in box
            )
            or min(box[2], box[3]) <= 0
        ):
            continue
        center_x = box[0] + box[2] / 2
        center_y = box[1] + box[3] / 2
        if left <= center_x < left + width and top <= center_y < top + height:
            result.append(item)
    return result
