"""#438 区切り・条件つきの停止（Deferred Stop）を境界イベントから判定する純粋な方針。

実行経路・GameSessionController・run_controlには接続しない。停止の意味解釈（#437）も持たない。
時刻・イベントはすべて引数で受け取り、関数内で時計を読まない（fake clockで決定論的に試験できる）。
強制停止の対象は、ホストの明示操作・Emergency Stop・Playerが受諾した提案に限る。友達の発言は停止の根拠にしない。
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum

# 停止指示の版。版が違う指示は安全側で即時停止する。
SCHEMA_VERSION = 1


# {
#   "責務": ["StopMode: 停止のタイミングの種類を表す"],
#   "フィールド": [
#     "NOW: 次の安全なcontrol tickで停止",
#     "AFTER_CURRENT_ACTION: 実行中のactionが完了した後に停止",
#     "AT_SAFE_BOUNDARY: 指定されたsafe boundaryで停止",
#     "AFTER_CURRENT_TASK: 指定されたTaskが完了・失敗・取消された後に停止",
#     "AFTER_CONDITION: 指定された条件が成立した後に停止"
#   ]
# }
class StopMode(str, Enum):
    NOW = "now"
    AFTER_CURRENT_ACTION = "after_current_action"
    AT_SAFE_BOUNDARY = "at_safe_boundary"
    AFTER_CURRENT_TASK = "after_current_task"
    AFTER_CONDITION = "after_condition"


# {
#   "責務": ["FallbackPolicy: 停止が期限に達した時の扱いを表す"],
#   "フィールド": [
#     "STOP_NOW: 期限で停止する",
#     "ASK_USER: 期限で停止せず、ユーザーの確認待ち（ASK_USER判定）にする。確認UIは残件",
#     "KEEP_WAITING_BOUNDED: 期限後も延長期限（extension_deadline_ms）まで境界を待ち、それを過ぎたら停止する"
#   ]
# }
class FallbackPolicy(str, Enum):
    STOP_NOW = "stop_now"
    ASK_USER = "ask_user"
    KEEP_WAITING_BOUNDED = "keep_waiting_bounded"


# {
#   "責務": ["StopSource: 停止指示の発信元を表す"],
#   "フィールド": [
#     "HOST_OPERATOR: ホストの明示操作",
#     "EMERGENCY_HOTKEY: 緊急停止のホットキー",
#     "PLAYER_ACCEPTED_SUGGESTION: Playerが受諾した提案",
#     "FRIEND_UTTERANCE: 友達の発言（受諾されていないもの。停止の根拠にしない）"
#   ]
# }
class StopSource(str, Enum):
    HOST_OPERATOR = "host_operator"
    EMERGENCY_HOTKEY = "emergency_hotkey"
    PLAYER_ACCEPTED_SUGGESTION = "player_accepted_suggestion"
    FRIEND_UTTERANCE = "friend_utterance"


# {
#   "責務": ["BoundaryKind: 境界イベントの種類を表す"],
#   "フィールド": [
#     "NONE: 境界ではない通常のtick",
#     "ACTION_COMPLETED: actionの完了",
#     "SAFE_BOUNDARY: 安全な区切り",
#     "TASK_COMPLETED・TASK_FAILED・TASK_CANCELLED: Taskの終了",
#     "CONDITION_MET: 条件の成立"
#   ]
# }
class BoundaryKind(str, Enum):
    NONE = "none"
    ACTION_COMPLETED = "action_completed"
    SAFE_BOUNDARY = "safe_boundary"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    TASK_CANCELLED = "task_cancelled"
    CONDITION_MET = "condition_met"


# {
#   "責務": ["StopDecision: 停止指示1件、または全体に対する判定を表す"],
#   "フィールド": [
#     "CONTINUE: 停止しない（待機中を含む）",
#     "STOP_NOW: 次のcontrol tickで停止する",
#     "REJECT: 停止の根拠として採らない",
#     "DISCARD_STALE: 古いsession・generationの指示として破棄する"
#   ]
# }
class StopDecision(str, Enum):
    CONTINUE = "continue"
    STOP_NOW = "stop_now"
    ASK_USER = "ask_user"
    REJECT = "reject"
    DISCARD_STALE = "discard_stale"


# {
#   "責務": ["StopIntentState: Journalへ表示する停止指示の状態を表す"],
#   "フィールド": [
#     "WAITING_FOR_BOUNDARY: 境界を待っている",
#     "WAITING_FOR_CONDITION: 条件の成立を待っている",
#     "STOPPING_NOW: 停止を確定した",
#     "EXPIRED_STOP: 期限超過で停止を確定した",
#     "ASKING_USER: 期限超過後、ユーザーの確認を待っている（停止はしない）",
#     "EXTENDED_WAITING: 期限後の延長期間中、境界を待っている",
#     "REJECTED: 停止の根拠として採らなかった",
#     "DISCARDED_STALE: 古い世代のため破棄した"
#   ]
# }
class StopIntentState(str, Enum):
    WAITING_FOR_BOUNDARY = "waiting_for_boundary"
    WAITING_FOR_CONDITION = "waiting_for_condition"
    STOPPING_NOW = "stopping_now"
    EXPIRED_STOP = "expired_stop"
    ASKING_USER = "asking_user"
    EXTENDED_WAITING = "extended_waiting"
    REJECTED = "rejected"
    DISCARDED_STALE = "discarded_stale"


# {
#   "責務": ["StopIntentError: 停止指示または境界イベントの型・範囲・必須IDの不正を表す"],
#   "フィールド": ["なし（メッセージで不正の内容を示す）"]
# }
class StopIntentError(ValueError):
    pass


# {
#   "責務": ["_require_text: 空でない文字列の値を検査する"],
#   "処理": ["str型で、空白のみでないことを確かめる"],
#   "引数": ["name: 項目名", "value: 検査する値"],
#   "戻り値": ["[]"],
#   "エラー": ["StopIntentError: 文字列でない、または空"]
# }
def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise StopIntentError(f"{name}は空でない文字列である必要があります")


# {
#   "責務": ["_require_optional_text: 省略可能な文字列の値を検査する"],
#   "処理": ["Noneなら許可し、それ以外は_require_textで検査する"],
#   "引数": ["name: 項目名", "value: 検査する値またはNone"],
#   "戻り値": ["[]"],
#   "エラー": ["StopIntentError: 文字列でない、または空"]
# }
def _require_optional_text(name: str, value: object) -> None:
    if value is not None:
        _require_text(name, value)


# {
#   "責務": ["_require_non_negative_int: bool以外の0以上の整数を検査する"],
#   "処理": ["boolを除外して整数型かを確かめ、0未満を拒否する"],
#   "引数": ["name: 項目名", "value: 検査する値"],
#   "戻り値": ["[]"],
#   "エラー": ["StopIntentError: 整数でない、bool、または負の値"]
# }
def _require_non_negative_int(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StopIntentError(f"{name}は0以上の整数である必要があります")


# {
#   "責務": ["_enum_or_none: 生の値を列挙へ変換し、不明な値はNoneにする"],
#   "処理": ["既に列挙なら返し、文字列なら列挙の値として照合する。それ以外はNone"],
#   "引数": ["enum_type: 変換先の列挙", "value: 生の値"],
#   "戻り値": ["列挙の値、または不明ならNone"]
# }
def _enum_or_none(enum_type: type[Enum], value: object) -> Enum | None:
    if isinstance(value, enum_type):
        return value
    if isinstance(value, str):
        try:
            return enum_type(value)
        except ValueError:
            return None
    return None


# {
#   "責務": ["StopProvenance: 停止指示の発信元と参照IDを表す。秘密や個人情報は含めない"],
#   "フィールド": [
#     "source: 発信元。不明な場合はNone",
#     "reference: 参照ID（操作ID・発言ID等の非秘密の識別子）"
#   ]
# }
@dataclass(frozen=True)
class StopProvenance:
    source: StopSource | None
    reference: str

    # {
    #   "責務": ["__post_init__: 発信元と参照IDの型を検査する"],
    #   "処理": ["sourceがNoneまたはStopSourceであること、referenceが空でない文字列であることを確かめる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["StopIntentError: 型の不正"]
    # }
    def __post_init__(self) -> None:
        if self.source is not None and not isinstance(self.source, StopSource):
            raise StopIntentError("sourceはStopSourceまたはNoneである必要があります")
        _require_text("reference", self.reference)


# {
#   "責務": ["StopIntent: 版つきの停止指示。modeごとの拘束IDで、どの境界で止めるかを表す"],
#   "フィールド": [
#     "schema_version: 指示の版（1）",
#     "intent_id: 指示の識別子",
#     "session_id・generation: 発行されたsessionと世代。不一致の境界では破棄する",
#     "mode: 停止のタイミング。不明な場合はNone",
#     "requested_at_turn: 指示が出た時のturn番号",
#     "provenance: 発信元。不明な場合はNone",
#     "fallback: 期限に達した時の扱い。不明な場合はNone",
#     "deadline_ms: 期限（monotonic ms）。Noneなら期限なし",
#     "extension_deadline_ms: KEEP_WAITING_BOUNDEDの延長期限（monotonic ms）。deadline_msより後であること",
#     "action_id・task_id・condition_id・boundary_type: modeが拘束する対象"
#   ]
# }
@dataclass(frozen=True)
class StopIntent:
    intent_id: str
    session_id: str
    generation: int
    mode: StopMode | None
    requested_at_turn: int
    provenance: StopProvenance | None
    fallback: FallbackPolicy | None = FallbackPolicy.STOP_NOW
    deadline_ms: int | None = None
    extension_deadline_ms: int | None = None
    action_id: str | None = None
    task_id: str | None = None
    boundary_type: str | None = None
    condition_id: str | None = None
    schema_version: int = SCHEMA_VERSION

    # {
    #   "責務": ["__post_init__: 停止指示の型と、modeごとの必須拘束IDを検査する"],
    #   "処理": ["列挙・ID・整数の型を確かめ、modeに対応する拘束IDが無ければ拒否する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["StopIntentError: 型の不正、範囲外、必須IDの欠落"]
    # }
    def __post_init__(self) -> None:
        _require_text("intent_id", self.intent_id)
        _require_text("session_id", self.session_id)
        _require_non_negative_int("generation", self.generation)
        _require_non_negative_int("requested_at_turn", self.requested_at_turn)
        _require_non_negative_int("schema_version", self.schema_version)
        if self.mode is not None and not isinstance(self.mode, StopMode):
            raise StopIntentError("modeはStopModeまたはNoneである必要があります")
        if self.provenance is not None and not isinstance(
            self.provenance, StopProvenance
        ):
            raise StopIntentError(
                "provenanceはStopProvenanceまたはNoneである必要があります"
            )
        if self.fallback is not None and not isinstance(self.fallback, FallbackPolicy):
            raise StopIntentError(
                "fallbackはFallbackPolicyまたはNoneである必要があります"
            )
        if self.deadline_ms is not None:
            _require_non_negative_int("deadline_ms", self.deadline_ms)
        if self.extension_deadline_ms is not None:
            _require_non_negative_int(
                "extension_deadline_ms", self.extension_deadline_ms
            )
        for name in ("action_id", "task_id", "boundary_type", "condition_id"):
            _require_optional_text(name, getattr(self, name))
        required = _REQUIRED_BINDING.get(self.mode) if self.mode is not None else None
        if required is not None and getattr(self, required) is None:
            raise StopIntentError(f"modeに対して{required}が必要です")
        self._check_fallback_deadlines()

    # {
    #   "責務": ["_check_fallback_deadlines: fallbackと期限の組み合わせが有限の待ちになるかを検査する"],
    #   "処理": [
    #     "KEEP_WAITING_BOUNDEDは期限と延長期限の両方を要求し、延長期限は期限より後であること",
    #     "延長期限はKEEP_WAITING_BOUNDEDでだけ使う"
    #   ],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["StopIntentError: 期限の組み合わせが不正"]
    # }
    def _check_fallback_deadlines(self) -> None:
        if self.fallback == FallbackPolicy.KEEP_WAITING_BOUNDED:
            if self.deadline_ms is None or self.extension_deadline_ms is None:
                raise StopIntentError(
                    "KEEP_WAITING_BOUNDEDにはdeadline_msとextension_deadline_msが必要です"
                )
            if self.extension_deadline_ms <= self.deadline_ms:
                raise StopIntentError(
                    "extension_deadline_msはdeadline_msより後である必要があります"
                )
        elif self.extension_deadline_ms is not None:
            raise StopIntentError(
                "extension_deadline_msはKEEP_WAITING_BOUNDEDでだけ使います"
            )


# {
#   "責務": ["_REQUIRED_BINDING: modeごとに必要な拘束IDの項目名を示す"],
#   "フィールド": ["StopModeから項目名への対応。NOWは拘束IDを要さない"]
# }
_REQUIRED_BINDING: dict[StopMode, str] = {
    StopMode.AFTER_CURRENT_ACTION: "action_id",
    StopMode.AT_SAFE_BOUNDARY: "boundary_type",
    StopMode.AFTER_CURRENT_TASK: "task_id",
    StopMode.AFTER_CONDITION: "condition_id",
}


# {
#   "責務": ["BoundaryEvent: 判定に渡す境界イベント。時刻は注入された値を使う"],
#   "フィールド": [
#     "session_id・generation: 現在のsessionと世代",
#     "now_ms: 注入されたmonotonic時刻（ms）",
#     "kind: 境界の種類",
#     "emergency_active: Emergency Stopが有効か",
#     "fatal_safety_stop: 致命的な安全停止が発生したか",
#     "action_id・task_id・boundary_type・condition_id: 境界が指す対象"
#   ]
# }
@dataclass(frozen=True)
class BoundaryEvent:
    session_id: str
    generation: int
    now_ms: int
    kind: BoundaryKind = BoundaryKind.NONE
    emergency_active: bool = False
    fatal_safety_stop: bool = False
    action_id: str | None = None
    task_id: str | None = None
    boundary_type: str | None = None
    condition_id: str | None = None

    # {
    #   "責務": ["__post_init__: 境界イベントの型と範囲を検査する"],
    #   "処理": ["ID・整数・bool・列挙の型を確かめる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["StopIntentError: 型・範囲の不正"]
    # }
    def __post_init__(self) -> None:
        _require_text("session_id", self.session_id)
        _require_non_negative_int("generation", self.generation)
        _require_non_negative_int("now_ms", self.now_ms)
        if not isinstance(self.kind, BoundaryKind):
            raise StopIntentError("kindはBoundaryKindである必要があります")
        if not isinstance(self.emergency_active, bool) or not isinstance(
            self.fatal_safety_stop, bool
        ):
            raise StopIntentError(
                "emergency_activeとfatal_safety_stopはboolである必要があります"
            )
        for name in ("action_id", "task_id", "boundary_type", "condition_id"):
            _require_optional_text(name, getattr(self, name))


# {
#   "責務": ["IntentVerdict: 停止指示1件の判定と状態を表す"],
#   "フィールド": ["intent_id: 対象の指示", "decision: 判定", "state: Journal向けの状態", "reason: 判定理由の説明"]
# }
@dataclass(frozen=True)
class IntentVerdict:
    intent_id: str
    decision: StopDecision
    state: StopIntentState
    reason: str


# {
#   "責務": ["StopPolicyResult: 全停止指示に対する判定の集約結果を表す"],
#   "フィールド": ["decision: 全体の判定（STOP_NOW・ASK_USER・CONTINUEのいずれか）", "verdicts: 指示ごとの判定", "reason: 全体の理由"]
# }
@dataclass(frozen=True)
class StopPolicyResult:
    decision: StopDecision
    verdicts: tuple[IntentVerdict, ...]
    reason: str


# {
#   "責務": ["parse_stop_intent: 生の辞書から停止指示を作り、不明な値はNoneとして残す"],
#   "処理": ["modeと発信元を列挙へ変換し、不明な値はNoneにする。版が整数でなければ0として不一致にする"],
#   "引数": ["raw: 解析する辞書（intent_id・session_id・generation・mode・requested_at_turn・provenance等）"],
#   "戻り値": ["StopIntent: 不明な値をNoneで含む停止指示"],
#   "エラー": ["StopIntentError: 構造上の型不正（不明な値は除く）"]
# }
def parse_stop_intent(raw: Mapping[str, object]) -> StopIntent:
    provenance_raw = raw.get("provenance")
    provenance: StopProvenance | None = None
    if isinstance(provenance_raw, Mapping):
        source = _enum_or_none(StopSource, provenance_raw.get("source"))
        provenance = StopProvenance(
            source=source if isinstance(source, StopSource) else None,
            reference=str(provenance_raw.get("reference", "")),
        )
    version = raw.get("schema_version", SCHEMA_VERSION)
    if isinstance(version, bool) or not isinstance(version, int):
        version = 0
    mode = _enum_or_none(StopMode, raw.get("mode"))
    fallback = _enum_or_none(
        FallbackPolicy, raw.get("fallback", FallbackPolicy.STOP_NOW.value)
    )
    return StopIntent(
        intent_id=str(raw.get("intent_id", "")),
        session_id=str(raw.get("session_id", "")),
        generation=raw.get("generation", -1),  # type: ignore[arg-type]
        mode=mode if isinstance(mode, StopMode) else None,
        requested_at_turn=raw.get("requested_at_turn", -1),  # type: ignore[arg-type]
        provenance=provenance,
        fallback=fallback if isinstance(fallback, FallbackPolicy) else None,
        deadline_ms=raw.get("deadline_ms"),  # type: ignore[arg-type]
        extension_deadline_ms=raw.get("extension_deadline_ms"),  # type: ignore[arg-type]
        action_id=_optional_str(raw.get("action_id")),
        task_id=_optional_str(raw.get("task_id")),
        boundary_type=_optional_str(raw.get("boundary_type")),
        condition_id=_optional_str(raw.get("condition_id")),
        schema_version=version,
    )


# {
#   "責務": ["_optional_str: 値が文字列ならそのまま、それ以外はNoneを返す"],
#   "処理": ["str型なら返し、それ以外（Noneを含む）はNoneにする"],
#   "引数": ["value: 生の値"],
#   "戻り値": ["str | None: 文字列または不在"]
# }
def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


# {
#   "責務": ["_match_boundary: 境界イベントが指示のmodeの成立条件を満たすかを返す"],
#   "処理": ["modeごとに、種類と拘束IDが両方一致した時だけTrueにする"],
#   "引数": ["intent: 判定する停止指示（modeは既知）", "event: 境界イベント"],
#   "戻り値": ["bool: 成立した時True"]
# }
def _match_boundary(intent: StopIntent, event: BoundaryEvent) -> bool:
    if intent.mode == StopMode.AFTER_CURRENT_ACTION:
        return (
            event.kind == BoundaryKind.ACTION_COMPLETED
            and event.action_id == intent.action_id
        )
    if intent.mode == StopMode.AT_SAFE_BOUNDARY:
        return (
            event.kind == BoundaryKind.SAFE_BOUNDARY
            and event.boundary_type == intent.boundary_type
        )
    if intent.mode == StopMode.AFTER_CURRENT_TASK:
        return (
            event.kind
            in (
                BoundaryKind.TASK_COMPLETED,
                BoundaryKind.TASK_FAILED,
                BoundaryKind.TASK_CANCELLED,
            )
            and event.task_id == intent.task_id
        )
    if intent.mode == StopMode.AFTER_CONDITION:
        return (
            event.kind == BoundaryKind.CONDITION_MET
            and event.condition_id == intent.condition_id
        )
    return False


# {
#   "責務": ["_verdict: 指示1件の判定結果を作る"],
#   "処理": ["判定・状態・理由を1つのIntentVerdictにまとめる"],
#   "引数": ["intent_id: 指示ID", "decision: 判定", "state: 状態", "reason: 理由"],
#   "戻り値": ["IntentVerdict: 判定結果"]
# }
def _verdict(
    intent_id: str, decision: StopDecision, state: StopIntentState, reason: str
) -> IntentVerdict:
    return IntentVerdict(
        intent_id=intent_id, decision=decision, state=state, reason=reason
    )


# {
#   "責務": ["_judge_intent: 1件の停止指示を、判定順に従って判定する"],
#   "処理": [
#     "発信元不明・友達の発言はREJECT",
#     "版・mode不明は安全側でSTOP_NOW",
#     "session・generation不一致はDISCARD_STALE",
#     "期限の等号を含む超過はSTOP_NOW",
#     "NOWは即時、それ以外は拘束IDの一致した境界でSTOP_NOW、一致しなければCONTINUE"
#   ],
#   "引数": ["intent: 判定する停止指示", "event: 境界イベント（Emergencyは呼出し前に処理済み）"],
#   "戻り値": ["IntentVerdict: 判定結果"]
# }
def _judge_intent(intent: StopIntent, event: BoundaryEvent) -> IntentVerdict:
    # 発信元が分からない、または友達の発言は強制停止の根拠にしない。
    if intent.provenance is None or intent.provenance.source is None:
        return _verdict(
            intent.intent_id,
            StopDecision.REJECT,
            StopIntentState.REJECTED,
            "発信元が不明のため停止の根拠にしません",
        )
    if intent.provenance.source == StopSource.FRIEND_UTTERANCE:
        return _verdict(
            intent.intent_id,
            StopDecision.REJECT,
            StopIntentState.REJECTED,
            "受諾されていない友達の発言は停止の根拠にしません",
        )
    # 版・modeが不明な指示は、停止の意図が残っている可能性があるため安全側で止める。
    if intent.schema_version != SCHEMA_VERSION or intent.mode is None:
        return _verdict(
            intent.intent_id,
            StopDecision.STOP_NOW,
            StopIntentState.STOPPING_NOW,
            "版またはmodeが不明のため安全側で即時停止します",
        )
    # 古いsession・世代の境界で止めない。
    if intent.session_id != event.session_id or intent.generation != event.generation:
        return _verdict(
            intent.intent_id,
            StopDecision.DISCARD_STALE,
            StopIntentState.DISCARDED_STALE,
            "session・世代が一致しない古い指示のため破棄します",
        )
    # NOWは期限より先に処理し、期限の設定で即時停止を妨げない。
    if intent.mode == StopMode.NOW:
        return _verdict(
            intent.intent_id,
            StopDecision.STOP_NOW,
            StopIntentState.STOPPING_NOW,
            "即時停止の指示です",
        )
    past_deadline = (
        intent.deadline_ms is not None and event.now_ms >= intent.deadline_ms
    )
    if past_deadline:
        expired = _judge_after_deadline(intent, event)
        if expired is not None:
            return expired
    if _match_boundary(intent, event):
        return _verdict(
            intent.intent_id,
            StopDecision.STOP_NOW,
            StopIntentState.STOPPING_NOW,
            "指定された境界が成立しました",
        )
    if past_deadline:
        return _verdict(
            intent.intent_id,
            StopDecision.CONTINUE,
            StopIntentState.EXTENDED_WAITING,
            "期限後の延長期間中で、境界の成立を待っています",
        )
    state = (
        StopIntentState.WAITING_FOR_CONDITION
        if intent.mode == StopMode.AFTER_CONDITION
        else StopIntentState.WAITING_FOR_BOUNDARY
    )
    return _verdict(
        intent.intent_id, StopDecision.CONTINUE, state, "境界の成立を待っています"
    )


# {
#   "責務": ["_judge_after_deadline: 期限に達した後のfallbackに従う判定を作る"],
#   "処理": [
#     "KEEP_WAITING_BOUNDEDで延長期限より前なら、判定しない（None）を返して境界待ちを続ける",
#     "ASK_USERはSTOP_NOWと区別したASK_USER判定を返す（停止しない。新しい行動は開始しない）",
#     "STOP_NOW・KEEP_WAITING_BOUNDEDの延長期限超過・fallback不明は停止する"
#   ],
#   "引数": ["intent: 期限に達した停止指示", "event: 境界イベント（期限判定の時刻を持つ）"],
#   "戻り値": ["IntentVerdict | None: 期限後の判定。延長期間中ならNone"]
# }
def _judge_after_deadline(
    intent: StopIntent, event: BoundaryEvent
) -> IntentVerdict | None:
    if (
        intent.fallback == FallbackPolicy.KEEP_WAITING_BOUNDED
        and intent.extension_deadline_ms is not None
        and event.now_ms < intent.extension_deadline_ms
    ):
        return None
    if intent.fallback == FallbackPolicy.ASK_USER:
        return _verdict(
            intent.intent_id,
            StopDecision.ASK_USER,
            StopIntentState.ASKING_USER,
            "期限超過のため停止せず、ユーザーの確認を待ちます（新しい行動は開始しません）",
        )
    fallback = intent.fallback.value if intent.fallback is not None else "未指定"
    return _verdict(
        intent.intent_id,
        StopDecision.STOP_NOW,
        StopIntentState.EXPIRED_STOP,
        f"期限超過のため停止します（fallback={fallback}）",
    )


# {
#   "責務": ["decide_stop: 境界イベントを受けて、停止すべきかを決定論的に判定する"],
#   "処理": [
#     "Emergencyまたは致命的な安全停止があれば、全指示を待たずSTOP_NOWにする",
#     "それ以外は指示ごとに判定し、1件でもSTOP_NOWなら全体をSTOP_NOWにする"
#   ],
#   "引数": [
#     "intents: 未完了の停止指示の列",
#     "event: 注入された時刻と境界の種類を持つイベント"
#   ],
#   "戻り値": ["StopPolicyResult: 全体の判定、指示ごとの判定と状態"],
#   "補足": ["副作用なし。同じ入力には同じ結果を返す"]
# }
def decide_stop(
    intents: Sequence[StopIntent], event: BoundaryEvent
) -> StopPolicyResult:
    # Emergencyは停止指示の検証より前に処理し、待機中の境界を待たない。
    if event.emergency_active or event.fatal_safety_stop:
        reason = "Emergency Stopまたは致命的な安全停止を優先して即時停止します"
        verdicts = tuple(
            _verdict(
                intent.intent_id,
                StopDecision.STOP_NOW,
                StopIntentState.STOPPING_NOW,
                reason,
            )
            for intent in intents
        )
        return StopPolicyResult(StopDecision.STOP_NOW, verdicts, reason)
    verdicts = tuple(_judge_intent(intent, event) for intent in intents)
    if any(verdict.decision == StopDecision.STOP_NOW for verdict in verdicts):
        return StopPolicyResult(
            StopDecision.STOP_NOW, verdicts, "停止指示が成立しました"
        )
    # 確認待ちは停止とは別の結果にする。呼出し側は新しい行動を開始せず確認を待つ。
    if any(verdict.decision == StopDecision.ASK_USER for verdict in verdicts):
        return StopPolicyResult(
            StopDecision.ASK_USER,
            verdicts,
            "期限超過のためユーザーの確認を待ちます（停止はしていません）",
        )
    return StopPolicyResult(StopDecision.CONTINUE, verdicts, "停止は成立していません")
