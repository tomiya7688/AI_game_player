"""Shattered Pixel Dungeonの画面・入力Adapterが返す、型つきの失敗。"""

from enum import Enum


# {
#   責務: [SpdAdapterFailureKind: Adapterの失敗の種類。呼び出し側が再試行・中断・未確認の扱いを分けるために使う]
#   フィールド: [invalid_layout: 座標表の誤り, unconfirmed_operation: 実機で確かめていない操作, tool_missing: 外部コマンドが無い,
#     capture_failed: 画面取得の失敗, input_failed: 入力の失敗, invalid_action: 未知の操作,
#     target_not_found: 画面に操作の対象が見つからず、固定表の退避も許可されていない（入力は送らない）]
# }
class SpdAdapterFailureKind(str, Enum):
    INVALID_LAYOUT = "invalid_layout"
    UNCONFIRMED_OPERATION = "unconfirmed_operation"
    TOOL_MISSING = "tool_missing"
    CAPTURE_FAILED = "capture_failed"
    INPUT_FAILED = "input_failed"
    INVALID_ACTION = "invalid_action"
    TARGET_NOT_FOUND = "target_not_found"


# {
#   責務: [SpdAdapterFailure: 種類と短い説明を持つ例外]
#   フィールド: [kind: 失敗の種類, detail: 説明（300文字まで）, retryable: 同じ操作をもう一度試す価値があるか（一時的な失敗だけTrue。道具が無い・画面の大きさ違いなどの恒久的な失敗はFalse）]
# }
class SpdAdapterFailure(Exception):
    # {
    #   責務: [__init__: 種類と説明を保持する]
    #   処理: [説明を300文字に切り、retryableは画面取得の失敗（CAPTURE_FAILED）の時だけ真にする。道具が無い等の恒久的な種類は、再試行可と指定されても偽にする]
    #   引数: [kind: 失敗の種類, detail: 説明, retryable: 再試行してよいか（既定False）] 戻り値: [なし]
    # }
    def __init__(self, kind: SpdAdapterFailureKind, detail: str, retryable: bool = False) -> None:
        super().__init__(f"{kind.value}: {detail[:300]}")
        self.kind = kind
        self.detail = detail[:300]
        self.retryable = retryable and kind is SpdAdapterFailureKind.CAPTURE_FAILED
