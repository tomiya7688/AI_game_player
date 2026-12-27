"""類似Experienceを、統計付きprototypeへ有界・決定論的に圧縮する（Issue #799）。

原本は削除しない。失敗・不一致・回帰参照・希少事象・保護対象は原本を保持し、
削除してよい候補はmanifestのatomicな公開に成功した後にだけ返す。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from ai_game_player.cross_process_lock import cross_process_file_lock
from ai_game_player.perceptual_hasher import PerceptualHasher
from ai_game_player.replay_reservoir import ReservoirCandidate
from ai_game_player.retention_value import (
    DEFAULT_RETENTION_VALUE_POLICY,
    EVENT_SEVERITY_WEIGHTS,
    RetentionValueError,
    RetentionValuePolicy,
    project_retention_value,
)

PROTOTYPE_SCHEMA_VERSION = 1
MANIFEST_VERSION = 1
COMPACTION_OUTCOMES = ("success", "failure", "no_effect", "unknown")
MAX_COMPACTION_ITEMS = 100_000
DHASH_METHOD = ("dhash64", "1")
STATE_KEY_METHOD = ("state-key", "1")
PUBLISH_LOCK_TIMEOUT_SECONDS = 5.0


# {
#   "責務": "圧縮の入力・policy・manifestが契約外であることを呼出元へ通知する",
#   "フィールド": "なし: RetentionValueErrorの理由文だけを持つ"
# }
class ExperienceCompactionError(RetentionValueError):
    """Experience圧縮の入力・policy・manifestが契約外であることを示す。"""


# {
#   "責務": "圧縮対象の1件。class・価値・保護・bytes・digestはcandidateを正本にし、類似判定に要る項目を足す",
#   "フィールド": [
#     "candidate: #796のReservoirCandidate",
#     "outcome: success・failure・no_effect・unknown",
#     "schema_version: Experienceのschema版（game版の区別も含めてよい）",
#     "coordinate_space: 座標とsceneの意味が互換な単位",
#     "observed_at_ms: 観測時刻ms",
#     "safety_event: #793のevent重大度の名前（既定none）",
#     "perceptual_hash: 任意のdHash（16桁の16進）",
#     "state_key: 任意の正規化済み状態キー"
#   ]
# }
@dataclass(frozen=True)
class CompactionItem:
    candidate: ReservoirCandidate
    outcome: str
    schema_version: str
    coordinate_space: str
    observed_at_ms: int
    safety_event: str = "none"
    perceptual_hash: str | None = None
    state_key: str | None = None

    # {
    #   "責務": "各項目の型と範囲を検査し、hashを小文字の形へそろえる",
    #   "処理": ["candidateの型を確認する", "outcomeとsafety_event(文字列であること)を固定表で確認する", "文字列と時刻を検査する", "hashが16桁の16進か確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.candidate, ReservoirCandidate):
            raise ExperienceCompactionError(
                "candidate は ReservoirCandidate である必要があります"
            )
        if self.outcome not in COMPACTION_OUTCOMES:
            raise ExperienceCompactionError(
                f"outcome は {list(COMPACTION_OUTCOMES)} のいずれかである必要があります"
            )
        # list等はdictの検索でTypeErrorになるため、型を先に確認する。
        if (
            not isinstance(self.safety_event, str)
            or self.safety_event not in EVENT_SEVERITY_WEIGHTS
        ):
            raise ExperienceCompactionError("safety_event が固定表にありません")
        for name in ("schema_version", "coordinate_space"):
            _require_text(name, getattr(self, name))
        if self.state_key is not None:
            _require_text("state_key", self.state_key)
        if (
            isinstance(self.observed_at_ms, bool)
            or not isinstance(self.observed_at_ms, int)
            or self.observed_at_ms < 0
        ):
            raise ExperienceCompactionError(
                "observed_at_ms は0以上の整数である必要があります"
            )
        if self.perceptual_hash is not None:
            value = self.perceptual_hash
            if (
                not isinstance(value, str)
                or len(value) != 16
                or any(c not in "0123456789abcdefABCDEF" for c in value)
            ):
                raise ExperienceCompactionError(
                    "perceptual_hash は16桁の16進である必要があります"
                )
            object.__setattr__(self, "perceptual_hash", value.lower())


# {
#   "責務": "圧縮の閾値と処理量の上限を版つきで固定する",
#   "フィールド": [
#     "version: 圧縮policyの版",
#     "seed: 処理順を決定的にする文字列",
#     "merge_distance: まとめてよい最大距離（0〜1）",
#     "ambiguous_distance: これ以下でmerge_distanceを超える場合は確信不足として原本を保持する",
#     "min_members: prototypeにする最小件数（2以上）",
#     "max_items: 1回に受け付ける最大件数",
#     "max_leaders: bucketごとのクラスタ数の上限",
#     "max_cluster_size: クラスタの最大member数",
#     "max_comparisons: 距離比較の総回数の上限",
#     "max_outlier_refs: prototypeが持つ外れ値参照の上限",
#     "disagreement_threshold・failure_value_threshold・rarity_threshold: これ以上の既知の値は原本を保持する"
#   ]
# }
@dataclass(frozen=True)
class CompactionPolicy:
    version: str = "experience-compaction-v1"
    seed: str = "experience-compaction"
    merge_distance: float = 0.06
    ambiguous_distance: float = 0.16
    min_members: int = 3
    max_items: int = 10_000
    max_leaders: int = 64
    max_cluster_size: int = 64
    max_comparisons: int = 500_000
    max_outlier_refs: int = 16
    disagreement_threshold: float = 0.25
    # 成功でも再現性が満点なら failure_value は約0.3になるため、それより上に置く。
    failure_value_threshold: float = 0.35
    rarity_threshold: float = 0.5

    # {
    #   "責務": "閾値と上限の範囲と大小関係を検査する",
    #   "処理": ["文字列を検査する", "割合を0〜1の有限値として検査する", "上限が正の整数か検査する", "距離の大小とmin_membersを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_text("version", self.version)
        _require_text("seed", self.seed)
        for name in (
            "merge_distance",
            "ambiguous_distance",
            "disagreement_threshold",
            "failure_value_threshold",
            "rarity_threshold",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0.0 <= value <= 1.0
            ):
                raise ExperienceCompactionError(f"{name} は0〜1の数値が必要です")
        for name in (
            "min_members",
            "max_items",
            "max_leaders",
            "max_cluster_size",
            "max_comparisons",
            "max_outlier_refs",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ExperienceCompactionError(f"{name} は1以上の整数が必要です")
        if self.max_items > MAX_COMPACTION_ITEMS:
            raise ExperienceCompactionError("max_items が大きすぎます")
        if self.ambiguous_distance < self.merge_distance:
            raise ExperienceCompactionError(
                "ambiguous_distance は merge_distance 以上が必要です"
            )
        if not 2 <= self.min_members <= self.max_cluster_size:
            raise ExperienceCompactionError(
                "min_members は2以上 max_cluster_size 以下が必要です"
            )


# {
#   "責務": "まとめたExperience群の代表と分布を表す。元の経験と同一とは扱わない",
#   "フィールド": [
#     "prototype_id: policy版・scope・member一覧から作る識別子",
#     "game_id・scene_id・schema_version・coordinate_space・privacy_class・artifact_type・state_key: scope",
#     "representative_ref: medoidのstable_id",
#     "member_count: 代表を含むmember数",
#     "member_digest_summary: ソートしたmember digestのsha256",
#     "feature_method・feature_version: 距離の方式と版",
#     "distance_summary: 代表から他memberへの距離のmaxとmean",
#     "outcome_histogram: memberのoutcomeの件数",
#     "failure_count・disagreement_count: 代表の近くに残した原本のうち失敗・不一致の件数（参照の上限では打ち切らない）",
#     "value_summary: memberの価値scoreの平均と既知・未知の件数",
#     "first_seen_ms・last_seen_ms: memberの観測時刻の範囲",
#     "retained_outlier_refs: 代表の近くに原本を残した経験の参照（失敗・不一致を優先、上限つき）",
#     "source_policy_version: 値policyと圧縮policyの版"
#   ]
# }
@dataclass(frozen=True)
class ExperiencePrototype:
    prototype_id: str
    game_id: str
    scene_id: str
    schema_version: str
    coordinate_space: str
    privacy_class: str
    artifact_type: str
    state_key: str | None
    representative_ref: str
    member_count: int
    member_digest_summary: str
    feature_method: str
    feature_version: str
    distance_summary: Mapping[str, float]
    outcome_histogram: Mapping[str, int]
    failure_count: int
    disagreement_count: int
    value_summary: Mapping[str, Any]
    first_seen_ms: int
    last_seen_ms: int
    retained_outlier_refs: tuple[str, ...]
    source_policy_version: str

    # {
    #   "責務": "prototypeをschema（config/experience_prototype_v1.schema.json）に合う辞書へ変換する",
    #   "処理": ["全項目を辞書にし、版を付け、参照を配列にする"],
    #   "引数": {},
    #   "戻り値": {"辞書": "JSONへ出せるprototypeの表現"}
    # }
    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["retained_outlier_refs"] = list(self.retained_outlier_refs)
        return {"prototype_schema_version": PROTOTYPE_SCHEMA_VERSION, **data}


# {
#   "責務": "1回の圧縮の結果・根拠・版を持ち、rollbackと検査の単位になる",
#   "フィールド": [
#     "manifest_id: 内容のsha256",
#     "previous_manifest_id: 直前に公開したmanifestの識別子（無ければNone）",
#     "source_policy_version: 値policyと圧縮policyの版",
#     "prototypes: prototypeの列（prototype_id順）",
#     "members: stable_idからprototype_idへの対応",
#     "retained: 原本を保持するstable_idから理由への対応",
#     "excluded: 削除の強制で除外したstable_idから理由への対応",
#     "removable_ids: 公開成功後に削除してよい候補（代表・外れ値・保護対象を含まない）",
#     "comparisons: 距離比較の回数",
#     "report: 圧縮前後の件数・bytes・分布・保持率・価値"
#   ]
# }
@dataclass(frozen=True)
class CompactionManifest:
    manifest_id: str
    previous_manifest_id: str | None
    source_policy_version: str
    prototypes: tuple[ExperiencePrototype, ...]
    members: Mapping[str, str]
    retained: Mapping[str, str]
    excluded: Mapping[str, str]
    removable_ids: tuple[str, ...]
    comparisons: int
    report: Mapping[str, Any]

    # {
    #   "責務": "manifestをJSONへ出せる辞書へ変換する",
    #   "処理": ["版と全項目を並べる", "prototypeを辞書にする"],
    #   "引数": {},
    #   "戻り値": {"辞書": "manifestの表現"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_version": MANIFEST_VERSION,
            "manifest_id": self.manifest_id,
            "previous_manifest_id": self.previous_manifest_id,
            "source_policy_version": self.source_policy_version,
            "prototypes": [p.to_dict() for p in self.prototypes],
            "members": dict(self.members),
            "retained": dict(self.retained),
            "excluded": dict(self.excluded),
            "removable_ids": list(self.removable_ids),
            "comparisons": self.comparisons,
            "report": dict(self.report),
        }


# {
#   "責務": "空でない文字列を検査する",
#   "処理": ["文字列で空白のみでないことを確認する"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": []
# }
def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ExperienceCompactionError(f"{name} は空でない文字列が必要です")


# {
#   "責務": "辞書を安定したJSONにしてsha256を返す",
#   "処理": ["キー順を固定して直列化する", "sha256を計算する"],
#   "引数": {"value": "JSONへ出せる値"},
#   "戻り値": "16進のsha256"
# }
def _digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


# {
#   "責務": "原本を保持すべき理由を返す。まとめてよい場合はNone",
#   "処理": ["保護を最優先に見る", "class・outcome・安全事象を見る", "回帰参照と不一致・失敗・希少の既知の値を見る", "類似の根拠の有無を見る"],
#   "引数": {"item": "対象", "forced_action": "#793の投影が返す強制action", "policy": "圧縮policy"},
#   "戻り値": "理由の文字列、またはNone"
# }
def _retain_reason(
    item: CompactionItem, forced_action: str | None, policy: CompactionPolicy
) -> str | None:
    vector = item.candidate.vector
    if forced_action == "keep":
        return "protected"
    if item.candidate.class_name != "ordinary_success":
        return "non_ordinary_class"
    if item.outcome != "success":
        return "outcome_not_success"
    if item.safety_event != "none":
        return "safety_event"
    # unknown(None)は0とみなさず、既知の値だけで判定する。
    if vector.regression_value is not None and vector.regression_value > 0:
        return "regression_referenced"
    if (
        vector.disagreement is not None
        and vector.disagreement >= policy.disagreement_threshold
    ):
        return "high_disagreement"
    if (
        vector.failure_value is not None
        and vector.failure_value >= policy.failure_value_threshold
    ):
        return "high_failure_value"
    if vector.rarity is not None and vector.rarity >= policy.rarity_threshold:
        return "rare"
    if item.perceptual_hash is None and item.state_key is None:
        return "no_similarity_evidence"
    return None


# {
#   "責務": "まとめてよい範囲を表すbucketのキーを作る（scopeを跨いで比較しないため）",
#   "処理": ["game・scene・版・座標系・privacy・成果物種別・距離方式・状態キーを並べる"],
#   "引数": {"item": "対象"},
#   "戻り値": "比較可能な文字列のタプル"
# }
def _bucket_key(item: CompactionItem) -> tuple[str, ...]:
    candidate = item.candidate
    method = DHASH_METHOD if item.perceptual_hash is not None else STATE_KEY_METHOD
    return (
        candidate.game_id,
        candidate.scene_id,
        item.schema_version,
        item.coordinate_space,
        candidate.cost.privacy_class,
        candidate.cost.artifact_type,
        *method,
        # 状態キー無し(空文字)は、キーを持つものと混ざらない。
        item.state_key or "",
    )


# {
#   "責務": "同じbucket内の2件の距離を0〜1で返し、比較回数を数える",
#   "フィールド": [
#     "used: 比較した回数",
#     "limit: 比較回数の上限"
#   ]
# }
class _Meter:
    # {
    #   "責務": "比較回数の上限つきの計数器を作る",
    #   "処理": ["回数を0にする"],
    #   "引数": {"limit": "上限"},
    #   "戻り値": []
    # }
    def __init__(self, limit: int) -> None:
        self.used = 0
        self.limit = limit
        self._hasher = PerceptualHasher()

    # {
    #   "責務": "指定回数の比較が上限内かを返す",
    #   "処理": ["残り回数と比べる"],
    #   "引数": {"count": "必要な回数"},
    #   "戻り値": "収まるならTrue"
    # }
    def allows(self, count: int) -> bool:
        return self.used + count <= self.limit

    # {
    #   "責務": "2件の距離を返す",
    #   "処理": ["回数を数える", "hashがあれば1-similarity、状態キーだけなら0にする"],
    #   "引数": {"first": "1件目", "second": "同じbucketの2件目"},
    #   "戻り値": "0〜1の距離"
    # }
    def distance(self, first: CompactionItem, second: CompactionItem) -> float:
        self.used += 1
        if first.perceptual_hash is None or second.perceptual_hash is None:
            return 0.0
        return 1.0 - self._hasher.similarity(
            first.perceptual_hash, second.perceptual_hash
        )


# {
#   "責務": "1つのbucketをleader法でクラスタに分け、まとめられない候補の理由を記録する",
#   "処理": ["seed付きhashの順に並べる", "各候補を上限内のleaderと比べ、閾値内の最も近いクラスタへ入れる", "曖昧帯・上限超過は原本保持にする"],
#   "引数": {"items": "同じbucketの候補", "policy": "圧縮policy", "meter": "比較の計数器", "retained": "保持理由を書き込む辞書"},
#   "戻り値": "クラスタ（先頭がleader）の列"
# }
def _cluster(
    items: Sequence[CompactionItem],
    policy: CompactionPolicy,
    meter: _Meter,
    retained: dict[str, str],
) -> list[list[CompactionItem]]:
    ordered = sorted(
        items,
        key=lambda item: (
            hashlib.sha256(
                f"{policy.seed}\x00{item.candidate.stable_id}".encode("utf-8")
            ).hexdigest(),
            item.candidate.stable_id,
        ),
    )
    clusters: list[list[CompactionItem]] = []
    for item in ordered:
        stable_id = item.candidate.stable_id
        if not meter.allows(len(clusters)):
            retained[stable_id] = "budget_exhausted"
            continue
        best: tuple[float, int] | None = None
        nearest = math.inf
        for index, cluster in enumerate(clusters):
            distance = meter.distance(cluster[0], item)
            nearest = min(nearest, distance)
            if distance <= policy.merge_distance and len(cluster) < (
                policy.max_cluster_size
            ):
                if best is None or distance < best[0]:
                    best = (distance, index)
        if best is not None:
            clusters[best[1]].append(item)
        elif policy.merge_distance < nearest <= policy.ambiguous_distance:
            retained[stable_id] = "ambiguous_distance"
        elif len(clusters) < policy.max_leaders:
            clusters.append([item])
        else:
            retained[stable_id] = "leader_limit"
    return clusters


# {
#   "責務": "クラスタの代表(medoid)を選び、全組が閾値内にならないmemberを原本保持へ移す",
#   "処理": ["全組の距離を予算内で求める", "距離合計が最小でstable_idが小さいものを代表にする", "代表に近い順に、採用済みの全員と閾値内のmemberだけを残す", "残せないmemberは保持へ移す", "件数が下限未満なら全員保持にする"],
#   "引数": {"cluster": "クラスタ", "policy": "圧縮policy", "meter": "比較の計数器", "retained": "保持理由を書き込む辞書"},
#   "戻り値": "代表・member(代表を含むstable_id順)・代表からの距離の組、または作れない時はNone"
# }
def _finalize(
    cluster: Sequence[CompactionItem],
    policy: CompactionPolicy,
    meter: _Meter,
    retained: dict[str, str],
) -> tuple[CompactionItem, list[CompactionItem], dict[str, float]] | None:
    members = sorted(cluster, key=lambda item: item.candidate.stable_id)
    pairs = len(members) * (len(members) - 1) // 2
    reason = None
    if len(members) < policy.min_members:
        reason = "below_min_members"
    elif not meter.allows(pairs):
        reason = "budget_exhausted"
    if reason is None:
        table = [[0.0] * len(members) for _ in members]
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                table[i][j] = table[j][i] = meter.distance(members[i], members[j])
        center = min(range(len(members)), key=lambda i: (sum(table[i]), i))
        # leaderやmedoidとの距離だけではmember同士が閾値の2倍まで離れるため、全組を確認する。
        chosen = [center]
        for index in sorted(range(len(members)), key=lambda i: (table[center][i], i)):
            if index == center:
                continue
            if table[center][index] > policy.merge_distance:
                retained[members[index].candidate.stable_id] = (
                    "beyond_representative_radius"
                )
            elif any(table[other][index] > policy.merge_distance for other in chosen):
                retained[members[index].candidate.stable_id] = "beyond_cluster_diameter"
            else:
                chosen.append(index)
        kept = [members[index] for index in sorted(chosen)]
        distances = {
            members[index].candidate.stable_id: table[center][index] for index in chosen
        }
        if len(kept) >= policy.min_members:
            return members[center], kept, distances
        members, reason = kept, "below_min_members"
    for item in members:
        retained[item.candidate.stable_id] = reason
    return None


# {
#   "責務": "原本が失敗の経験かを返す",
#   "処理": ["outcomeとclassを確認する"],
#   "引数": {"item": "対象"},
#   "戻り値": "失敗ならTrue"
# }
def _is_failure(item: CompactionItem) -> bool:
    return item.outcome == "failure" or item.candidate.class_name == "failure_recovery"


# {
#   "責務": "原本が判定の割れた経験かを返す",
#   "処理": ["classと不一致量の閾値を確認する"],
#   "引数": {"item": "対象", "policy": "圧縮policy"},
#   "戻り値": "不一致ならTrue"
# }
def _is_disagreement(item: CompactionItem, policy: CompactionPolicy) -> bool:
    return item.candidate.class_name == "disagreement" or (
        (item.candidate.vector.disagreement or 0.0) >= policy.disagreement_threshold
    )


# {
#   "責務": "代表の近くに原本を残した経験を、比較予算内で集める",
#   "処理": ["同じgame・scene・版・座標系の保持候補を順に調べる", "両方にhashがあり距離が閾値内なら参照する"],
#   "引数": {"representative": "代表", "originals": "同じscopeの保持候補(stable_id順)", "policy": "圧縮policy", "meter": "比較の計数器"},
#   "戻り値": "近い保持候補の列"
# }
def _nearby_originals(
    representative: CompactionItem,
    originals: Sequence[CompactionItem],
    policy: CompactionPolicy,
    meter: _Meter,
) -> list[CompactionItem]:
    nearby: list[CompactionItem] = []
    if representative.perceptual_hash is None:
        return nearby
    for item in originals:
        if not meter.allows(1):
            break
        if item.perceptual_hash is None:
            continue
        if meter.distance(representative, item) <= policy.merge_distance:
            nearby.append(item)
    return nearby


# {
#   "責務": "原本を残すべきかの比較に使うscopeを返す",
#   "処理": ["game・scene・版・座標系を並べる"],
#   "引数": {"item": "対象"},
#   "戻り値": "scopeのタプル"
# }
def _outlier_scope(item: CompactionItem) -> tuple[str, str, str, str]:
    return (
        item.candidate.game_id,
        item.candidate.scene_id,
        item.schema_version,
        item.coordinate_space,
    )


# {
#   "責務": "価値scoreの平均と既知・未知の件数を返す（unknownは平均に入れない）",
#   "処理": ["各候補を値policyで投影する", "既知のscoreだけを平均する"],
#   "引数": {"items": "対象の列", "value_policy": "値policy"},
#   "戻り値": {"mean_score": "平均またはNone", "known": "既知件数", "unknown": "未知件数"}
# }
def _value_summary(
    items: Sequence[CompactionItem], value_policy: RetentionValuePolicy
) -> dict[str, Any]:
    scores = [
        score
        for item in items
        if (score := project_retention_value(item.candidate.vector, value_policy).score)
        is not None
    ]
    return {
        "mean_score": math.fsum(scores) / len(scores) if scores else None,
        "known": len(scores),
        "unknown": len(items) - len(scores),
    }


# {
#   "責務": "件数・bytes・class/game/scene分布を数える",
#   "処理": ["候補ごとに足し、名前順にそろえる"],
#   "引数": {"items": "対象の列"},
#   "戻り値": {"items": "件数", "bytes": "合計bytes", "class・game・scene": "名前から件数への辞書"}
# }
def _composition(items: Sequence[CompactionItem]) -> dict[str, Any]:
    return {
        "items": len(items),
        "bytes": sum(i.candidate.cost.storage_cost_bytes for i in items),
        "class": dict(sorted(Counter(i.candidate.class_name for i in items).items())),
        "game": dict(sorted(Counter(i.candidate.game_id for i in items).items())),
        "scene": dict(sorted(Counter(i.candidate.scene_id for i in items).items())),
    }


# {
#   "責務": "圧縮前後の量・分布・重要な経験の保持数・価値を比較する。削除は想定値で実行はしない",
#   "処理": ["削除候補を除いた後の集合を作る", "失敗・不一致・回帰・希少の総数と保持数を数える", "価値の要約を前後で出す"],
#   "引数": {"items": "除外を除く全候補", "removable": "削除候補のID集合", "max_distance": "削除候補から代表までの最大距離", "policy": "圧縮policy", "value_policy": "値policy"},
#   "戻り値": {"report": "比較の辞書"}
# }
def _report(
    items: Sequence[CompactionItem],
    removable: set[str],
    max_distance: float,
    policy: CompactionPolicy,
    value_policy: RetentionValuePolicy,
) -> dict[str, Any]:
    after = [i for i in items if i.candidate.stable_id not in removable]
    tests = {
        "failure": lambda i: (
            i.outcome == "failure"
            or i.candidate.class_name == "failure_recovery"
            or i.safety_event != "none"
        ),
        "disagreement": lambda i: (
            i.candidate.class_name == "disagreement"
            or (i.candidate.vector.disagreement or 0.0) >= policy.disagreement_threshold
        ),
        "regression": lambda i: (
            i.candidate.class_name == "regression"
            or (i.candidate.vector.regression_value or 0.0) > 0
        ),
        "rare": lambda i: (
            i.candidate.class_name == "rare_event"
            or (i.candidate.vector.rarity or 0.0) >= policy.rarity_threshold
        ),
    }
    return {
        "before": _composition(items),
        "after": _composition(after),
        "retention": {
            name: {
                "total": sum(1 for i in items if test(i)),
                "retained": sum(1 for i in after if test(i)),
            }
            for name, test in tests.items()
        },
        "coverage": {
            "removable_items": len(removable),
            "max_distance_to_representative": max_distance,
        },
        "value_before": _value_summary(items, value_policy),
        "value_after": _value_summary(after, value_policy),
    }


# {
#   "責務": "候補を有界・決定論的にprototypeへまとめ、manifestを作る。原本は変更も削除もしない",
#   "処理": ["件数の上限とstable_idの重複を検査する", "削除の強制がある内容を除外する", "保持すべき原本を分ける", "scopeのbucketごとにクラスタ化しmedoidを決める", "prototype・対応表・比較レポートを作り内容からmanifest_idを決める"],
#   "引数": {
#     "items": "圧縮対象",
#     "policy": "圧縮policy",
#     "value_policy": "#793の値policy",
#     "previous_manifest_id": "直前に公開したmanifestの識別子（無ければNone）"
#   },
#   "戻り値": {"manifest": "CompactionManifest"}
# }
def compact_experiences(
    items: Iterable[CompactionItem],
    policy: CompactionPolicy | None = None,
    value_policy: RetentionValuePolicy = DEFAULT_RETENTION_VALUE_POLICY,
    *,
    previous_manifest_id: str | None = None,
) -> CompactionManifest:
    policy = policy or CompactionPolicy()
    by_id: dict[str, CompactionItem] = {}
    for item in items:
        if not isinstance(item, CompactionItem):
            raise ExperienceCompactionError("候補は CompactionItem が必要です")
        stable_id = item.candidate.stable_id
        if stable_id in by_id:
            raise ExperienceCompactionError(f"stable_id が重複しています: {stable_id}")
        if len(by_id) >= policy.max_items:
            raise ExperienceCompactionError("入力件数が max_items を超えています")
        by_id[stable_id] = item
    ordered = [by_id[key] for key in sorted(by_id)]
    actions = {
        item.candidate.stable_id: project_retention_value(
            item.candidate.vector,
            value_policy,
            protection=item.candidate.protection,
            cost=item.candidate.cost,
        ).forced_action
        for item in ordered
    }
    deleted_digests = {
        i.candidate.digest
        for i in ordered
        if actions[i.candidate.stable_id] == "delete"
    }
    conflicts = sorted(
        deleted_digests
        & {
            i.candidate.digest
            for i in ordered
            if actions[i.candidate.stable_id] == "keep"
        }
    )
    if conflicts:
        raise ExperienceCompactionError(
            f"同じdigestに保持と削除の強制が同時にあります: {conflicts}"
        )

    excluded: dict[str, str] = {}
    retained: dict[str, str] = {}
    buckets: dict[tuple[str, ...], list[CompactionItem]] = {}
    for item in ordered:
        stable_id = item.candidate.stable_id
        if item.candidate.digest in deleted_digests:
            excluded[stable_id] = (
                "forced_delete"
                if actions[stable_id] == "delete"
                else "digest_group_delete"
            )
            continue
        reason = _retain_reason(item, actions[stable_id], policy)
        if reason is None:
            buckets.setdefault(_bucket_key(item), []).append(item)
        else:
            retained[stable_id] = reason

    meter = _Meter(policy.max_comparisons)
    finalized = []
    for key in sorted(buckets):
        for cluster in _cluster(buckets[key], policy, meter, retained):
            result = _finalize(cluster, policy, meter, retained)
            if result is not None:
                finalized.append((key, *result))

    originals: dict[tuple[str, str, str, str], list[CompactionItem]] = {}
    for stable_id in sorted(retained):
        item = by_id[stable_id]
        originals.setdefault(_outlier_scope(item), []).append(item)

    source_version = f"{value_policy.version}+{policy.version}"
    prototypes: list[ExperiencePrototype] = []
    members: dict[str, str] = {}
    removable: list[str] = []
    max_distance = 0.0
    for key, representative, kept, distances in finalized:
        ids = [i.candidate.stable_id for i in kept]
        rep_id = representative.candidate.stable_id
        prototype_id = _digest([source_version, list(key), rep_id, ids])
        others = [distances[i] for i in ids if i != rep_id]
        nearby = _nearby_originals(
            representative,
            originals.get(_outlier_scope(representative), []),
            policy,
            meter,
        )
        # 件数は全件から数え、参照の枠は失敗・不一致を先に使う。
        refs = sorted(
            nearby,
            key=lambda i: not (_is_failure(i) or _is_disagreement(i, policy)),
        )[: policy.max_outlier_refs]
        prototypes.append(
            ExperiencePrototype(
                prototype_id=prototype_id,
                game_id=representative.candidate.game_id,
                scene_id=representative.candidate.scene_id,
                schema_version=representative.schema_version,
                coordinate_space=representative.coordinate_space,
                privacy_class=representative.candidate.cost.privacy_class,
                artifact_type=representative.candidate.cost.artifact_type,
                state_key=representative.state_key,
                representative_ref=rep_id,
                member_count=len(kept),
                member_digest_summary=_digest(sorted(i.candidate.digest for i in kept)),
                feature_method=key[-3],
                feature_version=key[-2],
                distance_summary={
                    "max": max(others, default=0.0),
                    "mean": math.fsum(others) / len(others) if others else 0.0,
                },
                outcome_histogram=dict(
                    sorted(Counter(i.outcome for i in kept).items())
                ),
                failure_count=sum(_is_failure(i) for i in nearby),
                disagreement_count=sum(_is_disagreement(i, policy) for i in nearby),
                value_summary=_value_summary(kept, value_policy),
                first_seen_ms=min(i.observed_at_ms for i in kept),
                last_seen_ms=max(i.observed_at_ms for i in kept),
                retained_outlier_refs=tuple(i.candidate.stable_id for i in refs),
                source_policy_version=source_version,
            )
        )
        for stable_id in ids:
            members[stable_id] = prototype_id
            if stable_id != rep_id:
                removable.append(stable_id)
                max_distance = max(max_distance, distances[stable_id])

    prototypes.sort(key=lambda p: p.prototype_id)
    eligible = [i for i in ordered if i.candidate.stable_id not in excluded]
    report = _report(eligible, set(removable), max_distance, policy, value_policy)
    manifest = CompactionManifest(
        manifest_id="",
        previous_manifest_id=previous_manifest_id,
        source_policy_version=source_version,
        prototypes=tuple(prototypes),
        members=dict(sorted(members.items())),
        retained=dict(sorted(retained.items())),
        excluded=dict(sorted(excluded.items())),
        removable_ids=tuple(sorted(removable)),
        comparisons=meter.used,
        report=report,
    )
    body = manifest.to_dict()
    del body["manifest_id"]
    return replace(manifest, manifest_id=_digest(body))


# {
#   "責務": "manifestが原本を失わない形になっているかを検査する",
#   "処理": ["member・retained・excludedが重ならないことを確認する", "removableがmemberだけで代表と外れ値を含まないことを確認する", "prototypeの件数と対応表が一致することを確認する", "距離のmean<=maxと観測時刻の順序を確認する", "内容とmanifest_idが一致することを確認する"],
#   "引数": {"manifest": "検査するmanifest"},
#   "戻り値": []
# }
def validate_manifest(manifest: CompactionManifest) -> None:
    members, retained = set(manifest.members), set(manifest.retained)
    excluded, removable = set(manifest.excluded), set(manifest.removable_ids)
    if members & retained or members & excluded or retained & excluded:
        raise ExperienceCompactionError("1件が複数の区分に入っています")
    representatives = {p.representative_ref for p in manifest.prototypes}
    outliers = {ref for p in manifest.prototypes for ref in p.retained_outlier_refs}
    if not representatives <= members or not outliers <= retained:
        raise ExperienceCompactionError("代表または外れ値の参照が不正です")
    if removable != members - representatives:
        raise ExperienceCompactionError(
            "removable_ids が代表以外のmemberと一致しません"
        )
    counts = Counter(manifest.members.values())
    if counts != Counter({p.prototype_id: p.member_count for p in manifest.prototypes}):
        raise ExperienceCompactionError("prototypeの件数が対応表と一致しません")
    # 項目間の大小はJSON Schemaで表せないため、ここで確認する。
    for prototype in manifest.prototypes:
        summary = prototype.distance_summary
        if not 0.0 <= summary["mean"] <= summary["max"] <= 1.0:
            raise ExperienceCompactionError("distance_summaryの大小関係が不正です")
        if prototype.first_seen_ms > prototype.last_seen_ms:
            raise ExperienceCompactionError("観測時刻の範囲が不正です")
    body = manifest.to_dict()
    del body["manifest_id"]
    if _digest(body) != manifest.manifest_id:
        raise ExperienceCompactionError("manifest_id が内容と一致しません")


# {
#   "責務": "JSONを一時ファイルに書き切ってから置き換える",
#   "処理": ["同じフォルダに一時ファイルを作り書込みとfsyncをする", "os.replaceで置き換える", "失敗時は一時ファイルを消す"],
#   "引数": {"path": "書込み先", "value": "JSONへ出せる値"},
#   "戻り値": []
# }
def _atomic_write(path: Path, value: object) -> None:
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


# {
#   "責務": "公開先のJSONを読み、指定キーの値を返す",
#   "処理": ["読んで解析する", "失敗は専用の例外にする"],
#   "引数": {"path": "読むファイル", "key": "必要なキー"},
#   "戻り値": "キーの値",
#   "エラー": "読込み・解析の失敗とキー欠落でExperienceCompactionError"
# }
def _read_field(path: Path, key: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))[key]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ExperienceCompactionError(
            f"公開先のJSONが壊れているか読めません: {path.name}"
        ) from error


# {
#   "責務": "現在公開中のmanifestのIDを返す",
#   "処理": ["current.jsonが無ければNone", "あれば読んでIDを返す"],
#   "引数": {"directory": "公開先"},
#   "戻り値": "manifest_idまたはNone",
#   "エラー": "current.jsonが壊れていればExperienceCompactionError"
# }
def current_manifest_id(directory: Path) -> str | None:
    pointer = Path(directory) / "current.json"
    if not pointer.exists():
        return None
    return _read_field(pointer, "manifest_id")


# {
#   "責務": "manifestとindexをatomicに公開し、成功した後にだけ削除してよい候補を返す",
#   "処理": ["manifestを検査する", "公開先のロックを取る", "直前のIDが公開中のIDと一致することを確認する", "manifest本体を書いてから現在の指し先を置き換える"],
#   "引数": {"manifest": "公開するmanifest", "directory": "公開先"},
#   "戻り値": "removable_ids",
#   "エラー": "検査と直前IDの不一致でExperienceCompactionError、ロック取得の期限超過でTimeoutError、書込み失敗でOSError",
#   "補足": "指し先の置換に失敗すると未参照のmanifestが残るが、内容から名前が決まるため再試行は同じ内容の上書きになる"
# }
def publish_compaction(
    manifest: CompactionManifest, directory: Path
) -> tuple[str, ...]:
    validate_manifest(manifest)
    root = Path(directory)
    (root / "manifests").mkdir(parents=True, exist_ok=True)
    # 直前IDの確認から指し先の置換までを、他の書込み元と排他にする。
    with cross_process_file_lock(
        root / ".publish.lock", timeout_seconds=PUBLISH_LOCK_TIMEOUT_SECONDS
    ):
        if current_manifest_id(root) != manifest.previous_manifest_id:
            raise ExperienceCompactionError(
                "previous_manifest_id が公開中のmanifestと一致しません"
            )
        _atomic_write(
            root / "manifests" / f"{manifest.manifest_id}.json", manifest.to_dict()
        )
        _atomic_write(root / "current.json", {"manifest_id": manifest.manifest_id})
    return manifest.removable_ids


# {
#   "責務": "公開中のmanifestを直前の版へ戻す（原本の復元は行わない）",
#   "処理": ["公開先のロックを取る", "公開中のmanifestを読む", "直前の版があればその指し先へ置き換え、無ければ指し先を消す"],
#   "引数": {"directory": "公開先"},
#   "戻り値": "戻した後のmanifest_idまたはNone",
#   "エラー": "戻す版が無いか壊れていればExperienceCompactionError、ロック取得の期限超過でTimeoutError"
# }
def rollback_compaction(directory: Path) -> str | None:
    root = Path(directory)
    with cross_process_file_lock(
        root / ".publish.lock", timeout_seconds=PUBLISH_LOCK_TIMEOUT_SECONDS
    ):
        current = current_manifest_id(root)
        if current is None:
            raise ExperienceCompactionError("戻すmanifestがありません")
        previous = _read_field(
            root / "manifests" / f"{current}.json", "previous_manifest_id"
        )
        if previous is None:
            (root / "current.json").unlink()
        else:
            if not (root / "manifests" / f"{previous}.json").is_file():
                raise ExperienceCompactionError("直前のmanifestがありません")
            _atomic_write(root / "current.json", {"manifest_id": previous})
    return previous
