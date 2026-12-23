//! 賢者ミスクのRust Core。現在はcore-ipc/v1のcodecだけを持ち、I/O・pipe・認証・入力は行いません。

#![forbid(unsafe_code)]

pub mod protocol;
