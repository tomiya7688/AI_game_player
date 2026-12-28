"""同一Decision snapshotに対する判断を上限つきで複数回取得し、#43 Verifierで検査する。

投票・集約（#574）と実行経路への接続はここでは行わない。
本番のProviderは接続せず、呼出し元が注入したcallableだけを使う。
"""

import dataclasses
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from ai_game_player.decision_context import DecisionContext
from ai_game_player.decision_reliability import ReliabilityResult, ReliabilityStatus
from ai_game_player.models import ScreenObservation

SAMPLING_SCHEMA = "decision_sampling/v1"
HARD_MAX_SAMPLES = 16
HARD_MAX_RETAINED_SAMPLES = 16
HARD_MAX_TOTAL_MS = 60_000.0
CANCEL_REASONS = frozenset({"stop", "rearm", "timeout"})


# {
#   "責務": "注入されるVerifierの契約を表し、DecisionVerifierと試験用の代用品を同じ形で扱えるようにする",
#   "フィールド": {"verify": "判断元の出力を文脈・観測・許可候補と照合し、ReliabilityResultを返す"}
# }
class SampleVerifier(Protocol):
    # {
    #   "責務": "判断元の出力を現在の文脈・画面・許可候補と照合し、検査結果を返す",
    #   "処理": ["DecisionVerifierと同じ引数で照合を委ねる"],
    #   "引数": {"decision_output": "判断元の未検証の出力", "context": "判断文脈", "observation": "検査時点の画面", "evaluator_allowed_action_ids": "許可候補ID一覧"},
    #   "戻り値": {"result": "総合状態と検査根拠を含むReliabilityResult"}
    # }
    def verify(
        self,
        decision_output: object,
        context: DecisionContext,
        observation: ScreenObservation,
        *,
        evaluator_allowed_action_ids: Sequence[str] | None = None,
    ) -> ReliabilityResult: ...


# {
#   "責務": "1件のsampleの扱いを表し、集約へ渡すかどうかを区別する",
#   "フィールド": {
#     "ACCEPTED": "Verifierを通り、集約へ渡してよいsample",
#     "REJECTED": "Verifierまたは形式検査で拒否され、集約へ渡さないsample",
#     "DISCARDED": "打切りの前後で得られ、打切り後は使わないsample"
#   }
# }
class SampleOutcome(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DISCARDED = "discarded"


# {
#   "責務": "サンプリングが止まった理由を表し、完了と打切りを区別する",
#   "フィールド": {
#     "COMPLETED": "上限まで全sampleを取得した",
#     "TIMEOUT": "経過時間が上限に達した、またはtimeoutの取消しを受けた",
#     "STOP": "利用者または上位からstopの取消しを受けた",
#     "REARM": "rearmによる取消しを受けた",
#     "EPOCH_CHANGED": "開始時のaction epochと現在値が異なった",
#     "RETENTION_LIMIT": "保持できる記録数の上限に達した"
#   }
# }
class StopReason(str, Enum):
    COMPLETED = "completed"
    TIMEOUT = "timeout"
    STOP = "stop"
    REARM = "rearm"
    EPOCH_CHANGED = "epoch_changed"
    RETENTION_LIMIT = "retention_limit"


# {
#   "責務": "取消し信号の文字列を停止理由へ対応させ、未知の値を拒否する",
#   "フィールド": {"stop": "STOP", "rearm": "REARM", "timeout": "TIMEOUT"}
# }
CANCEL_TO_STOP_REASON = {
    "stop": StopReason.STOP,
    "rearm": StopReason.REARM,
    "timeout": StopReason.TIMEOUT,
}


# {
#   "責務": "サンプリングの上限値を保持し、範囲外の設定を実行前に拒否する",
#   "フィールド": {
#     "max_samples": "1回の実行で呼び出すProviderの最大回数（1以上、ハード上限16以下）",
#     "max_total_ms": "開始からの最大経過時間（ミリ秒、0超、ハード上限60000以下）",
#     "max_retained_samples": "保持する記録の最大件数（1以上、ハード上限16以下）"
#   }
# }
@dataclass(frozen=True)
class SamplingLimits:
    max_samples: int
    max_total_ms: float
    max_retained_samples: int

    # {
    #   "責務": "上限値の型と範囲を検査し、不正な値を拒否する",
    #   "処理": ["整数上限の型と範囲を確かめる", "経過時間が有限の正数かつハード上限以内か確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _require_int_range("max_samples", self.max_samples, 1, HARD_MAX_SAMPLES)
        _require_int_range(
            "max_retained_samples",
            self.max_retained_samples,
            1,
            HARD_MAX_RETAINED_SAMPLES,
        )
        total = self.max_total_ms
        if isinstance(total, bool) or not isinstance(total, (int, float)):
            raise ValueError("max_total_ms は数値にしてください")
        if not math.isfinite(total) or total <= 0 or total > HARD_MAX_TOTAL_MS:
            raise ValueError(
                f"max_total_ms は0超{HARD_MAX_TOTAL_MS}以下の有限値にしてください"
            )


# {
#   "責務": "1件のsampleの要約を保持し、生の判断文を保存しないで追跡できるようにする",
#   "フィールド": {
#     "index": "呼出し順の番号（0始まり）",
#     "outcome": "ACCEPTED・REJECTED・DISCARDEDのいずれか",
#     "provider": "Verifierが記録したProvider名。取得できない場合は空文字",
#     "assessment_id": "Verifierの検査記録ID。取得できない場合は空文字",
#     "action_id": "判断元が選んだ候補ID。取得できない場合は空文字",
#     "status": "Verifierの総合状態（TRUST・CAUTION・VERIFY・REJECT）。取得できない場合は空文字",
#     "reason_codes": "拒否・打切りの理由コードの一覧（Verifierの検査名を含む）",
#     "elapsed_ms": "このsampleのProvider呼出しに要した時間（ミリ秒）"
#   }
# }
@dataclass(frozen=True)
class SampleRecord:
    index: int
    outcome: SampleOutcome
    provider: str
    assessment_id: str
    action_id: str
    status: str
    reason_codes: tuple[str, ...]
    elapsed_ms: float


# {
#   "責務": "サンプリング1回分の結果を保持し、集約へ渡せる標本だけを返す",
#   "フィールド": {
#     "stop_reason": "停止理由。COMPLETED以外では集約用の標本を空にする",
#     "snapshot_id": "全sampleが結び付いた判断snapshotのID",
#     "allowed_action_ids": "全sampleで共通に使った許可候補ID",
#     "records": "sampleごとの要約（呼出し順）",
#     "calls_made": "Providerを呼び出した回数",
#     "elapsed_ms": "開始から終了までの経過時間（ミリ秒）"
#   }
# }
@dataclass(frozen=True)
class SamplingResult:
    stop_reason: StopReason
    snapshot_id: str
    allowed_action_ids: tuple[str, ...]
    records: tuple[SampleRecord, ...]
    calls_made: int
    elapsed_ms: float

    # {
    #   "責務": "Verifierを通過したsampleのうち、集約へ渡してよいものを返す",
    #   "処理": ["完了していなければ空を返す", "ACCEPTEDの記録だけを呼出し順に集める"],
    #   "引数": [],
    #   "戻り値": {"records": "集約へ渡すsampleの要約一覧"}
    # }
    def aggregation_input(self) -> tuple[SampleRecord, ...]:
        if self.stop_reason is not StopReason.COMPLETED:
            return ()
        return tuple(r for r in self.records if r.outcome is SampleOutcome.ACCEPTED)

    # {
    #   "責務": "結果の件数と停止理由を、記録用の辞書へ変換する",
    #   "処理": ["停止理由と件数を集める", "保持しているsampleの結果を件数だけ数える"],
    #   "引数": [],
    #   "戻り値": {"summary": "スキーマ、停止理由、件数、経過時間を含む辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        counts = {outcome.value: 0 for outcome in SampleOutcome}
        for record in self.records:
            counts[record.outcome.value] += 1
        return {
            "schema": SAMPLING_SCHEMA,
            "stop_reason": self.stop_reason.value,
            "snapshot_id": self.snapshot_id,
            "calls_made": self.calls_made,
            "elapsed_ms": self.elapsed_ms,
            "counts": counts,
            "aggregation_input_count": len(self.aggregation_input()),
        }


# {
#   "責務": "同一snapshotの判断を上限つきで取得し、各sampleをVerifierで検査する",
#   "フィールド": {
#     "_context": "全sampleに同じく渡す判断文脈（snapshot・許可候補を固定する）",
#     "_provider": "判断元を呼び出すcallable（文脈と番号を受け取り、未検証の出力を返す）",
#     "_verifier": "DecisionVerifierまたは同じ契約のVerifier",
#     "_observation": "検査時点の実画面",
#     "_limits": "上限値",
#     "_clock": "単調増加の時計（ミリ秒）。試験では決定論的な値を注入する",
#     "_cancel": "取消し信号。None・stop・rearm・timeoutのいずれかを返す",
#     "_epoch": "action epochを返すcallable。開始時と比較する"
#   }
# }
class DecisionSampler:
    # {
    #   "責務": "サンプリングに必要な入力を保持し、空の許可候補や不正な注入を開始前に拒否する",
    #   "処理": ["許可候補が空でないことを確かめる", "注入されたcallableと検査器の形を確かめる"],
    #   "引数": {
    #     "context": "判断文脈",
    #     "provider": "判断元のcallable",
    #     "verifier": "検査器",
    #     "observation": "検査時点の画面",
    #     "limits": "上限値",
    #     "clock": "時計",
    #     "cancel": "取消し信号",
    #     "epoch": "action epoch"
    #   },
    #   "戻り値": []
    # }
    def __init__(
        self,
        *,
        context: DecisionContext,
        provider: Callable[[DecisionContext, int], object],
        verifier: SampleVerifier,
        observation: ScreenObservation,
        limits: SamplingLimits,
        clock: Callable[[], float],
        cancel: Callable[[], str | None],
        epoch: Callable[[], object],
    ) -> None:
        if not context.allowed_action_ids:
            raise ValueError("許可候補が空のDecision Contextではサンプリングしません")
        for name, value in (
            ("provider", provider),
            ("clock", clock),
            ("cancel", cancel),
            ("epoch", epoch),
        ):
            if not callable(value):
                raise ValueError(f"{name} は呼び出し可能にしてください")
        if not callable(getattr(verifier, "verify", None)):
            raise ValueError("verifier は verify を持つ必要があります")
        self._context = context
        self._provider = provider
        self._verifier = verifier
        self._observation = observation
        self._limits = limits
        self._clock = clock
        self._cancel = cancel
        self._epoch = epoch

    # {
    #   "責務": "上限内でsampleを順に取得し、各回の前後で取消し・期限・epoch変化を確かめる",
    #   "処理": [
    #     "保持上限と停止条件を確かめてからProviderを呼ぶ",
    #     "呼出しの後にも同じ停止条件を確かめ、停止したら呼出し結果を破棄する",
    #     "停止せず完了した上限数までsampleを集める"
    #   ],
    #   "引数": [],
    #   "戻り値": {"result": "サンプリングの結果（停止理由と記録を含む）"}
    # }
    def run(self) -> SamplingResult:
        start = self._clock()
        epoch_at_start = self._epoch()
        records: list[SampleRecord] = []
        calls = 0
        for index in range(self._limits.max_samples):
            if len(records) >= self._limits.max_retained_samples:
                return self._finish(StopReason.RETENTION_LIMIT, start, calls, records)
            stop = self._check_stop(start, epoch_at_start)
            if stop is not None:
                return self._finish(stop, start, calls, records)

            call_started = self._clock()
            calls += 1
            output, error = self._call_provider(index)
            call_elapsed = self._clock() - call_started

            # 同期の呼出しは途中で打ち切れないため、呼出し後に停止を確かめ、
            # 停止していれば検査せず破棄する。
            stop = self._check_stop(start, epoch_at_start)
            if stop is not None:
                records.append(self._discarded(index, stop, call_elapsed))
                return self._finish(stop, start, calls, records)
            record = self._judge(index, output, error, call_elapsed)

            # 検査にも時間がかかるため、検査後にも確かめ、超過した標本は採用しない。
            stop = self._check_stop(start, epoch_at_start)
            if stop is not None:
                records.append(self._discarded(index, stop, call_elapsed))
                return self._finish(stop, start, calls, records)
            records.append(record)

        # 完了を宣言する直前にも確かめ、最後の標本が上限を超えていれば破棄する。
        stop = self._check_stop(start, epoch_at_start)
        if stop is not None and records:
            last = records[-1]
            records[-1] = dataclasses.replace(
                last,
                outcome=SampleOutcome.DISCARDED,
                reason_codes=("stopped_before_completion", stop.value),
            )
            return self._finish(stop, start, calls, records)
        return self._finish(StopReason.COMPLETED, start, calls, records)

    # {
    #   "責務": "停止後に得られた判断を、採用せず破棄の記録として残す",
    #   "処理": ["停止理由を理由コードへ含める", "判断の内容は保存せず、時間と番号だけを残す"],
    #   "引数": {"index": "呼出し番号", "stop": "停止理由", "elapsed": "呼出しに要した時間（ミリ秒）"},
    #   "戻り値": {"record": "破棄された標本の記録"}
    # }
    @staticmethod
    def _discarded(index: int, stop: StopReason, elapsed: float) -> SampleRecord:
        return SampleRecord(
            index,
            SampleOutcome.DISCARDED,
            "",
            "",
            "",
            "",
            ("stopped_during_call", stop.value),
            elapsed,
        )

    # {
    #   "責務": "取消し・期限・epoch変化のいずれかが起きたかを判定し、停止理由を返す",
    #   "処理": [
    #     "取消し信号を読み、未知の値は拒否する",
    #     "経過時間が上限に達していればTIMEOUTとする",
    #     "開始時と現在のepochが異なればEPOCH_CHANGEDとする"
    #   ],
    #   "引数": {"start": "開始時刻（ミリ秒）", "epoch_at_start": "開始時のaction epoch"},
    #   "戻り値": {"reason": "停止理由。停止しない場合はNone"}
    # }
    def _check_stop(self, start: float, epoch_at_start: object) -> StopReason | None:
        signal = self._cancel()
        if signal is not None:
            if signal not in CANCEL_REASONS:
                raise ValueError(f"未知の取消し信号です: {signal!r}")
            return CANCEL_TO_STOP_REASON[signal]
        if self._clock() - start >= self._limits.max_total_ms:
            return StopReason.TIMEOUT
        if self._epoch() != epoch_at_start:
            return StopReason.EPOCH_CHANGED
        return None

    # {
    #   "責務": "Providerを1回呼び、例外を握りつぶさず呼出しの成否を返す",
    #   "処理": ["文脈と番号を渡して呼び出す", "例外は型名だけを残して失敗として返す"],
    #   "引数": {"index": "呼出し番号"},
    #   "戻り値": {"output": "判断元の未検証の出力（失敗時はNone）", "error": "例外の型名（成功時は空文字）"}
    # }
    def _call_provider(self, index: int) -> tuple[object | None, str]:
        try:
            return self._provider(self._context, index), ""
        except Exception as exc:  # 判断元の失敗は記録して、このsampleだけを拒否する。
            return None, type(exc).__name__

    # {
    #   "責務": "1件の判断出力をVerifierで検査し、集約へ渡すかどうかの記録を作る",
    #   "処理": [
    #     "呼出しの失敗は拒否の記録にする",
    #     "Verifierで形式・候補・snapshot・理由の矛盾を検査する",
    #     "REJECTの根拠と、候補・snapshotの二重確認に失敗したものを拒否する",
    #     "残りは状態をそのまま付けて受理する"
    #   ],
    #   "引数": {
    #     "index": "呼出し番号",
    #     "output": "判断元の未検証の出力",
    #     "error": "呼出しの例外型名",
    #     "elapsed": "呼出しに要した時間（ミリ秒）"
    #   },
    #   "戻り値": {"record": "このsampleの要約"}
    # }
    def _judge(
        self, index: int, output: object | None, error: str, elapsed: float
    ) -> SampleRecord:
        if error:
            return SampleRecord(
                index,
                SampleOutcome.REJECTED,
                "",
                "",
                "",
                "",
                ("provider_error", error),
                elapsed,
            )
        allowed = self._context.allowed_action_ids
        result = self._verifier.verify(
            output,
            self._context,
            self._observation,
            evaluator_allowed_action_ids=allowed,
        )
        codes = {item.check for item in result.evidence if item.severity == "reject"}
        if result.snapshot_id != self._context.snapshot_id:
            codes.add("snapshot_binding")
        if result.action_id and result.action_id not in allowed:
            codes.add("candidate_outside_allowed")
        outcome = (
            SampleOutcome.REJECTED
            if result.status is ReliabilityStatus.REJECT or codes
            else SampleOutcome.ACCEPTED
        )
        return SampleRecord(
            index,
            outcome,
            result.provider,
            result.assessment_id,
            result.action_id,
            result.status.value,
            tuple(sorted(codes)),
            elapsed,
        )

    # {
    #   "責務": "停止理由と記録を結果へまとめ、経過時間を確定する",
    #   "処理": ["現在時刻から経過時間を求める", "記録を不変の結果へ詰める"],
    #   "引数": {
    #     "reason": "停止理由",
    #     "start": "開始時刻（ミリ秒）",
    #     "calls": "Provider呼出し回数",
    #     "records": "sampleの記録一覧"
    #   },
    #   "戻り値": {"result": "サンプリングの結果"}
    # }
    def _finish(
        self,
        reason: StopReason,
        start: float,
        calls: int,
        records: Sequence[SampleRecord],
    ) -> SamplingResult:
        return SamplingResult(
            stop_reason=reason,
            snapshot_id=self._context.snapshot_id,
            allowed_action_ids=tuple(self._context.allowed_action_ids),
            records=tuple(records),
            calls_made=calls,
            elapsed_ms=self._clock() - start,
        )


# {
#   "責務": "整数の上限値を型と範囲で検査し、違反をValueErrorにする",
#   "処理": ["boolを除く整数であることを確かめる", "下限と上限の範囲を確かめる"],
#   "引数": {"name": "検査する項目名", "value": "値", "low": "下限", "high": "上限"},
#   "戻り値": []
# }
def _require_int_range(name: str, value: object, low: int, high: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} は整数にしてください")
    if not low <= value <= high:
        raise ValueError(f"{name} は{low}以上{high}以下にしてください")
