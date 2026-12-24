//! 賢者ミスクのRust Core。core-ipc/v1のcodec、停止優先の純粋状態機械、Windowsのbyte transport、接続の相互認証、停止優先の常駐runtimeを持ち、入力は行いません。

// unsafeはWin32 bindingを呼ぶipc_windowsとbootstrapの内側のwindows moduleだけに許し、他は禁止を保つ。
#![deny(unsafe_code)]

pub mod bootstrap;
#[forbid(unsafe_code)]
pub mod ipc_auth;
#[cfg(windows)]
#[allow(unsafe_code)]
pub mod ipc_windows;
#[forbid(unsafe_code)]
pub mod protocol;
#[forbid(unsafe_code)]
pub mod runtime;
#[forbid(unsafe_code)]
pub mod runtime_state;
