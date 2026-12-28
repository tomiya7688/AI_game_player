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
    #   "処理": "fake時計とrelease callbackを渡してRuntimeを作り、台帳・履歴・再開中の対象を空にする",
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
    #   "責務": "1つの操作をRuntimeへ適用し、操作の前後の不変条件を検査する",
    #   "処理": "操作名で分岐して実行し、停止・有効化の遷移と台帳の解放を確認する。停止は操作の前にACTIVEだった場合だけ検査する",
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
            if self.runtime.record_observation():
                self.last_observation = self.clock.now
                self.lease_touch = self.clock.now
        elif name == "heartbeat":
            if self.runtime.heartbeat():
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
                self.ledger.hold_key(int(op["key"]), 1.0)  # type: ignore[arg-type]
        elif name == "release_key":
            self.ledger.release_key(int(op["key"]))  # type: ignore[arg-type]
        elif name == "hold_mouse":
            if state_before == FailSafeState.ACTIVE:
                self.ledger.hold_mouse(str(op["button"]), 1.0)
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
    #   "責務": "1つのcommandの判定結果が不変条件に反しないかを確かめる",
    #   "処理": "判定前の状態を記録し、許可された場合は状態・epoch・sequence・対象・session・観測・発行時刻・leaseの全条件を検査する。拒否された場合は、対象変更で復旧状態へ移ることを検査する",
    #   "引数": "command: 判定するcommand",
    #   "戻り値": "なし"
    # }
    def _check(self, command: FailSafeCommand) -> None:
        state_before = self.runtime.state
        now = self.clock.now
        decision: FailSafeDecision = self.runtime.check_command(command)
        self.history.append(command)
        if self.stats is not None:
            self.stats[decision.code] += 1
        if decision.allowed:
            config = self.runtime.config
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
                -0.05 <= age <= config.max_command_age_seconds,
                "stale_command_accepted",
                f"command age {age:.3f}s is outside the allowed range",
            )
            self._require(
                self.last_observation is not None
                and now <= self.last_observation + config.observation_timeout_seconds,
                "observation_expired_accepted",
                "command was allowed after the observation expired",
            )
            self._require(
                self.lease_touch is not None
                and now <= self.lease_touch + config.lease_timeout_seconds,
                "lease_expired_accepted",
                "command was allowed after the lease expired",
            )
            self.max_sequence = command.sequence
            self.lease_touch = now
        if state_before == FailSafeState.ACTIVE and decision.code == "target_changed":
            self._require(
                self.runtime.state == FailSafeState.RECOVERY_REQUIRED,
                "target_mismatch_accepted",
                "target change did not move the runtime to recovery",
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
#   "責務": "1つの操作列を新しいRuntimeで流し、最初の違反を返す",
#   "処理": "一時ディレクトリにRuntimeを作り、各操作の後に検査し、最後にcloseして台帳を確かめる。想定外の例外も違反として返す。statsがあれば判定結果のcodeを数える",
#   "引数": "ops: 操作列, stats: 判定codeの集計（省略可）",
#   "戻り値": "tuple[str, str] | None: (違反名, 説明)。違反が無ければNone"
# }
def run_sequence(
    ops: list[dict[str, object]], stats: Counter[str] | None = None
) -> tuple[str, str] | None:
    with tempfile.TemporaryDirectory(prefix="failsafe-invariant-") as temp:
        with _fake_os_inputs():
            harness = _Harness(Path(temp))
            harness.stats = stats
            try:
                for op in ops:
                    harness.apply(op)
                harness.finish()
            except _Violation as error:
                return error.name, str(error)
            except Exception as error:
                return "unexpected_exception", f"{type(error).__name__}: {error}"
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
    #   "責務": "生成列が、許可と各拒否理由の両方を実際に通ることを確かめる",
    #   "処理": "既定のseed範囲で判定codeを数え、許可と主要な拒否理由がどれも1回以上出ることを見る。出なければ試験が空振りしている",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_generated_sequences_reach_allow_and_each_rejection(self) -> None:
        stats: Counter[str] = Counter()
        base = int(os.environ.get("FAIL_SAFE_PROPERTY_SEED", _BASE_SEED))
        for seed in range(base, base + _DEFAULT_CASES):
            failure = run_sequence(generate_sequence(seed), stats)
            # 理由: 違反で途中終了した列の集計は不完全なため、違反があれば到達性の判定より先に失敗させる。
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
    #   "責務": "試験が停止後の許可という不具合を実際に検出することを確かめる",
    #   "処理": "停止後も許可を返すようcheck_commandを差し替え、no_input_when_not_activeが出ること、最小化列が違反を保つことを見る",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_injected_allow_after_stop_is_detected(self) -> None:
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
            for seed in range(_BASE_SEED, _BASE_SEED + 20):
                ops = generate_sequence(seed)
                failure = run_sequence(ops)
                if failure is None:
                    continue
                self.assertEqual(failure[0], "no_input_when_not_active")
                minimal = minimize_sequence(ops, failure[0])
                self.assertLessEqual(len(minimal), len(ops))
                reproduced = run_sequence(minimal)
                self.assertIsNotNone(reproduced)
                self.assertEqual(reproduced[0], "no_input_when_not_active")  # type: ignore[index]
                return
        self.fail("injected allow-after-stop fault was not detected in 20 seeds")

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
