"""Shattered Pixel Dungeonホストの失敗を、型つきで呼び出し側へ返す。"""

from enum import Enum

MAX_DETAIL_CHARS = 300


# {
#   責務: [SpdHostFailureKind: ホストの失敗の種類を固定の語彙で表し、呼び出し側が失敗を成功と区別できるようにする]
#   フィールド: [なし。列挙値だけを持ち、状態を保持しない]
# }
class SpdHostFailureKind(str, Enum):
    INVALID_CONFIG = "invalid_config"
    UNSUPPORTED_PLATFORM = "unsupported_platform"
    START_FAILED = "start_failed"
    DISPLAY_NOT_READY = "display_not_ready"
    GAME_NOT_READY = "game_not_ready"
    UNEXPECTED_EXIT = "unexpected_exit"
    STOP_FAILED = "stop_failed"
    DISPLAY_IN_USE = "display_in_use"
    WORK_DIR_BUSY = "work_dir_busy"


# {
#   責務: [SpdHostFailure: 失敗の種類と、有界の説明だけを運ぶ例外。評価側は値を補わず「未評価」として扱う]
#   フィールド: [kind: SpdHostFailureKind。分岐に使う, detail: 人が読む説明。MAX_DETAIL_CHARS文字までに切る]
# }
class SpdHostFailure(Exception):
    # {
    #   責務: [__init__: 失敗の種類と説明を保持する]
    #   引数: [kind: 失敗の種類, detail: 説明。長い場合は先頭だけを残す] 戻り値: [なし]
    # }
    def __init__(self, kind: SpdHostFailureKind, detail: str) -> None:
        self.kind = kind
        self.detail = str(detail)[:MAX_DETAIL_CHARS]
        super().__init__(f"{kind.value}: {self.detail}")
