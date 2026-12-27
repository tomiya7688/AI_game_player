"""実観測と判断結果からUnknownnessMonitor用の根拠を作り、Live Sessionの未知判定を1 Frameずつ更新する（Issue #497）。

Monitorは入力の可否を決めない。結果はJournalと`last_live_unknownness`へ残すだけで、
既存の未知ゲート（`DecisionPipeline._evaluate_unknownness`）や Safety・Verifier は変更しない。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from math import isfinite

from ai_game_player.decision_context import CandidateDecisionContext, DecisionContext
from ai_game_player.knowledge_projection import KnowledgeProjection
from ai_game_player.models import ScreenObservation
from ai_game_player.unknownness import (
    UnknownnessEvidence,
    UnknownnessMonitor,
    UnknownnessResult,
    UnknownnessScope,
    UnknownnessType,
)

LIVE_UNKNOWNNESS_SCHEMA = "unknownness.result/v1"
DEFAULT_MAX_EVIDENCE = 32
DEFAULT_MAX_SAMPLE_GAP_SECONDS = 120.0


# {
#   "責務": "LiveUnknownnessAvailability: 1 Frameの未知判定が実際に評価されたかを区別する",
#   "フィールド": {
#     "assessed": "今回のFrameを評価した",
#     "reused": "同じFrameと世代の再送。前回の結果を流用し、Monitorは更新しない",
#     "not_assessed": "根拠が無い、または判断文脈が無いため評価していない。未知なしとは扱わない"
#   }
# }
class LiveUnknownnessAvailability(str, Enum):
    ASSESSED = "assessed"
    REUSED = "reused"
    NOT_ASSESSED = "not_assessed"


# {
#   "責務": "LiveUnknownnessSnapshot: 1 Frameの未知判定結果と、その根拠の出所を保持する",
#   "フィールド": {
#     "result": "UnknownnessMonitorの結果。評価していない場合はNone",
#     "availability": "評価・再利用・未評価の区別",
#     "source_generation": "観測元の世代。取得できない場合はNone",
#     "evidence_refs": "今回使った根拠のsignal ID（上限あり）",
#     "reason": "未評価・上限超過などの理由を示す短い識別子"
#   }
# }
@dataclass(frozen=True)
class LiveUnknownnessSnapshot:
    result: UnknownnessResult | None
    availability: LiveUnknownnessAvailability
    source_generation: int | None
    evidence_refs: tuple[str, ...]
    reason: str

    # {
    #   "責務": "journal_payload: Event Journalへ保存する範囲（scope・risk・出所・世代）だけを辞書にする",
    #   "処理": ["評価済みなら瞬間・持続の判定、scope、瞬間と持続の型の和集合、根拠の出所を入れる", "未評価なら理由だけ入れる"],
    #   "引数": [],
    #   "戻り値": {"dict[str, object]": "unknownness.result/v1形式。説明文と数値の詳細は含めない"}
    # }
    def journal_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "schema": LIVE_UNKNOWNNESS_SCHEMA,
            "availability": self.availability.value,
            "source_generation": self.source_generation,
            "reason": self.reason,
        }
        if self.result is None:
            return payload
        sources = sorted(
            {
                item.source
                for assessment in self.result.scopes
                for item in assessment.evidence
            }
        )
        types = {*self.result.persistent_types, *self.result.instant_types}
        payload.update(
            {
                "instant_unknown": self.result.instant_unknown,
                "persistent_unknown": self.result.persistent_unknown,
                "instant_scopes": [value.value for value in self.result.instant_scopes],
                "persistent_scopes": [
                    value.value for value in self.result.persistent_scopes
                ],
                "types": [value.value for value in UnknownnessType if value in types],
                "sources": sources,
            }
        )
        return payload


# {
#   "責務": "LiveUnknownnessAdapter: Session内の1個のMonitorへ、判断ごとの実根拠を1回だけ渡す",
#   "フィールド": {
#     "monitor": "scopeごとの時間平滑化を持つUnknownnessMonitor（Sessionごとに1個）",
#     "max_evidence": "1 Frameに渡す根拠の上限",
#     "max_sample_gap_seconds": "この秒数を超えて観測が途切れたら平滑化の状態を捨てる",
#     "_clock": "monotonic時刻の取得関数",
#     "_last_key": "直前に処理したFrameと世代の組。同じ組の再送を二重評価しないため",
#     "_last_snapshot": "直前のFrameの結果。再送時に返す",
#     "_epoch・_scene_ref・_source・_last_evaluated": "平滑化を区切る世代・Scene・観測元（識別子と世代）・直前にMonitorで評価した時刻"
#   }
# }
class LiveUnknownnessAdapter:
    # {
    #   "責務": "__init__: Monitorと区切りの状態を初期化する",
    #   "処理": ["上限と途切れの秒数を検証する", "Monitorを用意する（未指定なら既定の閾値）", "区切りの状態を空にする"],
    #   "引数": {
    #     "monitor": "既存のMonitor。Noneなら既定値で作る",
    #     "clock": "monotonic時刻の取得関数",
    #     "max_sample_gap_seconds": "履歴を捨てる途切れの秒数",
    #     "max_evidence": "1 Frameの根拠の上限"
    #   },
    #   "戻り値": [],
    #   "エラー": {"ValueError": "途切れの秒数が有限の正数でない、または根拠の上限が1未満の場合"}
    # }
    def __init__(
        self,
        monitor: UnknownnessMonitor | None = None,
        clock: Callable[[], float] = time.monotonic,
        max_sample_gap_seconds: float = DEFAULT_MAX_SAMPLE_GAP_SECONDS,
        max_evidence: int = DEFAULT_MAX_EVIDENCE,
    ) -> None:
        if not (isfinite(max_sample_gap_seconds) and max_sample_gap_seconds > 0):
            raise ValueError("max sample gap must be positive and finite")
        if type(max_evidence) is not int or max_evidence < 1:
            raise ValueError("max evidence must be a positive integer")
        self.monitor = monitor if monitor is not None else UnknownnessMonitor()
        self.max_evidence = max_evidence
        self.max_sample_gap_seconds = float(max_sample_gap_seconds)
        self._clock = clock
        self._last_key: tuple[str, str, int, int] | None = None
        self._last_snapshot: LiveUnknownnessSnapshot | None = None
        self._epoch: int | None = None
        self._scene_ref: str | None = None
        self._source: tuple[str, int] | None = None
        self._last_evaluated: float | None = None

    # {
    #   "責務": "observe: 1つのfresh観測について未知判定を1回だけ行い、結果を返す",
    #   "処理": [
    #     "観測のcapture_metadataからFrame ID・観測元識別子・観測元世代を取る。無ければ評価せず未評価で返す",
    #     "同じFrame・同じ世代の再送は前回の結果を再利用し、Monitorを呼ばない",
    #     "世代・Scene・観測元が変わった、または最後の評価から途切れた場合はMonitorの履歴を初期化する",
    #     "判断文脈が無い場合は未評価で返し、未知なしとは扱わない",
    #     "根拠を作り、上限まで切ってMonitor.evaluateを1回呼ぶ"
    #   ],
    #   "引数": {
    #     "observation": "判断に使った実観測",
    #     "evaluation": "判断結果の文脈。無い場合はNone",
    #     "knowledge": "知識の投影。現在は根拠を作らないため未使用（Knowledge scopeは未接続）",
    #     "epoch": "実行世代（停止・再開で変わる）",
    #     "scene_ref": "画面の識別子。変わると履歴を区切る"
    #   },
    #   "戻り値": {"LiveUnknownnessSnapshot": "今回のFrameの結果、または再利用した前回の結果"},
    #   "エラー": {
    #     "ValueError": "世代・時刻・Scene識別子が不正な場合",
    #     "Exception": "Monitorの例外はそのまま送出し、呼び出し元（Pipeline）が記録して実行を続ける"
    #   }
    # }
    def observe(
        self,
        *,
        observation: ScreenObservation,
        evaluation: DecisionContext | None,
        knowledge: KnowledgeProjection | None,
        epoch: int,
        scene_ref: str | None,
    ) -> LiveUnknownnessSnapshot:
        if type(epoch) is not int or epoch < 0:
            raise ValueError("epoch must be a non-negative integer")
        reference = _capture_reference(observation)
        if reference is None:
            return self._remember(
                None,
                LiveUnknownnessSnapshot(
                    None,
                    LiveUnknownnessAvailability.NOT_ASSESSED,
                    None,
                    (),
                    "capture_metadata_unavailable",
                ),
            )
        frame_id, source_id, source_generation = reference
        key = (frame_id, source_id, source_generation, epoch)
        if key == self._last_key and self._last_snapshot is not None:
            return replace(
                self._last_snapshot,
                availability=LiveUnknownnessAvailability.REUSED,
            )
        now = self._clock()
        if not isfinite(now):
            raise ValueError("monotonic clock must be finite")
        scene = (scene_ref or "").strip() or None
        self._reset_if_discontinuous(epoch, scene, (source_id, source_generation), now)
        if evaluation is None:
            snapshot = LiveUnknownnessSnapshot(
                None,
                LiveUnknownnessAvailability.NOT_ASSESSED,
                source_generation,
                (),
                "decision_context_unavailable",
            )
            return self._remember(key, snapshot)
        evidence, reason = build_live_evidence(evaluation, self.max_evidence)
        if not evidence:
            snapshot = LiveUnknownnessSnapshot(
                None,
                LiveUnknownnessAvailability.NOT_ASSESSED,
                source_generation,
                (),
                reason,
            )
            return self._remember(key, snapshot)
        result = self.monitor.evaluate(f"{frame_id}#{epoch}", evidence)
        # 途切れは評価できた時刻から測る。未評価の観測が続いても古い平滑化を延命しない
        self._last_evaluated = now
        snapshot = LiveUnknownnessSnapshot(
            result,
            LiveUnknownnessAvailability.ASSESSED,
            source_generation,
            tuple(item.signal_id for item in evidence),
            reason,
        )
        return self._remember(key, snapshot)

    # {
    #   "責務": "_reset_if_discontinuous: 世代・Scene・観測元が変わった、または途切れた時にMonitorの平滑化を初期化する",
    #   "処理": ["区切りの条件を確かめ、1つでも当てはまればMonitor.resetを呼ぶ", "今回の区切りの値を記録する。評価時刻は評価した側が更新する"],
    #   "引数": {"epoch": "実行世代", "scene": "Scene識別子。無ければNone", "source": "観測元の識別子と世代", "now": "今回のmonotonic時刻"},
    #   "戻り値": []
    # }
    def _reset_if_discontinuous(
        self,
        epoch: int,
        scene: str | None,
        source: tuple[str, int],
        now: float,
    ) -> None:
        last_evaluated = self._last_evaluated
        discontinuous = (
            epoch != self._epoch
            or scene != self._scene_ref
            or source != self._source
            or last_evaluated is None
            or now < last_evaluated
            or now - last_evaluated > self.max_sample_gap_seconds
        )
        if discontinuous:
            self.monitor.reset()
            self._last_evaluated = None
        self._epoch = epoch
        self._scene_ref = scene
        self._source = source

    # {
    #   "責務": "_remember: 今回のFrameの結果を、同じFrameの再送を見分けるために保持する",
    #   "処理": ["Frameの鍵があれば直前の鍵と結果を置き換える", "鍵が無い場合は再送判定を解除する"],
    #   "引数": {"key": "Frame ID・観測元識別子・観測元世代・実行世代の組。無ければNone", "snapshot": "今回の結果"},
    #   "戻り値": {"LiveUnknownnessSnapshot": "引数と同じ結果"}
    # }
    def _remember(
        self,
        key: tuple[str, str, int, int] | None,
        snapshot: LiveUnknownnessSnapshot,
    ) -> LiveUnknownnessSnapshot:
        self._last_key = key
        self._last_snapshot = snapshot if key is not None else None
        return snapshot


# {
#   "責務": "_capture_reference: 実観測のcapture_metadataからFrame ID・観測元識別子・観測元世代を取り出す",
#   "処理": ["metadataが辞書か確かめる", "Frame IDが空でない文字列か確かめる", "観測元世代が0以上の整数か確かめる", "観測元識別子は文字列でなければ空文字にする"],
#   "引数": {"observation": "判断に使った実観測"},
#   "戻り値": {"tuple[str, str, int] | None": "Frame ID・観測元識別子・観測元世代。取得できない場合はNone"}
# }
def _capture_reference(
    observation: ScreenObservation,
) -> tuple[str, str, int] | None:
    metadata = observation.features.get("capture_metadata")
    if not isinstance(metadata, dict):
        return None
    frame_id = metadata.get("frame_id")
    generation = metadata.get("source_generation")
    if not isinstance(frame_id, str) or not frame_id.strip():
        return None
    if type(generation) is not int or generation < 0:
        return None
    source_id = metadata.get("source_id")
    return frame_id, source_id if isinstance(source_id, str) else "", generation


# {
#   "責務": "build_live_evidence: 判断文脈から、実在する信号だけを不確かさの根拠へ変換する",
#   "処理": [
#     "候補の認識確信度が有限な値のものだけ、1 - 確信度を認識の不確かさにする",
#     "同じ表示名の候補は独立した一票とみなさず、最大の不確かさ1件に集約する",
#     "評価器の結論が割れた候補をEVALUATOR_DISAGREEMENTの根拠にする",
#     "割れた候補が無く、2件以上の評価を比べた候補があれば、持続を解除できるscore 0の根拠を1件作る。評価していない場合は作らない",
#     "上限を超える場合はscopeごとに交互に残し、理由に切り捨てと未評価になったscopeを書く"
#   ],
#   "引数": {"evaluation": "判断結果の文脈", "max_evidence": "根拠の上限"},
#   "戻り値": {"tuple[tuple[UnknownnessEvidence, ...], str]": "根拠と理由。根拠が無い場合は空のtupleと理由"},
#   "エラー": {"ValueError": "根拠の上限が1未満の場合"}
# }
def build_live_evidence(
    evaluation: DecisionContext, max_evidence: int
) -> tuple[tuple[UnknownnessEvidence, ...], str]:
    if type(max_evidence) is not int or max_evidence < 1:
        raise ValueError("max evidence must be a positive integer")
    recognition: dict[str, float] = {}
    conflicts: set[str] = set()
    for candidate in evaluation.candidates:
        _collect_candidate(candidate, recognition, conflicts)
    evidence: list[UnknownnessEvidence] = []
    for index, group in enumerate(sorted(recognition)):
        evidence.append(
            UnknownnessEvidence(
                f"recognition:{index}",
                UnknownnessType.LOW_RECOGNITION_CONFIDENCE,
                UnknownnessScope.PERCEPTUAL,
                recognition[group],
                1.0,
                1.0,
                "live_recognition",
                "候補の認識確信度から算出した不確かさ（同じ表示名は1票に集約）",
            )
        )
    for action_id in sorted(conflicts):
        evidence.append(
            UnknownnessEvidence(
                f"conflict:{action_id}",
                UnknownnessType.EVALUATOR_DISAGREEMENT,
                UnknownnessScope.ACTION,
                1.0,
                1.0,
                1.0,
                "candidate_evaluators",
                "独立した候補評価器の結論が割れた候補",
            )
        )
    # fusionの不一致判定は2件以上の評価を比べた時だけ意味を持つ。解消を解除回数に数えられるようにする
    if not conflicts and any(
        len(candidate.evaluations) >= 2 for candidate in evaluation.candidates
    ):
        evidence.append(
            UnknownnessEvidence(
                "agreement:candidates",
                UnknownnessType.EVALUATOR_DISAGREEMENT,
                UnknownnessScope.ACTION,
                0.0,
                1.0,
                1.0,
                "candidate_evaluators",
                "候補評価器を比べて結論の不一致が無かった",
            )
        )
    reason = "evidence_from_decision_context"
    if not evidence:
        return (), "no_usable_recognition_or_conflict_signal"
    if len(evidence) > max_evidence:
        kept = _take_per_scope(evidence, max_evidence)
        dropped = {item.scope for item in evidence} - {item.scope for item in kept}
        reason = "evidence_truncated"
        if dropped:
            names = ",".join(sorted(scope.value for scope in dropped))
            reason = f"{reason}:unassessed={names}"
        evidence = kept
    return tuple(evidence), reason


# {
#   "責務": "_take_per_scope: 1つのscopeが枠を使い切らないように、scopeを交互に選んで上限まで残す",
#   "処理": ["scopeごとの列に分ける", "各scopeから順に1件ずつ、上限に達するまで取る"],
#   "引数": {"evidence": "切り捨て前の根拠", "limit": "残す件数"},
#   "戻り値": {"list[UnknownnessEvidence]": "上限以内の根拠"}
# }
def _take_per_scope(
    evidence: list[UnknownnessEvidence], limit: int
) -> list[UnknownnessEvidence]:
    queues: dict[UnknownnessScope, list[UnknownnessEvidence]] = {}
    for item in evidence:
        queues.setdefault(item.scope, []).append(item)
    kept: list[UnknownnessEvidence] = []
    for rank in range(max(map(len, queues.values()), default=0)):
        for queue in queues.values():
            if rank < len(queue) and len(kept) < limit:
                kept.append(queue[rank])
    return kept


# {
#   "責務": "_collect_candidate: 1候補から認識確信度と評価器の不一致を集める",
#   "処理": ["確信度が有限で0から1の範囲なら、表示名ごとの最大の不確かさを更新する", "評価器の不一致があれば行動IDを集める"],
#   "引数": {"candidate": "判断文脈の1候補", "recognition": "表示名ごとの最大の不確かさ（更新する）", "conflicts": "不一致の行動ID集合（更新する）"},
#   "戻り値": []
# }
def _collect_candidate(
    candidate: CandidateDecisionContext,
    recognition: dict[str, float],
    conflicts: set[str],
) -> None:
    confidence = candidate.recognition_confidence
    if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
        value = float(confidence)
        if isfinite(value) and 0.0 <= value <= 1.0:
            group = (
                candidate.label.strip().casefold() or f"action:{candidate.action_id}"
            )
            score = 1.0 - value
            recognition[group] = max(recognition.get(group, 0.0), score)
    if candidate.evaluator_conflict:
        conflicts.add(candidate.action_id)
