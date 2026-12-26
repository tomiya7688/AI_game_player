"""Route session resource traces to the pipeline log or journal."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


# {
#   "責務": {"PipelineResourceTrace": "Resource TraceをPipelineのruntime logかevent journalへ書く"},
#   "フィールド": {"_pipeline": "出力先を持つPipeline（属性は書込時に解決する）"}
# }
class PipelineResourceTrace:
    # {
    #   "責務": "出力先を持つPipelineを保持する。",
    #   "処理": ["参照だけを保持する"],
    #   "引数": {"pipeline": "Session Pipeline"},
    #   "戻り値": []
    # }
    def __init__(self, pipeline: Any) -> None:
        self._pipeline = pipeline

    # {
    #   "責務": "payload（ID・量・状態・時間・例外型名のみ）を1件記録する",
    #   "処理": ["runtime logがあれば書き、なければevent journalへ追記する"],
    #   "引数": {"event": "event名", "payload": "JSON化できる値"},
    #   "戻り値": []
    # }
    def record(self, event: str, payload: Mapping[str, Any]) -> None:
        runtime_log = getattr(self._pipeline, "runtime_log", None)
        if runtime_log is not None:
            runtime_log.write(event, "", payload)
            return
        journal = getattr(self._pipeline, "event_journal", None)
        if journal is not None:
            journal.append(
                "runtime.log",
                status="ok",
                payload={
                    "legacy_record": {
                        "event": event,
                        "message": "",
                        "context": dict(payload),
                    }
                },
            )
