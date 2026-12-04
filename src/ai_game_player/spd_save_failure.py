"""SPDのセーブを読むときの型つきの失敗。推測で値を補わず、読めない理由を種類で返す。"""

from enum import Enum


# {
#   責務: [SpdSaveFailureKind: セーブを読めない理由の種類。呼び出し側が、再試行・ゲーム終了の判断・中断を分けるために使う]
#   フィールド: [not_found: ファイルが無い, invalidated: 死亡等で内容が無効化された（1バイト以下）, unreadable: 解凍・読み込みに失敗,
#     invalid_format: JSONの形が想定と違う, unsupported_version: 未対応のバージョン, too_large: 解凍後の大きさが上限超え,
#     stale: セーブが、いまの画面の状態を表していない（書き出しの後に操作した・基準が無い・ファイルが変わった）]
# }
class SpdSaveFailureKind(str, Enum):
    NOT_FOUND = "not_found"
    INVALIDATED = "invalidated"
    UNREADABLE = "unreadable"
    INVALID_FORMAT = "invalid_format"
    UNSUPPORTED_VERSION = "unsupported_version"
    TOO_LARGE = "too_large"
    STALE = "stale"


# {
#   責務: [SpdSaveFailure: 種類と短い説明を持つ例外]
#   フィールド: [kind: 失敗の種類, detail: 説明（300文字まで）]
# }
class SpdSaveFailure(Exception):
    # {
    #   責務: [__init__: 種類と説明を保持する]
    #   引数: [kind: 失敗の種類, detail: 説明] 戻り値: [なし]
    # }
    def __init__(self, kind: SpdSaveFailureKind, detail: str) -> None:
        super().__init__(f"{kind.value}: {detail[:300]}")
        self.kind = kind
        self.detail = detail[:300]
