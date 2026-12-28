"""大きい資源をWorkerへ上限つきで渡す、内容hash指定の転送Adapter（Issue #572）。

設計: doc/design/issue-572-remote-resource.md
通信の実装は持たない。送り先は`ResourceWorker`の契約で受け取る。既定は無効で、
同意（#226）が無い区分はWorkerを一度も呼ばずに拒否する。
"""

from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
import math
import secrets
import threading
import time
from typing import Protocol

from ai_game_player.consent_store import (
    DEFAULT_CONSENT_PATH,
    DESTINATION_PATTERN,
    ConsentStore,
)
from ai_game_player.data_inventory import DataInventory, load_data_inventory
from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.inference_resource import (
    MIB,
    ResourceDescriptor,
    remote_data_classes,
)
from ai_game_player.inference_task_v2 import require_int
from ai_game_player.local_handle_store import LocalHandle, LocalHandleStore
from ai_game_player.remote_transmission import (
    RemoteTransmissionDenied,
    log_audit_event,
)

# 監査eventの送信箇所の名前
AUDIT_SITE = "ai_game_player.remote_resource_transfer:RemoteResourceTransfer.upload"
DEFAULT_MAX_RESOURCE_BYTES = 8 * MIB
HARD_MAX_RESOURCE_BYTES = 64 * MIB
DEFAULT_CHUNK_BYTES = 256 * 1024
HARD_CHUNK_BYTES = 4 * MIB
DEFAULT_BUDGET_BYTES = 64 * MIB
HARD_BUDGET_BYTES = 1024 * MIB
# 送信量の予算を数える時間の幅（秒）
BUDGET_WINDOW_S = 60.0
DEFAULT_TIMEOUT_MS = 10_000
HARD_TIMEOUT_MS = 60_000
DEFAULT_TTL_MS = 60_000
HARD_TTL_MS = 60 * 60 * 1000
DEFAULT_MAX_TRACKED = 256
HARD_MAX_TRACKED = 4096
MAX_RECORDS = 256
# 後始末（abort・release）1回の制限時間。本体の期限が切れた後でも消せるように別に持つ
CLEANUP_TIMEOUT_MS = 2_000


# {
#   "責務": "内容hash指定の資源を受け取るWorkerの契約。実装はtimeout_msで通信を打ち切る",
#   "フィールド": {"destination": "同意を確認する宛先（小文字のホスト名または識別子）"}
# }
class ResourceWorker(Protocol):
    destination: str

    # {
    #   "責務": "同じ内容を持つか返す",
    #   "処理": ["hash・大きさ・媒体がすべて一致する内容を探す"],
    #   "引数": {"sha256": "内容のhash", "byte_size": "大きさ", "media_type": "媒体", "timeout_ms": "制限時間"},
    #   "戻り値": {"bool": "持っていればTrue"}
    # }
    def probe(
        self, sha256: str, byte_size: int, media_type: str, timeout_ms: int
    ) -> bool: ...

    # {
    #   "責務": "uploadを始める",
    #   "処理": ["部分uploadの領域を確保し、期限を付ける"],
    #   "引数": {"upload_id": "送る側が発行した識別子", "sha256": "内容のhash", "byte_size": "大きさ", "media_type": "媒体", "ttl_ms": "保持する時間", "timeout_ms": "制限時間"},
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
    ) -> None: ...

    # {
    #   "責務": "内容の一部を受け取る",
    #   "処理": ["offsetの順に追記する"],
    #   "引数": {"upload_id": "識別子", "offset": "先頭からの位置", "chunk": "内容の一部（保持するなら複写する）", "timeout_ms": "制限時間"},
    #   "戻り値": []
    # }
    def put_chunk(
        self, upload_id: str, offset: int, chunk: memoryview, timeout_ms: int
    ) -> None: ...

    # {
    #   "責務": "uploadを確定する",
    #   "処理": ["受け取った内容のSHA256を計算し、大きさとhashが一致する時だけ保持する"],
    #   "引数": {"upload_id": "識別子", "timeout_ms": "制限時間"},
    #   "戻り値": {"str": "Workerが計算したSHA256"}
    # }
    def commit(self, upload_id: str, timeout_ms: int) -> str: ...

    # {
    #   "責務": "部分uploadを消す。知らないidは何もしない",
    #   "処理": ["確定前の内容を捨てる"],
    #   "引数": {"upload_id": "識別子", "timeout_ms": "制限時間"},
    #   "戻り値": []
    # }
    def abort(self, upload_id: str, timeout_ms: int) -> None: ...

    # {
    #   "責務": "保持している内容を消す。知らないhashは何もしない",
    #   "処理": ["cacheから取り除く"],
    #   "引数": {"sha256": "内容のhash", "timeout_ms": "制限時間"},
    #   "戻り値": []
    # }
    def release(self, sha256: str, timeout_ms: int) -> None: ...


# {
#   "責務": "転送を完了できなかった理由を固定の理由コードで伝える",
#   "フィールド": {"reason": "理由コード"}
# }
class RemoteTransferError(RuntimeError):
    # {
    #   "責務": "理由コードを保持する。Workerの例外文や内容は含めない",
    #   "処理": ["理由を保持して例外文にする"],
    #   "引数": {"reason": "理由コード"},
    #   "戻り値": []
    # }
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"資源を転送できませんでした（{reason}）")


# {
#   "責務": "転送1件の計測値。内容・hash・idは持たない",
#   "フィールド": {
#     "outcome": "uploaded・cache_hit・拒否や失敗の理由コード",
#     "byte_size": "資源の大きさ",
#     "bytes_sent": "送ろうとしたbyte数",
#     "chunks": "送ろうとしたchunk数",
#     "queue_wait_ms": "先行する転送を待った時間",
#     "elapsed_ms": "待ちを含む全体の時間",
#     "cache_hit": "Workerの内容を再利用したか",
#     "cleanup_failed": "部分uploadの消去に失敗したか"
#   }
# }
@dataclass(frozen=True)
class TransferRecord:
    outcome: str
    byte_size: int
    bytes_sent: int
    chunks: int
    queue_wait_ms: float
    elapsed_ms: float
    cache_hit: bool
    cleanup_failed: bool


# {
#   "責務": "1件の転送の途中経過を持つ（内部用）",
#   "フィールド": {"started": "開始時刻", "deadline": "期限", "queue_wait_ms": "待ち時間", "bytes_sent": "送信byte", "chunks": "chunk数", "cleanup_failed": "消去の失敗", "descriptor": "送る資源の記述", "destination": "宛先", "data_classes": "送信に関わる区分"}
# }
@dataclass
class _Attempt:
    started: float
    deadline: float
    queue_wait_ms: float = 0.0
    bytes_sent: int = 0
    chunks: int = 0
    cleanup_failed: bool = False
    descriptor: ResourceDescriptor | None = None
    destination: str = ""
    data_classes: tuple[str, ...] = ()


# {
#   "責務": "同意と上限の範囲で資源をWorkerへ渡し、再利用・解放・計測を管理する",
#   "フィールド": {
#     "_worker": "送り先",
#     "_store": "内容を持つLocalHandleStore",
#     "_consent": "区分x宛先の同意",
#     "_inventory": "区分の方針。省略時は初回に読み込む",
#     "_enabled": "有効か。既定は無効",
#     "_limits": "1件・chunk・予算・制限時間・TTL・追跡件数の上限",
#     "_tracked": "hashごとの（寿命の単位の集合, 期限）",
#     "_sent": "予算に数える（最後の送信試行の時刻, byte）の列",
#     "_records": "直近の計測値",
#     "_records_lock": "記録の排他（転送中も読めるように分ける）",
#     "_closed": "閉じたか",
#     "_lock": "転送と解放を1件ずつにする排他"
#   }
# }
class RemoteResourceTransfer:
    # {
    #   "責務": "部品と上限を受け取る。Workerはまだ呼ばない",
    #   "処理": ["上限を検査する", "状態を初期化する"],
    #   "引数": {"worker": "送り先", "store": "内容の取得元", "consent": "同意の入口。省略でconfig/remote_consent.json", "inventory": "data inventory", "enabled": "Trueの時だけ送る", "max_resource_bytes": "1件の上限", "chunk_bytes": "chunkの大きさ", "budget_bytes": "60秒あたりの送信量の上限", "timeout_ms": "1件の制限時間", "ttl_ms": "Worker上の保持時間", "max_tracked": "追跡する内容の上限", "audit": "監査eventの出力先", "now_ms": "壁時計（epochミリ秒）", "monotonic": "単調時計（秒）"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        worker: ResourceWorker,
        store: LocalHandleStore,
        consent: ConsentStore | None = None,
        inventory: DataInventory | None = None,
        *,
        enabled: bool = False,
        max_resource_bytes: int = DEFAULT_MAX_RESOURCE_BYTES,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
        budget_bytes: int = DEFAULT_BUDGET_BYTES,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        ttl_ms: int = DEFAULT_TTL_MS,
        max_tracked: int = DEFAULT_MAX_TRACKED,
        audit: Callable[[dict[str, object]], None] = log_audit_event,
        now_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._worker = worker
        self._store = store
        self._consent = consent or ConsentStore.from_file(DEFAULT_CONSENT_PATH)
        self._inventory = inventory
        # True以外（真に見える値を含む）は無効
        self._enabled = enabled is True
        self._max_resource_bytes = require_int(
            "max_resource_bytes", max_resource_bytes, 1, HARD_MAX_RESOURCE_BYTES
        )
        self._chunk_bytes = require_int("chunk_bytes", chunk_bytes, 1, HARD_CHUNK_BYTES)
        self._budget_bytes = require_int(
            "budget_bytes", budget_bytes, 1, HARD_BUDGET_BYTES
        )
        self._timeout_ms = require_int("timeout_ms", timeout_ms, 1, HARD_TIMEOUT_MS)
        self._ttl_ms = require_int("ttl_ms", ttl_ms, 1, HARD_TTL_MS)
        self._max_tracked = require_int("max_tracked", max_tracked, 1, HARD_MAX_TRACKED)
        self._audit = audit
        self._now_ms = now_ms
        self._monotonic = monotonic
        self._tracked: OrderedDict[str, tuple[set[str], float]] = OrderedDict()
        self._sent: deque[tuple[float, int]] = deque()
        self._records: deque[TransferRecord] = deque(maxlen=MAX_RECORDS)
        self._records_lock = threading.Lock()
        self._closed = False
        self._lock = threading.Lock()

    # {
    #   "責務": "資源1件をWorkerで使える状態にする。同じ内容があれば送らない",
    #   "処理": ["無効なら拒否する", "排他を制限時間内で取る", "区分・同意・大きさを確かめる", "転送して計測値と監査eventを残す"],
    #   "引数": {"handle": "LocalHandleStoreが発行したhandle"},
    #   "戻り値": {"TransferRecord": "uploadedかcache_hitの計測値"},
    #   "エラー": {"RemoteTransmissionDenied": "同意なし・送れない区分", "DecisionContractError": "分類不能・local_only・失効・解放済み", "RemoteTransferError": "無効・上限・通信・期限・hash不一致"}
    # }
    def upload(self, handle: LocalHandle) -> TransferRecord:
        if not self._enabled:
            raise RemoteTransferError("disabled")
        if not isinstance(handle, LocalHandle):
            raise DecisionContractError("invalid_value", "LocalHandle が必要です")
        started = self._monotonic()
        attempt = _Attempt(started, started + self._timeout_ms / 1000)
        if not self._lock.acquire(timeout=self._timeout_ms / 1000):
            attempt.queue_wait_ms = (self._monotonic() - started) * 1000
            self._record(handle.descriptor, attempt, "queue_timeout")
            self._emit("", (), "queue_timeout")
            raise RemoteTransferError("queue_timeout")
        destination = ""
        data_classes: tuple[str, ...] = ()
        outcome = "failed"
        try:
            attempt.queue_wait_ms = (self._monotonic() - started) * 1000
            if self._closed:
                raise RemoteTransferError("closed")
            destination = self._worker.destination
            if not isinstance(destination, str) or not DESTINATION_PATTERN.fullmatch(
                destination
            ):
                destination = ""
                raise RemoteTransferError("invalid_destination")
            data_classes = self._authorize(handle.descriptor, destination)
            attempt.descriptor = handle.descriptor
            attempt.destination = destination
            attempt.data_classes = data_classes
            outcome = self._transfer(handle, attempt)
        except (RemoteTransferError, RemoteTransmissionDenied) as error:
            outcome = error.reason
            raise
        except DecisionContractError as error:
            outcome = error.code
            raise
        finally:
            self._lock.release()
            record = self._record(handle.descriptor, attempt, outcome)
            self._emit(destination, data_classes, outcome)
        return record

    # {
    #   "責務": "handleの内容を使う寿命の単位を1つ外し、使う単位が無ければWorkerから消す",
    #   "処理": ["追跡中か調べる", "単位を外す", "最後なら解放する"],
    #   "引数": {"handle": "uploadしたhandle（手元で解放済みでもよい）"},
    #   "戻り値": {"bool": "Workerから消したらTrue"}
    # }
    def release(self, handle: LocalHandle) -> bool:
        with self._lock:
            descriptor = handle.descriptor
            return self._drop_scope(descriptor.sha256, descriptor.source_scope)

    # {
    #   "責務": "1つの寿命の単位が使った内容をまとめて外す",
    #   "処理": ["単位を含む内容を調べる", "使う単位が無くなった内容をWorkerから消す"],
    #   "引数": {"source_scope": "寿命の単位の識別子"},
    #   "戻り値": {"int": "Workerから消した件数"}
    # }
    def release_scope(self, source_scope: str) -> int:
        with self._lock:
            targets = [
                sha256
                for sha256, (scopes, _) in self._tracked.items()
                if source_scope in scopes
            ]
            return sum(self._drop_scope(sha256, source_scope) for sha256 in targets)

    # {
    #   "責務": "以後のuploadを拒否し、追跡中の内容をWorkerから消す（何度呼んでもよい）",
    #   "処理": ["閉じた印を付ける", "追跡中の内容を順に解放する。失敗分は残す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        with self._lock:
            self._closed = True
            for sha256 in list(self._tracked):
                self._release_remote(sha256)

    # {
    #   "責務": "直近の計測値を返す",
    #   "処理": ["複写して返す"],
    #   "引数": [],
    #   "戻り値": {"tuple": "TransferRecordの列"}
    # }
    def records(self) -> tuple[TransferRecord, ...]:
        with self._records_lock:
            return tuple(self._records)

    # {
    #   "責務": "直近の記録から時間の分位点と送信量をまとめる",
    #   "処理": ["成功した転送の時間を並べる", "最近傍順位でp50とp95を取る"],
    #   "引数": [],
    #   "戻り値": {"dict": "count・cache_hits・bytes_sent・p50_ms・p95_ms（成功が無ければNone）"}
    # }
    def summary(self) -> dict[str, object]:
        records = self.records()
        times = sorted(
            record.elapsed_ms
            for record in records
            if record.outcome in ("uploaded", "cache_hit")
        )

        # 最近傍順位の分位点
        def percentile(ratio: float) -> float | None:
            return times[math.ceil(ratio * len(times)) - 1] if times else None

        return {
            "count": len(records),
            "cache_hits": sum(record.cache_hit for record in records),
            "bytes_sent": sum(record.bytes_sent for record in records),
            "p50_ms": percentile(0.5),
            "p95_ms": percentile(0.95),
        }

    # {
    #   "責務": "Workerを呼ぶ前に、区分・同意・大きさを確かめる",
    #   "処理": ["区分を決めて内包区分まで広げる", "remote不可と同意なしを拒否する", "大きさの上限を確かめる"],
    #   "引数": {"descriptor": "資源の記述", "destination": "宛先"},
    #   "戻り値": {"tuple": "送信に関わる区分ID"}
    # }
    def _authorize(
        self, descriptor: ResourceDescriptor, destination: str
    ) -> tuple[str, ...]:
        classes = remote_data_classes(descriptor, self._now_ms())
        if self._inventory is None:
            self._inventory = load_data_inventory()
        required = self._inventory.effective_classes(classes)
        local_only = required - self._inventory.remote_eligible_classes()
        if local_only:
            raise RemoteTransmissionDenied(
                "class_not_remote", destination, tuple(sorted(local_only))
            )
        self._require_consent(tuple(sorted(required)), destination)
        if descriptor.byte_size > self._max_resource_bytes:
            raise RemoteTransferError("oversize")
        return tuple(sorted(required))

    # {
    #   "責務": "全区分の同意が今もあることを確かめる",
    #   "処理": ["同意の無い区分を集め、あれば拒否する"],
    #   "引数": {"data_classes": "区分ID", "destination": "宛先"},
    #   "戻り値": [],
    #   "エラー": {"RemoteTransmissionDenied": "同意が無い・撤回された"}
    # }
    def _require_consent(self, data_classes: tuple[str, ...], destination: str) -> None:
        missing = tuple(
            data_class
            for data_class in data_classes
            if not self._consent.is_granted(data_class, destination)
        )
        if missing:
            raise RemoteTransmissionDenied("consent_missing", destination, missing)

    # {
    #   "責務": "資源の絶対期限を過ぎていないことを確かめる",
    #   "処理": ["壁時計と期限を比べる"],
    #   "引数": {"descriptor": "資源の記述"},
    #   "戻り値": {"int": "残りミリ秒"},
    #   "エラー": {"RemoteTransferError": "expired"}
    # }
    def _require_live(self, descriptor: ResourceDescriptor) -> int:
        remaining = descriptor.expires_at - self._now_ms()
        if remaining <= 0:
            raise RemoteTransferError("expired")
        return remaining

    # {
    #   "責務": "内容を読み、Workerに無ければ送る",
    #   "処理": ["追跡の空きを先に作る", "手元の内容を読む", "probeする", "無ければ送る", "追跡へ加える"],
    #   "引数": {"handle": "資源のhandle", "attempt": "途中経過"},
    #   "戻り値": {"str": "uploadedかcache_hit"}
    # }
    def _transfer(self, handle: LocalHandle, attempt: _Attempt) -> str:
        descriptor = handle.descriptor
        data = memoryview(self._store.get(handle))
        sha256, size = descriptor.sha256, len(data)
        media_type = descriptor.media_type
        self._make_room(attempt, sha256)
        found = self._call(
            attempt,
            lambda left: self._worker.probe(sha256, size, media_type, left),
            sending=True,
        )
        if found is True:
            ttl_ms = min(self._ttl_ms, self._require_live(descriptor))
            self._track(sha256, descriptor.source_scope, ttl_ms)
            return "cache_hit"
        ttl_ms = self._send(data, attempt)
        self._track(sha256, descriptor.source_scope, ttl_ms)
        return "uploaded"

    # {
    #   "責務": "予算の範囲で分割して送る。失敗したら後始末する",
    #   "処理": ["予算を確かめる", "TTLとbeginの制限時間を決める", "begin・chunk・commitを呼ぶ", "hashを照合する", "最後の送信試行の時刻で予算に数える", "失敗ならabortし、commit後なら解放する"],
    #   "引数": {"data": "内容", "attempt": "途中経過"},
    #   "戻り値": {"int": "Workerへ指定したTTL（ミリ秒）"}
    # }
    def _send(self, data: memoryview, attempt: _Attempt) -> int:
        descriptor = attempt.descriptor
        sha256, size = descriptor.sha256, len(data)
        media_type = descriptor.media_type
        self._check_budget(size)
        # WorkerはTTLをbeginの処理時点から数える。beginの到着が最大で制限時間だけ
        # 遅れても資源の期限を超えないように、その分をTTLから引く
        anchor = self._monotonic()
        remaining = self._require_live(descriptor)
        begin_limit = max(1, remaining // 2)
        ttl_ms = min(self._ttl_ms, remaining - begin_limit)
        if ttl_ms <= 0:
            raise RemoteTransferError("expired")
        upload_id = secrets.token_hex(16)
        committing = False
        done = False
        try:
            self._call(
                attempt,
                lambda left: self._worker.begin(
                    upload_id, sha256, size, media_type, ttl_ms, left
                ),
                sending=True,
                not_after=anchor + begin_limit / 1000,
            )
            for offset in range(0, size, self._chunk_bytes):
                chunk = data[offset : offset + self._chunk_bytes]

                # 送る直前に数える（送れたか分からない分も記録するため）
                def send(left: int, offset: int = offset, chunk: memoryview = chunk):
                    attempt.bytes_sent += len(chunk)
                    attempt.chunks += 1
                    self._worker.put_chunk(upload_id, offset, chunk, left)

                self._call(attempt, send, sending=True)

            # commitの応答が失われても解放できるように、呼ぶ前に印を付ける
            def commit(left: int) -> str:
                nonlocal committing
                committing = True
                return self._worker.commit(upload_id, left)

            digest = self._call(attempt, commit, sending=True)
            if digest != sha256:
                raise RemoteTransferError("bad_digest")
            done = True
        finally:
            # 転送は排他の中で1件ずつなので、終了時にまとめて数えれば予約は途中で消えない
            self._sent.append((self._monotonic(), size))
            if not done:
                self._cleanup(attempt, upload_id, sha256 if committing else None)
        return ttl_ms

    # {
    #   "責務": "Workerを期限内で1回呼び、失敗と期限超過を理由コードへ直す",
    #   "処理": ["送信操作は前後で同意と資源の期限を確かめる", "残り時間を渡して呼ぶ", "TimeoutErrorはtimeout、他の例外はnetworkにする", "戻った後に転送の期限を確かめる"],
    #   "引数": {"attempt": "途中経過", "action": "残りミリ秒を受け取る呼出し", "sending": "内容やhashを送る操作か。解放はFalse", "limit_ms": "この呼出しの制限時間の上限", "not_after": "この呼出しを終える期限（単調時計の秒）"},
    #   "戻り値": {"object": "Workerの戻り値"},
    #   "エラー": {"RemoteTransmissionDenied": "同意の撤回", "RemoteTransferError": "expired・timeout・network"}
    # }
    def _call(
        self,
        attempt: _Attempt,
        action: Callable[[int], object],
        *,
        sending: bool,
        limit_ms: int | None = None,
        not_after: float = math.inf,
    ) -> object:
        if sending:
            self._require_consent(attempt.data_classes, attempt.destination)
            self._require_live(attempt.descriptor)
        start = self._monotonic()
        end = min(attempt.deadline, not_after)
        left = math.ceil((end - start) * 1000)
        if left <= 0:
            raise RemoteTransferError("timeout")
        if limit_ms is not None:
            left = min(left, limit_ms)
        try:
            result = action(left)
        except TimeoutError:
            raise RemoteTransferError("timeout") from None
        except Exception:
            # Workerの例外文は内容を含みうるので引き継がない
            raise RemoteTransferError("network") from None
        if sending:
            # 操作中の撤回と失効も成功にしない
            self._require_consent(attempt.data_classes, attempt.destination)
            self._require_live(attempt.descriptor)
        if self._monotonic() > min(end, start + left / 1000):
            raise RemoteTransferError("timeout")
        return result

    # {
    #   "責務": "新しい内容を追跡する空きを、送る前に作る",
    #   "処理": ["期限切れの追跡を捨てる", "満杯なら最も古い内容を残り時間内で解放する", "解放できなければ追跡を残して拒否する"],
    #   "引数": {"attempt": "途中経過", "sha256": "これから送る内容のhash"},
    #   "戻り値": [],
    #   "エラー": {"RemoteTransferError": "tracking_fullかtimeout"}
    # }
    def _make_room(self, attempt: _Attempt, sha256: str) -> None:
        self._prune_tracked()
        while sha256 not in self._tracked and len(self._tracked) >= self._max_tracked:
            oldest = next(iter(self._tracked))
            try:
                self._call(
                    attempt,
                    lambda left, key=oldest: self._worker.release(key, left),
                    sending=False,
                    limit_ms=CLEANUP_TIMEOUT_MS,
                )
            except RemoteTransferError as error:
                if error.reason == "network":
                    raise RemoteTransferError("tracking_full") from None
                raise
            del self._tracked[oldest]

    # {
    #   "責務": "失敗した転送の部分uploadと、確定したかもしれない内容を消す",
    #   "処理": ["abortする", "commitを試みた後なら解放する", "失敗は記録だけにする"],
    #   "引数": {"attempt": "途中経過", "upload_id": "識別子", "sha256": "commitを試みた内容のhash。それ以外はNone"},
    #   "戻り値": []
    # }
    def _cleanup(self, attempt: _Attempt, upload_id: str, sha256: str | None) -> None:
        try:
            self._worker.abort(upload_id, CLEANUP_TIMEOUT_MS)
        except Exception:
            attempt.cleanup_failed = True
        if sha256 is None:
            return
        try:
            self._worker.release(sha256, CLEANUP_TIMEOUT_MS)
        except Exception:
            attempt.cleanup_failed = True

    # {
    #   "責務": "直近60秒の送信量が予算を超えないようにする",
    #   "処理": ["古い記録を捨てる", "今回分を足すと超えるなら拒否する"],
    #   "引数": {"size": "送る大きさ"},
    #   "戻り値": []
    # }
    def _check_budget(self, size: int) -> None:
        now = self._monotonic()
        while self._sent and now - self._sent[0][0] >= BUDGET_WINDOW_S:
            self._sent.popleft()
        if sum(item[1] for item in self._sent) + size > self._budget_bytes:
            raise RemoteTransferError("budget_exceeded")

    # {
    #   "責務": "期限を過ぎた追跡を捨てる",
    #   "処理": ["単調時計と比べて取り除く"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _prune_tracked(self) -> None:
        now = self._monotonic()
        for key in [k for k, (_, end) in self._tracked.items() if now >= end]:
            del self._tracked[key]

    # {
    #   "責務": "Workerにある内容と、それを使う寿命の単位を覚える。空きは_make_roomが作っている",
    #   "処理": ["期限切れの追跡を捨てる", "単位を加えて期限を延ばす"],
    #   "引数": {"sha256": "内容のhash", "scope": "寿命の単位", "ttl_ms": "保持時間の上限"},
    #   "戻り値": []
    # }
    def _track(self, sha256: str, scope: str, ttl_ms: int) -> None:
        self._prune_tracked()
        scopes, end = self._tracked.pop(sha256, (set(), 0.0))
        scopes.add(scope)
        self._tracked[sha256] = (scopes, max(end, self._monotonic() + ttl_ms / 1000))

    # {
    #   "責務": "1つの単位を外し、最後の単位ならWorkerから消す（呼び出し側がlockを持つ）",
    #   "処理": ["追跡と単位を調べる", "他の単位があれば単位だけ外す", "最後なら解放する"],
    #   "引数": {"sha256": "内容のhash", "scope": "寿命の単位"},
    #   "戻り値": {"bool": "Workerから消したらTrue"}
    # }
    def _drop_scope(self, sha256: str, scope: str) -> bool:
        entry = self._tracked.get(sha256)
        if entry is None or scope not in entry[0]:
            return False
        if len(entry[0]) > 1:
            entry[0].discard(scope)
            return False
        return self._release_remote(sha256)

    # {
    #   "責務": "Workerの内容を消し、成功した時だけ追跡を外す（呼び出し側がlockを持つ）",
    #   "処理": ["releaseを呼ぶ", "成功なら追跡を外す"],
    #   "引数": {"sha256": "内容のhash"},
    #   "戻り値": {"bool": "消せたらTrue"}
    # }
    def _release_remote(self, sha256: str) -> bool:
        with suppress(Exception):
            self._worker.release(sha256, CLEANUP_TIMEOUT_MS)
            self._tracked.pop(sha256, None)
            return True
        return False

    # {
    #   "責務": "計測値を1件残す",
    #   "処理": ["経過時間を計算して追加する"],
    #   "引数": {"descriptor": "資源の記述", "attempt": "途中経過", "outcome": "結果"},
    #   "戻り値": {"TransferRecord": "追加した計測値"}
    # }
    def _record(
        self, descriptor: ResourceDescriptor, attempt: _Attempt, outcome: str
    ) -> TransferRecord:
        record = TransferRecord(
            outcome,
            descriptor.byte_size,
            attempt.bytes_sent,
            attempt.chunks,
            attempt.queue_wait_ms,
            (self._monotonic() - attempt.started) * 1000,
            outcome == "cache_hit",
            attempt.cleanup_failed,
        )
        with self._records_lock:
            self._records.append(record)
        return record

    # {
    #   "責務": "#226と同じ形の監査eventを出す。出力の失敗で結果は変えない",
    #   "処理": ["区分名・宛先・理由だけを渡す"],
    #   "引数": {"destination": "宛先", "data_classes": "区分ID（拒否の時は空）", "outcome": "結果"},
    #   "戻り値": []
    # }
    def _emit(
        self, destination: str, data_classes: tuple[str, ...], outcome: str
    ) -> None:
        with suppress(Exception):
            self._audit(
                {
                    "event": "remote_transmission",
                    "site": AUDIT_SITE,
                    "destination": destination,
                    "data_classes": list(data_classes),
                    "removed_classes": [],
                    "allowed": outcome in ("uploaded", "cache_hit"),
                    "reason": outcome,
                }
            )
