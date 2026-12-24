//! 常駐Coreの停止優先、容量、切断、解放失敗の試験です（Issue #699）。OSの入力は行いません。

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Barrier, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use ai_game_player_core::ipc_auth::{Authorized, Clock, Disconnected};
use ai_game_player_core::protocol::{
    BackendKind, Channel, CoreState, Empty, Hex32, Message, Role, TicketPurpose, WireId,
    WorkerResult,
};
use ai_game_player_core::runtime::{Backend, FakeBackend, Reply, Runtime, QUEUE_CAPACITY};
use ai_game_player_core::runtime_state::{AuthorizedCommand, Command, CoreTick};

/// ownerを止める合図を置くthread名。
const OWNER: &str = "hung-owner";

// {
//   "責務": "手で進める時計。ownerのthreadは時刻の読取りで止められる",
//   "フィールド": {"base": "原点", "millis": "進めた時間", "gate": "ownerを止める2回の合図"}
// }
#[derive(Clone)]
struct FakeClock {
    base: Instant,
    millis: Arc<AtomicU64>,
    gate: Option<Arc<Barrier>>,
}

impl FakeClock {
    // {
    //   "責務": "止めない時計を作る",
    //   "処理": ["現在を原点にする"],
    //   "引数": {},
    //   "戻り値": {"clock": "時計"}
    // }
    fn new() -> Self {
        Self {
            base: Instant::now(),
            millis: Arc::default(),
            gate: None,
        }
    }
}

impl Clock for FakeClock {
    // {
    //   "責務": "手で進めた時刻を返す",
    //   "処理": ["ownerのthreadなら到着と再開の合図を待つ"],
    //   "引数": {},
    //   "戻り値": {"now": "時刻"}
    // }
    fn now(&self) -> Instant {
        if let Some(gate) = &self.gate {
            if thread::current().name() == Some(OWNER) {
                gate.wait();
                gate.wait();
            }
        }
        self.base + Duration::from_millis(self.millis.load(Ordering::SeqCst))
    }
}

// {
//   "責務": "1つのCoreと、その認証済みclient役",
//   "フィールド": {"core": "Core", "backend": "偽backend", "sequence": "次の連番"}
// }
struct Client<B = FakeBackend> {
    core: Arc<Runtime<B, FakeClock>>,
    backend: B,
    sequence: AtomicU64,
}

// {
//   "責務": "1文字を32回並べたIDを作る",
//   "処理": ["Hex32にする"],
//   "引数": {"digit": "hexの1文字"},
//   "戻り値": {"id": "Hex32"}
// }
fn hex(digit: &str) -> Hex32 {
    Hex32::try_from(digit.repeat(32)).unwrap()
}

// {
//   "責務": "対応IDを作る",
//   "処理": ["番号を付ける"],
//   "引数": {"number": "番号"},
//   "戻り値": {"id": "WireId"}
// }
fn id(number: u64) -> WireId {
    WireId::try_from(format!("c-{number}")).unwrap()
}

impl Client {
    // {
    //   "責務": "指定の時計でCoreを起動する",
    //   "処理": ["boot 1、session 2で作る"],
    //   "引数": {"clock": "時計"},
    //   "戻り値": {"client": "client役"}
    // }
    fn with_clock(clock: FakeClock) -> Self {
        Self::with(FakeBackend::default(), clock)
    }

    // {
    //   "責務": "止めない時計でCoreを起動する",
    //   "処理": ["with_clockを呼ぶ"],
    //   "引数": {},
    //   "戻り値": {"client": "client役"}
    // }
    fn new() -> Self {
        Self::with_clock(FakeClock::new())
    }
}

impl<B: Backend + Clone> Client<B> {
    // {
    //   "責務": "指定のbackendと時計でCoreを起動する",
    //   "処理": ["boot 1、session 2で作る"],
    //   "引数": {"backend": "効果の渡し先", "clock": "時計"},
    //   "戻り値": {"client": "client役"}
    // }
    fn with(backend: B, clock: FakeClock) -> Self {
        let core = Runtime::new(hex("1"), hex("2"), backend.clone(), clock);
        Self {
            core: Arc::new(core),
            backend,
            sequence: AtomicU64::new(3),
        }
    }

    // {
    //   "責務": "認可済み命令を作る",
    //   "処理": ["現在の実行世代、次の連番、1000 ms後の親期限を付ける"],
    //   "引数": {"command": "命令", "generation": "送信側が指す実行世代"},
    //   "戻り値": {"command": "認可済み命令"}
    // }
    fn command_at(&self, command: Command, generation: u64) -> AuthorizedCommand {
        let sequence = self.sequence.fetch_add(1, Ordering::SeqCst);
        AuthorizedCommand {
            role: Role::Control,
            channel: if command == Command::Stop {
                Channel::Stop
            } else {
                Channel::Control
            },
            boot_id: hex("1"),
            session_id: hex("2"),
            run_generation: generation,
            sequence,
            correlation_id: id(sequence),
            parent_expires: Some(CoreTick(self.core.now().0 + 1000)),
            command,
        }
    }

    // {
    //   "責務": "照会で現在の実行世代を知る",
    //   "処理": ["GET_STATUSの応答headerを読む"],
    //   "引数": {},
    //   "戻り値": {"generation": "実行世代"}
    // }
    fn generation(&self) -> u64 {
        let query = Authorized::Query(Message::GetStatus(Empty {}));
        self.core.submit(query, &id(0))[0].run_generation
    }

    // {
    //   "責務": "命令をqueueへ送る",
    //   "処理": ["現在の実行世代で送る"],
    //   "引数": {"command": "命令"},
    //   "戻り値": {"replies": "即時の応答"}
    // }
    fn send(&self, command: Command) -> Vec<Reply> {
        let command = self.command_at(command, self.generation());
        let correlation = command.correlation_id.clone();
        self.core.submit(Authorized::Command(command), &correlation)
    }

    // {
    //   "責務": "送ってownerに1件適用させる",
    //   "処理": ["send、step、応答の取り出し"],
    //   "引数": {"command": "命令"},
    //   "戻り値": {"message": "ownerの応答"}
    // }
    fn run(&self, command: Command) -> Message {
        assert!(self.send(command).is_empty());
        assert!(self.core.step());
        let mut replies = self.core.take_replies();
        assert_eq!(replies.len(), 1);
        replies.remove(0).message
    }

    // {
    //   "責務": "停止系のStopを送り、解放まで行う",
    //   "処理": ["受付の応答の後に解放の応答を足す"],
    //   "引数": {},
    //   "戻り値": {"replies": "受付と解放完了"}
    // }
    fn stop(&self) -> Vec<Message> {
        let command = self.command_at(Command::Stop, 0);
        let mut replies = self.core.stop(&command);
        replies.extend(self.core.release_reply(&command.correlation_id));
        replies.into_iter().map(|reply| reply.message).collect()
    }

    // {
    //   "責務": "指定用途のticketを取る",
    //   "処理": ["REQUEST_TICKETを適用する"],
    //   "引数": {"purpose": "用途"},
    //   "戻り値": {"ticket": "ticket ID"}
    // }
    fn ticket(&self, purpose: TicketPurpose) -> WireId {
        let message = self.run(Command::RequestTicket {
            purpose,
            budget_ms: 1000,
        });
        match message {
            Message::Ticket(ticket) => ticket.ticket_id,
            other => panic!("{other:?}"),
        }
    }

    // {
    //   "責務": "現在の停止番号を指すRearm命令を作る",
    //   "処理": ["ticketを取る"],
    //   "引数": {},
    //   "戻り値": {"command": "Rearm"}
    // }
    fn rearm_command(&self) -> Command {
        Command::Rearm {
            ticket_id: self.ticket(TicketPurpose::Rearm),
            expected_stop_sequence: self.core.status().stop_sequence.0,
        }
    }

    // {
    //   "責務": "Start命令を作る",
    //   "処理": ["ticketを取る"],
    //   "引数": {},
    //   "戻り値": {"command": "Start"}
    // }
    fn start_command(&self) -> Command {
        Command::Start {
            ticket_id: self.ticket(TicketPurpose::Start),
        }
    }

    // {
    //   "責務": "Rearmを成功させる",
    //   "処理": ["受理を確認する"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn rearm(&self) {
        let command = self.rearm_command();
        assert!(matches!(self.run(command), Message::CommandAccepted(_)));
    }
}

// {
//   "責務": "拒否の理由コードを読む",
//   "処理": ["COMMAND_REJECTEDであることを確認する"],
//   "引数": {"message": "応答"},
//   "戻り値": {"reason": "理由コード"}
// }
fn reason(message: &Message) -> String {
    match message {
        Message::CommandRejected(body) => body.reason_code.as_str().to_owned(),
        other => panic!("{other:?}"),
    }
}

// {
//   "責務": "起動からStopまでの経路と2段の応答を確認する",
//   "処理": ["SafeIdle、Rearm、Start、Stop、重複Stopを順に確認し、停止の反映後は再びStartできることを確認する"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn boot_rearm_start_stop() {
    let client = Client::new();
    let status = client.core.status();
    assert_eq!(status.state, CoreState::SafeIdle);
    assert!(!status.armed && !status.input_authorized);
    assert_eq!(status.backend_kind, BackendKind::Fake);
    client.rearm();
    let start = client.start_command();
    assert!(matches!(client.run(start), Message::CommandAccepted(_)));
    assert_eq!(client.core.status().state, CoreState::Running);
    assert!(!client.core.status().input_authorized);
    assert_eq!(client.backend.starts(), [1]);

    for _ in 0..2 {
        let replies = client.stop();
        assert!(matches!(
            replies[..],
            [
                Message::CommandAccepted(_),
                Message::StopLatched(_),
                Message::BackendReleased(_)
            ]
        ));
    }
    let status = client.core.status();
    assert_eq!(status.state, CoreState::Stopped);
    assert_eq!(status.stop_sequence.0, 1);
    assert_eq!(client.backend.releases(), [1]);

    // 反映済みの停止が、次のCommandを捨て続けないことを確認する。
    client.rearm();
    let start = client.start_command();
    assert!(matches!(client.run(start), Message::CommandAccepted(_)));
    assert_eq!(client.backend.starts().len(), 2);
}

// {
//   "責務": "queueが満杯でownerが止まっていても、Stopが先に効くことを確認する",
//   "処理": [
//     "ownerを時刻の読取りで止め、queueを128件まで詰めてbusyを確認する",
//     "ownerが止まったままStopの受付とlatchを観測し、再開後のStartが0件であることを確認する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn full_queue_and_hung_owner_do_not_delay_stop() {
    let gate = Arc::new(Barrier::new(2));
    let mut clock = FakeClock::new();
    clock.gate = Some(gate.clone());
    let client = Client::with_clock(clock);
    client.rearm();
    let start = client.start_command();
    for _ in 0..QUEUE_CAPACITY {
        assert!(client.send(start.clone()).is_empty());
    }
    assert_eq!(reason(&client.send(start.clone())[0].message), "busy");

    let core = client.core.clone();
    let owner = thread::Builder::new()
        .name(OWNER.to_owned())
        .spawn(move || core.step())
        .unwrap();
    // ownerは1件取り出して止まっている。
    gate.wait();
    assert!(client.send(start).is_empty());
    let replies = client.core.stop(&client.command_at(Command::Stop, 0));
    assert!(matches!(replies[0].message, Message::CommandAccepted(_)));
    assert_eq!(client.core.status().state, CoreState::Stopped);
    let purged = client.core.take_replies();
    assert_eq!(purged.len(), QUEUE_CAPACITY);
    assert!(purged
        .iter()
        .all(|reply| reason(&reply.message) == "stopped"));
    gate.wait();
    assert!(owner.join().unwrap());
    assert!(!client.core.step());
    assert_eq!(reason(&client.core.take_replies()[0].message), "stopped");
    assert!(client.backend.starts().is_empty());
}

// {
//   "責務": "停止がatomicだけ進んだ状態で、ownerがStartとRearmを確定しないことを確認する",
//   "処理": ["queueへ積んだ後にfenceだけを行い、stepする。確定直前の再確認を外すと失敗する"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn fenced_start_and_rearm_are_dropped() {
    let client = Client::new();
    let rearm = client.rearm_command();
    assert!(client.send(rearm).is_empty());
    client.core.fence();
    assert!(client.core.step());
    assert_eq!(reason(&client.core.take_replies()[0].message), "stopped");
    assert_eq!(client.generation(), 0);

    let client = Client::new();
    client.rearm();
    let start = client.start_command();
    assert!(client.send(start).is_empty());
    client.core.fence();
    assert_eq!(client.core.status().state, CoreState::Stopped);
    assert!(client.core.step());
    assert_eq!(reason(&client.core.take_replies()[0].message), "stopped");
    assert!(client.backend.starts().is_empty());
}

// {
//   "責務": "停止とRearm、Startの15通りの順序を1000回繰り返し、停止の後に開始しないことを確認する",
//   "処理": [
//     "停止の位置（送信前、送信後、送信後のfence、送信前のfence、適用後）と命令の種類を順に変える",
//     "停止より後に適用した命令で開始が増えないこと、古い世代の開始が無いことを確認する",
//     "明示のRearmの後だけ新しい世代で開始できることを確認する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn thousand_interleavings_never_start_after_stop() {
    let client = Client::new();
    for round in 0..1000_u32 {
        let rearm_first = round % 3 != 0;
        if rearm_first {
            client.rearm();
        }
        let command = if rearm_first {
            client.start_command()
        } else {
            client.rearm_command()
        };
        let before = client.backend.starts();
        let generation = client.generation();
        let mut started_before_stop = false;
        match round / 3 % 5 {
            0 => {
                client.stop();
                client.send(command);
                client.core.step();
            }
            1 => {
                client.send(command);
                client.stop();
                client.core.step();
            }
            2 => {
                client.send(command);
                client.core.fence();
                client.core.step();
                client.stop();
            }
            3 => {
                client.core.fence();
                client.send(command);
                client.core.step();
                client.stop();
            }
            _ => {
                client.send(command);
                client.core.step();
                started_before_stop = rearm_first;
                client.stop();
            }
        }
        client.core.take_replies();
        let mut expected = before;
        if started_before_stop {
            expected.push(generation);
        }
        assert_eq!(client.backend.starts(), expected, "round {round}");
        let status = client.core.status();
        assert!(!status.armed, "round {round}");
        assert_ne!(status.state, CoreState::Running, "round {round}");
    }
    client.rearm();
    let generation = client.generation();
    let start = client.start_command();
    assert!(matches!(client.run(start), Message::CommandAccepted(_)));
    assert_eq!(client.backend.starts().last(), Some(&generation));
}

// {
//   "責務": "fenceの後に積まれ、停止の反映より先にownerが取り出すStartを捨てることを確認する",
//   "処理": ["fence、送信、stepの順に行う。反映済み番号との比較を外すと失敗する"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn start_sent_after_fence_is_dropped_until_stop_is_applied() {
    let client = Client::new();
    client.rearm();
    let start = client.start_command();
    client.core.fence();
    assert!(client.send(start).is_empty());
    assert!(client.core.step());
    assert_eq!(reason(&client.core.take_replies()[0].message), "stopped");
    assert!(client.backend.starts().is_empty());
}

// {
//   "責務": "解放を止めて呼出し回数を数えるbackend",
//   "フィールド": {"calls": "解放の呼出し回数", "open": "解放を進める合図"}
// }
#[derive(Clone, Default)]
struct GateBackend {
    calls: Arc<AtomicU64>,
    open: Arc<(Mutex<bool>, Condvar)>,
}

impl Backend for GateBackend {
    // {
    //   "責務": "開始は何もしない",
    //   "処理": ["無視する"],
    //   "引数": {"_run_generation": "実行世代"},
    //   "戻り値": []
    // }
    fn start(&self, _run_generation: u64) {}

    // {
    //   "責務": "呼出しを数えて合図まで待つ",
    //   "処理": ["回数を足し、条件変数で待つ"],
    //   "引数": {"_stop_sequence": "停止番号"},
    //   "戻り値": {"released": "常にtrue"}
    // }
    fn release(&self, _stop_sequence: u64) -> bool {
        self.calls.fetch_add(1, Ordering::SeqCst);
        let (open, changed) = &*self.open;
        let guard = open.lock().unwrap();
        drop(changed.wait_while(guard, |open| !*open).unwrap());
        true
    }
}

// {
//   "責務": "並行する解放が同じ停止番号を2回解放しないことを確認する",
//   "処理": ["1つ目の解放をbackendで止め、2つ目を呼んでも回数が増えないことを確認する"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn concurrent_release_calls_backend_once() {
    let client = Client::with(GateBackend::default(), FakeClock::new());
    client.rearm();
    client.core.stop(&client.command_at(Command::Stop, 0));
    let release = || {
        let core = client.core.clone();
        thread::spawn(move || core.release())
    };
    let first = release();
    while client.backend.calls.load(Ordering::SeqCst) == 0 {
        thread::yield_now();
    }
    let second = release();
    // 直列化が無ければ、2つ目はこの間にbackendへ届く。
    thread::sleep(Duration::from_millis(100));
    assert_eq!(client.backend.calls.load(Ordering::SeqCst), 1);
    let (open, changed) = &*client.backend.open;
    *open.lock().unwrap() = true;
    changed.notify_all();
    assert_eq!(first.join().unwrap(), Some(1));
    assert_eq!(second.join().unwrap(), Some(1));
    assert_eq!(client.backend.calls.load(Ordering::SeqCst), 1);
}

// {
//   "責務": "期限100の普通Commandはnow100で拒否し、Stopは受けることを確認する",
//   "処理": ["偽の時計を100 msへ進める"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn expired_command_is_rejected_but_stop_is_accepted() {
    let clock = FakeClock::new();
    let millis = clock.millis.clone();
    let client = Client::with_clock(clock);
    let mut command = client.command_at(
        Command::RequestTicket {
            purpose: TicketPurpose::Rearm,
            budget_ms: 1000,
        },
        0,
    );
    command.parent_expires = Some(CoreTick(100));
    let mut stop = client.command_at(Command::Stop, 0);
    stop.parent_expires = Some(CoreTick(100));
    let correlation = command.correlation_id.clone();
    client
        .core
        .submit(Authorized::Command(command), &correlation);
    millis.store(100, Ordering::SeqCst);
    client.core.step();
    assert_eq!(
        reason(&client.core.take_replies()[0].message),
        "command_expired"
    );
    assert!(matches!(
        client.core.stop(&stop)[0].message,
        Message::CommandAccepted(_)
    ));
}

// {
//   "責務": "違う相手のStopとworkerの結果が何も変えないことを確認する",
//   "処理": ["boot、session、role、channelを変えたStopを送り、queueと状態が残ることを確認する"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn foreign_stop_and_worker_result_change_nothing() {
    let client = Client::new();
    client.rearm();
    let start = client.start_command();
    client.send(start);
    let forge: [fn(&mut AuthorizedCommand); 4] = [
        |c| c.boot_id = hex("9"),
        |c| c.session_id = hex("9"),
        |c| c.role = Role::WorkerResult,
        |c| c.channel = Channel::Control,
    ];
    for change in forge {
        let mut stop = client.command_at(Command::Stop, 0);
        change(&mut stop);
        assert_eq!(reason(&client.core.stop(&stop)[0].message), "role_channel");
    }
    let result = WorkerResult {
        job_id: id(1),
        ticket_id: id(2),
        result_ref: id(3),
    };
    let authorized = Authorized::WorkerResult(result.clone());
    assert!(client.core.submit(authorized, &id(4)).is_empty());
    assert_eq!(client.core.worker_result(), Some(result));
    assert!(client.backend.starts().is_empty());
    assert!(client.core.status().armed);
    client.core.step();
    assert_eq!(client.backend.starts(), [1]);
}

// {
//   "責務": "切断の内容を作る",
//   "処理": ["値を並べる"],
//   "引数": {"role": "role", "channel": "系統", "session": "sessionの1文字"},
//   "戻り値": {"disconnected": "切断"}
// }
fn gone(role: Role, channel: Channel, session: &str) -> Disconnected {
    Disconnected {
        role,
        channel,
        session_id: hex(session),
        session_revoked: channel == Channel::Control,
    }
}

// {
//   "責務": "現在のsessionの切断とworkerの失敗で停止し、再起動後に古い命令が使えないことを確認する",
//   "処理": [
//     "別sessionとworkerの切断は無視する",
//     "両系統の切断とworkerの失敗でlatchする",
//     "新しいbootのCoreは古い命令を拒否する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn disconnect_latches_and_restart_rejects_old_ticket() {
    for channel in [Channel::Control, Channel::Stop] {
        let client = Client::new();
        client.rearm();
        let start = client.start_command();
        assert!(!client.core.disconnect(&gone(Role::Control, channel, "9")));
        assert!(!client
            .core
            .disconnect(&gone(Role::WorkerResult, Channel::Control, "2")));
        assert!(client.core.status().armed);
        assert!(client.core.disconnect(&gone(Role::Control, channel, "2")));
        assert_eq!(client.core.status().state, CoreState::Stopped);
        assert_eq!(client.backend.releases(), [1]);
        assert_eq!(reason(&client.run(start)), "not_armed");
        assert!(client.backend.starts().is_empty());
    }

    let old = Client::new();
    old.rearm();
    let start = old.start_command();
    let stale = old.command_at(start, 1);
    old.core.worker_failed();
    assert_eq!(old.core.status().state, CoreState::Stopped);

    let backend = FakeBackend::default();
    let next = Runtime::new(hex("7"), hex("8"), backend.clone(), FakeClock::new());
    assert_eq!(next.status().state, CoreState::SafeIdle);
    assert!(!next.status().armed);
    let correlation = stale.correlation_id.clone();
    next.submit(Authorized::Command(stale), &correlation);
    next.step();
    assert_eq!(reason(&next.take_replies()[0].message), "session_mismatch");
    assert!(backend.starts().is_empty());
}

// {
//   "責務": "解放に失敗した停止を安全な完了にしないことを確認する",
//   "処理": [
//     "解放失敗ではBACKEND_RELEASEDを返さず、Rearmはnot_releasedになる",
//     "終了も失敗を返し、終了後のCommandは拒否する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn failed_release_is_never_reported_safe() {
    let client = Client::new();
    client.rearm();
    let start = client.start_command();
    client.run(start);
    client.backend.fail_release(true);
    assert!(matches!(
        client.stop()[..],
        [Message::CommandAccepted(_), Message::StopLatched(_)]
    ));
    let rearm = client.rearm_command();
    assert_eq!(reason(&client.run(rearm)), "not_released");
    assert!(!client.core.shutdown());
    assert_eq!(
        reason(&client.send(Command::Start { ticket_id: id(1) })[0].message),
        "shutting_down"
    );
    client.backend.fail_release(false);
    assert!(client.core.shutdown());
}

// 実processの試験はWindowsだけで行う。
#[cfg(windows)]
#[path = "runtime_faults/resident.rs"]
mod resident;
