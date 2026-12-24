//! 認証済みCommandを有界queueへ流し、停止を別経路で先に効かせる常駐Coreです（Issue #699）。
//!
//! 持つbackendはFakeBackendだけで、OSの入力は行いません。`input_authorized`は常にfalseです。
//! 設計: `doc/design/issue-699-rust-runtime.md`。

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use crate::ipc_auth::{Authorized, Clock, Disconnected};
use crate::protocol::{
    BackendKind, Channel, Code, CommandAccepted, CommandRejected, CoreState, Hex32, Message, Role,
    Status, StopSequence, Ticket, U64Text, WireId, WorkerResult,
};
use crate::runtime_state::{
    backend_event, set_channel, transition, AuthorizedCommand, BackendEvent, BackendPhase, Command,
    CoreTick, Effect, Event, State, Transition,
};

#[cfg(windows)]
mod resident;
#[cfg(windows)]
pub use resident::{AuthenticatedPipePair, ShutdownReport};

/// 普通Commandのqueueの容量。
pub const QUEUE_CAPACITY: usize = 128;
/// 送信待ちの応答の上限。超えたら接続を切ります。
pub const OUTBOX_CAPACITY: usize = 2 * QUEUE_CAPACITY;

// {
//   "責務": "Coreが効果を渡す先。Coreは実装の中身を知らない",
//   "フィールド": {}
// }
pub trait Backend: Send + Sync + 'static {
    // {
    //   "責務": "開始の効果を受ける。Stateのlock中に呼ぶので待たない",
    //   "処理": ["実装ごとに開始を記録する"],
    //   "引数": {"run_generation": "開始した実行世代"},
    //   "戻り値": []
    // }
    fn start(&self, run_generation: u64);

    // {
    //   "責務": "停止番号に対応する解放を行う",
    //   "処理": ["実装ごとに解放する"],
    //   "引数": {"stop_sequence": "停止番号"},
    //   "戻り値": {"released": "解放を完了できたらtrue"}
    // }
    fn release(&self, stop_sequence: u64) -> bool;
}

// {
//   "責務": "呼出しを記録するだけの偽backend。複製は同じ記録を共有する",
//   "フィールド": {"starts": "開始した実行世代", "releases": "解放した停止番号", "failing": "解放を失敗させる"}
// }
#[derive(Clone, Debug, Default)]
pub struct FakeBackend {
    starts: Arc<Mutex<Vec<u64>>>,
    releases: Arc<Mutex<Vec<u64>>>,
    failing: Arc<AtomicBool>,
}

impl FakeBackend {
    // {
    //   "責務": "開始の記録を返す",
    //   "処理": ["記録を複製する"],
    //   "引数": {},
    //   "戻り値": {"starts": "開始した実行世代の順"}
    // }
    pub fn starts(&self) -> Vec<u64> {
        lock(&self.starts).clone()
    }

    // {
    //   "責務": "解放の記録を返す",
    //   "処理": ["記録を複製する"],
    //   "引数": {},
    //   "戻り値": {"releases": "解放した停止番号の順"}
    // }
    pub fn releases(&self) -> Vec<u64> {
        lock(&self.releases).clone()
    }

    // {
    //   "責務": "解放の失敗を模擬する",
    //   "処理": ["flagを設定する"],
    //   "引数": {"failing": "trueなら以後の解放は失敗する"},
    //   "戻り値": []
    // }
    pub fn fail_release(&self, failing: bool) {
        self.failing.store(failing, Ordering::SeqCst);
    }
}

impl Backend for FakeBackend {
    // {
    //   "責務": "開始を記録する",
    //   "処理": ["実行世代を追加する"],
    //   "引数": {"run_generation": "開始した実行世代"},
    //   "戻り値": []
    // }
    fn start(&self, run_generation: u64) {
        lock(&self.starts).push(run_generation);
    }

    // {
    //   "責務": "解放を記録する",
    //   "処理": ["失敗指定なら何もせず失敗を返す", "停止番号を追加する"],
    //   "引数": {"stop_sequence": "停止番号"},
    //   "戻り値": {"released": "失敗指定でなければtrue"}
    // }
    fn release(&self, stop_sequence: u64) -> bool {
        if self.failing.load(Ordering::SeqCst) {
            return false;
        }
        lock(&self.releases).push(stop_sequence);
        true
    }
}

// {
//   "責務": "1件の応答。Envelopeの残りの値は送信側が付ける",
//   "フィールド": {"correlation_id": "要求の対応ID", "run_generation": "応答時の実行世代", "message": "本文"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Reply {
    pub correlation_id: WireId,
    pub run_generation: u64,
    pub message: Message,
}

// {
//   "責務": "ownerを待つ普通Command",
//   "フィールド": {"epoch": "受付時の停止番号", "command": "認可済み命令"}
// }
struct Queued {
    epoch: u64,
    command: AuthorizedCommand,
}

// {
//   "責務": "有界queueと終了の指示",
//   "フィールド": {"items": "待ちCommand", "closed": "受付を終了した"}
// }
#[derive(Default)]
struct Queue {
    items: VecDeque<Queued>,
    closed: bool,
}

// {
//   "責務": "GET_STATUSが使う最新の状態1件",
//   "フィールド": {"mode": "動作状態", "armed": "開始を受けるか", "stop_sequence": "停止番号", "run_generation": "実行世代"}
// }
#[derive(Clone, Copy)]
struct Snapshot {
    mode: CoreState,
    armed: bool,
    stop_sequence: u64,
    run_generation: u64,
}

impl From<&State> for Snapshot {
    // {
    //   "責務": "状態からsnapshotを作る",
    //   "処理": ["4つの値を写す"],
    //   "引数": {"state": "現在の状態"},
    //   "戻り値": {"snapshot": "写し"}
    // }
    fn from(state: &State) -> Self {
        Self {
            mode: state.mode,
            armed: state.armed,
            stop_sequence: state.stop_sequence,
            run_generation: state.run_generation,
        }
    }
}

// {
//   "責務": "lockを取る。panicの後も停止できるようにpoisonは無視する（遷移は純粋で中途半端にならない）",
//   "処理": ["lockしてpoisonなら中身を取り出す"],
//   "引数": {"mutex": "対象"},
//   "戻り値": {"guard": "lock"}
// }
fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

// {
//   "責務": "固定の理由コードを持つ拒否を作る",
//   "処理": ["COMMAND_REJECTEDにする"],
//   "引数": {"correlation_id": "対応ID", "run_generation": "実行世代", "reason": "固定の英数と_"},
//   "戻り値": {"reply": "拒否の応答"}
// }
fn rejected(correlation_id: &WireId, run_generation: u64, reason: &str) -> Reply {
    Reply {
        correlation_id: correlation_id.clone(),
        run_generation,
        message: Message::CommandRejected(CommandRejected {
            request_id: correlation_id.clone(),
            reason_code: Code::try_from(reason.to_owned()).expect("fixed reason code"),
        }),
    }
}

// {
//   "責務": "受理の応答を作る",
//   "処理": ["COMMAND_ACCEPTEDにする"],
//   "引数": {"correlation_id": "対応ID", "run_generation": "実行世代"},
//   "戻り値": {"reply": "受理の応答"}
// }
fn accepted(correlation_id: &WireId, run_generation: u64) -> Reply {
    Reply {
        correlation_id: correlation_id.clone(),
        run_generation,
        message: Message::CommandAccepted(CommandAccepted {
            request_id: correlation_id.clone(),
        }),
    }
}

// {
//   "責務": "1 sessionのCore。状態、queue、停止番号、backendを持つ",
//   "フィールド": {
//     "boot_id": "Core起動ID", "session_id": "Session ID", "clock": "時計", "origin": "Core時刻の原点",
//     "backend": "効果の渡し先", "core": "状態の正本", "queue": "有界queue", "ready": "queueの通知",
//     "outbox": "送信待ちの応答", "replied": "outboxの通知", "overflowed": "outboxが溢れた",
//     "snapshot": "最新の状態", "releasing": "解放の呼出しを1つずつにする", "stop_epoch": "受けた停止の番号", "applied_epoch": "状態へ反映した番号",
//     "worker_result": "読むだけの最新worker結果"
//   }
// }
pub struct Runtime<B, C> {
    boot_id: Hex32,
    session_id: Hex32,
    clock: C,
    origin: Instant,
    backend: B,
    core: Mutex<State>,
    queue: Mutex<Queue>,
    ready: Condvar,
    outbox: Mutex<VecDeque<Reply>>,
    replied: Condvar,
    overflowed: AtomicBool,
    snapshot: Mutex<Snapshot>,
    releasing: Mutex<()>,
    stop_epoch: AtomicU64,
    applied_epoch: AtomicU64,
    worker_result: Mutex<Option<WorkerResult>>,
}

impl<B: Backend, C: Clock> Runtime<B, C> {
    // {
    //   "責務": "両系統が認証済みのsessionを、入力を許さない起動状態で作る",
    //   "処理": ["State::newに2系統の接続を反映する。保存した状態は読まない"],
    //   "引数": {"boot_id": "Core起動ID", "session_id": "Session ID", "backend": "効果の渡し先", "clock": "時計"},
    //   "戻り値": {"runtime": "SafeIdle・latch・未arm"}
    // }
    pub fn new(boot_id: Hex32, session_id: Hex32, backend: B, clock: C) -> Self {
        let state = State::new(boot_id.clone(), session_id.clone());
        let state = set_channel(&state, Channel::Control, true).state;
        let state = set_channel(&state, Channel::Stop, true).state;
        let origin = clock.now();
        Self {
            boot_id,
            session_id,
            clock,
            origin,
            backend,
            snapshot: Mutex::new(Snapshot::from(&state)),
            core: Mutex::new(state),
            queue: Mutex::default(),
            ready: Condvar::new(),
            outbox: Mutex::default(),
            replied: Condvar::new(),
            overflowed: AtomicBool::new(false),
            releasing: Mutex::new(()),
            stop_epoch: AtomicU64::new(0),
            applied_epoch: AtomicU64::new(0),
            worker_result: Mutex::new(None),
        }
    }

    // {
    //   "責務": "起点からの経過msを返す。認可の親期限と状態機械で同じ原点を使う",
    //   "処理": ["注入した時計を読む"],
    //   "引数": {},
    //   "戻り値": {"now": "Core時刻"}
    // }
    pub fn now(&self) -> CoreTick {
        let elapsed = self.clock.now().saturating_duration_since(self.origin);
        CoreTick(u64::try_from(elapsed.as_millis()).unwrap_or(u64::MAX))
    }

    // {
    //   "責務": "最新のsnapshotから即応する。owner、queue、I/Oを待たない",
    //   "処理": ["未反映の停止があればStopped・未armとして返す"],
    //   "引数": {},
    //   "戻り値": {"status": "input_authorized=falseのSTATUS"}
    // }
    pub fn status(&self) -> Status {
        self.status_of(*lock(&self.snapshot))
    }

    // {
    //   "責務": "snapshotをwireのSTATUSにする",
    //   "処理": ["停止番号の反映待ちを上書きする"],
    //   "引数": {"snapshot": "最新の状態"},
    //   "戻り値": {"status": "STATUS"}
    // }
    fn status_of(&self, snapshot: Snapshot) -> Status {
        let fenced =
            self.stop_epoch.load(Ordering::SeqCst) != self.applied_epoch.load(Ordering::SeqCst);
        Status {
            state: if fenced {
                CoreState::Stopped
            } else {
                snapshot.mode
            },
            armed: snapshot.armed && !fenced,
            stop_sequence: U64Text(snapshot.stop_sequence),
            input_authorized: false,
            backend_kind: BackendKind::Fake,
        }
    }

    // {
    //   "責務": "認可済みmessageを受ける",
    //   "処理": [
    //     "照会は即答する",
    //     "普通Commandは停止番号を記録してqueueへ積み、満杯はbusyで拒否する",
    //     "Stopは停止の経路へ回し、worker結果は読むだけの欄へ置く"
    //   ],
    //   "引数": {"authorized": "auth層の認可結果", "correlation_id": "要求の対応ID"},
    //   "戻り値": {"replies": "即時の応答。queueに入ったCommandは空"}
    // }
    pub fn submit(&self, authorized: Authorized, correlation_id: &WireId) -> Vec<Reply> {
        match authorized {
            Authorized::Query(message) => {
                let snapshot = *lock(&self.snapshot);
                let generation = snapshot.run_generation;
                if matches!(message, Message::Ping(_)) {
                    return vec![accepted(correlation_id, generation)];
                }
                vec![Reply {
                    correlation_id: correlation_id.clone(),
                    run_generation: generation,
                    message: Message::Status(self.status_of(snapshot)),
                }]
            }
            Authorized::WorkerResult(result) => {
                *lock(&self.worker_result) = Some(result);
                Vec::new()
            }
            Authorized::Command(command) if command.command == Command::Stop => self.stop(&command),
            Authorized::Command(command) => {
                let generation = lock(&self.snapshot).run_generation;
                let mut queue = lock(&self.queue);
                let reason = if queue.closed {
                    "shutting_down"
                } else if queue.items.len() >= QUEUE_CAPACITY {
                    "busy"
                } else {
                    let epoch = self.stop_epoch.load(Ordering::SeqCst);
                    queue.items.push_back(Queued { epoch, command });
                    self.ready.notify_one();
                    return Vec::new();
                };
                vec![rejected(&command.correlation_id, generation, reason)]
            }
        }
    }

    // {
    //   "責務": "ownerとして待ちCommandを1件適用する",
    //   "処理": [
    //     "取り出して現在時刻で遷移を計算する",
    //     "確定とFakeStartの直前に停止番号を比べ、受付後に進んだか未反映の停止があれば何も反映しない",
    //     "反映した通知を応答にする"
    //   ],
    //   "引数": {},
    //   "戻り値": {"processed": "取り出すCommandがあればtrue"}
    // }
    pub fn step(&self) -> bool {
        let Some(item) = lock(&self.queue).items.pop_front() else {
            return false;
        };
        let now = self.now();
        let correlation_id = &item.command.correlation_id;
        let mut core = lock(&self.core);
        let next = transition(&core, &item.command, now);
        // 停止はStateのlockより先に番号を進めるので、ここで比べれば待っている停止を追い越さない。
        // 番号を進めた後に積まれたCommandは新しい番号を持つため、反映済みの番号とも比べる。
        let epoch = self.stop_epoch.load(Ordering::SeqCst);
        if item.epoch != epoch || epoch != self.applied_epoch.load(Ordering::SeqCst) {
            let generation = core.run_generation;
            drop(core);
            self.push_reply(rejected(correlation_id, generation, "stopped"));
            return true;
        }
        let mut release = false;
        for effect in &next.effects {
            match effect {
                Effect::FakeStart { run_generation } => self.backend.start(*run_generation),
                Effect::FakeStop { .. } => release = true,
            }
        }
        let replies = self.replies(&next, correlation_id);
        self.commit(&mut core, next.state);
        drop(core);
        for reply in replies {
            self.push_reply(reply);
        }
        if release {
            self.release();
        }
        true
    }

    // {
    //   "責務": "状態の通知をwireの応答へ対応させる",
    //   "処理": ["ticket、受理、拒否を作る。停止と解放の通知は停止の経路が作る"],
    //   "引数": {"next": "遷移結果", "correlation_id": "対応ID"},
    //   "戻り値": {"replies": "応答"}
    // }
    fn replies(&self, next: &Transition, correlation_id: &WireId) -> Vec<Reply> {
        let generation = next.state.run_generation;
        next.events
            .iter()
            .filter_map(|event| match event {
                Event::TicketIssued(ticket) => Some(Reply {
                    correlation_id: correlation_id.clone(),
                    run_generation: generation,
                    message: Message::Ticket(Ticket {
                        ticket_id: ticket.id.clone(),
                        purpose: ticket.purpose,
                        expires_core_ms: U64Text(ticket.expires.0),
                    }),
                }),
                Event::Rearmed { .. } | Event::StartAccepted { .. } => {
                    Some(accepted(correlation_id, generation))
                }
                Event::Rejected { reason } => {
                    Some(rejected(correlation_id, generation, reason.code()))
                }
                Event::Errored => Some(rejected(correlation_id, generation, "error_state")),
                _ => None,
            })
            .collect()
    }

    // {
    //   "責務": "停止の意思を、lockを取らずに先に立てる。必ず状態への反映が続く",
    //   "処理": ["停止番号を進める。溢れる場合は受付を閉じる"],
    //   "引数": {},
    //   "戻り値": []
    // }
    pub fn fence(&self) {
        let advanced = self
            .stop_epoch
            .fetch_update(Ordering::SeqCst, Ordering::SeqCst, |n| n.checked_add(1));
        if advanced.is_err() {
            lock(&self.queue).closed = true;
        }
    }

    // {
    //   "責務": "停止を最優先で状態へ反映する",
    //   "処理": ["停止番号を進める", "待ちCommandを全て失効させる", "lockを取って遷移を反映する"],
    //   "引数": {"apply": "現在の状態から停止の遷移を作る関数"},
    //   "戻り値": {"transition": "反映した遷移"}
    // }
    fn halt(&self, apply: impl FnOnce(&State) -> Transition) -> Transition {
        self.fence();
        let purged: Vec<Queued> = lock(&self.queue).items.drain(..).collect();
        let next = {
            let mut core = lock(&self.core);
            let epoch = self.stop_epoch.load(Ordering::SeqCst);
            let next = apply(&core);
            self.commit(&mut core, next.state.clone());
            self.applied_epoch.fetch_max(epoch, Ordering::SeqCst);
            next
        };
        for item in purged {
            self.push_reply(rejected(
                &item.command.correlation_id,
                next.state.run_generation,
                "stopped",
            ));
        }
        next
    }

    // {
    //   "責務": "停止系のStopを受け付ける。解放は待たない",
    //   "処理": [
    //     "boot、session、role、channelが違えば何も変えずに拒否する",
    //     "親期限、連番、世代では拒否せずにlatchする",
    //     "受付（COMMAND_ACCEPTEDとSTOP_LATCHED）を返す。重複も同じ応答にする"
    //   ],
    //   "引数": {"command": "認可済みのStop"},
    //   "戻り値": {"replies": "受付の応答。解放完了は含まない"}
    // }
    pub fn stop(&self, command: &AuthorizedCommand) -> Vec<Reply> {
        let correlation_id = &command.correlation_id;
        let authorized = command.command == Command::Stop
            && command.role == Role::Control
            && command.channel == Channel::Stop
            && command.boot_id == self.boot_id
            && command.session_id == self.session_id;
        if !authorized {
            let generation = lock(&self.snapshot).run_generation;
            return vec![rejected(correlation_id, generation, "role_channel")];
        }
        let now = self.now();
        let next = self.halt(|state| transition(state, command, now));
        let generation = next.state.run_generation;
        if next.state.mode == CoreState::Error {
            return vec![rejected(correlation_id, generation, "error_state")];
        }
        vec![
            accepted(correlation_id, generation),
            Reply {
                correlation_id: correlation_id.clone(),
                run_generation: generation,
                message: Message::StopLatched(StopSequence {
                    stop_sequence: U64Text(next.state.stop_sequence),
                }),
            },
        ]
    }

    // {
    //   "責務": "latch中のbackendを解放して状態へ反映する",
    //   "処理": [
    //     "並行する呼出しは順に待たせ、解放済みなら呼ばない",
    //     "lockの外でbackendを解放し、同じ停止番号の時だけ解放済みにする"
    //   ],
    //   "引数": {},
    //   "戻り値": {"stop_sequence": "解放が完了した停止番号。未latch・失敗はNone"}
    // }
    pub fn release(&self) -> Option<u64> {
        // 同じ停止番号を2回解放しないため、判定から反映まで持つ。Stateのlockとは別にする。
        let _releasing = lock(&self.releasing);
        let stop_sequence = {
            let core = lock(&self.core);
            if !core.stop_latched {
                return None;
            }
            if core.backend_phase == BackendPhase::Released {
                return Some(core.stop_sequence);
            }
            core.stop_sequence
        };
        if !self.backend.release(stop_sequence) {
            return None;
        }
        let mut core = lock(&self.core);
        let next = backend_event(&core, stop_sequence, BackendEvent::BackendReleased);
        self.commit(&mut core, next.state);
        (core.stop_sequence == stop_sequence && core.backend_phase == BackendPhase::Released)
            .then_some(stop_sequence)
    }

    // {
    //   "責務": "解放完了の応答を作る",
    //   "処理": ["解放できた時だけBACKEND_RELEASEDを返す"],
    //   "引数": {"correlation_id": "Stop要求の対応ID"},
    //   "戻り値": {"reply": "解放完了。失敗はNone"}
    // }
    pub fn release_reply(&self, correlation_id: &WireId) -> Option<Reply> {
        let stop_sequence = self.release()?;
        Some(Reply {
            correlation_id: correlation_id.clone(),
            run_generation: lock(&self.snapshot).run_generation,
            message: Message::BackendReleased(StopSequence {
                stop_sequence: U64Text(stop_sequence),
            }),
        })
    }

    // {
    //   "責務": "現在のCONTROL sessionの切断だけを停止にする",
    //   "処理": ["workerや別sessionは無視する", "停止をlatchして解放する"],
    //   "引数": {"disconnected": "authorityが返した切断の内容"},
    //   "戻り値": {"applied": "状態へ反映したらtrue"}
    // }
    pub fn disconnect(&self, disconnected: &Disconnected) -> bool {
        if disconnected.role != Role::Control || disconnected.session_id != self.session_id {
            return false;
        }
        self.halt(|state| set_channel(state, disconnected.channel, false));
        self.release();
        true
    }

    // {
    //   "責務": "接続を変えずに停止をlatchする。workerの失敗と終了で使う",
    //   "処理": ["停止系の切断と同じ遷移をして接続状態を戻す"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn latch(&self) {
        self.halt(|state| {
            let mut next = set_channel(state, Channel::Stop, false);
            next.state.stop_connected = state.stop_connected;
            next
        });
    }

    // {
    //   "責務": "workerのcrashやtimeoutを停止にする",
    //   "処理": ["latchして解放する"],
    //   "引数": {},
    //   "戻り値": []
    // }
    pub fn worker_failed(&self) {
        self.latch();
        self.release();
    }

    // {
    //   "責務": "読むだけの最新worker結果を返す。状態は変えない",
    //   "処理": ["複製する"],
    //   "引数": {},
    //   "戻り値": {"result": "未受信はNone"}
    // }
    pub fn worker_result(&self) -> Option<WorkerResult> {
        lock(&self.worker_result).clone()
    }

    // {
    //   "責務": "latch、queueの無効化、解放の順で終了する",
    //   "処理": ["停止をlatchする", "受付を閉じる", "backendを解放する"],
    //   "引数": {},
    //   "戻り値": {"released": "解放を確認できたらtrue"}
    // }
    pub fn shutdown(&self) -> bool {
        self.latch();
        lock(&self.queue).closed = true;
        self.ready.notify_all();
        self.release().is_some()
    }

    // {
    //   "責務": "受付を終了したかを返す",
    //   "処理": ["flagを読む"],
    //   "引数": {},
    //   "戻り値": {"closed": "終了済みならtrue"}
    // }
    pub fn is_closed(&self) -> bool {
        lock(&self.queue).closed
    }

    // {
    //   "責務": "owner threadの本体",
    //   "処理": ["受付終了まで、Commandを待って1件ずつ適用する"],
    //   "引数": {},
    //   "戻り値": []
    // }
    pub fn run_owner(&self) {
        loop {
            {
                let mut queue = lock(&self.queue);
                while queue.items.is_empty() && !queue.closed {
                    queue = self
                        .ready
                        .wait(queue)
                        .unwrap_or_else(PoisonError::into_inner);
                }
                if queue.closed {
                    return;
                }
            }
            self.step();
        }
    }

    // {
    //   "責務": "状態とsnapshotを一緒に更新する。呼び出し側はcoreのlockを持つ",
    //   "処理": ["snapshotを写してから状態を置き換える"],
    //   "引数": {"core": "lock中の状態", "next": "次の状態"},
    //   "戻り値": []
    // }
    fn commit(&self, core: &mut State, next: State) {
        *lock(&self.snapshot) = Snapshot::from(&next);
        *core = next;
    }

    // {
    //   "責務": "送信待ちへ積む。上限を超えたら積まずに切断を求める",
    //   "処理": ["件数を確認して追加し、待っている送信側を起こす"],
    //   "引数": {"reply": "応答"},
    //   "戻り値": []
    // }
    fn push_reply(&self, reply: Reply) {
        let mut outbox = lock(&self.outbox);
        if outbox.len() >= OUTBOX_CAPACITY {
            self.overflowed.store(true, Ordering::SeqCst);
            return;
        }
        outbox.push_back(reply);
        self.replied.notify_one();
    }

    // {
    //   "責務": "送信待ちの応答を全て取り出す",
    //   "処理": ["outboxを空にする"],
    //   "引数": {},
    //   "戻り値": {"replies": "積んだ順"}
    // }
    pub fn take_replies(&self) -> Vec<Reply> {
        lock(&self.outbox).drain(..).collect()
    }

    // {
    //   "責務": "応答が積まれるか期限まで待つ",
    //   "処理": ["outboxが空の時だけ条件変数で待つ"],
    //   "引数": {"timeout": "最大の待ち時間"},
    //   "戻り値": []
    // }
    pub fn wait_replies(&self, timeout: Duration) {
        let outbox = lock(&self.outbox);
        if outbox.is_empty() {
            drop(self.replied.wait_timeout(outbox, timeout));
        }
    }

    // {
    //   "責務": "応答が上限を超えて失われたかを返す",
    //   "処理": ["flagを読む"],
    //   "引数": {},
    //   "戻り値": {"overflowed": "溢れたらtrue"}
    // }
    pub fn overflowed(&self) -> bool {
        self.overflowed.load(Ordering::SeqCst)
    }
}
