"""External Artifact Intake Manifest / Quarantine（Issue #271）の試験。外部fileは一時directoryに作る。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from ai_game_player import artifact_intake
from ai_game_player.artifact_intake import (
    INTAKE_TRANSITIONS,
    STATE_APPROVED,
    STATE_RECEIVED,
    STATE_REJECTED,
    STATE_SCANNING,
    ArtifactIntake,
    IntakeError,
    IntakeManifest,
    is_allowed_transition,
    load_manifest,
)
from ai_game_player.artifact_scanner import (
    VERDICT_MANUAL_REVIEW,
    VERDICT_NO_FINDINGS,
    VERDICT_REJECTED,
    ArtifactDeclaration,
    ScanReport,
    scan_artifact,
)
from ai_game_player.atomic_json import stage_json_write

SAMPLE = b"external model bytes"
ALL_STATES = (STATE_RECEIVED, STATE_SCANNING, STATE_APPROVED, STATE_REJECTED)


# {
#   "責務": "内容からsha256の16進文字列を作る",
#   "処理": ["hashlib.sha256で計算し、64桁の小文字hexにする"],
#   "引数": {"data": "bytes列"},
#   "戻り値": "str: sha256の16進文字列"
# }
def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# {
#   "責務": "scanner結果の代用として、指定verdictと実測hashのreportを作る",
#   "処理": ["ScanReportを所見なしで組み立てる"],
#   "引数": {"verdict": "判定", "sha256": "報告するhash"},
#   "戻り値": "ScanReport: 試験用のreport"
# }
def _report(verdict: str, sha256: str) -> ScanReport:
    return ScanReport(
        verdict=verdict,
        artifact_type="model",
        sha256=sha256,
        size_bytes=len(SAMPLE),
        findings=(),
        truncated=False,
        scanned_at_ms=0,
    )


# {
#   "責務": "directoryへのリンクを作る（Windowsはjunction、それ以外はsymlink）",
#   "処理": ["Windowsは_winapi.CreateJunctionで作り、それ以外はos.symlinkで作る"],
#   "引数": {"link": "作るリンクの場所", "target": "リンク先のdirectory"},
#   "戻り値": []
# }
def _make_directory_link(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


# {
#   "責務": "artifact_intakeの受入・遷移・昇格・解決を、一時directoryの実fileで検査する",
#   "フィールド": {
#     "base": "一時directory",
#     "root": "試験用のArtifact Store root",
#     "source": "外部fileの見立て（受入の元）",
#     "intake": "受入の操作対象"
#   }
# }
class ArtifactIntakeTest(unittest.TestCase):
    # {
    #   "責務": "各試験に、一時rootと外部fileの置き場を用意する",
    #   "処理": ["一時directoryを作り、後始末を登録する", "外部fileをSAMPLEで作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "store"
        self.source = self.base / "download.bin"
        self.source.write_bytes(SAMPLE)
        self.intake = ArtifactIntake(self.root)

    # {
    #   "責務": "外部fileを作って受入し、受入で得たartifact_idを返す",
    #   "処理": ["dataをfileへ書き、宣言の既定値（dataに一致するhash・size）と上書き値で受入する"],
    #   "引数": {"data": "外部fileの内容", "overrides": "宣言の上書き"},
    #   "戻り値": "str: 受入したartifact_id"
    # }
    def _receive(self, data: bytes = SAMPLE, **overrides: object) -> str:
        self.source.write_bytes(data)
        fields: dict[str, object] = {
            "artifact_type": "model",
            "source": "example-source",
            "publisher": "example-publisher",
            "license": "MIT",
            "sha256": _digest(data),
            "size_bytes": len(data),
        }
        fields.update(overrides)
        return self.intake.receive(self.source, **fields)  # type: ignore[arg-type]

    # {
    #   "責務": "quarantine内のmanifestを指定stateへ強制的に書き換える（遷移表を迂回する試験用）",
    #   "処理": ["既存manifestを読み、stateだけ置換して原子的に書く"],
    #   "引数": {"artifact_id": "対象", "state": "設定する状態"},
    #   "戻り値": []
    # }
    def _force_state(self, artifact_id: str, state: str) -> None:
        path = self._manifest_path(artifact_id)
        manifest = load_manifest(path)
        stage_json_write(path, replace(manifest, state=state).to_json_value()).publish()

    # {
    #   "責務": "quarantine内のmanifestの場所を返す",
    #   "処理": ["root/intake/quarantine/<id>/manifest.json を組み立てる"],
    #   "引数": {"artifact_id": "対象"},
    #   "戻り値": "Path: manifestの場所"
    # }
    def _manifest_path(self, artifact_id: str) -> Path:
        return self.root / "intake" / "quarantine" / artifact_id / "manifest.json"

    # {
    #   "責務": "受入の正常系で、quarantineにreceivedのmanifestとpayloadが置かれることを確認する",
    #   "処理": ["受入し、approvedが空で、manifestの値とpayloadの内容を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_writes_received_manifest_to_quarantine(self) -> None:
        artifact_id = self._receive()
        manifest = load_manifest(self._manifest_path(artifact_id))
        self.assertEqual(manifest.state, STATE_RECEIVED)
        self.assertEqual(manifest.sha256, _digest(SAMPLE))
        self.assertEqual(manifest.size_bytes, len(SAMPLE))
        self.assertEqual(manifest.artifact_type, "model")
        self.assertIsNone(manifest.scan_verdict)
        payload = self.root / "intake" / "quarantine" / artifact_id / "payload"
        self.assertEqual(payload.read_bytes(), SAMPLE)
        self.assertEqual(list((self.root / "intake" / "approved").iterdir()), [])

    # {
    #   "責務": "宣言したhashと実測が違う受入を拒否し、残骸を残さないことを確認する",
    #   "処理": ["誤ったsha256で受入し、IntakeErrorと空のquarantineを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_rejects_hash_mismatch_without_residue(self) -> None:
        with self.assertRaises(IntakeError):
            self._receive(sha256="0" * 64)
        self.assertEqual(list((self.root / "intake" / "quarantine").iterdir()), [])

    # {
    #   "責務": "宣言したsizeと実測が違う受入を拒否することを確認する",
    #   "処理": ["誤ったsize_bytesで受入し、IntakeErrorを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_rejects_size_mismatch(self) -> None:
        with self.assertRaises(IntakeError):
            self._receive(size_bytes=len(SAMPLE) + 1)

    # {
    #   "責務": "上限を超える外部fileの受入を拒否することを確認する",
    #   "処理": ["上限を1byteに下げ、SAMPLEを受入してIntakeErrorを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_rejects_over_size_limit(self) -> None:
        with mock.patch.object(artifact_intake, "MAX_INTAKE_BYTES", 1):
            with self.assertRaises(IntakeError):
                self._receive()

    # {
    #   "責務": "未知の型・未記入のlicenseを受入で拒否することを確認する",
    #   "処理": ["未知の型と仮の値のlicenseをそれぞれ受入し、IntakeErrorを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_rejects_unknown_type_and_placeholder_license(self) -> None:
        with self.assertRaises(IntakeError):
            self._receive(artifact_type="exe")
        with self.assertRaises(IntakeError):
            self._receive(license="unknown")

    # {
    #   "責務": "不正な形式のartifact_idを拒否し、traversalに使えないことを確認する",
    #   "処理": ["traversalを含む値・大文字・空文字でresolveし、IntakeErrorを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_invalid_artifact_id_is_rejected(self) -> None:
        for value in ("../x", "A" * 32, "", "g" * 32):
            with self.subTest(value=value):
                with self.assertRaises(IntakeError):
                    self.intake.resolve_approved(value)

    # {
    #   "責務": "symlinkの外部fileを受入で拒否することを確認する",
    #   "処理": ["symlinkを作り、受入してIntakeErrorを確かめる（作れない環境はskip）"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_rejects_symlink_source(self) -> None:
        link = self.base / "link.bin"
        try:
            os.symlink(self.source, link)
        except OSError:
            self.skipTest("symlinkを作れない環境")
        with self.assertRaises(IntakeError):
            self.intake.receive(
                link,
                artifact_type="model",
                source="example-source",
                publisher="example-publisher",
                license="MIT",
                sha256=_digest(SAMPLE),
                size_bytes=len(SAMPLE),
            )

    # {
    #   "責務": "受入の途中で書換えに失敗しても、stagingとquarantineに残骸を残さないことを確認する",
    #   "処理": ["quarantineへのrenameを失敗させて受入し、quarantineが空で残ることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_rename_failure_removes_staging(self) -> None:
        def failing_rename(src: str, dst: str) -> None:
            raise OSError("injected rename failure")

        intake = ArtifactIntake(self.root, rename=failing_rename)
        with self.assertRaises(IntakeError):
            intake.receive(
                self.source,
                artifact_type="model",
                source="example-source",
                publisher="example-publisher",
                license="MIT",
                sha256=_digest(SAMPLE),
                size_bytes=len(SAMPLE),
            )
        self.assertEqual(list((self.root / "intake" / "quarantine").iterdir()), [])

    # {
    #   "責務": "状態遷移表が許す3つの遷移だけを許可することを確認する",
    #   "処理": ["4×4の全ての組で、許可表と判定関数の結果が一致することを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_transition_table_allows_only_three_moves(self) -> None:
        expected = {
            (STATE_RECEIVED, STATE_SCANNING),
            (STATE_SCANNING, STATE_APPROVED),
            (STATE_SCANNING, STATE_REJECTED),
        }
        self.assertEqual(set(INTAKE_TRANSITIONS), expected)
        for current in ALL_STATES:
            for target in ALL_STATES:
                with self.subTest(current=current, target=target):
                    self.assertEqual(
                        is_allowed_transition(current, target),
                        (current, target) in expected,
                    )

    # {
    #   "責務": "advanceが遷移表どおりに許可・拒否し、拒否時はmanifestを変えないことを確認する",
    #   "処理": ["全ての組で現在の状態を置き、許可なら遷移、拒否ならIntakeErrorとmanifest不変を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_advance_follows_table_for_all_pairs(self) -> None:
        for current in ALL_STATES:
            for target in ALL_STATES:
                with self.subTest(current=current, target=target):
                    artifact_id = self._receive()
                    self._force_state(artifact_id, current)
                    if is_allowed_transition(current, target):
                        manifest = self.intake.advance(
                            artifact_id, expected=current, to=target
                        )
                        self.assertEqual(manifest.state, target)
                    else:
                        with self.assertRaises(IntakeError):
                            self.intake.advance(
                                artifact_id, expected=current, to=target
                            )
                        self.assertEqual(
                            load_manifest(self._manifest_path(artifact_id)).state,
                            current,
                        )

    # {
    #   "責務": "期待する現在の状態とmanifestが食い違う遷移を拒否することを確認する",
    #   "処理": ["receivedのartifactへ、期待値scanningでscanning遷移を試し、IntakeErrorを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_advance_rejects_wrong_expected_state(self) -> None:
        artifact_id = self._receive()
        with self.assertRaises(IntakeError):
            self.intake.advance(artifact_id, expected=STATE_SCANNING, to=STATE_APPROVED)
        self.assertEqual(
            load_manifest(self._manifest_path(artifact_id)).state, STATE_RECEIVED
        )

    # {
    #   "責務": "scanを経てno_findingsのartifactがapprovedになり、昇格後にruntimeが解決できることを確認する",
    #   "処理": ["受入、scanning、no_findingsのreport、昇格、解決を順に行い、各段の状態を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_no_findings_is_approved_then_promoted_and_resolved(self) -> None:
        artifact_id = self._receive()
        self.intake.begin_scan(artifact_id)
        manifest = self.intake.finish_scan(
            artifact_id, _report(VERDICT_NO_FINDINGS, _digest(SAMPLE))
        )
        self.assertEqual(manifest.state, STATE_APPROVED)
        self.assertEqual(manifest.scan_verdict, VERDICT_NO_FINDINGS)

        approved_dir = self.intake.promote(artifact_id)
        self.assertEqual(approved_dir, self.root / "intake" / "approved" / artifact_id)
        self.assertFalse((self.root / "intake" / "quarantine" / artifact_id).exists())
        payload = self.intake.resolve_approved(artifact_id)
        self.assertEqual(payload.read_bytes(), SAMPLE)

    # {
    #   "責務": "manual_reviewとrejectedのreportでは承認されず、昇格も解決もできないことを確認する",
    #   "処理": ["それぞれのverdictでscanし、rejectedになり、promoteとresolveがIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_review_and_rejected_verdicts_are_not_approved(self) -> None:
        for verdict in (VERDICT_MANUAL_REVIEW, VERDICT_REJECTED):
            with self.subTest(verdict=verdict):
                artifact_id = self._receive()
                self.intake.begin_scan(artifact_id)
                manifest = self.intake.finish_scan(
                    artifact_id, _report(verdict, _digest(SAMPLE))
                )
                self.assertEqual(manifest.state, STATE_REJECTED)
                with self.assertRaises(IntakeError):
                    self.intake.promote(artifact_id)
                with self.assertRaises(IntakeError):
                    self.intake.resolve_approved(artifact_id)

    # {
    #   "責務": "実際のscannerの判定から、approvedになるのがno_findingsの時だけであることを確認する",
    #   "処理": ["zipのpath traversalを含むfileを受入して実scanし、rejectedになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_real_scanner_result_drives_state(self) -> None:
        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("../escape.txt", b"x")
        data = buffer.getvalue()
        artifact_id = self._receive(data, artifact_type="mod")
        manifest = self.intake.begin_scan(artifact_id)
        report = scan_artifact(
            self._payload_path(artifact_id), manifest.to_declaration()
        )
        result = self.intake.finish_scan(artifact_id, report)
        self.assertEqual(report.verdict, VERDICT_REJECTED)
        self.assertEqual(result.state, STATE_REJECTED)

    # {
    #   "責務": "quarantine内のpayloadの場所を返す",
    #   "処理": ["root/intake/quarantine/<id>/payload を組み立てる"],
    #   "引数": {"artifact_id": "対象"},
    #   "戻り値": "Path: payloadの場所"
    # }
    def _payload_path(self, artifact_id: str) -> Path:
        return self.root / "intake" / "quarantine" / artifact_id / "payload"

    # {
    #   "責務": "scannerのhashと受入hashが違うreportを拒否することを確認する",
    #   "処理": ["scanningのartifactへ別hashのreportを渡し、IntakeErrorを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_finish_scan_rejects_report_for_other_hash(self) -> None:
        artifact_id = self._receive()
        self.intake.begin_scan(artifact_id)
        with self.assertRaises(IntakeError):
            self.intake.finish_scan(artifact_id, _report(VERDICT_NO_FINDINGS, "1" * 64))
        self.assertEqual(
            load_manifest(self._manifest_path(artifact_id)).state, STATE_SCANNING
        )

    # {
    #   "責務": "receivedを飛ばしてscanningへ進む要求や、2回目のbegin_scanを拒否することを確認する",
    #   "処理": ["begin_scanを2回呼び、2回目でIntakeErrorを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_begin_scan_twice_is_rejected(self) -> None:
        artifact_id = self._receive()
        self.intake.begin_scan(artifact_id)
        with self.assertRaises(IntakeError):
            self.intake.begin_scan(artifact_id)

    # {
    #   "責務": "承認前のartifactをruntimeが解決しないことを確認する",
    #   "処理": ["received・scanningの状態で、resolve_approvedがIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_resolve_refuses_unapproved_artifacts(self) -> None:
        artifact_id = self._receive()
        with self.assertRaises(IntakeError):
            self.intake.resolve_approved(artifact_id)
        self.intake.begin_scan(artifact_id)
        with self.assertRaises(IntakeError):
            self.intake.resolve_approved(artifact_id)

    # {
    #   "責務": "quarantine中に書換えられたpayloadを昇格で拒否し、approvedに残さないことを確認する",
    #   "処理": ["approvedにした後にpayloadを書換え、promoteがIntakeErrorになりapprovedが空のままか確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_promote_rejects_tampered_payload(self) -> None:
        artifact_id = self._approve()
        self._payload_path(artifact_id).write_bytes(b"tampered bytes!!")
        with self.assertRaises(IntakeError):
            self.intake.promote(artifact_id)
        self.assertFalse((self.root / "intake" / "approved" / artifact_id).exists())

    # {
    #   "責務": "scanを経てapprovedになったartifactを返す",
    #   "処理": ["受入、scanning、no_findingsのfinish_scanまでを行い、artifact_idを返す"],
    #   "引数": {},
    #   "戻り値": "str: approvedになったartifact_id"
    # }
    def _approve(self) -> str:
        artifact_id = self._receive()
        self.intake.begin_scan(artifact_id)
        self.intake.finish_scan(
            artifact_id, _report(VERDICT_NO_FINDINGS, _digest(SAMPLE))
        )
        return artifact_id

    # {
    #   "責務": "昇格後に承認済みpayloadが書換えられたら、runtimeの解決が拒否することを確認する",
    #   "処理": ["昇格後にapproved側のpayloadを書換え、resolve_approvedがIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_resolve_rejects_tampered_approved_payload(self) -> None:
        artifact_id = self._approve()
        self.intake.promote(artifact_id)
        (self.root / "intake" / "approved" / artifact_id / "payload").write_bytes(b"x")
        with self.assertRaises(IntakeError):
            self.intake.resolve_approved(artifact_id)

    # {
    #   "責務": "昇格のrename失敗でapprovedに残骸が出ず、再試行で昇格できることを確認する",
    #   "処理": ["approvedへのrenameだけ失敗させ、approvedが空・quarantineが残ることを確かめ、正常なintakeで再試行する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_promote_rename_failure_leaves_no_residue_and_can_retry(self) -> None:
        artifact_id = self._approve()

        def failing_rename(src: str, dst: str) -> None:
            if "approved" in dst:
                raise OSError("injected promote failure")
            os.rename(src, dst)

        with self.assertRaises(IntakeError):
            ArtifactIntake(self.root, rename=failing_rename).promote(artifact_id)
        self.assertEqual(list((self.root / "intake" / "approved").iterdir()), [])
        self.assertTrue((self.root / "intake" / "quarantine" / artifact_id).is_dir())
        with self.assertRaises(IntakeError):
            self.intake.resolve_approved(artifact_id)

        self.intake.promote(artifact_id)
        self.assertEqual(self.intake.resolve_approved(artifact_id).read_bytes(), SAMPLE)

    # {
    #   "責務": "昇格先に同じidがあれば上書きせず拒否することを確認する",
    #   "処理": ["approved/<id>を先に作り、promoteがIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_promote_refuses_existing_destination(self) -> None:
        artifact_id = self._approve()
        (self.root / "intake" / "approved" / artifact_id).mkdir(parents=True)
        with self.assertRaises(IntakeError):
            self.intake.promote(artifact_id)

    # {
    #   "責務": "approved配下がsymlinkへ差し替えられたら、runtimeの解決が拒否することを確認する",
    #   "処理": ["昇格後にapproved/<id>を別directoryへのlink（Windowsはjunction）に置換し、解決がIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_resolve_rejects_symlinked_approved_directory(self) -> None:
        artifact_id = self._approve()
        self.intake.promote(artifact_id)
        approved = self.root / "intake" / "approved" / artifact_id
        moved = self.base / "moved"
        approved.rename(moved)
        _make_directory_link(approved, moved)
        with self.assertRaises(IntakeError):
            self.intake.resolve_approved(artifact_id)

    # {
    #   "責務": "manifestの不正（未知の版・未知のkey・重複key・不正なhash・上限超え）を読込みで拒否することを確認する",
    #   "処理": ["正しいmanifestを作り、1項目ずつ壊した文字列を書いてload_manifestがIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_load_manifest_rejects_malformed_documents(self) -> None:
        valid = {
            "schema_version": 1,
            "artifact_id": "a" * 32,
            "artifact_type": "model",
            "source": "example-source",
            "publisher": "example-publisher",
            "license": "MIT",
            "sha256": "b" * 64,
            "size_bytes": 3,
            "state": STATE_RECEIVED,
            "scan_verdict": None,
        }
        cases = {
            "unknown_version": {**valid, "schema_version": 2},
            "unknown_key": {**valid, "extra": "x"},
            "bad_sha": {**valid, "sha256": "B" * 64},
            "bad_id": {**valid, "artifact_id": "../" + "a" * 29},
            "bad_state": {**valid, "state": "done"},
            "negative_size": {**valid, "size_bytes": -1},
        }
        path = self.base / "manifest.json"
        for name, document in cases.items():
            with self.subTest(case=name):
                path.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaises(IntakeError):
                    load_manifest(path)
        duplicated = (
            '{"schema_version": 1, "schema_version": 1, "artifact_id": "'
            + "a" * 32
            + '"}'
        )
        path.write_text(duplicated, encoding="utf-8")
        with self.assertRaises(IntakeError):
            load_manifest(path)
        path.write_text(json.dumps(valid), encoding="utf-8")
        self.assertEqual(load_manifest(path).state, STATE_RECEIVED)

    # {
    #   "責務": "全項目で型が違うmanifestは、例外を漏らさずIntakeErrorで拒否されることを確認する",
    #   "処理": ["各項目に、リスト・辞書・数値・文字列など型違いの値を入れ、load_manifestがIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_load_manifest_rejects_wrong_types_as_intake_error(self) -> None:
        valid = {
            "schema_version": 1,
            "artifact_id": "a" * 32,
            "artifact_type": "model",
            "source": "example-source",
            "publisher": "example-publisher",
            "license": "MIT",
            "sha256": "b" * 64,
            "size_bytes": 3,
            "state": STATE_RECEIVED,
            "scan_verdict": None,
        }
        wrong_values: dict[str, list[object]] = {
            "schema_version": [[1], {"v": 1}, "1", 1.0, True],
            "artifact_id": [["a" * 32], 1, None],
            "artifact_type": [["model"], {"t": "model"}, 1, None],
            "source": [["example-source"], 1, {"s": 1}],
            "publisher": [["example-publisher"], 1, None],
            "license": [["MIT"], 1, {"l": "MIT"}],
            "sha256": [["b" * 64], 1, None],
            "size_bytes": ["3", 3.0, True, [3], None],
            "state": [["received"], {"s": "received"}, 1, None],
            "scan_verdict": [["no_findings"], {"v": 1}, 1],
        }
        path = self.base / "manifest.json"
        for field, values in wrong_values.items():
            for value in values:
                with self.subTest(field=field, value=repr(value)):
                    document = {**valid, field: value}
                    path.write_text(json.dumps(document), encoding="utf-8")
                    with self.assertRaises(IntakeError):
                        load_manifest(path)

    # {
    #   "責務": "受入の引数で型違いの値を渡しても、IntakeErrorで拒否されることを確認する",
    #   "処理": ["artifact_typeとstateに相当する値、license、size_bytesにリストや辞書を渡し、receiveがIntakeErrorになることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_receive_rejects_wrong_argument_types_as_intake_error(self) -> None:
        cases = {
            "artifact_type": {"artifact_type": ["model"]},
            "license": {"license": ["MIT"]},
            "source": {"source": {"name": "x"}},
            "publisher": {"publisher": 1},
            "sha256": {"sha256": ["b" * 64]},
            "size_bytes": {"size_bytes": [len(SAMPLE)]},
        }
        for name, overrides in cases.items():
            with self.subTest(field=name):
                with self.assertRaises(IntakeError):
                    self._receive(**overrides)
        quarantine = self.root / "intake" / "quarantine"
        self.assertFalse(quarantine.exists() and any(quarantine.iterdir()))

    # {
    #   "責務": "manifestからscannerへ渡す宣言が、同じ値を持つことを確認する",
    #   "処理": ["manifestのto_declarationの戻り値の各項目を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_manifest_builds_scanner_declaration(self) -> None:
        artifact_id = self._receive()
        declaration = load_manifest(self._manifest_path(artifact_id)).to_declaration()
        self.assertIsInstance(declaration, ArtifactDeclaration)
        self.assertEqual(declaration.artifact_type, "model")
        self.assertEqual(declaration.sha256, _digest(SAMPLE))
        self.assertEqual(declaration.size_bytes, len(SAMPLE))
        self.assertEqual(declaration.license, "MIT")
        self.assertEqual(declaration.source, "example-source")
        self.assertEqual(declaration.publisher, "example-publisher")

    # {
    #   "責務": "IntakeManifestが版つきのJSON値を書けることを確認する",
    #   "処理": ["to_json_valueの戻り値に、版・id・stateの項目があることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_manifest_json_value_has_versioned_fields(self) -> None:
        manifest = IntakeManifest(
            schema_version=1,
            artifact_id="a" * 32,
            artifact_type="model",
            source="example-source",
            publisher="example-publisher",
            license="MIT",
            sha256="b" * 64,
            size_bytes=3,
            state=STATE_RECEIVED,
            scan_verdict=None,
        )
        value = manifest.to_json_value()
        self.assertEqual(value["schema_version"], 1)
        self.assertEqual(value["state"], STATE_RECEIVED)


if __name__ == "__main__":
    unittest.main()
