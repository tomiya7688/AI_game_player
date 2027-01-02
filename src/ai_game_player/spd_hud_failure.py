"""SPDのHUD認識で、画像を読めない理由の型つきの失敗。推測で値を補わない。種類（Enum）と例外を同じファイルに置くのは、spd_save_failure.pyと同じ構成のため。"""

from enum import Enum


# {
#   責務: [SpdHudFailureKind: 画面を認識できない理由の種類]
#   フィールド: [image_unreadable: PNGを読めない, size_mismatch: 画面の大きさが想定（1280×720）と違う, pillow_missing: PNGの復号にPillowが要るが無い,
#     invalid_template_file: 字形の保存ファイルを読めない・壊れている・版が違う・大きすぎる・保存できない]
# }
class SpdHudFailureKind(str, Enum):
    IMAGE_UNREADABLE = "image_unreadable"
    SIZE_MISMATCH = "size_mismatch"
    PILLOW_MISSING = "pillow_missing"
    INVALID_TEMPLATE_FILE = "invalid_template_file"


# {
#   責務: [SpdHudFailure: 種類と短い説明を持つ例外。読み取れない「項目」は失敗にせず値から外す（画面全体が使えない時だけ失敗にする）]
#   フィールド: [kind: 失敗の種類, detail: 説明（300文字まで）]
# }
class SpdHudFailure(Exception):
    # {
    #   責務: [__init__: 種類と説明を保持する] 処理: [説明を300文字までに切り、メッセージへ種類と説明を入れる]
    #   引数: [kind: 失敗の種類, detail: 説明] 戻り値: [なし]
    # }
    def __init__(self, kind: SpdHudFailureKind, detail: str) -> None:
        super().__init__(f"{kind.value}: {detail[:300]}")
        self.kind = kind
        self.detail = detail[:300]
