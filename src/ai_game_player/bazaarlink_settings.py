"""BazaarLink設定の読込口（既定は無効）。

設計書: doc/design/issue-1027-bazaarlink-judge-integration.md
設定ファイル config/bazaarlink.json は利用者のローカル設定でGitへは入れません。
雛形は config/bazaarlink.example.json です。秘密（APIキー）は環境変数だけで、設定には書けません。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import json
from pathlib import Path

from ai_game_player.bazaarlink_provider import (
    DEFAULT_DAILY_UNITS,
    DEFAULT_RPM,
    DEFAULT_TIMEOUT_S,
    FREE_MODEL_ALLOWLIST,
    BazaarLinkConfig,
    _base_url_is_safe,
)
from ai_game_player.external_agent_runner import is_secret_name

# 設定ファイルの既定の置き場所（リポジトリ直下のconfig）
DEFAULT_SETTINGS_PATH = (
    Path(__file__).resolve().parents[2] / "config" / "bazaarlink.json"
)
# 設定ファイルの最大バイト数（巨大ファイルを読まない）
MAX_SETTINGS_BYTES = 65_536
# コード側の上限。設定ではこれを超えられない
MAX_RPM = DEFAULT_RPM
MAX_DAILY_UNITS = DEFAULT_DAILY_UNITS
MAX_TIMEOUT_S = 60.0
KNOWN_KEYS = frozenset(
    {
        "enabled",
        "billing_free_confirmed",
        "base_url",
        "model",
        "model_allowlist",
        "rpm",
        "daily_units",
        "timeout_s",
    }
)


# {
#   "責務": "読み込んだBazaarLink設定。既定は無効で、課金ゼロの確認（利用者の記録）も既定は未確認",
#   "フィールド": {
#     "config": "接続口の設定（enabledは設定ファイルの値そのまま）",
#     "billing_free_confirmed": "利用者が課金ゼロを確認したと記録したか。既定False。保証ではなく確認の記録"
#   }
# }
@dataclass(frozen=True)
class BazaarLinkSettings:
    config: BazaarLinkConfig = BazaarLinkConfig()
    billing_free_confirmed: bool = False

    # {
    #   "責務": "BazaarLink段を呼んでよいかを返す（有効かつ課金ゼロ確認済みの時だけTrue）",
    #   "処理": ["enabledとbilling_free_confirmedがどちらもbool Trueか調べる"],
    #   "引数": [],
    #   "戻り値": {"active": "呼んでよいならTrue"}
    # }
    def is_active(self) -> bool:
        return self.config.enabled is True and self.billing_free_confirmed is True

    # {
    #   "責務": "接続口へ渡す設定を返す。課金ゼロが未確認なら、enabledをFalseにして渡す（二重の無効化）",
    #   "処理": ["is_activeでなければenabled=Falseへ置き換える"],
    #   "引数": [],
    #   "戻り値": {"config": "BazaarLinkConfig"}
    # }
    def provider_config(self) -> BazaarLinkConfig:
        if self.is_active():
            return self.config
        return replace(self.config, enabled=False)


# {
#   "責務": "整数の値が下限以上・上限以下のintか調べる（boolは拒否）",
#   "処理": ["型と範囲を調べる"],
#   "引数": {"value": "調べる値", "low": "下限", "high": "上限", "label": "エラー文の項目名"},
#   "戻り値": {"value": "検査済みのint"}
# }
def _require_int(value: object, low: int, high: int, label: str) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label}は{low}〜{high}の整数にしてください")
    return value


# {
#   "責務": "設定の辞書を検査してBazaarLinkSettingsにする。契約外はValueError",
#   "処理": ["未知キー・秘密名キーを拒否", "enabledとbilling_free_confirmedはbool Trueだけを有効とする", "許可リストをコード定数の部分集合に限る", "modelを許可リスト内に限る", "上限値・URLを検査する"],
#   "引数": {"data": "設定の辞書"},
#   "戻り値": {"settings": "BazaarLinkSettings"}
# }
def parse_bazaarlink_settings(data: object) -> BazaarLinkSettings:
    if not isinstance(data, Mapping):
        raise ValueError("設定は辞書にしてください")
    for key in data:
        if not isinstance(key, str) or is_secret_name(key):
            raise ValueError("設定に秘密に当たる名前のキーは入れられません")
    if set(data) - KNOWN_KEYS:
        raise ValueError("設定に未知のキーがあります（APIキーは設定に書けません）")
    # 文字列"true"や数値は有効にしない（bool Trueだけが有効）
    enabled = data.get("enabled") is True
    billing = data.get("billing_free_confirmed") is True
    allowlist_raw = data.get("model_allowlist", FREE_MODEL_ALLOWLIST)
    if (
        not isinstance(allowlist_raw, (list, tuple))
        or not allowlist_raw
        or not all(isinstance(m, str) for m in allowlist_raw)
        or not set(allowlist_raw) <= set(FREE_MODEL_ALLOWLIST)
    ):
        raise ValueError("model_allowlistは無料モデルの部分集合にしてください")
    allowlist = tuple(dict.fromkeys(allowlist_raw))
    model = data.get("model", allowlist[0])
    if not isinstance(model, str) or model not in allowlist:
        raise ValueError("modelは許可リスト内のモデルにしてください")
    base_url = data.get("base_url", BazaarLinkConfig().base_url)
    if not isinstance(base_url, str) or not _base_url_is_safe(base_url):
        raise ValueError("base_urlはhttps（またはループバックのhttp）にしてください")
    rpm = _require_int(data.get("rpm", DEFAULT_RPM), 1, MAX_RPM, "rpm")
    daily = _require_int(
        data.get("daily_units", DEFAULT_DAILY_UNITS), 1, MAX_DAILY_UNITS, "daily_units"
    )
    timeout = data.get("timeout_s", DEFAULT_TIMEOUT_S)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not 0 < timeout <= MAX_TIMEOUT_S
    ):
        raise ValueError("timeout_sは0より大きく60以下にしてください")
    config = BazaarLinkConfig(
        enabled=enabled,
        base_url=base_url,
        model=model,
        model_allowlist=allowlist,
        rpm=rpm,
        daily_units=daily,
        timeout_s=float(timeout),
    )
    return BazaarLinkSettings(config, billing)


# {
#   "責務": "設定ファイルを読む。ファイル無し・巨大・破損・契約外はすべて「無効」の既定設定にする（例外を出さない）",
#   "処理": ["サイズを確認して読む", "JSONとして解析する", "parse_bazaarlink_settingsで検査する", "失敗したら既定（無効）を返す"],
#   "引数": {"path": "設定ファイルのパス。省略でconfig/bazaarlink.json"},
#   "戻り値": {"settings": "BazaarLinkSettings（失敗時は既定の無効設定）"}
# }
def load_bazaarlink_settings(path: Path | None = None) -> BazaarLinkSettings:
    target = path if path is not None else DEFAULT_SETTINGS_PATH
    try:
        if target.stat().st_size > MAX_SETTINGS_BYTES:
            return BazaarLinkSettings()
        data = json.loads(target.read_text(encoding="utf-8"))
        return parse_bazaarlink_settings(data)
    except (OSError, ValueError):
        # 設定の不備は無効として扱い、通信しない（起動は止めない）
        return BazaarLinkSettings()
