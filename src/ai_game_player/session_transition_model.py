"""Session終了・再起動の遷移で使う型と、実環境へつなぐAdapterの契約。

設計: doc/design/issue-386-transition-actions.md
実行ファイルのpath・引数・shell commandはこの層の型に持たない。
対象はprofile_idで指し、実体は保存済みLaunch Profileを持つAdapter側だけが知る。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Protocol

from ai_game_player.condition_list_model import (
    MAX_ID_LENGTH,
    RULE_ID_PATTERN,
    ConditionAction,
)


# {
#   "責務": "is_identifier: rule_idやprofile_idに使える識別子かを判定する",
#   "処理": "文字列で、英小文字始まりの許可文字だけからなり、長さ上限内かを調べる。",
#   "引数": "value: 判定する値",
#   "戻り値": "bool: 使える識別子ならTrue"
# }
def is_identifier(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= MAX_ID_LENGTH
        and RULE_ID_PATTERN.fullmatch(value) is not None
    )


# {
#   "責務": "_require_positive: 時間の指定が有限な正の数であることを保証する",
#   "処理": "boolと数以外、非有限、0以下を拒否する。",
#   "引数": "name: 項目名, value: 確認する値",
#   "戻り値": [],
#   "エラー": "ValueError: 条件を満たさない時"
# }
def _require_positive(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} は正の数が必要です")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} は有限な正の数が必要です")


# {
#   "責務": "LaunchProfile: 利用者が保存した再起動対象の、遷移に必要な部分だけを表す",
#   "フィールド": {
#     "profile_id": "保存済みprofileの識別子（起動するpathはAdapter側が持つ）",
#     "close_timeout_seconds": "穏当な終了要求を待つ上限秒",
#     "force_timeout_seconds": "強制終了後に終了を待つ上限秒",
#     "launch_timeout_seconds": "起動を待つ上限秒",
#     "window_timeout_seconds": "対象windowの再取得を待つ上限秒",
#     "restart_timeout_seconds": "再起動の遷移全体の上限秒",
#     "allow_force_terminate": "穏当な終了に失敗した時に強制終了してよいか（既定は不可）"
#   }
# }
@dataclass(frozen=True)
class LaunchProfile:
    profile_id: str
    close_timeout_seconds: float = 10.0
    force_timeout_seconds: float = 5.0
    launch_timeout_seconds: float = 60.0
    window_timeout_seconds: float = 30.0
    restart_timeout_seconds: float = 120.0
    allow_force_terminate: bool = False

    def __post_init__(self) -> None:
        if not is_identifier(self.profile_id):
            raise ValueError("profile_id が識別子の形式ではありません")
        for name in (
            "close_timeout_seconds",
            "force_timeout_seconds",
            "launch_timeout_seconds",
            "window_timeout_seconds",
            "restart_timeout_seconds",
        ):
            _require_positive(name, getattr(self, name))
        if type(self.allow_force_terminate) is not bool:
            raise ValueError("allow_force_terminate は true か false が必要です")


# {
#   "責務": "ProcessRef: 対象プロセスの1回の起動を指す参照",
#   "フィールド": {
#     "process_id": "OSのprocess ID",
#     "instance_token": "PIDの再利用と区別する起動ごとの値（Adapterが決める）"
#   }
# }
@dataclass(frozen=True)
class ProcessRef:
    process_id: int
    instance_token: str


# {
#   "責務": "WindowRef: 対象windowを指す参照",
#   "フィールド": {
#     "window_handle": "window handle",
#     "process_id": "windowを持つprocess ID"
#   }
# }
@dataclass(frozen=True)
class WindowRef:
    window_handle: int
    process_id: int


# {
#   "責務": "RestartBudget: 再起動の回数の予算を表す",
#   "フィールド": {
#     "max_restarts": "window_seconds内に許す試行回数",
#     "window_seconds": "回数を数える時間幅（秒）",
#     "max_total_restarts": "Executorの生存中に許す試行回数の総数"
#   }
# }
@dataclass(frozen=True)
class RestartBudget:
    max_restarts: int = 3
    window_seconds: float = 600.0
    max_total_restarts: int = 10

    def __post_init__(self) -> None:
        for name in ("max_restarts", "max_total_restarts"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} は0以上の整数が必要です")
        _require_positive("window_seconds", self.window_seconds)


# {
#   "責務": "TransitionStatus: 遷移の結果の種類",
#   "フィールド": "列挙値のみ"
# }
class TransitionStatus(str, Enum):
    # 成立した条件がなく、何もしていない。
    NO_ACTION = "no_action"
    # 目的達成としてSessionを終了した。
    COMPLETED = "completed"
    # 完了扱いにせず停止した。
    STOPPED = "stopped"
    # 新しいSessionを作り、対象の再検証後に入力を許可した。
    RESTARTED = "restarted"
    # 失敗し、入力を許可しない状態で止めた。
    FAILED_SAFE = "failed_safe"
    # 要求を受け付けず、何もしていない。
    REJECTED = "rejected"


# {
#   "責務": "TransitionResult: 1回の遷移の結果",
#   "フィールド": {
#     "status": "結果の種類",
#     "action": "要求された行動（不正な要求や行動なしはNone）",
#     "rule_id": "要求元の規則の識別子（不正な要求はNone）",
#     "reason": "理由コード（pathや例外文は含めない）",
#     "input_armed": "この遷移で入力を許可したか",
#     "journal_ok": "全ての記録がJournalへ保存できたか"
#   }
# }
@dataclass(frozen=True)
class TransitionResult:
    status: TransitionStatus
    action: ConditionAction | None
    rule_id: str | None
    reason: str
    input_armed: bool = False
    journal_ok: bool = True


# {
#   "責務": "InputGate: 実入力の許可と、押下中の入力の解放を担う契約",
#   "フィールド": "実装側で定義する"
# }
class InputGate(Protocol):
    # {
    #   "責務": "disarm: 新しい入力を受け付けない状態にする",
    #   "処理": "何度呼んでも安全で、有限時間で戻る。",
    #   "引数": [],
    #   "戻り値": []
    # }
    def disarm(self) -> None: ...

    # {
    #   "責務": "release_all: 押下中のkeyとbuttonを全て解放する",
    #   "処理": "全解放を確認できた時だけTrueを返す。",
    #   "引数": [],
    #   "戻り値": "bool: 全て解放できたと確認できればTrue"
    # }
    def release_all(self) -> bool: ...

    # {
    #   "責務": "arm: 再検証済みの対象windowに限って入力を許可する",
    #   "処理": "渡されたwindow以外への入力は許可しない。短い有限時間で戻る。再起動の期限を過ぎて戻った場合、Executorは遮断してSessionを終了する。",
    #   "引数": "window: 再検証済みの対象window",
    #   "戻り値": "bool: 許可できればTrue"
    # }
    def arm(self, window: WindowRef) -> bool: ...


# {
#   "責務": "SessionAdapter: Sessionが所有するresourceの解放と再生成の契約",
#   "フィールド": "実装側で定義する"
# }
class SessionAdapter(Protocol):
    # {
    #   "責務": "end: 現Sessionを終了し、所有するresourceを解放する",
    #   "処理": "実行中のstepが残る間や解放に失敗した時はTrueを返さない。Sessionが無ければTrueを返す。",
    #   "引数": "completed: 目的達成として終了するか, reason: 理由コード",
    #   "戻り値": "bool: 解放の完了を確認できればTrue"
    # }
    def end(self, completed: bool, reason: str) -> bool: ...

    # {
    #   "責務": "create: 新しいSessionを作る",
    #   "処理": "入力は許可しない（許可はInputGate.armだけが行う）。",
    #   "引数": [],
    #   "戻り値": "bool: 作成できればTrue"
    # }
    def create(self) -> bool: ...


# {
#   "責務": "ProcessAdapter: 保存済みprofileの対象processを操作する契約",
#   "フィールド": "実装側で定義する"
# }
class ProcessAdapter(Protocol):
    # {
    #   "責務": "current: attach中の対象processを返す",
    #   "処理": "対象が起動していないと確認できる時だけNone（呼出し側は起動へ進む）。動作中かもしれない時や分からない時は例外にする。",
    #   "引数": "profile: 保存済みprofile",
    #   "戻り値": "ProcessRef | None: 対象process"
    # }
    def current(self, profile: LaunchProfile) -> ProcessRef | None: ...

    # {
    #   "責務": "is_running: processが動作中かを返す",
    #   "処理": "分からない時は例外にする。",
    #   "引数": "process: 対象process",
    #   "戻り値": "bool: 動作中ならTrue"
    # }
    def is_running(self, process: ProcessRef) -> bool: ...

    # {
    #   "責務": "verify: processがprofileの対象そのものかを確認する",
    #   "処理": "起動ごとの値と実行対象を照合する。",
    #   "引数": "profile: 保存済みprofile, process: 対象process",
    #   "戻り値": "bool: 対象だと確認できればTrue"
    # }
    def verify(self, profile: LaunchProfile, process: ProcessRef) -> bool: ...

    # {
    #   "責務": "request_close: 穏当な終了を要求する",
    #   "処理": "要求を送るだけで、終了は待たない。",
    #   "引数": "process: 対象process",
    #   "戻り値": []
    # }
    def request_close(self, process: ProcessRef) -> None: ...

    # {
    #   "責務": "wait_exit: processの終了を上限時間まで待つ",
    #   "処理": "timeoutを超えて待たない。",
    #   "引数": "process: 対象process, timeout: 上限秒",
    #   "戻り値": "bool: 終了を確認できればTrue"
    # }
    def wait_exit(self, process: ProcessRef, timeout: float) -> bool: ...

    # {
    #   "責務": "force_terminate: 対象processを強制終了する",
    #   "処理": "profileが許可した場合だけ呼ばれる。",
    #   "引数": "process: 対象process",
    #   "戻り値": []
    # }
    def force_terminate(self, process: ProcessRef) -> None: ...

    # {
    #   "責務": "launch: 保存済みprofileの内容で対象アプリを起動する",
    #   "処理": "起動内容はprofileだけから決める。timeoutを超えて待たない。",
    #   "引数": "profile: 保存済みprofile, timeout: 上限秒",
    #   "戻り値": "ProcessRef | None: 起動したprocess。失敗はNone"
    # }
    def launch(self, profile: LaunchProfile, timeout: float) -> ProcessRef | None: ...


# {
#   "責務": "WindowAdapter: 対象windowの取得と同一性確認の契約",
#   "フィールド": "実装側で定義する"
# }
class WindowAdapter(Protocol):
    # {
    #   "責務": "current: 選択中の対象windowを返す",
    #   "処理": "無ければNone。",
    #   "引数": "profile: 保存済みprofile",
    #   "戻り値": "WindowRef | None: 対象window"
    # }
    def current(self, profile: LaunchProfile) -> WindowRef | None: ...

    # {
    #   "責務": "acquire: 起動したprocessの対象windowを再取得して選択する",
    #   "処理": "timeoutを超えて待たない。候補が一意でなければNone。以後のcurrentはこのwindowを返す。",
    #   "引数": "profile: 保存済みprofile, process: 起動したprocess, timeout: 上限秒",
    #   "戻り値": "WindowRef | None: 対象window"
    # }
    def acquire(
        self, profile: LaunchProfile, process: ProcessRef, timeout: float
    ) -> WindowRef | None: ...

    # {
    #   "責務": "verify: windowがprofileとprocessの対象そのものかを確認する",
    #   "処理": "所有processと窓の特徴を照合する。",
    #   "引数": "profile: 保存済みprofile, process: 対象process, window: 対象window",
    #   "戻り値": "bool: 対象だと確認できればTrue"
    # }
    def verify(
        self, profile: LaunchProfile, process: ProcessRef, window: WindowRef
    ) -> bool: ...


# {
#   "責務": "LaunchProfileStore: 利用者が保存したLaunch Profileを読む契約",
#   "フィールド": "実装側で定義する"
# }
class LaunchProfileStore(Protocol):
    # {
    #   "責務": "load: 保存済みprofileを識別子で読む",
    #   "処理": "保存されていなければNone。",
    #   "引数": "profile_id: 識別子",
    #   "戻り値": "LaunchProfile | None: 保存済みprofile"
    # }
    def load(self, profile_id: str) -> LaunchProfile | None: ...


# {
#   "責務": "TransitionJournal: 遷移の記録先の契約（EventJournal.appendと同じ形）",
#   "フィールド": "実装側で定義する"
# }
class TransitionJournal(Protocol):
    # {
    #   "責務": "append: 遷移の1段階を記録する",
    #   "処理": "Sessionを閉じた後も書けること。",
    #   "引数": "event_type: 種類, status: 段階の結果, correlation_id: 遷移の識別子, payload: JSON値だけの辞書",
    #   "戻り値": "object: 記録結果（使わない）"
    # }
    def append(
        self,
        event_type: str,
        *,
        status: str | None = None,
        correlation_id: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> object: ...
