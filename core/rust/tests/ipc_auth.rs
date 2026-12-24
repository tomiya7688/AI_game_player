//! Issue #698: 相互認証、session参加、認可表、失効の正負を偽の時計と乱数で確認する。

use std::cell::Cell;
use std::collections::VecDeque;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use ai_game_player_core::bootstrap;
use ai_game_player_core::ipc_auth::{
    authenticate, from_hex, mac, to_hex, verify_mac, AuthError, AuthenticatedPeer, Authorized,
    Binding, Channels, Clock, Connection, Entropy, IpcAuthority, PeerKey, PeerProcess, Secret,
    Side, HANDSHAKE_BUDGET,
};
use ai_game_player_core::protocol::{
    Auth, BudgetMs, Channel, Code, Empty, Envelope, Hello, Hex32, Hex64, Message, Ping,
    RequestRearm, RequestStart, RequestStop, RequestTicket, Role, TicketPurpose, U64Text, WireId,
    WorkerResult,
};
use ai_game_player_core::runtime_state::{set_channel, transition, CoreTick, Event, Reason, State};
use serde_json::Value;
use sha2::{Digest, Sha256};

const BOOT: [u8; 16] = [0x11; 16];
const KEY_ID: [u8; 16] = [0x33; 16];
const SESSION: [u8; 16] = [0x22; 16];
const WORKER_KEY_ID: [u8; 16] = [0x66; 16];

// {
//   "責務": "指定した値の列で乱数を置き換える。尽きたら連番を使う",
//   "フィールド": {"script": "次の呼出しで埋める値", "next": "尽きた後の値", "fail": "取得失敗にする"}
// }
#[derive(Default)]
struct FakeEntropy {
    script: VecDeque<u8>,
    next: u8,
    fail: bool,
}

impl Entropy for FakeEntropy {
    // {
    //   "責務": "bufferを1種類の値で埋める",
    //   "処理": ["scriptがあれば先頭、なければ連番を使う"],
    //   "引数": {"buffer": "出力先"},
    //   "戻り値": {"result": "failならEntropy"}
    // }
    fn fill(&mut self, buffer: &mut [u8]) -> Result<(), AuthError> {
        if self.fail {
            return Err(AuthError::Entropy);
        }
        let value = self.script.pop_front().unwrap_or_else(|| {
            self.next = self.next.wrapping_add(1);
            self.next
        });
        buffer.fill(value);
        Ok(())
    }
}

// {
//   "責務": "試験用の固定鍵を作る",
//   "処理": ["00から1fの32 byteを使う"],
//   "引数": {},
//   "戻り値": {"secret": "goldenの鍵"}
// }
fn secret() -> Secret {
    Secret::new(std::array::from_fn(|index| index as u8))
}

// {
//   "責務": "正規の相手processを作る",
//   "処理": ["固定のPIDと生成時刻を使う"],
//   "引数": {},
//   "戻り値": {"peer": "相手"}
// }
fn parent() -> PeerProcess {
    PeerProcess::new(10, 1000, "S-1-5-5-1-2")
}

// {
//   "責務": "controlとworkerの鍵を持つ認証状態を作る",
//   "処理": ["workerには別の鍵と別の相手を割り当てる"],
//   "引数": {"entropy": "乱数"},
//   "戻り値": {"authority": "認証状態"}
// }
fn authority(entropy: FakeEntropy) -> IpcAuthority<FakeEntropy> {
    let keys = vec![
        PeerKey {
            role: Role::Control,
            key_id: KEY_ID,
            secret: secret(),
            channels: Channels {
                control: true,
                stop: true,
            },
            expected: parent(),
        },
        PeerKey {
            role: Role::WorkerResult,
            key_id: WORKER_KEY_ID,
            secret: Secret::new([9; 32]),
            channels: Channels {
                control: true,
                stop: false,
            },
            expected: PeerProcess::new(20, 2000, "S-1-5-5-1-2"),
        },
    ];
    IpcAuthority::new(BOOT, keys, entropy).unwrap()
}

// {
//   "責務": "16 byteをHex32にする",
//   "処理": ["hexへ変換する"],
//   "引数": {"bytes": "値"},
//   "戻り値": {"value": "Hex32"}
// }
fn hex32(bytes: &[u8; 16]) -> Hex32 {
    Hex32::try_from(to_hex(bytes)).unwrap()
}

// {
//   "責務": "試験用のEnvelopeを作る",
//   "処理": ["世代0、予算1000msで組み立てる"],
//   "引数": {"message": "payload", "session": "header。Noneはnull", "sequence": "連番"},
//   "戻り値": {"envelope": "message"}
// }
fn envelope(message: Message, session: Option<Hex32>, sequence: u64) -> Envelope {
    Envelope {
        message,
        boot_id: session.as_ref().map(|_| hex32(&BOOT)),
        session_id: session,
        run_generation: U64Text(0),
        source_generation: U64Text(0),
        action_generation: U64Text(0),
        sequence: U64Text(sequence),
        correlation_id: WireId::try_from("c-1".to_owned()).unwrap(),
        deadline_budget_ms: BudgetMs::try_from(1000).unwrap(),
    }
}

// {
//   "責務": "HELLOを作る",
//   "処理": ["nonceは1種類の値で埋める"],
//   "引数": {"role": "role", "channel": "系統", "join": "参加先", "nonce": "nonceの値"},
//   "戻り値": {"hello": "message"}
// }
fn hello(role: Role, channel: Channel, join: Option<Hex32>, nonce: u8) -> Envelope {
    envelope(
        Message::Hello(Hello {
            client_nonce: Hex64::try_from(to_hex(&[nonce; 32])).unwrap(),
            role,
            channel,
            join_session_id: join,
        }),
        None,
        1,
    )
}

// {
//   "責務": "clientがCHALLENGEから組み立てる束縛値を作る",
//   "処理": ["HELLOの値とCHALLENGEのheader・payloadを合わせる"],
//   "引数": {"hello": "送ったHELLO", "challenge": "受けたCHALLENGE"},
//   "戻り値": {"binding": "MACの入力"}
// }
fn binding(hello: &Envelope, challenge: &Envelope) -> Binding {
    let (Message::Hello(h), Message::Challenge(c)) = (&hello.message, &challenge.message) else {
        panic!("not a handshake");
    };
    let id = |value: &Hex32| from_hex::<16>(value.as_str()).unwrap();
    Binding {
        boot: id(challenge.boot_id.as_ref().unwrap()),
        key_id: id(&c.key_id),
        session: id(challenge.session_id.as_ref().unwrap()),
        role: h.role,
        channel: h.channel,
        join: h.join_session_id.as_ref().map(id),
        client_nonce: from_hex(h.client_nonce.as_str()).unwrap(),
        server_nonce: from_hex(c.server_nonce.as_str()).unwrap(),
    }
}

// {
//   "責務": "指定のMACを持つAUTHを作る",
//   "処理": ["CHALLENGEのheaderをechoする"],
//   "引数": {"challenge": "CHALLENGE", "proof": "client MAC"},
//   "戻り値": {"auth": "message"}
// }
fn auth_with(challenge: &Envelope, proof: [u8; 32]) -> Envelope {
    envelope(
        Message::Auth(Auth {
            client_mac: Hex64::try_from(to_hex(&proof)).unwrap(),
        }),
        challenge.session_id.clone(),
        2,
    )
}

// {
//   "責務": "roleに対応する鍵でAUTHを作る",
//   "処理": ["束縛値からclient MACを計算する"],
//   "引数": {"hello": "HELLO", "challenge": "CHALLENGE"},
//   "戻り値": {"auth": "正しいAUTH"}
// }
fn auth(hello: &Envelope, challenge: &Envelope) -> Envelope {
    let binding = binding(hello, challenge);
    let key = match binding.role {
        Role::Control => secret(),
        Role::WorkerResult => Secret::new([9; 32]),
    };
    auth_with(challenge, mac(&key, Side::Client, &binding))
}

// {
//   "責務": "roleごとの正規の相手を返す",
//   "処理": ["workerは別のprocessにする"],
//   "引数": {"role": "role"},
//   "戻り値": {"peer": "相手"}
// }
fn expected(role: Role) -> PeerProcess {
    match role {
        Role::Control => parent(),
        Role::WorkerResult => PeerProcess::new(20, 2000, "S-1-5-5-1-2"),
    }
}

// {
//   "責務": "HELLOからAUTH_OKまでを通す",
//   "処理": ["beginとfinishを同じ時刻で呼ぶ"],
//   "引数": {"authority": "状態", "role": "role", "channel": "系統", "join": "参加先", "nonce": "nonce"},
//   "戻り値": {"peer": "認証済みの相手。拒否は理由"}
// }
fn connect(
    authority: &mut IpcAuthority<FakeEntropy>,
    role: Role,
    channel: Channel,
    join: Option<Hex32>,
    nonce: u8,
) -> Result<AuthenticatedPeer, AuthError> {
    let now = Instant::now();
    let hello = hello(role, channel, join, nonce);
    let (id, challenge) =
        authority.begin(channel, expected(role), &hello, now + HANDSHAKE_BUDGET, now)?;
    let (peer, ok) = authority.finish(id, &auth(&hello, &challenge), now)?;
    assert!(matches!(ok.message, Message::AuthOk(_)));
    assert_eq!(ok.sequence.0, 2);
    Ok(peer)
}

// {
//   "責務": "goldenを読む",
//   "処理": ["共有fixtureをJSONとして解析する"],
//   "引数": {},
//   "戻り値": {"golden": "値"}
// }
fn golden() -> Value {
    serde_json::from_str(include_str!("fixtures/ipc_auth_v1_golden.json")).unwrap()
}

// {
//   "責務": "goldenの文字列を読む",
//   "処理": ["keyの値を返す"],
//   "引数": {"golden": "fixture", "name": "key"},
//   "戻り値": {"text": "値"}
// }
fn text<'a>(golden: &'a Value, name: &str) -> &'a str {
    golden[name].as_str().unwrap()
}

#[test]
// {
//   "責務": "transcriptと2つのMACが共有goldenと一致することを確認する",
//   "処理": ["fixtureの値から計算して比べる"],
//   "引数": {},
//   "戻り値": []
// }
fn transcript_and_macs_match_the_shared_golden() {
    let g = golden();
    let binding = Binding {
        boot: from_hex(text(&g, "boot")).unwrap(),
        key_id: from_hex(text(&g, "key_id")).unwrap(),
        session: from_hex(text(&g, "session")).unwrap(),
        role: Role::Control,
        channel: Channel::Control,
        join: None,
        client_nonce: from_hex(text(&g, "client_nonce")).unwrap(),
        server_nonce: from_hex(text(&g, "server_nonce")).unwrap(),
    };
    let key = Secret::new(from_hex(text(&g, "key")).unwrap());
    let transcript = binding.transcript();
    assert_eq!(
        g["transcript_length"].as_u64(),
        Some(transcript.len() as u64)
    );
    assert_eq!(
        to_hex(&Sha256::digest(transcript)),
        text(&g, "transcript_sha256")
    );
    assert_eq!(
        to_hex(&mac(&key, Side::Server, &binding)),
        text(&g, "server_mac")
    );
    assert_eq!(
        to_hex(&mac(&key, Side::Client, &binding)),
        text(&g, "client_mac")
    );
}

#[test]
// {
//   "責務": "serverの経路がgoldenのCHALLENGEを作り、goldenのAUTHを受けることを確認する",
//   "処理": ["乱数を固定してbeginとfinishを呼ぶ"],
//   "引数": {},
//   "戻り値": []
// }
fn authority_reproduces_the_golden_exchange() {
    let g = golden();
    let mut authority = authority(FakeEntropy {
        script: VecDeque::from([0x22, 0x55]),
        ..FakeEntropy::default()
    });
    let now = Instant::now();
    let hello = hello(Role::Control, Channel::Control, None, 0x44);
    let (id, challenge) = authority
        .begin(
            Channel::Control,
            parent(),
            &hello,
            now + HANDSHAKE_BUDGET,
            now,
        )
        .unwrap();
    let Message::Challenge(body) = &challenge.message else {
        panic!("not a challenge");
    };
    assert_eq!(body.server_mac.as_str(), text(&g, "server_mac"));
    assert_eq!(challenge.session_id, Some(hex32(&SESSION)));
    let proof = from_hex(text(&g, "client_mac")).unwrap();
    let (peer, _) = authority
        .finish(id, &auth_with(&challenge, proof), now)
        .unwrap();
    assert_eq!(peer.session_id(), &hex32(&SESSION));
    assert_eq!(peer.process().process_id(), 10);
    assert_eq!(peer.last_sequence(), 2);
}

#[test]
// {
//   "責務": "束縛値やMACやheaderの改変がすべて失敗し、challengeが1回で消えることを確認する",
//   "処理": ["1項目ずつ変えたAUTHを送る", "同じ番号の再利用を拒否する"],
//   "引数": {},
//   "戻り値": []
// }
fn any_tampered_binding_fails() {
    let mut authority = authority(FakeEntropy::default());
    let changes: [fn(&mut Binding); 8] = [
        |b| b.client_nonce[0] ^= 1,
        |b| b.session[0] ^= 1,
        |b| b.role = Role::WorkerResult,
        |b| b.channel = Channel::Stop,
        |b| b.join = Some([0; 16]),
        |b| b.boot[15] ^= 1,
        |b| b.key_id[0] ^= 1,
        |b| b.server_nonce[31] ^= 1,
    ];
    let now = Instant::now();
    for (index, change) in changes.iter().enumerate() {
        let hello = hello(Role::Control, Channel::Control, None, index as u8);
        let (id, challenge) = authority
            .begin(
                Channel::Control,
                parent(),
                &hello,
                now + HANDSHAKE_BUDGET,
                now,
            )
            .unwrap();
        let mut altered = binding(&hello, &challenge);
        change(&mut altered);
        let wrong = auth_with(&challenge, mac(&secret(), Side::Client, &altered));
        assert_eq!(
            authority.finish(id, &wrong, now).unwrap_err(),
            AuthError::BadMac
        );
        // 失敗後は正しいAUTHでも受けない。
        assert_eq!(
            authority
                .finish(id, &auth(&hello, &challenge), now)
                .unwrap_err(),
            AuthError::UnknownHandshake
        );
    }

    // serverのMACを写しただけのAUTHは、向きのlabelが違うので通らない。
    let echoed = hello(Role::Control, Channel::Control, None, 101);
    let (id, challenge) = authority
        .begin(
            Channel::Control,
            parent(),
            &echoed,
            now + HANDSHAKE_BUDGET,
            now,
        )
        .unwrap();
    let Message::Challenge(body) = &challenge.message else {
        panic!("not a challenge");
    };
    let reflected = auth_with(&challenge, from_hex(body.server_mac.as_str()).unwrap());
    assert_eq!(
        authority.finish(id, &reflected, now).unwrap_err(),
        AuthError::BadMac
    );

    let hello = hello(Role::Control, Channel::Control, None, 100);
    let (id, challenge) = authority
        .begin(
            Channel::Control,
            parent(),
            &hello,
            now + HANDSHAKE_BUDGET,
            now,
        )
        .unwrap();
    let mut moved = auth(&hello, &challenge);
    moved.session_id = Some(hex32(&[7; 16]));
    assert_eq!(
        authority.finish(id, &moved, now).unwrap_err(),
        AuthError::HeaderMismatch
    );
}

#[test]
// {
//   "責務": "別serverと古いAUTHの再送を拒否することを確認する",
//   "処理": [
//     "別の鍵のserver MACはclient側の検証で失敗する",
//     "直近のnonceは拒否する",
//     "記録から追い出した後も古いAUTHはserver nonce不一致で失敗する"
//   ],
//   "引数": {},
//   "戻り値": []
// }
fn foreign_server_and_replayed_auth_are_rejected() {
    let mut authority = authority(FakeEntropy::default());
    let now = Instant::now();
    let deadline = now + HANDSHAKE_BUDGET;
    let first = hello(Role::Control, Channel::Control, None, 0);
    let (id, challenge) = authority
        .begin(Channel::Control, parent(), &first, deadline, now)
        .unwrap();
    let old_auth = auth(&first, &challenge);
    let Message::Challenge(body) = &challenge.message else {
        panic!("not a challenge");
    };
    let server_mac = from_hex(body.server_mac.as_str()).unwrap();
    let bound = binding(&first, &challenge);
    assert!(verify_mac(&secret(), Side::Server, &bound, &server_mac));
    assert!(!verify_mac(
        &Secret::new([8; 32]),
        Side::Server,
        &bound,
        &server_mac
    ));
    authority.abort(id);
    assert_eq!(
        authority
            .begin(Channel::Control, parent(), &first, deadline, now)
            .unwrap_err(),
        AuthError::ReplayedNonce
    );
    for nonce in 1..=32 {
        let next = hello(Role::Control, Channel::Control, None, nonce);
        let (id, _) = authority
            .begin(Channel::Control, parent(), &next, deadline, now)
            .unwrap();
        authority.abort(id);
    }
    let (id, fresh) = authority
        .begin(Channel::Control, parent(), &first, deadline, now)
        .unwrap();
    // headerは新しいsessionに付け替え、MACだけを古いものにする。
    let mut replay = old_auth;
    replay.session_id = fresh.session_id.clone();
    assert_eq!(
        authority.finish(id, &replay, now).unwrap_err(),
        AuthError::BadMac
    );
}

#[test]
// {
//   "責務": "開始から2000ms以上は失敗にすることを確認する",
//   "処理": ["1999msは成功、2000msは失敗", "期限切れの認証待ちは枠を空ける"],
//   "引数": {},
//   "戻り値": []
// }
fn handshake_budget_ends_at_two_seconds() {
    let start = Instant::now();
    let deadline = start + HANDSHAKE_BUDGET;
    assert_eq!(HANDSHAKE_BUDGET, Duration::from_millis(2000));
    for (elapsed, accepted) in [(1999, true), (2000, false)] {
        let mut authority = authority(FakeEntropy::default());
        let hello = hello(Role::Control, Channel::Control, None, 1);
        let (id, challenge) = authority
            .begin(Channel::Control, parent(), &hello, deadline, start)
            .unwrap();
        let at = start + Duration::from_millis(elapsed);
        let result = authority.finish(id, &auth(&hello, &challenge), at);
        assert_eq!(result.is_ok(), accepted, "{elapsed}");
        if !accepted {
            assert_eq!(result.unwrap_err(), AuthError::Timeout);
        }
    }
    let mut authority = authority(FakeEntropy::default());
    let late = hello(Role::Control, Channel::Control, None, 1);
    assert_eq!(
        authority
            .begin(Channel::Control, parent(), &late, deadline, deadline)
            .unwrap_err(),
        AuthError::Timeout
    );
    authority
        .begin(Channel::Control, parent(), &late, deadline, start)
        .unwrap();
    let next = hello(Role::Control, Channel::Control, None, 2);
    authority
        .begin(
            Channel::Control,
            parent(),
            &next,
            deadline + HANDSHAKE_BUDGET,
            deadline,
        )
        .unwrap();
}

#[test]
// {
//   "責務": "表の組み合わせと正規の相手だけを受けることを確認する",
//   "処理": ["系統、join、相手、header、乱数失敗、鍵の組の負例を1つずつ確認する"],
//   "引数": {},
//   "戻り値": []
// }
fn only_listed_combinations_and_the_expected_peer_pass() {
    let mut authority = authority(FakeEntropy::default());
    let now = Instant::now();
    let deadline = now + HANDSHAKE_BUDGET;
    let control = connect(&mut authority, Role::Control, Channel::Control, None, 1).unwrap();
    let session = Some(control.session_id().clone());
    let mut reject = |channel, peer: PeerProcess, hello: Envelope| {
        authority
            .begin(channel, peer, &hello, deadline, now)
            .unwrap_err()
    };
    let stop = |join: Option<Hex32>| hello(Role::Control, Channel::Stop, join, 2);
    assert_eq!(
        reject(Channel::Stop, parent(), stop(None)),
        AuthError::JoinNotAllowed
    );
    assert_eq!(
        reject(Channel::Stop, parent(), stop(Some(hex32(&[7; 16])))),
        AuthError::UnknownSession
    );
    assert_eq!(
        reject(Channel::Control, parent(), stop(session.clone())),
        AuthError::ChannelNotAllowed
    );
    assert_eq!(
        reject(
            Channel::Control,
            parent(),
            hello(Role::Control, Channel::Control, session.clone(), 2)
        ),
        AuthError::JoinNotAllowed
    );
    assert_eq!(
        reject(
            Channel::Stop,
            expected(Role::WorkerResult),
            hello(Role::WorkerResult, Channel::Stop, session.clone(), 2)
        ),
        AuthError::ChannelNotAllowed
    );
    for other in [
        PeerProcess::new(11, 1000, "S-1-5-5-1-2"),
        PeerProcess::new(10, 1001, "S-1-5-5-1-2"),
        PeerProcess::new(10, 1000, "S-1-5-5-1-3"),
    ] {
        assert_eq!(
            reject(Channel::Stop, other, stop(session.clone())),
            AuthError::PeerMismatch
        );
    }
    let mut foreign_boot = stop(session.clone());
    foreign_boot.boot_id = Some(hex32(&[7; 16]));
    assert_eq!(
        reject(Channel::Stop, parent(), foreign_boot),
        AuthError::HeaderMismatch
    );
    let mut late_sequence = stop(session.clone());
    late_sequence.sequence = U64Text(3);
    assert_eq!(
        reject(Channel::Stop, parent(), late_sequence),
        AuthError::UnexpectedMessage
    );

    let mut broken = self::authority(FakeEntropy {
        fail: true,
        ..FakeEntropy::default()
    });
    let first = hello(Role::Control, Channel::Control, None, 1);
    assert_eq!(
        broken
            .begin(Channel::Control, parent(), &first, deadline, now)
            .unwrap_err(),
        AuthError::Entropy
    );

    let key = |role| PeerKey {
        role,
        key_id: KEY_ID,
        secret: secret(),
        channels: Channels {
            control: true,
            stop: true,
        },
        expected: parent(),
    };
    for keys in [
        vec![],
        vec![key(Role::Control), key(Role::Control)],
        vec![key(Role::WorkerResult)],
    ] {
        assert_eq!(
            IpcAuthority::new(BOOT, keys, FakeEntropy::default()).unwrap_err(),
            AuthError::InvalidKeys
        );
    }
}

#[test]
// {
//   "責務": "認証待ちと有効な接続の上限を確認する",
//   "処理": [
//     "controlの認証待ちがあってもstopは参加できる",
//     "同じ系統の認証待ちと有効な接続は1件"
//   ],
//   "引数": {},
//   "戻り値": []
// }
fn pending_and_active_slots_are_bounded() {
    let mut authority = authority(FakeEntropy::default());
    let now = Instant::now();
    let deadline = now + HANDSHAKE_BUDGET;
    let control = connect(&mut authority, Role::Control, Channel::Control, None, 1).unwrap();
    assert_eq!(
        connect(&mut authority, Role::Control, Channel::Control, None, 2).unwrap_err(),
        AuthError::ChannelBusy
    );
    let worker = hello(Role::WorkerResult, Channel::Control, None, 3);
    let (first, _) = authority
        .begin(
            Channel::Control,
            expected(Role::WorkerResult),
            &worker,
            deadline,
            now,
        )
        .unwrap();
    let again = hello(Role::WorkerResult, Channel::Control, None, 4);
    assert_eq!(
        authority
            .begin(
                Channel::Control,
                expected(Role::WorkerResult),
                &again,
                deadline,
                now
            )
            .unwrap_err(),
        AuthError::PendingFull
    );
    let session = Some(control.session_id().clone());
    connect(&mut authority, Role::Control, Channel::Stop, session, 5).unwrap();
    authority.abort(first);
}

// {
//   "責務": "許可表の確認に使う全request payloadを作る",
//   "処理": ["系統ごとの命令を並べる"],
//   "引数": {},
//   "戻り値": {"messages": "名前順の8件"}
// }
fn requests() -> [Message; 8] {
    let id = || WireId::try_from("t-1".to_owned()).unwrap();
    [
        Message::GetStatus(Empty {}),
        Message::Ping(Ping {
            nonce: hex32(&[1; 16]),
        }),
        Message::RequestTicket(RequestTicket {
            purpose: TicketPurpose::Rearm,
            budget_ms: BudgetMs::try_from(1000).unwrap(),
        }),
        Message::RequestStart(RequestStart { ticket_id: id() }),
        Message::RequestRearm(RequestRearm {
            ticket_id: id(),
            expected_stop_sequence: U64Text(0),
        }),
        Message::RequestStop(RequestStop {
            reason_code: Code::try_from("user".to_owned()).unwrap(),
        }),
        Message::WorkerResult(WorkerResult {
            job_id: id(),
            ticket_id: id(),
            result_ref: id(),
        }),
        Message::AuthOk(ai_game_player_core::protocol::AuthOk {
            role: Role::Control,
            channel: Channel::Control,
        }),
    ]
}

#[test]
// {
//   "責務": "roleと系統の許可表と連番の扱いを確認する",
//   "処理": ["全組み合わせを送る", "古い連番はSTOPだけ受ける", "別sessionのheaderを拒否する"],
//   "引数": {},
//   "戻り値": []
// }
fn each_role_and_channel_has_its_own_allow_list() {
    let mut authority = authority(FakeEntropy::default());
    let control = connect(&mut authority, Role::Control, Channel::Control, None, 1).unwrap();
    let session = Some(control.session_id().clone());
    let stop = connect(&mut authority, Role::Control, Channel::Stop, session, 2).unwrap();
    let worker = connect(
        &mut authority,
        Role::WorkerResult,
        Channel::Control,
        None,
        3,
    )
    .unwrap();
    let cases = [
        (control, [true, true, true, true, true, false, false, false]),
        (stop, [false, true, false, false, false, true, false, false]),
        (
            worker,
            [false, true, false, false, false, false, true, false],
        ),
    ];
    for (mut peer, allowed) in cases {
        let session = Some(peer.session_id().clone());
        for (index, (message, allowed)) in requests().into_iter().zip(allowed).enumerate() {
            let request = envelope(message, session.clone(), 3 + index as u64);
            let result = authority.authorize(&mut peer, &request, CoreTick(50));
            if allowed {
                if let Authorized::Command(command) = result.unwrap() {
                    assert_eq!(command.parent_expires, Some(CoreTick(1050)));
                    assert_eq!(command.channel, peer.channel());
                }
            } else {
                assert_eq!(result.unwrap_err(), AuthError::NotAllowed, "{index}");
            }
        }
        let ping = envelope(requests()[1].clone(), session, 3);
        assert_eq!(
            authority.authorize(&mut peer, &ping, CoreTick(0)),
            Err(AuthError::StaleSequence)
        );
        let other = envelope(requests()[1].clone(), Some(hex32(&[7; 16])), 99);
        assert_eq!(
            authority.authorize(&mut peer, &other, CoreTick(0)),
            Err(AuthError::HeaderMismatch)
        );
        if peer.channel() == Channel::Stop {
            let mut old = envelope(requests()[5].clone(), Some(peer.session_id().clone()), 3);
            old.run_generation = U64Text(0);
            assert!(matches!(
                authority.authorize(&mut peer, &old, CoreTick(0)),
                Ok(Authorized::Command(_))
            ));
        }
    }
}

#[test]
// {
//   "責務": "stopだけの切断がsessionを残したまま停止をlatchすることを確認する",
//   "処理": ["Rearm後にstopを切断し、ticketの失効とRearm拒否とcontrolの認可継続を見る"],
//   "引数": {},
//   "戻り値": []
// }
fn losing_the_stop_channel_latches_but_keeps_the_session() {
    let mut authority = authority(FakeEntropy::default());
    let mut control = connect(&mut authority, Role::Control, Channel::Control, None, 1).unwrap();
    let session = Some(control.session_id().clone());
    let stop = connect(
        &mut authority,
        Role::Control,
        Channel::Stop,
        session.clone(),
        2,
    )
    .unwrap();
    let mut state = State::new(control.boot_id().clone(), control.session_id().clone());
    state = set_channel(&state, Channel::Control, true).state;
    state = set_channel(&state, Channel::Stop, true).state;
    let mut sequence = 3;
    let mut apply = |authority: &mut IpcAuthority<FakeEntropy>, state: &State, message| {
        let mut request = envelope(message, session.clone(), sequence);
        request.correlation_id = WireId::try_from(format!("c-{sequence}")).unwrap();
        request.run_generation = U64Text(state.run_generation);
        sequence += 1;
        match authority.authorize(&mut control, &request, CoreTick(0)) {
            Ok(Authorized::Command(command)) => transition(state, &command, CoreTick(0)),
            other => panic!("not a command: {other:?}"),
        }
    };
    let rearm = |state: &State| {
        Message::RequestRearm(RequestRearm {
            ticket_id: state.tickets[0].id.clone(),
            expected_stop_sequence: U64Text(state.stop_sequence),
        })
    };
    let issued = apply(&mut authority, &state, requests()[2].clone()).state;
    let armed = apply(&mut authority, &issued, rearm(&issued)).state;
    assert!(armed.armed);
    let ticketed = apply(&mut authority, &armed, requests()[2].clone()).state;

    let gone = authority.disconnect(stop);
    assert!(!gone.session_revoked);
    let stopped = set_channel(&ticketed, gone.channel, false).state;
    assert!(stopped.stop_latched && !stopped.armed && stopped.tickets.is_empty());
    let issued = apply(&mut authority, &stopped, requests()[2].clone()).state;
    let refused = apply(&mut authority, &issued, rearm(&issued));
    assert!(refused.events.contains(&Event::Rejected {
        reason: Reason::NotConnected
    }));
}

#[test]
// {
//   "責務": "stop未接続のRearm拒否、片側切断の停止と失効を状態機械とつないで確認する",
//   "処理": [
//     "controlだけではRearmがNotConnected、両方でRearmできる",
//     "control切断でsessionと停止系が失効する",
//     "新しいcontrolは新しいsessionと初期状態になる"
//   ],
//   "引数": {},
//   "戻り値": []
// }
fn rearm_needs_both_channels_and_disconnect_revokes() {
    let mut authority = authority(FakeEntropy::default());
    let mut control = connect(&mut authority, Role::Control, Channel::Control, None, 1).unwrap();
    let session = control.session_id().clone();
    let mut state = State::new(control.boot_id().clone(), session.clone());
    state = set_channel(&state, Channel::Control, true).state;

    let mut sequence = 3;
    let mut rearm =
        |authority: &mut IpcAuthority<FakeEntropy>, peer: &mut AuthenticatedPeer, state: &State| {
            let mut send = |message| {
                let mut request = envelope(message, Some(peer.session_id().clone()), sequence);
                request.correlation_id = WireId::try_from(format!("c-{sequence}")).unwrap();
                sequence += 1;
                match authority.authorize(peer, &request, CoreTick(0)).unwrap() {
                    Authorized::Command(command) => command,
                    _ => panic!("not a command"),
                }
            };
            let issued = transition(state, &send(requests()[2].clone()), CoreTick(0));
            let Some(Event::TicketIssued(ticket)) = issued.events.first() else {
                panic!("no ticket");
            };
            let command = send(Message::RequestRearm(RequestRearm {
                ticket_id: ticket.id.clone(),
                expected_stop_sequence: U64Text(issued.state.stop_sequence),
            }));
            transition(&issued.state, &command, CoreTick(0))
        };

    let refused = rearm(&mut authority, &mut control, &state);
    assert!(refused.events.contains(&Event::Rejected {
        reason: Reason::NotConnected
    }));

    let stop = connect(
        &mut authority,
        Role::Control,
        Channel::Stop,
        Some(session.clone()),
        2,
    )
    .unwrap();
    state = set_channel(&refused.state, Channel::Stop, true).state;
    let armed = rearm(&mut authority, &mut control, &state);
    assert!(armed.state.armed);

    let gone = authority.disconnect(control);
    assert!(gone.session_revoked);
    assert_eq!(gone.role, Role::Control);
    assert_eq!(gone.session_id, session);
    let stopped = set_channel(&armed.state, gone.channel, false).state;
    assert!(stopped.stop_latched && !stopped.armed && stopped.tickets.is_empty());

    let mut stale = stop;
    let request = envelope(requests()[5].clone(), Some(session.clone()), 3);
    assert_eq!(
        authority.authorize(&mut stale, &request, CoreTick(0)),
        Err(AuthError::Revoked)
    );
    let next = connect(&mut authority, Role::Control, Channel::Control, None, 3).unwrap();
    assert_ne!(next.session_id(), &session);
    assert_eq!(
        connect(
            &mut authority,
            Role::Control,
            Channel::Stop,
            Some(session),
            4
        )
        .unwrap_err(),
        AuthError::UnknownSession
    );
    // 古いstopの後始末は新しいsessionへ影響しない。
    assert!(!authority.disconnect(stale).session_revoked);
    let fresh = State::new(next.boot_id().clone(), next.session_id().clone());
    assert!(!fresh.armed && fresh.stop_latched);
}

// {
//   "責務": "試験が進める時計",
//   "フィールド": {"start": "原点", "elapsed": "経過ms"}
// }
struct FakeClock {
    start: Instant,
    elapsed: Cell<u64>,
}

impl Clock for FakeClock {
    // {
    //   "責務": "原点から経過分を足した時刻を返す",
    //   "処理": ["加算する"],
    //   "引数": {},
    //   "戻り値": {"now": "時刻"}
    // }
    fn now(&self) -> Instant {
        self.start + Duration::from_millis(self.elapsed.get())
    }
}

// {
//   "責務": "失敗させる段を表す",
//   "フィールド": {"variant": "失敗の種類"}
// }
#[derive(Clone, Copy, PartialEq)]
enum Fault {
    None,
    AuthRead,
    BadMac,
    AuthOkWrite,
    Slow,
}

// {
//   "責務": "clientの応答を作る偽の接続",
//   "フィールド": {
//     "authority": "lockが解放されているかの確認先", "clock": "時計", "fault": "失敗の段",
//     "hello": "送るHELLO", "challenge": "受けたCHALLENGE", "closed": "切断された"
//   }
// }
struct FakeConnection<'a> {
    authority: &'a Mutex<IpcAuthority<FakeEntropy>>,
    clock: &'a FakeClock,
    fault: Fault,
    hello: Envelope,
    challenge: Option<Envelope>,
    closed: bool,
}

impl Connection for FakeConnection<'_> {
    // {
    //   "責務": "control系を返す",
    //   "処理": ["固定値を返す"],
    //   "引数": {},
    //   "戻り値": {"channel": "control"}
    // }
    fn channel(&self) -> Channel {
        Channel::Control
    }

    // {
    //   "責務": "正規の相手を返す",
    //   "処理": ["固定値を返す"],
    //   "引数": {},
    //   "戻り値": {"peer": "相手"}
    // }
    fn peer(&mut self) -> Result<PeerProcess, AuthError> {
        Ok(parent())
    }

    // {
    //   "責務": "HELLOかAUTHを返し、I/O中にlockが無いことを確認する",
    //   "処理": ["faultに応じて失敗、改変、時間経過を起こす"],
    //   "引数": {"_deadline": "使わない"},
    //   "戻り値": {"envelope": "message"}
    // }
    fn read_frame(&mut self, _deadline: Instant) -> Result<Envelope, AuthError> {
        assert!(self.authority.try_lock().is_ok());
        let Some(challenge) = &self.challenge else {
            return Ok(self.hello.clone());
        };
        match self.fault {
            Fault::AuthRead => Err(AuthError::Transport),
            Fault::BadMac => Ok(auth_with(challenge, [0; 32])),
            fault => {
                if fault == Fault::Slow {
                    self.clock.elapsed.set(2000);
                }
                Ok(auth(&self.hello, challenge))
            }
        }
    }

    // {
    //   "責務": "CHALLENGEを保持する",
    //   "処理": ["AUTH_OKの失敗を起こせる"],
    //   "引数": {"envelope": "送信message", "_deadline": "使わない"},
    //   "戻り値": {"result": "成否"}
    // }
    fn write_frame(&mut self, envelope: &Envelope, _deadline: Instant) -> Result<(), AuthError> {
        match envelope.message {
            Message::Challenge(_) => self.challenge = Some(envelope.clone()),
            _ if self.fault == Fault::AuthOkWrite => return Err(AuthError::Transport),
            _ => {}
        }
        Ok(())
    }

    // {
    //   "責務": "何もしない",
    //   "処理": ["成功を返す"],
    //   "引数": {},
    //   "戻り値": {"result": "成功"}
    // }
    fn handshake_complete(&mut self) -> Result<(), AuthError> {
        Ok(())
    }

    // {
    //   "責務": "切断を記録する",
    //   "処理": ["flagを立てる"],
    //   "引数": {},
    //   "戻り値": []
    // }
    fn close(&mut self) {
        self.closed = true;
    }
}

#[test]
// {
//   "責務": "authenticateの各段の失敗が切断し、仮sessionを残さないことを確認する",
//   "処理": ["失敗を順に起こし、最後に同じ状態で成功させる"],
//   "引数": {},
//   "戻り値": []
// }
fn authenticate_closes_the_connection_on_failure() {
    let authority = Mutex::new(authority(FakeEntropy::default()));
    let cases = [
        (Fault::AuthRead, Some(AuthError::Transport)),
        (Fault::BadMac, Some(AuthError::BadMac)),
        (Fault::AuthOkWrite, Some(AuthError::Transport)),
        (Fault::Slow, Some(AuthError::Timeout)),
        (Fault::None, None),
    ];
    for (nonce, (fault, expected)) in cases.into_iter().enumerate() {
        let clock = FakeClock {
            start: Instant::now(),
            elapsed: Cell::new(0),
        };
        let mut connection = FakeConnection {
            authority: &authority,
            clock: &clock,
            fault,
            hello: hello(Role::Control, Channel::Control, None, nonce as u8),
            challenge: None,
            closed: false,
        };
        let result = authenticate(&mut connection, &authority, &clock);
        assert_eq!(result.err(), expected);
        assert_eq!(connection.closed, expected.is_some());
    }
}

#[test]
// {
//   "責務": "Debug表示に秘密やnonceが出ないことを確認する",
//   "処理": ["鍵、record、認証状態、相手、errorの表示を調べる"],
//   "引数": {},
//   "戻り値": []
// }
fn debug_output_never_contains_the_secret() {
    let mut authority = authority(FakeEntropy::default());
    let peer = connect(&mut authority, Role::Control, Channel::Control, None, 0x44).unwrap();
    let record = record();
    let shown = format!("{:?} {record:?} {authority:?} {peer:?}", secret());
    for leak in ["000102", "0, 1, 2, 3", "4444", "68, 68", &to_hex(&[7; 32])] {
        assert!(!shown.contains(leak), "{leak}");
    }
    assert!(shown.contains("Secret(..)"));
}

// {
//   "責務": "試験用のrecordを作る",
//   "処理": ["固定値を入れる"],
//   "引数": {},
//   "戻り値": {"record": "control用"}
// }
fn record() -> bootstrap::Record {
    bootstrap::Record {
        boot: BOOT,
        key_id: KEY_ID,
        role: Role::Control,
        channels: Channels {
            control: true,
            stop: true,
        },
        secret: secret(),
        peer_handle: 0x1234,
        peer_create_time: 5,
    }
}

#[test]
// {
//   "責務": "recordの往復と、不足・余り・未知の値・重複の拒否を確認する",
//   "処理": ["全ての途中長と1byteの余りを拒否する", "fieldを1つずつ壊す"],
//   "引数": {},
//   "戻り値": []
// }
fn bootstrap_records_are_strict() {
    let worker = || bootstrap::Record {
        key_id: WORKER_KEY_ID,
        role: Role::WorkerResult,
        channels: Channels {
            control: true,
            stop: false,
        },
        peer_handle: 0x5678,
        ..record()
    };
    let bytes = bootstrap::encode(&[record(), worker()]).unwrap();
    assert_eq!(bytes.len(), bootstrap::MAX_BYTES);
    let parsed = bootstrap::parse(&bytes).unwrap();
    assert_eq!(bootstrap::encode(&parsed).unwrap(), bytes);
    for length in 0..bytes.len() {
        assert!(bootstrap::parse(&bytes[..length]).is_err(), "{length}");
    }
    let mut longer = bytes.clone();
    longer.push(0);
    assert!(bootstrap::parse(&longer).is_err());
    let single = bootstrap::encode(&[record()]).unwrap();
    // magic、版、件数0、件数超過、role、channel 0、channel未知
    for (offset, value) in [(0, 0), (4, 2), (5, 0), (5, 3), (38, 3), (39, 0), (39, 4)] {
        let mut bad = single.clone();
        bad[offset] = value;
        assert!(bootstrap::parse(&bad).is_err(), "{offset}={value}");
    }
    for duplicate in [
        record(),
        bootstrap::Record {
            boot: [0; 16],
            ..worker()
        },
        bootstrap::Record {
            key_id: KEY_ID,
            ..worker()
        },
        bootstrap::Record {
            peer_handle: 0x1234,
            ..worker()
        },
        bootstrap::Record {
            channels: Channels {
                control: true,
                stop: true,
            },
            ..worker()
        },
    ] {
        let bytes = bootstrap::encode(&[record(), duplicate]).unwrap();
        assert!(bootstrap::parse(&bytes).is_err());
    }
    assert!(bootstrap::encode(&[]).is_err());
}
