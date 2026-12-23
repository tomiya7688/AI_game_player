"""有効な StrategicPrior を最大1件だけ持ち、Knowledge投影の入力として渡す保持器。

設計書: doc/design/issue-882-prior-adapter.md
ここには LLM・ネットワーク・ファイルを使いません。prior の作成と記録は別の部品の担当です。
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from ai_game_player.strategic_prior import (
    EphemeralEvidence,
    MacroBinding,
    StrategicPrior,
    active_evidence,
)


# {
#   "責務": "prior の期限と比べる単調時計を、ミリ秒の整数で返す。",
#   "処理": ["monotonic_ns をミリ秒へ切り捨てる"],
#   "引数": [],
#   "戻り値": {"int": "単調時計のミリ秒"}
# }
def monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


# {
#   "責務": {"PriorHolder": "有効な prior を最大1件だけ保持し、現在の結び付けに有効な一時 evidence を返す。"},
#   "フィールド": {
#     "_clock_ms": "prior の提出時と同じ基準の単調時計（ミリ秒）", "_prior": "保持中の prior。無ければ None",
#     "_submitted": "一度でも prior を受け取ったか", "_terminal": "観測が終了状態か",
#     "_last_miss": "直近の呼出しで渡せなかった理由と prior_id", "_lock": "提出と参照の排他"
#   }
# }
class PriorHolder:
    # {
    #   "責務": "prior を持たない保持器を作る。",
    #   "処理": ["時計を固定し、状態を初期化する"],
    #   "引数": {"clock_ms": "単調時計（ミリ秒）。prior の期限と同じ基準。省略時は monotonic_ms"},
    #   "戻り値": []
    # }
    def __init__(self, clock_ms: Callable[[], int] | None = None) -> None:
        self._clock_ms = clock_ms or monotonic_ms
        self._prior: StrategicPrior | None = None
        self._submitted = False
        self._terminal = False
        self._last_miss: tuple[str, str | None] | None = None
        self._lock = threading.Lock()

    # {
    #   "責務": "新しい prior を保持し、古い prior を置き換える。",
    #   "処理": ["型を検査する", "排他の中で置き換える"],
    #   "引数": {"prior": "PriorCompiler が作った StrategicPrior"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "StrategicPrior でない"}
    # }
    def submit(self, prior: StrategicPrior) -> None:
        if not isinstance(prior, StrategicPrior):
            raise ValueError("prior holder requires a StrategicPrior")
        with self._lock:
            self._prior = prior
            self._submitted = True

    # {
    #   "責務": "セッションが判定した終局状態を受け取る。",
    #   "処理": ["以降の呼出しで使う終局状態を置き換える"],
    #   "引数": {"terminal": "現在の観測が終局か"},
    #   "戻り値": []
    # }
    def notify_terminal(self, terminal: bool) -> None:
        with self._lock:
            self._terminal = bool(terminal)

    # {
    #   "責務": "保持中の prior を破棄する。",
    #   "処理": ["prior_id の指定があれば一致する場合だけ破棄する"],
    #   "引数": {"prior_id": "破棄する対象。省略時は保持中のもの"},
    #   "戻り値": []
    # }
    def discard(self, prior_id: str | None = None) -> None:
        with self._lock:
            if self._prior is not None and prior_id in (None, self._prior.prior_id):
                self._prior = None

    # {
    #   "責務": "直近の呼出しが evidence を返さなかった理由を公開する。",
    #   "処理": ["保存した理由を返す"],
    #   "引数": [],
    #   "戻り値": {"tuple|None": "(理由コード, prior_id または None)。prior を一度も受け取っていなければ None"}
    # }
    @property
    def last_miss(self) -> tuple[str, str | None] | None:
        return self._last_miss

    # {
    #   "責務": "現在の結び付けに有効な一時 evidence を返し、使えなくなった prior を破棄する。",
    #   "処理": ["期限切れと結び付けの不一致は破棄する", "場面が未確定（None）の時は破棄せず state_unconfirmed にする", "終局状態では破棄せず terminal にする", "それ以外は active_evidence を返す"],
    #   "引数": {"current": "現在の MacroBinding。場面が未確定なら None"},
    #   "戻り値": {"EphemeralEvidence|None": "反映できる一時 evidence"}
    # }
    def __call__(self, current: MacroBinding | None) -> EphemeralEvidence | None:
        with self._lock:
            self._last_miss = None
            prior = self._prior
            if prior is None:
                if self._submitted:
                    self._last_miss = ("missing", None)
                return None
            now_ms = self._clock_ms()
            if now_ms >= prior.expires_at_ms:
                self._prior = None
                self._last_miss = ("expired", prior.prior_id)
                return None
            if current is None:
                self._last_miss = ("state_unconfirmed", prior.prior_id)
                return None
            if prior.binding != current:
                self._prior = None
                self._last_miss = ("binding_mismatch", prior.prior_id)
                return None
            evidence = active_evidence(prior, current, now_ms, self._terminal)
            # 期限と結び付けは上で確認済みのため、ここで渡せないのは終局だけ
            if evidence is None:
                self._last_miss = ("terminal", prior.prior_id)
            return evidence
