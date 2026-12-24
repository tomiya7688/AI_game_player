//! role別・channel別の相互認証と、認証後の認可です（Issue #698）。
//!
//! 認証できた相手でも入力の許可にはなりません。開始と停止の条件は`runtime_state`が判定します。
//! 秘密はlog、`Debug`表示、errorへ出しません。
//! 設計: `doc/design/issue-698-ipc-auth.md`。

use std::collections::VecDeque;
use std::fmt;
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

use hmac::{Hmac, KeyInit, Mac};
use sha2::Sha256;

use crate::protocol::{
    AuthOk, BudgetMs, Challenge, Channel, Envelope, Hex32, Hex64, Message, Role, U64Text, WireId,
    WorkerResult,
};
use crate::runtime_state::{AuthorizedCommand, Command, CoreTick};

/// handshake全体の期限。開始からこの時間以上は失敗にします。
pub const HANDSHAKE_BUDGET: Duration = Duration::from_secs(2);
/// 認証待ちの合計上限。系統ごとには1件です。
pub const MAX_PENDING: usize = 2;
/// 記録するclient nonceの数。
pub const NONCE_HISTORY: usize = 32;
/// MAC transcriptのbyte数。
pub const TRANSCRIPT_BYTES: usize = 145;

const LABEL: &[u8] = b"kadoka-ipc/v1\0";

type HmacSha256 = Hmac<Sha256>;

// {
//   "責務": "認証と認可の拒否理由を表す。秘密、nonce、本文は持たない",
//   "フィールド": {"variant": "固定の理由"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AuthError {
    InvalidKeys,
    Entropy,
    Transport,
    Timeout,
    UnexpectedMessage,
    HeaderMismatch,
    UnknownRole,
    ChannelNotAllowed,
    JoinNotAllowed,
    UnknownSession,
    PeerMismatch,
    PendingFull,
    ChannelBusy,
    ReplayedNonce,
    UnknownHandshake,
    BadMac,
    Revoked,
    NotAllowed,
    StaleSequence,
    Poisoned,
}

impl fmt::Display for AuthError {
    // {
    //   "責務": "理由名だけを表示する",
    //   "処理": ["variant名を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "ipc_auth: {self:?}")
    }
}

impl std::error::Error for AuthError {}

// {
//   "責務": "期限判定に使う時計を注入する",
//   "フィールド": {}
// }
pub trait Clock {
    // {
    //   "責務": "現在時刻を返す",
    //   "処理": ["実装ごとの時計を読む"],
    //   "引数": {},
    //   "戻り値": {"now": "単調時刻"}
    // }
    fn now(&self) -> Instant;
}

// {
//   "責務": "OSの単調時計を使う",
//   "フィールド": {}
// }
#[derive(Clone, Copy, Debug, Default)]
pub struct SystemClock;

impl Clock for SystemClock {
    // {
    //   "責務": "現在の単調時刻を返す",
    //   "処理": ["Instant::nowを呼ぶ"],
    //   "引数": {},
    //   "戻り値": {"now": "単調時刻"}
    // }
    fn now(&self) -> Instant {
        Instant::now()
    }
}

// {
//   "責務": "sessionとnonceの乱数源を注入する",
//   "フィールド": {}
// }
pub trait Entropy {
    // {
    //   "責務": "bufferを乱数で埋める",
    //   "処理": ["乱数源から読む"],
    //   "引数": {"buffer": "出力先"},
    //   "戻り値": {"result": "取得できなければEntropy"}
    // }
    fn fill(&mut self, buffer: &mut [u8]) -> Result<(), AuthError>;
}

// {
//   "責務": "OSのCSPRNGを使う",
//   "フィールド": {}
// }
#[derive(Clone, Copy, Debug, Default)]
pub struct OsEntropy;

impl Entropy for OsEntropy {
    // {
    //   "責務": "OSの乱数でbufferを埋める",
    //   "処理": ["getrandomを呼ぶ", "失敗は他の乱数へ代替しない"],
    //   "引数": {"buffer": "出力先"},
    //   "戻り値": {"result": "取得できなければEntropy"}
    // }
    fn fill(&mut self, buffer: &mut [u8]) -> Result<(), AuthError> {
        getrandom::fill(buffer).map_err(|_| AuthError::Entropy)
    }
}

// {
//   "責務": "HMACの32 byteの秘密を持つ。複製と直列化を提供せず、値を表示しない",
//   "フィールド": {"0": "秘密"}
// }
pub struct Secret([u8; 32]);

impl Secret {
    // {
    //   "責務": "bytesを秘密にする",
    //   "処理": ["値を包む"],
    //   "引数": {"bytes": "32 byteの鍵"},
    //   "戻り値": {"secret": "秘密"}
    // }
    pub fn new(bytes: [u8; 32]) -> Self {
        Self(bytes)
    }

    // {
    //   "責務": "受け渡しrecordの符号化とMAC計算にだけ値を貸す",
    //   "処理": ["内部値を参照する"],
    //   "引数": {},
    //   "戻り値": {"bytes": "秘密"}
    // }
    pub(crate) fn expose(&self) -> &[u8; 32] {
        &self.0
    }
}

impl fmt::Debug for Secret {
    // {
    //   "責務": "値を出さずに型名だけを表示する",
    //   "処理": ["固定文字列を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("Secret(..)")
    }
}

// {
//   "責務": "OSから確認した相手processを表す",
//   "フィールド": {
//     "process_id": "PID",
//     "create_time": "processの生成時刻（FILETIME）",
//     "logon_sid": "tokenのlogon SID",
//     "handle": "PIDの再利用を防ぐprocess handle（Windowsだけ）"
//   }
// }
#[derive(Debug)]
pub struct PeerProcess {
    process_id: u32,
    create_time: u64,
    logon_sid: String,
    #[cfg(windows)]
    handle: Option<std::os::windows::io::OwnedHandle>,
}

impl PeerProcess {
    // {
    //   "責務": "確認した値から相手processを作る",
    //   "処理": ["値を保持する。handleは持たない"],
    //   "引数": {"process_id": "PID", "create_time": "生成時刻", "logon_sid": "logon SID"},
    //   "戻り値": {"peer": "相手process"}
    // }
    pub fn new(process_id: u32, create_time: u64, logon_sid: impl Into<String>) -> Self {
        Self {
            process_id,
            create_time,
            logon_sid: logon_sid.into(),
            #[cfg(windows)]
            handle: None,
        }
    }

    // {
    //   "責務": "process handleの所有権を持たせる",
    //   "処理": ["handleを保持する"],
    //   "引数": {"handle": "このprocessのhandle"},
    //   "戻り値": {"peer": "handleを持つ相手process"}
    // }
    #[cfg(windows)]
    pub fn with_handle(mut self, handle: std::os::windows::io::OwnedHandle) -> Self {
        self.handle = Some(handle);
        self
    }

    // {
    //   "責務": "PIDを返す",
    //   "処理": ["内部値を返す"],
    //   "引数": {},
    //   "戻り値": {"process_id": "PID"}
    // }
    pub fn process_id(&self) -> u32 {
        self.process_id
    }

    // {
    //   "責務": "生成時刻を返す",
    //   "処理": ["内部値を返す"],
    //   "引数": {},
    //   "戻り値": {"create_time": "FILETIME"}
    // }
    pub fn create_time(&self) -> u64 {
        self.create_time
    }

    // {
    //   "責務": "logon SIDを返す",
    //   "処理": ["内部値を返す"],
    //   "引数": {},
    //   "戻り値": {"logon_sid": "SID文字列"}
    // }
    pub fn logon_sid(&self) -> &str {
        &self.logon_sid
    }

    // {
    //   "責務": "同じprocessかを比べる",
    //   "処理": ["PID、生成時刻、logon SIDをすべて比べる"],
    //   "引数": {"other": "比較対象"},
    //   "戻り値": {"same": "すべて一致すればtrue"}
    // }
    fn same(&self, other: &Self) -> bool {
        self.process_id == other.process_id
            && self.create_time == other.create_time
            && self.logon_sid == other.logon_sid
    }
}

// {
//   "責務": "鍵が使える系統を表す",
//   "フィールド": {"control": "control系", "stop": "停止系"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Channels {
    pub control: bool,
    pub stop: bool,
}

impl Channels {
    // {
    //   "責務": "指定の系統を含むかを返す",
    //   "処理": ["対応するflagを読む"],
    //   "引数": {"channel": "系統"},
    //   "戻り値": {"allowed": "使えればtrue"}
    // }
    fn contains(self, channel: Channel) -> bool {
        match channel {
            Channel::Control => self.control,
            Channel::Stop => self.stop,
        }
    }
}

// {
//   "責務": "bootstrapで受け取った1つのroleの鍵と、許す相手を表す",
//   "フィールド": {
//     "role": "role", "key_id": "鍵の識別子", "secret": "秘密",
//     "channels": "使える系統", "expected": "正規の相手process"
//   }
// }
#[derive(Debug)]
pub struct PeerKey {
    pub role: Role,
    pub key_id: [u8; 16],
    pub secret: Secret,
    pub channels: Channels,
    pub expected: PeerProcess,
}

// {
//   "責務": "MACが束縛する値の組",
//   "フィールド": {
//     "boot": "Core起動ID", "key_id": "鍵の識別子", "session": "割り当てたsession",
//     "role": "role", "channel": "系統", "join": "参加先session",
//     "client_nonce": "clientの乱数", "server_nonce": "serverの乱数"
//   }
// }
#[derive(Clone, Copy)]
pub struct Binding {
    pub boot: [u8; 16],
    pub key_id: [u8; 16],
    pub session: [u8; 16],
    pub role: Role,
    pub channel: Channel,
    pub join: Option<[u8; 16]>,
    pub client_nonce: [u8; 32],
    pub server_nonce: [u8; 32],
}

impl Binding {
    // {
    //   "責務": "固定順のMAC transcriptを作る",
    //   "処理": ["labelと各値を生のbyte列で連結する", "joinが無ければ0と16個の0にする"],
    //   "引数": {},
    //   "戻り値": {"transcript": "145 byte"}
    // }
    pub fn transcript(&self) -> [u8; TRANSCRIPT_BYTES] {
        let role = match self.role {
            Role::Control => 1,
            Role::WorkerResult => 2,
        };
        let channel = match self.channel {
            Channel::Control => 1,
            Channel::Stop => 2,
        };
        let parts: [&[u8]; 10] = [
            LABEL,
            &self.boot,
            &self.key_id,
            &self.session,
            &[role],
            &[channel],
            &[u8::from(self.join.is_some())],
            &self.join.unwrap_or_default(),
            &self.client_nonce,
            &self.server_nonce,
        ];
        let mut transcript = [0; TRANSCRIPT_BYTES];
        let mut offset = 0;
        for part in parts {
            transcript[offset..offset + part.len()].copy_from_slice(part);
            offset += part.len();
        }
        transcript
    }
}

// {
//   "責務": "MACの向きを表す",
//   "フィールド": {"Server": "CHALLENGEに載せる側", "Client": "AUTHに載せる側"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    Server,
    Client,
}

// {
//   "責務": "向きとtranscriptを入れたHMACを作る",
//   "処理": ["向きのlabel、0x00、transcriptを順に入れる"],
//   "引数": {"secret": "鍵", "side": "向き", "binding": "束縛する値"},
//   "戻り値": {"hmac": "確定前のHMAC"}
// }
fn keyed(secret: &Secret, side: Side, binding: &Binding) -> HmacSha256 {
    let label: &[u8] = match side {
        Side::Server => b"server\0",
        Side::Client => b"client\0",
    };
    let mut hmac =
        HmacSha256::new_from_slice(secret.expose()).expect("HMAC accepts any key length");
    hmac.update(label);
    hmac.update(&binding.transcript());
    hmac
}

// {
//   "責務": "指定した向きのMACを計算する",
//   "処理": ["HMAC-SHA256を確定する"],
//   "引数": {"secret": "鍵", "side": "向き", "binding": "束縛する値"},
//   "戻り値": {"mac": "32 byte"}
// }
pub fn mac(secret: &Secret, side: Side, binding: &Binding) -> [u8; 32] {
    keyed(secret, side, binding).finalize().into_bytes().into()
}

// {
//   "責務": "受け取ったMACを定数時間で検証する",
//   "処理": ["hmacのverify_sliceで比べる"],
//   "引数": {"secret": "鍵", "side": "送信側の向き", "binding": "束縛する値", "received": "受信MAC"},
//   "戻り値": {"valid": "一致すればtrue"}
// }
pub fn verify_mac(secret: &Secret, side: Side, binding: &Binding, received: &[u8; 32]) -> bool {
    keyed(secret, side, binding).verify_slice(received).is_ok()
}

// {
//   "責務": "byte列をlowercase hexにする",
//   "処理": ["各byteを2桁で書く"],
//   "引数": {"bytes": "変換元"},
//   "戻り値": {"text": "hex文字列"}
// }
pub fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

// {
//   "責務": "型検査済みのhexを固定長のbytesにする",
//   "処理": ["2文字ずつ読む", "長さや文字が違えばHeaderMismatch"],
//   "引数": {"text": "lowercase hex"},
//   "戻り値": {"bytes": "N byte"}
// }
pub fn from_hex<const N: usize>(text: &str) -> Result<[u8; N], AuthError> {
    let mut bytes = [0; N];
    if text.len() != N * 2 || !text.is_ascii() {
        return Err(AuthError::HeaderMismatch);
    }
    for (index, byte) in bytes.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[index * 2..index * 2 + 2], 16)
            .map_err(|_| AuthError::HeaderMismatch)?;
    }
    Ok(bytes)
}

// {
//   "責務": "bytesをwireの32桁hex型にする",
//   "処理": ["hexにして型検査する"],
//   "引数": {"bytes": "16 byte"},
//   "戻り値": {"value": "Hex32"}
// }
fn hex32(bytes: &[u8; 16]) -> Result<Hex32, AuthError> {
    Hex32::try_from(to_hex(bytes)).map_err(|_| AuthError::HeaderMismatch)
}

// {
//   "責務": "bytesをwireの64桁hex型にする",
//   "処理": ["hexにして型検査する"],
//   "引数": {"bytes": "32 byte"},
//   "戻り値": {"value": "Hex64"}
// }
fn hex64(bytes: &[u8; 32]) -> Result<Hex64, AuthError> {
    Hex64::try_from(to_hex(bytes)).map_err(|_| AuthError::HeaderMismatch)
}

// {
//   "責務": "認証待ちのhandshakeを指す番号。AUTHの検査で1回だけ消費する",
//   "フィールド": {"0": "IpcAuthority内の連番"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct HandshakeId(u64);

// {
//   "責務": "CHALLENGEを返してAUTHを待つ状態",
//   "フィールド": {
//     "id": "番号", "key": "鍵の位置", "binding": "MACが束縛する値",
//     "peer": "相手process", "deadline": "この時刻で失効", "correlation_id": "応答に使う対応ID"
//   }
// }
struct Pending {
    id: HandshakeId,
    key: usize,
    binding: Binding,
    peer: PeerProcess,
    deadline: Instant,
    correlation_id: WireId,
}

// {
//   "責務": "認証済みで有効な接続の記録",
//   "フィールド": {"id": "接続番号", "key": "鍵の位置", "channel": "系統", "session": "session"}
// }
struct Active {
    id: HandshakeId,
    key: usize,
    channel: Channel,
    session: [u8; 16],
}

// {
//   "責務": "認証を通過した接続。このmoduleだけが作り、複製できない",
//   "フィールド": {
//     "id": "接続番号", "role": "role", "channel": "系統", "boot_id": "Core起動ID",
//     "session_id": "session", "process": "相手process", "last_sequence": "受信済みの最大連番"
//   }
// }
#[derive(Debug)]
pub struct AuthenticatedPeer {
    id: HandshakeId,
    role: Role,
    channel: Channel,
    boot_id: Hex32,
    session_id: Hex32,
    process: PeerProcess,
    last_sequence: u64,
}

impl AuthenticatedPeer {
    // {
    //   "責務": "認証したroleを返す",
    //   "処理": ["内部値を返す"],
    //   "引数": {},
    //   "戻り値": {"role": "role"}
    // }
    pub fn role(&self) -> Role {
        self.role
    }

    // {
    //   "責務": "認証した系統を返す",
    //   "処理": ["内部値を返す"],
    //   "引数": {},
    //   "戻り値": {"channel": "系統"}
    // }
    pub fn channel(&self) -> Channel {
        self.channel
    }

    // {
    //   "責務": "Core起動IDを返す",
    //   "処理": ["内部値を参照する"],
    //   "引数": {},
    //   "戻り値": {"boot_id": "ID"}
    // }
    pub fn boot_id(&self) -> &Hex32 {
        &self.boot_id
    }

    // {
    //   "責務": "session IDを返す",
    //   "処理": ["内部値を参照する"],
    //   "引数": {},
    //   "戻り値": {"session_id": "ID"}
    // }
    pub fn session_id(&self) -> &Hex32 {
        &self.session_id
    }

    // {
    //   "責務": "認証した相手processを返す",
    //   "処理": ["内部値を参照する"],
    //   "引数": {},
    //   "戻り値": {"process": "相手process"}
    // }
    pub fn process(&self) -> &PeerProcess {
        &self.process
    }

    // {
    //   "責務": "受信済みの最大連番を返す",
    //   "処理": ["内部値を返す"],
    //   "引数": {},
    //   "戻り値": {"sequence": "handshake直後は2"}
    // }
    pub fn last_sequence(&self) -> u64 {
        self.last_sequence
    }
}

// {
//   "責務": "認可したmessageを表す",
//   "フィールド": {
//     "Command": "状態機械へ渡す命令", "Query": "状態を変えない要求", "WorkerResult": "workerの結果"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Authorized {
    Command(AuthorizedCommand),
    Query(Message),
    WorkerResult(WorkerResult),
}

// {
//   "責務": "切断の影響を表す。呼び出し側は停止をlatchする",
//   "フィールド": {
//     "role": "切断した相手のrole", "channel": "切断した系統", "session_id": "対象session",
//     "session_revoked": "sessionが失効した"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Disconnected {
    pub role: Role,
    pub channel: Channel,
    pub session_id: Hex32,
    pub session_revoked: bool,
}

// {
//   "責務": "接続をまたぐ認証の状態を持つ",
//   "フィールド": {
//     "boot": "Core起動ID", "keys": "roleごとの鍵", "entropy": "乱数源",
//     "pending": "認証待ち", "active": "有効な接続",
//     "nonces": "直近のclient nonce", "issued": "発行した番号"
//   }
// }
pub struct IpcAuthority<E = OsEntropy> {
    boot: [u8; 16],
    keys: Vec<PeerKey>,
    entropy: E,
    pending: Vec<Pending>,
    active: Vec<Active>,
    nonces: VecDeque<[u8; 32]>,
    issued: u64,
}

impl<E> fmt::Debug for IpcAuthority<E> {
    // {
    //   "責務": "鍵やnonceを出さずに件数だけを表示する",
    //   "処理": ["認証待ちと有効な接続の数を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter
            .debug_struct("IpcAuthority")
            .field("pending", &self.pending.len())
            .field("active", &self.active.len())
            .finish_non_exhaustive()
    }
}

impl<E: Entropy> IpcAuthority<E> {
    // {
    //   "責務": "bootstrapの鍵から認証の状態を作る",
    //   "処理": [
    //     "鍵が1件か2件で、role、鍵ID、秘密が重複しないことを確認する",
    //     "RESULTはcontrol系だけを許す"
    //   ],
    //   "引数": {"boot": "Core起動ID", "keys": "roleごとの鍵", "entropy": "乱数源"},
    //   "戻り値": {"authority": "状態。不正な組はInvalidKeys"}
    // }
    pub fn new(boot: [u8; 16], keys: Vec<PeerKey>, entropy: E) -> Result<Self, AuthError> {
        let distinct = match keys.as_slice() {
            [_] => true,
            // 秘密の比較は起動時の設定検査で、相手からの入力は関与しない。
            [a, b] => {
                a.role != b.role && a.key_id != b.key_id && a.secret.expose() != b.secret.expose()
            }
            _ => false,
        };
        let channels_ok = keys.iter().all(|key| match key.role {
            Role::Control => key.channels.control || key.channels.stop,
            Role::WorkerResult => key.channels.control && !key.channels.stop,
        });
        if !(distinct && channels_ok) {
            return Err(AuthError::InvalidKeys);
        }
        Ok(Self {
            boot,
            keys,
            entropy,
            pending: Vec::new(),
            active: Vec::new(),
            nonces: VecDeque::new(),
            issued: 0,
        })
    }

    // {
    //   "責務": "HELLOを検査してCHALLENGEを作る",
    //   "処理": [
    //     "期限、role、系統、相手process、headerを検査する",
    //     "joinの組み合わせと認証待ち・接続の上限を検査する",
    //     "sessionとnonceを乱数から作り、認証待ちにする"
    //   ],
    //   "引数": {
    //     "channel": "実際に接続した系統", "peer": "OSから確認した相手", "hello": "受信したHELLO",
    //     "deadline": "handshake全体の期限", "now": "現在時刻"
    //   },
    //   "戻り値": {"challenge": "番号と送るCHALLENGE。拒否は理由"}
    // }
    pub fn begin(
        &mut self,
        channel: Channel,
        peer: PeerProcess,
        hello: &Envelope,
        deadline: Instant,
        now: Instant,
    ) -> Result<(HandshakeId, Envelope), AuthError> {
        self.pending.retain(|pending| now < pending.deadline);
        if now >= deadline {
            return Err(AuthError::Timeout);
        }
        let Message::Hello(request) = &hello.message else {
            return Err(AuthError::UnexpectedMessage);
        };
        if hello.sequence.0 != 1 {
            return Err(AuthError::UnexpectedMessage);
        }
        let index = self
            .keys
            .iter()
            .position(|key| key.role == request.role)
            .ok_or(AuthError::UnknownRole)?;
        let key = &self.keys[index];
        if request.channel != channel || !key.channels.contains(channel) {
            return Err(AuthError::ChannelNotAllowed);
        }
        if !key.expected.same(&peer) {
            return Err(AuthError::PeerMismatch);
        }
        let join = match &request.join_session_id {
            Some(id) => Some(from_hex::<16>(id.as_str())?),
            None => None,
        };
        let boot_id = hex32(&self.boot)?;
        if hello.boot_id.as_ref().is_some_and(|id| *id != boot_id)
            || hello
                .session_id
                .as_ref()
                .is_some_and(|id| Some(id) != request.join_session_id.as_ref())
        {
            return Err(AuthError::HeaderMismatch);
        }
        match (request.role, channel, join) {
            (_, Channel::Control, None) => {}
            (Role::Control, Channel::Stop, Some(session)) => {
                self.joinable(index, &session, &peer)?;
            }
            _ => return Err(AuthError::JoinNotAllowed),
        }
        if self.busy(index, channel) {
            return Err(AuthError::ChannelBusy);
        }
        if self.pending.len() >= MAX_PENDING
            || self.pending.iter().any(|p| p.binding.channel == channel)
        {
            return Err(AuthError::PendingFull);
        }
        let client_nonce = from_hex::<32>(request.client_nonce.as_str())?;
        if self.nonces.contains(&client_nonce) {
            return Err(AuthError::ReplayedNonce);
        }
        let session = match join {
            Some(session) => session,
            None => {
                let mut session = [0; 16];
                self.entropy.fill(&mut session)?;
                session
            }
        };
        let mut server_nonce = [0; 32];
        self.entropy.fill(&mut server_nonce)?;
        let binding = Binding {
            boot: self.boot,
            key_id: self.keys[index].key_id,
            session,
            role: request.role,
            channel,
            join,
            client_nonce,
            server_nonce,
        };
        let challenge = Message::Challenge(Challenge {
            server_nonce: hex64(&server_nonce)?,
            key_id: hex32(&binding.key_id)?,
            server_mac: hex64(&mac(&self.keys[index].secret, Side::Server, &binding))?,
        });
        let envelope = reply(challenge, &binding, 1, hello.correlation_id.clone())?;
        self.issued = self.issued.checked_add(1).ok_or(AuthError::PendingFull)?;
        let id = HandshakeId(self.issued);
        if self.nonces.len() >= NONCE_HISTORY {
            self.nonces.pop_front();
        }
        self.nonces.push_back(client_nonce);
        self.pending.push(Pending {
            id,
            key: index,
            binding,
            peer,
            deadline,
            correlation_id: hello.correlation_id.clone(),
        });
        Ok((id, envelope))
    }

    // {
    //   "責務": "AUTHを検査して接続を有効にする",
    //   "処理": [
    //     "認証待ちを先に取り出し、成否にかかわらずchallengeを使い切る",
    //     "期限、header、MACを検査する",
    //     "参加先と系統の空きを確認し直してactiveにする"
    //   ],
    //   "引数": {"id": "beginの番号", "auth": "受信したAUTH", "now": "現在時刻"},
    //   "戻り値": {"peer": "認証済みの相手と送るAUTH_OK。拒否は理由"}
    // }
    pub fn finish(
        &mut self,
        id: HandshakeId,
        auth: &Envelope,
        now: Instant,
    ) -> Result<(AuthenticatedPeer, Envelope), AuthError> {
        let position = self
            .pending
            .iter()
            .position(|pending| pending.id == id)
            .ok_or(AuthError::UnknownHandshake)?;
        let pending = self.pending.swap_remove(position);
        if now >= pending.deadline {
            return Err(AuthError::Timeout);
        }
        let Message::Auth(proof) = &auth.message else {
            return Err(AuthError::UnexpectedMessage);
        };
        if auth.sequence.0 != 2 {
            return Err(AuthError::UnexpectedMessage);
        }
        let binding = pending.binding;
        let boot_id = hex32(&binding.boot)?;
        let session_id = hex32(&binding.session)?;
        if auth.boot_id.as_ref() != Some(&boot_id) || auth.session_id.as_ref() != Some(&session_id)
        {
            return Err(AuthError::HeaderMismatch);
        }
        let received = from_hex::<32>(proof.client_mac.as_str())?;
        let secret = &self.keys[pending.key].secret;
        if !verify_mac(secret, Side::Client, &binding, &received) {
            return Err(AuthError::BadMac);
        }
        if binding.join.is_some() {
            self.joinable(pending.key, &binding.session, &pending.peer)?;
        }
        if self.busy(pending.key, binding.channel) {
            return Err(AuthError::ChannelBusy);
        }
        let ok = Message::AuthOk(AuthOk {
            role: binding.role,
            channel: binding.channel,
        });
        let envelope = reply(ok, &binding, 2, pending.correlation_id)?;
        self.active.push(Active {
            id,
            key: pending.key,
            channel: binding.channel,
            session: binding.session,
        });
        let peer = AuthenticatedPeer {
            id,
            role: binding.role,
            channel: binding.channel,
            boot_id,
            session_id,
            process: pending.peer,
            last_sequence: 2,
        };
        Ok((peer, envelope))
    }

    // {
    //   "責務": "認証待ちを捨てる",
    //   "処理": ["該当する仮sessionを消す"],
    //   "引数": {"id": "beginの番号"},
    //   "戻り値": []
    // }
    pub fn abort(&mut self, id: HandshakeId) {
        self.pending.retain(|pending| pending.id != id);
    }

    // {
    //   "責務": "認証済みの接続から届いたmessageを認可する",
    //   "処理": [
    //     "接続が有効で、bootとsessionが一致することを確認する",
    //     "roleと系統の許可表を確認する",
    //     "STOP以外は連番の増加を要求する",
    //     "命令には受信時刻からの親期限を付ける"
    //   ],
    //   "引数": {"peer": "認証済みの相手", "envelope": "受信message", "now": "Core時刻"},
    //   "戻り値": {"authorized": "認可結果。拒否は理由"}
    // }
    pub fn authorize(
        &mut self,
        peer: &mut AuthenticatedPeer,
        envelope: &Envelope,
        now: CoreTick,
    ) -> Result<Authorized, AuthError> {
        if !self.active.iter().any(|active| active.id == peer.id) {
            return Err(AuthError::Revoked);
        }
        if envelope.boot_id.as_ref() != Some(&peer.boot_id)
            || envelope.session_id.as_ref() != Some(&peer.session_id)
        {
            return Err(AuthError::HeaderMismatch);
        }
        let message = &envelope.message;
        let allowed = match (peer.role, peer.channel) {
            (Role::Control, Channel::Control) => matches!(
                message,
                Message::GetStatus(_)
                    | Message::SubscribeStatus(_)
                    | Message::Ping(_)
                    | Message::RequestTicket(_)
                    | Message::RequestStart(_)
                    | Message::RequestRearm(_)
            ),
            (Role::Control, Channel::Stop) => {
                matches!(message, Message::RequestStop(_) | Message::Ping(_))
            }
            (Role::WorkerResult, Channel::Control) => {
                matches!(message, Message::WorkerResult(_) | Message::Ping(_))
            }
            (Role::WorkerResult, Channel::Stop) => false,
        };
        if !allowed {
            return Err(AuthError::NotAllowed);
        }
        let sequence = envelope.sequence.0;
        // STOPは古い連番でも拒否しない。停止は何回受けても安全側になる。
        if !matches!(message, Message::RequestStop(_)) && sequence <= peer.last_sequence {
            return Err(AuthError::StaleSequence);
        }
        peer.last_sequence = peer.last_sequence.max(sequence);
        if let Message::WorkerResult(result) = message {
            return Ok(Authorized::WorkerResult(result.clone()));
        }
        let Ok(command) = Command::from_message(message) else {
            return Ok(Authorized::Query(message.clone()));
        };
        Ok(Authorized::Command(AuthorizedCommand {
            role: peer.role,
            channel: peer.channel,
            boot_id: peer.boot_id.clone(),
            session_id: peer.session_id.clone(),
            run_generation: envelope.run_generation.0,
            sequence,
            correlation_id: envelope.correlation_id.clone(),
            parent_expires: Some(CoreTick(
                now.0.saturating_add(envelope.deadline_budget_ms.get()),
            )),
            command,
        }))
    }

    // {
    //   "責務": "切断した接続を失効させる",
    //   "処理": [
    //     "該当する接続を消す",
    //     "CONTROLのcontrol系なら同じsessionの停止系も消す"
    //   ],
    //   "引数": {"peer": "切断した相手。以後は使えない"},
    //   "戻り値": {"disconnected": "CONTROLで現在のsessionなら呼び出し側がset_channel(false)へ渡す内容"}
    // }
    pub fn disconnect(&mut self, peer: AuthenticatedPeer) -> Disconnected {
        let present = self.active.iter().any(|active| active.id == peer.id);
        let revoke_session = present && peer.channel == Channel::Control;
        if revoke_session {
            let session = self
                .active
                .iter()
                .find(|active| active.id == peer.id)
                .map(|active| active.session);
            self.active.retain(|active| Some(active.session) != session);
        } else {
            self.active.retain(|active| active.id != peer.id);
        }
        Disconnected {
            role: peer.role,
            channel: peer.channel,
            session_id: peer.session_id,
            session_revoked: revoke_session,
        }
    }

    // {
    //   "責務": "停止系が参加できるsessionかを確認する",
    //   "処理": ["同じ鍵のcontrol系がそのsessionで有効かを調べる", "相手は鍵の正規processに限る"],
    //   "引数": {"key": "鍵の位置", "session": "参加先", "peer": "相手"},
    //   "戻り値": {"result": "不可なら理由"}
    // }
    fn joinable(
        &self,
        key: usize,
        session: &[u8; 16],
        peer: &PeerProcess,
    ) -> Result<(), AuthError> {
        let found = self.active.iter().any(|active| {
            active.key == key && active.channel == Channel::Control && active.session == *session
        });
        if !found {
            Err(AuthError::UnknownSession)
        } else if !self.keys[key].expected.same(peer) {
            Err(AuthError::PeerMismatch)
        } else {
            Ok(())
        }
    }

    // {
    //   "責務": "同じ鍵と系統の接続が有効かを返す",
    //   "処理": ["activeを調べる"],
    //   "引数": {"key": "鍵の位置", "channel": "系統"},
    //   "戻り値": {"busy": "有効ならtrue"}
    // }
    fn busy(&self, key: usize, channel: Channel) -> bool {
        self.active
            .iter()
            .any(|active| active.key == key && active.channel == channel)
    }
}

// {
//   "責務": "handshakeの応答Envelopeを作る",
//   "処理": ["bootとsessionをheaderへ入れ、世代は0にする"],
//   "引数": {"message": "応答", "binding": "boot・session", "sequence": "1か2", "correlation_id": "対応ID"},
//   "戻り値": {"envelope": "送るEnvelope"}
// }
fn reply(
    message: Message,
    binding: &Binding,
    sequence: u64,
    correlation_id: WireId,
) -> Result<Envelope, AuthError> {
    let budget = HANDSHAKE_BUDGET.as_millis() as u64;
    Ok(Envelope {
        message,
        boot_id: Some(hex32(&binding.boot)?),
        session_id: Some(hex32(&binding.session)?),
        run_generation: U64Text(0),
        source_generation: U64Text(0),
        action_generation: U64Text(0),
        sequence: U64Text(sequence),
        correlation_id,
        deadline_budget_ms: BudgetMs::try_from(budget).map_err(|_| AuthError::HeaderMismatch)?,
    })
}

// {
//   "責務": "認証が使う接続の操作",
//   "フィールド": {}
// }
pub trait Connection {
    // {
    //   "責務": "この接続の系統を返す",
    //   "処理": ["pipeの系統を返す"],
    //   "引数": {},
    //   "戻り値": {"channel": "系統"}
    // }
    fn channel(&self) -> Channel;

    // {
    //   "責務": "OSから相手processを確認する",
    //   "処理": ["PID、生成時刻、logonを調べる"],
    //   "引数": {},
    //   "戻り値": {"peer": "相手process。確認できなければ理由"}
    // }
    fn peer(&mut self) -> Result<PeerProcess, AuthError>;

    // {
    //   "責務": "1 messageを期限内に読む",
    //   "処理": ["transportから読む"],
    //   "引数": {"deadline": "絶対期限"},
    //   "戻り値": {"envelope": "未認可のEnvelope"}
    // }
    fn read_frame(&mut self, deadline: Instant) -> Result<Envelope, AuthError>;

    // {
    //   "責務": "1 messageを期限内に書く",
    //   "処理": ["transportへ書く"],
    //   "引数": {"envelope": "送るmessage", "deadline": "絶対期限"},
    //   "戻り値": {"result": "成否"}
    // }
    fn write_frame(&mut self, envelope: &Envelope, deadline: Instant) -> Result<(), AuthError>;

    // {
    //   "責務": "認証前の期限を外す",
    //   "処理": ["transportへ通知する"],
    //   "引数": {},
    //   "戻り値": {"result": "成否"}
    // }
    fn handshake_complete(&mut self) -> Result<(), AuthError>;

    // {
    //   "責務": "接続を切る",
    //   "処理": ["相手を切り離す"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn close(&mut self);
}

// {
//   "責務": "共有状態のlockを取る",
//   "処理": ["poisonは認証の拒否にする"],
//   "引数": {"authority": "共有状態"},
//   "戻り値": {"guard": "lock"}
// }
fn lock<E>(
    authority: &Mutex<IpcAuthority<E>>,
) -> Result<MutexGuard<'_, IpcAuthority<E>>, AuthError> {
    authority.lock().map_err(|_| AuthError::Poisoned)
}

// {
//   "責務": "1接続のhandshakeを行い、認証済みの相手だけを返す",
//   "処理": [
//     "全体で2秒の期限を固定する",
//     "HELLO、CHALLENGE、AUTH、AUTH_OKを順に交換する",
//     "lockはI/O中に持たず、片方の系統の停滞が他方を塞がない",
//     "失敗は仮sessionを捨てて接続を切る"
//   ],
//   "引数": {"connection": "accept済みの接続", "authority": "共有状態", "clock": "時計"},
//   "戻り値": {"peer": "認証済みの相手。失敗は理由"}
// }
pub fn authenticate<C: Connection, E: Entropy>(
    connection: &mut C,
    authority: &Mutex<IpcAuthority<E>>,
    clock: &impl Clock,
) -> Result<AuthenticatedPeer, AuthError> {
    let result = handshake(connection, authority, clock);
    if result.is_err() {
        connection.close();
    }
    result
}

// {
//   "責務": "handshakeの本体",
//   "処理": ["beginとfinishの間でI/Oを行い、各段の失敗を後片付けする"],
//   "引数": {"connection": "接続", "authority": "共有状態", "clock": "時計"},
//   "戻り値": {"peer": "認証済みの相手。失敗は理由"}
// }
fn handshake<C: Connection, E: Entropy>(
    connection: &mut C,
    authority: &Mutex<IpcAuthority<E>>,
    clock: &impl Clock,
) -> Result<AuthenticatedPeer, AuthError> {
    let deadline = clock.now() + HANDSHAKE_BUDGET;
    let process = connection.peer()?;
    let hello = connection.read_frame(deadline)?;
    let channel = connection.channel();
    let (id, challenge) =
        lock(authority)?.begin(channel, process, &hello, deadline, clock.now())?;
    let auth = connection
        .write_frame(&challenge, deadline)
        .and_then(|()| connection.read_frame(deadline));
    let auth = match auth {
        Ok(auth) => auth,
        Err(error) => {
            lock(authority)?.abort(id);
            return Err(error);
        }
    };
    let (peer, ok) = lock(authority)?.finish(id, &auth, clock.now())?;
    let sent = connection
        .write_frame(&ok, deadline)
        .and_then(|()| connection.handshake_complete());
    if let Err(error) = sent {
        lock(authority)?.disconnect(peer);
        return Err(error);
    }
    Ok(peer)
}

// {
//   "責務": "Named Pipeの1系統を認証の接続にする",
//   "フィールド": {"pipe": "accept済みのpipe", "channel": "そのpipeの系統"}
// }
#[cfg(windows)]
#[derive(Debug)]
pub struct PipeConnection<'a> {
    pipe: &'a mut crate::ipc_windows::PipeChannel,
    channel: Channel,
}

#[cfg(windows)]
impl<'a> PipeConnection<'a> {
    // {
    //   "責務": "control系のpipeを包む",
    //   "処理": ["系統をcontrolに固定する"],
    //   "引数": {"pair": "2系統"},
    //   "戻り値": {"connection": "接続"}
    // }
    pub fn control(pipe: &'a mut crate::ipc_windows::PipeChannel) -> Self {
        Self {
            pipe,
            channel: Channel::Control,
        }
    }

    // {
    //   "責務": "停止系のpipeを包む",
    //   "処理": ["系統をstopに固定する"],
    //   "引数": {"pipe": "停止系のpipe"},
    //   "戻り値": {"connection": "接続"}
    // }
    pub fn stop(pipe: &'a mut crate::ipc_windows::PipeChannel) -> Self {
        Self {
            pipe,
            channel: Channel::Stop,
        }
    }
}

// {
//   "責務": "transportの失敗を認証の理由にする",
//   "処理": ["期限切れはTimeout、他はTransportにする"],
//   "引数": {"error": "pipeの失敗"},
//   "戻り値": {"error": "認証の理由"}
// }
#[cfg(windows)]
fn transport(error: crate::ipc_windows::Error) -> AuthError {
    match error {
        crate::ipc_windows::Error::Timeout => AuthError::Timeout,
        _ => AuthError::Transport,
    }
}

#[cfg(windows)]
impl Connection for PipeConnection<'_> {
    // {
    //   "責務": "系統を返す",
    //   "処理": ["作成時の値を返す"],
    //   "引数": {},
    //   "戻り値": {"channel": "系統"}
    // }
    fn channel(&self) -> Channel {
        self.channel
    }

    // {
    //   "責務": "pipeの相手をOSに問い合わせる",
    //   "処理": [
    //     "PeerInfoのprocess handleから生成時刻を読む",
    //     "logon SIDが無ければ拒否する"
    //   ],
    //   "引数": {},
    //   "戻り値": {"peer": "handleを持つ相手process"}
    // }
    fn peer(&mut self) -> Result<PeerProcess, AuthError> {
        use std::os::windows::io::AsHandle;

        let info = self.pipe.peer().map_err(transport)?;
        let create_time = crate::bootstrap::process_create_time(info.process.as_handle())
            .map_err(|_| AuthError::PeerMismatch)?;
        let logon = info.logon_sid.ok_or(AuthError::PeerMismatch)?;
        Ok(
            PeerProcess::new(info.process_id, create_time, logon.as_str())
                .with_handle(info.process),
        )
    }

    // {
    //   "責務": "pipeから1 messageを読む",
    //   "処理": ["read_frameを呼ぶ"],
    //   "引数": {"deadline": "絶対期限"},
    //   "戻り値": {"envelope": "未認可のEnvelope"}
    // }
    fn read_frame(&mut self, deadline: Instant) -> Result<Envelope, AuthError> {
        self.pipe.read_frame(deadline).map_err(transport)
    }

    // {
    //   "責務": "pipeへ1 messageを書く",
    //   "処理": ["write_frameを呼ぶ"],
    //   "引数": {"envelope": "送るmessage", "deadline": "絶対期限"},
    //   "戻り値": {"result": "成否"}
    // }
    fn write_frame(&mut self, envelope: &Envelope, deadline: Instant) -> Result<(), AuthError> {
        self.pipe.write_frame(envelope, deadline).map_err(transport)
    }

    // {
    //   "責務": "pipeの認証前期限を外す",
    //   "処理": ["handshake_completeを呼ぶ"],
    //   "引数": {},
    //   "戻り値": {"result": "成否"}
    // }
    fn handshake_complete(&mut self) -> Result<(), AuthError> {
        self.pipe.handshake_complete().map_err(transport)
    }

    // {
    //   "責務": "pipeの相手を切り離す",
    //   "処理": ["disconnectを呼ぶ"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn close(&mut self) {
        self.pipe.disconnect();
    }
}
