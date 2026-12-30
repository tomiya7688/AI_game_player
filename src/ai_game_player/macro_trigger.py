from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ai_game_player.state_class import StateClassifier


# 停滞とみなす「状態が変わらない実操作」の回数。仮値で、確定は #881。
NO_PROGRESS_ACTION_LIMIT = 8
# 棄権が連続したとみなす回数。仮値で、確定は #881。
MICRO_ABSTAIN_LIMIT = 3
# 理由に関係なく空ける最小の間隔（ミリ秒）。仮値で、確定は #881。
REFRACTORY_MS = 30_000
# 場面の変化を確定する連続観測数。親設計 #864 で決まった値。
SCENE_DEBOUNCE_OBSERVATIONS = 2


# {
#   "責務": {"TriggerReason": "マクロ判断を依頼する理由の値を定義する。定義順が事象の理由の並び順。"},
#   "フィールド": {
#     "NO_VALID_PRIOR": "有効な prior が無い", "SCENE_CHANGED": "場面が変わった", "NO_PROGRESS": "停滞している",
#     "MICRO_ABSTAIN": "ミクロ層が連続して棄権した", "GOAL_EVENT": "目標の出来事がある",
#     "UNKNOWNNESS_HIGH": "未知度が高い", "OUTCOME_SURPRISE": "期待と操作結果が大きく食い違った"
#   }
# }
class TriggerReason(Enum):
    NO_VALID_PRIOR = "no_valid_prior"
    SCENE_CHANGED = "scene_changed"
    NO_PROGRESS = "no_progress"
    MICRO_ABSTAIN = "micro_abstain"
    GOAL_EVENT = "goal_event"
    UNKNOWNNESS_HIGH = "unknownness_high"
    OUTCOME_SURPRISE = "outcome_surprise"


# {
#   "責務": {"GoalEvent": "goal_event の契機になる出来事の値を定義する。"},
#   "フィールド": {"ACHIEVED": "目標の達成", "FAILED": "目標の失敗", "SUGGESTION": "利用者からの提案"}
# }
class GoalEvent(Enum):
    ACHIEVED = "achieved"
    FAILED = "failed"
    SUGGESTION = "suggestion"


# {
#   "責務": {"TriggerEvidence": "1回の観測で呼び出し側が渡す決定的な証拠を保持する。"},
#   "フィールド": {
#     "now_ms": "単調時計の時刻（ミリ秒）", "episode_generation": "episode の世代", "terminal": "終了状態か",
#     "has_valid_prior": "有効な prior があるか", "micro_abstained": "今回ミクロ層が棄権したか",
#     "unchanged_action_count": "状態が変わらないまま続いた実操作の回数", "goal_events": "今回起きた目標の出来事",
#     "goal_ref": "現在の Goal への参照", "turn_id": "手番ID（手番ゲームのみ）",
#     "unknownness_high": "未知度が高い証拠が明示接続されたか", "outcome_surprise": "期待と結果の食い違いが明示接続されたか"
#   }
# }
@dataclass(frozen=True)
class TriggerEvidence:
    now_ms: int
    episode_generation: int
    terminal: bool = False
    has_valid_prior: bool = False
    micro_abstained: bool = False
    unchanged_action_count: int = 0
    goal_events: tuple[GoalEvent, ...] = ()
    goal_ref: str = ""
    turn_id: str | None = None
    unknownness_high: bool = False
    outcome_surprise: bool = False


# {
#   "責務": {"MacroTrigger": "成立した理由をまとめた1件の事象。呼出しはしない。"},
#   "フィールド": {
#     "trigger_id": "1から始まる連番", "reasons": "理由の一覧（定義順）", "state_class": "確定した場面の種類",
#     "episode_generation": "episode の世代", "goal_ref": "Goal への参照", "turn_id": "手番ID",
#     "now_ms": "事象を作った時刻"
#   }
# }
@dataclass(frozen=True)
class MacroTrigger:
    trigger_id: int
    reasons: tuple[TriggerReason, ...]
    state_class: str
    episode_generation: int
    goal_ref: str
    turn_id: str | None
    now_ms: int


# {
#   "責務": {"MacroTriggerMonitor": "観測の列から MacroTrigger を作る。デバウンス、理由の統合、全体の不応期を持つ。LLM は呼ばない。"},
#   "フィールド": {
#     "_classifier": "state class の算出器", "_refractory_ms": "不応期",
#     "_episode": "現在の episode の世代（未観測は None）", "_confirmed": "確定した場面", "_candidate": "確定前の場面",
#     "_candidate_count": "確定前の場面の連続観測数", "_abstain_streak": "連続棄権数", "_stalled": "停滞を通知済みか",
#     "_pending": "未発行の理由", "_last_now_ms": "直前の時刻", "_last_emitted_ms": "直前の事象の時刻",
#     "_issued": "発行した事象の数", "_metrics": "計測値"
#   }
# }
class MacroTriggerMonitor:
    # {
    #   "責務": "監視役を初期状態で作る。",
    #   "処理": ["不応期を検査する", "状態と計測値を初期化する"],
    #   "引数": {"classifier": "state class の算出器。省略時は新規作成", "refractory_ms": "不応期（0以上のミリ秒）"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "不応期が負"}
    # }
    def __init__(
        self,
        classifier: StateClassifier | None = None,
        refractory_ms: int = REFRACTORY_MS,
    ) -> None:
        if refractory_ms < 0:
            raise ValueError("refractory_ms must not be negative")
        self._classifier = classifier or StateClassifier()
        self._refractory_ms = refractory_ms
        self._episode: int | None = None
        self._confirmed: str = ""
        self._candidate: str | None = None
        self._candidate_count = 0
        self._abstain_streak = 0
        self._stalled = False
        self._pending: set[TriggerReason] = set()
        self._last_now_ms: int | None = None
        self._last_emitted_ms: int | None = None
        self._issued = 0
        self._metrics: dict[str, int] = {
            "observations": 0,
            "triggers": 0,
            "deferred_by_refractory": 0,
            **{reason.value: 0 for reason in TriggerReason},
        }

    # {
    #   "責務": "scene_changed の検出と prior の参照が共有する確定済みの場面を返す。",
    #   "処理": ["確定した場面を返す"],
    #   "引数": [],
    #   "戻り値": {"str": "state class。未観測は空文字"}
    # }
    @property
    def confirmed_state_class(self) -> str:
        return self._confirmed

    # {
    #   "責務": "計測値の写しを返す。",
    #   "処理": ["辞書を複製する"],
    #   "引数": [],
    #   "戻り値": {"dict": "観測数、事象数、不応期で保留した数、理由ごとの成立数"}
    # }
    def metrics(self) -> dict[str, int]:
        return dict(self._metrics)

    # {
    #   "責務": "観測1件を取り込み、依頼の契機があれば事象を返す。",
    #   "処理": ["時刻を検査する", "場面を分類しデバウンスする", "理由を集めて保留と統合し、解消した理由を捨てる", "不応期中は保持し、明けていれば事象を返す"],
    #   "引数": {"state": "DecisionContext.state", "evidence": "呼び出し側が集めた TriggerEvidence"},
    #   "戻り値": {"MacroTrigger|None": "成立した事象。無ければ None"},
    #   "副作用": {"監視状態": "場面、連続回数、保留理由、計測値を更新する"},
    #   "エラー": {"ValueError": "時刻が逆戻りした"}
    # }
    def observe(
        self, state: Mapping[str, Any], evidence: TriggerEvidence
    ) -> MacroTrigger | None:
        if self._last_now_ms is not None and evidence.now_ms < self._last_now_ms:
            raise ValueError("trigger clock must not go backwards")
        self._last_now_ms = evidence.now_ms
        self._metrics["observations"] += 1
        new_episode = evidence.episode_generation != self._episode
        if new_episode:
            self._reset_scene(evidence.episode_generation)
        # 利用者の提案などは場面に依存しないため、終了状態でも保持する。
        found: set[TriggerReason] = set()
        if evidence.goal_events:
            found.add(TriggerReason.GOAL_EVENT)
        if evidence.terminal:
            self._pending &= {TriggerReason.GOAL_EVENT}
            self._add(found)
            # 終了状態の画面は場面の確定に使わず、次の episode を最初の観測にする。
            self._episode = None
            return None

        state_class = self._classifier.classify(state)
        first = not self._confirmed
        changed = False
        if first:
            self._confirmed = state_class
        else:
            changed = self._debounce(state_class)
        if changed:
            found.add(TriggerReason.SCENE_CHANGED)
        if (first or changed) and not evidence.has_valid_prior:
            found.add(TriggerReason.NO_VALID_PRIOR)

        # 停滞と棄権は、しきい値に達した時に1回だけ成立させる。
        stalled = evidence.unchanged_action_count >= NO_PROGRESS_ACTION_LIMIT
        if stalled and not self._stalled:
            found.add(TriggerReason.NO_PROGRESS)
        self._stalled = stalled
        self._abstain_streak = (
            self._abstain_streak + 1 if evidence.micro_abstained else 0
        )
        if self._abstain_streak == MICRO_ABSTAIN_LIMIT:
            found.add(TriggerReason.MICRO_ABSTAIN)
        # 未接続時は既定値 False のため、明示的な証拠が渡されたときだけ成立する。
        if evidence.unknownness_high:
            found.add(TriggerReason.UNKNOWNNESS_HIGH)
        if evidence.outcome_surprise:
            found.add(TriggerReason.OUTCOME_SURPRISE)

        # 保留中に解消した理由は、依頼の根拠にならないため捨てる。
        if evidence.has_valid_prior:
            self._pending.discard(TriggerReason.NO_VALID_PRIOR)
        if not stalled:
            self._pending.discard(TriggerReason.NO_PROGRESS)
        if not evidence.micro_abstained:
            self._pending.discard(TriggerReason.MICRO_ABSTAIN)
        if not evidence.unknownness_high:
            self._pending.discard(TriggerReason.UNKNOWNNESS_HIGH)
        if not evidence.outcome_surprise:
            self._pending.discard(TriggerReason.OUTCOME_SURPRISE)
        self._add(found)
        return self._emit(evidence)

    # {
    #   "責務": "episode の切り替わりで、場面に依存する状態を初期化する。",
    #   "処理": ["場面と連続回数を消す", "goal_event 以外の保留理由を捨てる"],
    #   "引数": {"episode_generation": "新しい episode の世代"},
    #   "戻り値": []
    # }
    def _reset_scene(self, episode_generation: int) -> None:
        self._episode = episode_generation
        self._confirmed = ""
        self._candidate = None
        self._candidate_count = 0
        self._abstain_streak = 0
        self._stalled = False
        self._pending &= {TriggerReason.GOAL_EVENT}

    # {
    #   "責務": "同じ場面が連続した時だけ、場面の変化を確定する。",
    #   "処理": ["確定済みと同じなら候補を消す", "候補の連続数を数える", "必要数に達したら確定する"],
    #   "引数": {"state_class": "今回の場面"},
    #   "戻り値": {"bool": "今回、確定した場面が変わったら真"}
    # }
    def _debounce(self, state_class: str) -> bool:
        if state_class == self._confirmed:
            self._candidate = None
            self._candidate_count = 0
            return False
        if state_class != self._candidate:
            self._candidate = state_class
            self._candidate_count = 0
        self._candidate_count += 1
        if self._candidate_count < SCENE_DEBOUNCE_OBSERVATIONS:
            return False
        self._confirmed = state_class
        self._candidate = None
        self._candidate_count = 0
        return True

    # {
    #   "責務": "成立した理由を保留に統合し、理由ごとの数を数える。",
    #   "処理": ["理由ごとに計測値を増やす", "保留の集合へ加える"],
    #   "引数": {"found": "今回成立した理由の集合"},
    #   "戻り値": []
    # }
    def _add(self, found: set[TriggerReason]) -> None:
        for reason in found:
            self._metrics[reason.value] += 1
        self._pending |= found

    # {
    #   "責務": "不応期が明けていれば、保留理由を1件の事象にする。",
    #   "処理": ["保留が無ければ None", "不応期中は保持して None", "連番を付けた事象を作り保留を消す"],
    #   "引数": {"evidence": "今回の証拠"},
    #   "戻り値": {"MacroTrigger|None": "事象。出さない場合は None"}
    # }
    def _emit(self, evidence: TriggerEvidence) -> MacroTrigger | None:
        if not self._pending:
            return None
        if (
            self._last_emitted_ms is not None
            and evidence.now_ms - self._last_emitted_ms < self._refractory_ms
        ):
            self._metrics["deferred_by_refractory"] += 1
            return None
        self._issued += 1
        self._metrics["triggers"] += 1
        self._last_emitted_ms = evidence.now_ms
        trigger = MacroTrigger(
            self._issued,
            tuple(reason for reason in TriggerReason if reason in self._pending),
            self._confirmed,
            evidence.episode_generation,
            evidence.goal_ref,
            evidence.turn_id,
            evidence.now_ms,
        )
        self._pending.clear()
        return trigger
