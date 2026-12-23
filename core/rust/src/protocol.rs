//! core-ipc/v1のcodecです。wireは「u32 little-endianの本文長 + UTF-8のJSON object」です。
//!
//! 復号に成功しても構文と型が正しいだけで、認証済み・入力許可ではありません。
//! 認可、sequenceの単調性、期限、STOPの受理は後続の層（#696/#698）が判定します。

use std::fmt;

use serde::{Deserialize, Serialize};
use serde_json::Value;

mod payload;
mod strict_json;
mod types;

pub use payload::*;
pub use types::*;

pub const VERSION: &str = "core-ipc/v1";
pub const HEADER_BYTES: usize = 4;
pub const MAX_BODY_BYTES: usize = 65_536;
pub const MAX_DEPTH: usize = 16;
pub const MAX_ARRAY: usize = 128;
pub const MAX_STRING_BYTES: usize = 4096;
pub const MAX_BUDGET_MS: u64 = 10_000;
pub const MAX_REMAINING: u64 = 256;
// applicationメッセージのsequenceはhandshakeの1,2の次から始まる。
const FIRST_APPLICATION_SEQUENCE: u64 = 3;

// {
//   "責務": "復号・符号化の拒否理由を表す",
//   "フィールド": {"needed": "NeedMoreで次に必要なframeの合計byte数"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    NeedMore { needed: usize },
    TrailingData,
    EmptyBody,
    TooLarge,
    InvalidUtf8,
    InvalidJson,
    DuplicateKey,
    DepthExceeded,
    ArrayTooLong,
    StringTooLong,
    UnsupportedNumber,
    InvalidEnvelope,
    InvalidVersion,
    UnknownType,
    InvalidPayload,
    InvalidPhase,
}

impl fmt::Display for Error {
    // {
    //   "責務": "入力内容を含まない理由名を表示する",
    //   "処理": ["variant名を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "core-ipc/v1: {self:?}")
    }
}

impl std::error::Error for Error {}

// {
//   "責務": "型と段階規則を通過した（未認可の）1メッセージ",
//   "フィールド": {
//     "message": "typeとpayload",
//     "boot_id": "Core起動のID。HELLOだけNone可",
//     "session_id": "Session ID。HELLOだけNone可",
//     "run_generation": "実行世代",
//     "source_generation": "観測元世代",
//     "action_generation": "Action世代",
//     "sequence": "方向・channel別の連番",
//     "correlation_id": "要求と応答の対応ID",
//     "deadline_budget_ms": "送信側の期限予算"
//   }
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Envelope {
    pub message: Message,
    pub boot_id: Option<Hex32>,
    pub session_id: Option<Hex32>,
    pub run_generation: U64Text,
    pub source_generation: U64Text,
    pub action_generation: U64Text,
    pub sequence: U64Text,
    pub correlation_id: WireId,
    pub deadline_budget_ms: BudgetMs,
}

// {
//   "責務": "JSON上のEnvelope。field順がそのまま出力順になる",
//   "フィールド": "wireのfieldと同じ。Pはpayloadの型"
// }
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct WireEnvelope<S, P> {
    version: S,
    #[serde(rename = "type")]
    kind: S,
    #[serde(deserialize_with = "nullable")]
    boot_id: Option<Hex32>,
    #[serde(deserialize_with = "nullable")]
    session_id: Option<Hex32>,
    run_generation: U64Text,
    source_generation: U64Text,
    action_generation: U64Text,
    sequence: U64Text,
    correlation_id: WireId,
    deadline_budget_ms: BudgetMs,
    payload: P,
}

// {
//   "責務": "ちょうど1frameを復号する",
//   "処理": [
//     "4 byteのheaderから本文長を読み、確保や解析の前に1..65536を確認する",
//     "不足はNeedMore、余りはTrailingDataにする",
//     "本文を厳密に解析して型と段階規則を検査する"
//   ],
//   "引数": {"frame": "headerと本文。streamからの切り出しはtransportが行う"},
//   "戻り値": {"envelope": "未認可のEnvelope。違反は理由を表すError"}
// }
pub fn decode_frame(frame: &[u8]) -> Result<Envelope, Error> {
    let Some((header, body)) = frame.split_first_chunk::<HEADER_BYTES>() else {
        return Err(Error::NeedMore {
            needed: HEADER_BYTES,
        });
    };
    let length = check_length(u32::from_le_bytes(*header) as usize)?;
    if body.len() < length {
        return Err(Error::NeedMore {
            needed: HEADER_BYTES + length,
        });
    }
    if body.len() > length {
        return Err(Error::TrailingData);
    }
    decode_body(body)
}

// {
//   "責務": "Envelopeを決定的な1frameへ符号化する",
//   "処理": [
//     "固定のfield順で本文を作る",
//     "復号と同じ検査を通して受信側が拒否するframeを作らない",
//     "本文長を付ける"
//   ],
//   "引数": {"envelope": "送るメッセージ"},
//   "戻り値": {"frame": "headerと本文。上限や段階規則の違反はError"}
// }
pub fn encode_frame(envelope: &Envelope) -> Result<Vec<u8>, Error> {
    let wire = WireEnvelope {
        version: VERSION,
        kind: envelope.message.type_name(),
        boot_id: envelope.boot_id.clone(),
        session_id: envelope.session_id.clone(),
        run_generation: envelope.run_generation,
        source_generation: envelope.source_generation,
        action_generation: envelope.action_generation,
        sequence: envelope.sequence,
        correlation_id: envelope.correlation_id.clone(),
        deadline_budget_ms: envelope.deadline_budget_ms,
        payload: &envelope.message,
    };
    let body = serde_json::to_vec(&wire).map_err(|_| Error::InvalidPayload)?;
    let length = check_length(body.len())?;
    decode_body(&body)?;
    let mut frame = Vec::with_capacity(HEADER_BYTES + length);
    frame.extend_from_slice(&(length as u32).to_le_bytes());
    frame.extend_from_slice(&body);
    Ok(frame)
}

// {
//   "責務": "本文長の上下限を確認する",
//   "処理": ["0と65537以上を拒否する"],
//   "引数": {"length": "本文byte数"},
//   "戻り値": {"length": "範囲内の本文byte数"}
// }
fn check_length(length: usize) -> Result<usize, Error> {
    match length {
        0 => Err(Error::EmptyBody),
        1..=MAX_BODY_BYTES => Ok(length),
        _ => Err(Error::TooLarge),
    }
}

// {
//   "責務": "長さ確認済みの本文をEnvelopeにする",
//   "処理": ["厳密JSON解析", "Envelopeの全fieldを検査", "version・type・payload・段階を検査"],
//   "引数": {"body": "本文"},
//   "戻り値": {"envelope": "Envelope。違反はError"}
// }
fn decode_body(body: &[u8]) -> Result<Envelope, Error> {
    let value = strict_json::parse(body)?;
    // structは配列からも読めるため、objectであることを先に確認する。
    if !value.is_object() {
        return Err(Error::InvalidEnvelope);
    }
    let wire: WireEnvelope<String, Value> =
        serde_json::from_value(value).map_err(|_| Error::InvalidEnvelope)?;
    if wire.version != VERSION {
        return Err(Error::InvalidVersion);
    }
    let envelope = Envelope {
        message: Message::from_wire(&wire.kind, wire.payload)?,
        boot_id: wire.boot_id,
        session_id: wire.session_id,
        run_generation: wire.run_generation,
        source_generation: wire.source_generation,
        action_generation: wire.action_generation,
        sequence: wire.sequence,
        correlation_id: wire.correlation_id,
        deadline_budget_ms: wire.deadline_budget_ms,
    };
    check_phase(&envelope)?;
    Ok(envelope)
}

// {
//   "責務": "認証前後の段階ごとのEnvelope規則を検査する",
//   "処理": [
//     "handshakeは固定sequenceと全世代0を要求する",
//     "HELLO以外はboot_idとsession_idを要求する",
//     "applicationはsequence 3以上を要求する（単調性は状態を持つ層が検査する）"
//   ],
//   "引数": {"envelope": "型検査済みのEnvelope"},
//   "戻り値": {"result": "違反はInvalidPhase"}
// }
fn check_phase(envelope: &Envelope) -> Result<(), Error> {
    let handshake_sequence = match envelope.message {
        Message::Hello(_) | Message::Challenge(_) => Some(1),
        Message::Auth(_) | Message::AuthOk(_) => Some(2),
        _ => None,
    };
    let session_present = envelope.boot_id.is_some() && envelope.session_id.is_some();
    let session_ok = session_present || matches!(envelope.message, Message::Hello(_));
    let sequence_ok = match handshake_sequence {
        Some(expected) => {
            envelope.sequence.0 == expected
                && [
                    envelope.run_generation,
                    envelope.source_generation,
                    envelope.action_generation,
                ] == [U64Text(0); 3]
        }
        None => envelope.sequence.0 >= FIRST_APPLICATION_SEQUENCE,
    };
    if session_ok && sequence_ok {
        Ok(())
    } else {
        Err(Error::InvalidPhase)
    }
}
