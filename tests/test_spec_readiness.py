"""実装Packetの状態・依存・必要欄を検証するpure parserの試験です。"""

import time
import tracemalloc
import unittest

from tools import spec_readiness as sr


# {"責務":"受入条件を満たす実装Packet本文を組み立てる",
#  "処理":["metadataを並べる","必要な5見出しと非空の本文を続ける"],
#  "引数":{"state":"Spec-Statusの値","gaps":"Decision-Gapsの値","depends":"Depends-Onの値"},
#  "戻り値":{"body":"Packet本文"}}
def packet(state="READY", gaps="none", depends="none", sections=None):
    lines = [
        f"Spec-Status: {state}",
        "Recommended-Agent: Luna",
        "Reasoning-Effort: high",
        f"Depends-On: {depends}",
        f"Decision-Gaps: {gaps}",
        "",
    ]
    names = ["成果物", "入出力", "手順", "テスト", "完了条件"]
    for name in names:
        if sections is not None and name in sections and sections[name] is None:
            continue
        text = (
            "本文です。" if sections is None or name not in sections else sections[name]
        )
        lines += [f"## {name}", text, ""]
    return "\n".join(lines)


class TestParsePacket(unittest.TestCase):
    def test_ready_packet_is_executable(self):
        report = sr.parse_packet(packet())
        self.assertEqual(report.status, "READY")
        self.assertTrue(report.executable)
        self.assertEqual(report.dependencies, ())
        self.assertEqual(report.reasons, ())

    def test_blocked_packet_is_not_executable(self):
        report = sr.parse_packet(packet(state="BLOCKED"))
        self.assertEqual(report.status, "BLOCKED")
        self.assertFalse(report.executable)

    def test_quoted_ready_is_not_adopted(self):
        body = "> Spec-Status: READY\n" + packet().split("\n", 1)[1]
        report = sr.parse_packet(body)
        self.assertEqual(report.status, "UNREVIEWED")
        self.assertFalse(report.executable)

    def test_duplicate_state_is_invalid(self):
        body = "Spec-Status: READY\n" + packet()
        report = sr.parse_packet(body)
        self.assertEqual(report.status, "INVALID")
        self.assertFalse(report.executable)

    def test_unknown_state_is_invalid(self):
        report = sr.parse_packet(packet(state="DONE"))
        self.assertEqual(report.status, "INVALID")

    def test_dependencies_are_parsed_in_order(self):
        report = sr.parse_packet(packet(depends="#2, #3"))
        self.assertEqual(report.dependencies, (2, 3))
        self.assertTrue(report.executable)

    def test_bad_dependencies_are_rejected(self):
        for value in ("#2,#2", "#0", "-1", "true", "https://example.com/1", "#01"):
            with self.subTest(value=value):
                report = sr.parse_packet(packet(depends=value))
                self.assertEqual(report.status, "INVALID_DEPENDENCY")
                self.assertEqual(report.dependencies, ())
                self.assertFalse(report.executable)

    def test_size_boundary(self):
        base = packet()
        pad = 65536 - len(base.encode("utf-8"))
        at_limit = base + "a" * pad
        self.assertEqual(len(at_limit.encode("utf-8")), 65536)
        self.assertEqual(sr.parse_packet(at_limit).status, "READY")
        over = at_limit + "a"
        report = sr.parse_packet(over)
        self.assertEqual(report.status, "OVERSIZE")
        self.assertFalse(report.executable)

    def test_empty_required_section_is_missing(self):
        report = sr.parse_packet(packet(sections={"テスト": "   "}))
        self.assertEqual(report.status, "MISSING_SECTION")
        self.assertIn("MISSING_SECTION:テスト", report.reasons)
        self.assertFalse(report.executable)

    def test_section_suffix_is_allowed(self):
        body = packet().replace("## 手順", "## 手順（補足あり）")
        self.assertTrue(sr.parse_packet(body).executable)

    def test_open_decision_gap_needs_review(self):
        report = sr.parse_packet(packet(gaps="保存先が未定"))
        self.assertEqual(report.status, "NEEDS_REVIEW")
        self.assertFalse(report.executable)

    def test_missing_decision_gaps_needs_review(self):
        body = "\n".join(
            line
            for line in packet().split("\n")
            if not line.startswith("Decision-Gaps")
        )
        report = sr.parse_packet(body)
        self.assertEqual(report.status, "NEEDS_REVIEW")
        self.assertIn("DECISION_GAPS_MISSING", report.reasons)

    def test_japanese_negation_is_not_rejected_by_grep(self):
        body = packet(sections={"手順": "この案は未定ではない。手順は次の通り。"})
        self.assertTrue(sr.parse_packet(body).executable)

    def test_reasons_follow_fixed_order(self):
        body = packet(depends="#0", gaps="未定", sections={"成果物": "  "})
        report = sr.parse_packet(body)
        order = [
            "INVALID_DEPENDENCY",
            "MISSING_SECTION",
            "DECISION_GAPS_OPEN",
        ]
        positions = [
            next(
                i for i, reason in enumerate(report.reasons) if reason.startswith(name)
            )
            for name in order
        ]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(report.status, "INVALID_DEPENDENCY")

    def test_agent_and_effort_must_match(self):
        body = packet().replace("Recommended-Agent: Luna", "Recommended-Agent: Other")
        self.assertEqual(sr.parse_packet(body).status, "INVALID")

    def test_fenced_heading_is_not_a_section(self):
        head = packet(sections={"成果物": "本文"}).split("## 入出力")[0]
        body = (
            head + "## 成果物\n```\n## 入出力\n## 手順\n## テスト\n## 完了条件\n```\n"
        )
        report = sr.parse_packet(body)
        self.assertEqual(report.status, "MISSING_SECTION")
        for name in ("入出力", "手順", "テスト", "完了条件"):
            self.assertIn(f"MISSING_SECTION:{name}", report.reasons)

    def test_shorter_fence_inside_longer_fence_does_not_close_it(self):
        # 開始が4個のバッククォートなので、中の3個の行では閉じず、後ろの見出しは節として数えない
        body = packet(
            sections={"成果物": "````\n```\n## 入出力\n## 手順\n## テスト\n## 完了条件"}
        )
        report = sr.parse_packet(body)
        self.assertEqual(report.status, "MISSING_SECTION")
        for name in ("入出力", "手順", "テスト", "完了条件"):
            self.assertIn(f"MISSING_SECTION:{name}", report.reasons)

    def test_same_char_fence_of_opening_length_closes_it(self):
        # 同じ文字で開始の長さ（4個）と同じ行で閉じ、後ろの見出しは節として数える
        body = packet(sections={"成果物": "````\n```\n## 入出力\n````\n本文です。"})
        report = sr.parse_packet(body)
        self.assertNotIn("MISSING_SECTION:入出力", report.reasons)

    def test_report_is_frozen(self):
        report = sr.parse_packet(packet())
        with self.assertRaises(AttributeError):
            report.status = "BLOCKED"

    def test_hundred_inputs_time_and_peak_memory(self):
        bodies = [packet(depends="#2, #3") for _ in range(100)]
        tracemalloc.start()
        started = time.perf_counter()
        for body in bodies:
            sr.parse_packet(body)
        elapsed = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(f"\n100件: {elapsed:.4f}秒, ピーク {peak} バイト")
        self.assertLess(elapsed, 5.0)


if __name__ == "__main__":
    unittest.main()
