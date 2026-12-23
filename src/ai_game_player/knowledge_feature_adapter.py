"""Scopeを照合したKnowledgeを観測と区別したsoft evidenceへ投影する。"""

from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
from typing import Any, Callable

from ai_game_player.candidate_category import categorize_candidates
from ai_game_player.decision_context import DecisionContext
from ai_game_player.knowledge_projection import PROJECTION_VERSION, KnowledgeProjection
from ai_game_player.knowledge_scope import KnowledgeScope
from ai_game_player.knowledge_snapshot import KnowledgeSnapshot
from ai_game_player.learning_identity import LearningIdentityPolicy
from ai_game_player.models import ScreenObservation
from ai_game_player.strategic_prior import EphemeralEvidence, MacroBinding

MAX_HINT_ENTRIES = 64
MAX_SOURCE_RANGES = 8
# 1回の判断でマクロ判断の重みを反映する候補の上限。
MAX_MACRO_TARGETS = 64
SUPPORT_PRIOR = 4.0


# {
#   "責務": {"KnowledgeFeatureAdapter": "Knowledgeの版・scope・期限の照合と、マクロ判断の一時evidenceの合成を行い、一回の判断へ固定する。"},
#   "フィールド": {
#     "_snapshot_source": "選択済みのimmutable Snapshotを取得する関数", "_scope_source": "信頼されたSession設定からscopeを得る関数",
#     "_clock": "UTCの評価時刻を返す時計", "_max_age_seconds": "任意の最大経過秒", "_expose_to_models": "モデルcontextへ投影を含める明示許可",
#     "_identity_policy": "明示profileの再対応保証。指定時は衝突候補を適用保留する",
#     "_ephemeral_source": "現在の結び付けに有効な一時evidenceを返す任意の関数", "_binding_source": "観測から現在の結び付けを返す任意の関数"
#   }
# }
class KnowledgeFeatureAdapter:
    # {
    #   "責務": "Knowledge・scope・マクロ判断の取得元と、期限・公開設定を固定する。",
    #   "処理": ["最大経過時間と公開設定を検証する", "Snapshotの昇格・学習や外部送信は開始しない"],
    #   "引数": {
    #     "snapshot_source": "現在scopeの選択済み版を返す。欠落時はNone", "scope_source": "信頼されたSession側で決めたscope。OCR文字列から生成しない",
    #     "clock": "aware datetimeを返す時計。省略時は現在UTC", "max_age_seconds": "作成からの経過上限。NoneならSnapshotのexpires_atだけを使う",
    #     "expose_to_models": "既定False。モデル要求に投影を含める明示許可", "identity_policy": "省略時は従来ID契約",
    #     "ephemeral_source": "PriorHolder等。省略時はマクロ判断を反映しない", "binding_source": "現在のMacroBindingを返す。省略時は未確定扱い"
    #   },
    #   "戻り値": [],
    #   "エラー": {"ValueError": "最大経過秒が非有限・非正、または公開設定がbool以外"}
    # }
    def __init__(
        self,
        snapshot_source: Callable[[KnowledgeScope], KnowledgeSnapshot | None],
        scope_source: Callable[[ScreenObservation], KnowledgeScope | None],
        *,
        clock: Callable[[], datetime] | None = None,
        max_age_seconds: float | None = None,
        expose_to_models: bool = False,
        identity_policy: LearningIdentityPolicy | None = None,
        ephemeral_source: (
            Callable[[MacroBinding | None], EphemeralEvidence | None] | None
        ) = None,
        binding_source: (
            Callable[[ScreenObservation], MacroBinding | None] | None
        ) = None,
    ) -> None:
        if max_age_seconds is not None and (
            isinstance(max_age_seconds, bool)
            or not isfinite(max_age_seconds)
            or max_age_seconds <= 0
        ):
            raise ValueError("maximum knowledge age must be finite and positive")
        if type(expose_to_models) is not bool:
            raise ValueError("knowledge model exposure must be a boolean")
        self._snapshot_source = snapshot_source
        self._scope_source = scope_source
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._max_age_seconds = max_age_seconds
        self._expose_to_models = expose_to_models
        self._identity_policy = identity_policy
        self._ephemeral_source = ephemeral_source
        self._binding_source = binding_source

    # {
    #   責務: [apply: 許可候補や観測を変えず、この判断に対応するKnowledge投影だけを追加する]
    #   処理: [scopeとSnapshotを一度ずつ取得し、失敗時は空の投影を記録して静的判断へ戻す]
    #   引数: [context: 既存の候補評価で生成した判断材料, observation: 同じ判断時点の観測]
    #   戻り値: [DecisionContext: 元の候補・許可状態・観測・前回結果を保持した新しい値]
    # }
    def apply(
        self, context: DecisionContext, observation: ScreenObservation
    ) -> DecisionContext:
        projection = self.project(context, observation)
        return replace(context, knowledge_projection=projection)

    # {
    #   "責務": "Knowledgeの投影を作り、有効なマクロ判断があれば合成する。",
    #   "処理": ["Knowledgeとマクロ判断を別々に評価し、片方の失敗で他方を失わない", "取得元が無ければKnowledgeの投影をそのまま返す"],
    #   "引数": {"context": "投影を結び付ける判断snapshotと許可候補", "observation": "同時点の観測"},
    #   "戻り値": {"KnowledgeProjection": "このstepだけの投影"}
    # }
    def project(
        self, context: DecisionContext, observation: ScreenObservation
    ) -> KnowledgeProjection:
        projection = self._project_knowledge(context, observation)
        if self._ephemeral_source is None:
            return projection
        return self._merge_macro(context, observation, projection)

    # {
    #   "責務": "現在のscopeと時刻で使えるSnapshotから、件数を制限したsoft hintを作る。",
    #   "処理": ["期限・作成時刻・scope・型を照合し、sample数と不確実性でpriorを縮小する", "入力元の障害は理由コードで記録する"],
    #   "引数": {"context": "投影を結び付ける判断材料", "observation": "現在scopeを取得する観測"},
    #   "戻り値": {"KnowledgeProjection": "Knowledgeの版・出所・soft hint、または静的fallbackの理由"}
    # }
    def _project_knowledge(
        self, context: DecisionContext, observation: ScreenObservation
    ) -> KnowledgeProjection:
        payload = _empty_projection(context.snapshot_id)
        try:
            scope = self._scope_source(observation)
            if not isinstance(scope, KnowledgeScope):
                return self._fallback(payload, "scope_unavailable")
            snapshot = self._snapshot_source(scope)
            if snapshot is None:
                return self._fallback(payload, "missing")
            if not isinstance(snapshot, KnowledgeSnapshot):
                return self._fallback(payload, "invalid_snapshot")
            if snapshot.scope != scope:
                return self._fallback(payload, "scope_mismatch")
            now = self._clock()
            if now.tzinfo is None or now.utcoffset() is None:
                return self._fallback(payload, "invalid_clock")
            created = datetime.fromisoformat(snapshot.created_at.replace("Z", "+00:00"))
            age = (now - created).total_seconds()
            if age < 0:
                return self._fallback(payload, "future_snapshot")
            if snapshot.is_expired(now):
                return self._fallback(payload, "expired")
            if self._max_age_seconds is not None and age > self._max_age_seconds:
                return self._fallback(payload, "stale")
            values = snapshot.to_dict()
            return self._make_projection(context, values, snapshot)
        except Exception:
            # Callback failures must not expose paths, raw observations or exception text.
            return self._fallback(payload, "source_unavailable")

    # {
    #   "責務": "一時evidenceの重みを許可候補へ1回だけ合成し、直列化しない合成値として投影へ固定する。",
    #   "処理": ["結び付けと一時evidenceを取得する", "許可候補の意味カテゴリで禁止・加算対象を決め、64件までに絞る", "禁止は-1.0、他は k+m を[-1, 1]へ丸める", "許可候補がすべて禁止なら prior を破棄する", "例外は本文を残さず source_unavailable にする"],
    #   "引数": {"context": "許可候補と判断ID", "observation": "結び付けを得る観測", "projection": "Knowledge側の投影"},
    #   "戻り値": {"KnowledgeProjection": "macro の状態を加えた投影。prior が一度も無ければ引数のまま"}
    # }
    def _merge_macro(
        self,
        context: DecisionContext,
        observation: ScreenObservation,
        projection: KnowledgeProjection,
    ) -> KnowledgeProjection:
        source = self._ephemeral_source
        assert source is not None
        try:
            current = (
                None
                if self._binding_source is None
                else self._binding_source(observation)
            )
            evidence = source(current)
            if evidence is None:
                miss = getattr(source, "last_miss", None)
                if miss is None:
                    return projection
                return self._macro_fallback(projection, miss[1], miss[0])
            if not isinstance(evidence, EphemeralEvidence):
                raise TypeError("ephemeral source returned an unknown value")
            allowed = set(context.allowed_action_ids) & {
                c.action_id for c in context.candidates if c.allowed
            }
            categories = categorize_candidates(context.candidates)
            weights = dict(evidence.category_weights)
            forbidden = {
                action_id
                for action_id in allowed
                if categories[action_id].category in evidence.forbidden_categories
            }
            if allowed and forbidden == allowed:
                discard = getattr(source, "discard", None)
                if discard is not None:
                    discard(evidence.prior_id)
                return self._macro_fallback(
                    projection, evidence.prior_id, "all_excluded"
                )
            targets = sorted(
                (
                    action_id not in forbidden,
                    -abs(weights.get(categories[action_id].category, 0.0)),
                    action_id,
                )
                for action_id in allowed
                if action_id in forbidden or categories[action_id].category in weights
            )
            payload = projection.to_dict()
            effective = (
                dict(payload["priors"]) if payload["status"] == "applied" else {}
            )
            for _, _, action_id in targets[:MAX_MACRO_TARGETS]:
                effective[action_id] = (
                    -1.0
                    if action_id in forbidden
                    else max(
                        -1.0,
                        min(
                            1.0,
                            effective.get(action_id, 0.0)
                            + weights[categories[action_id].category],
                        ),
                    )
                )
            payload["macro"] = {"prior_id": evidence.prior_id, "status": "applied"}
            payload["truncated"]["macro_priors"] = max(
                0, len(targets) - MAX_MACRO_TARGETS
            )
            return KnowledgeProjection.from_dict(
                payload,
                expose_to_models=self._expose_to_models,
                effective_priors=effective,
                forbidden_action_ids=frozenset(
                    action_id
                    for _, _, action_id in targets[:MAX_MACRO_TARGETS]
                    if action_id in forbidden
                ),
            )
        except Exception:
            return self._macro_fallback(projection, None, "source_unavailable")

    # {
    #   "責務": "マクロ判断を反映しなかった理由だけを投影へ加える。",
    #   "処理": ["Knowledge側の値は変えず、macro に状態と理由を書く"],
    #   "引数": {"projection": "Knowledge側の投影", "prior_id": "対象のprior。不明ならNone", "reason": "固定の理由コード"},
    #   "戻り値": {"KnowledgeProjection": "重みを合成しない投影"}
    # }
    def _macro_fallback(
        self, projection: KnowledgeProjection, prior_id: str | None, reason: str
    ) -> KnowledgeProjection:
        macro = {"status": "fallback", "reason": reason}
        if prior_id is not None:
            macro["prior_id"] = prior_id
        return KnowledgeProjection.from_dict(
            {**projection.to_dict(), "macro": macro},
            expose_to_models=self._expose_to_models,
        )

    # {
    #   責務: [_make_projection: 検証済みの一つの版から候補priorと参考hintを固定する]
    #   処理: [未知結果を除いたsample支持と不確実性・候補信頼性でpriorを縮小し、件数を制限する]
    #   引数: [context: 許可候補と判断ID, values: 検証済みSnapshotの独立した写し, snapshot: 同じ版の不変値]
    #   戻り値: [KnowledgeProjection: boundedなsoft priorと出所。Safety条件は含めない]
    # }
    def _make_projection(
        self,
        context: DecisionContext,
        values: dict[str, Any],
        snapshot: KnowledgeSnapshot,
    ) -> KnowledgeProjection:
        allowed = set(context.allowed_action_ids) & {
            c.action_id for c in context.candidates if c.allowed
        }
        stats = values["action_outcome_stats"]
        identity_keys = (
            self._identity_policy.keys(context)
            if self._identity_policy is not None
            and self._identity_policy.profile_id == snapshot.scope.profile_id
            else {key: key for key in allowed}
            if self._identity_policy is None
            else {}
        )
        support = (
            sum(
                item["success"] + item["no_effect"] + item["failure"]
                for item in stats.values()
            )
            if stats
            else values["sample_count"]
        )
        confidence = (1.0 - values["uncertainty"]) * support / (support + SUPPORT_PRIOR)
        priors = {}
        applicable_priors = sorted(
            key
            for key in allowed
            if identity_keys.get(key) in values["candidate_priors"]
        )
        for action_id in applicable_priors[:MAX_HINT_ENTRIES]:
            knowledge_key = identity_keys[action_id]
            action_stats = stats.get(knowledge_key)
            count = (
                (
                    action_stats["success"]
                    + action_stats["no_effect"]
                    + action_stats["failure"]
                )
                if action_stats
                else values["sample_count"]
            )
            trust = (1.0 - values["uncertainty"]) * count / (count + SUPPORT_PRIOR)
            trust *= values["candidate_reliability"].get(knowledge_key, 1.0)
            priors[action_id] = values["candidate_priors"][knowledge_key] * trust
        transitions = [
            item for item in values["transition_priors"] if item["action_id"] in allowed
        ]
        payload = _empty_projection(context.snapshot_id)
        payload.update(
            {
                "status": "applied",
                "reason": "scope_time_verified_soft_evidence",
                "snapshot_id": snapshot.snapshot_id,
                "snapshot_version": snapshot.version,
                "snapshot_sha256": sha256(snapshot.to_bytes()).hexdigest(),
                "scope": values["scope"],
                "sample_count": snapshot.sample_count,
                "confidence": confidence,
                "priors": priors,
                "weight_hints": values["weight_hints"],
                "threshold_hints": values["threshold_hints"],
                "roi_hints": dict(
                    sorted(values["roi_hints"].items())[:MAX_HINT_ENTRIES]
                ),
                "transition_priors": transitions[:MAX_HINT_ENTRIES],
                "truncated": {
                    "candidate_priors": max(
                        0, len(applicable_priors) - MAX_HINT_ENTRIES
                    ),
                    "roi_hints": max(0, len(values["roi_hints"]) - MAX_HINT_ENTRIES),
                    "transition_priors": max(0, len(transitions) - MAX_HINT_ENTRIES),
                    "source_experience_range": max(
                        0, len(values["source_experience_range"]) - MAX_SOURCE_RANGES
                    ),
                },
                "provenance": {
                    "update_rule": values["update_rule"],
                    "update_rule_version": values["update_rule_version"],
                    "source_experience_range": values["source_experience_range"][
                        -MAX_SOURCE_RANGES:
                    ],
                },
            }
        )
        return KnowledgeProjection.from_dict(
            payload, expose_to_models=self._expose_to_models
        )

    # {
    #   責務: [_fallback: 不採用理由だけを残し、版やpriorを採用しない投影を作る]
    #   処理: [入力元の内容を含めず、空のhintを静的判断へ返す]
    #   引数: [payload: この判断に結び付く空投影, reason: 固定の失敗理由code]
    #   戻り値: [KnowledgeProjection: 候補を変更しないfallback]
    # }
    def _fallback(self, payload: dict[str, Any], reason: str) -> KnowledgeProjection:
        return KnowledgeProjection.from_dict(
            {**payload, "reason": reason}, expose_to_models=self._expose_to_models
        )


# {
#   責務: [_empty_projection: この判断だけに対応する静的fallbackの初期値を作る]
#   処理: [Knowledgeの版・prior・hintが無いことを明示し、観測と出所を混ぜない]
#   引数: [context_snapshot_id: 同時点のDecisionContextの参照]
#   戻り値: [dict: 有効な空投影]
# }
def _empty_projection(context_snapshot_id: str) -> dict[str, Any]:
    return {
        "schema_version": PROJECTION_VERSION,
        "context_snapshot_id": context_snapshot_id,
        "status": "fallback",
        "reason": "missing",
        "snapshot_id": None,
        "snapshot_version": None,
        "snapshot_sha256": None,
        "scope": None,
        "sample_count": 0,
        "confidence": 0.0,
        "priors": {},
        "weight_hints": {},
        "threshold_hints": {},
        "roi_hints": {},
        "transition_priors": [],
        "provenance": {},
        "truncated": {
            "candidate_priors": 0,
            "roi_hints": 0,
            "transition_priors": 0,
            "source_experience_range": 0,
        },
    }
