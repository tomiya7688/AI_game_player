from __future__ import annotations

import unicodedata
from math import ceil, isfinite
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
#   "責務": "終端語を照合するOCR行の一覧を、観測の形式に応じて選ぶ",
#   "処理": [
#     "ocr_resultsがあれば、単語を同じ行に結合した行を使う（単語単位のOCRで語が割れても一致させるため）",
#     "ocr_resultsが無ければ従来どおりocr_textの各要素を行として使う"
#   ],
#   "引数": {"observation": "照合する観測"},
#   "戻り値": "list[str]: 照合する行の文字"
# }
def _detector_lines(observation: ScreenObservation) -> list[str]:
    if isinstance(observation.features.get("ocr_results"), list):
        return [str(line["text"]) for line in _ocr_lines(observation)]
    return list(observation.ocr_text)


# {
#   "責務": "本番のOCR結果（features の ocr_results）から、終端語の位置・Scene・安定性の文脈を組み立てる",
#   "処理": [
#     "同じ文字・同じ位置の重複を除き、同じ行の単語を結合して行の一覧にする",
#     "after の行から成功語か失敗語のどちらか一方だけに行全体が一致するものを1件探す",
#     "行の矩形が画面の中央帯にあれば scene_center、無ければroleは空のまま（強い終端にならない）",
#     "followups で同じScene・同じ位置（IoU0.5以上）に同じ行が続いた数を persistence_count にする",
#     "独立した状態根拠は呼出側が渡した changed_fields の有無を使う",
#     "証拠（bbox・confidence・frame_id）が欠けた時は文脈を作らず None を返す"
#   ],
#   "引数": {
#     "before": "操作前の観測",
#     "after": "操作後の観測",
#     "followups": "操作後の継続観測の一覧（古い順）",
#     "independent_state": "ゲーム状態の差分が見つかった時True"
#   },
#   "戻り値": "TerminalEvidenceContext | None: 文脈。根拠が無い・成功と失敗が両方ある・一致が複数の時はNone"
# }
def terminal_context_from_observations(
    before: ScreenObservation,
    after: ScreenObservation,
    followups: Iterable[ScreenObservation],
    *,
    independent_state: bool,
) -> TerminalEvidenceContext | None:
    success = _ocr_line_matches(after, _SUCCESS_TERMS)
    failure = _ocr_line_matches(after, _FAILURE_TERMS)
    if len(success) + len(failure) != 1:
        return None
    term, line = (success or failure)[0]
    roi = line["bbox"]
    role = "scene_center" if _in_center_band(roi, after.width, after.height) else None
    persistence = 1
    for observation in followups:
        if observation.screen_id != after.screen_id:
            break
        if not any(
            _normalize_line(other["text"]) == _normalize_line(term)
            and _iou_at_least_half(other["bbox"], roi)
            for other in _ocr_lines(observation)
        ):
            break
        persistence += 1
    return TerminalEvidenceContext(
        frame_ref=str(line["frame_id"] or after.screen_id),
        scene_id=after.screen_id,
        role=role,
        roi=roi,
        before_refs=(before.screen_id,),
        after_refs=(after.screen_id,),
        persistence_count=persistence,
        independent_state_evidence=independent_state,
        confidence=line["confidence"],
    )


# {
#   "責務": "観測のOCR行のうち、終端語と行全体が一致するものを語と行の組で返す",
#   "処理": "行の文字を正規化し、語表と照合する",
#   "引数": {"observation": "照合する観測", "terms": "終端語の一覧"},
#   "戻り値": "list[tuple[str, dict[str, Any]]]: 一致した語と行の組"
# }
def _ocr_line_matches(
    observation: ScreenObservation, terms: tuple[str, ...]
) -> list[tuple[str, dict[str, Any]]]:
    matches: list[tuple[str, dict[str, Any]]] = []
    for line in _ocr_lines(observation):
        text = _normalize_line(line["text"])
        for term in terms:
            if _normalize_line(term) == text:
                matches.append((term, line))
    return matches


# {
#   "責務": "OCRの単語を、同じ行に並ぶものどうしで結合して行の一覧にする",
#   "処理": [
#     "重複（同じ文字かつ同じ位置）を先に除く",
#     "上下の重なりが十分で横の間隔が文字高さの1.5倍以内の単語を同じ行にまとめ、左から右へ並べて空白で結ぶ",
#     "行の確信度は構成する単語の最小、矩形は単語の外接矩形とする"
#   ],
#   "引数": {"observation": "対象の観測"},
#   "戻り値": "list[dict[str, Any]]: text・bbox・confidence・frame_idを持つ行"
# }
def _ocr_lines(observation: ScreenObservation) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for item in _ocr_results(observation):
        roi = _roi_of(item)
        confidence = _confidence_of(item)
        if roi is None or confidence is None:
            continue
        text = str(item.get("text", ""))
        if any(
            _normalize_line(text) == _normalize_line(kept["text"])
            and _iou_at_least_half(roi, kept["bbox"])
            for kept in words
        ):
            continue
        words.append(
            {
                "text": text,
                "bbox": roi,
                "confidence": confidence,
                "frame_id": str(item.get("frame_id") or ""),
            }
        )
    groups: list[list[dict[str, Any]]] = []
    for word in sorted(words, key=lambda value: (value["bbox"][1], value["bbox"][0])):
        for group in groups:
            if _same_row_and_close(group, word["bbox"]):
                group.append(word)
                break
        else:
            groups.append([word])
    return [_join_group(group) for group in groups]


# {
#   "責務": "単語の矩形が、既存の行と同じ行にあり横に近いかを判定する",
#   "処理": "縦の重なりが両方の高さの小さい方の半分以上で、横の隙間が大きい方の高さの1.5倍以内ならTrueにする",
#   "引数": {"group": "既存の行の単語一覧", "box": "判定する単語の矩形"},
#   "戻り値": "bool: 同じ行に入れてよい時True"
# }
def _same_row_and_close(
    group: list[dict[str, Any]], box: tuple[int, int, int, int]
) -> bool:
    left = min(word["bbox"][0] for word in group)
    right = max(word["bbox"][0] + word["bbox"][2] for word in group)
    top = min(word["bbox"][1] for word in group)
    bottom = max(word["bbox"][1] + word["bbox"][3] for word in group)
    x, y, width, height = box
    overlap = min(bottom, y + height) - max(top, y)
    if overlap < 0.5 * min(bottom - top, height):
        return False
    gap = max(x - right, left - (x + width), 0)
    return gap <= 1.5 * max(bottom - top, height)


# {
#   "責務": "同じ行の単語を左から結び、行の文字・矩形・確信度・frame_idにまとめる",
#   "処理": "x座標の順に文字を空白で結び、矩形は外接矩形、確信度は最小値にする",
#   "引数": {"group": "同じ行の単語一覧（1件以上）"},
#   "戻り値": "dict[str, Any]: 行の項目"
# }
def _join_group(group: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(group, key=lambda word: word["bbox"][0])
    left = min(word["bbox"][0] for word in ordered)
    top = min(word["bbox"][1] for word in ordered)
    right = max(word["bbox"][0] + word["bbox"][2] for word in ordered)
    bottom = max(word["bbox"][1] + word["bbox"][3] for word in ordered)
    return {
        "text": " ".join(word["text"] for word in ordered),
        "bbox": (left, top, right - left, bottom - top),
        "confidence": min(word["confidence"] for word in ordered),
        "frame_id": ordered[0]["frame_id"],
    }


# {
#   "責務": "観測の features からOCR結果の項目一覧を取り出す",
#   "処理": "ocr_resultsが辞書の一覧ならその項目だけを返し、無ければ空にする",
#   "引数": {"observation": "対象の観測"},
#   "戻り値": "list[dict[str, Any]]: 辞書の項目"
# }
def _ocr_results(observation: ScreenObservation) -> list[dict[str, Any]]:
    raw = observation.features.get("ocr_results")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


# {
#   "責務": "OCR項目のbboxを、正の幅と高さを持つ整数の矩形として取り出す",
#   "処理": "bboxが4つの整数で幅と高さが正なら (x, y, 幅, 高さ) を返し、違えばNoneにする",
#   "引数": {"item": "OCR結果の項目"},
#   "戻り値": "tuple[int, int, int, int] | None: 矩形。取れない時はNone"
# }
def _roi_of(item: dict[str, Any]) -> tuple[int, int, int, int] | None:
    box = item.get("bbox")
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    if not all(type(value) is int for value in box):
        return None
    x, y, width, height = box
    if width <= 0 or height <= 0:
        return None
    return (x, y, width, height)


# {
#   "責務": "OCR項目の確信度を0から1の値として取り出す",
#   "処理": "confidenceが有限の数なら0から1に収めて返し、無ければNoneにする",
#   "引数": {"item": "OCR結果の項目"},
#   "戻り値": "float | None: 確信度。取れない時はNone"
# }
def _confidence_of(item: dict[str, Any]) -> float | None:
    value = item.get("confidence")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    number = float(value)
    if not isfinite(number):
        return None
    return max(0.0, min(1.0, number))


# {
#   "責務": "矩形が画面の中央帯にあり、横幅も十分かを判定する",
#   "処理": "中心が画面の25%から75%の範囲にあり、幅が画面幅の20%以上かを確認する",
#   "引数": {"roi": "矩形 (x, y, 幅, 高さ)", "width": "画面幅", "height": "画面高さ"},
#   "戻り値": "bool: 中央帯の大きな文字ならTrue"
# }
def _in_center_band(roi: tuple[int, int, int, int], width: int, height: int) -> bool:
    x, y, box_width, box_height = roi
    center_x = x + box_width / 2
    center_y = y + box_height / 2
    return (
        0.25 * width <= center_x <= 0.75 * width
        and 0.25 * height <= center_y <= 0.75 * height
        and box_width >= 0.2 * width
    )


# {
#   "責務": "2つの矩形が十分に重なるか（IoUが0.5以上か）を判定する",
#   "処理": "交差面積と和集合面積の比を求め、0.5以上かを比べる",
#   "引数": {"left": "矩形 (x, y, 幅, 高さ)", "right": "矩形。Noneなら重ならない"},
#   "戻り値": "bool: IoUが0.5以上ならTrue"
# }
def _iou_at_least_half(
    left: tuple[int, int, int, int] | None, right: tuple[int, int, int, int] | None
) -> bool:
    if left is None or right is None:
        return False
    x1 = max(left[0], right[0])
    y1 = max(left[1], right[1])
    x2 = min(left[0] + left[2], right[0] + right[2])
    y2 = min(left[1] + left[3], right[1] + right[3])
    intersection = max(0, x2 - x1) * max(0, y2 - y1)
    union = left[2] * left[3] + right[2] * right[3] - intersection
    return union > 0 and intersection * 2 >= union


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
        lines = _detector_lines(observation)
        success = _matched_terms(lines, _SUCCESS_TERMS)
        failure = _matched_terms(lines, _FAILURE_TERMS)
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
    #   "処理": "状態・テキスト・要素の差分を比べ、変化・安定・不明を決める。前後で同じ数値指標は評価側の向き判定用にunchanged_fieldsへ残す",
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
        # 変化なしの指標は欠測と区別して残す。変化判定には使わない。
        unchanged_fields = {
            key: {"before": before_state[key], "after": after_state[key]}
            for key in _NUMERIC_STATE_KEYS
            if key in before_state
            and key in after_state
            and before_state[key] == after_state[key]
        }
        if unchanged_fields:
            details["unchanged_fields"] = unchanged_fields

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
