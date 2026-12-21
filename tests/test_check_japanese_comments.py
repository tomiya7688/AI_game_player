"""tools/ci/check_japanese_comments.py の単体テスト。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "ci"))

import check_japanese_comments as cjc  # noqa: E402

GOOD = """# {
#   "責務": {"f": "足す"},
#   "処理": ["足す"],
#   "引数": {"a": "値"},
#   "戻り値": {"r": "和"}
# }
def f(a):
    # 値を返す
    return a
"""


# {
#   "責務": {"_all": "ソース全行を追加行として扱う集合を作る"},
#   "処理": ["行数を数える", "1から行数までの集合を返す"],
#   "引数": {"src": "ソース文字列"},
#   "戻り値": {"lines": "行番号の集合"}
# }
def _all(src):
    return set(range(1, src.count("\n") + 2))


def test_diff_parse():
    diff = "+++ b/x.py\n@@ -1,0 +2,2 @@\n+a\n+b\n@@ -5 +9 @@\n+c\n"
    assert cjc.parse_added_lines(diff) == {"x.py": {2, 3, 9}}


def test_good_passes():
    assert cjc.check_source("a.py", GOOD, _all(GOOD)) == []


def test_missing_comment():
    src = "def f(a):\n    return a\n"
    assert len(cjc.check_source("a.py", src, _all(src))) == 1


def test_english_comment_and_missing_key():
    src = '# {"責務": {"f": "x"}, "処理": [], "引数": {}}\ndef f():\n    pass\n'
    assert "戻り値" in str(cjc.check_source("a.py", src, _all(src))[0])
    src2 = '# {"責務": {"f": "adds"}, "処理": [], "引数": {}, "戻り値": []}\ndef f():\n    pass\n'
    assert any("日本語" in v.reason for v in cjc.check_source("a.py", src2, _all(src2)))


def test_invalid_json():
    src = "# not json\ndef f():\n    pass\n"
    assert "JSON" in cjc.check_source("a.py", src, _all(src))[0].reason


def test_class_needs_fields():
    src = '# {"責務": {"C": "入れ物"}}\nclass C:\n    pass\n'
    assert "フィールド" in cjc.check_source("a.py", src, _all(src))[0].reason


def test_exclusions():
    src = "class C:\n    def __init__(self):\n        pass\n"
    src = '# {"責務": {"C": "入れ物"}, "フィールド": {}}\n' + src
    assert cjc.check_source("a.py", src, _all(src)) == []
    t = "def test_x():\n    pass\n"
    assert cjc.check_source("tests/test_a.py", t, _all(t)) == []
    p = "class C:\n    @property\n    def v(self):\n        return 1\n"
    p = '# {"責務": {"C": "入れ物"}, "フィールド": {}}\n' + p
    assert cjc.check_source("a.py", p, _all(p)) == []


def test_unchanged_declaration_ignored():
    src = "def f(a):\n    return a\n"
    assert cjc.check_source("a.py", src, set()) == []


def test_plain_comment_must_be_japanese():
    src = GOOD.replace("# 値を返す", "# return value")
    assert "通常コメント" in cjc.check_source("a.py", src, _all(src))[0].reason
    ok = GOOD.replace("# 値を返す", "# noqa: E501")
    assert cjc.check_source("a.py", ok, _all(ok)) == []
