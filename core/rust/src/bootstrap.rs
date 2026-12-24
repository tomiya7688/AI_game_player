//! launcherからCoreへ鍵を渡す非公開bootstrapです（Issue #698）。
//!
//! recordは匿名pipeだけを通し、argv、環境変数、disk、logへ出しません。
//! 起動引数に出すのはhandle番号だけです。
//! 設計: `doc/design/issue-698-ipc-auth.md`。

use std::fmt;

use crate::ipc_auth::{Channels, Secret};
use crate::protocol::Role;

#[cfg(windows)]
#[allow(unsafe_code)]
mod windows;

#[cfg(windows)]
pub use windows::{launch, process_create_time, receive, Bootstrap, LaunchKey, LaunchedCore};

/// 起動引数でhandle番号を示す名前。値は次の引数です。
pub const HANDLE_ARGUMENT: &str = "--bootstrap-handle";
pub const VERSION: u8 = 1;
pub const MAX_RECORDS: usize = 2;
pub const HEADER_BYTES: usize = 6;
pub const RECORD_BYTES: usize = 82;
/// 読込みを打ち切る上限。
pub const MAX_BYTES: usize = HEADER_BYTES + MAX_RECORDS * RECORD_BYTES;

const MAGIC: &[u8; 4] = b"KDBS";

// {
//   "責務": "bootstrapの失敗理由を表す。秘密は持たない",
//   "フィールド": {"Format": "recordの形式違反", "Handle": "handleの種別や相手の不一致", "Os": "失敗したAPIとcode"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    Format,
    Handle,
    Os { op: &'static str, code: u32 },
}

impl fmt::Display for Error {
    // {
    //   "責務": "理由名だけを表示する",
    //   "処理": ["variant名を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "bootstrap: {self:?}")
    }
}

impl std::error::Error for Error {}

// {
//   "責務": "pipeで渡す1件のrecord",
//   "フィールド": {
//     "boot": "Core起動ID", "key_id": "鍵の識別子", "role": "role", "channels": "使える系統",
//     "secret": "秘密", "peer_handle": "継承した相手handleの番号", "peer_create_time": "相手の生成時刻"
//   }
// }
#[derive(Debug)]
pub struct Record {
    pub boot: [u8; 16],
    pub key_id: [u8; 16],
    pub role: Role,
    pub channels: Channels,
    pub secret: Secret,
    pub peer_handle: u64,
    pub peer_create_time: u64,
}

// {
//   "責務": "recordをpipeへ書くbytesにする。戻り値は秘密を含むので保存や表示をしない",
//   "処理": ["magic、版、件数の後に固定長recordを並べる"],
//   "引数": {"records": "1件か2件"},
//   "戻り値": {"bytes": "符号化結果。件数が範囲外ならFormat"}
// }
pub fn encode(records: &[Record]) -> Result<Vec<u8>, Error> {
    if !(1..=MAX_RECORDS).contains(&records.len()) {
        return Err(Error::Format);
    }
    let mut bytes = Vec::with_capacity(MAX_BYTES);
    bytes.extend_from_slice(MAGIC);
    bytes.extend_from_slice(&[VERSION, records.len() as u8]);
    for record in records {
        bytes.extend_from_slice(&record.boot);
        bytes.extend_from_slice(&record.key_id);
        bytes.push(match record.role {
            Role::Control => 1,
            Role::WorkerResult => 2,
        });
        bytes.push(u8::from(record.channels.control) | u8::from(record.channels.stop) << 1);
        bytes.extend_from_slice(record.secret.expose());
        bytes.extend_from_slice(&record.peer_handle.to_le_bytes());
        bytes.extend_from_slice(&record.peer_create_time.to_le_bytes());
    }
    Ok(bytes)
}

// {
//   "責務": "固定長を切り出して残りを進める",
//   "処理": ["先頭N byteを取り出す"],
//   "引数": {"rest": "未読の範囲"},
//   "戻り値": {"bytes": "N byte。不足はFormat"}
// }
fn take<const N: usize>(rest: &mut &[u8]) -> Result<[u8; N], Error> {
    let (head, tail) = rest.split_first_chunk::<N>().ok_or(Error::Format)?;
    *rest = tail;
    Ok(*head)
}

// {
//   "責務": "受け取ったbytes全体を厳密に復号する",
//   "処理": [
//     "magic、版、件数と全長の一致を確認する",
//     "未知のrole・系統、bootの不一致、role・鍵ID・handleの重複を拒否する"
//   ],
//   "引数": {"bytes": "EOFまで読んだ内容"},
//   "戻り値": {"records": "record。違反はFormat"}
// }
pub fn parse(bytes: &[u8]) -> Result<Vec<Record>, Error> {
    let mut rest = bytes;
    let magic = take::<4>(&mut rest)?;
    let [version, count] = take::<2>(&mut rest)?;
    let count = usize::from(count);
    if &magic != MAGIC
        || version != VERSION
        || !(1..=MAX_RECORDS).contains(&count)
        || rest.len() != count * RECORD_BYTES
    {
        return Err(Error::Format);
    }
    let mut records: Vec<Record> = Vec::with_capacity(count);
    for _ in 0..count {
        let boot = take::<16>(&mut rest)?;
        let key_id = take::<16>(&mut rest)?;
        let [role, mask] = take::<2>(&mut rest)?;
        let role = match role {
            1 => Role::Control,
            2 => Role::WorkerResult,
            _ => return Err(Error::Format),
        };
        let channels = Channels {
            control: mask & 1 != 0,
            stop: mask & 2 != 0,
        };
        if mask == 0 || mask > 3 || (role == Role::WorkerResult && mask != 1) {
            return Err(Error::Format);
        }
        let record = Record {
            boot,
            key_id,
            role,
            channels,
            secret: Secret::new(take::<32>(&mut rest)?),
            peer_handle: u64::from_le_bytes(take::<8>(&mut rest)?),
            peer_create_time: u64::from_le_bytes(take::<8>(&mut rest)?),
        };
        let clash = records.iter().any(|other| {
            other.boot != record.boot
                || other.role == record.role
                || other.key_id == record.key_id
                || other.peer_handle == record.peer_handle
        });
        if clash {
            return Err(Error::Format);
        }
        records.push(record);
    }
    Ok(records)
}
