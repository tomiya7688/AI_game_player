//! 認証済みの2系統pipeで`Runtime`を常駐させます。control、stop、ownerは別のthreadです。

use std::sync::{mpsc, Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use super::{Backend, Reply, Runtime};
use crate::ipc_auth::{
    authenticate, AuthError, AuthenticatedPeer, Authorized, Clock, Disconnected, Entropy,
    IpcAuthority, OsEntropy, PipeConnection,
};
use crate::ipc_windows::{PipeChannel, PipePair};
use crate::protocol::{BudgetMs, Channel, Envelope, Role, U64Text};
use crate::runtime_state::CoreTick;

/// 応答1件の書込み期限と、受信が始まったframeの読込み期限。
const IO_BUDGET: Duration = Duration::from_secs(2);
/// 停止系がframeを待つ期限。短い期限は部分到着したframeで接続を切るため、実質無期限にして終了は中断で伝える。
const STOP_WAIT: Duration = Duration::from_secs(365 * 24 * 60 * 60);
/// controlが受信と応答を確認する間隔。
const CONTROL_POLL: Duration = Duration::from_millis(1);
/// 終了時にthreadを待つ上限。
const JOIN_BUDGET: Duration = Duration::from_secs(2);
const THREADS: usize = 3;

// {
//   "責務": "同じCONTROL sessionとして認証した2系統と認証の状態を持つ。acceptだけが作る",
//   "フィールド": {"pipes": "2系統のpipe", "control": "control系の相手", "stop": "停止系の相手", "authority": "認可の状態"}
// }
#[derive(Debug)]
pub struct AuthenticatedPipePair {
    pipes: PipePair,
    control: AuthenticatedPeer,
    stop: AuthenticatedPeer,
    authority: IpcAuthority<OsEntropy>,
}

// {
//   "責務": "終了の結果",
//   "フィールド": {"released": "backendの解放を確認した", "joined": "全threadが期限内に終わった"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ShutdownReport {
    pub released: bool,
    pub joined: bool,
}

impl ShutdownReport {
    // {
    //   "責務": "安全に終了できたかを返す",
    //   "処理": ["解放とjoinの両方を確認する"],
    //   "引数": {},
    //   "戻り値": {"safe": "両方そろえばtrue"}
    // }
    pub fn safe(self) -> bool {
        self.released && self.joined
    }
}

// {
//   "責務": "1系統の接続を待って認証する",
//   "処理": ["acceptして相互認証する"],
//   "引数": {"channel": "pipe", "stop": "停止系か", "authority": "認証の状態", "clock": "時計", "deadline": "接続待ちの期限"},
//   "戻り値": {"peer": "認証済みの相手。失敗は理由"}
// }
fn admit<E: Entropy>(
    channel: &mut PipeChannel,
    stop: bool,
    authority: &Mutex<IpcAuthority<E>>,
    clock: &impl Clock,
    deadline: Instant,
) -> Result<AuthenticatedPeer, AuthError> {
    channel.accept(deadline).map_err(|_| AuthError::Transport)?;
    let mut connection = if stop {
        PipeConnection::stop(channel)
    } else {
        PipeConnection::control(channel)
    };
    authenticate(&mut connection, authority, clock)
}

impl AuthenticatedPipePair {
    // {
    //   "責務": "control、停止系の順に受けて認証する",
    //   "処理": ["両方がCONTROLで同じsessionであることを確認する。失敗したpipeはDropで閉じる"],
    //   "引数": {"pipes": "bind済みの2系統", "authority": "bootstrapの鍵", "clock": "時計", "deadline": "接続待ちの期限"},
    //   "戻り値": {"pair": "認証済みの組。失敗は理由"}
    // }
    pub fn accept(
        mut pipes: PipePair,
        authority: IpcAuthority<OsEntropy>,
        clock: &impl Clock,
        deadline: Instant,
    ) -> Result<Self, AuthError> {
        let authority = Mutex::new(authority);
        let control = admit(&mut pipes.control, false, &authority, clock, deadline)?;
        if control.role() != Role::Control {
            return Err(AuthError::NotAllowed);
        }
        let stop = admit(&mut pipes.stop, true, &authority, clock, deadline)?;
        if stop.session_id() != control.session_id() {
            return Err(AuthError::UnknownSession);
        }
        Ok(Self {
            pipes,
            control,
            stop,
            authority: authority.into_inner().map_err(|_| AuthError::Poisoned)?,
        })
    }
}

// {
//   "責務": "1系統の送信。Envelopeの共通値と連番を付ける",
//   "フィールド": {"sequence": "次の連番", "boot_id": "Core起動ID", "session_id": "session"}
// }
struct Sender {
    sequence: u64,
    boot_id: crate::protocol::Hex32,
    session_id: crate::protocol::Hex32,
}

impl Sender {
    // {
    //   "責務": "認証の続きの連番で始める",
    //   "処理": ["相手のbootとsessionを写し、連番を3にする"],
    //   "引数": {"peer": "認証済みの相手"},
    //   "戻り値": {"sender": "送信の状態"}
    // }
    fn new(peer: &AuthenticatedPeer) -> Self {
        Self {
            sequence: 3,
            boot_id: peer.boot_id().clone(),
            session_id: peer.session_id().clone(),
        }
    }

    // {
    //   "責務": "応答を1件書く",
    //   "処理": ["Envelopeにして期限内に書く"],
    //   "引数": {"pipe": "送り先", "reply": "応答"},
    //   "戻り値": {"sent": "書けたらtrue"}
    // }
    fn send(&mut self, pipe: &mut PipeChannel, reply: Reply) -> bool {
        let Ok(budget) = BudgetMs::try_from(IO_BUDGET.as_millis() as u64) else {
            return false;
        };
        let envelope = Envelope {
            message: reply.message,
            boot_id: Some(self.boot_id.clone()),
            session_id: Some(self.session_id.clone()),
            run_generation: U64Text(reply.run_generation),
            source_generation: U64Text(0),
            action_generation: U64Text(0),
            sequence: U64Text(self.sequence),
            correlation_id: reply.correlation_id,
            deadline_budget_ms: budget,
        };
        self.sequence = self.sequence.saturating_add(1);
        pipe.write_frame(&envelope, Instant::now() + IO_BUDGET)
            .is_ok()
    }
}

// {
//   "責務": "認可する。authorityのlockが壊れていれば拒否する（Issue #698のfail-closed）",
//   "処理": ["lockして認可する"],
//   "引数": {"authority": "認可の状態", "peer": "相手", "envelope": "受信", "now": "Core時刻"},
//   "戻り値": {"authorized": "認可結果。拒否とpoisonはNone"}
// }
fn authorize(
    authority: &Mutex<IpcAuthority<OsEntropy>>,
    peer: &mut AuthenticatedPeer,
    envelope: &Envelope,
    now: CoreTick,
) -> Option<Authorized> {
    let mut guard: MutexGuard<'_, IpcAuthority<OsEntropy>> = authority.lock().ok()?;
    guard.authorize(peer, envelope, now).ok()
}

// {
//   "責務": "接続を失効させて停止へ反映する。lockが壊れていても停止は必ず効かせる",
//   "処理": [
//     "authorityで失効させる",
//     "poisonなら相手の値から切断の内容を作り、停止をlatchする"
//   ],
//   "引数": {"runtime": "Core", "peer": "切断した相手", "authority": "認可の状態"},
//   "戻り値": []
// }
fn release_peer<B: Backend, C: Clock>(
    runtime: &Runtime<B, C>,
    peer: AuthenticatedPeer,
    authority: &Mutex<IpcAuthority<OsEntropy>>,
) {
    let disconnected = match authority.lock() {
        Ok(mut guard) => guard.disconnect(peer),
        Err(_) => Disconnected {
            role: peer.role(),
            channel: peer.channel(),
            session_id: peer.session_id().clone(),
            session_revoked: peer.channel() == Channel::Control,
        },
    };
    runtime.disconnect(&disconnected);
}

// {
//   "責務": "control系のthread。受信と、ownerの応答の送信を交互に行う",
//   "処理": [
//     "応答を送り、受信byteがある時だけframeを読んで認可して渡す",
//     "失敗、認可違反、応答の溢れは接続を失効させて停止する"
//   ],
//   "引数": {"runtime": "Core", "pipe": "control系", "peer": "相手", "authority": "認可の状態"},
//   "戻り値": []
// }
fn serve_control<B: Backend, C: Clock>(
    runtime: &Runtime<B, C>,
    mut pipe: PipeChannel,
    mut peer: AuthenticatedPeer,
    authority: &Mutex<IpcAuthority<OsEntropy>>,
) {
    let mut sender = Sender::new(&peer);
    'serve: loop {
        for reply in runtime.take_replies() {
            if !sender.send(&mut pipe, reply) {
                break 'serve;
            }
        }
        if runtime.is_closed() || runtime.overflowed() {
            break;
        }
        match pipe.available() {
            Ok(0) => {
                runtime.wait_replies(CONTROL_POLL);
                continue;
            }
            Ok(_) => {}
            Err(_) => break,
        }
        let Ok(envelope) = pipe.read_frame(Instant::now() + IO_BUDGET) else {
            break;
        };
        let now = runtime.now();
        let Some(authorized) = authorize(authority, &mut peer, &envelope, now) else {
            break;
        };
        for reply in runtime.submit(authorized, &envelope.correlation_id) {
            if !sender.send(&mut pipe, reply) {
                break 'serve;
            }
        }
    }
    release_peer(runtime, peer, authority);
}

// {
//   "責務": "停止系のthread。通常queueやownerを待たずにStopを効かせる",
//   "処理": [
//     "Stopをlatchして受付を返し、送信の成否にかかわらず解放して完了を返す",
//     "失敗や認可違反は接続を失効させて停止する"
//   ],
//   "引数": {"runtime": "Core", "pipe": "停止系", "peer": "相手", "authority": "認可の状態"},
//   "戻り値": []
// }
fn serve_stop<B: Backend, C: Clock>(
    runtime: &Runtime<B, C>,
    mut pipe: PipeChannel,
    mut peer: AuthenticatedPeer,
    authority: &Mutex<IpcAuthority<OsEntropy>>,
) {
    let mut sender = Sender::new(&peer);
    while !runtime.is_closed() {
        let envelope = match pipe.read_frame(Instant::now() + STOP_WAIT) {
            Ok(envelope) => envelope,
            Err(crate::ipc_windows::Error::Timeout) => continue,
            Err(_) => break,
        };
        let now = runtime.now();
        let Some(authorized) = authorize(authority, &mut peer, &envelope, now) else {
            break;
        };
        let correlation_id = &envelope.correlation_id;
        let sent = match authorized {
            Authorized::Command(command) => {
                let mut sent = true;
                for reply in runtime.stop(&command) {
                    sent = sent && sender.send(&mut pipe, reply);
                }
                match runtime.release_reply(correlation_id) {
                    Some(reply) => sent && sender.send(&mut pipe, reply),
                    None => sent,
                }
            }
            other => runtime
                .submit(other, correlation_id)
                .into_iter()
                .all(|reply| sender.send(&mut pipe, reply)),
        };
        if !sent {
            break;
        }
    }
    release_peer(runtime, peer, authority);
}

// {
//   "責務": "threadの終了を、panicでも通知する",
//   "フィールド": {"0": "通知先"}
// }
struct Done(mpsc::Sender<()>);

impl Drop for Done {
    // {
    //   "責務": "終了を1回送る",
    //   "処理": ["受け手がいなくても無視する"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn drop(&mut self) {
        let _ = self.0.send(());
    }
}

impl<B: Backend, C: Clock + Clone + Send + Sync + 'static> Runtime<B, C> {
    // {
    //   "責務": "認証済みの2系統で常駐し、どれかのthreadが終わったら停止して閉じる",
    //   "処理": [
    //     "control、停止系、ownerのthreadを起動する",
    //     "latch、queueの無効化、解放の後にpipeを中断し、期限内のjoinを待つ"
    //   ],
    //   "引数": {"pair": "認証済みの2系統", "backend": "効果の渡し先", "clock": "時計"},
    //   "戻り値": {"report": "解放とjoinの結果"}
    // }
    pub fn run(pair: AuthenticatedPipePair, backend: B, clock: C) -> ShutdownReport {
        let AuthenticatedPipePair {
            pipes: PipePair { control, stop },
            control: control_peer,
            stop: stop_peer,
            authority,
        } = pair;
        let runtime = Arc::new(Runtime::new(
            control_peer.boot_id().clone(),
            control_peer.session_id().clone(),
            backend,
            clock,
        ));
        let authority = Arc::new(Mutex::new(authority));
        let cancellers = [control.canceller(), stop.canceller()];
        let (done, finished) = mpsc::channel();

        let (core, auth, exit) = (runtime.clone(), authority.clone(), Done(done.clone()));
        thread::spawn(move || {
            let _exit = exit;
            serve_stop(&core, stop, stop_peer, &auth);
        });
        let (core, auth, exit) = (runtime.clone(), authority, Done(done.clone()));
        thread::spawn(move || {
            let _exit = exit;
            serve_control(&core, control, control_peer, &auth);
        });
        let (core, exit) = (runtime.clone(), Done(done));
        thread::spawn(move || {
            let _exit = exit;
            core.run_owner();
        });

        let _ = finished.recv();
        runtime.shutdown();
        for canceller in &cancellers {
            // 失敗してもjoinの期限で打ち切り、joined=falseになる。
            let _ = canceller.cancel();
        }
        let deadline = Instant::now() + JOIN_BUDGET;
        let mut ended = 1;
        while ended < THREADS
            && finished
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .is_ok()
        {
            ended += 1;
        }
        ShutdownReport {
            released: runtime.release().is_some(),
            joined: ended == THREADS,
        }
    }
}
