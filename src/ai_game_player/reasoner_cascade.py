"""Reasoner Cascade Executor（安い段から順に呼び、早期終了・期限・キャンセル・呼出し上限・fallbackを扱う）（Issue #560）。

設計: doc/design/issue-560-cascade-executor.md
段の呼出し・検査・時計はすべて注入された関数で行う。実モデル・ネットワーク・GPUには触れない。
採用するのは検査が TRUST を返した出力だけで、期限を超えた後の出力は採用しない（fail closed）。
同期呼出しは途中で止められないため、期限は呼出しの前後と検査の後の確認で守る。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_DEADLINE_MS,
    MIN_DEADLINE_MS,
    DecisionContractError,
)
from ai_game_player.decision_reliability import ReliabilityStatus
from ai_game_player.inference_task_v2 import require_int
from ai_game_player.reasoner_tier import MAX_LATENCY_MS, ReasonerTier

# 1回の実行で呼べる段の回数の上限。範囲外は拒否する。
MAX_CASCADE_CALLS = 64

# 理由コード。採用・不採用・延期の理由を1語で示す。
REASON_ADOPTED = "adopted"
REASON_NO_STAGE_ACCEPTED = "no_stage_accepted"
REASON_NO_STAGES = "no_stages"
REASON_DEADLINE = "deadline_exceeded"
REASON_DEFERRED = "deferred_over_deadline"
REASON_CANCELLED = "cancelled"
REASON_CALL_LIMIT = "call_limit"
REASON_PROVIDER_ERROR = "provider_error"
REASON_VERIFIER_ERROR = "verifier_error"
REASON_CLOCK_REGRESSED = "clock_regressed"


# {
#   "責務": "実行の結果の状態を表す。採用・不採用・延期の3種類",
#   "フィールド": {
#     "ADOPTED": "検査を通った出力を採用した",
#     "FALLBACK": "採用せず、fallbackの出力を返した",
#     "DEFERRED": "推定で期限を超えるため呼ばずに止めた。fallbackの出力を返す"
#   }
# }
class CascadeOutcome(str, Enum):
    ADOPTED = "adopted"
    FALLBACK = "fallback"
    DEFERRED = "deferred"


# {
#   "責務": "安い段の1つ（Tier・識別・呼出し・検査・推定p95）を表す",
#   "フィールド": {
#     "tier": "段のTier",
#     "model_id": "段の識別（空でない文字列）",
#     "invoke": "残り時間（ms）を受けて出力を返す関数",
#     "verify": "出力を受けて検査の状態を返す関数（DecisionVerifierを文脈で包んだもの）",
#     "estimated_p95_ms": "推定p95（ms）。無い時はNone。残り時間を超えれば呼ばない"
#   }
# }
@dataclass(frozen=True)
class CascadeStage:
    tier: ReasonerTier
    model_id: str
    invoke: Callable[[int], Any]
    verify: Callable[[Any], ReliabilityStatus]
    estimated_p95_ms: int | None = None

    # {
    #   "責務": "段の型と値の範囲を検査する",
    #   "処理": ["Tierの型を確かめる", "識別が空でない文字列か確かめる", "呼出しと検査が関数か確かめる", "推定p95を範囲で検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.tier, ReasonerTier):
            raise DecisionContractError(
                "invalid_value", "tier は列挙である必要があります"
            )
        if not isinstance(self.model_id, str) or not self.model_id:
            raise DecisionContractError(
                "invalid_value", "model_id は空でない文字列である必要があります"
            )
        if not callable(self.invoke) or not callable(self.verify):
            raise DecisionContractError(
                "invalid_value", "invoke と verify は関数である必要があります"
            )
        if self.estimated_p95_ms is not None:
            require_int("estimated_p95_ms", self.estimated_p95_ms, 0, MAX_LATENCY_MS)


# {
#   "責務": "実行全体の予算（期限と呼出し回数の上限）を表す",
#   "フィールド": {
#     "deadline_ms": "実行全体の期限（ms）。開始からの経過がこれ以上なら止める",
#     "max_calls": "段を呼ぶ回数の上限"
#   }
# }
@dataclass(frozen=True)
class CascadeBudget:
    deadline_ms: int
    max_calls: int

    # {
    #   "責務": "予算の値を範囲で検査する",
    #   "処理": ["期限を最小と最大の範囲で検査する", "呼出し回数を1から上限の範囲で検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        require_int("deadline_ms", self.deadline_ms, MIN_DEADLINE_MS, MAX_DEADLINE_MS)
        require_int("max_calls", self.max_calls, 1, MAX_CASCADE_CALLS)


# {
#   "責務": "1回の段の試行の記録を表す。後から理由を追えるように残す",
#   "フィールド": {
#     "tier": "試行した段のTier",
#     "model_id": "試行した段の識別",
#     "reason_code": "その試行の結論の理由コード",
#     "elapsed_ms": "実行の開始からの経過（ms）"
#   }
# }
@dataclass(frozen=True)
class CascadeAttempt:
    tier: ReasonerTier
    model_id: str
    reason_code: str
    elapsed_ms: int


# {
#   "責務": "実行の結果を表す。採用した出力、またはfallbackの出力と理由を返す",
#   "フィールド": {
#     "outcome": "採用・不採用・延期の状態",
#     "tier": "採用した段のTier（採用しない時はNone）",
#     "model_id": "採用した段の識別（採用しない時はNone）",
#     "early_exit": "採用した段より後ろの段を呼ばずに終えたか",
#     "output": "採用した出力、またはfallbackの出力",
#     "reason_code": "理由コード",
#     "calls": "実際に段を呼んだ回数",
#     "elapsed_ms": "終了時の経過（ms）",
#     "attempts": "試行の記録（呼んだ順）"
#   }
# }
@dataclass(frozen=True)
class CascadeResult:
    outcome: CascadeOutcome
    tier: ReasonerTier | None
    model_id: str | None
    early_exit: bool
    output: Any
    reason_code: str
    calls: int
    elapsed_ms: int
    attempts: tuple[CascadeAttempt, ...] = field(default_factory=tuple)


# {
#   "責務": "注入された単調増加の時計から経過時間を求め、時刻が戻ったことを記録する",
#   "処理": ["開始時刻を読む", "読むたびに直前の値より小さくないか確かめる", "経過を返す"],
#   "フィールド": {
#     "_clock": "時刻を返す関数",
#     "_start": "開始時刻（ms）",
#     "_last": "直前に読んだ時刻（ms）",
#     "regressed": "時刻が戻ったことがあるか"
#   }
# }
class _BudgetClock:
    # {
    #   "責務": "時計を受け取り、開始時刻を読む",
    #   "処理": ["時計が関数か確かめる", "開始時刻を読んで保持する"],
    #   "引数": {"clock": "時刻（ms）を返す関数"},
    #   "戻り値": []
    # }
    def __init__(self, clock: Callable[[], int]) -> None:
        if not callable(clock):
            raise DecisionContractError(
                "invalid_value", "clock は関数である必要があります"
            )
        self._clock = clock
        self._start = self._read()
        self._last = self._start
        self.regressed = False

    # {
    #   "責務": "時計を1回読み、整数であることを確かめる",
    #   "処理": ["時計を呼ぶ", "整数でなければ拒否する"],
    #   "引数": [],
    #   "戻り値": ["時刻（ms）"]
    # }
    def _read(self) -> int:
        now = self._clock()
        if isinstance(now, bool) or not isinstance(now, int):
            raise DecisionContractError(
                "invalid_value", "clock は整数（ms）を返す必要があります"
            )
        return now

    # {
    #   "責務": "開始からの経過を返す。時刻が戻っていたら記録して止められるようにする",
    #   "処理": ["時刻を読む", "直前より小さければ regressed を立てて直前の値を使う", "経過を返す"],
    #   "引数": [],
    #   "戻り値": ["開始からの経過（ms）"]
    # }
    def elapsed(self) -> int:
        now = self._read()
        if now < self._last:
            self.regressed = True
            now = self._last
        self._last = now
        return now - self._start


# {
#   "責務": "段の並びと予算を検査し、Tierの厳密な昇順を確かめる",
#   "処理": ["段が列か確かめる", "各要素が段か確かめる", "Tierが厳密に増えるか確かめる"],
#   "引数": {"stages": "段の並び"},
#   "戻り値": ["検査済みの段のタプル"]
# }
def _check_stages(stages: Sequence[CascadeStage]) -> tuple[CascadeStage, ...]:
    if not isinstance(stages, (list, tuple)):
        raise DecisionContractError(
            "invalid_value", "stages は配列である必要があります"
        )
    items = tuple(stages)
    for item in items:
        if not isinstance(item, CascadeStage):
            raise DecisionContractError(
                "invalid_value", "stages は段の配列である必要があります"
            )
    order = list(ReasonerTier)
    indices = [order.index(item.tier) for item in items]
    if any(later <= earlier for earlier, later in zip(indices, indices[1:])):
        raise DecisionContractError(
            "invalid_value", "stages はTierの厳密な昇順（重複なし）である必要があります"
        )
    return items


# {
#   "責務": "停止すべき理由（キャンセル・期限・時刻の逆行）を、時刻を1回だけ読んで判定する",
#   "処理": ["時刻を1回読んで経過を得る", "時刻の逆行を確かめる", "キャンセルを確かめる", "経過が期限以上か確かめる"],
#   "引数": {
#     "timer": "経過時間の計測",
#     "is_cancelled": "キャンセルされたかを返す関数",
#     "deadline_ms": "期限（ms）"
#   },
#   "戻り値": ["停止の理由コード（停止しない時はNone）と、判定に使った経過（ms）の組"]
# }
def _checkpoint(
    timer: _BudgetClock, is_cancelled: Callable[[], bool], deadline_ms: int
) -> tuple[str | None, int]:
    # 判定と後続の計算が同じ時刻を使うよう、ここで1回だけ読む。
    elapsed = timer.elapsed()
    if timer.regressed:
        return REASON_CLOCK_REGRESSED, elapsed
    if is_cancelled():
        return REASON_CANCELLED, elapsed
    if elapsed >= deadline_ms:
        return REASON_DEADLINE, elapsed
    return None, elapsed


# {
#   "責務": "停止・延期・不採用の結果を組み立てる。fallbackの出力を返す",
#   "処理": ["渡された経過を結果に入れる", "結果の型に値を詰めて返す"],
#   "引数": {
#     "outcome": "結果の状態",
#     "reason_code": "理由コード",
#     "attempts": "試行の記録",
#     "calls": "段を呼んだ回数",
#     "elapsed_ms": "判定に使った経過（ms）",
#     "fallback_output": "fallbackの出力"
#   },
#   "戻り値": ["CascadeResult"]
# }
def _not_adopted(
    outcome: CascadeOutcome,
    reason_code: str,
    attempts: list[CascadeAttempt],
    calls: int,
    elapsed_ms: int,
    fallback_output: Any,
) -> CascadeResult:
    return CascadeResult(
        outcome=outcome,
        tier=None,
        model_id=None,
        early_exit=False,
        output=fallback_output,
        reason_code=reason_code,
        calls=calls,
        elapsed_ms=elapsed_ms,
        attempts=tuple(attempts),
    )


# {
#   "責務": "安い段から順に呼び、検査を通った最初の出力で終えるか、期限・キャンセル・上限・失敗でfallbackを返す",
#   "処理": [
#     "段と予算と関数を検査する",
#     "段ごとに、検査点（時刻を1回読む）で停止理由を確かめ、その時刻から残り時間を求めてから呼ぶ",
#     "呼出しの後と検査の後に検査点を通す。停止理由があれば、その時刻を使って出力を捨てる",
#     "例外・不正な検査結果では試行を記録し、検査点で停止理由を確かめてから次の段へ進む",
#     "全段の終了後にも検査点を通し、停止理由があれば最終理由に反映する"
#   ],
#   "引数": {
#     "stages": "安い順に並べた段の配列",
#     "budget": "期限と呼出し回数の上限",
#     "clock": "単調増加の時刻（ms）を返す関数",
#     "is_cancelled": "キャンセルされたかを返す関数",
#     "fallback_output": "採用しなかった時に返す出力"
#   },
#   "戻り値": ["CascadeResult"]
# }
def run_cascade(
    stages: Sequence[CascadeStage],
    budget: CascadeBudget,
    *,
    clock: Callable[[], int],
    is_cancelled: Callable[[], bool],
    fallback_output: Any = None,
) -> CascadeResult:
    if not isinstance(budget, CascadeBudget):
        raise DecisionContractError(
            "invalid_value", "budget は予算である必要があります"
        )
    if not callable(is_cancelled):
        raise DecisionContractError(
            "invalid_value", "is_cancelled は関数である必要があります"
        )
    ordered = _check_stages(stages)
    timer = _BudgetClock(clock)
    attempts: list[CascadeAttempt] = []
    calls = 0
    if not ordered:
        now = timer.elapsed()
        return _not_adopted(
            CascadeOutcome.FALLBACK,
            REASON_NO_STAGES,
            attempts,
            calls,
            now,
            fallback_output,
        )

    def record_failure(current: CascadeStage, code: str) -> CascadeResult | None:
        # 例外・不正な検査結果を試行に残す。停止条件が成立していれば、その理由で終える。
        reason, now = _checkpoint(timer, is_cancelled, budget.deadline_ms)
        attempts.append(CascadeAttempt(current.tier, current.model_id, code, now))
        if reason is None:
            return None
        return _not_adopted(
            CascadeOutcome.FALLBACK, reason, attempts, calls, now, fallback_output
        )

    for index, current in enumerate(ordered):
        # 呼出しの前: 検査点で停止理由と経過を1回で得る。
        reason, now = _checkpoint(timer, is_cancelled, budget.deadline_ms)
        if reason is not None:
            return _not_adopted(
                CascadeOutcome.FALLBACK, reason, attempts, calls, now, fallback_output
            )
        if calls >= budget.max_calls:
            return _not_adopted(
                CascadeOutcome.FALLBACK,
                REASON_CALL_LIMIT,
                attempts,
                calls,
                now,
                fallback_output,
            )
        # 検査点の時刻より期限が先なので、残り時間は正になる。
        remaining = budget.deadline_ms - now
        if (
            current.estimated_p95_ms is not None
            and current.estimated_p95_ms > remaining
        ):
            # 推定で期限を超える段は呼ばず、延期として止める。
            return _not_adopted(
                CascadeOutcome.DEFERRED,
                REASON_DEFERRED,
                attempts,
                calls,
                now,
                fallback_output,
            )

        # 呼出し: 例外は次の段へ進む。BaseExceptionは通す。
        calls += 1
        try:
            output = current.invoke(remaining)
        except Exception:
            stopped = record_failure(current, REASON_PROVIDER_ERROR)
            if stopped is not None:
                return stopped
            continue

        # 呼出しの後: 期限を超えていれば、有効に見える出力でも捨てる。
        reason, now = _checkpoint(timer, is_cancelled, budget.deadline_ms)
        if reason is not None:
            attempts.append(CascadeAttempt(current.tier, current.model_id, reason, now))
            return _not_adopted(
                CascadeOutcome.FALLBACK, reason, attempts, calls, now, fallback_output
            )

        # 検査: 例外や型の違う結果は採用せず、次の段へ進む。
        try:
            verdict = current.verify(output)
        except Exception:
            stopped = record_failure(current, REASON_VERIFIER_ERROR)
            if stopped is not None:
                return stopped
            continue
        if not isinstance(verdict, ReliabilityStatus):
            stopped = record_failure(current, REASON_VERIFIER_ERROR)
            if stopped is not None:
                return stopped
            continue

        # 検査の後: 検査に使った時間を含めて、もう一度期限を確かめる。採用の経過も同じ時刻を使う。
        reason, now = _checkpoint(timer, is_cancelled, budget.deadline_ms)
        if reason is not None:
            attempts.append(CascadeAttempt(current.tier, current.model_id, reason, now))
            return _not_adopted(
                CascadeOutcome.FALLBACK, reason, attempts, calls, now, fallback_output
            )

        if verdict is ReliabilityStatus.TRUST:
            attempts.append(
                CascadeAttempt(current.tier, current.model_id, REASON_ADOPTED, now)
            )
            return CascadeResult(
                outcome=CascadeOutcome.ADOPTED,
                tier=current.tier,
                model_id=current.model_id,
                early_exit=index < len(ordered) - 1,
                output=output,
                reason_code=REASON_ADOPTED,
                calls=calls,
                elapsed_ms=now,
                attempts=tuple(attempts),
            )
        attempts.append(
            CascadeAttempt(
                current.tier,
                current.model_id,
                f"verify_{verdict.value.lower()}",
                now,
            )
        )

    # 全段の終了後: 停止条件が成立していれば、その理由を最終理由に反映する。
    reason, now = _checkpoint(timer, is_cancelled, budget.deadline_ms)
    return _not_adopted(
        CascadeOutcome.FALLBACK,
        reason or REASON_NO_STAGE_ACCEPTED,
        attempts,
        calls,
        now,
        fallback_output,
    )
