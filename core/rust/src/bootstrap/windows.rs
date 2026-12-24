//! bootstrapのWin32部分です。匿名pipeとhandle一覧による継承だけを扱います。

#![deny(clippy::undocumented_unsafe_blocks)]

use std::ffi::{c_void, OsStr, OsString};
use std::fs::File;
use std::io::{Read, Write};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::{AsHandle, AsRawHandle, BorrowedHandle, FromRawHandle, OwnedHandle};
use std::ptr::{null, null_mut};

use windows_sys::Win32::Foundation::{
    DuplicateHandle, GetLastError, SetHandleInformation, DUPLICATE_SAME_ACCESS, FILETIME,
    HANDLE_FLAG_INHERIT, WAIT_OBJECT_0, WAIT_TIMEOUT,
};
use windows_sys::Win32::Storage::FileSystem::{GetFileType, FILE_TYPE_PIPE};
use windows_sys::Win32::System::Pipes::CreatePipe;
use windows_sys::Win32::System::Threading::{
    CreateProcessW, DeleteProcThreadAttributeList, GetCurrentProcess, GetExitCodeProcess,
    GetProcessId, GetProcessTimes, InitializeProcThreadAttributeList, TerminateProcess,
    UpdateProcThreadAttribute, WaitForSingleObject, EXTENDED_STARTUPINFO_PRESENT,
    LPPROC_THREAD_ATTRIBUTE_LIST, PROCESS_INFORMATION, PROCESS_QUERY_LIMITED_INFORMATION,
    PROC_THREAD_ATTRIBUTE_HANDLE_LIST, STARTF_USESTDHANDLES, STARTUPINFOEXW,
};

use super::{encode, parse, Error, Record, HANDLE_ARGUMENT, MAX_BYTES};
use crate::ipc_auth::{Channels, PeerKey, PeerProcess, Secret};
use crate::ipc_windows::LogonSid;
use crate::protocol::Role;

// PROCESS_QUERY_LIMITED_INFORMATIONに終了待ちのSYNCHRONIZEを足した権利。
const PEER_ACCESS: u32 = PROCESS_QUERY_LIMITED_INFORMATION | 0x0010_0000;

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
//   "責務": "processの生成時刻を読む",
//   "処理": ["GetProcessTimesを呼び、FILETIMEをu64にする"],
//   "引数": {"process": "問い合わせ権限のあるprocess handle"},
//   "戻り値": {"create_time": "FILETIME"}
// }
pub fn process_create_time(process: BorrowedHandle<'_>) -> Result<u64, Error> {
    let zero = FILETIME {
        dwLowDateTime: 0,
        dwHighDateTime: 0,
    };
    let (mut created, mut exited, mut kernel, mut user) = (zero, zero, zero, zero);
    // SAFETY: handleは借用中は有効で、出力先はlocal変数。
    let ok = unsafe {
        GetProcessTimes(
            process.as_raw_handle(),
            &mut created,
            &mut exited,
            &mut kernel,
            &mut user,
        )
    };
    if ok == 0 {
        return Err(last_error("GetProcessTimes"));
    }
    Ok(u64::from(created.dwHighDateTime) << 32 | u64::from(created.dwLowDateTime))
}

// {
//   "責務": "Coreが受け取ったbootstrap",
//   "フィールド": {"boot": "Core起動ID", "keys": "roleごとの鍵と相手"}
// }
#[derive(Debug)]
pub struct Bootstrap {
    pub boot: [u8; 16],
    pub keys: Vec<PeerKey>,
}

// {
//   "責務": "継承したpipeからrecordを読み、鍵と相手を確定する",
//   "処理": [
//     "pipeであることを確認して所有し、非継承にする",
//     "EOFまで上限付きで読んで閉じる",
//     "相手handleを所有し、生成時刻がrecordと一致することを確認する",
//     "相手のlogonは自分のlogonを要求する"
//   ],
//   "引数": {"handle": "起動引数で通知されたpipeの番号"},
//   "戻り値": {"bootstrap": "鍵。不足や不一致はErrorで、権限は作らない"}
// }
/// # Safety
/// `handle`と、recordが指すprocess handleは、親からこのprocessへ継承されたもので、
/// このprocessの他の所有者がいないこと。呼び出しは起動時の1回だけにします。
pub unsafe fn receive(handle: u64) -> Result<Bootstrap, Error> {
    let raw = handle as usize as *mut c_void;
    // SAFETY: GetFileTypeは無効な番号でも失敗を返すだけ。
    if unsafe { GetFileType(raw) } != FILE_TYPE_PIPE {
        return Err(Error::Handle);
    }
    // SAFETY: 呼び出し元の条件により、このhandleの所有者は他にない。
    let pipe = unsafe { OwnedHandle::from_raw_handle(raw) };
    keep_private(&pipe)?;
    let mut bytes = Vec::with_capacity(MAX_BYTES + 1);
    File::from(pipe)
        .take(MAX_BYTES as u64 + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| Error::Format)?;
    let records = parse(&bytes)?;
    let boot = records.first().ok_or(Error::Format)?.boot;
    // 先に全handleを所有し、途中の失敗でも閉じられるようにする。
    let mut owned = Vec::with_capacity(records.len());
    for record in records {
        let raw = record.peer_handle as usize as *mut c_void;
        // SAFETY: GetProcessIdはprocess handle以外では0を返す。
        let process_id = unsafe { GetProcessId(raw) };
        if process_id == 0 {
            return Err(Error::Handle);
        }
        // SAFETY: process handleと確認済みで、呼び出し元の条件により他の所有者はない。
        let process = unsafe { OwnedHandle::from_raw_handle(raw) };
        owned.push((record, process_id, process));
    }
    let logon = LogonSid::current().map_err(|_| Error::Handle)?;
    let mut keys = Vec::with_capacity(owned.len());
    for (record, process_id, process) in owned {
        keep_private(&process)?;
        if process_create_time(process.as_handle())? != record.peer_create_time {
            return Err(Error::Handle);
        }
        keys.push(PeerKey {
            role: record.role,
            key_id: record.key_id,
            secret: record.secret,
            channels: record.channels,
            expected: PeerProcess::new(process_id, record.peer_create_time, logon.as_str())
                .with_handle(process),
        });
    }
    Ok(Bootstrap { boot, keys })
}

// {
//   "責務": "受け取ったhandleをさらに子へ継承させない",
//   "処理": ["継承flagを外す"],
//   "引数": {"handle": "所有handle"},
//   "戻り値": {"result": "失敗はError::Os"}
// }
fn keep_private(handle: &OwnedHandle) -> Result<(), Error> {
    // SAFETY: handleは所有中で有効。
    if unsafe { SetHandleInformation(handle.as_raw_handle(), HANDLE_FLAG_INHERIT, 0) } == 0 {
        return Err(last_error("SetHandleInformation"));
    }
    Ok(())
}

// {
//   "責務": "継承可能な複製を作る",
//   "処理": ["DuplicateHandleを呼ぶ"],
//   "引数": {"source": "複製元", "access": "権利。0なら同じ権利"},
//   "戻り値": {"copy": "継承可能なhandle"}
// }
fn inheritable(source: BorrowedHandle<'_>, access: u32) -> Result<OwnedHandle, Error> {
    let options = if access == 0 {
        DUPLICATE_SAME_ACCESS
    } else {
        0
    };
    let mut copy = null_mut();
    // SAFETY: GetCurrentProcessは疑似handleで、sourceは借用中は有効。
    let ok = unsafe {
        DuplicateHandle(
            GetCurrentProcess(),
            source.as_raw_handle(),
            GetCurrentProcess(),
            &mut copy,
            access,
            1,
            options,
        )
    };
    if ok == 0 {
        return Err(last_error("DuplicateHandle"));
    }
    // SAFETY: 直前に作った複製で、他に所有者はいない。
    Ok(unsafe { OwnedHandle::from_raw_handle(copy) })
}

// {
//   "責務": "launcherが子へ渡す1件の鍵",
//   "フィールド": {
//     "key_id": "鍵の識別子", "role": "role", "channels": "使える系統",
//     "secret": "秘密", "peer": "正規の相手processのhandle"
//   }
// }
#[derive(Debug)]
pub struct LaunchKey<'a> {
    pub key_id: [u8; 16],
    pub role: Role,
    pub channels: Channels,
    pub secret: Secret,
    pub peer: BorrowedHandle<'a>,
}

// {
//   "責務": "起動した子processを持つ",
//   "フィールド": {"process": "子のprocess handle", "process_id": "PID"}
// }
#[derive(Debug)]
pub struct LaunchedCore {
    process: OwnedHandle,
    process_id: u32,
}

impl LaunchedCore {
    // {
    //   "責務": "子のPIDを返す",
    //   "処理": ["内部値を返す"],
    //   "引数": {},
    //   "戻り値": {"process_id": "PID"}
    // }
    pub fn process_id(&self) -> u32 {
        self.process_id
    }

    // {
    //   "責務": "子の終了を期限付きで待つ",
    //   "処理": ["WaitForSingleObjectの後に終了codeを読む"],
    //   "引数": {"millis": "待つms"},
    //   "戻り値": {"code": "終了code。期限内に終わらなければNone"}
    // }
    pub fn wait(&self, millis: u32) -> Result<Option<u32>, Error> {
        // SAFETY: processは所有中で有効。
        match unsafe { WaitForSingleObject(self.process.as_raw_handle(), millis) } {
            WAIT_OBJECT_0 => {}
            WAIT_TIMEOUT => return Ok(None),
            _ => return Err(last_error("WaitForSingleObject")),
        }
        let mut code = 0;
        // SAFETY: processは所有中で、出力先はlocal変数。
        if unsafe { GetExitCodeProcess(self.process.as_raw_handle(), &mut code) } == 0 {
            return Err(last_error("GetExitCodeProcess"));
        }
        Ok(Some(code))
    }

    // {
    //   "責務": "起動した子を強制終了する",
    //   "処理": ["TerminateProcessを呼ぶ"],
    //   "引数": {},
    //   "戻り値": {"result": "失敗はError::Os"}
    // }
    pub fn terminate(&self) -> Result<(), Error> {
        // SAFETY: processは作成時の全権handleで、所有中。
        if unsafe { TerminateProcess(self.process.as_raw_handle(), 1) } == 0 {
            return Err(last_error("TerminateProcess"));
        }
        Ok(())
    }
}

// {
//   "責務": "1引数をMSVCの規則で引用する",
//   "処理": ["引用符の直前と末尾のbackslashを2倍にする", "引用符をescapeし、NULは拒否する"],
//   "引数": {"line": "追加先", "argument": "引数"},
//   "戻り値": {"result": "NULを含めばFormat"}
// }
fn quote(line: &mut Vec<u16>, argument: &OsStr) -> Result<(), Error> {
    const QUOTE: u16 = b'"' as u16;
    const BACKSLASH: u16 = b'\\' as u16;
    if !line.is_empty() {
        line.push(u16::from(b' '));
    }
    line.push(QUOTE);
    let mut backslashes = 0;
    for unit in argument.encode_wide() {
        if unit == 0 {
            return Err(Error::Format);
        }
        if unit == QUOTE {
            line.extend(std::iter::repeat_n(BACKSLASH, backslashes + 1));
        }
        backslashes = if unit == BACKSLASH {
            backslashes + 1
        } else {
            0
        };
        line.push(unit);
    }
    line.extend(std::iter::repeat_n(BACKSLASH, backslashes));
    line.push(QUOTE);
    Ok(())
}

// {
//   "責務": "初期化済みの属性一覧をDropで解放する",
//   "フィールド": {"0": "一覧の領域"}
// }
struct Attributes(Vec<u64>);

impl Attributes {
    // {
    //   "責務": "属性一覧のpointerを返す",
    //   "処理": ["領域の先頭を返す"],
    //   "引数": {},
    //   "戻り値": {"list": "pointer"}
    // }
    fn list(&mut self) -> LPPROC_THREAD_ATTRIBUTE_LIST {
        self.0.as_mut_ptr().cast()
    }
}

impl Drop for Attributes {
    // {
    //   "責務": "属性一覧を解放する",
    //   "処理": ["DeleteProcThreadAttributeListを呼ぶ"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn drop(&mut self) {
        let list = self.list();
        // SAFETY: この型は初期化に成功した一覧だけを持つ。
        unsafe { DeleteProcThreadAttributeList(list) };
    }
}

// {
//   "責務": "匿名pipeでrecordを渡して子を起動する",
//   "処理": [
//     "相手handleの継承可能な複製と生成時刻を用意する",
//     "recordを書いて書込み端を閉じてから起動する",
//     "STARTUPINFOEXの一覧に読取り端と相手handleだけを入れる",
//     "子の標準handleは無しにする",
//     "起動引数の末尾にhandle番号だけを足す"
//   ],
//   "引数": {"program": "実行file", "arguments": "秘密を含まない引数", "boot": "Core起動ID", "keys": "1件か2件"},
//   "戻り値": {"core": "起動した子。失敗はError"}
// }
pub fn launch(
    program: &OsStr,
    arguments: &[OsString],
    boot: [u8; 16],
    keys: Vec<LaunchKey<'_>>,
) -> Result<LaunchedCore, Error> {
    let mut peers = Vec::with_capacity(keys.len());
    let mut records = Vec::with_capacity(keys.len());
    for key in keys {
        let peer = inheritable(key.peer, PEER_ACCESS)?;
        records.push(Record {
            boot,
            key_id: key.key_id,
            role: key.role,
            channels: key.channels,
            secret: key.secret,
            peer_handle: peer.as_raw_handle() as usize as u64,
            peer_create_time: process_create_time(peer.as_handle())?,
        });
        peers.push(peer);
    }
    let bytes = encode(&records)?;

    let (mut read, mut write) = (null_mut(), null_mut());
    // SAFETY: 出力先はlocal変数で、属性nullは非継承を意味する。
    if unsafe { CreatePipe(&mut read, &mut write, null(), 4096) } == 0 {
        return Err(last_error("CreatePipe"));
    }
    // SAFETY: 直前に作ったhandleで、他に所有者はいない。
    let (read, write) = unsafe {
        (
            OwnedHandle::from_raw_handle(read),
            OwnedHandle::from_raw_handle(write),
        )
    };
    // bufferより小さいので読み手を待たない。書込み端はこの文で閉じる。
    File::from(write)
        .write_all(&bytes)
        .map_err(|_| Error::Format)?;
    let read_copy = inheritable(read.as_handle(), 0)?;
    drop(read);

    let mut inherited: Vec<*mut c_void> = vec![read_copy.as_raw_handle()];
    inherited.extend(peers.iter().map(|peer| peer.as_raw_handle()));

    let mut line = Vec::new();
    quote(&mut line, program)?;
    let number = (read_copy.as_raw_handle() as usize).to_string();
    for argument in arguments
        .iter()
        .map(OsString::as_os_str)
        .chain([OsStr::new(HANDLE_ARGUMENT), OsStr::new(&number)])
    {
        quote(&mut line, argument)?;
    }
    line.push(0);
    let application: Vec<u16> = program.encode_wide().chain([0]).collect();

    let mut size = 0;
    // SAFETY: nullの一覧は必要な大きさの問い合わせ。
    unsafe { InitializeProcThreadAttributeList(null_mut(), 1, 0, &mut size) };
    let mut storage = vec![0_u64; size.div_ceil(8)];
    // SAFETY: storageはsize byte以上で、8 byte境界。
    if unsafe { InitializeProcThreadAttributeList(storage.as_mut_ptr().cast(), 1, 0, &mut size) }
        == 0
    {
        return Err(last_error("InitializeProcThreadAttributeList"));
    }
    let mut attributes = Attributes(storage);
    // SAFETY: inheritedはCreateProcessWの後まで生存し、要素は有効なhandle。
    let updated = unsafe {
        UpdateProcThreadAttribute(
            attributes.list(),
            0,
            PROC_THREAD_ATTRIBUTE_HANDLE_LIST as usize,
            inherited.as_ptr().cast(),
            std::mem::size_of_val(inherited.as_slice()),
            null_mut(),
            null(),
        )
    };
    if updated == 0 {
        return Err(last_error("UpdateProcThreadAttribute"));
    }
    // SAFETY: 整数とpointerだけの構造体で、全0が初期値。
    let mut startup: STARTUPINFOEXW = unsafe { std::mem::zeroed() };
    startup.StartupInfo.cb = std::mem::size_of::<STARTUPINFOEXW>() as u32;
    startup.lpAttributeList = attributes.list();
    // 標準handleはnullにする。指定しないと親の番号だけが写り、子が後で作るhandleと重なり得る。
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    // SAFETY: 整数とhandleだけの構造体で、全0が初期値。
    let mut information: PROCESS_INFORMATION = unsafe { std::mem::zeroed() };
    // SAFETY: applicationとlineはNUL終端で、startupは拡張構造体としてflagと一致する。
    let created = unsafe {
        CreateProcessW(
            application.as_ptr(),
            line.as_mut_ptr(),
            null(),
            null(),
            1,
            EXTENDED_STARTUPINFO_PRESENT,
            null(),
            null(),
            (&startup as *const STARTUPINFOEXW).cast(),
            &mut information,
        )
    };
    if created == 0 {
        return Err(last_error("CreateProcessW"));
    }
    // SAFETY: 成功時の2つのhandleは呼び出し側が所有する。threadはすぐ閉じる。
    let (process, thread) = unsafe {
        (
            OwnedHandle::from_raw_handle(information.hProcess),
            OwnedHandle::from_raw_handle(information.hThread),
        )
    };
    drop(thread);
    Ok(LaunchedCore {
        process,
        process_id: information.dwProcessId,
    })
}
