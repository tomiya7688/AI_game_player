"""RemoteResourceTransferとfake Workerの往復の試験（Issue #572）。実ネットワークは使わない。"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import unittest

from ai_game_player.consent_store import ConsentStore
from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.inference_resource import (
    RAW_MEDIA_TYPE,
    ResourceDescriptor,
    ResourceKind,
)
from ai_game_player.inference_task_v2 import PrivacyClass
from ai_game_player.local_handle_store import LocalHandle, LocalHandleStore
from ai_game_player.remote_resource_transfer import (
    RemoteResourceTransfer,
    RemoteTransferError,
)
from ai_game_player.remote_transmission import RemoteTransmissionDenied
from tests.fake_resource_worker import FakeResourceWorker

NOW_MS = 1_000_000


# {
#   "責務": "指定の区分と宛先だけを許可する同意を作る",
#   "処理": ["grantsを作る"],
#   "引数": {"destination": "宛先", "classes": "区分ID"},
#   "戻り値": {"ConsentStore": "同意"}
# }
def _consent(destination: str = "worker.example", *classes: str) -> ConsentStore:
    grants = [
        {"data_class": item, "destination": destination}
        for item in classes or ("raw_frame", "cropped_image")
    ]
    return ConsentStore(lambda: {"grants": grants})


# {
#   "責務": "手で進める時計、store、fake WorkerをそろえてAdapterの往復を確かめる",
#   "フィールド": {"seconds": "時計（秒）", "store": "手元のstore", "worker": "fake", "events": "監査event"}
# }
class RemoteResourceTransferTest(unittest.TestCase):
    # {
    #   "責務": "時計・store・Workerを作り直す",
    #   "処理": ["初期化する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.seconds = 0.0
        self.events: list[dict[str, object]] = []
        self.store = LocalHandleStore(now_ms=self._now_ms, monotonic=self._clock)
        self.worker = FakeResourceWorker(self._clock)

    # {
    #   "責務": "試験の単調時計を返す",
    #   "処理": ["secondsを返す"],
    #   "引数": [],
    #   "戻り値": {"float": "秒"}
    # }
    def _clock(self) -> float:
        return self.seconds

    # {
    #   "責務": "試験の壁時計を返す",
    #   "処理": ["基準時刻に経過を足す"],
    #   "引数": [],
    #   "戻り値": {"int": "epochミリ秒"}
    # }
    def _now_ms(self) -> int:
        return NOW_MS + int(self.seconds * 1000)

    # {
    #   "責務": "有効なAdapterを作る",
    #   "処理": ["既定値を上書きして作る"],
    #   "引数": {"options": "Adapterの引数"},
    #   "戻り値": {"RemoteResourceTransfer": "Adapter"}
    # }
    def _transfer(self, **options: object) -> RemoteResourceTransfer:
        options.setdefault("enabled", True)
        options.setdefault("consent", _consent())
        options.setdefault("chunk_bytes", 4)
        return RemoteResourceTransfer(
            self.worker,
            self.store,
            audit=self.events.append,
            now_ms=self._now_ms,
            monotonic=self._clock,
            **options,
        )

    # {
    #   "責務": "rawのROI画像を1件storeへ登録する",
    #   "処理": ["記述を作って登録する"],
    #   "引数": {"name": "resource_id", "value": "画素の値", "scope": "寿命の単位", "changes": "記述の上書き"},
    #   "戻り値": {"LocalHandle": "登録したhandle"}
    # }
    def _put(
        self, name: str = "r1", value: int = 1, scope: str = "task", **changes: object
    ) -> LocalHandle:
        data = bytes([value]) * 16
        fields: dict[str, object] = {
            "resource_id": name,
            "kind": ResourceKind.IMAGE_ROI,
            "media_type": RAW_MEDIA_TYPE,
            "byte_size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "expires_at": self._now_ms() + 600_000,
            "privacy_class": [PrivacyClass.PUBLIC],
            "source_scope": scope,
            "frame_id": "f1",
            "roi": [0, 0, 1, 1],
            "coordinate_space": "frame_normalized",
            "width": 4,
            "height": 4,
            "channels": 1,
        }
        fields.update(changes)
        return self.store.put(ResourceDescriptor(**fields), data)

    # {
    #   "責務": "指定の理由で失敗し、Workerに何も残らないことを確かめる",
    #   "処理": ["uploadの例外と残留を調べる"],
    #   "引数": {"transfer": "Adapter", "reason": "理由コード"},
    #   "戻り値": []
    # }
    def _assert_fails_clean(
        self, transfer: RemoteResourceTransfer, reason: str
    ) -> None:
        with self.assertRaises(RemoteTransferError) as caught:
            transfer.upload(self._put())
        self.assertEqual(caught.exception.reason, reason)
        self.assertEqual((self.worker.partial, dict(self.worker.cache)), ({}, {}))
        self.assertEqual(transfer.records()[-1].outcome, reason)

    def test_roundtrip_and_content_addressed_reuse(self) -> None:
        transfer = self._transfer()
        first = transfer.upload(self._put())
        self.assertEqual(
            (first.outcome, first.bytes_sent, first.chunks), ("uploaded", 16, 4)
        )
        handle = self._put("r2")
        self.assertEqual(
            self.worker.cache[handle.descriptor.sha256][0], self.store.get(handle)
        )
        second = transfer.upload(handle)
        self.assertEqual((second.outcome, second.bytes_sent), ("cache_hit", 0))
        self.assertTrue(second.cache_hit)
        summary = transfer.summary()
        self.assertEqual((summary["bytes_sent"], summary["cache_hits"]), (16, 1))
        self.assertEqual(summary["p95_ms"], 0.0)
        self.assertTrue(all(event["allowed"] for event in self.events))

    def test_disabled_by_default_never_touches_worker(self) -> None:
        transfer = RemoteResourceTransfer(self.worker, self.store, _consent())
        with self.assertRaises(RemoteTransferError) as caught:
            transfer.upload(self._put())
        self.assertEqual(caught.exception.reason, "disabled")
        self.assertEqual(self.worker.calls, [])
        with self.assertRaises(RemoteTransferError):
            self._transfer(enabled=1).upload(self._put("r2"))

    def test_consent_and_classification_fail_closed_before_worker(self) -> None:
        for consent in (
            ConsentStore(lambda: {}),
            _consent("other.example"),
            _consent("worker.example", "raw_frame"),
        ):
            with self.assertRaises(RemoteTransmissionDenied) as denied:
                self._transfer(consent=consent).upload(self._put(f"c{id(consent)}"))
            self.assertEqual(denied.exception.reason, "consent_missing")
        local_only = self._put("l", privacy_class=[PrivacyClass.LOCAL_ONLY])
        with self.assertRaises(DecisionContractError):
            self._transfer().upload(local_only)
        text = b"a"
        blob = self.store.put(
            ResourceDescriptor(
                "t",
                ResourceKind.TEXT_BLOB,
                "text/plain",
                1,
                hashlib.sha256(text).hexdigest(),
                self._now_ms() + 1000,
                (PrivacyClass.PUBLIC,),
                "task",
            ),
            text,
        )
        with self.assertRaises(DecisionContractError):
            self._transfer().upload(blob)
        expired = self._put("e", expires_at=self._now_ms() + 10)
        self.seconds = 1.0
        with self.assertRaises(DecisionContractError):
            self._transfer().upload(expired)
        released = self._put("x")
        self.store.release(released)
        with self.assertRaises(DecisionContractError):
            self._transfer().upload(released)
        self.worker.destination = "http://bad"
        with self.assertRaises(RemoteTransferError):
            self._transfer().upload(self._put("d"))
        self.assertEqual(self.worker.calls, [])
        self.assertFalse(any(event["allowed"] for event in self.events))

    def test_oversize_and_budget(self) -> None:
        with self.assertRaises(RemoteTransferError) as caught:
            self._transfer(max_resource_bytes=15).upload(self._put())
        self.assertEqual(caught.exception.reason, "oversize")
        self.assertEqual(self.worker.calls, [])
        transfer = self._transfer(budget_bytes=20)
        transfer.upload(self._put("a", 2))
        with self.assertRaises(RemoteTransferError) as caught:
            transfer.upload(self._put("b", 3))
        self.assertEqual(caught.exception.reason, "budget_exceeded")
        self.assertEqual(self.worker.calls.count("begin"), 1)
        self.seconds = 60.0
        self.assertEqual(transfer.upload(self._put("c", 3)).outcome, "uploaded")

    def test_bad_digest_is_not_cached(self) -> None:
        self.worker.corrupt = True
        self._assert_fails_clean(self._transfer(), "bad_digest")

    def test_network_failure_and_timeout_clean_partial_upload(self) -> None:
        # {
        #   "責務": "通信断を起こす",
        #   "処理": ["例外を送出する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def broken() -> None:
            raise OSError("secret detail")

        # {
        #   "責務": "応答の打切りを起こす",
        #   "処理": ["TimeoutErrorを送出する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def timed_out() -> None:
            raise TimeoutError

        # {
        #   "責務": "遅い応答を起こす",
        #   "処理": ["時計を期限の先へ進める"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def slow() -> None:
            self.seconds += 11

        for operation in ("begin", "put_chunk", "commit"):
            for fault, reason in (
                (broken, "network"),
                (timed_out, "timeout"),
                (slow, "timeout"),
            ):
                with self.subTest(operation=operation, fault=fault.__name__):
                    self.setUp()
                    self.worker.faults = {operation: fault}
                    self._assert_fails_clean(self._transfer(), reason)
                    self.assertIn("abort", self.worker.calls)

    def test_cleanup_failure_is_recorded_and_partial_expires(self) -> None:
        # {
        #   "責務": "通信断を起こす",
        #   "処理": ["例外を送出する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def broken() -> None:
            raise OSError

        self.worker.faults = {"put_chunk": broken, "abort": broken}
        transfer = self._transfer()
        with self.assertRaises(RemoteTransferError):
            transfer.upload(self._put())
        self.assertTrue(transfer.records()[-1].cleanup_failed)
        self.assertEqual(len(self.worker.partial), 1)
        self.worker.faults = {}
        self.seconds = 61.0
        self.worker.probe("0" * 64, 1, RAW_MEDIA_TYPE, 1)
        self.assertEqual(self.worker.partial, {})

    def test_release_by_scope_and_close(self) -> None:
        transfer = self._transfer()
        first = self._put("a", scope="one")
        transfer.upload(first)
        transfer.upload(self._put("b", scope="two"))
        transfer.upload(self._put("c", 2, scope="two"))
        self.assertFalse(transfer.release(first))
        self.assertEqual(len(self.worker.cache), 2)
        self.assertEqual(transfer.release_scope("two"), 2)
        self.assertEqual(len(self.worker.cache), 0)
        self.assertEqual(transfer.upload(self._put("d")).outcome, "uploaded")
        transfer.close()
        transfer.close()
        self.assertEqual(len(self.worker.cache), 0)
        with self.assertRaises(RemoteTransferError):
            transfer.upload(self._put("e"))

    def test_failed_release_can_be_retried(self) -> None:
        # {
        #   "責務": "通信断を起こす",
        #   "処理": ["例外を送出する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def broken() -> None:
            raise OSError

        transfer = self._transfer()
        handle = self._put()
        transfer.upload(handle)
        self.worker.faults = {"release": broken}
        self.assertFalse(transfer.release(handle))
        self.worker.faults = {}
        self.assertTrue(transfer.release(handle))

    def test_ttl_and_eviction_require_new_upload(self) -> None:
        self.worker.max_count = 1
        transfer = self._transfer(ttl_ms=5_000)
        first = self._put("a")
        transfer.upload(first)
        transfer.upload(self._put("b", 2))
        self.assertEqual(transfer.upload(first).outcome, "uploaded")
        self.seconds = 5.0
        self.assertEqual(transfer.upload(first).outcome, "uploaded")

    def test_remote_ttl_never_exceeds_resource_expiry(self) -> None:
        handle = self._put(expires_at=self._now_ms() + 2_000)
        self._transfer().upload(handle)
        self.assertLessEqual(self.worker.cache[handle.descriptor.sha256][2], 2.0)

    def test_tracking_limit_releases_oldest(self) -> None:
        transfer = self._transfer(max_tracked=1)
        first = self._put("a")
        transfer.upload(first)
        transfer.upload(self._put("b", 2))
        self.assertNotIn(first.descriptor.sha256, self.worker.cache)
        self.assertEqual(len(self.worker.cache), 1)

    # {
    #   "責務": "途中で撤回できる同意と、撤回を起こす関数を作る",
    #   "処理": ["旗が立ったら同意を空にする"],
    #   "引数": [],
    #   "戻り値": {"tuple": "同意と撤回の関数"}
    # }
    def _revocable(self) -> tuple[ConsentStore, Callable[[], None]]:
        revoked: list[bool] = []
        grants = [
            {"data_class": item, "destination": "worker.example"}
            for item in ("raw_frame", "cropped_image")
        ]
        consent = ConsentStore(lambda: {"grants": [] if revoked else grants})
        return consent, lambda: revoked.append(True)

    def test_revoked_consent_stops_every_later_send(self) -> None:
        # 撤回を起こす操作と、その後に呼んでよい送信操作の列
        cases = (
            ("probe", ["probe"]),
            ("begin", ["probe", "begin"]),
            ("put_chunk", ["probe", "begin", "put_chunk"]),
            ("commit", ["probe", "begin", *["put_chunk"] * 4, "commit"]),
        )
        for operation, sent in cases:
            with self.subTest(operation=operation):
                self.setUp()
                consent, revoke = self._revocable()
                self.worker.faults = {operation: revoke}
                transfer = self._transfer(consent=consent)
                with self.assertRaises(RemoteTransmissionDenied):
                    transfer.upload(self._put())
                calls = [c for c in self.worker.calls if c not in ("abort", "release")]
                self.assertEqual(calls, sent)
                self.assertEqual(
                    (self.worker.partial, dict(self.worker.cache)), ({}, {})
                )
                self.assertEqual(transfer.records()[-1].outcome, "consent_missing")
        self.setUp()
        consent, revoke = self._revocable()

        # {
        #   "責務": "最後のchunkで同意を撤回する",
        #   "処理": ["4回目のput_chunkで撤回する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def revoke_last() -> None:
            if self.worker.calls.count("put_chunk") == 4:
                revoke()

        self.worker.faults = {"put_chunk": revoke_last}
        with self.assertRaises(RemoteTransmissionDenied):
            self._transfer(consent=consent).upload(self._put())
        self.assertNotIn("commit", self.worker.calls)
        self.assertIn("abort", self.worker.calls)

    def test_expiry_during_transfer_is_not_success(self) -> None:
        # {
        #   "責務": "資源の期限を越える遅延を起こす",
        #   "処理": ["時計を3秒進める"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def delay() -> None:
            self.seconds += 3

        for operation in ("probe", "begin", "put_chunk", "commit"):
            with self.subTest(operation=operation):
                self.setUp()
                self.worker.faults = {operation: delay}
                transfer = self._transfer()
                handle = self._put(expires_at=self._now_ms() + 2_000)
                with self.assertRaises(RemoteTransferError) as caught:
                    transfer.upload(handle)
                self.assertEqual(caught.exception.reason, "expired")
                self.assertEqual(
                    (self.worker.partial, dict(self.worker.cache)), ({}, {})
                )

    def test_delayed_begin_does_not_extend_remote_retention(self) -> None:
        # {
        #   "責務": "制限時間内のbeginの遅延を起こす",
        #   "処理": ["時計を1.5秒進める"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def delay() -> None:
            self.seconds += 1.5

        self.worker.faults = {"begin": delay}
        handle = self._put(expires_at=self._now_ms() + 4_000)
        self._transfer().upload(handle)
        self.assertLessEqual(self.worker.cache[handle.descriptor.sha256][2], 4.0)

    def test_slow_consent_check_does_not_extend_begin_limit(self) -> None:
        loads: list[bool] = []
        grants = [{"data_class": "cropped_image", "destination": "worker.example"}]

        # {
        #   "責務": "beginの直前の同意確認だけを遅くする",
        #   "処理": ["probeの後の2回目の読込みで時計を1秒進める"],
        #   "引数": [],
        #   "戻り値": {"dict": "同意"}
        # }
        def load() -> dict[str, object]:
            if self.worker.calls == ["probe"]:
                loads.append(True)
                if len(loads) == 2:
                    self.seconds += 1
            return {"grants": grants}

        # {
        #   "責務": "beginの遅延を起こす",
        #   "処理": ["時計を1.9秒進める"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def delay() -> None:
            self.seconds += 1.9

        self.worker.faults = {"begin": delay}
        transfer = self._transfer(consent=ConsentStore(load))
        handle = self._put(expires_at=self._now_ms() + 4_000)
        with self.assertRaises(RemoteTransferError) as caught:
            transfer.upload(handle)
        self.assertEqual(caught.exception.reason, "timeout")
        self.assertEqual((self.worker.partial, dict(self.worker.cache)), ({}, {}))

    def test_tracking_release_is_bound_by_deadline(self) -> None:
        # {
        #   "責務": "解放が遅れて打ち切られる状況を起こす",
        #   "処理": ["時計を進めてTimeoutErrorを送出する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def slow_failure() -> None:
            self.seconds += 1.5
            raise TimeoutError

        # {
        #   "責務": "期限を超えて成功する解放を起こす",
        #   "処理": ["時計を進める"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def slow_success() -> None:
            self.seconds += 1.5

        for fault in (slow_failure, slow_success):
            with self.subTest(fault=fault.__name__):
                self.setUp()
                transfer = self._transfer(max_tracked=1, timeout_ms=1_000)
                transfer.upload(self._put("a"))
                self.worker.faults = {"release": fault}
                second = self._put("b", 2)
                with self.assertRaises(RemoteTransferError) as caught:
                    transfer.upload(second)
                self.assertEqual(caught.exception.reason, "timeout")
                self.assertNotIn(second.descriptor.sha256, self.worker.cache)

    def test_budget_window_starts_at_last_send(self) -> None:
        # {
        #   "責務": "送信開始の遅れを起こす",
        #   "処理": ["時計を9秒進める"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def delay() -> None:
            self.seconds += 9

        transfer = self._transfer(budget_bytes=16)
        self.worker.faults = {"begin": delay}
        transfer.upload(self._put("a", 2))
        self.worker.faults = {}
        self.seconds = 60.0
        with self.assertRaises(RemoteTransferError) as caught:
            transfer.upload(self._put("b", 3))
        self.assertEqual(caught.exception.reason, "budget_exceeded")
        self.seconds = 69.0
        self.assertEqual(transfer.upload(self._put("c", 3)).outcome, "uploaded")

    def test_failed_eviction_keeps_tracking_and_rejects_new_content(self) -> None:
        # {
        #   "責務": "通信断を起こす",
        #   "処理": ["例外を送出する"],
        #   "引数": [],
        #   "戻り値": []
        # }
        def broken() -> None:
            raise OSError

        transfer = self._transfer(max_tracked=1)
        first = self._put("a")
        transfer.upload(first)
        self.worker.faults = {"release": broken}
        with self.assertRaises(RemoteTransferError) as caught:
            transfer.upload(self._put("b", 2))
        self.assertEqual(caught.exception.reason, "tracking_full")
        self.assertEqual(self.worker.calls.count("begin"), 1)
        self.worker.faults = {}
        self.assertTrue(transfer.release(first))
        self.assertEqual(dict(self.worker.cache), {})


if __name__ == "__main__":
    unittest.main()
