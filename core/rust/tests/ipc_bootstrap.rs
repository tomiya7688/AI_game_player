//! Issue #698: 実際の匿名pipeとhandle継承で、子processのCoreと相互認証する。
#![cfg(windows)]

use std::ffi::{OsStr, OsString};
use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::{
    AsRawHandle, BorrowedHandle, FromRawHandle, IntoRawHandle, OwnedHandle,
};
use std::ptr::{null, null_mut};
use std::sync::{Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use ai_game_player_core::bootstrap::{
    self, launch, process_create_time, receive, LaunchKey, LaunchedCore,
};
use ai_game_player_core::ipc_auth::{
    authenticate, from_hex, mac, to_hex, verify_mac, AuthError, Authorized, Binding, Channels,
    IpcAuthority, OsEntropy, PipeConnection, Secret, Side, SystemClock,
};
use ai_game_player_core::ipc_windows::{
    pipe_name, BootNonce, Channel as PipeKind, LogonSid, PipePair, CLIENT_ACCESS,
};
use ai_game_player_core::protocol::{
    decode_frame, encode_frame, Auth, BudgetMs, Channel, Code, Envelope, Hello, Hex32, Hex64,
    Message, RequestStop, Role, U64Text, WireId,
};
use ai_game_player_core::runtime_state::CoreTick;
use windows_sys::Win32::Foundation::{
    DuplicateHandle, GetHandleInformation, SetHandleInformation, DUPLICATE_SAME_ACCESS,
    ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY, HANDLE, HANDLE_FLAG_INHERIT,
};
use windows_sys::Win32::System::Console::{GetStdHandle, STD_OUTPUT_HANDLE};
use windows_sys::Win32::System::Pipes::{CreatePipe, PeekNamedPipe};
use windows_sys::Win32::System::Threading::{GetCurrentProcess, GetProcessHandleCount};

const NONCE_ARGUMENT: &str = "--pipe-nonce";
const CRASH_ARGUMENT: &str = "--crash";
const UNLISTED_ARGUMENT: &str = "--unlisted-handle";
const MARKER: &[u8] = b"unlisted-marker";
// 失敗時に無期限で待たないための上限。合否は時間に依存しない。
const PATIENCE_MS: u32 = 60_000;

// {
//   "責務": "handle数の計測と子の起動を直列化する",
//   "処理": ["共通lockを取る"],
//   "引数": {},
//   "戻り値": {"guard": "lock"}
// }
fn serial() -> MutexGuard<'static, ()> {
    static LOCK: Mutex<()> = Mutex::new(());
    LOCK.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

// {
//   "責務": "起動引数の次の値を返す",
//   "処理": ["名前を探す"],
//   "引数": {"name": "引数名"},
//   "戻り値": {"value": "値。無ければNone"}
// }
fn argument(name: &str) -> Option<String> {
    let mut arguments = std::env::args();
    arguments.find(|argument| argument == name)?;
    arguments.next()
}

// {
//   "責務": "子processとして起動された時だけCoreの役を行う",
//   "処理": [
//     "通常の試験実行では何もしない",
//     "標準handleが無いことと、一覧に無いhandleが継承されないことを確認する",
//     "継承handleから鍵を受け取り、秘密がargvと環境変数に無いことを確認する",
//     "2系統を認証し、STOPを認可する",
//     "controlを切断して旧stopの失効を確認し、新しいsessionを認証する。失敗はpanicで終了codeにする"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn core_child() {
    let Some(handle) = argument(bootstrap::HANDLE_ARGUMENT) else {
        return;
    };
    let handle: u64 = handle.parse().unwrap();
    // SAFETY: 引数は定数で、戻り値は比較だけに使う。
    assert!(unsafe { GetStdHandle(STD_OUTPUT_HANDLE) }.is_null());
    if let Some(unlisted) = argument(UNLISTED_ARGUMENT) {
        assert!(!holds_marker(unlisted.parse().unwrap()));
    }
    // SAFETY: 親のlaunchがこのhandleを継承させ、起動後にここで1回だけ受け取る。
    let received = unsafe { receive(handle) }.unwrap();
    let visible: String = std::env::args()
        .chain(std::env::vars().map(|(name, value)| name + &value))
        .collect();
    let secret_hex = to_hex(&[0x5a; 32]);
    assert!(!visible.contains(&secret_hex) && !visible.contains(&"Z".repeat(32)));

    let nonce = from_hex::<16>(&argument(NONCE_ARGUMENT).unwrap()).unwrap();
    let mut pair =
        PipePair::bind(&LogonSid::current().unwrap(), &BootNonce::from_bytes(nonce)).unwrap();
    let deadline = Instant::now() + Duration::from_millis(u64::from(PATIENCE_MS));
    pair.control.accept(deadline).unwrap();
    if std::env::args().any(|argument| argument == CRASH_ARGUMENT) {
        std::process::exit(3);
    }
    let authority = Mutex::new(IpcAuthority::new(received.boot, received.keys, OsEntropy).unwrap());
    let control = authenticate(
        &mut PipeConnection::control(&mut pair.control),
        &authority,
        &SystemClock,
    )
    .unwrap();
    pair.stop.accept(deadline).unwrap();
    let mut stop = authenticate(
        &mut PipeConnection::stop(&mut pair.stop),
        &authority,
        &SystemClock,
    )
    .unwrap();
    assert_eq!(control.session_id(), stop.session_id());
    let request = pair.stop.read_frame(deadline).unwrap();
    let authorized = authority
        .lock()
        .unwrap()
        .authorize(&mut stop, &request, CoreTick(0))
        .unwrap();
    assert!(matches!(authorized, Authorized::Command(_)));

    pair.control.disconnect();
    let old_session = control.session_id().clone();
    assert!(
        authority
            .lock()
            .unwrap()
            .disconnect(control)
            .session_revoked
    );
    assert_eq!(
        authority
            .lock()
            .unwrap()
            .authorize(&mut stop, &request, CoreTick(0)),
        Err(AuthError::Revoked)
    );
    pair.control.accept(deadline).unwrap();
    let next = authenticate(
        &mut PipeConnection::control(&mut pair.control),
        &authority,
        &SystemClock,
    )
    .unwrap();
    assert_ne!(next.session_id(), &old_session);
}

// {
//   "責務": "指定の番号が目印入りのpipeかを調べる",
//   "処理": ["pipeで、待たずに読める内容が目印と一致するかを見る"],
//   "引数": {"handle": "親が一覧に入れなかったhandleの番号"},
//   "戻り値": {"found": "継承されていればtrue"}
// }
fn holds_marker(handle: u64) -> bool {
    let mut bytes = [0_u8; MARKER.len()];
    let mut read = 0;
    // SAFETY: PeekNamedPipeは無効な番号やpipe以外では失敗を返し、handleを消費しない。
    let ok = unsafe {
        PeekNamedPipe(
            handle as usize as *mut _,
            bytes.as_mut_ptr().cast(),
            bytes.len() as u32,
            &mut read,
            null_mut(),
            null_mut(),
        )
    };
    ok != 0 && read as usize == bytes.len() && bytes == MARKER
}

// {
//   "責務": "この試験fileを子のCoreとして起動する",
//   "処理": ["core_childだけを選ぶ引数を付けてlaunchする"],
//   "引数": {"nonce": "pipe名の乱数", "boot": "Core起動ID", "extra": "追加の引数"},
//   "戻り値": {"core": "起動した子"}
// }
fn spawn(nonce: [u8; 16], boot: [u8; 16], extra: &[&str]) -> LaunchedCore {
    // SAFETY: GetCurrentProcessの疑似handleは常に有効で、閉じる必要がない。
    let me = unsafe { BorrowedHandle::borrow_raw(GetCurrentProcess()) };
    let hex = to_hex(&nonce);
    let arguments: Vec<OsString> = ["core_child", "--exact", "--", NONCE_ARGUMENT, &hex]
        .iter()
        .chain(extra)
        .map(OsString::from)
        .collect();
    let program = std::env::current_exe().unwrap();
    launch(
        OsStr::new(&program),
        &arguments,
        boot,
        vec![LaunchKey {
            key_id: [0x33; 16],
            role: Role::Control,
            channels: Channels {
                control: true,
                stop: true,
            },
            secret: Secret::new([0x5a; 32]),
            peer: me,
        }],
    )
    .unwrap()
}

// {
//   "責務": "個別の権利でpipeを開く。作成前とbusyは上限内で再試行する",
//   "処理": ["ERROR_FILE_NOT_FOUNDとERROR_PIPE_BUSYだけを再試行する"],
//   "引数": {"nonce": "pipe名の乱数", "kind": "系統"},
//   "戻り値": {"pipe": "client側handle"}
// }
fn open(nonce: [u8; 16], kind: PipeKind) -> File {
    let name = pipe_name(&BootNonce::from_bytes(nonce), kind);
    let deadline = Instant::now() + Duration::from_millis(u64::from(PATIENCE_MS));
    loop {
        let opened = OpenOptions::new()
            .read(true)
            .write(true)
            .access_mode(CLIENT_ACCESS)
            .open(&name);
        match opened {
            Ok(file) => return file,
            Err(error) => {
                let retry = [ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY]
                    .iter()
                    .any(|code| error.raw_os_error() == Some(*code as i32));
                assert!(retry && Instant::now() < deadline, "{error}");
                thread::sleep(Duration::from_millis(5));
            }
        }
    }
}

// {
//   "責務": "1 messageを書く",
//   "処理": ["符号化して書く"],
//   "引数": {"pipe": "接続", "envelope": "message"},
//   "戻り値": []
// }
fn send(pipe: &mut File, envelope: &Envelope) {
    pipe.write_all(&encode_frame(envelope).unwrap()).unwrap();
}

// {
//   "責務": "1 messageを読む",
//   "処理": ["長さと本文を読み、復号する"],
//   "引数": {"pipe": "接続"},
//   "戻り値": {"envelope": "message"}
// }
fn recv(pipe: &mut File) -> Envelope {
    let mut frame = vec![0; 4];
    pipe.read_exact(&mut frame).unwrap();
    let length = u32::from_le_bytes(frame[..].try_into().unwrap()) as usize;
    frame.resize(4 + length, 0);
    pipe.read_exact(&mut frame[4..]).unwrap();
    decode_frame(&frame).unwrap()
}

// {
//   "責務": "clientのEnvelopeを作る",
//   "処理": ["世代0で組み立てる"],
//   "引数": {"message": "payload", "from": "headerを写す元", "sequence": "連番"},
//   "戻り値": {"envelope": "message"}
// }
fn envelope(message: Message, from: Option<&Envelope>, sequence: u64) -> Envelope {
    Envelope {
        message,
        boot_id: from.and_then(|e| e.boot_id.clone()),
        session_id: from.and_then(|e| e.session_id.clone()),
        run_generation: U64Text(0),
        source_generation: U64Text(0),
        action_generation: U64Text(0),
        sequence: U64Text(sequence),
        correlation_id: WireId::try_from("c-1".to_owned()).unwrap(),
        deadline_budget_ms: BudgetMs::try_from(1000).unwrap(),
    }
}

// {
//   "責務": "client側のhandshakeを行い、serverも秘密を持つことを確認する",
//   "処理": ["HELLOを送り、server MACを検証してAUTHを送る"],
//   "引数": {"pipe": "接続", "channel": "系統", "join": "参加先", "nonce": "client nonceの値"},
//   "戻り値": {"ok": "AUTH_OK"}
// }
fn handshake(pipe: &mut File, channel: Channel, join: Option<Hex32>, nonce: u8) -> Envelope {
    let client_nonce = [nonce; 32];
    let hello = Message::Hello(Hello {
        client_nonce: Hex64::try_from(to_hex(&client_nonce)).unwrap(),
        role: Role::Control,
        channel,
        join_session_id: join.clone(),
    });
    send(pipe, &envelope(hello, None, 1));
    let challenge = recv(pipe);
    let Message::Challenge(body) = &challenge.message else {
        panic!("not a challenge");
    };
    let id = |value: &Hex32| from_hex::<16>(value.as_str()).unwrap();
    let binding = Binding {
        boot: id(challenge.boot_id.as_ref().unwrap()),
        key_id: id(&body.key_id),
        session: id(challenge.session_id.as_ref().unwrap()),
        role: Role::Control,
        channel,
        join: join.as_ref().map(id),
        client_nonce,
        server_nonce: from_hex(body.server_nonce.as_str()).unwrap(),
    };
    let secret = Secret::new([0x5a; 32]);
    let server_mac = from_hex(body.server_mac.as_str()).unwrap();
    assert!(verify_mac(&secret, Side::Server, &binding, &server_mac));
    let proof = Message::Auth(Auth {
        client_mac: Hex64::try_from(to_hex(&mac(&secret, Side::Client, &binding))).unwrap(),
    });
    send(pipe, &envelope(proof, Some(&challenge), 2));
    let ok = recv(pipe);
    assert!(matches!(ok.message, Message::AuthOk(_)));
    ok
}

#[test]
// {
//   "責務": "継承した鍵で子のCoreと起動元が相互認証できることを確認する",
//   "処理": [
//     "一覧に無い継承可能pipeを用意して子を起動する",
//     "2系統を認証してSTOPを送る",
//     "controlを開き直して新しいsessionになることと、子の終了code 0を確認する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
fn inherited_bootstrap_authenticates_the_launching_process() {
    let _serial = serial();
    let mut nonce = [0; 16];
    getrandom::fill(&mut nonce).unwrap();
    let unlisted = pipe_with(MARKER);
    // SAFETY: 所有中のhandleに継承flagを付けるだけ。
    assert_ne!(
        unsafe {
            SetHandleInformation(
                unlisted.as_raw_handle(),
                HANDLE_FLAG_INHERIT,
                HANDLE_FLAG_INHERIT,
            )
        },
        0
    );
    let number = (unlisted.as_raw_handle() as usize).to_string();
    assert!(holds_marker(number.parse().unwrap()));
    let core = spawn(nonce, [0x11; 16], &[UNLISTED_ARGUMENT, &number]);
    let mut control = open(nonce, PipeKind::Control);
    let ok = handshake(&mut control, Channel::Control, None, 1);
    let mut stop = open(nonce, PipeKind::Stop);
    let stop_ok = handshake(&mut stop, Channel::Stop, ok.session_id.clone(), 2);
    assert_eq!(stop_ok.session_id, ok.session_id);
    let request = Message::RequestStop(RequestStop {
        reason_code: Code::try_from("user".to_owned()).unwrap(),
    });
    send(&mut stop, &envelope(request, Some(&stop_ok), 3));
    drop(control);
    // 子がacceptし直すまではERROR_PIPE_BUSYになり、openが再試行する。
    let mut control = open(nonce, PipeKind::Control);
    let next = handshake(&mut control, Channel::Control, None, 3);
    assert_ne!(next.session_id, ok.session_id);
    assert_eq!(core.wait(PATIENCE_MS).unwrap(), Some(0));
}

// {
//   "責務": "内容を書いて書込み端を閉じた匿名pipeの読取り端を作る",
//   "処理": ["CreatePipeで作り、書いて閉じる"],
//   "引数": {"bytes": "内容"},
//   "戻り値": {"read": "読取り端"}
// }
fn pipe_with(bytes: &[u8]) -> OwnedHandle {
    let (mut read, mut write) = (null_mut(), null_mut());
    // SAFETY: 出力先はlocal変数。
    assert_ne!(
        unsafe { CreatePipe(&mut read, &mut write, null(), 4096) },
        0
    );
    // SAFETY: 直前に作ったhandleで、他に所有者はいない。
    let (read, write) = unsafe {
        (
            OwnedHandle::from_raw_handle(read),
            OwnedHandle::from_raw_handle(write),
        )
    };
    File::from(write).write_all(bytes).unwrap();
    read
}

// {
//   "責務": "このprocessのhandle数を読む",
//   "処理": ["GetProcessHandleCountを呼ぶ"],
//   "引数": {},
//   "戻り値": {"count": "handle数"}
// }
fn handle_count() -> u32 {
    let mut count = 0;
    // SAFETY: 疑似handleと有効な出力先を渡す。
    assert_ne!(
        unsafe { GetProcessHandleCount(GetCurrentProcess(), &mut count) },
        0
    );
    count
}

// {
//   "責務": "継承を想定した複製handleを作り、番号として所有権を手放す",
//   "処理": ["継承可能なDuplicateHandleを呼ぶ"],
//   "引数": {"source": "複製元"},
//   "戻り値": {"handle": "receiveが所有する番号"}
// }
fn duplicate_for_receive(source: HANDLE) -> u64 {
    let mut copy = null_mut();
    // SAFETY: 複製元は呼び出し中有効で、出力先はlocal変数。
    assert_ne!(
        unsafe {
            DuplicateHandle(
                GetCurrentProcess(),
                source,
                GetCurrentProcess(),
                &mut copy,
                0,
                1,
                DUPLICATE_SAME_ACCESS,
            )
        },
        0
    );
    copy as usize as u64
}

// {
//   "責務": "handleの継承flagを読む",
//   "処理": ["GetHandleInformationを呼ぶ"],
//   "引数": {"handle": "有効なhandle"},
//   "戻り値": {"inheritable": "継承可能ならtrue"}
// }
fn is_inheritable(handle: HANDLE) -> bool {
    let mut flags = 0;
    // SAFETY: 出力先はlocal変数。無効なhandleは失敗を返す。
    assert_ne!(unsafe { GetHandleInformation(handle, &mut flags) }, 0);
    flags & HANDLE_FLAG_INHERIT != 0
}

// {
//   "責務": "1件のrecordを入れたpipeを作り、receiveへ渡す",
//   "処理": ["符号化してpipeへ書き、読取り端の所有権を手放して渡す"],
//   "引数": {"peer_handle": "相手handleの番号", "peer_create_time": "recordに書く生成時刻"},
//   "戻り値": {"bootstrap": "receiveの結果"}
// }
fn receive_record(
    peer_handle: u64,
    peer_create_time: u64,
) -> Result<bootstrap::Bootstrap, bootstrap::Error> {
    let bytes = bootstrap::encode(&[bootstrap::Record {
        boot: [0x11; 16],
        key_id: [0x33; 16],
        role: Role::Control,
        channels: Channels {
            control: true,
            stop: true,
        },
        secret: Secret::new([0x5a; 32]),
        peer_handle,
        peer_create_time,
    }])
    .unwrap();
    let raw = pipe_with(&bytes).into_raw_handle() as usize as u64;
    // SAFETY: pipeと相手handleは所有権を手放した直後で、ここで1回だけ渡す。
    unsafe { receive(raw) }
}

#[test]
// {
//   "責務": "相手handleの生成時刻と種別の検査と、受け取り後の非継承を確認する",
//   "処理": [
//     "自processの複製と正しい生成時刻は成功し、handleは非継承になる",
//     "生成時刻が1違うrecordと、processでないhandleのrecordはHandleになる"
//   ],
//   "引数": {},
//   "戻り値": []
// }
fn receive_checks_the_peer_handle_and_stops_inheritance() {
    let _serial = serial();
    // SAFETY: GetCurrentProcessの疑似handleは常に有効。
    let me = unsafe { GetCurrentProcess() };
    // SAFETY: 同じ疑似handleを借用する。
    let created = process_create_time(unsafe { BorrowedHandle::borrow_raw(me) }).unwrap();

    let peer = duplicate_for_receive(me);
    assert!(is_inheritable(peer as usize as HANDLE));
    let received = receive_record(peer, created).unwrap();
    // 番号は受け取り側が所有したままなので、flagを直接読める。
    assert!(!is_inheritable(peer as usize as HANDLE));
    drop(received);

    assert_eq!(
        receive_record(duplicate_for_receive(me), created + 1).unwrap_err(),
        bootstrap::Error::Handle
    );
    let other = pipe_with(b"");
    let not_process = duplicate_for_receive(other.as_raw_handle());
    assert_eq!(
        receive_record(not_process, created).unwrap_err(),
        bootstrap::Error::Handle
    );
}

#[test]
// {
//   "責務": "EOF、不足、pipe以外、子の途中終了で権限ができないことを確認する",
//   "処理": [
//     "空や途中までのpipeは失敗し、handleを残さない",
//     "子が認証前に終了するとEOFになり、pipe名も消える"
//   ],
//   "引数": {},
//   "戻り値": []
// }
fn bootstrap_eof_and_child_crash_grant_nothing() {
    let _serial = serial();
    let attempt = |bytes: &[u8]| {
        let raw = pipe_with(bytes).into_raw_handle() as usize as u64;
        // SAFETY: 所有権を放した直後のhandleを1回だけ渡す。
        unsafe { receive(raw) }.unwrap_err()
    };
    attempt(b"");
    let before = handle_count();
    for _ in 0..100 {
        assert_eq!(attempt(b""), bootstrap::Error::Format);
        assert_eq!(attempt(b"KDBS\x01\x01"), bootstrap::Error::Format);
        assert_eq!(attempt(&[0; 200]), bootstrap::Error::Format);
    }
    assert!(handle_count() <= before + 10);
    // SAFETY: 無効な番号は所有されず、Handleで失敗する。
    assert_eq!(unsafe { receive(0) }.unwrap_err(), bootstrap::Error::Handle);

    let mut nonce = [0; 16];
    getrandom::fill(&mut nonce).unwrap();
    let core = spawn(nonce, [0x11; 16], &[CRASH_ARGUMENT]);
    let mut control = open(nonce, PipeKind::Control);
    assert_eq!(core.wait(PATIENCE_MS).unwrap(), Some(3));
    let mut byte = [0];
    assert!(!matches!(control.read(&mut byte), Ok(1..)));
    let name = pipe_name(&BootNonce::from_bytes(nonce), PipeKind::Stop);
    assert!(OpenOptions::new().read(true).open(name).is_err());
    assert!(!control.as_raw_handle().is_null());
}
