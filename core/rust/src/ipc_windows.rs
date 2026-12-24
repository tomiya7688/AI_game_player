//! control用とstop用の2本のローカルNamed Pipeです（Issue #697）。byte transportだけを担います。
//!
//! 読んだEnvelopeは未認可です。このmoduleは認証、状態遷移、Command実行、OS入力を行いません。
//! アクセスは指定したlogon SIDとSYSTEMに限定し、遠隔clientを拒否します。
//! 設計: `doc/design/issue-697-ipc-named-pipe.md`。

#![deny(clippy::undocumented_unsafe_blocks)]

use std::ffi::c_void;
use std::fmt;
use std::os::windows::io::{AsRawHandle, BorrowedHandle, FromRawHandle, OwnedHandle};
use std::ptr::{null, null_mut};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use windows_sys::Win32::Foundation::{
    GetLastError, LocalFree, ERROR_BROKEN_PIPE, ERROR_IO_PENDING, ERROR_NO_DATA,
    ERROR_PIPE_CONNECTED, ERROR_PIPE_NOT_CONNECTED, INVALID_HANDLE_VALUE, WAIT_OBJECT_0,
    WAIT_TIMEOUT,
};
use windows_sys::Win32::Security::Authorization::{
    ConvertSidToStringSidW, ConvertStringSecurityDescriptorToSecurityDescriptorW, SDDL_REVISION_1,
};
use windows_sys::Win32::Security::Cryptography::{
    BCryptGenRandom, BCRYPT_USE_SYSTEM_PREFERRED_RNG,
};
use windows_sys::Win32::Security::{
    GetTokenInformation, TokenLogonSid, TokenUser, PSECURITY_DESCRIPTOR, PSID, SECURITY_ATTRIBUTES,
    TOKEN_GROUPS, TOKEN_INFORMATION_CLASS, TOKEN_QUERY, TOKEN_USER,
};
use windows_sys::Win32::Storage::FileSystem::{
    ReadFile, WriteFile, FILE_FLAG_FIRST_PIPE_INSTANCE, FILE_FLAG_OVERLAPPED, PIPE_ACCESS_DUPLEX,
};
use windows_sys::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, DisconnectNamedPipe, GetNamedPipeClientProcessId,
    GetNamedPipeServerProcessId, PeekNamedPipe, PIPE_READMODE_BYTE, PIPE_REJECT_REMOTE_CLIENTS,
    PIPE_TYPE_BYTE, PIPE_WAIT,
};
use windows_sys::Win32::System::Threading::{
    CreateEventW, GetCurrentProcess, OpenProcess, OpenProcessToken, SetEvent,
    WaitForMultipleObjects, WaitForSingleObject, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows_sys::Win32::System::IO::{CancelIoEx, GetOverlappedResult, OVERLAPPED};

use crate::protocol::{self, decode_frame, encode_frame, Envelope, HEADER_BYTES, MAX_BODY_BYTES};

/// accept後、`handshake_complete`が呼ばれるまでに許す時間。
pub const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(2);
/// pipeを開くclientが要求できる権利（READ_DATA | WRITE_DATA | READ_ATTRIBUTES | SYNCHRONIZE）。
/// GENERIC_WRITEはFILE_CREATE_PIPE_INSTANCEを含むため使わない。
pub const CLIENT_ACCESS: u32 = 0x0010_0083;

/// server pipeのmode。遠隔clientの拒否はDACLと独立の防御なので、値を試験で直接確認する。
pub const PIPE_MODE: u32 =
    PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS;

const BUFFER_BYTES: usize = HEADER_BYTES + MAX_BODY_BYTES;

// {
//   "責務": "transportの失敗理由を表す。入力内容、pipe名、nonceは持たない",
//   "フィールド": {"op": "失敗したOS APIの名前", "code": "Win32またはNTSTATUSのcode", "Protocol": "codecの拒否理由"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    Timeout,
    PartialFrame,
    Disconnected,
    Closed,
    NotConnected,
    AlreadyConnected,
    InvalidLogonSid,
    Protocol(protocol::Error),
    Os { op: &'static str, code: u32 },
}

pub type Result<T> = std::result::Result<T, Error>;

impl fmt::Display for Error {
    // {
    //   "責務": "理由名だけを表示する",
    //   "処理": ["variant名とcodeを書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "ipc_windows: {self:?}")
    }
}

impl std::error::Error for Error {}

// {
//   "責務": "直前のWin32 errorを理由にする",
//   "処理": ["GetLastErrorを読む"],
//   "引数": {"op": "失敗したAPI名"},
//   "戻り値": {"error": "Error::Os"}
// }
fn last_error(op: &'static str) -> Error {
    // SAFETY: GetLastErrorは引数を取らず、呼出しthreadの値を読むだけ。
    let code = unsafe { GetLastError() };
    Error::Os { op, code }
}

// {
//   "責務": "Win32が返したhandleの所有権を取る",
//   "処理": ["nullとINVALID_HANDLE_VALUEを失敗にする", "OwnedHandleへ移し、Dropで1回だけ閉じる"],
//   "引数": {"handle": "作成直後で他に所有者がないhandle", "op": "作成したAPI名"},
//   "戻り値": {"owned": "所有handle。失敗はError::Os"}
// }
fn own(handle: *mut c_void, op: &'static str) -> Result<OwnedHandle> {
    if handle.is_null() || handle == INVALID_HANDLE_VALUE {
        return Err(last_error(op));
    }
    // SAFETY: 呼び出し元は作成APIの戻り値だけを渡す。有効で、他に所有者はいない。
    Ok(unsafe { OwnedHandle::from_raw_handle(handle) })
}

// {
//   "責務": "LocalAllocで返されたmemoryをDropで解放する",
//   "フィールド": {"0": "LocalFreeで解放するpointer"}
// }
struct LocalMemory(*mut c_void);

impl Drop for LocalMemory {
    // {
    //   "責務": "memoryを1回だけ解放する",
    //   "処理": ["LocalFreeを呼ぶ"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn drop(&mut self) {
        // SAFETY: pointerはLocalAllocで確保する変換APIの出力で、この型だけが所有する。
        unsafe { LocalFree(self.0) };
    }
}

// {
//   "責務": "logon session SID（S-1-5-5-X-Y）の文字列。EveryoneなどのSIDは表せない",
//   "フィールド": {"0": "SIDの文字列表現"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LogonSid(String);

impl LogonSid {
    // {
    //   "責務": "文字列をlogon SIDとして受け取る",
    //   "処理": ["S-1-5-5-の後に10進のu32が2つあることを確認する"],
    //   "引数": {"text": "SID文字列"},
    //   "戻り値": {"sid": "logon SID。形が違えばInvalidLogonSid"}
    // }
    pub fn parse(text: &str) -> Result<Self> {
        let number = |part: &str| {
            !part.is_empty()
                && part.bytes().all(|byte| byte.is_ascii_digit())
                && part.parse::<u32>().is_ok()
        };
        // SDDLへ埋め込むため、数字以外を一切通さない。
        let valid = text
            .strip_prefix("S-1-5-5-")
            .and_then(|rest| rest.split_once('-'))
            .is_some_and(|(high, low)| number(high) && number(low));
        if valid {
            Ok(Self(text.to_owned()))
        } else {
            Err(Error::InvalidLogonSid)
        }
    }

    // {
    //   "責務": "現在のprocess tokenのlogon SIDを取得する",
    //   "処理": ["自process tokenを開く", "TokenLogonSidを読む", "無ければ失敗し、他のSIDへ代替しない"],
    //   "引数": {},
    //   "戻り値": {"sid": "現在のlogon SID"}
    // }
    pub fn current() -> Result<Self> {
        // SAFETY: GetCurrentProcessは閉じる必要のない疑似handleを返す。
        let token = open_token(unsafe { GetCurrentProcess() })?;
        logon_sid(&token)?.ok_or(Error::InvalidLogonSid)
    }

    // {
    //   "責務": "SID文字列を返す",
    //   "処理": ["内部文字列を借用する"],
    //   "引数": {},
    //   "戻り値": {"text": "SID文字列"}
    // }
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

// {
//   "責務": "pipe名に使う起動ごとの128 bit乱数。認証の秘密ではないが表示しない",
//   "フィールド": {"0": "OS CSPRNGの16 byte"}
// }
#[derive(Clone, PartialEq, Eq)]
pub struct BootNonce([u8; 16]);

impl BootNonce {
    // {
    //   "責務": "OSのCSPRNGからnonceを作る",
    //   "処理": ["BCryptGenRandomをsystem推奨RNGで呼ぶ"],
    //   "引数": {},
    //   "戻り値": {"nonce": "16 byteの乱数。失敗はError::Os"}
    // }
    pub fn generate() -> Result<Self> {
        let mut bytes = [0_u8; 16];
        // SAFETY: bufferと長さは一致する。algorithm handleはこのflagではnullが必須。
        let status = unsafe {
            BCryptGenRandom(
                null_mut(),
                bytes.as_mut_ptr(),
                bytes.len() as u32,
                BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            )
        };
        if status < 0 {
            return Err(Error::Os {
                op: "BCryptGenRandom",
                code: status as u32,
            });
        }
        Ok(Self(bytes))
    }

    // {
    //   "責務": "launcherが起動引数で伝えた非秘密の乱数からnonceを作る",
    //   "処理": ["値を包む"],
    //   "引数": {"bytes": "launcherがCSPRNGで作った16 byte"},
    //   "戻り値": {"nonce": "pipe名の乱数"}
    // }
    pub fn from_bytes(bytes: [u8; 16]) -> Self {
        Self(bytes)
    }
}

impl fmt::Debug for BootNonce {
    // {
    //   "責務": "値を出さずに型名だけを表示する",
    //   "処理": ["固定文字列を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("BootNonce(..)")
    }
}

// {
//   "責務": "2系統のpipeを区別する",
//   "フィールド": {"Control": "通常の要求と応答", "Stop": "停止専用"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Channel {
    Control,
    Stop,
}

// {
//   "責務": "nonceと系統からpipe名を作る",
//   "処理": ["\\\\.\\pipe\\Kadoka.<32桁hex>.<control|stop>を組み立てる"],
//   "引数": {"nonce": "起動ごとの乱数", "channel": "系統"},
//   "戻り値": {"name": "pipe名"}
// }
pub fn pipe_name(nonce: &BootNonce, channel: Channel) -> String {
    let hex: String = nonce.0.iter().map(|byte| format!("{byte:02x}")).collect();
    let suffix = match channel {
        Channel::Control => "control",
        Channel::Stop => "stop",
    };
    format!(r"\\.\pipe\Kadoka.{hex}.{suffix}")
}

// {
//   "責務": "両系統がそろった状態だけを表す。片方だけのCoreは作れない",
//   "フィールド": {"control": "通常系", "stop": "停止系。controlとbufferもeventも共有しない"}
// }
#[derive(Debug)]
pub struct PipePair {
    pub control: PipeChannel,
    pub stop: PipeChannel,
}

impl PipePair {
    // {
    //   "責務": "control用とstop用のpipeを作る",
    //   "処理": [
    //     "logon SIDとSYSTEMだけの明示DACLを作る",
    //     "control、stopの順に最初のinstanceとして作る",
    //     "どちらかが失敗したら作成済みもDropで閉じて失敗する"
    //   ],
    //   "引数": {"logon_sid": "接続を許すlogon session", "boot_nonce": "pipe名の乱数"},
    //   "戻り値": {"pair": "2系統。失敗はError"}
    // }
    pub fn bind(logon_sid: &LogonSid, boot_nonce: &BootNonce) -> Result<Self> {
        let descriptor = security_descriptor(logon_sid)?;
        let create = |channel| PipeChannel::create(&pipe_name(boot_nonce, channel), &descriptor);
        Ok(Self {
            control: create(Channel::Control)?,
            stop: create(Channel::Stop)?,
        })
    }
}

// {
//   "責務": "pipeのSecurity Descriptorを作る",
//   "処理": [
//     "保護DACLにlogon SIDとSYSTEMのCLIENT_ACCESSを入れる",
//     "OWNER RIGHTSをREAD_CONTROLにして所有者の暗黙のDACL変更権を外す"
//   ],
//   "引数": {"logon_sid": "検証済みのlogon SID"},
//   "戻り値": {"descriptor": "LocalFreeで解放されるdescriptor"}
// }
fn security_descriptor(logon_sid: &LogonSid) -> Result<LocalMemory> {
    let sddl = wide(&format!(
        "D:P(A;;{CLIENT_ACCESS:#x};;;{sid})(A;;{CLIENT_ACCESS:#x};;;SY)(A;;RC;;;OW)",
        sid = logon_sid.as_str()
    ));
    let mut descriptor: PSECURITY_DESCRIPTOR = null_mut();
    // SAFETY: sddlはNUL終端で呼出し中は生存し、出力先は有効なlocal変数。
    let converted = unsafe {
        ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl.as_ptr(),
            SDDL_REVISION_1,
            &mut descriptor,
            null_mut(),
        )
    };
    if converted == 0 {
        return Err(last_error("ConvertStringSecurityDescriptor"));
    }
    Ok(LocalMemory(descriptor))
}

// {
//   "責務": "文字列をNUL終端のUTF-16にする",
//   "処理": ["encodeして0を足す"],
//   "引数": {"text": "変換元"},
//   "戻り値": {"wide": "UTF-16列"}
// }
fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

// {
//   "責務": "別threadから待機を中断する。中断後のchannelは再利用できない",
//   "フィールド": {
//     "event": "channelと共有するmanual reset event。参照がある間は閉じない",
//     "pending": "このchannelで発行済みの非同期I/Oが完了待ちならtrue"
//   }
// }
#[derive(Clone, Debug)]
pub struct Canceller {
    event: Arc<OwnedHandle>,
    pending: Arc<AtomicBool>,
}

impl Canceller {
    // {
    //   "責務": "channelの待機と以後の操作をClosedにする",
    //   "処理": ["中断eventをsignalする"],
    //   "引数": {},
    //   "戻り値": {"result": "SetEventの成否"}
    // }
    pub fn cancel(&self) -> Result<()> {
        // SAFETY: eventはArcで生存している。
        if unsafe { SetEvent(self.event.as_raw_handle()) } == 0 {
            return Err(last_error("SetEvent"));
        }
        Ok(())
    }

    // {
    //   "責務": "発行済みの非同期I/Oが完了待ちかを返す。監視と中断経路の確認に使う",
    //   "処理": ["共有flagを読む"],
    //   "引数": {},
    //   "戻り値": {"pending": "完了待ちならtrue"}
    // }
    pub fn is_io_pending(&self) -> bool {
        self.pending.load(Ordering::SeqCst)
    }
}

// {
//   "責務": "期限に達するまで待つ。OSの待機がInstantより早く満了しても期限前にtimeoutを返さない",
//   "処理": ["残り時間をmsへ切り上げて待つ", "満了しても期限前なら待ち直す"],
//   "引数": {"deadline": "絶対期限", "now": "現在時刻を返す関数", "wait": "指定msだけ待つ関数"},
//   "戻り値": {"waited": "waitの最後の戻り値"}
// }
fn wait_until(
    deadline: Instant,
    mut now: impl FnMut() -> Instant,
    mut wait: impl FnMut(u32) -> u32,
) -> u32 {
    loop {
        let millis = deadline
            .saturating_duration_since(now())
            .as_nanos()
            .div_ceil(1_000_000)
            .min(u128::from(u32::MAX - 1)) as u32;
        let waited = wait(millis);
        if waited != WAIT_TIMEOUT || now() >= deadline {
            return waited;
        }
    }
}

// 1回の非同期I/Oが完了しなかった理由。
enum IoFail {
    Timeout,
    Cancelled,
    Os(u32),
}

// {
//   "責務": "1系統のserver側pipeと、そのI/O専用の資源を所有する",
//   "フィールド": {
//     "pipe": "唯一のinstance",
//     "io_event": "このchannelのOVERLAPPED完了event",
//     "cancel": "中断event",
//     "buffer": "読込専用の固定長buffer",
//     "connected": "acceptしたpeerがいるか",
//     "handshake_deadline": "認証前だけ持つ絶対期限"
//   }
// }
pub struct PipeChannel {
    pipe: OwnedHandle,
    io_event: OwnedHandle,
    cancel: Canceller,
    buffer: Box<[u8]>,
    connected: bool,
    handshake_deadline: Option<Instant>,
}

impl fmt::Debug for PipeChannel {
    // {
    //   "責務": "受信内容を出さずに状態だけを表示する",
    //   "処理": ["接続状態を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter
            .debug_struct("PipeChannel")
            .field("connected", &self.connected)
            .finish_non_exhaustive()
    }
}

// {
//   "責務": "manual reset eventを作る",
//   "処理": ["名前なし・非継承・未signalで作る"],
//   "引数": {},
//   "戻り値": {"event": "所有handle"}
// }
fn event() -> Result<OwnedHandle> {
    // SAFETY: 属性と名前はnullを許す。
    own(
        unsafe { CreateEventW(null(), 1, 0, null()) },
        "CreateEventW",
    )
}

impl PipeChannel {
    // {
    //   "責務": "1 instanceのlocal byte pipeを作る",
    //   "処理": ["最初のinstanceと遠隔拒否を指定して作る", "eventと固定bufferを確保する"],
    //   "引数": {"name": "pipe名", "descriptor": "明示DACL"},
    //   "戻り値": {"channel": "未接続のchannel。同名pipeがあれば失敗"}
    // }
    fn create(name: &str, descriptor: &LocalMemory) -> Result<Self> {
        let name = wide(name);
        let attributes = SECURITY_ATTRIBUTES {
            nLength: std::mem::size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: descriptor.0,
            bInheritHandle: 0,
        };
        // SAFETY: nameはNUL終端、attributesとdescriptorは呼出し中は生存する。
        let pipe = unsafe {
            CreateNamedPipeW(
                name.as_ptr(),
                PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | FILE_FLAG_FIRST_PIPE_INSTANCE,
                PIPE_MODE,
                1,
                BUFFER_BYTES as u32,
                BUFFER_BYTES as u32,
                0,
                &attributes,
            )
        };
        Ok(Self {
            pipe: own(pipe, "CreateNamedPipeW")?,
            io_event: event()?,
            cancel: Canceller {
                event: Arc::new(event()?),
                pending: Arc::new(AtomicBool::new(false)),
            },
            buffer: vec![0; BUFFER_BYTES].into_boxed_slice(),
            connected: false,
            handshake_deadline: None,
        })
    }

    // {
    //   "責務": "中断用のhandleを渡す",
    //   "処理": ["eventの共有参照を複製する"],
    //   "引数": {},
    //   "戻り値": {"canceller": "別threadへ渡せる中断器"}
    // }
    pub fn canceller(&self) -> Canceller {
        self.cancel.clone()
    }

    // {
    //   "責務": "1 peerの接続を待つ。接続中のpeerは差し替えない",
    //   "処理": ["ConnectNamedPipeを非同期で発行する", "接続前の接続済みも成功にする", "認証前の期限を開始する"],
    //   "引数": {"deadline": "待機の絶対期限"},
    //   "戻り値": {"result": "接続成功、またはTimeout/Closed/AlreadyConnected/Disconnected/Os"}
    // }
    pub fn accept(&mut self, deadline: Instant) -> Result<()> {
        self.check_cancelled()?;
        if self.connected {
            return Err(Error::AlreadyConnected);
        }
        let pipe = self.pipe.as_raw_handle();
        // SAFETY: overlappedはrun_ioが完了確認まで保持する。
        let outcome = self.run_io(deadline, |overlapped| unsafe {
            ConnectNamedPipe(pipe, overlapped)
        });
        match outcome {
            Ok(_) | Err(IoFail::Os(ERROR_PIPE_CONNECTED)) => {
                self.connected = true;
                self.handshake_deadline = Some(Instant::now() + HANDSHAKE_TIMEOUT);
                Ok(())
            }
            Err(failure) => {
                // 接続してすぐ閉じたclientが残るとlistenできないため、必ず切り離す。
                self.reset();
                Err(match failure {
                    IoFail::Timeout => Error::Timeout,
                    IoFail::Cancelled => Error::Closed,
                    IoFail::Os(ERROR_NO_DATA) => Error::Disconnected,
                    IoFail::Os(code) => Error::Os {
                        op: "ConnectNamedPipe",
                        code,
                    },
                })
            }
        }
    }

    // {
    //   "責務": "auth層が認証を終えた後に、認証前の期限を外す",
    //   "処理": ["接続中で期限内かを確認する", "期限超過は切断する"],
    //   "引数": {},
    //   "戻り値": {"result": "成功、またはNotConnected/Timeout/Closed"}
    // }
    pub fn handshake_complete(&mut self) -> Result<()> {
        self.check_usable()?;
        if self.handshake_expired() {
            self.reset();
            return Err(Error::Timeout);
        }
        self.handshake_deadline = None;
        Ok(())
    }

    // {
    //   "責務": "待たずに受信済みのbyte数を返す。1つのthreadで読込みと送信を交互にするために使う",
    //   "処理": ["PeekNamedPipeで調べる", "失敗は切断にする"],
    //   "引数": {},
    //   "戻り値": {"available": "受信済みのbyte数。切断や中断はError"}
    // }
    pub fn available(&mut self) -> Result<u32> {
        self.check_usable()?;
        let mut total = 0;
        // SAFETY: pipeは有効。bufferは渡さず、件数の出力先はlocal変数。
        let peeked = unsafe {
            PeekNamedPipe(
                self.pipe.as_raw_handle(),
                null_mut(),
                0,
                null_mut(),
                &mut total,
                null_mut(),
            )
        };
        if peeked == 0 {
            self.reset();
            return Err(Error::Disconnected);
        }
        Ok(total)
    }

    // {
    //   "責務": "streamから1frameを読み、codecで検査する",
    //   "処理": [
    //     "長さ4 byteだけを読み、本文を読む前に1..65536を確認する",
    //     "本文を固定bufferへちょうど読む",
    //     "stream位置が不明になる失敗は切断する"
    //   ],
    //   "引数": {"deadline": "frame全体の絶対期限"},
    //   "戻り値": {"envelope": "未認可のEnvelope。違反や失敗はError"}
    // }
    pub fn read_frame(&mut self, deadline: Instant) -> Result<Envelope> {
        self.check_usable()?;
        let deadline = self.capped(deadline);
        let mut filled = 0;
        let mut needed = HEADER_BYTES;
        loop {
            if filled == needed {
                if needed > HEADER_BYTES {
                    break;
                }
                let mut header = [0; HEADER_BYTES];
                header.copy_from_slice(&self.buffer[..HEADER_BYTES]);
                let length = u32::from_le_bytes(header) as usize;
                let rejected = match length {
                    0 => Some(protocol::Error::EmptyBody),
                    1..=MAX_BODY_BYTES => None,
                    _ => Some(protocol::Error::TooLarge),
                };
                if let Some(error) = rejected {
                    self.reset();
                    return Err(Error::Protocol(error));
                }
                needed += length;
                continue;
            }
            let failure = if Instant::now() >= deadline {
                IoFail::Timeout
            } else {
                match self.read_some(filled, needed, deadline) {
                    Ok(count) => {
                        filled += count;
                        continue;
                    }
                    Err(failure) => failure,
                }
            };
            return Err(self.read_failed(failure, filled));
        }
        decode_frame(&self.buffer[..needed]).map_err(|error| {
            self.reset();
            Error::Protocol(error)
        })
    }

    // {
    //   "責務": "1frameを書き切る",
    //   "処理": ["符号化する", "全byteを書くまで繰り返す", "失敗や期限切れは途中出力があり得るので切断する"],
    //   "引数": {"envelope": "送るmessage", "deadline": "frame全体の絶対期限"},
    //   "戻り値": {"result": "成功、またはError。peerの受信完了は保証しない"}
    // }
    pub fn write_frame(&mut self, envelope: &Envelope, deadline: Instant) -> Result<()> {
        self.check_usable()?;
        let frame = encode_frame(envelope).map_err(Error::Protocol)?;
        let deadline = self.capped(deadline);
        let mut sent = 0;
        while sent < frame.len() {
            let failure = if Instant::now() >= deadline {
                IoFail::Timeout
            } else {
                let pipe = self.pipe.as_raw_handle();
                let rest = &frame[sent..];
                // SAFETY: restとoverlappedはrun_ioが完了確認まで生存する。
                let outcome = self.run_io(deadline, |overlapped| unsafe {
                    WriteFile(
                        pipe,
                        rest.as_ptr(),
                        rest.len() as u32,
                        null_mut(),
                        overlapped,
                    )
                });
                match outcome {
                    Ok(count) => {
                        sent += count as usize;
                        continue;
                    }
                    Err(failure) => failure,
                }
            };
            self.reset();
            return Err(match failure {
                IoFail::Timeout => Error::Timeout,
                IoFail::Cancelled => Error::Closed,
                IoFail::Os(code) if peer_gone(code) => Error::Disconnected,
                IoFail::Os(code) => Error::Os {
                    op: "WriteFile",
                    code,
                },
            });
        }
        Ok(())
    }

    // {
    //   "責務": "接続中のclientをOSから調べる。認証の判定はしない",
    //   "処理": ["pipeからclient PIDを取る", "processとtokenのhandleとSIDを取得する"],
    //   "引数": {},
    //   "戻り値": {"peer": "peer情報。取得できなければError"}
    // }
    pub fn peer(&mut self) -> Result<PeerInfo> {
        self.check_usable()?;
        let mut process_id = 0;
        // SAFETY: pipeは有効で、出力先はlocal変数。
        let found =
            unsafe { GetNamedPipeClientProcessId(self.pipe.as_raw_handle(), &mut process_id) };
        if found == 0 {
            return Err(last_error("GetNamedPipeClientProcessId"));
        }
        PeerInfo::of(process_id)
    }

    // {
    //   "責務": "現在のpeerを切り離す。次のpeerは明示のacceptでだけ受ける",
    //   "処理": ["DisconnectNamedPipeを呼び状態を戻す"],
    //   "引数": {},
    //   "戻り値": []
    // }
    pub fn disconnect(&mut self) {
        self.reset();
    }

    // {
    //   "責務": "channelを閉じる。所有権を取るので使用中や二重closeはcompileできない",
    //   "処理": ["値をDropしてhandleを閉じる"],
    //   "引数": {},
    //   "戻り値": []
    // }
    pub fn close(self) {}

    // {
    //   "責務": "接続と認証前期限を破棄する",
    //   "処理": ["未読dataを捨てて切り離す"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn reset(&mut self) {
        // SAFETY: pipeは有効。未接続での失敗は結果に影響しないので戻り値を見ない。
        unsafe { DisconnectNamedPipe(self.pipe.as_raw_handle()) };
        self.connected = false;
        self.handshake_deadline = None;
    }

    // {
    //   "責務": "中断済みなら以後の操作を拒否する",
    //   "処理": ["中断eventを待たずに調べる", "signal済みや調査失敗は切断する"],
    //   "引数": {},
    //   "戻り値": {"result": "未中断なら成功、それ以外はClosed"}
    // }
    fn check_cancelled(&mut self) -> Result<()> {
        // SAFETY: eventはcancelが所有している。
        let state = unsafe { WaitForSingleObject(self.cancel.event.as_raw_handle(), 0) };
        if state == WAIT_TIMEOUT {
            return Ok(());
        }
        self.reset();
        Err(Error::Closed)
    }

    // {
    //   "責務": "読み書きできる状態かを確認する",
    //   "処理": ["中断と未接続を拒否する"],
    //   "引数": {},
    //   "戻り値": {"result": "成功、またはClosed/NotConnected"}
    // }
    fn check_usable(&mut self) -> Result<()> {
        self.check_cancelled()?;
        if self.connected {
            Ok(())
        } else {
            Err(Error::NotConnected)
        }
    }

    // {
    //   "責務": "認証前は呼び出し側の期限をhandshake期限で切り詰める",
    //   "処理": ["小さい方を選ぶ"],
    //   "引数": {"deadline": "呼び出し側の期限"},
    //   "戻り値": {"deadline": "有効な期限"}
    // }
    fn capped(&self, deadline: Instant) -> Instant {
        self.handshake_deadline
            .map_or(deadline, |limit| deadline.min(limit))
    }

    // {
    //   "責務": "認証前の期限を超えたかを返す",
    //   "処理": ["現在時刻と比べる"],
    //   "引数": {},
    //   "戻り値": {"expired": "超過ならtrue"}
    // }
    fn handshake_expired(&self) -> bool {
        self.handshake_deadline
            .is_some_and(|limit| Instant::now() >= limit)
    }

    // {
    //   "責務": "読込失敗を理由に変換し、必要なら切断する",
    //   "処理": [
    //     "frame境界の期限切れで認証済みなら接続を保つ",
    //     "途中の切断はPartialFrame、境界の切断はDisconnectedにする"
    //   ],
    //   "引数": {"failure": "I/Oの失敗", "filled": "このframeで読んだbyte数"},
    //   "戻り値": {"error": "呼び出し側へ返す理由"}
    // }
    fn read_failed(&mut self, failure: IoFail, filled: usize) -> Error {
        let error = match failure {
            IoFail::Timeout if filled == 0 && !self.handshake_expired() => return Error::Timeout,
            IoFail::Timeout => Error::Timeout,
            IoFail::Cancelled => Error::Closed,
            IoFail::Os(code) if peer_gone(code) && filled == 0 => Error::Disconnected,
            IoFail::Os(code) if peer_gone(code) => Error::PartialFrame,
            IoFail::Os(code) => Error::Os {
                op: "ReadFile",
                code,
            },
        };
        self.reset();
        error
    }

    // {
    //   "責務": "bufferの指定範囲へ届いた分を読む",
    //   "処理": ["非同期ReadFileを1回完了させる"],
    //   "引数": {"from": "開始位置", "to": "終了位置", "deadline": "絶対期限"},
    //   "戻り値": {"count": "読んだbyte数。失敗はIoFail"}
    // }
    fn read_some(
        &mut self,
        from: usize,
        to: usize,
        deadline: Instant,
    ) -> std::result::Result<usize, IoFail> {
        let pipe = self.pipe.as_raw_handle();
        let target = &mut self.buffer[from..to];
        let (pointer, length) = (target.as_mut_ptr(), target.len() as u32);
        // SAFETY: pointerはselfが所有するbuffer内で、完了確認まで他から触らない。
        let count = self.run_io(deadline, |overlapped| unsafe {
            ReadFile(pipe, pointer, length, null_mut(), overlapped)
        })?;
        Ok(count as usize)
    }

    // {
    //   "責務": "非同期I/Oを発行し、完了を確認してから戻る",
    //   "処理": [
    //     "OVERLAPPEDをlocalに作って発行する",
    //     "完了、中断、期限のいずれかを待つ",
    //     "中断と期限切れはCancelIoExの後に完了を待つ",
    //     "期限切れと競合して完了したbyteは捨てずに返す"
    //   ],
    //   "引数": {"deadline": "絶対期限", "start": "overlappedを受けてI/Oを発行する関数"},
    //   "戻り値": {"count": "転送byte数。失敗はIoFail"}
    // }
    fn run_io(
        &self,
        deadline: Instant,
        start: impl FnOnce(*mut OVERLAPPED) -> i32,
    ) -> std::result::Result<u32, IoFail> {
        // SAFETY: OVERLAPPEDは整数とhandleだけの構造体で、全0が初期値。
        let mut overlapped: OVERLAPPED = unsafe { std::mem::zeroed() };
        overlapped.hEvent = self.io_event.as_raw_handle();
        let overlapped_pointer: *mut OVERLAPPED = &mut overlapped;
        // 発行から完了確認まではpanicし得る処理を置かない。
        if start(overlapped_pointer) == 0 {
            // SAFETY: 直前の発行APIのerrorを読むだけ。
            let code = unsafe { GetLastError() };
            if code != ERROR_IO_PENDING {
                return Err(IoFail::Os(code));
            }
            self.cancel.pending.store(true, Ordering::SeqCst);
        }
        // 中断を先頭に置き、同時にsignalされた場合は中断を優先する。
        let pipe = self.pipe.as_raw_handle();
        let handles = [
            self.cancel.event.as_raw_handle(),
            self.io_event.as_raw_handle(),
        ];
        let waited = wait_until(deadline, Instant::now, |millis| {
            // SAFETY: 2つのeventは呼出し中PipeChannelが所有している。
            unsafe { WaitForMultipleObjects(2, handles.as_ptr(), 0, millis) }
        });
        if waited != WAIT_OBJECT_0 + 1 {
            // 中断前に完了していた場合の失敗は無視し、下の完了待ちで結果を確定する。
            // SAFETY: このthreadが発行したoverlappedだけを中断する。
            unsafe { CancelIoEx(pipe, overlapped_pointer) };
        }
        let mut count = 0;
        // SAFETY: bWait=TRUEで完了まで戻らないため、overlappedとbufferはI/Oより長生きする。
        let finished = unsafe { GetOverlappedResult(pipe, overlapped_pointer, &mut count, 1) };
        let code = if finished == 0 {
            // SAFETY: 直前のAPIのerrorを読むだけ。
            unsafe { GetLastError() }
        } else {
            0
        };
        self.cancel.pending.store(false, Ordering::SeqCst);
        match waited {
            WAIT_OBJECT_0 => Err(IoFail::Cancelled),
            _ if finished != 0 => Ok(count),
            WAIT_TIMEOUT => Err(IoFail::Timeout),
            _ => Err(IoFail::Os(code)),
        }
    }
}

// {
//   "責務": "相手が閉じたことを示すerrorかを返す",
//   "処理": ["切断系のcodeと照合する"],
//   "引数": {"code": "Win32 error"},
//   "戻り値": {"gone": "切断ならtrue"}
// }
fn peer_gone(code: u32) -> bool {
    matches!(
        code,
        ERROR_BROKEN_PIPE | ERROR_NO_DATA | ERROR_PIPE_NOT_CONNECTED
    )
}

// {
//   "責務": "OSから得たpeerの情報。これだけでは認証成功ではない",
//   "フィールド": {
//     "process_id": "pipeが報告したPID",
//     "process": "問い合わせ権限のprocess handle",
//     "token": "TOKEN_QUERYのtoken handle",
//     "user_sid": "tokenのuser SID",
//     "logon_sid": "tokenのlogon SID。無ければNone"
//   }
// }
#[derive(Debug)]
pub struct PeerInfo {
    pub process_id: u32,
    pub process: OwnedHandle,
    pub token: OwnedHandle,
    pub user_sid: String,
    pub logon_sid: Option<LogonSid>,
}

impl PeerInfo {
    // {
    //   "責務": "PIDのprocessとtokenを調べる",
    //   "処理": ["問い合わせ権限でprocessを開く", "tokenからSIDを読む"],
    //   "引数": {"process_id": "pipeが報告したPID"},
    //   "戻り値": {"peer": "peer情報。開けなければError"}
    // }
    fn of(process_id: u32) -> Result<Self> {
        // SAFETY: 引数は値だけ。戻り値はownが検査して所有する。
        let process = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, process_id) };
        let process = own(process, "OpenProcess")?;
        let token = open_token(process.as_raw_handle())?;
        let buffer = token_information(&token, TokenUser)?;
        // SAFETY: bufferはTokenUserの結果で、u64配列なので整列している。
        let user = unsafe { &*buffer.as_ptr().cast::<TOKEN_USER>() };
        Ok(Self {
            process_id,
            user_sid: sid_text(user.User.Sid)?,
            logon_sid: logon_sid(&token)?,
            process,
            token,
        })
    }
}

// {
//   "責務": "client側から接続先serverの情報をOSに問い合わせる",
//   "処理": ["pipeからserver PIDを取る", "processとtokenを調べる"],
//   "引数": {"pipe": "開いたclient側pipe handle"},
//   "戻り値": {"peer": "server processの情報"}
// }
pub fn server_peer(pipe: BorrowedHandle<'_>) -> Result<PeerInfo> {
    let mut process_id = 0;
    // SAFETY: handleは借用中は有効。pipeでなければAPIが失敗する。
    let found = unsafe { GetNamedPipeServerProcessId(pipe.as_raw_handle(), &mut process_id) };
    if found == 0 {
        return Err(last_error("GetNamedPipeServerProcessId"));
    }
    PeerInfo::of(process_id)
}

// {
//   "責務": "processのtokenを問い合わせ用に開く",
//   "処理": ["OpenProcessTokenを呼ぶ"],
//   "引数": {"process": "有効なprocess handle"},
//   "戻り値": {"token": "所有handle"}
// }
fn open_token(process: *mut c_void) -> Result<OwnedHandle> {
    let mut token = null_mut();
    // SAFETY: processは呼び出し元が保持する有効なhandle、出力先はlocal変数。
    if unsafe { OpenProcessToken(process, TOKEN_QUERY, &mut token) } == 0 {
        return Err(last_error("OpenProcessToken"));
    }
    own(token, "OpenProcessToken")
}

// {
//   "責務": "token情報を整列したbufferへ読む",
//   "処理": ["必要長を問い合わせる", "確保して読む"],
//   "引数": {"token": "TOKEN_QUERY付きtoken", "class": "情報の種類"},
//   "戻り値": {"buffer": "u64境界のbuffer"}
// }
fn token_information(token: &OwnedHandle, class: TOKEN_INFORMATION_CLASS) -> Result<Vec<u64>> {
    let mut length = 0;
    // SAFETY: 長さ0の問い合わせはbufferを参照しない。
    unsafe { GetTokenInformation(token.as_raw_handle(), class, null_mut(), 0, &mut length) };
    if length == 0 {
        return Err(last_error("GetTokenInformation"));
    }
    let mut buffer = vec![0_u64; (length as usize).div_ceil(8)];
    // SAFETY: bufferはlength byte以上を持つ。
    let read = unsafe {
        GetTokenInformation(
            token.as_raw_handle(),
            class,
            buffer.as_mut_ptr().cast(),
            length,
            &mut length,
        )
    };
    if read == 0 {
        return Err(last_error("GetTokenInformation"));
    }
    Ok(buffer)
}

// {
//   "責務": "tokenのlogon SIDを読む",
//   "処理": ["TokenLogonSidの先頭を文字列にする"],
//   "引数": {"token": "TOKEN_QUERY付きtoken"},
//   "戻り値": {"sid": "logon SID。tokenに無ければNone"}
// }
fn logon_sid(token: &OwnedHandle) -> Result<Option<LogonSid>> {
    let buffer = token_information(token, TokenLogonSid)?;
    // SAFETY: bufferはTokenLogonSidの結果（TOKEN_GROUPS）で整列している。
    let groups = unsafe { &*buffer.as_ptr().cast::<TOKEN_GROUPS>() };
    if groups.GroupCount == 0 {
        return Ok(None);
    }
    LogonSid::parse(&sid_text(groups.Groups[0].Sid)?).map(Some)
}

// {
//   "責務": "SIDを文字列にする",
//   "処理": ["ConvertSidToStringSidWの結果を複写して解放する"],
//   "引数": {"sid": "生存しているtoken buffer内のSID"},
//   "戻り値": {"text": "SID文字列"}
// }
fn sid_text(sid: PSID) -> Result<String> {
    let mut pointer: *mut u16 = null_mut();
    // SAFETY: sidは呼び出し元のbufferが生存中、出力先はlocal変数。
    if unsafe { ConvertSidToStringSidW(sid, &mut pointer) } == 0 {
        return Err(last_error("ConvertSidToStringSidW"));
    }
    let _memory = LocalMemory(pointer.cast());
    let mut length = 0;
    // SAFETY: 出力はNUL終端なので、終端までは読める。
    while unsafe { *pointer.add(length) } != 0 {
        length += 1;
    }
    // SAFETY: 直前に数えたlength文字はすべて初期化済み。
    let units = unsafe { std::slice::from_raw_parts(pointer, length) };
    Ok(String::from_utf16_lossy(units))
}

#[cfg(test)]
mod tests {
    use super::*;

    // {
    //   "責務": "OSの待機が早く満了しても期限まで待ち直すことを確認する",
    //   "処理": ["偽の時計と早く満了する待機を渡す", "期限到達後にだけtimeoutが返ることを確認する"],
    //   "引数": {},
    //   "戻り値": []
    // }
    #[test]
    fn early_wait_expiry_is_retried_until_the_deadline() {
        let start = Instant::now();
        let deadline = start + Duration::from_millis(100);
        let clock = std::cell::Cell::new(start);
        let mut waits = Vec::new();
        let waited = wait_until(
            deadline,
            || clock.get(),
            |millis| {
                waits.push(millis);
                // 1回目は15ms早く満了する。
                let short = if waits.len() == 1 { 15 } else { 0 };
                clock.set(clock.get() + Duration::from_millis(u64::from(millis - short)));
                WAIT_TIMEOUT
            },
        );
        assert_eq!(waited, WAIT_TIMEOUT);
        assert!(clock.get() >= deadline);
        assert_eq!(waits, [100, 15]);
    }
}
