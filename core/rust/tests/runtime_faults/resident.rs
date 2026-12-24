//! 実行fileを起動し、pipeから操作する試験と計測です。

use std::ffi::{OsStr, OsString};
use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::{AsRawHandle, BorrowedHandle};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use ai_game_player_core::bootstrap::{launch, process_create_time, LaunchKey, LaunchedCore};
use ai_game_player_core::ipc_auth::{
    from_hex, mac, to_hex, verify_mac, Binding, Channels, IpcAuthority, OsEntropy, PeerKey,
    PeerProcess, Secret, Side, SystemClock,
};
use ai_game_player_core::ipc_windows::{
    pipe_name, BootNonce, Channel as PipeKind, LogonSid, PipePair, CLIENT_ACCESS,
};
use ai_game_player_core::protocol::{
    decode_frame, encode_frame, Auth, BudgetMs, Channel, Code, CoreState, Empty, Envelope, Hello,
    Hex32, Hex64, Message, RequestRearm, RequestStart, RequestStop, RequestTicket, Role,
    TicketPurpose, U64Text, WireId,
};
use ai_game_player_core::runtime::{AuthenticatedPipePair, Backend, Runtime};
use windows_sys::Win32::Foundation::{ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY};
use windows_sys::Win32::System::Pipes::PeekNamedPipe;
use windows_sys::Win32::System::Threading::GetCurrentProcess;

const PATIENCE_MS: u32 = 60_000;
const SECRET: [u8; 32] = [0x5a; 32];

// {
//   "責務": "子processを起動する試験を直列にする",
//   "処理": ["共有lockを取る"],
//   "引数": {},
//   "戻り値": {"guard": "lock"}
// }
fn serial() -> MutexGuard<'static, ()> {
    static LOCK: Mutex<()> = Mutex::new(());
    LOCK.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

// {
//   "責務": "1系統のclient接続",
//   "フィールド": {"pipe": "接続", "ids": "bootとsessionを持つ応答", "sequence": "次の連番", "generation": "最後に見た実行世代"}
// }
struct Link {
    pipe: File,
    ids: Option<Envelope>,
    sequence: u64,
    generation: u64,
}

impl Link {
    // {
    //   "責務": "pipeができるまで期限内で開き直す",
    //   "処理": ["個別の権利で開く"],
    //   "引数": {"nonce": "pipe名の乱数", "kind": "系統"},
    //   "戻り値": {"link": "未認証の接続"}
    // }
    fn open(nonce: [u8; 16], kind: PipeKind) -> Self {
        let name = pipe_name(&BootNonce::from_bytes(nonce), kind);
        let deadline = Instant::now() + Duration::from_millis(u64::from(PATIENCE_MS));
        let pipe = loop {
            let opened = OpenOptions::new()
                .read(true)
                .write(true)
                .access_mode(CLIENT_ACCESS)
                .open(&name);
            match opened {
                Ok(file) => break file,
                Err(error) => {
                    let retry = [ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY]
                        .iter()
                        .any(|code| error.raw_os_error() == Some(*code as i32));
                    assert!(retry && Instant::now() < deadline, "{error}");
                    thread::sleep(Duration::from_millis(1));
                }
            }
        };
        Self {
            pipe,
            ids: None,
            sequence: 1,
            generation: 0,
        }
    }

    // {
    //   "責務": "次に送るEnvelopeを作る",
    //   "処理": ["現在のbootとsessionと連番を付ける"],
    //   "引数": {"message": "本文"},
    //   "戻り値": {"envelope": "Envelope"}
    // }
    fn envelope(&mut self, message: Message) -> Envelope {
        let envelope = Envelope {
            message,
            boot_id: self.ids.as_ref().and_then(|e| e.boot_id.clone()),
            session_id: self.ids.as_ref().and_then(|e| e.session_id.clone()),
            run_generation: U64Text(self.generation),
            source_generation: U64Text(0),
            action_generation: U64Text(0),
            sequence: U64Text(self.sequence),
            correlation_id: WireId::try_from(format!("c-{}", self.sequence)).unwrap(),
            deadline_budget_ms: BudgetMs::try_from(10_000).unwrap(),
        };
        self.sequence += 1;
        envelope
    }

    // {
    //   "責務": "1件を送る",
    //   "処理": ["Envelopeを作って書く"],
    //   "引数": {"message": "本文"},
    //   "戻り値": []
    // }
    fn send(&mut self, message: Message) {
        let frame = encode_frame(&self.envelope(message)).unwrap();
        self.pipe.write_all(&frame).unwrap();
    }

    // {
    //   "責務": "1件を受ける",
    //   "処理": ["長さと本文を読んで復号し、実行世代を覚える"],
    //   "引数": {},
    //   "戻り値": {"envelope": "受信"}
    // }
    fn recv(&mut self) -> Envelope {
        let mut frame = vec![0; 4];
        self.pipe.read_exact(&mut frame).unwrap();
        let length = u32::from_le_bytes(frame[..].try_into().unwrap()) as usize;
        frame.resize(4 + length, 0);
        self.pipe.read_exact(&mut frame[4..]).unwrap();
        let envelope = decode_frame(&frame).unwrap();
        self.generation = envelope.run_generation.0;
        envelope
    }

    // {
    //   "責務": "送って1件受ける",
    //   "処理": ["send、recv"],
    //   "引数": {"message": "本文"},
    //   "戻り値": {"message": "応答の本文"}
    // }
    fn ask(&mut self, message: Message) -> Message {
        self.send(message);
        self.recv().message
    }

    // {
    //   "責務": "相互認証する",
    //   "処理": ["HELLO、CHALLENGE、AUTH、AUTH_OKを交換し、serverのMACを検証する"],
    //   "引数": {"channel": "系統", "join": "参加するsession"},
    //   "戻り値": {"session": "session ID"}
    // }
    fn authenticate(&mut self, channel: Channel, join: Option<Hex32>) -> Hex32 {
        let mut client_nonce = [0; 32];
        getrandom::fill(&mut client_nonce).unwrap();
        self.send(Message::Hello(Hello {
            client_nonce: Hex64::try_from(to_hex(&client_nonce)).unwrap(),
            role: Role::Control,
            channel,
            join_session_id: join.clone(),
        }));
        let challenge = self.recv();
        let Message::Challenge(body) = &challenge.message else {
            panic!("not a challenge");
        };
        let bytes = |value: &Hex32| from_hex::<16>(value.as_str()).unwrap();
        let binding = Binding {
            boot: bytes(challenge.boot_id.as_ref().unwrap()),
            key_id: bytes(&body.key_id),
            session: bytes(challenge.session_id.as_ref().unwrap()),
            role: Role::Control,
            channel,
            join: join.as_ref().map(bytes),
            client_nonce,
            server_nonce: from_hex(body.server_nonce.as_str()).unwrap(),
        };
        let secret = Secret::new(SECRET);
        let server_mac = from_hex(body.server_mac.as_str()).unwrap();
        assert!(verify_mac(&secret, Side::Server, &binding, &server_mac));
        self.ids = Some(challenge.clone());
        let proof = mac(&secret, Side::Client, &binding);
        self.send(Message::Auth(Auth {
            client_mac: Hex64::try_from(to_hex(&proof)).unwrap(),
        }));
        assert!(matches!(self.recv().message, Message::AuthOk(_)));
        challenge.session_id.unwrap()
    }
}

// {
//   "責務": "実行fileを起動する",
//   "処理": ["新しいbootとnonceを作り、自processを相手にして起動する"],
//   "引数": {},
//   "戻り値": {"core": "子processとnonce"}
// }
fn spawn() -> (LaunchedCore, [u8; 16]) {
    let (mut nonce, mut boot) = ([0; 16], [0; 16]);
    getrandom::fill(&mut nonce).unwrap();
    getrandom::fill(&mut boot).unwrap();
    // SAFETY: 疑似handleは常に有効で閉じない。
    let me = unsafe { BorrowedHandle::borrow_raw(GetCurrentProcess()) };
    let arguments = [OsString::from("--pipe-nonce"), to_hex(&nonce).into()];
    let core = launch(
        OsStr::new(env!("CARGO_BIN_EXE_ai-game-player-core")),
        &arguments,
        boot,
        vec![LaunchKey {
            key_id: [0x33; 16],
            role: Role::Control,
            channels: Channels {
                control: true,
                stop: true,
            },
            secret: Secret::new(SECRET),
            peer: me,
        }],
    )
    .unwrap();
    (core, nonce)
}

// {
//   "責務": "起動して2系統を認証する",
//   "処理": ["controlの後にstopを同じsessionへ参加させる"],
//   "引数": {},
//   "戻り値": {"resident": "子process、control、stop"}
// }
fn resident() -> (LaunchedCore, Link, Link) {
    let (core, nonce) = spawn();
    let mut control = Link::open(nonce, PipeKind::Control);
    let session = control.authenticate(Channel::Control, None);
    let mut stop = Link::open(nonce, PipeKind::Stop);
    stop.authenticate(Channel::Stop, Some(session));
    (core, control, stop)
}

// {
//   "責務": "停止要求のmessageを作る",
//   "処理": ["固定の理由を付ける"],
//   "引数": {},
//   "戻り値": {"message": "REQUEST_STOP"}
// }
fn request_stop() -> Message {
    Message::RequestStop(RequestStop {
        reason_code: Code::try_from("user".to_owned()).unwrap(),
    })
}

// {
//   "責務": "状態を問い合わせる",
//   "処理": ["GET_STATUSを送り、入力が許可されていないことを確認する"],
//   "引数": {"control": "control系"},
//   "戻り値": {"state": "動作状態と停止番号"}
// }
fn status(control: &mut Link) -> (CoreState, u64) {
    match control.ask(Message::GetStatus(Empty {})) {
        Message::Status(status) => {
            assert!(!status.input_authorized);
            (status.state, status.stop_sequence.0)
        }
        other => panic!("{other:?}"),
    }
}

// {
//   "責務": "REARMとSTARTを行ってRunningにする",
//   "処理": ["ticketを取り、受理を確認する"],
//   "引数": {"control": "control系"},
//   "戻り値": []
// }
fn run_fake(control: &mut Link) {
    let ticket =
        |control: &mut Link, purpose| match control.ask(Message::RequestTicket(RequestTicket {
            purpose,
            budget_ms: BudgetMs::try_from(10_000).unwrap(),
        })) {
            Message::Ticket(ticket) => ticket.ticket_id,
            other => panic!("{other:?}"),
        };
    let ticket_id = ticket(control, TicketPurpose::Rearm);
    let rearm = Message::RequestRearm(RequestRearm {
        ticket_id,
        expected_stop_sequence: U64Text(0),
    });
    assert!(matches!(control.ask(rearm), Message::CommandAccepted(_)));
    let ticket_id = ticket(control, TicketPurpose::Start);
    let start = Message::RequestStart(RequestStart { ticket_id });
    assert!(matches!(control.ask(start), Message::CommandAccepted(_)));
}

// {
//   "責務": "Stopの受付、latch、解放完了の3件を確認する",
//   "処理": ["順に受ける"],
//   "引数": {"stop": "停止系"},
//   "戻り値": []
// }
fn stopped(stop: &mut Link) {
    assert!(matches!(stop.recv().message, Message::CommandAccepted(_)));
    assert!(matches!(stop.recv().message, Message::StopLatched(_)));
    assert!(matches!(stop.recv().message, Message::BackendReleased(_)));
}

// {
//   "責務": "読まれていない受信byte数を返す",
//   "処理": ["PeekNamedPipeで調べる"],
//   "引数": {"pipe": "接続"},
//   "戻り値": {"bytes": "byte数"}
// }
fn unread(pipe: &File) -> u32 {
    let mut total = 0;
    // SAFETY: handleは借用中は有効。bufferは渡さず、出力先はlocal変数。
    let ok = unsafe {
        PeekNamedPipe(
            pipe.as_raw_handle(),
            std::ptr::null_mut(),
            0,
            std::ptr::null_mut(),
            &mut total,
            std::ptr::null_mut(),
        )
    };
    assert_ne!(ok, 0);
    total
}

// {
//   "責務": "control系の送信が詰まってもStopが効くことを確認する",
//   "処理": [
//     "応答を読まずにGET_STATUSを送り続けて、応答が増えなくなるまで待つ",
//     "Stopの受付がcontrolの書込み期限より十分早いことを確認する",
//     "controlを開いたまま終了コード0になること（詰まった書込みの期限切れ）を確認する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn stop_is_accepted_while_control_is_clogged() {
    const REQUESTS: u32 = 300;
    let _serial = serial();
    let (core, mut control, mut stop) = resident();
    run_fake(&mut control);
    for _ in 0..REQUESTS {
        control.send(Message::GetStatus(Empty {}));
    }
    let mut last = 0;
    loop {
        thread::sleep(Duration::from_millis(100));
        let now = unread(&control.pipe);
        if now > 0 && now == last {
            break;
        }
        last = now;
    }
    let asked = Instant::now();
    stop.send(request_stop());
    stopped(&mut stop);
    assert!(asked.elapsed() < Duration::from_secs(1));
    assert_eq!(core.wait(PATIENCE_MS).unwrap(), Some(0));
}

// {
//   "責務": "停止系のframeが1秒を超えて分かれて届いても受け付けることを確認する",
//   "処理": ["frameの前半だけを送り、1.2秒後に残りを送る"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn split_stop_frame_is_still_accepted() {
    let _serial = serial();
    let (core, control, mut stop) = resident();
    let frame = encode_frame(&stop.envelope(request_stop())).unwrap();
    stop.pipe.write_all(&frame[..10]).unwrap();
    thread::sleep(Duration::from_millis(1200));
    stop.pipe.write_all(&frame[10..]).unwrap();
    stopped(&mut stop);
    drop(control);
    assert_eq!(core.wait(PATIENCE_MS).unwrap(), Some(0));
}

// {
//   "責務": "解放がどのthreadから呼ばれたかを記録するbackend",
//   "フィールド": {"releases": "停止番号と呼出しthread"}
// }
#[derive(Clone, Default)]
struct ThreadBackend {
    releases: Arc<Mutex<Vec<(u64, thread::ThreadId)>>>,
}

impl Backend for ThreadBackend {
    // {
    //   "責務": "開始は何もしない",
    //   "処理": ["無視する"],
    //   "引数": {"_run_generation": "実行世代"},
    //   "戻り値": []
    // }
    fn start(&self, _run_generation: u64) {}

    // {
    //   "責務": "解放を記録する",
    //   "処理": ["停止番号と現在のthreadを足す"],
    //   "引数": {"stop_sequence": "停止番号"},
    //   "戻り値": {"released": "常にtrue"}
    // }
    fn release(&self, stop_sequence: u64) -> bool {
        let caller = thread::current().id();
        self.releases.lock().unwrap().push((stop_sequence, caller));
        true
    }
}

// {
//   "責務": "Running中のcontrolの切断が、切断を検知したthreadで解放することを確認する",
//   "処理": [
//     "このprocess内でRuntime::runを動かし、Startの後にcontrolだけを閉じる",
//     "解放が1回で、runを呼んだthreadの終了処理より前に行われたことを確認する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn control_disconnect_releases_on_the_serving_thread() {
    let _serial = serial();
    let (mut nonce, mut boot) = ([0; 16], [0; 16]);
    getrandom::fill(&mut nonce).unwrap();
    getrandom::fill(&mut boot).unwrap();
    // SAFETY: 疑似handleは常に有効で閉じない。
    let me = unsafe { BorrowedHandle::borrow_raw(GetCurrentProcess()) };
    let logon = LogonSid::current().unwrap();
    let key = PeerKey {
        role: Role::Control,
        key_id: [0x33; 16],
        secret: Secret::new(SECRET),
        channels: Channels {
            control: true,
            stop: true,
        },
        expected: PeerProcess::new(
            std::process::id(),
            process_create_time(me).unwrap(),
            logon.as_str(),
        ),
    };
    let authority = IpcAuthority::new(boot, vec![key], OsEntropy).unwrap();
    let pipes = PipePair::bind(&logon, &BootNonce::from_bytes(nonce)).unwrap();
    let backend = ThreadBackend::default();
    let served = backend.clone();
    let server = thread::spawn(move || {
        let deadline = Instant::now() + Duration::from_millis(u64::from(PATIENCE_MS));
        let pair = AuthenticatedPipePair::accept(pipes, authority, &SystemClock, deadline).unwrap();
        Runtime::run(pair, served, SystemClock)
    });
    let runner = server.thread().id();
    let mut control = Link::open(nonce, PipeKind::Control);
    let session = control.authenticate(Channel::Control, None);
    let mut stop = Link::open(nonce, PipeKind::Stop);
    stop.authenticate(Channel::Stop, Some(session));
    run_fake(&mut control);
    drop(control);
    assert!(server.join().unwrap().safe());
    let releases = backend.releases.lock().unwrap();
    assert_eq!(releases.len(), 1);
    assert_eq!(releases[0].0, 1);
    assert_ne!(releases[0].1, runner);
}

// {
//   "責務": "実processで認証からStop、切断後の終了までと、未認証Stopの拒否を確認する",
//   "処理": [
//     "Rearm、Start、Stopをpipeで行い、2段の応答を確認する",
//     "切断で終了コード0になること、認証していないStopで終了コード2になることを確認する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn resident_process_smoke() {
    let _serial = serial();
    let (core, mut control, mut stop) = resident();
    assert_eq!(status(&mut control), (CoreState::SafeIdle, 0));
    run_fake(&mut control);
    assert_eq!(status(&mut control), (CoreState::Running, 0));

    stop.send(request_stop());
    stopped(&mut stop);
    assert_eq!(status(&mut control), (CoreState::Stopped, 1));
    drop(control);
    assert_eq!(core.wait(PATIENCE_MS).unwrap(), Some(0));
    drop(stop);

    let (core, nonce) = spawn();
    let mut control = Link::open(nonce, PipeKind::Control);
    control.authenticate(Channel::Control, None);
    let mut stop = Link::open(nonce, PipeKind::Stop);
    // bootとsessionを知っていても、認証していない停止要求は受けず起動を失敗にする。
    stop.ids = control.ids.take();
    stop.sequence = 3;
    stop.send(request_stop());
    assert_eq!(core.wait(PATIENCE_MS).unwrap(), Some(2));
}

// {
//   "責務": "子processのworking setを読む",
//   "処理": ["tasklistのCSVの最後の列から数字を取り出す"],
//   "引数": {"process_id": "PID"},
//   "戻り値": {"kib": "KiB"}
// }
fn working_set_kib(process_id: u32) -> u64 {
    let filter = format!("PID eq {process_id}");
    let output = std::process::Command::new("tasklist")
        .args(["/FI", &filter, "/FO", "CSV", "/NH"])
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&output.stdout);
    let column = text.trim().rsplit("\",\"").next().unwrap();
    column
        .chars()
        .filter(char::is_ascii_digit)
        .collect::<String>()
        .parse()
        .unwrap()
}

// {
//   "責務": "分位と最大を1行で出す",
//   "処理": ["昇順に並べて順位で選ぶ"],
//   "引数": {"name": "項目", "values": "計測値"},
//   "戻り値": []
// }
fn report(name: &str, mut values: Vec<u64>) {
    values.sort_unstable();
    let at = |percent: usize| values[(values.len() * percent).div_ceil(100) - 1];
    println!(
        "{name}: p50={} p95={} p99={} max={} n={}",
        at(50),
        at(95),
        at(99),
        at(100),
        values.len()
    );
}

// {
//   "責務": "100回の起動で、起動時間、待機RAM、往復、停止受付を測る。手動で実行する",
//   "処理": [
//     "起動から2系統の認証まで、working set、GET_STATUSの往復、Stopの受付を毎回測る",
//     "期限内に終わらない起動はassertで失敗するので、完走ならtimeoutは0件"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
#[ignore = "manual measurement"]
fn measure_boot_rss_rtt_stop() {
    let _serial = serial();
    let (mut boot, mut memory, mut round_trip, mut stopping) =
        (Vec::new(), Vec::new(), Vec::new(), Vec::new());
    for _ in 0..100 {
        let started = Instant::now();
        let (core, mut control, mut stop) = resident();
        boot.push(started.elapsed().as_millis() as u64);
        memory.push(working_set_kib(core.process_id()));
        let asked = Instant::now();
        status(&mut control);
        round_trip.push(asked.elapsed().as_micros() as u64);
        let asked = Instant::now();
        stop.send(request_stop());
        assert!(matches!(stop.recv().message, Message::CommandAccepted(_)));
        stopping.push(asked.elapsed().as_micros() as u64);
        stop.recv();
        stop.recv();
        drop(control);
        assert_eq!(core.wait(PATIENCE_MS).unwrap(), Some(0));
    }
    report("boot_ms", boot);
    report("working_set_kib", memory);
    report("status_rtt_us", round_trip);
    report("stop_accept_us", stopping);
    println!("timeouts=0");
}
