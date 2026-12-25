from __future__ import annotations

import unicodedata
from math import ceil
from typing import Any, Iterable

from ai_game_player.models import ScreenObservation
from ai_game_player.outcome_models import OutcomeEvidence
from ai_game_player.terminal_context import TerminalEvidenceContext


# 終端を表す語句。OCR行全体がこの語句（記号・空白を除いた形）と一致した時だけ候補にする。
_SUCCESS_TERMS = (
    "SUCCESS",
    "CLEAR",
    "VICTORY",
    "COMPLETE",
    "STAGE CLEAR",
    "GAME CLEAR",
    "LEVEL CLEAR",
    "MISSION COMPLETE",
    "YOU WIN",
    "成功",
    "クリア",
    "勝利",
    "ゲームクリア",
    "ステージクリア",
)
_FAILURE_TERMS = (
    "GAME OVER",
    "FAILED",
    "DEFEAT",
    "YOU LOSE",
    "失敗",
    "敗北",
    "ゲームオーバー",
)
_NUMERIC_STATE_KEYS = (
    "score",
    "progress",
    "level",
    "hp",
    "health",
    "lives",
    "resource",
    "resources",
    "currency",
)


# {
#   "責務": "OCR行の表記を揃え、比較用に記号と空白を除いて大文字にする",
#   "処理": "NFKCで全角半角を揃え、大文字化し、英数字と日本語の文字だけを残す",
#   "引数": {"text": "正規化前のOCR文字列"},
#   "戻り値": "str: 比較用の正規化済み文字列"
# }
def _normalize_line(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).upper()
    return "".join(char for char in folded if char.isalnum())


# {
#   "責務": "OCR行全体が終端語と一致した語だけを返す",
#   "処理": "各行と各語を正規化し、一致した語を語表の順で集める",
#   "引数": {"lines": "OCR行の一覧", "terms": "照合する終端語の一覧"},
#   "戻り値": "list[str]: 行全体と一致した終端語"
# }
def _matched_terms(lines: Iterable[str], terms: tuple[str, ...]) -> list[str]:
    normalized_lines = {_normalize_line(line) for line in lines}
    return [term for term in terms if _normalize_line(term) in normalized_lines]


# {
#   "責務": "OCR行の終端語を、画面の文脈に基づいて強い終端根拠か弱い候補かに分けて返す",
#   "フィールド": {}
# }
class TerminalTextDetector:
    """Produces terminal evidence without deciding the final outcome."""

    # {
    #   "責務": "成功・失敗の終端語から終端根拠または弱い候補を作る。最終判断は融合側が行う",
    #   "処理": [
    #     "OCR行から成功語と失敗語の一致を取る",
    #     "一致が一方だけで文脈が強い終端条件を満たす時だけterminal根拠を返す",
    #     "それ以外の一致はterminal_candidateとして理由と一致語を残す"
    #   ],
    #   "引数": {
    #     "observation": "終端語を探す画面観測。ocr_textのみを使う",
    #     "context": "文字の位置・Scene・安定性を示す文脈。無い時はNone"
    #   },
    #   "戻り値": "tuple[OutcomeEvidence, ...]: 終端根拠または候補。一致が無い時は空"
    # }
    def detect(
        self,
        observation: ScreenObservation,
        context: TerminalEvidenceContext | None = None,
    ) -> tuple[OutcomeEvidence, ...]:
        success = _matched_terms(observation.ocr_text, _SUCCESS_TERMS)
        failure = _matched_terms(observation.ocr_text, _FAILURE_TERMS)
        strong_value, reason = self._strong_value(success, failure, context)
        evidence: list[OutcomeEvidence] = []
        for value, terms in (("success", success), ("failure", failure)):
            if not terms:
                continue
            if value == strong_value:
                evidence.append(
                    OutcomeEvidence(
                        "terminal_text",
                        "terminal",
                        value,
                        0.9,
                        0.95,
                        "terminal_text/v1",
                        {
                            "matched_terms": terms,
                            "reason": reason,
                            "context": context.to_dict()
                            if context is not None
                            else None,
                        },
                    )
                )
            else:
                evidence.append(
                    OutcomeEvidence(
                        "terminal_text",
                        "terminal_candidate",
                        value,
                        0.4,
                        0.5,
                        "terminal_text/v1",
                        {"matched_terms": terms, "reason": reason},
                    )
                )
        return tuple(evidence)

    # {
    #   "責務": "一致した終端語が、文脈により強い終端として確定できるかを判定する",
    #   "処理": [
    #     "文脈が無い、または成功と失敗が両方一致した時は確定しない",
    #     "文脈の位置・安定性が足りない時は確定しない",
    #     "失敗は独立した状態根拠がある時だけ確定する（画面の文字だけでは確定しない）"
    #   ],
    #   "引数": {
    #     "success": "行全体が成功語と一致した語の一覧",
    #     "failure": "行全体が失敗語と一致した語の一覧",
    #     "context": "文脈。無い時はNone"
    #   },
    #   "戻り値": "tuple[str | None, str]: 確定した値（success/failure/None）と、その理由"
    # }
    @staticmethod
    def _strong_value(
        success: list[str],
        failure: list[str],
        context: TerminalEvidenceContext | None,
    ) -> tuple[str | None, str]:
        if context is None:
            return None, "no terminal context; text alone is a candidate"
        if success and failure:
            return None, "success and failure terms both matched"
        if not success and not failure:
            return None, "no whole-line terminal term"
        if not context.is_strong_site():
            return (
                None,
                "terminal text is not in a terminal overlay roi of a known scene",
            )
        if not context.is_stable():
            return (
                None,
                "terminal text was observed once without independent state support",
            )
        value = "success" if success else "failure"
        if value == "failure" and not context.independent_state_evidence:
            return None, "failure text needs independent state support"
        return value, "terminal overlay confirmed by context"


class StateDeltaDetector:
    """Compares structured state separately from visual change."""

    # {
    #   "責務": "構造化状態の差分を、視覚変化とは別の根拠として返す",
    #   "処理": "状態・テキスト・要素の差分を比べ、変化・安定・不明を決める",
    #   "引数": {"before": "操作前の観測", "after": "操作後の観測"},
    #   "戻り値": "OutcomeEvidence: state_deltaの根拠"
    # }
    def detect(
        self, before: ScreenObservation, after: ScreenObservation
    ) -> OutcomeEvidence:
        before_state = _structured_state(before)
        after_state = _structured_state(after)
        changed_fields: dict[str, dict[str, Any]] = {}
        for key in sorted(set(before_state) | set(after_state)):
            left = before_state.get(key)
            right = after_state.get(key)
            if left != right:
                changed_fields[key] = {"before": left, "after": right}

        before_text = _normalized_text(before.ocr_text)
        after_text = _normalized_text(after.ocr_text)
        text_changed = before_text != after_text
        before_elements = _element_signature(before)
        after_elements = _element_signature(after)
        elements_changed = before_elements != after_elements
        has_state_evidence = bool(
            before_state
            or after_state
            or before_text
            or after_text
            or before_elements
            or after_elements
        )

        details: dict[str, Any] = {
            "changed_fields": changed_fields,
            "text_changed": text_changed,
            "elements_changed": elements_changed,
            "state_evidence_available": has_state_evidence,
        }
        _add_generic_deltas(details, before_state, after_state)

        if not has_state_evidence:
            return OutcomeEvidence(
                "state_delta",
                "state_delta",
                "unknown",
                0.0,
                0.9,
                "state_delta/v1",
                details,
            )
        if changed_fields:
            return OutcomeEvidence(
                "state_delta",
                "state_delta",
                "changed",
                0.9,
                0.95,
                "state_delta/v1",
                details,
            )
        if text_changed or elements_changed:
            return OutcomeEvidence(
                "state_delta",
                "state_delta",
                "changed",
                0.55,
                0.7,
                "state_delta/v1",
                details,
            )
        return OutcomeEvidence(
            "state_delta",
            "state_delta",
            "stable",
            0.85,
            0.9,
            "state_delta/v1",
            details,
        )


class ScreenDiffDetector:
    """Produces screen-change evidence without treating change as progress."""

    def __init__(self, change_threshold: float = 0.08) -> None:
        if not 0.0 < change_threshold <= 1.0:
            raise ValueError("screen change threshold must be between 0 and 1")
        self.change_threshold = change_threshold

    # {
    #   "責務": "画面差分から、操作後の画面が変わったかを根拠として返す",
    #   "処理": "視覚距離を求め、閾値と比べて変化・安定・不明を決める",
    #   "引数": {"before": "操作前の観測", "after": "操作後の観測"},
    #   "戻り値": "OutcomeEvidence: screen_diffの根拠"
    # }
    def detect(
        self, before: ScreenObservation, after: ScreenObservation
    ) -> OutcomeEvidence:
        distance, source = visual_distance(before, after)
        if distance is None:
            return OutcomeEvidence(
                "screen_diff",
                "screen_diff",
                "unknown",
                0.0,
                0.5,
                "screen_diff/v1",
                {"distance": None, "source": source},
            )
        if distance >= self.change_threshold:
            confidence = min(1.0, 0.5 + distance)
            reliability = 0.7 if source == "perceptual_hash" else 0.3
            value = "changed"
        else:
            confidence = min(1.0, 0.7 + (self.change_threshold - distance))
            reliability = 0.8 if source == "perceptual_hash" else 0.65
            value = "stable"
        return OutcomeEvidence(
            "screen_diff",
            "screen_diff",
            value,
            confidence,
            reliability,
            "screen_diff/v1",
            {
                "distance": round(distance, 6),
                "source": source,
                "threshold": self.change_threshold,
            },
        )


class TemporalChangeDetector:
    """Uses optional follow-up frames to distinguish persistent change from one-frame noise."""

    def __init__(self, similarity_threshold: float = 0.04) -> None:
        if not 0.0 < similarity_threshold <= 1.0:
            raise ValueError("temporal similarity threshold must be between 0 and 1")
        self.similarity_threshold = similarity_threshold

    def detect(
        self,
        before: ScreenObservation,
        after: ScreenObservation,
        followups: Iterable[ScreenObservation] = (),
    ) -> OutcomeEvidence:
        samples = tuple(followups)
        if not samples:
            return OutcomeEvidence(
                "temporal",
                "temporal_change",
                "unverified",
                0.0,
                0.7,
                "temporal_change/v1",
                {"samples": 0},
            )

        after_matches = 0
        before_matches = 0
        usable = 0
        for sample in samples:
            after_distance, _ = visual_distance(after, sample)
            before_distance, _ = visual_distance(before, sample)
            if after_distance is None or before_distance is None:
                continue
            usable += 1
            after_matches += after_distance <= self.similarity_threshold
            before_matches += before_distance <= self.similarity_threshold
        if usable == 0:
            return OutcomeEvidence(
                "temporal",
                "temporal_change",
                "unverified",
                0.0,
                0.7,
                "temporal_change/v1",
                {"samples": len(samples), "usable_samples": 0},
            )

        required = ceil(usable / 2)
        details = {
            "samples": len(samples),
            "usable_samples": usable,
            "after_matches": after_matches,
            "before_matches": before_matches,
            "similarity_threshold": self.similarity_threshold,
        }
        if after_matches >= required and after_matches > before_matches:
            return OutcomeEvidence(
                "temporal",
                "temporal_change",
                "persistent",
                after_matches / usable,
                0.9,
                "temporal_change/v1",
                details,
            )
        if before_matches >= required and before_matches >= after_matches:
            return OutcomeEvidence(
                "temporal",
                "temporal_change",
                "transient",
                before_matches / usable,
                0.9,
                "temporal_change/v1",
                details,
            )
        return OutcomeEvidence(
            "temporal",
            "temporal_change",
            "ambiguous",
            0.35,
            0.7,
            "temporal_change/v1",
            details,
        )


# {
#   "責務": "2つの観測の画面距離と、その距離の求め方を返す",
#   "処理": "知覚ハッシュがあればそれを使い、無ければ署名の一致で距離を求める",
#   "引数": {"before": "操作前の観測", "after": "操作後の観測"},
#   "戻り値": "tuple[float | None, str]: 距離（不明ならNone）と距離の根拠"
# }
def visual_distance(
    before: ScreenObservation, after: ScreenObservation
) -> tuple[float | None, str]:
    left_hash = before.features.get("perceptual_hash")
    right_hash = after.features.get("perceptual_hash")
    if (
        isinstance(left_hash, str)
        and isinstance(right_hash, str)
        and left_hash
        and len(left_hash) == len(right_hash)
    ):
        try:
            left = int(left_hash, 16)
            right = int(right_hash, 16)
        except ValueError:
            pass
        else:
            bits = max(1, len(left_hash) * 4)
            return (left ^ right).bit_count() / bits, "perceptual_hash"

    left_signature = before.features.get("signature")
    right_signature = after.features.get("signature")
    if (
        isinstance(left_signature, str)
        and isinstance(right_signature, str)
        and left_signature
        and right_signature
    ):
        return (0.0 if left_signature == right_signature else 1.0), "signature"
    return None, "unavailable"


def _structured_state(observation: ScreenObservation) -> dict[str, Any]:
    result: dict[str, Any] = {}
    raw_state = observation.features.get("state")
    if isinstance(raw_state, dict):
        for key, value in raw_state.items():
            if isinstance(value, (str, int, float, bool)) or value is None:
                result[str(key)] = value
    for key in _NUMERIC_STATE_KEYS:
        value = observation.features.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            result[key] = float(value)
    return result


def _normalized_text(values: list[str]) -> tuple[str, ...]:
    return tuple(
        sorted(
            " ".join(str(value).casefold().split())
            for value in values
            if str(value).strip()
        )
    )


# {
#   "責務": "観測内の検出要素を、比較しやすい署名の列へ変換する",
#   "処理": "要素のID・種類・文字を取り出し、順序を保った組にする",
#   "引数": {"observation": "署名を作る観測"},
#   "戻り値": "tuple[tuple[str, str, str], ...]: 要素の署名列"
# }
def _element_signature(
    observation: ScreenObservation,
) -> tuple[tuple[str, str, str], ...]:
    raw = observation.features.get("detected_elements", [])
    if not isinstance(raw, list):
        return ()
    result: list[tuple[str, str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        result.append(
            (
                str(item.get("element_id", item.get("action_id", ""))),
                str(item.get("element_type", item.get("kind", ""))),
                " ".join(
                    str(item.get("text", item.get("label", ""))).casefold().split()
                ),
            )
        )
    return tuple(sorted(result))


# {
#   "責務": "数値状態の差分を、進行と資源の汎用な差分として記録に加える",
#   "処理": "進行・資源に当たるキーの差を求め、detailsへ書き込む",
#   "引数": {
#     "details": "差分を書き込む辞書（変更される）",
#     "before": "操作前の状態",
#     "after": "操作後の状態"
#   },
#   "戻り値": []
# }
def _add_generic_deltas(
    details: dict[str, Any], before: dict[str, Any], after: dict[str, Any]
) -> None:
    for key in ("progress", "score", "level"):
        left = before.get(key)
        right = after.get(key)
        if (
            isinstance(left, (int, float))
            and isinstance(right, (int, float))
            and right != left
        ):
            details["progress_delta"] = float(right) - float(left)
            break
    for key in ("resource", "resources", "currency"):
        left = before.get(key)
        right = after.get(key)
        if (
            isinstance(left, (int, float))
            and isinstance(right, (int, float))
            and right != left
        ):
            details["resource_delta"] = float(right) - float(left)
            break
