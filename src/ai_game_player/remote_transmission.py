"""端末外への送信を、送信直前にCore側で検査する関門（Issue #226）。

設計書: doc/design/issue-226-remote-consent.md
loopback以外のendpointは外部送信です。実payloadの全fieldをデータ区分へ分類し、区分と宛先の組ごとの同意が
そろった時だけ通します。未分類・認証情報・未宣言・再試行での範囲拡大・検査の失敗はすべて拒否します。
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
import ipaddress
import json
import logging
import threading
from urllib.parse import urlsplit

from ai_game_player.consent_store import DEFAULT_CONSENT_PATH, ConsentStore
from ai_game_player.data_inventory import DataInventory, load_data_inventory

# 利用者dataを含まないprotocol定数・設定。data classではない
NON_DATA = "<non-data>"
# 端末外へ出さず、外部宛てのpayloadから取り除く区分（inventoryでremote: never）
STRIPPED_CLASSES = frozenset({"knowledge"})
# 再試行の範囲拡大を調べるために覚える依頼の上限件数
MAX_TRACKED_REQUESTS = 256
LOGGER = logging.getLogger("ai_game_player.remote_consent")

# path（"/"区切り、list要素は"[]"）→data class。末尾"/**"はそのpath自体と配下全て。
# 完全一致・長い規則を優先する。ここに無いfieldは外部へ送らない（Issue #806の分類を実行時に使う）
FIELD_RULES: dict[str, str] = {
    "instruction": NON_DATA,
    "personality": "decision_context",
    "purpose": "decision_context",
    "observation/screen_id": "ui_metadata",
    "observation/width": "ui_metadata",
    "observation/height": "ui_metadata",
    "observation/features/**": "ui_metadata",
    "observation/ocr_text/**": "ocr_text",
    "previous/screen_id": "ui_metadata",
    "previous/width": "ui_metadata",
    "previous/height": "ui_metadata",
    "previous/features/**": "ui_metadata",
    "previous/ocr_text/**": "ocr_text",
    "allowed_actions/**": "ui_metadata",
    "decision_context/schema": "decision_context",
    "decision_context/snapshot_id": "decision_context",
    "decision_context/allowed_action_ids/**": "decision_context",
    "decision_context/goal/**": "decision_context",
    "decision_context/uncertainty/**": "decision_context",
    "decision_context/state/visible_text/**": "ocr_text",
    "decision_context/state/**": "ui_metadata",
    "decision_context/candidates/[]/action_id": "ui_metadata",
    "decision_context/candidates/[]/kind": "ui_metadata",
    "decision_context/candidates/[]/label": "ui_metadata",
    "decision_context/candidates/[]/recognition_confidence": "ui_metadata",
    "decision_context/candidates/[]/allowed": "ui_metadata",
    "decision_context/candidates/[]/uncertainty/**": "ui_metadata",
    "decision_context/candidates/[]/evaluation/**": "model_output",
    "decision_context/candidates/[]/knowledge/**": "knowledge",
    "decision_context/previous_outcome/**": "model_output",
    "decision_context/recent_history/**": "history",
    "decision_context/knowledge_projection/**": "knowledge",
    "decision_context/evaluation_projection/**": "model_output",
}

# 分類規則の途中に現れるpath（rootを含む）。空のdict・listはここか分類できるpathだけ送る
KNOWN_CONTAINERS = frozenset(
    tuple(rule.removesuffix("/**").split("/"))[:length]
    for rule in FIELD_RULES
    for length in range(len(rule.removesuffix("/**").split("/")))
)


# {
#   "責務": "endpointがこのPCの外を指すかを判定する",
#   "処理": ["localhostとloopbackアドレス以外はremoteとする（解析できないものもremote）"],
#   "引数": {"endpoint": "HTTP endpoint"},
#   "戻り値": {"remote": "外部ならTrue"}
# }
def is_remote_endpoint(endpoint: str) -> bool:
    try:
        host = urlsplit(endpoint).hostname
        if host == "localhost":
            return False
        return host is None or not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


# {
#   "責務": "payload内のpathに一致する分類規則のdata classを返す",
#   "処理": ["完全一致を最優先し、次に長い/**規則を選ぶ"],
#   "引数": {"path": "field名の並び"},
#   "戻り値": {"data_class": "区分ID・NON_DATA。一致が無ければNone"}
# }
def classify_path(path: tuple[str, ...]) -> str | None:
    exact = FIELD_RULES.get("/".join(path))
    if exact is not None:
        return exact
    for length in range(len(path), 0, -1):
        found = FIELD_RULES.get("/".join(path[:length]) + "/**")
        if found is not None:
            return found
    return None


# {
#   "責務": "端末外へ出さない区分のfieldを取り除いた複製を作る（元の値は変えない）",
#   "処理": ["dictとlistをたどり、STRIPPED_CLASSESに分類されるkeyを落とす"],
#   "引数": {"value": "JSONに直せる値", "path": "ここまでのfield名"},
#   "戻り値": {"value": "取り除いた後の値", "removed": "取り除いた区分ID"}
# }
def _strip(value: object, path: tuple[str, ...]) -> tuple[object, set[str]]:
    removed: set[str] = set()
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            child_path = path + (str(key),)
            data_class = classify_path(child_path)
            if data_class in STRIPPED_CLASSES:
                removed.add(data_class)
                continue
            result[key], inner = _strip(child, child_path)
            removed |= inner
        return result, removed
    if isinstance(value, list):
        items = []
        for child in value:
            item, inner = _strip(child, path + ("[]",))
            items.append(item)
            removed |= inner
        return items, removed
    return value, removed


# {
#   "責務": "実payloadに含まれる区分を集める",
#   "処理": ["末端の値ごとに分類する", "空のdict・listは区分に数えないが、分類できず規則の途中でもないpathなら未分類にする（field名自体が送られるため）"],
#   "引数": {"value": "JSONから読み戻した値", "path": "ここまでのfield名"},
#   "戻り値": {"classes": "含まれる区分ID", "unclassified": "分類規則が無いfieldがあればTrue"}
# }
def _payload_classes(
    value: object, path: tuple[str, ...] = ()
) -> tuple[set[str], bool]:
    if isinstance(value, (dict, list)):
        children = (
            [(path + (str(key),), child) for key, child in value.items()]
            if isinstance(value, dict)
            else [(path + ("[]",), child) for child in value]
        )
        classes: set[str] = set()
        unclassified = (
            not children
            and path not in KNOWN_CONTAINERS
            and classify_path(path) is None
        )
        for child_path, child in children:
            found, unknown = _payload_classes(child, child_path)
            classes |= found
            unclassified = unclassified or unknown
        return classes, unclassified
    data_class = classify_path(path)
    if data_class is None:
        return set(), True
    return ({data_class} - {NON_DATA}), False


# {
#   "責務": "端末外への送信を拒否した事実と理由を呼び出し元へ伝える",
#   "フィールド": {"reason": "固定の理由コード", "destination": "宛先ホスト名", "data_classes": "問題になった区分ID"}
# }
class RemoteTransmissionDenied(RuntimeError):
    # {
    #   "責務": "理由と、利用者がどこで何を設定すればよいかを文にする",
    #   "処理": ["理由・宛先・区分を保持する", "同意不足なら設定ファイルと操作コマンドを文に含める（payload本文は含めない）"],
    #   "引数": {"reason": "理由コード", "destination": "宛先", "data_classes": "区分ID"},
    #   "戻り値": []
    # }
    def __init__(
        self, reason: str, destination: str, data_classes: tuple[str, ...] = ()
    ) -> None:
        self.reason = reason
        self.destination = destination
        self.data_classes = data_classes
        message = (
            f"端末外への送信を拒否しました（{reason}）。宛先: {destination or '不明'}"
        )
        if data_classes:
            message += f"、区分: {', '.join(data_classes)}"
        if reason == "consent_missing":
            message += (
                f"。送る場合は {DEFAULT_CONSENT_PATH} に同意を追加します"
                f"（python tools/remote_consent.py allow {destination} {' '.join(data_classes)}）"
            )
        super().__init__(message)


# {
#   "責務": "監査eventを標準loggingへ出す（payload本文・キーは受け取らない）",
#   "処理": ["拒否はwarning、許可はinfoでJSONにして記録する"],
#   "引数": {"event": "監査event"},
#   "戻り値": []
# }
def log_audit_event(event: dict[str, object]) -> None:
    level = logging.INFO if event.get("allowed") is True else logging.WARNING
    LOGGER.log(level, json.dumps(event, ensure_ascii=False, sort_keys=True))


# {
#   "責務": "外部宛てpayloadの送信可否を決める関門。Providerの自己申告ではなく実payloadを分類して判定する",
#   "フィールド": {
#     "_consent": "区分x宛先の同意",
#     "_inventory": "区分の方針と送信箇所の宣言（manifest）。省略時は初回に読み込む",
#     "_audit": "監査eventの出力先",
#     "_approved": "(宛先, 依頼キー)ごとに最初に許可した区分（再試行で増やさない）",
#     "_lock": "_approvedの排他"
#   }
# }
class RemoteTransmissionGate:
    # {
    #   "責務": "同意・inventory・監査出力を受け取る。既定は利用者の同意ファイル（無ければ全て拒否）",
    #   "処理": ["部品を保持する"],
    #   "引数": {"consent": "同意の入口。省略でconfig/remote_consent.json", "inventory": "data inventory", "audit": "監査eventの出力先"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        consent: ConsentStore | None = None,
        inventory: DataInventory | None = None,
        audit: Callable[[dict[str, object]], None] = log_audit_event,
    ) -> None:
        self._consent = consent or ConsentStore.from_file(DEFAULT_CONSENT_PATH)
        self._inventory = inventory
        self._audit = audit
        self._approved: OrderedDict[tuple[str, str], frozenset[str]] = OrderedDict()
        self._lock = threading.Lock()

    # {
    #   "責務": "送信直前にpayloadを検査し、送ってよい内容を返す。loopback宛ては変えずに返す",
    #   "処理": ["外部宛てだけ検査する", "knowledgeを取り除く", "URL内の認証情報・禁止field名・未分類field・未宣言区分・remote neverの区分を拒否する", "内包区分を含めた全区分の同意を調べる", "同じ依頼キーの再試行で区分が増えたら拒否する", "許可・拒否の監査eventを出す"],
    #   "引数": {"site": "inventoryのtransmitter名", "endpoint": "接続先", "payload": "送る予定の辞書", "request_key": "再試行を同じ依頼と見なすキー。無ければNone"},
    #   "戻り値": {"payload": "実際に送る辞書"},
    #   "エラー": {"RemoteTransmissionDenied": "送ってはいけない、または検査できない"}
    # }
    def authorize(
        self,
        site: str,
        endpoint: str,
        payload: dict[str, object],
        request_key: str | None = None,
    ) -> dict[str, object]:
        if not is_remote_endpoint(endpoint):
            return payload
        destination = ""
        removed: set[str] = set()
        try:
            parts = urlsplit(endpoint)
            destination = (parts.hostname or "").lower()
            if not destination:
                raise RemoteTransmissionDenied("invalid_destination", destination)
            if parts.username or parts.password or parts.query:
                raise RemoteTransmissionDenied("credential_in_endpoint", destination)
            stripped, removed = _strip(payload, ())
            # 実際に送る形（JSON）へ直してから分類する（tupleなどの取りこぼしを防ぐ）
            wire = json.loads(json.dumps(stripped, ensure_ascii=False))
            required = self._check(site, destination, wire)
            if request_key is not None:
                self._hold_scope(destination, request_key, required)
        except RemoteTransmissionDenied as denied:
            self._emit(site, destination, denied.data_classes, removed, denied.reason)
            raise
        except Exception:
            # 検査自体の失敗は送らない。例外文はpayloadを含みうるので引き継がない
            self._emit(site, destination, (), removed, "check_failed")
            raise RemoteTransmissionDenied("check_failed", destination) from None
        self._emit(site, destination, tuple(sorted(required)), removed, "allowed")
        return wire

    # {
    #   "責務": "分類・認証情報・manifest・方針・同意を順に調べ、必要な区分を返す",
    #   "処理": ["禁止field名を拒否", "未分類を拒否", "送信箇所の宣言外の区分を拒否", "内包区分まで広げてremote不可を拒否", "宛先の同意が無い区分を拒否"],
    #   "引数": {"site": "送信箇所", "destination": "宛先", "wire": "送る形の辞書"},
    #   "戻り値": {"required": "送信に関わる区分ID"}
    # }
    def _check(
        self, site: str, destination: str, wire: dict[str, object]
    ) -> frozenset[str]:
        if self._inventory is None:
            self._inventory = load_data_inventory()
        inventory = self._inventory
        if inventory.forbidden_field_paths(wire):
            raise RemoteTransmissionDenied("credential_field", destination)
        present, unclassified = _payload_classes(wire)
        if unclassified:
            raise RemoteTransmissionDenied("unclassified_field", destination)
        undeclared = present - set(inventory.transmitters.get(site, ()))
        if undeclared:
            raise RemoteTransmissionDenied(
                "class_not_declared", destination, tuple(sorted(undeclared))
            )
        required = inventory.effective_classes(present)
        local_only = required - inventory.remote_eligible_classes()
        if local_only:
            raise RemoteTransmissionDenied(
                "class_not_remote", destination, tuple(sorted(local_only))
            )
        missing = tuple(
            sorted(
                data_class
                for data_class in required
                if not self._consent.is_granted(data_class, destination)
            )
        )
        if missing:
            raise RemoteTransmissionDenied("consent_missing", destination, missing)
        return required

    # {
    #   "責務": "同じ依頼の再試行が、最初に許可した範囲を超えないようにする",
    #   "処理": ["最初の区分を覚える", "超えたら拒否する", "件数の上限を超えたら古いものから捨てる"],
    #   "引数": {"destination": "宛先", "request_key": "依頼キー", "required": "今回の区分"},
    #   "戻り値": []
    # }
    def _hold_scope(
        self, destination: str, request_key: str, required: frozenset[str]
    ) -> None:
        key = (destination, request_key)
        with self._lock:
            approved = self._approved.get(key)
            if approved is None:
                self._approved[key] = required
                while len(self._approved) > MAX_TRACKED_REQUESTS:
                    self._approved.popitem(last=False)
                return
        if not required <= approved:
            raise RemoteTransmissionDenied(
                "scope_expanded", destination, tuple(sorted(required - approved))
            )

    # {
    #   "責務": "監査eventを1件出す。出力の失敗で判定は変えない",
    #   "処理": ["区分名・宛先・理由だけの辞書を作って渡す"],
    #   "引数": {"site": "送信箇所", "destination": "宛先", "data_classes": "区分ID", "removed": "取り除いた区分", "reason": "allowedまたは拒否理由"},
    #   "戻り値": []
    # }
    def _emit(
        self,
        site: str,
        destination: str,
        data_classes: tuple[str, ...],
        removed: set[str],
        reason: str,
    ) -> None:
        try:
            self._audit(
                {
                    "event": "remote_transmission",
                    "site": site,
                    "destination": destination,
                    "data_classes": list(data_classes),
                    "removed_classes": sorted(removed),
                    "allowed": reason == "allowed",
                    "reason": reason,
                }
            )
        except Exception:
            LOGGER.warning("監査eventを出力できませんでした")


_DEFAULT_GATE: RemoteTransmissionGate | None = None


# {
#   "責務": "プロセスで共有する既定の関門を返す（再試行の範囲を呼出しをまたいで覚えるため）",
#   "処理": ["初回だけ作る"],
#   "引数": [],
#   "戻り値": {"gate": "RemoteTransmissionGate"}
# }
def default_gate() -> RemoteTransmissionGate:
    global _DEFAULT_GATE
    if _DEFAULT_GATE is None:
        _DEFAULT_GATE = RemoteTransmissionGate()
    return _DEFAULT_GATE
