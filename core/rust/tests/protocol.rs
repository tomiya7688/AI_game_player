//! core-ipc/v1 codecの受入試験です。goldenはIssue #695の表から作り、製品出力は使いません。

use std::collections::BTreeSet;

use ai_game_player_core::protocol::*;

const GOLDEN: &str = include_str!("fixtures/core_ipc_v1_golden.jsonl");
const INVALID: &str = include_str!("fixtures/core_ipc_v1_invalid.jsonl");

// {
//   "責務": "本文に長さheaderを付ける",
//   "処理": ["u32 little-endianの長さと本文を連結する"],
//   "引数": {"body": "本文"},
//   "戻り値": {"frame": "1frame"}
// }
fn frame(body: &[u8]) -> Vec<u8> {
    let mut out = (body.len() as u32).to_le_bytes().to_vec();
    out.extend_from_slice(body);
    out
}

// {
//   "責務": "指定typeのgolden本文を返す",
//   "処理": ["typeの一致する行を探す"],
//   "引数": {"name": "type名"},
//   "戻り値": {"body": "本文"}
// }
fn golden(name: &str) -> &'static str {
    let needle = format!("\"type\":\"{name}\"");
    GOLDEN.lines().find(|line| line.contains(&needle)).unwrap()
}

// {
//   "責務": "goldenの一部を置換して復号する",
//   "処理": ["置換対象の存在を確認する", "1か所置換して復号する"],
//   "引数": {"name": "type名", "from": "置換前", "to": "置換後"},
//   "戻り値": {"result": "復号結果"}
// }
fn mutated(name: &str, from: &str, to: &str) -> Result<Envelope, Error> {
    let base = golden(name);
    assert!(base.contains(from), "{name}: {from}");
    decode_frame(&frame(base.replacen(from, to, 1).as_bytes()))
}

#[test]
fn every_type_round_trips_byte_exactly() {
    let mut seen = BTreeSet::new();
    for line in GOLDEN.lines() {
        let wire = frame(line.as_bytes());
        let envelope = decode_frame(&wire).unwrap_or_else(|e| panic!("{e}: {line}"));
        assert_eq!(encode_frame(&envelope).unwrap(), wire);
        seen.insert(envelope.message.type_name());
    }
    assert_eq!(seen, Message::TYPE_NAMES.iter().copied().collect());
    assert_eq!(seen.len(), 22);
}

#[test]
fn handshake_echoes_server_session_without_cycle() {
    let decode = |name| decode_frame(&frame(golden(name).as_bytes())).unwrap();
    let hello = decode("HELLO");
    assert_eq!((&hello.boot_id, &hello.session_id), (&None, &None));
    let challenge = decode("CHALLENGE");
    assert!(challenge.session_id.is_some());
    for name in ["AUTH", "AUTH_OK"] {
        let next = decode(name);
        assert_eq!(next.boot_id, challenge.boot_id);
        assert_eq!(next.session_id, challenge.session_id);
    }
    let id = "\"22222222222222222222222222222222\"";
    for name in ["AUTH", "CHALLENGE"] {
        let key = format!("\"session_id\":{id}");
        assert_eq!(
            mutated(name, &key, "\"session_id\":null"),
            Err(Error::InvalidPhase)
        );
    }
}

#[test]
fn u64_text_is_exact_and_canonical() {
    let stop = decode_frame(&frame(golden("REQUEST_STOP").as_bytes())).unwrap();
    assert_eq!(stop.sequence, U64Text(9_007_199_254_740_993));
    let max = mutated(
        "GET_STATUS",
        "\"sequence\":\"3\"",
        "\"sequence\":\"18446744073709551615\"",
    );
    assert_eq!(max.unwrap().sequence, U64Text(u64::MAX));
    for bad in ["+1", "01", "", " 3", "3.0", "18446744073709551616"] {
        let to = format!("\"sequence\":\"{bad}\"");
        assert_eq!(
            mutated("GET_STATUS", "\"sequence\":\"3\"", &to),
            Err(Error::InvalidEnvelope),
            "{bad}"
        );
    }
}

#[test]
fn length_boundaries_and_framing() {
    let body = golden("GET_STATUS");
    let padded = |size: usize| format!("{}{body}", " ".repeat(size - body.len()));
    assert!(decode_frame(&frame(padded(MAX_BODY_BYTES).as_bytes())).is_ok());
    assert_eq!(
        decode_frame(&frame(padded(MAX_BODY_BYTES + 1).as_bytes())),
        Err(Error::TooLarge)
    );
    // 本文が届く前にheaderだけで拒否する。
    assert_eq!(decode_frame(&u32::MAX.to_le_bytes()), Err(Error::TooLarge));
    assert_eq!(decode_frame(&0u32.to_le_bytes()), Err(Error::EmptyBody));
    let whole = frame(body.as_bytes());
    for cut in 0..HEADER_BYTES {
        assert_eq!(
            decode_frame(&whole[..cut]),
            Err(Error::NeedMore { needed: 4 })
        );
    }
    let need = Err(Error::NeedMore {
        needed: whole.len(),
    });
    assert_eq!(decode_frame(&whole[..4]), need);
    assert_eq!(decode_frame(&whole[..whole.len() - 1]), need);
    let mut extra = whole.clone();
    extra.push(0);
    assert_eq!(decode_frame(&extra), Err(Error::TrailingData));
}

#[test]
fn strict_json_rejects_ambiguous_input() {
    let status = |from: &str, to: &str| mutated("GET_STATUS", from, to).unwrap_err();
    let budget = |to: &str| {
        status(
            "\"deadline_budget_ms\":1000",
            &format!("\"deadline_budget_ms\":{to}"),
        )
    };
    for number in ["1.0", "1e3", "-1", "-0", "18446744073709551616"] {
        assert_eq!(budget(number), Error::UnsupportedNumber, "{number}");
    }
    for text in ["NaN", "Infinity", "1e400", "01"] {
        assert_eq!(budget(text), Error::InvalidJson, "{text}");
    }
    for text in ["true", "10001", "99999999999", "\"1\""] {
        assert_eq!(budget(text), Error::InvalidEnvelope, "{text}");
    }
    assert_eq!(
        status("\"payload\":{}", "\"payload\":{},\"payload\":{}"),
        Error::DuplicateKey
    );
    // 復号後に同じになるキーも重複扱いにする。
    assert_eq!(
        status("\"payload\":{}", "\"payload\":{\"a\":1,\"\\u0061\":2}"),
        Error::DuplicateKey
    );
    assert_eq!(
        status("\"payload\":{}", "\"payload\":{}}x"),
        Error::InvalidJson
    );
    assert_eq!(status("c-1", "\\ud800"), Error::InvalidJson);
    let mut invalid_utf8 = golden("GET_STATUS").as_bytes().to_vec();
    let at = invalid_utf8.len() - 5;
    invalid_utf8[at] = 0xff;
    assert_eq!(decode_frame(&frame(&invalid_utf8)), Err(Error::InvalidUtf8));
    let bom = format!("\u{feff}{}", golden("GET_STATUS"));
    assert_eq!(
        decode_frame(&frame(bom.as_bytes())),
        Err(Error::InvalidJson)
    );
    assert_eq!(decode_frame(&frame(b"[]")), Err(Error::InvalidEnvelope));
}

#[test]
fn depth_array_and_string_limits() {
    // rootのobjectがdepth 1、payloadが2。
    let nested = |depth: usize| {
        let inner = depth - 2;
        let value = format!("{}{}", "[".repeat(inner), "]".repeat(inner));
        mutated(
            "GET_STATUS",
            "\"payload\":{}",
            &format!("\"payload\":{{\"x\":{value}}}"),
        )
    };
    assert_eq!(nested(16), Err(Error::InvalidPayload));
    assert_eq!(nested(17), Err(Error::DepthExceeded));
    let deep = "[".repeat(MAX_BODY_BYTES);
    assert_eq!(
        decode_frame(&frame(deep.as_bytes())),
        Err(Error::DepthExceeded)
    );

    let refs = |count: usize| {
        let list = vec!["\"a\""; count].join(",");
        mutated("AUDIT", "[\"c-1\",\"j-1\"]", &format!("[{list}]"))
    };
    assert!(refs(128).is_ok());
    assert_eq!(refs(129), Err(Error::ArrayTooLong));

    let long = |bytes: usize| mutated("GET_STATUS", "c-1", &"a".repeat(bytes));
    assert_eq!(long(4096), Err(Error::InvalidEnvelope));
    assert_eq!(long(4097), Err(Error::StringTooLong));
    // escapeは復号後のbyte数で数える。
    assert_eq!(
        mutated("GET_STATUS", "c-1", &"\\u0061".repeat(128)).map(|_| ()),
        Ok(())
    );
    assert_eq!(long(129), Err(Error::InvalidEnvelope));
}

#[test]
fn shared_invalid_fixtures_are_rejected() {
    for line in INVALID.lines() {
        assert!(decode_frame(&frame(line.as_bytes())).is_err(), "{line}");
    }
}

#[test]
fn rejection_reasons_are_specific() {
    let status = |from, to| mutated("GET_STATUS", from, to);
    assert_eq!(
        status("core-ipc/v1", "core-ipc/v2"),
        Err(Error::InvalidVersion)
    );
    assert_eq!(status("GET_STATUS", "PONG"), Err(Error::UnknownType));
    assert_eq!(
        status("\"payload\":{}", "\"payload\":[]"),
        Err(Error::InvalidPayload)
    );
    assert_eq!(
        status("\"sequence\":\"3\"", "\"sequence\":\"2\""),
        Err(Error::InvalidPhase)
    );
}

#[test]
fn encoder_refuses_frames_the_decoder_would_refuse() {
    let mut envelope = decode_frame(&frame(golden("AUDIT").as_bytes())).unwrap();
    envelope.sequence = U64Text(1);
    assert_eq!(encode_frame(&envelope), Err(Error::InvalidPhase));
    envelope.sequence = U64Text(3);
    let Message::Audit(audit) = &mut envelope.message else {
        panic!("AUDIT expected");
    };
    audit.refs = vec![audit.refs[0].clone(); 129];
    assert_eq!(encode_frame(&envelope), Err(Error::ArrayTooLong));
}

#[test]
fn debug_output_hides_nonce_and_mac() {
    let auth = decode_frame(&frame(golden("AUTH").as_bytes())).unwrap();
    assert!(!format!("{auth:?}").contains("7777"));
}
