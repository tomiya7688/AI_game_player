"""Issue #839: RetentionCollectorの走査分割（scan→plan_from_scan→collect_planned）とmetadataキャッシュを検証する。"""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player.artifact_store import FileSystemArtifactStore
from ai_game_player.retention_collector import (
    LocalRetentionFileSystem,
    RetentionCollector,
    RetentionIndexChangedError,
)
from ai_game_player.retention_index import RetentionIndexError
from ai_game_player.retention_policy import RetentionPolicy

# 登録（fsync付き）が遅いため、テストでは60件で走査回数を確かめる。300件の実測は検証記録で扱う。
ENTRY_COUNT = 60


# {
#   "責務": "CountingFileSystem: 索引の読取回数を数える（時間ではなく回数で判定するため）",
#   "フィールド": [
#     "index_reads: read_indexが呼ばれた回数"
#   ]
# }
class CountingFileSystem(LocalRetentionFileSystem):
    def __init__(self) -> None:
        self.index_reads = 0

    # {
    #   "責務": "read_index: 索引の読取を1回数えてから、LocalRetentionFileSystemの読取へ委譲する",
    #   "処理": [
    #     "index_readsを1増やす",
    #     "親クラスのread_indexへ同じ引数を渡し、結果をそのまま返す"
    #   ],
    #   "引数": [
    #     "path: 索引ファイルのpath",
    #     "max_bytes: 読取上限byte"
    #   ],
    #   "戻り値": [
    #     "bytes | None: 索引内容。Noneは索引が未作成"
    #   ]
    # }
    def read_index(self, path, *, max_bytes):
        self.index_reads += 1
        return super().read_index(path, max_bytes=max_bytes)


# {
#   "責務": "ScanSplitCase: 1つのStoreとCollectorを用意し、実Artifactで走査分割を検証する共通土台",
#   "フィールド": [
#     "store: 対象Store",
#     "fs: 読取回数つきFS",
#     "now_ms: 固定時計の現在値（UNIXエポックms）"
#   ]
# }
class ScanSplitCase(unittest.TestCase):
    # {
    #   "責務": "setUp: 一時Storeと固定時計を用意する",
    #   "処理": [
    #     "一時directoryにStoreを作る",
    #     "読取回数つきFSと固定時計（now_ms=1000）を用意する"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.store = FileSystemArtifactStore(Path(self._directory.name) / "artifacts")
        self.fs = CountingFileSystem()
        self.now_ms = 1_000

    # {
    #   "責務": "make_collector: 同じStore・同じ固定時計の新しいCollectorを作る（キャッシュは空）",
    #   "処理": [
    #     "予算を指定してRetentionCollectorを作る"
    #   ],
    #   "引数": [
    #     "soft: soft budget（byte）",
    #     "hard: hard limit（byte）"
    #   ],
    #   "戻り値": [
    #     "RetentionCollector: 新しいコレクタ"
    #   ]
    # }
    def make_collector(
        self, soft: int = 1_000_000, hard: int = 2_000_000
    ) -> RetentionCollector:
        return RetentionCollector(
            self.store,
            RetentionPolicy(soft_budget_bytes=soft, hard_limit_bytes=hard),
            clock=lambda: self.now_ms,
            file_system=self.fs,
        )

    # {
    #   "責務": "register_many: 異なる内容のArtifactをn件、登録する",
    #   "処理": [
    #     "putしてcollectorへ登録する。作成時刻を1msずつ進めて古い順を固定する"
    #   ],
    #   "引数": [
    #     "collector: 登録先",
    #     "count: 件数",
    #     "prefix: 内容の接頭辞"
    #   ],
    #   "戻り値": [
    #     "list: 登録したArtifactReference"
    #   ]
    # }
    def register_many(self, collector, count: int, prefix: str = "a"):
        references = []
        for index in range(count):
            reference = self.store.put(
                f"{prefix}-{index}".ljust(20, ".").encode(),
                media_type="application/octet-stream",
                artifact_type="frame.raw",
            )
            collector.register(reference, entry_id=f"{prefix}.{index}")
            references.append(reference)
            self.now_ms += 1
        return references


# {
#   "責務": "ScanSplitEquivalenceTest: collect（新経路）と手動の3段階が同じ結果になることを検証する",
#   "フィールド": [
#     "なし: ScanSplitCaseの土台だけを使う"
#   ]
# }
class ScanSplitEquivalenceTest(ScanSplitCase):
    def test_t1_new_path_matches_collect_on_the_same_fixed_input(self) -> None:
        # 同じ固定入力を2つのStoreへ作り、collect（内部で新経路）と手動の3段階を比べる。
        results = []
        for manual in (False, True):
            directory = tempfile.TemporaryDirectory()
            self.addCleanup(directory.cleanup)
            self.store = FileSystemArtifactStore(Path(directory.name) / "artifacts")
            self.now_ms = 1_000
            collector = self.make_collector(soft=600, hard=2_000_000)
            references = self.register_many(collector, ENTRY_COUNT)
            live = references[:5]
            if manual:
                scan = collector.scan()
                plan = collector.plan_from_scan(scan, live)
                report = collector.collect_planned(plan, scan.index_fingerprint)
            else:
                report = collector.collect(live)
            results.append(
                (
                    report.plan.removed_entries,
                    report.deleted_artifacts,
                    (self.store.root / "retention-index.json").read_bytes(),
                )
            )
        self.assertTrue(results[0][0])
        self.assertEqual(results[0], results[1])


# {
#   "責務": "ScanSplitSafetyTest: scan後に索引が変わった計画を拒否し、何も変えないことを検証する",
#   "フィールド": [
#     "なし: ScanSplitCaseの土台だけを使う"
#   ]
# }
class ScanSplitSafetyTest(ScanSplitCase):
    def test_t2_changed_index_is_rejected_and_nothing_changes(self) -> None:
        collector = self.make_collector(soft=10)
        references = self.register_many(collector, 5)
        scan = collector.scan()
        plan = collector.plan_from_scan(scan)
        self.assertTrue(plan.removed_entries)
        # scan後に別の書込みで索引を変える。
        collector.set_protected("a.0", True)
        index_path = self.store.root / "retention-index.json"
        before = index_path.read_bytes()

        with self.assertRaises(RetentionIndexChangedError) as raised:
            collector.collect_planned(plan, scan.index_fingerprint)

        self.assertIsInstance(raised.exception, RetentionIndexError)
        self.assertEqual(before, index_path.read_bytes())
        for reference in references:
            self.assertTrue(Path(self.store.object_path(reference.sha256)).is_dir())


# {
#   "責務": "ScanSplitReadCountTest: metadataと索引の読取回数が仕様どおりであることを検証する",
#   "フィールド": [
#     "なし: ScanSplitCaseの土台だけを使う"
#   ]
# }
class ScanSplitReadCountTest(ScanSplitCase):
    def test_t3_cold_collect_reads_each_metadata_and_the_index_once(self) -> None:
        self.register_many(self.make_collector(), ENTRY_COUNT)
        cold = self.make_collector()
        self.fs.index_reads = 0
        with mock.patch.object(
            self.store, "read_metadata", wraps=self.store.read_metadata
        ) as metadata:
            scan = cold.scan()
            self.assertEqual(ENTRY_COUNT, metadata.call_count)
            self.assertEqual(1, self.fs.index_reads)
            self.fs.index_reads = 0
            metadata.reset_mock()
            self.make_collector().collect()
            # collect全体: metadataは各entry1回。索引は走査の1回と、適用直前の指紋照合の1回だけ。
            self.assertEqual(ENTRY_COUNT, metadata.call_count)
            self.assertEqual(2, self.fs.index_reads)
        self.assertEqual(ENTRY_COUNT, len(scan.entries))

    def test_t4_warm_collect_reads_only_the_new_metadata(self) -> None:
        collector = self.make_collector()
        self.register_many(collector, ENTRY_COUNT)
        collector.collect()
        with mock.patch.object(
            self.store, "read_metadata", wraps=self.store.read_metadata
        ) as metadata:
            # 変えていないentryは0回。
            collector.collect()
            self.assertEqual(0, metadata.call_count)
            # 新しく登録した1件だけが1回増える（登録自身の読取は数えない。登録はキャッシュを使わない）。
            self.register_many(collector, 1, prefix="new")
            metadata.reset_mock()
            self.fs.index_reads = 0
            collector.collect()
            self.assertEqual(1, metadata.call_count)
            self.assertEqual(2, self.fs.index_reads)

    def test_cache_does_not_hide_a_removed_object(self) -> None:
        collector = self.make_collector()
        references = self.register_many(collector, 2)
        collector.collect()

        shutil.rmtree(self.store.object_path(references[0].sha256))

        with self.assertRaises(RetentionIndexError):
            collector.scan()


# {
#   "責務": "ScanSplitBudgetTest: plan（旧経路）とplan_from_scanが予算判定で同じ結果になることを検証する",
#   "フィールド": [
#     "なし: ScanSplitCaseの土台だけを使う"
#   ]
# }
class ScanSplitBudgetTest(ScanSplitCase):
    def test_t5_plan_flags_match_plan_from_scan(self) -> None:
        writer = self.make_collector(soft=100, hard=1_000)
        references = self.register_many(writer, 12)
        live = references[:2]
        # hard limitを超える方針でも、plan（旧経路）とplan_from_scanが同じ値になる。
        for hard in (1_000, 150):
            collector = self.make_collector(soft=100, hard=hard)
            direct = collector.plan(live)
            split = collector.plan_from_scan(collector.scan(), live)
            self.assertEqual(direct, split)
            self.assertTrue(direct.removed_entries)
            self.assertEqual(direct.over_hard_limit, split.over_hard_limit)


if __name__ == "__main__":
    unittest.main()
