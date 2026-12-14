"""Explicit short Windows comparison, independent of the required 600s campaign."""

import argparse
from dataclasses import asdict
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import statistics
import subprocess
import time

from ai_game_player.event_journal import EventJournal
from ai_game_player.decision_orchestrator import DecisionOrchestrator
from ai_game_player.decision_withheld import DecisionDisposition
from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.game_2048_board import (
    MINIMUM_BOARD_CONFIDENCE,
    Game2048BoardRecognizer,
)
from ai_game_player.game_2048_adapter import ReferenceGame2048Adapter
from ai_game_player.ocr_recognizer import TesseractOcrRecognizer
from ai_game_player.observation_freshness import ObservationFreshness
from ai_game_player.planner_factory import wait_for_reference_2048_planner_ready
from ai_game_player.planning_outcome import PlanningOutcome
from ai_game_player.run_control import ExecutionCancelled
from ai_game_player.screen_capture import ScreenFrame
from tools.browser_probe_support import new_probe_directory, publish_validation_report
from tools.planning_comparison_source import source_fingerprint
from tools.planning_resource_monitor import PlanningResourceMonitor
from tools.planning_failure_header import OwnedGameFailureHeader
from tools.planning_score_evaluation import reread_score_header_label, reread_score_line
from tools.reference_game_2048_source import SOURCE_LOCK_PATH
from tools.run_2048_campaign import (
    ReferenceGame2048Episode,
    CAMPAIGN_PURPOSE,
    CAMPAIGN_OBSERVATION_TIMEOUT_SECONDS,
    SCREEN_READY_TIMEOUT_SECONDS,
)


# Explicit startup budget for the planner worker round trip. It is separate from (and does
# not consume) SCREEN_READY_TIMEOUT_SECONDS; the per-decision SearchBudget is never relaxed.
PLANNER_READY_TIMEOUT_SECONDS = 30.0
# 固定版2048の終了表示はdelay 1200msの後に800msかけて濃くなる。この時間を待てば描画は終わる。
GAME_OVER_FADE_SETTLE_SECONDS = 2.0
# 描画準備待ちの上限。初回観測の期限SCREEN_READY_TIMEOUT_SECONDSとは別枠で、それを消費しない。
PAGE_READY_TIMEOUT_SECONDS = 60.0
PAGE_READY_POLL_SECONDS = 0.25
# 連続してこの回数、描画済みと判定されたらreadyとする。
PAGE_READY_CONSECUTIVE_FRAMES = 2
# キャプチャ取得の失敗(capture_unavailable)が連続してこの回数続いたら、期限を待たずに打ち切る。
# 値8は poll 0.25秒で約2秒。WGCの起動直後の一時的な取得失敗は許容する。
PAGE_READY_CAPTURE_FAILURE_LIMIT = 8


# {
#   "責務": {"page_probe_for": "episodeのlauncherが持つ入力なしの描画probeを返す"},
#   "処理": ["launcher.probe_page_render（所有windowの生frame標本だけを見る）を探す", "無ければNoneを返す"],
#   "引数": {"episode": "比較episode"},
#   "戻り値": {"probe": "引数なしで状態dictを返す関数。使えない環境ではNone"}
# }
def page_probe_for(episode):
    probe = getattr(getattr(episode, "launcher", None), "probe_page_render", None)
    return probe if callable(probe) else None


# {
#   "責務": {"wait_for_comparison_page_ready": "初回観測の前に、描画準備を入力なしで待つ"},
#   "処理": [
#     "probeを一定間隔で呼び、probe直後の時刻を取る",
#     "capture_unavailableがPAGE_READY_CAPTURE_FAILURE_LIMIT回連続したらcapture_unavailableで戻る(期限を待たない)",
#     "描画済みがPAGE_READY_CONSECUTIVE_FRAMES回連続し、かつprobe直後の時刻が期限より前ならreadyで戻る",
#     "期限以上ならtimeoutで戻る(期限後に得た連続成功もtimeout)。観測の期限は消費せず、例外は出さない",
#     "それ以外は次のprobeまでpoll_seconds待つ"
#   ],
#   "引数": {
#     "probe": "引数なしで状態dictを返す関数",
#     "deadline_monotonic": "待ちの期限(monotonic秒)",
#     "clock": "時計関数(テスト用に差し替え可能)",
#     "sleep": "待ち関数(テスト用に差し替え可能)",
#     "poll_seconds": "確認間隔"
#   },
#   "戻り値": {"result": "status(ready/timeout/capture_unavailable)、wait_ms、probe(直近の描画状態。failure_typeを含む)を持つdict"}
# }
def wait_for_comparison_page_ready(
    probe,
    deadline_monotonic,
    *,
    clock=time.monotonic,
    sleep=time.sleep,
    poll_seconds=PAGE_READY_POLL_SECONDS,
):
    started = clock()
    streak = 0
    # capture_unavailableが連続した回数。別の状態を観測したら0に戻し、一時的な失敗だけを許容する。
    capture_failures = 0
    last = {"state": "not_probed"}
    while True:
        last = probe()
        # probe完了後の時刻。期限後に得た成功をreadyにしないための判定基準。
        now = clock()
        state = last.get("state")
        streak = streak + 1 if state == "rendered" else 0
        capture_failures = capture_failures + 1 if state == "capture_unavailable" else 0
        if capture_failures >= PAGE_READY_CAPTURE_FAILURE_LIMIT:
            status = "capture_unavailable"
            break
        if streak >= PAGE_READY_CONSECUTIVE_FRAMES and now < deadline_monotonic:
            status = "ready"
            break
        if now >= deadline_monotonic:
            status = "timeout"
            break
        sleep(poll_seconds)
    return {
        "status": status,
        "wait_ms": round((clock() - started) * 1000, 3),
        "probe": last,
    }


def planner_search_budget(episode):
    """The product Provider's own budget, or None when the episode has no planner."""
    provider = getattr(getattr(episode.pipeline, "engine", None), "provider", None)
    budget = getattr(provider, "search_budget", None)
    return budget if provider is not None and hasattr(provider, "planner") else None


def failure_header_bbox(frame, label_bbox=None):
    width = min(640, frame.width)
    center = frame.width / 2
    if isinstance(label_bbox, (list, tuple)) and len(label_bbox) == 4:
        center = label_bbox[0] + label_bbox[2] / 2
    left = max(0, min(frame.width - width, int(center - width / 2)))
    return [left, 0, width, min(240, frame.height)]


def preflight_failure_bbox(frame):
    """Bounded same-frame preview; original coordinates and any clipping stay explicit."""
    if (
        not isinstance(frame, ScreenFrame)
        or type(frame.width) is not int
        or type(frame.height) is not int
        or frame.width <= 0
        or frame.height <= 0
    ):
        return None
    width = min(640, frame.width)
    return [(frame.width - width) // 2, 0, width, min(640, frame.height)]


# {
#   責務: [capture_score_frame: 得点評価に使うframeを、終了表示のfade途中を避けて取得する]
#   処理: [終了episodeで盤面の確信度が下限未満なら、fadeの全長だけ待って新しい評価frameを1回だけ取り直す。
#     取り直しの条件は盤面画素だけで、OCR結果では選び直さない。確信度の下限は変えない]
#   引数: [episode: 比較episode, terminal: 画面で終局を確認済みならTrue]
#   戻り値: [tuple: (frameまたはNone, 取得診断。取り直した場合は最初のframeの確信度とhashを含む)]
# }
def capture_score_frame(episode, *, terminal=False):
    frame, diagnostic = episode.source.capture_evaluation_frame()
    if not terminal or frame is None:
        return frame, diagnostic
    board = Game2048BoardRecognizer().recognize(frame)
    confidence = board.confidence if board is not None else 0.0
    if confidence >= MINIMUM_BOARD_CONFIDENCE:
        return frame, diagnostic
    rejected = {
        "board_confidence": confidence,
        "frame_sha256": sha256(frame.bgra).hexdigest(),
        "settle_seconds": GAME_OVER_FADE_SETTLE_SECONDS,
    }
    time.sleep(GAME_OVER_FADE_SETTLE_SECONDS)
    frame, diagnostic = episode.source.capture_evaluation_frame()
    return frame, {**diagnostic, "unsettled_terminal_frame": rejected}


# {
#   責務: [evaluate_visible_score: 判断終了後の別captureから、SCOREラベル下の表示得点だけを読む]
#   処理: [終了episodeはfade後のframeを使う。文書OCR、ラベル下の数字行、必要時だけ盤面基準のラベル探索を順に行う。
#     読めなければ値をNoneのまま返し、推定しない。frameはSource/Plannerへ戻さない]
#   引数: [episode: 比較episode, ocr: 比較用OCR, failure_header: 失敗時の診断出力, terminal: 画面で終局を確認済みならTrue]
#   戻り値: [dict: 得点・確信度・試行診断]
# }
def evaluate_visible_score(episode, ocr, *, failure_header=None, terminal=False):
    """Post-decision evaluation only. Never write this OCR frame back to Source/Planner."""
    frame, capture_diagnostic = capture_score_frame(episode, terminal=terminal)
    if frame is None:
        return {
            "value": None,
            "confidence": 0.0,
            "capture": capture_diagnostic,
            "attempts": [],
        }
    observation = FrameAnalyzer(ocr).analyze(frame, "comparison_score_evaluation")
    adapted, _ = ReferenceGame2048Adapter().adapt(frame, observation)
    game = adapted.features["game_2048"]
    attempts = [
        {
            "profile": "document",
            "value": game.get("score"),
            "confidence": game.get("score_confidence"),
        }
    ]
    # Require the labelled numeric line even when a legacy whole-page parser guessed a number.
    reread, diagnostic = reread_score_line(frame, observation, ocr)
    if (
        reread is None
        and diagnostic["status"] == "score_label_unavailable_or_ambiguous"
        and game.get("confidence", 0) >= 0.65
    ):
        label_observation, label_diagnostic = reread_score_header_label(
            frame, observation, game.get("board_bbox"), ocr
        )
        if label_observation is not None:
            reread, diagnostic = reread_score_line(frame, label_observation, ocr)
        diagnostic["label_search"] = label_diagnostic
    game = {"score": None, "score_confidence": 0.0}
    if reread is not None:
        adapted, _ = ReferenceGame2048Adapter().adapt(frame, reread)
        game = adapted.features["game_2048"]
    attempts.append(
        {
            "profile": "single_numeric_line",
            **diagnostic,
            "value": game.get("score"),
            "confidence": game.get("score_confidence"),
        }
    )
    result = {
        "value": game.get("score"),
        "confidence": game.get("score_confidence"),
        "frame_sha256": sha256(frame.bgra).hexdigest(),
        "reference": "post-decision screenshot OCR only",
        "attempts": attempts,
        "capture": capture_diagnostic,
    }
    if failure_header is not None and (
        type(result["value"]) is not int or not 0.65 <= result["confidence"] <= 1
    ):
        label_bbox = diagnostic.get("label_search", {}).get("crop_bbox")
        result["failure_header"] = failure_header.emit(
            episode,
            failed=True,
            frame=frame,
            crop_bbox=failure_header_bbox(frame, label_bbox),
            capture_diagnostics=capture_diagnostic,
        )
        result["failure_header"]["original_ocr_crop_bbox"] = label_bbox
    return result


def observed_board(episode):
    observation = getattr(episode.source, "latest_observation", None)
    board = getattr(observation, "features", {}).get("game_2048", {}).get("board")
    if (
        not isinstance(board, (list, tuple))
        or len(board) != 4
        or any(
            not isinstance(row, (list, tuple))
            or len(row) != 4
            or any(type(cell) is not int for cell in row)
            for row in board
        )
    ):
        return None
    return tuple(tuple(row) for row in board)


# {
#   責務: [
#     run_episode: 1 providerの所有window実入力episodeを実行し、判断・入力・score OCR・Stop/旧世代probeの結果を返す
#   ]
#   処理: [
#     0: 初期観測の前に、入力なしの描画準備待ち(PAGE_READY_TIMEOUT_SECONDS)を全providerで行い、page_readyを記録する
#     1: 起動・前処理parity・初期観測を確認する
#     2: 判断loopをmax_steps回まで回す。deadline_monotonic到達後は新しい判断を始めずwall_budget_reachedで止める(#795)
#     3: 全判断後に別captureでscore OCR(終局時は終了表示のfade後のframe)とStop/旧世代probeを行う
#   ]
#   引数: [
#     provider: cycling/baseline/planner
#     seed: テスト用seed
#     max_steps: 判断attempt上限
#     cache: ゲームキャッシュdir
#     output: 出力dir
#     deadline_monotonic: 任意。time.monotonic()基準の判断開始期限。Noneなら従来の短枠動作
#   ]
#   戻り値: [
#     dict: episode結果(stop_reason: terminal/wall_budget_reached/attempt_cap_reached)
#   ]
# }
def run_episode(
    provider,
    seed,
    max_steps,
    cache,
    output,
    *,
    save_failure_evidence=False,
    save_browser_diagnostics=False,
    save_heartbeat_diagnostics=False,
    deadline_monotonic=None,
):
    monitor = None
    episode = None
    journal = None
    result = {
        "provider": provider,
        "seed": seed,
        "max_steps": max_steps,
        "actions": 0,
        "attempts": 0,
        "holds": 0,
        "attempt_records": [],
        "attempt_profile": "bounded_decisions_with_fresh_abstention",
        "invalid_actions": 0,
        "board_changes": 0,
        "policy_reobservations": 0,
        "fresh_input_captures": 0,
        "plans": [],
        "failure": None,
        "stopped_input_rejected": False,
        "stale_generation_rejected": False,
        "stop_reason": None,
    }
    latencies = []
    started = time.monotonic()
    failure_header = OwnedGameFailureHeader(
        enabled=save_failure_evidence, provider=provider, seed=seed
    )
    phase = "resource_initialization"
    try:
        monitor = PlanningResourceMonitor().start()
        phase = "game_initialization"
        output.mkdir(parents=True, exist_ok=True)
        journal = EventJournal(output / "events.db")
        episode = ReferenceGame2048Episode(
            1,
            cache,
            output,
            None,
            None,
            save_failure_evidence,
            decision_provider=provider,
            planner_conditional=provider == "planner",
            planning_settle_ms=1000,
            native_preprocessing=True,
            wgc_timeout_ms=250,
            comparison_preflight=True,
            save_browser_diagnostics=save_browser_diagnostics,
            save_heartbeat_diagnostics=save_heartbeat_diagnostics,
            test_seed=seed,
            event_journal=journal,
        )
        preflight_token = episode.pipeline.controller.rearm_token
        result["frame_preprocessing_profile"] = getattr(
            episode.source, "frame_preprocessing_profile", "unknown"
        )
        result["seed_fixture"] = episode.launcher.server.test_seed_metadata
        # 描画準備は全providerで同じ位置に置く。初回観測の期限(45秒)を消費させない。
        phase = "page_readiness"
        result["page_ready"] = {"status": "pending"}
        page_probe = page_probe_for(episode)
        result["page_ready"] = (
            wait_for_comparison_page_ready(
                page_probe, time.monotonic() + PAGE_READY_TIMEOUT_SECONDS
            )
            if page_probe is not None
            else {"status": "not_applicable", "wait_ms": 0.0}
        )
        if result["page_ready"]["status"] == "timeout":
            raise RuntimeError("comparison page readiness deadline expired")
        if result["page_ready"]["status"] == "capture_unavailable":
            # キャプチャ取得の連続失敗。timeout(描画が来ない)とは文言を分けて原因を残す。
            raise RuntimeError("comparison page readiness capture unavailable")
        phase = "planner_readiness"
        budget = planner_search_budget(episode) if provider == "planner" else None
        if budget is None:
            result["planner_readiness"] = {"status": "not_applicable"}
        else:
            # Wait for the machine to settle (browser render, scanners, other jobs) with
            # the same budget as the decisions; the gate never sends input.
            result["planner_readiness"] = {"status": "pending"}
            result["planner_readiness"] = wait_for_reference_2048_planner_ready(
                budget, time.monotonic() + PLANNER_READY_TIMEOUT_SECONDS
            )
        phase = "initial_observation"
        ready_deadline = time.monotonic() + SCREEN_READY_TIMEOUT_SECONDS
        state = episode.capture_preflight(
            expected_rearm_token=preflight_token,
            deadline_monotonic=ready_deadline,
        )
        result["initial_max_tile"] = state.max_tile
        phase = "preprocessing_validation"
        result["preprocessing_attempts"] = []
        for attempt in range(3):
            parity = episode.validate_preprocessing()
            result["preprocessing_validation"] = parity
            result["preprocessing_attempts"].append(parity)
            if parity["match"] or not (
                parity.get("semantic_available") == [False, False]
                and parity.get("semantic_values_equal") is True
                and all(parity.get("primitive_fields_equal", {}).values())
                and parity.get("candidate_equal") is True
                and parity.get("baseline_values_equal") is True
            ):
                break
            remaining = ready_deadline - time.monotonic()
            if attempt == 2 or remaining <= 0:
                break
            # A new physical observation is required; do not relabel the cached unknown frame.
            episode.source.not_before = max(episode.source.not_before, time.monotonic())
            state = episode.capture_preflight(
                expected_rearm_token=preflight_token, deadline_monotonic=ready_deadline
            )
        if (
            not result["preprocessing_validation"]["match"]
            or time.monotonic() >= ready_deadline
        ):
            raise RuntimeError(
                "explicit native preprocessing inputs differ or remain unavailable within the ready deadline"
            )
        # Validation consumed time; plan from a newly accepted real frame without extending TTL.
        phase = "post_validation_observation"
        episode.source.not_before = max(episode.source.not_before, time.monotonic())
        state = episode.activate_preflight(
            expected_rearm_token=preflight_token,
            deadline_monotonic=ready_deadline,
        )
        if time.monotonic() >= ready_deadline:
            raise RuntimeError("comparison initial observation ready deadline expired")
        initial_token = preflight_token
        result["stop_reason"] = "attempt_cap_reached"
        for attempt_index in range(max_steps):
            episode.pipeline.controller.ensure_running(initial_token)
            if state.terminal:
                result["stop_reason"] = "terminal"
                break
            # 長枠比較: 期限後は新しい判断を始めない(実行中の判断は完了済み)。
            if (
                deadline_monotonic is not None
                and time.monotonic() >= deadline_monotonic
            ):
                result["stop_reason"] = "wall_budget_reached"
                break
            before = state
            began = time.monotonic_ns()
            phase = "decision_execution"
            if observed_board(episode) is None:
                raise RuntimeError("comparison typed board unavailable before decision")
            result["last_core_reason"] = None
            result["last_policy_reason_codes"] = []
            orchestrator = DecisionOrchestrator(episode.pipeline)
            decision_started_ns = time.monotonic_ns()
            result["attempts"] += 1
            try:
                outcome = orchestrator.run(execute=True, purpose=CAMPAIGN_PURPOSE)
            except Exception:
                elapsed_ms = (time.monotonic_ns() - decision_started_ns) / 1e6
                latencies.append(elapsed_ms)
                result["attempt_records"].append(
                    {
                        "index": attempt_index,
                        "outcome": "exception",
                        "elapsed_ms": elapsed_ms,
                        "core_reason": None,
                        "policy_reason_codes": [],
                        "completed_depth": None,
                        "counters": None,
                        "disposition": None,
                    }
                )
                raise
            returned_ns = time.monotonic_ns()
            result["decision_attempts"] = list(orchestrator.last_diagnostics)
            latencies.append((time.monotonic_ns() - began) / 1e6)
            planning = episode.pipeline.engine.provider
            plan = getattr(planning, "last_planning_result", None)
            policy = getattr(planning, "last_policy_decision", None)
            result["last_core_reason"] = plan.reason if plan is not None else None
            result["last_policy_reason_codes"] = (
                list(policy.reason_codes) if policy is not None else []
            )
            diagnostics = getattr(planning, "runtime_diagnostics", None)
            result["planning_runtime"] = (
                diagnostics() if callable(diagnostics) else None
            )
            try:
                worker_diagnostic = deepcopy(
                    (result["planning_runtime"] or {}).get("worker")
                )
            except Exception:
                worker_diagnostic = None
            counters = getattr(plan, "counters", None)
            attempt = {
                "index": attempt_index,
                "outcome": outcome.outcome.value
                if isinstance(outcome, DecisionDisposition)
                else "select",
                "elapsed_ms": (returned_ns - decision_started_ns) / 1e6,
                "core_reason": result["last_core_reason"],
                "policy_reason_codes": result["last_policy_reason_codes"],
                "completed_depth": getattr(plan, "completed_depth", None),
                "counters": asdict(counters) if counters is not None else None,
                "worker_diagnostic": worker_diagnostic,
                "disposition": outcome.to_dict()
                if isinstance(outcome, DecisionDisposition)
                else None,
            }
            result["attempt_records"].append(attempt)
            if isinstance(outcome, DecisionDisposition):
                result["withheld"] = outcome.to_dict()
                result["holds"] += 1
                episode.pipeline.controller.ensure_running(initial_token)
                if outcome.outcome is not PlanningOutcome.ABSTAIN:
                    raise RuntimeError(
                        "comparison stopped for a non-abstention disposition"
                    )
                if attempt_index + 1 < max_steps:
                    phase = "hold_fresh_observation"
                    previous = ObservationFreshness.from_observation(
                        episode.source.latest_observation
                    )
                    barrier_ns = time.monotonic_ns()
                    episode.source.not_before = max(
                        episode.source.not_before, barrier_ns / 1e9
                    )
                    state = episode.observe()
                    episode.pipeline.controller.ensure_running(initial_token)
                    fresh = ObservationFreshness.from_observation(
                        episode.source.latest_observation
                    )
                    if (
                        not fresh.is_newer_than(previous)
                        or fresh.captured_at_ns < barrier_ns
                    ):
                        raise RuntimeError("abstention requires a new physical frame")
                continue
            result["withheld"] = None
            if not outcome.executed:
                raise RuntimeError("comparison did not execute actual input")
            episode.source.not_before = time.monotonic() + 1
            result["actions"] += 1
            episode.pipeline.controller.ensure_running(initial_token)
            before_board = observed_board(episode)
            backend = getattr(
                getattr(episode.pipeline, "executor", None), "live_executor", None
            )
            attempt_timing = {
                "action_id": outcome.action_id,
                "decision_started_ns": decision_started_ns,
                "returned_ns": returned_ns,
                "dispatch_boundary_ns": getattr(
                    backend, "input_dispatch_started_at_ns", None
                ),
                "before_capture": dict(
                    getattr(episode.source, "latest_capture_diagnostics", {})
                ),
                "post_capture": None,
            }
            result["input_timings"] = [
                *result.get("input_timings", []),
                attempt_timing,
            ][-3:]
            phase = "post_input_observation"
            state = (
                episode.observe()
            )  # explicit receipt completion, including final/terminal action
            result["invalid_actions"] += int(state.signature == before.signature)
            after_board = observed_board(episode)
            attempt_timing["post_capture"] = dict(
                getattr(episode.source, "latest_capture_diagnostics", {})
            )
            result["board_changes"] += int(
                before_board is not None
                and after_board is not None
                and after_board != before_board
            )
            if plan is not None:
                result["planning_budget"] = asdict(planning.search_budget)
                result["fresh_input_captures"] += 1
                result["policy_reobservations"] += (
                    policy.observation_requests if policy is not None else 0
                )
                result["plans"].append(
                    {
                        "completed_depth": plan.completed_depth,
                        "continuation_semantics": getattr(
                            plan, "continuation_semantics", "one_step"
                        ),
                        "probability_semantics": plan.probability_semantics,
                        "global_risk_known": policy.global_risk_known,
                        "counters": asdict(plan.counters),
                    }
                )
        if state.terminal:
            # 最後の入力で終局した場合も、停止理由はterminalにする。
            result["stop_reason"] = "terminal"
        result.update(
            {
                "max_tile": state.max_tile,
                "terminal": state.terminal,
                "survival_steps": result["actions"],
            }
        )
        phase = "score_evaluation"
        ocr = TesseractOcrRecognizer.optional()
        if ocr is None:
            raise RuntimeError(
                "score evaluation requires the explicit comparison OCR dependency"
            )
        result["score_evaluation"] = evaluate_visible_score(
            episode, ocr, failure_header=failure_header, terminal=state.terminal
        )
        score_confidence = result["score_evaluation"].get("confidence")
        if (
            type(result["score_evaluation"]["value"]) is not int
            or not isinstance(score_confidence, (int, float))
            or isinstance(score_confidence, bool)
            or not 0.65 <= score_confidence <= 1
        ):
            raise RuntimeError(
                "post-decision visible score OCR is unavailable; do not claim score comparison"
            )
        records = episode.pipeline.load_execution_history()
        result["execution_history_count"] = len(records)
        phase = "stop_probe"
        episode.pipeline.controller.ensure_running(initial_token)
        token = episode.pipeline.controller.rearm_token
        episode.pipeline.controller.stop("comparison Stop probe")
        try:
            episode.pipeline.run_and_execute(expected_rearm_token=token)
        except ExecutionCancelled:
            result["stopped_input_rejected"] = True
        phase = "stale_generation_probe"
        episode.pipeline.controller.start()
        try:
            episode.pipeline.run_and_execute(expected_rearm_token=initial_token)
        except ExecutionCancelled:
            result["stale_generation_rejected"] = True
        if len(episode.pipeline.load_execution_history()) != len(records):
            raise AssertionError("Stop/stale probe executed input")
        # 長枠の期限到達で止まったepisodeは、1回以上の実入力があれば最小入力を満たすとする(他の検証は維持)。
        minimum_actions = (
            1 if result["stop_reason"] == "wall_budget_reached" else min(3, max_steps)
        )
        result["minimum_actual_input_met"] = result["actions"] >= minimum_actions
        if (
            not result["minimum_actual_input_met"]
            or result["board_changes"] < 1
            or not result["stopped_input_rejected"]
            or not result["stale_generation_rejected"]
        ):
            raise AssertionError(
                "comparison minimum actual input, observed board change or Stop/stale guard failed"
            )
    except Exception as error:
        failure_frame, failure_capture, failure_state = None, {}, {}
        if save_failure_evidence and phase in {
            "initial_observation",
            "preprocessing_validation",
            "post_validation_observation",
        }:
            snapshot = getattr(
                getattr(episode, "source", None), "failure_debug_snapshot", None
            )
            if callable(snapshot):
                try:
                    failure_frame, failure_capture, failure_state = snapshot()
                except Exception:
                    pass
        result["failure_observation"] = failure_state
        result["failure_header"] = failure_header.emit(
            episode,
            failed=True,
            frame=failure_frame,
            crop_bbox=preflight_failure_bbox(failure_frame),
            capture_diagnostics=failure_capture,
            diagnostic_scope="preflight_board"
            if failure_frame is not None
            else "header",
        )
        header = result["failure_header"]
        if isinstance(header, dict) and header.get("status") == "ready":
            # 相関記録へ渡す、既に出力済みのFrame/PNG digestだけ。
            try:
                episode._failure_header_digests = {
                    "frame_sha256": header.get("frame_sha256"),
                    "png_sha256": header.get("png_sha256"),
                }
            except Exception:
                pass
        collect = getattr(episode, "collect_failure_diagnostics", None)
        if callable(collect):
            score_header = result.get("score_evaluation", {}).get("failure_header", {})
            result["failure_diagnostics"] = collect(
                frame_preserved=result["failure_header"].get("status") == "ready"
                or score_header.get("status") == "ready"
            )
        planning = getattr(
            getattr(getattr(episode, "pipeline", None), "engine", None),
            "provider",
            None,
        )
        diagnostics = getattr(planning, "runtime_diagnostics", None)
        if callable(diagnostics):
            result["planning_runtime"] = diagnostics()
        diagnostic = getattr(error, "diagnostic", None)
        if phase == "planner_readiness" and isinstance(diagnostic, dict):
            result["planner_readiness"] = diagnostic
        result["failure_stage"] = phase
        result["failure"] = {"type": type(error).__name__, "message": str(error)[:2000]}
    finally:
        timing = getattr(getattr(episode, "source", None), "observation_timing", None)
        result["last_capture"] = dict(
            getattr(getattr(episode, "source", None), "latest_capture_diagnostics", {})
        )
        result["recent_captures"] = list(
            getattr(getattr(episode, "source", None), "recent_capture_diagnostics", [])
        )[-4:]
        result["observation_stage_ms"] = {
            stage: round(seconds * 1000, 3)
            for stage, seconds in getattr(timing, "stage_seconds", {}).items()
            if stage
            in {
                "capture",
                "frame_analysis",
                "board_adaptation",
                "observation_refresh",
                "retry_wait",
            }
        }
        if episode is not None:
            # close前に起動時間の要約を取る（明示診断時だけ。診断無効ならNone）。
            summary_reader = getattr(episode, "startup_summary", None)
            if callable(summary_reader):
                startup_summary = summary_reader()
                if startup_summary is not None:
                    result["startup_summary"] = startup_summary
            try:
                episode.close()
            except Exception as error:
                result["cleanup_failure"] = {
                    "type": type(error).__name__,
                    "message": str(error)[:1000],
                }
        if journal is not None:
            try:
                journal.close()
            except Exception as error:
                result["journal_cleanup_failure"] = {
                    "type": type(error).__name__,
                    "message": str(error)[:1000],
                }
        try:
            result["resources"] = monitor.close() if monitor is not None else None
        except Exception as error:
            result["resources"] = None
            result["resource_failure"] = {
                "type": type(error).__name__,
                "message": str(error)[:1000],
            }
    ordered = sorted(latencies)
    result["latency_ms"] = {
        "p50": statistics.median(ordered) if ordered else None,
        "p95": ordered[int((len(ordered) - 1) * 0.95)] if ordered else None,
        "samples": latencies,
    }
    result["wall_seconds"] = time.monotonic() - started
    result["invalid_action_rate"] = result["invalid_actions"] / max(
        1, result["actions"]
    )
    result["policy_reobserve_per_action"] = result["policy_reobservations"] / max(
        1, result["actions"]
    )
    result["hold_rate"] = result["holds"] / max(1, result["attempts"])
    result["all_attempts_held"] = (
        result["attempts"] > 0 and result["holds"] == result["attempts"]
    )
    result["nodes"] = sum(
        attempt["counters"]["nodes_visited"]
        for attempt in result["attempt_records"]
        if attempt["counters"] is not None
    )
    result["success"] = (
        result["failure"] is None
        and not result.get("cleanup_failure")
        and not result.get("resource_failure")
        and not result.get("journal_cleanup_failure")
    )
    return result


def comparison_summary(result):
    """Bounded operational diagnostics; exclude frames, profiles and environment."""

    def bounded(value, limit=256):
        return (
            str(value).split("\n", 1)[0].replace("\r", " ")[:limit]
            if value is not None
            else None
        )

    score = result.get("score_evaluation") or {}
    confidence = score.get("confidence")
    score_valid = (
        type(score.get("value")) is int
        and type(confidence) in (int, float)
        and 0.65 <= confidence <= 1
    )
    withheld = result.get("withheld") or {}
    failure = result.get("failure") or {}
    return {
        "event": "windows_planning_comparison_episode",
        "provider": bounded(result.get("provider"), 32),
        "seed": result.get("seed"),
        "success": result.get("success", False),
        "failure_stage": bounded(result.get("failure_stage"), 64),
        "failure_type": bounded(failure.get("type"), 64),
        "failure_message": bounded(failure.get("message"), 512),
        "cleanup_failure_type": bounded(
            (result.get("cleanup_failure") or {}).get("type"), 64
        ),
        "resource_failure_type": bounded(
            (result.get("resource_failure") or {}).get("type"), 64
        ),
        "journal_cleanup_failure_type": bounded(
            (result.get("journal_cleanup_failure") or {}).get("type"), 64
        ),
        "disposition": bounded(withheld.get("outcome"), 32),
        "reason_codes": [
            bounded(reason) for reason in withheld.get("reason_codes", ())[:8]
        ],
        "core_reason": bounded(result.get("last_core_reason")),
        "policy_reason_codes": [
            bounded(reason) for reason in result.get("last_policy_reason_codes", ())[:8]
        ],
        "confirmed_actual_actions": result.get("actions", 0),
        "decision_attempt_count": result.get("attempts", 0),
        "holds": result.get("holds", 0),
        "hold_rate": result.get("hold_rate"),
        "all_attempts_held": result.get("all_attempts_held", False),
        "attempt_profile": result.get("attempt_profile"),
        "planner_readiness": result.get("planner_readiness"),
        "attempt_records": result.get("attempt_records", [])[-60:],
        "latency_ms": result.get("latency_ms"),
        "resources": result.get("resources"),
        "nodes": result.get("nodes"),
        "nodes_scope": "latest received completed-checkpoint counters per outer attempt; unfinished or unreceived work is unobserved",
        "observed_board_changes": result.get("board_changes", 0),
        "frame_preprocessing_profile": result.get("frame_preprocessing_profile"),
        "preprocessing_validation": result.get("preprocessing_validation"),
        "preprocessing_attempts": result.get("preprocessing_attempts", [])[:3],
        "last_capture": result.get("last_capture"),
        "recent_captures": result.get("recent_captures", [])[-4:],
        "input_timings": result.get("input_timings", [])[-3:],
        "planning_runtime": result.get("planning_runtime"),
        "decision_attempts": result.get("decision_attempts", [])[-3:],
        "observation_stage_ms": result.get("observation_stage_ms"),
        "execution_history_count": result.get("execution_history_count"),
        "score_status": "verified_ocr" if score_valid else "unavailable",
        "score": score.get("value") if score_valid else None,
        "score_confidence": score.get("confidence"),
        "score_attempts": score.get("attempts", [])[:2],
        "failure_header": score.get("failure_header", result.get("failure_header")),
        "failure_observation": result.get("failure_observation"),
        "failure_diagnostics": result.get("failure_diagnostics"),
        "elapsed_seconds": result.get("wall_seconds"),
        "stop_probe": "rejected"
        if result.get("stopped_input_rejected")
        else "unverified",
        "stale_generation_probe": (
            "rejected" if result.get("stale_generation_rejected") else "unverified"
        ),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=479)
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument("--allow-live-input", action="store_true")
    parser.add_argument("--save-failure-evidence", action="store_true")
    parser.add_argument(
        "--cache-dir", type=Path, default=Path("build/reference_games/2048")
    )
    parser.add_argument(
        "--output", type=Path, default=Path("build/planning-comparison/windows")
    )
    parser.add_argument("--save-browser-diagnostics", action="store_true")
    parser.add_argument("--save-heartbeat-diagnostics", action="store_true")
    args = parser.parse_args(argv)
    if not args.allow_live_input:
        parser.error(
            "owned Windows input comparison requires explicit --allow-live-input"
        )
    if not 0 <= args.seed <= 0xFFFFFFFF or not 3 <= args.max_steps <= 60:
        parser.error("seed uint32 and steps3..60 required")
    if os.name != "nt":
        parser.error("this comparison requires actual Windows WGC/input")
    output = new_probe_directory(args.output)
    report = {
        "schema_version": 1,
        "git_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, encoding="utf-8"
        ).strip(),
        "harness_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "source_at_start": source_fingerprint(),
        "game_source_lock": json.loads(SOURCE_LOCK_PATH.read_text(encoding="utf-8")),
        "seed": args.seed,
        "failure_evidence_enabled": args.save_failure_evidence,
        "browser_failure_diagnostics_enabled": args.save_browser_diagnostics,
        "heartbeat_failure_diagnostics_enabled": args.save_heartbeat_diagnostics,
        "max_steps": args.max_steps,
        "profile": "short Windows comparison; independent of required 600s gate",
        "capture_profile": {
            "wgc_timeout_ms": 250,
            "timeout_behavior": "existing same-target GDI fallback; WGC session remains reusable",
            "default_campaign_wgc_timeout_ms": 2000,
            "observation_age_limit_seconds": CAMPAIGN_OBSERVATION_TIMEOUT_SECONDS,
        },
        "persistence_profile": "explicit EventJournal; same append-only path as ManagedSession",
        "frame_preprocessing_profile": "explicit native FAST_CV for all three providers; unavailable capability fails comparison; campaign default remains Python",
        "decision_state": "existing screenshot board recognizer only; post-decision score OCR never enters Source/Planner",
        "settle_ms": 1000,
        "baseline_profile": {"min_margin": 0, "min_recognition": 0.65},
        "planning_profile": {
            "conditional_opt_in": True,
            "global_world_risk": "unknown",
            "depth": 2,
            "nodes": 10000,
            "wall_time_ms": 400,
        },
        "episodes": [],
    }
    for provider in ("cycling", "baseline", "planner"):
        result = run_episode(
            provider,
            args.seed,
            args.max_steps,
            args.cache_dir,
            output / provider,
            save_failure_evidence=args.save_failure_evidence,
            save_browser_diagnostics=args.save_browser_diagnostics,
            save_heartbeat_diagnostics=args.save_heartbeat_diagnostics,
        )
        print(json.dumps(comparison_summary(result), ensure_ascii=True), flush=True)
        report["episodes"].append(result)
        report["success"] = len(report["episodes"]) == 3 and all(
            e["success"] for e in report["episodes"]
        )
        publish_validation_report(output / "report.json", report)
    report["source_at_end"] = source_fingerprint()
    report["source_consistent"] = report["source_at_start"] == report["source_at_end"]
    binaries = [
        episode.get("preprocessing_validation", {}).get("binary", {}).get("sha256")
        for episode in report["episodes"]
    ]
    report["native_binary_consistent"] = (
        len(binaries) == 3
        and all(isinstance(value, str) and len(value) == 64 for value in binaries)
        and len(set(binaries)) == 1
    )
    report["success"] = (
        report["success"]
        and report["source_consistent"]
        and report["native_binary_consistent"]
    )
    publish_validation_report(output / "report.json", report)
    print(output / "report.json")
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
