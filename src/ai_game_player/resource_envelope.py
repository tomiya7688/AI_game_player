"""版つきの資源封筒（ResourceEnvelope v1）と、lease単位の寿命を管理する表（Issue #570）。

設計: doc/design/issue-570-resource-ref.md
記述は#448の`ResourceDescriptor`、参照は#522の`ResourceRef`を使う。bytesは保持しない
（保持は`LocalHandleStore`）。実行経路へは接続しない。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import itertools
import secrets
import threading
import time
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_ID_LENGTH,
    DecisionContractError,
    _check_known_keys,
    _require_text,
)
from ai_game_player.inference_resource import ResourceDescriptor
from ai_game_player.inference_task_v2 import ResourceRef, require_int
from ai_game_player.local_handle_store import MAX_TTL_MS

RESOURCE_ENVELOPE_SCHEMA_VERSION = 1
DEFAULT_MAX_COUNT = 64
HARD_MAX_COUNT = 1024
DEFAULT_TTL_MS = 5 * 60 * 1000
_ENVELOPE_KEYS = frozenset({"schema_version", "lease_id", "owner_id", "descriptor"})


# {
#   "責務": "拒否の例外を短く作る",
#   "処理": ["invalid_valueの例外を作る"],
#   "引数": {"message": "説明（資源の内容は入れない）"},
#   "戻り値": {"DecisionContractError": "送出する例外"}
# }
def _invalid(message: str) -> DecisionContractError:
    return DecisionContractError("invalid_value", message)


# {
#   "責務": "epochミリ秒の現在時刻を返す",
#   "処理": ["壁時計をミリ秒の整数にする"],
#   "引数": [],
#   "戻り値": {"int": "epochミリ秒"}
# }
def _wall_ms() -> int:
    return time.time_ns() // 1_000_000


# {
#   "責務": "資源1件の版つき封筒を表す。lease_idで表の中の1件を指す",
#   "フィールド": {
#     "schema_version": "封筒の版。現在は1だけ",
#     "lease_id": "表が発行した識別子（再利用しない）",
#     "owner_id": "解放をまとめる単位の識別子",
#     "descriptor": "資源の記述（#448）"
#   }
# }
@dataclass(frozen=True)
class ResourceEnvelope:
    schema_version: int
    lease_id: str
    owner_id: str
    descriptor: ResourceDescriptor

    # {
    #   "責務": "版と各項目を検査する。記述の詳細検査はResourceDescriptorに任せる",
    #   "処理": ["版が1の整数か確かめる（boolは拒否）", "lease_idとowner_idの文字列を検査する", "descriptorの型を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        version = self.schema_version
        if isinstance(version, bool) or not isinstance(version, int):
            raise _invalid("schema_version は整数である必要があります")
        if version != RESOURCE_ENVELOPE_SCHEMA_VERSION:
            raise _invalid(f"未対応の schema_version です: {version}")
        _require_text("lease_id", self.lease_id, MAX_ID_LENGTH)
        _require_text("owner_id", self.owner_id, MAX_ID_LENGTH)
        if not isinstance(self.descriptor, ResourceDescriptor):
            raise _invalid("descriptor は ResourceDescriptor が必要です")

    # {
    #   "責務": "封筒が指す資源の最小参照（#522）を返す",
    #   "処理": ["記述から参照を作る"],
    #   "引数": [],
    #   "戻り値": {"ResourceRef": "id・media_type・sha256の参照"}
    # }
    @property
    def ref(self) -> ResourceRef:
        return self.descriptor.to_ref()

    # {
    #   "責務": "封筒をJSON用の辞書にする",
    #   "処理": ["4項目を入れ、descriptorは記述の辞書にする"],
    #   "引数": [],
    #   "戻り値": {"dict": "JSON用の辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "lease_id": self.lease_id,
            "owner_id": self.owner_id,
            "descriptor": self.descriptor.to_dict(),
        }

    # {
    #   "責務": "JSONの辞書から封筒を読む。版・未知の項目・null・欠落を拒否する",
    #   "処理": ["辞書か確かめる", "未知の項目を拒否する", "版を先に確かめる", "nullと欠落を拒否する", "descriptorを検査して生成する"],
    #   "引数": {"data": "封筒のJSON辞書"},
    #   "戻り値": {"ResourceEnvelope": "検査済みの封筒"}
    # }
    @classmethod
    def from_dict(cls, data: object) -> ResourceEnvelope:
        if not isinstance(data, dict):
            raise _invalid("resource_envelope は辞書である必要があります")
        # 項目名が文字列でないと、未知項目の報告で別の例外になるため先に拒否する
        if not all(isinstance(key, str) for key in data):
            raise _invalid("項目名は文字列である必要があります")
        _check_known_keys(data, set(_ENVELOPE_KEYS))
        if set(data) != _ENVELOPE_KEYS:
            raise _invalid("resource_envelope の項目が不足しています")
        if any(value is None for value in data.values()):
            raise _invalid("項目に null は使えません")
        version = data["schema_version"]
        if isinstance(version, bool) or version != RESOURCE_ENVELOPE_SCHEMA_VERSION:
            raise _invalid("未対応の schema_version です")
        return cls(
            schema_version=version,
            lease_id=data["lease_id"],
            owner_id=data["owner_id"],
            descriptor=ResourceDescriptor.from_dict(data["descriptor"]),
        )


# {
#   "責務": "表に保持している1件（封筒と失効の期限）",
#   "フィールド": {
#     "envelope": "発行した封筒",
#     "deadline_ms": "壁時計の期限（epochミリ秒）",
#     "deadline_mono": "単調時計の期限（秒）"
#   }
# }
@dataclass(frozen=True)
class _Lease:
    envelope: ResourceEnvelope
    deadline_ms: int
    deadline_mono: float


# {
#   "責務": "資源の封筒を件数上限つきで発行し、失効・解放後・改変された封筒を拒否する",
#   "フィールド": {
#     "_max_count": "件数の上限",
#     "_now_ms": "壁時計（epochミリ秒）",
#     "_monotonic": "単調時計（秒）",
#     "_leases": "lease_idごとの保持中の封筒",
#     "_serials": "通し番号の発行器",
#     "_token": "この表の識別子",
#     "_closed": "閉じたか",
#     "_lock": "状態の排他"
#   }
# }
class ResourceEnvelopeTable:
    # {
    #   "責務": "上限と時計を受け取り、空の表を作る",
    #   "処理": ["件数の上限を検査する", "状態を初期化する"],
    #   "引数": {"max_count": "件数の上限", "now_ms": "壁時計", "monotonic": "単調時計"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        max_count: int = DEFAULT_MAX_COUNT,
        now_ms: Callable[[], int] = _wall_ms,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_count = require_int("max_count", max_count, 1, HARD_MAX_COUNT)
        self._now_ms = now_ms
        self._monotonic = monotonic
        self._leases: dict[str, _Lease] = {}
        self._serials = itertools.count(1)
        self._token = secrets.token_hex(8)
        self._closed = False
        self._lock = threading.Lock()

    # {
    #   "責務": "記述に対する封筒を発行する。期限は記述の期限とttlの短い方",
    #   "処理": ["引数を検査する", "閉鎖・期限切れ・resource_id衝突・件数上限を確かめる", "lease_idを発行して登録する"],
    #   "引数": {"descriptor": "検査済みの記述", "owner_id": "解放の単位", "ttl_ms": "残り時間（1ms以上、上限以内）"},
    #   "戻り値": {"ResourceEnvelope": "発行した封筒"},
    #   "エラー": {"DecisionContractError": "閉鎖済み・期限切れ・衝突・上限超過・不正な引数"}
    # }
    def issue(
        self,
        descriptor: ResourceDescriptor,
        owner_id: str,
        ttl_ms: int = DEFAULT_TTL_MS,
    ) -> ResourceEnvelope:
        if not isinstance(descriptor, ResourceDescriptor):
            raise _invalid("descriptor は ResourceDescriptor が必要です")
        _require_text("owner_id", owner_id, MAX_ID_LENGTH)
        require_int("ttl_ms", ttl_ms, 1, MAX_TTL_MS)
        with self._lock:
            if self._closed:
                raise _invalid("表は閉じています")
            # 単調時計は壁時計より先に読む。読み取り間に止まっても期限が遅れない
            monotonic_base = self._monotonic()
            self._purge_expired()
            now_ms = self._now_ms()
            # 記述の期限に達していれば、ttlの長さに関係なく拒否する（min(now+ttl, expires_at) > now が成り立つ条件）
            if now_ms >= descriptor.expires_at:
                raise _invalid("資源は失効しています")
            if any(
                lease.envelope.descriptor.resource_id == descriptor.resource_id
                for lease in self._leases.values()
            ):
                raise _invalid("resource_id が衝突しています")
            if len(self._leases) >= self._max_count:
                raise DecisionContractError(
                    "limit_exceeded", "封筒の件数が上限に達しています"
                )
            envelope = ResourceEnvelope(
                schema_version=RESOURCE_ENVELOPE_SCHEMA_VERSION,
                lease_id=f"lease-{self._token}-{next(self._serials)}",
                owner_id=owner_id,
                descriptor=descriptor,
            )
            # 期限は記述の期限を超えない。単調時計の期限も同じ残り時間から作る
            deadline_ms = min(now_ms + ttl_ms, descriptor.expires_at)
            self._leases[envelope.lease_id] = _Lease(
                envelope,
                deadline_ms,
                monotonic_base + (deadline_ms - now_ms) / 1000,
            )
            return envelope

    # {
    #   "責務": "生きている封筒の記述を返す。期限切れ・解放済み・改変・別の表の封筒は拒否する",
    #   "処理": ["失効分を取り除く", "保持中の封筒と全項目が一致するか確かめる", "記述を返す"],
    #   "引数": {"envelope": "発行された封筒"},
    #   "戻り値": {"ResourceDescriptor": "資源の記述"},
    #   "エラー": {"DecisionContractError": "失効・解放済み・改変・別の表"}
    # }
    def check(self, envelope: ResourceEnvelope) -> ResourceDescriptor:
        with self._lock:
            self._purge_expired()
            lease = self._find(envelope)
            if lease is None:
                raise _invalid("封筒は解放済みか失効しているか一致しません")
            return lease.envelope.descriptor

    # {
    #   "責務": "1件の封筒を解放する",
    #   "処理": ["失効分を取り除く", "全項目が一致する時だけ外す"],
    #   "引数": {"envelope": "解放する封筒"},
    #   "戻り値": {"bool": "今回解放したらTrue"}
    # }
    def release(self, envelope: ResourceEnvelope) -> bool:
        with self._lock:
            self._purge_expired()
            lease = self._find(envelope)
            if lease is None:
                return False
            del self._leases[envelope.lease_id]
            return True

    # {
    #   "責務": "同じowner_idの封筒をまとめて解放する",
    #   "処理": ["失効分を取り除く", "owner_idが一致する封筒を外す"],
    #   "引数": {"owner_id": "解放の単位"},
    #   "戻り値": {"int": "解放した件数"}
    # }
    def release_owner(self, owner_id: str) -> int:
        with self._lock:
            self._purge_expired()
            targets = [
                lease_id
                for lease_id, lease in self._leases.items()
                if lease.envelope.owner_id == owner_id
            ]
            for lease_id in targets:
                del self._leases[lease_id]
            return len(targets)

    # {
    #   "責務": "全封筒を解放し、以後の発行を拒否する（何度呼んでもよい）",
    #   "処理": ["閉じた印を付ける", "保持中の封筒を消す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._leases.clear()

    # {
    #   "責務": "生きている封筒の件数を返す",
    #   "処理": ["失効分を取り除いて数える"],
    #   "引数": [],
    #   "戻り値": {"int": "件数"}
    # }
    def usage(self) -> int:
        with self._lock:
            self._purge_expired()
            return len(self._leases)

    # {
    #   "責務": "封筒に一致する保持中の封筒を探す（呼び出し側がlockを持つ）",
    #   "処理": ["型を確かめる", "lease_idで引き、封筒の全項目が一致するか確かめる"],
    #   "引数": {"envelope": "探す封筒"},
    #   "戻り値": {"_Lease|None": "一致した封筒"}
    # }
    def _find(self, envelope: object) -> _Lease | None:
        if not isinstance(envelope, ResourceEnvelope):
            return None
        lease = self._leases.get(envelope.lease_id)
        return lease if lease is not None and lease.envelope == envelope else None

    # {
    #   "責務": "壁時計か単調時計の期限に達した封筒を取り除く（呼び出し側がlockを持つ）",
    #   "処理": ["両方の時計を読む", "どちらかが期限に達した封筒を外す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _purge_expired(self) -> None:
        now = self._monotonic()
        now_ms = self._now_ms()
        expired = [
            lease_id
            for lease_id, lease in self._leases.items()
            if now_ms >= lease.deadline_ms or now >= lease.deadline_mono
        ]
        for lease_id in expired:
            del self._leases[lease_id]
