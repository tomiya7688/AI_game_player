"""外部Agentの登録・Permission・Requestの契約と、実行前の検問（admission）。

設計書: doc/design/issue-568-external-agent-registration.md
実際の起動は external_agent_runner（#569）が行い、この部品は渡す制限値を作るだけです。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
import math
from pathlib import Path
import re
import threading
from types import MappingProxyType
import uuid
from urllib.parse import urlsplit

from ai_game_player.data_class_policy import DataClassPolicy
from ai_game_player.external_agent_runner import REQUEST_ID_PATTERN, is_secret_name

# 識別子の形（登録ID・capability・appなど）
IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,63}")
# privacy区分IDの形（data_class_policy と同じ）
DATA_CLASS_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
# メール様判定で、@の直後からドメイン部（空白と@以外の連続）を線形時間で切り出す
EMAIL_DOMAIN_PATTERN = re.compile(r"[^\s@]*")
# 環境変数名の形式（先頭は英字かアンダースコア、以降は英数字とアンダースコア）
ENV_NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# auth_env_name（キーの値ではなく環境変数の名前）の形式。大文字・数字・アンダースコアだけ
AUTH_ENV_NAME_PATTERN = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
HOUR_MS = 3_600_000
DEFAULT_PRECHECK_TTL_MS = 600_000
# Runnerが停止後に子プロセスの終了を待つ最大秒数。自動解放の余裕に足す
RUNNER_STOP_GRACE_S = 5.0
# payloadの走査を有界にするための上限
MAX_PAYLOAD_DEPTH = 8
MAX_PAYLOAD_NODES = 10_000
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# 画像を送るprivacy区分とみなすIDの部分文字列
IMAGE_DATA_CLASS_MARKERS = ("image", "screenshot", "screen_capture")
# 画像を持つ可能性が高いpayloadのキー名の部分文字列
IMAGE_KEY_MARKERS = ("image", "screenshot", "png", "jpeg", "jpg")
ALLOWED_MODALITIES = frozenset({"text", "json", "image"})
PROVENANCES = frozenset({"user_installed", "bundled"})

REASON_CODES = (
    "unknown_registration",
    "registration_disabled",
    "capability_not_registered",
    "transport_unsupported",
    "executable_missing",
    "data_class_not_declared",
    "data_class_forbidden",
    "remote_not_allowed",
    "consent_missing",
    "payload_rejected",
    "precheck_unconfirmed",
    "precheck_stale",
    "concurrency_exceeded",
    "rate_limited",
)


# {
#   "責務": "通信方式の種類。実行できるのはcli_execと、provider_api（remote_directのみ）",
#   "フィールド": {"値": "cli_exec / local_ipc / app_server / sdk / local_http / desktop_workflow / provider_api"}
# }
class TransportKind(str, Enum):
    CLI_EXEC = "cli_exec"
    LOCAL_IPC = "local_ipc"
    APP_SERVER = "app_server"
    SDK = "sdk"
    LOCAL_HTTP = "local_http"
    DESKTOP_WORKFLOW = "desktop_workflow"
    PROVIDER_API = "provider_api"


# {
#   "責務": "配備の種類。localは端末内、remote_directは本アプリが外部のAPIを直接呼ぶ",
#   "フィールド": {"値": "local / remote_direct"}
# }
class DeploymentKind(str, Enum):
    LOCAL = "local"
    REMOTE_DIRECT = "remote_direct"


# {
#   "責務": "認証の種類。キーの値は持たず、環境変数の名前だけを持てる",
#   "フィールド": {"値": "none / app_account（そのCLIの利用者ログインに任せる） / env_var（auth_env_nameの環境変数に任せる）"}
# }
class AuthKind(str, Enum):
    NONE = "none"
    APP_ACCOUNT = "app_account"
    ENV_VAR = "env_var"


# {
#   "責務": "文字列が識別子の形（英小文字で始まる、64文字以下）か判定する",
#   "処理": ["型と正規表現の全体一致を調べる"],
#   "引数": {"value": "調べる値"},
#   "戻り値": {"ok": "識別子の形ならTrue"}
# }
def _is_identifier(value: object) -> bool:
    return isinstance(value, str) and IDENTIFIER_PATTERN.fullmatch(value) is not None


# {
#   "責務": "privacy区分IDの並びを検査し、不正ならValueErrorにする",
#   "処理": ["tupleか調べる", "1件以上か調べる", "各IDの形と重複を調べる"],
#   "引数": {"value": "検査する値", "label": "エラー文に出す項目名", "allow_empty": "空を許すか"},
#   "戻り値": []
# }
def _check_data_class_ids(value: object, label: str, allow_empty: bool = False) -> None:
    if not isinstance(value, tuple):
        raise ValueError(f"{label}はtupleにしてください")
    if not value and not allow_empty:
        raise ValueError(f"{label}は1件以上にしてください")
    for item in value:
        if not isinstance(item, str) or not DATA_CLASS_ID_PATTERN.fullmatch(item):
            raise ValueError(f"{label}にprivacy区分IDの形でない値があります")
    if len(set(value)) != len(value):
        raise ValueError(f"{label}に重複があります")


# {
#   "責務": "値が秘密らしい文字列（sk-始まり）なら拒否する",
#   "処理": ["文字列だけを対象にsk-始まりを調べる"],
#   "引数": {"value": "調べる値", "label": "エラー文に出す項目名"},
#   "戻り値": []
# }
def _reject_secret_value(value: object, label: str) -> None:
    if isinstance(value, str) and value.startswith("sk-"):
        raise ValueError(f"{label}に秘密の値は入れられません")


# {
#   "責務": "from_dictの入力辞書の形を検査する（未知キー・不足キー・秘密名キー・秘密値を拒否）",
#   "処理": ["Mappingか調べる", "キーが文字列で秘密名でないか調べる", "未知キーと不足キーを調べる", "文字列値のsk-始まりを調べる"],
#   "引数": {"data": "入力", "required": "必須キー", "optional": "省略可のキー", "label": "対象名"},
#   "戻り値": []
# }
def _check_dict_keys(
    data: object,
    required: frozenset[str],
    optional: frozenset[str],
    label: str,
) -> None:
    if not isinstance(data, Mapping):
        raise ValueError(f"{label}は辞書にしてください")
    for key in data:
        if not isinstance(key, str):
            raise ValueError(f"{label}のキーは文字列にしてください")
        if is_secret_name(key):
            raise ValueError(f"{label}に秘密に当たる名前のキーは入れられません")
    keys = set(data)
    unknown = keys - required - optional
    if unknown:
        raise ValueError(f"{label}に未知のキーがあります")
    missing = required - keys
    if missing:
        raise ValueError(f"{label}に不足しているキーがあります")
    for value in data.values():
        _reject_secret_value(value, label)
        if isinstance(value, (list, tuple)):
            for item in value:
                _reject_secret_value(item, label)


# {
#   "責務": "何を許すかの不変な宣言。v1は読み取り専用・副作用なし・会話を残さない",
#   "フィールド": {
#     "read_only": "Trueのみ",
#     "side_effects": "noneのみ",
#     "data_classes": "送る可能性があるprivacy区分ID（1件以上）",
#     "session_policy": "ephemeralのみ",
#     "max_concurrency": "1〜4",
#     "max_calls_per_hour": "1〜120",
#     "timeout_s": "0より大きく600以下"
#   }
# }
@dataclass(frozen=True)
class ExternalAgentPermissionProfile:
    read_only: bool
    side_effects: str
    data_classes: tuple[str, ...]
    session_policy: str
    max_concurrency: int = 1
    max_calls_per_hour: int = 30
    timeout_s: float = 30.0

    # {
    #   "責務": "Permissionの各値を検査し、契約外ならValueErrorにする",
    #   "処理": ["read_only・side_effects・session_policyを調べる", "privacy区分IDを調べる", "数値の範囲を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if self.read_only is not True:
            raise ValueError("read_onlyはv1ではTrueのみです")
        if self.side_effects != "none":
            raise ValueError("side_effectsはv1ではnoneのみです")
        if self.session_policy != "ephemeral":
            raise ValueError("session_policyはv1ではephemeralのみです")
        _check_data_class_ids(self.data_classes, "data_classes")
        if type(self.max_concurrency) is not int or not 1 <= self.max_concurrency <= 4:
            raise ValueError("max_concurrencyは1〜4の整数にしてください")
        if (
            type(self.max_calls_per_hour) is not int
            or not 1 <= self.max_calls_per_hour <= 120
        ):
            raise ValueError("max_calls_per_hourは1〜120の整数にしてください")
        if (
            isinstance(self.timeout_s, bool)
            or not isinstance(self.timeout_s, (int, float))
            or not 0 < self.timeout_s <= 600
        ):
            raise ValueError("timeout_sは0より大きく600以下にしてください")

    # {
    #   "責務": "辞書から復元する。未知キー・不足キーはValueError",
    #   "処理": ["キーを検査する", "data_classesをtupleにして構築する"],
    #   "引数": {"data": "to_dictと同じ形の辞書"},
    #   "戻り値": {"profile": "ExternalAgentPermissionProfile"}
    # }
    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ExternalAgentPermissionProfile:
        required = frozenset(
            {"read_only", "side_effects", "data_classes", "session_policy"}
        )
        optional = frozenset({"max_concurrency", "max_calls_per_hour", "timeout_s"})
        _check_dict_keys(data, required, optional, "permission")
        values = dict(data)
        classes = values["data_classes"]
        if not isinstance(classes, (list, tuple)):
            raise ValueError("data_classesは配列にしてください")
        values["data_classes"] = tuple(classes)
        return cls(**values)  # type: ignore[arg-type]

    # {
    #   "責務": "JSONに書ける辞書へ変換する",
    #   "処理": ["各項目を辞書へ入れ、tupleは配列にする"],
    #   "引数": [],
    #   "戻り値": {"data": "辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "read_only": self.read_only,
            "side_effects": self.side_effects,
            "data_classes": list(self.data_classes),
            "session_policy": self.session_policy,
            "max_concurrency": self.max_concurrency,
            "max_calls_per_hour": self.max_calls_per_hour,
            "timeout_s": self.timeout_s,
        }


# {
#   "責務": "誰をどう呼ぶかの不変な登録。秘密の値は持たない",
#   "フィールド": {
#     "registration_id": "識別子",
#     "transport_kind": "通信方式",
#     "executable": "cli_execの実行ファイル絶対パス。ほかはNone",
#     "endpoint": "local_httpのループバックURL。ほかはNone",
#     "app_id": "desktop_workflow / app_serverの識別子。ほかはNone",
#     "auth_kind": "none / app_account",
#     "capabilities": "呼べる能力の識別子（1件以上）",
#     "modalities": "text / json / image",
#     "stdin_format": "jsonのみ",
#     "stdout_format": "jsonのみ",
#     "argv_template": "cli_execの引数（executableを除く）。登録時に固定し、依頼の値は展開しない",
#     "env_allowlist": "子へ渡す環境変数名",
#     "permission": "Permission宣言",
#     "provenance": "user_installed / bundled",
#     "deployment_kind": "local / remote_direct（provider_apiは必ずremote_direct）",
#     "auth_env_name": "env_varの時だけ、APIキーを入れる環境変数の名前（値は持たない）"
#   }
# }
@dataclass(frozen=True)
class ExternalAgentRegistration:
    registration_id: str
    transport_kind: TransportKind
    capabilities: frozenset[str]
    permission: ExternalAgentPermissionProfile
    executable: str | None = None
    endpoint: str | None = None
    app_id: str | None = None
    auth_kind: AuthKind = AuthKind.NONE
    modalities: frozenset[str] = frozenset({"text", "json"})
    stdin_format: str = "json"
    stdout_format: str = "json"
    argv_template: tuple[str, ...] = ()
    env_allowlist: tuple[str, ...] = ()
    provenance: str = "user_installed"
    deployment_kind: DeploymentKind = DeploymentKind.LOCAL
    auth_env_name: str | None = None

    # {
    #   "責務": "登録の各値を検査し、契約外ならValueErrorにする",
    #   "処理": ["識別子と列挙とprovenanceを調べる", "transportごとの必須・禁止項目とendpointのポートを調べる", "引数の秘密と環境変数名の形式・重複・秘密を調べる", "modalitiesと画像宣言を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not _is_identifier(self.registration_id):
            raise ValueError(
                "registration_idは英小文字で始まる64文字以下の識別子にしてください"
            )
        if not isinstance(self.transport_kind, TransportKind):
            raise ValueError("transport_kindが不正です")
        if not isinstance(self.auth_kind, AuthKind):
            raise ValueError("auth_kindはnone・app_account・env_varのいずれかです")
        if not isinstance(self.deployment_kind, DeploymentKind):
            raise ValueError("deployment_kindはlocalかremote_directです")
        if not isinstance(self.permission, ExternalAgentPermissionProfile):
            raise ValueError("permissionが不正です")
        if (
            not isinstance(self.capabilities, frozenset)
            or not self.capabilities
            or not all(_is_identifier(c) for c in self.capabilities)
        ):
            raise ValueError("capabilitiesは識別子1件以上のfrozensetにしてください")
        if (
            not isinstance(self.modalities, frozenset)
            or not self.modalities
            or not self.modalities <= ALLOWED_MODALITIES
        ):
            raise ValueError("modalitiesはtext/json/imageのうち1件以上にしてください")
        if "image" in self.modalities and not any(
            marker in name
            for name in self.permission.data_classes
            for marker in IMAGE_DATA_CLASS_MARKERS
        ):
            raise ValueError("imageは画像を送るprivacy区分を宣言した時だけ使えます")
        if self.stdin_format != "json" or self.stdout_format != "json":
            raise ValueError("stdin_format・stdout_formatはv1ではjsonのみです")
        if not isinstance(self.provenance, str) or self.provenance not in PROVENANCES:
            raise ValueError("provenanceが不正です")
        self._check_transport_fields()
        self._check_auth_fields()
        if not isinstance(self.argv_template, tuple):
            raise ValueError("argv_templateはtupleにしてください")
        for arg in self.argv_template:
            if not isinstance(arg, str) or arg == "":
                raise ValueError("argv_templateは空でない文字列にしてください")
            _reject_secret_value(arg, "argv_template")
        if not isinstance(self.env_allowlist, tuple):
            raise ValueError("env_allowlistはtupleにしてください")
        seen_env_names: set[str] = set()
        for name in self.env_allowlist:
            if not isinstance(name, str) or name == "":
                raise ValueError("env_allowlistに空の名前があります")
            if ENV_NAME_PATTERN.fullmatch(name) is None:
                raise ValueError("env_allowlistの名前は環境変数名の形式にしてください")
            if name in seen_env_names:
                raise ValueError("env_allowlistに重複した名前があります")
            seen_env_names.add(name)
            if is_secret_name(name):
                raise ValueError("秘密に当たる環境変数名は許可リストに入れられません")

    # {
    #   "責務": "transportごとの executable・endpoint・app_id・argv の組合せを検査する",
    #   "処理": ["cli_execは絶対パスが必須", "local_httpはループバックURLが必須", "app_server/desktop_workflowはapp_idが必須", "ほかの項目はNone/空であること"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _check_transport_fields(self) -> None:
        kind = self.transport_kind
        if kind is TransportKind.CLI_EXEC:
            exe = self.executable
            if not isinstance(exe, str) or not Path(exe).is_absolute():
                raise ValueError("cli_execのexecutableは絶対パスにしてください")
            _reject_secret_value(exe, "executable")
        elif self.executable is not None or self.argv_template:
            raise ValueError("executable・argv_templateはcli_execだけで使えます")
        if kind is TransportKind.LOCAL_HTTP:
            if not isinstance(self.endpoint, str):
                raise ValueError("local_httpにはendpointが必要です")
            try:
                parts = urlsplit(self.endpoint)
                host = parts.hostname
                port = parts.port
            except ValueError as exc:
                raise ValueError("endpointのURLが不正です") from exc
            if parts.scheme not in ("http", "https") or host not in LOOPBACK_HOSTS:
                raise ValueError(
                    "endpointはループバック（127.0.0.1/localhost/[::1]）のURLだけです"
                )
            if parts.username or parts.password:
                raise ValueError("endpointに認証情報は入れられません")
            if port is not None and not 1 <= port <= 65535:
                raise ValueError("endpointのポートは1〜65535にしてください")
        elif self.endpoint is not None:
            raise ValueError("endpointはlocal_httpだけで使えます")
        if kind in (TransportKind.APP_SERVER, TransportKind.DESKTOP_WORKFLOW):
            if not _is_identifier(self.app_id):
                raise ValueError("app_id（識別子）が必要です")
        elif self.app_id is not None:
            raise ValueError("app_idはapp_server/desktop_workflowだけで使えます")

    # {
    #   "責務": "認証とdeployment_kindの組合せを検査する（キーの値は持たない）",
    #   "処理": ["provider_apiはremote_directとenv_varが必須", "provider_api以外はlocalだけ", "env_varだけがauth_env_nameを持ち、大文字の環境変数名の形式であること"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _check_auth_fields(self) -> None:
        is_api = self.transport_kind is TransportKind.PROVIDER_API
        if is_api != (self.deployment_kind is DeploymentKind.REMOTE_DIRECT):
            raise ValueError("provider_apiとremote_directは必ず対で使ってください")
        if is_api and self.auth_kind is not AuthKind.ENV_VAR:
            raise ValueError("provider_apiの認証はenv_varにしてください")
        if self.auth_kind is AuthKind.ENV_VAR:
            name = self.auth_env_name
            if (
                not isinstance(name, str)
                or AUTH_ENV_NAME_PATTERN.fullmatch(name) is None
            ):
                raise ValueError(
                    "auth_env_nameは大文字の環境変数名（キーの値ではなく名前）にしてください"
                )
        elif self.auth_env_name is not None:
            raise ValueError("auth_env_nameはenv_varの時だけ使えます")

    # {
    #   "責務": "辞書から復元する。未知キー・不足キー・秘密名キー・sk-値はValueError",
    #   "処理": ["キーを検査する", "列挙・集合・tupleへ変換する", "permissionを復元して構築する"],
    #   "引数": {"data": "to_dictと同じ形の辞書"},
    #   "戻り値": {"registration": "ExternalAgentRegistration"}
    # }
    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ExternalAgentRegistration:
        required = frozenset(
            {"registration_id", "transport_kind", "capabilities", "permission"}
        )
        optional = frozenset(
            {
                "executable",
                "endpoint",
                "app_id",
                "auth_kind",
                "modalities",
                "stdin_format",
                "stdout_format",
                "argv_template",
                "env_allowlist",
                "provenance",
                "deployment_kind",
                "auth_env_name",
            }
        )
        _check_dict_keys(data, required, optional, "registration")
        values = dict(data)
        try:
            values["transport_kind"] = TransportKind(values["transport_kind"])
            if "auth_kind" in values:
                values["auth_kind"] = AuthKind(values["auth_kind"])
            if "deployment_kind" in values:
                values["deployment_kind"] = DeploymentKind(values["deployment_kind"])
        except ValueError as exc:
            raise ValueError(
                "transport_kind・auth_kind・deployment_kindが契約外です"
            ) from exc
        for key in ("capabilities", "modalities"):
            if key in values:
                if not isinstance(values[key], (list, tuple, set, frozenset)):
                    raise ValueError(f"{key}は配列にしてください")
                # frozensetへ変える前に、各要素が文字列か調べる（TypeErrorを出さない）
                if not all(isinstance(item, str) for item in values[key]):  # type: ignore[attr-defined]
                    raise ValueError(f"{key}の要素は文字列にしてください")
                values[key] = frozenset(values[key])  # type: ignore[arg-type]
        for key in ("argv_template", "env_allowlist"):
            if key in values:
                if not isinstance(values[key], (list, tuple)):
                    raise ValueError(f"{key}は配列にしてください")
                values[key] = tuple(values[key])  # type: ignore[arg-type]
        permission = values["permission"]
        if not isinstance(permission, ExternalAgentPermissionProfile):
            permission = ExternalAgentPermissionProfile.from_dict(permission)  # type: ignore[arg-type]
        values["permission"] = permission
        return cls(**values)  # type: ignore[arg-type]

    # {
    #   "責務": "JSONに書ける辞書へ変換する",
    #   "処理": ["列挙は値へ、集合・tupleは並べた配列へ変える"],
    #   "引数": [],
    #   "戻り値": {"data": "辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "registration_id": self.registration_id,
            "transport_kind": self.transport_kind.value,
            "executable": self.executable,
            "endpoint": self.endpoint,
            "app_id": self.app_id,
            "auth_kind": self.auth_kind.value,
            "capabilities": sorted(self.capabilities),
            "modalities": sorted(self.modalities),
            "stdin_format": self.stdin_format,
            "stdout_format": self.stdout_format,
            "argv_template": list(self.argv_template),
            "env_allowlist": list(self.env_allowlist),
            "permission": self.permission.to_dict(),
            "provenance": self.provenance,
            "deployment_kind": self.deployment_kind.value,
            "auth_env_name": self.auth_env_name,
        }


# {
#   "責務": "固めたpayloadの中で、上限超過・固められない値を表す目印。検問で必ず拒否される",
#   "フィールド": {}
# }
class _RejectedNode:
    pass


_REJECTED_NODE = _RejectedNode()


# {
#   "責務": "payloadを入れ子ごと不変のスナップショットへ固める（dict→読み取り専用Mapping、list→tuple、set→frozenset、bytearray→bytes）",
#   "処理": ["ノード数を数え、深さ・ノード数の上限を超えたら目印に置き換える", "Mapping・配列・集合を再帰的に固める", "それ以外の値はそのまま返す（検問が型を調べる）"],
#   "引数": {"value": "固める値", "depth": "現在の深さ（ルートは0）", "budget": "走査したノード数を数える1要素のリスト"},
#   "戻り値": {"frozen": "不変にした値。上限超過は_REJECTED_NODE"}
# }
def _freeze_payload(value: object, depth: int, budget: list[int]) -> object:
    budget[0] += 1
    if budget[0] > MAX_PAYLOAD_NODES or depth > MAX_PAYLOAD_DEPTH:
        return _REJECTED_NODE
    if isinstance(value, Mapping):
        frozen_map: dict[object, object] = {}
        for key, item in value.items():
            if budget[0] > MAX_PAYLOAD_NODES:
                frozen_map[key] = _REJECTED_NODE
                break
            frozen_map[key] = _freeze_payload(item, depth + 1, budget)
        return MappingProxyType(frozen_map)
    if isinstance(value, (list, tuple, set, frozenset)):
        items: list[object] = []
        for item in value:
            if budget[0] > MAX_PAYLOAD_NODES:
                items.append(_REJECTED_NODE)
                break
            items.append(_freeze_payload(item, depth + 1, budget))
        if isinstance(value, (set, frozenset)):
            try:
                return frozenset(items)
            except TypeError:
                # 固めた結果がhashできない要素は、集合に入れられないので拒否対象にする
                return _REJECTED_NODE
        return tuple(items)
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    return value


# {
#   "責務": "1回の依頼（不変）。何を送るかを宣言する",
#   "フィールド": {
#     "request_id": "RunnerRequestと同じ規則",
#     "registration_id": "登録ID",
#     "capability": "呼ぶ能力",
#     "data_classes": "実際に送るprivacy区分（1件以上）",
#     "payload": "送る要約。生成時に入れ子ごと不変のスナップショットへ固める"
#   }
# }
@dataclass(frozen=True)
class ExternalAgentRequest:
    request_id: str
    registration_id: str
    capability: str
    data_classes: tuple[str, ...]
    payload: Mapping[str, object] = field(default_factory=dict)

    # {
    #   "責務": "依頼の形を検査する（登録済みかはadmitが判定する）",
    #   "処理": ["request_idの形", "区分IDの形", "payloadがMappingか", "payloadを不変のスナップショットへ固める"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not REQUEST_ID_PATTERN.fullmatch(
            self.request_id
        ):
            raise ValueError("request_idは1〜64文字の英数字・-・_にしてください")
        if not isinstance(self.registration_id, str) or not isinstance(
            self.capability, str
        ):
            raise ValueError("registration_id・capabilityは文字列にしてください")
        _check_data_class_ids(self.data_classes, "data_classes")
        if not isinstance(self.payload, Mapping):
            raise ValueError("payloadは辞書にしてください")
        # 呼び出し側が後から元のオブジェクトを変えても、検問と送信の内容が同じになるよう固める
        object.__setattr__(self, "payload", _freeze_payload(self.payload, 0, [0]))


# {
#   "責務": "runner(#569)のRunnerPolicyを作るための値。cwd等は呼び出し側が足す",
#   "フィールド": {"argv": "executable + argv_template", "env_allowlist": "環境変数名", "timeout_s": "期限秒"}
# }
@dataclass(frozen=True)
class RunnerPolicyArgs:
    argv: tuple[str, ...]
    env_allowlist: tuple[str, ...]
    timeout_s: float


# {
#   "責務": "検問の結果（例外にしない）",
#   "フィールド": {
#     "allowed": "実行してよいか",
#     "reason_code": "許可はok。拒否は固定コード",
#     "runner_policy_args": "許可時だけ。拒否時はNone",
#     "lease_id": "許可時だけ発行する不透明な文字列。releaseで枠を結びつける。拒否時はNone"
#   }
# }
@dataclass(frozen=True)
class AdmissionDecision:
    allowed: bool
    reason_code: str
    runner_policy_args: RunnerPolicyArgs | None = None
    lease_id: str | None = None


# {
#   "責務": "能力の問合せ結果。事前確認が無効なら両方とも空",
#   "フィールド": {"capabilities": "能力の集合", "modalities": "対応する入力の種類"}
# }
@dataclass(frozen=True)
class AgentCapabilities:
    capabilities: frozenset[str] = frozenset()
    modalities: frozenset[str] = frozenset()


# {
#   "責務": "検問の拒否結果を作る小さな関数",
#   "処理": ["allowed=Falseで固定コードを持つ結果を返す"],
#   "引数": {"code": "拒否コード"},
#   "戻り値": {"decision": "AdmissionDecision"}
# }
def _deny(code: str) -> AdmissionDecision:
    return AdmissionDecision(allowed=False, reason_code=code)


# {
#   "責務": "文字列がメールアドレス様（local@domain.tld）か、線形時間で判定する",
#   "処理": ["@が無ければ即False", "各@について直前が空白・@でないか調べる", "直後のドメイン部に、前後に1文字以上ある.があるか調べる"],
#   "引数": {"text": "調べる文字列"},
#   "戻り値": {"found": "メール様ならTrue"}
# }
def _looks_like_email(text: str) -> bool:
    at = text.find("@")
    while at != -1:
        if at > 0 and not text[at - 1].isspace() and text[at - 1] != "@":
            domain = EMAIL_DOMAIN_PATTERN.match(text, at + 1).group()  # type: ignore[union-attr]
            dot = domain.find(".", 1)
            if dot != -1 and dot <= len(domain) - 2:
                return True
        at = text.find("@", at + 1)
    return False


# {
#   "責務": "payloadに送ってはいけないもの（画像バイト列・メール様文字列・許可外の画像キー）が無いか調べる",
#   "処理": ["幅優先で走査し、深さとノード数で打ち切る", "子要素をキューへ積む前に、全体のノード数が上限を超えないか確認する", "bytes系・メール様文字列・画像キーを検出する"],
#   "引数": {"payload": "送る要約", "allow_image": "画像を許すか"},
#   "戻り値": {"ok": "問題がなければTrue"}
# }
def _payload_is_clean(payload: Mapping[str, object], allow_image: bool) -> bool:
    queue: deque[tuple[object, int]] = deque([(payload, 0)])
    visited = 0
    while queue:
        node, depth = queue.popleft()
        visited += 1
        if visited > MAX_PAYLOAD_NODES or depth > MAX_PAYLOAD_DEPTH:
            return False
        if isinstance(node, (bytes, bytearray, memoryview)):
            return False
        if isinstance(node, str):
            if _looks_like_email(node):
                return False
        elif isinstance(node, Mapping):
            # 処理済み + キュー内 + これから積む数が上限を超えるなら、積まずに拒否する
            if visited + len(queue) + len(node) > MAX_PAYLOAD_NODES:
                return False
            for key, value in node.items():
                if not isinstance(key, str):
                    return False
                lowered = key.lower()
                if _looks_like_email(key):
                    return False
                if not allow_image and any(m in lowered for m in IMAGE_KEY_MARKERS):
                    return False
                queue.append((value, depth + 1))
        elif isinstance(node, (list, tuple, set, frozenset)):
            if visited + len(queue) + len(node) > MAX_PAYLOAD_NODES:
                return False
            queue.extend((item, depth + 1) for item in node)
        elif node is not None and not isinstance(node, (bool, int, float)):
            return False
    return True


# {
#   "責務": "外部Agentの登録と、実行前の検問（fail-closed）を持つ。起動はしない",
#   "フィールド": {
#     "_registrations": "登録ID→登録",
#     "_revisions": "登録ID→登録ごとの世代番号（登録のたびに増える）",
#     "_disabled": "無効化した登録ID",
#     "_prechecks": "登録ID→(ok, 確認時刻ms, detail)",
#     "_active": "request_id→(登録ID, 自動解放時刻ms, lease_id)",
#     "_calls": "登録ID→直近1時間の呼出し時刻（最大max_calls_per_hour件）",
#     "_consent_lookup": "区分IDの同意の有無を返す関数",
#     "_policy_lookup": "区分IDのDataClassPolicyを返す関数（未知はNone）",
#     "_precheck_ttl_ms": "事前確認の有効期間"
#   }
# }
class ExternalAgentRegistry:
    # {
    #   "責務": "判定関数と事前確認の有効期間を受け取り、空のレジストリを作る",
    #   "処理": ["関数を保持する", "状態の入れ物と排他ロックを用意する"],
    #   "引数": {"consent_lookup": "区分ID→同意の有無", "policy_lookup": "区分ID→DataClassPolicyまたはNone", "precheck_ttl_ms": "事前確認の有効期間ms"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        consent_lookup: Callable[[str], bool],
        policy_lookup: Callable[[str], DataClassPolicy | None],
        precheck_ttl_ms: int = DEFAULT_PRECHECK_TTL_MS,
    ) -> None:
        if precheck_ttl_ms <= 0:
            raise ValueError("precheck_ttl_msは正の値にしてください")
        self._consent_lookup = consent_lookup
        self._policy_lookup = policy_lookup
        self._precheck_ttl_ms = precheck_ttl_ms
        self._registrations: dict[str, ExternalAgentRegistration] = {}
        self._revisions: dict[str, int] = {}
        self._revision_counter = 0
        self._disabled: set[str] = set()
        self._prechecks: dict[str, tuple[bool, float, str]] = {}
        self._active: dict[str, tuple[str, float, str]] = {}
        self._calls: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    # {
    #   "責務": "登録を追加する。重複は上書きせずValueError。登録しただけでは実行を許さない",
    #   "処理": ["型を調べる", "重複を調べる", "保持して新しい世代番号を振る"],
    #   "引数": {"registration": "登録"},
    #   "戻り値": []
    # }
    def register(self, registration: ExternalAgentRegistration) -> None:
        if not isinstance(registration, ExternalAgentRegistration):
            raise ValueError("ExternalAgentRegistrationを渡してください")
        with self._lock:
            if registration.registration_id in self._registrations:
                raise ValueError(
                    "registration_idが重複しています（先にunregisterしてください）"
                )
            self._registrations[registration.registration_id] = registration
            self._revision_counter += 1
            self._revisions[registration.registration_id] = self._revision_counter

    # {
    #   "責務": "登録と、その事前確認・呼出し記録・実行中の記録を消す",
    #   "処理": ["各辞書から取り除く（世代番号も消す）"],
    #   "引数": {"registration_id": "登録ID"},
    #   "戻り値": {"removed": "登録があって消したらTrue"}
    # }
    def unregister(self, registration_id: str) -> bool:
        with self._lock:
            existed = self._registrations.pop(registration_id, None) is not None
            self._revisions.pop(registration_id, None)
            self._disabled.discard(registration_id)
            self._prechecks.pop(registration_id, None)
            self._calls.pop(registration_id, None)
            for rid in [
                r for r, (reg, _, _) in self._active.items() if reg == registration_id
            ]:
                del self._active[rid]
            return existed

    # {
    #   "責務": "登録IDから登録を取り出す（読み取り専用の公開取得口）",
    #   "処理": ["ロックを取る", "登録IDで引く"],
    #   "引数": {"registration_id": "登録ID"},
    #   "戻り値": {"registration": "登録。未登録はNone"}
    # }
    def get_registration(
        self, registration_id: str
    ) -> ExternalAgentRegistration | None:
        with self._lock:
            return self._registrations.get(registration_id)

    # {
    #   "責務": "登録の今の世代番号を返す。事前確認の開始時に控え、record_precheckへ渡すために使う",
    #   "処理": ["世代番号を引く"],
    #   "引数": {"registration_id": "登録ID"},
    #   "戻り値": {"revision": "世代番号。未登録はNone"}
    # }
    def registration_revision(self, registration_id: str) -> int | None:
        with self._lock:
            return self._revisions.get(registration_id)

    # {
    #   "責務": "登録を無効化・再有効化する（無効中はregistration_disabled）",
    #   "処理": ["登録の有無を調べて集合を更新する"],
    #   "引数": {"registration_id": "登録ID", "enabled": "有効にするか"},
    #   "戻り値": []
    # }
    def set_enabled(self, registration_id: str, enabled: bool) -> None:
        with self._lock:
            if registration_id not in self._registrations:
                raise ValueError("未登録のregistration_idです")
            if enabled:
                self._disabled.discard(registration_id)
            else:
                self._disabled.add(registration_id)

    # {
    #   "責務": "呼び出し側が行った事前確認（ログイン確認など）の結果を記録する",
    #   "処理": ["時刻が有限か調べる", "世代番号が指定されていれば現在の登録と一致するか調べる", "結果・時刻・詳細を保持する"],
    #   "引数": {"registration_id": "登録ID", "ok": "確認が成功したか", "checked_at_ms": "確認時刻ms（NaN・infはValueError）", "detail": "診断用の短い文字列（秘密を入れない）", "revision": "確認を始めた時のregistration_revision。Noneなら現在の登録へ記録"},
    #   "戻り値": {"recorded": "記録したらTrue。世代が違う（確認中に登録が差し替わった）・登録が無いのに世代を指定した時はFalse"}
    # }
    def record_precheck(
        self,
        registration_id: str,
        ok: bool,
        checked_at_ms: float,
        detail: str = "",
        revision: int | None = None,
    ) -> bool:
        checked_at = float(checked_at_ms)
        if not math.isfinite(checked_at):
            raise ValueError("checked_at_msは有限の数値にしてください")
        with self._lock:
            if registration_id not in self._registrations:
                if revision is not None:
                    return False
                raise ValueError("未登録のregistration_idです")
            if revision is not None and revision != self._revisions.get(
                registration_id
            ):
                return False
            # 文字列以外（int・None等）も例外にせず、文字列化してから切り詰める
            self._prechecks[registration_id] = (
                bool(ok),
                checked_at,
                str(detail)[:200],
            )
            return True

    # {
    #   "責務": "事前確認が有効（okかつ鮮度内）か判定する。ロック内で呼ぶ",
    #   "処理": ["現在時刻が有限か調べる（不正な時計はfail-closed）", "記録の有無とokを調べる", "経過時間をttlと比べる"],
    #   "引数": {"registration_id": "登録ID", "now_ms": "現在時刻ms"},
    #   "戻り値": {"code": "有効ならNone。無ければprecheck_unconfirmed、古い・時計が不正ならprecheck_stale"}
    # }
    def _precheck_problem(self, registration_id: str, now_ms: float) -> str | None:
        record = self._prechecks.get(registration_id)
        if record is None or not record[0]:
            return "precheck_unconfirmed"
        if not math.isfinite(now_ms):
            return "precheck_stale"
        age = now_ms - record[1]
        if age < 0 or age > self._precheck_ttl_ms:
            return "precheck_stale"
        return None

    # {
    #   "責務": "期限切れの自動解放と、1時間を過ぎた呼出し記録の掃除をする。ロック内で呼ぶ",
    #   "処理": ["時計が有限でなければ何も消さない", "解放時刻を過ぎた実行中記録を消す", "窓の記録を全件走査して期限切れを除く（窓は最大max_calls_per_hour件）"],
    #   "引数": {"now_ms": "現在時刻ms"},
    #   "戻り値": []
    # }
    def _purge(self, now_ms: float) -> None:
        if not math.isfinite(now_ms):
            return
        for rid in [
            r for r, (_, expires, _) in self._active.items() if now_ms >= expires
        ]:
            del self._active[rid]
        for window in self._calls.values():
            # 時刻が逆順に記録されても取りこぼさないよう、先頭だけでなく全件を見る
            alive = [t for t in window if now_ms - t < HOUR_MS]
            if len(alive) != len(window):
                window.clear()
                window.extend(alive)

    # {
    #   "責務": "区分ごとに方針と同意を調べ、最初に当たった拒否コードを返す",
    #   "処理": ["policy_lookupで未知・forbidden・remote neverを判定（例外は未宣言扱い）", "consent_lookupで同意を判定（例外は同意なし扱い）"],
    #   "引数": {"data_classes": "依頼の区分ID"},
    #   "戻り値": {"code": "問題なければNone。あれば拒否コード"}
    # }
    def _privacy_problem(self, data_classes: tuple[str, ...]) -> str | None:
        for class_id in data_classes:
            try:
                policy = self._policy_lookup(class_id)
            except Exception:
                # 方針を確認できない区分は送らない（fail-closed）
                return "data_class_not_declared"
            if policy is None:
                return "data_class_not_declared"
            if policy.sensitivity == "forbidden":
                return "data_class_forbidden"
            if policy.remote == "never":
                return "remote_not_allowed"
            try:
                consented = self._consent_lookup(class_id) is True
            except Exception:
                # 同意を確認できないものは実行しない（fail-closed）
                return "consent_missing"
            if not consented:
                return "consent_missing"
        return None

    # {
    #   "責務": "依頼を検問する。設計書の順に調べ、最初の拒否コードで止める。例外にしない",
    #   "処理": ["登録・無効化・capability・transport", "実行ファイルの存在", "区分の部分集合", "方針と同意", "payload（画像キーは依頼が画像区分を宣言した時だけ許可）", "事前確認", "同時実行と呼出し回数", "許可ならlease_idを発行し、記録して制限値を返す"],
    #   "引数": {"request": "依頼", "now_ms": "現在時刻ms（注入）"},
    #   "戻り値": {"decision": "AdmissionDecision。許可時はlease_idを持つ"}
    # }
    def admit(self, request: ExternalAgentRequest, now_ms: float) -> AdmissionDecision:
        with self._lock:
            self._purge(now_ms)
            registration = self._registrations.get(request.registration_id)
            if registration is None:
                return _deny("unknown_registration")
            if request.registration_id in self._disabled:
                return _deny("registration_disabled")
            if request.capability not in registration.capabilities:
                return _deny("capability_not_registered")
            is_api = (
                registration.transport_kind is TransportKind.PROVIDER_API
                and registration.deployment_kind is DeploymentKind.REMOTE_DIRECT
            )
            if registration.transport_kind is not TransportKind.CLI_EXEC and not is_api:
                return _deny("transport_unsupported")
            if not is_api:
                try:
                    executable_ok = Path(registration.executable or "").is_file()
                except OSError:
                    executable_ok = False
                if not executable_ok:
                    return _deny("executable_missing")
            permission = registration.permission
            if not set(request.data_classes) <= set(permission.data_classes):
                return _deny("data_class_not_declared")
            problem = self._privacy_problem(request.data_classes)
            if problem is not None:
                return _deny(problem)
            # 画像キーは、登録がimageを持ち、かつ依頼が画像区分を宣言した時だけ許す
            # （宣言した区分は、ここまでの方針・同意の検査を通っている）
            allow_image = "image" in registration.modalities and any(
                marker in class_id
                for class_id in request.data_classes
                for marker in IMAGE_DATA_CLASS_MARKERS
            )
            if not _payload_is_clean(request.payload, allow_image):
                return _deny("payload_rejected")
            # provider_apiにはログイン確認が無い（有効フラグ・キー・上限は接続口が検査する）
            problem = (
                None
                if is_api
                else self._precheck_problem(request.registration_id, now_ms)
            )
            if problem is not None:
                return _deny(problem)
            running = sum(
                1
                for reg, _, _ in self._active.values()
                if reg == request.registration_id
            )
            if (
                request.request_id in self._active
                or running >= permission.max_concurrency
            ):
                return _deny("concurrency_exceeded")
            window = self._calls.setdefault(request.registration_id, deque())
            if len(window) >= permission.max_calls_per_hour:
                return _deny("rate_limited")
            window.append(now_ms)
            lease_id = uuid.uuid4().hex
            # Runnerは停止後に最大RUNNER_STOP_GRACE_S秒待つので、その分を足して枠を空ける
            expires = now_ms + (permission.timeout_s * 2 + RUNNER_STOP_GRACE_S) * 1000.0
            self._active[request.request_id] = (
                request.registration_id,
                expires,
                lease_id,
            )
            args = RunnerPolicyArgs(
                argv=(
                    ()
                    if is_api
                    else (registration.executable or "", *registration.argv_template)
                ),
                env_allowlist=registration.env_allowlist,
                timeout_s=float(permission.timeout_s),
            )
            return AdmissionDecision(True, "ok", args, lease_id)

    # {
    #   "責務": "実行が終わった依頼の同時実行枠を解放する（二重解放は何もしない）。呼出し回数の窓は戻さない",
    #   "処理": ["lease_idが渡されたら、現在の枠のlease_idと一致する時だけ取り除く", "lease_idがNoneならrequest_idだけで取り除く"],
    #   "引数": {"request_id": "依頼ID", "lease_id": "admitが発行したlease_id。遅れたreleaseが同じrequest_idの新しい枠を消さないために使う"},
    #   "戻り値": []
    # }
    def release(self, request_id: str, lease_id: str | None = None) -> None:
        with self._lock:
            entry = self._active.get(request_id)
            if entry is None:
                return
            if lease_id is not None and entry[2] != lease_id:
                return
            del self._active[request_id]

    # {
    #   "責務": "事前確認が有効な登録だけ、能力と入力の種類を返す",
    #   "処理": ["登録の有無・無効化・事前確認の鮮度（時計が不正なら無効）を調べる", "有効なら集合を返す"],
    #   "引数": {"registration_id": "登録ID", "now_ms": "現在時刻ms（注入）"},
    #   "戻り値": {"result": "AgentCapabilities。無効なら空の集合"}
    # }
    def capabilities(self, registration_id: str, now_ms: float) -> AgentCapabilities:
        with self._lock:
            registration = self._registrations.get(registration_id)
            if (
                registration is None
                or registration_id in self._disabled
                or self._precheck_problem(registration_id, now_ms) is not None
            ):
                return AgentCapabilities()
            return AgentCapabilities(registration.capabilities, registration.modalities)
