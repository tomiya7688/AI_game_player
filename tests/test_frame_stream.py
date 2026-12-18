import dataclasses
import unittest

from ai_game_player.frame_stream import (
    FrameDeliveryMode,
    FramePacket,
    FrameProducerError,
    FrameProducerMetrics,
)
from ai_game_player.screen_capture import ScreenFrame


class TestFrameStream(unittest.TestCase):
    def test_delivery_mode_values_are_stable(self):
        self.assertEqual(FrameDeliveryMode.LATEST.value, "latest")
        self.assertEqual(FrameDeliveryMode.ORDERED.value, "ordered")
        self.assertEqual(len(FrameDeliveryMode), 2)

    def test_packet_is_frozen_and_compares_by_value(self):
        frame = ScreenFrame(1, 1, bytes(4), captured_at=1.0)
        packet = FramePacket(frame_id=3, source_generation=2, frame=frame)
        self.assertEqual(packet, FramePacket(3, 2, frame))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            packet.frame_id = 4

    def test_metrics_is_frozen_and_exposes_all_counters(self):
        metrics = FrameProducerMetrics(
            captured_frames=5,
            published_frames=4,
            dropped_frames=1,
            source_generation=2,
            last_frame_id=5,
            is_running=True,
            error_message=None,
        )
        self.assertEqual(metrics.captured_frames, 5)
        self.assertIsNone(metrics.error_message)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            metrics.is_running = False

    def test_producer_error_is_runtime_error_and_keeps_cause(self):
        cause = OSError("capture lost")
        try:
            try:
                raise cause
            except OSError as exc:
                raise FrameProducerError("stopped") from exc
        except FrameProducerError as error:
            self.assertIsInstance(error, RuntimeError)
            self.assertIs(error.__cause__, cause)
        else:
            self.fail("FrameProducerError was not raised")
