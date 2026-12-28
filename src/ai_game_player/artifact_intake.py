"""外部Artifactを未信頼の隔離領域へ受け入れ、承認済みのものだけをruntimeへ返す（Issue #271）。

単一writerを前提とする。隔離領域と承認済み領域は同じ`intake/`の下に置き、同一volumeでのrenameを原子的な昇格に使う。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from ai_game_player.artifact_scanner import (
    KNOWN_ARTIFACT_TYPES,
    VERDICT_MANUAL_REVIEW,
    VERDICT_NO_FINDINGS,
    VERDICT_REJECTED,
    ArtifactDeclaration,
    ScanReport,
)
from ai_game_player.atomic_json import stage_json_write
from ai_game_player.bounded_file import read_regular_file
from ai_game_player.retention_root_lock import (
    RetentionRootUnsafeError,
    is_junction,
    require_plain_directory,
)

INTAKE_SCHEMA_VERSION: Final = 1

STATE_RECEIVED: Final = "received"
STATE_SCANNING: Final = "scanning"
STATE_APPROVED: Final = "approved"
STATE_REJECTED: Final = "rejected"
_STATES: Final = frozenset(
    {STATE_RECEIVED, STATE_SCANNING, STATE_APPROVED, STATE_REJECTED}
)

# 許可する遷移は3つだけ。受入の失敗はreceivedを作る前に後始末するため、received→rejectedは持たない。
INTAKE_TRANSITIONS: Final = frozenset(
    {
        (STATE_RECEIVED, STATE_SCANNING),
        (STATE_SCANNING, STATE_APPROVED),
        (STATE_SCANNING, STATE_REJECTED),
    }
)

MAX_MANIFEST_BYTES: Final = 16 * 1024
MAX_INTAKE_BYTES: Final = 1024 * 1024 * 1024
_CHUNK_BYTES: Final = 1024 * 1024
_MAX_TEXT: Final = 512
_PLACEHOLDERS: Final = frozenset({"", "unknown", "none", "noassertion", "n/a"})
_SCAN_VERDICTS: Final = frozenset(
    {VERDICT_NO_FINDINGS, VERDICT_MANUAL_REVIEW, VERDICT_REJECTED}
)
_ID_PATTERN: Final = re.compile(r"[0-9a-f]{32}")
_SHA256_PATTERN: Final = re.compile(r"[0-9a-f]{64}")
_MANIFEST_KEYS: Final = frozenset(
    {
        "schema_version",
        "artifact_id",
        "artifact_type",
        "source",
        "publisher",
        "license",
        "sha256",
        "size_bytes",
        "state",
        "scan_verdict",
    }
)
_INTAKE_DIRECTORY: Final = "intake"
_QUARANTINE_DIRECTORY: Final = "quarantine"
_APPROVED_DIRECTORY: Final = "approved"
_MANIFEST_NAME: Final = "manifest.json"
_PAYLOAD_NAME: Final = "payload"


# {
#   "責務": "intake操作の失敗（宣言不正・遷移違反・整合性違反・未承認）を1種類の例外で表す",
#   "フィールド": {}
# }
class IntakeError(RuntimeError):
    pass


# {
#   "責務": "1 artifactの版つきintake manifestを保持する（受入時の宣言と、状態・scan結果）",
#   "フィールド": {
#     "schema_version": "manifestの版（1）",
#     "artifact_id": "32桁小文字hexのid",
#     "artifact_type": "model・mod・plugin・replayのいずれか",
#     "source": "入手元（記入済みの文字列）",
#     "publisher": "発行者（記入済みの文字列）",
#     "license": "license表記（記入済みの文字列）",
#     "sha256": "受入時に宣言した内容のsha256（64桁小文字hex）",
#     "size_bytes": "宣言した内容のbyte数（0以上）",
#     "state": "received・scanning・approved・rejectedのいずれか",
#     "scan_verdict": "scannerの判定。scan前はNone"
#   }
# }
@dataclass(frozen=True)
class IntakeManifest:
    schema_version: int
    artifact_id: str
    artifact_type: str
    source: str
    publisher: str
    license: str
    sha256: str
    size_bytes: int
    state: str
    scan_verdict: str | None

    # {
    #   "責務": "manifestをJSONへ書ける辞書にする",
    #   "処理": ["全フィールドを固定のキー名で辞書にする"],
    #   "引数": [],
    #   "戻り値": "dict: JSON化可能な辞書"
    # }
    def to_json_value(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "artifact_id": self.artifact_id,
            "artifact_type": self.artifact_type,
            "source": self.source,
            "publisher": self.publisher,
            "license": self.license,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "state": self.state,
            "scan_verdict": self.scan_verdict,
        }

    # {
    #   "責務": "manifestの宣言をscannerへ渡せる宣言に変換する",
    #   "処理": ["型・hash・size・license・source・publisherを宣言へ写す"],
    #   "引数": [],
    #   "戻り値": "ArtifactDeclaration: scanner用の宣言"
    # }
    def to_declaration(self) -> ArtifactDeclaration:
        return ArtifactDeclaration(
            artifact_type=self.artifact_type,
            sha256=self.sha256,
            size_bytes=self.size_bytes,
            license=self.license,
            source=self.source,
            publisher=self.publisher,
        )


# {
#   "責務": "状態遷移表で、現在の状態から次の状態への遷移が許されるかを判定する",
#   "処理": ["INTAKE_TRANSITIONSに組があるかを調べる"],
#   "引数": {"current": "現在の状態", "target": "次の状態"},
#   "戻り値": "bool: 許されるならTrue"
# }
def is_allowed_transition(current: str, target: str) -> bool:
    return (current, target) in INTAKE_TRANSITIONS


# {
#   "責務": "JSONのobjectで重複keyを見つけたら拒否する",
#   "処理": ["pairsを辞書に入れ、既に同じkeyがあれば例外にする"],
#   "引数": {"pairs": "(key, value)の列"},
#   "戻り値": "dict: 重複のないobject"
# }
def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key in manifest")
        result[key] = value
    return result


# {
#   "責務": "申告の文字列が記入済みかを判定する（scannerと同じ基準）",
#   "処理": ["文字列で、長さ上限内で、印字可能で、仮の値でないことを確認する"],
#   "引数": {"value": "申告値"},
#   "戻り値": "bool: 記入済みならTrue"
# }
def _filled(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= _MAX_TEXT
        and value.isprintable()
        and value.strip().casefold() not in _PLACEHOLDERS
    )


# {
#   "責務": "値が文字列で、許可された集合の要素であるかを判定する（型違いの値で例外を起こさない）",
#   "処理": ["値が文字列でなければFalseにする", "文字列なら許可された集合に含まれるかを調べる"],
#   "引数": {"value": "検査する値（型は任意）", "allowed": "許可された文字列の集合"},
#   "戻り値": "bool: 許可された文字列ならTrue"
# }
def _is_member(value: object, allowed: frozenset[str]) -> bool:
    return isinstance(value, str) and value in allowed


# {
#   "責務": "manifestの全項目を検査し、不正なら拒否する",
#   "処理": ["版・型・記入済みの文字列・hash・size・stateの範囲を確かめる"],
#   "引数": {"manifest": "検査するmanifest"},
#   "戻り値": [],
#   "エラー": "IntakeError: いずれかの項目が規則に合わない"
# }
def _validate_manifest(manifest: IntakeManifest) -> None:
    if type(manifest.schema_version) is not int or manifest.schema_version != 1:
        raise IntakeError("unknown manifest schema version")
    if not _valid_id(manifest.artifact_id):
        raise IntakeError("artifact_id is malformed")
    if not _is_member(manifest.artifact_type, KNOWN_ARTIFACT_TYPES):
        raise IntakeError("unknown artifact type")
    for value in (manifest.source, manifest.publisher, manifest.license):
        if not _filled(value):
            raise IntakeError("source, publisher, and license must be declared")
    if not isinstance(manifest.sha256, str) or not _SHA256_PATTERN.fullmatch(
        manifest.sha256
    ):
        raise IntakeError("sha256 is malformed")
    if type(manifest.size_bytes) is not int or not (
        0 <= manifest.size_bytes <= MAX_INTAKE_BYTES
    ):
        raise IntakeError("size_bytes is out of range")
    if not _is_member(manifest.state, _STATES):
        raise IntakeError("unknown state")
    if manifest.scan_verdict is not None and not _is_member(
        manifest.scan_verdict, _SCAN_VERDICTS
    ):
        raise IntakeError("unknown scan verdict")


# {
#   "責務": "artifact_idの形式が正しいかを判定する（pathを組む前の検査）",
#   "処理": ["32桁小文字hexの全体一致を確かめる"],
#   "引数": {"artifact_id": "検査する値"},
#   "戻り値": "bool: 正しい形式ならTrue"
# }
def _valid_id(artifact_id: object) -> bool:
    return (
        isinstance(artifact_id, str) and _ID_PATTERN.fullmatch(artifact_id) is not None
    )


# {
#   "責務": "manifestのJSON文書を読み、全項目を検査したIntakeManifestを返す",
#   "処理": ["上限つきで読み、重複keyを拒否してJSONにし、keyの過不足を確かめ、項目を検査する"],
#   "引数": {"path": "manifest.jsonの場所"},
#   "戻り値": "IntakeManifest: 検査済みのmanifest",
#   "エラー": "IntakeError: 読めない・JSONでない・項目が不正"
# }
def load_manifest(path: Path) -> IntakeManifest:
    try:
        raw = read_regular_file(Path(path), max_bytes=MAX_MANIFEST_BYTES)
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
    except (OSError, ValueError) as error:
        raise IntakeError("manifest cannot be read") from error
    if not isinstance(document, dict) or set(document) != _MANIFEST_KEYS:
        raise IntakeError("manifest keys do not match the schema")
    manifest = IntakeManifest(**document)
    _validate_manifest(manifest)
    return manifest


# {
#   "責務": "通常directoryであることを、symlinkとjunctionを除いて確かめる",
#   "処理": ["lstatでdirectoryであり、link・junctionでないことを確認する"],
#   "引数": {"path": "確かめるdirectory", "label": "エラー文に出す名前"},
#   "戻り値": [],
#   "エラー": "IntakeError: 無い・linkである・directoryでない"
# }
def _require_plain_directory(path: Path, label: str) -> None:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise IntakeError(f"{label} is missing") from error
    if not stat.S_ISDIR(info.st_mode) or is_junction(path):
        raise IntakeError(f"{label} must be a plain directory")


# {
#   "責務": "通常fileを、上限つきで読みながらsha256を計算し、必要なら書き出す",
#   "処理": ["O_NOFOLLOWで開き、開いたfdが通常fileか確かめ、チャンク単位で読む", "読んだ量が上限を超えたら拒否する"],
#   "引数": {"path": "読む通常file", "sink": "チャンクを受ける関数（不要ならNone）"},
#   "戻り値": "tuple[str, int]: sha256の16進文字列とbyte数",
#   "エラー": "IntakeError: 通常fileでない・上限超過、OSError: 読込み失敗"
# }
def _stream_regular_file(
    path: Path, sink: Callable[[bytes], None] | None
) -> tuple[str, int]:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise IntakeError("payload cannot be opened") from error
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise IntakeError("payload must be a regular file")
        digest = hashlib.sha256()
        total = 0
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            while True:
                chunk = stream.read(_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_INTAKE_BYTES:
                    raise IntakeError("payload exceeds the intake size limit")
                digest.update(chunk)
                if sink is not None:
                    sink(chunk)
        return digest.hexdigest(), total
    finally:
        os.close(descriptor)


# {
#   "責務": "intake操作の入口で、受入・隔離・承認の各領域を用意して、通常directoryであることを確かめる",
#   "処理": ["intake・quarantine・approvedを作り、linkや非directoryなら拒否する"],
#   "引数": {"root": "Artifact Storeのroot"},
#   "戻り値": [],
#   "エラー": "IntakeError: linkや非directoryがある、作成に失敗"
# }
def _ensure_layout(root: Path) -> None:
    intake = root / _INTAKE_DIRECTORY
    try:
        for directory in (
            intake,
            intake / _QUARANTINE_DIRECTORY,
            intake / _APPROVED_DIRECTORY,
        ):
            directory.mkdir(parents=True, exist_ok=True)
            require_plain_directory(directory, directory.name)
    except (OSError, RetentionRootUnsafeError) as error:
        raise IntakeError("intake layout cannot be prepared") from error


# {
#   "責務": "外部Artifactの受入・状態遷移・承認済みの昇格・runtimeの参照解決を行う",
#   "フィールド": {
#     "root": "Artifact Storeのroot",
#     "intake": "intake directory（root/intake）",
#     "quarantine": "受入・scan・rejectedのdirectory",
#     "approved": "昇格済みのdirectory（runtimeが見る唯一の場所）",
#     "_rename": "移動関数（試験で差替え可能）"
#   }
# }
class ArtifactIntake:
    # {
    #   "責務": "管理rootから各領域の位置と移動関数を決める",
    #   "処理": ["領域のpathを組み立て、移動関数を既定値またはinjectionで決める"],
    #   "引数": {"root": "Artifact Storeのroot", "rename": "移動関数（既定はos.rename）"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        root: Path,
        *,
        rename: Callable[[str, str], None] | None = None,
    ) -> None:
        self.root = Path(root)
        self.intake = self.root / _INTAKE_DIRECTORY
        self.quarantine = self.intake / _QUARANTINE_DIRECTORY
        self.approved = self.intake / _APPROVED_DIRECTORY
        # 移動関数は生成時に解決する（試験で差し替えられるように、既定値を定義時に束縛しない）。
        self._rename = rename if rename is not None else os.rename

    # {
    #   "責務": "外部fileを隔離領域へ受け入れ、宣言したhash・sizeと一致することを確かめる",
    #   "処理": [
    #     "宣言を検査してmanifestを作る",
    #     "stagingへpayloadを書き、hashとsizeを宣言と照合する",
    #     "receivedのmanifestを書き、quarantineへ原子的に移す",
    #     "途中で失敗したらstagingを後始末する"
    #   ],
    #   "引数": {
    #     "source_path": "受入する通常file",
    #     "artifact_type": "型（既知の型だけ）",
    #     "source": "入手元",
    #     "publisher": "発行者",
    #     "license": "license表記",
    #     "sha256": "宣言するsha256",
    #     "size_bytes": "宣言するbyte数"
    #   },
    #   "戻り値": "str: 受入したartifact_id",
    #   "エラー": "IntakeError: 宣言不正・非通常file・hash/size不一致・書込み失敗"
    # }
    def receive(
        self,
        source_path: Path,
        *,
        artifact_type: str,
        source: str,
        publisher: str,
        license: str,
        sha256: str,
        size_bytes: int,
    ) -> str:
        artifact_id = uuid.uuid4().hex
        manifest = IntakeManifest(
            schema_version=INTAKE_SCHEMA_VERSION,
            artifact_id=artifact_id,
            artifact_type=artifact_type,
            source=source,
            publisher=publisher,
            license=license,
            sha256=sha256,
            size_bytes=size_bytes,
            state=STATE_RECEIVED,
            scan_verdict=None,
        )
        _validate_manifest(manifest)
        _ensure_layout(self.root)
        staging = self.quarantine / f".staging-{artifact_id}"
        target = self.quarantine / artifact_id
        try:
            info = os.lstat(source_path)
            if not stat.S_ISREG(info.st_mode):
                raise IntakeError("source must be a regular file")
            staging.mkdir(exist_ok=False)
            payload = staging / _PAYLOAD_NAME
            descriptor = os.open(
                payload,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            )
            with os.fdopen(descriptor, "wb") as output:
                digest, total = _stream_regular_file(Path(source_path), output.write)
                output.flush()
                os.fsync(output.fileno())
            if digest != sha256 or total != size_bytes:
                raise IntakeError("payload does not match the declared sha256 and size")
            stage_json_write(
                staging / _MANIFEST_NAME, manifest.to_json_value()
            ).publish()
            self._rename(str(staging), str(target))
        except (IntakeError, OSError) as error:
            self._discard_staging(staging)
            if isinstance(error, IntakeError):
                raise
            raise IntakeError("artifact cannot be received") from error
        return artifact_id

    # {
    #   "責務": "受入の途中で作った自分のfileだけを削除し、stagingを消す",
    #   "処理": ["stagingが無ければ何もしない", "中のfileを削除し、linkは辿らずにdirectoryを消す"],
    #   "引数": {"staging": "受入用の一時directory"},
    #   "戻り値": []
    # }
    def _discard_staging(self, staging: Path) -> None:
        try:
            if not os.path.lexists(staging):
                return
            if staging.is_symlink() or is_junction(staging):
                os.unlink(staging)
                return
            for child in os.listdir(staging):
                os.unlink(staging / child)
            os.rmdir(staging)
        except OSError:
            # 後始末の失敗で元の受入失敗の理由を隠さない。残骸は次の起動時の点検対象にする。
            return

    # {
    #   "責務": "receivedのartifactをscanningへ進める",
    #   "処理": ["advanceでreceived→scanningを行う"],
    #   "引数": {"artifact_id": "対象のid"},
    #   "戻り値": "IntakeManifest: 更新後のmanifest"
    # }
    def begin_scan(self, artifact_id: str) -> IntakeManifest:
        return self.advance(artifact_id, expected=STATE_RECEIVED, to=STATE_SCANNING)

    # {
    #   "責務": "scannerの結果を反映し、no_findingsだけをapprovedにする",
    #   "処理": ["reportのhashが受入時と一致することを確かめる", "no_findings以外はrejectedにする（承認は人の確認まで行わない）", "scanningからの遷移として記録する"],
    #   "引数": {"artifact_id": "対象のid", "report": "scannerのscan report"},
    #   "戻り値": "IntakeManifest: 更新後のmanifest",
    #   "エラー": "IntakeError: hashが不一致、または遷移が許されない"
    # }
    def finish_scan(self, artifact_id: str, report: ScanReport) -> IntakeManifest:
        manifest = load_manifest(self._quarantine_manifest_path(artifact_id))
        if report.sha256 != manifest.sha256:
            raise IntakeError("scan report is for a different payload")
        target = (
            STATE_APPROVED if report.verdict == VERDICT_NO_FINDINGS else STATE_REJECTED
        )
        return self.advance(
            artifact_id,
            expected=STATE_SCANNING,
            to=target,
            scan_verdict=report.verdict,
        )

    # {
    #   "責務": "期待する現在の状態を確かめてから、遷移表どおりに状態を進める",
    #   "処理": ["遷移表に無い組を拒否する", "manifestの現在の状態が期待値と違えば拒否する", "新しい状態を原子的に書く"],
    #   "引数": {"artifact_id": "対象のid", "expected": "期待する現在の状態", "to": "次の状態", "scan_verdict": "記録するscan判定（任意）"},
    #   "戻り値": "IntakeManifest: 更新後のmanifest",
    #   "エラー": "IntakeError: 遷移が許されない・状態が違う・書込みに失敗"
    # }
    def advance(
        self,
        artifact_id: str,
        *,
        expected: str,
        to: str,
        scan_verdict: str | None = None,
    ) -> IntakeManifest:
        if not is_allowed_transition(expected, to):
            raise IntakeError("state transition is not allowed")
        path = self._quarantine_manifest_path(artifact_id)
        manifest = load_manifest(path)
        if manifest.state != expected:
            raise IntakeError("artifact is not in the expected state")
        updated = replace(
            manifest,
            state=to,
            scan_verdict=scan_verdict
            if scan_verdict is not None
            else manifest.scan_verdict,
        )
        _validate_manifest(updated)
        try:
            stage_json_write(path, updated.to_json_value()).publish()
        except OSError as error:
            raise IntakeError("manifest cannot be written") from error
        return updated

    # {
    #   "責務": "承認済みのartifactを、隔離領域から承認済み領域へ原子的に移す",
    #   "処理": ["approvedの状態か確かめる", "payloadを再hashして宣言と照合する", "移動先が無いことを確かめ、renameで移す"],
    #   "引数": {"artifact_id": "対象のid"},
    #   "戻り値": "Path: 承認済みdirectory",
    #   "エラー": "IntakeError: 未承認・改ざん・移動先が既にある・移動に失敗"
    # }
    def promote(self, artifact_id: str) -> Path:
        _ensure_layout(self.root)
        manifest = load_manifest(self._quarantine_manifest_path(artifact_id))
        if manifest.state != STATE_APPROVED:
            raise IntakeError("only an approved artifact can be promoted")
        source = self.quarantine / artifact_id
        digest, total = _stream_regular_file(source / _PAYLOAD_NAME, None)
        if digest != manifest.sha256 or total != manifest.size_bytes:
            raise IntakeError("payload was changed after approval")
        destination = self.approved / artifact_id
        if os.path.lexists(destination):
            raise IntakeError("approved destination already exists")
        try:
            self._rename(str(source), str(destination))
        except OSError as error:
            raise IntakeError("artifact cannot be promoted") from error
        return destination

    # {
    #   "責務": "runtimeに、承認済みartifactのpayloadの場所を返す（承認済み領域だけを見る）",
    #   "処理": ["id形式とdirectoryの通常性（link・junction拒否）を確かめる", "manifestがapprovedであることを確かめる", "payloadのhashとsizeを再照合する"],
    #   "引数": {"artifact_id": "対象のid"},
    #   "戻り値": "Path: 承認済みpayloadの場所",
    #   "エラー": "IntakeError: 未承認・無い・linkを含む・改ざん"
    # }
    def resolve_approved(self, artifact_id: str) -> Path:
        if not _valid_id(artifact_id):
            raise IntakeError("artifact_id is malformed")
        directory = self.approved / artifact_id
        _require_plain_directory(self.intake, "intake")
        _require_plain_directory(self.approved, "approved")
        _require_plain_directory(directory, "approved artifact")
        manifest = load_manifest(directory / _MANIFEST_NAME)
        if manifest.state != STATE_APPROVED:
            raise IntakeError("artifact is not approved")
        payload = directory / _PAYLOAD_NAME
        digest, total = _stream_regular_file(payload, None)
        if digest != manifest.sha256 or total != manifest.size_bytes:
            raise IntakeError("approved payload does not match its manifest")
        return payload

    # {
    #   "責務": "quarantine内のmanifestの場所を返し、id形式を先に検査する",
    #   "処理": ["idが不正なら拒否する", "quarantine/<id>/manifest.jsonを組み立てる"],
    #   "引数": {"artifact_id": "対象のid"},
    #   "戻り値": "Path: manifestの場所",
    #   "エラー": "IntakeError: id形式が不正"
    # }
    def _quarantine_manifest_path(self, artifact_id: str) -> Path:
        if not _valid_id(artifact_id):
            raise IntakeError("artifact_id is malformed")
        return self.quarantine / artifact_id / _MANIFEST_NAME
