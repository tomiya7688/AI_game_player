"""判断機のフォールバック連鎖（Claude CLI -> BazaarLink -> 降格）。

設計書: doc/design/issue-1027-bazaarlink-judge-integration.md
FALLBACK_ORDER を実際に実行する唯一の場所です。段の順序と「次へ進む条件」だけを持ち、
送信前の検問（同意・方針・回数）は ExternalAgentRegistry.admit、通信は各段が行います。
連鎖は例外を投げません。判断が得られなければ降格（判断なし）を返します。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import time
from urllib.parse import urlsplit

from ai_game_player.bazaarlink_provider import (
    BAZAARLINK_REGISTRATION_ID,
    FALLBACK_ORDER,
    BazaarLinkProvider,
)
from ai_game_player.bazaarlink_settings import BazaarLinkSettings
from ai_game_player.consent_store import ConsentStore
from ai_game_player.data_inventory import load_data_inventory
from ai_game_player.external_agent_registration import (
    ExternalAgentRegistry,
    ExternalAgentRequest,
)
from ai_game_player.models import ActionDecision
from ai_game_player.remote_transmission import log_audit_event

# 降格を表す段の名前（FALLBACK_ORDERの最後）
DEMOTE_STAGE = "demote"
# 段の名前に使えるもの（降格は段ではない）
STAGE_NAMES = tuple(name for name in FALLBACK_ORDER if name != DEMOTE_STAGE)
# 登録の識別子の最大長に収めるためのrequest_idの切詰め長
REQUEST_ID_PREFIX_MAX = 40
# Claude側が使えないという可用性の失敗。これだけがBazaarLinkへ進む理由
CLAUDE_ADVANCE_STATUSES = frozenset(
    {"claude_not_authenticated", "claude_precheck_failed", "claude_usage_limit"}
)
# 検問の拒否理由のうち、Claude側の可用性の失敗とみなすもの
_CLAUDE_UNAVAILABLE_REASONS = frozenset(
    {
        "unknown_registration",
        "registration_disabled",
        "capability_not_registered",
        "transport_unsupported",
        "executable_missing",
        "precheck_unconfirmed",
        "precheck_stale",
    }
)
_LIMIT_REASONS = frozenset({"rate_limited", "concurrency_exceeded"})


# {
#   "責務": "1段の呼出しに渡す値（同意の範囲に絞った後の内容）",
#   "フィールド": {
#     "request_id": "判断依頼ID",
#     "data_classes": "同意の範囲内で実際に送る区分ID",
#     "summary": "区分ID→その区分の要約。data_classesの区分だけを含む",
#     "allowed_action_ids": "選べる候補ID",
#     "privacy": "段へ渡すprivacy辞書（remote_transmission_allowedは同意がある時だけTrue）",
#     "deadline": "連鎖の時計での絶対秒の期限"
#   }
# }
@dataclass(frozen=True)
class StageCall:
    request_id: str
    data_classes: tuple[str, ...]
    summary: Mapping[str, object]
    allowed_action_ids: tuple[str, ...]
    privacy: Mapping[str, object]
    deadline: float


# {
#   "責務": "1段の結果。statusは固定コード、decisionはokの時だけ",
#   "フィールド": {"stage": "段の名前", "status": "固定コード", "decision": "okの時だけ判断"}
# }
@dataclass(frozen=True)
class JudgeStageResult:
    stage: str
    status: str
    decision: ActionDecision | None = None


# {
#   "責務": "判断依頼。判断機が送りたい区分は、同意の範囲の内側で絞るだけで、同意の外へは広げない",
#   "フィールド": {
#     "request_id": "判断依頼ID",
#     "wanted_data_classes": "判断機が送りたい区分ID（同意が上限）",
#     "summary": "区分ID→その区分の要約",
#     "allowed_action_ids": "選べる候補ID",
#     "deadline": "連鎖の時計での絶対秒の期限"
#   }
# }
@dataclass(frozen=True)
class JudgeFallbackRequest:
    request_id: str
    wanted_data_classes: tuple[str, ...]
    summary: Mapping[str, object]
    allowed_action_ids: tuple[str, ...]
    deadline: float


# {
#   "責務": "連鎖の最終結果。本文・キーは持たない",
#   "フィールド": {"decision": "判断。降格ならNone", "final_stage": "判断を返した段、または降格", "trail": "通った段と各statusの並び"}
# }
@dataclass(frozen=True)
class JudgeFallbackOutcome:
    decision: ActionDecision | None
    final_stage: str
    trail: tuple[tuple[str, str], ...] = field(default_factory=tuple)


# {
#   "責務": "連鎖が呼ぶ1段の契約。通信先・登録・次へ進む条件を宣言し、通信を行う",
#   "フィールド": {
#     "name": "段の名前（STAGE_NAMESのいずれか）",
#     "destination": "同意の宛先",
#     "registration_id": "検問に使う登録ID",
#     "capability": "検問に使うcapability",
#     "advance_statuses": "このstatusなら次の段へ進む（それ以外は降格）",
#     "no_consent_status": "同意の範囲が空の時のstatus",
#     "timeout_status": "期限切れ・遅着の時のstatus",
#     "error_status": "例外の時のstatus"
#   }
# }
class JudgeStage:
    name: str = ""
    destination: str = ""
    registration_id: str = ""
    capability: str = "decision"
    advance_statuses: frozenset[str] = frozenset()
    no_consent_status: str = "no_consent"
    timeout_status: str = "deadline_exceeded"
    error_status: str = "transport_error"

    # {
    #   "責務": "この段を呼んでよい状態かを返す（無効なら検問も通信もしない）",
    #   "処理": ["サブクラスが実装する"],
    #   "引数": [],
    #   "戻り値": {"enabled": "呼んでよければTrue"}
    # }
    def is_enabled(self) -> bool:
        raise NotImplementedError

    # {
    #   "責務": "検問の拒否理由を、この段のstatusへ直す",
    #   "処理": ["サブクラスが実装する"],
    #   "引数": {"reason": "REASON_CODESの拒否理由"},
    #   "戻り値": {"status": "段のstatus"}
    # }
    def denial_status(self, reason: str) -> str:
        raise NotImplementedError

    # {
    #   "責務": "検問を通った後に1回だけ通信し、結果を返す",
    #   "処理": ["サブクラスが実装する"],
    #   "引数": {"call": "StageCall"},
    #   "戻り値": {"result": "JudgeStageResult"}
    # }
    def run(self, call: StageCall) -> JudgeStageResult:
        raise NotImplementedError


# {
#   "責務": "Claude CLI段。実際の判断（ClaudeCandidateProvider等・#443の子Issue）は注入された関数に任せる",
#   "フィールド": {"_runner": "StageCall→JudgeStageResultの関数。statusはclaude_*の固定コードを返す"}
# }
class ClaudeCliStage(JudgeStage):
    name = "claude_cli"
    destination = "claude_cli"
    capability = "judge"
    advance_statuses = CLAUDE_ADVANCE_STATUSES
    no_consent_status = "claude_admission_denied"
    timeout_status = "claude_timeout"
    error_status = "claude_precheck_failed"

    # {
    #   "責務": "登録IDと実行関数を受け取る",
    #   "処理": ["保持する"],
    #   "引数": {"registration_id": "Claude CLIの登録ID", "runner": "判断を行う関数", "enabled": "有効か判定する関数。省略で常に有効"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        registration_id: str,
        runner: Callable[[StageCall], JudgeStageResult],
        enabled: Callable[[], bool] | None = None,
    ) -> None:
        self.registration_id = registration_id
        self._runner = runner
        self._enabled = enabled

    # {
    #   "責務": "有効か返す",
    #   "処理": ["注入された関数の結果がTrueかを調べる。関数が無ければTrue"],
    #   "引数": [],
    #   "戻り値": {"enabled": "有効ならTrue"}
    # }
    def is_enabled(self) -> bool:
        return self._enabled is None or self._enabled() is True

    # {
    #   "責務": "検問の拒否理由をclaude_*のstatusへ直す",
    #   "処理": ["可用性の失敗→claude_precheck_failed", "回数・同時実行→claude_usage_limit", "それ以外（同意・方針・payload）→claude_admission_denied"],
    #   "引数": {"reason": "拒否理由"},
    #   "戻り値": {"status": "claude_*のstatus"}
    # }
    def denial_status(self, reason: str) -> str:
        if reason in _CLAUDE_UNAVAILABLE_REASONS:
            return "claude_precheck_failed"
        if reason in _LIMIT_REASONS:
            return "claude_usage_limit"
        return "claude_admission_denied"

    # {
    #   "責務": "注入された関数で判断する",
    #   "処理": ["関数を1回呼ぶ"],
    #   "引数": {"call": "StageCall"},
    #   "戻り値": {"result": "JudgeStageResult"}
    # }
    def run(self, call: StageCall) -> JudgeStageResult:
        return self._runner(call)


# {
#   "責務": "BazaarLink段。設定が有効かつ課金ゼロ確認済みの時だけ呼び、通信は接続口に任せる",
#   "フィールド": {"_settings": "読込済みの設定", "_provider": "接続口（設定のenabledを課金確認と合わせて渡す）"}
# }
class BazaarLinkStage(JudgeStage):
    name = "bazaarlink"
    registration_id = BAZAARLINK_REGISTRATION_ID
    capability = "decision"
    advance_statuses = frozenset()

    # {
    #   "責務": "設定と接続口を受け取り、宛先（base_urlのホスト名）を決める",
    #   "処理": ["設定から宛先を取り出す", "接続口が無ければ設定で作る"],
    #   "引数": {"settings": "BazaarLinkSettings", "provider": "接続口。省略で設定から作る（試験で差し替える）"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        settings: BazaarLinkSettings,
        provider: BazaarLinkProvider | None = None,
    ) -> None:
        self._settings = settings
        self._provider = provider or BazaarLinkProvider(settings.provider_config())
        try:
            host = urlsplit(settings.config.base_url).hostname or ""
        except ValueError:
            host = ""
        self.destination = host.lower()

    # {
    #   "責務": "有効かつ課金ゼロ確認済みか返す（falseの間は検問も通信もしない）",
    #   "処理": ["設定のis_activeを返す"],
    #   "引数": [],
    #   "戻り値": {"enabled": "呼んでよければTrue"}
    # }
    def is_enabled(self) -> bool:
        return self._settings.is_active()

    # {
    #   "責務": "検問の拒否理由をBazaarLinkのstatusへ直す",
    #   "処理": ["同意なし→no_consent", "回数→rate_limited", "それ以外→admission_denied"],
    #   "引数": {"reason": "拒否理由"},
    #   "戻り値": {"status": "statusコード"}
    # }
    def denial_status(self, reason: str) -> str:
        if reason == "consent_missing":
            return "no_consent"
        if reason in _LIMIT_REASONS:
            return "rate_limited"
        return "admission_denied"

    # {
    #   "責務": "接続口へ1回だけ問い合わせる",
    #   "処理": ["chooseを1回呼ぶ", "結果を段の結果へ包む"],
    #   "引数": {"call": "StageCall"},
    #   "戻り値": {"result": "JudgeStageResult"}
    # }
    def run(self, call: StageCall) -> JudgeStageResult:
        result = self._provider.choose(
            call.summary,
            call.allowed_action_ids,
            call.privacy,
            deadline=call.deadline,
        )
        return JudgeStageResult(self.name, result.status, result.decision)


# {
#   "責務": "FALLBACK_ORDERの順に段を1回ずつ呼ぶ連鎖。同意の絞り込み・検問・解放・遅着の破棄を1か所で行う",
#   "フィールド": {
#     "_registry": "登録・検問",
#     "_consent": "区分x宛先の同意",
#     "_stages": "段の名前→段",
#     "_clock": "期限の時計（秒）。段の接続口と同じ時計を使う",
#     "_now_ms": "検問へ渡す現在時刻ms",
#     "_inventory": "区分の内包関係と禁止field名",
#     "_audit": "送信可否の監査eventの出力先"
#   }
# }
class JudgeFallbackChain:
    # {
    #   "責務": "部品を受け取る",
    #   "処理": ["段の名前がFALLBACK_ORDERにあり重複しないか調べる", "保持する"],
    #   "引数": {"registry": "検問", "consent": "同意の入口", "stages": "段の並び", "clock": "秒の時計", "now_ms": "ms単位の現在時刻関数", "audit": "監査eventの出力先"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        registry: ExternalAgentRegistry,
        consent: ConsentStore,
        stages: Sequence[JudgeStage],
        clock: Callable[[], float] | None = None,
        now_ms: Callable[[], float] | None = None,
        audit: Callable[[dict[str, object]], None] = log_audit_event,
    ) -> None:
        self._inventory = load_data_inventory()
        self._audit = audit
        self._registry = registry
        self._consent = consent
        self._stages: dict[str, JudgeStage] = {}
        for stage in stages:
            if stage.name not in STAGE_NAMES or stage.name in self._stages:
                raise ValueError("段の名前がFALLBACK_ORDERに無い、または重複しています")
            self._stages[stage.name] = stage
        self._clock = clock or time.monotonic
        self._now_ms = now_ms or (lambda: time.time() * 1000.0)

    # {
    #   "責務": "判断依頼を、FALLBACK_ORDERの順に各段1回までで処理する。例外は投げない",
    #   "処理": ["段ごとに残り時間を確認する", "段を実行する", "okなら返す", "無効な段・advance_statusesなら次へ、それ以外は降格"],
    #   "引数": {"request": "JudgeFallbackRequest"},
    #   "戻り値": {"outcome": "JudgeFallbackOutcome"}
    # }
    def run(self, request: JudgeFallbackRequest) -> JudgeFallbackOutcome:
        trail: list[tuple[str, str]] = []
        for name in FALLBACK_ORDER:
            if name == DEMOTE_STAGE:
                break
            stage = self._stages.get(name)
            if stage is None:
                trail.append((name, "not_configured"))
                continue
            if self._clock() >= request.deadline:
                trail.append((name, stage.timeout_status))
                break
            result = self._run_stage(stage, request)
            trail.append((name, result.status))
            if result.status == "ok" and result.decision is not None:
                return JudgeFallbackOutcome(result.decision, name, tuple(trail))
            # 無効な段は呼ばれていないので、次の段へ進む（それ以外の失敗は降格）
            if (
                result.status != "disabled"
                and result.status not in stage.advance_statuses
            ):
                break
        return JudgeFallbackOutcome(None, DEMOTE_STAGE, tuple(trail))

    # {
    #   "責務": "1段を処理する。無効→同意の絞り込み→検問→通信→解放の順で、どこで失敗しても例外にしない",
    #   "処理": ["is_enabledがFalseなら検問も通信もしない", "内包区分まで宛先の同意がある区分だけに絞る（空なら通信しない）", "認証情報の禁止field名があれば通信しない", "送信可否の監査eventを出す", "検問へ渡し、拒否ならstatusへ直す", "通信し、例外・遅着はstatusへ直す", "必ずreleaseする"],
    #   "引数": {"stage": "段", "request": "判断依頼"},
    #   "戻り値": {"result": "JudgeStageResult"}
    # }
    def _run_stage(
        self, stage: JudgeStage, request: JudgeFallbackRequest
    ) -> JudgeStageResult:
        lease_id: str | None = None
        admit_id = f"{request.request_id[:REQUEST_ID_PREFIX_MAX]}-{stage.name}"
        try:
            if not stage.is_enabled():
                return JudgeStageResult(stage.name, "disabled")
            # 判断機の希望を、同意の範囲の内側へ絞る（同意の外へは広げない）
            granted = tuple(
                dict.fromkeys(
                    class_id
                    for class_id in request.wanted_data_classes
                    if class_id in request.summary
                    and self._is_consented(class_id, stage.destination)
                )
            )
            if not granted:
                self._emit(stage, (), "consent_missing")
                return JudgeStageResult(stage.name, stage.no_consent_status)
            payload = {class_id: request.summary[class_id] for class_id in granted}
            if self._inventory.forbidden_field_paths(payload):
                self._emit(stage, granted, "credential_field")
                return JudgeStageResult(stage.name, stage.denial_status("credential"))
            admission = self._registry.admit(
                ExternalAgentRequest(
                    request_id=admit_id,
                    registration_id=stage.registration_id,
                    capability=stage.capability,
                    data_classes=granted,
                    payload=payload,
                ),
                self._now_ms(),
            )
            if not admission.allowed:
                self._emit(stage, granted, admission.reason_code)
                return JudgeStageResult(
                    stage.name, stage.denial_status(admission.reason_code)
                )
            lease_id = admission.lease_id
            self._emit(stage, granted, "allowed")
            result = stage.run(
                StageCall(
                    request_id=request.request_id,
                    data_classes=granted,
                    summary=payload,
                    allowed_action_ids=request.allowed_action_ids,
                    privacy={
                        "remote_transmission_allowed": True,
                        "data_classes": list(granted),
                    },
                    deadline=request.deadline,
                )
            )
            # 期限を過ぎて届いた応答は採用しない
            if self._clock() > request.deadline:
                return JudgeStageResult(stage.name, stage.timeout_status)
            if not isinstance(result, JudgeStageResult):
                return JudgeStageResult(stage.name, stage.error_status)
            return result
        except Exception:
            # 例外文にキー・本文が入りうるので、内容は捨ててstatusだけ返す
            return JudgeStageResult(stage.name, stage.error_status)
        finally:
            if lease_id is not None:
                try:
                    self._registry.release(admit_id, lease_id)
                except Exception:
                    pass

    # {
    #   "責務": "区分と、その区分が内包し得る区分すべてに宛先の同意があるか調べる",
    #   "処理": ["inventoryで内包区分へ広げる", "全区分の同意を調べる（未知の区分は不可）"],
    #   "引数": {"data_class": "区分ID", "destination": "宛先"},
    #   "戻り値": {"consented": "全て同意があればTrue"}
    # }
    def _is_consented(self, data_class: str, destination: str) -> bool:
        if data_class not in self._inventory.classes:
            return False
        return all(
            self._consent.is_granted(name, destination)
            for name in self._inventory.effective_classes((data_class,))
        )

    # {
    #   "責務": "段の送信可否の監査eventを出す（本文は含めない）。出力の失敗で連鎖は変えない",
    #   "処理": ["段・宛先・区分・理由の辞書を作って渡す"],
    #   "引数": {"stage": "段", "data_classes": "区分ID", "reason": "allowedまたは拒否理由"},
    #   "戻り値": []
    # }
    def _emit(
        self, stage: JudgeStage, data_classes: tuple[str, ...], reason: str
    ) -> None:
        try:
            self._audit(
                {
                    "event": "remote_transmission",
                    "site": f"judge_fallback:{stage.name}",
                    "destination": stage.destination,
                    "data_classes": list(data_classes),
                    "allowed": reason == "allowed",
                    "reason": reason,
                }
            )
        except Exception:
            pass
