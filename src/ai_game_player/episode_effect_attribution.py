"""送信済みの行動列と観測された効果から、効果ごとの候補行動を関連付ける純粋な関数を置く。

直前の行動へ自動で帰属させない。操作前の期待（述語ID）が効果と一致する行動だけを候補にし、
一致が無ければ UNKNOWN を返す。I/O・時計・実行経路への接続はしない。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Sequence

from ai_game_player.execution_receipt import ExecutionReceipt

PROVENANCE = "episode_effect_attribution/v1"


# {
#   "責務": {"_require_int": "整数の引数を検査し、bool・範囲外を拒否する"},
#   "処理": "bool を除外し、int かつ minimum 以上であることを確かめる",
#   "引数": {"name": "エラー表示に使う引数名", "value": "検査する値", "minimum": "許す最小値"},
#   "戻り値": [],
#   "副作用": "なし",
#   "エラー": "条件を満たさない場合 ValueError"
# }
def _require_int(name: str, value: object, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an int >= {minimum}")


# {
#   "責務": {"_require_text": "空でない文字列の引数を検査する"},
#   "処理": "str であり、前後の空白を除いて空でないことを確かめる",
#   "引数": {"name": "エラー表示に使う引数名", "value": "検査する値"},
#   "戻り値": [],
#   "副作用": "なし",
#   "エラー": "条件を満たさない場合 ValueError"
# }
def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


# {
#   "責務": {"_text_tuple": "述語IDの列を、空でない文字列のタプルへ正規化する"},
#   "処理": "各要素を空でない文字列として検査し、重複を除いて並べ替えたタプルを返す",
#   "引数": {"name": "エラー表示に使う引数名", "items": "述語IDの列"},
#   "戻り値": "正規化した述語IDのタプル",
#   "副作用": "なし",
#   "エラー": "列でない、または要素が空文字列の場合 ValueError"
# }
def _text_tuple(name: str, items: Iterable[object]) -> tuple[str, ...]:
    if isinstance(items, (str, bytes)):
        raise ValueError(f"{name} must be a collection of strings")
    values = tuple(items)
    for item in values:
        _require_text(name, item)
    return tuple(sorted(set(values)))


# {
#   "責務": {"AttributionStatus": "候補1件の帰属状態を、支持・矛盾・未解決の3値で表す"},
#   "フィールド": {"SUPPORTED_ASSOCIATION": "期待が一致し矛盾せず、唯一の候補として支持される", "CONFLICT": "期待が効果と矛盾する", "UNRESOLVED": "一致するが複数あり、または切り捨てがあり決められない"}
# }
class AttributionStatus(str, Enum):
    """候補1件の帰属状態。SUPPORTED_ASSOCIATION は期待の一致が1件だけで、他の根拠と競合しない場合に使う。"""

    SUPPORTED_ASSOCIATION = "SUPPORTED_ASSOCIATION"
    CONFLICT = "CONFLICT"
    UNRESOLVED = "UNRESOLVED"


# {
#   "責務": {"BatchStatus": "1効果の関連付け全体が候補を持つか、根拠不足でUNKNOWNかを表す"},
#   "フィールド": {"UNKNOWN": "候補が無い。失敗やno_effectとは扱わない", "CANDIDATES": "候補が1件以上ある"}
# }
class BatchStatus(str, Enum):
    """1つの効果に対する関連付けの全体状態。候補が1件も無い場合は UNKNOWN で、直前の行動へ回さない。"""

    UNKNOWN = "UNKNOWN"
    CANDIDATES = "CANDIDATES"


# {
#   "責務": {"EpisodeKey": "行動と効果を結び付けてよい範囲（対象・セッション・episode・run世代）を不変の値として保持する"},
#   "フィールド": {"target_id": "対象ID", "session_id": "セッションID", "episode_id": "episode ID", "run_generation": "Stopや再開で変わる世代番号"}
# }
@dataclass(frozen=True, slots=True)
class EpisodeKey:
    target_id: str
    session_id: str
    episode_id: str
    run_generation: int

    # {
    #   "責務": {"__post_init__": "範囲キーの各項目が有効か検査する"},
    #   "処理": "文字列項目を空でないか確かめ、世代番号を0以上の整数として検査する",
    #   "引数": [],
    #   "戻り値": [],
    #   "副作用": "なし",
    #   "エラー": "不正な項目がある場合 ValueError"
    # }
    def __post_init__(self) -> None:
        _require_text("target_id", self.target_id)
        _require_text("session_id", self.session_id)
        _require_text("episode_id", self.episode_id)
        _require_int("run_generation", self.run_generation, 0)


# {
#   "責務": {"SentAction": "実際に送信された行動1件と、操作前に固定した期待（述語ID）を不変の値として保持する"},
#   "フィールド": {"action_id": "送信1回ごとの一意なID（呼出側が渡す実行ID。重複検査に使う）", "key": "行動が属する範囲", "sent_at_ns": "送信した時刻（ナノ秒）", "expected_predicate_ids": "操作前の期待の述語ID", "skill_ref": "複合技能の参照（無ければNone）", "candidate_id": "操作候補のID（同じ候補の複数回の送信を区別しない参照。無ければNone）"}
# }
@dataclass(frozen=True, slots=True)
class SentAction:
    action_id: str
    key: EpisodeKey
    sent_at_ns: int
    expected_predicate_ids: tuple[str, ...]
    skill_ref: str | None = None
    candidate_id: str | None = None

    # {
    #   "責務": {"__post_init__": "送信行動の各項目を検査し、期待の述語IDを正規化する"},
    #   "処理": "行動ID・時刻・期待・技能参照を検査し、期待のタプルを正規化して格納する",
    #   "引数": [],
    #   "戻り値": [],
    #   "副作用": "expected_predicate_ids を正規化したタプルへ置き換える",
    #   "エラー": "不正な項目がある場合 ValueError"
    # }
    def __post_init__(self) -> None:
        _require_text("action_id", self.action_id)
        _require_int("sent_at_ns", self.sent_at_ns, 0)
        object.__setattr__(
            self,
            "expected_predicate_ids",
            _text_tuple("expected_predicate_ids", self.expected_predicate_ids),
        )
        if self.skill_ref is not None:
            _require_text("skill_ref", self.skill_ref)
        if self.candidate_id is not None:
            _require_text("candidate_id", self.candidate_id)


# {
#   "責務": {"ObservedEffect": "観測された効果1件と、それが一致・矛盾した操作前の述語IDを不変の値として保持する"},
#   "フィールド": {"effect_id": "効果ID", "key": "効果が属する範囲", "observed_at_ns": "観測した時刻（ナノ秒）", "matched_predicate_ids": "効果が成立させた期待の述語ID", "contradicted_predicate_ids": "効果が否定した期待の述語ID"}
# }
@dataclass(frozen=True, slots=True)
class ObservedEffect:
    effect_id: str
    key: EpisodeKey
    observed_at_ns: int
    matched_predicate_ids: tuple[str, ...]
    contradicted_predicate_ids: tuple[str, ...] = ()

    # {
    #   "責務": {"__post_init__": "効果の各項目を検査し、一致と矛盾の述語IDを正規化する"},
    #   "処理": "効果ID・時刻を検査し、両方の述語IDを正規化したうえで同じIDが両方に現れないか確かめる",
    #   "引数": [],
    #   "戻り値": [],
    #   "副作用": "述語IDのフィールドを正規化したタプルへ置き換える",
    #   "エラー": "不正な項目、または同じ述語が一致と矛盾の両方にある場合 ValueError"
    # }
    def __post_init__(self) -> None:
        _require_text("effect_id", self.effect_id)
        _require_int("observed_at_ns", self.observed_at_ns, 0)
        matched = _text_tuple("matched_predicate_ids", self.matched_predicate_ids)
        contradicted = _text_tuple(
            "contradicted_predicate_ids", self.contradicted_predicate_ids
        )
        if set(matched) & set(contradicted):
            raise ValueError("a predicate cannot be both matched and contradicted")
        object.__setattr__(self, "matched_predicate_ids", matched)
        object.__setattr__(self, "contradicted_predicate_ids", contradicted)


# {
#   "責務": {"Candidate": "1効果に対する候補行動1件の帰属結果を、根拠と共に不変の値として保持する"},
#   "フィールド": {"action_id": "候補の送信ID（実行ごとの一意ID）", "candidate_id": "操作候補のID（送信元の候補ID。無ければNone）", "attribution_status": "SUPPORTED_ASSOCIATION・CONFLICT・UNRESOLVEDのいずれか", "matched_expectation_refs": "効果と一致した期待の述語ID", "contradiction_refs": "効果が否定した期待の述語ID", "background_alternative_refs": "同じ範囲で一致しなかった他の行動ID（代替原因の候補）", "confidence_kind": "確信度の種類。校正前は uncalibrated", "score": "数値の確信度。本スライスでは常にNone", "provenance": "判定の出所"}
# }
@dataclass(frozen=True, slots=True)
class Candidate:
    action_id: str
    attribution_status: AttributionStatus
    matched_expectation_refs: tuple[str, ...]
    contradiction_refs: tuple[str, ...]
    background_alternative_refs: tuple[str, ...]
    confidence_kind: str = "uncalibrated"
    score: float | None = None
    provenance: str = PROVENANCE
    candidate_id: str | None = None


# {
#   "責務": {"AttributionBatch": "1効果に対する関連付けの結果全体を、候補と打ち切り量と理由と共に不変の値として保持する"},
#   "フィールド": {"effect_id": "効果ID", "status": "UNKNOWNか候補ありか", "candidates": "候補行動の一覧（複数残してよい）", "background_action_refs": "一致しなかった行動ID（外生要因や無関係な行動の候補）", "truncated_action_count": "上限で切り捨てた行動の件数", "outside_window_count": "観測窓より古く除外した行動の件数", "reasons": "判定の理由"}
# }
@dataclass(frozen=True, slots=True)
class AttributionBatch:
    effect_id: str
    status: BatchStatus
    candidates: tuple[Candidate, ...]
    background_action_refs: tuple[str, ...]
    truncated_action_count: int
    outside_window_count: int
    reasons: tuple[str, ...]


# {
#   "責務": {"record_action": "受信した実行結果から、学習に使ってよい送信済みの行動だけを履歴用に作る"},
#   "処理": "入力送信が確認でき、学習への利用が許可された実行結果だけ SentAction にする。それ以外は履歴に入れない。期待の述語IDは文字列を含め、そのまま検査に渡す（文字列を文字ごとに分解しない）",
#   "引数": {"receipt": "実行結果", "key": "行動が属する範囲", "sent_at_ns": "送信した時刻（ナノ秒）", "expected_predicate_ids": "操作前に固定した期待の述語ID（述語IDの列。単一の文字列は不可）", "skill_ref": "複合技能の参照（無ければNone）", "execution_id": "この送信1回を識別する一意なID（呼出側が発行する。候補IDでは代用しない）"},
#   "戻り値": "送信済みの行動、または送信が確認できない場合 None",
#   "副作用": "なし",
#   "エラー": "項目が不正な場合 ValueError"
# }
def record_action(
    receipt: ExecutionReceipt,
    key: EpisodeKey,
    sent_at_ns: int,
    expected_predicate_ids: Iterable[str],
    skill_ref: str | None = None,
    *,
    execution_id: str,
) -> SentAction | None:
    if receipt.input_dispatch_started is not True or not receipt.eligible_for_learning:
        return None
    # 文字列を tuple() で分解すると文字ごとの述語IDになるため、元の入力をそのまま渡す。
    return SentAction(
        action_id=execution_id,
        key=key,
        sent_at_ns=sent_at_ns,
        expected_predicate_ids=expected_predicate_ids,
        skill_ref=skill_ref,
        candidate_id=receipt.action_id,
    )


# {
#   "責務": {"observe_effect": "効果1件に対して、同じ範囲・窓内・上限内の行動から期待が一致する候補だけを関連付ける"},
#   "処理": "同じ範囲で効果以前の行動を窓で絞り、上限内の最新分を残す。期待が一致し矛盾しない行動が1件なら SUPPORTED_ASSOCIATION、2件以上なら全候補を UNRESOLVED、矛盾するものは CONFLICT にする。一致が無ければ UNKNOWN で、時刻が新しいという理由では候補にしない",
#   "引数": {"effect": "観測された効果", "history": "送信済みの行動の列", "window_ns": "観測窓の長さ（ナノ秒、1以上）", "max_actions": "使う行動数の上限（1以上）"},
#   "戻り値": "効果ごとの関連付け結果",
#   "副作用": "なし",
#   "エラー": "引数が不正な場合、または行動IDが重複する場合 ValueError"
# }
def observe_effect(
    effect: ObservedEffect,
    history: Sequence[SentAction],
    *,
    window_ns: int,
    max_actions: int,
) -> AttributionBatch:
    _require_int("window_ns", window_ns, 1)
    _require_int("max_actions", max_actions, 1)
    actions = list(history)
    seen_ids: set[str] = set()
    for action in actions:
        if action.action_id in seen_ids:
            raise ValueError(f"duplicate action_id in history: {action.action_id}")
        seen_ids.add(action.action_id)

    reasons: list[str] = []
    same_episode = [action for action in actions if action.key == effect.key]
    if len(same_episode) < len(actions):
        reasons.append("other_episode_excluded")

    # 効果より後に送った行動は原因になれないため除く。
    earlier = [
        action for action in same_episode if action.sent_at_ns <= effect.observed_at_ns
    ]
    in_window = [
        action
        for action in earlier
        if effect.observed_at_ns - action.sent_at_ns <= window_ns
    ]
    outside_window = len(earlier) - len(in_window)
    if outside_window:
        reasons.append("outside_window")

    # 上限を超えた古い行動は使わないが、件数を記録する。
    ordered = sorted(
        in_window, key=lambda action: (action.sent_at_ns, action.action_id)
    )
    retained = ordered[-max_actions:]
    truncated = len(ordered) - len(retained)
    if truncated:
        reasons.append("truncated_history")

    effect_matched = set(effect.matched_predicate_ids)
    effect_contradicted = set(effect.contradicted_predicate_ids)
    supporting: dict[str, tuple[str, ...]] = {}
    conflicting: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}
    for action in retained:
        expected = set(action.expected_predicate_ids)
        matched = tuple(sorted(expected & effect_matched))
        if not matched:
            continue
        contradicted = tuple(sorted(expected & effect_contradicted))
        if contradicted:
            conflicting[action.action_id] = (matched, contradicted)
        else:
            supporting[action.action_id] = matched

    candidate_ids = set(supporting) | set(conflicting)
    background = tuple(
        action.action_id for action in retained if action.action_id not in candidate_ids
    )

    # 過去の行動が切り捨てられた場合、一致する行動がもう1件あったかもしれないため単独支持とは断定しない。
    single_supported = len(supporting) == 1 and truncated == 0
    if len(supporting) >= 2:
        reasons.append("multiple_candidates")

    candidates: list[Candidate] = []
    for action in retained:
        if action.action_id in supporting:
            status = (
                AttributionStatus.SUPPORTED_ASSOCIATION
                if single_supported
                else AttributionStatus.UNRESOLVED
            )
            candidates.append(
                Candidate(
                    action_id=action.action_id,
                    attribution_status=status,
                    matched_expectation_refs=supporting[action.action_id],
                    contradiction_refs=(),
                    background_alternative_refs=background,
                    candidate_id=action.candidate_id,
                )
            )
        elif action.action_id in conflicting:
            matched, contradicted = conflicting[action.action_id]
            candidates.append(
                Candidate(
                    action_id=action.action_id,
                    attribution_status=AttributionStatus.CONFLICT,
                    matched_expectation_refs=matched,
                    contradiction_refs=contradicted,
                    background_alternative_refs=background,
                    candidate_id=action.candidate_id,
                )
            )

    if not candidates:
        reasons.append("no_expected_match")
    status = BatchStatus.CANDIDATES if candidates else BatchStatus.UNKNOWN
    return AttributionBatch(
        effect_id=effect.effect_id,
        status=status,
        candidates=tuple(candidates),
        background_action_refs=background,
        truncated_action_count=truncated,
        outside_window_count=outside_window,
        reasons=tuple(reasons),
    )
