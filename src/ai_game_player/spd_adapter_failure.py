"""Shattered Pixel Dungeonの画面・入力Adapterが返す、型つきの失敗。"""

from enum import Enum


# {
#   責務: [SpdAdapterFailureKind: Adapterの失敗の種類。呼び出し側が再試行・中断・未確認の扱いを分けるために使う]
#   フィールド: [invalid_layout: 座標表の誤り, unconfirmed_operation: 実機で確かめていない操作, tool_missing: 外部コマンドが無い,
#     capture_failed: 画面取得の失敗, input_failed: 入力の失敗, invalid_action: 未知の操作]
# }
class SpdAdapterFailureKind(str, Enum):
    INVALID_LAYOUT = "invalid_layout"
    UNCONFIRMED_OPERATION = "unconfirmed_operation"
    TOOL_MISSING = "tool_missing"
    CAPTURE_FAILED = "capture_failed"
    INPUT_FAILED = "input_failed"
    INVALID_ACTION = "invalid_action"


# {
#   責務: [SpdAdapterFailure: 種類と短い説明を持つ例外]
#   フィールド: [kind: 失敗の種類, detail: 説明（300文字まで）]
# }
class SpdAdapterFailure(Exception):
    # {
    #   責務: [__init__: 種類と説明を保持する]
    #   引数: [kind: 失敗の種類, detail: 説明] 戻り値: [なし]
    # }
    def __init__(self, kind: SpdAdapterFailureKind, detail: str) -> None:
        super().__init__(f"{kind.value}: {detail[:300]}")
        self.kind = kind
        self.detail = detail[:300]
