//! FakeBackendだけを持つ常駐Coreの実行fileです（Issue #699）。OSの入力は行いません。
//!
//! 起動引数は`--bootstrap-handle <番号>`と`--pipe-nonce <32桁hex>`です。
//! 終了コードは、0が安全な終了、1が未解放かjoinの失敗、2が起動や認証の失敗です。

// unsafeは継承handleを受け取る1か所だけに許す。
#![deny(unsafe_code)]

use std::process::ExitCode;

// {
//   "責務": "bootstrapを受け、2系統を認証してCoreを常駐させる",
//   "処理": [
//     "鍵とnonceを受け取り、現在のlogonに限定したpipeを作る",
//     "両系統の認証の後にFakeBackendで常駐する"
//   ],
//   "引数": {},
//   "戻り値": {"code": "安全な終了なら0、未解放なら1。失敗はErr"}
// }
#[cfg(windows)]
fn serve() -> Result<ExitCode, Box<dyn std::error::Error>> {
    use std::time::{Duration, Instant};

    use ai_game_player_core::bootstrap::{self, HANDLE_ARGUMENT};
    use ai_game_player_core::ipc_auth::{from_hex, IpcAuthority, OsEntropy, SystemClock};
    use ai_game_player_core::ipc_windows::{BootNonce, LogonSid, PipePair};
    use ai_game_player_core::runtime::{AuthenticatedPipePair, FakeBackend, Runtime};

    /// launcherが2系統へ接続するのを待つ上限。
    const CONNECT_BUDGET: Duration = Duration::from_secs(30);
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let value = |name: &str| {
        arguments
            .iter()
            .position(|argument| argument == name)
            .and_then(|index| arguments.get(index + 1))
            .ok_or_else(|| format!("missing {name}"))
    };
    let handle: u64 = value(HANDLE_ARGUMENT)?.parse()?;
    let nonce = BootNonce::from_bytes(from_hex::<16>(value("--pipe-nonce")?)?);
    // SAFETY: handle番号はlauncherがこのprocessへ継承したもので、ここで1回だけ受け取る。
    #[allow(unsafe_code)]
    let received = unsafe { bootstrap::receive(handle) }?;
    let authority = IpcAuthority::new(received.boot, received.keys, OsEntropy)?;
    let pipes = PipePair::bind(&LogonSid::current()?, &nonce)?;
    let deadline = Instant::now() + CONNECT_BUDGET;
    let pair = AuthenticatedPipePair::accept(pipes, authority, &SystemClock, deadline)?;
    let report = Runtime::run(pair, FakeBackend::default(), SystemClock);
    Ok(if report.safe() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    })
}

// {
//   "責務": "Windows以外では起動しない",
//   "処理": ["未対応を失敗にする"],
//   "引数": {},
//   "戻り値": {"code": "常にErr"}
// }
#[cfg(not(windows))]
fn serve() -> Result<ExitCode, Box<dyn std::error::Error>> {
    Err("the resident core runs on Windows only".into())
}

// {
//   "責務": "起動の失敗を終了コード2にする",
//   "処理": ["serveを呼び、理由名だけをstderrへ出す"],
//   "引数": {},
//   "戻り値": {"code": "終了コード"}
// }
fn main() -> ExitCode {
    serve().unwrap_or_else(|error| {
        eprintln!("ai-game-player-core: {error}");
        ExitCode::from(2)
    })
}
