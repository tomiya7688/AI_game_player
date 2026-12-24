"""Frame Preprocess backendを1か所で選び、Native不可時はPythonへ安全に戻す。

Issue #380: 通常のObservation生成経路からFAST_CV前処理を選べるようにする。
既定はPythonで、Nativeは明示的なpolicy（環境変数）でのみ選ぶ。#264のParity/Performance
Gateが合格するまで既定をNativeへ変えない（設計: doc/design/issue-380-native-preprocess.md）。
"""

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from ai_game_player.bright_region_detector import BrightRegionDetector
from ai_game_player.frame_preprocessor import FramePreprocessor, PythonFramePreprocessor
from ai_game_player.perceptual_hasher import PerceptualHasher
from ai_game_player.runtime.contracts import RuntimeCapability
from ai_game_player.runtime.native import (
    NativeLoadResult,
    NativeLoadStatus,
    discover_native_runtime,
)

logger = logging.getLogger(__name__)

# {
#   責務: [FRAME_PREPROCESS_BACKEND_ENV: 利用者がpolicyを明示する環境変数名を保持する]
# }
FRAME_PREPROCESS_BACKEND_ENV = "KADOKA_FRAME_PREPROCESS_BACKEND"

# 補足: #264のGateが未合格のため、既定はPython（Issue #380の「Net Benefit未確認の構成では無条件既定化しない」）。
BACKEND_PYTHON = "python"
BACKEND_NATIVE_FAST_CV = "native_fast_cv"


# {
#   "責務": {
#     "FramePreprocessPolicy": "選択方針を3値で表し、環境変数の値と対応付ける"
#   },
#   "フィールド": {
#     "PYTHON": "常にPython前処理を使う",
#     "PREFER_NATIVE": "FAST_CVが利用可能ならNative前処理を使う",
#     "GATED": "#264のgate合格かつFAST_CV利用可能な時だけNative前処理を使う"
#   }
# }
class FramePreprocessPolicy(str, Enum):
    """Backend選択の方針。

    # {
    #   責務: [選択方針を3値で表し、環境変数の値と対応付ける]
    #   値: [PYTHON: 常にPython, PREFER_NATIVE: FAST_CV利用可能ならNative, GATED: #264 gate合格かつFAST_CV利用可能な時だけNative]
    # }
    """

    PYTHON = "python"
    PREFER_NATIVE = "native"
    GATED = "gated"


# {
#   "責務": {
#     "FramePreprocessReason": "backend選択の理由コードを列挙し、診断とlogで同じ語彙を使う"
#   },
#   "フィールド": {
#     "POLICY_PYTHON": "policyがPythonを指定した",
#     "GATE_NOT_PASSED": "GATEDでparity gateが未合格だった",
#     "SELECTED": "Native FAST_CVを選んだ",
#     "UNAVAILABLE": "Native libraryが見つからなかった",
#     "INCOMPATIBLE": "ABIが一致しなかった",
#     "LOAD_FAILED": "libraryの読込または初期化に失敗した",
#     "CAPABILITY_MISSING": "読込んだruntimeにFAST_CVがなかった",
#     "PROBE_ERROR": "読込確認中に例外が起きた"
#   }
# }
class FramePreprocessReason(str, Enum):
    """選択結果の理由。Python選択時はfallback理由を示す。

    # {
    #   責務: [backend選択の理由コードを列挙し、診断とlogで同じ語彙を使う]
    # }
    """

    POLICY_PYTHON = "policy_python"
    GATE_NOT_PASSED = "gate_not_passed"
    SELECTED = "selected"
    UNAVAILABLE = "unavailable"
    INCOMPATIBLE = "incompatible"
    LOAD_FAILED = "load_failed"
    CAPABILITY_MISSING = "capability_missing"
    PROBE_ERROR = "probe_error"


# {
#   "責務": {
#     "resolve_frame_preprocess_policy": "環境変数の値を選択方針へ変換する"
#   },
#   "処理": [
#     "未設定または空ならPYTHONを返す",
#     "既知の値なら対応するpolicyを返す",
#     "未知の値はwarningを出してPYTHONを返す"
#   ],
#   "引数": {
#     "value": "環境変数の文字列、またはNone"
#   },
#   "戻り値": {
#     "FramePreprocessPolicy": "適用するbackend選択方針"
#   }
# }
def resolve_frame_preprocess_policy(value: str | None) -> FramePreprocessPolicy:
    if value is None or not value.strip():
        return FramePreprocessPolicy.PYTHON
    normalized = value.strip().lower()
    for policy in FramePreprocessPolicy:
        if policy.value == normalized:
            return policy
    logger.warning(
        "unknown %s=%r; using python backend", FRAME_PREPROCESS_BACKEND_ENV, value
    )
    return FramePreprocessPolicy.PYTHON


# {
#   "責務": {
#     "FramePreprocessorSelection": "選ばれたpreprocessorと診断、Native runtimeの所有を1つにまとめる"
#   },
#   "フィールド": {
#     "preprocessor": "FrameAnalyzerへ注入する前処理器（Pythonまたはruntime）",
#     "backend": "python または native_fast_cv",
#     "reason": "選択理由（FramePreprocessReason）",
#     "library_path": "読込を試みたlibrary。未読込ならNone",
#     "detail": "理由の補足文",
#     "_owned_runtime": "この選択が所有するNative runtime。Pythonならnone"
#   }
# }
@dataclass
class FramePreprocessorSelection:
    preprocessor: FramePreprocessor
    backend: str
    reason: FramePreprocessReason
    library_path: Path | None = None
    detail: str = ""
    _owned_runtime: Any | None = field(default=None, repr=False)

    # {
    #   "責務": {
    #     "diagnostics": "backend選択の結果を診断用の値として返す"
    #   },
    #   "処理": [
    #     "backend・reason・library_path・detailを文字列へ変換した辞書を作る"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "dict": "診断用の値（Observation featuresには入れない）"
    #   }
    # }
    def diagnostics(self) -> dict[str, str | None]:
        return {
            "backend": self.backend,
            "reason": self.reason.value,
            "library_path": str(self.library_path)
            if self.library_path is not None
            else None,
            "detail": self.detail,
        }

    # {
    #   "責務": {
    #     "close": "この選択が所有するNative runtimeを解放する"
    #   },
    #   "処理": [
    #     "所有runtimeがあればclose()を呼ぶ",
    #     "成功後に参照を外す",
    #     "失敗時は参照を残し、次回closeで再試行できるようにする"
    #   ],
    #   "引数": {},
    #   "戻り値": [],
    #   "エラー": {
    #     "runtime.close()の失敗": "参照を残したまま送出する"
    #   },
    #   "補足": [
    #     "Pythonの選択では何もしない"
    #   ]
    # }
    def close(self) -> None:
        if self._owned_runtime is None:
            return
        self._owned_runtime.close()
        self._owned_runtime = None


# {
#   "責務": {
#     "_python_selection": "Python前処理の選択結果を作る"
#   },
#   "処理": [
#     "PythonFramePreprocessorを作る",
#     "runtimeを所有しない選択結果を返す"
#   ],
#   "引数": {
#     "reason": "Pythonを選んだ理由",
#     "perceptual_hasher": "Python前処理へ渡すhasher",
#     "bright_region_detector": "Python前処理へ渡す検出器",
#     "library_path": "読込を試みたpath",
#     "detail": "補足文",
#     "owned_runtime": "閉じられなかった時だけ保持するNative runtime。通常はNone"
#   },
#   "戻り値": {
#     "FramePreprocessorSelection": "backend=pythonの選択結果"
#   }
# }
def _python_selection(
    reason: FramePreprocessReason,
    perceptual_hasher: PerceptualHasher | None,
    bright_region_detector: BrightRegionDetector | None,
    library_path: Path | None = None,
    detail: str = "",
    owned_runtime: Any | None = None,
) -> FramePreprocessorSelection:
    preprocessor = PythonFramePreprocessor(perceptual_hasher, bright_region_detector)
    return FramePreprocessorSelection(
        preprocessor=preprocessor,
        backend=BACKEND_PYTHON,
        reason=reason,
        library_path=library_path,
        detail=detail,
        _owned_runtime=owned_runtime,
    )


# {
#   "責務": {
#     "_fallback_to_python_closing_runtime": "Python fallbackを返す前に確保済みNative runtimeを閉じ、閉じられない時は所有を残す"
#   },
#   "処理": [
#     "runtime.close()を試す",
#     "成功したらruntimeを所有せずPython選択を返す",
#     "失敗したらruntimeを選択結果に残し、後のclose()で再試行できるようにしてPython選択を返す"
#   ],
#   "引数": {
#     "reason": "Pythonを選んだ理由",
#     "perceptual_hasher": "Python前処理用hasher",
#     "bright_region_detector": "Python前処理用検出器",
#     "runtime": "fallbackで閉じるNative runtime",
#     "library_path": "読込を試みたpath",
#     "detail": "補足文"
#   },
#   "戻り値": {
#     "FramePreprocessorSelection": "backend=pythonの選択結果。閉じられなかったruntimeを所有する"
#   },
#   "エラー": {
#     "runtime.close()の失敗": "例外は送出せず、診断detailに残して所有を保持する"
#   },
#   "補足": [
#     "Python fallbackの結果は変えない。解放だけを後で再試行できるようにする"
#   ]
# }
def _fallback_to_python_closing_runtime(
    reason: FramePreprocessReason,
    perceptual_hasher: PerceptualHasher | None,
    bright_region_detector: BrightRegionDetector | None,
    runtime: Any,
    library_path: Path | None,
    detail: str,
) -> FramePreprocessorSelection:
    try:
        runtime.close()
    except (
        Exception
    ) as exc:  # 安全側: fallbackは保ち、解放失敗はruntimeの所有として残す
        logger.warning(
            "native runtime close failed during fallback; will retry on close: %s", exc
        )
        close_note = (
            f"runtime close failed (kept for retry): {type(exc).__name__}: {exc}"
        )
        return _python_selection(
            reason,
            perceptual_hasher,
            bright_region_detector,
            library_path,
            "; ".join(part for part in (detail, close_note) if part),
            owned_runtime=runtime,
        )
    return _python_selection(
        reason, perceptual_hasher, bright_region_detector, library_path, detail
    )


# {
#   "責務": {
#     "select_frame_preprocessor": "policy・gate結果・Native読込結果からFrame前処理backendを1回選ぶ"
#   },
#   "処理": [
#     "PYTHONは即Pythonを返す",
#     "GATEDでgate未合格ならPythonを返す",
#     "discoverを呼び、例外・利用不可・非互換・読込失敗はPythonへfallbackする",
#     "FAST_CVがなければ読込んだruntimeを閉じてPythonへ戻す",
#     "全て成功した時だけNative runtimeを所有して返す"
#   ],
#   "引数": {
#     "policy": "選択方針。Noneなら環境変数を読む",
#     "parity_gate_passed": "#264のgate結果。未確認はNone",
#     "perceptual_hasher": "Python前処理用hasher",
#     "bright_region_detector": "Python前処理用検出器",
#     "discover": "Native読込関数。Noneなら呼び出し時にdiscover_native_runtimeを参照する"
#   },
#   "戻り値": {
#     "FramePreprocessorSelection": "選ばれたpreprocessorと理由"
#   },
#   "エラー": {
#     "なし": "読込・確認の失敗はすべてPython選択として表す"
#   }
# }
def select_frame_preprocessor(
    policy: FramePreprocessPolicy | str | None = None,
    *,
    parity_gate_passed: bool | None = None,
    perceptual_hasher: PerceptualHasher | None = None,
    bright_region_detector: BrightRegionDetector | None = None,
    discover: Callable[[], NativeLoadResult] | None = None,
) -> FramePreprocessorSelection:
    if policy is None:
        resolved = resolve_frame_preprocess_policy(
            os.environ.get(FRAME_PREPROCESS_BACKEND_ENV)
        )
    elif isinstance(policy, FramePreprocessPolicy):
        resolved = policy
    else:
        resolved = resolve_frame_preprocess_policy(str(policy))
    if resolved is FramePreprocessPolicy.PYTHON:
        return _python_selection(
            FramePreprocessReason.POLICY_PYTHON,
            perceptual_hasher,
            bright_region_detector,
        )
    if resolved is FramePreprocessPolicy.GATED and parity_gate_passed is not True:
        return _python_selection(
            FramePreprocessReason.GATE_NOT_PASSED,
            perceptual_hasher,
            bright_region_detector,
        )

    probe = discover if discover is not None else discover_native_runtime
    try:
        load: NativeLoadResult = probe()
    except (
        Exception
    ) as exc:  # 安全側: 読込関数の想定外の例外でも起動を失敗させずPythonへ戻す
        logger.warning("native frame preprocess probe failed; using python: %s", exc)
        return _python_selection(
            FramePreprocessReason.PROBE_ERROR,
            perceptual_hasher,
            bright_region_detector,
            detail=f"{type(exc).__name__}: {exc}",
        )

    if load.status is not NativeLoadStatus.AVAILABLE or load.runtime is None:
        reason = {
            NativeLoadStatus.INCOMPATIBLE: FramePreprocessReason.INCOMPATIBLE,
            NativeLoadStatus.LOAD_FAILED: FramePreprocessReason.LOAD_FAILED,
        }.get(load.status, FramePreprocessReason.UNAVAILABLE)
        logger.warning(
            "native frame preprocess unavailable (%s); using python: %s",
            reason.value,
            load.reason,
        )
        return _python_selection(
            reason,
            perceptual_hasher,
            bright_region_detector,
            load.library_path,
            load.reason,
        )

    runtime = load.runtime
    try:
        has_fast_cv = RuntimeCapability.FAST_CV in runtime.descriptor.capabilities
    except Exception as exc:  # 安全側: descriptorが読めないruntimeは使わない
        logger.warning("native runtime descriptor check failed; using python: %s", exc)
        return _fallback_to_python_closing_runtime(
            FramePreprocessReason.PROBE_ERROR,
            perceptual_hasher,
            bright_region_detector,
            runtime,
            load.library_path,
            f"{type(exc).__name__}: {exc}",
        )
    if not has_fast_cv:
        logger.warning("native runtime has no FAST_CV capability; using python")
        return _fallback_to_python_closing_runtime(
            FramePreprocessReason.CAPABILITY_MISSING,
            perceptual_hasher,
            bright_region_detector,
            runtime,
            load.library_path,
            "",
        )

    return FramePreprocessorSelection(
        preprocessor=runtime,
        backend=BACKEND_NATIVE_FAST_CV,
        reason=FramePreprocessReason.SELECTED,
        library_path=load.library_path,
        detail="",
        _owned_runtime=runtime,
    )


__all__ = [
    "BACKEND_NATIVE_FAST_CV",
    "BACKEND_PYTHON",
    "FRAME_PREPROCESS_BACKEND_ENV",
    "FramePreprocessPolicy",
    "FramePreprocessReason",
    "FramePreprocessorSelection",
    "resolve_frame_preprocess_policy",
    "select_frame_preprocessor",
]
