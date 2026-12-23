//! 停止を最優先にするCoreの純粋状態機械です。
//!
//! I/O、時計の読み取り、thread、実入力を持ちません。効果はFakeStart/FakeStopの値だけです。
//! 認証は行わないため、[`AuthorizedCommand`]を作ってよいのはauth層だけです。

use std::collections::VecDeque;

use crate::protocol::{
    Channel, CoreState, Hex32, Message, RemainingCount, Role, TicketPurpose, WireId, MAX_BUDGET_MS,
};

pub const TICKET_CAPACITY: usize = 32;
pub const RESULT_CACHE_CAPACITY: usize = 32;
pub const MAX_REOBSERVE_ATTEMPTS: u32 = 2;
pub const REOBSERVE_BUDGET_MS: u64 = 3000;

// {
//   "責務": "同じ原点のms単位のCore時刻を表す",
//   "フィールド": {"0": "ms"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct CoreTick(pub u64);

// {
//   "責務": "解放の進み具合を表す",
//   "フィールド": {"Fenced": "新しい開始を許さない", "ReleasePending": "解放を送信済み", "Released": "解放完了"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BackendPhase {
    Fenced,
    ReleasePending,
    Released,
}

// {
//   "責務": "状態を変える命令を表す",
//   "フィールド": {"variant": "wireの命令payloadと同じ値"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Command {
    RequestTicket {
        purpose: TicketPurpose,
        budget_ms: u64,
    },
    Start {
        ticket_id: WireId,
    },
    Rearm {
        ticket_id: WireId,
        expected_stop_sequence: u64,
    },
    Stop,
}

// {
//   "責務": "命令ではないmessageを型不正として表す",
//   "フィールド": {}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct NotACommand;

impl Command {
    // {
    //   "責務": "復号済みmessageから命令だけを取り出す",
    //   "処理": ["4種の命令を変換する", "それ以外は拒否する"],
    //   "引数": {"message": "型検査済みのpayload"},
    //   "戻り値": {"command": "命令。命令でなければNotACommand"}
    // }
    pub fn from_message(message: &Message) -> Result<Self, NotACommand> {
        match message {
            Message::RequestTicket(p) => Ok(Self::RequestTicket {
                purpose: p.purpose,
                budget_ms: p.budget_ms.get(),
            }),
            Message::RequestStart(p) => Ok(Self::Start {
                ticket_id: p.ticket_id.clone(),
            }),
            Message::RequestRearm(p) => Ok(Self::Rearm {
                ticket_id: p.ticket_id.clone(),
                expected_stop_sequence: p.expected_stop_sequence.0,
            }),
            Message::RequestStop(_) => Ok(Self::Stop),
            _ => Err(NotACommand),
        }
    }
}

// {
//   "責務": "auth層が確認した接続情報を持つ命令を表す",
//   "フィールド": {
//     "role": "認証済みrole", "channel": "受信channel", "boot_id": "Core起動ID",
//     "session_id": "Session ID", "run_generation": "送信側が指す実行世代",
//     "sequence": "方向・channel別の連番", "correlation_id": "要求の対応ID",
//     "parent_expires": "最初の受信時に確定した親期限", "command": "命令"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AuthorizedCommand {
    pub role: Role,
    pub channel: Channel,
    pub boot_id: Hex32,
    pub session_id: Hex32,
    pub run_generation: u64,
    pub sequence: u64,
    pub correlation_id: WireId,
    pub parent_expires: Option<CoreTick>,
    pub command: Command,
}

// {
//   "責務": "Coreが発行した1回限りの許可を表す",
//   "フィールド": {
//     "id": "ticket ID", "purpose": "用途", "issued_run": "発行時の実行世代",
//     "issued_stop_sequence": "発行時の停止番号", "expires": "期限（この時刻で失効）",
//     "consumed": "使用済み"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Ticket {
    pub id: WireId,
    pub purpose: TicketPurpose,
    pub issued_run: u64,
    pub issued_stop_sequence: u64,
    pub expires: CoreTick,
    pub consumed: bool,
}

// {
//   "責務": "正常な拒否の固定理由を表す",
//   "フィールド": {"variant": "codeが返すreason_code"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reason {
    SessionMismatch,
    RoleChannel,
    Conflict,
    StaleSequence,
    StaleRun,
    CommandExpired,
    ErrorState,
    TicketCapacity,
    UnknownTicket,
    TicketPurpose,
    TicketConsumed,
    TicketExpired,
    TicketStale,
    NotLatched,
    NotArmed,
    NotIdle,
    NotConnected,
    NotReleased,
    StopSequenceMismatch,
    BackendPhase,
    NotRunning,
    StaleStep,
    NoEpisode,
}

impl Reason {
    // {
    //   "責務": "wireのreason_codeに使える固定文字列を返す",
    //   "処理": ["variantを対応させる"],
    //   "引数": {},
    //   "戻り値": {"code": "英数と_の固定文字列"}
    // }
    pub fn code(self) -> &'static str {
        match self {
            Self::SessionMismatch => "session_mismatch",
            Self::RoleChannel => "role_channel",
            Self::Conflict => "conflict",
            Self::StaleSequence => "stale_sequence",
            Self::StaleRun => "stale_run",
            Self::CommandExpired => "command_expired",
            Self::ErrorState => "error_state",
            Self::TicketCapacity => "ticket_capacity",
            Self::UnknownTicket => "unknown_ticket",
            Self::TicketPurpose => "ticket_purpose",
            Self::TicketConsumed => "ticket_consumed",
            Self::TicketExpired => "ticket_expired",
            Self::TicketStale => "ticket_stale",
            Self::NotLatched => "not_latched",
            Self::NotArmed => "not_armed",
            Self::NotIdle => "not_idle",
            Self::NotConnected => "not_connected",
            Self::NotReleased => "not_released",
            Self::StopSequenceMismatch => "stop_sequence_mismatch",
            Self::BackendPhase => "backend_phase",
            Self::NotRunning => "not_running",
            Self::StaleStep => "stale_step",
            Self::NoEpisode => "no_episode",
        }
    }
}

// {
//   "責務": "状態機械が知らせる事実を表す",
//   "フィールド": {"variant": "受付・遮断・解放・再観測・拒否の別々の通知"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Event {
    TicketIssued(Ticket),
    Rearmed {
        run_generation: u64,
    },
    StartAccepted {
        run_generation: u64,
    },
    StopAccepted {
        stop_sequence: u64,
        stop_episode_id: Option<WireId>,
    },
    StopLatched {
        stop_sequence: u64,
    },
    DispatchFenced {
        stop_sequence: u64,
    },
    ReleaseSubmitted {
        stop_sequence: u64,
        remaining_count: u64,
    },
    TargetConfirmed {
        stop_sequence: u64,
    },
    BackendReleased {
        stop_sequence: u64,
    },
    ObserveMore {
        step: u64,
        attempts: u32,
        evidence_count: u32,
    },
    Abstained {
        step: u64,
        attempts: u32,
        evidence_count: u32,
    },
    Errored,
    Rejected {
        reason: Reason,
    },
}

// {
//   "責務": "FakeBackendへ渡す効果を表す。実入力ではない",
//   "フィールド": {"FakeStart": "開始した実行世代", "FakeStop": "停止番号"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Effect {
    FakeStart { run_generation: u64 },
    FakeStop { stop_sequence: u64 },
}

// {
//   "責務": "FakeBackendが供給する解放の進み具合を表す",
//   "フィールド": {"variant": "遮断・解放送信・対象確認・解放完了"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BackendEvent {
    DispatchFenced,
    ReleaseSubmitted { remaining_count: RemainingCount },
    TargetConfirmed,
    BackendReleased,
}

// {
//   "責務": "保存した普通commandの応答を表す",
//   "フィールド": {
//     "correlation_id": "対応ID", "role": "role", "channel": "channel",
//     "run_generation": "要求の実行世代", "command": "命令", "events": "最初の通知"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CachedResult {
    pub correlation_id: WireId,
    pub role: Role,
    pub channel: Channel,
    pub run_generation: u64,
    pub command: Command,
    pub events: Vec<Event>,
}

// {
//   "責務": "1つのstepの再取得予算を表す",
//   "フィールド": {
//     "step": "step番号", "attempts": "消費した回数", "evidence_count": "新しいframeの数",
//     "deadline": "予算の期限", "last_frame": "最後に数えたframe番号"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Reobserve {
    pub step: u64,
    pub attempts: u32,
    pub evidence_count: u32,
    pub deadline: CoreTick,
    pub last_frame: Option<u64>,
}

// {
//   "責務": "1 session分のCore状態を持つ",
//   "フィールド": {
//     "boot_id": "Core起動ID", "session_id": "Session ID", "run_generation": "実行世代",
//     "stop_sequence": "停止番号", "mode": "動作状態", "armed": "開始を受け付けるか",
//     "stop_latched": "停止の保持", "backend_phase": "解放の進み具合",
//     "control_connected": "control接続", "stop_connected": "stop接続",
//     "last_control_sequence": "controlの最終連番", "last_stop_sequence": "stopの最終連番",
//     "tickets": "発行済みticket", "ticket_counter": "ticket ID用の連番",
//     "results": "correlation別の応答cache", "stop_episode_id": "現在の停止episode",
//     "last_step": "最後に開始したstep", "reobserve": "再観測episode"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct State {
    pub boot_id: Hex32,
    pub session_id: Hex32,
    pub run_generation: u64,
    pub stop_sequence: u64,
    pub mode: CoreState,
    pub armed: bool,
    pub stop_latched: bool,
    pub backend_phase: BackendPhase,
    pub control_connected: bool,
    pub stop_connected: bool,
    pub last_control_sequence: u64,
    pub last_stop_sequence: u64,
    pub tickets: Vec<Ticket>,
    pub ticket_counter: u64,
    pub results: VecDeque<CachedResult>,
    pub stop_episode_id: Option<WireId>,
    pub last_step: u64,
    pub reobserve: Option<Reobserve>,
}

// {
//   "責務": "1回の遷移結果を表す",
//   "フィールド": {"state": "次の状態", "events": "通知", "effects": "Fake効果"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Transition {
    pub state: State,
    pub events: Vec<Event>,
    pub effects: Vec<Effect>,
}

impl State {
    // {
    //   "責務": "入力を許さない起動状態を作る",
    //   "処理": ["SafeIdle・未arm・latch・Releasedで初期化する"],
    //   "引数": {"boot_id": "Core起動ID", "session_id": "Session ID"},
    //   "戻り値": {"state": "起動状態"}
    // }
    pub fn new(boot_id: Hex32, session_id: Hex32) -> Self {
        Self {
            boot_id,
            session_id,
            run_generation: 0,
            stop_sequence: 0,
            mode: CoreState::SafeIdle,
            armed: false,
            stop_latched: true,
            backend_phase: BackendPhase::Released,
            control_connected: false,
            stop_connected: false,
            last_control_sequence: 0,
            last_stop_sequence: 0,
            tickets: Vec::new(),
            ticket_counter: 0,
            results: VecDeque::new(),
            stop_episode_id: None,
            last_step: 0,
            reobserve: None,
        }
    }
}

impl Transition {
    // {
    //   "責務": "変化のない状態から遷移結果を組み立て始める",
    //   "処理": ["状態を複製し、通知と効果を空にする"],
    //   "引数": {"state": "現在の状態"},
    //   "戻り値": {"transition": "空の遷移"}
    // }
    fn unchanged(state: &State) -> Self {
        Self {
            state: state.clone(),
            events: Vec::new(),
            effects: Vec::new(),
        }
    }

    // {
    //   "責務": "固定理由の拒否を追加する",
    //   "処理": ["Rejectedを通知へ足す"],
    //   "引数": {"reason": "拒否理由"},
    //   "戻り値": {"transition": "拒否を持つ遷移"}
    // }
    fn reject(mut self, reason: Reason) -> Self {
        self.events.push(Event::Rejected { reason });
        self
    }

    // {
    //   "責務": "溢れなどで入力できないError状態にする",
    //   "処理": [
    //     "実行中なら解放を要求してFakeStopを出す",
    //     "Error・未arm・latchにし、ticketと再観測を捨てる"
    //   ],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn fail(&mut self) {
        let state = &mut self.state;
        if state.mode == CoreState::Running {
            state.backend_phase = BackendPhase::Fenced;
            self.effects.push(Effect::FakeStop {
                stop_sequence: state.stop_sequence,
            });
        }
        state.mode = CoreState::Error;
        state.armed = false;
        state.stop_latched = true;
        state.tickets.clear();
        state.reobserve = None;
        self.events.push(Event::Errored);
    }

    // {
    //   "責務": "停止をlatchする。latch済みなら世代を増やさない",
    //   "処理": [
    //     "ticketと再観測を失効させる",
    //     "未latchなら世代と停止番号を進め、遮断してFakeStopを出す",
    //     "番号が溢れる場合はError状態にする"
    //   ],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn latch_stop(&mut self) {
        self.state.tickets.clear();
        self.state.reobserve = None;
        if self.state.stop_latched {
            return;
        }
        let next = self
            .state
            .run_generation
            .checked_add(1)
            .zip(self.state.stop_sequence.checked_add(1));
        let Some((run_generation, stop_sequence)) = next else {
            // 番号を進められなくても、armedのままにせず停止を要求する。
            let running = self.state.mode == CoreState::Running;
            self.fail();
            if !running {
                self.state.backend_phase = BackendPhase::Fenced;
                self.effects.push(Effect::FakeStop {
                    stop_sequence: self.state.stop_sequence,
                });
            }
            return;
        };
        let state = &mut self.state;
        state.run_generation = run_generation;
        state.stop_sequence = stop_sequence;
        state.mode = CoreState::Stopped;
        state.armed = false;
        state.stop_latched = true;
        state.backend_phase = BackendPhase::Fenced;
        state.stop_episode_id = WireId::try_from(format!("stop-{stop_sequence}")).ok();
        self.events.push(Event::StopLatched { stop_sequence });
        self.effects.push(Effect::FakeStop { stop_sequence });
    }
}

// {
//   "責務": "認可済み命令を1件適用する",
//   "処理": [
//     "boot・sessionを確認する",
//     "StopはCONTROL/stopだけを確認して必ず受理する",
//     "普通commandは応答cache、連番、世代、期限の順に検査して実行する"
//   ],
//   "引数": {"state": "現在の状態", "command": "認可済み命令", "now": "Core時刻"},
//   "戻り値": {"transition": "次の状態と通知と効果"}
// }
pub fn transition(state: &State, command: &AuthorizedCommand, now: CoreTick) -> Transition {
    let mut next = Transition::unchanged(state);
    if command.boot_id != state.boot_id || command.session_id != state.session_id {
        return next.reject(Reason::SessionMismatch);
    }
    let expected_channel = match command.command {
        Command::Stop => Channel::Stop,
        _ => Channel::Control,
    };
    if command.role != Role::Control || command.channel != expected_channel {
        return next.reject(Reason::RoleChannel);
    }
    // Stopは世代・連番・cache・期限で拒否しない。
    if command.command == Command::Stop {
        next.state.last_stop_sequence = state.last_stop_sequence.max(command.sequence);
        next.latch_stop();
        let accepted = Event::StopAccepted {
            stop_sequence: next.state.stop_sequence,
            stop_episode_id: next.state.stop_episode_id.clone(),
        };
        next.events.insert(0, accepted);
        return next;
    }

    let cached = state
        .results
        .iter()
        .find(|r| r.correlation_id == command.correlation_id);
    if let Some(cached) = cached {
        let same = cached.role == command.role
            && cached.channel == command.channel
            && cached.run_generation == command.run_generation
            && cached.command == command.command;
        next.state.last_control_sequence = state.last_control_sequence.max(command.sequence);
        if !same {
            return next.reject(Reason::Conflict);
        }
        next.events = cached.events.clone();
        return next;
    }
    if command.sequence <= state.last_control_sequence {
        return next.reject(Reason::StaleSequence);
    }
    next.state.last_control_sequence = command.sequence;

    if let Err(reason) = execute(&mut next, command, now) {
        next = next.reject(reason);
    }
    if next.state.results.len() >= RESULT_CACHE_CAPACITY {
        next.state.results.pop_front();
    }
    next.state.results.push_back(CachedResult {
        correlation_id: command.correlation_id.clone(),
        role: command.role,
        channel: command.channel,
        run_generation: command.run_generation,
        command: command.command.clone(),
        events: next.events.clone(),
    });
    next
}

// {
//   "責務": "重複でない普通commandを実行する",
//   "処理": ["状態・世代・期限を確認する", "ticket発行・Rearm・Startのどれかを行う"],
//   "引数": {"next": "組み立て中の遷移", "command": "認可済み命令", "now": "Core時刻"},
//   "戻り値": {"result": "拒否ならErrの固定理由。拒否時は権限を変えない"}
// }
fn execute(
    next: &mut Transition,
    command: &AuthorizedCommand,
    now: CoreTick,
) -> Result<(), Reason> {
    if next.state.mode == CoreState::Error {
        return Err(Reason::ErrorState);
    }
    if command.run_generation != next.state.run_generation {
        return Err(Reason::StaleRun);
    }
    if command.parent_expires.is_some_and(|expiry| now >= expiry) {
        return Err(Reason::CommandExpired);
    }
    match &command.command {
        Command::RequestTicket { purpose, budget_ms } => {
            issue_ticket(next, *purpose, *budget_ms, command.parent_expires, now)
        }
        Command::Rearm {
            ticket_id,
            expected_stop_sequence,
        } => {
            let state = &mut next.state;
            if !state.stop_latched {
                return Err(Reason::NotLatched);
            }
            if !(state.control_connected && state.stop_connected) {
                return Err(Reason::NotConnected);
            }
            if state.backend_phase != BackendPhase::Released {
                return Err(Reason::NotReleased);
            }
            if *expected_stop_sequence != state.stop_sequence {
                return Err(Reason::StopSequenceMismatch);
            }
            usable_ticket(state, ticket_id, TicketPurpose::Rearm, now)?;
            let Some(run_generation) = state.run_generation.checked_add(1) else {
                next.fail();
                return Ok(());
            };
            state.run_generation = run_generation;
            state.mode = CoreState::SafeIdle;
            state.armed = true;
            state.stop_latched = false;
            state.tickets.clear();
            state.reobserve = None;
            next.events.push(Event::Rearmed { run_generation });
            Ok(())
        }
        Command::Start { ticket_id } => {
            let state = &mut next.state;
            if !state.armed || state.stop_latched {
                return Err(Reason::NotArmed);
            }
            if state.mode != CoreState::SafeIdle {
                return Err(Reason::NotIdle);
            }
            if !(state.control_connected && state.stop_connected) {
                return Err(Reason::NotConnected);
            }
            if state.backend_phase != BackendPhase::Released {
                return Err(Reason::NotReleased);
            }
            let index = usable_ticket(state, ticket_id, TicketPurpose::Start, now)?;
            state.tickets[index].consumed = true;
            state.mode = CoreState::Running;
            let run_generation = state.run_generation;
            next.events.push(Event::StartAccepted { run_generation });
            next.effects.push(Effect::FakeStart { run_generation });
            Ok(())
        }
        // Stopはtransitionで先に処理する。
        Command::Stop => Err(Reason::RoleChannel),
    }
}

// {
//   "責務": "現在の世代と停止番号に束縛したticketを発行する",
//   "処理": [
//     "満杯なら使用済み・期限切れ・旧世代を消す",
//     "予算を10000 msと親期限で切り詰める",
//     "番号や時刻が溢れる場合はError状態にする"
//   ],
//   "引数": {
//     "next": "組み立て中の遷移", "purpose": "用途", "budget_ms": "要求予算",
//     "parent_expires": "親期限", "now": "Core時刻"
//   },
//   "戻り値": {"result": "満杯なら拒否理由"}
// }
fn issue_ticket(
    next: &mut Transition,
    purpose: TicketPurpose,
    budget_ms: u64,
    parent_expires: Option<CoreTick>,
    now: CoreTick,
) -> Result<(), Reason> {
    let state = &mut next.state;
    let (run, stop) = (state.run_generation, state.stop_sequence);
    state.tickets.retain(|t| {
        !t.consumed && now < t.expires && t.issued_run == run && t.issued_stop_sequence == stop
    });
    if state.tickets.len() >= TICKET_CAPACITY {
        return Err(Reason::TicketCapacity);
    }
    let numbers = state
        .ticket_counter
        .checked_add(1)
        .zip(now.0.checked_add(budget_ms.min(MAX_BUDGET_MS)));
    let id = numbers.and_then(|(n, _)| WireId::try_from(format!("t-{n}")).ok());
    let (Some((counter, expiry)), Some(id)) = (numbers, id) else {
        next.fail();
        return Ok(());
    };
    state.ticket_counter = counter;
    let expires = parent_expires.map_or(CoreTick(expiry), |p| p.min(CoreTick(expiry)));
    let ticket = Ticket {
        id,
        purpose,
        issued_run: run,
        issued_stop_sequence: stop,
        expires,
        consumed: false,
    };
    state.tickets.push(ticket.clone());
    next.events.push(Event::TicketIssued(ticket));
    Ok(())
}

// {
//   "責務": "今使えるticketを探す",
//   "処理": ["ID・用途・使用済み・期限・世代・停止番号を確認する"],
//   "引数": {"state": "状態", "id": "ticket ID", "purpose": "必要な用途", "now": "Core時刻"},
//   "戻り値": {"index": "ticketの位置。使えなければ拒否理由"}
// }
fn usable_ticket(
    state: &State,
    id: &WireId,
    purpose: TicketPurpose,
    now: CoreTick,
) -> Result<usize, Reason> {
    let index = state
        .tickets
        .iter()
        .position(|t| t.id == *id)
        .ok_or(Reason::UnknownTicket)?;
    let ticket = &state.tickets[index];
    if ticket.purpose != purpose {
        Err(Reason::TicketPurpose)
    } else if ticket.consumed {
        Err(Reason::TicketConsumed)
    } else if now >= ticket.expires {
        Err(Reason::TicketExpired)
    } else if ticket.issued_run != state.run_generation
        || ticket.issued_stop_sequence != state.stop_sequence
    {
        Err(Reason::TicketStale)
    } else {
        Ok(index)
    }
}

// {
//   "責務": "channelの接続と切断を反映する",
//   "処理": ["接続状態を更新する", "切断はStopと同じく停止をlatchしてticketを失効させる"],
//   "引数": {"state": "現在の状態", "channel": "対象", "connected": "接続中か"},
//   "戻り値": {"transition": "次の状態と通知と効果"}
// }
pub fn set_channel(state: &State, channel: Channel, connected: bool) -> Transition {
    let mut next = Transition::unchanged(state);
    match channel {
        Channel::Control => next.state.control_connected = connected,
        Channel::Stop => next.state.stop_connected = connected,
    }
    if !connected {
        next.latch_stop();
    }
    next
}

// {
//   "責務": "FakeBackendの解放の進み具合を現在の停止episodeへ反映する",
//   "処理": [
//     "latchと停止番号の一致を確認し、前のepisodeの通知では解放しない",
//     "受付・遮断・送信・確認・完了を別の通知にする"
//   ],
//   "引数": {"state": "現在の状態", "stop_sequence": "通知が指す停止番号", "event": "進み具合"},
//   "戻り値": {"transition": "次の状態と通知"}
// }
pub fn backend_event(state: &State, stop_sequence: u64, event: BackendEvent) -> Transition {
    let mut next = Transition::unchanged(state);
    if !state.stop_latched || stop_sequence != state.stop_sequence {
        return next.reject(Reason::StopSequenceMismatch);
    }
    let released = state.backend_phase == BackendPhase::Released;
    let notice = match event {
        BackendEvent::DispatchFenced if state.backend_phase == BackendPhase::Fenced => {
            Event::DispatchFenced { stop_sequence }
        }
        BackendEvent::ReleaseSubmitted { remaining_count } if !released => {
            next.state.backend_phase = BackendPhase::ReleasePending;
            Event::ReleaseSubmitted {
                stop_sequence,
                remaining_count: remaining_count.get(),
            }
        }
        BackendEvent::TargetConfirmed => Event::TargetConfirmed { stop_sequence },
        BackendEvent::BackendReleased if !released => {
            next.state.backend_phase = BackendPhase::Released;
            Event::BackendReleased { stop_sequence }
        }
        _ => return next.reject(Reason::BackendPhase),
    };
    next.events.push(notice);
    next
}

// {
//   "責務": "明示された新しいstepに再取得の予算を与える",
//   "処理": ["実行中と単調増加のstep番号を確認する", "予算の期限を固定する"],
//   "引数": {"state": "現在の状態", "step": "step番号", "now": "Core時刻"},
//   "戻り値": {"transition": "次の状態。拒否時は予算を変えない"}
// }
pub fn begin_step(state: &State, step: u64, now: CoreTick) -> Transition {
    let mut next = Transition::unchanged(state);
    if state.mode != CoreState::Running {
        return next.reject(Reason::NotRunning);
    }
    if step <= state.last_step {
        return next.reject(Reason::StaleStep);
    }
    let Some(deadline) = now.0.checked_add(REOBSERVE_BUDGET_MS) else {
        next.fail();
        return next;
    };
    next.state.last_step = step;
    next.state.reobserve = Some(Reobserve {
        step,
        attempts: 0,
        evidence_count: 0,
        deadline: CoreTick(deadline),
        last_frame: None,
    });
    next
}

// {
//   "責務": "再取得1回を消費して、継続か棄権かを決める。効果は出さない",
//   "処理": [
//     "期限切れと回数超過は棄権する",
//     "frameが無くても回数を消費し、新しいframeだけを数える",
//     "最後の回でも新しいframeが無ければ棄権する"
//   ],
//   "引数": {
//     "state": "現在の状態", "step": "step番号",
//     "frame": "取得できたframe番号。失敗はNone", "now": "Core時刻"
//   },
//   "戻り値": {"transition": "ObserveMoreまたはAbstained。効果は空"}
// }
pub fn observe_more(state: &State, step: u64, frame: Option<u64>, now: CoreTick) -> Transition {
    let mut next = Transition::unchanged(state);
    let Some(mut episode) = state.reobserve.clone().filter(|e| e.step == step) else {
        return next.reject(Reason::NoEpisode);
    };
    let mut abstain = now >= episode.deadline || episode.attempts >= MAX_REOBSERVE_ATTEMPTS;
    if !abstain {
        episode.attempts += 1;
        let fresh = frame.is_some() && frame > episode.last_frame;
        if fresh {
            episode.last_frame = frame;
            episode.evidence_count += 1;
        }
        abstain = !fresh && episode.attempts >= MAX_REOBSERVE_ATTEMPTS;
    }
    let (attempts, evidence_count) = (episode.attempts, episode.evidence_count);
    if abstain {
        next.state.reobserve = None;
        next.events.push(Event::Abstained {
            step,
            attempts,
            evidence_count,
        });
    } else {
        next.state.reobserve = Some(episode);
        next.events.push(Event::ObserveMore {
            step,
            attempts,
            evidence_count,
        });
    }
    next
}

// {
//   "責務": "scene切替で古い再観測episodeを失効させる",
//   "処理": ["episodeを捨てる。予算は次のbegin_stepまで与えない"],
//   "引数": {"state": "現在の状態"},
//   "戻り値": {"transition": "次の状態"}
// }
pub fn scene_changed(state: &State) -> Transition {
    let mut next = Transition::unchanged(state);
    next.state.reobserve = None;
    next
}
