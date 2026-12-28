cmake_minimum_required(VERSION 3.20)
project(kadoka_native_runtime LANGUAGES C CXX)

include(CTest)

option(KADOKA_ENABLE_SANITIZERS "Enable AddressSanitizer and UndefinedBehaviorSanitizer" OFF)
if(KADOKA_ENABLE_SANITIZERS)
    if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        add_compile_options(-fsanitize=address,undefined -fno-omit-frame-pointer)
        add_link_options(-fsanitize=address,undefined)
    else()
        message(FATAL_ERROR "KADOKA_ENABLE_SANITIZERS requires a GCC- or Clang-compatible compiler")
    endif()
endif()

option(KADOKA_ENABLE_GCC_ANALYZER "Enable GCC static analysis" OFF)
if(KADOKA_ENABLE_GCC_ANALYZER)
    if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
        add_compile_options(-fanalyzer -Werror)
    else()
        message(FATAL_ERROR "KADOKA_ENABLE_GCC_ANALYZER requires GCC")
    endif()
endif()

add_library(kadoka_native_runtime SHARED
    src/runtime_api.cpp
    src/wgc_capture.cpp
)

target_include_directories(kadoka_native_runtime
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_features(kadoka_native_runtime PUBLIC cxx_std_20)
target_compile_definitions(kadoka_native_runtime PRIVATE KADOKA_RUNTIME_BUILD)

if(WIN32)
    target_link_libraries(kadoka_native_runtime PRIVATE d3d11 runtimeobject windowsapp)
endif()

if(MSVC)
    target_compile_options(kadoka_native_runtime PRIVATE /W4 /permissive-)
else()
    target_compile_options(kadoka_native_runtime PRIVATE -Wall -Wextra -Wpedantic)
endif()

if(BUILD_TESTING)
    add_executable(kadoka_native_runtime_c_abi_test tests/c_abi_test.c)
    target_link_libraries(kadoka_native_runtime_c_abi_test PRIVATE kadoka_native_runtime)
    add_test(NAME kadoka_native_runtime_c_abi_test COMMAND kadoka_native_runtime_c_abi_test)

    add_executable(kadoka_native_runtime_test tests/runtime_api_test.cpp)
    target_link_libraries(kadoka_native_runtime_test PRIVATE kadoka_native_runtime)
    target_compile_features(kadoka_native_runtime_test PRIVATE cxx_std_20)
    if(MSVC)
        target_compile_options(kadoka_native_runtime_test PRIVATE /UNDEBUG)
    else()
        target_compile_options(kadoka_native_runtime_test PRIVATE -UNDEBUG)
    endif()
    add_test(NAME kadoka_native_runtime_test COMMAND kadoka_native_runtime_test)

    find_package(Threads REQUIRED)
    add_executable(kadoka_handle_registry_test tests/handle_registry_test.cpp)
    target_include_directories(kadoka_handle_registry_test PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
    target_link_libraries(kadoka_handle_registry_test PRIVATE Threads::Threads)
    target_compile_features(kadoka_handle_registry_test PRIVATE cxx_std_20)
    if(MSVC)
        target_compile_options(kadoka_handle_registry_test PRIVATE /W4 /permissive- /UNDEBUG)
    else()
        target_compile_options(kadoka_handle_registry_test PRIVATE -Wall -Wextra -Wpedantic -UNDEBUG)
    endif()
    if(KADOKA_ENABLE_GCC_ANALYZER)
        # GCCの-fanalyzerはC++標準libraryのshared_ptr/set/threadで誤検出するため、この試験だけ解析対象外にする。
        # ASan/UBSanは適用する。
        target_compile_options(kadoka_handle_registry_test PRIVATE -fno-analyzer)
    endif()
    add_test(NAME kadoka_handle_registry_test COMMAND kadoka_handle_registry_test)

    if(WIN32)
        add_executable(kadoka_wgc_capture_test tests/wgc_capture_test.cpp)
        target_link_libraries(kadoka_wgc_capture_test PRIVATE kadoka_native_runtime user32 dwmapi)
        target_compile_features(kadoka_wgc_capture_test PRIVATE cxx_std_20)
        if(MSVC)
            target_compile_options(kadoka_wgc_capture_test PRIVATE /UNDEBUG)
        else()
            target_compile_options(kadoka_wgc_capture_test PRIVATE -UNDEBUG)
        endif()
        add_test(NAME kadoka_wgc_capture_test COMMAND kadoka_wgc_capture_test)
        set_tests_properties(kadoka_wgc_capture_test PROPERTIES SKIP_RETURN_CODE 77)
    endif()
endif()
