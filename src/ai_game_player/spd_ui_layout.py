"""SPDのUI座標とキー割り当ての表。ゲームのUIに依存する値を、コードの外（設定）へ出すための型。"""

from collections.abc import Mapping
from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import Any

from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind

KEY_NAME_PATTERN = re.compile(r"[A-Za-z0-9_+]+")


# {
#   責務: [SpdUiLayout: 名前つきのクリック座標とキー割り当て、および実機で確かめ済みの操作名の集合を持つ。
#     確かめていない操作は「未確認」として、実行を拒否するために使う]
#   フィールド: [width/height: 前提とする画面の大きさ, clicks: 操作名→(x, y), keys: 操作名→xdotoolのキー名,
#     confirmed: 実機で効果を確かめた操作名]
# }
@dataclass(frozen=True)
class SpdUiLayout:
    width: int
    height: int
    clicks: Mapping[str, tuple[int, int]]
    keys: Mapping[str, str]
    confirmed: frozenset[str]

    # {
    #   責務: [__post_init__: 大きさ・座標が画面内か・名前の重複・確認済みの名前が実在するかを検査する]
    #   戻り値: [なし] エラー: [SpdAdapterFailure(INVALID_LAYOUT)]
    # }
    def __post_init__(self) -> None:
        # 呼び出し側の辞書の後からの変更で、検証済みの内容が変わらないよう、コピーして読み取り専用にする。
        object.__setattr__(self, "clicks", MappingProxyType(dict(self.clicks)))
        object.__setattr__(self, "keys", MappingProxyType(dict(self.keys)))
        if self.width <= 0 or self.height <= 0:
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_LAYOUT, "size must be positive")
        for name, (x, y) in self.clicks.items():
            if not (0 <= x < self.width and 0 <= y < self.height):
                raise SpdAdapterFailure(
                    SpdAdapterFailureKind.INVALID_LAYOUT, f"click {name} is outside the screen"
                )
        for name, key in self.keys.items():
            if KEY_NAME_PATTERN.fullmatch(key) is None:
                raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_LAYOUT, f"key {name} is invalid")
        if set(self.clicks) & set(self.keys):
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_LAYOUT, "an operation name is both click and key")
        unknown = self.confirmed - set(self.clicks) - set(self.keys)
        if unknown:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.INVALID_LAYOUT, "confirmed names not defined: " + ", ".join(sorted(unknown))
            )

    # {
    #   責務: [from_dict: 設定（JSON由来の辞書）から表を作る]
    #   引数: [value: width, height, clicks({名前: [x, y]}), keys({名前: キー名}), confirmed([名前])] 戻り値: [SpdUiLayout]
    #   エラー: [SpdAdapterFailure(INVALID_LAYOUT): 形式の誤り]
    # }
    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SpdUiLayout":
        if not isinstance(value, Mapping):
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_LAYOUT, "layout must be an object")
        try:
            clicks = {str(k): _point(v) for k, v in dict(value.get("clicks", {})).items()}
            keys = {str(k): str(v) for k, v in dict(value.get("keys", {})).items()}
            confirmed = value.get("confirmed", [])
            if not isinstance(confirmed, (list, tuple)) or not all(isinstance(n, str) for n in confirmed):
                raise ValueError("confirmed must be a list of names")
            return cls(
                _integer(value["width"]),
                _integer(value["height"]),
                clicks,
                keys,
                frozenset(confirmed),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_LAYOUT, f"bad layout: {error}") from error


# {
#   責務: [_integer: 真の整数だけを受ける。小数・文字列・真偽値は黙って変換せず拒否する]
#   引数: [value: 設定の値] 戻り値: [int] エラー: [ValueError]
# }
def _integer(value: Any) -> int:
    if type(value) is not int:
        raise ValueError(f"expected an integer, got {value!r}")
    return value


# {
#   責務: [_point: 長さ2の整数の並びだけを座標として受ける]
#   引数: [value: 設定の値] 戻り値: [(x, y)] エラー: [ValueError]
# }
def _point(value: Any) -> tuple[int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"expected [x, y], got {value!r}")
    return _integer(value[0]), _integer(value[1])
