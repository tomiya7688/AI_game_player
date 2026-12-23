//! Issue #696の受入条件を、状態機械の公開APIだけで確認します。

use ai_game_player_core::protocol::{
    Channel, CoreState, Hex32, Message, RemainingCount, RequestStop, Role, TicketPurpose, WireId,
};
use ai_game_player_core::runtime_state::*;

// {
//   "責務": "状態と連番を持ち、命令を順に適用する試験用の道具",
//   "フィールド": {"state": "現在の状態", "sequence": "次に使う連番", "effects": "出た効果の履歴"}
// }
struct Core {
    state: State,
    sequence: u64,
    effects: Vec<Effect>,
}

// {
//   "責務": "試験用の32文字IDを作る",
//   "処理": ["1文字を32回並べる"],
//   "引数": {"digit": "hexの1文字"},
//   "戻り値": {"id": "Hex32"}
// }
fn hex(digit: &str) -> Hex32 {
    Hex32::try_from(digit.repeat(32)).unwrap()
}

// {
//   "責務": "試験用のIDを作る",
//   "処理": ["文字列を型にする"],
//   "引数": {"text": "ID"},
//   "戻り値": {"id": "WireId"}
// }
fn id(text: &str) -> WireId {
    WireId::try_from(text.to_string()).unwrap()
}

impl Core {
    // {
    //   "責務": "両channel接続済みの起動状態を作る",
    //   "処理": ["初期状態へ2本の接続を反映する"],
    //   "引数": {},
    //   "戻り値": {"core": "試験用の道具"}
    // }
    fn new() -> Self {
        let state = State::new(hex("1"), hex("2"));
        let state = set_channel(&state, Channel::Control, true).state;
        let state = set_channel(&state, Channel::Stop, true).state;
        Self {
            state,
            sequence: 3,
            effects: Vec::new(),
        }
    }

    // {
    //   "責務": "現在の世代に合わせた認可済み命令を作る",
    //   "処理": ["連番を進め、命令に合うchannelを選ぶ"],
    //   "引数": {"correlation": "対応ID", "command": "命令"},
    //   "戻り値": {"command": "認可済み命令"}
    // }
    fn authorized(&mut self, correlation: &str, command: Command) -> AuthorizedCommand {
        self.sequence += 1;
        let channel = if command == Command::Stop {
            Channel::Stop
        } else {
            Channel::Control
        };
        AuthorizedCommand {
            role: Role::Control,
            channel,
            boot_id: hex("1"),
            session_id: hex("2"),
            run_generation: self.state.run_generation,
            sequence: self.sequence,
            correlation_id: id(correlation),
            parent_expires: None,
            command,
        }
    }

    // {
    //   "責務": "遷移結果を取り込む",
    //   "処理": ["状態を置き換え、効果を記録する"],
    //   "引数": {"result": "遷移"},
    //   "戻り値": {"events": "通知"}
    // }
    fn apply(&mut self, result: Transition) -> Vec<Event> {
        self.state = result.state;
        self.effects.extend(result.effects);
        result.events
    }

    // {
    //   "責務": "命令を1件適用する",
    //   "処理": ["transitionを呼んで取り込む"],
    //   "引数": {"command": "認可済み命令", "now": "時刻"},
    //   "戻り値": {"events": "通知"}
    // }
    fn send(&mut self, command: &AuthorizedCommand, now: u64) -> Vec<Event> {
        let result = transition(&self.state, command, CoreTick(now));
        self.apply(result)
    }

    // {
    //   "責務": "新しいcorrelationで命令を適用する",
    //   "処理": ["連番からcorrelationを作る"],
    //   "引数": {"command": "命令", "now": "時刻"},
    //   "戻り値": {"events": "通知"}
    // }
    fn run(&mut self, command: Command, now: u64) -> Vec<Event> {
        let correlation = format!("c-{}", self.sequence);
        let authorized = self.authorized(&correlation, command);
        self.send(&authorized, now)
    }

    // {
    //   "責務": "ticketを発行させる",
    //   "処理": ["要求して発行通知を取り出す"],
    //   "引数": {"purpose": "用途", "budget_ms": "予算", "now": "時刻"},
    //   "戻り値": {"ticket": "発行されたticket"}
    // }
    fn ticket(&mut self, purpose: TicketPurpose, budget_ms: u64, now: u64) -> Ticket {
        let events = self.run(Command::RequestTicket { purpose, budget_ms }, now);
        match events.as_slice() {
            [Event::TicketIssued(ticket)] => ticket.clone(),
            other => panic!("ticket not issued: {other:?}"),
        }
    }

    // {
    //   "責務": "新しいticketでRearmを要求する",
    //   "処理": ["発行してから現在の停止番号で要求する"],
    //   "引数": {},
    //   "戻り値": {"events": "通知"}
    // }
    fn rearm(&mut self) -> Vec<Event> {
        let ticket = self.ticket(TicketPurpose::Rearm, 100, 0);
        let expected_stop_sequence = self.state.stop_sequence;
        self.run(
            Command::Rearm {
                ticket_id: ticket.id,
                expected_stop_sequence,
            },
            0,
        )
    }

    // {
    //   "責務": "新しいticketでStartを要求する",
    //   "処理": ["発行してから要求する"],
    //   "引数": {},
    //   "戻り値": {"events": "通知"}
    // }
    fn start(&mut self) -> Vec<Event> {
        let ticket = self.ticket(TicketPurpose::Start, 100, 0);
        self.run(
            Command::Start {
                ticket_id: ticket.id,
            },
            0,
        )
    }

    // {
    //   "責務": "現在の停止episodeの解放完了を供給する",
    //   "処理": ["現在の停止番号でBackendReleasedを送る"],
    //   "引数": {},
    //   "戻り値": {"events": "通知"}
    // }
    fn release(&mut self) -> Vec<Event> {
        let result = backend_event(
            &self.state,
            self.state.stop_sequence,
            BackendEvent::BackendReleased,
        );
        self.apply(result)
    }

    // {
    //   "責務": "出たFakeStartの数を数える",
    //   "処理": ["効果の履歴を数える"],
    //   "引数": {},
    //   "戻り値": {"count": "回数"}
    // }
    fn starts(&self) -> usize {
        self.effects
            .iter()
            .filter(|e| matches!(e, Effect::FakeStart { .. }))
            .count()
    }
}

// {
//   "責務": "通知が指定理由の拒否1件であることを確かめる",
//   "処理": ["比較する"],
//   "引数": {"events": "通知", "reason": "期待する理由"},
//   "戻り値": []
// }
fn assert_rejected(events: Vec<Event>, reason: Reason) {
    assert_eq!(events, vec![Event::Rejected { reason }]);
}

#[test]
// {
//   "責務": "起動直後はticketがあってもStartできないことを確かめる",
//   "処理": ["初期値を確認し、Startを要求する"],
//   "引数": {},
//   "戻り値": []
// }
fn initial_start_is_rejected() {
    let mut core = Core::new();
    assert_eq!(core.state.mode, CoreState::SafeIdle);
    assert!(!core.state.armed && core.state.stop_latched);
    assert_eq!(core.state.backend_phase, BackendPhase::Released);
    assert_rejected(core.start(), Reason::NotArmed);
    assert!(core.effects.is_empty());
}

#[test]
// {
//   "責務": "Rearmで新しい世代になり、そのStart ticketで実行することを確かめる",
//   "処理": ["Rearm前のticketは使えないことも確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn rearm_then_new_start_ticket_runs() {
    let mut core = Core::new();
    let old = core.ticket(TicketPurpose::Start, 100, 0);
    assert_eq!(core.rearm(), vec![Event::Rearmed { run_generation: 1 }]);
    assert_eq!(core.state.mode, CoreState::SafeIdle);
    assert!(core.state.armed && !core.state.stop_latched);
    let stale = Command::Start { ticket_id: old.id };
    assert_rejected(core.run(stale, 0), Reason::UnknownTicket);
    core.start();
    assert_eq!(core.state.mode, CoreState::Running);
    assert_eq!(core.effects, vec![Effect::FakeStart { run_generation: 1 }]);
}

#[test]
// {
//   "責務": "Stop後はStartできず、連打しても停止episodeが1つであることを確かめる",
//   "処理": ["10回のStopでACK10件とFakeStop1件を確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn stop_blocks_start_and_repeated_stop_keeps_one_episode() {
    let mut core = Core::new();
    core.rearm();
    core.start();
    let mut acks = 0;
    for _ in 0..10 {
        let events = core.run(Command::Stop, 0);
        acks += events
            .iter()
            .filter(|e| {
                matches!(
                    e,
                    Event::StopAccepted {
                        stop_sequence: 1,
                        ..
                    }
                )
            })
            .count();
    }
    assert_eq!(acks, 10);
    assert_eq!(
        (core.state.stop_sequence, core.state.run_generation),
        (1, 2)
    );
    assert_eq!(core.state.stop_episode_id, Some(id("stop-1")));
    let stops = core
        .effects
        .iter()
        .filter(|e| matches!(e, Effect::FakeStop { .. }))
        .count();
    assert_eq!(stops, 1);
    assert_rejected(core.start(), Reason::NotArmed);
    core.release();
    assert_rejected(core.start(), Reason::NotArmed);
    assert_eq!(core.starts(), 1);
}

#[test]
// {
//   "責務": "再armの後に届いた古いStopも停止させることを確かめる",
//   "処理": ["同じStop命令を世代・連番が古いまま再送する"],
//   "引数": {},
//   "戻り値": []
// }
fn delayed_stop_after_rearm_stops_again() {
    let mut core = Core::new();
    core.rearm();
    let old_stop = core.authorized("stop-a", Command::Stop);
    core.send(&old_stop, 0);
    core.release();
    core.rearm();
    core.start();
    core.send(&old_stop, u64::MAX);
    assert_eq!(core.state.mode, CoreState::Stopped);
    assert!(core.state.stop_latched && !core.state.armed);
    assert_eq!(core.state.stop_sequence, 2);
    assert_eq!(
        core.effects.last(),
        Some(&Effect::FakeStop { stop_sequence: 2 })
    );
}

#[test]
// {
//   "責務": "ticket期限が発行時に固定されることを確かめる",
//   "処理": ["境界時刻、予算0、上限、親期限、再送、使用前のStopを確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn ticket_expiry_is_fixed_at_issue() {
    let mut core = Core::new();
    let ticket = core.ticket(TicketPurpose::Rearm, 10, 100);
    assert_eq!(ticket.expires, CoreTick(110));
    let rearm = |ticket_id| Command::Rearm {
        ticket_id,
        expected_stop_sequence: 0,
    };
    assert_rejected(core.run(rearm(ticket.id), 110), Reason::TicketExpired);
    let zero = core.ticket(TicketPurpose::Rearm, 0, 100);
    assert_rejected(core.run(rearm(zero.id), 100), Reason::TicketExpired);
    assert_eq!(
        core.ticket(TicketPurpose::Rearm, u64::MAX, 100).expires,
        CoreTick(10_100)
    );

    let request = Command::RequestTicket {
        purpose: TicketPurpose::Rearm,
        budget_ms: 500,
    };
    let mut parented = core.authorized("parent", request);
    parented.parent_expires = Some(CoreTick(130));
    let first = core.send(&parented, 100);
    assert!(matches!(&first[..], [Event::TicketIssued(t)] if t.expires == CoreTick(130)));
    parented.parent_expires = Some(CoreTick(900));
    parented.sequence += 100;
    assert_eq!(core.send(&parented, 120), first);
}

#[test]
// {
//   "責務": "現在の停止episodeの解放完了までRearmできないことを確かめる",
//   "処理": ["遮断・送信・確認を別通知にし、前のepisodeの完了を拒否する"],
//   "引数": {},
//   "戻り値": []
// }
fn rearm_requires_release_of_current_episode() {
    let mut core = Core::new();
    core.rearm();
    core.run(Command::Stop, 0);
    assert_eq!(core.state.backend_phase, BackendPhase::Fenced);
    assert_rejected(core.rearm(), Reason::NotReleased);
    let remaining_count = RemainingCount::try_from(1_u64).unwrap();
    for event in [
        BackendEvent::DispatchFenced,
        BackendEvent::ReleaseSubmitted { remaining_count },
        BackendEvent::TargetConfirmed,
    ] {
        let result = backend_event(&core.state, 1, event);
        assert_eq!(core.apply(result).len(), 1);
        assert_ne!(core.state.backend_phase, BackendPhase::Released);
    }
    assert_eq!(core.state.backend_phase, BackendPhase::ReleasePending);
    assert_rejected(core.rearm(), Reason::NotReleased);
    core.release();
    core.rearm();
    core.run(Command::Stop, 0);
    let stale = backend_event(&core.state, 1, BackendEvent::BackendReleased);
    assert_rejected(core.apply(stale), Reason::StopSequenceMismatch);
    assert_eq!(core.state.backend_phase, BackendPhase::Fenced);
}

#[test]
// {
//   "責務": "旧世代の普通commandと役割違いを拒否し、正規のStopは通すことを確かめる",
//   "処理": ["旧run、古い連番、role、channel、別session、切断を確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn stale_run_is_rejected_but_stop_is_accepted() {
    let mut core = Core::new();
    core.rearm();
    let ticket = core.ticket(TicketPurpose::Start, 100, 0);
    let start = Command::Start {
        ticket_id: ticket.id,
    };
    let mut old = core.authorized("old", start.clone());
    old.run_generation = 0;
    assert_rejected(core.send(&old, 0), Reason::StaleRun);
    let mut replayed = core.authorized("seq", start);
    replayed.sequence = 1;
    assert_rejected(core.send(&replayed, 0), Reason::StaleSequence);

    let mut stop = core.authorized("s", Command::Stop);
    stop.role = Role::WorkerResult;
    assert_rejected(core.send(&stop, 0), Reason::RoleChannel);
    stop.role = Role::Control;
    stop.channel = Channel::Control;
    assert_rejected(core.send(&stop, 0), Reason::RoleChannel);
    stop.channel = Channel::Stop;
    stop.session_id = hex("3");
    assert_rejected(core.send(&stop, 0), Reason::SessionMismatch);
    assert!(!core.state.stop_latched);

    stop.session_id = hex("2");
    stop.run_generation = 0;
    stop.sequence = 0;
    stop.parent_expires = Some(CoreTick(0));
    core.send(&stop, 5);
    assert_eq!(core.state.mode, CoreState::Stopped);

    let mut cut = Core::new();
    cut.rearm();
    cut.start();
    let result = set_channel(&cut.state, Channel::Stop, false);
    cut.apply(result);
    assert_eq!(cut.state.mode, CoreState::Stopped);
    cut.release();
    assert_rejected(cut.rearm(), Reason::NotConnected);

    let message = Message::RequestStop(RequestStop {
        reason_code: serde_json::from_str("\"user\"").unwrap(),
    });
    assert_eq!(Command::from_message(&message), Ok(Command::Stop));
    let other = Message::GetStatus(serde_json::from_str("{}").unwrap());
    assert_eq!(Command::from_message(&other), Err(NotACommand));
}

#[test]
// {
//   "責務": "同じcorrelationのStartは1回だけ効果を出すことを確かめる",
//   "処理": ["再送、内容違い、cacheから退去した後の再送を確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn duplicate_start_runs_once() {
    let mut core = Core::new();
    core.rearm();
    let ticket = core.ticket(TicketPurpose::Start, 100, 0);
    let start = core.authorized(
        "go",
        Command::Start {
            ticket_id: ticket.id,
        },
    );
    let first = core.send(&start, 0);
    assert_eq!(core.send(&start, 0), first);
    assert_eq!(core.starts(), 1);
    let mut other = start.clone();
    other.command = Command::Start {
        ticket_id: id("t-999"),
    };
    assert_rejected(core.send(&other, 0), Reason::Conflict);
    for _ in 0..RESULT_CACHE_CAPACITY {
        core.ticket(TicketPurpose::Start, 0, 0);
    }
    assert_eq!(core.state.results.len(), RESULT_CACHE_CAPACITY);
    assert_rejected(core.send(&start, 0), Reason::StaleSequence);
    assert_eq!(core.starts(), 1);
}

#[test]
// {
//   "責務": "使用済みや停止番号違いのticketを拒否し、件数を制限することを確かめる",
//   "処理": ["再使用、番号違い、用途違い、32件の上限を確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn ticket_cannot_be_reused_or_cross_stop_sequence() {
    let mut core = Core::new();
    let ticket = core.ticket(TicketPurpose::Rearm, 100, 0);
    let rearm = |expected_stop_sequence| Command::Rearm {
        ticket_id: ticket.id.clone(),
        expected_stop_sequence,
    };
    assert_rejected(core.run(rearm(9), 0), Reason::StopSequenceMismatch);
    core.state.tickets[0].issued_stop_sequence = 9;
    assert_rejected(core.run(rearm(0), 0), Reason::TicketStale);
    core.state.tickets[0].issued_stop_sequence = 0;
    let start = Command::Start {
        ticket_id: ticket.id.clone(),
    };
    assert_rejected(core.run(start, 0), Reason::NotArmed);
    core.rearm();
    let wrong = core.ticket(TicketPurpose::Rearm, 100, 0);
    let start = Command::Start {
        ticket_id: wrong.id,
    };
    assert_rejected(core.run(start, 0), Reason::TicketPurpose);
    let used = core.ticket(TicketPurpose::Start, 100, 0);
    let start = Command::Start { ticket_id: used.id };
    core.run(start.clone(), 0);
    core.state.mode = CoreState::SafeIdle;
    assert_rejected(core.run(start, 0), Reason::TicketConsumed);
    assert_eq!(core.starts(), 1);

    let mut full = Core::new();
    for _ in 0..TICKET_CAPACITY {
        full.ticket(TicketPurpose::Start, 100, 0);
    }
    let request = Command::RequestTicket {
        purpose: TicketPurpose::Start,
        budget_ms: 100,
    };
    assert_rejected(full.run(request, 0), Reason::TicketCapacity);
    full.ticket(TicketPurpose::Start, 100, 100);
    assert_eq!(full.state.tickets.len(), 1);
}

#[test]
// {
//   "責務": "再観測が回数と期限で終わり、入力もStopも起こさないことを確かめる",
//   "処理": ["frameなし2回、古いframe、期限、Stopとscene切替の失効を確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn reobserve_is_bounded_without_fresh_frames() {
    let mut core = Core::new();
    core.rearm();
    core.start();
    let effects = core.effects.len();
    let result = begin_step(&core.state, 1, CoreTick(0));
    core.apply(result);
    let result = observe_more(&core.state, 1, None, CoreTick(1));
    assert!(matches!(
        core.apply(result)[..],
        [Event::ObserveMore {
            attempts: 1,
            evidence_count: 0,
            ..
        }]
    ));
    let result = observe_more(&core.state, 1, None, CoreTick(2));
    assert!(matches!(
        core.apply(result)[..],
        [Event::Abstained {
            attempts: 2,
            evidence_count: 0,
            ..
        }]
    ));
    let result = observe_more(&core.state, 1, Some(1), CoreTick(3));
    assert_rejected(core.apply(result), Reason::NoEpisode);
    let result = begin_step(&core.state, 1, CoreTick(3));
    assert_rejected(core.apply(result), Reason::StaleStep);
    assert_eq!(core.state.mode, CoreState::Running);

    let result = begin_step(&core.state, 2, CoreTick(10));
    core.apply(result);
    for (now, attempts) in [(11, 1), (12, 2)] {
        let result = observe_more(&core.state, 2, Some(7), CoreTick(now));
        let events = core.apply(result);
        if attempts == 1 {
            assert!(matches!(
                events[..],
                [Event::ObserveMore {
                    evidence_count: 1,
                    ..
                }]
            ));
        } else {
            assert!(matches!(
                events[..],
                [Event::Abstained {
                    evidence_count: 1,
                    ..
                }]
            ));
        }
    }

    let result = begin_step(&core.state, 3, CoreTick(0));
    core.apply(result);
    let result = observe_more(&core.state, 3, Some(8), CoreTick(REOBSERVE_BUDGET_MS));
    assert!(matches!(
        core.apply(result)[..],
        [Event::Abstained { attempts: 0, .. }]
    ));
    assert_eq!(core.effects.len(), effects);

    let result = begin_step(&core.state, 4, CoreTick(0));
    core.apply(result);
    let result = scene_changed(&core.state);
    core.apply(result);
    assert!(core.state.reobserve.is_none());
    let result = begin_step(&core.state, 5, CoreTick(0));
    core.apply(result);
    core.run(Command::Stop, 0);
    assert!(core.state.reobserve.is_none());
    let result = begin_step(&core.state, 6, CoreTick(0));
    assert_rejected(core.apply(result), Reason::NotRunning);
}

#[test]
// {
//   "責務": "u64の溢れはErrorになり入力しないことを確かめる",
//   "処理": ["Stop、Rearm、ticket番号、時刻の溢れを確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn overflow_enters_error_without_input() {
    for running in [false, true] {
        let mut core = Core::new();
        core.rearm();
        if running {
            core.start();
        }
        core.state.stop_sequence = u64::MAX;
        core.run(Command::Stop, 0);
        assert_eq!(core.state.mode, CoreState::Error);
        assert!(!core.state.armed && core.state.stop_latched);
        assert!(matches!(core.effects.last(), Some(Effect::FakeStop { .. })));
        let request = Command::RequestTicket {
            purpose: TicketPurpose::Rearm,
            budget_ms: 1,
        };
        assert_rejected(core.run(request, 0), Reason::ErrorState);
    }

    let mut rearm = Core::new();
    rearm.state.run_generation = u64::MAX;
    assert_eq!(rearm.rearm(), vec![Event::Errored]);
    assert_eq!(rearm.state.mode, CoreState::Error);
    assert!(!rearm.state.armed && rearm.effects.is_empty());

    for (counter, now) in [(u64::MAX, 0), (0, u64::MAX)] {
        let mut core = Core::new();
        core.state.ticket_counter = counter;
        let request = Command::RequestTicket {
            purpose: TicketPurpose::Start,
            budget_ms: 1,
        };
        assert_eq!(core.run(request, now), vec![Event::Errored]);
        assert_eq!(core.state.mode, CoreState::Error);
    }
}

#[test]
// {
//   "責務": "生成した多数の入力列で、Stop後は明示Rearmまで開始しないことを確かめる",
//   "処理": [
//     "固定seedのxorshiftで1000件の入力を20系列作る",
//     "latchの解除はRearm命令の時だけであることを確認する",
//     "停止後にFakeStartが出ないことを独立のflagで確認する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
fn generated_sequences_never_start_after_stop_without_rearm() {
    let (mut total_starts, mut total_stops) = (0, 0);
    for seed in 1..=20_u64 {
        let mut random = seed.wrapping_mul(0x9E37_79B9_7F4A_7C15);
        let mut core = Core::new();
        let mut history: Vec<AuthorizedCommand> = Vec::new();
        let mut halted = true;
        for step in 0..1000_u64 {
            random ^= random << 13;
            random ^= random >> 7;
            random ^= random << 17;
            let ticket_id = core
                .state
                .tickets
                .last()
                .map_or_else(|| id("none"), |t| t.id.clone());
            let command = match random % 12 {
                0 | 1 => Some(Command::RequestTicket {
                    purpose: TicketPurpose::Rearm,
                    budget_ms: 50,
                }),
                2 | 3 => Some(Command::RequestTicket {
                    purpose: TicketPurpose::Start,
                    budget_ms: 50,
                }),
                4 => Some(Command::Rearm {
                    ticket_id,
                    expected_stop_sequence: core.state.stop_sequence,
                }),
                5 | 6 => Some(Command::Start { ticket_id }),
                7 => Some(Command::Stop),
                _ => None,
            };
            let was_latched = core.state.stop_latched;
            let before = core.effects.len();
            let mut rearm_sent = false;
            let mut stop_sent = false;
            if let Some(command) = command {
                rearm_sent = matches!(command, Command::Rearm { .. });
                stop_sent = command == Command::Stop;
                let authorized = core.authorized(&format!("g-{step}"), command);
                core.send(&authorized, step);
                history.push(authorized);
            } else if random % 12 == 8 && !history.is_empty() {
                // 過去の命令の再送。
                let old = history[(random >> 8) as usize % history.len()].clone();
                rearm_sent = matches!(old.command, Command::Rearm { .. });
                stop_sent = old.command == Command::Stop;
                core.send(&old, step);
            } else if random % 12 == 9 && (random >> 8) % 8 == 0 {
                let result = set_channel(&core.state, Channel::Control, false);
                core.apply(result);
                stop_sent = true;
                let result = set_channel(&core.state, Channel::Control, true);
                core.apply(result);
            } else {
                core.release();
            }
            if stop_sent {
                halted = true;
                total_stops += 1;
                assert!(core.state.stop_latched && !core.state.armed);
            }
            if was_latched && !core.state.stop_latched {
                assert!(rearm_sent, "seed {seed} step {step}");
                halted = false;
            }
            for effect in &core.effects[before..] {
                if matches!(effect, Effect::FakeStart { .. }) {
                    assert!(!halted, "seed {seed} step {step}");
                }
            }
        }
        total_starts += core.starts();
    }
    // 生成列が実際に開始と停止へ到達していることを確認する。
    assert!(
        total_starts > 20 && total_stops > 200,
        "{total_starts} {total_stops}"
    );
}
