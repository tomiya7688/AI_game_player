"""画面取得と入力を担当する部品の約束（差し替え口）。実装はOSごとに用意する。"""

from typing import Protocol


# {
#   責務: [SpdScreenDriver: 画面取得と入力の約束。SpdScreenInputAdapterはこの約束だけに依存し、OS固有の実装（現在はLinuxのX11Driverのみ）を差し替えられる]
#   フィールド: [なし。状態を持たない約束（Protocol）で、状態は実装側が持つ]
#   処理: [capture_png: 画面全体のPNG, click: 座標を左クリック, press_key: キーを1回押す]
#   エラー: [実装は失敗をSpdAdapterFailureで返す。一時的な失敗はretryable=Trueにする]
#   補足: [Windows用の実装は未提供（方針は doc/design/issue-941-spd-recovery.md）]
# }
class SpdScreenDriver(Protocol):
    # {
    #   責務: [capture_png: 画面全体をPNGのbytesで返す]
    #   処理: [画面を1枚取得し、PNGの形式で返す] 引数: [なし] 戻り値: [PNGのbytes] エラー: [SpdAdapterFailure]
    # }
    def capture_png(self) -> bytes: ...

    # {
    #   責務: [click: 座標を左クリックする]
    #   処理: [指定座標へ移動して左ボタンを1回押す] 引数: [x, y: 画面座標] 戻り値: [なし] エラー: [SpdAdapterFailure(INPUT_FAILED)]
    # }
    def click(self, x: int, y: int) -> None: ...

    # {
    #   責務: [press_key: キーを1回押す]
    #   処理: [指定キーを1回だけ押して離す] 引数: [key: キー名] 戻り値: [なし] エラー: [SpdAdapterFailure(INPUT_FAILED)]
    # }
    def press_key(self, key: str) -> None: ...
