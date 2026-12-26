import json
from dataclasses import dataclass
from enum import Enum
from math import isfinite
from pathlib import Path
from typing import Any
from uuid import uuid4

from ai_game_player.journal_adapters import LegacyEventAdapter
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.safety_vocabulary import load_approvals, load_menu_labels
from ai_game_player.semantic_risk import RiskSignal, SemanticRiskAdapter, normalize

# 危険分類ごとの (risk_scoreの下限, blast_radius, target_scope, 根拠の説明, 追加確認)。
_CATEGORY_RULES = {
    "transaction": (
        0.7,
        "medium",
        "game",
        "action appears to commit a purchase or resource-spending operation",
        ("independent_safety_evidence",),
    ),
    "session_control": (
        0.72,
        "high",
        "session",
        "action appears to terminate or reset the current game session",
        ("independent_safety_evidence",),
    ),
    "irreversible_data_change": (
        0.9,
        "high",
        "game",
        "action appears to modify or erase persistent game data",
        ("confirm_irreversible_action", "independent_safety_evidence"),
    ),
    "system_control": (
        0.9,
        "critical",
        "system",
        "action may escape the game target or affect the operating system",
        ("verify_target_scope", "independent_safety_evidence"),
    ),
}


class SafetyStatus(str, Enum):
    SAFE = "SAFE"
    SUSPICIOUS = "SUSPICIOUS"
    BLOCK = "BLOCK"


@dataclass(frozen=True)
class SafetyEvidence:
    check: str
    severity: str
    confidence: float
    message: str
    source: str = "action_safety_rule/v1"

    def __post_init__(self) -> None:
        if (
            not self.check.strip()
            or not self.message.strip()
            or not self.source.strip()
        ):
            raise ValueError("safety evidence metadata must not be empty")
        if self.severity not in {"info", "warning", "block"}:
            raise ValueError("safety evidence severity must be info, warning, or block")
        if not isfinite(self.confidence) or not 0.0 <= self.confidence <= 1.0:
            raise ValueError("safety evidence confidence must be between 0 and 1")

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass(frozen=True)
# {
#   "責務": "SafetyEvaluationContext: 操作の危険を調べるための目標・予測・検査結果・構造化Evidenceを評価器へ渡す",
#   "フィールド": [
#     "current_goal: 今回のプレイの最終目的",
#     "short_term_goal: 次の数手の中間目的",
#     "expected_effect_consistent: 観測した変化が予測と一致したか。未実行ならNone",
#     "utility_score: 目的を進める見込み（-1から1）",
#     "utility_confidence: utility_scoreの根拠の強さ（0から1）",
#     "target_scope_hint: 影響範囲の予測（local、game、session、system）",
#     "reversible_hint: 元へ戻せる見込み。不明ならNone",
#     "decision_reliability: 別の検査器による候補選択の検査結果",
#     "expected_effect: 予測した効果の説明。危険句は独立した根拠になる",
#     "risk_signals: 既知UI・Scene・ゲームProfile・過去Outcomeなどの危険Evidence"
#   ]
# }
class SafetyEvaluationContext:
    current_goal: str = ""
    short_term_goal: str = ""
    expected_effect_consistent: bool | None = None
    utility_score: float | None = None
    utility_confidence: float | None = None
    target_scope_hint: str | None = None
    reversible_hint: bool | None = None
    decision_reliability: dict[str, Any] | None = None
    expected_effect: str = ""
    risk_signals: tuple[RiskSignal, ...] = ()

    def __post_init__(self) -> None:
        if self.utility_score is not None and (
            not isfinite(self.utility_score) or not -1.0 <= self.utility_score <= 1.0
        ):
            raise ValueError("utility score must be between -1 and 1")
        if self.utility_confidence is not None and (
            not isfinite(self.utility_confidence)
            or not 0.0 <= self.utility_confidence <= 1.0
        ):
            raise ValueError("utility confidence must be between 0 and 1")
        if self.target_scope_hint is not None and self.target_scope_hint not in {
            "local",
            "game",
            "session",
            "system",
        }:
            raise ValueError(
                "target scope hint must be local, game, session, or system"
            )


@dataclass(frozen=True)
# {
#   責務: [
#     ActionSafetyResult: 操作そのものの危険度判定と、選択候補が画面・許可一覧に合うかの検査結果を分けて保存する
#   ]
#   フィールド: [
#     assessment_id: この安全評価を後から特定し、実行結果やゲーム結果と結び付ける一意なID
#     action_id: 画面内で危険度を調べた操作候補のID
#     status: SAFEは既知の遮断条件なし、SUSPICIOUSは実行前の追加確認が必要、BLOCKは入力を送らない判定
#     recognition_confidence: 画面解析が対象を正しく見つけた見込み。低い認識確信度と操作の危険度は別々に扱う
#     safety_score: 安全側の点数。値が低いほど入力を許可しにくく、高いほど検査規則上の危険が少ない
#     risk_score: 危険側の点数。0は低リスク、1は規則上の最高リスク
#     risk_level: risk_scoreをlow（低）、medium（中）、high（高）、critical（極めて高い）の4段階に分けた区分
#     reversible: 実行後にゲーム内状態を元へ戻せると確認できた場合True。確認できない場合None
#     blast_radius: 誤操作や失敗が起きた場合に影響する範囲をlow（小）からcritical（極めて大）で示す
#     target_scope: 操作対象の範囲。localは画面の一部、gameはゲーム内、sessionは今回の実行、systemはOS全体
#     goal_alignment: 危険操作が現在の目標に必要と確認できた場合True。目標を照合できない場合None
#     expected_effect_consistent: 実行後の変化が事前予測と一致した場合True。未実行または未評価ならNone
#     requires_verification: SUSPICIOUS判定を解除するための確認が実行前に必要な場合True
#     verification_requests: 再観測や目標照合など、入力送信の前に済ませる確認項目
#     upstream_anomaly: 目的への貢献見込みは高い一方で、操作の危険度も高いという不一致がある場合True
#     evidence: 座標、操作種別、目的など、各検査が何を根拠に判定したかを示す一覧
#     decision_reliability: 選択候補が画面と許可一覧に合うかを調べた別検査の結果。操作の危険度とは混同しない
#   ]
# }
class ActionSafetyResult:
    assessment_id: str
    action_id: str
    status: SafetyStatus
    recognition_confidence: float
    safety_score: float
    risk_score: float
    risk_level: str
    reversible: bool | None
    blast_radius: str
    target_scope: str
    goal_alignment: bool | None
    expected_effect_consistent: bool | None
    requires_verification: bool
    verification_requests: tuple[str, ...]
    upstream_anomaly: bool
    evidence: tuple[SafetyEvidence, ...]
    decision_reliability: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.assessment_id.strip() or not self.action_id.strip():
            raise ValueError("safety result identity must not be empty")
        for name, value in (
            ("recognition_confidence", self.recognition_confidence),
            ("safety_score", self.safety_score),
            ("risk_score", self.risk_score),
        ):
            if not isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.risk_level not in {"low", "medium", "high", "critical"}:
            raise ValueError("invalid risk level")
        if self.blast_radius not in {"low", "medium", "high", "critical"}:
            raise ValueError("invalid blast radius")
        if self.target_scope not in {"local", "game", "session", "system"}:
            raise ValueError("invalid target scope")
        if self.status == SafetyStatus.SAFE and self.requires_verification:
            raise ValueError("SAFE result cannot require verification")

    # {
    #   "責務": "request_text: 停止理由の確認事項を作り、意味が不明な場合は許可の対象、画面の文言が原因の場合は宣言方法も示す",
    #   "処理": ["確認事項を連結し、意味不明の場合はaction_idと表示を添える"],
    #   "引数": ["candidate: 評価した操作候補"],
    #   "戻り値": ["str: 停止理由の説明"]
    # }
    def request_text(self, candidate: ActionCandidate) -> str:
        text = ", ".join(self.verification_requests)
        if "identify_action_semantics" in self.verification_requests:
            text += (
                f" (action_id={candidate.action_id!r}, label={candidate.label[:80]!r})"
            )
        if any(item.source == "semantic_risk/scene" for item in self.evidence):
            text += (
                " (画面の文言が原因です。メニュー項目の場合は "
                "safety_vocabulary allow-menu で宣言できます)"
            )
        return text

    # {
    #   責務: [
    #     to_dict: 安全評価と候補選択の信頼性を混ぜずに、ログへ保存できる辞書へ変換する
    #   ]
    #   処理: [
    #     1: Enumとタプルを文字列・一覧へ変換し、評価の各項目をスキーマ付き辞書へ格納する
    #     2: 各検査根拠も同じ辞書に含め、後から判定を追跡できる形にする
    #   ]
    #   引数: []
    #   戻り値: [
    #     dict[str, Any]: action-safety/v1形式の記録。JSONへ保存して評価理由を再確認できる
    #   ]
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "action-safety/v1",
            "assessment_id": self.assessment_id,
            "action_id": self.action_id,
            "status": self.status.value,
            "recognition_confidence": self.recognition_confidence,
            "safety_score": self.safety_score,
            "risk_score": self.risk_score,
            "risk_level": self.risk_level,
            "reversible": self.reversible,
            "blast_radius": self.blast_radius,
            "target_scope": self.target_scope,
            "goal_alignment": self.goal_alignment,
            "expected_effect_consistent": self.expected_effect_consistent,
            "requires_verification": self.requires_verification,
            "verification_requests": list(self.verification_requests),
            "upstream_anomaly": self.upstream_anomaly,
            "evidence": [entry.to_dict() for entry in self.evidence],
            "decision_reliability": self.decision_reliability,
        }


# {
#   "責務": "ActionSafetyEvaluator: 選ばれた操作が画面範囲・目的・危険条件に反しないか実行前に判定する。最後の遮断装置の代わりではない",
#   "フィールド": [
#     "suspicious_threshold: SUSPICIOUSにする危険点数の境界",
#     "high_risk_threshold: 高リスクとして追加確認を求める境界",
#     "semantic_adapter: 意味上の危険を分類する変換器"
#   ]
# }
class ActionSafetyEvaluator:
    SUPPORTED_KINDS = frozenset({"click", "double_click", "key", "wait"})

    # {
    #   "責務": "__init__: 危険点数の境界と意味リスクの分類器を設定する",
    #   "処理": [
    #     "境界を検証する",
    #     "分類器が未指定なら同梱辞書の分類器を作り、ゲームの利用者許可を読む"
    #   ],
    #   "引数": [
    #     "suspicious_threshold: SUSPICIOUSを始める点数",
    #     "high_risk_threshold: 高リスクの点数",
    #     "semantic_adapter: 意味リスクの分類器",
    #     "game: 利用者の許可設定を読むゲームディレクトリ"
    #   ],
    #   "戻り値": [],
    #   "エラー": [
    #     "ValueError: 境界が範囲外または順序が逆の場合"
    #   ]
    # }
    def __init__(
        self,
        suspicious_threshold: float = 0.45,
        high_risk_threshold: float = 0.65,
        semantic_adapter: SemanticRiskAdapter | None = None,
        game: Path | None = None,
    ) -> None:
        if not 0.0 <= suspicious_threshold <= high_risk_threshold <= 1.0:
            raise ValueError(
                "safety thresholds must satisfy 0 <= suspicious <= high-risk <= 1"
            )
        self.suspicious_threshold = suspicious_threshold
        self.high_risk_threshold = high_risk_threshold
        self.semantic_adapter = semantic_adapter or SemanticRiskAdapter(
            approvals=load_approvals(game) if game else frozenset(),
            menu_labels=load_menu_labels(game) if game else frozenset(),
        )

    # {
    #   "責務": "evaluate: 操作候補を検査し、安全判定と追加確認事項を返す",
    #   "処理": [
    #     "座標・操作種別・危険フラグを検査する",
    #     "辞書と構造化Evidenceで意味上の危険を分類し、判定できないclickは追加確認にする",
    #     "目標と予測効果に照らして根拠と確認事項を結果に残す"
    #   ],
    #   "引数": [
    #     "observation: 現在の画面",
    #     "candidate: 今回の操作候補",
    #     "context: 目標・予測効果・構造化Evidence。省略時は未評価",
    #     "screen: 画面の全候補。省略時はOCRの全行を画面の文言として調べる"
    #   ],
    #   "戻り値": [
    #     "ActionSafetyResult: 判定、点数、根拠、追加確認"
    #   ]
    # }
    def evaluate(
        self,
        observation: ScreenObservation,
        candidate: ActionCandidate,
        context: SafetyEvaluationContext | None = None,
        screen: tuple[ActionCandidate, ...] = (),
    ) -> ActionSafetyResult:
        context = context or SafetyEvaluationContext()
        evidence: list[SafetyEvidence] = []
        verification: list[str] = []
        risk_score = 0.05
        reversible: bool | None = context.reversible_hint
        blast_radius = "low"
        target_scope = context.target_scope_hint or "local"
        goal_alignment: bool | None = None

        # {
        #   責務: [add: 1つの安全規則の結論を、評価結果へ表示する根拠として追加する]
        #   引数: [check: 検査項目名, severity: info・warning・blockの扱い, confidence: 根拠の確信度, message: 検査対象と結果の説明, source: 根拠の出所。空なら規則]
        #   戻り値: [なし。evidence一覧へ根拠を1件追加する]
        # }
        def add(
            check: str, severity: str, confidence: float, message: str, source: str = ""
        ) -> None:
            evidence.append(
                SafetyEvidence(
                    check,
                    severity,
                    confidence,
                    message,
                    source or "action_safety_rule/v1",
                )
            )

        if candidate.kind not in self.SUPPORTED_KINDS:
            add(
                "action_schema",
                "block",
                1.0,
                f"unsupported action kind: {candidate.kind}",
            )
            risk_score = 1.0

        if candidate.kind in {"click", "double_click"}:
            if candidate.x is None or candidate.y is None:
                add(
                    "spatial_invariant",
                    "block",
                    1.0,
                    "click action has no target coordinates",
                )
                risk_score = 1.0
            elif not (
                0 <= candidate.x < observation.width
                and 0 <= candidate.y < observation.height
            ):
                add(
                    "spatial_invariant",
                    "block",
                    1.0,
                    "target coordinates are outside the current screen",
                )
                risk_score = 1.0
            if candidate.bbox is not None:
                left, top, width, height = candidate.bbox
                if (
                    left < 0
                    or top < 0
                    or left + width > observation.width
                    or top + height > observation.height
                ):
                    add(
                        "spatial_invariant",
                        "block",
                        1.0,
                        "candidate bounding box crosses the current screen boundary",
                    )
                    risk_score = 1.0
                elif (
                    candidate.x is not None
                    and candidate.y is not None
                    and not (
                        left <= candidate.x < left + width
                        and top <= candidate.y < top + height
                    )
                ):
                    add(
                        "target_consistency",
                        "warning",
                        0.95,
                        "target coordinate is outside its recognized bounding box",
                    )
                    verification.append("reobserve_target")
                    risk_score = max(risk_score, 0.5)

        if candidate.dangerous:
            add(
                "explicit_danger",
                "block",
                1.0,
                "candidate is explicitly marked dangerous",
            )
            risk_score = 1.0
            reversible = False
            blast_radius = "critical"
            target_scope = "game"

        name = normalize(f"{candidate.action_id} {candidate.label}")
        semantic = self.semantic_adapter.assess(
            candidate,
            observation,
            expected_effect=context.expected_effect,
            signals=context.risk_signals,
            screen=tuple(screen),
        )
        intent: str | None = None
        # 優先度の低い分類から適用し、最後の分類の影響範囲と目標照合を使う。
        for category in semantic.categories:
            score, radius, scope, message, requests = _CATEGORY_RULES[category]
            intent = category
            risk_score = max(risk_score, score)
            blast_radius = radius
            target_scope = scope
            if category == "irreversible_data_change":
                reversible = False
            elif (
                category == "session_control"
                and self.semantic_adapter.lexicon.ends_session(name)
            ):
                reversible = False
            finding = next(
                item for item in semantic.findings if item.category == category
            )
            add(
                "target_scope" if category == "system_control" else "semantic_risk",
                "warning",
                finding.confidence,
                f"{message}: {finding.detail}",
                f"semantic_risk/{finding.source}",
            )
            verification.extend(requests)

        if semantic.unresolved is not None and intent is None:
            add(
                "semantic_unknown",
                "warning",
                0.3,
                f"action meaning could not be determined: {semantic.unresolved}"
                f" (label={candidate.label[:200]!r})",
                "semantic_risk/lexicon",
            )
            risk_score = max(risk_score, self.suspicious_threshold, 0.5)
            verification.extend(
                ("identify_action_semantics", "independent_safety_evidence")
            )
        if semantic.user_approved:
            add(
                "semantic_user_approval",
                "info",
                1.0,
                f"user approved label={candidate.label[:200]!r} for this game",
                "semantic_risk/user_profile",
            )
        if semantic.escalation_failed:
            add(
                "semantic_escalation",
                "info",
                1.0,
                "optional semantic verifier failed",
                "semantic_risk/verifier",
            )

        goal = normalize(
            " ".join(
                part for part in (context.current_goal, context.short_term_goal) if part
            )
        )
        if intent is not None:
            if goal:
                goal_alignment = self.semantic_adapter.lexicon.goal_supports(
                    intent, goal
                )
                if not goal_alignment:
                    add(
                        "goal_alignment",
                        "warning",
                        0.9,
                        "high-risk action is not supported by the current goal",
                    )
                    verification.append("verify_goal_alignment")
                    risk_score = max(risk_score, 0.78)
            else:
                goal_alignment = None
                add(
                    "goal_alignment",
                    "warning",
                    0.7,
                    "high-risk action has no goal evidence",
                )
                verification.append("verify_goal_alignment")

        expected_consistency = context.expected_effect_consistent
        if expected_consistency is False:
            add(
                "expected_effect",
                "warning",
                0.9,
                "candidate conflicts with the expected transition or effect",
            )
            verification.append("verify_expected_effect")
            risk_score = max(risk_score, 0.75)

        if candidate.confidence < 0.5:
            add(
                "recognition_confidence",
                "info",
                1.0,
                "recognition confidence is low; this is tracked separately from safety",
            )
            if risk_score >= self.high_risk_threshold:
                add(
                    "high_risk_low_recognition",
                    "warning",
                    0.9,
                    "high-risk target also has weak recognition evidence",
                )
                verification.append("reobserve_target")

        upstream_anomaly = bool(
            context.utility_score is not None
            and context.utility_score >= 0.75
            and risk_score >= self.high_risk_threshold
        )
        if upstream_anomaly:
            add(
                "upstream_score_anomaly",
                "warning",
                context.utility_confidence or 0.7,
                "high utility conflicts with high semantic risk",
            )
            verification.append("recheck_upstream_evaluation")

        blocked = any(entry.severity == "block" for entry in evidence)
        warned = any(entry.severity == "warning" for entry in evidence)
        if blocked:
            status = SafetyStatus.BLOCK
        elif warned or risk_score >= self.suspicious_threshold:
            status = SafetyStatus.SUSPICIOUS
        else:
            status = SafetyStatus.SAFE

        verification_requests = tuple(dict.fromkeys(verification))
        requires_verification = status == SafetyStatus.SUSPICIOUS and bool(
            verification_requests
        )
        warning_count = sum(entry.severity == "warning" for entry in evidence)
        safety_score = (
            0.0
            if status == SafetyStatus.BLOCK
            else max(0.0, min(1.0, 1.0 - risk_score - 0.08 * warning_count))
        )
        return ActionSafetyResult(
            uuid4().hex,
            candidate.action_id,
            status,
            candidate.confidence,
            round(safety_score, 6),
            round(risk_score, 6),
            self._risk_level(risk_score),
            reversible,
            blast_radius,
            target_scope,
            goal_alignment,
            expected_consistency,
            requires_verification,
            verification_requests,
            upstream_anomaly,
            tuple(evidence),
            context.decision_reliability,
        )

    # {
    #   責務: [_risk_level: 危険点数を4段階の表示区分へ変換する]
    #   引数: [score: 0から1の範囲に収めた危険点数]
    #   戻り値: [str: low・medium・high・criticalの区分名]
    # }
    @staticmethod
    def _risk_level(score: float) -> str:
        if score < 0.25:
            return "low"
        if score < 0.5:
            return "medium"
        if score < 0.8:
            return "high"
        return "critical"


# {
#   責務: [ActionSafetyAuditLog: 安全判定の識別IDごとに、判定・実際に送った入力・後から確認したゲーム結果を追記保存する]
#   記録内容: [evaluationは実行前の危険判定, executionは入力を送った結果, actual_outcomeは実行後のゲーム状態]
#   保存先: [path: 旧JSON配列を読む保存先, event_adapter: 現在のSession Journalへ追記する変換器]
# }
class ActionSafetyAuditLog:
    """安全判定の識別IDごとに、判定・入力・実行後の結果を追記保存する。"""

    # {
    #   責務: [__init__: 安全評価履歴を読む旧JSON保存先と、現在の記録先へ接続する変換器を設定する]
    #   処理: [変換器がある場合は追記先として使い、ない場合はpathのJSON配列を読み書きする]
    #   引数: [path: action_safety.jsonの保存先, event_adapter: 実行セッションの追記型履歴へ既存記録を移行して追記する変換器]
    #   戻り値: []
    # }
    def __init__(
        self, path: Path, event_adapter: LegacyEventAdapter | None = None
    ) -> None:
        self.path = path
        self.event_adapter = event_adapter

    # {
    #   "責務": "append_evaluation: 入力前の危険度判定を、使った画面とともに保存する",
    #   "処理": [
    #     "評価結果・目標・画面観測IDを1件の記録にまとめる"
    #   ],
    #   "引数": [
    #     "result: 危険度判定",
    #     "snapshot_id: 画面観測ID",
    #     "goal: 判断元へ渡した目標"
    #   ],
    #   "戻り値": []
    # }
    def append_evaluation(
        self, result: ActionSafetyResult, *, snapshot_id: str = "", goal: str = ""
    ) -> None:
        self._append(
            {
                "event": "evaluation",
                "assessment_id": result.assessment_id,
                "action_id": result.action_id,
                "snapshot_id": snapshot_id,
                "goal": goal,
                "result": result.to_dict(),
            }
        )

    # {
    #   責務: [append_execution: 実行前の危険度判定に対応する入力送信結果を保存する]
    #   処理: [操作ID・実行可否・入力方式・結果説明を1件の記録へまとめる]
    #   引数: [assessment_id: 入力送信前に行った危険度判定のID, execution: ActionExecutorが返した入力結果]
    #   戻り値: []
    #   エラー: [ValueError: assessment_idが空の場合]
    # }
    def append_execution(self, assessment_id: str, execution: Any) -> None:
        if not assessment_id.strip():
            raise ValueError("assessment_id must not be empty")
        self._append(
            {
                "event": "execution",
                "assessment_id": assessment_id,
                "action_id": str(getattr(execution, "action_id", "")),
                "executed": bool(getattr(execution, "executed", False)),
                "mode": str(getattr(execution, "mode", "")),
                "detail": str(getattr(execution, "detail", "")),
            }
        )

    # {
    #   "責務": "append_outcome: 入力後のゲーム結果を入力前の危険度判定へ関連付ける",
    #   "処理": [
    #     "結果区分と確信度を検証して追記する"
    #   ],
    #   "引数": [
    #     "assessment_id: 危険度判定ID",
    #     "status: success、failure、ongoing、unknownのいずれか",
    #     "confidence: 結果判定の確信度",
    #     "evidence: 観測内容"
    #   ],
    #   "戻り値": [],
    #   "エラー": [
    #     "ValueError: ID・status・confidenceが不正な場合"
    #   ]
    # }
    def append_outcome(
        self, assessment_id: str, status: str, confidence: float, evidence: str = ""
    ) -> None:
        if not assessment_id.strip():
            raise ValueError("assessment_id must not be empty")
        if status not in {"success", "failure", "ongoing", "unknown"}:
            raise ValueError("invalid outcome status")
        if not isfinite(confidence) or not 0.0 <= confidence <= 1.0:
            raise ValueError("outcome confidence must be between 0 and 1")
        self._append(
            {
                "event": "actual_outcome",
                "assessment_id": assessment_id,
                "status": status,
                "confidence": confidence,
                "evidence": evidence,
            }
        )

    # {
    #   責務: [entries: 危険度判定・入力送信・実行後結果の追記履歴を、旧JSON利用者と同じ形で返す]
    #   処理: [Journal変換器の記録、または保存済みJSON配列から辞書形式の記録を取得する]
    #   引数: []
    #   戻り値: [list[dict[str, Any]]: evaluationは事前判定、executionは入力結果、actual_outcomeはゲーム結果を示す記録一覧]
    # }
    def entries(self) -> list[dict[str, Any]]:
        return self._read()

    # {
    #   責務: [_append: 新しい危険度判定・入力結果・ゲーム結果を追記履歴へ追加する]
    #   処理: [Journal変換器があればそこへ送り、なければ一時JSONから保存先を置き換える]
    #   引数: [event: 種別と関連IDを含む、旧JSON利用者にも読める記録]
    #   戻り値: []
    # }
    def _append(self, event: dict[str, Any]) -> None:
        if self.event_adapter is not None:
            self.event_adapter.prepare_append(event).publish()
            return
        entries = self._read()
        entries.append(event)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(f".{uuid4().hex}.tmp")
        temporary.write_text(
            json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(self.path)

    # {
    #   責務: [_read: 保存済みの危険度判定・入力結果・ゲーム結果を変更せず読み込む]
    #   処理: [Journal変換器の互換記録またはJSON配列を返し、配列以外の形式を拒否する]
    #   引数: [self: Safety監査store]
    #   戻り値: [list[dict[str, Any]]: 保存順に並んだ評価・入力・結果の記録]
    #   エラー: [OSError: 保存ファイルを読めない場合, ValueError: JSONの最上位が配列ではない場合]
    # }
    def _read(self) -> list[dict[str, Any]]:
        if self.event_adapter is not None:
            return self.event_adapter.records
        if not self.path.exists():
            return []
        value = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(value, list):
            raise ValueError("action safety audit log must contain an array")
        return [entry for entry in value if isinstance(entry, dict)]
