import random
import time
import unittest

from ai_game_player.frame_stream import FrameDeliveryMode, FramePacket
from ai_game_player.frame_subscriber import FrameSubscriber
from ai_game_player.frame_window import (
    MAX_WINDOW_BYTES,
    FrameWindowCollector,
    FrameWindowScope,
    FrameWindowStatus,
)
from ai_game_player.screen_capture import ScreenFrame

PIXEL = bytes(4)


# {
#   "責務": {"make_scope": "試験用の現在scopeを作る"},
#   "処理": ["既定値へ指定値を上書きする"],
#   "引数": {"changes": "差し替えるscopeの項目"},
#   "戻り値": {"FrameWindowScope": "試験用scope"}
# }
def make_scope(**changes):
    values = {
        "target_id": "window-1",
        "source_id": "stream-1",
        "source_generation": 0,
        "action_generation": 1,
        "scene_id": "battle",
        "not_before": 0.0,
    }
    values.update(changes)
    return FrameWindowScope(**values)


# {
#   "責務": {"make_packet": "指定した順序と時刻の試験用packetを作る"},
#   "処理": ["正方でない寸法も指定できるBGRA Frameを作る"],
#   "引数": {"frame_id": "順序ID", "captured_at": "取得秒", "generation": "source世代", "width": "幅", "bgra": "共有する画素。省略時は幅に合う黒"},
#   "戻り値": {"FramePacket": "試験用packet"}
# }
def make_packet(frame_id, captured_at, generation=0, width=1, bgra=None):
    data = PIXEL * width if bgra is None else bgra
    return FramePacket(
        frame_id, generation, ScreenFrame(width, 1, data, captured_at=captured_at)
    )


# {
#   "責務": {"FrameWindowCollectorTests": "収集器の上限・境界・fail-closedを決定論的に確認する"},
#   "フィールド": {"now": "注入する現在時刻", "subscriber": "実物のORDERED subscription", "collector": "試験対象"}
# }
class FrameWindowCollectorTests(unittest.TestCase):
    # {
    #   "責務": {"setUp": "時計とsubscriptionと収集器を用意する"},
    #   "処理": ["現在時刻を100秒に固定する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        self.now = 100.0
        self.subscriber = self.new_subscriber()
        self.collector = FrameWindowCollector(clock=lambda: self.now)

    # {
    #   "責務": {"new_subscriber": "producer threadを使わないsubscriptionを作る"},
    #   "処理": ["解除通知を無視するORDERED queueを作る"],
    #   "引数": {"max_pending": "保持上限"},
    #   "戻り値": {"FrameSubscriber": "試験用subscription"}
    # }
    def new_subscriber(self, max_pending=5):
        return FrameSubscriber(
            FrameDeliveryMode.ORDERED, max_pending, lambda subscriber, dropped: None
        )

    # {
    #   "責務": {"collect": "packetを投入してから収集する"},
    #   "処理": ["producerと同じ配送関数で投入し、collectを呼ぶ"],
    #   "引数": {"packets": "投入するpacket", "scope": "現在scope", "options": "collectの上限指定"},
    #   "戻り値": {"FrameWindow": "収集結果"}
    # }
    def collect(self, *packets, scope=None, **options):
        for packet in packets:
            self.subscriber._publish(packet)
        return self.collector.collect(
            subscriber=self.subscriber, current_scope=scope or make_scope(), **options
        )

    # {
    #   "責務": {"ids": "Windowのframe IDを取り出す"},
    #   "処理": ["順序を保って列挙する"],
    #   "引数": {"window": "収集結果"},
    #   "戻り値": {"list": "frame ID"}
    # }
    def ids(self, window):
        return [packet.frame_id for packet in window.packets]

    def test_returns_newest_three_without_copy(self):
        packets = [make_packet(i, 99.0 + i / 10) for i in range(1, 6)]
        window = self.collect(*packets)
        self.assertEqual(FrameWindowStatus.WINDOW, window.status)
        self.assertEqual([3, 4, 5], self.ids(window))
        self.assertIs(packets[-1], window.packets[-1])
        self.assertIs(packets[-1].frame.bgra, window.packets[-1].frame.bgra)
        self.assertEqual((("excess", 2),), window.drop_reasons)
        self.assertEqual(2, window.dropped)
        self.assertAlmostEqual(500.0, window.age_ms)
        self.assertEqual(
            ("stream-1", "battle", 1, 0),
            (
                window.source_id,
                window.scene_id,
                window.action_generation,
                window.source_generation,
            ),
        )

    def test_age_limit_is_inclusive(self):
        window = self.collect(
            make_packet(1, 98.9), make_packet(2, 99.0), make_packet(3, 100.0)
        )
        self.assertEqual([2, 3], self.ids(window))
        self.assertEqual((("expired", 1),), window.drop_reasons)

    def test_old_generation_is_rejected(self):
        window = self.collect(
            make_packet(1, 99.5, 0),
            make_packet(2, 99.6, 1),
            scope=make_scope(source_generation=1),
        )
        self.assertEqual([2], self.ids(window))
        self.assertEqual((("source_generation", 1),), window.drop_reasons)

    def test_newer_generation_than_scope_is_unavailable(self):
        self.collect(make_packet(1, 99.5))
        window = self.collect(make_packet(2, 99.6, 1))
        self.assertEqual(FrameWindowStatus.UNAVAILABLE, window.status)
        self.assertIn(("stale_scope", 0), window.drop_reasons)
        self.assertEqual((), self.collect().packets)

    def test_scope_switch_never_reuses_retained_frame(self):
        for changes in (
            {"target_id": "window-2"},
            {"scene_id": "menu"},
            {"action_generation": 2},
            {"source_generation": 1},
        ):
            with self.subTest(changes=changes):
                self.setUp()
                self.collect(make_packet(1, 99.5))
                window = self.collect(scope=make_scope(**changes))
                self.assertEqual(FrameWindowStatus.UNAVAILABLE, window.status)

    def test_frames_before_action_boundary_are_rejected(self):
        window = self.collect(
            make_packet(1, 99.4),
            make_packet(2, 99.6),
            scope=make_scope(action_generation=2, not_before=99.5),
        )
        self.assertEqual([2], self.ids(window))
        self.assertEqual((("before_boundary", 1),), window.drop_reasons)

    def test_future_duplicate_and_time_rollback_are_rejected(self):
        window = self.collect(
            make_packet(2, 99.5),
            make_packet(2, 99.6),
            make_packet(3, 99.4),
            make_packet(4, 101.0),
            make_packet(5, 99.7),
        )
        self.assertEqual([2, 5], self.ids(window))
        self.assertEqual(
            (("duplicate_frame_id", 1), ("future", 1), ("time_rollback", 1)),
            window.drop_reasons,
        )

    def test_roi_or_size_change_keeps_only_newest_layout(self):
        window = self.collect(make_packet(1, 99.5), make_packet(2, 99.6, width=2))
        self.assertEqual([2], self.ids(window))
        self.assertEqual((("geometry_mismatch", 1),), window.drop_reasons)

    def test_queue_overflow_is_counted_once(self):
        window = self.collect(*[make_packet(i, 99.0 + i / 10) for i in range(1, 8)])
        self.assertIn(("queue_overflow", 2), window.drop_reasons)
        self.assertEqual((), self.collect().drop_reasons)

    def test_last_single_frame_fallback_expires(self):
        first = self.collect(make_packet(1, 99.5), make_packet(2, 99.6))
        fallback = self.collect()
        self.assertEqual(FrameWindowStatus.SINGLE, fallback.status)
        self.assertIs(first.packets[-1], fallback.packets[0])
        self.now = 101.0
        expired = self.collect()
        self.assertEqual(FrameWindowStatus.UNAVAILABLE, expired.status)
        self.assertIsNone(expired.age_ms)

    def test_no_frame_yet_is_unavailable(self):
        window = self.collect()
        self.assertEqual(FrameWindowStatus.UNAVAILABLE, window.status)
        self.assertEqual((("no_fresh_frame", 0),), window.drop_reasons)

    def test_producer_error_and_stop_fail_closed(self):
        for error, cause in (
            (ValueError("gone"), "producer_error"),
            (None, "producer_closed"),
        ):
            with self.subTest(cause=cause):
                self.setUp()
                self.collect(make_packet(1, 99.5))
                self.subscriber._publish(make_packet(2, 99.6))
                self.subscriber._finish(error)
                window = self.collect()
                self.assertEqual(FrameWindowStatus.UNAVAILABLE, window.status)
                self.assertIn((cause, 0), window.drop_reasons)

    def test_reset_discards_pending_and_retained_frames(self):
        self.collect(make_packet(1, 99.5))
        self.subscriber._publish(make_packet(2, 99.6))
        self.collector.reset()
        self.assertEqual(0, self.subscriber.pending_frames)
        self.assertEqual(FrameWindowStatus.UNAVAILABLE, self.collect().status)

    def test_close_releases_subscription_and_pending(self):
        self.collect(make_packet(1, 99.5))
        self.subscriber._publish(make_packet(2, 99.6))
        self.collector.close()
        self.collector.close()
        self.assertTrue(self.subscriber.is_closed)
        self.assertEqual(0, self.subscriber.pending_frames)
        window = self.collect()
        self.assertEqual((("closed", 0),), window.drop_reasons)

    def test_new_subscription_forgets_previous_stream(self):
        self.collect(make_packet(9, 99.5))
        self.subscriber = self.new_subscriber()
        self.assertEqual(FrameWindowStatus.UNAVAILABLE, self.collect().status)
        self.assertEqual([1], self.ids(self.collect(make_packet(1, 99.6))))

    def test_byte_limit_degrades_to_single_or_unavailable(self):
        width = MAX_WINDOW_BYTES // 8
        shared = bytes(width * 4)
        window = self.collect(
            *[
                make_packet(i, 99.0 + i / 10, width=width, bgra=shared)
                for i in range(1, 4)
            ]
        )
        self.assertEqual(FrameWindowStatus.SINGLE, window.status)
        self.assertEqual((("capacity", 2),), window.drop_reasons)
        self.assertIs(shared, window.packets[0].frame.bgra)

        oversized = self.collect(make_packet(4, 99.9, width=MAX_WINDOW_BYTES // 4 + 1))
        self.assertEqual(FrameWindowStatus.UNAVAILABLE, oversized.status)
        self.assertEqual((), self.collect().packets)

    def test_noisy_pixels_are_passed_through_unchanged(self):
        noisy = [
            make_packet(i, 99.5 + i / 10, width=4, bgra=random.Random(i).randbytes(16))
            for i in range(1, 4)
        ]
        window = self.collect(*noisy)
        self.assertEqual(
            [p.frame.bgra for p in noisy], [p.frame.bgra for p in window.packets]
        )

    def test_rejects_invalid_arguments(self):
        for options in (
            {"max_frames": 0},
            {"max_frames": 6},
            {"max_frames": True},
            {"max_age_seconds": 0},
            {"max_age_seconds": float("inf")},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.collect(**options)
        with self.assertRaises(ValueError):
            self.collector.collect(
                subscriber=self.new_subscriber(6), current_scope=make_scope()
            )
        with self.assertRaises(ValueError):
            make_scope(not_before=float("nan"))

    def test_measures_latency_and_retained_bytes(self):
        durations = []
        for index in range(1000):
            for offset in range(5):
                self.subscriber._publish(
                    make_packet(index * 5 + offset + 1, 99.5, width=4)
                )
            started = time.perf_counter()
            window = self.collector.collect(
                subscriber=self.subscriber, current_scope=make_scope()
            )
            durations.append((time.perf_counter() - started) * 1000)
        durations.sort()
        returned = sum(len(packet.frame.bgra) for packet in window.packets)
        print(
            f"frame_window p50={durations[499]:.4f}ms p95={durations[949]:.4f}ms returned_bytes={returned}"
        )
        self.assertEqual(48, returned)


if __name__ == "__main__":
    unittest.main()
