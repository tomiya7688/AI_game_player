"""モデル呼び出しの選択と実際の実行を、Session Event Journalへ分けて記録する。

設計: doc/design/issue-627-model-call-evidence.md
静的な設定から読込みや実行の成功を推測しない。秘密値・prompt本文・画像・接続先URLは記録しない。
"""

from __future__ import annotations

import logging
import re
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
# 保存を許す代替理由の分類。理由の本文は例外の文言を含み得るため、これ以外は "other" にする。
_REASON_CODES = (
    ("capability missing", "capability_missing"),
    ("remote fallback is not permitted", "remote_fallback_not_permitted"),
    ("provider factory is not registered", "factory_not_registered"),
    ("missing required dependencies", "missing_required_dependencies"),
    ("initialization failed", "initialization_failed"),
    ("cleanup after initialization failure", "cleanup_failed"),
    ("optional dependencies unavailable", "optional_dependencies_unavailable"),
    ("optional dependency availability is unknown", "optional_dependencies_unknown"),
)
# サービスが申告するモデル名として保存を許す形式（URLや本文らしい値は保存しない）。
_MODEL_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")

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
#   "フィールド": {"requested": "設定で要求したProvider名", "manifest_id": "選んだManifest ID", "capabilities": "Manifestが宣言する能力", "degraded": "代替や機能低下の有無", "fallback_used": "要求と違うManifestへ切り替えたか", "reasons": "使わなかった候補のIDと理由の分類コード"}
# }
@dataclass(frozen=True)
class SelectionFacts:
    requested: str
    manifest_id: str
    capabilities: tuple[str, ...]
    degraded: bool
    fallback_used: bool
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
#   "責務": "代替理由を許可した分類コードにする。未知の文言は保存しない。",
#   "処理": ["許可した文言との一致、または区切り付きの先頭一致を調べる", "無ければotherにする"],
#   "引数": {"reason": "解決時の理由の本文"},
#   "戻り値": {"str": "分類コード"}
# }
def _reason_code(reason: object) -> str:
    text = str(reason)
    for prefix, code in _REASON_CODES:
        if text == prefix or text.startswith((f"{prefix}:", f"{prefix} (")):
            return code
    return "other"


# {
#   "責務": "解決結果から選択の事実を作る。",
#   "処理": ["要求と選択のManifest IDが違う場合だけ代替使用にする", "理由は分類コードにし、件数を上限で切る"],
#   "引数": {"requested": "要求した名前", "manifest_id": "選んだID", "requested_manifest_id": "要求した名前のManifest ID", "capabilities": "宣言された能力", "degraded": "代替や機能低下の有無", "reasons": "manifest_idとreasonを持つ失敗の列"},
#   "戻り値": {"SelectionFacts": "選択の事実"}
# }
def selection_facts(
    requested: str,
    manifest_id: str,
    requested_manifest_id: str,
    capabilities: object,
    degraded: bool,
    reasons: tuple[Any, ...],
) -> SelectionFacts:
    return SelectionFacts(
        _bounded(requested),
        _bounded(manifest_id),
        tuple(sorted(_bounded(item) for item in capabilities)),  # type: ignore[attr-defined]
        bool(degraded),
        manifest_id != requested_manifest_id,
        tuple(
            (_bounded(item.manifest_id), _reason_code(item.reason))
            for item in reasons[:MAX_FALLBACK_REASONS]
        ),
    )


# {
#   "責務": "観測用の処理を実行し、失敗を呼び出し本体へ伝えない。",
#   "処理": ["例外は型名だけを警告logへ残し、代わりの値を返す"],
#   "引数": {"action": "観測用の処理", "default": "失敗時の値"},
#   "戻り値": {"object": "処理の戻り値か代わりの値"}
# }
def _observe(action: Callable[[], _Result], default: _Result) -> _Result:
    try:
        return action()
    except Exception as error:
        _LOGGER.warning("model call was not observed error=%s", type(error).__name__)
        return default


# {
#   "責務": "Providerが公開する静的な識別を読む。",
#   "処理": ["公開していないか読取りに失敗した場合は空にする"],
#   "引数": {"provider": "Provider"},
#   "戻り値": {"Mapping": "識別。無ければ空"}
# }
def _identity(provider: object) -> Mapping[str, Any]:
    def read() -> Mapping[str, Any]:
        describe = getattr(provider, "describe_model_call", None)
        return dict(describe()) if callable(describe) else {}

    return _observe(read, {})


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
    identity = _identity(provider)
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
            "used": selection.fallback_used,
            "degraded": selection.degraded,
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
            "degraded": None,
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
#   "処理": ["読込みは確認手段がないため未確認にする", "Providerの呼び出し証拠がある場合だけ応答と識別子形式の応答モデル名を確認にする"],
#   "引数": {"provider": "呼び出したProvider", "completed": "呼び出しが値を返したか", "evidence_usable": "呼び出し前に証拠を消せたか"},
#   "戻り値": {"dict": "payloadの部分辞書"}
# }
def _observed_facts(
    provider: object, completed: bool, evidence_usable: bool
) -> dict[str, Any]:
    identity = _identity(provider)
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
                        None if completed else "呼び出しの完了を確認できない",
                    )
                ),
                "model": not_applicable,
                "model_version": not_applicable,
            },
        }
    # 前回の証拠を消せなかった場合は、古い値を今回の事実にしない
    evidence = (
        getattr(provider, "last_call_evidence", None) if evidence_usable else None
    )
    if not isinstance(evidence, Mapping):
        call = Fact(FactState.UNCONFIRMED.value, reason="Providerの呼び出し証拠がない")
        model = Fact(FactState.UNCONFIRMED.value, reason=call.reason)
    else:
        if evidence.get("responded"):
            call = Fact(FactState.CONFIRMED.value, "responded")
        else:
            call = Fact(
                FactState.UNCONFIRMED.value,
                reason="要求の送出を試みたが応答を確認できない",
            )
        served = evidence.get("served_model")
        if not isinstance(served, str) or not served:
            model = Fact(
                FactState.UNCONFIRMED.value, reason="サービス応答にモデル名がない"
            )
        elif (
            len(served) <= MAX_VALUE_LENGTH
            and "://" not in served
            and _MODEL_IDENTIFIER.fullmatch(served)
        ):
            model = Fact(FactState.CONFIRMED.value, served, "サービス応答の申告")
        else:
            model = Fact(
                FactState.UNCONFIRMED.value,
                reason="応答のモデル名が識別子の形式でない",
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
        **_observe(lambda: _static_facts(provider), {}),
    }
    _append(journal, STARTED_EVENT, request_id, "started", snapshot_id, payload)

    # {
    #   "責務": "前回の呼び出し証拠を消す。",
    #   "処理": ["属性を持つ場合だけNoneにする"],
    #   "引数": [],
    #   "戻り値": {"bool": "消せたか、属性を持たない場合はTrue"}
    # }
    def reset_evidence() -> bool:
        if hasattr(provider, "last_call_evidence"):
            setattr(provider, "last_call_evidence", None)
        return True

    evidence_usable = _observe(reset_evidence, False)
    started_ns = time.monotonic_ns()

    # {
    #   "責務": "呼び出しの結果eventを書く。",
    #   "処理": ["経過時間と呼び出し後の事実を加えて追記する"],
    #   "引数": {"status": "結果", "error": "失敗時の例外"},
    #   "戻り値": []
    # }
    def finish(status: str, error: BaseException | None = None) -> None:
        facts = _observe(
            lambda: _observed_facts(provider, status == "completed", evidence_usable),
            {},
        )
        _append(
            journal,
            FINISHED_EVENT,
            request_id,
            status,
            snapshot_id,
            {
                **payload,
                **facts,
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
