//! 賢者ミスクのRust Core。core-ipc/v1のcodecと停止優先の純粋状態機械を持ち、I/O・pipe・認証・入力は行いません。

#![forbid(unsafe_code)]

pub mod protocol;
pub mod runtime_state;
