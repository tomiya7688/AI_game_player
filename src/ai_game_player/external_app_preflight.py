"""External App Profileのpreflight（実機に触れない事前判定）。

設計書: doc/design/issue-589-ai-app-profile.md
ウィンドウの列挙・操作・Windows APIは使わない。呼び出し側が集めた観測値と注入された判定関数だけで結果を返す。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from ai_game_player.data_class_policy import DataClassPolicy
from ai_game_player.external_app_profile import ExternalAppProfile

# 観測画面の値（不明・未観測は拒否する）
SCREEN_MAIN = "main"
SCREEN_LOGIN = "login"
SCREEN_PERMISSION = "permission"
SCREEN_UNKNOWN = "unknown"


# {
#   "責務": "preflightの判定結果の状態。passだけが実行してよい前提を満たす",
#   "フィールド": {"値": "pass / fail / needs_user"}
# }
class PreflightStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    NEEDS_USER = "needs_user"


# {
#   "責務": "呼び出し側が集めた、対象アプリの観測値（不明はNone）",
#   "フィールド": {
#     "app_version": "観測したアプリ版",
#     "process_image_name": "観測した所有プロセスの実行ファイル名",
#     "window_class": "観測したウィンドウのclass名",
#     "window_title": "観測したウィンドウのタイトル",
#     "screen": "観測した画面（main / login / permission / unknown）",
#     "valid_selector_ids": "現在有効と確認できたSelectorの識別子集合",
#     "game_window_active": "Game Input側のウィンドウが前面にあるか",
#     "structured_transport_available": "構造化transportが使えるか"
#   }
# }
@dataclass(frozen=True)
class PreflightObservation:
    app_version: str | None = None
    process_image_name: str | None = None
    window_class: str | None = None
    window_title: str | None = None
    screen: str | None = None
    valid_selector_ids: frozenset[str] | None = None
    game_window_active: bool | None = None
    structured_transport_available: bool | None = None


# {
#   "責務": "preflightの結果（状態と理由コードの列）を不変で保持する",
#   "フィールド": {
#     "status": "pass / fail / needs_user",
#     "reasons": "固定の理由コードを発生順・重複なしで並べたtuple"
#   }
# }
@dataclass(frozen=True)
class PreflightResult:
    status: PreflightStatus
    reasons: tuple[str, ...]


# {
#   "責務": "判定に使う観測値のうち、欠けている項目名を集める",
#   "処理": ["判定に必須の項目がNoneかを調べる", "画面がmain・login・permission以外なら不明として扱う"],
#   "引数": {"observation": "呼び出し側の観測値"},
#   "戻り値": ["bool: 必須の観測値が1つでも欠けていればTrue"]
# }
def _observation_missing(observation: PreflightObservation) -> bool:
    required = (
        observation.app_version,
        observation.process_image_name,
        observation.window_class,
        observation.window_title,
        observation.valid_selector_ids,
        observation.game_window_active,
        observation.structured_transport_available,
    )
    if any(value is None for value in required):
        return True
    return observation.screen not in (SCREEN_MAIN, SCREEN_LOGIN, SCREEN_PERMISSION)


# {
#   "責務": "同じ理由コードを重複させずに追加する",
#   "処理": ["既に含まれていなければ末尾へ追加する"],
#   "引数": {"reasons": "理由コードの列（破壊的に更新する）", "reason": "追加する理由コード"},
#   "戻り値": ["[]"]
# }
def _add(reasons: list[str], reason: str) -> None:
    if reason not in reasons:
        reasons.append(reason)


# {
#   "責務": "Profileと観測値から、実行してよい前提が揃っているかを判定する（実機には触れない）",
#   "処理": ["観測値の欠落を先に判定し、欠落があれば観測不足として失敗にする", "版・プロセス・ウィンドウ識別を照合する", "Selectorの有効性と版を照合する", "Game Input競合と構造化transportの有無を確かめる", "区分の方針と同意を注入関数で確かめる（例外は拒否）", "ログイン・権限画面はneeds_userにする", "失敗理由があればfail、なければneeds_user、どちらも無ければpass"],
#   "引数": {"profile": "検証済みのProfile", "observation": "呼び出し側が集めた観測値", "consent_lookup": "区分IDから同意の有無を返す関数", "policy_lookup": "区分IDから方針を返す関数（未知はNone）"},
#   "戻り値": ["PreflightResult: 状態と理由コード。例外は投げない"]
# }
def run_preflight(
    profile: ExternalAppProfile,
    observation: PreflightObservation,
    consent_lookup: Callable[[str], bool],
    policy_lookup: Callable[[str], DataClassPolicy | None],
) -> PreflightResult:
    fails: list[str] = []
    needs: list[str] = []
    if _observation_missing(observation):
        _add(fails, "observation_missing")
    else:
        _check_identity(profile, observation, fails)
        _check_selectors(profile, observation, fails)
        if observation.game_window_active:
            _add(fails, "game_window_conflict")
        if observation.structured_transport_available:
            _add(fails, "structured_transport_available")
        _check_data_classes(profile, consent_lookup, policy_lookup, fails)
        if observation.screen == SCREEN_LOGIN:
            _add(needs, "login_required")
        elif observation.screen == SCREEN_PERMISSION:
            _add(needs, "permission_required")
    if fails:
        return PreflightResult(PreflightStatus.FAIL, tuple(fails + needs))
    if needs:
        return PreflightResult(PreflightStatus.NEEDS_USER, tuple(needs))
    return PreflightResult(PreflightStatus.PASS, ())


# {
#   "責務": "観測したアプリ版・プロセス・ウィンドウ識別がProfileと一致するかを確かめる",
#   "処理": ["版がallowed_versionsにあるか確かめる", "プロセス名を照合する", "class名とtitleを照合する"],
#   "引数": {"profile": "検証済みProfile", "observation": "観測値（欠落なしが前提）", "fails": "失敗理由の列（追記する）"},
#   "戻り値": ["[]"]
# }
def _check_identity(
    profile: ExternalAppProfile, observation: PreflightObservation, fails: list[str]
) -> None:
    if observation.app_version not in profile.app.allowed_versions:
        _add(fails, "app_version_mismatch")
    if observation.process_image_name != profile.app.process_image_name:
        _add(fails, "process_mismatch")
    if (
        observation.window_class != profile.window.window_class
        or observation.window_title != profile.window.title
    ):
        _add(fails, "window_identity_mismatch")


# {
#   "責務": "Stepが使うSelectorが、現在の版で有効と確認できるかを確かめる",
#   "処理": ["Stepごとに参照するSelectorを調べる", "有効集合に無い・revoked・検証版が観測版と違うものはselector_staleにする"],
#   "引数": {"profile": "検証済みProfile", "observation": "観測値（欠落なしが前提）", "fails": "失敗理由の列（追記する）"},
#   "戻り値": ["[]"]
# }
def _check_selectors(
    profile: ExternalAppProfile, observation: PreflightObservation, fails: list[str]
) -> None:
    by_id = {selector.selector_id: selector for selector in profile.selectors}
    valid_ids = observation.valid_selector_ids or frozenset()
    for step in profile.steps:
        if step.selector_id is None:
            continue
        selector = by_id[step.selector_id]
        if (
            step.selector_id not in valid_ids
            or selector.status != "valid"
            or selector.app_version != observation.app_version
        ):
            _add(fails, "selector_stale")


# {
#   "責務": "Profileが送る可能性のある区分について、方針と同意を確かめる（注入関数の例外は拒否）",
#   "処理": ["方針を取得する（例外・未知はdata_class_not_declared）", "forbiddenはdata_class_forbiddenにする", "同意がTrueでなければconsent_missingにする（例外も同じ）"],
#   "引数": {"profile": "検証済みProfile", "consent_lookup": "同意の判定関数", "policy_lookup": "方針の取得関数", "fails": "失敗理由の列（追記する）"},
#   "戻り値": ["[]"]
# }
def _check_data_classes(
    profile: ExternalAppProfile,
    consent_lookup: Callable[[str], bool],
    policy_lookup: Callable[[str], DataClassPolicy | None],
    fails: list[str],
) -> None:
    for data_class in profile.permission.data_classes:
        try:
            policy = policy_lookup(data_class)
        except Exception:
            policy = None
        if policy is None:
            _add(fails, "data_class_not_declared")
            continue
        if policy.sensitivity == "forbidden":
            _add(fails, "data_class_forbidden")
            continue
        try:
            consented = consent_lookup(data_class) is True
        except Exception:
            consented = False
        if not consented:
            _add(fails, "consent_missing")
