"""送信同意の最小実装（#226 の最小部分）。区分 x 宛先 の組ごとに同意を持つ。

設計書: doc/design/issue-1027-bazaarlink-judge-integration.md
未設定・読込失敗・形式不正はすべて「同意なし」です。書込口は持ちません（利用者がファイルを直接編集します）。
撤回は、設定ファイルを次に読んだ時（次の問合せ）から効きます。期限はありません。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re

# 同意ファイルの最大バイト数
MAX_CONSENT_BYTES = 65_536
# 同意の組の最大件数
MAX_GRANTS = 256
# 区分IDと宛先の形（宛先は小文字のホスト名または登録の識別子）
CLASS_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
DESTINATION_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")


# {
#   "責務": "データ区分と宛先の組ごとの同意を返す。既定は未同意。失敗はすべて未同意",
#   "フィールド": {"_load": "同意の辞書（またはファイルの中身）を返す関数。問合せごとに呼ぶ（撤回が次の問合せから効く）"}
# }
@dataclass(frozen=True)
class ConsentStore:
    _load: Callable[[], object]

    # {
    #   "責務": "利用者の同意ファイルから読む同意の入口を作る",
    #   "処理": ["問合せのたびにファイルを読む関数を持つ"],
    #   "引数": {"path": "同意ファイル（{\"grants\": [{\"data_class\": ..., \"destination\": ...}]}）"},
    #   "戻り値": {"store": "ConsentStore"}
    # }
    @classmethod
    def from_file(cls, path: Path) -> ConsentStore:
        # {
        #   "責務": "同意ファイルのJSONを読む。大きすぎる・読めないファイルは例外にする（呼出し側がfail-closedへ直す）",
        #   "処理": ["サイズを調べて読む", "JSONを解析する"],
        #   "引数": [],
        #   "戻り値": {"data": "解析した値"}
        # }
        def load() -> object:
            if path.stat().st_size > MAX_CONSENT_BYTES:
                raise ValueError("同意ファイルが大きすぎます")
            return json.loads(path.read_text(encoding="utf-8"))

        return cls(load)

    # {
    #   "責務": "同意の組の集合を取り出す。形式不正は空集合（全て未同意）にする",
    #   "処理": ["読込と解析の失敗を空に倒す", "grantsの各要素の形を検査する（1件でも不正なら全体を無効にする）", "件数の上限を調べる"],
    #   "引数": [],
    #   "戻り値": {"grants": "(区分ID, 宛先)の集合"}
    # }
    def _grants(self) -> frozenset[tuple[str, str]]:
        try:
            data = self._load()
            if not isinstance(data, dict) or set(data) - {"grants"}:
                return frozenset()
            grants = data.get("grants", [])
            if not isinstance(grants, list) or len(grants) > MAX_GRANTS:
                return frozenset()
            result: set[tuple[str, str]] = set()
            for item in grants:
                if not isinstance(item, dict) or set(item) != {
                    "data_class",
                    "destination",
                }:
                    return frozenset()
                data_class = item["data_class"]
                destination = item["destination"]
                if (
                    not isinstance(data_class, str)
                    or not isinstance(destination, str)
                    or CLASS_ID_PATTERN.fullmatch(data_class) is None
                    or DESTINATION_PATTERN.fullmatch(destination) is None
                ):
                    return frozenset()
                result.add((data_class, destination))
            return frozenset(result)
        except Exception:
            # 読めない・壊れている同意は「同意なし」（例外は呼出し元へ出さない）
            return frozenset()

    # {
    #   "責務": "区分と宛先の組に同意があるか返す（未設定・失敗はFalse）",
    #   "処理": ["問合せごとに同意を読み直し、組が含まれるか調べる"],
    #   "引数": {"data_class": "データ区分ID", "destination": "宛先（小文字のホスト名または識別子）"},
    #   "戻り値": {"granted": "同意があればTrue"}
    # }
    def is_granted(self, data_class: str, destination: str) -> bool:
        if not isinstance(data_class, str) or not isinstance(destination, str):
            return False
        return (data_class, destination.lower()) in self._grants()

    # {
    #   "責務": "いずれかの宛先に同意がある区分かを返す。登録検問（admit）の区分単位の同意に使う第一層",
    #   "処理": ["同意の組の区分IDに含まれるか調べる"],
    #   "引数": {"data_class": "データ区分ID"},
    #   "戻り値": {"granted": "どれかの宛先に同意があればTrue"}
    # }
    def is_granted_for_any_destination(self, data_class: str) -> bool:
        if not isinstance(data_class, str):
            return False
        return any(item[0] == data_class for item in self._grants())
