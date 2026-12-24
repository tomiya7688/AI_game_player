#include "kadoka/runtime_api.h"

#define NOMINMAX
#include <windows.h>
#include <dwmapi.h>

#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <vector>

namespace {

DWORD main_thread_id = 0u;

// {
//   責務: [report_unhandled_exception: access violation等で試験が落ちた場所をstderrへ残す]
//   処理: [例外code、faulting address、所属module内のoffset、main threadか否かをstack bufferからWriteFileで出力する]
//   引数: [exception: OSが渡す例外情報]
//   戻り値: [LONG: 失敗のまま終了させるEXCEPTION_CONTINUE_SEARCH]
// }
LONG WINAPI report_unhandled_exception(EXCEPTION_POINTERS* exception) {
    const void* address = exception->ExceptionRecord->ExceptionAddress;
    HMODULE module = nullptr;
    char module_path[MAX_PATH] = "unknown";
    unsigned long long offset = 0u;
    if (GetModuleHandleExA(
            GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
            static_cast<LPCSTR>(address),
            &module
        )) {
        GetModuleFileNameA(module, module_path, MAX_PATH);
        offset = reinterpret_cast<uintptr_t>(address) - reinterpret_cast<uintptr_t>(module);
    }
    char message[512];
    const int length = std::snprintf(
        message,
        sizeof(message),
        "WGC crash: code=0x%08lX address=%p module=%s offset=0x%llX main_thread=%d\n",
        exception->ExceptionRecord->ExceptionCode,
        address,
        module_path,
        offset,
        GetCurrentThreadId() == main_thread_id ? 1 : 0
    );
    if (length > 0) {
        DWORD written = 0u;
        const DWORD size = static_cast<DWORD>(length < 511 ? length : 511);
        WriteFile(GetStdHandle(STD_ERROR_HANDLE), message, size, &written, nullptr);
    }
    return EXCEPTION_CONTINUE_SEARCH;
}

// {
//   責務: [settle_test_window: 作成や変更の直後のtest windowを、capture対象にできる状態まで待ち合わせる]
//   処理: [main threadのmessage queueを空になるまで処理し、DwmFlushでdesktop合成の反映を待ってそのHRESULTをstderrへ出力する]
//   引数: []
//   戻り値: []
// }
void settle_test_window() {
    MSG message{};
    while (PeekMessageW(&message, nullptr, 0u, 0u, PM_REMOVE)) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    const HRESULT flushed = DwmFlush();
    std::fprintf(stderr, "WGC stage: window settled dwm_flush=0x%08lX\n", static_cast<unsigned long>(flushed));
}

// {
//   責務: [report_window_state: open失敗の原因を見分けるためにtest windowの状態を出力する]
//   処理: [HWND値、有効性、可視、最小化、top-levelか、style、矩形、DWMのcloaked値をstderrへ出力する]
//   引数: [window: 調べるtest window]
//   戻り値: []
// }
void report_window_state(HWND window) {
    RECT rect{};
    const bool rect_available = GetWindowRect(window, &rect) != 0;
    DWORD cloaked = 0u;
    const HRESULT cloaked_result = DwmGetWindowAttribute(window, DWMWA_CLOAKED, &cloaked, sizeof(cloaked));
    std::fprintf(stderr,
        "WGC window: hwnd=%p valid=%d visible=%d iconic=%d root=%d style=0x%08lX exstyle=0x%08lX "
        "rect=%d,%ld,%ld,%ld,%ld cloaked=%lu cloaked_hr=0x%08lX\n",
        static_cast<void*>(window),
        IsWindow(window) ? 1 : 0,
        IsWindowVisible(window) ? 1 : 0,
        IsIconic(window) ? 1 : 0,
        GetAncestor(window, GA_ROOT) == window ? 1 : 0,
        static_cast<unsigned long>(GetWindowLongPtrW(window, GWL_STYLE)),
        static_cast<unsigned long>(GetWindowLongPtrW(window, GWL_EXSTYLE)),
        rect_available ? 1 : 0,
        rect.left, rect.top, rect.right, rect.bottom,
        cloaked,
        static_cast<unsigned long>(cloaked_result));
}

}  // namespace

// {
//   責務: [main: 実windowに対するWGCの取得とresize追従をC ABI経由で検証する]
//   処理: [runtimeとtest windowを用意し、windowの反映を待ってから最初のframeとresize後のframeを確認する。失敗した段階とstatusをstderrへ出力し、open失敗時はwindowの状態と診断用の2回目のopen結果も出力して失敗のまま終了する]
//   引数: []
//   戻り値: [int: 成功は0、WGC非対応は77、失敗は段階ごとの非0値]
// }
int main() {
    main_thread_id = GetCurrentThreadId();
    SetUnhandledExceptionFilter(report_unhandled_exception);
    kadoka_runtime_options options{};
    options.struct_size = sizeof(options);
    options.requested_abi_version = KADOKA_RUNTIME_ABI_VERSION;
    kadoka_runtime_handle* runtime = nullptr;
    if (kadoka_runtime_init(&options, &runtime) != KADOKA_RUNTIME_STATUS_OK || runtime == nullptr) {
        return 1;
    }

    kadoka_runtime_info runtime_info{};
    runtime_info.struct_size = sizeof(runtime_info);
    if (kadoka_runtime_query(&runtime_info) != KADOKA_RUNTIME_STATUS_OK) {
        kadoka_runtime_shutdown(&runtime);
        return 2;
    }
    if ((runtime_info.capabilities & KADOKA_CAP_CAPTURE) == 0u) {
        kadoka_runtime_shutdown(&runtime);
        return 77;
    }
    std::fprintf(stderr, "WGC stage: runtime support query passed\n");

    HWND target_window = CreateWindowExW(
        0u,
        L"STATIC",
        L"Kadoka WGC capture contract test",
        WS_OVERLAPPEDWINDOW,
        20,
        20,
        180,
        120,
        nullptr,
        nullptr,
        GetModuleHandleW(nullptr),
        nullptr
    );
    if (target_window == nullptr) {
        std::fprintf(stderr, "WGC failure: CreateWindowExW error=%lu\n", GetLastError());
        kadoka_runtime_shutdown(&runtime);
        return 3;
    }
    ShowWindow(target_window, SW_SHOWNOACTIVATE);
    UpdateWindow(target_window);
    std::fprintf(stderr, "WGC stage: test window created\n");
    // 作成直後のwindowは合成に反映されていない可能性があるため、openの前に待ち合わせる(Issue #1123の仮説)。
    settle_test_window();

    kadoka_wgc_session* session = nullptr;
    const int32_t open_status = kadoka_wgc_open_window(
        runtime,
        static_cast<uint64_t>(reinterpret_cast<uintptr_t>(target_window)),
        &session
    );
    if (open_status != KADOKA_RUNTIME_STATUS_OK || session == nullptr) {
        std::fprintf(stderr, "WGC failure: open_window status=%d visible=%d\n",
            open_status, IsWindowVisible(target_window) ? 1 : 0);
        report_window_state(target_window);
        // 診断専用の2回目のopen。一時的な失敗か持続する失敗かを見分けるだけで、結果に関係なく試験は失敗させる。
        settle_test_window();
        kadoka_wgc_session* diagnostic_session = nullptr;
        const int32_t diagnostic_status = kadoka_wgc_open_window(
            runtime,
            static_cast<uint64_t>(reinterpret_cast<uintptr_t>(target_window)),
            &diagnostic_session
        );
        std::fprintf(stderr, "WGC diagnostic: second open status=%d\n", diagnostic_status);
        if (diagnostic_session != nullptr) {
            kadoka_wgc_close(&diagnostic_session);
        }
        DestroyWindow(target_window);
        kadoka_runtime_shutdown(&runtime);
        return 4;
    }
    std::fprintf(stderr, "WGC stage: capture session opened\n");

    kadoka_wgc_frame* first_frame = nullptr;
    const int32_t first_status = kadoka_wgc_next_frame(session, 5000u, &first_frame);
    if (first_status != KADOKA_RUNTIME_STATUS_OK || first_frame == nullptr) {
        std::fprintf(stderr, "WGC failure: first frame status=%d\n", first_status);
        kadoka_wgc_close(&session);
        DestroyWindow(target_window);
        kadoka_runtime_shutdown(&runtime);
        return 5;
    }
    std::fprintf(stderr, "WGC stage: first frame arrived\n");
    kadoka_wgc_frame_info first_info{};
    first_info.struct_size = sizeof(first_info);
    if (kadoka_wgc_frame_get_info(first_frame, &first_info) != KADOKA_RUNTIME_STATUS_OK ||
        first_info.width == 0u || first_info.height == 0u || first_info.stride_bytes != first_info.width * 4u ||
        first_info.frame_id == 0u || first_info.timestamp_ns == 0u || first_info.native_surface_handle == 0u) {
        kadoka_wgc_frame_release(&first_frame);
        kadoka_wgc_close(&session);
        DestroyWindow(target_window);
        kadoka_runtime_shutdown(&runtime);
        return 6;
    }
    std::fprintf(stderr, "WGC stage: first size=%ux%u id=%llu\n",
        first_info.width, first_info.height, static_cast<unsigned long long>(first_info.frame_id));
    const uint64_t first_frame_size = static_cast<uint64_t>(first_info.stride_bytes) * first_info.height;
    std::vector<uint8_t> first_pixels(static_cast<size_t>(first_frame_size));
    if (kadoka_wgc_frame_copy_bgra(first_frame, first_pixels.data(), first_pixels.size()) != KADOKA_RUNTIME_STATUS_OK) {
        kadoka_wgc_frame_release(&first_frame);
        kadoka_wgc_close(&session);
        DestroyWindow(target_window);
        kadoka_runtime_shutdown(&runtime);
        return 7;
    }
    if (kadoka_wgc_frame_release(&first_frame) != KADOKA_RUNTIME_STATUS_OK || first_frame != nullptr) {
        kadoka_wgc_close(&session);
        DestroyWindow(target_window);
        kadoka_runtime_shutdown(&runtime);
        return 8;
    }
    std::fprintf(stderr, "WGC stage: first frame copied and released\n");

    if (!SetWindowPos(target_window, nullptr, 20, 20, 260, 160, SWP_NOACTIVATE | SWP_NOZORDER)) {
        kadoka_wgc_close(&session);
        DestroyWindow(target_window);
        kadoka_runtime_shutdown(&runtime);
        return 9;
    }
    if (!SetWindowTextW(target_window, L"Kadoka WGC resized capture contract test") ||
        !InvalidateRect(target_window, nullptr, TRUE)) {
        kadoka_wgc_close(&session);
        DestroyWindow(target_window);
        kadoka_runtime_shutdown(&runtime);
        return 12;
    }
    UpdateWindow(target_window);
    bool resize_succeeded = false;
    uint64_t last_frame_id = first_info.frame_id;
    for (unsigned int attempt = 0u; attempt < 5u && !resize_succeeded; ++attempt) {
        kadoka_wgc_frame* resized_frame = nullptr;
        const int32_t next_frame_status = kadoka_wgc_next_frame(session, 1000u, &resized_frame);
        std::fprintf(stderr, "WGC stage: resize capture status=%d lease=%p\n", next_frame_status, resized_frame);
        if (next_frame_status == KADOKA_RUNTIME_STATUS_TIMEOUT) {
            if (!InvalidateRect(target_window, nullptr, TRUE) || !UpdateWindow(target_window)) {
                break;
            }
            std::fprintf(stderr, "WGC stage: resized test window redrawn after frame timeout\n");
            continue;
        }
        if (next_frame_status != KADOKA_RUNTIME_STATUS_OK || resized_frame == nullptr) {
            break;
        }
        kadoka_wgc_frame_info resized_info{};
        resized_info.struct_size = sizeof(resized_info);
        const bool info_available = kadoka_wgc_frame_get_info(resized_frame, &resized_info) == KADOKA_RUNTIME_STATUS_OK;
        if (info_available) {
            std::fprintf(stderr, "WGC stage: resized candidate size=%ux%u id=%llu\n",
                resized_info.width, resized_info.height, static_cast<unsigned long long>(resized_info.frame_id));
        }
        const bool frame_is_new = info_available && resized_info.frame_id > last_frame_id;
        if (frame_is_new) {
            last_frame_id = resized_info.frame_id;
        }
        resize_succeeded = frame_is_new && resized_info.width > 0u && resized_info.height > 0u &&
            (resized_info.width != first_info.width || resized_info.height != first_info.height);
        if (kadoka_wgc_frame_release(&resized_frame) != KADOKA_RUNTIME_STATUS_OK || resized_frame != nullptr) {
            resize_succeeded = false;
            break;
        }
    }
    kadoka_wgc_close(&session);
    std::fprintf(stderr, "WGC stage: capture session closed\n");
    const bool window_destroyed = DestroyWindow(target_window) != 0;
    std::fprintf(stderr, "WGC stage: test window destroyed=%d\n", window_destroyed ? 1 : 0);
    const bool runtime_closed = kadoka_runtime_shutdown(&runtime) == KADOKA_RUNTIME_STATUS_OK && runtime == nullptr;
    std::fprintf(stderr, "WGC stage: resize=%d window_closed=%d runtime_closed=%d\n",
        resize_succeeded ? 1 : 0, window_destroyed ? 1 : 0, runtime_closed ? 1 : 0);
    assert(resize_succeeded);
    assert(window_destroyed);
    assert(runtime_closed);
    return resize_succeeded && window_destroyed && runtime_closed ? 0 : 11;
}
