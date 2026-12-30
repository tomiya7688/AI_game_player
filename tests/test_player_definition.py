"""PlayerDefinition 構成スキーマと Store / Import / Export の単体テスト。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from ai_game_player.player_definition import (
    PlayerDefinition,
    PlayerDefinitionError,
    PlayerDefinitionStore,
    export_player_definition_json,
    import_player_definition_json,
    validate_player_references,
)


# {
#   "責務": "PlayerDefinitionのroundtrip・参照検査・安全固定・秘密拒否を検証する。",
#   "フィールド": {}
# }
class PlayerDefinitionTest(unittest.TestCase):
    # {
    #   "責務": "misk / custom-minimal / custom-learned の3種が同じ汎用スキーマでroundtripすることを確かめる。",
    #   "処理": ["各profileをexport→importし一致を検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_three_profiles_roundtrip_with_generic_schema(self) -> None:
        profiles = (
            PlayerDefinition(
                profile_id="misk",
                display_name="賢者ミスク",
                version=1,
                template_id="tpl-core",
                instance_id="inst-misk-1",
                model_refs=("model-qwen-local",),
                asset_refs=("asset-ghost-sprite",),
                expression_profile_id="expr-misk",
                flow_profile_id="flow-default",
                reasoner_stack_id="stack-standard",
                per_game_overrides=(("game-2048", "override-2048"),),
                metadata=(("author", "Tomiya"),),
            ),
            PlayerDefinition(
                profile_id="custom-minimal",
                display_name="最小プレイヤー",
                version=1,
            ),
            PlayerDefinition(
                profile_id="custom-learned",
                display_name="学習済みカスタム",
                version=2,
                parent_profile_id="custom-minimal",
                model_refs=("model-qwen-local", "model-vlm-small"),
                learning_profile_id="learn-v1",
                exploration_profile_id="explore-v1",
                resource_profile_id="res-balanced",
            ),
        )
        for profile in profiles:
            with self.subTest(profile_id=profile.profile_id):
                raw = export_player_definition_json(profile)
                restored = import_player_definition_json(raw)
                self.assertEqual(restored, profile)
                self.assertEqual(restored.safety_core_mode, "locked")

    # {
    #   "責務": "未導入モデル・未検証アセット・不正schema versionを明示拒否することを確かめる。",
    #   "処理": ["参照検査とschema_version改変の拒否を検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_missing_refs_and_unsupported_version_rejected(self) -> None:
        definition = PlayerDefinition(
            profile_id="custom-a",
            display_name="Custom A",
            version=1,
            model_refs=("model-missing",),
            asset_refs=("asset-missing",),
        )
        with self.assertRaises(PlayerDefinitionError) as ctx:
            validate_player_references(
                definition, known_models=("model-other",), known_assets=("asset-missing",)
            )
        self.assertEqual(ctx.exception.code, "missing_model")

        with self.assertRaises(PlayerDefinitionError) as ctx:
            validate_player_references(
                definition,
                known_models=("model-missing",),
                known_assets=("asset-other",),
            )
        self.assertEqual(ctx.exception.code, "missing_asset")

        doc = definition.to_dict()
        doc["schema_version"] = 99
        with self.assertRaises(PlayerDefinitionError) as ctx:
            import_player_definition_json(json.dumps(doc))
        self.assertEqual(ctx.exception.code, "unsupported_schema_version")

    # {
    #   "責務": "秘密情報・実行コード・safety_core_mode緩和が拒否されることを確かめる。",
    #   "処理": ["api_key metadata・eval()文字列・unlockedモードを拒否確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_secret_code_and_safety_override_rejected(self) -> None:
        with self.assertRaises(PlayerDefinitionError) as ctx:
            PlayerDefinition(
                profile_id="bad-1",
                display_name="Bad",
                version=1,
                metadata=(("api_key", "dummy"),),
            )
        self.assertEqual(ctx.exception.code, "secret_forbidden")

        with self.assertRaises(PlayerDefinitionError) as ctx:
            PlayerDefinition(
                profile_id="bad-2",
                display_name="Bad",
                version=1,
                metadata=(("note", "eval(1+1)"),),
            )
        self.assertEqual(ctx.exception.code, "code_forbidden")

        with self.assertRaises(PlayerDefinitionError) as ctx:
            PlayerDefinition(
                profile_id="bad-3",
                display_name="Bad",
                version=1,
                safety_core_mode="unlocked",
            )
        self.assertEqual(ctx.exception.code, "safety_core_immutable")

    # {
    #   "責務": "Storeのファイルexport/importと古いversion拒否を確かめる。",
    #   "処理": ["一時ディレクトリで保存→再読込→stale version拒否を検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_store_file_roundtrip_and_stale_version(self) -> None:
        store = PlayerDefinitionStore()
        definition = PlayerDefinition(
            profile_id="misk", display_name="賢者ミスク", version=2
        )
        store.register(definition)
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "misk.json"
            store.export_to_file("misk", target)
            loaded_store = PlayerDefinitionStore()
            loaded = loaded_store.import_from_file(target)
            self.assertEqual(loaded, definition)
            with self.assertRaises(PlayerDefinitionError) as ctx:
                loaded_store.register(
                    PlayerDefinition(
                        profile_id="misk", display_name="賢者ミスク", version=1
                    )
                )
            self.assertEqual(ctx.exception.code, "stale_version")


if __name__ == "__main__":
    unittest.main()
