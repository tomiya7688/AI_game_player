import unittest
from unittest import mock

from ai_game_player.deferred_trace_append import DeferredTraceAppend


class TestDeferredTraceAppend(unittest.TestCase):
    def test_publish_appends_snapshot_taken_at_construction(self):
        record = {"event": "plan", "説明": "計画を準備", "steps": [1, 2]}
        append = mock.Mock()
        deferred = DeferredTraceAppend(record, append)

        record["event"] = "changed"
        record["steps"].append(3)
        deferred.publish()

        append.assert_called_once_with(
            {"event": "plan", "説明": "計画を準備", "steps": [1, 2]}
        )

    def test_publish_twice_is_rejected_and_appends_once(self):
        append = mock.Mock()
        deferred = DeferredTraceAppend({"event": "plan"}, append)
        deferred.publish()
        with self.assertRaisesRegex(RuntimeError, "already finished"):
            deferred.publish()
        append.assert_called_once()

    def test_discard_prevents_later_publish(self):
        append = mock.Mock()
        deferred = DeferredTraceAppend({"event": "plan"}, append)
        deferred.discard()
        with self.assertRaisesRegex(RuntimeError, "already finished"):
            deferred.publish()
        append.assert_not_called()

    def test_publish_after_discard_is_not_allowed_even_if_publish_was_first(self):
        append = mock.Mock()
        deferred = DeferredTraceAppend({"event": "plan"}, append)
        deferred.publish()
        deferred.discard()
        with self.assertRaises(RuntimeError):
            deferred.publish()
        append.assert_called_once()

    def test_unserializable_record_fails_at_construction(self):
        append = mock.Mock()
        with self.assertRaises(TypeError):
            DeferredTraceAppend({"value": object()}, append)
        append.assert_not_called()

    def test_append_failure_propagates_and_latches_finished(self):
        append = mock.Mock(side_effect=OSError("disk full"))
        deferred = DeferredTraceAppend({"event": "plan"}, append)
        with self.assertRaisesRegex(OSError, "disk full"):
            deferred.publish()
        with self.assertRaisesRegex(RuntimeError, "already finished"):
            deferred.publish()
        append.assert_called_once()
