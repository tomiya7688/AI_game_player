//! wire上の値の型です。生成時に形式を検査し、不正な値を作れないようにします。

use std::fmt;

use serde::{Deserialize, Serialize};

use super::{MAX_BUDGET_MS, MAX_REMAINING};

// 文字列newtypeを作る。$validは文字列全体の形式検査。
macro_rules! wire_text {
    ($(#[$meta:meta])* $name:ident, $valid:expr) => {
        $(#[$meta])*
        #[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
        #[serde(try_from = "String", into = "String")]
        pub struct $name(String);

        impl $name {
            // {
            //   "責務": "検査済みの文字列を参照する",
            //   "処理": ["内部文字列を返す"],
            //   "引数": {},
            //   "戻り値": {"text": "wire上の文字列"}
            // }
            pub fn as_str(&self) -> &str {
                &self.0
            }
        }

        impl TryFrom<String> for $name {
            type Error = &'static str;

            // {
            //   "責務": "形式に合う文字列だけを型にする",
            //   "処理": ["形式検査を行う", "合格時だけ包む"],
            //   "引数": {"text": "候補の文字列"},
            //   "戻り値": {"value": "型付き値。不一致はエラー文"}
            // }
            fn try_from(text: String) -> Result<Self, Self::Error> {
                let valid: fn(&str) -> bool = $valid;
                if valid(&text) {
                    Ok(Self(text))
                } else {
                    Err(concat!("invalid ", stringify!($name)))
                }
            }
        }

        impl From<$name> for String {
            // {
            //   "責務": "直列化用に文字列へ戻す",
            //   "処理": ["内部文字列を取り出す"],
            //   "引数": {"value": "型付き値"},
            //   "戻り値": {"text": "wire上の文字列"}
            // }
            fn from(value: $name) -> Self {
                value.0
            }
        }

        impl fmt::Debug for $name {
            // {
            //   "責務": "nonceやMACをログへ出さない表示にする",
            //   "処理": ["型名だけを書く"],
            //   "引数": {"formatter": "出力先"},
            //   "戻り値": {"result": "書込み結果"}
            // }
            fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                formatter.write_str(concat!(stringify!($name), "(..)"))
            }
        }
    };
}

// {
//   "責務": "文字列が指定長のlowercase hexかを調べる",
//   "処理": ["長さと全byteを確認する"],
//   "引数": {"text": "対象", "length": "必要な文字数"},
//   "戻り値": {"result": "一致すればtrue"}
// }
fn is_lower_hex(text: &str, length: usize) -> bool {
    text.len() == length && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

// {
//   "責務": "文字列がASCII英数と._-で長さ1以上max以下かを調べる",
//   "処理": ["長さと全byteを確認する"],
//   "引数": {"text": "対象", "max": "最大byte数"},
//   "戻り値": {"result": "一致すればtrue"}
// }
fn is_token(text: &str, max: usize) -> bool {
    (1..=max).contains(&text.len())
        && text
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

wire_text!(
    /// boot_id・session_id・key_id・PING nonceに使う32文字のlowercase hexです。
    Hex32,
    |t| is_lower_hex(t, 32)
);
wire_text!(
    /// handshakeのnonceとMACに使う64文字のlowercase hexです。
    Hex64,
    |t| is_lower_hex(t, 64)
);
wire_text!(
    /// その他のID（1..128 byte）です。
    WireId,
    |t| is_token(t, 128)
);
wire_text!(
    /// reason_codeとAUDITのcode（1..64 byte）です。
    Code,
    |t| is_token(t, 64)
);

// {
//   "責務": "u64の世代・sequence・時刻を10進文字列で運ぶ",
//   "フィールド": {"0": "値"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub struct U64Text(pub u64);

impl TryFrom<String> for U64Text {
    type Error = &'static str;

    // {
    //   "責務": "正規の10進表記だけをu64にする",
    //   "処理": ["数字だけであることを確認する", "先頭0と範囲超過を拒否する"],
    //   "引数": {"text": "候補の文字列"},
    //   "戻り値": {"value": "u64値。非正規表記はエラー文"}
    // }
    fn try_from(text: String) -> Result<Self, Self::Error> {
        // str::parseは"+1"や"01"も受け付けるため、先に表記を検査する。
        let canonical = !text.is_empty()
            && text.bytes().all(|b| b.is_ascii_digit())
            && (text.len() == 1 || !text.starts_with('0'));
        if !canonical {
            return Err("invalid u64 text");
        }
        text.parse().map(Self).map_err(|_| "u64 overflow")
    }
}

impl From<U64Text> for String {
    // {
    //   "責務": "直列化用の10進文字列にする",
    //   "処理": ["10進表記へ変換する"],
    //   "引数": {"value": "u64値"},
    //   "戻り値": {"text": "10進文字列"}
    // }
    fn from(value: U64Text) -> Self {
        value.0.to_string()
    }
}

// 上限付き整数newtypeを作る。
macro_rules! bounded_int {
    ($(#[$meta:meta])* $name:ident, $max:expr) => {
        $(#[$meta])*
        #[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
        #[serde(try_from = "u64", into = "u64")]
        pub struct $name(u64);

        impl $name {
            // {
            //   "責務": "検査済みの値を読む",
            //   "処理": ["内部値を返す"],
            //   "引数": {},
            //   "戻り値": {"value": "上限以内の整数"}
            // }
            pub fn get(self) -> u64 {
                self.0
            }
        }

        impl TryFrom<u64> for $name {
            type Error = &'static str;

            // {
            //   "責務": "上限以内の整数だけを型にする",
            //   "処理": ["上限と比較する"],
            //   "引数": {"value": "候補の整数"},
            //   "戻り値": {"value": "型付き値。超過はエラー文"}
            // }
            fn try_from(value: u64) -> Result<Self, Self::Error> {
                if value <= $max {
                    Ok(Self(value))
                } else {
                    Err(concat!(stringify!($name), " out of range"))
                }
            }
        }

        impl From<$name> for u64 {
            // {
            //   "責務": "直列化用の整数へ戻す",
            //   "処理": ["内部値を取り出す"],
            //   "引数": {"value": "型付き値"},
            //   "戻り値": {"value": "整数"}
            // }
            fn from(value: $name) -> Self {
                value.0
            }
        }
    };
}

bounded_int!(
    /// 0..10000 msの期限予算です。
    BudgetMs,
    MAX_BUDGET_MS
);
bounded_int!(
    /// 0..256の残り件数です。
    RemainingCount,
    MAX_REMAINING
);

// 固定の文字列集合を持つenumを作る。serde標準のenum読み取りは{"name":null}形も
// 受け付けるため、文字列からだけ変換する。
macro_rules! wire_enum {
    ($name:ident { $($variant:ident = $text:literal),+ }) => {
        #[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
        #[serde(try_from = "String", into = "&'static str")]
        pub enum $name {
            $($variant),+
        }

        impl TryFrom<String> for $name {
            type Error = &'static str;

            // {
            //   "責務": "wire文字列を列挙値にする",
            //   "処理": ["完全一致する値を選ぶ"],
            //   "引数": {"text": "候補の文字列"},
            //   "戻り値": {"value": "列挙値。未知はエラー文"}
            // }
            fn try_from(text: String) -> Result<Self, &'static str> {
                match text.as_str() {
                    $($text => Ok(Self::$variant),)+
                    _ => Err(concat!("unknown ", stringify!($name))),
                }
            }
        }

        impl From<$name> for &'static str {
            // {
            //   "責務": "列挙値をwire文字列にする",
            //   "処理": ["対応する固定文字列を返す"],
            //   "引数": {"value": "列挙値"},
            //   "戻り値": {"text": "wire文字列"}
            // }
            fn from(value: $name) -> Self {
                match value {
                    $($name::$variant => $text),+
                }
            }
        }
    };
}

wire_enum!(Role { Control = "control", WorkerResult = "worker_result" });
wire_enum!(Channel { Control = "control", Stop = "stop" });
wire_enum!(TicketPurpose { Start = "start", Rearm = "rearm" });
wire_enum!(CoreState { SafeIdle = "safe_idle", Running = "running", Stopped = "stopped", Error = "error" });
wire_enum!(BackendKind { Fake = "fake", Broker = "broker" });
