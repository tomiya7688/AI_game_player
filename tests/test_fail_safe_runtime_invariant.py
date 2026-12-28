"""FailSafeRuntimeの不変条件を、seed固定の操作列で検査する property-based 試験（Issue #266）。

実OSへの入力は発生させない。キーとマウスの解放関数は何もしない fake に置き換え、時計も fake を使う。
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import tempfile
import unittest
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from ai_game_player import fail_safe_runtime as fsr
from ai_game_player.fail_safe_runtime import (
    FailSafeCommand,
    FailSafeConfig,
    FailSafeDecision,
    FailSafeRuntime,
    FailSafeState,
    InputLedger,
)

_DEFAULT_CASES = 40
_BASE_SEED = 266
_SEQUENCE_LENGTH = 45
_TARGETS: tuple[tuple[int, int], ...] = ((4242, 1), (4343, 2))
_KEYS: tuple[int, ...] = (0x41, 0x42)
_BUTTONS: tuple[str, ...] = ("left", "right")
_OP_WEIGHTS: dict[str, int] = {
    "advance": 18,
    "observe": 14,
    "heartbeat": 8,
    "rearm": 6,
    "command": 22,
    "replay": 8,
    "hold_key": 6,
    "release_key": 4,
    "hold_mouse": 3,
    "release_mouse": 2,
    "close": 3,
}
_COMMAND_KINDS: tuple[str, ...] = (
    "fresh",
    "other_target",
    "bad_observation",
    "aged",
    "stale_epoch",
    "bad_session",
    "duplicate_fresh",
)


# {
#   "責務": "不変条件の違反を、違反名と説明つきで伝える",
#   "フィールド": "name: 違反名（最小化の時に同じ違反かを比べる）",
#   "処理": "AssertionErrorを継承し、違反名を保持する",
#   "引数": "name: 違反名, message: 説明",
#   "戻り値": "なし"
# }
class _Violation(AssertionError):
    def __init__(self, name: str, message: str) -> None:
        super().__init__(f"{name}: {message}")
        self.name = name


# {
#   "責務": "テスト用の秒時計を提供する",
#   "フィールド": "now: 現在のfake時刻（秒）",
#   "処理": "現在時刻を保持し、呼ばれた時の値を返す。advanceで手動に進める",
#   "引数": "なし",
#   "戻り値": "なし"
# }
class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    # {
    #   "責務": "現在のfake時刻を返す",
    #   "処理": "保持している値をそのまま返す",
    #   "引数": "なし",
    #   "戻り値": "float: fake時刻（秒）"
    # }
    def __call__(self) -> float:
        return self.now

    # {
    #   "責務": "fake時刻を進める",
    #   "処理": "保持している値へ秒数を加える",
    #   "引数": "seconds: 進める秒数",
    #   "戻り値": "なし"
    # }
    def advance(self, seconds: float) -> None:
        self.now += seconds


# {
#   "責務": "seed固定の再現可能な操作列を作る",
#   "処理": "random.Random(seed)だけを使い、重みつきで操作名を選び、操作ごとの引数を決める",
#   "引数": "seed: 再現用の乱数seed, length: 操作数",
#   "戻り値": "list[dict[str, object]]: JSONへ保存できる操作列"
# }
def generate_sequence(
    seed: int, length: int = _SEQUENCE_LENGTH
) -> list[dict[str, object]]:
    rng = random.Random(seed)
    names = list(_OP_WEIGHTS)
    weights = [_OP_WEIGHTS[name] for name in names]
    ops: list[dict[str, object]] = []
    for _ in range(length):
        name = rng.choices(names, weights=weights)[0]
        op: dict[str, object] = {"op": name}
        if name == "advance":
            op["seconds"] = rng.choice([0.01, 0.1, 0.3, 0.8, 2.0])
        elif name == "rearm":
            op["target"] = rng.randrange(len(_TARGETS))
        elif name == "command":
            op["kind"] = rng.choice(_COMMAND_KINDS)
            op["age"] = rng.choice([0.1, 0.6])
        elif name == "replay":
            op["index"] = rng.randrange(8)
        elif name in ("hold_key", "release_key"):
            op["key"] = rng.choice(_KEYS)
        elif name in ("hold_mouse", "release_mouse"):
            op["button"] = rng.choice(_BUTTONS)
        ops.append(op)
    return ops


# {
#   "責務": "Runtimeへ操作を1つずつ適用し、各操作の前後で不変条件を検査する",
#   "フィールド": "clock: fake時計, callback_calls: 解放callbackの回数, runtime: 対象のRuntime, ledger: 入力台帳, history: 判定したcommand, target: 再開中の対象, epoch: 検査中のepoch, max_sequence: epoch内の最大受理sequence, last_observation: 最新の観測時刻, lease_touch: 最後にleaseを延長した時刻, stats: 判定code集計（省略可）",
#   "処理": "操作ごとに分岐して実行し、判定と状態遷移の不変条件を確かめる",
#   "引数": "なし",
#   "戻り値": "なし"
# }
class _Harness:
    """Runtimeへ操作を1つずつ適用し、各操作の前後で不変条件を検査する。"""

    # {
    #   "責務": "FailSafeRuntimeと検査用の記録を、一時ディレクトリに作る",
    #   "処理": "fake時計と解放callbackを渡してRuntimeを作り、台帳・履歴・再開中の対象を空にする",
    #   "引数": "root: 状態を置く一時ディレクトリ",
    #   "戻り値": "なし"
    # }
    def __init__(self, root: Path) -> None:
        self.clock = _FakeClock()
        self.callback_calls = 0
        self.runtime = FailSafeRuntime(
            root,
            FailSafeConfig(),
            clock=self.clock,
            release_callback=self._release_callback,
            external_watchdog=False,
        )
        self.ledger = self.runtime.ledger
        self.history: list[FailSafeCommand] = []
        self.target: tuple[int, int] | None = None
        self.epoch = self.runtime.epoch
        self.max_sequence = 0
        self.last_observation: float | None = None
        self.lease_touch: float | None = None
        self.stats: Counter[str] | None = None

    # {
    #   "責務": "停止時に保持中の入力を解放する（実運用のrelease callbackと同じ役割）",
    #   "処理": "呼出し回数を数え、台帳の全件を解放して保存する。OSの解放関数はfakeに置き換えられている",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def _release_callback(self) -> None:
        self.callback_calls += 1
        fsr._release_ledger(self.ledger, release_all=True, now=self.clock.now)

    # {
    #   "責務": "現在の台帳に押下が残っているかを返す",
    #   "処理": "台帳を読み、held_keysとheld_mouseのどちらかが空でなければTrueを返す",
    #   "引数": "なし",
    #   "戻り値": "bool: 押下が残っているか"
    # }
    def _held(self) -> bool:
        snapshot = self.ledger.snapshot()
        return bool(snapshot.get("held_keys") or snapshot.get("held_mouse"))

    # {
    #   "責務": "違反のとき例外を投げる",
    #   "処理": "条件がFalseなら違反名と説明つきの_Violationを投げる",
    #   "引数": "condition: 満たすべき条件, name: 違反名, message: 説明",
    #   "戻り値": "なし"
    # }
    def _require(self, condition: bool, name: str, message: str) -> None:
        if not condition:
            raise _Violation(name, message)

    # {
    #   "責務": "Runtimeのepochが変わったら、そのepochの記録を捨てる",
    #   "処理": "新しいepochでは最大sequence・最新観測・lease延長の記録を初期化する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def _sync_epoch(self) -> None:
        if self.runtime.epoch != self.epoch:
            self.epoch = self.runtime.epoch
            self.max_sequence = 0
            self.last_observation = None
            self.lease_touch = None

    # {
    #   "責務": "記録上のleaseが、現在時刻の時点で期限切れかを返す",
    #   "処理": "最後の延長から lease_timeout_seconds を過ぎていれば切れていると判定する（Runtimeの判定と同じ境界）",
    #   "引数": "なし",
    #   "戻り値": "bool: 期限切れならTrue。leaseが無い時はFalse"
    # }
    def _lease_expired_now(self) -> bool:
        if self.lease_touch is None:
            return False
        return (
            self.clock.now
            > self.lease_touch + self.runtime.config.lease_timeout_seconds
        )

    # {
    #   "責務": "1つの操作をRuntimeへ適用し、操作の前後の不変条件を検査する",
    #   "処理": "操作名で分岐して実行し、延長・保持・遷移の不変条件を確かめる。延長は期限切れのleaseに対して成功してはならず、ACTIVE時の保持は台帳へ記録されていなければならない",
    #   "引数": "op: 操作（op名と引数）",
    #   "戻り値": "なし"
    # }
    def apply(self, op: dict[str, object]) -> None:
        self._sync_epoch()
        name = str(op["op"])
        state_before = self.runtime.state
        calls_before = self.callback_calls
        if name == "advance":
            self.clock.advance(float(op["seconds"]))  # type: ignore[arg-type]
        elif name == "observe":
            expired = self._lease_expired_now()
            if self.runtime.record_observation():
                self._require(
                    not expired,
                    "lease_expired_renewed",
                    "observation renewed a lease that had already expired",
                )
                self.last_observation = self.clock.now
                self.lease_touch = self.clock.now
        elif name == "heartbeat":
            expired = self._lease_expired_now()
            if self.runtime.heartbeat():
                self._require(
                    not expired,
                    "lease_expired_renewed",
                    "heartbeat renewed a lease that had already expired",
                )
                self.lease_touch = self.clock.now
        elif name == "rearm":
            self._rearm(int(op["target"]))  # type: ignore[arg-type]
        elif name == "command":
            self._command(op)
        elif name == "replay":
            if self.history:
                self._check(self.history[int(op["index"]) % len(self.history)])  # type: ignore[arg-type]
        elif name == "hold_key":
            if state_before == FailSafeState.ACTIVE:
                key = int(op["key"])  # type: ignore[arg-type]
                self.ledger.hold_key(key, 1.0)
                held = self.ledger.snapshot().get("held_keys") or {}
                self._require(
                    str(key) in {str(item) for item in held},  # type: ignore[union-attr]
                    "hold_not_recorded",
                    f"held key {key} is missing from the ledger right after hold",
                )
        elif name == "release_key":
            self.ledger.release_key(int(op["key"]))  # type: ignore[arg-type]
        elif name == "hold_mouse":
            if state_before == FailSafeState.ACTIVE:
                button = str(op["button"])
                self.ledger.hold_mouse(button, 1.0)
                held = self.ledger.snapshot().get("held_mouse") or {}
                self._require(
                    button in {str(item) for item in held},  # type: ignore[union-attr]
                    "hold_not_recorded",
                    f"held mouse button {button} is missing from the ledger right after hold",
                )
        elif name == "release_mouse":
            self.ledger.release_mouse(str(op["button"]))
        elif name == "close":
            self.runtime.close()
        self._sync_epoch()
        self._check_transition(name, state_before, calls_before)

    # {
    #   "責務": "明示的な再開を行い、再開先の対象を記録する",
    #   "処理": "対象を指定して再開する。単一threadの試験では再開の拒否は起きないため、RuntimeErrorを握りつぶさず違反（unexpected_exception）として報告する。epochが変わった時だけ対象を記録する",
    #   "引数": "target_index: _TARGETSの番号",
    #   "戻り値": "なし"
    # }
    def _rearm(self, target_index: int) -> None:
        pid, handle = _TARGETS[target_index % len(_TARGETS)]
        epoch_before = self.runtime.epoch
        # 理由: 停止との競合を避ける拒否（stopped before re-arm）は、単一threadの試験では起きない。例外を握りつぶすと原因の見落としになるため、そのまま伝える。
        self.runtime.rearm(target_pid=pid, target_handle=handle)
        if self.runtime.epoch != epoch_before:
            self.target = (pid, handle)
            self.lease_touch = self.clock.now

    # {
    #   "責務": "種類つきのcommandを作って判定へ渡す",
    #   "処理": "現在の対象から作り、種類に応じて対象・観測・epoch・sessionを壊す。ageは判定前に時刻を進める。duplicate_freshは同じcommandを続けて2回判定する",
    #   "引数": "op: kind（種類）とage（判定前の経過秒）",
    #   "戻り値": "なし"
    # }
    def _command(self, op: dict[str, object]) -> None:
        pid, handle = self.target or _TARGETS[0]
        command = self.runtime.make_command(
            f"action-{len(self.history)}", target_pid=pid, target_handle=handle
        )
        kind = str(op["kind"])
        if kind == "other_target":
            other = _TARGETS[1] if (pid, handle) == _TARGETS[0] else _TARGETS[0]
            command = replace(command, target_pid=other[0], target_handle=other[1])
        elif kind == "bad_observation":
            command = replace(command, observation_at=command.observation_at + 0.5)
        elif kind == "stale_epoch":
            command = replace(command, epoch="old-epoch")
        elif kind == "bad_session":
            command = replace(command, session_id="other-session")
        elif kind == "aged":
            self.clock.advance(float(op["age"]))  # type: ignore[arg-type]
        elif kind == "duplicate_fresh":
            # 同じcommandを時刻を進めずに2回提出する。1回目は受理され、2回目は重複として拒否される。
            self._check(command)
        self._check(command)

    # {
    #   "責務": "判定の前に、対象の不一致以外の先行する拒否条件を満たしているかを返す",
    #   "処理": "Runtimeが対象の検査より前に行う条件（ACTIVE、lease・観測の期限、epoch、発行時刻、観測、sequence）を、判定前の値から確かめる",
    #   "引数": "command: 判定するcommand, now: 判定時刻, state_before: 判定前の状態",
    #   "戻り値": "bool: 先行条件をすべて満たすならTrue"
    # }
    def _preceded_by_checks(
        self, command: FailSafeCommand, now: float, state_before: FailSafeState
    ) -> bool:
        if state_before != FailSafeState.ACTIVE or self.last_observation is None:
            return False
        if self.lease_touch is None:
            return False
        config = self.runtime.config
        age = now - command.issued_at
        return (
            now <= self.lease_touch + config.lease_timeout_seconds
            and now <= self.last_observation + config.observation_timeout_seconds
            and command.epoch == self.epoch
            and -0.05 <= age <= config.max_command_age_seconds
            and command.observation_at == self.last_observation
            and command.sequence > self.max_sequence
        )

    # {
    #   "責務": "1つのcommandの判定結果が不変条件に反しないかを確かめる",
    #   "処理": "判定前の状態を記録し、許可された場合は状態・epoch・sequence・対象・session・観測・発行時刻・leaseの全条件を検査する。先行条件を満たした上で対象が違うcommandは、返却codeに関係なく復旧状態へ移っていなければならない",
    #   "引数": "command: 判定するcommand",
    #   "戻り値": "なし"
    # }
    def _check(self, command: FailSafeCommand) -> None:
        state_before = self.runtime.state
        now = self.clock.now
        preceded = self._preceded_by_checks(command, now, state_before)
        decision: FailSafeDecision = self.runtime.check_command(command)
        self.history.append(command)
        if self.stats is not None:
            self.stats[decision.code] += 1
        if decision.allowed:
            # 判定の途中で期限切れ等により停止へ移った場合も、許可は不正なので判定後の状態も確かめる。
            state_after = self.runtime.state
            self._require(
                state_before == FailSafeState.ACTIVE
                and state_after == FailSafeState.ACTIVE,
                "no_input_when_not_active",
                f"command was allowed while state moved {state_before.value} -> {state_after.value}",
            )
            self._require(
                command.epoch == self.epoch,
                "stale_epoch_accepted",
                "command epoch differs from the active epoch",
            )
            self._require(
                command.sequence > self.max_sequence,
                "duplicate_or_stale_sequence_accepted",
                f"sequence {command.sequence} <= accepted {self.max_sequence}",
            )
            self._require(
                self.target == (command.target_pid, command.target_handle),
                "target_mismatch_accepted",
                f"command target {command.target_pid}/{command.target_handle} "
                f"differs from re-armed target {self.target}",
            )
            self._require(
                command.session_id == self.runtime.session_id,
                "stale_session_accepted",
                "command session differs from the active session",
            )
            self._require(
                self.last_observation is not None
                and command.observation_at == self.last_observation,
                "stale_observation_accepted",
                "command was not built from the latest observation",
            )
            age = now - command.issued_at
            self._require(
                -0.05 <= age <= self.runtime.config.max_command_age_seconds,
                "stale_command_accepted",
                f"command age {age:.3f}s is outside the allowed range",
            )
            self._require(
                self.last_observation is not None
                and now
                <= self.last_observation
                + self.runtime.config.observation_timeout_seconds,
                "observation_expired_accepted",
                "command was allowed after the observation expired",
            )
            self._require(
                self.lease_touch is not None
                and now <= self.lease_touch + self.runtime.config.lease_timeout_seconds,
                "lease_expired_accepted",
                "command was allowed after the lease expired",
            )
            self.max_sequence = command.sequence
            self.lease_touch = now
        target_differs = self.target is not None and (
            (command.target_pid, command.target_handle) != self.target
        )
        if preceded and target_differs:
            # 返却codeには依存せず、先行条件を満たした対象の不一致は復旧状態への遷移で扱う。
            self._require(
                not decision.allowed
                and self.runtime.state == FailSafeState.RECOVERY_REQUIRED,
                "target_change_not_recovered",
                f"target change was answered with {decision.code} and state {self.runtime.state.value}",
            )

    # {
    #   "責務": "状態遷移が仕様どおりかを、操作の前後で確かめる",
    #   "処理": "ACTIVEから停止へ移った時は解放callbackが呼ばれ台帳が空であることを、停止からACTIVEへ戻るのは明示のrearmだけであることを確かめる",
    #   "引数": "name: 操作名, state_before: 操作前の状態, calls_before: 操作前のcallback回数",
    #   "戻り値": "なし"
    # }
    def _check_transition(
        self, name: str, state_before: FailSafeState, calls_before: int
    ) -> None:
        after = self.runtime.state
        if state_before == FailSafeState.ACTIVE and after != FailSafeState.ACTIVE:
            self._require(
                self.callback_calls > calls_before,
                "hold_not_released_on_stop",
                f"state moved to {after.value} without the release callback",
            )
            self._require(
                not self._held(),
                "hold_not_released_on_stop",
                "a hold remained in the ledger after the runtime stopped",
            )
        if state_before != FailSafeState.ACTIVE and after == FailSafeState.ACTIVE:
            self._require(
                name == "rearm",
                "activated_without_rearm",
                f"state became active through {name}",
            )

    # {
    #   "責務": "操作列の最後に閉じて、残った入力が無いことを確かめる",
    #   "処理": "closeを呼び、停止状態へ移り台帳の押下が無いことを検査する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def finish(self) -> None:
        self.runtime.close()
        self._require(
            self.runtime.state == FailSafeState.SAFE_IDLE,
            "hold_not_released_on_stop",
            "close did not leave the runtime in SAFE_IDLE",
        )
        self._require(
            not self._held(), "hold_not_released_on_stop", "hold left after close"
        )


# {
#   "責務": "実OSの入力関数をfakeに置き換え、heartbeatの起動を止める",
#   "処理": "解放関数を何もしないfakeにし、heartbeat threadの起動を空にして、終了時に元へ戻す",
#   "引数": "なし",
#   "戻り値": "contextlib.ExitStackの中で有効なパッチ"
# }
@contextlib.contextmanager
def _fake_os_inputs() -> Iterator[None]:
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(fsr, "_release_key_os", lambda *args: None))
        stack.enter_context(patch.object(fsr, "_release_mouse_os", lambda *args: None))
        stack.enter_context(
            patch.object(FailSafeRuntime, "_start_heartbeat_locked", lambda self: None)
        )
        yield


# {
#   "責務": "1つの操作列を新しいRuntimeで流し、最初の違反を操作番号つきで返す",
#   "処理": "一時ディレクトリにRuntimeを作り、各操作の後に検査し、最後にcloseして台帳を確かめる。想定外の例外も違反として返す。statsがあれば判定結果のcodeを数える。操作番号はlen(ops)が終了処理を指す",
#   "引数": "ops: 操作列, stats: 判定codeの集計（省略可）",
#   "戻り値": "tuple[str, str] | None: (違反名, 操作番号つきの説明)。違反が無ければNone"
# }
def run_sequence(
    ops: list[dict[str, object]], stats: Counter[str] | None = None
) -> tuple[str, str] | None:
    with tempfile.TemporaryDirectory(prefix="failsafe-invariant-") as temp:
        with _fake_os_inputs():
            harness = _Harness(Path(temp))
            harness.stats = stats
            index = 0
            try:
                for index, op in enumerate(ops):
                    harness.apply(op)
                index = len(ops)
                harness.finish()
            except _Violation as error:
                return error.name, f"操作{index}: {error}"
            except Exception as error:
                return (
                    "unexpected_exception",
                    f"操作{index}: {type(error).__name__}: {error}",
                )
            finally:
                harness.runtime.close()
    return None


# {
#   "責務": "同じ違反を再現する最小の操作列を求める",
#   "処理": "操作を大きな塊から順に削り、同じ違反名のまま残るものだけを採用する（ddminの簡易版）",
#   "引数": "ops: 違反を出した操作列, name: 再現させる違反名",
#   "戻り値": "list[dict[str, object]]: 最小化した操作列"
# }
def minimize_sequence(
    ops: list[dict[str, object]], name: str
) -> list[dict[str, object]]:
    current = list(ops)
    chunk = max(1, len(current) // 2)
    while True:
        removed = False
        index = 0
        while index < len(current):
            candidate = current[:index] + current[index + chunk :]
            failure = run_sequence(candidate)
            if failure is not None and failure[0] == name:
                current = candidate
                removed = True
            else:
                index += chunk
        if chunk == 1 and not removed:
            return current
        chunk = max(1, chunk // 2)


# {
#   "責務": "FailSafeRuntimeの不変条件を生成した操作列で検査する試験をまとめる",
#   "フィールド": "なし（unittest.TestCaseのテストメソッドだけを持つ）",
#   "処理": "生成列の検査、判定codeの到達、seedの再現性、注入した不具合の検出を個別のテストとして実行する",
#   "引数": "なし",
#   "戻り値": "なし"
# }
class FailSafeRuntimeInvariantTest(unittest.TestCase):
    # {
    #   "責務": "生成した操作列で、FailSafeRuntimeの不変条件が破られないことを検査する",
    #   "処理": "環境変数で指定したseedの範囲を流し、違反があれば最小化してseed・違反名・操作列を報告する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_generated_sequences_keep_runtime_invariants(self) -> None:
        cases = int(os.environ.get("FAIL_SAFE_PROPERTY_CASES", _DEFAULT_CASES))
        base = int(os.environ.get("FAIL_SAFE_PROPERTY_SEED", _BASE_SEED))
        for seed in range(base, base + cases):
            ops = generate_sequence(seed)
            failure = run_sequence(ops)
            if failure is None:
                continue
            name, message = failure
            minimal = minimize_sequence(ops, name)
            payload = {"seed": seed, "invariant": name, "ops": minimal}
            self._save(name, seed, payload)
            self.fail(
                f"seed={seed} invariant={name}: {message}\n"
                f"minimized ({len(minimal)} ops): "
                f"{json.dumps(minimal, ensure_ascii=False)}"
            )

    # {
    #   "責務": "判定codeが許可と各拒否理由の両方に実際に届くことを確かめる",
    #   "処理": "固定の既定seed集合（環境変数の上書きを使わない）で判定codeを数える。違反で途中終了した列があれば、到達性より先に失敗させる",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_generated_sequences_reach_allow_and_each_rejection(self) -> None:
        stats: Counter[str] = Counter()
        for seed in range(_BASE_SEED, _BASE_SEED + _DEFAULT_CASES):
            failure = run_sequence(generate_sequence(seed), stats)
            self.assertIsNone(
                failure, f"seed={seed} failed before coverage check: {failure}"
            )
        for code in (
            "allowed",
            "runtime_not_active",
            "stale_epoch",
            "stale_sequence",
            "target_changed",
            "stale_session",
            "stale_observation",
            "stale_command",
            "observation_stale",
            "lease_expired",
        ):
            self.assertGreater(
                stats[code], 0, f"code {code} was never reached: {dict(stats)}"
            )

    # {
    #   "責務": "同じseedから同じ操作列が再現されることを確かめる",
    #   "処理": "同じseedで2回生成して一致を見る。別seedでは異なる列になることも見る",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_seed_reproduces_the_same_sequence(self) -> None:
        self.assertEqual(generate_sequence(_BASE_SEED), generate_sequence(_BASE_SEED))
        self.assertNotEqual(
            generate_sequence(_BASE_SEED), generate_sequence(_BASE_SEED + 1)
        )

    # {
    #   "責務": "注入した不具合が、指定した違反名で検出されることを確かめる（試験の自己検証）",
    #   "処理": "既定の固定seed集合で違反を探し、違反名が期待どおりか、最小化した列が同じ違反を再現するかを見る。見つからなければ失敗させる",
    #   "引数": "expected: 期待する違反名",
    #   "戻り値": "なし"
    # }
    def _assert_fault_detected(self, expected: str) -> None:
        for seed in range(_BASE_SEED, _BASE_SEED + _DEFAULT_CASES):
            ops = generate_sequence(seed)
            failure = run_sequence(ops)
            if failure is None:
                continue
            self.assertEqual(failure[0], expected, failure[1])
            minimal = minimize_sequence(ops, expected)
            reproduced = run_sequence(minimal)
            self.assertIsNotNone(reproduced)
            self.assertEqual(reproduced[0], expected)  # type: ignore[index]
            return
        self.fail(
            f"injected fault {expected} was not detected in {_DEFAULT_CASES} seeds"
        )

    # {
    #   "責務": "停止後も許可する不具合（注入）が検出されることを確かめる",
    #   "処理": "停止中に拒否された判定を許可へ変えるcheck_commandを差し替え、no_input_when_not_activeで検出されることを見る",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_fault_allow_after_stop_is_detected(self) -> None:
        original = FailSafeRuntime.check_command

        # {
        #   "責務": "停止後の判定だけを不正に許可へ変える（注入した不具合）",
        #   "処理": "元の判定を呼び、停止中に拒否された場合だけ許可を返す",
        #   "引数": "self: Runtime, command: 判定するcommand",
        #   "戻り値": "FailSafeDecision: 注入後の判定"
        # }
        def faulty(self: FailSafeRuntime, command: FailSafeCommand) -> FailSafeDecision:
            decision = original(self, command)
            if not decision.allowed and self.state != FailSafeState.ACTIVE:
                return FailSafeDecision(True, "allowed", "injected", self.state)
            return decision

        with patch.object(FailSafeRuntime, "check_command", faulty):
            self._assert_fault_detected("no_input_when_not_active")

    # {
    #   "責務": "期限切れのleaseを延長する不具合（期限検査の削除）が検出されることを確かめる",
    #   "処理": "延長の関数から期限検査を除いて置き換え、期限切れの後の観測・heartbeatが成功したときにlease_expired_renewedで検出されることを見る",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_fault_lease_expiry_check_removed_is_detected(self) -> None:
        # {
        #   "責務": "期限検査を外してleaseを常に延長する（注入した不具合）",
        #   "処理": "期限を今から延ばしてTrueを返す。元の期限切れ判定は行わない",
        #   "引数": "self: Runtime, now: 延長の基準時刻",
        #   "戻り値": "bool: 常にTrue"
        # }
        def no_expiry(self: FailSafeRuntime, now: float) -> bool:
            self._lease_expires_at = now + self.config.lease_timeout_seconds
            return True

        with patch.object(FailSafeRuntime, "_extend_lease_locked", no_expiry):
            self._assert_fault_detected("lease_expired_renewed")

    # {
    #   "責務": "保持の記録が失われる不具合（hold_key/hold_mouseの何もしない）が検出されることを確かめる",
    #   "処理": "台帳の保持操作を何もしないものへ差し替え、保持直後の記録確認でhold_not_recordedとして検出されることを見る",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_fault_hold_not_recorded_is_detected(self) -> None:
        # {
        #   "責務": "保持を記録しない（注入した不具合）",
        #   "処理": "何もせず戻る",
        #   "引数": "self: 台帳, key: 対象（キーまたはボタン）, ttl_seconds: 期限秒",
        #   "戻り値": "なし"
        # }
        def no_op(self: InputLedger, key: object, ttl_seconds: float) -> None:
            return None

        with (
            patch.object(InputLedger, "hold_key", no_op),
            patch.object(InputLedger, "hold_mouse", no_op),
        ):
            self._assert_fault_detected("hold_not_recorded")

    # {
    #   "責務": "先行条件を満たした対象変更を、別の返却codeで拒否してACTIVEのままにする不具合が検出されることを確かめる",
    #   "処理": "ACTIVE中に対象が違う時は、状態を変えずtarget_mismatchで拒否するcheck_commandへ差し替え、target_change_not_recoveredで検出されることを見る",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_fault_target_change_without_recovery_is_detected(self) -> None:
        original = FailSafeRuntime.check_command

        # {
        #   "責務": "対象変更を復旧せずに拒否する（注入した不具合）",
        #   "処理": "ACTIVE中に対象が違えば、状態を変えずtarget_mismatchで拒否する。それ以外は元の判定を使う",
        #   "引数": "self: Runtime, command: 判定するcommand",
        #   "戻り値": "FailSafeDecision: 注入後の判定"
        # }
        def faulty(self: FailSafeRuntime, command: FailSafeCommand) -> FailSafeDecision:
            if self.state == FailSafeState.ACTIVE and (
                command.target_pid,
                command.target_handle,
            ) != (self._target_pid, self._target_handle):
                return FailSafeDecision(
                    False, "target_mismatch", "injected", self.state
                )
            return original(self, command)

        with patch.object(FailSafeRuntime, "check_command", faulty):
            self._assert_fault_detected("target_change_not_recovered")

    # {
    #   "責務": "失敗時の最小化列を環境変数の指定先へ保存する",
    #   "処理": "FAIL_SAFE_PROPERTY_SAVE_DIRが無ければ何もしない。あれば違反名とseedをファイル名にしてJSONを書く",
    #   "引数": "name: 違反名, seed: 生成seed, payload: 保存する内容",
    #   "戻り値": "なし"
    # }
    def _save(self, name: str, seed: int, payload: dict[str, object]) -> None:
        directory = os.environ.get("FAIL_SAFE_PROPERTY_SAVE_DIR")
        if not directory:
            return
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        path = target / f"{name}-seed{seed}.json"
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    unittest.main()
