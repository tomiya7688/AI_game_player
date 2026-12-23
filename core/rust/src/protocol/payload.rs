//! typeごとの厳密なpayload DTOと、type名との対応表です。

use serde::{Deserialize, Deserializer, Serialize};
use serde_json::Value;

use super::types::{
    BackendKind, BudgetMs, Channel, Code, CoreState, Hex32, Hex64, RemainingCount, Role,
    TicketPurpose, U64Text, WireId,
};
use super::Error;

// {
//   "責務": "nullは許すがfield欠落は拒否するOptionの読み取り",
//   "処理": ["deserialize_with指定で欠落時のNone補完を無効にする"],
//   "引数": {"deserializer": "読み取り器"},
//   "戻り値": {"value": "nullならNone、それ以外は型付き値"}
// }
pub(super) fn nullable<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    Option::deserialize(deserializer)
}

// 未知fieldを拒否するpayload structをまとめて宣言する。
macro_rules! dto {
    ($($(#[$meta:meta])* $name:ident { $($(#[$fmeta:meta])* $field:ident: $type:ty),* })+) => {
        $(
            $(#[$meta])*
            #[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
            #[serde(deny_unknown_fields)]
            pub struct $name {
                $($(#[$fmeta])* pub $field: $type),*
            }
        )+
    };
}

// {
//   "責務": "表の各typeのpayload DTO",
//   "フィールド": "各structのfieldはwireのfield名と同じ"
// }
dto! {
    Empty {}
    Hello {
        client_nonce: Hex64,
        role: Role,
        channel: Channel,
        #[serde(deserialize_with = "nullable")]
        join_session_id: Option<Hex32>
    }
    Challenge { server_nonce: Hex64, key_id: Hex32, server_mac: Hex64 }
    Auth { client_mac: Hex64 }
    AuthOk { role: Role, channel: Channel }
    SubscribeStatus { enabled: bool }
    Ping { nonce: Hex32 }
    RequestTicket { purpose: TicketPurpose, budget_ms: BudgetMs }
    Ticket { ticket_id: WireId, purpose: TicketPurpose, expires_core_ms: U64Text }
    RequestStart { ticket_id: WireId }
    RequestRearm { ticket_id: WireId, expected_stop_sequence: U64Text }
    RequestStop { reason_code: Code }
    WorkerResult { job_id: WireId, ticket_id: WireId, result_ref: WireId }
    Status {
        state: CoreState,
        armed: bool,
        stop_sequence: U64Text,
        input_authorized: bool,
        backend_kind: BackendKind
    }
    CommandAccepted { request_id: WireId }
    CommandRejected { request_id: WireId, reason_code: Code }
    StopSequence { stop_sequence: U64Text }
    ReleaseSubmitted { stop_sequence: U64Text, remaining_count: RemainingCount }
    TargetConfirmed { stop_sequence: U64Text, evidence_ref: WireId }
    Audit { code: Code, refs: Vec<WireId> }
}

// type名・variant・DTOの対応を1か所で定義する。
macro_rules! messages {
    ($($text:literal => $variant:ident($dto:ident)),+ $(,)?) => {
        // {
        //   "責務": "typeとpayloadの組を型で表す",
        //   "フィールド": "variantごとに対応するDTOを1つ持つ"
        // }
        #[derive(Clone, Debug, PartialEq, Eq, Serialize)]
        #[serde(untagged)]
        pub enum Message {
            $($variant($dto)),+
        }

        impl Message {
            /// core-ipc/v1の全type名です。
            pub const TYPE_NAMES: &'static [&'static str] = &[$($text),+];

            // {
            //   "責務": "payloadに対応するtype名を返す",
            //   "処理": ["variantを固定文字列へ対応させる"],
            //   "引数": {},
            //   "戻り値": {"name": "wireのtype"}
            // }
            pub fn type_name(&self) -> &'static str {
                match self {
                    $(Self::$variant(_) => $text),+
                }
            }

            // {
            //   "責務": "type名に従ってpayloadを厳密なDTOへ変換する",
            //   "処理": [
            //     "objectでないpayloadを拒否する（structは配列からも読めるため）",
            //     "type名で分岐して変換する"
            //   ],
            //   "引数": {"name": "wireのtype", "payload": "検査済みJSON値"},
            //   "戻り値": {"message": "型付きpayload。未知typeや不一致はError"}
            // }
            pub(super) fn from_wire(name: &str, payload: Value) -> Result<Self, Error> {
                if !payload.is_object() {
                    return Err(Error::InvalidPayload);
                }
                match name {
                    $($text => serde_json::from_value(payload)
                        .map(Self::$variant)
                        .map_err(|_| Error::InvalidPayload),)+
                    _ => Err(Error::UnknownType),
                }
            }
        }
    };
}

messages! {
    "HELLO" => Hello(Hello),
    "CHALLENGE" => Challenge(Challenge),
    "AUTH" => Auth(Auth),
    "AUTH_OK" => AuthOk(AuthOk),
    "GET_STATUS" => GetStatus(Empty),
    "SUBSCRIBE_STATUS" => SubscribeStatus(SubscribeStatus),
    "PING" => Ping(Ping),
    "REQUEST_TICKET" => RequestTicket(RequestTicket),
    "TICKET" => Ticket(Ticket),
    "REQUEST_START" => RequestStart(RequestStart),
    "REQUEST_REARM" => RequestRearm(RequestRearm),
    "REQUEST_STOP" => RequestStop(RequestStop),
    "WORKER_RESULT" => WorkerResult(WorkerResult),
    "STATUS" => Status(Status),
    "COMMAND_ACCEPTED" => CommandAccepted(CommandAccepted),
    "COMMAND_REJECTED" => CommandRejected(CommandRejected),
    "STOP_LATCHED" => StopLatched(StopSequence),
    "DISPATCH_FENCED" => DispatchFenced(StopSequence),
    "RELEASE_SUBMITTED" => ReleaseSubmitted(ReleaseSubmitted),
    "TARGET_CONFIRMED" => TargetConfirmed(TargetConfirmed),
    "BACKEND_RELEASED" => BackendReleased(StopSequence),
    "AUDIT" => Audit(Audit),
}
