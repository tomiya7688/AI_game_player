"""ResourceDescriptorの検査とLocalHandleStoreの試験（Issue #448）。実ネットワークは使わない。"""

from __future__ import annotations

import hashlib
import json
import unittest

from ai_game_player.data_inventory import load_data_inventory
from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.inference_resource import (
    MIB,
    ResourceDescriptor,
    ResourceKind,
    remote_data_classes,
)
from ai_game_player.inference_task_v2 import ResourceRef
from ai_game_player.local_handle_store import MAX_TTL_MS, LocalHandleStore

NOW = 1_000_000
DATA = b"abcdefgh"


# {
#   "責務": "試験用の記述の辞書を作る",
#   "処理": ["既定のTEXT_BLOBに上書きを重ねる"],
#   "引数": {"changes": "上書きする項目"},
#   "戻り値": {"dict": "記述の辞書"}
# }
def fields_for(**changes):
    data = {
        "resource_id": "r1",
        "kind": "TEXT_BLOB",
        "media_type": "text/plain",
        "byte_size": len(DATA),
        "sha256": hashlib.sha256(DATA).hexdigest(),
        "expires_at": NOW + 1000,
        "privacy_class": ["user_private"],
        "source_scope": "task-1",
    }
    data.update(changes)
    return data


# {
#   "責務": "試験用の記述を作る",
#   "処理": ["辞書を作って読み込む"],
#   "引数": {"changes": "上書きする項目"},
#   "戻り値": {"ResourceDescriptor": "記述"}
# }
def describe(**changes):
    return ResourceDescriptor.from_dict(fields_for(**changes))


# {
#   "責務": "試験用のrawの2x4画像（ROI）の辞書を作る",
#   "処理": ["ROIの項目を重ねる"],
#   "引数": {"changes": "上書きする項目"},
#   "戻り値": {"dict": "記述の辞書"}
# }
def roi_fields(**changes):
    data = fields_for(
        kind="IMAGE_ROI",
        media_type="application/octet-stream",
        width=2,
        height=4,
        channels=1,
        frame_id="f1",
        roi=[0.5, 0.0, 1.0, 0.5],
        coordinate_space="frame_normalized",
    )
    data.update(changes)
    return data


# {
#   "責務": "拒否コードの確認を共通にする",
#   "フィールド": {}
# }
class _Base(unittest.TestCase):
    # {
    #   "責務": "指定のコードで拒否されることを確かめる",
    #   "処理": ["例外を受けてコードを比べる"],
    #   "引数": {"code": "期待する拒否コード", "call": "呼び出し"},
    #   "戻り値": []
    # }
    def assert_code(self, code, call):
        with self.assertRaises(DecisionContractError) as caught:
            call()
        self.assertEqual(code, caught.exception.code)


# {
#   "責務": "記述のschemaと送信区分を確かめる",
#   "フィールド": {}
# }
class ResourceDescriptorTest(_Base):
    # {
    #   "責務": "各kindがJSON往復でき、最小の参照を返すことを確かめる",
    #   "処理": ["kindごとの辞書を読み込み往復する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_every_kind_roundtrips(self):
        raw = "application/octet-stream"
        cases = {
            "IMAGE": fields_for(
                kind="IMAGE", media_type="image/png", width=8, height=8
            ),
            "IMAGE_ROI": roi_fields(),
            "MASK": fields_for(kind="MASK", media_type=raw, width=2, height=4),
            "VECTOR": fields_for(
                kind="VECTOR", media_type=raw, dtype="float32", shape=[2]
            ),
            "TENSOR": fields_for(
                kind="TENSOR", media_type=raw, dtype="uint8", shape=[2, 4]
            ),
            "TEXT_BLOB": fields_for(),
            "JSON_BLOB": fields_for(kind="JSON_BLOB", media_type="application/json"),
            "FILE_ARTIFACT": fields_for(kind="FILE_ARTIFACT", media_type=raw),
        }
        self.assertEqual({kind.value for kind in ResourceKind}, set(cases))
        for name, data in cases.items():
            with self.subTest(name):
                descriptor = ResourceDescriptor.from_dict(data)
                wire = json.loads(json.dumps(descriptor.to_dict(), allow_nan=False))
                self.assertEqual(descriptor, ResourceDescriptor.from_dict(wire))
                self.assertEqual(
                    ResourceRef("r1", data["media_type"], data["sha256"]),
                    descriptor.to_ref(),
                )

    # {
    #   "責務": "不正な値を拒否することを確かめる",
    #   "処理": ["条件ごとに拒否コードを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_invalid_values(self):
        raw = "application/octet-stream"
        invalid = {
            "audio": fields_for(kind="AUDIO"),
            "media": fields_for(media_type="image/png"),
            "bool size": fields_for(byte_size=True),
            "sha": fields_for(sha256="A" * 64),
            "null sha": fields_for(sha256=None),
            "empty privacy": fields_for(privacy_class=[]),
            "unknown privacy": fields_for(privacy_class=["secret"]),
            "duplicate privacy": fields_for(privacy_class=["public", "public"]),
            "null": fields_for(frame_id=None),
            "roi on text": fields_for(
                roi=[0, 0, 1, 1], coordinate_space="frame_normalized"
            ),
            "roi pixel space": roi_fields(roi=[0, 0, 1, 1], coordinate_space="pixel"),
            "roi without frame": fields_for(
                kind="MASK",
                media_type="image/png",
                width=2,
                height=4,
                roi=[0, 0, 1, 1],
                coordinate_space="frame_normalized",
            ),
            **{
                f"roi missing {name}": {
                    key: value for key, value in roi_fields().items() if key != name
                }
                for name in ("roi", "frame_id", "coordinate_space")
            },
            "roi order": roi_fields(roi=[0.5, 0, 0.5, 1]),
            "roi range": roi_fields(roi=[0, 0, 1.5, 1]),
            "roi nan": roi_fields(roi=[float("nan"), 0, 1, 1]),
            "raw size": roi_fields(width=3),
            "no dtype": fields_for(kind="TENSOR", media_type=raw, shape=[8]),
            "nan shape": fields_for(
                kind="TENSOR", media_type=raw, dtype="uint8", shape=[float("nan")]
            ),
            "shape bytes": fields_for(
                kind="TENSOR", media_type=raw, dtype="float32", shape=[3]
            ),
            "vector rank": fields_for(
                kind="VECTOR", media_type=raw, dtype="uint8", shape=[2, 4]
            ),
            "pixels on text": fields_for(width=1),
        }
        for name, data in invalid.items():
            with self.subTest(name):
                self.assertRaises(
                    DecisionContractError, ResourceDescriptor.from_dict, data
                )
        for name in fields_for():
            with self.subTest(missing=name):
                data = fields_for()
                del data[name]
                self.assertRaises(
                    DecisionContractError, ResourceDescriptor.from_dict, data
                )
        self.assert_code("unknown_field", lambda: describe(path="C:/x"))

    # {
    #   "責務": "大きさと画素数の上限の境界を確かめる",
    #   "処理": ["上限ちょうどは通り、1超えは拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_limits(self):
        describe(byte_size=MIB)
        self.assert_code("limit_exceeded", lambda: describe(byte_size=MIB + 1))
        png = {"kind": "IMAGE", "media_type": "image/png"}
        describe(**png, width=8000, height=5000)
        self.assert_code(
            "limit_exceeded", lambda: describe(**png, width=8001, height=5000)
        )

    # {
    #   "責務": "ROI内の矩形をframeの座標へ戻せることを確かめる",
    #   "処理": ["変換結果を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_roi_transform(self):
        descriptor = ResourceDescriptor.from_dict(roi_fields())
        self.assertEqual(
            (0.75, 0.0, 1.0, 0.25), descriptor.to_frame_bbox([0.5, 0, 1, 0.5])
        )
        self.assert_code(
            "invalid_value", lambda: describe().to_frame_bbox([0, 0, 1, 1])
        )

    # {
    #   "責務": "送信区分が実inventoryに登録され、同意の対象になる区分であることを確かめる",
    #   "処理": ["画像とROIの区分を確かめる", "送れない条件を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_remote_data_classes(self):
        inventory = load_data_inventory()
        image = describe(kind="IMAGE", media_type="image/png", width=1, height=1)
        roi = ResourceDescriptor.from_dict(roi_fields())
        for descriptor, expected in ((image, "raw_frame"), (roi, "cropped_image")):
            classes = remote_data_classes(descriptor, NOW)
            self.assertEqual({expected}, classes)
            self.assertLessEqual(
                inventory.effective_classes(classes),
                inventory.remote_eligible_classes(),
            )
        local = ResourceDescriptor.from_dict(
            roi_fields(privacy_class=["public", "local_only"])
        )
        for call in (
            lambda: remote_data_classes(local, NOW),
            lambda: remote_data_classes(roi, roi.expires_at),
            lambda: remote_data_classes(describe(), NOW),
            lambda: remote_data_classes(image.to_ref(), NOW),
        ):
            self.assert_code("invalid_value", call)


# {
#   "責務": "Local Handle storeの上限・失効・解放・照合を確かめる",
#   "フィールド": {"wall": "試験用の壁時計", "mono": "試験用の単調時計", "store": "対象"}
# }
class LocalHandleStoreTest(_Base):
    # {
    #   "責務": "注入した時計を持つstoreを用意する",
    #   "処理": ["時計を初期化する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        self.wall = NOW
        self.mono = 10.0
        self.store = self.make_store()

    # {
    #   "責務": "試験用の時計を使うstoreを作る",
    #   "処理": ["上限を渡して作る"],
    #   "引数": {"limits": "上限の指定"},
    #   "戻り値": {"LocalHandleStore": "store"}
    # }
    def make_store(self, **limits):
        return LocalHandleStore(
            now_ms=lambda: self.wall, monotonic=lambda: self.mono, **limits
        )

    # {
    #   "責務": "内容が複写され、何度も読め、解放後は拒否されることを確かめる",
    #   "処理": ["元の配列を書き換える", "解放の前後で読む"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_copy_reuse_release(self):
        source = bytearray(DATA)
        handle = self.store.put(describe(), source)
        source[0] = 0
        self.assertEqual(DATA, self.store.get(handle))
        self.assertEqual(DATA, self.store.get(handle))
        self.assertTrue(self.store.release(handle))
        self.assertFalse(self.store.release(handle))
        self.assert_code("invalid_value", lambda: self.store.get(handle))
        self.assertEqual((0, 0), self.store.usage())

    # {
    #   "責務": "同じidを登録し直しても古いhandleと別storeのhandleが読めないことを確かめる",
    #   "処理": ["解放して再登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stale_and_foreign_handle(self):
        old = self.store.put(describe(), DATA)
        self.assert_code("invalid_value", lambda: self.store.put(describe(), DATA))
        self.store.release(old)
        new = self.store.put(describe(), DATA)
        self.assert_code("invalid_value", lambda: self.store.get(old))
        self.assertFalse(self.store.release(old))
        self.assertEqual(DATA, self.store.get(new))
        other = self.make_store().put(describe(), DATA)
        self.assert_code("invalid_value", lambda: self.store.get(other))

    # {
    #   "責務": "ResourceRefからの参照が、一致する間だけ読めることを確かめる",
    #   "処理": ["不一致と解放後と別内容の再登録を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_resolve_ref(self):
        handle = self.store.put(describe(), DATA)
        ref = handle.descriptor.to_ref()
        self.assertEqual(DATA, self.store.resolve(ref))
        for bad in (
            ResourceRef("r1", "text/plain"),
            ResourceRef("r1", "text/plain", "0" * 64),
            ResourceRef("r1", "application/json", ref.sha256),
            handle,
        ):
            self.assert_code("invalid_value", lambda: self.store.resolve(bad))
        self.store.release(handle)
        self.assert_code("invalid_value", lambda: self.store.resolve(ref))
        other = b"ABCDEFGH"
        self.store.put(describe(sha256=hashlib.sha256(other).hexdigest()), other)
        self.assert_code("invalid_value", lambda: self.store.resolve(ref))

    # {
    #   "責務": "hash・大きさ・型の不一致を登録前に拒否することを確かめる",
    #   "処理": ["違う内容を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_mismatched_data(self):
        for data in (b"ABCDEFGH", b"abc", "abcdefgh"):
            with self.subTest(data=data):
                self.assert_code(
                    "invalid_value", lambda: self.store.put(describe(), data)
                )
        self.assertEqual((0, 0), self.store.usage())

    # {
    #   "責務": "壁時計と単調時計のどちらでも失効することと、長すぎる期限の拒否を確かめる",
    #   "処理": ["時計を進める"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expiry(self):
        handle = self.store.put(describe(), DATA)
        self.wall = NOW + 1000
        self.assert_code("invalid_value", lambda: self.store.get(handle))
        self.assert_code("invalid_value", lambda: self.store.put(describe(), DATA))
        self.wall = NOW
        handle = self.store.put(describe(), DATA)
        self.mono += 1.0
        self.assert_code("invalid_value", lambda: self.store.get(handle))
        self.assert_code(
            "limit_exceeded",
            lambda: self.store.put(describe(expires_at=NOW + MAX_TTL_MS + 1), DATA),
        )

    # {
    #   "責務": "件数と総量の上限で拒否し、失効分は空きになることを確かめる",
    #   "処理": ["上限まで登録する", "時計を進めて再登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_capacity(self):
        for limits in ({"max_count": 1}, {"max_total_bytes": 15}):
            with self.subTest(limits):
                self.wall = NOW
                store = self.make_store(**limits)
                first = store.put(describe(), DATA)
                second = describe(resource_id="r2", expires_at=NOW + 5000)
                self.assert_code("limit_exceeded", lambda: store.put(second, DATA))
                self.assertEqual(DATA, store.get(first))
                self.wall = NOW + 1000
                store.put(second, DATA)
                self.assertEqual((1, len(DATA)), store.usage())

    # {
    #   "責務": "寿命の単位ごとの解放と、閉じた後の拒否を確かめる",
    #   "処理": ["2つの単位を登録して解放する", "閉じる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_release_scope_and_close(self):
        first = self.store.put(describe(), DATA)
        second = self.store.put(describe(resource_id="r2", source_scope="task-2"), DATA)
        self.assertEqual(1, self.store.release_scope("task-1"))
        self.assert_code("invalid_value", lambda: self.store.get(first))
        self.assertEqual(DATA, self.store.get(second))
        self.store.close()
        self.store.close()
        self.assert_code("invalid_value", lambda: self.store.get(second))
        self.assert_code("invalid_value", lambda: self.store.put(describe(), DATA))


if __name__ == "__main__":
    unittest.main()
