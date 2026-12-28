"""モデル呼び出し記録の試験。偽のurlopenだけを使い、実モデルと実ネットワークは呼ばない。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from ai_game_player.engine import GamePlayerEngine
from ai_game_player.event_journal import EventJournal
from ai_game_player.model_call_record import record_model_call
from ai_game_player.model_call_view import main, read_model_calls
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.provider import OllamaProvider, RuleProvider
from ai_game_player.runtime.provider_selection import (
    DecisionProviderCatalog,
    default_catalog,
)
from ai_game_player.runtime.session_composition import _attach_model_call_selection

ENDPOINT = "http://127.0.0.1:11434"


# {
#   "責務": {"_Response": "urlopenの応答を模す。"},
#   "フィールド": {"body": "返す本文"}
# }
class _Response:
    # {
    #   "責務": "本文を保持する。",
    #   "処理": ["辞書をJSONの本文にする"],
    #   "引数": {"payload": "応答辞書"},
    #   "戻り値": []
    # }
    def __init__(self, payload: dict[str, object]) -> None:
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    # {
    #   "責務": "応答本文を返す。",
    #   "処理": ["保持した本文を返す"],
    #   "引数": [],
    #   "戻り値": {"bytes": "応答本文"}
    # }
    def read(self) -> bytes:
        return self.body


# {
#   "責務": {"ModelCallRecordTests": "選択と実際の呼び出しの記録と表示を確かめる。"},
#   "フィールド": {"journal": "一時Session Journal", "candidate": "許可候補"}
# }
class ModelCallRecordTests(unittest.TestCase):
    # {
    #   "責務": "一時Journalと候補を用意する。",
    #   "処理": ["一時directoryを作り、終了時に閉じて消す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "session.sqlite3"
        self.journal = EventJournal(self.path)
        self.addCleanup(self.journal.close)
        self.observation = ScreenObservation(
            "menu", 100, 80, features={"signature": "menu-v1"}
        )
        self.candidate = ActionCandidate("start", "wait", "Start", confidence=0.9)

    # {
    #   "責務": "偽の応答でOllamaの判断を1回記録して返す。",
    #   "処理": ["urlopenを差し替えてrecord_model_callを呼ぶ"],
    #   "引数": {"provider": "Provider", "fake": "urlopenの戻り値か例外"},
    #   "戻り値": {"ModelCallView": "記録した呼び出し"}
    # }
    def _call(self, provider: OllamaProvider, fake: object):
        options = (
            {"side_effect": fake}
            if isinstance(fake, BaseException)
            else {"return_value": fake}
        )
        with patch("ai_game_player.provider.urlopen", **options):
            try:
                record_model_call(
                    self.journal,
                    provider,
                    lambda: provider.choose([self.candidate]),
                )
            except RuntimeError:
                pass
        return read_model_calls(self.path)[-1]

    # {
    #   "責務": "成功応答を作る。",
    #   "処理": ["候補を選ぶ応答を作り、指定時はモデル名を付ける"],
    #   "引数": {"model": "応答が申告するモデル名。Noneなら付けない"},
    #   "戻り値": {"_Response": "応答"}
    # }
    def _success(self, model: str | None) -> _Response:
        payload: dict[str, object] = {
            "response": json.dumps({"action_id": "start", "reason": "secret-reason"})
        }
        if model is not None:
            payload["model"] = model
        return _Response(payload)

    def test_rule_provider_marks_model_as_not_applicable(self) -> None:
        engine = GamePlayerEngine(
            self.directory / "game", RuleProvider(), event_journal=self.journal
        )
        engine.step(self.observation, [self.candidate])
        [view] = read_model_calls(self.path)
        self.assertEqual(view.status, "completed")
        self.assertEqual(view.payload["configured"]["model"]["state"], "not_applicable")
        self.assertEqual(view.payload["actual"]["model"]["state"], "not_applicable")
        self.assertEqual(view.payload["actual"]["call"]["state"], "confirmed")
        self.assertEqual(view.payload["selected"]["state"], "unconfirmed")
        self.assertIsNotNone(view.snapshot_id)

    def test_ollama_success_separates_configured_and_served_model(self) -> None:
        view = self._call(OllamaProvider("set-model"), self._success("served-model"))
        self.assertEqual(view.status, "completed")
        self.assertEqual(view.payload["configured"]["model"]["value"], "set-model")
        self.assertEqual(view.payload["actual"]["model"]["value"], "served-model")
        self.assertEqual(view.payload["load_confirmed"]["state"], "unconfirmed")
        self.assertEqual(view.payload["destination"], "local")

    def test_missing_served_model_is_not_replaced_by_configured_model(self) -> None:
        view = self._call(OllamaProvider("set-model"), self._success(None))
        model = view.payload["actual"]["model"]
        self.assertEqual(model["state"], "unconfirmed")
        self.assertIsNone(model["value"])
        self.assertTrue(model["reason"])

    def test_communication_failure_and_timeout_are_distinguished(self) -> None:
        provider = OllamaProvider("set-model")
        failed = self._call(provider, URLError("refused secret-host"))
        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.payload["error_type"], "RuntimeError")
        self.assertEqual(failed.payload["actual"]["call"]["state"], "unconfirmed")
        for error in (TimeoutError(), URLError(TimeoutError())):
            self.assertEqual(self._call(provider, error).status, "timed_out")

    def test_stale_evidence_is_not_reused_when_nothing_is_sent(self) -> None:
        provider = OllamaProvider("set-model")
        self._call(provider, self._success("served-model"))
        with self.assertRaises(ValueError):
            record_model_call(self.journal, provider, lambda: provider.choose([]))
        view = read_model_calls(self.path)[-1]
        self.assertEqual(view.status, "failed")
        self.assertEqual(view.payload["actual"]["model"]["state"], "unconfirmed")

    def test_fallback_selection_is_recorded(self) -> None:
        builtin = default_catalog()
        rule, ollama = (builtin._entry(name) for name in ("ローカル規則", "Ollama"))

        def broken(_model: str, _endpoint: str) -> object:
            raise RuntimeError("secret-path")

        catalog = DecisionProviderCatalog((rule,))
        catalog.register(
            type(ollama)(
                "Broken",
                type(rule.manifest)(
                    manifest_id="decision.broken",
                    capabilities=rule.manifest.capabilities,
                    config_namespace="providers.decision.broken",
                    fallback_manifest_id="decision.rule",
                ),
                broken,
                remote=False,
            )
        )
        resolution = catalog.resolve("Broken", "m", ENDPOINT)
        _attach_model_call_selection(resolution.provider, resolution, catalog)
        record_model_call(
            self.journal,
            resolution.provider,
            lambda: resolution.provider.choose([self.candidate]),
        )
        [view] = read_model_calls(self.path)
        self.assertEqual(view.payload["configured"]["requested_provider"], "Broken")
        self.assertEqual(view.payload["selected"]["value"], "decision.rule")
        self.assertTrue(view.payload["fallback"]["used"])
        [reason] = view.payload["fallback"]["reasons"]
        self.assertEqual(
            (reason["manifest_id"], reason["reason"]),
            ("decision.broken", "initialization failed"),
        )

    def test_secrets_and_prompt_are_not_stored_and_cli_is_read_only(self) -> None:
        self._call(OllamaProvider("set-model"), self._success("served-model"))
        self._call(OllamaProvider("set-model"), URLError("secret-host"))
        events = self.journal.last_sequence
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main([str(self.path)]), 0)
        stored = output.getvalue() + json.dumps(
            [str(view.payload) for view in read_model_calls(self.path)]
        )
        for forbidden in ("secret-reason", "secret-host", "11434", "menu-v1"):
            self.assertNotIn(forbidden, stored)
        self.assertIn("served-model", output.getvalue())
        self.assertEqual(self.journal.last_sequence, events)
        missing = self.directory / "missing.sqlite3"
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(missing)]), 1)
        self.assertFalse(missing.exists())

    def test_call_without_finish_record_is_unfinished(self) -> None:
        with self.assertRaises(KeyboardInterrupt):
            record_model_call(
                self.journal,
                RuleProvider(),
                lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
            )
        self.assertEqual(read_model_calls(self.path)[0].status, "unfinished")

    def test_record_failure_does_not_change_the_decision(self) -> None:
        self.journal.close()
        with self.assertLogs("ai_game_player.model_call_record", "WARNING"):
            result = record_model_call(self.journal, RuleProvider(), lambda: 7)
        self.assertEqual(result, 7)


if __name__ == "__main__":
    unittest.main()
