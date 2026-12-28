"""プロセス内で動くfake Resource Worker（Issue #572の試験用）。通信はしない。"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
import hashlib


# {
#   "責務": "hash照合・件数と総量の上限・TTL・古い順の追い出し・部分uploadの失効を持つWorkerを模す",
#   "フィールド": {
#     "destination": "宛先名",
#     "calls": "呼ばれた操作名の列",
#     "cache": "hashごとの（内容, 媒体, 期限）",
#     "partial": "upload_idごとの部分upload",
#     "faults": "操作名ごとに呼出し前に実行する関数",
#     "corrupt": "Trueなら受け取った内容を壊す",
#     "clock": "時計（秒）"
#   }
# }
class FakeResourceWorker:
    # {
    #   "責務": "空のWorkerを作る",
    #   "処理": ["上限と時計を持つ"],
    #   "引数": {"clock": "時計（秒）", "max_count": "件数の上限", "max_bytes": "総量の上限", "destination": "宛先名"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        clock: Callable[[], float],
        max_count: int = 8,
        max_bytes: int = 1024,
        destination: str = "worker.example",
    ) -> None:
        self.destination = destination
        self.clock = clock
        self.max_count = max_count
        self.max_bytes = max_bytes
        self.calls: list[str] = []
        self.cache: OrderedDict[str, tuple[bytes, str, float]] = OrderedDict()
        self.partial: dict[str, dict] = {}
        self.faults: dict[str, Callable[[], None]] = {}
        self.corrupt = False

    # {
    #   "責務": "呼出しを記録し、故障を注入し、期限切れを捨てる",
    #   "処理": ["記録する", "故障があれば実行する", "期限切れのcacheと部分uploadを消す"],
    #   "引数": {"name": "操作名"},
    #   "戻り値": []
    # }
    def _enter(self, name: str) -> None:
        self.calls.append(name)
        now = self.clock()
        for key in [k for k, v in self.cache.items() if now >= v[2]]:
            del self.cache[key]
        for key in [k for k, v in self.partial.items() if now >= v["deadline"]]:
            del self.partial[key]
        if name in self.faults:
            self.faults[name]()

    # {
    #   "責務": "同じ内容の有無を返す",
    #   "処理": ["大きさと媒体を照合し、使った順を更新する"],
    #   "引数": {"sha256": "hash", "byte_size": "大きさ", "media_type": "媒体", "timeout_ms": "制限時間"},
    #   "戻り値": {"bool": "あればTrue"}
    # }
    def probe(
        self, sha256: str, byte_size: int, media_type: str, timeout_ms: int
    ) -> bool:
        self._enter("probe")
        entry = self.cache.get(sha256)
        if entry is None or (len(entry[0]), entry[1]) != (byte_size, media_type):
            return False
        self.cache.move_to_end(sha256)
        return True

    # {
    #   "責務": "部分uploadを始める",
    #   "処理": ["大きさの上限を確かめて領域を作る"],
    #   "引数": {"upload_id": "識別子", "sha256": "hash", "byte_size": "大きさ", "media_type": "媒体", "ttl_ms": "保持時間", "timeout_ms": "制限時間"},
    #   "戻り値": []
    # }
    def begin(
        self,
        upload_id: str,
        sha256: str,
        byte_size: int,
        media_type: str,
        ttl_ms: int,
        timeout_ms: int,
    ) -> None:
        self._enter("begin")
        if byte_size > self.max_bytes:
            raise ValueError("oversize")
        self.partial[upload_id] = {
            "sha256": sha256,
            "size": byte_size,
            "media_type": media_type,
            "deadline": self.clock() + ttl_ms / 1000,
            "data": bytearray(),
        }

    # {
    #   "責務": "一部を追記する",
    #   "処理": ["位置と大きさを確かめて複写する"],
    #   "引数": {"upload_id": "識別子", "offset": "位置", "chunk": "内容の一部", "timeout_ms": "制限時間"},
    #   "戻り値": []
    # }
    def put_chunk(
        self, upload_id: str, offset: int, chunk: memoryview, timeout_ms: int
    ) -> None:
        self._enter("put_chunk")
        item = self.partial[upload_id]
        if offset != len(item["data"]) or offset + len(chunk) > item["size"]:
            raise ValueError("bad offset")
        item["data"] += chunk

    # {
    #   "責務": "hashを計算し、一致すれば保持して古い順に追い出す",
    #   "処理": ["部分uploadを取り出す", "照合する", "上限内になるまで追い出す"],
    #   "引数": {"upload_id": "識別子", "timeout_ms": "制限時間"},
    #   "戻り値": {"str": "計算したhash"}
    # }
    def commit(self, upload_id: str, timeout_ms: int) -> str:
        self._enter("commit")
        item = self.partial.pop(upload_id)
        content = bytes(item["data"])
        if self.corrupt:
            content = content[:-1] + bytes([content[-1] ^ 1])
        digest = hashlib.sha256(content).hexdigest()
        if digest == item["sha256"] and len(content) == item["size"]:
            self.cache[digest] = (content, item["media_type"], item["deadline"])
            while (
                len(self.cache) > self.max_count
                or sum(len(v[0]) for v in self.cache.values()) > self.max_bytes
            ):
                self.cache.popitem(last=False)
        return digest

    # {
    #   "責務": "部分uploadを消す",
    #   "処理": ["あれば取り除く"],
    #   "引数": {"upload_id": "識別子", "timeout_ms": "制限時間"},
    #   "戻り値": []
    # }
    def abort(self, upload_id: str, timeout_ms: int) -> None:
        self._enter("abort")
        self.partial.pop(upload_id, None)

    # {
    #   "責務": "cacheから消す",
    #   "処理": ["あれば取り除く"],
    #   "引数": {"sha256": "hash", "timeout_ms": "制限時間"},
    #   "戻り値": []
    # }
    def release(self, sha256: str, timeout_ms: int) -> None:
        self._enter("release")
        self.cache.pop(sha256, None)
