//! 既約分数と、bit長・期限を検査する四則・べき・比較。

use std::cmp::Ordering;
use std::time::Instant;

use num_bigint::BigInt;
use num_integer::Integer;
use num_traits::{One, Signed, Zero};

use crate::{ComputeBudget, Cost, MathError, Operation, OverflowStage};

const MAX_EXPONENT: i64 = 64;

// {
//   "責務": "分母が正の既約分数を保持する",
//   "フィールド": {"numerator": "符号つき分子", "denominator": "正の分母"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rational {
    numerator: BigInt,
    denominator: BigInt,
}

impl Rational {
    // {
    //   "責務": "整数を分数にする",
    //   "処理": ["分母を1にする"],
    //   "引数": {"value": "整数"},
    //   "戻り値": {"rational": "分母1の分数"}
    // }
    pub(crate) fn integer(value: BigInt) -> Self {
        Self {
            numerator: value,
            denominator: BigInt::one(),
        }
    }

    // {
    //   "責務": "分子と分母から既約分数を作る",
    //   "処理": ["分母0を拒否する", "最大公約数で割り、分母を正にする"],
    //   "引数": {"numerator": "分子", "denominator": "分母"},
    //   "戻り値": {"rational": "既約分数、または分母0のエラー"}
    // }
    pub(crate) fn reduced(numerator: BigInt, denominator: BigInt) -> Result<Self, MathError> {
        if denominator.is_zero() {
            return Err(MathError::ZeroDenominator);
        }
        let divisor = numerator.gcd(&denominator);
        let mut numerator = numerator / &divisor;
        let mut denominator = denominator / &divisor;
        if denominator.is_negative() {
            numerator = -numerator;
            denominator = -denominator;
        }
        Ok(Self {
            numerator,
            denominator,
        })
    }

    // {
    //   "責務": "分子を参照する",
    //   "処理": ["保持値を返す"],
    //   "引数": {},
    //   "戻り値": {"numerator": "符号つき分子"}
    // }
    pub fn numerator(&self) -> &BigInt {
        &self.numerator
    }

    // {
    //   "責務": "分母を参照する",
    //   "処理": ["保持値を返す"],
    //   "引数": {},
    //   "戻り値": {"denominator": "正の分母"}
    // }
    pub fn denominator(&self) -> &BigInt {
        &self.denominator
    }

    // {
    //   "責務": "整数かを返す",
    //   "処理": ["分母が1かを調べる"],
    //   "引数": {},
    //   "戻り値": {"is_integer": "整数ならtrue"}
    // }
    pub(crate) fn is_integer(&self) -> bool {
        self.denominator.is_one()
    }

    // {
    //   "責務": "整数の分子を取り出す",
    //   "処理": ["分子の所有権を返す"],
    //   "引数": {},
    //   "戻り値": {"numerator": "分子"}
    // }
    pub(crate) fn into_numerator(self) -> BigInt {
        self.numerator
    }

    // {
    //   "責務": "分子と分母の大きい方のbit長を返す",
    //   "処理": ["整数は分子だけを数える"],
    //   "引数": {},
    //   "戻り値": {"bits": "bit長"}
    // }
    pub(crate) fn bits(&self) -> u64 {
        if self.is_integer() {
            self.numerator.bits()
        } else {
            self.numerator.bits().max(self.denominator.bits())
        }
    }
}

// {
//   "責務": "1回の計算の期限と途中bit長を監視して使用量を数える",
//   "フィールド": {"started": "開始時刻", "deadline": "時間上限と呼び出し側期限の早い方",
//     "max_bits": "途中の上限", "output_bits": "出力の上限", "steps": "回数", "peak_bits": "最大bit長"}
// }
pub(crate) struct Meter {
    started: Instant,
    deadline: Instant,
    max_bits: u64,
    pub(crate) output_bits: u64,
    steps: u64,
    peak_bits: u64,
}

impl Meter {
    // {
    //   "責務": "予算から監視を始める",
    //   "処理": ["期限は開始時刻+時間上限と呼び出し側期限の早い方にする"],
    //   "引数": {"budget": "検査済みの予算", "started": "開始時刻"},
    //   "戻り値": {"meter": "監視"}
    // }
    pub(crate) fn new(budget: &ComputeBudget, started: Instant) -> Self {
        let limit = started + budget.time_limit;
        Self {
            started,
            deadline: budget.deadline.map_or(limit, |caller| caller.min(limit)),
            max_bits: budget.max_intermediate_bits,
            output_bits: budget.max_output_bits,
            steps: 0,
            peak_bits: 0,
        }
    }

    // {
    //   "責務": "期限切れなら停止し、回数を数える",
    //   "処理": ["現在時刻が期限以後ならエラーにする"],
    //   "引数": {},
    //   "戻り値": {"result": "期限切れならDeadlineExceeded"}
    // }
    pub(crate) fn check_deadline(&mut self) -> Result<(), MathError> {
        self.steps += 1;
        if Instant::now() >= self.deadline {
            return Err(MathError::DeadlineExceeded);
        }
        Ok(())
    }

    // {
    //   "責務": "最大bit長を記録する",
    //   "処理": ["大きい値を残す"],
    //   "引数": {"bits": "観測したbit長"},
    //   "戻り値": []
    // }
    pub(crate) fn observe(&mut self, bits: u64) {
        self.peak_bits = self.peak_bits.max(bits);
    }

    // {
    //   "責務": "途中の値が上限内かを検査する",
    //   "処理": ["bit長を比較して記録する"],
    //   "引数": {"value": "途中の値"},
    //   "戻り値": {"value": "同じ値、または途中超過のエラー"}
    // }
    pub(crate) fn bounded(&mut self, value: BigInt) -> Result<BigInt, MathError> {
        if value.bits() > self.max_bits {
            return Err(MathError::Overflow(OverflowStage::Intermediate));
        }
        self.observe(value.bits());
        Ok(value)
    }

    // {
    //   "責務": "上限を超える掛け算を実行せずに拒否して掛ける",
    //   "処理": ["積のbit長の下限が上限超なら拒否する", "掛けて実bit長を検査する"],
    //   "引数": {"left": "左辺", "right": "右辺"},
    //   "戻り値": {"product": "積、または途中超過のエラー"}
    // }
    pub(crate) fn multiply(&mut self, left: &BigInt, right: &BigInt) -> Result<BigInt, MathError> {
        self.check_deadline()?;
        // 0でない積のbit長は、少なくとも左右のbit長の和-1になる。
        if !left.is_zero() && !right.is_zero() && left.bits() + right.bits() - 1 > self.max_bits {
            return Err(MathError::Overflow(OverflowStage::Intermediate));
        }
        self.bounded(left * right)
    }

    // {
    //   "責務": "途中のbit長の上限を返す",
    //   "処理": ["保持値を返す"],
    //   "引数": {},
    //   "戻り値": {"bits": "上限bit長"}
    // }
    pub(crate) fn intermediate_bits(&self) -> u64 {
        self.max_bits
    }

    // {
    //   "責務": "使用量をまとめる",
    //   "処理": ["回数・最大bit長・経過時間を返す"],
    //   "引数": {},
    //   "戻り値": {"cost": "使用量"}
    // }
    pub(crate) fn cost(&self) -> Cost {
        Cost {
            steps: self.steps,
            peak_bits: self.peak_bits,
            elapsed: self.started.elapsed(),
        }
    }
}

// {
//   "責務": "2つの分数を足す",
//   "処理": ["最小公倍数で通分し、途中bit長を検査して約分する"],
//   "引数": {"left": "左辺", "right": "右辺", "meter": "監視"},
//   "戻り値": {"sum": "和、またはエラー"}
// }
fn add(left: &Rational, right: &Rational, meter: &mut Meter) -> Result<Rational, MathError> {
    let divisor = left.denominator.gcd(&right.denominator);
    let left_scale = &right.denominator / &divisor;
    let right_scale = &left.denominator / &divisor;
    let first = meter.multiply(&left.numerator, &left_scale)?;
    let second = meter.multiply(&right.numerator, &right_scale)?;
    let numerator = meter.bounded(first + second)?;
    let denominator = meter.multiply(&left.denominator, &left_scale)?;
    Rational::reduced(numerator, denominator)
}

// {
//   "責務": "分数の符号を反転する",
//   "処理": ["分子の符号を変える"],
//   "引数": {"value": "元の値"},
//   "戻り値": {"negated": "反転した値"}
// }
fn negate(value: &Rational) -> Rational {
    Rational {
        numerator: -&value.numerator,
        denominator: value.denominator.clone(),
    }
}

// {
//   "責務": "2つの分数を掛ける",
//   "処理": ["たすき掛けで先に約分し、途中bit長を検査して掛ける"],
//   "引数": {"left": "左辺", "right": "右辺", "meter": "監視"},
//   "戻り値": {"product": "既約の積、またはエラー"}
// }
fn multiply(left: &Rational, right: &Rational, meter: &mut Meter) -> Result<Rational, MathError> {
    let first = left.numerator.gcd(&right.denominator);
    let second = right.numerator.gcd(&left.denominator);
    let numerator = meter.multiply(&(&left.numerator / &first), &(&right.numerator / &second))?;
    let denominator = meter.multiply(
        &(&left.denominator / &second),
        &(&right.denominator / &first),
    )?;
    Ok(Rational {
        numerator,
        denominator,
    })
}

// {
//   "責務": "分数の逆数を作る",
//   "処理": ["0を拒否して分子と分母を入れ替え、分母を正にする"],
//   "引数": {"value": "元の値"},
//   "戻り値": {"reciprocal": "逆数、または0除算エラー"}
// }
fn reciprocal(value: &Rational) -> Result<Rational, MathError> {
    if value.numerator.is_zero() {
        return Err(MathError::DivisionByZero);
    }
    Rational::reduced(value.denominator.clone(), value.numerator.clone())
}

// {
//   "責務": "2つの分数の大小を比べる",
//   "処理": ["正の分母をたすき掛けして分子を比べる"],
//   "引数": {"left": "左辺", "right": "右辺", "meter": "監視"},
//   "戻り値": {"ordering": "大小関係、またはエラー"}
// }
fn compare(left: &Rational, right: &Rational, meter: &mut Meter) -> Result<Ordering, MathError> {
    let first = meter.multiply(&left.numerator, &right.denominator)?;
    let second = meter.multiply(&right.numerator, &left.denominator)?;
    Ok(first.cmp(&second))
}

// {
//   "責務": "整数べきを求める",
//   "処理": ["指数の範囲と0の負べきを検査する", "結果のbit長の下限が出力上限超なら計算しない",
//     "1回ずつ掛ける"],
//   "引数": {"base": "底", "exponent": "指数", "meter": "監視"},
//   "戻り値": {"power": "べき、またはエラー"}
// }
fn power(base: &Rational, exponent: i64, meter: &mut Meter) -> Result<Rational, MathError> {
    if !(-MAX_EXPONENT..=MAX_EXPONENT).contains(&exponent) {
        return Err(MathError::Domain);
    }
    let base = if exponent < 0 {
        reciprocal(base)?
    } else {
        base.clone()
    };
    let times = exponent.unsigned_abs();
    // 既約分数のべきは既約のままなので、下限が超えれば結果は必ず超過する。
    if base.bits().saturating_sub(1) * times + 1 > meter.output_bits {
        return Err(MathError::Overflow(OverflowStage::Output));
    }
    let mut result = Rational::integer(BigInt::one());
    for _ in 0..times {
        result = multiply(&result, &base, meter)?;
    }
    Ok(result)
}

// {
//   "責務": "引数の列から目的の順序の値を選ぶ",
//   "処理": ["左から比べて置き換える"],
//   "引数": {"operands": "1件以上の値", "wanted": "置き換える大小関係", "meter": "監視"},
//   "戻り値": {"selected": "最小または最大の値"}
// }
fn select(
    operands: &[Rational],
    wanted: Ordering,
    meter: &mut Meter,
) -> Result<Rational, MathError> {
    let mut selected = &operands[0];
    for operand in &operands[1..] {
        if compare(operand, selected, meter)? == wanted {
            selected = operand;
        }
    }
    Ok(selected.clone())
}

// {
//   "責務": "組合せ以外の演算を実行する",
//   "処理": ["演算ごとに四則・べき・選択・比較を呼ぶ"],
//   "引数": {"operation": "演算", "operands": "数を検査済みの引数", "meter": "監視"},
//   "戻り値": {"value": "結果、またはエラー"}
// }
pub(crate) fn evaluate(
    operation: Operation,
    operands: &[Rational],
    meter: &mut Meter,
) -> Result<Rational, MathError> {
    let first = &operands[0];
    match operation {
        Operation::Add => add(first, &operands[1], meter),
        Operation::Subtract => add(first, &negate(&operands[1]), meter),
        Operation::Multiply => multiply(first, &operands[1], meter),
        Operation::Divide => multiply(first, &reciprocal(&operands[1])?, meter),
        Operation::Pow { exponent } => power(first, exponent, meter),
        Operation::Abs => Ok(Rational {
            numerator: first.numerator.abs(),
            denominator: first.denominator.clone(),
        }),
        Operation::Min => select(operands, Ordering::Less, meter),
        Operation::Max => select(operands, Ordering::Greater, meter),
        Operation::Sum => operands[1..]
            .iter()
            .try_fold(first.clone(), |total, next| add(&total, next, meter)),
        Operation::Product => operands[1..]
            .iter()
            .try_fold(first.clone(), |total, next| multiply(&total, next, meter)),
        Operation::Clamp => {
            let (low, high) = (&operands[1], &operands[2]);
            if compare(low, high, meter)? == Ordering::Greater {
                return Err(MathError::Domain);
            }
            let raised = if compare(first, low, meter)? == Ordering::Less {
                low
            } else {
                first
            };
            if compare(raised, high, meter)? == Ordering::Greater {
                Ok(high.clone())
            } else {
                Ok(raised.clone())
            }
        }
        Operation::Compare => Ok(Rational::integer(BigInt::from(
            compare(first, &operands[1], meter)? as i8,
        ))),
        // 組合せ系はprobabilityが扱う。ここへ来た場合は型の不整合として拒否する。
        Operation::Factorial
        | Operation::Permutations
        | Operation::Combinations
        | Operation::Hypergeometric => Err(MathError::TypeMismatch),
    }
}
