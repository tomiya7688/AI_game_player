"""外部送信の関門（Issue #226）の試験。ネットワークは使わずurlopenを差し替える。"""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_game_player.consent_store import ConsentStore
from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.knowledge import KnowledgeStore
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.provider import OllamaProvider
from ai_game_player.remote_transmission import (
    RemoteTransmissionDenied,
    RemoteTransmissionGate,
    is_remote_endpoint,
)
from tools.remote_consent import main

REMOTE = "https://ollama.example.invalid"
HOST = "ollama.example.invalid"
SITE = "ai_game_player.provider:OllamaProvider._request_decision"
CLASSES = ("decision_context", "ocr_text", "ui_metadata", "history", "model_output")


# {
#   "責務": "試験用の同意の組を作る",
#   "処理": ["区分ごとに宛先とmodeを付ける"],
#   "引数": {"classes": "区分ID", "destination": "宛先", "mode": "allowかauto"},
#   "戻り値": {"data": "同意ファイルと同じ形の辞書"}
# }
def grants(classes=CLASSES, destination=HOST, mode="allow"):
    return {
        "grants": [
            {"data_class": name, "destination": destination, "mode": mode}
            for name in classes
        ]
    }


# {
#   "責務": "urlopenの応答の代わり",
#   "フィールド": {}
# }
class _Response:
    # {
    #   "責務": "with文へ自身を渡す",
    #   "処理": ["自身を返す"],
    #   "引数": [],
    #   "戻り値": {"response": "自身"}
    # }
    def __enter__(self):
        return self

    # {
    #   "責務": "with文を終える",
    #   "処理": ["例外を抑えない"],
    #   "引数": {"args": "例外情報"},
    #   "戻り値": {"suppress": "False"}
    # }
    def __exit__(self, *args):
        return False

    # {
    #   "責務": "固定の応答本文を返す",
    #   "処理": ["JSONにする"],
    #   "引数": [],
    #   "戻り値": {"body": "bytes"}
    # }
    def read(self):
        return json.dumps({"response": json.dumps({"action_id": "start"})}).encode()


# {
#   "責務": "同意・分類・認証情報・再試行・監査の関門と、OllamaProviderを通した統合を確かめる",
#   "フィールド": {"events": "監査event"}
# }
class RemoteTransmissionTest(unittest.TestCase):
    # {
    #   "責務": "監査eventの入れ物と判断材料を用意する",
    #   "処理": ["候補1件のDecision Contextを作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.events: list[dict] = []
        candidate = ActionCandidate("start", "click", "START", 1, 2)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = KnowledgeStore(Path(directory.name) / "knowledge.json")
        store.add("strategy", "START", "secret-knowledge-excerpt", 0.9)
        self.context = DecisionContextBuilder(knowledge_store=store).build(
            ScreenObservation("menu", 3, 4, ["START"], {"signature": "s"}),
            [candidate],
            [candidate],
        )

    # {
    #   "責務": "指定の同意を読む関門を作る",
    #   "処理": ["監査eventを記録する"],
    #   "引数": {"data": "同意の辞書", "judge": "autoの判断関数"},
    #   "戻り値": {"gate": "RemoteTransmissionGate"}
    # }
    def gate(self, data, judge=None):
        return RemoteTransmissionGate(
            ConsentStore(lambda: data, judge), audit=self.events.append
        )

    # {
    #   "責務": "関門が指定の理由で拒否することを確かめる",
    #   "処理": ["authorizeを呼んで例外の理由を調べる"],
    #   "引数": {"gate": "関門", "payload": "送る辞書", "reason": "期待する理由", "endpoint": "接続先"},
    #   "戻り値": {"denied": "例外"}
    # }
    def denied(self, gate, payload, reason, endpoint=REMOTE):
        with self.assertRaises(RemoteTransmissionDenied) as caught:
            gate.authorize(SITE, endpoint, payload)
        self.assertEqual(reason, caught.exception.reason)
        return caught.exception

    def test_default_without_consent_sends_nothing(self) -> None:
        provider = OllamaProvider("m", REMOTE, gate=self.gate({}))
        with patch("ai_game_player.provider.urlopen") as urlopen:
            with self.assertRaises(RemoteTransmissionDenied) as caught:
                provider.choose_context(self.context)
            with self.assertRaises(RemoteTransmissionDenied):
                provider.assess_outcome(ScreenObservation("s", 1, 1, ["x"], {}))
        urlopen.assert_not_called()
        self.assertIn("tools/remote_consent.py", str(caught.exception))
        self.assertEqual([False, False], [e["allowed"] for e in self.events])
        self.assertNotIn("START", json.dumps(self.events))

    def test_consented_payload_is_sent_without_knowledge(self) -> None:
        provider = OllamaProvider("m", REMOTE, gate=self.gate(grants()))
        with patch("ai_game_player.provider.urlopen", return_value=_Response()) as sent:
            provider.choose_context(self.context)
        body = json.loads(sent.call_args.args[0].data)
        self.assertNotIn('"knowledge', body["prompt"])
        self.assertNotIn("secret-knowledge-excerpt", body["prompt"])
        self.assertEqual(["knowledge"], self.events[-1]["removed_classes"])
        self.assertTrue(self.events[-1]["allowed"])

    def test_loopback_is_unchanged(self) -> None:
        payload = {"anything": 1}
        for endpoint in (
            "http://127.0.0.1:11434",
            "http://localhost:1",
            "http://[::1]:11434",
        ):
            self.assertIs(payload, self.gate({}).authorize(SITE, endpoint, payload))
        self.assertTrue(is_remote_endpoint("http://192.168.0.2:11434"))

    # {
    #   "責務": "LAN・private addressも端末外として、同意が無ければ送らないことを確かめる",
    #   "処理": ["別の宛先だけの同意で拒否される", "urlopenが呼ばれない", "そのaddressの同意があれば通る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_lan_addresses_need_consent(self) -> None:
        payload = {"observation": {"screen_id": "a"}}
        gate = self.gate(grants())
        for endpoint in (
            "http://192.168.0.2:11434",
            "http://10.0.0.5:11434",
            "http://172.16.0.1:11434",
            "http://169.254.1.1:11434",
            "http://[fd00::1]:11434",
        ):
            with self.subTest(endpoint=endpoint):
                self.denied(gate, payload, "consent_missing", endpoint)
                provider = OllamaProvider("m", endpoint, gate=gate)
                with patch("ai_game_player.provider.urlopen") as urlopen:
                    with self.assertRaises(RemoteTransmissionDenied):
                        provider.choose_context(self.context)
                urlopen.assert_not_called()
        allowed = self.gate(grants(destination="192.168.0.2"))
        allowed.authorize(SITE, "http://192.168.0.2:11434", payload)

    # {
    #   "責務": "空のdict・listでも未登録のfieldは拒否し、正規の空の項目は通すことを確かめる",
    #   "処理": ["未登録の空コンテナを拒否する", "登録済みと規則の途中の空コンテナを通す", "前画面なしの状態評価が送れる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_empty_containers_fail_closed_only_when_unknown(self) -> None:
        gate = self.gate(grants())
        for payload in (
            {"raw_frame": {}},
            {"raw_frame": []},
            {"observation": {"unknown": []}},
        ):
            with self.subTest(payload=payload):
                self.denied(gate, payload, "unclassified_field")
        gate.authorize(
            SITE,
            REMOTE,
            {
                "previous": {},
                "observation": {"screen_id": "a", "features": {}, "ocr_text": []},
                "decision_context": {"candidates": [], "recent_history": []},
            },
        )
        provider = OllamaProvider("m", REMOTE, gate=gate)
        with patch("ai_game_player.provider.urlopen", return_value=_Response()) as sent:
            try:
                provider.assess_outcome(ScreenObservation("s", 1, 1, [], {}))
            except (RuntimeError, ValueError) as error:
                # 固定応答は判断用なので解析は失敗してよい。関門の拒否は許さない
                self.assertNotIsInstance(error, RemoteTransmissionDenied)
        sent.assert_called_once()

    def test_consent_is_per_class_and_destination(self) -> None:
        payload = {"decision_context": {"state": {"visible_text": ["a"]}}}
        other = self.gate(grants(destination="other.invalid"))
        self.denied(other, payload, "consent_missing")
        payload = {"observation": {"screen_id": "a", "ocr_text": ["b"]}}
        partial = self.gate(grants(("ocr_text",)))
        error = self.denied(partial, payload, "consent_missing")
        self.assertEqual(("ui_metadata",), error.data_classes)

    def test_credential_and_unknown_fields_are_rejected(self) -> None:
        gate = self.gate(grants())
        self.denied(
            gate, {"observation": {"features": {"api_key": "x"}}}, "credential_field"
        )
        self.denied(gate, {"raw_frame": "AAAA"}, "unclassified_field")
        self.denied(
            gate,
            {"purpose": "p"},
            "credential_in_endpoint",
            "https://user:pw@ollama.example.invalid",
        )

    def test_broken_check_fails_closed(self) -> None:
        self.denied(self.gate(grants()), {"purpose": object()}, "check_failed")

    def test_retry_cannot_expand_scope(self) -> None:
        gate = self.gate(grants())
        first = {"observation": {"screen_id": "a"}}
        gate.authorize(SITE, REMOTE, first, "r1")
        with self.assertRaises(RemoteTransmissionDenied) as caught:
            gate.authorize(
                SITE, REMOTE, {**first, "previous": {"ocr_text": ["b"]}}, "r1"
            )
        self.assertEqual("scope_expanded", caught.exception.reason)
        gate.authorize(SITE, REMOTE, first, "r1")

    def test_auto_requires_judge_and_stays_within_config(self) -> None:
        payload = {"observation": {"screen_id": "a"}}
        auto = grants(("ui_metadata",), mode="auto")
        self.denied(self.gate(auto), payload, "consent_missing")
        self.denied(self.gate(auto, lambda *_: "yes"), payload, "consent_missing")
        self.denied(self.gate({}, lambda *_: True), payload, "consent_missing")
        self.gate(auto, lambda *_: True).authorize(SITE, REMOTE, payload)

    def test_invalid_mode_disables_all_grants(self) -> None:
        store = ConsentStore(lambda: grants(mode="always"))
        self.assertFalse(store.is_granted("ui_metadata", HOST))

    def test_consent_tool_writes_what_the_gate_reads(self) -> None:
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            path = Path(directory) / "remote_consent.json"
            self.assertEqual(0, main(["allow", HOST, "ui_metadata"], path))
            store = ConsentStore.from_file(path)
            self.assertTrue(store.is_granted("ui_metadata", HOST))
            self.assertEqual(0, main(["auto", HOST, "ui_metadata"], path))
            self.assertFalse(store.is_granted("ui_metadata", HOST))
            self.assertEqual(0, main(["revoke", HOST], path))
            self.assertEqual({"grants": []}, json.loads(path.read_text("utf-8")))


if __name__ == "__main__":
    unittest.main()
