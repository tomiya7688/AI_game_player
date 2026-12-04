"""画面取得と入力を担当する部品の約束（差し替え口）。実装はOSごとに用意する。"""

from typing import Protocol


# {
#   責務: [SpdScreenDriver: 画面取得と入力の約束。SpdScreenInputAdapterはこの約束だけに依存し、OS固有の実装（現在はLinuxのX11Driverのみ）を差し替えられる]
#   処理: [capture_png: 画面全体のPNG, click: 座標を左クリック, press_key: キーを1回押す]
#   エラー: [実装は失敗をSpdAdapterFailureで返す。一時的な失敗はretryable=Trueにする]
#   補足: [Windows用の実装は未提供（方針は doc/design/issue-941-spd-recovery.md）]
# }
class SpdScreenDriver(Protocol):
    def capture_png(self) -> bytes: ...

    def click(self, x: int, y: int) -> None: ...

    def press_key(self, key: str) -> None: ...
