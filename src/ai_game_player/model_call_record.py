"""モデル呼び出しの選択と実際の実行を、Session Event Journalへ分けて記録する。

設計: doc/design/issue-627-model-call-evidence.md
静的な設定から読込みや実行の成功を推測しない。秘密値・prompt本文・画像・接続先URLは記録しない。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, TypeVar
from urllib.error import URLError
from uuid import uuid4

from ai_game_player.decision_withheld import DecisionWithheld
from ai_game_player.event_journal import EventJournal, EventJournalError

STARTED_EVENT = "model_call.started"
FINISHED_EVENT = "model_call.finished"
RECORD_SCHEMA_VERSION = 1
# 記録する文字列の上限（文字数）と、代替理由の件数の上限。
MAX_VALUE_LENGTH = 128
MAX_FALLBACK_REASONS = 8

_LOGGER = logging.getLogger(__name__)
_Result = TypeVar("_Result")


# {
#   "責務": {"CallKind": "モデル呼び出しの種別を区別する。"},
#   "フィールド": {"値": "判断・条件付き意味評価・GUI直接状態評価・OCR。接続済みは判断だけ"}
# }
class CallKind(str, Enum):
    DECISION = "decision"
    OUTCOME_SEMANTIC = "outcome_semantic"
    GUI_STATE_EVALUATION = "gui_state_evaluation"
    OCR = "ocr"


# {
#   "責務": {"FactState": "記録した事実が確認できたかを区別する。"},
#   "フィールド": {"値": "確認・未確認・対象外"}
# }
class FactState(str, Enum):
    CONFIRMED = "confirmed"
    UNCONFIRMED = "unconfirmed"
    NOT_APPLICABLE = "not_applicable"


# {
#   "責務": {"Fact": "1つの事実を、確認状態・値・理由の組で表す。"},
#   "フィールド": {"state": "FactStateの値", "value": "確認できた値。無ければNone", "reason": "未確認・対象外の理由"}
# }
@dataclass(frozen=True)
class Fact:
    state: str
    value: Any = None
    reason: str | None = None


# {
#   "責務": {"SelectionFacts": "Session構成でProviderを解決した時点の事実を保持する。"},
#   "フィールド": {"requested": "設定で要求したProvider名", "manifest_id": "選んだManifest ID", "capabilities": "Manifestが宣言する能力", "degraded": "代替や機能低下の有無", "reasons": "使わなかった候補のIDと理由の分類"}
# }
@dataclass(frozen=True)
class SelectionFacts:
    requested: str
    manifest_id: str
    capabilities: tuple[str, ...]
    degraded: bool
    reasons: tuple[tuple[str, str], ...]


# {
#   "責務": "記録へ入れる文字列を、制御文字なし・上限長に整える。",
#   "処理": ["印字できる文字だけを残す", "上限で切る"],
#   "引数": {"value": "整える値"},
#   "戻り値": {"str": "整えた文字列"}
# }
def _bounded(value: object) -> str:
    text = "".join(ch for ch in str(value) if ch.isprintable())
    return text[:MAX_VALUE_LENGTH]


# {
#   "責務": "解決結果から選択の事実を作る。理由の本文は例外の文言を含み得るため分類だけを残す。",
#   "処理": ["理由の最初の区切りより前を分類にする", "件数を上限で切る"],
#   "引数": {"requested": "要求した名前", "manifest_id": "選んだID", "capabilities": "宣言された能力", "degraded": "代替の有無", "reasons": "manifest_idとreasonを持つ失敗の列"},
#   "戻り値": {"SelectionFacts": "選択の事実"}
# }
def selection_facts(
    requested: str,
    manifest_id: str,
    capabilities: object,
    degraded: bool,
    reasons: tuple[Any, ...],
) -> SelectionFacts:
    return SelectionFacts(
        _bounded(requested),
        _bounded(manifest_id),
        tuple(sorted(_bounded(item) for item in capabilities)),  # type: ignore[attr-defined]
        bool(degraded),
        tuple(
            (
                _bounded(item.manifest_id),
                _bounded(str(item.reason).split(":", 1)[0].split(" (", 1)[0]),
            )
            for item in reasons[:MAX_FALLBACK_REASONS]
        ),
    )


# {
#   "責務": "失敗が時間切れかを、例外と原因の連なりから判定する。",
#   "処理": ["例外・原因・URLErrorのreasonをたどりTimeoutErrorを探す"],
#   "引数": {"error": "呼び出しで送出された例外"},
#   "戻り値": {"bool": "時間切れならTrue"}
# }
def _is_timeout(error: BaseException) -> bool:
    pending: list[object] = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, TimeoutError):
            return True
        pending.append(current.__cause__)
        if isinstance(current, URLError):
            pending.append(current.reason)
    return False


# {
#   "責務": "呼び出し前に分かる事実（対応可能・設定済み・今回選択・送信範囲・代替）を作る。",
#   "処理": ["選択の事実が無ければ未確認にする", "Providerが公開する静的な識別だけを読む", "モデルを使わないProviderは対象外にする"],
#   "引数": {"provider": "呼び出すProvider"},
#   "戻り値": {"dict": "payloadの部分辞書"}
# }
def _static_facts(provider: object) -> dict[str, Any]:
    selection = getattr(provider, "model_call_selection", None)
    describe = getattr(provider, "describe_model_call", None)
    identity: Mapping[str, Any] = describe() if callable(describe) else {}
    if isinstance(selection, SelectionFacts):
        supported = Fact(
            FactState.CONFIRMED.value,
            list(selection.capabilities),
            "登録上の宣言",
        )
        selected = Fact(FactState.CONFIRMED.value, selection.manifest_id)
        requested: str | None = selection.requested
        fallback = {
            "state": FactState.CONFIRMED.value,
            "used": selection.degraded,
            "reasons": [
                {"manifest_id": manifest_id, "reason": reason}
                for manifest_id, reason in selection.reasons
            ],
        }
    else:
        unknown = "Session構成の選択記録がない"
        supported = Fact(FactState.UNCONFIRMED.value, reason=unknown)
        selected = Fact(FactState.UNCONFIRMED.value, reason=unknown)
        requested = None
        fallback = {
            "state": FactState.UNCONFIRMED.value,
            "used": None,
            "reasons": [],
        }
    if identity.get("uses_model") is False:
        model = Fact(FactState.NOT_APPLICABLE.value, reason="モデルを使わない")
    elif identity.get("configured_model"):
        model = Fact(FactState.CONFIRMED.value, _bounded(identity["configured_model"]))
    else:
        model = Fact(
            FactState.UNCONFIRMED.value, reason="Providerが設定モデルを公開しない"
        )
    return {
        "supported": asdict(supported),
        "configured": {
            "requested_provider": requested,
            "provider": _bounded(identity.get("provider") or type(provider).__name__),
            "model": asdict(model),
        },
        "selected": asdict(selected),
        "destination": identity.get("destination", "unconfirmed"),
        "input_format": identity.get("input_format", "unconfirmed"),
        "sent_scope": identity.get("sent_scope", "未確認"),
        "fallback": fallback,
    }


# {
#   "責務": "呼び出し後に分かる事実（読込み確認・実際の呼び出し）を作る。",
#   "処理": ["読込みは確認手段がないため未確認にする", "Providerの呼び出し証拠がある場合だけ送出・応答・応答モデル名を確認にする"],
#   "引数": {"provider": "呼び出したProvider", "completed": "呼び出しが値を返したか"},
#   "戻り値": {"dict": "payloadの部分辞書"}
# }
def _observed_facts(provider: object, completed: bool) -> dict[str, Any]:
    describe = getattr(provider, "describe_model_call", None)
    identity: Mapping[str, Any] = describe() if callable(describe) else {}
    if identity.get("uses_model") is False:
        not_applicable = asdict(
            Fact(FactState.NOT_APPLICABLE.value, reason="モデルを使わない")
        )
        return {
            "load_confirmed": not_applicable,
            "actual": {
                "call": asdict(
                    Fact(
                        FactState.CONFIRMED.value
                        if completed
                        else FactState.UNCONFIRMED.value,
                        "in_process" if completed else None,
                    )
                ),
                "model": not_applicable,
                "model_version": not_applicable,
            },
        }
    evidence = getattr(provider, "last_call_evidence", None)
    if not isinstance(evidence, Mapping):
        call = Fact(FactState.UNCONFIRMED.value, reason="Providerの呼び出し証拠がない")
        model = Fact(FactState.UNCONFIRMED.value, reason=call.reason)
    else:
        if evidence.get("responded"):
            call = Fact(FactState.CONFIRMED.value, "responded")
        else:
            call = Fact(
                FactState.UNCONFIRMED.value,
                reason="要求は送出したが応答を確認できない",
            )
        served = evidence.get("served_model")
        model = (
            Fact(FactState.CONFIRMED.value, _bounded(served), "サービス応答の申告")
            if isinstance(served, str) and served
            else Fact(
                FactState.UNCONFIRMED.value,
                reason="サービス応答にモデル名がない",
            )
        )
    return {
        "load_confirmed": asdict(
            Fact(FactState.UNCONFIRMED.value, reason="読込み状態を取得していない")
        ),
        "actual": {
            "call": asdict(call),
            "model": asdict(model),
            "model_version": asdict(
                Fact(FactState.UNCONFIRMED.value, reason="モデル版を取得していない")
            ),
        },
    }


# {
#   "責務": "記録eventを観測専用として追記する。記録の失敗は判断へ影響させない。",
#   "処理": ["best_effortで追記する", "失敗は例外型名だけを警告logへ残す"],
#   "引数": {"journal": "Session Journal", "event_type": "event種別", "request_id": "呼び出しID", "status": "状態", "snapshot_id": "判断のsnapshot", "payload": "記録内容"},
#   "戻り値": []
# }
def _append(
    journal: EventJournal,
    event_type: str,
    request_id: str,
    status: str,
    snapshot_id: str | None,
    payload: Mapping[str, Any],
) -> None:
    try:
        journal.append(
            event_type,
            event_id=f"{event_type}.{request_id}",
            status=status,
            snapshot_id=snapshot_id,
            correlation_id=request_id,
            payload=payload,
            best_effort=True,
        )
    except EventJournalError as error:
        _LOGGER.warning("model call was not recorded error=%s", type(error).__name__)


# {
#   "責務": "Provider呼び出しを1回実行し、開始と結果をSession Journalへ記録する。",
#   "処理": ["Journalが無ければそのまま呼ぶ", "開始eventを書く", "前回の呼び出し証拠を消して呼ぶ", "完了・失敗・時間切れ・保留を書き、例外はそのまま送出する"],
#   "引数": {"journal": "記録先。Noneなら記録しない", "provider": "呼び出すProvider", "invoke": "呼び出し本体", "snapshot_id": "判断のsnapshot", "kind": "呼び出し種別"},
#   "戻り値": {"object": "invokeの戻り値"},
#   "エラー": {"Exception": "invokeが送出した例外をそのまま送出する"}
# }
def record_model_call(
    journal: EventJournal | None,
    provider: object,
    invoke: Callable[[], _Result],
    *,
    snapshot_id: str | None = None,
    kind: CallKind = CallKind.DECISION,
) -> _Result:
    if journal is None:
        return invoke()
    request_id = uuid4().hex
    payload: dict[str, Any] = {
        "schema": RECORD_SCHEMA_VERSION,
        "call_kind": kind.value,
        "request_id": request_id,
        **_static_facts(provider),
    }
    _append(journal, STARTED_EVENT, request_id, "started", snapshot_id, payload)
    if hasattr(provider, "last_call_evidence"):
        setattr(provider, "last_call_evidence", None)
    started_ns = time.monotonic_ns()

    # {
    #   "責務": "呼び出しの結果eventを書く。",
    #   "処理": ["経過時間と呼び出し後の事実を加えて追記する"],
    #   "引数": {"status": "結果", "error": "失敗時の例外"},
    #   "戻り値": []
    # }
    def finish(status: str, error: BaseException | None = None) -> None:
        _append(
            journal,
            FINISHED_EVENT,
            request_id,
            status,
            snapshot_id,
            {
                **payload,
                **_observed_facts(provider, status == "completed"),
                "duration_ms": (time.monotonic_ns() - started_ns) // 1_000_000,
                "error_type": type(error).__name__ if error is not None else None,
            },
        )

    try:
        result = invoke()
    except DecisionWithheld:
        finish("withheld")
        raise
    except Exception as error:
        finish("timed_out" if _is_timeout(error) else "failed", error)
        raise
    finish("completed")
    return result
