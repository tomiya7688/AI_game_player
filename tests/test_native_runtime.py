import ctypes
import os
import random
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_game_player.bright_region_detector import (
    BGRA_BYTES_PER_PIXEL,
    BrightRegionDetector,
)
from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.runtime import native as abi
from ai_game_player.runtime import RuntimeCapability, RuntimeRegistry
from ai_game_player.screen_capture import ScreenFrame


class FakeFunction:
    def __init__(self, callback):
        self.callback = callback
        self.calls = 0
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        self.calls += 1
        return self.callback(*args)


class FakeLibrary:
    def __init__(self):
        self.version = 1
        self.query_status = 0
        self.info_abi = 1
        self.info_size = ctypes.sizeof(abi._Info)
        self.capabilities = 4
        self.init_status = 0
        self.null_handle = False
        self.shutdown_status = 0
        self.release_handle = True
        self.batch_status = 0
        self.corrupt_result = {}
        self.requests = []
        self.frame_regions = []
        self.frame_mean = (0, 0, 0, 0)
        self.frame_hash = 0
        self.frame_capacities = []
        self.frame_input_copy_count = 0
        self.frame_input_copy_bytes = 0
        self.frame_corrupt_result = {}
        self.wgc_supported = 1
        self.wgc_open_status = 0
        self.wgc_next_status = 0
        self.wgc_info_status = 0
        self.wgc_copy_status = 0
        self.wgc_release_status = 0
        self.wgc_close_status = 0
        self.wgc_frame_info = {
            "struct_size": ctypes.sizeof(abi._WgcFrameInfo),
            "abi_version": 1,
            "width": 2,
            "height": 2,
            "stride_bytes": 8,
            "reserved": 0,
            "frame_id": 7,
            "timestamp_ns": 123_456_789_000,
            "native_surface_handle": 0x99,
        }
        self.wgc_pixels = b"\x01\x02\x03\xff" * 4
        self.wgc_released_frames = 0
        self.wgc_closed_sessions = 0
        self.kadoka_runtime_abi_version = FakeFunction(lambda: self.version)
        self.kadoka_runtime_query = FakeFunction(self.query)
        self.kadoka_runtime_init = FakeFunction(self.init)
        self.kadoka_runtime_shutdown = FakeFunction(self.shutdown)
        self.kadoka_runtime_process_batch = FakeFunction(self.batch)
        self.kadoka_runtime_preprocess_frame = FakeFunction(self.preprocess_frame)
        self.kadoka_wgc_is_supported = FakeFunction(self.wgc_is_supported)
        self.kadoka_wgc_open_window = FakeFunction(self.wgc_open_window)
        self.kadoka_wgc_next_frame = FakeFunction(self.wgc_next_frame)
        self.kadoka_wgc_frame_get_info = FakeFunction(self.wgc_get_info)
        self.kadoka_wgc_frame_copy_bgra = FakeFunction(self.wgc_copy_bgra)
        self.kadoka_wgc_frame_release = FakeFunction(self.wgc_release_frame)
        self.kadoka_wgc_close = FakeFunction(self.wgc_close)

    def wgc_is_supported(self, output_pointer):
        ctypes.cast(output_pointer, ctypes.POINTER(ctypes.c_uint32))[0] = (
            self.wgc_supported
        )
        return 0

    def wgc_open_window(self, runtime_handle, window_handle, output_pointer):
        assert runtime_handle.value == 0x12345678
        assert window_handle > 0
        if self.wgc_open_status == 0:
            ctypes.cast(output_pointer, ctypes.POINTER(ctypes.c_void_p))[0] = 0x87654321
        return self.wgc_open_status

    def wgc_next_frame(self, session_handle, timeout_ms, output_pointer):
        assert session_handle.value == 0x87654321
        assert timeout_ms >= 0
        if self.wgc_next_status == 0:
            ctypes.cast(output_pointer, ctypes.POINTER(ctypes.c_void_p))[0] = 0x1234
        return self.wgc_next_status

    def wgc_get_info(self, frame_handle, info_pointer):
        assert frame_handle.value == 0x1234
        info = ctypes.cast(info_pointer, ctypes.POINTER(abi._WgcFrameInfo)).contents
        for field, value in self.wgc_frame_info.items():
            setattr(info, field, value)
        return self.wgc_info_status

    def wgc_copy_bgra(self, frame_handle, output_pointer, output_capacity):
        assert frame_handle.value == 0x1234
        if self.wgc_copy_status == 0:
            assert output_capacity == len(self.wgc_pixels)
            ctypes.memmove(output_pointer, self.wgc_pixels, len(self.wgc_pixels))
        return self.wgc_copy_status

    def wgc_release_frame(self, frame_pointer):
        frame_handle = ctypes.cast(frame_pointer, ctypes.POINTER(ctypes.c_void_p))
        assert frame_handle[0] == 0x1234
        self.wgc_released_frames += 1
        if self.wgc_release_status == 0:
            frame_handle[0] = None
        return self.wgc_release_status

    def wgc_close(self, session_pointer):
        session_handle = ctypes.cast(session_pointer, ctypes.POINTER(ctypes.c_void_p))
        assert session_handle[0] == 0x87654321
        self.wgc_closed_sessions += 1
        if self.wgc_close_status == 0:
            session_handle[0] = None
        return self.wgc_close_status

    def query(self, pointer):
        info = ctypes.cast(pointer, ctypes.POINTER(abi._Info)).contents
        assert info.struct_size == ctypes.sizeof(abi._Info)
        if self.query_status == 0:
            info.struct_size = self.info_size
            info.abi_version = self.info_abi
            info.capabilities = self.capabilities
        return self.query_status

    def init(self, options_pointer, handle_pointer):
        options = ctypes.cast(options_pointer, ctypes.POINTER(abi._Options)).contents
        handle = ctypes.cast(handle_pointer, ctypes.POINTER(ctypes.c_void_p))
        assert options.struct_size == ctypes.sizeof(abi._Options)
        assert options.requested_abi_version == 1
        assert handle[0] is None
        if self.init_status == 0 and not self.null_handle:
            handle[0] = 0x12345678
        return self.init_status

    def shutdown(self, handle_pointer):
        handle = ctypes.cast(handle_pointer, ctypes.POINTER(ctypes.c_void_p))
        assert handle[0] == 0x12345678
        if self.shutdown_status == 0 and self.release_handle:
            handle[0] = None
        return self.shutdown_status

    def batch(self, handle, request_pointer, result_pointer):
        assert handle.value == 0x12345678
        request = ctypes.cast(
            request_pointer, ctypes.POINTER(abi._BatchRequest)
        ).contents
        result = ctypes.cast(result_pointer, ctypes.POINTER(abi._BatchResult)).contents
        assert request.struct_size == ctypes.sizeof(abi._BatchRequest)
        assert request.abi_version == 1
        assert request.reserved == 0
        assert result.struct_size == ctypes.sizeof(abi._BatchResult)
        self.requests.append((request.kind, request.batch_id))
        if self.batch_status in (0, -4):
            result.abi_version = 1
            result.batch_id = request.batch_id
            result.status = self.batch_status
            for field, value in self.corrupt_result.items():
                setattr(result, field, value)
        return self.batch_status

    def preprocess_frame(self, handle, input_pointer, result_pointer):
        assert handle.value == 0x12345678
        frame_input = ctypes.cast(
            input_pointer, ctypes.POINTER(abi._FrameInput)
        ).contents
        frame_result = ctypes.cast(
            result_pointer, ctypes.POINTER(abi._FrameResult)
        ).contents
        self.frame_capacities.append(frame_result.region_capacity)
        frame_result.abi_version = 1
        (
            frame_result.mean_red,
            frame_result.mean_green,
            frame_result.mean_blue,
            frame_result.mean_brightness,
        ) = self.frame_mean
        frame_result.perceptual_hash = self.frame_hash
        frame_result.region_count = len(self.frame_regions)
        frame_result.input_frame_bytes_processed = (
            frame_input.width * frame_input.height * BGRA_BYTES_PER_PIXEL
        )
        frame_result.output_bytes_written = 0
        frame_result.input_copy_count = self.frame_input_copy_count
        frame_result.input_copy_bytes = self.frame_input_copy_bytes
        frame_result.processing_ns = 123
        if frame_result.region_capacity < len(self.frame_regions):
            for field, value in self.frame_corrupt_result.items():
                setattr(frame_result, field, value)
            return abi.NativeStatus.BUFFER_TOO_SMALL
        for index, region in enumerate(self.frame_regions):
            frame_result.regions[index] = region
        frame_result.output_bytes_written = len(self.frame_regions) * ctypes.sizeof(
            abi._FrameRegion
        )
        for field, value in self.frame_corrupt_result.items():
            setattr(frame_result, field, value)
        return self.batch_status


# {
#   "責務": {
#     "HookLock": "lock取得の直前に一度だけ処理を割り込ませ、threadの順序を固定する"
#   },
#   "フィールド": [
#     "lock: 本来のlock",
#     "hook: 次の取得前に一度だけ呼ぶ処理"
#   ]
# }
class HookLock:
    # {
    #   "責務": {
    #     "__init__": "本来のlockと割り込み処理を保持する"
    #   },
    #   "処理": "引数を保存する",
    #   "引数": [
    #     "lock: Runtimeのlock",
    #     "hook: 割り込ませる処理"
    #   ],
    #   "戻り値": []
    # }
    def __init__(self, lock, hook):
        self.lock = lock
        self.hook = hook

    # {
    #   "責務": {
    #     "__enter__": "割り込み処理の後でlockを取る"
    #   },
    #   "処理": "hookを外してから呼び、本来のlockを取得する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def __enter__(self):
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()
        self.lock.acquire()

    # {
    #   "責務": {
    #     "__exit__": "lockを解放する"
    #   },
    #   "処理": "本来のlockを解放する",
    #   "引数": [
    #     "exc_info: 例外情報"
    #   ],
    #   "戻り値": []
    # }
    def __exit__(self, *exc_info):
        self.lock.release()


class NativeRuntimeTest(unittest.TestCase):
    def test_version_rejected_before_query_or_init(self):
        library = FakeLibrary()
        library.version = 2
        with self.assertRaises(abi.NativeABIError):
            abi.NativeRuntime(library)
        self.assertEqual(0, library.kadoka_runtime_query.calls)
        self.assertEqual(0, library.kadoka_runtime_init.calls)

    def test_missing_required_symbol_rejected_before_init(self):
        library = FakeLibrary()
        del library.kadoka_runtime_process_batch
        with self.assertRaisesRegex(abi.NativeABIError, "required symbol missing"):
            abi.NativeRuntime(library)
        self.assertEqual(0, library.kadoka_runtime_init.calls)

    def test_query_structure_rejected_before_init(self):
        for field, value in (("info_size", 0), ("info_abi", 2)):
            with self.subTest(field=field):
                library = FakeLibrary()
                setattr(library, field, value)
                with self.assertRaises(abi.NativeContractError):
                    abi.NativeRuntime(library)
                self.assertEqual(0, library.kadoka_runtime_init.calls)

    def test_query_and_init_error_mapping_preserves_unknown_codes(self):
        for operation, status in (("query", -2), ("init", -3), ("init", -987)):
            with self.subTest(operation=operation, status=status):
                library = FakeLibrary()
                setattr(library, operation + "_status", status)
                with self.assertRaises(abi.NativeRuntimeError) as caught:
                    abi.NativeRuntime(library)
                self.assertEqual(operation, caught.exception.operation)
                self.assertEqual(status, caught.exception.status_code)
                self.assertIn(str(status), str(caught.exception))

    def test_successful_init_requires_non_null_handle(self):
        library = FakeLibrary()
        library.null_handle = True
        with self.assertRaises(abi.NativeContractError):
            abi.NativeRuntime(library)

    def test_capability_mapping_preserves_unknown_bits_without_advertising_them(self):
        library = FakeLibrary()
        library.capabilities = 15 | (1 << 63)
        with abi.NativeRuntime(library) as runtime:
            self.assertEqual(library.capabilities, runtime.info.capability_bits)
            self.assertEqual(
                frozenset(RuntimeCapability), runtime.descriptor.capabilities
            )

    def test_wgc_window_capture_copies_frame_and_releases_native_leases(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        capture = runtime.open_wgc_window(0x123)

        frame = capture.capture(timeout_ms=750)
        capture.close()
        runtime.close()

        self.assertEqual((2, 2), (frame.width, frame.height))
        self.assertEqual(library.wgc_pixels, frame.bgra)
        self.assertAlmostEqual(123.456789, frame.captured_at)
        self.assertEqual(7, frame.frame_id)
        self.assertEqual(1, library.wgc_released_frames)
        self.assertEqual(1, library.wgc_closed_sessions)
        self.assertFalse(runtime.is_healthy())

    # {
    #   "責務": {
    #     "test_wgc_concurrent_double_close_releases_session_once": "二重closeが例外なく1回の解放になることを検査する"
    #   },
    #   "処理": "1回目のcloseがlockを待つ間に2回目のcloseを完了させる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_wgc_concurrent_double_close_releases_session_once(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        window = runtime.open_wgc_window(100)
        runtime._lock = HookLock(runtime._lock, window.close)
        window.close()
        self.assertEqual(library.wgc_closed_sessions, 1)

    # {
    #   "責務": {
    #     "test_wgc_capture_after_racing_close_never_reaches_native": "検査後にcloseされたcaptureがnativeを呼ばないことを検査する"
    #   },
    #   "処理": "captureがlockを待つ間にcloseを完了させる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_wgc_capture_after_racing_close_never_reaches_native(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        window = runtime.open_wgc_window(100)
        runtime._lock = HookLock(runtime._lock, window.close)
        with self.assertRaisesRegex(abi.NativeRuntimeError, "closed session"):
            window.capture()
        self.assertEqual(library.kadoka_wgc_next_frame.calls, 0)

    # {
    #   "責務": {
    #     "test_wgc_frame_lease_is_used_while_runtime_lock_is_held": "frameのcopy中に別threadがcloseできないことを検査する"
    #   },
    #   "処理": "copyの途中で別threadからlockの非blocking取得を試みる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_wgc_frame_lease_is_used_while_runtime_lock_is_held(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        window = runtime.open_wgc_window(100)
        acquired = []
        original_copy = library.kadoka_wgc_frame_copy_bgra.callback

        def probe():
            acquired.append(runtime._lock.acquire(blocking=False))
            if acquired[-1]:
                runtime._lock.release()

        def copy_with_probe(*args):
            other = threading.Thread(target=probe)
            other.start()
            other.join()
            return original_copy(*args)

        library.kadoka_wgc_frame_copy_bgra.callback = copy_with_probe
        window.capture()
        self.assertEqual(acquired, [False])

    def test_wgc_capture_rejects_corrupt_frame_metadata_and_releases_lease(self):
        library = FakeLibrary()
        library.wgc_frame_info["stride_bytes"] = 4
        runtime = abi.NativeRuntime(library)
        capture = runtime.open_wgc_window(0x123)

        with self.assertRaises(abi.NativeContractError):
            capture.capture()

        self.assertEqual(1, library.wgc_released_frames)
        capture.close()
        runtime.close()

    def test_wgc_byte_budget_rejects_before_copy_and_releases_lease(self):
        library = FakeLibrary()
        with abi.NativeRuntime(library) as runtime:
            with runtime.open_wgc_window(0x123) as capture:
                with self.assertRaisesRegex(ValueError, "byte budget"):
                    capture.capture(max_frame_bytes=15)
                self.assertEqual(library.kadoka_wgc_frame_copy_bgra.calls, 0)
                self.assertEqual(library.wgc_released_frames, 1)
                self.assertTrue(runtime.is_healthy())

    def test_wgc_capture_reports_unsupported_runtime_without_opening_session(self):
        library = FakeLibrary()
        library.wgc_supported = 0
        runtime = abi.NativeRuntime(library)

        with self.assertRaises(abi.NativeRuntimeError) as caught:
            runtime.open_wgc_window(0x123)

        self.assertEqual(abi.NativeStatus.NOT_IMPLEMENTED, caught.exception.status_code)
        self.assertEqual(0, library.kadoka_wgc_open_window.calls)
        runtime.close()

    def test_fast_cv_capability_requires_and_binds_frame_preprocessing(self):
        library = FakeLibrary()
        library.capabilities = 4 | 8
        with abi.NativeRuntime(library):
            self.assertEqual(
                [
                    ctypes.c_void_p,
                    ctypes.POINTER(abi._FrameInput),
                    ctypes.POINTER(abi._FrameResult),
                ],
                library.kadoka_runtime_preprocess_frame.argtypes,
            )
            self.assertIs(
                ctypes.c_int32, library.kadoka_runtime_preprocess_frame.restype
            )
        del library.kadoka_runtime_preprocess_frame
        with self.assertRaisesRegex(abi.NativeABIError, "preprocess_frame"):
            abi.NativeRuntime(library)

    def test_native_frame_preprocessing_maps_the_batch_and_bright_regions(self):
        library = FakeLibrary()
        library.capabilities = 4 | 8
        library.frame_mean = (76, 76, 76, 76)
        library.frame_hash = 0x1234
        library.frame_regions = [abi._FrameRegion(2, 1, 3, 3, 0, 9)]
        frame = ScreenFrame(6, 5, bytes(6 * 5 * 4))

        with abi.NativeRuntime(library) as runtime:
            result = runtime.preprocess(frame)

        self.assertEqual({"r": 76, "g": 76, "b": 76}, result.mean_rgb)
        self.assertEqual(76, result.mean_brightness)
        self.assertEqual("0000000000001234", result.perceptual_hash)
        self.assertEqual((2, 1, 3, 3), result.detected_elements[0].bbox)
        self.assertEqual(0.0, result.detected_elements[0].confidence)
        self.assertEqual(123, result.processing_ns)
        self.assertEqual(len(frame.bgra), result.input_frame_bytes_processed)
        self.assertEqual(ctypes.sizeof(abi._FrameRegion), result.output_bytes_written)
        self.assertEqual(0, result.input_copy_count)
        self.assertEqual(0, result.input_copy_bytes)
        self.assertEqual([3], library.frame_capacities)

    def test_native_frame_preprocessor_retries_with_exact_region_capacity(self):
        library = FakeLibrary()
        library.capabilities = 4 | 8
        library.frame_regions = [abi._FrameRegion(0, 0, 3, 3, 0, 9) for _ in range(257)]
        frame = ScreenFrame(300, 300, bytes(300 * 300 * 4))
        library.frame_input_copy_count = 2
        library.frame_input_copy_bytes = len(frame.bgra)

        with abi.NativeRuntime(library) as runtime:
            result = runtime.preprocess(frame)

        self.assertEqual(
            [
                abi.INITIAL_REGION_BUFFER_CAPACITY,
                abi.INITIAL_REGION_BUFFER_CAPACITY + 1,
            ],
            library.frame_capacities,
        )
        self.assertEqual(257, len(result.detected_elements))
        self.assertEqual(246, result.processing_ns)
        self.assertEqual(2 * len(frame.bgra), result.input_frame_bytes_processed)
        self.assertEqual(
            257 * ctypes.sizeof(abi._FrameRegion), result.output_bytes_written
        )
        self.assertEqual(4, result.input_copy_count)
        self.assertEqual(2 * len(frame.bgra), result.input_copy_bytes)

    def test_native_frame_preprocessor_rejects_invalid_frame_before_ffi(self):
        library = FakeLibrary()
        library.capabilities = 4 | 8
        with abi.NativeRuntime(library) as runtime:
            for frame in (ScreenFrame(0, 1, b""), ScreenFrame(1, 1, b"x")):
                with self.subTest(frame=frame), self.assertRaises(ValueError):
                    runtime.preprocess(frame)
        self.assertEqual(0, library.kadoka_runtime_preprocess_frame.calls)

    def test_corrupted_native_frame_results_invalidate_runtime(self):
        frame = ScreenFrame(6, 5, bytes(6 * 5 * BGRA_BYTES_PER_PIXEL))
        corruption_cases = (
            ({"abi_version": 2}, []),
            ({"mean_red": 256}, []),
            ({"input_frame_bytes_processed": 1}, []),
            ({"output_bytes_written": 1}, []),
            ({"reserved": 1}, []),
            ({}, [abi._FrameRegion(4, 3, 3, 3, 0, 9)]),
        )

        for corruption, frame_regions in corruption_cases:
            with self.subTest(corruption=corruption, frame_regions=frame_regions):
                library = FakeLibrary()
                library.capabilities = 4 | 8
                library.frame_corrupt_result = corruption
                library.frame_regions = frame_regions
                runtime = abi.NativeRuntime(library)
                self.addCleanup(runtime.close)

                with self.assertRaises(abi.NativeContractError):
                    runtime.preprocess(frame)

                self.assertFalse(runtime.is_healthy())

    def test_corrupted_buffer_too_small_result_invalidates_runtime(self):
        library = FakeLibrary()
        library.capabilities = 4 | 8
        library.frame_regions = [
            abi._FrameRegion(0, 0, 3, 3, 0, 9)
            for _ in range(abi.INITIAL_REGION_BUFFER_CAPACITY + 1)
        ]
        library.frame_corrupt_result = {"input_frame_bytes_processed": 1}
        frame = ScreenFrame(300, 300, bytes(300 * 300 * BGRA_BYTES_PER_PIXEL))

        with abi.NativeRuntime(library) as runtime:
            with self.assertRaises(abi.NativeContractError):
                runtime.preprocess(frame)
            self.assertFalse(runtime.is_healthy())

    def test_prototypes_set_before_calls(self):
        library = FakeLibrary()
        with abi.NativeRuntime(library):
            self.assertEqual([], library.kadoka_runtime_abi_version.argtypes)
            self.assertIs(ctypes.c_uint32, library.kadoka_runtime_abi_version.restype)
            self.assertEqual(
                [ctypes.POINTER(abi._Options), ctypes.POINTER(ctypes.c_void_p)],
                library.kadoka_runtime_init.argtypes,
            )
            self.assertEqual(
                [ctypes.POINTER(ctypes.c_void_p)],
                library.kadoka_runtime_shutdown.argtypes,
            )
            self.assertEqual(
                [
                    ctypes.c_void_p,
                    ctypes.POINTER(abi._BatchRequest),
                    ctypes.POINTER(abi._BatchResult),
                ],
                library.kadoka_runtime_process_batch.argtypes,
            )
            self.assertIs(ctypes.c_int32, library.kadoka_runtime_process_batch.restype)

    def test_context_exception_releases_once_and_propagates(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        with self.assertRaisesRegex(ValueError, "user failure"):
            with runtime:
                raise ValueError("user failure")
        runtime.close()
        self.assertFalse(runtime.is_healthy())
        self.assertEqual(1, library.kadoka_runtime_shutdown.calls)

    def test_closed_backend_is_not_resolved_or_called(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        registry = RuntimeRegistry()
        registry.register(runtime)
        self.assertIs(runtime, registry.resolve({RuntimeCapability.SAFETY}))
        runtime.close()
        with self.assertRaises(LookupError):
            registry.resolve({RuntimeCapability.SAFETY})
        with self.assertRaises(abi.NativeRuntimeError):
            runtime.process_batch(abi.NativeBatchKind.FRAME, 1)
        with self.assertRaises(abi.NativeRuntimeError):
            runtime.__enter__()
        self.assertEqual(0, library.kadoka_runtime_process_batch.calls)

    def test_shutdown_error_retains_handle_for_retry_but_disables_batch(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        library.shutdown_status = -1
        with self.assertRaises(abi.NativeRuntimeError) as caught:
            runtime.close()
        self.assertEqual("shutdown", caught.exception.operation)
        self.assertFalse(runtime.is_healthy())
        with self.assertRaises(abi.NativeRuntimeError):
            runtime.process_batch(abi.NativeBatchKind.INPUT, 0)
        library.shutdown_status = 0
        runtime.close()
        self.assertEqual(2, library.kadoka_runtime_shutdown.calls)

    def test_shutdown_success_without_release_is_contract_failure(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        library.release_handle = False
        with self.assertRaises(abi.NativeContractError):
            runtime.close()
        self.assertFalse(runtime.is_healthy())
        library.release_handle = True
        runtime.close()

    def test_invalid_batch_arguments_never_cross_ffi(self):
        library = FakeLibrary()
        with abi.NativeRuntime(library) as runtime:
            for batch_id in (-1, 1 << 64, True, 0.5, "1"):
                with self.subTest(batch_id=batch_id), self.assertRaises(ValueError):
                    runtime.process_batch(abi.NativeBatchKind.FRAME, batch_id)
            with self.assertRaises(ValueError):
                runtime.process_batch(1, 1)
            self.assertEqual(0, library.kadoka_runtime_process_batch.calls)

    def test_batch_mapping_accepts_full_unsigned_64_bit_range(self):
        library = FakeLibrary()
        with abi.NativeRuntime(library) as runtime:
            for batch_id in (0, 1 << 63, (1 << 64) - 1):
                result = runtime.process_batch(abi.NativeBatchKind.DECISION, batch_id)
                self.assertEqual(
                    abi.NativeBatchResult(batch_id, 1, abi.NativeStatus.OK), result
                )
        self.assertEqual([(4, 0), (4, 1 << 63), (4, (1 << 64) - 1)], library.requests)

    def test_batch_error_mapping_and_placeholder_remain_explicit(self):
        library = FakeLibrary()
        with abi.NativeRuntime(library) as runtime:
            for status in (-1, -2, -3, -4, -999):
                with self.subTest(status=status):
                    library.batch_status = status
                    with self.assertRaises(abi.NativeRuntimeError) as caught:
                        runtime.process_batch(abi.NativeBatchKind.FRAME, 9)
                    self.assertEqual(status, caught.exception.status_code)
            self.assertTrue(runtime.is_healthy())

    def test_corrupted_batch_result_invalidates_backend(self):
        for status in (0, -4):
            for field, value in (
                ("struct_size", 0),
                ("abi_version", 2),
                ("batch_id", 3),
                ("status", -987),
                ("reserved", 1),
            ):
                with self.subTest(status=status, field=field):
                    library = FakeLibrary()
                    library.batch_status = status
                    library.corrupt_result = {field: value}
                    with abi.NativeRuntime(library) as runtime:
                        with self.assertRaises(abi.NativeContractError):
                            runtime.process_batch(abi.NativeBatchKind.FRAME, 9)
                        self.assertFalse(runtime.is_healthy())
                        with self.assertRaises(abi.NativeRuntimeError):
                            runtime.process_batch(abi.NativeBatchKind.FRAME, 10)
                    self.assertEqual(1, library.kadoka_runtime_shutdown.calls)

    def test_shutdown_waits_for_in_flight_batch(self):
        library = FakeLibrary()
        runtime = abi.NativeRuntime(library)
        self.addCleanup(runtime.close)
        entered = threading.Event()
        release = threading.Event()
        closing = threading.Event()
        closed = threading.Event()
        failures = []
        original_batch = library.kadoka_runtime_process_batch.callback

        def blocking_batch(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test batch was not released")
            return original_batch(*args)

        def work():
            try:
                runtime.process_batch(abi.NativeBatchKind.FRAME, 1)
            except Exception as exc:
                failures.append(exc)

        def close():
            closing.set()
            try:
                runtime.close()
            except Exception as exc:
                failures.append(exc)
            finally:
                closed.set()

        library.kadoka_runtime_process_batch.callback = blocking_batch
        worker = threading.Thread(target=work)
        closer = threading.Thread(target=close)
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            closer.start()
            self.assertTrue(closing.wait(5))
            self.assertFalse(closed.wait(0.05))
            self.assertEqual(0, library.kadoka_runtime_shutdown.calls)
        finally:
            release.set()
            worker.join(5)
            if closer.ident is not None:
                closer.join(5)
        self.assertFalse(worker.is_alive())
        self.assertFalse(closer.is_alive())
        self.assertEqual([], failures)
        self.assertEqual(1, library.kadoka_runtime_shutdown.calls)


class NativeDiscoveryTest(unittest.TestCase):
    def test_path_resolution_errors_are_reported(self):
        with patch.object(Path, "resolve", side_effect=OSError("path inaccessible")):
            result = abi.discover_native_runtime("configured-runtime")
        self.assertEqual(abi.NativeLoadStatus.LOAD_FAILED, result.status)
        self.assertIn("path inaccessible", result.reason)
        self.assertEqual(
            abi.NativeLoadStatus.LOAD_FAILED, abi.discover_native_runtime("").status
        )

    def test_missing_explicit_library_does_not_fall_back(self):
        with patch.object(
            abi.NativeRuntime, "load", side_effect=FileNotFoundError
        ) as loader:
            result = abi.discover_native_runtime("missing-runtime")
        self.assertEqual(abi.NativeLoadStatus.UNAVAILABLE, result.status)
        self.assertIsNone(result.runtime)
        self.assertEqual(1, loader.call_count)

    def test_configured_environment_path_and_explicit_override(self):
        with patch.dict(os.environ, {"KADOKA_NATIVE_RUNTIME": "configured-runtime"}):
            with patch.object(
                abi.NativeRuntime, "load", side_effect=FileNotFoundError
            ) as loader:
                abi.discover_native_runtime()
                abi.discover_native_runtime("explicit-runtime")
        self.assertEqual(
            [Path("configured-runtime").resolve(), Path("explicit-runtime").resolve()],
            [call.args[0] for call in loader.call_args_list],
        )

    def test_bundle_discovery_never_searches_working_directory_or_path(self):
        runtime = abi.NativeRuntime(FakeLibrary())
        self.addCleanup(runtime.close)
        with (
            patch.dict(os.environ, {"KADOKA_NATIVE_RUNTIME": ""}),
            patch.object(sys, "executable", str(Path("python-bin/python").resolve())),
            patch.object(sys, "_MEIPASS", str(Path("bundle").resolve()), create=True),
        ):
            with patch.object(
                abi.NativeRuntime, "load", side_effect=[FileNotFoundError, runtime]
            ) as loader:
                result = abi.discover_native_runtime()
        self.assertEqual(abi.NativeLoadStatus.AVAILABLE, result.status)
        self.assertIs(runtime, result.runtime)
        paths = [call.args[0] for call in loader.call_args_list]
        self.assertEqual(
            [Path("python-bin").resolve(), Path("bundle").resolve()],
            [path.parent for path in paths],
        )
        self.assertEqual(paths[1], result.library_path)

    def test_discovery_reports_incompatibility_or_failure_without_fallback(self):
        for error, status in (
            (abi.NativeABIError("wrong version"), abi.NativeLoadStatus.INCOMPATIBLE),
            (
                abi.NativeContractError("wrong layout"),
                abi.NativeLoadStatus.INCOMPATIBLE,
            ),
            (abi.NativeRuntimeError("init", -2), abi.NativeLoadStatus.INCOMPATIBLE),
            (abi.NativeRuntimeError("init", -3), abi.NativeLoadStatus.LOAD_FAILED),
            (OSError("invalid library"), abi.NativeLoadStatus.LOAD_FAILED),
            (ValueError("invalid path"), abi.NativeLoadStatus.LOAD_FAILED),
        ):
            with (
                self.subTest(error=error),
                patch.object(abi.NativeRuntime, "load", side_effect=error) as loader,
            ):
                result = abi.discover_native_runtime("configured-runtime")
                self.assertEqual(status, result.status)
                self.assertIsNone(result.runtime)
                self.assertIn(str(error), result.reason)
                self.assertEqual(1, loader.call_count)

    def test_load_uses_absolute_path_and_safe_windows_dependency_search(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime-library"
            path.touch()
            for platform in ("win32", "linux", "darwin"):
                with (
                    self.subTest(platform=platform),
                    patch.object(sys, "platform", platform),
                    patch.object(ctypes, "CDLL", return_value=FakeLibrary()) as loader,
                ):
                    with abi.NativeRuntime.load(path) as runtime:
                        self.assertEqual(path.resolve(), runtime.library_path)
                    kwargs = {"winmode": 0x1100} if platform == "win32" else {}
                    loader.assert_called_once_with(str(path.resolve()), **kwargs)

    def test_directory_is_not_loadable(self):
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            patch.object(ctypes, "CDLL") as loader,
        ):
            with self.assertRaises(OSError):
                abi.NativeRuntime.load(temp_dir)
            loader.assert_not_called()


@unittest.skipUnless(
    os.environ.get("KADOKA_NATIVE_RUNTIME"), "built Native Runtime not configured"
)
class NativeRuntimeIntegrationTest(unittest.TestCase):
    def test_real_library_lifecycle_query_and_all_metadata_batches(self):
        # A configured library must load; do not silently skip ABI/load failures.
        result = abi.discover_native_runtime()
        self.assertEqual(abi.NativeLoadStatus.AVAILABLE, result.status, result.reason)
        runtime = result.runtime
        self.assertIsNotNone(runtime)
        self.addCleanup(runtime.close)
        with abi.NativeRuntime.load(os.environ["KADOKA_NATIVE_RUNTIME"]) as independent:
            self.assertEqual(1, runtime.info.abi_version)
            expected_capabilities = {
                RuntimeCapability.SAFETY,
                RuntimeCapability.FAST_CV,
            }
            if runtime.is_wgc_capture_supported():
                expected_capabilities.add(RuntimeCapability.CAPTURE)
            self.assertEqual(
                frozenset(expected_capabilities),
                runtime.descriptor.capabilities,
            )
            registry = RuntimeRegistry()
            registry.register(runtime)
            self.assertIs(runtime, registry.resolve({RuntimeCapability.SAFETY}))
            for kind in abi.NativeBatchKind:
                with (
                    self.subTest(kind=kind),
                    self.assertRaises(abi.NativeRuntimeError) as caught,
                ):
                    runtime.process_batch(kind, (1 << 64) - 1)
                self.assertEqual(
                    abi.NativeStatus.NOT_IMPLEMENTED, caught.exception.status_code
                )
            runtime.close()
            runtime.close()
            self.assertTrue(independent.is_healthy())
            self.assertFalse(runtime.is_healthy())
            with self.assertRaises(LookupError):
                registry.resolve({RuntimeCapability.SAFETY})

    def test_real_frame_preprocessing_matches_python_frame_analyzer(self):
        pixels = bytearray(6 * 5 * 4)
        for index in range(3, len(pixels), 4):
            pixels[index] = 255
        for y in range(1, 4):
            for x in range(2, 5):
                offset = (y * 6 + x) * 4
                pixels[offset : offset + 4] = bytes([255, 255, 255, 255])
        frame = ScreenFrame(6, 5, bytes(pixels))
        result = abi.discover_native_runtime()
        self.assertEqual(abi.NativeLoadStatus.AVAILABLE, result.status, result.reason)
        runtime = result.runtime
        self.assertIsNotNone(runtime)
        self.addCleanup(runtime.close)

        native = FrameAnalyzer(frame_preprocessor=runtime).analyze(frame, "native")
        python = FrameAnalyzer().analyze(frame, "python")

        for key in (
            "mean_rgb",
            "mean_brightness",
            "signature",
            "perceptual_hash",
            "image_candidates",
            "detected_elements",
        ):
            self.assertEqual(python.features[key], native.features[key], key)

    def test_real_frame_preprocessing_matches_python_for_varied_dimensions_and_thresholds(
        self,
    ):
        result = abi.discover_native_runtime()
        self.assertEqual(abi.NativeLoadStatus.AVAILABLE, result.status, result.reason)
        runtime = result.runtime
        self.assertIsNotNone(runtime)
        self.addCleanup(runtime.close)
        frame_specs = ((1, 1, 4), (2, 9, 5), (9, 8, 6), (31, 19, 7), (32, 24, 8))

        for width, height, seed in frame_specs:
            rng = random.Random(seed)
            pixels = bytearray(width * height * 4)
            for index in range(width * height):
                offset = index * 4
                is_white_patch = (
                    width >= 5
                    and height >= 5
                    and width // 3 <= index % width < width // 3 + 3
                    and height // 3 <= index // width < height // 3 + 3
                )
                if is_white_patch or rng.random() < 0.28:
                    pixels[offset : offset + 3] = bytes([255, 255, 255])
                else:
                    pixels[offset : offset + 3] = bytes(
                        [rng.randrange(256) for _ in range(3)]
                    )
                pixels[offset + 3] = rng.randrange(256)
            frame = ScreenFrame(width, height, bytes(pixels))

            for detector in (
                BrightRegionDetector(),
                BrightRegionDetector(brightness_threshold=128, min_pixels=4),
            ):
                with self.subTest(width=width, height=height, detector=detector):
                    native = FrameAnalyzer(
                        bright_region_detector=detector,
                        frame_preprocessor=runtime,
                    ).analyze(frame, "native")
                    python = FrameAnalyzer(bright_region_detector=detector).analyze(
                        frame, "python"
                    )
                    for key in (
                        "mean_rgb",
                        "mean_brightness",
                        "signature",
                        "perceptual_hash",
                        "image_candidates",
                        "detected_elements",
                    ):
                        self.assertEqual(
                            python.features[key], native.features[key], key
                        )

    def test_real_context_releases_on_exception(self):
        runtime = abi.NativeRuntime.load(os.environ["KADOKA_NATIVE_RUNTIME"])
        self.addCleanup(runtime.close)
        with self.assertRaisesRegex(ValueError, "integration block failure"):
            with runtime:
                raise ValueError("integration block failure")
        self.assertFalse(runtime.is_healthy())
        runtime.close()


if __name__ == "__main__":
    unittest.main()
