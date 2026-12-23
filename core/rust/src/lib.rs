//! 賢者ミスクのRust Core。core-ipc/v1のcodec、停止優先の純粋状態機械、Windowsのbyte transportを持ち、認証・入力は行いません。

// unsafeはWin32 bindingを呼ぶipc_windowsだけに許し、他のmoduleは禁止を保つ。
#![deny(unsafe_code)]

#[cfg(windows)]
#[allow(unsafe_code)]
pub mod ipc_windows;
#[forbid(unsafe_code)]
pub mod protocol;
#[forbid(unsafe_code)]
pub mod runtime_state;
