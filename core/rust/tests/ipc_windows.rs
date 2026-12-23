//! Issue #697: 実際のWindows Named Pipeで2系統transportの受入条件を確認する。
#![cfg(windows)]

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;
use std::fs::{File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::{AsHandle, AsRawHandle, FromRawHandle, OwnedHandle};
use std::ptr::{null, null_mut};
use std::sync::{Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use ai_game_player_core::ipc_windows::{
    pipe_name, server_peer, BootNonce, Canceller, Channel, Error, LogonSid, PipeChannel, PipePair,
    CLIENT_ACCESS, PIPE_MODE,
};
use ai_game_player_core::protocol::{self, decode_frame, encode_frame, Envelope, MAX_BODY_BYTES};
use windows_sys::Win32::Foundation::{
    LocalFree, ERROR_ACCESS_DENIED, ERROR_PIPE_BUSY, INVALID_HANDLE_VALUE,
};
use windows_sys::Win32::Security::Authorization::{
    ConvertSecurityDescriptorToStringSecurityDescriptorW, GetSecurityInfo, SDDL_REVISION_1,
    SE_KERNEL_OBJECT,
};
use windows_sys::Win32::Security::DACL_SECURITY_INFORMATION;
use windows_sys::Win32::Storage::FileSystem::PIPE_ACCESS_DUPLEX;
use windows_sys::Win32::System::Pipes::{CreateNamedPipeW, PIPE_REJECT_REMOTE_CLIENTS};
use windows_sys::Win32::System::Threading::{GetCurrentProcess, GetProcessHandleCount};

thread_local! {
    static LARGEST_ALLOCATION: Cell<usize> = const { Cell::new(0) };
}

// {
//   "責務": "呼出しthreadの最大確保sizeを記録する試験用allocator",
//   "フィールド": {}
// }
struct Recording;

// SAFETY: 確保と解放はSystemへそのまま委ね、記録は確保しないthread_localだけを使う。
unsafe impl GlobalAlloc for Recording {
    // {
    //   "責務": "sizeを記録して確保する",
    //   "処理": ["最大値を更新する", "Systemで確保する"],
    //   "引数": {"layout": "確保する形"},
    //   "戻り値": {"pointer": "確保結果"}
    // }
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        LARGEST_ALLOCATION.with(|cell| cell.set(cell.get().max(layout.size())));
        // SAFETY: 呼び出し元の条件をそのまま渡す。
        unsafe { System.alloc(layout) }
    }

    // {
    //   "責務": "解放する",
    //   "処理": ["Systemへ返す"],
    //   "引数": {"pointer": "解放対象", "layout": "確保時の形"},
    //   "戻り値": []
    // }
    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        // SAFETY: 呼び出し元の条件をそのまま渡す。
        unsafe { System.dealloc(pointer, layout) }
    }
}

#[global_allocator]
static ALLOCATOR: Recording = Recording;

// {
//   "責務": "handle数の計測が他testのhandleで揺れないよう直列化する",
//   "処理": ["共通lockを取る"],
//   "引数": {},
//   "戻り値": {"guard": "保持中は他testが待つ"}
// }
fn serial() -> MutexGuard<'static, ()> {
    static LOCK: Mutex<()> = Mutex::new(());
    LOCK.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

// {
//   "責務": "指定ms後の期限を作る",
//   "処理": ["現在時刻に加える"],
//   "引数": {"millis": "ms"},
//   "戻り値": {"deadline": "絶対期限"}
// }
fn within(millis: u64) -> Instant {
    Instant::now() + Duration::from_millis(millis)
}

// {
//   "責務": "自logonの2系統を作る",
//   "処理": ["新しいnonceでbindする"],
//   "引数": {},
//   "戻り値": {"pair": "2系統", "nonce": "pipe名の乱数"}
// }
fn bound() -> (PipePair, BootNonce) {
    let nonce = BootNonce::generate().unwrap();
    let pair = PipePair::bind(&LogonSid::current().unwrap(), &nonce).unwrap();
    (pair, nonce)
}

// {
//   "責務": "個別の権利だけでpipeを開く",
//   "処理": ["access maskを指定して開く"],
//   "引数": {"name": "pipe名", "access": "要求する権利"},
//   "戻り値": {"file": "client側handle"}
// }
fn open(name: &str, access: u32) -> io::Result<File> {
    OpenOptions::new()
        .read(true)
        .write(true)
        .access_mode(access)
        .open(name)
}

// {
//   "責務": "clientを接続してacceptする",
//   "処理": [
//     "別threadのclientはpipeが待受に戻るまでbusyを再試行する",
//     "serverでacceptする"
//   ],
//   "引数": {"channel": "server側", "nonce": "乱数", "kind": "系統"},
//   "戻り値": {"client": "接続済みclient"}
// }
fn connect(channel: &mut PipeChannel, nonce: &BootNonce, kind: Channel) -> File {
    let name = pipe_name(nonce, kind);
    thread::scope(|scope| {
        let client = scope.spawn(|| {
            let limit = within(2000);
            loop {
                match open(&name, CLIENT_ACCESS) {
                    Ok(file) => return file,
                    Err(error) => assert!(Instant::now() < limit, "{error}"),
                }
                thread::sleep(Duration::from_millis(1));
            }
        });
        channel.accept(within(3000)).unwrap();
        client.join().unwrap()
    })
}

// {
//   "責務": "試験用のPING messageを作る",
//   "処理": ["goldenと同じ形のJSONを復号する"],
//   "引数": {},
//   "戻り値": {"envelope": "PING"}
// }
fn ping() -> Envelope {
    let body = concat!(
        r#"{"version":"core-ipc/v1","type":"PING","#,
        r#""boot_id":"0123456789abcdef0123456789abcdef","#,
        r#""session_id":"0123456789abcdef0123456789abcdef","#,
        r#""run_generation":"0","source_generation":"0","action_generation":"0","#,
        r#""sequence":"3","correlation_id":"c-1","deadline_budget_ms":1000,"#,
        r#""payload":{"nonce":"0123456789abcdef0123456789abcdef"}}"#
    );
    let mut frame = (body.len() as u32).to_le_bytes().to_vec();
    frame.extend_from_slice(body.as_bytes());
    decode_frame(&frame).unwrap()
}

// {
//   "責務": "1回のechoを両端で行う",
//   "処理": ["clientが送り、serverが返し、clientが読み戻す"],
//   "引数": {"channel": "接続済みserver", "client": "接続済みclient"},
//   "戻り値": []
// }
fn echo(channel: &mut PipeChannel, client: &mut File) {
    let frame = encode_frame(&ping()).unwrap();
    client.write_all(&frame).unwrap();
    let received = channel.read_frame(within(2000)).unwrap();
    channel.write_frame(&received, within(2000)).unwrap();
    let mut echoed = vec![0; frame.len()];
    client.read_exact(&mut echoed).unwrap();
    assert_eq!(echoed, frame);
}

#[test]
fn own_logon_round_trips_on_both_channels() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    let mut control = connect(&mut pair.control, &nonce, Channel::Control);
    let mut stop = connect(&mut pair.stop, &nonce, Channel::Stop);
    pair.control.handshake_complete().unwrap();
    for _ in 0..3 {
        echo(&mut pair.control, &mut control);
        echo(&mut pair.stop, &mut stop);
    }
    let hex = pipe_name(&nonce, Channel::Stop);
    let hex = hex.split('.').nth(2).unwrap();
    assert_eq!(hex.len(), 32);
    assert!(!format!("{pair:?} {nonce:?}").contains(hex));
    assert_ne!(nonce, BootNonce::generate().unwrap());
}

#[test]
fn logon_sid_accepts_only_logon_sessions() {
    for text in [
        "S-1-1-0",
        "S-1-5-18",
        "S-1-5-5-1",
        "S-1-5-5-1-2-3",
        "S-1-5-5-1-2)(A;;GA;;;WD",
        "S-1-5-5-1-4294967296",
    ] {
        assert_eq!(LogonSid::parse(text), Err(Error::InvalidLogonSid), "{text}");
    }
}

// {
//   "責務": "pipeのDACLをSDDLで読む",
//   "処理": ["GetSecurityInfoの結果を文字列にして解放する"],
//   "引数": {"pipe": "READ_CONTROL付きで開いたpipe"},
//   "戻り値": {"sddl": "DACLのSDDL"}
// }
fn dacl_of(pipe: &File) -> String {
    let mut descriptor = null_mut();
    // SAFETY: handleは有効で、不要な出力はnull。
    let status = unsafe {
        GetSecurityInfo(
            pipe.as_raw_handle(),
            SE_KERNEL_OBJECT,
            DACL_SECURITY_INFORMATION,
            null_mut(),
            null_mut(),
            null_mut(),
            null_mut(),
            &mut descriptor,
        )
    };
    assert_eq!(status, 0);
    let mut text: *mut u16 = null_mut();
    let mut length = 0;
    // SAFETY: descriptorは直前に取得した有効な値、出力先はlocal変数。
    let converted = unsafe {
        ConvertSecurityDescriptorToStringSecurityDescriptorW(
            descriptor,
            SDDL_REVISION_1,
            DACL_SECURITY_INFORMATION,
            &mut text,
            &mut length,
        )
    };
    assert_ne!(converted, 0);
    // SAFETY: textはlength要素を持つ。
    let units = unsafe { std::slice::from_raw_parts(text, length as usize) };
    let sddl = String::from_utf16_lossy(units)
        .trim_end_matches('\0')
        .to_owned();
    // SAFETY: どちらもLocalAllocで返された値で、以後使わない。
    unsafe {
        LocalFree(text.cast());
        LocalFree(descriptor);
    }
    sddl
}

#[test]
fn dacl_grants_only_logon_system_and_restricted_owner() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    const READ_CONTROL: u32 = 0x0002_0000;
    let sid = LogonSid::current().unwrap();
    for (channel, kind) in [
        (&mut pair.control, Channel::Control),
        (&mut pair.stop, Channel::Stop),
    ] {
        let client = open(&pipe_name(&nonce, kind), CLIENT_ACCESS | READ_CONTROL).unwrap();
        channel.accept(within(2000)).unwrap();
        let sddl = dacl_of(&client);
        assert!(sddl.starts_with("D:P("), "{sddl}");
        assert_eq!(sddl.matches('(').count(), 3, "{sddl}");
        assert!(sddl.contains(&format!(";;;{})", sid.as_str())), "{sddl}");
        assert!(sddl.contains(";;;SY)"), "{sddl}");
        assert!(sddl.contains("(A;;RC;;;OW)"), "{sddl}");
    }
}

#[test]
fn other_logon_sid_is_denied() {
    let _guard = serial();
    // このprocessのtokenに無いlogon SIDだけを許す。別userでの実試験の代替。
    let other = LogonSid::parse("S-1-5-5-0-1").unwrap();
    assert_ne!(other, LogonSid::current().unwrap());
    let nonce = BootNonce::generate().unwrap();
    let _pair = PipePair::bind(&other, &nonce).unwrap();
    for kind in [Channel::Control, Channel::Stop] {
        let error = open(&pipe_name(&nonce, kind), CLIENT_ACCESS).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(ERROR_ACCESS_DENIED as i32));
    }
}

#[test]
fn generic_write_is_not_granted_to_clients() {
    let _guard = serial();
    let (_pair, nonce) = bound();
    let error = OpenOptions::new()
        .read(true)
        .write(true)
        .open(pipe_name(&nonce, Channel::Control))
        .unwrap_err();
    assert_eq!(error.raw_os_error(), Some(ERROR_ACCESS_DENIED as i32));
}

// {
//   "責務": "既定DACLの試験用pipeを作る",
//   "処理": ["CreateNamedPipeWを呼ぶ"],
//   "引数": {"name": "pipe名", "mode": "pipe mode", "instances": "最大instance数"},
//   "戻り値": {"pipe": "所有handle"}
// }
fn raw_pipe(name: &str, mode: u32, instances: u32) -> OwnedHandle {
    let wide: Vec<u16> = name.encode_utf16().chain([0]).collect();
    // SAFETY: wideはNUL終端で、属性はnull（既定）。
    let handle = unsafe {
        CreateNamedPipeW(
            wide.as_ptr(),
            PIPE_ACCESS_DUPLEX,
            mode,
            instances,
            64,
            64,
            0,
            null(),
        )
    };
    assert_ne!(handle, INVALID_HANDLE_VALUE);
    // SAFETY: 作成に成功した所有者のないhandle。
    unsafe { OwnedHandle::from_raw_handle(handle) }
}

#[test]
fn squatted_name_fails_whole_bind() {
    let _guard = serial();
    let sid = LogonSid::current().unwrap();
    // 1 instanceの先回りはbusy、instanceに空きがある先回りはFIRST_PIPE_INSTANCEが拒否する。
    for (instances, expected) in [(1, ERROR_PIPE_BUSY), (255, ERROR_ACCESS_DENIED)] {
        for squatted in [Channel::Control, Channel::Stop] {
            let nonce = BootNonce::generate().unwrap();
            let _squatter = raw_pipe(&pipe_name(&nonce, squatted), 0, instances);
            let error = PipePair::bind(&sid, &nonce).unwrap_err();
            assert!(
                matches!(error, Error::Os { code, .. } if code == expected),
                "{error}"
            );
            if squatted == Channel::Stop {
                // controlだけが残っていないこと。
                let error = open(&pipe_name(&nonce, Channel::Control), CLIENT_ACCESS).unwrap_err();
                assert_eq!(error.kind(), io::ErrorKind::NotFound);
            }
        }
    }
}

#[test]
fn server_pipe_mode_rejects_remote_clients() {
    // 遠隔経路の試験はDACLだけでも拒否され得るため、flagはbindが使うmodeで直接確認する。
    assert_ne!(PIPE_MODE & PIPE_REJECT_REMOTE_CLIENTS, 0);
}

// {
//   "責務": "I/Oが発行されて完了待ちが続くまで待つ",
//   "処理": ["pendingが連続して観測されるまで調べる", "先に終了したら失敗にする"],
//   "引数": {"canceller": "対象channel", "finished": "I/O threadが終了したかを返す関数"},
//   "戻り値": []
// }
fn wait_for_pending_io(canceller: &Canceller, finished: impl Fn() -> bool) {
    let limit = within(4000);
    let mut streak = 0;
    while streak < 10 {
        assert!(
            !finished() && Instant::now() < limit,
            "I/O did not stay pending"
        );
        streak = if canceller.is_io_pending() {
            streak + 1
        } else {
            0
        };
        thread::sleep(Duration::from_millis(1));
    }
}

#[test]
fn pending_write_is_cancelled() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    let _client = connect(&mut pair.control, &nonce, Channel::Control);
    pair.control.handshake_complete().unwrap();
    let canceller = pair.control.canceller();
    thread::scope(|scope| {
        let control = &mut pair.control;
        // clientが読まないので、bufferが埋まった後のWriteFileが完了待ちになる。
        let writing = scope.spawn(move || loop {
            if let Err(error) = control.write_frame(&ping(), within(30_000)) {
                return error;
            }
        });
        wait_for_pending_io(&canceller, || writing.is_finished());
        canceller.cancel().unwrap();
        assert_eq!(writing.join().unwrap(), Error::Closed);
    });
    assert!(!canceller.is_io_pending());
    assert_eq!(
        pair.control.write_frame(&ping(), within(100)),
        Err(Error::Closed)
    );
}

#[test]
fn remote_path_is_rejected() {
    let _guard = serial();
    let remote = |name: &str| name.replacen(r"\\.\", r"\\localhost\", 1);
    let control_name = pipe_name(&BootNonce::generate().unwrap(), Channel::Control);
    let _control = raw_pipe(&control_name, 0, 1);
    if let Err(error) = open(&remote(&control_name), CLIENT_ACCESS) {
        eprintln!("UNVERIFIED: loopback SMB pipe path unavailable ({error})");
        return;
    }
    // 同じ既定DACLでもflagがあれば遠隔経路が拒否されることを先に確かめる。
    let flagged_name = pipe_name(&BootNonce::generate().unwrap(), Channel::Control);
    let _flagged = raw_pipe(&flagged_name, PIPE_REJECT_REMOTE_CLIENTS, 1);
    assert!(open(&remote(&flagged_name), CLIENT_ACCESS).is_err());
    let (_pair, nonce) = bound();
    for kind in [Channel::Control, Channel::Stop] {
        assert!(open(&remote(&pipe_name(&nonce, kind)), CLIENT_ACCESS).is_err());
    }
    eprintln!("VERIFIED: loopback remote path rejected");
}

#[test]
fn oversize_length_is_rejected_without_allocation() {
    let _guard = serial();
    for (length, expected) in [
        (MAX_BODY_BYTES as u32 + 1, protocol::Error::TooLarge),
        (u32::MAX, protocol::Error::TooLarge),
        (0, protocol::Error::EmptyBody),
    ] {
        let (mut pair, nonce) = bound();
        let mut client = connect(&mut pair.control, &nonce, Channel::Control);
        // 本文は送らない。長さだけで拒否されなければTimeoutになる。
        client.write_all(&length.to_le_bytes()).unwrap();
        LARGEST_ALLOCATION.with(|cell| cell.set(0));
        let result = pair.control.read_frame(within(1500));
        assert_eq!(LARGEST_ALLOCATION.with(Cell::get), 0);
        assert_eq!(result, Err(Error::Protocol(expected)));
        assert_eq!(
            pair.control.read_frame(within(100)),
            Err(Error::NotConnected)
        );
    }
}

#[test]
fn maximum_length_frame_is_read_from_the_stream() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    let mut client = connect(&mut pair.control, &nonce, Channel::Control);
    let mut body = encode_frame(&ping()).unwrap().split_off(4);
    body.resize(MAX_BODY_BYTES, b' ');
    let mut frame = (MAX_BODY_BYTES as u32).to_le_bytes().to_vec();
    frame.extend_from_slice(&body);
    // 2frameをまとめて送り、境界どおりに切り出すことも確認する。
    let mut stream = frame.clone();
    stream.extend_from_slice(&encode_frame(&ping()).unwrap());
    thread::scope(|scope| {
        scope.spawn(|| client.write_all(&stream).unwrap());
        assert_eq!(pair.control.read_frame(within(2000)).unwrap(), ping());
        assert_eq!(pair.control.read_frame(within(2000)).unwrap(), ping());
    });
}

#[test]
fn disconnect_mid_frame_is_partial_frame() {
    let _guard = serial();
    let frame = encode_frame(&ping()).unwrap();
    for (sent, expected) in [
        (0, Error::Disconnected),
        (2, Error::PartialFrame),
        (4, Error::PartialFrame),
        (frame.len() - 1, Error::PartialFrame),
    ] {
        let (mut pair, nonce) = bound();
        let mut client = connect(&mut pair.control, &nonce, Channel::Control);
        client.write_all(&frame[..sent]).unwrap();
        drop(client);
        assert_eq!(
            pair.control.read_frame(within(2000)),
            Err(expected),
            "{sent}"
        );
        // 明示のacceptで次のpeerを受けられる。
        let mut next = connect(&mut pair.control, &nonce, Channel::Control);
        echo(&mut pair.control, &mut next);
    }
}

#[test]
fn deadlines_fail_closed() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    assert_eq!(pair.control.accept(within(50)), Err(Error::Timeout));
    let mut client = connect(&mut pair.control, &nonce, Channel::Control);
    pair.control.handshake_complete().unwrap();
    // frame境界の期限切れは接続を保つ。
    assert_eq!(pair.control.read_frame(within(50)), Err(Error::Timeout));
    echo(&mut pair.control, &mut client);
    // frameの途中の期限切れは切断する。
    client.write_all(&[9, 0]).unwrap();
    assert_eq!(pair.control.read_frame(within(100)), Err(Error::Timeout));
    assert_eq!(
        pair.control.read_frame(within(100)),
        Err(Error::NotConnected)
    );

    // 認証前は呼び出し側の期限が長くても2秒で切れる。
    let _stop = connect(&mut pair.stop, &nonce, Channel::Stop);
    let started = Instant::now();
    assert_eq!(pair.stop.read_frame(within(30_000)), Err(Error::Timeout));
    let elapsed = started.elapsed();
    assert!(
        elapsed >= Duration::from_millis(1800) && elapsed < Duration::from_secs(10),
        "{elapsed:?}"
    );
    assert_eq!(pair.stop.handshake_complete(), Err(Error::NotConnected));
}

#[test]
fn write_to_a_stalled_reader_times_out() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    let _client = connect(&mut pair.control, &nonce, Channel::Control);
    let mut result = Ok(());
    // clientが読まないのでbufferが埋まり、いずれ期限切れになる。
    for _ in 0..10_000 {
        result = pair.control.write_frame(&ping(), within(100));
        if result.is_err() {
            break;
        }
    }
    assert_eq!(result, Err(Error::Timeout));
    assert_eq!(
        pair.control.write_frame(&ping(), within(100)),
        Err(Error::NotConnected)
    );
}

#[test]
fn stop_channel_is_independent_of_blocked_control() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    let _control = connect(&mut pair.control, &nonce, Channel::Control);
    let mut stop = connect(&mut pair.stop, &nonce, Channel::Stop);
    pair.control.handshake_complete().unwrap();
    pair.stop.handshake_complete().unwrap();
    let canceller = pair.control.canceller();
    thread::scope(|scope| {
        let control = &mut pair.control;
        let blocked = scope.spawn(move || control.read_frame(within(30_000)));
        for _ in 0..20 {
            echo(&mut pair.stop, &mut stop);
        }
        wait_for_pending_io(&canceller, || blocked.is_finished());
        canceller.cancel().unwrap();
        assert_eq!(blocked.join().unwrap(), Err(Error::Closed));
    });
    assert_eq!(pair.control.accept(within(100)), Err(Error::Closed));
    echo(&mut pair.stop, &mut stop);
}

#[test]
fn connected_channel_is_not_replaced() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    let mut first = connect(&mut pair.control, &nonce, Channel::Control);
    assert!(open(&pipe_name(&nonce, Channel::Control), CLIENT_ACCESS).is_err());
    assert_eq!(
        pair.control.accept(within(100)),
        Err(Error::AlreadyConnected)
    );
    echo(&mut pair.control, &mut first);
}

#[test]
fn peer_information_comes_from_the_os() {
    let _guard = serial();
    let (mut pair, nonce) = bound();
    assert!(matches!(pair.control.peer(), Err(Error::NotConnected)));
    let client = connect(&mut pair.control, &nonce, Channel::Control);
    let sid = LogonSid::current().unwrap();
    for peer in [
        pair.control.peer().unwrap(),
        server_peer(client.as_handle()).unwrap(),
    ] {
        assert_eq!(peer.process_id, std::process::id());
        assert_eq!(peer.logon_sid.as_ref(), Some(&sid));
        assert!(peer.user_sid.starts_with("S-1-"));
    }
}

// {
//   "責務": "このprocessのhandle数を返す",
//   "処理": ["GetProcessHandleCountを呼ぶ"],
//   "引数": {},
//   "戻り値": {"count": "handle数"}
// }
fn handle_count() -> u32 {
    let mut count = 0;
    // SAFETY: 疑似handleとlocal変数への出力。
    assert_ne!(
        unsafe { GetProcessHandleCount(GetCurrentProcess(), &mut count) },
        0
    );
    count
}

// {
//   "責務": "接続、待機中の中断、closeを1巡する",
//   "処理": ["bindして接続する", "読込待ちを別threadから中断する", "全資源をdropする"],
//   "引数": {},
//   "戻り値": []
// }
fn cancel_cycle() {
    let (mut pair, nonce) = bound();
    let client = connect(&mut pair.control, &nonce, Channel::Control);
    let _peer = pair.control.peer().unwrap();
    for channel in [&mut pair.control, &mut pair.stop] {
        let canceller = channel.canceller();
        thread::scope(|scope| {
            let waiting = scope.spawn(|| {
                if channel.accept(within(5000)) == Err(Error::AlreadyConnected) {
                    channel.read_frame(within(5000)).map(|_| ())
                } else {
                    Err(Error::Closed)
                }
            });
            // 発行済みI/Oの中断経路を通すため、完了待ちになってから中断する。
            wait_for_pending_io(&canceller, || waiting.is_finished());
            canceller.cancel().unwrap();
            assert_eq!(waiting.join().unwrap(), Err(Error::Closed));
        });
    }
    drop(client);
    pair.control.close();
    pair.stop.close();
}

#[test]
fn cancel_and_close_do_not_leak_handles() {
    let _guard = serial();
    // 初回だけ確保されるhandleを計測から除く。
    for _ in 0..5 {
        cancel_cycle();
    }
    let before = handle_count();
    for _ in 0..100 {
        cancel_cycle();
    }
    let after = handle_count();
    assert!(after <= before, "handles {before} -> {after}");
}
