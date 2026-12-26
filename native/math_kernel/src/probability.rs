//! 階乗・順列・組合せ・超幾何分布。引数はすべて整数型（分母1）で届く。

use num_bigint::BigInt;
use num_traits::{One, Signed, ToPrimitive, Zero};

use crate::arithmetic::{Meter, Rational};
use crate::{Issue, MathError, Operation, OverflowStage};

const MAX_FACTORIAL: u32 = 512;

// {
//   "責務": "n・(n-1)…のk個の積を求める",
//   "処理": ["掛けるたびに出力上限を検査し、超えた時点で打ち切る"],
//   "引数": {"n": "0以上の整数", "k": "0以上n以下の整数", "meter": "監視"},
//   "戻り値": {"product": "順列の数、またはエラー"}
// }
fn falling_product(n: &BigInt, k: &BigInt, meter: &mut Meter) -> Result<BigInt, MathError> {
    let mut product = BigInt::one();
    let mut index = BigInt::zero();
    // 積は単調に増えるため、kが巨大でも上限超過で早く抜ける。
    while &index < k {
        product = meter.multiply(&product, &(n - &index))?;
        if product.bits() > meter.output_bits {
            return Err(MathError::Overflow(OverflowStage::Output));
        }
        index += 1;
    }
    Ok(product)
}

// {
//   "責務": "二項係数C(n,k)を厳密に求める",
//   "処理": ["kがnより大きければ0", "小さい方のkを使う", "掛けるたびに割り、bit長の上限で打ち切る"],
//   "引数": {"n": "0以上の整数", "k": "0以上の整数", "limit": "結果の上限bit長",
//     "stage": "超過を報告する段階", "meter": "監視"},
//   "戻り値": {"coefficient": "組合せの数、またはエラー"}
// }
fn binomial(
    n: &BigInt,
    k: &BigInt,
    limit: u64,
    stage: OverflowStage,
    meter: &mut Meter,
) -> Result<BigInt, MathError> {
    if k > n {
        return Ok(BigInt::zero());
    }
    let complement = n - k;
    let smaller = k.min(&complement);
    let mut coefficient = BigInt::one();
    let mut index = BigInt::zero();
    // k <= n/2 の範囲でC(n,i)は単調に増えるため、途中の超過は結果の超過になる。
    while &index < smaller {
        let scaled = meter.multiply(&coefficient, &(n - &index))?;
        index += 1;
        coefficient = scaled / &index;
        if coefficient.bits() > limit {
            return Err(MathError::Overflow(stage));
        }
    }
    Ok(coefficient)
}

// {
//   "責務": "超幾何分布の確率を厳密な分数で求める",
//   "処理": ["KとnがN以下かを検査する", "起こり得ないkは0と補足を返す",
//     "C(K,k)・C(N-K,n-k)/C(N,n)を約分する"],
//   "引数": {"values": "N・K・n・kの順の0以上の整数", "meter": "監視", "issues": "補足の出力先"},
//   "戻り値": {"probability": "確率、またはエラー"}
// }
fn hypergeometric(
    values: &[&BigInt],
    meter: &mut Meter,
    issues: &mut Vec<Issue>,
) -> Result<Rational, MathError> {
    let (population, successes, draws, hits) = (values[0], values[1], values[2], values[3]);
    if successes > population || draws > population {
        return Err(MathError::Domain);
    }
    let failures = population - successes;
    if hits > successes || hits > draws || draws - hits > failures {
        issues.push(Issue::OutsideSupport);
        return Ok(Rational::integer(BigInt::zero()));
    }
    let limit = meter.intermediate_bits();
    let stage = OverflowStage::Intermediate;
    let total = binomial(population, draws, limit, stage, meter)?;
    let chosen = binomial(successes, hits, limit, stage, meter)?;
    let others = binomial(&failures, &(draws - hits), limit, stage, meter)?;
    let favorable = meter.multiply(&chosen, &others)?;
    Rational::reduced(favorable, total)
}

// {
//   "責務": "組合せ系の演算を実行する",
//   "処理": ["負の引数を拒否する", "演算ごとに計算し、範囲外の0には補足を付ける"],
//   "引数": {"operation": "演算", "operands": "整数の引数", "meter": "監視", "issues": "補足の出力先"},
//   "戻り値": {"value": "結果、またはエラー"}
// }
pub(crate) fn evaluate(
    operation: Operation,
    operands: &[Rational],
    meter: &mut Meter,
    issues: &mut Vec<Issue>,
) -> Result<Rational, MathError> {
    let values: Vec<&BigInt> = operands.iter().map(Rational::numerator).collect();
    if values.iter().any(|value| value.is_negative()) {
        return Err(MathError::Domain);
    }
    let count = match operation {
        Operation::Factorial => {
            let n = values[0]
                .to_u32()
                .filter(|n| *n <= MAX_FACTORIAL)
                .ok_or(MathError::Domain)?;
            let n = BigInt::from(n);
            falling_product(&n, &n, meter)?
        }
        Operation::Permutations | Operation::Combinations => {
            let (n, k) = (values[0], values[1]);
            if k > n {
                issues.push(Issue::OutsideSupport);
                BigInt::zero()
            } else if operation == Operation::Permutations {
                falling_product(n, k, meter)?
            } else {
                let limit = meter.output_bits;
                binomial(n, k, limit, OverflowStage::Output, meter)?
            }
        }
        Operation::Hypergeometric => return hypergeometric(&values, meter, issues),
        _ => return Err(MathError::TypeMismatch),
    };
    Ok(Rational::integer(count))
}
