import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from ai_game_player import artifact_quarantine
from ai_game_player.artifact_admission import ArtifactAdmissionCoordinator
from ai_game_player.artifact_quarantine import (
    QUARANTINE_DIRECTORY_NAME,
    STATE_PENDING,
    STATE_QUARANTINED,
    ArtifactQuarantine,
    QuarantineRecord,
    QuarantineRecordError,
)
from ai_game_player.artifact_store import FileSystemArtifactStore
from ai_game_player.artifact_trash import ArtifactTrash
from ai_game_player.experience import ArtifactReference
from ai_game_player.orphan_reconciler import (
    LiveReferenceSnapshot,
    OrphanReconciler,
    OrphanReconcilerConfig,
)
from ai_game_player.retention_collector import RetentionCollector
from ai_game_player.retention_index import RetentionIndexError
from ai_game_player.retention_policy import RetentionPolicy
from tests.test_retention_root_lock import make_directory_link

MEDIA_TYPE = "application/octet-stream"
ARTIFACT_TYPE = "frame.raw"
DAY_MS = 86_400_000


# {
#   "責務": "試験用の固定時計を提供する",
#   "フィールド": {"now_ms": "現在のUNIX ms"}
# }
class FakeClock:
    def __init__(self) -> None:
        self.now_ms = int(time.time() * 1000)

    # {
    #   "責務": "現在時刻を返す",
    #   "処理": ["now_msをそのまま返す"],
    #   "引数": [],
    #   "戻り値": "int: 現在のUNIX ms"
    # }
    def __call__(self) -> int:
        return self.now_ms


# {
#   "責務": "固定の参照集合を返す試験用のlive sourceを提供する",
#   "フィールド": {"references": "返す参照", "complete": "完全に取れたか"}
# }
class StubSource:
    def __init__(self, references=()) -> None:
        self.references = tuple(references)

    # {
    #   "責務": "固定の参照集合を完全な結果として返す",
    #   "処理": ["referencesをLiveReferenceSnapshotに包む"],
    #   "引数": [],
    #   "戻り値": "LiveReferenceSnapshot: 完全な参照集合"
    # }
    def snapshot(self) -> LiveReferenceSnapshot:
        return LiveReferenceSnapshot("stub", self.references, True)


# {
#   "責務": "一時ディレクトリだけを使う隔離試験の共通基底を提供する",
#   "フィールド": []
# }
class QuarantineCase(unittest.TestCase):
    # {
    #   "責務": "一時Store・時計・collector・reconcilerを作り、後始末を登録する",
    #   "処理": ["一時ディレクトリにStoreを作る", "時計・collector・reconcilerを組み立てる", "後始末を登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "store"
        self.clock = FakeClock()
        self.store = FileSystemArtifactStore(self.root)
        self.collector = RetentionCollector(
            self.store, RetentionPolicy(10_000, 100_000), clock=self.clock
        )
        self.admission = ArtifactAdmissionCoordinator(self.collector)
        self.source = StubSource()
        self.reconciler = OrphanReconciler(
            self.collector,
            self.admission,
            [self.source],
            config=OrphanReconcilerConfig(),
            clock=self.clock,
        )

    # {
    #   "責務": "未索引のArtifactを1件Storeへ書く",
    #   "処理": ["labelから固定長のpayloadを作り、Storeへputする"],
    #   "引数": {"label": "payloadの元になる1文字", "size": "payloadのbyte数"},
    #   "戻り値": "str: digest"
    # }
    def put(self, label: str, size: int = 20) -> str:
        payload = (label.encode("ascii") * size)[:size]
        return self.store.put(
            payload, media_type=MEDIA_TYPE, artifact_type=ARTIFACT_TYPE
        ).sha256

    # {
    #   "責務": "digestのobject directoryを返す",
    #   "処理": ["Storeの配置からpathを得る"],
    #   "引数": {"digest": "対象digest"},
    #   "戻り値": "Path: object directory"
    # }
    def object_dir(self, digest: str) -> Path:
        return Path(self.store.object_path(digest))

    # {
    #   "責務": "metadataを読めない内容に壊す",
    #   "処理": ["metadata.jsonを不正なJSONで上書きする"],
    #   "引数": {"digest": "対象digest"},
    #   "戻り値": []
    # }
    def corrupt_metadata(self, digest: str) -> None:
        (self.object_dir(digest) / "metadata.json").write_text(
            "{not json", encoding="utf-8"
        )

    # {
    #   "責務": "object directoryの全entryを、現在からage_ms前の時刻に揃える",
    #   "処理": ["os.utimeで全mtimeを過去へ設定する（grace判定の試験用）"],
    #   "引数": {"digest": "対象digest", "age_ms": "経過ms"},
    #   "戻り値": []
    # }
    def age(self, digest: str, age_ms: int = 2 * DAY_MS) -> None:
        when = (self.clock.now_ms - age_ms) / 1000
        base = self.object_dir(digest)
        for current, directories, files in os.walk(base):
            for name in [*directories, *files]:
                os.utime(os.path.join(current, name), (when, when))
        os.utime(base, (when, when))

    # {
    #   "責務": "指定directoryの全fileの内容を名前付きで読む",
    #   "処理": ["os.walkで全fileのbytesを集める"],
    #   "引数": {"path": "対象directory"},
    #   "戻り値": "dict: 相対path→bytes"
    # }
    @staticmethod
    def tree_bytes(path: Path) -> dict[str, bytes]:
        result: dict[str, bytes] = {}
        for current, _, files in os.walk(path):
            for name in files:
                full = Path(current, name)
                result[str(full.relative_to(path))] = full.read_bytes()
        return result

    # {
    #   "責務": "隔離先directoryを返す",
    #   "処理": ["rootからQUARANTINE_DIRECTORY_NAMEを結合する"],
    #   "引数": [],
    #   "戻り値": "Path: 隔離先directory"
    # }
    def quarantine_dir(self) -> Path:
        return self.root / QUARANTINE_DIRECTORY_NAME


# {
#   "責務": "壊れた未索引objectの隔離と、その後の計測再開を確かめる試験をまとめる",
#   "フィールド": []
# }
class QuarantineCorruptTests(QuarantineCase):
    # {
    #   責務: [test_corrupt_object_blocks_measure_until_quarantined: 破損object隔離で計測が再開することを確認する]
    #   処理: [破損objectで計測が止まることを確かめ、隔離後に計測が成功し、bytesが隔離先に残ることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_corrupt_object_blocks_measure_until_quarantined(self) -> None:
        digest = self.put("a")
        self.corrupt_metadata(digest)
        self.age(digest)
        before = self.tree_bytes(self.object_dir(digest))
        with self.assertRaises(RetentionIndexError):
            self.collector.measure()

        report = self.reconciler.quarantine_corrupt()

        self.assertIsNone(report.blocked_reason)
        self.assertEqual(len(report.quarantined), 1)
        record = report.quarantined[0]
        self.assertEqual(record.state, STATE_QUARANTINED)
        self.assertEqual(record.sha256, digest)
        self.assertFalse(os.path.lexists(self.object_dir(digest)))
        moved = self.quarantine_dir() / record.id
        self.assertEqual(self.tree_bytes(moved), before)
        snapshot = self.collector.measure()
        self.assertEqual(snapshot.usage.unindexed_bytes, 0)
        self.assertEqual(snapshot.usage.quarantine_bytes, record.size_bytes)
        self.assertEqual(snapshot.usage.total_bytes, record.size_bytes)

    # {
    #   責務: [test_fresh_corrupt_object_is_kept_within_grace: 猶予内の破損objectを動かさないことを確認する]
    #   処理: [mtimeを新しいままにし、隔離されず、元の位置に残ることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_fresh_corrupt_object_is_kept_within_grace(self) -> None:
        digest = self.put("b")
        self.corrupt_metadata(digest)

        report = self.reconciler.quarantine_corrupt()

        self.assertEqual(report.quarantined, ())
        self.assertIn("within_grace", [reason for _, reason in report.skipped])
        self.assertTrue(self.object_dir(digest).is_dir())

    # {
    #   責務: [test_payload_digest_mismatch_is_not_quarantined: 全量ハッシュが要る破損を隔離対象にしないことを確認する]
    #   処理: [payloadだけを書き換えてpayload_digest_mismatchにし、隔離されないことを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_payload_digest_mismatch_is_not_quarantined(self) -> None:
        digest = self.put("c")
        (self.object_dir(digest) / "payload").write_bytes(b"x" * 20)
        self.age(digest)

        report = self.reconciler.quarantine_corrupt()

        self.assertEqual(report.quarantined, ())
        self.assertTrue(self.object_dir(digest).is_dir())

    # {
    #   責務: [test_indexed_or_live_objects_are_not_quarantined: 参照中の破損objectを隔離しないことを確認する]
    #   処理: [live sourceが参照するdigestを破損させ、隔離されず、liveとして見送られることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_live_referenced_corrupt_object_is_not_quarantined(self) -> None:
        digest = self.put("d")
        self.corrupt_metadata(digest)
        self.age(digest)
        self.source.references = (
            ArtifactReference(f"sha256.{digest}", digest, MEDIA_TYPE, False),
        )

        report = self.reconciler.quarantine_corrupt()

        # 参照中のobjectは計画の候補にならないか、候補でも見送られる。どちらでも移動してはならない。
        self.assertEqual(report.quarantined, ())
        self.assertTrue(self.object_dir(digest).is_dir())

    # {
    #   責務: [test_rename_failure_keeps_object_in_place: 移動の失敗で元の位置が残り記録も残らないことを確認する]
    #   処理: [os.renameを失敗させ、元のobjectが無傷で、記録が消え、skippedに理由が残ることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_rename_failure_keeps_object_in_place(self) -> None:
        digest = self.put("e")
        self.corrupt_metadata(digest)
        self.age(digest)
        before = self.tree_bytes(self.object_dir(digest))

        with mock.patch.object(
            artifact_quarantine.os, "rename", side_effect=OSError("denied")
        ):
            report = self.reconciler.quarantine_corrupt()

        self.assertEqual(report.quarantined, ())
        self.assertIn("quarantine_failed", [reason for _, reason in report.skipped])
        self.assertEqual(self.tree_bytes(self.object_dir(digest)), before)
        self.assertEqual(ArtifactQuarantine(self.root).list_records(), ())

    # {
    #   責務: [test_record_limit_stops_quarantine: 記録数の上限で新規の隔離を止めることを確認する]
    #   処理: [上限を0にし、隔離されず、破損objectが残り、capacity_reachedになることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_record_limit_stops_quarantine(self) -> None:
        digest = self.put("f")
        self.corrupt_metadata(digest)
        self.age(digest)

        with mock.patch.object(artifact_quarantine, "MAX_QUARANTINE_RECORDS", 0):
            report = self.reconciler.quarantine_corrupt()

        self.assertEqual(report.quarantined, ())
        self.assertIn("capacity_reached", [reason for _, reason in report.skipped])
        self.assertTrue(self.object_dir(digest).is_dir())

    # {
    #   責務: [test_trash_sweep_does_not_touch_quarantine: trashの掃除が隔離先を消さないことを確認する]
    #   処理: [隔離後にtrashをsweepし、隔離先のentryと記録が残ることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_trash_sweep_does_not_touch_quarantine(self) -> None:
        digest = self.put("g")
        self.corrupt_metadata(digest)
        self.age(digest)
        record = self.reconciler.quarantine_corrupt().quarantined[0]

        ArtifactTrash(self.root).sweep()

        self.assertTrue((self.quarantine_dir() / record.id).is_dir())
        self.assertEqual(ArtifactQuarantine(self.root).list_records(), (record,))

    # {
    #   責務: [test_link_shard_is_not_quarantined: 形状が異常なshardを隔離対象にしないことを確認する]
    #   処理: [shardをdirectory linkにして、その中の対象が隔離されず残ることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_link_shard_is_not_quarantined(self) -> None:
        digest = "ab" + "0" * 62
        target = Path(self.temp.name) / "elsewhere" / "ab"
        target.mkdir(parents=True)
        (target / digest).mkdir()
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            make_directory_link(self.root / "ab", target)
        except OSError as error:
            self.skipTest(f"directory link is unavailable: {error}")

        report = self.reconciler.quarantine_corrupt()

        self.assertEqual(report.quarantined, ())
        self.assertTrue((target / digest).is_dir())


# {
#   "責務": "途中で止まった隔離からの回復を確かめる試験をまとめる",
#   "フィールド": []
# }
class QuarantineRecoveryTests(QuarantineCase):
    # {
    #   "責務": "試験用の隔離recordを作る",
    #   "処理": ["digestと状態を指定して契約どおりのrecordを作る"],
    #   "引数": {"digest": "対象digest", "state": "pendingまたはquarantined"},
    #   "戻り値": "QuarantineRecord: 試験用record"
    # }
    def record_for(self, digest: str, state: str) -> QuarantineRecord:
        return QuarantineRecord(
            id=uuid.uuid4().hex,
            sha256=digest,
            source=f"{digest[:2]}/{digest}",
            size_bytes=1,
            reason="metadata_invalid",
            state=state,
            created_at_ms=0,
            quarantined_at_ms=5 if state == STATE_QUARANTINED else None,
        )

    # {
    #   責務: [test_pending_with_source_left_is_discarded: 元が残るpending記録を消し、元は無傷にすることを確認する]
    #   処理: [pending記録だけを作り、recoverで記録が消え、元のobjectが残ることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_pending_with_source_left_is_discarded(self) -> None:
        digest = self.put("h")
        quarantine = ArtifactQuarantine(self.root, clock=self.clock)
        quarantine.ensure()
        quarantine._write(self.record_for(digest, STATE_PENDING))

        self.assertEqual(quarantine.recover(), 1)

        self.assertEqual(quarantine.list_records(), ())
        self.assertTrue(self.object_dir(digest).is_dir())

    # {
    #   責務: [test_pending_with_moved_entry_becomes_quarantined: 移動済みのpending記録をquarantinedへ進めることを確認する]
    #   処理: [元を移動先へ手動でrenameしてからrecoverし、状態がquarantinedになることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_pending_with_moved_entry_becomes_quarantined(self) -> None:
        digest = self.put("i")
        quarantine = ArtifactQuarantine(self.root, clock=self.clock)
        quarantine.ensure()
        record = self.record_for(digest, STATE_PENDING)
        quarantine._write(record)
        os.rename(self.object_dir(digest), self.quarantine_dir() / record.id)

        quarantine.recover()

        (restored,) = quarantine.list_records()
        self.assertEqual(restored.state, STATE_QUARANTINED)
        self.assertEqual(restored.quarantined_at_ms, self.clock.now_ms)
        self.assertEqual(quarantine.quarantined_bytes(), 1)

    # {
    #   責務: [test_broken_record_fails_closed: 破損した記録が計測を止めることを確認する]
    #   処理: [不正なJSONの記録を置き、list_recordsとmeasureが拒否し、隔離も止まることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_broken_record_fails_closed(self) -> None:
        self.quarantine_dir().mkdir(parents=True)
        (self.quarantine_dir() / f"{uuid.uuid4().hex}.json").write_text(
            "{bad", encoding="utf-8"
        )

        with self.assertRaises(QuarantineRecordError):
            ArtifactQuarantine(self.root).list_records()
        with self.assertRaises(RetentionIndexError):
            self.collector.measure()
        digest = self.put("j")
        self.corrupt_metadata(digest)
        self.age(digest)
        report = self.reconciler.quarantine_corrupt()
        self.assertEqual(report.blocked_reason, "quarantine_unreadable")
        self.assertTrue(self.object_dir(digest).is_dir())

    # {
    #   責務: [test_pending_with_both_left_keeps_record: 元と移動先が両方あっても記録を残すことを確認する]
    #   処理: [pending記録と移動先を作り、元を残したままrecoverし、quarantinedと両方の中身を確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_pending_with_both_left_keeps_record(self) -> None:
        digest = self.put("k")
        quarantine = ArtifactQuarantine(self.root, clock=self.clock)
        quarantine.ensure()
        record = self.record_for(digest, STATE_PENDING)
        quarantine._write(record)
        (self.quarantine_dir() / record.id).mkdir()

        quarantine.recover()

        (restored,) = quarantine.list_records()
        self.assertEqual(restored.state, STATE_QUARANTINED)
        self.assertTrue(self.object_dir(digest).is_dir())
        self.assertTrue((self.quarantine_dir() / record.id).is_dir())

    # {
    #   責務: [test_stray_entries_are_counted_not_fatal: 契約外entryで全停止せず容量に数えることを確認する]
    #   処理: [一時fileと記録の無いID directoryを置き、計測・隔離の継続、byte数、診断、entryの残存を確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_stray_entries_are_counted_not_fatal(self) -> None:
        self.quarantine_dir().mkdir(parents=True)
        temp = self.quarantine_dir() / f".{uuid.uuid4().hex}.json.x.tmp"
        temp.write_bytes(b"x" * 7)
        unrecorded = self.quarantine_dir() / uuid.uuid4().hex
        unrecorded.mkdir()
        (unrecorded / "payload").write_bytes(b"y" * 11)

        self.assertEqual(self.collector.measure().usage.quarantine_bytes, 18)
        digest = self.put("l")
        self.corrupt_metadata(digest)
        self.age(digest)
        report = self.reconciler.quarantine_corrupt()

        self.assertEqual(len(report.quarantined), 1)
        diagnosed = [
            location
            for location, reason in report.skipped
            if reason == "quarantine_unexpected_entry"
        ]
        self.assertEqual(len(diagnosed), 2)
        self.assertTrue(temp.is_file())
        self.assertTrue((unrecorded / "payload").is_file())

    # {
    #   責務: [test_record_update_failure_is_not_reported_quarantined: 記録更新の失敗を隔離完了と報告しないことを確認する]
    #   処理: [2回目の書込みを失敗させ、見送り理由とpending記録を確認し、次のrecoverで完了することを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_record_update_failure_is_not_reported_quarantined(self) -> None:
        digest = self.put("m")
        self.corrupt_metadata(digest)
        self.age(digest)
        original = ArtifactQuarantine._write

        # {
        #   "責務": "quarantinedの書込みだけを失敗させる",
        #   "処理": ["状態がquarantinedならOSError、それ以外は本来の書込みを行う"],
        #   "引数": {"target": "隔離操作", "record": "書くrecord"},
        #   "戻り値": []
        # }
        def fail_update(target, record) -> None:
            if record.state == STATE_QUARANTINED:
                raise OSError("disk full")
            original(target, record)

        with mock.patch.object(ArtifactQuarantine, "_write", fail_update):
            report = self.reconciler.quarantine_corrupt()

        self.assertEqual(report.quarantined, ())
        self.assertIn(
            "quarantine_record_pending", [reason for _, reason in report.skipped]
        )
        quarantine = ArtifactQuarantine(self.root, clock=self.clock)
        (record,) = quarantine.list_records()
        self.assertEqual(record.state, STATE_PENDING)
        self.assertEqual(quarantine.recover(), 1)
        self.assertEqual(quarantine.list_records()[0].state, STATE_QUARANTINED)

    # {
    #   責務: [test_recover_write_failure_blocks_with_report: 回復の書込み失敗を報告で返すことを確認する]
    #   処理: [移動済みpending記録を置いて書込みを失敗させ、blocked_reasonと対象の残存を確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_recover_write_failure_blocks_with_report(self) -> None:
        digest = self.put("n")
        self.corrupt_metadata(digest)
        self.age(digest)
        quarantine = ArtifactQuarantine(self.root, clock=self.clock)
        quarantine.ensure()
        record = self.record_for("a" * 64, STATE_PENDING)
        quarantine._write(record)
        (self.quarantine_dir() / record.id).mkdir()

        with mock.patch.object(
            ArtifactQuarantine, "_write", side_effect=OSError("disk full")
        ):
            report = self.reconciler.quarantine_corrupt()

        self.assertEqual(report.blocked_reason, "quarantine_recover_failed")
        self.assertEqual(report.quarantined, ())
        self.assertTrue(self.object_dir(digest).is_dir())

    # {
    #   責務: [test_rename_and_unlink_failure_is_recovered_later: 移動と記録削除の両方の失敗を次回に処理することを確認する]
    #   処理: [renameとunlinkを失敗させ、pendingと元の中身を確認し、次のrecoverで記録が消えることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_rename_and_unlink_failure_is_recovered_later(self) -> None:
        digest = self.put("o")
        self.corrupt_metadata(digest)
        self.age(digest)
        before = self.tree_bytes(self.object_dir(digest))
        original = Path.unlink

        # {
        #   "責務": "隔離recordの削除だけを失敗させる",
        #   "処理": ["隔離先直下のjsonならOSError、それ以外は本来の削除を行う"],
        #   "引数": {"path": "削除対象", "missing_ok": "不在を許すか"},
        #   "戻り値": []
        # }
        def fail_unlink(path, missing_ok=False) -> None:
            if path.parent == self.quarantine_dir() and path.suffix == ".json":
                raise OSError("busy")
            original(path, missing_ok=missing_ok)

        with (
            mock.patch.object(
                artifact_quarantine.os, "rename", side_effect=OSError("denied")
            ),
            mock.patch.object(Path, "unlink", fail_unlink),
        ):
            report = self.reconciler.quarantine_corrupt()

        self.assertIn("quarantine_failed", [reason for _, reason in report.skipped])
        quarantine = ArtifactQuarantine(self.root, clock=self.clock)
        self.assertEqual(quarantine.list_records()[0].state, STATE_PENDING)
        self.assertEqual(quarantine.recover(), 1)
        self.assertEqual(quarantine.list_records(), ())
        self.assertEqual(self.tree_bytes(self.object_dir(digest)), before)


# {
#   "責務": "QuarantineRecordの契約（形式・値の検証）を確かめる試験をまとめる",
#   "フィールド": []
# }
class QuarantineRecordTests(unittest.TestCase):
    # {
    #   責務: [test_record_rejects_contract_violations: 契約外のrecordを生成時に拒否することを確認する]
    #   処理: [不正な理由・状態・digestでQuarantineRecordErrorになることを確認する]
    #   引数: [なし]
    #   戻り値: [なし]
    # }
    def test_record_rejects_contract_violations(self) -> None:
        valid = dict(
            id=uuid.uuid4().hex,
            sha256="a" * 64,
            source="aa/" + "a" * 64,
            size_bytes=1,
            reason="metadata_invalid",
            state=STATE_PENDING,
            created_at_ms=0,
        )
        QuarantineRecord(**valid)
        for override in (
            {"reason": "payload_digest_mismatch"},
            {"state": "swept"},
            {"sha256": "A" * 64},
            {"source": "../x"},
            {"size_bytes": -1},
        ):
            with (
                self.subTest(override=override),
                self.assertRaises(QuarantineRecordError),
            ):
                QuarantineRecord(**{**valid, **override})
        with self.assertRaises(QuarantineRecordError):
            QuarantineRecord(**{**valid, "quarantined_at_ms": 1})


if __name__ == "__main__":
    unittest.main()
