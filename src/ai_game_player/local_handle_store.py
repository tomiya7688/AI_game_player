"""同一プロセス内で資源のbytesを預かる、上限と寿命つきのLocal Handle store（Issue #448）。

設計: doc/design/issue-448-resource-ref.md
ファイル保存と通信はしない。`close()`を持つので、#786の登録簿のAdapterで管理できる。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import itertools
import secrets
import threading
import time

from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.inference_resource import MIB, ResourceDescriptor
from ai_game_player.inference_task_v2 import ResourceRef, require_int

DEFAULT_MAX_COUNT = 256
DEFAULT_MAX_TOTAL_BYTES = 256 * MIB
HARD_MAX_COUNT = 4096
HARD_MAX_TOTAL_BYTES = 1024 * MIB
# 登録時に受け付ける残り時間の上限。
MAX_TTL_MS = 60 * 60 * 1000


# {
#   "責務": "登録した資源1件を指す。通し番号は再利用しないため、解放後の古いhandleは解決されない",
#   "フィールド": {"descriptor": "登録した記述", "store_token": "発行したstoreの識別子", "serial": "通し番号"}
# }
@dataclass(frozen=True)
class LocalHandle:
    descriptor: ResourceDescriptor
    store_token: str
    serial: int


# {
#   "責務": "storeが保持する1件",
#   "フィールド": {"handle": "発行したhandle", "data": "不変の内容", "deadline": "単調時計の期限（秒）"}
# }
@dataclass(frozen=True)
class _Entry:
    handle: LocalHandle
    data: bytes
    deadline: float


# {
#   "責務": "epochミリ秒の現在時刻を返す",
#   "処理": ["壁時計をミリ秒の整数にする"],
#   "引数": [],
#   "戻り値": {"int": "epochミリ秒"}
# }
def _wall_ms() -> int:
    return time.time_ns() // 1_000_000


# {
#   "責務": "資源のbytesを件数と総量の上限内で預かり、失効・解放後の参照を拒否する",
#   "フィールド": {
#     "_max_count": "件数の上限",
#     "_max_total_bytes": "総byte数の上限",
#     "_now_ms": "壁時計（epochミリ秒）",
#     "_monotonic": "単調時計（秒）",
#     "_entries": "resource_idごとの保持中の資源",
#     "_total_bytes": "保持中の総byte数",
#     "_serials": "通し番号の発行器",
#     "_token": "このstoreの識別子",
#     "_closed": "閉じたか",
#     "_lock": "状態の排他"
#   }
# }
class LocalHandleStore:
    # {
    #   "責務": "上限と時計を受け取り、空のstoreを作る",
    #   "処理": ["上限を検査する", "状態を初期化する"],
    #   "引数": {"max_count": "件数の上限", "max_total_bytes": "総byte数の上限", "now_ms": "壁時計", "monotonic": "単調時計"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        max_count: int = DEFAULT_MAX_COUNT,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        now_ms: Callable[[], int] = _wall_ms,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_count = require_int("max_count", max_count, 1, HARD_MAX_COUNT)
        self._max_total_bytes = require_int(
            "max_total_bytes", max_total_bytes, 1, HARD_MAX_TOTAL_BYTES
        )
        self._now_ms = now_ms
        self._monotonic = monotonic
        self._entries: dict[str, _Entry] = {}
        self._total_bytes = 0
        self._serials = itertools.count(1)
        self._token = secrets.token_hex(16)
        self._closed = False
        self._lock = threading.Lock()

    # {
    #   "責務": "記述と内容を照合して登録する",
    #   "処理": ["型とbyte数を確かめる", "内容を複写してSHA256を照合する", "閉鎖・期限・idの衝突・容量を確かめる", "handleを発行する"],
    #   "引数": {"descriptor": "検査済みの記述", "data": "内容（bytes・bytearray・memoryview）"},
    #   "戻り値": {"LocalHandle": "読み出しと解放に使うhandle"},
    #   "エラー": {"DecisionContractError": "不一致・失効・衝突・容量超過・閉鎖済み"}
    # }
    def put(
        self, descriptor: ResourceDescriptor, data: bytes | bytearray | memoryview
    ) -> LocalHandle:
        if not isinstance(descriptor, ResourceDescriptor):
            raise DecisionContractError(
                "invalid_value", "descriptor は ResourceDescriptor が必要です"
            )
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise DecisionContractError("invalid_value", "data はbytes型が必要です")
        # 大きすぎる入力は、複写の前に拒否する
        if memoryview(data).nbytes != descriptor.byte_size:
            raise DecisionContractError("invalid_value", "byte_size が一致しません")
        content = bytes(data)
        if hashlib.sha256(content).hexdigest() != descriptor.sha256:
            raise DecisionContractError("invalid_value", "sha256 が一致しません")
        with self._lock:
            if self._closed:
                raise DecisionContractError("invalid_value", "store は閉じています")
            self._purge_expired()
            ttl_ms = descriptor.expires_at - self._now_ms()
            if ttl_ms <= 0:
                raise DecisionContractError("invalid_value", "資源は失効しています")
            if ttl_ms > MAX_TTL_MS:
                raise DecisionContractError(
                    "limit_exceeded", "期限が長すぎます（1時間以内）"
                )
            if descriptor.resource_id in self._entries:
                raise DecisionContractError(
                    "invalid_value", "resource_id が衝突しています"
                )
            if (
                len(self._entries) >= self._max_count
                or self._total_bytes + len(content) > self._max_total_bytes
            ):
                raise DecisionContractError(
                    "limit_exceeded", "store の件数か総量の上限です"
                )
            handle = LocalHandle(descriptor, self._token, next(self._serials))
            self._entries[descriptor.resource_id] = _Entry(
                handle, content, self._monotonic() + ttl_ms / 1000
            )
            self._total_bytes += len(content)
            return handle

    # {
    #   "責務": "生きているhandleの内容を返す",
    #   "処理": ["失効分を取り除く", "保持中のhandleと完全に一致するか確かめる", "内容を返す"],
    #   "引数": {"handle": "putが返したhandle"},
    #   "戻り値": {"bytes": "不変の内容"},
    #   "エラー": {"DecisionContractError": "解放済み・失効・別のstore・改変されたhandle"}
    # }
    def get(self, handle: LocalHandle) -> bytes:
        with self._lock:
            self._purge_expired()
            entry = self._find(handle)
            if entry is None:
                raise DecisionContractError(
                    "invalid_value", "handle は解放済みか失効しているか不明です"
                )
            return entry.data

    # {
    #   "責務": "要求や結果に入っている最小の参照から内容を返す",
    #   "処理": ["型とsha256の有無を確かめる", "失効分を取り除く", "idで引き、media_typeとsha256が登録内容と一致するか確かめる"],
    #   "引数": {"ref": "sha256を持つResourceRef"},
    #   "戻り値": {"bytes": "不変の内容"},
    #   "エラー": {"DecisionContractError": "解放済み・失効・不明・内容の不一致・sha256なし"}
    # }
    def resolve(self, ref: ResourceRef) -> bytes:
        if not isinstance(ref, ResourceRef) or ref.sha256 is None:
            raise DecisionContractError(
                "invalid_value", "sha256 を持つ ResourceRef が必要です"
            )
        with self._lock:
            self._purge_expired()
            entry = self._entries.get(ref.resource_id)
            if entry is None or entry.handle.descriptor.to_ref() != ref:
                raise DecisionContractError(
                    "invalid_value", "参照先は解放済みか失効しているか一致しません"
                )
            return entry.data

    # {
    #   "責務": "1件を解放する",
    #   "処理": ["失効分を取り除く", "handleが一致する時だけ取り除く"],
    #   "引数": {"handle": "解放するhandle"},
    #   "戻り値": {"bool": "今回解放したらTrue"}
    # }
    def release(self, handle: LocalHandle) -> bool:
        with self._lock:
            self._purge_expired()
            if self._find(handle) is None:
                return False
            self._remove(handle.descriptor.resource_id)
            return True

    # {
    #   "責務": "同じ寿命の単位の資源をまとめて解放する",
    #   "処理": ["失効分を取り除く", "source_scopeが一致する資源を取り除く"],
    #   "引数": {"source_scope": "寿命の単位の識別子"},
    #   "戻り値": {"int": "解放した件数"}
    # }
    def release_scope(self, source_scope: str) -> int:
        with self._lock:
            self._purge_expired()
            targets = [
                resource_id
                for resource_id, entry in self._entries.items()
                if entry.handle.descriptor.source_scope == source_scope
            ]
            for resource_id in targets:
                self._remove(resource_id)
            return len(targets)

    # {
    #   "責務": "全資源を解放し、以後の登録を拒否する（何度呼んでもよい）",
    #   "処理": ["閉じた印を付ける", "保持内容を消す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._entries.clear()
            self._total_bytes = 0

    # {
    #   "責務": "保持中の件数と総byte数を返す",
    #   "処理": ["失効分を取り除いて数える"],
    #   "引数": [],
    #   "戻り値": {"tuple[int, int]": "件数と総byte数"}
    # }
    def usage(self) -> tuple[int, int]:
        with self._lock:
            self._purge_expired()
            return len(self._entries), self._total_bytes

    # {
    #   "責務": "handleが指す保持中の資源を探す（呼び出し側がlockを持つ）",
    #   "処理": ["型を確かめる", "idで引き、handleの全項目が一致するか確かめる"],
    #   "引数": {"handle": "探すhandle"},
    #   "戻り値": {"_Entry|None": "一致した資源"}
    # }
    def _find(self, handle: LocalHandle) -> _Entry | None:
        if not isinstance(handle, LocalHandle):
            return None
        entry = self._entries.get(handle.descriptor.resource_id)
        return entry if entry is not None and entry.handle == handle else None

    # {
    #   "責務": "1件を取り除いて総量を戻す（呼び出し側がlockを持つ）",
    #   "処理": ["辞書から外す", "総byte数を減らす"],
    #   "引数": {"resource_id": "取り除く資源"},
    #   "戻り値": []
    # }
    def _remove(self, resource_id: str) -> None:
        self._total_bytes -= len(self._entries.pop(resource_id).data)

    # {
    #   "責務": "壁時計か単調時計の期限に達した資源を取り除く（呼び出し側がlockを持つ）",
    #   "処理": ["両方の時計を読む", "期限に達した資源を取り除く"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _purge_expired(self) -> None:
        now_ms = self._now_ms()
        now = self._monotonic()
        expired = [
            resource_id
            for resource_id, entry in self._entries.items()
            if now_ms >= entry.handle.descriptor.expires_at or now >= entry.deadline
        ]
        for resource_id in expired:
            self._remove(resource_id)
