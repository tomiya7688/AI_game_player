"""Session Journalのモデル呼び出し記録を読み取り専用で表示する。

使い方: python -m ai_game_player.model_call_view <session.sqlite3> [--limit 件数]
設計: doc/design/issue-627-model-call-evidence.md
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_game_player.event_journal import EventEnvelope
from ai_game_player.model_call_record import FINISHED_EVENT, STARTED_EVENT

DEFAULT_LIMIT = 20
MAX_LIMIT = 200
_STATE_LABELS = {
    "confirmed": "確認",
    "unconfirmed": "未確認",
    "not_applicable": "対象外",
}


# {
#   "責務": {"ModelCallView": "1回の呼び出しを表示用にまとめる。"},
#   "フィールド": {"request_id": "呼び出しID", "session_id": "Session ID", "snapshot_id": "判断のsnapshot", "status": "結果。終了記録がなければunfinished", "payload": "記録内容"}
# }
@dataclass(frozen=True)
class ModelCallView:
    request_id: str
    session_id: str
    snapshot_id: str | None
    status: str
    payload: Mapping[str, Any]


# {
#   "責務": "Journalを変更せずに直近のモデル呼び出しを読む。",
#   "処理": ["読取り専用で開く", "新しい順にevent種別で絞る", "開始と終了を呼び出しIDで束ねて古い順に返す"],
#   "引数": {"path": "Session Journalのファイル", "limit": "呼び出し件数。1から200"},
#   "戻り値": {"list[ModelCallView]": "直近の呼び出し"},
#   "エラー": {"ValueError": "件数かrecordが不正", "sqlite3.Error": "開けない・読めない"}
# }
def read_model_calls(path: Path, *, limit: int = DEFAULT_LIMIT) -> list[ModelCallView]:
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            "SELECT envelope_json FROM events "
            "WHERE json_extract(envelope_json, '$.event_type') IN (?, ?) "
            "ORDER BY sequence DESC LIMIT ?",
            (STARTED_EVENT, FINISHED_EVENT, limit * 2),
        ).fetchall()
    calls: dict[str, ModelCallView] = {}
    for (encoded,) in reversed(rows):
        event = EventEnvelope.from_dict(json.loads(encoded))
        request_id = str(event.correlation_id)
        finished = event.event_type == FINISHED_EVENT
        calls[request_id] = ModelCallView(
            request_id,
            event.session_id,
            event.snapshot_id,
            str(event.status) if finished else "unfinished",
            event.payload,
        )
    return list(calls.values())[-limit:]


# {
#   "責務": "1つの事実を日本語の短い表記にする。",
#   "処理": ["状態の名前に値か理由を添える"],
#   "引数": {"fact": "state・value・reasonを持つ辞書。無ければNone"},
#   "戻り値": {"str": "表示文字列"}
# }
def _fact_text(fact: Mapping[str, Any] | None) -> str:
    if not fact:
        return "未確認（記録なし）"
    label = _STATE_LABELS.get(str(fact.get("state")), "未確認")
    value = fact.get("value")
    if isinstance(value, (list, tuple)):
        value = ",".join(str(item) for item in value)
    detail = [str(item) for item in (value, fact.get("reason")) if item]
    return f"{label}（{' / '.join(detail)}）" if detail else label


# {
#   "責務": "呼び出し1件を複数行の表示にする。",
#   "処理": ["5つの事実、送信範囲、代替、所要時間を並べる"],
#   "引数": {"view": "呼び出し"},
#   "戻り値": {"str": "表示文字列"}
# }
def format_model_call(view: ModelCallView) -> str:
    payload = view.payload
    configured = payload.get("configured") or {}
    actual = payload.get("actual") or {}
    fallback = payload.get("fallback") or {}
    reasons = ", ".join(
        f"{item.get('manifest_id')}: {item.get('reason')}"
        for item in fallback.get("reasons", ())
    )
    used = {True: "あり", False: "なし"}.get(fallback.get("used"), "未確認")
    return "\n".join(
        (
            f"[{payload.get('call_kind')}] {view.status} "
            f"request={view.request_id} session={view.session_id} "
            f"snapshot={view.snapshot_id}",
            f"  対応可能: {_fact_text(payload.get('supported'))}",
            f"  設定済み: provider={configured.get('provider')} "
            f"model={_fact_text(configured.get('model'))}",
            f"  今回選択: {_fact_text(payload.get('selected'))}",
            f"  読込み確認: {_fact_text(payload.get('load_confirmed'))}",
            f"  実際の呼び出し: {_fact_text(actual.get('call'))} "
            f"model={_fact_text(actual.get('model'))} "
            f"版={_fact_text(actual.get('model_version'))}",
            f"  送信: {payload.get('destination')} / {payload.get('input_format')} / "
            f"{payload.get('sent_scope')}",
            f"  代替: {used} {reasons}".rstrip(),
            f"  所要ms: {payload.get('duration_ms', '未確認')} "
            f"error={payload.get('error_type')}",
        )
    )


# {
#   "責務": "CLIの入口。記録を読み、表示する。",
#   "処理": ["引数を解析する", "読取りに失敗したら型名だけを表示して終了コード1にする"],
#   "引数": {"argv": "引数列。省略でsys.argv"},
#   "戻り値": {"int": "終了コード"}
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="モデル呼び出し記録の表示")
    parser.add_argument("journal", type=Path)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    arguments = parser.parse_args(argv)
    try:
        calls = read_model_calls(arguments.journal, limit=arguments.limit)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"記録を読めません: {type(error).__name__}", file=sys.stderr)
        return 1
    if not calls:
        print("モデル呼び出しの記録はありません")
    for view in calls:
        print(format_model_call(view))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
