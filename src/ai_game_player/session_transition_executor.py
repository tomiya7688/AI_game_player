"""条件判定の行動（COMPLETE / STOP / RESTART_SESSION / RESTART_APP）を安全に実行する。

設計: doc/design/issue-386-transition-actions.md
順序は「入力の遮断、押下の解放、resourceの解放、process操作、対象の再検証、入力の許可」。
前の段階の完了を確認できない時は先へ進まず、入力を許可しない状態で止める。
"""

from __future__ import annotations

import contextlib
import math
import threading
import time
from collections.abc import Callable
from uuid import uuid4

from ai_game_player.condition_list_model import ConditionAction
from ai_game_player.session_transition_model import (
    InputGate,
    LaunchProfile,
    LaunchProfileStore,
    ProcessAdapter,
    ProcessRef,
    RestartBudget,
    SessionAdapter,
    TransitionJournal,
    TransitionResult,
    TransitionStatus,
    WindowAdapter,
    WindowRef,
    is_identifier,
)

# Journalへ記録するeventの種類。
TRANSITION_EVENT_TYPE = "session.transition"


# {
#   "責務": "_Abort: 遷移を途中で止める理由を運ぶ内部例外",
#   "フィールド": {"reason": "理由コード"}
# }
class _Abort(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# {
#   "責務": "_Run: 実行中の1回の遷移の状態を持つ",
#   "フィールド": {
#     "action": "要求された行動",
#     "rule_id": "要求元の規則の識別子",
#     "correlation_id": "Journalの記録を結ぶ識別子",
#     "phase": "現在の段階の名前（例外時の理由に使う）",
#     "deadline": "再起動の期限（clockの単位）",
#     "session_created": "新しいSessionを作り、失敗時に閉じる必要があるか",
#     "journal_ok": "記録が全て成功しているか"
#   }
# }
class _Run:
    def __init__(self, action: ConditionAction, rule_id: str) -> None:
        self.action = action
        self.rule_id = rule_id
        self.correlation_id = uuid4().hex
        self.phase = "requested"
        self.deadline = math.inf
        self.session_created = False
        self.journal_ok = True


# {
#   "責務": "TransitionExecutor: 条件の行動を、安全条件を守って1件ずつ実行する",
#   "フィールド": {
#     "_profile_id": "Session開始時に利用者が選んだprofileの識別子（条件判定からは受け取らない）",
#     "_attempts": "再起動を試みた時刻（予算の計算に使う）",
#     "_total_attempts": "再起動を試みた総数",
#     "_halted": "遷移に失敗し、利用者のresetまで再起動しない状態か",
#     "_cancelled": "利用者が停止を要求し、resetまで入力を許可しない状態か",
#     "_busy": "遷移の実行中を表す排他（再入と並行実行を拒否する）",
#     "_arm_gate": "入力の許可と停止要求を直列化する排他"
#   }
# }
class TransitionExecutor:
    # {
    #   "責務": "__init__: Adapterと対象profileと予算を受け取る",
    #   "処理": "profile_idを固定し、状態を初期化する。",
    #   "引数": "profile_id: 選択済みprofile, profiles: 保存先, input_gate: 入力, session: Session, processes: process操作, windows: window操作, journal: 記録先, budget: 再起動の予算, clock: 単調な時刻関数",
    #   "戻り値": []
    # }
    def __init__(
        self,
        *,
        profile_id: str,
        profiles: LaunchProfileStore,
        input_gate: InputGate,
        session: SessionAdapter,
        processes: ProcessAdapter,
        windows: WindowAdapter,
        journal: TransitionJournal,
        budget: RestartBudget | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._profile_id = profile_id
        self._profiles = profiles
        self._input = input_gate
        self._session = session
        self._processes = processes
        self._windows = windows
        self._journal = journal
        self._budget = budget or RestartBudget()
        self._clock = clock
        self._attempts: list[float] = []
        self._total_attempts = 0
        self._halted = False
        self._cancelled = False
        self._busy = threading.Lock()
        self._arm_gate = threading.Lock()

    @property
    def halted(self) -> bool:
        return self._halted

    # {
    #   "責務": "cancel: 利用者の停止要求を優先して入力を遮断する",
    #   "処理": "許可と直列化した上で停止を記録し、入力を遮断する。実行中の再起動は次の確認点で止まる。",
    #   "引数": [],
    #   "戻り値": "bool: 入力の遮断に成功すればTrue"
    # }
    def cancel(self) -> bool:
        with self._arm_gate:
            self._cancelled = True
            return self._disarm()

    # {
    #   "責務": "reset: 利用者の操作で停止と失敗の状態を解除する",
    #   "処理": "実行中は拒否する。再起動の予算は戻さない。",
    #   "引数": [],
    #   "戻り値": "bool: 解除できればTrue"
    # }
    def reset(self) -> bool:
        if not self._busy.acquire(blocking=False):
            return False
        try:
            with self._arm_gate:
                self._halted = False
                self._cancelled = False
            return True
        finally:
            self._busy.release()

    # {
    #   "責務": "execute: 条件判定の行動を実行する",
    #   "処理": "行動の列挙値と規則の識別子だけを受け取り、検証して排他の中で実行する。根拠の文字列やpathは受け取らない。",
    #   "引数": "action: 成立した行動（なければNone）, rule_id: 規則の識別子",
    #   "戻り値": "TransitionResult: 結果"
    # }
    def execute(
        self, action: ConditionAction | None, rule_id: str | None
    ) -> TransitionResult:
        if action is None:
            return TransitionResult(TransitionStatus.NO_ACTION, None, None, "no_action")
        # 文字列は列挙型と等しく比較できるため、型そのものを確認する。
        if not isinstance(action, ConditionAction) or not is_identifier(rule_id):
            return TransitionResult(
                TransitionStatus.REJECTED, None, None, "invalid_request"
            )
        assert rule_id is not None
        if not self._busy.acquire(blocking=False):
            return TransitionResult(TransitionStatus.REJECTED, action, rule_id, "busy")
        try:
            return self._execute_locked(_Run(action, rule_id))
        finally:
            self._busy.release()

    # {
    #   "責務": "_execute_locked: 安全な解放の後に行動ごとの遷移を行う",
    #   "処理": "行動を実行し、結果を返せず抜ける時（割込みなど。失敗処理中を含む）は、失敗状態を保持して入力を遮断し、作成したSessionの終了を試みて、例外はそのまま伝える。",
    #   "引数": "run: 実行中の状態",
    #   "戻り値": "TransitionResult: 結果"
    # }
    def _execute_locked(self, run: _Run) -> TransitionResult:
        returned = False
        try:
            result = self._perform(run)
            returned = True
            return result
        finally:
            if not returned:
                self._halted = True
                self._disarm()
                if run.session_created:
                    # 後始末中の2回目の例外で、元の例外を置き換えない。
                    with contextlib.suppress(BaseException):
                        self._session.end(False, "interrupted")

    # {
    #   "責務": "_perform: 安全な解放の後に行動ごとの遷移を行う",
    #   "処理": "遮断・解放・Session終了を行い、COMPLETEとSTOPはそこで終える。再起動は失敗や停止要求を結果へ変換する。",
    #   "引数": "run: 実行中の状態",
    #   "戻り値": "TransitionResult: 結果"
    # }
    def _perform(self, run: _Run) -> TransitionResult:
        self._record(run, "requested", "ok", "condition_met")
        try:
            self._release(run)
            if run.action is ConditionAction.COMPLETE:
                return self._result(run, TransitionStatus.COMPLETED, "completed")
            if run.action is ConditionAction.STOP:
                return self._result(run, TransitionStatus.STOPPED, "stopped")
            self._restart(run)
            return self._result(run, TransitionStatus.RESTARTED, "restarted", True)
        except _Abort as abort:
            return self._stop_safely(run, abort.reason)
        except Exception:
            # 例外文はpathなどを含み得るため、段階名だけを理由にする。
            return self._stop_safely(run, f"adapter_error_{run.phase}")

    # {
    #   "責務": "_release: 入力の遮断、押下の解放、Sessionの終了を行う",
    #   "処理": "途中で失敗しても残りの解放は試み、全て確認できなければ中断する。解放に失敗した時は完了扱いで終了しない。",
    #   "引数": "run: 実行中の状態",
    #   "戻り値": [],
    #   "エラー": "_Abort: 解放の完了を確認できない時"
    # }
    def _release(self, run: _Run) -> None:
        run.phase = "release_input"
        disarmed = self._disarm()
        try:
            released = self._input.release_all() is True
        except Exception:
            released = False
        input_safe = disarmed and released
        self._record(
            run,
            "release_input",
            "ok" if input_safe else "failed",
            "released" if input_safe else "input_release_failed",
        )
        run.phase = "cleanup_session"
        completed = input_safe and run.action is ConditionAction.COMPLETE
        try:
            ended = self._session.end(completed, f"condition_{run.rule_id}") is True
        except Exception:
            ended = False
        self._record(
            run,
            "cleanup_session",
            "ok" if ended else "failed",
            "session_ended" if ended else "session_cleanup_failed",
        )
        if not input_safe:
            raise _Abort("input_release_failed")
        if not ended:
            raise _Abort("session_cleanup_failed")

    # {
    #   "責務": "_restart: 予算と期限の中で対象を用意し直し、再検証後に入力を許可する",
    #   "処理": "停止状態・保存済みprofile・予算・記録を確認してから対象を操作し、Sessionを作り、再検証して入力を許可する。",
    #   "引数": "run: 実行中の状態",
    #   "戻り値": [],
    #   "エラー": "_Abort: 条件を満たさない時"
    # }
    def _restart(self, run: _Run) -> None:
        run.phase = "prepare_restart"
        if self._cancelled:
            raise _Abort("cancelled")
        if self._halted:
            raise _Abort("restart_halted")
        profile = self._profiles.load(self._profile_id)
        if (
            not isinstance(profile, LaunchProfile)
            or profile.profile_id != self._profile_id
        ):
            raise _Abort("launch_profile_unavailable")
        # 途中で失敗しても数えるため、最初のprocess操作より前に予算を消費する。
        self._consume_budget()
        if not self._record(run, "restart_started", "ok", "budget_consumed"):
            raise _Abort("journal_unavailable")
        run.deadline = self._clock() + profile.restart_timeout_seconds

        if run.action is ConditionAction.RESTART_APP:
            process, window = self._relaunch(run, profile)
        else:
            process, window = self._attached_target(run, profile)

        self._checkpoint(run, "create_session")
        # 作成が途中で失敗しても閉じられるよう、呼ぶ前に印を付ける。
        run.session_created = True
        if self._session.create() is not True:
            raise _Abort("session_create_failed")
        self._record(run, "create_session", "ok", "session_created")

        self._checkpoint(run, "verify_target")
        self._verify_target(profile, process, window)
        self._record(run, "verify_target", "ok", "target_verified")

        with self._arm_gate:
            self._checkpoint(run, "arm_input")
            if self._input.arm(window) is not True:
                raise _Abort("input_arm_failed")
            # armは上限時間を受け取らないため、復帰後に期限を確認し直す。
            self._checkpoint(run, "arm_input")

    # {
    #   "責務": "_attached_target: RESTART_SESSION用に、維持する対象を確認する",
    #   "処理": "attach中のprocessとwindowを読み、対象と確認できた組を返す。起動と終了はしない。",
    #   "引数": "run: 実行中の状態, profile: 保存済みprofile",
    #   "戻り値": "tuple[ProcessRef, WindowRef]: 維持する対象",
    #   "エラー": "_Abort: 対象が無いか確認できない時"
    # }
    def _attached_target(
        self, run: _Run, profile: LaunchProfile
    ) -> tuple[ProcessRef, WindowRef]:
        self._checkpoint(run, "inspect_target")
        process = self._processes.current(profile)
        window = self._windows.current(profile)
        if not isinstance(process, ProcessRef) or not isinstance(window, WindowRef):
            raise _Abort("target_missing")
        self._verify_target(profile, process, window)
        return process, window

    # {
    #   "責務": "_relaunch: RESTART_APP用に、対象を終了して起動し直し、windowを再取得する",
    #   "処理": "動作中なら終了を確認してから起動する。起動したprocessと取得したwindowを照合する。",
    #   "引数": "run: 実行中の状態, profile: 保存済みprofile",
    #   "戻り値": "tuple[ProcessRef, WindowRef]: 新しい対象",
    #   "エラー": "_Abort: 終了・起動・再取得・照合に失敗した時"
    # }
    def _relaunch(
        self, run: _Run, profile: LaunchProfile
    ) -> tuple[ProcessRef, WindowRef]:
        self._checkpoint(run, "inspect_target")
        previous = self._processes.current(profile)
        if previous is not None:
            self._close(run, profile, previous)

        timeout = self._checkpoint(run, "launch")
        process = self._processes.launch(
            profile, min(profile.launch_timeout_seconds, timeout)
        )
        if not isinstance(process, ProcessRef) or process == previous:
            raise _Abort("launch_failed")
        self._record(run, "launch", "ok", "launched")

        timeout = self._checkpoint(run, "acquire_window")
        window = self._windows.acquire(
            profile, process, min(profile.window_timeout_seconds, timeout)
        )
        if not isinstance(window, WindowRef):
            raise _Abort("window_not_found")
        self._verify_target(profile, process, window)
        self._record(run, "acquire_window", "ok", "window_acquired")
        return process, window

    # {
    #   "責務": "_close: 旧processを穏当に終了し、許可された時だけ強制終了する",
    #   "処理": "終了済みなら何もしない。操作の直前に同一性を確認し、終了を確認できなければ中断する。",
    #   "引数": "run: 実行中の状態, profile: 保存済みprofile, process: 旧process",
    #   "戻り値": [],
    #   "エラー": "_Abort: 対象を確認できないか終了できない時"
    # }
    def _close(self, run: _Run, profile: LaunchProfile, process: ProcessRef) -> None:
        running = self._processes.is_running(process)
        if running is False:
            self._record(run, "close_process", "ok", "already_exited")
            return
        if running is not True:
            raise _Abort("process_state_unknown")
        if self._processes.verify(profile, process) is not True:
            raise _Abort("target_identity_mismatch")

        self._checkpoint(run, "close_process")
        try:
            self._processes.request_close(process)
        except Exception:
            # 要求に失敗しても、終了待ちと設定されたfallbackは行う。
            self._record(run, "close_process", "failed", "close_request_failed")
        timeout = self._checkpoint(run, "wait_exit")
        if (
            self._processes.wait_exit(
                process, min(profile.close_timeout_seconds, timeout)
            )
            is True
        ):
            self._record(run, "close_process", "ok", "closed")
            return
        if not profile.allow_force_terminate:
            raise _Abort("graceful_close_timeout")

        self._checkpoint(run, "force_terminate")
        # 待つ間にPIDが再利用され得るため、強制終了の直前に再確認する。
        if self._processes.verify(profile, process) is not True:
            raise _Abort("target_identity_mismatch")
        # 再確認の間に期限や停止要求が来た場合は、強制終了しない。
        self._checkpoint(run, "force_terminate")
        self._processes.force_terminate(process)
        timeout = self._checkpoint(run, "wait_forced_exit")
        if (
            self._processes.wait_exit(
                process, min(profile.force_timeout_seconds, timeout)
            )
            is not True
        ):
            raise _Abort("force_terminate_failed")
        self._record(run, "close_process", "ok", "force_terminated")

    # {
    #   "責務": "_verify_target: processとwindowが今も対象であることを確認する",
    #   "処理": "動作中・processの同一性・選択中windowの一致・windowの同一性を順に確認する。",
    #   "引数": "profile: 保存済みprofile, process: 対象process, window: 対象window",
    #   "戻り値": [],
    #   "エラー": "_Abort: 1つでも確認できない時"
    # }
    def _verify_target(
        self, profile: LaunchProfile, process: ProcessRef, window: WindowRef
    ) -> None:
        if (
            self._processes.is_running(process) is not True
            or self._processes.verify(profile, process) is not True
            or self._windows.current(profile) != window
            or self._windows.verify(profile, process, window) is not True
        ):
            raise _Abort("target_verification_failed")

    # {
    #   "責務": "_checkpoint: 次の操作へ進んでよいかを確認する",
    #   "処理": "段階名を更新し、停止要求と期限切れなら中断する。",
    #   "引数": "run: 実行中の状態, phase: 次の段階名",
    #   "戻り値": "float: 期限までの残り秒",
    #   "エラー": "_Abort: 停止要求または期限切れの時"
    # }
    def _checkpoint(self, run: _Run, phase: str) -> float:
        run.phase = phase
        if self._cancelled:
            raise _Abort("cancelled")
        remaining = run.deadline - self._clock()
        if not remaining > 0:
            raise _Abort("restart_timeout")
        return remaining

    # {
    #   "責務": "_consume_budget: 再起動の試行を予算から1回分引く",
    #   "処理": "時間幅の外の試行を捨て、幅内の回数か総数が上限なら中断する。",
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": "_Abort: 予算を使い切った時"
    # }
    def _consume_budget(self) -> None:
        now = self._clock()
        start = now - self._budget.window_seconds
        self._attempts = [item for item in self._attempts if item > start]
        if (
            len(self._attempts) >= self._budget.max_restarts
            or self._total_attempts >= self._budget.max_total_restarts
        ):
            raise _Abort("restart_budget_exhausted")
        self._attempts.append(now)
        self._total_attempts += 1

    # {
    #   "責務": "_stop_safely: 失敗または停止要求の後、入力を遮断した状態にする",
    #   "処理": "入力を遮断し、作りかけのSessionを閉じる。停止要求以外は失敗状態を保持する。遮断を確認できなければ理由をinput_disarm_failedにし、元の理由はJournalに残す。起動済みprocessは操作しない。",
    #   "引数": "run: 実行中の状態, reason: 理由コード",
    #   "戻り値": "TransitionResult: 停止または失敗の結果"
    # }
    def _stop_safely(self, run: _Run, reason: str) -> TransitionResult:
        if reason != "cancelled":
            self._halted = True
        disarmed = self._disarm()
        if run.session_created:
            # 終了の呼出しが割り込まれても、呼出し元の後始末で重ねて呼ばない。
            run.session_created = False
            try:
                ended = self._session.end(False, reason) is True
            except Exception:
                ended = False
            if not ended:
                self._halted = True
                reason = "session_cleanup_failed"
                self._record(run, "cleanup_session", "failed", reason)
        if not disarmed:
            self._halted = True
            self._record(run, "disarm", "failed", reason)
            reason = "input_disarm_failed"
        status = (
            TransitionStatus.STOPPED
            if reason == "cancelled"
            else TransitionStatus.FAILED_SAFE
        )
        return self._result(run, status, reason)

    # {
    #   "責務": "_disarm: 例外を外へ出さずに入力を遮断する",
    #   "処理": "遮断の呼出しが例外なら失敗として返す。",
    #   "引数": [],
    #   "戻り値": "bool: 遮断できればTrue"
    # }
    def _disarm(self) -> bool:
        try:
            self._input.disarm()
        except Exception:
            return False
        return True

    # {
    #   "責務": "_result: 最終結果をJournalへ記録して返す",
    #   "処理": "finished段階を記録し、記録の成否も結果へ含める。",
    #   "引数": "run: 実行中の状態, status: 結果の種類, reason: 理由コード, armed: 入力を許可したか",
    #   "戻り値": "TransitionResult: 結果"
    # }
    def _result(
        self,
        run: _Run,
        status: TransitionStatus,
        reason: str,
        armed: bool = False,
    ) -> TransitionResult:
        self._record(run, "finished", status.value, reason)
        return TransitionResult(
            status, run.action, run.rule_id, reason, armed, run.journal_ok
        )

    # {
    #   "責務": "_record: 遷移の1段階をJournalへ記録する",
    #   "処理": "固定の項目だけを書く。記録の失敗は結果に残し、解放処理は止めない。",
    #   "引数": "run: 実行中の状態, phase: 段階名, status: 段階の結果, reason: 理由コード",
    #   "戻り値": "bool: 記録できればTrue"
    # }
    def _record(self, run: _Run, phase: str, status: str, reason: str) -> bool:
        try:
            self._journal.append(
                TRANSITION_EVENT_TYPE,
                status=status,
                correlation_id=run.correlation_id,
                payload={
                    "action": run.action.value,
                    "rule_id": run.rule_id,
                    "phase": phase,
                    "reason": reason,
                },
            )
        except Exception:
            run.journal_ok = False
            return False
        return True
