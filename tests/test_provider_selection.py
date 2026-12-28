"""Issue #498: Capability登録とCompositionResolverによるSessionのProvider選択の試験。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from ai_game_player.provider import OllamaProvider, RuleProvider
from ai_game_player.run_control import RunController
from ai_game_player.runtime_log import RuntimeLog
from ai_game_player.runtime.manifest import CapabilityManifest
from ai_game_player.runtime.provider_selection import (
    DECISION_CAPABILITY,
    DecisionProviderCatalog,
    DecisionProviderEntry,
    ProviderResolution,
    ProviderUnavailableError,
    catalog_from_factories,
    default_catalog,
    record_resolution,
)
from ai_game_player.runtime.session_composition import (
    RuntimeComposition,
    SessionRuntimeConfiguration,
)


# {
#   "責務": "状態を指定できるfake Provider",
#   "フィールド": {
#     "healthy": "health checkの結果",
#     "fail_initialize": "初期化を失敗させるか",
#     "closed": "close回数"
#   }
# }
class Provider:
    def __init__(self, *, healthy: bool = True, fail_initialize: bool = False):
        self.healthy = healthy
        self.fail_initialize = fail_initialize
        self.closed = 0

    # {
    #   "責務": "初期化を模す",
    #   "処理": "指定があれば例外を送出する",
    #   "引数": {},
    #   "戻り値": []
    # }
    def initialize(self) -> None:
        if self.fail_initialize:
            raise RuntimeError("startup failed")

    # {
    #   "責務": "健全性を返す",
    #   "処理": "指定値を返す",
    #   "引数": {},
    #   "戻り値": "真偽値"
    # }
    def is_healthy(self) -> bool:
        return self.healthy

    # {
    #   "責務": "解放を数える",
    #   "処理": "回数を増やす",
    #   "引数": {},
    #   "戻り値": []
    # }
    def close(self) -> None:
        self.closed += 1


# {
#   "責務": "ProviderとJournalだけを持つfake pipeline",
#   "フィールド": {
#     "provider": "注入されたProvider",
#     "journal": "Session Journal"
#   }
# }
class Pipeline:
    def __init__(self, source, game_directory, provider, controller, **arguments):
        self.provider = provider
        self.journal = arguments.get("event_journal")

    # {
    #   "責務": "Journalを閉じる",
    #   "処理": "Journalがあれば閉じる",
    #   "引数": {},
    #   "戻り値": []
    # }
    def close(self) -> None:
        if self.journal is not None:
            self.journal.close()


# {
#   "責務": "記録を保持するfake RuntimeLog",
#   "フィールド": {
#     "records": "記録の列"
#   }
# }
class Log:
    def __init__(self):
        self.records = []

    # {
    #   "責務": "記録を追加する",
    #   "処理": "イベントと文脈を保持する",
    #   "引数": {
    #     "event": "種類",
    #     "message": "本文",
    #     "context": "文脈"
    #   },
    #   "戻り値": []
    # }
    def write(self, event, message="", context=None):
        self.records.append((event, context))


# {
#   "責務": "試験用の登録1件を作る",
#   "処理": "名前からManifestを作り、生成関数とまとめる",
#   "引数": {"name": "表示名", "manifest_id": "識別子", "factory": "生成関数", "fallback": "代替先", "remote": "remote区分"},
#   "戻り値": "DecisionProviderEntry"
# }
def entry(name, manifest_id, factory, *, fallback=None, remote=False):
    return DecisionProviderEntry(
        name=name,
        manifest=CapabilityManifest(
            manifest_id=manifest_id,
            capabilities=frozenset({DECISION_CAPABILITY}),
            config_namespace=f"providers.{manifest_id}",
            fallback_manifest_id=fallback,
        ),
        factory=factory,
        remote=remote,
    )


# {
#   "責務": "生成失敗を模す",
#   "処理": "例外を送出する",
#   "引数": {
#     "_model": "未使用",
#     "_endpoint": "未使用"
#   },
#   "戻り値": []
# }
def raise_startup(_model, _endpoint):
    raise RuntimeError("factory failed")


# {
#   "責務": "Provider選択の受入条件を確かめる",
#   "フィールド": {}
# }
class ProviderSelectionTest(unittest.TestCase):
    # {
    #   "責務": "AからBへ代替する登録を作る",
    #   "処理": "2件を登録する",
    #   "引数": {
    #     "first": "A",
    #     "second": "B",
    #     "remote": "Bのremote区分",
    #     "options": "catalogの指定"
    #   },
    #   "戻り値": "catalogとB"
    # }
    def catalog(self, first, second=None, *, remote=False, **options):
        second = second or Provider()
        catalog = DecisionProviderCatalog(
            [
                entry("A", "decision.a", lambda *_: first, fallback="decision.b"),
                entry("B", "decision.b", lambda *_: second, remote=remote),
            ],
            **options,
        )
        return catalog, second

    # {
    #   "責務": "同じSession APIでProviderを生成して解放する",
    #   "処理": "Session runtimeを作り、使われたProviderを取り出して閉じる",
    #   "引数": {
    #     "catalog": "登録",
    #     "name": "選ぶ名前",
    #     "log": "記録先"
    #   },
    #   "戻り値": "pipelineへ渡ったProvider"
    # }
    def session(self, catalog, name, log=None):
        with tempfile.TemporaryDirectory() as directory:
            if log is not None:
                log.path = Path(directory) / "runtime.jsonl"
            runtime = RuntimeComposition(
                provider_catalog=catalog, pipeline_factory=Pipeline
            ).create_session_runtime(
                self.configuration(name, Path(directory)),
                source=object(),
                controller=RunController(),
                runtime_log=log,
            )
            used = runtime.pipeline.provider
            runtime.close()
        return used

    # {"責務": "Session設定を作る", "処理": ["dry runの固定値で組み立てる"], "引数": {"name": "Provider名", "directory": "保存先"}, "戻り値": "SessionRuntimeConfiguration"}
    def configuration(self, name, directory):
        return SessionRuntimeConfiguration(
            provider_name=name,
            model="m",
            endpoint="http://localhost",
            game_directory=directory,
            dry_run=True,
            window_handle=None,
            input_mode="window_message",
            window_process_id=None,
        )

    def test_session_falls_back_from_unavailable_provider(self):
        for broken in (Provider(healthy=False), Provider(fail_initialize=True)):
            catalog, second = self.catalog(broken)
            log = Log()

            used = self.session(catalog, "A", log)

            self.assertIs(second, used)
            self.assertEqual("decision.b", used.model_call_selection.manifest_id)
            self.assertEqual(1, broken.closed)
            self.assertEqual(1, second.closed)
            event, context = log.records[0]
            self.assertEqual("provider_resolution", event)
            self.assertEqual("decision.b", context["selected"])
            self.assertTrue(context["degraded"])
            self.assertEqual("decision.a", context["reasons"][0]["manifest_id"])

    # {"責務": "代替がない選択は記録を増やさないことを確かめる", "処理": ["Bを直接選ぶ"], "引数": {}, "戻り値": []}
    def test_direct_selection_writes_no_record(self):
        catalog, second = self.catalog(Provider())
        log = Log()

        self.assertIs(second, self.session(catalog, "B", log))
        self.assertEqual([], log.records)

    # {"責務": "記録先の失敗でも選択結果は返り、失敗は型名だけの警告logに残ることを確かめる", "処理": ["保存先をディレクトリにしてOSErrorを起こす", "代替の選択結果を記録させる", "警告logに型名があり保存先のパスが無いことを確かめる"], "引数": {}, "戻り値": []}
    def test_record_failure_keeps_resolution_and_logs_type_only(self):
        with tempfile.TemporaryDirectory() as directory:
            blocked = Path(directory) / "log_dir"
            blocked.mkdir()
            resolution = ProviderResolution(
                requested="A",
                manifest_id="decision.b",
                provider=None,
                degraded=True,
                reasons=(),
                elapsed_ms=1.5,
            )

            with self.assertLogs(
                "ai_game_player.runtime.provider_selection", "WARNING"
            ) as captured:
                self.assertIsNone(record_resolution(RuntimeLog(blocked), resolution))

        output = "\n".join(captured.output)
        # 理由: ディレクトリへの書込みで出る例外型はOSごとに異なる（WindowsではPermissionError）ため、型名の形だけを確かめる。
        self.assertRegex(output, r"error=\w*Error\b")
        self.assertNotIn(str(blocked), output)

    def test_undeclared_provider_is_never_used_as_fallback(self):
        other = Provider()
        catalog = DecisionProviderCatalog(
            [
                entry("A", "decision.a", raise_startup),
                entry("B", "decision.b", lambda *_: other),
            ]
        )

        with self.assertRaisesRegex(RuntimeError, "factory failed"):
            self.session(catalog, "A")
        self.assertEqual(0, other.closed)

    def test_remote_fallback_requires_consent(self):
        created = []
        catalog = DecisionProviderCatalog(
            [
                entry("A", "decision.a", raise_startup, fallback="decision.b"),
                entry(
                    "B",
                    "decision.b",
                    lambda *_: created.append(1) or Provider(),
                    remote=True,
                ),
            ]
        )

        with self.assertRaises(ProviderUnavailableError) as caught:
            catalog.resolve("A", "m", "e")
        self.assertEqual([], created)
        self.assertIn("remote", str(caught.exception))

        allowed, second = self.catalog(
            Provider(healthy=False), remote=True, allow_remote_fallback=True
        )
        self.assertIs(second, allowed.resolve("A", "m", "e").provider)

    def test_ollama_as_fallback_is_remote_only_for_non_loopback_endpoint(self):
        ollama = default_catalog()._entries["Ollama"]

        for endpoint in ("http://127.0.0.1:11434", "http://localhost", "http://[::1]"):
            self.assertFalse(ollama.is_remote(endpoint))
        for endpoint in ("https://example.invalid", "http://192.0.2.1", ""):
            self.assertTrue(ollama.is_remote(endpoint))

    def test_directly_selected_remote_provider_needs_no_fallback_consent(self):
        provider = Provider()
        catalog = DecisionProviderCatalog(
            [entry("R", "decision.r", lambda *_: provider, remote=True)]
        )

        self.assertIs(provider, catalog.resolve("R", "m", "e").provider)

    def test_health_failure_without_fallback_is_typed_and_closes(self):
        provider = Provider(healthy=False)
        catalog = DecisionProviderCatalog(
            [entry("A", "decision.a", lambda *_: provider)]
        )

        with self.assertRaises(ProviderUnavailableError) as caught:
            catalog.resolve("A", "m", "e")

        self.assertEqual("decision.a", caught.exception.reasons[0].manifest_id)
        self.assertEqual(1, provider.closed)

    def test_disabled_provider_is_hidden_and_skipped(self):
        first = Provider()
        catalog, second = self.catalog(first)
        catalog.disable("A")

        self.assertEqual(("B",), catalog.names())
        self.assertIs(second, catalog.resolve("A", "m", "e").provider)
        catalog.disable("B")
        with self.assertRaises(ProviderUnavailableError):
            catalog.resolve("A", "m", "e")
        catalog.enable("A")
        self.assertIs(first, catalog.resolve("A", "m", "e").provider)

    def test_unknown_and_duplicate_registrations_are_rejected(self):
        catalog = DecisionProviderCatalog([entry("A", "decision.a", raise_startup)])

        with self.assertRaisesRegex(ValueError, "Unsupported decision provider: x"):
            catalog.resolve("x", "m", "e")
        with self.assertRaises(ValueError):
            catalog.register(entry("A", "decision.z", raise_startup))
        with self.assertRaises(ValueError):
            catalog.register(entry("Z", "decision.a", raise_startup))

    def test_default_catalog_keeps_gui_names_and_provider_types(self):
        catalog = default_catalog()

        self.assertEqual(("ローカル規則", "Ollama"), catalog.names())
        self.assertIsInstance(
            catalog.resolve("ローカル規則", "", "").provider, RuleProvider
        )
        ollama = catalog.resolve("Ollama", "model-a", "http://localhost:1/")
        self.assertIsInstance(ollama.provider, OllamaProvider)
        self.assertEqual("model-a", ollama.provider.model)
        self.assertEqual("http://localhost:1", ollama.provider.endpoint)
        self.assertFalse(ollama.degraded)

    def test_factories_and_catalog_cannot_both_be_given(self):
        with self.assertRaises(ValueError):
            RuntimeComposition(
                provider_factories={}, provider_catalog=default_catalog()
            )

    # {"責務": "全候補の失敗理由が候補ごとに残ることを確かめる", "処理": ["AもBもhealth失敗にする"], "引数": {}, "戻り値": []}
    def test_every_failed_candidate_has_its_own_reason(self):
        catalog, _ = self.catalog(Provider(healthy=False), Provider(healthy=False))

        with self.assertRaises(ProviderUnavailableError) as caught:
            catalog.resolve("A", "m", "e")

        self.assertEqual(
            ["decision.a", "decision.b"],
            [item.manifest_id for item in caught.exception.reasons],
        )

    # {"責務": "注入factoryへ置き換えてもremote区分が残ることを確かめる", "処理": ["外部endpointのOllamaと未知の注入Providerを代替先にする"], "引数": {}, "戻り値": []}
    def test_injected_factories_keep_remote_restriction_on_fallback(self):
        for target in ("decision.ollama", "decision.injected_1"):
            created = []

            # {"責務": "生成されたかを数える", "処理": ["回数を記録してProviderを返す"], "引数": {"_": "未使用"}, "戻り値": "Provider"}
            def factory(*_, created=created):
                created.append(1)
                return Provider()

            catalog = catalog_from_factories(
                {"Ollama": factory, "custom": factory}
                if target == "decision.injected_1"
                else {"Ollama": factory}
            )
            if target == "decision.injected_1":
                target = catalog._entries["custom"].manifest.manifest_id
            catalog.register(entry("A", "decision.a", raise_startup, fallback=target))

            with self.assertRaises(ProviderUnavailableError):
                catalog.resolve("A", "m", "https://example.invalid")
            self.assertEqual([], created)

    # {"責務": "移行済みの2回目以降もJournalへ選択結果が残ることを確かめる", "処理": ["実Pipelineで2 Session生成し、2回目のJournalを読む"], "引数": {}, "戻り値": []}
    def test_resolution_reaches_journal_of_later_sessions(self):
        catalog, _ = self.catalog(Provider(healthy=False))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            composition = RuntimeComposition(provider_catalog=catalog)
            log = RuntimeLog(root / "runtime.jsonl")
            for _ in range(2):
                runtime = composition.create_session_runtime(
                    self.configuration("A", root / "game"),
                    source=object(),
                    controller=RunController(),
                    runtime_log=log,
                )
                journal_path = runtime.pipeline.event_journal.path
                runtime.close()
            with closing(sqlite3.connect(journal_path)) as connection:
                events = str(
                    connection.execute("SELECT envelope_json FROM events").fetchall()
                )

        self.assertIn("provider_resolution", events)

    # {"責務": "評価を持たないProviderはSession内でもローカル評価になることを確かめる", "処理": ["Session内で終局評価する"], "引数": {}, "戻り値": []}
    def test_session_outcome_uses_local_evaluator_without_provider_support(self):
        catalog, _ = self.catalog(Provider())
        expected = object.__new__(type("Assessment", (), {"status": "ongoing"}))

        class Evaluator:
            def assess(self, _observation, _previous=None):
                return expected

        with tempfile.TemporaryDirectory() as directory:
            runtime = RuntimeComposition(
                provider_catalog=catalog,
                pipeline_factory=Pipeline,
                outcome_evaluator_factory=Evaluator,
            ).create_session_runtime(
                self.configuration("A", Path(directory)),
                source=object(),
                controller=RunController(),
            )
            try:
                self.assertIs(expected, runtime.assess_outcome(object(), None))
            finally:
                runtime.close()


if __name__ == "__main__":
    unittest.main()
