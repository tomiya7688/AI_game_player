from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import uuid4

from ai_game_player.experience import ArtifactReference


EVENT_ENVELOPE_SCHEMA_VERSION = 1
SQLITE_JOURNAL_SCHEMA_VERSION = 1
SQLITE_JOURNAL_METADATA_ID = 1
FIRST_EVENT_SEQUENCE = 1
MAX_REFERENCE_BATCH_LIMIT = 100_000
SQLITE_INTEGER_MAX = 9_223_372_036_854_775_807
SQLITE_BUSY_TIMEOUT_MS = 5_000
SQLITE_BUSY_TIMEOUT_SECONDS = SQLITE_BUSY_TIMEOUT_MS / 1_000
# {
#   責務: [_SQLITE_ACCESS_ERROR_CODES: access・resource failureとして扱うSQLite primary result codeを列挙する]
#   処理: [各tupleはPythonのsqlite3 moduleに公開名がない版でも判定できる標準primary code値を保持する]
# }
_SQLITE_ACCESS_ERROR_CODES = (
    ("SQLITE_BUSY", 5),
    ("SQLITE_LOCKED", 6),
    ("SQLITE_READONLY", 8),
    ("SQLITE_IOERR", 10),
    ("SQLITE_FULL", 13),
    ("SQLITE_CANTOPEN", 14),
    ("SQLITE_PERM", 3),
    ("SQLITE_AUTH", 23),
    ("SQLITE_NOMEM", 7),
    ("SQLITE_PROTOCOL", 15),
)
_ENVELOPE_FIELDS = frozenset({
    "schema_version", "event_id", "session_id", "sequence", "timestamp_utc",
    "monotonic_ns", "monotonic_epoch_id", "event_type", "status", "frame_id", "turn_id",
    "snapshot_id", "correlation_id", "payload", "artifact_refs",
})
# {
#   責務: [_UTC_TIMESTAMP_PATTERN: v1 EventEnvelopeで受け付けるUTC timestampの文字列表現を制限する]
#   処理: [月を01-12・日を01-31・時刻を24時間表記にし、任意小数部と大文字Zを続ける文字列だけを一致させる]
# }
_UTC_TIMESTAMP_PATTERN = re.compile(
    r"(?!0000-)(?:(?:[0-9]{2}(?:0[48]|[2468][048]|[13579][26])"
    r"|(?:[02468][048]|[13579][26])00)-02-29|[0-9]{4}-(?:"
    r"(?:01|03|05|07|08|10|12)-(?:0[1-9]|[12][0-9]|3[01])"
    r"|(?:04|06|09|11)-(?:0[1-9]|[12][0-9]|30)|02-(?:0[1-9]|1[0-9]|2[0-8])))"
    r"T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?Z(?![\s\S])"
)
# {
#   責務: [_JOURNAL_METADATA_TABLE_SQL: Journalの単一Session metadataを制約付きで保存するtable定義]
#   処理: [singleton_id・schema version・session ID・commit済みsequence高水位のcolumnと値域制約を定義する]
# }
_JOURNAL_METADATA_TABLE_SQL = (
    f"CREATE TABLE journal_metadata ("
    f"singleton_id INTEGER PRIMARY KEY CHECK(singleton_id={SQLITE_JOURNAL_METADATA_ID}), "
    "journal_schema_version INTEGER NOT NULL, "
    "session_id TEXT NOT NULL, "
    "last_committed_sequence INTEGER NOT NULL CHECK(last_committed_sequence>=0))"
)
# {
#   責務: [_EVENTS_TABLE_SQL: Journal eventを連番順に保持するtable定義]
#   処理: [sequenceをprimary key、event_idをunique、JSON envelopeを必須columnとして定義する]
# }
_EVENTS_TABLE_SQL = (
    "CREATE TABLE events ("
    "sequence INTEGER PRIMARY KEY, "
    "event_id TEXT NOT NULL UNIQUE, "
    "envelope_json TEXT NOT NULL)"
)


# {
#   責務: [EventJournalError: SQLite Event Journalの操作が完了しなかったことを呼び出し元へ伝える]
# }
class EventJournalError(RuntimeError):
    """Base error for session event journal operations."""


# {
#   責務: [EventJournalCorruptionError: 保存済みJournalが定義済みschemaまたはevent contractに違反したことを示す]
# }
class EventJournalCorruptionError(EventJournalError):
    """The journal contains a complete record that violates the v1 contract."""


# {
#   責務: [EventJournalClosedError: close後または接続消失後のJournal操作を拒否したことを示す]
# }
class EventJournalClosedError(EventJournalError):
    """An operation was attempted after the journal was closed."""


@dataclass(frozen=True)
# {
#   責務: [EventEnvelope: 1 Session内の事実をschema version・連番・時刻・関連ID・payload・artifact参照と一緒に表す]
#   フィールド: [session_id/sequence: Session識別子と1から始まる連続番号, timestamp_utc: UTC時刻, monotonic_ns/monotonic_epoch_id: epoch内の経過時刻と比較可能範囲の識別子, payload/artifact_refs: 不変JSON値（小数tokenはDecimalで精度を保持）と別保存artifactへの参照]
# }
class EventEnvelope:
    schema_version: int
    event_id: str
    session_id: str
    sequence: int
    timestamp_utc: str
    monotonic_ns: int
    monotonic_epoch_id: str
    event_type: str
    status: str | None = None
    frame_id: str | None = None
    turn_id: str | None = None
    snapshot_id: str | None = None
    correlation_id: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)
    artifact_refs: tuple[ArtifactReference, ...] = ()

    # {
    #   責務: [__post_init__: Envelopeを永続化する前にschema・識別子・時刻・JSON payload・artifact参照を検証する]
    #   処理: [integer-valued numberをintへ正規化し、小数Decimalの精度を保ち、UTC・epoch ID・文字列・JSON payload・artifact refsを検証して保持する]
    #   引数: [self: 作成直後のSession event envelope]
    #   戻り値: [なし: 検証成功時は正規化したfieldを保持する]
    #   エラー: [ValueError: version・必須値・UTC時刻・JSON payload・artifact参照がcontractに合わない場合]
    # }
    def __post_init__(self) -> None:
        schema_version = _require_integer(
            self.schema_version,
            "schema_version",
            EVENT_ENVELOPE_SCHEMA_VERSION,
        )
        if schema_version != EVENT_ENVELOPE_SCHEMA_VERSION:
            raise ValueError(f"unsupported event envelope schema version: {self.schema_version}")
        for field_name in ("event_id", "session_id", "event_type"):
            _require_nonempty_text(getattr(self, field_name), field_name)
        sequence = _require_integer(self.sequence, "sequence", FIRST_EVENT_SEQUENCE)
        monotonic_ns = _require_integer(self.monotonic_ns, "monotonic_ns", 0)
        _require_nonempty_text(self.monotonic_epoch_id, "monotonic_epoch_id")
        _validate_utc_timestamp(self.timestamp_utc)
        for field_name in ("status", "frame_id", "turn_id", "snapshot_id", "correlation_id"):
            _require_optional_text(getattr(self, field_name), field_name)
        if not isinstance(self.payload, Mapping):
            raise ValueError("payload must be an object")
        normalized_payload = _freeze_json_value(
            _json_compatible_copy(self.payload, "payload", set())
        )
        if not isinstance(self.artifact_refs, (tuple, list)):
            raise ValueError("artifact_refs must be an array")
        if any(not isinstance(reference, ArtifactReference) for reference in self.artifact_refs):
            raise ValueError("artifact_refs must contain ArtifactReference values")
        object.__setattr__(self, "payload", normalized_payload)
        object.__setattr__(self, "artifact_refs", tuple(self.artifact_refs))
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "sequence", sequence)
        object.__setattr__(self, "monotonic_ns", monotonic_ns)

    # {
    #   責務: [to_dict: EventEnvelopeをJSON Journal encoderへ渡すfield名と値の辞書に変換する]
    #   処理: [不変payloadを独立した辞書・配列へ戻し、小数Decimalを保った保存用recordを作る]
    #   引数: [self: JSONへ保存する検証済みevent]
    #   戻り値: [dict[str, Any]: schema fieldをすべて含むrecord。payload内のDecimalを保持し、Journal encoderがJSON数値として正確に出力する]
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "session_id": self.session_id,
            "sequence": self.sequence,
            "timestamp_utc": self.timestamp_utc,
            "monotonic_ns": self.monotonic_ns,
            "monotonic_epoch_id": self.monotonic_epoch_id,
            "event_type": self.event_type,
            "status": self.status,
            "frame_id": self.frame_id,
            "turn_id": self.turn_id,
            "snapshot_id": self.snapshot_id,
            "correlation_id": self.correlation_id,
            "payload": _thaw_json_value(self.payload),
            "artifact_refs": [reference.to_dict() for reference in self.artifact_refs],
        }

    @classmethod
    # {
    #   責務: [from_dict: JSON由来の辞書からcontract検証済みEventEnvelopeを復元する]
    #   処理: [必須field・未知field・artifact配列を確認し、各値とArtifactReferenceを検証してEnvelopeを構築する]
    #   引数: [cls: 生成するEnvelope型, value: JSON parser等が返したevent object]
    #   戻り値: [EventEnvelope: schema version 1に適合する復元済みevent]
    #   エラー: [ValueError: objectのshapeまたはfield値がevent contractに違反する場合]
    # }
    def from_dict(cls, value: Mapping[str, Any]) -> EventEnvelope:
        if not isinstance(value, Mapping):
            raise ValueError("event envelope must be an object")
        if any(not isinstance(field_name, str) for field_name in value):
            raise ValueError("event envelope field names must be strings")
        missing_fields = _ENVELOPE_FIELDS - set(value)
        unknown_fields = set(value) - _ENVELOPE_FIELDS
        if missing_fields:
            raise ValueError(f"event envelope is missing fields: {sorted(missing_fields)}")
        if unknown_fields:
            raise ValueError(f"event envelope contains unknown fields: {sorted(unknown_fields)}")
        artifact_values = value["artifact_refs"]
        if not isinstance(artifact_values, list):
            raise ValueError("artifact_refs must be an array")
        return cls(
            schema_version=_require_integer(value["schema_version"], "schema_version", EVENT_ENVELOPE_SCHEMA_VERSION),
            event_id=_require_nonempty_text(value["event_id"], "event_id"),
            session_id=_require_nonempty_text(value["session_id"], "session_id"),
            sequence=_require_integer(value["sequence"], "sequence", FIRST_EVENT_SEQUENCE),
            timestamp_utc=_require_nonempty_text(value["timestamp_utc"], "timestamp_utc"),
            monotonic_ns=_require_integer(value["monotonic_ns"], "monotonic_ns", 0),
            monotonic_epoch_id=_require_nonempty_text(
                value["monotonic_epoch_id"], "monotonic_epoch_id"
            ),
            event_type=_require_nonempty_text(value["event_type"], "event_type"),
            status=_require_optional_text(value["status"], "status"),
            frame_id=_require_optional_text(value["frame_id"], "frame_id"),
            turn_id=_require_optional_text(value["turn_id"], "turn_id"),
            snapshot_id=_require_optional_text(value["snapshot_id"], "snapshot_id"),
            correlation_id=_require_optional_text(value["correlation_id"], "correlation_id"),
            payload=_require_mapping(value["payload"], "payload"),
            artifact_refs=tuple(
                ArtifactReference.from_dict(_require_mapping(item, "artifact reference"))
                for item in artifact_values
            ),
        )


# {
#   責務: [JournalReferenceBatch: sequence順に読んだ範囲のArtifact参照だけを、読み終えた位置と一緒に返す]
#   フィールド: [last_sequence: 参照の無いeventも含めて読んだ最後のsequence（1件も読まなければ要求したsequence）,
#     refs: 範囲内のArtifact参照（sequence順・event内順）, exhausted: limit未満で読み終えたか（ちょうどlimit件なら、残りが無くてもFalse。次の呼出しの空読みで終端が分かる）]
# }
@dataclass(frozen=True)
class JournalReferenceBatch:
    last_sequence: int
    refs: tuple[ArtifactReference, ...]
    exhausted: bool


# {
#   責務: [EventJournal: 1 SessionのeventをSQLite WALへ連続番号付きで追記し、再open時に既存recordを検証する]
#   フィールド: [_connection: Session databaseとのSQLite接続, _session_id/_next_sequence/_last_committed_sequence: 保存対象Session・次のevent番号・metadata上のcommit済み高水位値, _monotonic_epoch_id: instance内の経過時刻比較範囲, _database_schema_created: 初期化中に新規schemaをcommit済みか, _event_ids: 重複を拒否する既存event ID集合, _lock/_closed/_write_failed: 同一instanceの排他と利用可能状態]
# }
class EventJournal:
    """Single-session append-only SQLite WAL journal with atomic recovery.

    One EventJournal instance owns a session path. A single instance serializes
    concurrent callers; multiple writer instances must not share the same path.
    """

    # {
    #   責務: [__init__: 1 Session専用のSQLite Journalを開き、schema・既存event・WAL modeを検証する]
    #   処理: [symlink entryと参照先databaseの存在を別々に確認し、metadataからSession IDと連番を復旧し、新規schema作成失敗時は今回作成したfileだけを除去する]
    #   引数: [path: Session event databaseの保存先, session_id: 新規databaseに指定するSession ID、既存databaseを開く場合の照合値]
    #   戻り値: [なし: 検証済みSQLite接続と次のevent sequenceをinstanceに保持する]
    #   エラー: [EventJournalError: requested session_idが不正かdatabaseへ接続できない場合, EventJournalCorruptionError: schema・metadata・保存eventが不正な場合]
    # }
    def __init__(self, path: Path, *, session_id: str | None = None) -> None:
        self.path = Path(path)
        database_path_existed = False
        initialization_paths_inspected = False
        database_path_was_dangling_symlink = False
        database_sidecars = (
            Path(f"{self.path}-journal"),
            Path(f"{self.path}-wal"),
            Path(f"{self.path}-shm"),
        )
        database_artifacts = (self.path, *database_sidecars)
        preexisting_database_artifacts: frozenset[Path] = frozenset()
        self._lock = threading.RLock()
        self._closed = False
        self._write_failed = False
        self._reference_guard: (
            Callable[[tuple[ArtifactReference, ...]], None] | None
        ) = None
        self._event_ids: set[str] = set()
        self._monotonic_epoch_id = uuid4().hex
        self._database_schema_created = False
        self._session_id: str | None = None
        self._next_sequence = FIRST_EVENT_SEQUENCE
        self._last_committed_sequence = FIRST_EVENT_SEQUENCE - 1
        self._connection: sqlite3.Connection | None = None
        try:
            database_path_existed = self.path.exists()
            preexisting_database_artifacts = frozenset(
                artifact_path
                for artifact_path in database_artifacts
                if os.path.lexists(artifact_path)
            )
            database_path_was_dangling_symlink = (
                self.path.is_symlink() and not database_path_existed
            )
            initialization_paths_inspected = True
            try:
                self._session_id = _require_optional_text(session_id, "session_id")
            except ValueError as error:
                raise EventJournalError("requested session_id does not satisfy the journal contract") from error
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._connection = sqlite3.connect(
                self.path,
                timeout=SQLITE_BUSY_TIMEOUT_SECONDS,
                check_same_thread=False,
            )
            self._connection.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
            self._connection.execute("PRAGMA synchronous=FULL")
            self._initialize_database(database_path_existed)
            self._recover_existing_records()
            journal_mode = self._connection.execute("PRAGMA journal_mode=WAL").fetchone()
            if journal_mode is None or str(journal_mode[0]).lower() != "wal":
                raise EventJournalError("SQLite could not enable WAL mode for the event journal")
        except EventJournalError:
            self._discard_connection()
            raise
        except sqlite3.DatabaseError as error:
            self._discard_connection()
            if _is_sqlite_access_error(error):
                raise EventJournalError(f"cannot access event journal database: {self.path}") from error
            raise EventJournalCorruptionError(f"event journal database is invalid: {self.path}") from error
        except (IndexError, KeyError, RecursionError, TypeError, ValueError) as error:
            self._discard_connection()
            raise EventJournalCorruptionError(f"event journal metadata is invalid: {self.path}") from error
        except (OSError, sqlite3.Error) as error:
            self._discard_connection()
            raise EventJournalError(f"cannot open event journal database: {self.path}") from error
        except BaseException:
            self._discard_connection()
            raise
        finally:
            if (
                initialization_paths_inspected
                and not database_path_existed
                and not self._database_schema_created
            ):
                self._remove_incomplete_new_database(
                    preexisting_database_artifacts,
                    cleanup_dangling_symlink_target=database_path_was_dangling_symlink,
                )

    @property
    # {
    #   責務: [session_id: Journalが記録するSessionの識別子を返す]
    #   処理: [database metadataから初期化したSession IDを読み出す]
    #   引数: [self: Session Journal]
    #   戻り値: [str: 全event envelopeに使うSession ID]
    #   エラー: [EventJournalError: Session IDが初期化されていない場合]
    # }
    def session_id(self) -> str:
        if self._session_id is None:
            raise EventJournalError("event journal session metadata was not initialized")
        return self._session_id

    @property
    # {
    #   責務: [last_sequence: 最後にcommit済みのevent sequenceを返す]
    #   処理: [次のsequenceから1を引き、event未記録なら0を返す]
    #   引数: [self: Session Journal]
    #   戻り値: [int: commit済みeventの最後の連番。未記録時は0]
    # }
    def last_sequence(self) -> int:
        with self._lock:
            return self._next_sequence - 1

    # {
    #   責務: [append: Session eventにID・UTC/monotonic時刻・連番を割り当て、SQLite transactionで1 recordを永続化する]
    #   処理: [BEGIN前にEnvelope入力とJSON serializationを検証し、event_id指定時は同じevent内容の再送を既存recordへ解決する, best_effortの追記失敗はrollback後に未保存と確認できればJournalを不健全にしない]
    #   引数: [event_type: eventの種類, event_id: 移行再試行で使用する任意の安定ID, status/frame_id/turn_id/snapshot_id/correlation_id: 関連付ける状態とID, payload: 小さなJSON data object, artifact_refs: 大きなdataを別保存した場合の参照, best_effort: 観測専用の記録。失敗は送出するが、後続の必須記録を止めない]
    #   戻り値: [EventEnvelope: 新規commitしたeventまたは同一内容で既にcommit済みのevent]
    #   エラー: [EventJournalClosedError: Journalがclose済みの場合, EventJournalError: 入力contract違反・event ID内容衝突・transaction失敗の場合]
    # }
    def append(
        self,
        event_type: str,
        *,
        event_id: str | None = None,
        status: str | None = None,
        frame_id: str | None = None,
        turn_id: str | None = None,
        snapshot_id: str | None = None,
        correlation_id: str | None = None,
        payload: Mapping[str, Any] | None = None,
        artifact_refs: tuple[ArtifactReference, ...] = (),
        best_effort: bool = False,
    ) -> EventEnvelope:
        with self._lock:
            self._ensure_writable()
            guard = self._reference_guard
            if guard is not None and artifact_refs:
                # 参照付きappendだけをRetention側のgateで検査する（例外ならappendしない）
                guard(tuple(artifact_refs))
            try:
                if event_id is not None:
                    _require_nonempty_text(event_id, "event_id")
                    try:
                        existing_event = self._read_event_by_id(event_id)
                    except sqlite3.Error as error:
                        self._write_failed = True
                        raise EventJournalError(
                            "event journal retry lookup failed; reopen to recover"
                        ) from error
                    if existing_event is not None:
                        if not _same_event_content(
                            existing_event,
                            event_type=event_type,
                            status=status,
                            frame_id=frame_id,
                            turn_id=turn_id,
                            snapshot_id=snapshot_id,
                            correlation_id=correlation_id,
                            payload={} if payload is None else payload,
                            artifact_refs=artifact_refs,
                        ):
                            raise EventJournalError(
                                "event_id already belongs to a different event"
                            )
                        return existing_event
                event = EventEnvelope(
                    schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
                    event_id=event_id or uuid4().hex,
                    session_id=self.session_id,
                    sequence=self._next_sequence,
                    timestamp_utc=_current_utc_timestamp(),
                    monotonic_ns=time.monotonic_ns(),
                    monotonic_epoch_id=self._monotonic_epoch_id,
                    event_type=event_type,
                    status=status,
                    frame_id=frame_id,
                    turn_id=turn_id,
                    snapshot_id=snapshot_id,
                    correlation_id=correlation_id,
                    payload={} if payload is None else payload,
                    artifact_refs=artifact_refs,
                )
                if event.event_id in self._event_ids:
                    raise EventJournalError("duplicate event_id generated for journal append")
                encoded_record = _encode_json_record(event.to_dict())
            except (RecursionError, TypeError, ValueError) as error:
                raise EventJournalError("event data does not satisfy the envelope contract") from error
            try:
                connection = self._require_connection()
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "INSERT INTO events(sequence, event_id, envelope_json) VALUES (?, ?, ?)",
                    (event.sequence, event.event_id, encoded_record),
                )
                metadata_update = connection.execute(
                    "UPDATE journal_metadata SET last_committed_sequence=? "
                    "WHERE singleton_id=? AND last_committed_sequence=?",
                    (
                        event.sequence,
                        SQLITE_JOURNAL_METADATA_ID,
                        event.sequence - 1,
                    ),
                )
                if metadata_update.rowcount != 1:
                    raise EventJournalCorruptionError(
                        "journal committed sequence metadata does not match the next event"
                    )
                connection.commit()
            except BaseException as error:
                self._rollback_open_transaction()
                # 観測専用の追記は、何も保存されていないと確認できた場合だけ健全なままにする
                if not (
                    best_effort
                    and isinstance(error, sqlite3.Error)
                    and self._is_unchanged_after_rollback()
                ):
                    self._write_failed = True
                if isinstance(error, sqlite3.Error):
                    raise EventJournalError(
                        "event journal transaction failed; reopen to recover"
                    ) from error
                raise
            self._event_ids.add(event.event_id)
            self._last_committed_sequence = event.sequence
            self._next_sequence += 1
            return event

    # {
    #   "責務": "_is_unchanged_after_rollback: 失敗した追記が何も残していないことを確認する",
    #   "処理": ["transactionが残っていないことと、metadataのcommit済み連番がinstanceの値と同じことを調べる"],
    #   "引数": [],
    #   "戻り値": {"bool": "未保存と確認できた場合だけTrue。調べられない場合はFalse"}
    # }
    def _is_unchanged_after_rollback(self) -> bool:
        try:
            connection = self._require_connection()
            if connection.in_transaction:
                return False
            row = connection.execute(
                "SELECT last_committed_sequence FROM journal_metadata WHERE singleton_id=?",
                (SQLITE_JOURNAL_METADATA_ID,),
            ).fetchone()
        except (EventJournalError, sqlite3.Error):
            return False
        return row is not None and row[0] == self._last_committed_sequence

    # {
    #   責務: [_read_event_by_id: migrationで再送されたevent IDが既に保存済みか確認する]
    #   処理: [event IDをunique keyで検索し、保存済みJSONをv1 Envelopeとして検証して返す]
    #   引数: [event_id: 重複確認するeventの安定識別子]
    #   戻り値: [EventEnvelope: 保存済みevent、未登録の場合はNone]
    #   エラー: [EventJournalCorruptionError: 保存済みrecordがEnvelope契約に違反する場合]
    # }
    def _read_event_by_id(self, event_id: str) -> EventEnvelope | None:
        connection = self._require_connection()
        row = connection.execute(
            "SELECT envelope_json FROM events WHERE event_id=?", (event_id,)
        ).fetchone()
        if row is None:
            return None
        try:
            return EventEnvelope.from_dict(
                json.loads(row[0], parse_float=Decimal)
            )
        except (IndexError, KeyError, RecursionError, TypeError, ValueError) as error:
            raise EventJournalCorruptionError(
                "saved event ID resolves to an invalid envelope"
            ) from error

    # {
    #   責務: [set_reference_guard: artifact参照付きappendの前に呼ぶ検査関数を設定または解除する]
    #   処理: [guardはappendのlock内でartifact_refsが空でない時だけ呼ばれ、例外ならそのappendを拒否する。Noneで解除する]
    #   引数: [guard: 参照tupleを受け取り、拒否するなら例外を送出する関数。Noneなら従来どおり]
    #   戻り値: [なし]
    #   補足: [guardはJournalのlock内で動くため、Journal lockより後に取るlockを取得してはならない]
    # }
    def set_reference_guard(
        self, guard: Callable[[tuple[ArtifactReference, ...]], None] | None
    ) -> None:
        with self._lock:
            self._reference_guard = guard

    # {
    #   責務: [artifact_refs_after: 指定sequenceより後のeventからArtifact参照だけを、有界件数でsequence順に返す]
    #   処理: [lock内の1回のSELECTでlimit件までのenvelopeを読み、既存のEventEnvelope.from_dictで検証して参照だけを集める]
    #   引数: [sequence: この値より大きいsequenceを読む（0以上）, limit: 読むevent数の上限（1〜100,000）]
    #   戻り値: [JournalReferenceBatch: 読んだ最後のsequence・参照・読み切ったか]
    #   エラー: [ValueError: sequence/limitが範囲外, EventJournalClosedError: close済み, EventJournalCorruptionError: 破損行]
    # }
    def artifact_refs_after(
        self, sequence: int, *, limit: int
    ) -> JournalReferenceBatch:
        if type(sequence) is not int or sequence < 0:
            raise ValueError("sequence must be a non-negative integer")
        if type(limit) is not int or not 1 <= limit <= MAX_REFERENCE_BATCH_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_REFERENCE_BATCH_LIMIT}")
        with self._lock:
            connection = self._require_connection()
            try:
                rows = connection.execute(
                    "SELECT sequence, envelope_json FROM events "
                    "WHERE sequence > ? ORDER BY sequence LIMIT ?",
                    (sequence, limit),
                ).fetchall()
            except sqlite3.Error as error:
                raise EventJournalError(
                    "event journal reference read failed"
                ) from error
        references: list[ArtifactReference] = []
        last_sequence = sequence
        for stored_sequence, encoded_event in rows:
            try:
                event = EventEnvelope.from_dict(
                    _require_mapping(
                        json.loads(encoded_event, parse_float=Decimal),
                        "event envelope",
                    )
                )
            except (
                InvalidOperation,
                json.JSONDecodeError,
                RecursionError,
                TypeError,
                ValueError,
            ) as error:
                raise EventJournalCorruptionError(
                    f"invalid event record after sequence {last_sequence}"
                ) from error
            if event.sequence != stored_sequence or stored_sequence <= last_sequence:
                raise EventJournalCorruptionError(
                    f"event sequence is inconsistent after {last_sequence}"
                )
            references.extend(event.artifact_refs)
            last_sequence = stored_sequence
        return JournalReferenceBatch(
            last_sequence, tuple(references), len(rows) < limit
        )

    # {
    #   責務: [flush: commit済みeventを含むWALをfull checkpointしてdatabase本体へ反映する]
    #   処理: [未完transactionをcommitし、busy timeout内にcheckpointが完了したか検証する]
    #   引数: [self: flush対象のSession Journal]
    #   戻り値: [なし: checkpoint完了時に戻る]
    #   エラー: [EventJournalError: Journalが利用不可、SQLite flush失敗、またはcheckpointがbusyの場合]
    # }
    def flush(self) -> None:
        """Flush buffered bytes and request durable storage for the session log."""
        with self._lock:
            self._ensure_writable()
            try:
                connection = self._require_connection()
                connection.commit()
                checkpoint = connection.execute("PRAGMA wal_checkpoint(FULL)").fetchone()
            except sqlite3.Error as error:
                self._write_failed = True
                raise EventJournalError("event journal flush failed; reopen to recover") from error
            if checkpoint is not None and int(checkpoint[0]) != 0:
                raise EventJournalError("event journal WAL checkpoint is busy; committed events remain available")

    # {
    #   責務: [close: Session Journalの接続を閉じ、終了前にWAL checkpointを試みる]
    #   処理: [commit・checkpointを試し、checkpoint失敗も記録して接続を必ず閉じる。再度のcloseは何もしない]
    #   引数: [self: 解放するSession Journal]
    #   戻り値: [なし: 接続を切り離してclosed状態にする]
    #   エラー: [EventJournalError: 接続を閉じてもcheckpointまたはcloseの失敗が残る場合]
    # }
    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            failure: sqlite3.Error | None = None
            connection = self._connection
            if connection is not None:
                try:
                    connection.commit()
                    checkpoint = connection.execute("PRAGMA wal_checkpoint(FULL)").fetchone()
                    if checkpoint is not None and int(checkpoint[0]) != 0:
                        failure = sqlite3.OperationalError("WAL checkpoint is busy")
                except sqlite3.Error as error:
                    failure = error
                    self._write_failed = True
                try:
                    connection.close()
                except sqlite3.Error as error:
                    if failure is None:
                        failure = error
            self._connection = None
            self._closed = True
            if failure is not None:
                raise EventJournalError("event journal close could not checkpoint all data") from failure

    # {
    #   責務: [__enter__: with blockで利用するopen済みSession Journalを返す]
    #   処理: [Journal接続やSession状態を変えずにselfを返す]
    #   引数: [self: with blockへ渡すJournal]
    #   戻り値: [EventJournal: context managerとして利用する同じJournal]
    # }
    def __enter__(self) -> EventJournal:
        return self

    # {
    #   責務: [__exit__: with block終了時にJournalをcloseし、block内の例外を外へ伝える]
    #   処理: [成功・例外のどちらでもcloseを実行し、block内例外があればclose失敗で元の例外を置き換えない]
    #   引数: [self: 解放するSession Journal, exception_type/exception/traceback: block内で発生した例外情報]
    #   戻り値: [bool: 常にFalseを返しblock内例外の伝播を許可する]
    # }
    def __exit__(self, exception_type: Any, exception: Any, traceback: Any) -> bool:
        try:
            self.close()
        except Exception:
            if exception is None:
                raise
        return False

    # {
    #   責務: [_ensure_writable: append/flush前にJournalが書込み可能か確認する]
    #   処理: [closed・write failure・connection lossを順に検査し、不健全なconnectionを使わせない]
    #   引数: [self: 書込み要求を受けたSession Journal]
    #   戻り値: [なし: 書込み可能なら正常終了する]
    #   エラー: [EventJournalClosedError: Journalやconnectionがclose済みの場合, EventJournalError: 前回のwrite failureが残る場合]
    # }
    def _ensure_writable(self) -> None:
        if self._closed:
            raise EventJournalClosedError("event journal is closed")
        if self._write_failed:
            raise EventJournalError("event journal is unhealthy; close and reopen for recovery")
        self._require_connection()

    # {
    #   責務: [_initialize_database: SQLite databaseのschema versionとSession metadataを読み、新規作成または再利用を決める]
    #   処理: [新規作成前から存在するschemaなしfileを拒否し、version 1では正確なtable定義・唯一のmetadata row・schema version・Session ID・commit済み高水位を照合する]
    #   引数: [self: 初期化中のSession Journal, database_path_existed: SQLite接続前にdatabase pathのdirectory entryが存在したか。dangling symlinkも既存entryとして扱う]
    #   戻り値: [なし: 新規schemaを作成するか、既存Session IDをinstanceへ設定する]
    #   エラー: [EventJournalCorruptionError: schema version・table・metadata・requested Session IDが合わない場合]
    # }
    def _initialize_database(self, database_path_existed: bool) -> None:
        connection = self._require_connection()
        database_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if database_version not in (0, SQLITE_JOURNAL_SCHEMA_VERSION):
            raise EventJournalCorruptionError(
                f"unsupported SQLite journal schema version: {database_version}"
            )
        database_objects = tuple(
            (str(row[0]), str(row[1]), None if row[2] is None else str(row[2]))
            for row in connection.execute(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE type IN ('table', 'view', 'trigger', 'index') AND name NOT LIKE 'sqlite_%'"
            )
        )
        if database_version == 0:
            if database_path_existed or database_objects:
                raise EventJournalCorruptionError("unrecognized SQLite database at the event journal path")
            self._create_database_schema()
            return
        expected_schema_objects = {
            ("table", "journal_metadata"): _JOURNAL_METADATA_TABLE_SQL,
            ("table", "events"): _EVENTS_TABLE_SQL,
        }
        actual_schema_objects = {
            (object_type, object_name): sql
            for object_type, object_name, sql in database_objects
        }
        if actual_schema_objects != expected_schema_objects:
            raise EventJournalCorruptionError(
                "SQLite event journal schema objects or table definitions are unexpected"
            )
        metadata_rows = connection.execute(
            "SELECT singleton_id, journal_schema_version, session_id, last_committed_sequence "
            "FROM journal_metadata"
        ).fetchall()
        if (
            len(metadata_rows) != 1
            or metadata_rows[0][0] != SQLITE_JOURNAL_METADATA_ID
            or not isinstance(metadata_rows[0][1], int)
            or metadata_rows[0][1] != SQLITE_JOURNAL_SCHEMA_VERSION
        ):
            raise EventJournalCorruptionError("SQLite event journal metadata is invalid")
        stored_session_id = _require_nonempty_text(metadata_rows[0][2], "session_id")
        stored_last_committed_sequence = metadata_rows[0][3]
        if (
            not isinstance(stored_last_committed_sequence, int)
            or stored_last_committed_sequence < FIRST_EVENT_SEQUENCE - 1
            or stored_last_committed_sequence > SQLITE_INTEGER_MAX
        ):
            raise EventJournalCorruptionError("SQLite event journal committed sequence metadata is invalid")
        if self._session_id is not None and self._session_id != stored_session_id:
            raise EventJournalCorruptionError("journal session_id does not match the requested session")
        self._session_id = stored_session_id
        self._last_committed_sequence = stored_last_committed_sequence

    # {
    #   責務: [_create_database_schema: 空のSQLite databaseへversion 1 metadataとevent tableをtransactionで作成する]
    #   処理: [Session IDとcommit済みsequence高水位0をmetadataへ保存し、event tableと全schemaを1 transactionでcommitする]
    #   引数: [self: schemaを初期化するJournal]
    #   戻り値: [なし: 作成したSession IDをinstanceへ保存する]
    #   エラー: [EventJournalError: schema作成transactionが失敗した場合]
    # }
    def _create_database_schema(self) -> None:
        connection = self._require_connection()
        created_session_id = self._session_id or uuid4().hex
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(_JOURNAL_METADATA_TABLE_SQL)
            connection.execute(_EVENTS_TABLE_SQL)
            connection.execute(
                "INSERT INTO journal_metadata("
                "singleton_id, journal_schema_version, session_id, last_committed_sequence) "
                "VALUES (?, ?, ?, ?)",
                (
                    SQLITE_JOURNAL_METADATA_ID,
                    SQLITE_JOURNAL_SCHEMA_VERSION,
                    created_session_id,
                    FIRST_EVENT_SEQUENCE - 1,
                ),
            )
            connection.execute(f"PRAGMA user_version={SQLITE_JOURNAL_SCHEMA_VERSION}")
            connection.commit()
        except sqlite3.Error as error:
            self._rollback_open_transaction()
            raise EventJournalError("cannot create SQLite event journal schema") from error
        self._session_id = created_session_id
        self._database_schema_created = True

    # {
    #   責務: [_remove_incomplete_new_database: 新規作成に失敗したschemaなしdatabaseと今回生成したSQLite sidecarを除去する]
    #   処理: [初期化前から存在したdatabase entryまたはsidecarを残し、今回生成したfileだけをunlinkし、cleanup errorで初回例外を置き換えない]
    #   引数: [self: schema commit前に初期化が失敗したSession Journal, preexisting_artifacts: 初期化前に存在したdatabase・sidecar path集合, cleanup_dangling_symlink_target: 初期化前に参照先がなかった既存symlinkのtargetを今回生成分として除去するか]
    #   戻り値: [なし: 作成途中のSQLite fileが残らない状態を試みる]
    # }
    def _remove_incomplete_new_database(
        self,
        preexisting_artifacts: frozenset[Path],
        *,
        cleanup_dangling_symlink_target: bool = False,
    ) -> None:
        if cleanup_dangling_symlink_target:
            try:
                self.path.resolve(strict=False).unlink(missing_ok=True)
            except (OSError, RuntimeError, ValueError):
                pass
        database_artifacts = (
            self.path,
            Path(f"{self.path}-journal"),
            Path(f"{self.path}-wal"),
            Path(f"{self.path}-shm"),
        )
        for artifact_path in database_artifacts:
            if artifact_path in preexisting_artifacts:
                continue
            try:
                artifact_path.unlink(missing_ok=True)
            except (OSError, ValueError):
                continue

    # {
    #   責務: [_recover_existing_records: 保存済みeventを全件検証して連番・Session・一意IDの復旧状態を作る]
    #   処理: [SQLite TEXT storageと重複propertyのないJSONを確認し、sequence・session・event ID・epoch内monotonic順とmetadata高水位を照合して次のsequenceを決める]
    #   引数: [self: 保存済みrecordsを検査するJournal]
    #   戻り値: [なし: event ID集合とnext sequenceをinstanceへ保存する]
    #   エラー: [EventJournalCorruptionError: JSON・Envelope・sequence・session ID・event ID・epoch内monotonic順・metadata高水位のいずれかが不正な場合]
    # }
    def _recover_existing_records(self) -> None:
        connection = self._require_connection()
        expected_sequence = FIRST_EVENT_SEQUENCE
        journal_session_id = self.session_id
        previous_monotonic_ns_by_epoch: dict[str, int] = {}
        for stored_sequence, stored_event_id, encoded_event, envelope_storage_class in connection.execute(
            "SELECT sequence, event_id, envelope_json, typeof(envelope_json) "
            "FROM events ORDER BY sequence"
        ):
            if envelope_storage_class != "text":
                raise EventJournalCorruptionError(
                    f"event envelope at sequence {expected_sequence} is not stored as SQLite TEXT"
                )
            try:
                event = EventEnvelope.from_dict(_require_mapping(
                    json.loads(
                        encoded_event,
                        object_pairs_hook=_reject_duplicate_json_members,
                        parse_float=Decimal,
                    ),
                    "event envelope",
                ))
            except (
                InvalidOperation,
                json.JSONDecodeError,
                RecursionError,
                TypeError,
                ValueError,
            ) as error:
                raise EventJournalCorruptionError(
                    f"invalid complete event record at sequence {expected_sequence}"
                ) from error
            if event.sequence != expected_sequence or int(stored_sequence) != expected_sequence:
                raise EventJournalCorruptionError(
                    f"event sequence must be contiguous at {expected_sequence}"
                )
            if event.session_id != journal_session_id:
                raise EventJournalCorruptionError("event session_id does not match journal metadata")
            previous_monotonic_ns = previous_monotonic_ns_by_epoch.get(event.monotonic_epoch_id)
            if previous_monotonic_ns is not None and event.monotonic_ns < previous_monotonic_ns:
                raise EventJournalCorruptionError(
                    f"monotonic_ns decreases within epoch at sequence {expected_sequence}"
                )
            if event.event_id != stored_event_id or event.event_id in self._event_ids:
                raise EventJournalCorruptionError(
                    f"event_id does not match its index or is duplicated at sequence {expected_sequence}"
                )
            self._event_ids.add(event.event_id)
            previous_monotonic_ns_by_epoch[event.monotonic_epoch_id] = event.monotonic_ns
            expected_sequence += 1
        recovered_last_sequence = expected_sequence - 1
        if recovered_last_sequence != self._last_committed_sequence:
            raise EventJournalCorruptionError(
                "journal committed sequence metadata does not match the stored events"
            )
        self._next_sequence = expected_sequence

    # {
    #   責務: [_require_connection: SQLiteへ操作を渡す前にopen connectionを取得する]
    #   処理: [instanceが保持するconnectionの有無を調べ、未接続ならclosed errorを返す]
    #   引数: [self: database connectionを要求するJournal]
    #   戻り値: [sqlite3.Connection: SQLを実行できるopen connection]
    #   エラー: [EventJournalClosedError: connectionが未作成またはclose済みの場合]
    # }
    def _require_connection(self) -> sqlite3.Connection:
        if self._connection is None:
            raise EventJournalClosedError("event journal database is not open")
        return self._connection

    # {
    #   責務: [_rollback_open_transaction: 失敗したSQLite書込みtransactionの未commit変更を破棄する]
    #   処理: [接続が残っていればrollbackし、rollback自体のSQLite errorは元の失敗処理を妨げないよう無視する]
    #   引数: [self: transactionを巻き戻すSession Journal]
    #   戻り値: [なし]
    # }
    def _rollback_open_transaction(self) -> None:
        if self._connection is None:
            return
        try:
            self._connection.rollback()
        except sqlite3.Error:
            return

    # {
    #   責務: [_discard_connection: 初期化に失敗したJournalからSQLite connectionを切り離す]
    #   処理: [接続があればcloseを試し、close errorの有無にかかわらずinstance参照をNoneにする]
    #   引数: [self: 初期化を中止するSession Journal]
    #   戻り値: [なし]
    # }
    def _discard_connection(self) -> None:
        if self._connection is None:
            return
        try:
            self._connection.close()
        except sqlite3.Error:
            pass
        self._connection = None


# {
#   責務: [_same_event_content: retry eventが保存済みevent IDと同じ内容か検証する]
#   処理: [保存済み時刻・sequence・session IDを保ったcandidate Envelopeを作り、event payloadと関連fieldを比較する]
#   引数: [existing: Journalから復元したevent, event_type/status/frame_id/turn_id/snapshot_id/correlation_id/payload/artifact_refs: retry要求の内容]
#   戻り値: [bool: event ID以外の内容が一致する場合はTrue]
# }
def _same_event_content(
    existing: EventEnvelope,
    *,
    event_type: str,
    status: str | None,
    frame_id: str | None,
    turn_id: str | None,
    snapshot_id: str | None,
    correlation_id: str | None,
    payload: Mapping[str, Any],
    artifact_refs: tuple[ArtifactReference, ...],
) -> bool:
    candidate = EventEnvelope(
        schema_version=existing.schema_version,
        event_id=existing.event_id,
        session_id=existing.session_id,
        sequence=existing.sequence,
        timestamp_utc=existing.timestamp_utc,
        monotonic_ns=existing.monotonic_ns,
        monotonic_epoch_id=existing.monotonic_epoch_id,
        event_type=event_type,
        status=status,
        frame_id=frame_id,
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        correlation_id=correlation_id,
        payload=payload,
        artifact_refs=artifact_refs,
    )
    return _encode_json_record(candidate.to_dict(), sort_keys=True) == _encode_json_record(
        existing.to_dict(), sort_keys=True
    )


# {
#   責務: [_encode_json_record: EventEnvelope recordをJSON textへ符号化する]
#   処理: [compactなJSON数値表現を作り、必要ならnested object key順を正規化し、Decimal精度を保ってNaN/Infinityを拒否する]
#   引数: [record: schema検証済みeventを表すmapping, sort_keys: trueならkey順に依存しないretry比較を行う]
#   戻り値: [str: SQLite envelope_json columnへ保存するJSON text]
#   エラー: [ValueError: JSONにできない値または非有限数が含まれる場合]
# }
def _encode_json_record(record: Mapping[str, Any], *, sort_keys: bool = False) -> str:
    if sort_keys:
        record = _sort_json_mapping_keys(record)
    return _encode_json_value(record)


# {
#   責務: [_sort_json_mapping_keys: object key順に依存しないJSON比較用mappingを作る]
#   処理: [nested mappingをkey名で並べ、listの順序とscalar値は保持する]
#   引数: [value: key順比較するJSON mapping]
#   戻り値: [dict[str, Any]: key順が正規化されたmapping]
# }
def _sort_json_mapping_keys(value: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: _sort_json_value(item)
        for key, item in sorted(value.items(), key=lambda pair: pair[0])
    }


# {
#   責務: [_sort_json_value: JSON値のnested object key順を再帰的に正規化する]
#   処理: [mappingだけを再帰的にkey順化し、array順序とscalar値を変えない]
#   引数: [value: 正規化対象のJSON値]
#   戻り値: [Any: mapping key順が安定したJSON互換値]
# }
def _sort_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return _sort_json_mapping_keys(value)
    if isinstance(value, list):
        return [_sort_json_value(item) for item in value]
    return value


# {
#   責務: [_encode_json_value: JSON互換値を数値精度を保ったJSON token列へ変換する]
#   処理: [文字列を標準encoderでescapeし、finiteなfloatとDecimalをJSON数値として出力し、mappingと配列を再帰的に連結する]
#   引数: [value: EventEnvelope内のJSON互換primitive・mapping・配列]
#   戻り値: [str: valueを表すcompactなJSON text]
#   エラー: [TypeError: JSONに対応しない型の場合, ValueError: 非有限数または不正なJSON数値の場合]
# }
def _encode_json_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return json.dumps(value, ensure_ascii=True, allow_nan=False)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("JSON numbers must be finite")
        return str(value)
    if isinstance(value, Mapping):
        encoded_members = (
            f"{_encode_json_value(key)}:{_encode_json_value(nested_value)}"
            for key, nested_value in value.items()
        )
        return "{" + ",".join(encoded_members) + "}"
    if isinstance(value, (list, tuple)):
        encoded_items = (_encode_json_value(item) for item in value)
        return "[" + ",".join(encoded_items) + "]"
    raise TypeError(f"value of type {type(value).__name__} is not JSON serializable")


# {
#   責務: [_is_sqlite_access_error: database errorをアクセス失敗と保存record破損に分類する]
#   処理: [SQLite result codeのresource/access失敗を判定し、古いPythonでは既知のOperationalError文言へfallbackする]
#   引数: [error: 初期化または接続で発生したSQLite database error]
#   戻り値: [bool: database access由来ならTrue、それ以外ならFalse]
# }
def _is_sqlite_access_error(error: sqlite3.DatabaseError) -> bool:
    sqlite_error_code = getattr(error, "sqlite_errorcode", None)
    if isinstance(sqlite_error_code, int):
        primary_error_code = sqlite_error_code & 0xFF
        access_error_codes = {
            getattr(sqlite3, error_name, fallback_code)
            for error_name, fallback_code in _SQLITE_ACCESS_ERROR_CODES
        }
        return primary_error_code in access_error_codes
    if not isinstance(error, sqlite3.OperationalError):
        return False
    message = str(error).lower()
    return any(
        marker in message
        for marker in (
            "unable to open database file",
            "database is locked",
            "database is busy",
            "database schema is locked",
            "database table is locked",
            "readonly database",
            "disk i/o error",
            "permission denied",
            "database or disk is full",
            "out of memory",
        )
    )


# {
#   責務: [_freeze_json_value: 検証済みJSON containerをEventEnvelopeから変更できない形にする]
#   処理: [mappingをread-only proxyへ、配列をtupleへ再帰変換し、string・number・bool・nullをそのまま保持する]
#   引数: [value: _json_compatible_copyで検証したJSON値とDecimal]
#   戻り値: [Any: 外部参照から変更できないmapping・tuple・数値・primitive]
# }
def _freeze_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_json_value(nested) for key, nested in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_json_value(nested) for nested in value)
    return value


# {
#   責務: [_thaw_json_value: 不変EventEnvelope payloadからJSON encoder向けの独立containerを作る]
#   処理: [read-only mappingをdictへ、tupleをlistへ再帰変換し、Decimalを含むEventEnvelopeの保持値を共有しない]
#   引数: [value: EventEnvelopeが保持する凍結済みJSON値]
#   戻り値: [Any: 呼び出し側が変更できるdict・list・JSON primitive・Decimalの独立値]
# }
def _thaw_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw_json_value(nested) for key, nested in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json_value(nested) for nested in value]
    return value


# {
#   責務: [_current_utc_timestamp: 新しいeventへ保存するUTC時刻を固定形式で作る]
#   処理: [現在時刻をUTCへ変換し、microsecond精度のISO-8601文字列末尾をZにする]
#   引数: []
#   戻り値: [str: timezoneをZで表したISO-8601 UTC timestamp]
# }
def _current_utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


# {
#   責務: [_reject_duplicate_json_members: JSON object内で重複したproperty名を拒否する]
#   処理: [json.loadsのobject_pairs_hookとして各objectのkeyを確認し、重複keyでValueErrorを送出する]
#   引数: [member_pairs: JSON parserが読み取ったproperty name/valueの順序付き組]
#   戻り値: [dict[str, Any]: 重複がないobjectの辞書]
#   エラー: [ValueError: 同じJSON objectに同名propertyが複数ある場合]
# }
def _reject_duplicate_json_members(member_pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    decoded_object: dict[str, Any] = {}
    for member_name, member_value in member_pairs:
        if member_name in decoded_object:
            raise ValueError(f"JSON object contains duplicate member: {member_name}")
        decoded_object[member_name] = member_value
    return decoded_object


# {
#   責務: [_validate_utc_timestamp: Envelope timestampがtimezone付きUTC時刻か検証する]
#   処理: [v1で許可する年月日T時分秒[小数]Z形式だけを受け付け、日付としてparseする]
#   引数: [value: event envelopeのtimestamp_utc field]
#   戻り値: [なし: UTC timestampとして受理できる場合に戻る]
#   エラー: [ValueError: 空文字・不正なISO-8601値・timezoneなし・UTC以外のoffsetの場合]
# }
def _validate_utc_timestamp(value: str) -> None:
    _require_nonempty_text(value, "timestamp_utc")
    if _UTC_TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise ValueError("timestamp_utc must use the v1 UTC date-time format ending in Z")
    try:
        timestamp = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as error:
        raise ValueError("timestamp_utc must be an ISO-8601 timestamp") from error
    if timestamp.tzinfo is None or timestamp.utcoffset() != timedelta(0):
        raise ValueError("timestamp_utc must include the UTC timezone")


# {
#   責務: [_require_integer: event fieldがboolではなくSQLite整数範囲内か検証する]
#   処理: [JSON Schemaの整数定義に合わせ、有限な整数値float・Decimalを精度を落とさずintへ変換する]
#   引数: [value: 検証対象field値, field_name: error messageに表示するfield名, minimum: 許可する最小値]
#   戻り値: [int: 検証済み整数]
#   エラー: [ValueError: bool・非整数・minimum未満・SQLite整数上限超過の場合]
# }
def _require_integer(value: Any, field_name: str, minimum: int) -> int:
    is_integer_value = isinstance(value, int) or (
        isinstance(value, float) and math.isfinite(value) and value.is_integer()
    ) or (
        isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value()
    )
    if (
        isinstance(value, bool)
        or not is_integer_value
        or value < minimum
        or value > SQLITE_INTEGER_MAX
    ):
        raise ValueError(
            f"{field_name} must be an integer between {minimum} and {SQLITE_INTEGER_MAX}"
        )
    return int(value)


# {
#   責務: [_require_nonempty_text: 必須event fieldが空白だけではない文字列か検証する]
#   処理: [str型とstrip後の非空状態を確認し、元の文字列を保持する]
#   引数: [value: 検証対象field値, field_name: error messageに表示するfield名]
#   戻り値: [str: 空白だけではない検証済み文字列]
#   エラー: [ValueError: 文字列以外または空白のみの場合]
# }
def _require_nonempty_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be non-empty text")
    return value


# {
#   責務: [_require_optional_text: 任意event fieldをNoneまたは非空文字列に制限する]
#   処理: [Noneは未指定値としてそのまま許可し、それ以外は必須文字列検証へ渡す]
#   引数: [value: 検証対象field値, field_name: error messageに表示するfield名]
#   戻り値: [str | None: 未指定のNoneまたは検証済み文字列]
#   エラー: [ValueError: Noneでも文字列でもない値、または空白だけの文字列の場合]
# }
def _require_optional_text(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    return _require_nonempty_text(value, field_name)


# {
#   責務: [_require_mapping: event objectがmapping型か検証する]
#   処理: [Mapping contractを満たすことを確認し、値を変換せず返す]
#   引数: [value: JSON decode等で得たobject, field_name: error messageに表示するfield名]
#   戻り値: [Mapping[str, Any]: object fieldの参照用mapping]
#   エラー: [ValueError: objectがmapping型ではない場合]
# }
def _require_mapping(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} must be an object")
    return value


# {
#   責務: [_json_compatible_copy: payloadをJSON保存可能な独立containerへ複製して不正値を拒否する]
#   処理: [builtin JSON primitiveだけを受け付け、finiteなDecimalは精度を保って保持し、文字列key・list/tuple・mappingを再帰copyして循環参照を拒否する]
#   引数: [value: payload内の検証対象値, field_name: error位置を示すJSON field path, active_container_ids: 再帰経路上のcontainer ID集合]
#   戻り値: [Any: JSON primitive・Decimal・dict・listから成る独立コピー]
#   エラー: [ValueError: 非有限数・非文字列key・循環参照・未対応型を含む場合]
# }
def _json_compatible_copy(value: Any, field_name: str, active_container_ids: set[int]) -> Any:
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError(f"{field_name} must contain only finite numbers")
        return value
    if type(value) is Decimal:
        if not value.is_finite():
            raise ValueError(f"{field_name} must contain only finite numbers")
        return value
    if isinstance(value, Mapping):
        container_id = id(value)
        if container_id in active_container_ids:
            raise ValueError(f"{field_name} must not contain circular references")
        active_container_ids.add(container_id)
        try:
            copied_mapping: dict[str, Any] = {}
            for key, nested_value in value.items():
                if not isinstance(key, str):
                    raise ValueError(f"{field_name} object keys must be strings")
                copied_mapping[key] = _json_compatible_copy(
                    nested_value,
                    f"{field_name}.{key}",
                    active_container_ids,
                )
        finally:
            active_container_ids.remove(container_id)
        return copied_mapping
    if isinstance(value, (list, tuple)):
        container_id = id(value)
        if container_id in active_container_ids:
            raise ValueError(f"{field_name} must not contain circular references")
        active_container_ids.add(container_id)
        try:
            return [
                _json_compatible_copy(nested_value, f"{field_name}[{index}]", active_container_ids)
                for index, nested_value in enumerate(value)
            ]
        finally:
            active_container_ids.remove(container_id)
    raise ValueError(f"{field_name} contains a value that is not JSON serializable")
