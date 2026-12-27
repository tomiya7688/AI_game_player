"""FrameRefAdapterとlive_frame_windowの試験（Issue #571）。captureはfakeで、実画面は使わない。"""

from __future__ import annotations

import hashlib
from queue import Queue
import unittest

from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.frame_ref_adapter import (
    MAX_FRAME_TTL_MS,
    FrameRefAdapter,
    FrameRefBackend,
)
from ai_game_player.frame_stream import FramePacket
from ai_game_player.inference_task_v2 import ResourceRef
from ai_game_player.runtime.resource_lifecycle import (
    ClosableOwnerAdapter,
    ResourceScope,
    SessionResourceRegistry,
)
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.shared_frame_producer import SharedFrameProducer


# {
#   "責務": "有効範囲を直接指定できる供給元",
#   "フィールド": {"window": "live_frame_windowが返す値"}
# }
class _Source:
    # {
    #   "責務": "全frameが有効な範囲で始める",
    #   "処理": ["範囲を設定する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.window: tuple[int, int, int] | None = (0, 1, 100)

    # {
    #   "責務": "指定された範囲を返す",
    #   "処理": ["windowを返す"],
    #   "引数": [],
    #   "戻り値": {"tuple|None": "有効範囲"}
    # }
    def live_frame_window(self) -> tuple[int, int, int] | None:
        return self.window


# {
#   "責務": "テスト側が渡したframeを1枚ずつ返すfake capture",
#   "フィールド": {"frames": "返すframeの待ち行列"}
# }
class _Capture:
    # {
    #   "責務": "空の待ち行列を作る",
    #   "処理": ["Queueを作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.frames: Queue = Queue()

    # {
    #   "責務": "次のframeを返す",
    #   "処理": ["待ち行列から取る", "例外ならそのまま送出する"],
    #   "引数": [],
    #   "戻り値": {"ScreenFrame": "fakeの画面"}
    # }
    def capture(self) -> ScreenFrame:
        item = self.frames.get(timeout=10)
        if isinstance(item, Exception):
            raise item
        return item


# {
#   "責務": "指定の大きさのfake frameを作る",
#   "処理": ["単色のBGRAを作る"],
#   "引数": {"width": "幅", "height": "高さ", "value": "画素の値"},
#   "戻り値": {"ScreenFrame": "fakeの画面"}
# }
def _screen(width: int = 4, height: int = 2, value: int = 7) -> ScreenFrame:
    return ScreenFrame(width, height, bytes([value]) * (width * height * 4), 1.0)


# {
#   "責務": "世代0のpacketを作る",
#   "処理": ["FramePacketを作る"],
#   "引数": {"frame_id": "frame_id", "value": "画素の値"},
#   "戻り値": {"FramePacket": "packet"}
# }
def _packet(frame_id: int = 1, value: int = 7) -> FramePacket:
    return FramePacket(frame_id, 0, _screen(value=value))


# {
#   "責務": "Adapterの貸し出し・解放・stale拒否を確かめる",
#   "フィールド": {"now": "fakeの時刻（秒）", "source": "fakeの供給元"}
# }
class FrameRefAdapterTest(unittest.TestCase):
    # {
    #   "責務": "fakeの時刻と供給元を用意する",
    #   "処理": ["初期化する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.now = 1000.0
        self.source = _Source()

    # {
    #   "責務": "fakeの時計を使うAdapterを作る",
    #   "処理": ["時計を渡して作る"],
    #   "引数": {"options": "Adapterの追加引数"},
    #   "戻り値": {"FrameRefAdapter": "Adapter"}
    # }
    def _adapter(self, **options) -> FrameRefAdapter:
        return FrameRefAdapter(
            self.source,
            now_ms=lambda: int(self.now * 1000),
            monotonic=lambda: self.now,
            **options,
        )

    # {
    #   "責務": "指定のcodeで拒否されることを確かめる",
    #   "処理": ["例外を受けてcodeを比べる"],
    #   "引数": {"call": "呼び出し", "code": "期待するcode"},
    #   "戻り値": []
    # }
    def _rejects(self, call, code: str = "invalid_value") -> None:
        with self.assertRaises(DecisionContractError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)

    # {
    #   "責務": "同じFrameを複数のtaskが複写なしで共有し、最後の返却で解放する",
    #   "処理": ["2回借りる", "同じbytesを読む", "順に返す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_reuse_without_copy_then_release(self) -> None:
        adapter = self._adapter()
        packet = _packet()
        first, second = adapter.acquire(packet), adapter.acquire(packet)
        self.assertEqual(first.ref, second.ref)
        self.assertEqual(
            first.ref.sha256, hashlib.sha256(packet.frame.bgra).hexdigest()
        )
        view = adapter.resolve(first.ref)
        self.assertIs(view.obj, packet.frame.bgra)
        self.assertTrue(view.readonly)
        metrics = adapter.metrics()
        self.assertEqual(
            (metrics.published, metrics.reused, metrics.copy_count, metrics.copy_bytes),
            (1, 1, 0, 0),
        )
        self.assertEqual((metrics.held_bytes, metrics.hashed_bytes), (32, 64))
        self.assertTrue(adapter.release(first))
        self.assertFalse(adapter.release(first))
        self.assertEqual(bytes(adapter.resolve(second.ref)), packet.frame.bgra)
        self.assertTrue(adapter.release(second))
        self._rejects(lambda: adapter.resolve(second.ref))
        self.assertEqual(adapter.metrics().held_bytes, 0)

    # {
    #   "責務": "失効したFrameと、それより古いFrameを拒否する",
    #   "処理": ["時刻を進める", "読み出しと再登録を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expired_frame_is_not_revived(self) -> None:
        adapter = self._adapter(ttl_ms=100)
        packet = _packet(2)
        lease = adapter.acquire(packet)
        self.now += 0.1
        self._rejects(lambda: adapter.resolve(lease.ref))
        self._rejects(lambda: adapter.acquire(packet))
        self._rejects(lambda: adapter.acquire(_packet(1)))
        self.assertFalse(adapter.release(lease))
        adapter.acquire(_packet(3))
        self.assertEqual(adapter.metrics().rejected["expired_frame"], 2)

    # {
    #   "責務": "有効範囲の外になったFrameと停止した供給元を拒否する",
    #   "処理": ["範囲を変える", "停止させる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stale_window_and_stopped_source(self) -> None:
        adapter = self._adapter()
        lease = adapter.acquire(_packet())
        self._rejects(lambda: adapter.acquire(_packet(101)))
        self.source.window = (1, 2, 100)
        self._rejects(lambda: adapter.resolve(lease.ref))
        self._rejects(lambda: adapter.acquire(_packet()))
        self.assertEqual(adapter.metrics().held_frames, 0)
        self.source.window = None
        self._rejects(lambda: adapter.acquire(_packet(2)))
        self.assertEqual(adapter.metrics().active_leases, 0)

    # {
    #   "責務": "内容の不一致・改変した参照・別Adapterのleaseを拒否する",
    #   "処理": ["同じidの別内容を渡す", "sha256を変えた参照を読む", "別Adapterで返す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mismatch_is_rejected(self) -> None:
        adapter, other = self._adapter(), self._adapter()
        lease = adapter.acquire(_packet())
        self._rejects(lambda: adapter.acquire(_packet(value=8)))
        forged = ResourceRef(lease.ref.resource_id, lease.ref.media_type, "0" * 64)
        self._rejects(lambda: adapter.resolve(forged))
        self._rejects(lambda: other.resolve(lease.ref))
        self.assertFalse(other.release(lease))
        self._rejects(lambda: adapter.acquire(object()))
        self.assertEqual(adapter.metrics().active_leases, 1)

    # {
    #   "責務": "Frame数・総量・lease数の上限で拒否し、借用中を追い出さない",
    #   "処理": ["各上限を超える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_limits(self) -> None:
        for options in ({"max_frames": 1}, {"max_total_bytes": 32}):
            adapter = self._adapter(**options)
            lease = adapter.acquire(_packet(1))
            self._rejects(lambda: adapter.acquire(_packet(2)), "limit_exceeded")
            self.assertEqual(len(adapter.resolve(lease.ref)), 32)
            adapter.release(lease)
            adapter.acquire(_packet(2))
        adapter = self._adapter(max_leases=1)
        adapter.acquire(_packet())
        self._rejects(lambda: adapter.acquire(_packet()), "limit_exceeded")

    # {
    #   "責務": "未実装のbackendと範囲外のTTLを拒否する",
    #   "処理": ["生成を試みる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_constructor_is_fail_closed(self) -> None:
        for backend in (FrameRefBackend.SHARED_MEMORY, FrameRefBackend.TEMP_FILE):
            self._rejects(lambda: self._adapter(backend=backend))
        self._rejects(
            lambda: self._adapter(ttl_ms=MAX_FRAME_TTL_MS + 1), "limit_exceeded"
        )

    # {
    #   "責務": "#786の登録簿のSession終了でAdapterが閉じることを確かめる",
    #   "処理": ["Adapterを登録する", "Sessionを閉じる", "以後の操作を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_registry_close_releases_frames(self) -> None:
        adapter = self._adapter()
        lease = adapter.acquire(_packet())
        registry = SessionResourceRegistry("session-1")
        registry.acquire(
            "frame-refs",
            "frame.ref_adapter",
            ClosableOwnerAdapter(adapter),
            owner_scope=ResourceScope.SESSION,
        )
        registry.close_session()
        self._rejects(lambda: adapter.resolve(lease.ref))
        self._rejects(lambda: adapter.acquire(_packet()))
        self.assertEqual(adapter.metrics().held_bytes, 0)
        adapter.close()


# {
#   "責務": "実際のSharedFrameProducerで、resize・source切替・停止後のstale拒否を確かめる",
#   "フィールド": {"capture": "fake capture", "producer": "producer", "subscriber": "購読", "adapter": "Adapter"}
# }
class ProducerWindowTest(unittest.TestCase):
    # {
    #   "責務": "producerを開始する",
    #   "処理": ["購読して開始する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.capture = _Capture()
        self.producer = SharedFrameProducer(self.capture, interval_seconds=0.001)
        self.subscriber = self.producer.subscribe()
        self.adapter = FrameRefAdapter(self.producer)
        self.producer.start()
        self.addCleanup(self._stop)

    # {
    #   "責務": "capture待ちを解いてthreadを止める",
    #   "処理": ["停止要求を出してframeを渡し、終了を待つ"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _stop(self) -> None:
        self.producer.stop(timeout=0)
        self.capture.frames.put(_screen())
        self.assertTrue(self.producer.stop(timeout=10))

    # {
    #   "責務": "frameを1枚流してpacketを受け取る",
    #   "処理": ["captureへ渡す", "購読から読む"],
    #   "引数": {"screen": "流すframe"},
    #   "戻り値": {"FramePacket": "配られたpacket"}
    # }
    def _next(self, screen: ScreenFrame) -> FramePacket:
        self.capture.frames.put(screen)
        packet = self.subscriber.get(timeout=10)
        assert packet is not None
        return packet

    # {
    #   "責務": "解像度変更・source切替・停止の後の古い参照を拒否する",
    #   "処理": ["各操作の前後で読む"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_resize_replace_and_stop(self) -> None:
        old = self._next(_screen())
        lease = self.adapter.acquire(old)
        same = self.adapter.acquire(self._next(_screen()))
        self.assertEqual(len(self.adapter.resolve(lease.ref)), 32)
        resized = self._next(_screen(width=8))
        for ref in (lease.ref, same.ref):
            with self.assertRaises(DecisionContractError):
                self.adapter.resolve(ref)
        # 元の大きさへ戻しても、resize前のpacketは復活しない
        back = self._next(_screen())
        for packet in (old, resized):
            with self.assertRaises(DecisionContractError):
                self.adapter.acquire(packet)
        lease = self.adapter.acquire(back)
        self.producer.replace_source(self.capture)
        with self.assertRaises(DecisionContractError):
            self.adapter.resolve(lease.ref)
        with self.assertRaises(DecisionContractError):
            self.adapter.acquire(back)
        self.producer.stop(timeout=0)
        self.assertIsNone(self.producer.live_frame_window())
        with self.assertRaises(DecisionContractError):
            self.adapter.acquire(back)


if __name__ == "__main__":
    unittest.main()
