"""実装Packetの状態・依存・必要欄を、ネットワークを使わずに検証します。

設計: doc/design/issue-681-packet-parser.md
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# {"責務":{"MAX_BYTES":"Packet本文のUTF-8バイト長の上限"}}
MAX_BYTES = 65536

# {"責務":{"STATES":"Spec-Statusとして許可する状態の集合"}}
STATES = frozenset({"READY", "BLOCKED", "DESIGN_NEEDED", "RESEARCH"})

# {"責務":{"REQUIRED_KEYS":"metadataで必須となるキーの順序"}}
REQUIRED_KEYS = (
    "Spec-Status",
    "Recommended-Agent",
    "Reasoning-Effort",
    "Depends-On",
    "Decision-Gaps",
)

# {"責務":{"REQUIRED_SECTIONS":"READY本文で必須となる見出し名を、この順で並べたもの"}}
REQUIRED_SECTIONS = ("成果物", "入出力", "手順", "テスト", "完了条件")

# {"責務":{"AGENT":"許可するRecommended-Agentの値（ユーザー指定の表記）","EFFORT":"許可するReasoning-Effortの値"}}
AGENT = "Luna"
EFFORT = "high"

# 見出し名の直後に続けてよい補足の区切り文字（例: "成果物（補足）"）
SUFFIX_SEPARATORS = " 　（(:：-–—/"

# {"責務":{"KEY_LINE":"metadata行（任意で先頭に '- ' を付ける Key: value 形式）を捉える"}}
KEY_LINE = re.compile(r"^(?:-\s+)?([A-Za-z][A-Za-z-]*):\s*(.*?)\s*$")

# {"責務":{"DEPENDENCY":"正の10進数の Issue 番号（先頭0なし）を捉える"}}
DEPENDENCY = re.compile(r"#([1-9][0-9]*)")

# {"責務":{"FENCE":"コードフェンスの開始・終了行を捉える"}}
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")

# {"責務":{"SECTION":"トップレベル見出し（## で始まり ### は含まない）を捉える"}}
SECTION = re.compile(r"^## (.+?)\s*$")


# {"責務":"検証結果1件を不変の値として保持する",
#  "フィールド":{"status":"判定された状態1つ","executable":"実行してよいかどうか","dependencies":"依存Issue番号（出現順）","reasons":"検出した理由（固定順）"}}
@dataclass(frozen=True)
class ReadinessReport:
    status: str
    executable: bool
    dependencies: tuple[int, ...]
    reasons: tuple[str, ...]


# {"責務":"Packet本文を行に分け、コードフェンスの内側かどうかを付けて返す",
#  "処理":["開始フェンスの文字と長さを覚える","同じ文字で開始の長さ以上の行だけを終了として扱う","フェンス内の行にはtrueを付ける"],
#  "引数":{"lines":"本文を改行で分けた行の列"},
#  "戻り値":{"marked":"(行, フェンス内かどうか) の列"}}
def _mark_fences(lines):
    marked = []
    # 開始フェンスの (文字, 長さ)。None のときはフェンスの外
    fence = None
    for line in lines:
        match = FENCE.match(line)
        if fence is None and match:
            fence = (match.group(1)[0], len(match.group(1)))
            marked.append((line, True))
            continue
        if fence is not None:
            if (
                match
                and match.group(1)[0] == fence[0]
                and len(match.group(1)) >= fence[1]
            ):
                fence = None
            marked.append((line, True))
            continue
        marked.append((line, False))
    return marked


# {"責務":"見出し名が必要な節の名前と一致するかを、補足の接尾辞を許して判定する",
#  "処理":["完全一致なら真","名前の直後が区切り文字なら真"],
#  "引数":{"heading":"見出し名（## の後ろ）","name":"必要な節の名前"},
#  "戻り値":{"matched":"一致するかどうか"}}
def _heading_matches(heading, name):
    if heading == name:
        return True
    return heading.startswith(name) and heading[len(name)] in SUFFIX_SEPARATORS


# {"責務":"metadata行から必須キーの値を読み、重複・未知の状態などを記録する",
#  "処理":["先頭から最初の見出しより前だけを対象にする","引用行とフェンス内は無視する","必須キーの値と重複を集める"],
#  "引数":{"marked":"_mark_fencesの結果"},
#  "戻り値":{"values":"キーから値への辞書","duplicates":"重複したキーの一覧"}}
def _read_metadata(marked):
    values = {}
    duplicates = []
    for line, in_fence in marked:
        if in_fence:
            continue
        if line.startswith("## "):
            break
        stripped = line.strip()
        if not stripped or stripped.startswith(">"):
            continue
        match = KEY_LINE.match(stripped)
        if not match or match.group(1) not in REQUIRED_KEYS:
            continue
        key, value = match.group(1), match.group(2)
        if key in values:
            duplicates.append(key)
        else:
            values[key] = value
    return values, duplicates


# {"責務":"Depends-Onの値を厳密に読み、依存Issue番号を返す",
#  "処理":["noneなら空を返す","カンマで分けて各要素が正の番号であることを確かめる","重複を拒否する"],
#  "引数":{"value":"Depends-Onの値"},
#  "戻り値":{"numbers":"依存番号のタプル。不正な場合はNone"}}
def _parse_dependencies(value):
    if value == "none":
        return ()
    numbers = []
    for token in value.split(","):
        token = token.strip()
        if not DEPENDENCY.fullmatch(token):
            return None
        number = int(token[1:])
        if number in numbers:
            return None
        numbers.append(number)
    return tuple(numbers)


# {"責務":"本文の見出しを、コードフェンス外で順に集め、各見出しの本文の空・非空を付ける",
#  "処理":["フェンス外の ## 見出しを出現順に集める","次の見出しまでの本文が空白だけかを判定する"],
#  "引数":{"marked":"_mark_fencesの結果"},
#  "戻り値":{"sections":"(見出し名, 本文が非空かどうか) の列"}}
def _collect_sections(marked):
    headings = []
    for index, (line, in_fence) in enumerate(marked):
        if in_fence:
            continue
        match = SECTION.match(line)
        if match:
            headings.append((index, match.group(1)))
    sections = []
    for position, (index, name) in enumerate(headings):
        end = headings[position + 1][0] if position + 1 < len(headings) else len(marked)
        body = [text for text, _ in marked[index + 1 : end] if text.strip()]
        sections.append((name, bool(body)))
    return sections


# {"責務":"READY本文に必要な5見出しがこの順で存在し、非空かを確かめる",
#  "処理":["必要な見出しを順に探す","見つからない、または本文が空の見出しを理由にする"],
#  "引数":{"sections":"_collect_sectionsの結果"},
#  "戻り値":{"missing":"不足または空の見出し名の一覧"}}
def _missing_sections(sections):
    missing = []
    start = 0
    for required in REQUIRED_SECTIONS:
        found = None
        for position in range(start, len(sections)):
            name, non_empty = sections[position]
            if _heading_matches(name, required):
                found = position
                if not non_empty:
                    missing.append(required)
                break
        if found is None:
            missing.append(required)
        else:
            start = found + 1
    return missing


# {"責務":"Packet本文を検証し、状態・依存・不足欄を1つの結果にまとめる",
#  "処理":["UTF-8で65536バイトを超えたらOVERSIZEで返す","metadataを読み、重複・未知値・必須欠落を理由にする","依存番号を厳密に読む","READYなら必要欄を確かめる","Decision-Gapsを確かめる","判定順で状態を決め、理由を固定順に並べる"],
#  "引数":{"body":"Issue本文の全文"},
#  "戻り値":{"report":"ReadinessReport（不変）"}}
def parse_packet(body: str) -> ReadinessReport:
    if len(body.encode("utf-8")) > MAX_BYTES:
        return ReadinessReport("OVERSIZE", False, (), ("OVERSIZE",))

    marked = _mark_fences(body.split("\n"))
    values, duplicates = _read_metadata(marked)

    reasons = []
    invalid = False
    if "Spec-Status" not in values:
        reasons.append("UNREVIEWED:Spec-Status")
    for key in duplicates:
        reasons.append(f"INVALID:duplicate:{key}")
        invalid = True
    for key in REQUIRED_KEYS:
        if key in values or key in ("Spec-Status", "Decision-Gaps"):
            continue
        reasons.append(f"INVALID:missing:{key}")
        invalid = True
    if "Recommended-Agent" in values and values["Recommended-Agent"] != AGENT:
        reasons.append("INVALID:Recommended-Agent")
        invalid = True
    if "Reasoning-Effort" in values and values["Reasoning-Effort"] != EFFORT:
        reasons.append("INVALID:Reasoning-Effort")
        invalid = True
    declared = values.get("Spec-Status")
    if declared is not None and declared not in STATES:
        reasons.append("INVALID:Spec-Status")
        invalid = True

    dependencies = ()
    dependency_invalid = False
    if "Depends-On" in values:
        parsed = _parse_dependencies(values["Depends-On"])
        if parsed is None:
            dependency_invalid = True
            reasons.append("INVALID_DEPENDENCY:Depends-On")
        else:
            dependencies = parsed

    missing_sections = []
    if declared == "READY":
        missing_sections = _missing_sections(_collect_sections(marked))
        for name in missing_sections:
            reasons.append(f"MISSING_SECTION:{name}")

    gaps = values.get("Decision-Gaps")
    gaps_open = False
    if gaps is None:
        reasons.append("DECISION_GAPS_MISSING")
        gaps_open = True
    elif gaps != "none":
        reasons.append("DECISION_GAPS_OPEN")
        gaps_open = True

    if invalid:
        status = "INVALID"
    elif dependency_invalid:
        status = "INVALID_DEPENDENCY"
    elif declared is None:
        status = "UNREVIEWED"
    elif gaps_open:
        status = "NEEDS_REVIEW"
    elif missing_sections:
        status = "MISSING_SECTION"
    else:
        status = declared

    executable = status == "READY" and not reasons
    return ReadinessReport(status, executable, dependencies, tuple(reasons))
