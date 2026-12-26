//! `math.compute/v1`: 整数と有理数の厳密で有界な計算Kernel（Issue #775）。
//!
//! 浮動小数点は使わない。上限超過や不正入力は型付きエラーになり、値を返さない。

#![forbid(unsafe_code)]

mod arithmetic;
mod probability;

use std::fmt;
use std::time::{Duration, Instant};

use num_bigint::{BigInt, Sign};
use sha2::{Digest, Sha256};

pub use arithmetic::Rational;

/// このKernelが受け付けるschema識別子。
pub const SCHEMA_ID: &str = "math.compute/v1";
/// `request_ref`の最大byte数。
pub const MAX_REQUEST_REF_BYTES: usize = 256;

const HARD_MAX_OPERANDS: usize = 128;
const HARD_MAX_INPUT_BITS: u64 = 256;
const HARD_MAX_INTERMEDIATE_BITS: u64 = 512;
const HARD_MAX_OUTPUT_BITS: u64 = 256;
const HARD_MAX_TIME: Duration = Duration::from_secs(1);

// {
//   "責務": "呼び出し側が渡す型付きの数値を表す",
//   "フィールド": {"Integer": "整数", "Rational": "分子と分母（未約分でよい）",
//     "Decimal": "10進表記と有効桁（今回未対応）", "Float64": "浮動小数点（今回未対応）"}
// }
#[derive(Clone, Debug, PartialEq)]
pub enum TypedNumber {
    Integer(BigInt),
    Rational {
        numerator: BigInt,
        denominator: BigInt,
    },
    Decimal {
        text: String,
        precision: u8,
    },
    Float64(f64),
}

// {
//   "責務": "計算の種類と演算固有の引数を表す",
//   "フィールド": {"Pow.exponent": "整数べきの指数（-64から64）"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Operation {
    Add,
    Subtract,
    Multiply,
    Divide,
    Pow { exponent: i64 },
    Abs,
    Min,
    Max,
    Sum,
    Product,
    Clamp,
    Compare,
    Factorial,
    Permutations,
    Combinations,
    Hypergeometric,
}

impl Operation {
    // {
    //   "責務": "演算の計算方法を識別する名前を返す",
    //   "処理": ["演算ごとの固定文字列を返す"],
    //   "引数": {},
    //   "戻り値": {"algorithm_id": "版つきの名前"}
    // }
    pub fn algorithm_id(self) -> &'static str {
        match self {
            Self::Add => "exact.add.v1",
            Self::Subtract => "exact.subtract.v1",
            Self::Multiply => "exact.multiply.v1",
            Self::Divide => "exact.divide.v1",
            Self::Pow { .. } => "exact.pow.v1",
            Self::Abs => "exact.abs.v1",
            Self::Min => "exact.min.v1",
            Self::Max => "exact.max.v1",
            Self::Sum => "exact.sum.v1",
            Self::Product => "exact.product.v1",
            Self::Clamp => "exact.clamp.v1",
            Self::Compare => "exact.compare.v1",
            Self::Factorial => "exact.factorial.v1",
            Self::Permutations => "exact.permutations.v1",
            Self::Combinations => "exact.combinations.v1",
            Self::Hypergeometric => "exact.hypergeometric.v1",
        }
    }

    // {
    //   "責務": "演算が受け付ける引数の数の範囲を返す",
    //   "処理": ["固定長の演算は同じ値を、可変長は1から128を返す"],
    //   "引数": {},
    //   "戻り値": {"range": "最小と最大の組"}
    // }
    fn arity(self) -> (usize, usize) {
        match self {
            Self::Pow { .. } | Self::Abs | Self::Factorial => (1, 1),
            Self::Add
            | Self::Subtract
            | Self::Multiply
            | Self::Divide
            | Self::Compare
            | Self::Permutations
            | Self::Combinations => (2, 2),
            Self::Clamp => (3, 3),
            Self::Hypergeometric => (4, 4),
            Self::Min | Self::Max | Self::Sum | Self::Product => (1, HARD_MAX_OPERANDS),
        }
    }

    // {
    //   "責務": "整数型の引数だけを受け付ける演算かを返す",
    //   "処理": ["組合せ系の演算を判定する"],
    //   "引数": {},
    //   "戻り値": {"integer_only": "整数型が必須ならtrue"}
    // }
    fn integer_only(self) -> bool {
        matches!(
            self,
            Self::Factorial | Self::Permutations | Self::Combinations | Self::Hypergeometric
        )
    }
}

// {
//   "責務": "1回の計算依頼を表す",
//   "フィールド": {"schema": "math.compute/v1", "operation": "演算", "operands": "引数",
//     "request_ref": "呼び出し側の識別子"}
// }
#[derive(Clone, Debug, PartialEq)]
pub struct MathRequest {
    pub schema: String,
    pub operation: Operation,
    pub operands: Vec<TypedNumber>,
    pub request_ref: String,
}

// {
//   "責務": "1回の計算に使える資源の上限を表す",
//   "フィールド": {"max_operands": "引数の数", "max_input_bits": "入力の分子・分母のbit長",
//     "max_intermediate_bits": "途中のbit長", "max_output_bits": "出力のbit長",
//     "time_limit": "経過時間の上限", "deadline": "呼び出し側の期限（早い方を使う）"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ComputeBudget {
    pub max_operands: usize,
    pub max_input_bits: u64,
    pub max_intermediate_bits: u64,
    pub max_output_bits: u64,
    pub time_limit: Duration,
    pub deadline: Option<Instant>,
}

impl Default for ComputeBudget {
    // {
    //   "責務": "初期上限の予算を作る",
    //   "処理": ["引数128、入出力256bit、途中512bit、50msを設定する"],
    //   "引数": {},
    //   "戻り値": {"budget": "期限なしの既定予算"}
    // }
    fn default() -> Self {
        Self {
            max_operands: HARD_MAX_OPERANDS,
            max_input_bits: HARD_MAX_INPUT_BITS,
            max_intermediate_bits: HARD_MAX_INTERMEDIATE_BITS,
            max_output_bits: HARD_MAX_OUTPUT_BITS,
            time_limit: Duration::from_millis(50),
            deadline: None,
        }
    }
}

// {
//   "責務": "bit長の上限を超えた段階を表す",
//   "フィールド": {"Input": "入力", "Intermediate": "途中", "Output": "出力"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OverflowStage {
    Input,
    Intermediate,
    Output,
}

// {
//   "責務": "計算を拒否した理由を表す",
//   "フィールド": {"Overflow": "超過した段階"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MathError {
    UnknownSchema,
    InvalidBudget,
    InvalidRequest,
    OperandCount,
    UnsupportedNumber,
    TypeMismatch,
    ZeroDenominator,
    DivisionByZero,
    Domain,
    Overflow(OverflowStage),
    DeadlineExceeded,
}

impl MathError {
    // {
    //   "責務": "安定したエラーコードを返す",
    //   "処理": ["variantごとの固定文字列を返す"],
    //   "引数": {},
    //   "戻り値": {"code": "MATH_で始まるコード"}
    // }
    pub fn code(self) -> &'static str {
        match self {
            Self::UnknownSchema => "MATH_UNKNOWN_SCHEMA",
            Self::InvalidBudget => "MATH_INVALID_BUDGET",
            Self::InvalidRequest => "MATH_INVALID_REQUEST",
            Self::OperandCount => "MATH_OPERAND_COUNT",
            Self::UnsupportedNumber => "MATH_UNSUPPORTED_NUMBER",
            Self::TypeMismatch => "MATH_TYPE_MISMATCH",
            Self::ZeroDenominator => "MATH_ZERO_DENOMINATOR",
            Self::DivisionByZero => "MATH_DIVISION_BY_ZERO",
            Self::Domain => "MATH_DOMAIN",
            Self::Overflow(_) => "MATH_OVERFLOW",
            Self::DeadlineExceeded => "MATH_DEADLINE_EXCEEDED",
        }
    }
}

impl fmt::Display for MathError {
    // {
    //   "責務": "入力値を含まないエラー表示を作る",
    //   "処理": ["コードを書き、超過なら段階を添える"],
    //   "引数": {"formatter": "出力先"},
    //   "戻り値": {"result": "書込み結果"}
    // }
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(self.code())?;
        if let Self::Overflow(stage) = self {
            write!(formatter, " ({stage:?})")?;
        }
        Ok(())
    }
}

impl std::error::Error for MathError {}

// {
//   "責務": "厳密な計算結果の値を表す",
//   "フィールド": {"Integer": "整数", "Rational": "分母が2以上の既約分数"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Value {
    Integer(BigInt),
    Rational(Rational),
}

// {
//   "責務": "結果に添える補足を表す",
//   "フィールド": {"OutsideSupport": "起こり得ない組合せなので0"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Issue {
    OutsideSupport,
}

// {
//   "責務": "計算に使った資源の量を表す",
//   "フィールド": {"steps": "反復と演算の回数", "peak_bits": "結果と途中の値の最大bit長",
//     "elapsed": "経過時間"}
// }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Cost {
    pub steps: u64,
    pub peak_bits: u64,
    pub elapsed: Duration,
}

// {
//   "責務": "成功した計算の結果と出所を表す",
//   "フィールド": {"value": "値", "exact": "厳密ならtrue", "rounding_error_bound": "丸め誤差の上限",
//     "algorithm_id": "計算方法", "calculation_ref": "計算の参照", "source_inputs_digest": "入力のSHA-256",
//     "cost": "使用量", "issues": "補足", "request_ref": "依頼の識別子"}
// }
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MathResult {
    pub value: Value,
    pub exact: bool,
    pub rounding_error_bound: Rational,
    pub algorithm_id: &'static str,
    pub calculation_ref: String,
    pub source_inputs_digest: String,
    pub cost: Cost,
    pub issues: Vec<Issue>,
    pub request_ref: String,
}

// {
//   "責務": "型付きの依頼を予算内で厳密に計算する",
//   "処理": ["schema・予算・識別子・引数の数を検査する", "引数を型と入力bit長で検査して既約化する",
//     "演算し、出力bit長と期限を確認する", "digestと使用量を添える"],
//   "引数": {"request": "計算依頼", "budget": "資源の上限"},
//   "戻り値": {"result": "MathResult、または拒否理由のMathError"}
// }
pub fn compute(request: &MathRequest, budget: &ComputeBudget) -> Result<MathResult, MathError> {
    let started = Instant::now();
    if request.schema != SCHEMA_ID {
        return Err(MathError::UnknownSchema);
    }
    validate_budget(budget)?;
    if request.request_ref.len() > MAX_REQUEST_REF_BYTES {
        return Err(MathError::InvalidRequest);
    }
    let operation = request.operation;
    let count = request.operands.len();
    let (minimum, maximum) = operation.arity();
    if count < minimum || count > maximum || count > budget.max_operands {
        return Err(MathError::OperandCount);
    }

    let mut meter = arithmetic::Meter::new(budget, started);
    meter.check_deadline()?;
    let operands = request
        .operands
        .iter()
        .map(|number| admit(number, operation, budget, &mut meter))
        .collect::<Result<Vec<_>, _>>()?;
    let digest = digest_inputs(operation, &operands);

    let mut issues = Vec::new();
    let result = if operation.integer_only() {
        probability::evaluate(operation, &operands, &mut meter, &mut issues)?
    } else {
        arithmetic::evaluate(operation, &operands, &mut meter)?
    };
    if result.bits() > budget.max_output_bits {
        return Err(MathError::Overflow(OverflowStage::Output));
    }
    meter.observe(result.bits());
    meter.check_deadline()?;

    let value = if result.is_integer() {
        Value::Integer(result.into_numerator())
    } else {
        Value::Rational(result)
    };
    Ok(MathResult {
        value,
        exact: true,
        rounding_error_bound: Rational::integer(BigInt::from(0)),
        algorithm_id: operation.algorithm_id(),
        calculation_ref: format!("{SCHEMA_ID}/{}/{digest}", operation.algorithm_id()),
        source_inputs_digest: digest,
        cost: meter.cost(),
        issues,
        request_ref: request.request_ref.clone(),
    })
}

// {
//   "責務": "予算が固定の上限の範囲内かを検査する",
//   "処理": ["各上限が1以上で固定上限以下であることを確認する"],
//   "引数": {"budget": "検査する予算"},
//   "戻り値": {"result": "範囲外ならInvalidBudget"}
// }
fn validate_budget(budget: &ComputeBudget) -> Result<(), MathError> {
    let valid = (1..=HARD_MAX_OPERANDS).contains(&budget.max_operands)
        && (1..=HARD_MAX_INPUT_BITS).contains(&budget.max_input_bits)
        && (1..=HARD_MAX_INTERMEDIATE_BITS).contains(&budget.max_intermediate_bits)
        && (1..=HARD_MAX_OUTPUT_BITS).contains(&budget.max_output_bits)
        && !budget.time_limit.is_zero()
        && budget.time_limit <= HARD_MAX_TIME;
    if valid {
        Ok(())
    } else {
        Err(MathError::InvalidBudget)
    }
}

// {
//   "責務": "1つの引数を検査して既約分数にする",
//   "処理": ["型が演算に合うか確認する", "計算前に入力bit長と分母0を確認する", "約分する"],
//   "引数": {"number": "入力値", "operation": "演算", "budget": "上限", "meter": "使用量の記録"},
//   "戻り値": {"rational": "既約分数、または拒否理由"}
// }
fn admit(
    number: &TypedNumber,
    operation: Operation,
    budget: &ComputeBudget,
    meter: &mut arithmetic::Meter,
) -> Result<Rational, MathError> {
    let fits = |value: &BigInt| {
        if value.bits() > budget.max_input_bits {
            Err(MathError::Overflow(OverflowStage::Input))
        } else {
            Ok(value.bits())
        }
    };
    match number {
        TypedNumber::Integer(value) => {
            meter.observe(fits(value)?);
            Ok(Rational::integer(value.clone()))
        }
        TypedNumber::Rational {
            numerator,
            denominator,
        } => {
            if operation.integer_only() {
                return Err(MathError::TypeMismatch);
            }
            meter.observe(fits(numerator)?);
            meter.observe(fits(denominator)?);
            Rational::reduced(numerator.clone(), denominator.clone())
        }
        TypedNumber::Decimal { .. } | TypedNumber::Float64(_) => Err(MathError::UnsupportedNumber),
    }
}

// {
//   "責務": "演算と値から入力のSHA-256を作る",
//   "処理": ["schema・演算名・指数・件数・各値の分子分母を長さつきで符号化する"],
//   "引数": {"operation": "演算", "operands": "既約化した引数"},
//   "戻り値": {"digest": "16進64文字"}
// }
fn digest_inputs(operation: Operation, operands: &[Rational]) -> String {
    let mut hasher = Sha256::new();
    let mut field = |bytes: &[u8]| {
        hasher.update((bytes.len() as u64).to_be_bytes());
        hasher.update(bytes);
    };
    field(SCHEMA_ID.as_bytes());
    field(operation.algorithm_id().as_bytes());
    if let Operation::Pow { exponent } = operation {
        field(&exponent.to_be_bytes());
    }
    field(&(operands.len() as u64).to_be_bytes());
    for operand in operands {
        for part in [operand.numerator(), operand.denominator()] {
            let (sign, magnitude) = part.to_bytes_be();
            field(&[u8::from(sign == Sign::Minus)]);
            field(&magnitude);
        }
    }
    hasher
        .finalize()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}
