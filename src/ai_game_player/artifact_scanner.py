"""外部Artifactを展開・実行せずに静的検査し、版つきのscan reportを返す（Issue #272）。"""

from __future__ import annotations

import hashlib
import io
import json
import lzma
import os
import re
import stat
import struct
import tarfile
import time
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ai_game_player.bounded_file import read_regular_file

SCAN_REPORT_SCHEMA_VERSION: Final = 1

VERDICT_REJECTED: Final = "rejected"
VERDICT_MANUAL_REVIEW: Final = "manual_review"
VERDICT_NO_FINDINGS: Final = "no_findings"

SEVERITY_DENY: Final = "deny"
SEVERITY_REVIEW: Final = "review"

KNOWN_ARTIFACT_TYPES: Final = frozenset({"model", "mod", "plugin", "replay"})
# scriptを同梱し得る型は、拒否せず人の確認へ送る。
_SCRIPT_REVIEW_TYPES: Final = frozenset({"mod", "plugin"})
_REVIEW_CODES: Final = frozenset(
    {
        "unknown_artifact_type",
        "unknown_format",
        "unsupported_container",
        "unsupported_compression",
        "nested_archive",
        "encrypted_entry",
        "unsafe_serialization",
    }
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PLACEHOLDERS: Final = frozenset({"", "unknown", "none", "noassertion", "n/a"})
_MAX_TEXT: Final = 512
_MAX_ENTRY_LABEL: Final = 200
_CHUNK: Final = 64 * 1024
_HEAD: Final = 512
_ZIP_MAGIC: Final = (b"PK\x03\x04", b"PK\x05\x06")
_ZIP_CENTRAL_SIGNATURE: Final = b"PK\x01\x02"
_ZIP_END_SIGNATURE: Final = b"PK\x05\x06"
_CONTAINER_MAGIC: Final = (
    b"\x1f\x8b",
    b"BZh",
    b"\xfd7zXZ\x00",
    b"7z\xbc\xaf\x27\x1c",
    b"Rar!\x1a\x07",
)
_EXECUTABLE_MAGIC: Final = (
    b"MZ",
    b"\x7fELF",
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\x00asm",
)
_PICKLE_MAGIC: Final = (b"\x80\x02", b"\x80\x03", b"\x80\x04", b"\x80\x05")
_EXECUTABLE_SUFFIXES: Final = frozenset(
    "exe dll so dylib sys msi scr com pyd jar class lnk".split()
)
_SCRIPT_SUFFIXES: Final = frozenset(
    "bat cmd ps1 psm1 sh py pyw pyc js mjs vbs wsf hta reg".split()
)
_PICKLE_SUFFIXES: Final = frozenset("pkl pickle pt pth ckpt joblib".split())
_ARCHIVE_SUFFIXES: Final = frozenset("zip tar gz tgz bz2 xz 7z rar whl".split())
_READ_ERRORS: Final = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    IndexError,
    KeyError,
    OverflowError,
    tarfile.TarError,
    zlib.error,
    lzma.LZMAError,
    struct.error,
    NotImplementedError,
    RuntimeError,
    EOFError,
    OSError,
    ValueError,
)


# {
#   "責務": "検査の上限を保持する",
#   "フィールド": {
#     "max_artifact_bytes": "対象fileの上限",
#     "max_entries": "archiveのentry件数の上限",
#     "max_entry_bytes": "1 entryの展開byte上限",
#     "max_total_bytes": "展開合計の上限",
#     "max_ratio": "対象sizeに対する展開合計の倍率上限",
#     "ratio_floor_bytes": "倍率を判定し始める展開合計",
#     "max_findings": "reportに載せる所見の上限"
#   }
# }
@dataclass(frozen=True)
class ScanLimits:
    max_artifact_bytes: int = 64 * 1024 * 1024
    max_entries: int = 10_000
    max_entry_bytes: int = 128 * 1024 * 1024
    max_total_bytes: int = 256 * 1024 * 1024
    max_ratio: int = 200
    ratio_floor_bytes: int = 1024 * 1024
    max_findings: int = 100


# {
#   "責務": "受入側が申告するartifactの情報を保持する（値は未信頼）",
#   "フィールド": {
#     "artifact_type": "model・mod・plugin・replayなどの型",
#     "sha256": "申告されたdigest",
#     "size_bytes": "申告されたbyte数",
#     "license": "license表記",
#     "source": "入手元",
#     "publisher": "発行者"
#   }
# }
@dataclass(frozen=True)
class ArtifactDeclaration:
    artifact_type: str
    sha256: str | None = None
    size_bytes: int | None = None
    license: str | None = None
    source: str | None = None
    publisher: str | None = None


# {
#   "責務": "1件の所見を保持する",
#   "フィールド": {
#     "code": "理由コード",
#     "severity": "denyまたはreview",
#     "entry": "archive内の名前（escapeして切り詰めた文字列）。対象全体の所見はNone"
#   }
# }
@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    entry: str | None = None


# {
#   "責務": "版つきの検査結果を保持する（承認ではない）",
#   "フィールド": {
#     "verdict": "rejected・manual_review・no_findings",
#     "artifact_type": "申告された型（escapeして切り詰めた文字列）",
#     "sha256": "実測digest。読めなければNone",
#     "size_bytes": "実測byte数。読めなければNone",
#     "findings": "検出順の所見",
#     "truncated": "所見を上限で切り詰めたか",
#     "scanned_at_ms": "検査時刻",
#     "schema_version": "reportの版"
#   }
# }
@dataclass(frozen=True)
class ScanReport:
    verdict: str
    artifact_type: str
    sha256: str | None
    size_bytes: int | None
    findings: tuple[Finding, ...]
    truncated: bool
    scanned_at_ms: int
    schema_version: int = SCAN_REPORT_SCHEMA_VERSION

    # {
    #   "責務": "監査用にJSONへ書ける形にする",
    #   "処理": ["全フィールドを辞書にする"],
    #   "引数": [],
    #   "戻り値": "dict: JSON化可能な辞書"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "verdict": self.verdict,
            "artifact_type": self.artifact_type,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "findings": [
                {"code": item.code, "severity": item.severity, "entry": item.entry}
                for item in self.findings
            ],
            "truncated": self.truncated,
            "scanned_at_ms": self.scanned_at_ms,
        }


# {
#   "責務": "所見を上限つきで集め、切り詰めても判定を失わないようにする",
#   "フィールド": {
#     "artifact_type": "申告された型",
#     "limits": "検査の上限",
#     "findings": "集めた所見",
#     "severities": "出現したseverity",
#     "truncated": "上限で捨てた所見があるか"
#   }
# }
class _Collector:
    # {
    #   "責務": "空の収集状態を作る",
    #   "処理": ["型と上限を保持する"],
    #   "引数": {"artifact_type": "申告された型", "limits": "検査の上限"},
    #   "戻り値": []
    # }
    def __init__(self, artifact_type: str, limits: ScanLimits) -> None:
        self.artifact_type = artifact_type
        self.limits = limits
        self.findings: list[Finding] = []
        self.severities: set[str] = set()
        self.truncated = False

    # {
    #   "責務": "理由コードをseverityつきで記録する",
    #   "処理": ["codeと型からseverityを決める", "上限を超えた分はtruncatedにする"],
    #   "引数": {"code": "理由コード", "entry": "archive内の名前"},
    #   "戻り値": []
    # }
    def add(self, code: str, entry: str | None = None) -> None:
        review = code in _REVIEW_CODES or (
            code == "script"
            and (
                self.artifact_type in _SCRIPT_REVIEW_TYPES
                or self.artifact_type not in KNOWN_ARTIFACT_TYPES
            )
        )
        severity = SEVERITY_REVIEW if review else SEVERITY_DENY
        self.severities.add(severity)
        if len(self.findings) >= self.limits.max_findings:
            self.truncated = True
            return
        label = None if entry is None else ascii(entry[:_MAX_ENTRY_LABEL])
        self.findings.append(Finding(code, severity, label))

    # {
    #   "責務": "出現したseverityから判定を決める",
    #   "処理": ["denyがあれば拒否、reviewがあれば人の確認、なければ所見なし"],
    #   "引数": [],
    #   "戻り値": "str: verdict"
    # }
    def verdict(self) -> str:
        if SEVERITY_DENY in self.severities:
            return VERDICT_REJECTED
        if SEVERITY_REVIEW in self.severities:
            return VERDICT_MANUAL_REVIEW
        return VERDICT_NO_FINDINGS


# {
#   "責務": "artifactを静的に検査してreportを返す（diskへ展開せず、実行も承認もしない）",
#   "処理": ["1: 申告の型・license・provenanceを検査する", "2: 上限つきで読み、sizeとhashを照合する",
#     "3: 形式を判定し、archiveはmemory内で走査する"],
#   "引数": {
#     "path": "対象の通常file",
#     "declaration": "受入側の申告",
#     "limits": "検査の上限",
#     "clock": "ms時計"
#   },
#   "戻り値": "ScanReport: 検査結果。読めない対象もrejectedのreportになる"
# }
def scan_artifact(
    path: Path,
    declaration: ArtifactDeclaration,
    *,
    limits: ScanLimits = ScanLimits(),
    clock: Callable[[], int] | None = None,
) -> ScanReport:
    collector = _Collector(declaration.artifact_type, limits)
    if declaration.artifact_type not in KNOWN_ARTIFACT_TYPES:
        collector.add("unknown_artifact_type")
    if not _declared(declaration.license):
        collector.add("license_missing")
    if not (_declared(declaration.source) and _declared(declaration.publisher)):
        collector.add("provenance_missing")

    data = _read(Path(path), collector)
    digest = None if data is None else hashlib.sha256(data).hexdigest()
    if data is not None:
        _check_identity(data, str(digest), declaration, collector)
        _check_content(data, collector)

    return ScanReport(
        verdict=collector.verdict(),
        artifact_type=ascii(str(declaration.artifact_type)[:_MAX_ENTRY_LABEL])[1:-1],
        sha256=digest,
        size_bytes=None if data is None else len(data),
        findings=tuple(collector.findings),
        truncated=collector.truncated,
        scanned_at_ms=clock() if clock is not None else int(time.time() * 1000),
    )


# {
#   "責務": "申告の文字列が実質的に記入されているかを判定する",
#   "処理": ["文字列で、長さ上限内で、制御文字がなく、仮の値でないことを確認する"],
#   "引数": {"value": "申告値"},
#   "戻り値": "bool: 記入済みならTrue"
# }
def _declared(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= _MAX_TEXT
        and value.isprintable()
        and value.strip().casefold() not in _PLACEHOLDERS
    )


# {
#   "責務": "対象を上限つきで読み、読めなければ所見にする",
#   "処理": ["読む前にsizeを上限と比べる", "通常fileだけを上限つきで読む"],
#   "引数": {"path": "対象", "collector": "所見の収集先"},
#   "戻り値": "bytes | None: 内容。読めなければNone"
# }
def _read(path: Path, collector: _Collector) -> bytes | None:
    limit = collector.limits.max_artifact_bytes
    try:
        info = os.lstat(path)
        if stat.S_ISREG(info.st_mode) and info.st_size > limit:
            collector.add("artifact_too_large")
            return None
        return read_regular_file(path, max_bytes=limit)
    except (OSError, ValueError):
        collector.add("artifact_unreadable")
        return None


# {
#   "責務": "申告のhashとsizeを実測と照合する",
#   "処理": ["digestの欠落・形式違反・不一致と、sizeの欠落・不一致を所見にする"],
#   "引数": {"data": "内容", "digest": "実測digest", "declaration": "申告", "collector": "所見の収集先"},
#   "戻り値": []
# }
def _check_identity(
    data: bytes,
    digest: str,
    declaration: ArtifactDeclaration,
    collector: _Collector,
) -> None:
    declared = declaration.sha256
    if not isinstance(declared, str) or _SHA256.fullmatch(declared) is None:
        collector.add("hash_missing")
    elif declared != digest:
        collector.add("hash_mismatch")
    if type(declaration.size_bytes) is not int or declaration.size_bytes != len(data):
        collector.add("size_mismatch")


# {
#   "責務": "形式を判定して中身を検査する",
#   "処理": ["実行fileやscriptのmagicを先に判定する", "zip・非圧縮tarは走査し、JSONは解析できることを確認する",
#     "それ以外は人の確認にする"],
#   "引数": {"data": "内容", "collector": "所見の収集先"},
#   "戻り値": []
# }
def _check_content(data: bytes, collector: _Collector) -> None:
    head = data[:_HEAD]
    if head.startswith(_EXECUTABLE_MAGIC):
        collector.add("executable")
    elif head.startswith(b"#!"):
        collector.add("script")
    elif head.startswith(_CONTAINER_MAGIC):
        collector.add("unsupported_container")
    elif head.startswith(_ZIP_MAGIC):
        _scan_archive(_scan_zip, data, collector)
    elif head[257:262] == b"ustar":
        _scan_archive(_scan_tar, data, collector)
    else:
        try:
            json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError):
            collector.add("unknown_format")


# {
#   "責務": "archiveの走査中の読取り失敗を、通過にせず破損の拒否にする",
#   "処理": ["走査を呼び、形式の例外をarchive_brokenにする"],
#   "引数": {"scan": "形式ごとの走査", "data": "内容", "collector": "所見の収集先"},
#   "戻り値": []
# }
def _scan_archive(
    scan: Callable[[bytes, _Collector], None], data: bytes, collector: _Collector
) -> None:
    try:
        scan(data, collector)
    except _READ_ERRORS:
        collector.add("archive_broken")


# {
#   "責務": "zipを展開先へ書かずに走査する",
#   "処理": ["1: 中央ディレクトリを解析する前に署名数で件数を抑える", "2: 宣言sizeと圧縮比を読む前に判定する",
#     "3: 中央ディレクトリ外のdataがないことを確認する", "4: entryの名前と種類を検査する",
#     "5: 無圧縮とdeflateの中身だけを読んで宣言sizeとCRCを確認する"],
#   "引数": {"data": "zipの内容", "collector": "所見の収集先"},
#   "戻り値": [],
#   "エラー": "破損や未対応の圧縮方式は例外（呼出元が拒否にする）"
# }
def _scan_zip(data: bytes, collector: _Collector) -> None:
    limits = collector.limits
    if data.count(_ZIP_CENTRAL_SIGNATURE) > limits.max_entries:
        collector.add("entry_limit")
        return
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        total = sum(info.file_size for info in entries)
        if total > limits.max_total_bytes or any(
            info.file_size > limits.max_entry_bytes for info in entries
        ):
            collector.add("size_limit")
            return
        if total > limits.ratio_floor_bytes and total > limits.max_ratio * len(data):
            collector.add("ratio_limit")
            return
        payloads = _zip_payloads(data, archive)
        if payloads is None:
            collector.add("archive_broken")
            return
        seen: set[str] = set()
        for info, payload in payloads:
            # filenameはOSの区切り変換やNULでの切り詰めを受けるため、元の名前を検査する。
            name = info.orig_filename
            _check_name(name, seen, collector)
            # 展開側が使う名前が元の名前と違う場合（unicode path拡張など）も検査する。
            if info.filename != name:
                _check_name(info.filename, set(), collector)
            kind = stat.S_IFMT(info.external_attr >> 16)
            if kind == stat.S_IFLNK:
                collector.add("link_entry", name)
            elif kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                collector.add("special_entry", name)
            elif info.flag_bits & 0x1:
                collector.add("encrypted_entry", name)
                _check_entry(info.filename, b"", collector)
            # Pythonの版によってはbzip2・lzmaの展開量を抑えられないため、開かない。
            elif info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                collector.add("unsupported_compression", name)
                _check_entry(info.filename, b"", collector)
            elif (head := _read_entry(info, payload)) is None:
                collector.add("archive_broken", name)
                return
            elif not info.is_dir():
                _check_entry(info.filename, head, collector)


# {
#   "責務": "zip全体が中央ディレクトリのentryだけで隙間なく構成されることを確認し、各entryの圧縮dataを返す",
#   "処理": ["1: 終端recordが末尾にあり、件数・位置・sizeが中央ディレクトリと一致することを確認する",
#     "2: 先頭から順にlocal headerを中央ディレクトリと照合する", "3: 孤立entry・重複・前後の付加dataを許さない"],
#   "引数": {"data": "zipの内容", "archive": "解析済みのzip"},
#   "戻り値": "list | None: (ZipInfo, 圧縮data)の列。不整合があればNone"
# }
def _zip_payloads(
    data: bytes, archive: zipfile.ZipFile
) -> list[tuple[zipfile.ZipInfo, bytes]] | None:
    entries = sorted(archive.infolist(), key=lambda item: item.header_offset)
    directory = archive.start_dir
    end = data.rfind(_ZIP_END_SIGNATURE)
    _, disk, start_disk, here, count, size, offset, comment = struct.unpack_from(
        "<4s4H2LH", data, end
    )
    if (
        (disk, start_disk, here, count) != (0, 0, len(entries), len(entries))
        or (offset, size) != (directory, end - directory)
        or end + 22 + comment != len(data)
        or b"PK" in data[end + 22 :]
    ):
        return None
    payloads = []
    position = 0
    for info in entries:
        if info.header_offset != position:
            return None
        signature, _, flags, method, _, _, crc, packed, plain, length, extra_length = (
            struct.unpack_from("<4s5H3L2H", data, position)
        )
        start = position + 30 + length + extra_length
        name = data[position + 30 : position + 30 + length]
        extra = data[position + 30 + length : start]
        encoding = "utf-8" if info.flag_bits & 0x800 else "cp437"
        if (
            signature != _ZIP_MAGIC[0]
            or name != info.orig_filename.encode(encoding)
            or (flags ^ info.flag_bits) & 0x809
            or method != info.compress_type
            or not _same_unicode_path(extra, name)
            or not _same_unicode_path(info.extra, name)
        ):
            return None
        position = start + info.compress_size
        payloads.append((info, data[start:position]))
        expected = (info.CRC, info.compress_size, info.file_size)
        zip64 = _extra_field(extra, 0x0001)
        if flags & 0x8:
            # 無圧縮は終端をdata内の署名探索に頼るため、中に別のentryを隠せる。
            if method == zipfile.ZIP_STORED:
                return None
            descriptor = struct.pack("<3L" if zip64 is None else "<LQQ", *expected)
            if data.startswith(b"PK\x07\x08" + descriptor, position):
                position += 4 + len(descriptor)
            elif data.startswith(descriptor, position):
                position += len(descriptor)
            else:
                return None
        else:
            if 0xFFFFFFFF in (packed, plain) and zip64 and len(zip64) >= 16:
                plain, packed = struct.unpack_from("<QQ", zip64)
            if (crc, packed, plain) != expected:
                return None
    return payloads if position == directory else None


# {
#   "責務": "zipの拡張fieldから指定IDの内容を取り出す",
#   "処理": ["IDとsizeの組を順に読む"],
#   "引数": {"extra": "拡張field列", "wanted": "ID"},
#   "戻り値": "bytes | None: 内容。なければNone"
# }
def _extra_field(extra: bytes, wanted: int) -> bytes | None:
    while len(extra) >= 4:
        identifier, size = struct.unpack_from("<2H", extra)
        if identifier == wanted:
            return extra[4 : 4 + size]
        extra = extra[4 + size :]
    return None


# {
#   "責務": "unicode path拡張が別名を持たないことを確認する（展開側によって使う名前が変わるため）",
#   "処理": ["拡張fieldがあれば名前部分を元の名前と比べる"],
#   "引数": {"extra": "拡張field列", "name": "headerの名前"},
#   "戻り値": "bool: 別名がなければTrue"
# }
def _same_unicode_path(extra: bytes, name: bytes) -> bool:
    field = _extra_field(extra, 0x7075)
    return field is None or field[5:] == name


# {
#   "責務": "無圧縮かdeflateの中身を上限つきで読み、宣言sizeとCRCに一致することを確認する",
#   "処理": ["少しずつ展開して実byte数を数え、宣言を超えた時点で打ち切る",
#     "deflateは圧縮dataを過不足なく使い切ることを確認する"],
#   "引数": {"info": "entry情報", "payload": "圧縮data"},
#   "戻り値": "bytes | None: 先頭byte。不一致ならNone",
#   "エラー": "壊れたdeflateはzlib.error（呼出元が拒否にする）"
# }
def _read_entry(info: zipfile.ZipInfo, payload: bytes) -> bytes | None:
    if info.compress_type == zipfile.ZIP_STORED:
        same = len(payload) == info.file_size and zlib.crc32(payload) == info.CRC
        return payload[:_HEAD] if same else None
    stream = zlib.decompressobj(-zlib.MAX_WBITS)
    head = b""
    total = 0
    checksum = 0
    while not stream.eof and total <= info.file_size:
        chunk = stream.decompress(payload, _CHUNK)
        payload = stream.unconsumed_tail
        if not chunk and not payload:
            break
        head = head or chunk[:_HEAD]
        total += len(chunk)
        checksum = zlib.crc32(chunk, checksum)
    same = (
        stream.eof
        and not stream.unused_data
        and total == info.file_size
        and checksum == info.CRC
    )
    return head if same else None


# {
#   "責務": "非圧縮tarを展開先へ書かずに走査する",
#   "処理": ["1: memberを1件ずつ読み、件数と宣言sizeを中身より先に判定する", "2: 名前と種類を検査する",
#     "3: 終端より後ろに0以外があれば、隠れたmemberや破損として拒否する"],
#   "引数": {"data": "tarの内容", "collector": "所見の収集先"},
#   "戻り値": [],
#   "エラー": "破損は例外（呼出元が拒否にする）"
# }
def _scan_tar(data: bytes, collector: _Collector) -> None:
    limits = collector.limits
    seen: set[str] = set()
    count = 0
    total = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        while (member := archive.next()) is not None:
            # base-256表記の負のsizeは、上限の合計を減らし読取り位置を戻すため拒否する。
            if member.size < 0:
                collector.add("archive_broken", member.name)
                return
            count += 1
            total += member.size
            if count > limits.max_entries:
                collector.add("entry_limit")
                return
            if member.size > limits.max_entry_bytes or total > limits.max_total_bytes:
                collector.add("size_limit")
                return
            _check_name(member.name, seen, collector)
            if member.issym() or member.islnk():
                collector.add("link_entry", member.name)
            elif member.sparse is not None or not (member.isreg() or member.isdir()):
                collector.add("special_entry", member.name)
            elif member.isreg():
                start = member.offset_data
                if start + member.size > len(data):
                    collector.add("archive_broken", member.name)
                    return
                _check_entry(
                    member.name,
                    data[start : start + min(member.size, _HEAD)],
                    collector,
                )
        if data[archive.offset :].strip(b"\0"):
            collector.add("archive_broken")


# {
#   "責務": "archive内の名前が展開先の外や別の名前になり得ないかを検査する",
#   "処理": ["両方の区切り文字で分割する", "絶対path・drive・..・不正な要素・大文字小文字違いの重複を所見にする"],
#   "引数": {"name": "entry名", "seen": "既出の正規化名", "collector": "所見の収集先"},
#   "戻り値": []
# }
def _check_name(name: str, seen: set[str], collector: _Collector) -> None:
    normalized = name.replace("\\", "/")
    parts = normalized.removesuffix("/").split("/")
    if normalized.startswith("/"):
        collector.add("path_absolute", name)
    elif ":" in normalized:
        collector.add("path_drive", name)
    elif ".." in parts:
        collector.add("path_traversal", name)
    elif any(not part.isprintable() or part.rstrip(". ") != part for part in parts) or (
        "" in parts
    ):
        collector.add("path_invalid", name)
    key = "/".join(parts).casefold()
    if key in seen:
        collector.add("duplicate_entry", name)
    seen.add(key)


# {
#   "責務": "entryの拡張子と先頭byteから危険な内容を検出する",
#   "処理": ["実行file・script・直列化形式・入れ子archiveの順に1件だけ所見にする"],
#   "引数": {"name": "entry名", "head": "先頭byte", "collector": "所見の収集先"},
#   "戻り値": []
# }
def _check_entry(name: str, head: bytes, collector: _Collector) -> None:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = base.rpartition(".")[2].casefold() if "." in base else ""
    if suffix in _EXECUTABLE_SUFFIXES or head.startswith(_EXECUTABLE_MAGIC):
        collector.add("executable", name)
    elif suffix in _SCRIPT_SUFFIXES or head.startswith(b"#!"):
        collector.add("script", name)
    elif suffix in _PICKLE_SUFFIXES or head.startswith(_PICKLE_MAGIC):
        collector.add("unsafe_serialization", name)
    elif (
        suffix in _ARCHIVE_SUFFIXES
        or head.startswith(_ZIP_MAGIC + _CONTAINER_MAGIC)
        or head[257:262] == b"ustar"
    ):
        collector.add("nested_archive", name)
