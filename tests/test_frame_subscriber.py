import unittest
from unittest import mock

from ai_game_player.frame_stream import (
    FrameDeliveryMode,
    FramePacket,
    FrameProducerError,
)
from ai_game_player.frame_subscriber import FrameSubscriber
from ai_game_player.screen_capture import ScreenFrame


# {
#   "責務": "テスト用のFramePacketを作る",
#   "処理": "1x1の黒い画面を持つScreenFrameを包んで返す",
#   "引数": ["frame_id: packetに付与するframe ID"],
#   "戻り値": ["FramePacket: テスト用のpacket"]
# }
def packet(frame_id):
    return FramePacket(frame_id, 1, ScreenFrame(1, 1, bytes(4), captured_at=1.0))


class TestFrameSubscriber(unittest.TestCase):
    def test_rejects_invalid_mode_and_max_pending(self):
        on_close = mock.Mock()
        with self.assertRaisesRegex(ValueError, "FrameDeliveryMode"):
            FrameSubscriber("latest", 2, on_close)
        for max_pending in (0, -1, True, 1.5):
            with self.subTest(max_pending=max_pending):
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    FrameSubscriber(FrameDeliveryMode.ORDERED, max_pending, on_close)

    def test_latest_mode_forces_single_pending_slot(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.LATEST, 5, mock.Mock())
        self.assertEqual(subscriber.max_pending, 1)

    def test_ordered_mode_keeps_requested_capacity(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 3, mock.Mock())
        self.assertEqual(subscriber.max_pending, 3)

    def test_latest_mode_replaces_unread_frame_and_counts_drop(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.LATEST, 1, mock.Mock())
        self.assertEqual(subscriber._publish(packet(1)), (True, 0))
        self.assertEqual(subscriber._publish(packet(2)), (True, 1))
        self.assertEqual(subscriber.pending_frames, 1)
        self.assertEqual(subscriber.get(timeout=0), packet(2))
        self.assertEqual(subscriber.dropped_frames, 1)

    def test_ordered_mode_rejects_frames_beyond_capacity_in_order(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 2, mock.Mock())
        self.assertEqual(subscriber._publish(packet(1)), (True, 0))
        self.assertEqual(subscriber._publish(packet(2)), (True, 0))
        self.assertEqual(subscriber._publish(packet(3)), (False, 1))
        self.assertEqual(subscriber.get(timeout=0), packet(1))
        self.assertEqual(subscriber.get(timeout=0), packet(2))
        self.assertIsNone(subscriber.get(timeout=0))
        self.assertEqual(subscriber.dropped_frames, 1)

    def test_get_without_frames_returns_none_when_timeout_is_zero(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 1, mock.Mock())
        self.assertIsNone(subscriber.get(timeout=0))
        self.assertFalse(subscriber.is_closed)

    def test_get_rejects_non_finite_or_negative_timeout(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 1, mock.Mock())
        for timeout in (float("nan"), float("inf"), -1):
            with self.subTest(timeout=timeout):
                with self.assertRaisesRegex(ValueError, "finite and non-negative"):
                    subscriber.get(timeout=timeout)

    def test_close_reports_discarded_pending_frames_to_producer(self):
        on_close = mock.Mock()
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 4, on_close)
        subscriber._publish(packet(1))
        subscriber.close()
        on_close.assert_called_once_with(subscriber, 1)
        self.assertTrue(subscriber.is_closed)
        self.assertEqual(subscriber.pending_frames, 0)
        self.assertEqual(subscriber.dropped_frames, 1)

    def test_publish_after_close_is_refused_without_counting(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.LATEST, 1, mock.Mock())
        subscriber.close()
        self.assertEqual(subscriber._publish(packet(1)), (False, 0))
        self.assertEqual(subscriber.dropped_frames, 0)

    def test_closed_empty_subscription_returns_end_of_stream(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 1, mock.Mock())
        subscriber._finish(None)
        self.assertIsNone(subscriber.get(timeout=0))

    def test_normal_finish_keeps_unread_frames_before_end_of_stream(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 2, mock.Mock())
        subscriber._publish(packet(1))
        self.assertEqual(subscriber._finish(None), 0)
        self.assertEqual(subscriber.get(timeout=0), packet(1))
        self.assertIsNone(subscriber.get(timeout=0))

    def test_capture_error_discards_pending_and_raises_with_cause(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 2, mock.Mock())
        subscriber._publish(packet(1))
        cause = RuntimeError("camera lost")
        self.assertEqual(subscriber._finish(cause), 1)
        self.assertEqual(subscriber.dropped_frames, 1)
        with self.assertRaises(FrameProducerError) as raised:
            subscriber.get(timeout=0)
        self.assertIs(raised.exception.__cause__, cause)
        self.assertIn("RuntimeError", str(raised.exception))

    def test_first_terminal_state_is_kept_on_repeated_finish(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 2, mock.Mock())
        subscriber._finish(None)
        self.assertEqual(subscriber._finish(RuntimeError("late")), 0)
        self.assertIsNone(subscriber.get(timeout=0))

    def test_discard_pending_after_close_counts_remaining_frames(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 2, mock.Mock())
        subscriber._finish(None)
        subscriber._publish(packet(1))
        self.assertEqual(subscriber._finish(None, discard_pending=True), 0)
        self.assertEqual(subscriber._discard_pending(), 0)

    def test_discard_pending_clears_queue_and_counts(self):
        subscriber = FrameSubscriber(FrameDeliveryMode.ORDERED, 3, mock.Mock())
        subscriber._publish(packet(1))
        subscriber._publish(packet(2))
        self.assertEqual(subscriber._discard_pending(), 2)
        self.assertEqual(subscriber.pending_frames, 0)
        self.assertEqual(subscriber.dropped_frames, 2)
