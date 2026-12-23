//! DTOへ変換する前に、重複キー・深さ・配列長・文字列長・数値の形を拒否するJSON読み取りです。

use std::fmt;

use serde::de::{DeserializeSeed, MapAccess, SeqAccess, Visitor};
use serde::Deserializer;
use serde_json::{Map, Value};

use super::{Error, MAX_ARRAY, MAX_DEPTH, MAX_STRING_BYTES};

// {
//   "責務": "UTF-8本文を上限と重複キーを検査しながらJSON値へ変換する",
//   "処理": ["UTF-8を厳密に検査する", "自前のvisitorで読み取る", "末尾の余分な文字を拒否する"],
//   "引数": {"body": "長さ上限を確認済みの本文"},
//   "戻り値": {"value": "検査済みのJSON値。違反時は理由を表すError"}
// }
pub(super) fn parse(body: &[u8]) -> Result<Value, Error> {
    let text = std::str::from_utf8(body).map_err(|_| Error::InvalidUtf8)?;
    let mut reason = None;
    let mut deserializer = serde_json::Deserializer::from_str(text);
    let parsed = Strict {
        depth: 1,
        reason: &mut reason,
    }
    .deserialize(&mut deserializer)
    .and_then(|value| deserializer.end().map(|()| value));
    parsed.map_err(|_| reason.unwrap_or(Error::InvalidJson))
}

// {
//   "責務": "JSONの1値を深さ付きで厳密に読み取る",
//   "フィールド": {
//     "depth": "この値が配列かobjectの場合の深さ（rootは1）",
//     "reason": "最初に見つけた拒否理由の格納先"
//   }
// }
struct Strict<'a> {
    depth: usize,
    reason: &'a mut Option<Error>,
}

impl Strict<'_> {
    // {
    //   "責務": "拒否理由を記録してserdeのエラーを作る",
    //   "処理": ["理由を保存する", "読み取りを中断するエラーを返す"],
    //   "引数": {"reason": "拒否理由"},
    //   "戻り値": {"error": "読み取りを止めるエラー"}
    // }
    fn reject<E: serde::de::Error>(&mut self, reason: Error) -> E {
        *self.reason = Some(reason);
        E::custom("rejected")
    }

    // {
    //   "責務": "復号後の文字列長を確認する",
    //   "処理": ["UTF-8 byte数が上限以内か調べる"],
    //   "引数": {"text": "復号後のキーまたは値"},
    //   "戻り値": {"result": "上限超過はStringTooLongの理由付きエラー"}
    // }
    fn check_string<E: serde::de::Error>(&mut self, text: &str) -> Result<(), E> {
        if text.len() > MAX_STRING_BYTES {
            return Err(self.reject(Error::StringTooLong));
        }
        Ok(())
    }
}

impl<'de> DeserializeSeed<'de> for Strict<'_> {
    type Value = Value;

    // {
    //   "責務": "次のJSON値をこのvisitorで読み取る",
    //   "処理": ["値の型に応じたvisit関数へ委ねる"],
    //   "引数": {"deserializer": "serde_jsonの読み取り器"},
    //   "戻り値": {"value": "検査済みのJSON値"}
    // }
    fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Value, D::Error> {
        deserializer.deserialize_any(self)
    }
}

impl<'de> Visitor<'de> for Strict<'_> {
    type Value = Value;

    // {
    //   "責務": "期待する入力の説明を返す",
    //   "処理": ["固定文を書く"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("core-ipc/v1 JSON")
    }

    // {
    //   "責務": "真偽値を受け取る",
    //   "処理": ["JSON値へ包む"],
    //   "引数": {"value": "真偽値"},
    //   "戻り値": {"value": "JSON値"}
    // }
    fn visit_bool<E: serde::de::Error>(self, value: bool) -> Result<Value, E> {
        Ok(Value::Bool(value))
    }

    // {
    //   "責務": "nullを受け取る",
    //   "処理": ["JSON値へ包む"],
    //   "引数": {},
    //   "戻り値": {"value": "null"}
    // }
    fn visit_unit<E: serde::de::Error>(self) -> Result<Value, E> {
        Ok(Value::Null)
    }

    // {
    //   "責務": "非負整数を受け取る",
    //   "処理": ["JSON値へ包む（範囲は各型が検査する）"],
    //   "引数": {"value": "u64に収まる非負整数"},
    //   "戻り値": {"value": "JSON値"}
    // }
    fn visit_u64<E: serde::de::Error>(self, value: u64) -> Result<Value, E> {
        Ok(Value::from(value))
    }

    // {
    //   "責務": "負の整数を拒否する",
    //   "処理": ["protocolに負数は無いため理由を記録する"],
    //   "引数": {"_value": "負の整数"},
    //   "戻り値": {"error": "UnsupportedNumber"}
    // }
    fn visit_i64<E: serde::de::Error>(mut self, _value: i64) -> Result<Value, E> {
        Err(self.reject(Error::UnsupportedNumber))
    }

    // {
    //   "責務": "小数・指数・-0・u64を超える整数を拒否する",
    //   "処理": ["serde_jsonが浮動小数点にした数を全て拒否する"],
    //   "引数": {"_value": "浮動小数点になった数"},
    //   "戻り値": {"error": "UnsupportedNumber"}
    // }
    fn visit_f64<E: serde::de::Error>(mut self, _value: f64) -> Result<Value, E> {
        Err(self.reject(Error::UnsupportedNumber))
    }

    // {
    //   "責務": "文字列値を受け取る",
    //   "処理": ["長さを検査する", "所有する文字列へ複製する"],
    //   "引数": {"value": "復号後の文字列"},
    //   "戻り値": {"value": "JSON値"}
    // }
    fn visit_str<E: serde::de::Error>(mut self, value: &str) -> Result<Value, E> {
        self.check_string::<E>(value)?;
        Ok(Value::String(value.to_owned()))
    }

    // {
    //   "責務": "配列を深さと要素数の上限内で読み取る",
    //   "処理": ["深さを検査する", "要素を順に読み、129件目で拒否する"],
    //   "引数": {"access": "配列の読み取り器"},
    //   "戻り値": {"value": "JSON配列"}
    // }
    fn visit_seq<A: SeqAccess<'de>>(mut self, mut access: A) -> Result<Value, A::Error> {
        if self.depth > MAX_DEPTH {
            return Err(self.reject(Error::DepthExceeded));
        }
        let mut items = Vec::new();
        while let Some(item) = access.next_element_seed(Strict {
            depth: self.depth + 1,
            reason: &mut *self.reason,
        })? {
            if items.len() == MAX_ARRAY {
                return Err(self.reject(Error::ArrayTooLong));
            }
            items.push(item);
        }
        Ok(Value::Array(items))
    }

    // {
    //   "責務": "objectを深さと重複キーの検査付きで読み取る",
    //   "処理": ["深さを検査する", "復号後のキーで重複を拒否する", "値を再帰的に読む"],
    //   "引数": {"access": "objectの読み取り器"},
    //   "戻り値": {"value": "JSON object"}
    // }
    fn visit_map<A: MapAccess<'de>>(mut self, mut access: A) -> Result<Value, A::Error> {
        if self.depth > MAX_DEPTH {
            return Err(self.reject(Error::DepthExceeded));
        }
        let mut object = Map::new();
        while let Some(key) = access.next_key::<String>()? {
            self.check_string::<A::Error>(&key)?;
            if object.contains_key(&key) {
                return Err(self.reject(Error::DuplicateKey));
            }
            let value = access.next_value_seed(Strict {
                depth: self.depth + 1,
                reason: &mut *self.reason,
            })?;
            object.insert(key, value);
        }
        Ok(Value::Object(object))
    }
}
