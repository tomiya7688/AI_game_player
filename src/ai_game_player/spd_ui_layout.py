"""SPDのUI座標とキー割り当ての表。ゲームのUIに依存する値を、コードの外（設定）へ出すための型。"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind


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
        if self.width <= 0 or self.height <= 0:
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_LAYOUT, "size must be positive")
        for name, (x, y) in self.clicks.items():
            if not (0 <= x < self.width and 0 <= y < self.height):
                raise SpdAdapterFailure(
                    SpdAdapterFailureKind.INVALID_LAYOUT, f"click {name} is outside the screen"
                )
        for name, key in self.keys.items():
            if not key.strip() or key.startswith("-"):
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
        try:
            clicks = {str(k): (int(v[0]), int(v[1])) for k, v in dict(value.get("clicks", {})).items()}
            keys = {str(k): str(v) for k, v in dict(value.get("keys", {})).items()}
            return cls(
                int(value["width"]),
                int(value["height"]),
                clicks,
                keys,
                frozenset(str(n) for n in value.get("confirmed", [])),
            )
        except (KeyError, TypeError, ValueError, IndexError) as error:
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_LAYOUT, f"bad layout: {error}") from error
