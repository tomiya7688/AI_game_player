"""送信同意の最小実装（#226 の最小部分）。区分 x 宛先 の組ごとに同意を持つ。

設計書: doc/design/issue-1027-bazaarlink-judge-integration.md、doc/design/issue-226-remote-consent.md
各組は mode を持てます。allow（省略時）は常に送ってよく、auto は判断側（賢者ミスク等）がその都度可とした時だけ送れます。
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
# 同意の方式（省略時はallow）
CONSENT_MODES = ("allow", "auto")
# 利用者の同意ファイルの既定の置き場所（Gitへ入れないローカル設定。無ければ全て未同意）
DEFAULT_CONSENT_PATH = (
    Path(__file__).resolve().parents[2] / "config" / "remote_consent.json"
)


# {
#   "責務": "データ区分と宛先の組ごとの同意を返す。既定は未同意。失敗はすべて未同意",
#   "フィールド": {
#     "_load": "同意の辞書（またはファイルの中身）を返す関数。問合せごとに呼ぶ（撤回が次の問合せから効く）",
#     "_auto_judge": "mode=autoの組を今回送ってよいか判断する関数（区分ID, 宛先）。未設定ならautoは未同意"
#   }
# }
@dataclass(frozen=True)
class ConsentStore:
    _load: Callable[[], object]
    _auto_judge: Callable[[str, str], bool] | None = None

    # {
    #   "責務": "利用者の同意ファイルから読む同意の入口を作る",
    #   "処理": ["問合せのたびにファイルを読む関数を持つ"],
    #   "引数": {"path": "同意ファイル（{\"grants\": [{\"data_class\": ..., \"destination\": ..., \"mode\": \"allow|auto\"}]}）", "auto_judge": "autoの組の判断関数。省略でautoは未同意"},
    #   "戻り値": {"store": "ConsentStore"}
    # }
    @classmethod
    def from_file(
        cls, path: Path, auto_judge: Callable[[str, str], bool] | None = None
    ) -> ConsentStore:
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

        return cls(load, auto_judge)

    # {
    #   "責務": "同意の組とmodeを取り出す。形式不正は空（全て未同意）にする",
    #   "処理": ["読込と解析の失敗を空に倒す", "grantsの各要素の形を検査する（1件でも不正なら全体を無効にする）", "件数の上限を調べる"],
    #   "引数": [],
    #   "戻り値": {"grants": "(区分ID, 宛先)→mode。同じ組が重複してmodeが違えば、厳しいautoを採る"}
    # }
    def _grants(self) -> dict[tuple[str, str], str]:
        try:
            data = self._load()
            if not isinstance(data, dict) or set(data) - {"grants"}:
                return {}
            grants = data.get("grants", [])
            if not isinstance(grants, list) or len(grants) > MAX_GRANTS:
                return {}
            result: dict[tuple[str, str], str] = {}
            for item in grants:
                if not isinstance(item, dict) or set(item) - {"mode"} != {
                    "data_class",
                    "destination",
                }:
                    return {}
                data_class = item["data_class"]
                destination = item["destination"]
                mode = item.get("mode", "allow")
                if (
                    not isinstance(data_class, str)
                    or not isinstance(destination, str)
                    or CLASS_ID_PATTERN.fullmatch(data_class) is None
                    or DESTINATION_PATTERN.fullmatch(destination) is None
                    or mode not in CONSENT_MODES
                ):
                    return {}
                if result.get((data_class, destination)) != "auto":
                    result[(data_class, destination)] = mode
            return result
        except Exception:
            # 読めない・壊れている同意は「同意なし」（例外は呼出し元へ出さない）
            return {}

    # {
    #   "責務": "1組がmodeに従って今回送ってよいか判定する",
    #   "処理": ["allowは可", "autoは判断関数がTrueを返した時だけ可（未設定・例外・True以外は不可）", "それ以外は不可"],
    #   "引数": {"mode": "組のmode。設定に無ければNone", "data_class": "区分ID", "destination": "宛先"},
    #   "戻り値": {"permitted": "送ってよければTrue"}
    # }
    def _permits(self, mode: str | None, data_class: str, destination: str) -> bool:
        if mode == "allow":
            return True
        if mode != "auto" or self._auto_judge is None:
            return False
        try:
            return self._auto_judge(data_class, destination) is True
        except Exception:
            return False

    # {
    #   "責務": "区分と宛先の組に同意があるか返す（未設定・失敗はFalse）",
    #   "処理": ["問合せごとに同意を読み直し、組のmodeで判定する。設定に無い組は判断関数へ聞かない"],
    #   "引数": {"data_class": "データ区分ID", "destination": "宛先（小文字のホスト名または識別子）"},
    #   "戻り値": {"granted": "同意があればTrue"}
    # }
    def is_granted(self, data_class: str, destination: str) -> bool:
        if not isinstance(data_class, str) or not isinstance(destination, str):
            return False
        host = destination.lower()
        return self._permits(self._grants().get((data_class, host)), data_class, host)

    # {
    #   "責務": "いずれかの宛先に同意がある区分かを返す。登録検問（admit）の区分単位の同意に使う第一層",
    #   "処理": ["同意の組のうち区分IDが一致するものをmodeで判定する"],
    #   "引数": {"data_class": "データ区分ID"},
    #   "戻り値": {"granted": "どれかの宛先に同意があればTrue"}
    # }
    def is_granted_for_any_destination(self, data_class: str) -> bool:
        if not isinstance(data_class, str):
            return False
        return any(
            self._permits(mode, data_class, destination)
            for (class_id, destination), mode in self._grants().items()
            if class_id == data_class
        )
