import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_game_player.observation_service import LiveObservationService
from ai_game_player.runtime.contracts import RuntimeCapability
from ai_game_player.runtime.frame_preprocess_selection import (
    BACKEND_NATIVE_FAST_CV,
    BACKEND_PYTHON,
    FRAME_PREPROCESS_BACKEND_ENV,
    FramePreprocessPolicy,
    FramePreprocessReason,
    resolve_frame_preprocess_policy,
    select_frame_preprocessor,
)
from ai_game_player.runtime.native import NativeLoadResult, NativeLoadStatus
from ai_game_player.frame_preprocessor import PythonFramePreprocessor


# {
#   "責務": {
#     "fake_runtime": "実DLLなしでNative runtimeの必要な面（descriptor・preprocess・close）を模す"
#   },
#   "処理": [
#     "capabilitiesを作り、descriptor・preprocess・closeを持つSimpleNamespaceを返す"
#   ],
#   "引数": {
#     "fast_cv": "FAST_CVを持つかどうか"
#   },
#   "戻り値": {
#     "SimpleNamespace": "偽runtime"
#   }
# }
def fake_runtime(fast_cv: bool = True) -> SimpleNamespace:
    capabilities = frozenset({RuntimeCapability.FAST_CV}) if fast_cv else frozenset()
    return SimpleNamespace(
        descriptor=SimpleNamespace(capabilities=capabilities),
        preprocess=Mock(name="preprocess"),
        close=Mock(name="close"),
    )


# {
#   "責務": {
#     "available_probe": "AVAILABLEの読込結果を返す偽のdiscoverを作る"
#   },
#   "処理": [
#     "NativeLoadResultをAVAILABLEで包み、呼出し回数を数えられるMockに入れる"
#   ],
#   "引数": {
#     "runtime": "返すruntime"
#   },
#   "戻り値": {
#     "Mock": "呼出し回数を数えられる読込関数"
#   }
# }
def available_probe(runtime: SimpleNamespace) -> Mock:
    return Mock(
        return_value=NativeLoadResult(
            NativeLoadStatus.AVAILABLE, runtime, Path("kadoka_native_runtime.dll")
        )
    )


# {
#   "責務": {
#     "FramePreprocessSelectionTests": "select_frame_preprocessorとpolicy解決の単体試験を集める"
#   },
#   "フィールド": {}
# }
# {
#   "責務": {
#     "without_backend_env": "既定policyの試験で環境変数KADOKA_FRAME_PREPROCESS_BACKENDを除去し、終了時に元へ戻す"
#   },
#   "処理": [
#     "patch.dictで環境変数の辞書を複製する",
#     "複製から対象の環境変数を除去する",
#     "呼出し側がpatcher.stop()を呼ぶと元の環境を復元する"
#   ],
#   "引数": {},
#   "戻り値": {
#     "_patch.dict": "開始済みのpatcher。stop()で環境を戻す"
#   }
# }
def without_backend_env():
    patcher = patch.dict(os.environ)
    patcher.start()
    os.environ.pop(FRAME_PREPROCESS_BACKEND_ENV, None)
    return patcher


class FramePreprocessSelectionTests(unittest.TestCase):
    def test_python_policy_never_probes_native(self):
        probe = Mock()
        selection = select_frame_preprocessor(
            FramePreprocessPolicy.PYTHON, discover=probe
        )
        probe.assert_not_called()
        self.assertEqual(selection.backend, BACKEND_PYTHON)
        self.assertEqual(selection.reason, FramePreprocessReason.POLICY_PYTHON)
        self.assertIsInstance(selection.preprocessor, PythonFramePreprocessor)

    def test_default_policy_without_environment_is_python(self):
        probe = Mock()
        patcher = without_backend_env()
        try:
            selection = select_frame_preprocessor(discover=probe)
        finally:
            patcher.stop()
        probe.assert_not_called()
        self.assertEqual(selection.backend, BACKEND_PYTHON)

    def test_unknown_environment_value_falls_back_to_python(self):
        self.assertIs(
            resolve_frame_preprocess_policy("bogus"), FramePreprocessPolicy.PYTHON
        )
        self.assertIs(
            resolve_frame_preprocess_policy(" NATIVE "),
            FramePreprocessPolicy.PREFER_NATIVE,
        )
        self.assertIs(
            resolve_frame_preprocess_policy(None), FramePreprocessPolicy.PYTHON
        )

    def test_prefer_native_selects_native_when_fast_cv_is_available(self):
        runtime = fake_runtime()
        probe = available_probe(runtime)
        selection = select_frame_preprocessor(
            FramePreprocessPolicy.PREFER_NATIVE, discover=probe
        )
        probe.assert_called_once_with()
        self.assertEqual(selection.backend, BACKEND_NATIVE_FAST_CV)
        self.assertEqual(selection.reason, FramePreprocessReason.SELECTED)
        self.assertIs(selection.preprocessor, runtime)
        self.assertEqual(
            selection.diagnostics()["library_path"],
            str(Path("kadoka_native_runtime.dll")),
        )
        runtime.close.assert_not_called()
        selection.close()
        runtime.close.assert_called_once_with()

    def test_close_is_idempotent_and_keeps_reference_when_close_fails(self):
        runtime = fake_runtime()
        runtime.close.side_effect = [RuntimeError("shutdown failed"), None]
        selection = select_frame_preprocessor(
            FramePreprocessPolicy.PREFER_NATIVE, discover=available_probe(runtime)
        )
        with self.assertRaises(RuntimeError):
            selection.close()
        selection.close()
        selection.close()
        self.assertEqual(runtime.close.call_count, 2)

    def test_missing_fast_cv_capability_closes_runtime_and_uses_python(self):
        runtime = fake_runtime(fast_cv=False)
        selection = select_frame_preprocessor(
            FramePreprocessPolicy.PREFER_NATIVE, discover=available_probe(runtime)
        )
        self.assertEqual(selection.backend, BACKEND_PYTHON)
        self.assertEqual(selection.reason, FramePreprocessReason.CAPABILITY_MISSING)
        runtime.close.assert_called_once_with()
        selection.close()
        runtime.close.assert_called_once_with()

    def test_unusable_load_results_fall_back_with_their_reason(self):
        cases = {
            NativeLoadStatus.UNAVAILABLE: FramePreprocessReason.UNAVAILABLE,
            NativeLoadStatus.INCOMPATIBLE: FramePreprocessReason.INCOMPATIBLE,
            NativeLoadStatus.LOAD_FAILED: FramePreprocessReason.LOAD_FAILED,
        }
        for status, reason in cases.items():
            with self.subTest(status=status):
                probe = Mock(return_value=NativeLoadResult(status, None, None, "why"))
                selection = select_frame_preprocessor(
                    FramePreprocessPolicy.PREFER_NATIVE, discover=probe
                )
                self.assertEqual(selection.backend, BACKEND_PYTHON)
                self.assertEqual(selection.reason, reason)
                self.assertEqual(selection.detail, "why")

    def test_probe_exception_falls_back_to_python(self):
        probe = Mock(side_effect=OSError("dll探索で失敗"))
        selection = select_frame_preprocessor(
            FramePreprocessPolicy.PREFER_NATIVE, discover=probe
        )
        self.assertEqual(selection.backend, BACKEND_PYTHON)
        self.assertEqual(selection.reason, FramePreprocessReason.PROBE_ERROR)
        self.assertIn("OSError", selection.detail)

    def test_fallback_close_failure_keeps_runtime_for_retry(self):
        for case in ("capability_missing", "descriptor_error"):
            with self.subTest(case=case):
                runtime = fake_runtime(fast_cv=False)
                if case == "descriptor_error":
                    del runtime.descriptor
                runtime.close.side_effect = [RuntimeError("shutdown failed"), None]
                selection = select_frame_preprocessor(
                    FramePreprocessPolicy.PREFER_NATIVE,
                    discover=available_probe(runtime),
                )
                self.assertEqual(selection.backend, BACKEND_PYTHON)
                self.assertIn("kept for retry", selection.detail)
                runtime.close.assert_called_once_with()
                selection.close()
                self.assertEqual(runtime.close.call_count, 2)
                selection.close()
                self.assertEqual(runtime.close.call_count, 2)

    def test_descriptor_failure_closes_runtime_and_uses_python(self):
        runtime = fake_runtime()
        del runtime.descriptor
        selection = select_frame_preprocessor(
            FramePreprocessPolicy.PREFER_NATIVE, discover=available_probe(runtime)
        )
        self.assertEqual(selection.backend, BACKEND_PYTHON)
        self.assertEqual(selection.reason, FramePreprocessReason.PROBE_ERROR)
        runtime.close.assert_called_once_with()

    def test_gated_policy_requires_a_passed_parity_gate(self):
        for gate in (None, False):
            with self.subTest(gate=gate):
                probe = Mock()
                selection = select_frame_preprocessor(
                    FramePreprocessPolicy.GATED, parity_gate_passed=gate, discover=probe
                )
                probe.assert_not_called()
                self.assertEqual(
                    selection.reason, FramePreprocessReason.GATE_NOT_PASSED
                )
        runtime = fake_runtime()
        selection = select_frame_preprocessor(
            FramePreprocessPolicy.GATED,
            parity_gate_passed=True,
            discover=available_probe(runtime),
        )
        self.assertEqual(selection.backend, BACKEND_NATIVE_FAST_CV)


# {
#   "責務": {
#     "LiveObservationServiceFramePreprocessTests": "LiveObservationServiceのframe前処理選択と解放の試験を集める"
#   },
#   "フィールド": {}
# }
class LiveObservationServiceFramePreprocessTests(unittest.TestCase):
    # {
    #   "責務": {
    #     "service": "実capture無しのLiveObservationServiceを、指定のdiscoverとpolicyで作る"
    #   },
    #   "処理": [
    #     "capture_frameにMockを渡し、frame前処理の引数だけを設定する"
    #   ],
    #   "引数": {
    #     "probe": "読込関数",
    #     "policy": "選択方針"
    #   },
    #   "戻り値": {
    #     "LiveObservationService": "試験用のservice"
    #   }
    # }
    def service(self, probe, policy=FramePreprocessPolicy.PREFER_NATIVE):
        return LiveObservationService(
            capture_frame=Mock(),
            frame_preprocess_policy=policy,
            frame_preprocess_discover=probe,
        )

    def test_native_selection_is_made_once_and_reused_by_every_analyzer(self):
        runtime = fake_runtime()
        probe = available_probe(runtime)
        service = self.service(probe)
        first = service._create_frame_analyzer(None)
        second = service._create_frame_analyzer(None)
        probe.assert_called_once_with()
        self.assertIs(first.frame_preprocessor, runtime)
        self.assertIs(second.frame_preprocessor, runtime)
        self.assertEqual(
            service.frame_preprocess_diagnostics()["backend"], BACKEND_NATIVE_FAST_CV
        )

    def test_default_service_does_not_probe_native_before_first_analysis(self):
        probe = Mock()
        patcher = without_backend_env()
        try:
            service = self.service(probe, policy=None)
            self.assertIsNone(service.frame_preprocess_diagnostics())
            service._create_frame_analyzer(None)
        finally:
            patcher.stop()
        probe.assert_not_called()
        self.assertEqual(
            service.frame_preprocess_diagnostics()["backend"], BACKEND_PYTHON
        )

    def test_close_releases_native_runtime_once(self):
        runtime = fake_runtime()
        service = self.service(available_probe(runtime))
        service._create_frame_analyzer(None)
        self.assertTrue(service.close())
        self.assertTrue(service.close())
        runtime.close.assert_called_once_with()
        self.assertIsNone(service.frame_preprocess_diagnostics())

    def test_analyzer_creation_after_close_does_not_reload_native(self):
        probe = Mock()
        service = self.service(probe)
        service.close()
        with self.assertRaises(RuntimeError):
            service._create_frame_analyzer(None)
        probe.assert_not_called()

    def test_custom_analyzer_factory_skips_frame_preprocess_selection(self):
        probe = Mock()
        factory = Mock(return_value=SimpleNamespace(analyze=Mock()))
        service = LiveObservationService(
            capture_frame=Mock(),
            analyzer_factory=factory,
            frame_preprocess_policy=FramePreprocessPolicy.PREFER_NATIVE,
            frame_preprocess_discover=probe,
        )
        service.analyzer_factory(None)
        probe.assert_not_called()
        self.assertIsNone(service.frame_preprocess_diagnostics())


if __name__ == "__main__":
    unittest.main()
