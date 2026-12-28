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
#   "処理": ["読取り専用で開く", "開始sequenceの新しい順に呼び出しIDを選ぶ", "開始と終了を束ねて開始順の古い順に返す"],
#   "引数": {"path": "Session Journalのファイル", "limit": "呼び出し件数。1から200"},
#   "戻り値": {"list[ModelCallView]": "直近の呼び出し"},
#   "エラー": {"ValueError": "件数かrecordが不正", "sqlite3.Error": "開けない・読めない"}
# }
def read_model_calls(path: Path, *, limit: int = DEFAULT_LIMIT) -> list[ModelCallView]:
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        # 呼び出し順は開始（最初のevent）のsequenceで決め、件数で変わらないようにする
        ids = [
            row[0]
            for row in connection.execute(
                "SELECT json_extract(envelope_json, '$.correlation_id') AS call "
                "FROM events "
                "WHERE json_extract(envelope_json, '$.event_type') IN (?, ?) "
                "GROUP BY call ORDER BY MIN(sequence) DESC LIMIT ?",
                (STARTED_EVENT, FINISHED_EVENT, limit),
            )
        ]
        # 呼出しIDの一覧はJSON文字列1つのパラメータにし、SQL文字列は固定のまま保つ
        rows = connection.execute(
            "SELECT envelope_json FROM events "
            "WHERE json_extract(envelope_json, '$.event_type') IN (?, ?) "
            "AND json_extract(envelope_json, '$.correlation_id') "
            "IN (SELECT value FROM json_each(?)) ORDER BY sequence",
            (STARTED_EVENT, FINISHED_EVENT, json.dumps(ids)),
        ).fetchall()
    calls: dict[str, ModelCallView] = {}
    for (encoded,) in rows:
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
    return list(calls.values())


# {
#   "責務": "1つの事実を日本語の短い表記にする。",
#   "処理": ["状態の名前に値か理由を添える"],
#   "引数": {"value": "state・value・reasonを持つ辞書。無ければNone"},
#   "戻り値": {"str": "表示文字列"}
# }
def _fact_text(value: object) -> str:
    fact = _mapping(value)
    if not fact:
        return "未確認（記録なし）"
    label = _STATE_LABELS.get(str(fact.get("state")), "未確認")
    value = fact.get("value")
    if isinstance(value, (list, tuple)):
        value = ",".join(str(item) for item in value)
    detail = [str(item) for item in (value, fact.get("reason")) if item]
    return f"{label}（{' / '.join(detail)}）" if detail else label


# {
#   "責務": "値が辞書か欠落であることを確かめる。",
#   "処理": ["欠落は空の辞書にする", "辞書でなければ失敗にする"],
#   "引数": {"value": "payloadの値"},
#   "戻り値": {"Mapping": "辞書"}
# }
def _mapping(value: object) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("invalid model call payload")
    return value


# {
#   "責務": "呼び出し1件を複数行の表示にする。",
#   "処理": ["5つの事実、送信範囲、代替、所要時間を並べる"],
#   "引数": {"view": "呼び出し"},
#   "戻り値": {"str": "表示文字列"}
# }
def format_model_call(view: ModelCallView) -> str:
    payload = view.payload
    configured = _mapping(payload.get("configured"))
    actual = _mapping(payload.get("actual"))
    fallback = _mapping(payload.get("fallback"))
    items = fallback.get("reasons") or ()
    if not isinstance(items, (list, tuple)):
        raise ValueError("invalid model call payload")
    reasons = ", ".join(
        f"{item.get('manifest_id')}: {item.get('reason')}"
        for item in map(_mapping, items)
    )
    model = _mapping(configured.get("model"))
    actual_model = actual.get("model")
    version = actual.get("model_version")
    # 終了記録がなくても、モデルを使わない分類は確定している
    if not actual and model.get("state") == "not_applicable":
        actual_model = version = model
    used = {True: "あり", False: "なし"}.get(fallback.get("used"), "未確認")
    return "\n".join(
        (
            f"[{payload.get('call_kind')}] {view.status} "
            f"request={view.request_id} session={view.session_id} "
            f"snapshot={view.snapshot_id}",
            f"  対応可能: {_fact_text(payload.get('supported'))}",
            f"  設定済み: 設定名={configured.get('requested_provider') or '未確認'} "
            f"実装={configured.get('provider')} model={_fact_text(model)}",
            f"  今回選択: {_fact_text(payload.get('selected'))}",
            f"  読込み確認: {_fact_text(payload.get('load_confirmed'))}",
            f"  実際の呼び出し: {_fact_text(actual.get('call'))} "
            f"model={_fact_text(actual_model)} 版={_fact_text(version)}",
            f"  送信（設定上の範囲）: {payload.get('destination')} / {payload.get('input_format')} / "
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
        texts = [format_model_call(view) for view in calls]
    except (OSError, sqlite3.Error, TypeError, ValueError) as error:
        print(f"記録を読めません: {type(error).__name__}", file=sys.stderr)
        return 1
    if not texts:
        print("モデル呼び出しの記録はありません")
    for text in texts:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
