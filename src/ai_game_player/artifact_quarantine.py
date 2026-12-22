"""壊れた未索引Artifact objectを削除せず、隔離先へ移すための仕組み（record→rename→回復）。"""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from ai_game_player.atomic_json import stage_json_write
from ai_game_player.bounded_file import read_regular_file
from ai_game_player.retention_index import RetentionIndexError
from ai_game_player.retention_root_lock import is_junction, require_plain_directory

QUARANTINE_DIRECTORY_NAME: Final = ".orphan-quarantine"
QUARANTINE_SCHEMA_VERSION: Final = 1
MAX_QUARANTINE_RECORD_BYTES: Final = 16 * 1024
MAX_QUARANTINE_RECORDS: Final = 1_000
MAX_QUARANTINE_PER_RUN: Final = 100

STATE_PENDING: Final = "pending"
STATE_QUARANTINED: Final = "quarantined"
_STATES = frozenset({STATE_PENDING, STATE_QUARANTINED})

# 検査だけで確定する破損だけを隔離対象にする。payloadのハッシュ不一致や一時的なI/O失敗は含めない（設計書参照）。
QUARANTINE_REASONS: Final = frozenset(
    {"metadata_invalid", "digest_mismatch", "size_mismatch", "unexpected_contents"}
)
_RECORD_FILE = re.compile(r"^([0-9a-f]{32})\.json$")
_ID = re.compile(r"^[0-9a-f]{32}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SOURCE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{64}$")
_FIELDS = frozenset(
    {
        "schema_version",
        "id",
        "sha256",
        "source",
        "size_bytes",
        "reason",
        "state",
        "created_at_ms",
        "quarantined_at_ms",
    }
)


# {
#   "責務": "隔離recordが破損していることを表す例外",
#   "フィールド": []
# }
class QuarantineRecordError(RetentionIndexError):
    """隔離recordが破損している。隔離先を信用できないためfail-closedにする。"""


# {
#   "責務": "1件の隔離の意図と状態を表す不変recordを保持する",
#   "フィールド": {
#     "id": "32桁hex（隔離先directory名と同じ）",
#     "sha256": "隔離したobjectのdigest",
#     "source": "元の位置（shard/digest）",
#     "size_bytes": "移動前のfile合計byte",
#     "reason": "隔離理由",
#     "state": "pendingまたはquarantined",
#     "created_at_ms": "record作成時刻",
#     "quarantined_at_ms": "移動完了時刻（quarantinedのみ）"
#   },
#   "エラー": "契約外の値はQuarantineRecordError"
# }
@dataclass(frozen=True)
class QuarantineRecord:
    id: str
    sha256: str
    source: str
    size_bytes: int
    reason: str
    state: str
    created_at_ms: int
    quarantined_at_ms: int | None = None

    # {
    #   責務: [__post_init__: 契約外の値を持つrecordを生成時点で拒否する]
    #   処理: [ID・digest・source形式・byte数・理由・状態・時刻を検査する]
    #   引数: [なし]
    #   戻り値: [なし]
    #   エラー: [QuarantineRecordError: いずれかが契約外]
    # }
    def __post_init__(self) -> None:
        _require(_ID.fullmatch(self.id) is not None, "id")
        _require(_SHA256.fullmatch(self.sha256) is not None, "sha256")
        _require(_SOURCE.fullmatch(self.source) is not None, "source")
        _require(type(self.size_bytes) is int and self.size_bytes >= 0, "size_bytes")
        _require(self.reason in QUARANTINE_REASONS, "reason")
        _require(self.state in _STATES, "state")
        _require(type(self.created_at_ms) is int and self.created_at_ms >= 0, "time")
        if self.state == STATE_QUARANTINED:
            _require(
                type(self.quarantined_at_ms) is int and self.quarantined_at_ms >= 0,
                "quarantined_at_ms",
            )
        else:
            _require(self.quarantined_at_ms is None, "quarantined_at_ms")

    # {
    #   "責務": "recordをJSONへ書ける形にする",
    #   "処理": ["全フィールドと契約のschema_versionを辞書にする", "payloadやmetadataの内容は含めない"],
    #   "引数": [],
    #   "戻り値": "dict: JSON化可能な辞書"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": QUARANTINE_SCHEMA_VERSION,
            "id": self.id,
            "sha256": self.sha256,
            "source": self.source,
            "size_bytes": self.size_bytes,
            "reason": self.reason,
            "state": self.state,
            "created_at_ms": self.created_at_ms,
            "quarantined_at_ms": self.quarantined_at_ms,
        }

    # {
    #   "責務": "読んだJSONを厳格に検証してrecordにする",
    #   "処理": ["キー集合・schema_versionを一致させ、各値をコンストラクタで検査する"],
    #   "引数": {"value": "読んだJSONの値"},
    #   "戻り値": "QuarantineRecord: 検証済みrecord",
    #   "エラー": "形式・値が契約外のときQuarantineRecordError"
    # }
    @classmethod
    def from_dict(cls, value: object) -> QuarantineRecord:
        if not isinstance(value, dict) or set(value) != _FIELDS:
            raise QuarantineRecordError("quarantine record has unexpected fields")
        if value["schema_version"] != QUARANTINE_SCHEMA_VERSION:
            raise QuarantineRecordError("quarantine record schema is unsupported")
        try:
            return cls(
                id=value["id"],
                sha256=value["sha256"],
                source=value["source"],
                size_bytes=value["size_bytes"],
                reason=value["reason"],
                state=value["state"],
                created_at_ms=value["created_at_ms"],
                quarantined_at_ms=value["quarantined_at_ms"],
            )
        except (TypeError, KeyError) as error:
            raise QuarantineRecordError("quarantine record is invalid") from error


# {
#   "責務": "壊れた未索引objectを削除せず隔離先へ移し、記録で回復可能にする",
#   "フィールド": {
#     "root": "Artifact Storeのroot",
#     "directory": "隔離先directory",
#     "clock": "ms時計",
#     "rename": "移動関数（テストで差替え）"
#   }
# }
class ArtifactQuarantine:
    # {
    #   責務: [__init__: 管理rootから隔離先の位置と依存を決める]
    #   処理: [directoryの作成や検査は各操作時に行う]
    #   引数: [root: Artifact Storeのroot, clock: ms時計, rename: 移動関数]
    #   戻り値: [なし]
    # }
    def __init__(
        self,
        root: Path,
        *,
        clock: Callable[[], int] | None = None,
        rename: Callable[[str, str], None] | None = None,
    ) -> None:
        self.root = Path(root)
        self.directory = self.root / QUARANTINE_DIRECTORY_NAME
        self._clock = clock if clock is not None else _wall_clock_ms
        # 移動関数は生成時に解決する（試験で差し替えられるように、既定値を定義時に束縛しない）。
        self._rename = rename if rename is not None else os.rename

    # {
    #   "責務": "隔離先directoryを作り、実directoryであることを確認する",
    #   "処理": ["無ければ作成し、linkや非directoryなら拒否する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": "linkや非directoryはRetentionRootUnsafeError、作成失敗はOSError"
    # }
    def ensure(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        require_plain_directory(self.directory, "orphan quarantine")

    # {
    #   "責務": "全recordを厳格に読み、ID順に返す",
    #   "処理": ["隔離先が無ければ空を返す", "recordのサイズ・内容を検査し、1件でも破損なら全体を拒否する",
    #     "契約外の名前のentryは読み飛ばす"],
    #   "引数": [],
    #   "戻り値": "tuple: ID順のQuarantineRecord",
    #   "エラー": "recordの破損・上限超過はQuarantineRecordError、隔離先がlink等はRetentionRootUnsafeError"
    # }
    def list_records(self) -> tuple[QuarantineRecord, ...]:
        return self._scan()[0]

    # {
    #   "責務": "読み飛ばした契約外entryの名前を診断用に返す",
    #   "処理": ["recordを読まず名前と種類だけで判定する"],
    #   "引数": [],
    #   "戻り値": "tuple: 名前順の契約外entry名",
    #   "エラー": "列挙の失敗はOSError、隔離先がlink等はRetentionRootUnsafeError"
    # }
    def unexpected_entries(self) -> tuple[str, ...]:
        if not os.path.lexists(self.directory):
            return ()
        require_plain_directory(self.directory, "orphan quarantine")
        names = set(os.listdir(self.directory))
        unexpected: list[str] = []
        for name in sorted(names):
            if _RECORD_FILE.fullmatch(name):
                continue
            path = self.directory / name
            # recordのあるID名の実directoryだけが契約どおりの隔離先。
            if (
                _ID.fullmatch(name)
                and f"{name}.json" in names
                and path.is_dir()
                and not path.is_symlink()
                and not is_junction(path)
            ):
                continue
            unexpected.append(name)
        return tuple(unexpected)

    # {
    #   "責務": "recordと契約外entry名をまとめて読む",
    #   "処理": ["契約外entry名を調べ、record名のfileだけを厳格に読む", "件数上限を確認する"],
    #   "引数": [],
    #   "戻り値": "tuple: (ID順のrecord, 契約外entry名)",
    #   "エラー": "recordの破損・上限超過はQuarantineRecordError、隔離先がlink等はRetentionRootUnsafeError"
    # }
    def _scan(self) -> tuple[tuple[QuarantineRecord, ...], tuple[str, ...]]:
        if not os.path.lexists(self.directory):
            return (), ()
        unexpected = self.unexpected_entries()
        records: list[QuarantineRecord] = []
        for name in sorted(os.listdir(self.directory)):
            match = _RECORD_FILE.fullmatch(name)
            if match is not None:
                records.append(self._read_record(self.directory / name, match.group(1)))
        if len(records) > MAX_QUARANTINE_RECORDS:
            raise QuarantineRecordError("quarantine record limit exceeded")
        return tuple(records), unexpected

    # {
    #   "責務": "隔離先がディスクに持つbyte合計を返す",
    #   "処理": ["隔離先が実在するrecordのsize_bytesを合計する（pendingでも数える）",
    #     "契約外entryは実サイズを足し、容量の過小計上を防ぐ"],
    #   "引数": [],
    #   "戻り値": "int: 隔離先に残るbyte",
    #   "エラー": "recordが破損はQuarantineRecordError、隔離先がlink等はRetentionRootUnsafeError"
    # }
    def quarantined_bytes(self) -> int:
        records, unexpected = self._scan()
        recorded = sum(
            record.size_bytes
            for record in records
            if record.id not in unexpected
            and os.path.lexists(self.directory / record.id)
        )
        return recorded + sum(_entry_size(self.directory / name) for name in unexpected)

    # {
    #   "責務": "前回の途中で止まった隔離を、record・元の位置・移動先から整合させる",
    #   "処理": ["pendingのrecordについて、移動先があればquarantinedへ進める（元の位置が残っていても記録は消さない）",
    #     "移動先が無ければ記録を消す（元があれば無傷で残る）"],
    #   "引数": [],
    #   "戻り値": "int: 変更したrecord数",
    #   "エラー": "recordが破損はQuarantineRecordError、更新失敗はOSError"
    # }
    def recover(self) -> int:
        changed = 0
        for record in self.list_records():
            if record.state != STATE_PENDING:
                continue
            changed += 1
            # 移動先を先に判定する。元の位置に同じobjectが作り直されても記録は残す。
            if os.path.lexists(self.directory / record.id):
                self._write(
                    replace(
                        record,
                        state=STATE_QUARANTINED,
                        quarantined_at_ms=self._clock(),
                    )
                )
            else:
                self._record_path(record.id).unlink(missing_ok=True)
        return changed

    # {
    #   "責務": "検査済みの未索引objectを削除せず隔離先へ移す",
    #   "処理": ["1: 件数上限を確認する（名前だけ数える）", "2: 移動前のbyteを数える",
    #     "3: pending recordを書く", "4: renameで移す（失敗時はrecordを消して元に残す）",
    #     "5: recordをquarantinedへ更新する"],
    #   "引数": {
    #     "source": "元のobject directory（shard直下の検査済みpath）",
    #     "sha256": "digest",
    #     "reason": "QUARANTINE_REASONSのいずれか"
    #   },
    #   "戻り値": "QuarantineRecord: 移動後のrecord（更新失敗時はpendingのまま。次回のrecoverが完了させる）",
    #   "エラー": "引数が契約外はValueError、記録数の上限はRetentionCapacityError、移動前の計測やrenameに失敗はOSError（元の位置は変わらない）",
    #   "注意": "呼出元は同じroot lock内で、事前にrecoverを1回行うこと（記録の全件検査を1件ごとに繰り返さない）"
    # }
    def quarantine(self, source: Path, *, sha256: str, reason: str) -> QuarantineRecord:
        if reason not in QUARANTINE_REASONS or _SHA256.fullmatch(sha256) is None:
            raise ValueError("quarantine requires a known reason and a SHA-256 digest")
        self.ensure()
        if self._record_count() >= MAX_QUARANTINE_RECORDS:
            from ai_game_player.retention_collector import RetentionCapacityError

            raise RetentionCapacityError("orphan quarantine record limit reached")
        size = _tree_size(source)
        record = QuarantineRecord(
            id=uuid.uuid4().hex,
            sha256=sha256,
            source=_relative_source(self.root, source),
            size_bytes=size,
            reason=reason,
            state=STATE_PENDING,
            created_at_ms=self._clock(),
        )
        self._write(record)
        try:
            self._rename(str(source), str(self.directory / record.id))
        except OSError:
            # 記録の削除にも失敗したらpendingが残り、次回のrecoverが消す。元の失敗を送出する。
            with contextlib.suppress(OSError):
                self._record_path(record.id).unlink(missing_ok=True)
            raise
        # renameは成立済み。永続化の確認失敗は例外にせず、次回のrecoverに任せる。
        with contextlib.suppress(OSError):
            _fsync_directory(source.parent)
            _fsync_directory(self.directory)
        quarantined = replace(
            record, state=STATE_QUARANTINED, quarantined_at_ms=self._clock()
        )
        try:
            self._write(quarantined)
        except OSError:
            return record
        return quarantined

    # {
    #   "責務": "記録fileの件数を、中身を読まずに数える",
    #   "処理": ["隔離先直下の「ID.json」形式の名前を数える（中身の検証はlist_recordsが行う）"],
    #   "引数": [],
    #   "戻り値": "int: 記録fileの件数",
    #   "エラー": "列挙に失敗するとOSError"
    # }
    def _record_count(self) -> int:
        if not os.path.lexists(self.directory):
            return 0
        return sum(
            1 for name in os.listdir(self.directory) if _RECORD_FILE.fullmatch(name)
        )

    # {
    #   "責務": "1件のrecordを上限付きで通常fileとして読み検証する",
    #   "処理": ["link・非通常file・容量超過・JSON破損・ファイル名とIDの不一致をQuarantineRecordErrorへ統一する"],
    #   "引数": {
    #     "path": "record file",
    #     "expected_id": "ファイル名から得たID"
    #   },
    #   "戻り値": "QuarantineRecord: 検証済みrecord",
    #   "エラー": "読込・検証に失敗するとQuarantineRecordError"
    # }
    @staticmethod
    def _read_record(path: Path, expected_id: str) -> QuarantineRecord:
        try:
            raw = read_regular_file(path, max_bytes=MAX_QUARANTINE_RECORD_BYTES)
            record = QuarantineRecord.from_dict(json.loads(raw.decode("utf-8")))
        except (OSError, ValueError) as error:
            raise QuarantineRecordError(
                f"quarantine record is unreadable: {error}"
            ) from error
        if record.id != expected_id:
            raise QuarantineRecordError(
                "quarantine record id does not match its file name"
            )
        return record

    # {
    #   "責務": "recordを一時fileとfsync付きで原子的に書く",
    #   "処理": ["stage_json_writeで書き、publish後に一時fileを必ず片付ける"],
    #   "引数": {"record": "書くrecord"},
    #   "戻り値": [],
    #   "エラー": "書込みに失敗するとOSError"
    # }
    def _write(self, record: QuarantineRecord) -> None:
        staged = stage_json_write(self._record_path(record.id), record.to_dict())
        try:
            staged.publish()
        finally:
            staged.discard()

    # {
    #   "責務": "記録fileの位置を返す",
    #   "処理": ["隔離先directory直下の「ID.json」を組み立てる"],
    #   "引数": {"record_id": "32桁hexのID"},
    #   "戻り値": "Path: 記録file"
    # }
    def _record_path(self, record_id: str) -> Path:
        return self.directory / f"{record_id}.json"


# {
#   "責務": "元のobject directoryをroot相対の「shard/digest」にする",
#   "処理": ["rootの直下の2桁shard・digest名であることを確認して相対表記にする"],
#   "引数": {"root": "Store root", "source": "元のobject directory"},
#   "戻り値": "str: shard/digest",
#   "エラー": "root直下の正規配置でないとValueError"
# }
def _relative_source(root: Path, source: Path) -> str:
    if source.parent.parent != root or is_junction(source.parent):
        raise ValueError("quarantine source must be a direct object directory")
    relative = f"{source.parent.name}/{source.name}"
    if _SOURCE.fullmatch(relative) is None:
        raise ValueError("quarantine source is not a shard/digest path")
    return relative


# {
#   "責務": "移動前にobject directoryのfile合計byteを数える",
#   "処理": ["os.walkでlstatを取り、通常fileのsizeを合計する", "読めないfileがあれば例外にする"],
#   "引数": {"path": "object directory"},
#   "戻り値": "int: 合計byte",
#   "エラー": "列挙・lstatに失敗するとOSError（移動前に止める）"
# }
def _tree_size(path: Path) -> int:
    total = 0
    for current, _, files in os.walk(path, followlinks=False, onerror=_raise):
        for name in files:
            total += os.lstat(os.path.join(current, name)).st_size
    return total


# {
#   "責務": "契約外entryが占めるbyteを、計測を止めずに数える",
#   "処理": ["lstatで数え、実directoryだけを辿る（linkとjunctionは辿らない）", "読めないentryは0として飛ばす"],
#   "引数": {"path": "隔離先直下のentry"},
#   "戻り値": "int: 読めた範囲の合計byte"
# }
def _entry_size(path: Path) -> int:
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        with contextlib.suppress(OSError):
            info = os.lstat(current)
            if not stat.S_ISDIR(info.st_mode):
                total += info.st_size
            elif not is_junction(current):
                stack.extend(current / name for name in os.listdir(current))
    return total


# {
#   "責務": "os.walkの列挙エラーを握りつぶさず送出する",
#   "処理": ["受け取ったOSErrorをそのまま送出する"],
#   "引数": {"error": "os.walkが渡す例外"},
#   "戻り値": [],
#   "エラー": "常にOSErrorを送出する"
# }
def _raise(error: OSError) -> None:
    raise error


# {
#   "責務": "renameの永続化のためdirectoryをfsyncする（Windowsでは何もしない）",
#   "処理": ["POSIXのみ、読取りで開いてfsyncする"],
#   "引数": {"path": "対象directory"},
#   "戻り値": [],
#   "エラー": "開く・同期に失敗するとOSError"
# }
def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


# {
#   "責務": "既定の時計としてUNIX時刻のミリ秒を返す",
#   "処理": ["time.time()を1000倍して整数にする"],
#   "引数": [],
#   "戻り値": "int: UNIX時刻ms"
# }
def _wall_clock_ms() -> int:
    return int(time.time() * 1000)


# {
#   "責務": "値の契約違反をQuarantineRecordErrorにする",
#   "処理": ["条件が偽なら、どの項目かを含めて例外を送出する"],
#   "引数": {"condition": "満たすべき条件", "name": "項目名"},
#   "戻り値": [],
#   "エラー": "条件が偽のときQuarantineRecordError"
# }
def _require(condition: object, name: str) -> None:
    if not condition:
        raise QuarantineRecordError(f"quarantine record has an invalid {name}")
