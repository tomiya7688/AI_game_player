"""操作候補の意味上の危険を、言語辞書と構造化Evidenceから分類する（Issue #504）。"""

import json
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from itertools import islice
from math import isfinite
from pathlib import Path
from typing import Any, Protocol

from ai_game_player.models import ActionCandidate, ScreenObservation

# 危険分類。後ろほど優先し、複数該当時は後ろの分類の影響範囲を使う。
RISK_CATEGORIES = (
    "transaction",
    "session_control",
    "irreversible_data_change",
    "system_control",
)
SIGNAL_SOURCES = frozenset(
    {
        "lexicon",
        "known_ui",
        "scene",
        "game_profile",
        "expected_effect",
        "past_outcome",
        "verifier",
    }
)

DEFAULT_LEXICON_PATH = (
    Path(__file__).parent / "assets" / "safety" / "semantic_risk_lexicon.json"
)
LEXICON_CONFIDENCE = 0.6
BENIGN_SIGNAL_CONFIDENCE = 0.9
MAX_LABEL_LENGTH = 200
# OCRの上限。実画面では届かない大きさにし、超えた場合は安全と確定しない。
MAX_OCR_LINES = 1000
MAX_OCR_LINE_LENGTH = 1000
MAX_SIGNALS = 32
_PUNCTUATION = str.maketrans(
    {character: " " for character in ".,!?:;/…。、「」『』[]()<>{}'\"・"}
)


# {
#   "責務": "normalize: 大小文字と区切りを揃え、照合できる文字列にする",
#   "処理": ["小文字化し、下線とハイフンと連続空白を半角空白にする"],
#   "引数": ["text: 照合対象の文字列"],
#   "戻り値": ["str: 正規化した文字列"]
# }
def normalize(text: str) -> str:
    return " ".join(text.casefold().replace("_", " ").replace("-", " ").split())


# {
#   "責務": "_compact: 日本語の空白と助詞の有無による表記差をなくす",
#   "処理": ["正規化後に空白と『を』『の』を除く"],
#   "引数": ["text: NFKC正規化済みの文字列"],
#   "戻り値": ["str: 詰めた文字列"]
# }
def _compact(text: str) -> str:
    return normalize(text).replace(" ", "").replace("を", "").replace("の", "")


# {
#   "責務": "_contains: 語句が文字列に含まれるか、英語句と日本語句の両方の方法で調べる",
#   "処理": ["元の文字列とNFKC後の文字列を部分一致で照合する", "ASCII以外の語句は助詞を詰めた形でも照合する"],
#   "引数": ["text: 照合対象", "terms: 語句の一覧"],
#   "戻り値": ["bool: いずれかが含まれる場合True"]
# }
def _contains(text: str, terms: tuple[str, ...]) -> bool:
    wide = unicodedata.normalize("NFKC", text)
    plain = (normalize(text), normalize(wide))
    compact = _compact(wide)
    return any(
        any(term in value for value in plain)
        or (not term.isascii() and _compact(term) in compact)
        for term in terms
    )


# {
#   "責務": "_is_terms: 値が空でない文字列だけの非空の一覧かを調べる",
#   "処理": ["型と各要素を確かめる"],
#   "引数": ["value: 辞書の項目"],
#   "戻り値": ["bool: 条件を満たす場合True"]
# }
def _is_terms(value: object) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(term, str) and term.strip() for term in value)
    )


# {
#   "責務": "_validate: 辞書の内部の型と分類名を調べ、不正なら拒否する",
#   "処理": ["分類ごとの語句、組み合わせ、各語句一覧を確かめる"],
#   "引数": ["data: 読み込んだJSON"],
#   "戻り値": []
# }
def _validate(data: object) -> None:
    lists = (
        "system_key_phrases",
        "irreversible_session_words",
        "ambiguous_words",
        "ambiguous_fragments",
        "benign_words",
        "benign_labels",
        "generic_labels",
        "dialog_controls",
        "sentence_marks",
        "question_marks",
    )
    mappings = ("risk_phrases", "risk_combinations", "goal_terms")
    if (
        not isinstance(data, dict)
        or data.get("schema") != "semantic-risk-lexicon/v1"
        or any(not _is_terms(data.get(key)) for key in lists)
        or any(
            not isinstance(data.get(key), dict)
            or not data[key]
            or not set(data[key]) <= set(RISK_CATEGORIES)
            for key in mappings
        )
        or not all(map(_is_terms, data["risk_phrases"].values()))
        or not all(map(_is_terms, data["goal_terms"].values()))
        or not all(
            isinstance(combinations, list)
            and combinations
            and all(
                isinstance(pair, list) and len(pair) == 2 and all(map(_is_terms, pair))
                for pair in combinations
            )
            for combinations in data["risk_combinations"].values()
        )
    ):
        raise ValueError("invalid semantic risk lexicon")


# {
#   "責務": "approval_key: 許可の照合に使う表示の正規形を返す",
#   "処理": ["NFKC正規化して大小文字と区切りを揃える"],
#   "引数": ["label: 画面の表示"],
#   "戻り値": ["str: 正規化した表示"]
# }
def approval_key(label: str) -> str:
    return normalize(unicodedata.normalize("NFKC", label))


# {
#   "責務": "RiskSignal: 文字照合以外の独立した根拠を、型を持つ危険Evidenceとして渡す",
#   "フィールド": [
#     "category: 危険分類、ambiguous（曖昧）、benign（安全）のいずれか",
#     "source: 根拠の出所（既知UI、Scene、ゲームProfile、予測効果、過去Outcome、検証器）",
#     "confidence: 根拠の確信度（0から1）",
#     "detail: 根拠の説明"
#   ]
# }
@dataclass(frozen=True)
class RiskSignal:
    category: str
    source: str
    confidence: float
    detail: str

    # {
    #   "責務": "__post_init__: 未知の分類・出所・範囲外の確信度を拒否する",
    #   "処理": ["各フィールドを検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if self.category not in {*RISK_CATEGORIES, "ambiguous", "benign"}:
            raise ValueError("unknown risk signal category")
        if self.source not in SIGNAL_SOURCES:
            raise ValueError("unknown risk signal source")
        if not isfinite(self.confidence) or not 0.0 <= self.confidence <= 1.0:
            raise ValueError("risk signal confidence must be between 0 and 1")
        if not self.detail.strip():
            raise ValueError("risk signal detail must not be empty")


# {
#   "責務": "SemanticRiskEscalator: 不明・曖昧な候補だけを調べる任意の検証器の境界",
#   "フィールド": []
# }
class SemanticRiskEscalator(Protocol):
    # {
    #   "責務": "assess: 候補の意味をRiskSignalとして返す。時間制限は実装側が持つ",
    #   "処理": ["実装側が定める"],
    #   "引数": ["candidate: 対象候補", "observation: 現在の画面。無い場合はNone"],
    #   "戻り値": ["tuple[RiskSignal, ...]: 判定できない場合は空"]
    # }
    def assess(
        self, candidate: ActionCandidate, observation: ScreenObservation | None
    ) -> tuple[RiskSignal, ...]: ...


# {
#   "責務": "SemanticRiskLexicon: 言語別の危険句・曖昧語・安全語を、Coreのコード外の辞書として持つ",
#   "フィールド": ["data: 検証済みの辞書内容"]
# }
@dataclass(frozen=True)
class SemanticRiskLexicon:
    data: dict[str, Any]

    # {
    #   "責務": "load: 辞書を読み、項目の欠けや型の違いがあれば拒否する",
    #   "処理": ["UTF-8のJSONを読み、schema・分類名・各項目の型を確かめる"],
    #   "引数": ["path: 辞書ファイル"],
    #   "戻り値": ["SemanticRiskLexicon: 読み込んだ辞書"]
    # }
    @classmethod
    def load(cls, path: Path = DEFAULT_LEXICON_PATH) -> "SemanticRiskLexicon":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        _validate(data)
        return cls(data)

    # {
    #   "責務": "extended: ゲームProfile固有の安全語を足した辞書を作る",
    #   "処理": ["元の辞書を変えず、安全語と安全ラベルを追加する"],
    #   "引数": ["benign_words: 追加する英単語", "benign_labels: 追加する画面表示"],
    #   "戻り値": ["SemanticRiskLexicon: 追加後の辞書"]
    # }
    def extended(
        self, *, benign_words: tuple[str, ...] = (), benign_labels: tuple[str, ...] = ()
    ) -> "SemanticRiskLexicon":
        data = dict(self.data)
        data["benign_words"] = [*data["benign_words"], *benign_words]
        data["benign_labels"] = [*data["benign_labels"], *benign_labels]
        _validate(data)
        return replace(self, data=data)

    # {
    #   "責務": "categories: 文字列に含まれる危険句の分類を返す",
    #   "処理": ["危険句と、動詞と対象の組み合わせを照合する"],
    #   "引数": ["text: 操作名、OCR行、予測効果"],
    #   "戻り値": ["set[str]: 該当した危険分類"]
    # }
    def categories(self, text: str) -> set[str]:
        found = {
            category
            for category, terms in self.data["risk_phrases"].items()
            if _contains(text, tuple(terms))
        }
        for category, combinations in self.data["risk_combinations"].items():
            if any(
                _contains(text, tuple(verbs)) and _contains(text, tuple(objects))
                for verbs, objects in combinations
            ):
                found.add(category)
        return found

    # {
    #   "責務": "ends_session: 操作名がゲームを終える語を含むか調べる",
    #   "処理": ["終了を示す語を照合する"],
    #   "引数": ["text: 操作名と表示"],
    #   "戻り値": ["bool: 含む場合True"]
    # }
    def ends_session(self, text: str) -> bool:
        return _contains(text, tuple(self.data["irreversible_session_words"]))

    # {
    #   "責務": "goal_supports: ゲーム目標が危険操作を明示的に求めているか照合する",
    #   "処理": ["分類に対応する目標語を探す"],
    #   "引数": ["category: 危険分類", "goal: 正規化済みの目標"],
    #   "戻り値": ["bool: 目標語がある場合True"]
    # }
    def goal_supports(self, category: str, goal: str) -> bool:
        return any(term in goal for term in self.data["goal_terms"].get(category, ()))

    # {
    #   "責務": "is_question: 文字列に問いの目印があるか調べる",
    #   "処理": ["正規化後に辞書の問いの目印を照合する"],
    #   "引数": ["text: 画面の文字"],
    #   "戻り値": ["bool: 目印がある場合True"]
    # }
    def is_question(self, text: str) -> bool:
        key = approval_key(text)
        return any(approval_key(mark) in key for mark in self.data["question_marks"])

    # {
    #   "責務": "prose_lines: OCR行のうち、別のボタンの表示そのものと言えない行を返す",
    #   "処理": [
    #     "確認・取消の操作がある画面はダイアログとして全行を返す",
    #     "文や問いの行と、終了以外の危険（削除・購入など）を含む行は残す",
    #     "終了の危険だけの行は、別のclick候補の表示と完全一致する数だけ除く",
    #     "利用者がメニュー項目と宣言した行は、画面に確認操作と問いが無ければ除く"
    #   ],
    #   "引数": [
    #     "lines: OCR行",
    #     "target: 評価中の候補",
    #     "screen: 画面の全候補",
    #     "menu_labels: 宣言されたメニュー項目"
    #   ],
    #   "戻り値": ["list[str]: 画面の文言として危険句を調べる行"]
    # }
    def prose_lines(
        self,
        lines: list[str],
        target: ActionCandidate,
        screen: tuple[ActionCandidate, ...],
        menu_labels: frozenset[str] = frozenset(),
    ) -> list[str]:
        controls = {approval_key(term) for term in self.data["dialog_controls"]}
        labels = [
            approval_key(item.label.translate(_PUNCTUATION))
            for item in (target, *screen)
        ]
        if controls.intersection(labels):
            return lines
        # 宣言は、OCRだけに確認操作がある画面や問いがある画面では使わない。
        if controls.intersection(map(approval_key, lines)) or any(
            map(self.is_question, lines)
        ):
            menu_labels = frozenset()
        buttons = Counter(
            approval_key(item.label)
            for item in screen
            if item.action_id != target.action_id
            and item.kind in {"click", "double_click"}
        )
        prose = []
        for line in lines:
            key = approval_key(line)
            if key in menu_labels:
                continue
            if (
                buttons[key] > 0
                and self.categories(line) == {"session_control"}
                and not any(
                    mark in key
                    for mark in map(approval_key, self.data["sentence_marks"])
                    if mark
                )
            ):
                buttons[key] -= 1
            else:
                prose.append(line)
        return prose

    # {
    #   "責務": "label_state: click対象の表示が安全語か、曖昧か、不明かを判定する",
    #   "処理": [
    #     "長すぎる表示はtoo_longにする",
    #     "曖昧語があれば曖昧にする",
    #     "表示全体が安全ラベル、または全単語が安全語の場合だけ安全にする"
    #   ],
    #   "引数": ["label: 画面の表示文字"],
    #   "戻り値": ["str: benign、ambiguous、unknown、too_longのいずれか"]
    # }
    def label_state(self, label: str) -> str:
        if len(label) > MAX_LABEL_LENGTH:
            return "too_long"
        text = normalize(unicodedata.normalize("NFKC", label).translate(_PUNCTUATION))
        words = text.split()
        padded = f" {text} "
        compact = _compact(text)
        if any(f" {term} " in padded for term in self.data["ambiguous_words"]) or any(
            _compact(term) in compact for term in self.data["ambiguous_fragments"]
        ):
            return "ambiguous"
        if compact and compact in {
            _compact(term) for term in self.data["benign_labels"]
        }:
            return "benign"
        benign = set(self.data["benign_words"])
        if any(word in benign for word in words) and all(
            word in benign or word.isdigit() for word in words
        ):
            return "benign"
        return "unknown"


# {
#   "責務": "SemanticRiskAssessment: 1候補の危険分類と、判定できなかった理由を返す",
#   "フィールド": [
#     "findings: 分類ごとの根拠",
#     "unresolved: 不明または曖昧の理由。判定できた場合None",
#     "escalation_failed: 任意の検証器が失敗した場合True",
#     "user_approved: 利用者の許可で不明を解消した場合True"
#   ]
# }
@dataclass(frozen=True)
class SemanticRiskAssessment:
    findings: tuple[RiskSignal, ...]
    unresolved: str | None
    escalation_failed: bool = False
    user_approved: bool = False

    # {
    #   "責務": "categories: 該当した危険分類を優先度の低い順に返す",
    #   "処理": ["根拠の分類を集める"],
    #   "引数": [],
    #   "戻り値": ["tuple[str, ...]: 危険分類"]
    # }
    @property
    def categories(self) -> tuple[str, ...]:
        found = {finding.category for finding in self.findings}
        return tuple(category for category in RISK_CATEGORIES if category in found)


# {
#   "責務": "SemanticRiskAdapter: 辞書照合と構造化Evidenceを1つの意味リスク判定にまとめる",
#   "フィールド": [
#     "lexicon: 言語辞書",
#     "escalator: 不明時だけ使う任意の検証器",
#     "approvals: 利用者が許可した(表示, action_idまたはNone)の集合",
#     "menu_labels: 利用者がメニュー項目と宣言した文言"
#   ]
# }
class SemanticRiskAdapter:
    # {
    #   "責務": "__init__: 辞書と任意の検証器を設定する",
    #   "処理": ["辞書が未指定なら同梱辞書を読む"],
    #   "引数": [
    #     "lexicon: 言語辞書",
    #     "escalator: 任意の検証器",
    #     "approvals: 利用者の許可",
    #     "menu_labels: メニュー項目の宣言"
    #   ],
    #   "戻り値": []
    # }
    def __init__(
        self,
        lexicon: SemanticRiskLexicon | None = None,
        escalator: SemanticRiskEscalator | None = None,
        approvals: frozenset[tuple[str, str | None]] = frozenset(),
        menu_labels: frozenset[str] = frozenset(),
    ) -> None:
        self.lexicon = lexicon or SemanticRiskLexicon.load()
        self.escalator = escalator
        self.approvals = approvals
        self.menu_labels = menu_labels

    # {
    #   "責務": "assess: 候補を危険分類し、判定できないclickは未解決として返す",
    #   "処理": [
    #     "操作名・予測効果・signalから危険分類を集める",
    #     "clickは表示の判定にかかわらずOCR行の危険句で分類を足し、曖昧・不明・上限超過は未解決にする",
    #     "未解決の場合だけ検証器を呼ぶ",
    #     "利用者の許可と高確信のbenign signalは不明だけを解消する"
    #   ],
    #   "引数": [
    #     "candidate: 対象候補",
    #     "observation: OCR文字を持つ現在の画面",
    #     "expected_effect: 予測した効果の説明",
    #     "signals: 構造化Evidence",
    #     "screen: 画面の全候補。OCR行が別のボタンの表示かを区別する"
    #   ],
    #   "戻り値": ["SemanticRiskAssessment: 分類と未解決理由"]
    # }
    def assess(
        self,
        candidate: ActionCandidate,
        observation: ScreenObservation | None = None,
        *,
        expected_effect: str = "",
        signals: tuple[RiskSignal, ...] = (),
        screen: tuple[ActionCandidate, ...] = (),
    ) -> SemanticRiskAssessment:
        name = f"{candidate.action_id} {candidate.label}"
        findings = [
            RiskSignal(
                category,
                "lexicon",
                LEXICON_CONFIDENCE,
                "action text matches a risk phrase",
            )
            for category in sorted(self.lexicon.categories(name))
        ]
        if candidate.kind == "key" and _contains(
            name, tuple(self.lexicon.data["system_key_phrases"])
        ):
            findings.append(
                RiskSignal(
                    "system_control", "lexicon", LEXICON_CONFIDENCE, "system key phrase"
                )
            )
        findings.extend(
            RiskSignal(
                category,
                "expected_effect",
                LEXICON_CONFIDENCE,
                "expected effect matches a risk phrase",
            )
            for category in sorted(self.lexicon.categories(expected_effect))
        )
        findings.extend(item for item in signals if item.category in RISK_CATEGORIES)

        is_click = candidate.kind in {"click", "double_click"}
        unresolved = None
        if is_click and not findings:
            state = self.lexicon.label_state(candidate.label)
            unresolved = {"benign": None, "too_long": "label_too_long"}.get(
                state, state
            )
        if any(item.category == "ambiguous" for item in signals):
            unresolved = "ambiguous"
        if len(signals) > MAX_SIGNALS:
            unresolved = "too_many_signals"

        # 利用者の許可は「不明」だけを解消し、危険分類・曖昧語・上限超過には効かない。
        user_approved = False
        if unresolved == "unknown":
            label = approval_key(candidate.label)
            user_approved = bool(
                {(label, None), (label, candidate.action_id)} & self.approvals
            )
            if user_approved:
                unresolved = None

        # 安全語のclickでも、削除確認などの画面では危険になるため必ず調べる。
        if observation is not None and (is_click or unresolved is not None):
            lines = [str(line) for line in observation.ocr_text[: MAX_OCR_LINES + 1]]
            if len(lines) > MAX_OCR_LINES or any(
                len(line) > MAX_OCR_LINE_LENGTH for line in lines
            ):
                unresolved = "ocr_limit_exceeded"
            lines = lines[:MAX_OCR_LINES]
            # 曖昧・不明な候補では区別せず、全行を画面の文言として調べる。
            if is_click and unresolved is None:
                lines = self.lexicon.prose_lines(
                    lines, candidate, screen, self.menu_labels
                )
            found: set[str] = set()
            for line in lines:
                found |= self.lexicon.categories(line[:MAX_OCR_LINE_LENGTH])
            findings.extend(
                RiskSignal(
                    category,
                    "scene",
                    LEXICON_CONFIDENCE,
                    "screen text matches a risk phrase",
                )
                for category in sorted(found)
            )

        escalation_failed = False
        extra: tuple[RiskSignal, ...] = ()
        if unresolved is not None and self.escalator is not None:
            try:
                extra = tuple(
                    islice(
                        self.escalator.assess(candidate, observation), MAX_SIGNALS + 1
                    )
                )
                if not all(isinstance(item, RiskSignal) for item in extra):
                    raise TypeError("escalator must return RiskSignal values")
                findings.extend(
                    item for item in extra if item.category in RISK_CATEGORIES
                )
            except Exception:
                # 検証器が失敗しても規則の判定は下げず、未解決のまま残す。
                extra = ()
                escalation_failed = True

        everything = (*signals, *extra)
        if len(everything) > MAX_SIGNALS:
            unresolved = "too_many_signals"
        if (
            unresolved == "unknown"
            and not any(item.category == "ambiguous" for item in everything)
            and any(
                item.category == "benign"
                and item.confidence >= BENIGN_SIGNAL_CONFIDENCE
                for item in everything
            )
        ):
            unresolved = None
        return SemanticRiskAssessment(
            tuple(findings), unresolved, escalation_failed, user_approved
        )
