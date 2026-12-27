"""同じFrameを再captureせずに共有する、不変のFrame参照Adapter（Issue #571）。

設計: doc/design/issue-571-shared-frame-ref.md
本体は`LocalHandleStore`（#448）が持つ。ファイル保存と通信はしない。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import itertools
import secrets
import threading
import time
from typing import NoReturn, Protocol

from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.frame_stream import FramePacket
from ai_game_player.inference_resource import (
    MIB,
    RAW_MEDIA_TYPE,
    ResourceDescriptor,
    ResourceKind,
)
from ai_game_player.inference_task_v2 import PrivacyClass, ResourceRef, require_int
from ai_game_player.local_handle_store import LocalHandle, LocalHandleStore

DEFAULT_MAX_FRAMES = 8
HARD_MAX_FRAMES = 64
DEFAULT_MAX_TOTAL_BYTES = 128 * MIB
DEFAULT_MAX_LEASES = 64
HARD_MAX_LEASES = 1024
DEFAULT_TTL_MS = 5_000
MAX_FRAME_TTL_MS = 60_000


# {
#   "責務": "Frame本体の受け渡し方式を表す。今はSAME_PROCESSだけを実装し、他は拒否する",
#   "フィールド": {"値": "同一プロセス・shared memory・一時ファイル"}
# }
class FrameRefBackend(str, Enum):
    SAME_PROCESS = "same_process"
    SHARED_MEMORY = "shared_memory"
    TEMP_FILE = "temp_file"


# {
#   "責務": "生きているframeの範囲を答える供給元（SharedFrameProducer）の契約",
#   "フィールド": []
# }
class LiveFrameSource(Protocol):
    # {
    #   "責務": "有効なframeの範囲を返す",
    #   "処理": ["停止後はNoneを返す"],
    #   "引数": [],
    #   "戻り値": {"tuple|None": "(世代, 最初の有効frame_id, 最後のframe_id)"}
    # }
    def live_frame_window(self) -> tuple[int, int, int] | None: ...


# {
#   "責務": "利用者1人分のFrameの借用。返すまで本体を保持する",
#   "フィールド": {"descriptor": "Frameの記述", "lease_id": "再利用しない通し番号", "adapter_token": "発行したAdapterの識別子"}
# }
@dataclass(frozen=True)
class FrameLease:
    descriptor: ResourceDescriptor
    lease_id: int
    adapter_token: str

    # {
    #   "責務": "要求に入れる参照を返す",
    #   "処理": ["記述から参照を作る"],
    #   "引数": [],
    #   "戻り値": {"ResourceRef": "Frameの参照"}
    # }
    @property
    def ref(self) -> ResourceRef:
        return self.descriptor.to_ref()


# {
#   "責務": "登録・再利用・複写・拒否の計数と、保持量を表す",
#   "フィールド": {
#     "published": "本体を登録した回数",
#     "reused": "登録済みFrameへleaseを足した回数",
#     "copy_count": "登録時に本体が複写された回数",
#     "copy_bytes": "複写されたbyte数",
#     "hashed_bytes": "SHA256を計算した延べbyte数",
#     "publish_ns": "登録にかかった時間の合計",
#     "held_frames": "保持中のFrame数",
#     "held_bytes": "保持中の本体のbyte数",
#     "active_leases": "返されていないlease数",
#     "rejected": "拒否理由ごとの件数"
#   }
# }
@dataclass(frozen=True)
class FrameRefMetrics:
    published: int
    reused: int
    copy_count: int
    copy_bytes: int
    hashed_bytes: int
    publish_ns: int
    held_frames: int
    held_bytes: int
    active_leases: int
    rejected: dict[str, int]


# {
#   "責務": "保持中のFrame1件",
#   "フィールド": {"handle": "storeのhandle", "source": "元のbytes", "generation": "source世代", "frame_id": "producerのframe_id", "leases": "返されていないlease番号"}
# }
@dataclass
class _Frame:
    handle: LocalHandle
    source: bytes
    generation: int
    frame_id: int
    leases: set[int] = field(default_factory=set)


# {
#   "責務": "producerのFrameを不変の参照として貸し出し、staleな参照を拒否する所有者",
#   "フィールド": {
#     "_source": "有効範囲を答える供給元",
#     "_store": "このAdapter専有の本体保管",
#     "_frames": "resource_idごとの保持中Frame",
#     "_max_leases": "lease数の上限",
#     "_ttl_ms": "登録時からの寿命",
#     "_privacy_class": "記述へ付ける扱い区分",
#     "_now_ms": "壁時計（epochミリ秒）",
#     "_clock_ns": "計測用の時計",
#     "_token": "このAdapterの識別子",
#     "_lease_ids": "lease番号の発行器",
#     "_expired_through": "失効した中で最新の(世代, frame_id)。これ以前は登録し直さない",
#     "_counts": "計数",
#     "_rejected": "拒否理由ごとの件数",
#     "_closed": "閉じたか",
#     "_lock": "状態の排他"
#   }
# }
class FrameRefAdapter:
    # {
    #   "責務": "供給元と上限を受け取り、空のAdapterを作る",
    #   "処理": ["backendと上限を検査する", "専有のstoreと状態を初期化する"],
    #   "引数": {"source": "live_frame_windowを持つ供給元", "backend": "受け渡し方式", "max_frames": "保持Frame数の上限", "max_total_bytes": "総byte数の上限", "max_leases": "lease数の上限", "ttl_ms": "登録時からの寿命", "privacy_class": "扱い区分", "now_ms": "壁時計", "monotonic": "単調時計", "clock_ns": "計測用の時計"},
    #   "戻り値": [],
    #   "エラー": {"DecisionContractError": "未実装のbackend・範囲外の上限"}
    # }
    def __init__(
        self,
        source: LiveFrameSource,
        *,
        backend: FrameRefBackend = FrameRefBackend.SAME_PROCESS,
        max_frames: int = DEFAULT_MAX_FRAMES,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        max_leases: int = DEFAULT_MAX_LEASES,
        ttl_ms: int = DEFAULT_TTL_MS,
        privacy_class: tuple[PrivacyClass, ...] = (PrivacyClass.LOCAL_ONLY,),
        now_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
        clock_ns: Callable[[], int] = time.perf_counter_ns,
    ) -> None:
        if backend is not FrameRefBackend.SAME_PROCESS:
            raise DecisionContractError("invalid_value", "未実装のbackendです")
        if not callable(getattr(source, "live_frame_window", None)):
            raise DecisionContractError(
                "invalid_value", "source は live_frame_window が必要です"
            )
        max_frames = require_int("max_frames", max_frames, 1, HARD_MAX_FRAMES)
        self._source = source
        self._store = LocalHandleStore(max_frames, max_total_bytes, now_ms, monotonic)
        self._max_leases = require_int("max_leases", max_leases, 1, HARD_MAX_LEASES)
        self._ttl_ms = require_int("ttl_ms", ttl_ms, 1, MAX_FRAME_TTL_MS)
        self._privacy_class = privacy_class
        self._now_ms = now_ms
        self._clock_ns = clock_ns
        self._frames: dict[str, _Frame] = {}
        self._token = secrets.token_hex(8)
        self._lease_ids = itertools.count(1)
        self._expired_through = (-1, 0)
        self._counts = dict.fromkeys(
            (
                "published",
                "reused",
                "copy_count",
                "copy_bytes",
                "hashed_bytes",
                "publish_ns",
            ),
            0,
        )
        self._rejected: dict[str, int] = {}
        self._closed = False
        self._lock = threading.Lock()

    # {
    #   "責務": "packetのFrameを借りる。同じFrameは1回だけ登録する",
    #   "処理": ["型・有効範囲・lease数を確かめる", "登録済みなら内容を照合してleaseを足す", "未登録なら失効済みでないことを確かめて登録する"],
    #   "引数": {"packet": "供給元が配ったFramePacket"},
    #   "戻り値": {"FrameLease": "releaseで返す借用"},
    #   "エラー": {"DecisionContractError": "閉鎖・停止・stale・失効・内容不一致・上限超過"}
    # }
    def acquire(self, packet: FramePacket) -> FrameLease:
        if not isinstance(packet, FramePacket) or not isinstance(
            packet.frame.bgra, bytes
        ):
            raise DecisionContractError("invalid_value", "FramePacket が必要です")
        key = (packet.source_generation, packet.frame_id)
        resource_id = f"frame:{self._token}:{key[0]}:{key[1]}"
        with self._lock:
            window = self._sweep()
            if not self._is_live(window, *key):
                self._reject("stale_frame")
            if sum(len(f.leases) for f in self._frames.values()) >= self._max_leases:
                self._reject("lease_limit", "limit_exceeded")
            frame = self._frames.get(resource_id)
            if frame is None:
                if key <= self._expired_through:
                    self._reject("expired_frame")
                frame = self._publish(resource_id, packet)
            elif (
                frame.source is not packet.frame.bgra
                and frame.source != packet.frame.bgra
            ):
                self._reject("content_mismatch")
            else:
                self._counts["reused"] += 1
            lease = FrameLease(
                frame.handle.descriptor, next(self._lease_ids), self._token
            )
            frame.leases.add(lease.lease_id)
            return lease

    # {
    #   "責務": "借りられているFrameの内容を、参照から読み取り専用で返す",
    #   "処理": ["有効範囲外と失効を取り除く", "保持中かを確かめる", "storeで参照と内容の一致を確かめる"],
    #   "引数": {"ref": "FrameLease.ref"},
    #   "戻り値": {"memoryview": "読み取り専用のBGRA"},
    #   "エラー": {"DecisionContractError": "閉鎖・停止・解放後・失効・stale・不一致"}
    # }
    def resolve(self, ref: ResourceRef) -> memoryview:
        with self._lock:
            self._sweep()
            if not isinstance(ref, ResourceRef) or ref.resource_id not in self._frames:
                self._reject("unknown_ref")
            try:
                return memoryview(self._store.resolve(ref))
            except DecisionContractError:
                self._reject("content_mismatch")

    # {
    #   "責務": "leaseを返す。最後のleaseなら本体を解放する",
    #   "処理": ["このAdapterのleaseか確かめる", "leaseを外す", "残りが無ければstoreから解放する"],
    #   "引数": {"lease": "acquireが返した借用"},
    #   "戻り値": {"bool": "今回返したらTrue"}
    # }
    def release(self, lease: FrameLease) -> bool:
        with self._lock:
            if (
                not isinstance(lease, FrameLease)
                or lease.adapter_token != self._token
                or lease.descriptor.resource_id not in self._frames
            ):
                return False
            frame = self._frames[lease.descriptor.resource_id]
            if lease.lease_id not in frame.leases:
                return False
            frame.leases.remove(lease.lease_id)
            if not frame.leases:
                self._drop(lease.descriptor.resource_id)
            return True

    # {
    #   "責務": "全Frameを解放し、以後の操作を拒否する（何度呼んでもよい）",
    #   "処理": ["閉じた印を付ける", "storeを閉じる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._frames.clear()
            self._store.close()

    # {
    #   "責務": "現在の計数と保持量を返す",
    #   "処理": ["失効とstaleを取り除いて数える"],
    #   "引数": [],
    #   "戻り値": {"FrameRefMetrics": "計数の写し"}
    # }
    def metrics(self) -> FrameRefMetrics:
        with self._lock:
            if not self._closed:
                self._sweep(raise_when_stopped=False)
            held_frames, held_bytes = self._store.usage()
            return FrameRefMetrics(
                **self._counts,
                held_frames=held_frames,
                held_bytes=held_bytes,
                active_leases=sum(len(f.leases) for f in self._frames.values()),
                rejected=dict(self._rejected),
            )

    # {
    #   "責務": "拒否を数えて例外にする",
    #   "処理": ["理由の件数を増やす", "例外を送出する"],
    #   "引数": {"reason": "固定の拒否理由", "code": "例外のcode"},
    #   "戻り値": [],
    #   "エラー": {"DecisionContractError": "常に送出する"}
    # }
    def _reject(self, reason: str, code: str = "invalid_value") -> NoReturn:
        self._rejected[reason] = self._rejected.get(reason, 0) + 1
        raise DecisionContractError(code, f"Frame参照を拒否しました: {reason}")

    # {
    #   "責務": "世代とframe_idが有効範囲にあるか判定する",
    #   "処理": ["範囲と比べる"],
    #   "引数": {"window": "供給元の有効範囲", "generation": "source世代", "frame_id": "frame_id"},
    #   "戻り値": {"bool": "有効ならTrue"}
    # }
    @staticmethod
    def _is_live(
        window: tuple[int, int, int] | None, generation: int, frame_id: int
    ) -> bool:
        return (
            window is not None
            and generation == window[0]
            and window[1] <= frame_id <= window[2]
        )

    # {
    #   "責務": "staleと失効のFrameを取り除く（呼び出し側がlockを持つ）",
    #   "処理": ["閉鎖と停止を確かめる", "範囲外を解放する", "storeで失効したFrameを記録して外す"],
    #   "引数": {"raise_when_stopped": "停止と閉鎖を例外にするか"},
    #   "戻り値": {"tuple|None": "供給元の有効範囲"},
    #   "エラー": {"DecisionContractError": "閉鎖済み・供給元の停止"}
    # }
    def _sweep(self, raise_when_stopped: bool = True) -> tuple[int, int, int] | None:
        if self._closed:
            self._reject("closed")
        window = self._source.live_frame_window()
        for resource_id, frame in list(self._frames.items()):
            if not self._is_live(window, frame.generation, frame.frame_id):
                self._drop(resource_id)
                continue
            try:
                self._store.get(frame.handle)
            except DecisionContractError:
                self._expired_through = max(
                    self._expired_through, (frame.generation, frame.frame_id)
                )
                self._drop(resource_id)
        if window is None and raise_when_stopped:
            self._reject("source_stopped")
        return window

    # {
    #   "責務": "Frameを記述してstoreへ登録する（呼び出し側がlockを持つ）",
    #   "処理": ["SHA256を計算して記述を作る", "storeへ登録する", "複写の有無と時間を数える"],
    #   "引数": {"resource_id": "資源の識別子", "packet": "登録するFramePacket"},
    #   "戻り値": {"_Frame": "保持するFrame"},
    #   "エラー": {"DecisionContractError": "大きさの不正・上限超過"}
    # }
    def _publish(self, resource_id: str, packet: FramePacket) -> _Frame:
        started = self._clock_ns()
        content = packet.frame.bgra
        try:
            descriptor = ResourceDescriptor(
                resource_id=resource_id,
                kind=ResourceKind.IMAGE,
                media_type=RAW_MEDIA_TYPE,
                byte_size=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                expires_at=self._now_ms() + self._ttl_ms,
                privacy_class=self._privacy_class,
                source_scope=f"frame:{self._token}:{packet.source_generation}",
                frame_id=str(packet.frame_id),
                width=packet.frame.width,
                height=packet.frame.height,
                channels=4,
            )
            handle = self._store.put(descriptor, content)
        except DecisionContractError as error:
            self._reject("publish_refused", error.code)
        copied = self._store.get(handle) is not content
        self._counts["published"] += 1
        self._counts["copy_count"] += int(copied)
        self._counts["copy_bytes"] += len(content) if copied else 0
        # 記述の作成とstoreの照合で2回計算する
        self._counts["hashed_bytes"] += 2 * len(content)
        self._counts["publish_ns"] += self._clock_ns() - started
        frame = _Frame(handle, content, packet.source_generation, packet.frame_id)
        self._frames[resource_id] = frame
        return frame

    # {
    #   "責務": "1件を表とstoreから外す（呼び出し側がlockを持つ）",
    #   "処理": ["表から外す", "storeから解放する"],
    #   "引数": {"resource_id": "外す資源"},
    #   "戻り値": []
    # }
    def _drop(self, resource_id: str) -> None:
        self._store.release(self._frames.pop(resource_id).handle)
