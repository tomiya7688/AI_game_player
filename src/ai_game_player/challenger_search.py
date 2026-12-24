"""#427 Championの周辺を、小さい更新量から有界に探索する純粋なController。

提案(`propose`)と記録(`record`)だけを行う。学習の実行・評価・昇格・保存・通信はしない。
採否は呼出側が#171のGateへ渡す。更新量は0(Champion)より大きく1以下の抽象的なlevelで表し、
意味はComponent adapterが決める（`policy_for_candidate`は数値更新strategy向けの一例）。
"""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from math import ceil, isfinite

from ai_game_player.challenger_evaluation_models import SIGNALS, EvaluationEvent
from ai_game_player.challenger_update_policy import ChallengerUpdatePolicy

SEARCH_SCHEMA_VERSION = 1
# 設定や積極度に関係なく超えない上限。
HARD_MAX_EVALUATIONS = 64
# levelの最小分解能の下限。探索が必ず有限回で終わるようにする。
HARD_MIN_STEP = 0.001
PRESSURES = ("none", "reduce", "pause")
# 上にあるものほど優先して返す。
STOP_REASONS = (
    "unsafe_candidate",
    "incompatible_candidate",
    "user_stop",
    "no_training_value",
    "resource_pressure",
    "evaluation_budget",
    "resource_budget",
    "repeated_regression",
    "no_improvement",
    "saturated",
)
_LIMITS = ("max_latency_ms", "max_memory_bytes", "max_artifact_bytes")


# {
#   "責務": ["SearchPlan: 一回の探索の範囲・予算・停止基準を固定する"],
#   "フィールド": ["max_evaluations: 候補の評価回数上限, max_cost: 費用の上限（単位は呼出側が決める。秒など）, initial_step: 最初の更新量, max_level: 更新量の上限, expansion/shrink: 改善時の拡大率と失敗時の縮小率, min_step: これ未満の歩幅では打ち切る, patience: 連続して改善が無い評価の許容回数, max_regressions: 連続回帰の許容回数, min_improvement: best更新に要る最小の差, max_latency_ms/max_memory_bytes/max_artifact_bytes: 候補の資源上限（Noneは上限なし）, seed: 再現用の乱数seed"]
# }
@dataclass(frozen=True, slots=True)
class SearchPlan:
    max_evaluations: int
    max_cost: float
    initial_step: float = 0.1
    max_level: float = 0.5
    expansion: float = 1.5
    shrink: float = 0.5
    min_step: float = 0.01
    patience: int = 3
    max_regressions: int = 2
    min_improvement: float = 0.001
    max_latency_ms: float | None = None
    max_memory_bytes: int | None = None
    max_artifact_bytes: int | None = None
    seed: int = 0

    # {
    #   "責務": ["__post_init__: 無限探索や範囲外の更新量を作る設定を拒否する"],
    #   "処理": ["件数・比率・費用・資源上限の型と範囲を検査する"],
    #   "引数": ["self: 探索計画"],
    #   "戻り値": [],
    #   "エラー": ["ValueError: 契約外の設定"]
    # }
    def __post_init__(self) -> None:
        for name, low, high in (
            ("max_evaluations", 1, HARD_MAX_EVALUATIONS),
            ("patience", 1, HARD_MAX_EVALUATIONS),
            ("max_regressions", 1, HARD_MAX_EVALUATIONS),
        ):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{name} is out of range")
        for name, low, high in (
            ("max_level", HARD_MIN_STEP, 1.0),
            ("min_step", HARD_MIN_STEP, 1.0),
            ("initial_step", HARD_MIN_STEP, 1.0),
            ("expansion", 1.0, 4.0),
            ("shrink", 0.1, 0.9),
            ("min_improvement", 0.0, 1.0),
        ):
            if not _number(getattr(self, name), low, high):
                raise ValueError(f"{name} is out of range")
        if not self.min_step <= self.initial_step <= self.max_level:
            raise ValueError("steps must satisfy min_step <= initial_step <= max_level")
        if not _number(self.max_cost, 0.0, 1e12) or self.max_cost <= 0:
            raise ValueError("max_cost must be positive")
        for name in _LIMITS:
            value = getattr(self, name)
            if value is not None and not _number(value, 0.0, 1e15):
                raise ValueError(f"{name} is out of range")
        if type(self.seed) is not int or not 0 <= self.seed < 2**63:
            raise ValueError("seed is out of range")

    # {
    #   "責務": ["from_aggressiveness: #426の積極度を探索の範囲へ単調に写す"],
    #   "処理": ["初期歩幅・拡大率・上限level・候補数・patienceだけを変える。回帰・安全・資源の条件は変えない"],
    #   "引数": ["aggressiveness: 0..1の積極度, max_evaluations: #425の評価回数予算, max_cost: 費用予算, seed: 再現用seed, max_latency_ms/max_memory_bytes/max_artifact_bytes: 資源上限"],
    #   "戻り値": ["SearchPlan: 予算を超えない計画"],
    #   "エラー": ["ValueError: 範囲外の積極度や予算"]
    # }
    @classmethod
    def from_aggressiveness(
        cls,
        aggressiveness: float,
        *,
        max_evaluations: int,
        max_cost: float,
        seed: int = 0,
        max_latency_ms: float | None = None,
        max_memory_bytes: int | None = None,
        max_artifact_bytes: int | None = None,
    ) -> "SearchPlan":
        if not _number(aggressiveness, 0.0, 1.0):
            raise ValueError("aggressiveness must be in [0, 1]")
        if type(max_evaluations) is not int or max_evaluations < 1:
            raise ValueError("max_evaluations must be a positive integer")
        return cls(
            max_evaluations=min(max_evaluations, 4 + round(8 * aggressiveness)),
            max_cost=max_cost,
            initial_step=round(0.05 + 0.15 * aggressiveness, 6),
            max_level=round(0.25 + 0.75 * aggressiveness, 6),
            expansion=round(1.25 + 0.75 * aggressiveness, 6),
            patience=2 + round(3 * aggressiveness),
            seed=seed,
            max_latency_ms=max_latency_ms,
            max_memory_bytes=max_memory_bytes,
            max_artifact_bytes=max_artifact_bytes,
        )

    # {
    #   "責務": ["fingerprint: 計画を追跡する短い指紋を返す"],
    #   "処理": ["版とfieldの正規化JSONのSHA-256先頭16桁"],
    #   "引数": ["self: 計画"],
    #   "戻り値": ["str"]
    # }
    @property
    def fingerprint(self) -> str:
        return _digest({"schema_version": SEARCH_SCHEMA_VERSION, **asdict(self)})


# {
#   "責務": ["SearchCandidate: adapterが一つのChallengerを作るための提案値"],
#   "フィールド": ["index: 0始まりの通番, level: Championからの更新量, step/direction: この提案に使った歩幅と向き, seed: 候補ごとのseed, cost_ceiling: この候補が使ってよい残り費用, pressure: 提案時の資源圧"]
# }
@dataclass(frozen=True, slots=True)
class SearchCandidate:
    index: int
    level: float
    step: float
    direction: int
    seed: int
    cost_ceiling: float
    pressure: str = "none"


# {
#   "責務": ["SearchResult: 一つの候補をChampionと比べた評価結果"],
#   "フィールド": ["signal: #173の助言信号(escalate/hold/de_escalate), score: 対象指標のChampion比の差(大きいほど良い), cost: 使った費用, latency_ms/memory_bytes/artifact_bytes: 資源の実測か見積り, compatible: 評価・適用が可能か, safe: 安全条件を満たすか"]
# }
@dataclass(frozen=True, slots=True)
class SearchResult:
    signal: str
    score: float
    cost: float
    latency_ms: float = 0.0
    memory_bytes: int = 0
    artifact_bytes: int = 0
    compatible: bool = True
    safe: bool = True

    # {
    #   "責務": ["__post_init__: 非有限値や未知の信号を成果として扱わない"],
    #   "処理": ["信号・数値・真偽値の型と範囲を検査する"],
    #   "引数": ["self: 評価結果"],
    #   "戻り値": [],
    #   "エラー": ["ValueError: 契約外の結果"]
    # }
    def __post_init__(self) -> None:
        if (
            self.signal not in SIGNALS
            or not _number(self.score, -1.0, 1.0)
            or type(self.compatible) is not bool
            or type(self.safe) is not bool
            or not all(
                _number(value, 0.0, 1e15)
                for value in (
                    self.cost,
                    self.latency_ms,
                    self.memory_bytes,
                    self.artifact_bytes,
                )
            )
        ):
            raise ValueError("invalid search result")


# {
#   "責務": ["SearchState: 記録済みの履歴と、次の提案に必要な値を保持する"],
#   "フィールド": ["entries: (候補, 結果)の履歴, center: bestのlevel(0はChampion), step/direction: 次の歩幅と向き, best_index: best候補の通番(NoneはChampionのまま), best_score: bestのChampion比の差, no_gain/regressions: 連続して改善が無い回数と回帰した回数, spent: 使った費用, peak_cost: 一候補の最大費用, halted: 安全でない・非互換の候補による恒久停止理由"]
# }
@dataclass(frozen=True, slots=True)
class SearchState:
    step: float
    entries: tuple[tuple[SearchCandidate, SearchResult], ...] = ()
    center: float = 0.0
    direction: int = 1
    best_index: int | None = None
    best_score: float = 0.0
    no_gain: int = 0
    regressions: int = 0
    spent: float = 0.0
    peak_cost: float = 0.0
    halted: str | None = None

    # {
    #   "責務": ["best: 現時点で最良の候補と結果を返す"],
    #   "処理": ["best_indexの履歴を返す。Championのままならなし"],
    #   "引数": ["self: 状態"],
    #   "戻り値": ["tuple | None: (候補, 結果)"]
    # }
    @property
    def best(self) -> tuple[SearchCandidate, SearchResult] | None:
        return None if self.best_index is None else self.entries[self.best_index]


# {
#   "責務": ["SearchStep: 次の候補か停止理由のどちらか一方を返す"],
#   "フィールド": ["candidate: 次に評価する候補, stop_reason: STOP_REASONSの一つ"]
# }
@dataclass(frozen=True, slots=True)
class SearchStep:
    candidate: SearchCandidate | None = None
    stop_reason: str | None = None


# {
#   "責務": ["start: 履歴の無い初期状態を作る"],
#   "処理": ["歩幅を計画の初期値にする"],
#   "引数": ["plan: 探索計画"],
#   "戻り値": ["SearchState"]
# }
def start(plan: SearchPlan) -> SearchState:
    return SearchState(step=plan.initial_step)


# {
#   "責務": ["propose: 予算内の次の候補か、停止理由を決定論的に返す"],
#   "処理": ["停止条件を優先順に調べ、bestから歩幅だけ離れた未評価のlevelを探す。両側とも評価済みなら歩幅を縮める。資源圧reduceは歩幅と評価回数上限を半分にする。状態は変えない"],
#   "引数": ["plan: 探索計画, state: 現在の状態, stop_requested: 利用者の停止指示, training_value: #169/#170の診断で学習する価値があるか, pressure: none/reduce/pause"],
#   "戻り値": ["SearchStep: 候補か停止理由"],
#   "エラー": ["ValueError: 未知のpressure"]
# }
def propose(
    plan: SearchPlan,
    state: SearchState,
    *,
    stop_requested: bool = False,
    training_value: bool = True,
    pressure: str = "none",
) -> SearchStep:
    if pressure not in PRESSURES:
        raise ValueError("unknown resource pressure")
    reduce = pressure == "reduce"
    limit = ceil(plan.max_evaluations / 2) if reduce else plan.max_evaluations
    stops = (
        (state.halted, state.halted is not None),
        ("user_stop", stop_requested),
        ("no_training_value", not training_value),
        ("resource_pressure", pressure == "pause"),
        ("evaluation_budget", len(state.entries) >= limit),
        (
            "resource_budget",
            state.spent >= plan.max_cost
            or round(state.spent + state.peak_cost, 6) > plan.max_cost,
        ),
        ("repeated_regression", state.regressions >= plan.max_regressions),
        ("no_improvement", state.no_gain >= plan.patience),
    )
    for reason, active in stops:
        if active:
            return SearchStep(stop_reason=reason)
    step = state.step
    if reduce and step >= plan.min_step:
        step = max(round(step * 0.5, 6), plan.min_step)
    tried = (0.0, *(candidate.level for candidate, _ in state.entries))
    while step >= plan.min_step:
        for direction in (state.direction, -state.direction):
            level = state.center + direction * step
            level = round(min(max(level, 0.0), plan.max_level), 6)
            if all(abs(level - other) >= plan.min_step for other in tried):
                index = len(state.entries)
                return SearchStep(
                    SearchCandidate(
                        index=index,
                        level=level,
                        step=step,
                        direction=direction,
                        seed=(plan.seed + index) % 2**63,
                        cost_ceiling=round(plan.max_cost - state.spent, 6),
                        pressure=pressure,
                    )
                )
        step = round(step * plan.shrink, 6)
    return SearchStep(stop_reason="saturated")


# {
#   "責務": ["record: 評価結果を反映し、拡大か縮小かを決めた新しい状態を返す"],
#   "処理": ["候補が現在の状態からの提案と一致することを確認する。escalateで資源内かつbestを超えれば中心を移して歩幅を広げ、それ以外は歩幅を縮めて逆向きにする。安全でない・非互換の候補は探索を停止する"],
#   "引数": ["plan: 探索計画, state: 現在の状態, candidate: proposeが返した候補, result: その評価結果"],
#   "戻り値": ["SearchState: 新しい状態。引数の状態は変えない"],
#   "エラー": ["ValueError: 提案と一致しない候補"]
# }
def record(
    plan: SearchPlan,
    state: SearchState,
    candidate: SearchCandidate,
    result: SearchResult,
) -> SearchState:
    if candidate != propose(plan, state, pressure=candidate.pressure).candidate:
        raise ValueError("candidate does not match the search state")
    common = {
        "entries": (*state.entries, (candidate, result)),
        "spent": round(state.spent + result.cost, 6),
        "peak_cost": max(state.peak_cost, result.cost),
    }
    if not result.safe:
        return replace(state, halted="unsafe_candidate", **common)
    if not result.compatible:
        return replace(state, halted="incompatible_candidate", **common)
    measured = (result.latency_ms, result.memory_bytes, result.artifact_bytes)
    within = result.cost <= candidate.cost_ceiling and all(
        getattr(plan, name) is None or value <= getattr(plan, name)
        for name, value in zip(_LIMITS, measured)
    )
    if (
        within
        and result.signal == "escalate"
        and result.score > state.best_score
        and round(result.score - state.best_score, 9) >= plan.min_improvement
    ):
        return replace(
            state,
            center=candidate.level,
            step=min(round(candidate.step * plan.expansion, 6), plan.max_level),
            direction=1 if candidate.level > state.center else -1,
            best_index=candidate.index,
            best_score=result.score,
            no_gain=0,
            regressions=0,
            **common,
        )
    return replace(
        state,
        step=round(candidate.step * plan.shrink, 6),
        direction=-candidate.direction,
        no_gain=state.no_gain + 1,
        regressions=state.regressions + 1 if result.signal == "de_escalate" else 0,
        **common,
    )


# {
#   "責務": ["result_from_event: #173の評価Eventを探索の結果へ変換する"],
#   "処理": ["対象群の正解率差をscore、両群の遅い方のp95をlatency、parameter容量をartifact量にする。採点不可の評価は非互換として扱う"],
#   "引数": ["event: #173の評価Event, cost: この候補に使った費用, memory_bytes: 実測メモリ, safe: 安全条件の判定"],
#   "戻り値": ["SearchResult"]
# }
def result_from_event(
    event: EvaluationEvent, *, cost: float, memory_bytes: int = 0, safe: bool = True
) -> SearchResult:
    target = event.groups["target"]
    return SearchResult(
        signal=event.signal,
        score=round(target["challenger"].accuracy - target["champion"].accuracy, 9),
        cost=cost,
        latency_ms=max(
            arms["challenger"].latency_p95_ms for arms in event.groups.values()
        ),
        memory_bytes=memory_bytes,
        artifact_bytes=event.resource_cost["parameter_bytes"],
        compatible="unsupported_evaluation" not in event.reasons,
        safe=safe,
    )


# {
#   "責務": ["policy_for_candidate: 数値更新strategy向けに、levelを#170の更新量強度へ写す"],
#   "処理": ["intensityだけを置き換えた新しいpolicyを返す。候補ごとに提案を作り直して使う"],
#   "引数": ["policy: 基準の更新policy, candidate: 探索候補"],
#   "戻り値": ["ChallengerUpdatePolicy"]
# }
def policy_for_candidate(
    policy: ChallengerUpdatePolicy, candidate: SearchCandidate
) -> ChallengerUpdatePolicy:
    return replace(policy, intensity=candidate.level)


# {
#   "責務": ["history: 探索を再現できるJSON互換の記録を作る"],
#   "処理": ["版・計画・指紋・履歴・bestの通番を辞書化する。保存先への書込みは呼出側が行う"],
#   "引数": ["plan: 探索計画, state: 状態"],
#   "戻り値": ["dict: 記録"]
# }
def history(plan: SearchPlan, state: SearchState) -> dict:
    return {
        "schema": "challenger-search-history",
        "schema_version": SEARCH_SCHEMA_VERSION,
        "plan": asdict(plan),
        "plan_fingerprint": plan.fingerprint,
        "entries": [
            {"candidate": asdict(candidate), "result": asdict(result)}
            for candidate, result in state.entries
        ],
        "best_index": state.best_index,
    }


# {
#   "責務": ["replay: 記録から計画と状態を復元し、提案と一致しない履歴を拒否する"],
#   "処理": ["計画を再検証し、履歴を順にrecordへ通して、再生成した記録と完全一致することを確認する"],
#   "引数": ["value: historyの出力"],
#   "戻り値": ["tuple[SearchPlan, SearchState]"],
#   "エラー": ["ValueError: 壊れた記録や改変された記録"]
# }
def replay(value: dict) -> tuple[SearchPlan, SearchState]:
    try:
        plan = SearchPlan(**value["plan"])
        state = start(plan)
        for entry in value["entries"]:
            state = record(
                plan,
                state,
                SearchCandidate(**entry["candidate"]),
                SearchResult(**entry["result"]),
            )
    except (KeyError, TypeError) as error:
        raise ValueError("malformed search history") from error
    if history(plan, state) != value:
        raise ValueError("search history does not reproduce")
    return plan, state


# {
#   "責務": ["_number: boolや非有限値を除く範囲内の数値かを判定する"],
#   "処理": ["型と範囲を先に調べて巨大整数の変換例外を避ける"],
#   "引数": ["value: 検査値, low: 下限, high: 上限"],
#   "戻り値": ["bool"]
# }
def _number(value: object, low: float, high: float) -> bool:
    return type(value) in (int, float) and low <= value <= high and isfinite(value)


# {
#   "責務": ["_digest: JSON互換値の短い指紋を返す"],
#   "処理": ["keyをsortした正規化JSONのSHA-256先頭16桁"],
#   "引数": ["content: 値"],
#   "戻り値": ["str"]
# }
def _digest(content: object) -> str:
    encoded = json.dumps(
        content, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return sha256(encoded.encode()).hexdigest()[:16]
