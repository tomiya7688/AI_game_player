"""版つきResourceEnvelopeとlease寿命の試験（Issue #570）。実ネットワーク・ファイルは使わない。"""

from __future__ import annotations

import hashlib
import unittest

from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.inference_resource import ResourceDescriptor, ResourceKind
from ai_game_player.inference_task_v2 import ResourceRef
from ai_game_player.resource_envelope import (
    DEFAULT_TTL_MS,
    MAX_TTL_MS,
    RESOURCE_ENVELOPE_SCHEMA_VERSION,
    ResourceEnvelope,
    ResourceEnvelopeTable,
)

NOW = 1_000_000
DATA = b"hello"
SHA = hashlib.sha256(DATA).hexdigest()


# {
#   "責務": "試験用の記述を作る",
#   "処理": ["TEXT_BLOBの有効な既定値を作る", "引数で上書きする"],
#   "引数": {"changes": "上書きする項目"},
#   "戻り値": {"ResourceDescriptor": "検査済みの記述"}
# }
def descriptor_for(**changes) -> ResourceDescriptor:
    base = {
        "resource_id": "res-1",
        "kind": ResourceKind.TEXT_BLOB,
        "media_type": "text/plain",
        "byte_size": len(DATA),
        "sha256": SHA,
        "expires_at": NOW + 60_000,
        "privacy_class": ("public",),
        "source_scope": "scope-a",
    }
    base.update(changes)
    return ResourceDescriptor(**base)


# {
#   "責務": "時計を手動で進められる表を作る",
#   "処理": ["壁時計と単調時計の値を保持する", "進める関数を返す"],
#   "引数": {"max_count": "件数の上限"},
#   "戻り値": {"tuple": "表と、壁時計・単調時計を進める関数"}
# }
def table_with_clock(max_count: int = 8):
    clock = {"wall": NOW, "mono": 100.0}
    table = ResourceEnvelopeTable(
        max_count=max_count,
        now_ms=lambda: clock["wall"],
        monotonic=lambda: clock["mono"],
    )

    # {
    #   "責務": "2つの時計を指定量だけ進める",
    #   "処理": ["壁時計をms、単調時計を秒で加算する"],
    #   "引数": {"ms": "進める量（ミリ秒）"},
    #   "戻り値": []
    # }
    def advance(ms: int, wall_too: bool = True) -> None:
        if wall_too:
            clock["wall"] += ms
        clock["mono"] += ms / 1000

    return table, advance


# {
#   "責務": "封筒の版・項目・記述の検査と辞書の往復を試験する",
#   "フィールド": {}
# }
class EnvelopeSchemaTests(unittest.TestCase):
    # {
    #   "責務": "封筒の辞書との往復と参照の一致を確かめる",
    #   "処理": ["発行して辞書にし、読み戻す", "refがResourceRefと一致するか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_round_trip_and_ref(self) -> None:
        table, _ = table_with_clock()
        envelope = table.issue(descriptor_for(), "owner-a", DEFAULT_TTL_MS)
        data = envelope.to_dict()
        self.assertEqual(data["schema_version"], RESOURCE_ENVELOPE_SCHEMA_VERSION)
        restored = ResourceEnvelope.from_dict(data)
        self.assertEqual(restored, envelope)
        self.assertEqual(envelope.ref, ResourceRef("res-1", "text/plain", SHA))

    # {
    #   "責務": "版と項目の不正を拒否する",
    #   "処理": ["版2・bool版・版の欠落を拒否する", "未知の項目とnullを拒否する", "記述の不正を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_bad_schema_and_keys(self) -> None:
        table, _ = table_with_clock()
        base = table.issue(descriptor_for(), "owner-a", DEFAULT_TTL_MS).to_dict()
        bad_cases = [
            {**base, "schema_version": 2},
            {**base, "schema_version": True},
            {k: v for k, v in base.items() if k != "schema_version"},
            {**base, "extra": 1},
            {**base, 1: "x"},
            {**base, "owner_id": None},
            {**base, "lease_id": ""},
            {**base, "descriptor": {**base["descriptor"], "media_type": "image/png"}},
        ]
        for case in bad_cases:
            with self.subTest(case=sorted(map(str, case))):
                with self.assertRaises(DecisionContractError):
                    ResourceEnvelope.from_dict(case)

    # {
    #   "責務": "記述の不正（媒体・大きさ・NaN・座標）が封筒の作成で拒否されることを確かめる",
    #   "処理": ["不正な記述を作ろうとして拒否されるか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_descriptor_faults_are_rejected(self) -> None:
        faults = [
            {"media_type": "image/png"},
            {"byte_size": 10**9},
            {
                "kind": ResourceKind.IMAGE_ROI,
                "media_type": "image/png",
                "roi": (0.1, 0.1, 0.2, 0.2),
            },
        ]
        for change in faults:
            with self.subTest(change=change):
                with self.assertRaises(DecisionContractError):
                    descriptor_for(**change)
        with self.assertRaises(DecisionContractError):
            ResourceEnvelope.from_dict(
                {
                    "schema_version": 1,
                    "lease_id": "l1",
                    "owner_id": "o1",
                    "descriptor": {
                        "resource_id": "res-1",
                        "kind": "VECTOR",
                        "media_type": "application/octet-stream",
                        "byte_size": 8,
                        "sha256": SHA,
                        "expires_at": NOW + 1,
                        "privacy_class": ["public"],
                        "source_scope": "s",
                        "dtype": "float32",
                        "shape": [float("nan")],
                    },
                }
            )


# {
#   "責務": "発行・確認・解放・期限・衝突・上限・owner単位の解放を試験する",
#   "フィールド": {}
# }
class LeaseLifetimeTests(unittest.TestCase):
    # {
    #   "責務": "発行・確認・解放の正常系と、解放後の拒否を確かめる",
    #   "処理": ["発行して確認する", "解放後は確認が拒否される", "二重解放はFalse"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_issue_check_release(self) -> None:
        table, _ = table_with_clock()
        envelope = table.issue(descriptor_for(), "owner-a", DEFAULT_TTL_MS)
        self.assertEqual(table.check(envelope), descriptor_for())
        self.assertTrue(table.release(envelope))
        self.assertFalse(table.release(envelope))
        with self.assertRaises(DecisionContractError):
            table.check(envelope)

    # {
    #   "責務": "期限を等号を含めて判定し、壁時計と単調時計のどちらでも失効させる",
    #   "処理": ["期限の直前は有効", "期限ちょうどで失効", "単調時計だけの失効も拒否"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expiry_boundary_and_both_clocks(self) -> None:
        table, advance = table_with_clock()
        envelope = table.issue(descriptor_for(expires_at=NOW + 60_000), "o", 60_000)
        advance(59_999)
        table.check(envelope)
        advance(1)
        with self.assertRaises(DecisionContractError):
            table.check(envelope)

        table2, advance2 = table_with_clock()
        env2 = table2.issue(descriptor_for(resource_id="res-2"), "o", 1_000)
        # 壁時計は進めず、単調時計だけ期限に達させる
        advance2(1_000, wall_too=False)
        with self.assertRaises(DecisionContractError):
            table2.check(env2)

    # {
    #   "責務": "同じ資源の二重発行、改変された封筒、別の表の封筒を拒否する",
    #   "処理": ["resource_id衝突を拒否する", "値を変えた封筒を拒否する", "別の表の封筒を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_collision_forgery_and_foreign_table(self) -> None:
        table, _ = table_with_clock()
        envelope = table.issue(descriptor_for(), "owner-a", DEFAULT_TTL_MS)
        with self.assertRaises(DecisionContractError):
            table.issue(descriptor_for(), "owner-b", DEFAULT_TTL_MS)
        forged = ResourceEnvelope.from_dict(
            {**envelope.to_dict(), "owner_id": "owner-z"}
        )
        with self.assertRaises(DecisionContractError):
            table.check(forged)
        other, _ = table_with_clock()
        with self.assertRaises(DecisionContractError):
            other.check(envelope)

    # {
    #   "責務": "件数・TTLの上限と、閉じた後の発行拒否を確かめる",
    #   "処理": ["件数上限で拒否する", "TTLの上限超過を拒否する", "close後の発行を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_limits_and_close(self) -> None:
        table, _ = table_with_clock(max_count=1)
        table.issue(descriptor_for(), "o", DEFAULT_TTL_MS)
        with self.assertRaises(DecisionContractError):
            table.issue(descriptor_for(resource_id="res-2"), "o", DEFAULT_TTL_MS)
        table3, _ = table_with_clock()
        with self.assertRaises(DecisionContractError):
            table3.issue(descriptor_for(resource_id="res-3"), "o", MAX_TTL_MS + 1)
        table.close()
        with self.assertRaises(DecisionContractError):
            table.issue(descriptor_for(resource_id="res-4"), "o", DEFAULT_TTL_MS)

    # {
    #   "責務": "同じownerの封筒だけをまとめて解放できることを確かめる",
    #   "処理": ["2件と別ownerの1件を発行する", "owner-aの2件だけ解放する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_release_owner(self) -> None:
        table, _ = table_with_clock()
        a1 = table.issue(descriptor_for(), "owner-a", DEFAULT_TTL_MS)
        a2 = table.issue(descriptor_for(resource_id="res-2"), "owner-a", DEFAULT_TTL_MS)
        b1 = table.issue(descriptor_for(resource_id="res-3"), "owner-b", DEFAULT_TTL_MS)
        self.assertEqual(table.release_owner("owner-a"), 2)
        self.assertEqual(table.usage(), 1)  # 生きている封筒の件数
        table.check(b1)
        for gone in (a1, a2):
            with self.assertRaises(DecisionContractError):
                table.check(gone)


# {
#   "責務": "期限の契約（ttlと記述の期限の短い方、上限の数え方、読み取り順、壁時計だけの失効）を試験する",
#   "フィールド": {}
# }
class LeaseContractTests(unittest.TestCase):
    # {
    #   "責務": "ttlを省略すると既定の5分で発行されることを確かめる",
    #   "処理": ["ttlを省略して発行し、既定値を明示した発行と期限が一致するか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_default_ttl(self) -> None:
        table, advance = table_with_clock()
        table.issue(descriptor_for(expires_at=NOW + 10 * DEFAULT_TTL_MS), "o")
        advance(DEFAULT_TTL_MS - 1)
        self.assertEqual(table.usage(), 1)
        advance(1)
        self.assertEqual(table.usage(), 0)

    # {
    #   "責務": "記述の期限が短い時はttlより先に失効し、期限に達したdescriptorは発行を拒否することを確かめる",
    #   "処理": ["期限が短いと期限で失効する", "期限ちょうどの記述は発行を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_descriptor_expiry_caps_ttl(self) -> None:
        table, advance = table_with_clock()
        envelope = table.issue(descriptor_for(expires_at=NOW + 1_000), "o", MAX_TTL_MS)
        advance(999)
        table.check(envelope)
        advance(1)
        with self.assertRaises(DecisionContractError):
            table.check(envelope)
        table2, _ = table_with_clock()
        with self.assertRaises(DecisionContractError):
            table2.issue(descriptor_for(expires_at=NOW), "o", DEFAULT_TTL_MS)

    # {
    #   "責務": "壁時計だけが期限に達した時も失効することを確かめる",
    #   "処理": ["単調時計を進めずに壁時計だけ期限へ進め、確認が拒否されるか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_wall_clock_only_expiry(self) -> None:
        clock = {"wall": NOW, "mono": 100.0}
        table = ResourceEnvelopeTable(
            now_ms=lambda: clock["wall"], monotonic=lambda: clock["mono"]
        )
        envelope = table.issue(descriptor_for(), "o", DEFAULT_TTL_MS)
        # 壁時計だけを期限まで進め、単調時計は発行時のまま
        clock["wall"] += DEFAULT_TTL_MS
        with self.assertRaises(DecisionContractError):
            table.check(envelope)

    # {
    #   "責務": "時計の読み取り間に止まり、壁時計が後退しても期限が延びないことを確かめる",
    #   "処理": ["発行の途中で単調時計を5秒進める", "壁時計を戻したまま単調時計の期限を越えると失効する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stall_between_clock_reads_does_not_extend_deadline(self) -> None:
        clock = {"wall": NOW, "mono": 100.0, "stall": False}

        # {
        #   "責務": "壁時計を読む時に、指定された場合だけ単調時計を5秒進める（停止の模擬）",
        #   "処理": ["停止フラグがあれば単調時計を進めて消す", "壁時計を返す"],
        #   "引数": [],
        #   "戻り値": {"int": "壁時計（epochミリ秒）"}
        # }
        def wall() -> int:
            if clock["stall"]:
                clock["mono"] += 5.0
                clock["stall"] = False
            return clock["wall"]

        table = ResourceEnvelopeTable(now_ms=wall, monotonic=lambda: clock["mono"])
        clock["stall"] = True
        envelope = table.issue(descriptor_for(), "o", 1_000)
        # 壁時計を後退させ、単調時計だけを発行時の期限（101.0秒）へ進める
        clock["mono"] = 101.0
        with self.assertRaises(DecisionContractError):
            table.check(envelope)

    # {
    #   "責務": "上限は生きている封筒の数で数え、期限切れの封筒が残っていても再発行できることを確かめる",
    #   "処理": ["上限まで発行する", "期限切れにしてから発行すると成功する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_limit_counts_live_envelopes(self) -> None:
        table, advance = table_with_clock(max_count=1)
        table.issue(descriptor_for(), "o", 1_000)
        advance(1_000)
        fresh = table.issue(descriptor_for(resource_id="res-2"), "o", 1_000)
        self.assertEqual(table.usage(), 1)
        table.check(fresh)


if __name__ == "__main__":
    unittest.main()
