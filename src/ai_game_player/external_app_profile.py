"""版つきExternal App Profile（Step・Window Identity・Selector・Permission）の型と検証。

設計書: doc/design/issue-589-ai-app-profile.md
この部品は設定の形だけを検証する。実ウィンドウ操作・実行は含まない（preflightは external_app_preflight）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
import math
import re
from typing import Any

from ai_game_player.external_agent_registration import IDENTIFIER_PATTERN
from ai_game_player.external_agent_runner import is_secret_name

# 対応するProfileの版。これ以外（古い版・新しい版）は拒否する
PROFILE_SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = frozenset({PROFILE_SCHEMA_VERSION})
# Step1件の制限時間の上限（ms）。#568の起動上限（600秒）と同じ
MAX_TIMEOUT_MS = 600_000.0
MAX_TEXT_LENGTH = 256
MAX_PROCESS_NAME_LENGTH = 260
MAX_VERSION_LENGTH = 64
# privacy区分IDの形（data_class_policy と同じ）
DATA_CLASS_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
PROVENANCES = frozenset({"user_installed", "bundled"})
SELECTOR_STATUSES = frozenset({"valid", "revoked"})
LOGIN_HANDLING_NEEDS_USER = "needs_user"
# 実行系のキー名。raw scriptとして拒否する（列挙の外でも必ず拒否する）
RAW_SCRIPT_KEYS = frozenset(
    {"script", "command", "exec", "cmd", "shell", "argv", "code", "eval"}
)


# {
#   "責務": "Profileの検証で契約外の値を見つけた時の理由コード付き例外",
#   "フィールド": {"reason": "固定の理由コード（例: schema_version_unsupported）"}
# }
class ProfileError(ValueError):
    # {
    #   "責務": "理由コードと補足文から例外を作る",
    #   "処理": ["理由コードを保存する", "補足を含むメッセージを親へ渡す"],
    #   "引数": {"reason": "固定の理由コード", "detail": "補足（秘密を含めない）"},
    #   "戻り値": []
    # }
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


# {
#   "責務": "Step種別。#589の対象（activate〜focus_restore）だけを列挙する",
#   "フィールド": {"値": "列挙値はdocの種別表と一致させる"}
# }
class StepKind(str, Enum):
    ACTIVATE = "activate"
    WINDOW_WAIT = "window_wait"
    FOCUS = "focus"
    CLICK = "click"
    KEY = "key"
    TEXT_SUBMIT = "text_submit"
    WAIT_COMPLETION = "wait_completion"
    RESULT_EXTRACTION = "result_extraction"
    FOCUS_RESTORE = "focus_restore"


# Selectorを必須にするStep種別（対象要素を指すもの）
SELECTOR_REQUIRED_KINDS = frozenset(
    {
        StepKind.FOCUS,
        StepKind.CLICK,
        StepKind.TEXT_SUBMIT,
        StepKind.WAIT_COMPLETION,
        StepKind.RESULT_EXTRACTION,
    }
)


# {
#   "責務": "1つの文字列値が識別子・名前・版などの形式に合うかを検証する",
#   "処理": ["型と空でないことを確かめる", "長さと形式を確かめる", "sk-で始まる値を秘密として拒否する"],
#   "引数": {"value": "検証する値", "name": "エラー表示用の項目名", "pattern": "許す形式", "max_length": "最大文字数"},
#   "戻り値": ["[]"]
# }
def _check_text(
    value: object, name: str, *, max_length: int, pattern: re.Pattern[str] | None = None
) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ProfileError("invalid_value", f"{name}は空でない文字列にしてください")
    if value.startswith("sk-"):
        raise ProfileError(
            "secret_like_value", f"{name}に秘密らしい値を入れないでください"
        )
    if len(value) > max_length:
        raise ProfileError("invalid_value", f"{name}が{max_length}文字を超えています")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise ProfileError("invalid_value", f"{name}の形式が不正です")


# {
#   "責務": "識別子（英小文字で始まる）の形式を検証する",
#   "処理": ["_check_textへIDENTIFIER_PATTERNを渡す"],
#   "引数": {"value": "検証する識別子", "name": "項目名"},
#   "戻り値": ["[]"]
# }
def _identifier(value: object, name: str) -> None:
    _check_text(value, name, max_length=64, pattern=IDENTIFIER_PATTERN)


# {
#   "責務": "タイムアウト（ms）が有限で0より大きく上限以下かを検証する",
#   "処理": ["bool・文字列を拒否する", "NaNと無限大を拒否する", "範囲を確かめる"],
#   "引数": {"value": "timeout_ms", "name": "項目名"},
#   "戻り値": ["[]"]
# }
def _timeout(value: object, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileError("invalid_value", f"{name}は数値にしてください")
    if not math.isfinite(float(value)):
        raise ProfileError("invalid_value", f"{name}は有限の値にしてください")
    if not 0 < float(value) <= MAX_TIMEOUT_MS:
        raise ProfileError(
            "invalid_value",
            f"{name}は0より大きく{int(MAX_TIMEOUT_MS)}以下にしてください",
        )


# {
#   "責務": "値が列（list/tuple）であることを確かめ、tupleとして返す",
#   "処理": ["list・tupleを受け付ける", "それ以外は拒否する"],
#   "引数": {"value": "検証する値", "name": "項目名"},
#   "戻り値": ["tuple[Any, ...]: 同じ要素のtuple"]
# }
def _as_tuple(value: object, name: str) -> tuple[Any, ...]:
    if not isinstance(value, (list, tuple)):
        raise ProfileError("invalid_value", f"{name}は列にしてください")
    return tuple(value)


# {
#   "責務": "dictのキーが既知の範囲にあり、実行系のキーや秘密らしい名前を含まないことを確かめる",
#   "処理": ["Mappingか確かめる", "実行系のキーをraw_script_rejectedで拒否する", "既知以外をunknown_keyで拒否する", "必須キーの欠落を拒否する"],
#   "引数": {"data": "検査するdict", "allowed": "既知のキー", "required": "必須のキー", "where": "エラー表示用の場所"},
#   "戻り値": ["[]"]
# }
def _expect_keys(
    data: object, allowed: frozenset[str], required: frozenset[str], where: str
) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise ProfileError("invalid_value", f"{where}はdictにしてください")
    for key in data:
        if not isinstance(key, str):
            raise ProfileError("invalid_value", f"{where}のキーは文字列にしてください")
        if key in RAW_SCRIPT_KEYS:
            raise ProfileError(
                "raw_script_rejected", f"{where}に実行系のキー{key}は使えません"
            )
        if key not in allowed:
            if is_secret_name(key):
                raise ProfileError(
                    "secret_like_value", f"{where}に秘密らしいキーは使えません"
                )
            raise ProfileError("unknown_key", f"{where}の未知のキー{key}は使えません")
    missing = required - set(data)
    if missing:
        raise ProfileError(
            "invalid_value", f"{where}に必須キーがありません: {sorted(missing)}"
        )
    return data


# {
#   "責務": "アプリの識別情報（ID・実行ファイル名・検証済みの版）を不変で保持する",
#   "フィールド": {
#     "app_id": "アプリの識別子",
#     "process_image_name": "実行ファイル名（パス区切りを含まない）",
#     "allowed_versions": "検証済みのアプリ版の一覧（1件以上）"
#   }
# }
@dataclass(frozen=True)
class AppIdentity:
    app_id: str
    process_image_name: str
    allowed_versions: tuple[str, ...]

    # {
    #   "責務": "構築時にアプリ識別情報の形と版の一覧を検証する",
    #   "処理": ["app_idを識別子として検査する", "実行ファイル名を検査する", "版を1件以上・重複なし・文字列で検査する"],
    #   "引数": [],
    #   "戻り値": ["[]"]
    # }
    def __post_init__(self) -> None:
        _identifier(self.app_id, "app_id")
        _check_process_name(self.process_image_name, "process_image_name")
        if not isinstance(self.allowed_versions, tuple) or not self.allowed_versions:
            raise ProfileError(
                "invalid_value", "allowed_versionsは1件以上のtupleにしてください"
            )
        for version in self.allowed_versions:
            _check_text(version, "allowed_versions", max_length=MAX_VERSION_LENGTH)
        if len(set(self.allowed_versions)) != len(self.allowed_versions):
            raise ProfileError("invalid_value", "allowed_versionsに重複があります")


# {
#   "責務": "実行ファイル名が空でなく、パス区切りを含まないことを確かめる",
#   "処理": ["_check_textで長さと形式を検査する", "パス区切りを拒否する"],
#   "引数": {"value": "実行ファイル名", "name": "項目名"},
#   "戻り値": ["[]"]
# }
def _check_process_name(value: object, name: str) -> None:
    _check_text(value, name, max_length=MAX_PROCESS_NAME_LENGTH)
    if isinstance(value, str) and ("/" in value or "\\" in value):
        raise ProfileError("invalid_value", f"{name}にパス区切りを入れないでください")


# {
#   "責務": "対象ウィンドウの識別条件（プロセス名・class・title）を不変で保持する。HWNDやPIDは持たない",
#   "フィールド": {
#     "process_image_name": "所有プロセスの実行ファイル名（AppIdentityと一致が必要）",
#     "window_class": "ウィンドウのclass名",
#     "title": "ウィンドウタイトル（完全一致で比較する）"
#   }
# }
@dataclass(frozen=True)
class WindowIdentity:
    process_image_name: str
    window_class: str
    title: str

    # {
    #   "責務": "構築時にウィンドウ識別条件の形を検証する",
    #   "処理": ["実行ファイル名を検査する", "class名とtitleを空でない文字列として検査する"],
    #   "引数": [],
    #   "戻り値": ["[]"]
    # }
    def __post_init__(self) -> None:
        _check_process_name(self.process_image_name, "process_image_name")
        _check_text(self.window_class, "window_class", max_length=MAX_TEXT_LENGTH)
        _check_text(self.title, "title", max_length=MAX_TEXT_LENGTH)


# {
#   "責務": "要素を指す条件を、検証した版と失効状態つきで保持する",
#   "フィールド": {
#     "selector_id": "Profile内で一意の識別子",
#     "app_version": "このSelectorを検証した版（AppIdentity.allowed_versionsに含まれる）",
#     "revision": "改訂番号（1以上）",
#     "status": "valid または revoked"
#   }
# }
@dataclass(frozen=True)
class Selector:
    selector_id: str
    app_version: str
    revision: int
    status: str

    # {
    #   "責務": "構築時にSelectorの形（識別子・版・改訂・状態）を検証する",
    #   "処理": ["selector_idを識別子として検査する", "revisionを1以上の整数（bool不可）で検査する", "statusを固定値に限る"],
    #   "引数": [],
    #   "戻り値": ["[]"]
    # }
    def __post_init__(self) -> None:
        _identifier(self.selector_id, "selector_id")
        _check_text(self.app_version, "app_version", max_length=MAX_VERSION_LENGTH)
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or self.revision < 1
        ):
            raise ProfileError("invalid_value", "revisionは1以上の整数にしてください")
        if self.status not in SELECTOR_STATUSES:
            raise ProfileError("invalid_value", "statusはvalidかrevokedにしてください")


# {
#   "責務": "1つのStep（操作1件）を、種別・対象Selector・制限時間つきで保持する",
#   "フィールド": {
#     "step_id": "Profile内で一意の識別子",
#     "kind": "Step種別（StepKind）",
#     "timeout_ms": "制限時間（ms。0より大きく600000以下）",
#     "selector_id": "対象Selectorの識別子（種別により必須）"
#   }
# }
@dataclass(frozen=True)
class Step:
    step_id: str
    kind: StepKind
    timeout_ms: float
    selector_id: str | None = None

    # {
    #   "責務": "構築時にStepの形・種別・制限時間・Selectorの要否を検証する",
    #   "処理": ["step_idを識別子として検査する", "kindを列挙値に限る", "timeout_msを検査する", "種別に応じてselector_idの要否を検査する"],
    #   "引数": [],
    #   "戻り値": ["[]"]
    # }
    def __post_init__(self) -> None:
        _identifier(self.step_id, "step_id")
        if not isinstance(self.kind, StepKind):
            raise ProfileError("unknown_step_kind", "Step種別は列挙値にしてください")
        _timeout(self.timeout_ms, "timeout_ms")
        if self.selector_id is not None:
            _identifier(self.selector_id, "selector_id")
        elif self.kind in SELECTOR_REQUIRED_KINDS:
            raise ProfileError(
                "invalid_value", f"{self.kind.value}にはselector_idが必要です"
            )


# {
#   "責務": "Profileが許す権限（送る区分・ログインの扱い）を不変で保持する",
#   "フィールド": {
#     "data_classes": "送る可能性のあるprivacy区分ID（空でもよい）",
#     "login_handling": "needs_userのみ。自動で同意・ログインしない"
#   }
# }
@dataclass(frozen=True)
class PermissionPolicy:
    data_classes: tuple[str, ...]
    login_handling: str

    # {
    #   "責務": "構築時に区分IDの形とログインの扱いを検証する",
    #   "処理": ["data_classesを列で検査する", "各区分IDの形を検査する", "login_handlingを固定値に限る"],
    #   "引数": [],
    #   "戻り値": ["[]"]
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.data_classes, tuple):
            raise ProfileError("invalid_value", "data_classesはtupleにしてください")
        for data_class in self.data_classes:
            _check_text(
                data_class, "data_classes", max_length=64, pattern=DATA_CLASS_ID_PATTERN
            )
        if self.login_handling != LOGIN_HANDLING_NEEDS_USER:
            raise ProfileError(
                "invalid_value", "login_handlingはneeds_userにしてください"
            )


# {
#   "責務": "版1の外部アプリProfileを不変で保持し、構築時に全体の整合性を検証する",
#   "フィールド": {
#     "schema_version": "Profileの版（1のみ）",
#     "profile_id": "Profileの識別子",
#     "provenance": "出所（user_installed / bundled）",
#     "app": "アプリの識別情報",
#     "window": "ウィンドウの識別条件",
#     "selectors": "要素を指すSelectorの一覧",
#     "steps": "操作Stepの列（順序規則あり）",
#     "permission": "許可する権限"
#   }
# }
@dataclass(frozen=True)
class ExternalAppProfile:
    schema_version: int
    profile_id: str
    provenance: str
    app: AppIdentity
    window: WindowIdentity
    selectors: tuple[Selector, ...]
    steps: tuple[Step, ...]
    permission: PermissionPolicy

    # {
    #   "責務": "dict形式のProfileを読み込む唯一の入口を提供する",
    #   "処理": ["profile_from_dictへ委譲する"],
    #   "引数": {"data": "Profileのdict"},
    #   "戻り値": ["ExternalAppProfile: 検証済みProfile"]
    # }
    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExternalAppProfile:
        return profile_from_dict(data)

    # {
    #   "責務": "Profile全体の整合性（版・識別・Selector参照・Step順序）を構築時に検証する",
    #   "処理": ["版を確かめる", "識別子と出所を検査する", "window識別とappの実行ファイル名の一致を確かめる", "Selectorの一意性と版を確かめる", "Stepの一意性と参照を確かめる", "Step順序を確かめる"],
    #   "引数": [],
    #   "戻り値": ["[]"]
    # }
    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version not in SUPPORTED_SCHEMA_VERSIONS
        ):
            raise ProfileError("schema_version_unsupported", "対応していない版です")
        _identifier(self.profile_id, "profile_id")
        if self.provenance not in PROVENANCES:
            raise ProfileError(
                "invalid_value", "provenanceはuser_installedかbundledにしてください"
            )
        if self.window.process_image_name != self.app.process_image_name:
            raise ProfileError(
                "identity_mismatch", "windowとappの実行ファイル名が一致しません"
            )
        if (
            not isinstance(self.selectors, tuple)
            or not isinstance(self.steps, tuple)
            or not self.steps
        ):
            raise ProfileError(
                "invalid_value", "selectorsはtuple、stepsは1件以上のtupleにしてください"
            )
        selector_ids = [selector.selector_id for selector in self.selectors]
        if len(set(selector_ids)) != len(selector_ids):
            raise ProfileError("duplicate_id", "selector_idが重複しています")
        for selector in self.selectors:
            if selector.app_version not in self.app.allowed_versions:
                raise ProfileError(
                    "invalid_value", "Selectorの版がallowed_versionsにありません"
                )
        step_ids = [step.step_id for step in self.steps]
        if len(set(step_ids)) != len(step_ids):
            raise ProfileError("duplicate_id", "step_idが重複しています")
        known = set(selector_ids)
        for step in self.steps:
            if step.selector_id is not None and step.selector_id not in known:
                raise ProfileError(
                    "selector_missing", "Stepが存在しないselector_idを参照しています"
                )
        _check_step_order(self.steps)


# {
#   "責務": "Step列の順序規則（先頭activate・末尾focus_restore・提出後の完了と結果）を確かめる",
#   "処理": ["先頭がactivate、末尾がfocus_restoreであることを確かめる", "focus_restoreは末尾だけにあることを確かめる", "text_submitの後にwait_completion、その後にresult_extractionがあることを確かめる", "result_extractionの前にwait_completionがあることを確かめる"],
#   "引数": {"steps": "検査するStepの列"},
#   "戻り値": ["[]"]
# }
def _check_step_order(steps: tuple[Step, ...]) -> None:
    kinds = [step.kind for step in steps]
    if kinds[0] != StepKind.ACTIVATE or kinds[-1] != StepKind.FOCUS_RESTORE:
        raise ProfileError(
            "step_order_invalid", "先頭はactivate、末尾はfocus_restoreにしてください"
        )
    if StepKind.FOCUS_RESTORE in kinds[:-1]:
        raise ProfileError(
            "step_order_invalid", "focus_restoreは末尾だけに置いてください"
        )
    for index, kind in enumerate(kinds):
        if kind == StepKind.TEXT_SUBMIT:
            completion = _find_kind(kinds, StepKind.WAIT_COMPLETION, index + 1)
            if (
                completion is None
                or _find_kind(kinds, StepKind.RESULT_EXTRACTION, completion + 1) is None
            ):
                raise ProfileError(
                    "step_order_invalid",
                    "text_submitの後にwait_completionとresult_extractionが必要です",
                )
        if (
            kind == StepKind.RESULT_EXTRACTION
            and _find_kind(kinds, StepKind.WAIT_COMPLETION, 0, index) is None
        ):
            raise ProfileError(
                "step_order_invalid", "result_extractionの前にwait_completionが必要です"
            )


# {
#   "責務": "指定範囲で、指定の種別が最初に現れる位置を返す",
#   "処理": ["startから終端までを順に調べる", "最初の一致の位置を返す"],
#   "引数": {"kinds": "Step種別の列", "kind": "探す種別", "start": "開始位置", "end": "終端（含まない）"},
#   "戻り値": ["int | None: 一致した位置。無ければNone"]
# }
def _find_kind(
    kinds: list[StepKind], kind: StepKind, start: int, end: int | None = None
) -> int | None:
    stop = len(kinds) if end is None else end
    for position in range(start, stop):
        if kinds[position] == kind:
            return position
    return None


# {
#   "責務": "dict形式のProfile（版1）を検証してExternalAppProfileを作る",
#   "処理": ["schema_versionを先に確かめる", "各階層のキーを既知の範囲で検査する", "値を型へ変換して各dataclassの検証に任せる"],
#   "引数": {"data": "JSON相当のdict"},
#   "戻り値": ["ExternalAppProfile: 検証済みの不変Profile"]
# }
def profile_from_dict(data: Mapping[str, Any]) -> ExternalAppProfile:
    if not isinstance(data, Mapping):
        raise ProfileError("invalid_value", "Profileはdictにしてください")
    version = data.get("schema_version")
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version not in SUPPORTED_SCHEMA_VERSIONS
    ):
        raise ProfileError("schema_version_unsupported", "対応していない版です")
    top = _expect_keys(
        data,
        frozenset(
            {
                "schema_version",
                "profile_id",
                "provenance",
                "app",
                "window",
                "selectors",
                "steps",
                "permission",
            }
        ),
        frozenset(
            {
                "schema_version",
                "profile_id",
                "provenance",
                "app",
                "window",
                "selectors",
                "steps",
                "permission",
            }
        ),
        "Profile",
    )
    app = _expect_keys(
        top["app"],
        frozenset({"app_id", "process_image_name", "allowed_versions"}),
        frozenset({"app_id", "process_image_name", "allowed_versions"}),
        "app",
    )
    window = _expect_keys(
        top["window"],
        frozenset({"process_image_name", "window_class", "title"}),
        frozenset({"process_image_name", "window_class", "title"}),
        "window",
    )
    permission = _expect_keys(
        top["permission"],
        frozenset({"data_classes", "login_handling"}),
        frozenset({"data_classes", "login_handling"}),
        "permission",
    )
    selectors = tuple(
        _selector_from_dict(item) for item in _as_tuple(top["selectors"], "selectors")
    )
    steps = tuple(_step_from_dict(item) for item in _as_tuple(top["steps"], "steps"))
    return ExternalAppProfile(
        schema_version=version,
        profile_id=top["profile_id"],
        provenance=top["provenance"],
        app=AppIdentity(
            app_id=app["app_id"],
            process_image_name=app["process_image_name"],
            allowed_versions=_as_tuple(app["allowed_versions"], "allowed_versions"),
        ),
        window=WindowIdentity(
            process_image_name=window["process_image_name"],
            window_class=window["window_class"],
            title=window["title"],
        ),
        selectors=selectors,
        steps=steps,
        permission=PermissionPolicy(
            data_classes=_as_tuple(permission["data_classes"], "data_classes"),
            login_handling=permission["login_handling"],
        ),
    )


# {
#   "責務": "dictからSelectorを作る",
#   "処理": ["キーを既知の範囲で検査する", "値をSelectorへ渡す"],
#   "引数": {"data": "Selectorのdict"},
#   "戻り値": ["Selector: 検証済みのSelector"]
# }
def _selector_from_dict(data: object) -> Selector:
    keys = frozenset({"selector_id", "app_version", "revision", "status"})
    item = _expect_keys(data, keys, keys, "selector")
    return Selector(
        item["selector_id"], item["app_version"], item["revision"], item["status"]
    )


# {
#   "責務": "dictからStepを作る。未知の種別はunknown_step_kindにする",
#   "処理": ["キーを既知の範囲で検査する", "kindを列挙値へ変換する（失敗は理由付きで拒否）", "Stepを作る"],
#   "引数": {"data": "Stepのdict"},
#   "戻り値": ["Step: 検証済みのStep"]
# }
def _step_from_dict(data: object) -> Step:
    allowed = frozenset({"step_id", "kind", "timeout_ms", "selector_id"})
    item = _expect_keys(
        data, allowed, frozenset({"step_id", "kind", "timeout_ms"}), "step"
    )
    try:
        kind = StepKind(item["kind"])
    except ValueError as error:
        raise ProfileError("unknown_step_kind", "列挙外のStep種別です") from error
    return Step(item["step_id"], kind, item["timeout_ms"], item.get("selector_id"))
