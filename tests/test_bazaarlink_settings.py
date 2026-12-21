"""BazaarLink設定の読込口と同意の入口の試験（設計書 issue-1027）。ネットワークは使わない。"""

import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.bazaarlink_provider import FREE_MODEL_ALLOWLIST
from ai_game_player.bazaarlink_settings import (
    BazaarLinkSettings,
    load_bazaarlink_settings,
    parse_bazaarlink_settings,
)
from ai_game_player.consent_store import ConsentStore

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "bazaarlink.example.json"


# {
#   "責務": "設定の読込口と、同意の入口（fail-closed）を検証する",
#   "フィールド": []
# }
class BazaarLinkSettingsTest(unittest.TestCase):
    def test_default_disabled_and_billing_unconfirmed(self):
        settings = BazaarLinkSettings()
        self.assertIs(settings.config.enabled, False)
        self.assertIs(settings.billing_free_confirmed, False)
        self.assertFalse(settings.is_active())
        with tempfile.TemporaryDirectory() as tmp:
            missing = load_bazaarlink_settings(Path(tmp) / "none.json")
        self.assertFalse(missing.is_active())

    def test_example_file_is_valid_and_disabled(self):
        settings = load_bazaarlink_settings(EXAMPLE)
        self.assertFalse(settings.is_active())
        self.assertEqual(settings.config.model_allowlist, FREE_MODEL_ALLOWLIST)

    def test_enabled_must_be_bool(self):
        for value in ("true", 1, "yes", None):
            settings = parse_bazaarlink_settings(
                {"enabled": value, "billing_free_confirmed": True}
            )
            self.assertFalse(settings.is_active(), value)
        both = parse_bazaarlink_settings(
            {"enabled": True, "billing_free_confirmed": True}
        )
        self.assertTrue(both.is_active())
        only_enabled = parse_bazaarlink_settings({"enabled": True})
        self.assertFalse(only_enabled.is_active())
        self.assertIs(only_enabled.provider_config().enabled, False)

    def test_settings_reject_non_free_model(self):
        with self.assertRaises(ValueError):
            parse_bazaarlink_settings({"model_allowlist": ["openai/gpt-paid"]})
        with self.assertRaises(ValueError):
            parse_bazaarlink_settings({"model": "openai/gpt-paid"})
        with self.assertRaises(ValueError):
            parse_bazaarlink_settings(
                {
                    "model_allowlist": [FREE_MODEL_ALLOWLIST[1]],
                    "model": FREE_MODEL_ALLOWLIST[0],
                }
            )

    def test_settings_reject_quota_above_cap(self):
        for bad in (
            {"rpm": 11},
            {"daily_units": 51},
            {"rpm": 0},
            {"timeout_s": 61},
            {"rpm": True},
            {"timeout_s": 0},
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                parse_bazaarlink_settings(bad)

    def test_settings_reject_unknown_and_secret_keys(self):
        for bad in (
            {"api_key": "x"},
            {"unknown": 1},
            {"BAZAARLINK_API_KEY": "x"},
            {"token": "x"},
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                parse_bazaarlink_settings(bad)

    def test_settings_reject_unsafe_url(self):
        for bad in ("http://example.com/v1", "https://u:p@example.com/v1", "ftp://x"):
            with self.assertRaises(ValueError, msg=bad):
                parse_bazaarlink_settings({"base_url": bad})

    def test_broken_file_falls_back_to_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "b.json"
            for text in ("{bad", json.dumps({"api_key": "x", "enabled": True}), "[]"):
                path.write_text(text, encoding="utf-8")
                self.assertFalse(load_bazaarlink_settings(path).is_active())


# {
#   "責務": "ConsentStoreの組ごとの同意・fail-closed・撤回を検証する",
#   "フィールド": []
# }
class ConsentStoreTest(unittest.TestCase):
    def test_default_is_not_granted(self):
        store = ConsentStore(lambda: {})
        self.assertFalse(store.is_granted("decision_context", "api.bazaarlink.ai"))
        self.assertFalse(store.is_granted_for_any_destination("decision_context"))

    def test_grant_is_per_pair(self):
        data = {
            "grants": [{"data_class": "decision_context", "destination": "claude_cli"}]
        }
        store = ConsentStore(lambda: data)
        self.assertTrue(store.is_granted("decision_context", "claude_cli"))
        self.assertFalse(store.is_granted("decision_context", "api.bazaarlink.ai"))
        self.assertFalse(store.is_granted("history", "claude_cli"))

    def test_consent_store_fail_closed(self):
        def boom():
            raise OSError("x")

        bad_values = [
            [],
            {"grants": "x"},
            {"grants": [{"data_class": "decision_context"}]},
            {"grants": [{"data_class": "Bad Class", "destination": "a"}]},
            {
                "grants": [
                    {"data_class": "decision_context", "destination": "a", "x": 1}
                ]
            },
            {"other": 1},
            # 1件でも不正なら、正しい組も含めて全体を無効にする
            {"grants": [{"data_class": "history", "destination": "a"}, 5]},
        ]
        for value in bad_values:
            store = ConsentStore(lambda v=value: v)
            self.assertFalse(store.is_granted("decision_context", "a"), value)
            self.assertFalse(store.is_granted("history", "a"), value)
        self.assertFalse(ConsentStore(boom).is_granted("decision_context", "a"))

    def test_revocation_applies_from_next_read_and_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "consent.json"
            grant = {
                "grants": [
                    {
                        "data_class": "decision_context",
                        "destination": "api.bazaarlink.ai",
                    }
                ]
            }
            path.write_text(json.dumps(grant), encoding="utf-8")
            store = ConsentStore.from_file(path)
            self.assertTrue(store.is_granted("decision_context", "api.bazaarlink.ai"))
            path.write_text(json.dumps({"grants": []}), encoding="utf-8")
            self.assertFalse(store.is_granted("decision_context", "api.bazaarlink.ai"))
            path.unlink()
            self.assertFalse(store.is_granted("decision_context", "api.bazaarlink.ai"))


if __name__ == "__main__":
    unittest.main()
