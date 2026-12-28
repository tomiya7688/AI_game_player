"""External Artifact Scanner（Issue #272）の試験。悪性fixtureはmemory上で作る。"""

from __future__ import annotations

import hashlib
import io
import os
import stat
import struct
import tarfile
import tempfile
import unittest
import zipfile
import zlib
from dataclasses import replace
from pathlib import Path

from ai_game_player.artifact_scanner import (
    SCAN_REPORT_SCHEMA_VERSION,
    ArtifactDeclaration,
    ScanLimits,
    ScanReport,
    scan_artifact,
)


# {
#   "責務": "名前と内容の組からzipのbyte列を作る",
#   "処理": ["ZipInfoの名前を書換えず、指定のmodeと圧縮方式で書く"],
#   "引数": {"entries": "(名前, 内容)の列", "mode": "unix mode", "compression": "圧縮方式"},
#   "戻り値": "bytes: zip"
# }
def _zip(
    *entries: tuple[str, bytes],
    mode: int = 0,
    compression: int = zipfile.ZIP_STORED,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries:
            info = zipfile.ZipInfo("placeholder")
            # WindowsでもZipInfoの区切り文字変換を受けないように後から代入する。
            info.filename = name
            info.compress_type = compression
            info.external_attr = mode << 16
            archive.writestr(info, content)
    return buffer.getvalue()


# {
#   "責務": "seekできない出力へ書き、data descriptor付きのzipを作る",
#   "処理": ["seekを持たないbufferへ書く"],
#   "引数": {"compression": "圧縮方式"},
#   "戻り値": "bytes: zip"
# }
def _streamed_zip(compression: int) -> bytes:
    class _Unseekable(io.RawIOBase):
        def __init__(self) -> None:
            self.buffer = bytearray()

        def writable(self) -> bool:
            return True

        def write(self, data: object) -> int:
            self.buffer += bytes(data)  # type: ignore[arg-type]
            return len(bytes(data))  # type: ignore[arg-type]

    target = _Unseekable()
    with zipfile.ZipFile(target, "w", compression) as archive:
        archive.writestr("a", b"payload")
    return bytes(target.buffer)


# {
#   "責務": "TarInfoの組から非圧縮tarのbyte列を作る",
#   "処理": ["内容を持つmemberはsizeを合わせて書く"],
#   "引数": {"members": "(TarInfo, 内容)の列"},
#   "戻り値": "bytes: tar"
# }
def _tar(*members: tuple[tarfile.TarInfo, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for info, content in members:
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


# {
#   "責務": "scannerの判定と理由コードを確認する",
#   "フィールド": {"directory": "試験ごとの一時directory"}
# }
class ArtifactScannerTests(unittest.TestCase):
    # {
    #   "責務": "一時directoryを用意する",
    #   "処理": ["TemporaryDirectoryを作り、終了時に消す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    # {
    #   "責務": "byte列をfileに置いて正しい宣言で検査する",
    #   "処理": ["実測のhashとsizeで宣言を作り、指定項目だけ差し替えて検査する"],
    #   "引数": {"payload": "対象の内容", "limits": "上限", "changes": "宣言の差替え"},
    #   "戻り値": "ScanReport: 検査結果"
    # }
    def scan(
        self, payload: bytes, limits: ScanLimits | None = None, **changes: object
    ) -> ScanReport:
        path = self.directory / "artifact.bin"
        path.write_bytes(payload)
        declaration = ArtifactDeclaration(
            artifact_type="model",
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            license="MIT",
            source="local test",
            publisher="Tomiya",
        )
        return scan_artifact(
            path,
            replace(declaration, **changes),  # type: ignore[arg-type]
            limits=limits or ScanLimits(),
            clock=lambda: 123,
        )

    # {
    #   "責務": "判定と理由コードを照合する",
    #   "処理": ["verdictの一致と、codeがfindingsに含まれることを確認する"],
    #   "引数": {"report": "検査結果", "verdict": "期待する判定", "code": "期待する理由"},
    #   "戻り値": []
    # }
    def assert_finding(self, report: ScanReport, verdict: str, code: str) -> None:
        self.assertEqual(report.verdict, verdict, report.findings)
        self.assertIn(code, [finding.code for finding in report.findings])

    # {
    #   "責務": "正常なzipは所見なしになり、reportが版つきであることを確認する",
    #   "処理": ["正常な対象を検査し、to_dictの内容を確認する", "対象以外のfileが増えないことを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_clean_archive_has_no_findings(self) -> None:
        payload = _zip(("weights/model.bin", b"data"), ("README.txt", b"hello"))
        report = self.scan(payload)
        self.assertEqual(report.verdict, "no_findings")
        value = report.to_dict()
        self.assertEqual(value["schema_version"], SCAN_REPORT_SCHEMA_VERSION)
        self.assertEqual(value["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(value["scanned_at_ms"], 123)
        self.assertEqual(value["findings"], [])
        self.assertEqual(os.listdir(self.directory), ["artifact.bin"])

    # {
    #   "責務": "宣言の欠落・不一致を拒否することを確認する",
    #   "処理": ["項目ごとに欠落や不一致を与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_declaration_problems_are_denied(self) -> None:
        payload = b'{"events": []}'
        cases = (
            ({"sha256": None}, "hash_missing"),
            ({"sha256": "0" * 64}, "hash_mismatch"),
            ({"size_bytes": 1}, "size_mismatch"),
            ({"size_bytes": None}, "size_mismatch"),
            ({"license": None}, "license_missing"),
            ({"license": "  "}, "license_missing"),
            ({"license": "NOASSERTION"}, "license_missing"),
            ({"source": None}, "provenance_missing"),
            ({"publisher": "unknown"}, "provenance_missing"),
        )
        for changes, code in cases:
            with self.subTest(changes=changes):
                self.assert_finding(self.scan(payload, **changes), "rejected", code)

    # {
    #   "責務": "危険なentry名を拒否することを確認する",
    #   "処理": ["絶対path・drive・..・制御文字などをzipとtarで与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unsafe_entry_names_are_denied(self) -> None:
        cases = (
            ("/etc/passwd", "path_absolute"),
            ("\\\\server\\share\\x", "path_absolute"),
            ("C:/windows/x", "path_drive"),
            ("a/b:stream", "path_drive"),
            ("../x", "path_traversal"),
            ("a\\..\\..\\x", "path_traversal"),
            ("a//b", "path_invalid"),
            ("a/.. /b", "path_invalid"),
            ("a/x\n", "path_invalid"),
        )
        for name, code in cases:
            with self.subTest(name=name):
                self.assert_finding(self.scan(_zip((name, b"x"))), "rejected", code)
                self.assert_finding(
                    self.scan(_tar((tarfile.TarInfo(name), b"x"))), "rejected", code
                )

    # {
    #   "責務": "大文字小文字だけが違う名前を重複として拒否することを確認する",
    #   "処理": ["2件のentryを持つzipを検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_duplicate_names_are_denied(self) -> None:
        payload = _zip(("a/File", b"1"), ("a/file", b"2"))
        self.assert_finding(self.scan(payload), "rejected", "duplicate_entry")

    # {
    #   "責務": "linkと特殊fileを拒否することを確認する",
    #   "処理": ["zipのunix modeとtarのmember種別で与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_links_and_special_entries_are_denied(self) -> None:
        link = _zip(("link", b"/etc"), mode=stat.S_IFLNK | 0o777)
        self.assert_finding(self.scan(link), "rejected", "link_entry")
        fifo = _zip(("pipe", b""), mode=stat.S_IFIFO | 0o600)
        self.assert_finding(self.scan(fifo), "rejected", "special_entry")
        for kind, code in (
            (tarfile.SYMTYPE, "link_entry"),
            (tarfile.LNKTYPE, "link_entry"),
            (tarfile.CHRTYPE, "special_entry"),
        ):
            info = tarfile.TarInfo("entry")
            info.type = kind
            info.linkname = "../outside"
            with self.subTest(kind=kind):
                self.assert_finding(self.scan(_tar((info, b""))), "rejected", code)

    # {
    #   "責務": "件数・size・圧縮比・対象sizeの上限を拒否することを確認する",
    #   "処理": ["小さい上限を与えて超過させる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_limits_are_denied(self) -> None:
        three = _zip(("a", b"x" * 10), ("b", b"x" * 10), ("c", b"x" * 10))
        tar = _tar(*((tarfile.TarInfo(name), b"x" * 10) for name in "abc"))
        for payload in (three, tar):
            for limits, code in (
                (ScanLimits(max_entries=2), "entry_limit"),
                (ScanLimits(max_entry_bytes=9), "size_limit"),
                (ScanLimits(max_total_bytes=25), "size_limit"),
                (ScanLimits(max_artifact_bytes=10), "artifact_too_large"),
            ):
                with self.subTest(code=code, size=len(payload)):
                    self.assert_finding(
                        self.scan(payload, limits=limits), "rejected", code
                    )
        bomb = _zip(("zero", b"\0" * 100_000), compression=zipfile.ZIP_DEFLATED)
        limits = ScanLimits(max_ratio=10, ratio_floor_bytes=1_000)
        self.assert_finding(self.scan(bomb, limits=limits), "rejected", "ratio_limit")

    # {
    #   "責務": "所見の上限で切り詰めても判定が変わらないことを確認する",
    #   "処理": ["reviewが先に埋まった後のdenyでもrejectedになることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_truncated_findings_keep_the_verdict(self) -> None:
        payload = _zip(("a.pkl", b"x"), ("b.pkl", b"x"), ("../c", b"x"))
        report = self.scan(payload, limits=ScanLimits(max_findings=1))
        self.assertEqual(report.verdict, "rejected")
        self.assertTrue(report.truncated)
        self.assertEqual(len(report.findings), 1)

    # {
    #   "責務": "実行fileは拒否し、scriptは型で判定が変わることを確認する",
    #   "処理": ["magicと拡張子で与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_executables_and_scripts(self) -> None:
        for name, content in (
            ("a.exe", b"x"),
            ("data.bin", b"MZ\x90\x00"),
            ("lib", b"\x7fELF\x02"),
        ):
            with self.subTest(name=name):
                report = self.scan(_zip((name, content)), artifact_type="plugin")
                self.assert_finding(report, "rejected", "executable")
        self.assert_finding(self.scan(b"MZ\x90\x00"), "rejected", "executable")
        for name, content in (("run.py", b"print()"), ("run", b"#!/bin/sh\n")):
            payload = _zip((name, content))
            with self.subTest(name=name):
                self.assert_finding(self.scan(payload), "rejected", "script")
                self.assert_finding(
                    self.scan(payload, artifact_type="plugin"),
                    "manual_review",
                    "script",
                )

    # {
    #   "責務": "未知の型・形式・中身を検査できないものが人の確認になることを確認する",
    #   "処理": ["未知の型、不明な形式、圧縮container、入れ子、直列化形式、暗号化を与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_things_need_manual_review(self) -> None:
        self.assert_finding(
            self.scan(b"{}", artifact_type="firmware"),
            "manual_review",
            "unknown_artifact_type",
        )
        self.assert_finding(self.scan(b"\x00\x01"), "manual_review", "unknown_format")
        self.assert_finding(self.scan(b"{broken"), "manual_review", "unknown_format")
        self.assert_finding(
            self.scan(b"\x1f\x8b\x08\x00"), "manual_review", "unsupported_container"
        )
        self.assert_finding(
            self.scan(_zip(("inner.zip", _zip(("a", b"x"))))),
            "manual_review",
            "nested_archive",
        )
        self.assert_finding(
            self.scan(_zip(("weights.pkl", b"x"))),
            "manual_review",
            "unsafe_serialization",
        )
        encrypted = bytearray(_zip(("a", b"x")))
        # local headerと中央ディレクトリの暗号化flagを立てる。
        encrypted[6] |= 1
        encrypted[encrypted.index(b"PK\x01\x02") + 8] |= 1
        self.assert_finding(
            self.scan(bytes(encrypted)), "manual_review", "encrypted_entry"
        )
        # 暗号化されていても、名前が実行fileなら拒否する。
        program = bytearray(_zip(("a.exe", b"x")))
        program[6] |= 1
        program[program.index(b"PK\x01\x02") + 8] |= 1
        self.assert_finding(self.scan(bytes(program)), "rejected", "executable")

    # {
    #   "責務": "展開量を抑えられない圧縮方式を、開かずに人の確認へ送ることを確認する",
    #   "処理": ["bzip2とlzmaのentryを検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unbounded_compression_is_not_opened(self) -> None:
        for compression in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            payload = _zip(("a", b"x"), compression=compression)
            with self.subTest(compression=compression):
                self.assert_finding(
                    self.scan(payload), "manual_review", "unsupported_compression"
                )

    # {
    #   "責務": "壊れた・隠しmemberを持つarchiveを拒否することを確認する",
    #   "処理": ["CRC不一致、途中切れ、壊れたtar headerの後ろのmemberを与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_broken_archives_are_denied(self) -> None:
        corrupted = bytearray(_zip(("a", b"payload")))
        corrupted[corrupted.index(b"payload")] ^= 0xFF
        self.assert_finding(self.scan(bytes(corrupted)), "rejected", "archive_broken")
        self.assert_finding(
            self.scan(_zip(("a", b"x"))[:20]), "rejected", "archive_broken"
        )
        tar = bytearray(
            _tar((tarfile.TarInfo("a"), b"x"), (tarfile.TarInfo("../b"), b"y"))
        )
        # 2件目のheaderを壊すと、tarfileは終端とみなして読み進めない。
        tar[1024 + 148] = ord("9")
        self.assert_finding(self.scan(bytes(tar)), "rejected", "archive_broken")

    # {
    #   "責務": "中央ディレクトリにないlocal entryや隙間を持つzipを拒否することを確認する",
    #   "処理": ["前置・中間の孤立entry、末尾の付加data、local名の食違いを与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_entries_outside_the_central_directory_are_denied(self) -> None:
        clean = _zip(("a", b"x"))
        hidden = _zip(("../evil", b"y"))
        hidden_local = hidden[: hidden.index(b"PK\x01\x02")]
        start = clean.index(b"PK\x01\x02")
        between = bytearray(clean[:start] + hidden_local + clean[start:])
        end = between.rindex(b"PK\x05\x06")
        struct.pack_into("<L", between, end + 16, start + len(hidden_local))
        renamed = bytearray(_zip(("safe.txt", b"x")))
        renamed[30:38] = b"evil.exe"
        for label, payload in (
            ("between", bytes(between)),
            ("prefix", hidden_local + clean),
            ("trailing", clean + hidden_local),
            ("local_name", bytes(renamed)),
        ):
            with self.subTest(label=label):
                self.assert_finding(self.scan(payload), "rejected", "archive_broken")

    # {
    #   "責務": "宣言sizeより大きく展開されるentryを拒否することを確認する",
    #   "処理": ["両headerのsizeとCRCを先頭部分の値へ書き換える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_understated_entry_size_is_denied(self) -> None:
        content = b"A" * 1000
        payload = bytearray(_zip(("a", content), compression=zipfile.ZIP_DEFLATED))
        central = payload.index(b"PK\x01\x02")
        for crc_at, size_at in ((14, 22), (central + 16, central + 24)):
            struct.pack_into("<L", payload, crc_at, zlib.crc32(content[:10]))
            struct.pack_into("<L", payload, size_at, 10)
        self.assert_finding(self.scan(bytes(payload)), "rejected", "archive_broken")

    # {
    #   "責務": "unicode path拡張で別名を持つentryを拒否することを確認する",
    #   "処理": ["元の名前と違う名前を拡張fieldに持たせる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_alternate_unicode_path_is_denied(self) -> None:
        name = b"../evil"
        field = struct.pack("<BL", 1, zlib.crc32(b"a")) + name
        info = zipfile.ZipInfo("a")
        info.extra = struct.pack("<HH", 0x7075, len(field)) + field
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(info, b"x")
        self.assert_finding(self.scan(buffer.getvalue()), "rejected", "archive_broken")

    # {
    #   "責務": "data descriptorはdeflateだけを通すことを確認する",
    #   "処理": ["seekできない出力で作ったzipを検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_data_descriptor(self) -> None:
        report = self.scan(_streamed_zip(zipfile.ZIP_DEFLATED))
        self.assertEqual(report.verdict, "no_findings", report.findings)
        self.assert_finding(
            self.scan(_streamed_zip(zipfile.ZIP_STORED)), "rejected", "archive_broken"
        )

    # {
    #   "責務": "読めない対象を通さないことを確認する",
    #   "処理": ["存在しないpathとdirectoryを検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unreadable_artifact_is_denied(self) -> None:
        declaration = ArtifactDeclaration(artifact_type="model")
        for path in (self.directory / "missing", self.directory):
            with self.subTest(path=path):
                report = scan_artifact(path, declaration)
                self.assert_finding(report, "rejected", "artifact_unreadable")
                self.assertIsNone(report.sha256)


if __name__ == "__main__":
    unittest.main()
