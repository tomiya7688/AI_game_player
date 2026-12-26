//! `math.compute/v1`の公開APIのテスト。

use std::time::{Duration, Instant};

use ai_game_player_math_kernel::{
    compute, ComputeBudget, Issue, MathError, MathRequest, MathResult, Operation, OverflowStage,
    TypedNumber, Value, SCHEMA_ID,
};
use num_bigint::BigInt;

// {
//   "責務": "整数の引数を作る",
//   "処理": ["BigIntへ変換する"],
//   "引数": {"value": "整数"},
//   "戻り値": {"number": "整数型の引数"}
// }
fn int(value: i64) -> TypedNumber {
    TypedNumber::Integer(BigInt::from(value))
}

// {
//   "責務": "有理数の引数を作る",
//   "処理": ["分子と分母を変換する"],
//   "引数": {"numerator": "分子", "denominator": "分母"},
//   "戻り値": {"number": "有理数型の引数"}
// }
fn ratio(numerator: i64, denominator: i64) -> TypedNumber {
    TypedNumber::Rational {
        numerator: BigInt::from(numerator),
        denominator: BigInt::from(denominator),
    }
}

// {
//   "責務": "依頼を作る",
//   "処理": ["schemaと識別子を固定する"],
//   "引数": {"operation": "演算", "operands": "引数"},
//   "戻り値": {"request": "依頼"}
// }
fn request(operation: Operation, operands: Vec<TypedNumber>) -> MathRequest {
    MathRequest {
        schema: SCHEMA_ID.to_owned(),
        operation,
        operands,
        request_ref: "test".to_owned(),
    }
}

// {
//   "責務": "負荷で時間切れにならない予算を作る",
//   "処理": ["時間上限を1秒にする"],
//   "引数": {},
//   "戻り値": {"budget": "テスト用の予算"}
// }
fn budget() -> ComputeBudget {
    ComputeBudget {
        time_limit: Duration::from_secs(1),
        ..ComputeBudget::default()
    }
}

// {
//   "責務": "テスト用の予算で計算する",
//   "処理": ["依頼を作って実行する"],
//   "引数": {"operation": "演算", "operands": "引数"},
//   "戻り値": {"result": "結果かエラー"}
// }
fn run(operation: Operation, operands: Vec<TypedNumber>) -> Result<MathResult, MathError> {
    compute(&request(operation, operands), &budget())
}

// {
//   "責務": "結果を「分子/分母」の文字列にする",
//   "処理": ["整数は整数だけを書く"],
//   "引数": {"operation": "演算", "operands": "引数"},
//   "戻り値": {"text": "値の文字列"}
// }
fn text(operation: Operation, operands: Vec<TypedNumber>) -> String {
    match run(operation, operands).expect("計算に成功する").value {
        Value::Integer(value) => value.to_string(),
        Value::Rational(value) => format!("{}/{}", value.numerator(), value.denominator()),
    }
}

// {
//   "責務": "四則・べき・比較の厳密な値を固定する",
//   "処理": ["期待値と比べる"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn arithmetic_goldens() {
    use Operation::*;
    assert_eq!(text(Add, vec![ratio(1, 3), ratio(1, 6)]), "1/2");
    assert_eq!(text(Add, vec![ratio(1, 3), ratio(2, 3)]), "1");
    assert_eq!(text(Subtract, vec![int(1), ratio(3, 2)]), "-1/2");
    assert_eq!(text(Multiply, vec![ratio(2, 3), ratio(9, -4)]), "-3/2");
    assert_eq!(text(Divide, vec![ratio(1, 6), ratio(1, 3)]), "1/2");
    assert_eq!(text(Divide, vec![int(1), int(-3)]), "-1/3");
    assert_eq!(text(Pow { exponent: -2 }, vec![ratio(-2, 3)]), "9/4");
    assert_eq!(text(Pow { exponent: 0 }, vec![int(0)]), "1");
    assert_eq!(text(Abs, vec![ratio(-5, 7)]), "5/7");
    assert_eq!(text(Min, vec![ratio(1, 2), ratio(1, 3), int(4)]), "1/3");
    assert_eq!(text(Max, vec![ratio(1, 2), ratio(1, 3), int(4)]), "4");
    assert_eq!(text(Sum, vec![ratio(1, 2); 4]), "2");
    assert_eq!(text(Product, vec![ratio(2, 3), ratio(3, 4)]), "1/2");
    assert_eq!(text(Clamp, vec![int(9), int(0), int(5)]), "5");
    assert_eq!(text(Clamp, vec![int(-9), int(0), int(5)]), "0");
    assert_eq!(text(Clamp, vec![ratio(1, 2), int(0), int(5)]), "1/2");
    assert_eq!(text(Compare, vec![ratio(1, 3), ratio(1, 2)]), "-1");
    assert_eq!(text(Compare, vec![ratio(2, 4), ratio(1, 2)]), "0");
    assert_eq!(text(Compare, vec![int(2), int(1)]), "1");
}

// {
//   "責務": "組合せと超幾何分布の値を固定する",
//   "処理": ["期待値と範囲外の補足を確認する"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn combinatorics_goldens() {
    use Operation::*;
    assert_eq!(text(Combinations, vec![int(10), int(3)]), "120");
    assert_eq!(text(Permutations, vec![int(10), int(3)]), "720");
    assert_eq!(text(Factorial, vec![int(0)]), "1");
    assert_eq!(text(Factorial, vec![int(20)]), "2432902008176640000");
    assert_eq!(text(Combinations, vec![int(1000), int(998)]), "499500");
    assert_eq!(
        text(Hypergeometric, vec![int(50), int(5), int(10), int(0)]),
        text(
            Divide,
            vec![int(40 * 39 * 38 * 37 * 36), int(50 * 49 * 48 * 47 * 46),]
        )
    );
    assert_eq!(
        text(Hypergeometric, vec![int(5), int(2), int(2), int(1)]),
        "3/5"
    );
    for operands in [vec![int(3), int(4)], vec![int(0), int(1)]] {
        let result = run(Combinations, operands).unwrap();
        assert_eq!(result.value, Value::Integer(BigInt::from(0)));
        assert_eq!(result.issues, vec![Issue::OutsideSupport]);
    }
    let impossible = run(Hypergeometric, vec![int(5), int(2), int(2), int(3)]).unwrap();
    assert_eq!(impossible.issues, vec![Issue::OutsideSupport]);
}

// {
//   "責務": "二項分布とベイズ更新の期待値を既存の演算の組合せで固定する",
//   "処理": ["252/1024と事後確率2/3を厳密な分数で確認する"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn probability_goldens_by_composition() {
    use Operation::*;
    assert_eq!(text(Combinations, vec![int(10), int(5)]), "252");
    assert_eq!(text(Divide, vec![int(252), int(1024)]), "63/256");
    assert_eq!(text(Multiply, vec![ratio(1, 5), ratio(4, 5)]), "4/25");
    assert_eq!(text(Multiply, vec![ratio(4, 5), ratio(1, 10)]), "2/25");
    let evidence = run(Add, vec![ratio(4, 25), ratio(2, 25)]).unwrap();
    let Value::Rational(evidence) = evidence.value else {
        panic!("分数になる");
    };
    let evidence = TypedNumber::Rational {
        numerator: evidence.numerator().clone(),
        denominator: evidence.denominator().clone(),
    };
    assert_eq!(text(Divide, vec![ratio(4, 25), evidence]), "2/3");
}

// {
//   "責務": "bit長の境界と超過の段階を確認する",
//   "処理": ["57!と58!、2の255乗と256乗、途中超過を調べる"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn bit_limits() {
    use Operation::*;
    let output = Err(MathError::Overflow(OverflowStage::Output));
    assert_eq!(run(Factorial, vec![int(57)]).unwrap().cost.peak_bits, 255);
    assert_eq!(run(Factorial, vec![int(58)]), output);
    assert_eq!(run(Factorial, vec![int(512)]), output);
    assert_eq!(run(Factorial, vec![int(513)]), Err(MathError::Domain));
    assert_eq!(
        run(Pow { exponent: 63 }, vec![int(16)])
            .unwrap()
            .cost
            .peak_bits,
        253
    );
    assert_eq!(run(Pow { exponent: 64 }, vec![int(16)]), output);
    assert_eq!(run(Pow { exponent: -64 }, vec![int(16)]), output);
    assert_eq!(run(Combinations, vec![int(10_000), int(5_000)]), output);

    let max = TypedNumber::Integer((BigInt::from(1) << 256) - 1);
    assert!(run(Abs, vec![max.clone()]).is_ok());
    assert_eq!(run(Add, vec![max.clone(), int(1)]), output);
    assert_eq!(run(Permutations, vec![max.clone(), max.clone()]), output);
    assert_eq!(run(Combinations, vec![max.clone(), int(2)]), output);
    assert_eq!(
        run(Product, vec![max.clone(), max.clone(), max]),
        Err(MathError::Overflow(OverflowStage::Intermediate))
    );
    assert_eq!(
        run(Abs, vec![TypedNumber::Integer(BigInt::from(1) << 256)]),
        Err(MathError::Overflow(OverflowStage::Input))
    );
    assert_eq!(
        run(
            Hypergeometric,
            vec![int(2_000), int(1_000), int(1_000), int(500)]
        ),
        Err(MathError::Overflow(OverflowStage::Intermediate))
    );
}

// {
//   "責務": "不正な入力が値でなく型付きエラーになることを確認する",
//   "処理": ["エラーの種類ごとに比べる"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn typed_errors() {
    use MathError as E;
    use Operation::*;
    let cases = [
        (Divide, vec![int(1), int(0)], E::DivisionByZero),
        (Pow { exponent: -1 }, vec![int(0)], E::DivisionByZero),
        (Pow { exponent: 65 }, vec![int(1)], E::Domain),
        (Pow { exponent: i64::MIN }, vec![int(1)], E::Domain),
        (Abs, vec![ratio(1, 0)], E::ZeroDenominator),
        (Clamp, vec![int(1), int(5), int(0)], E::Domain),
        (Factorial, vec![int(-1)], E::Domain),
        (Combinations, vec![int(1), int(-1)], E::Domain),
        (
            Hypergeometric,
            vec![int(2), int(3), int(1), int(1)],
            E::Domain,
        ),
        (Factorial, vec![ratio(3, 1)], E::TypeMismatch),
        (
            Abs,
            vec![TypedNumber::Float64(f64::NAN)],
            E::UnsupportedNumber,
        ),
        (
            Abs,
            vec![TypedNumber::Decimal {
                text: "0.1".to_owned(),
                precision: 1,
            }],
            E::UnsupportedNumber,
        ),
        (Add, vec![int(1)], E::OperandCount),
        (Sum, vec![], E::OperandCount),
        (Sum, vec![int(1); 129], E::OperandCount),
    ];
    for (operation, operands, expected) in cases {
        assert_eq!(run(operation, operands), Err(expected), "{operation:?}");
    }
    assert!(run(Sum, vec![int(1); 128]).is_ok());
    assert_eq!(E::DivisionByZero.code(), "MATH_DIVISION_BY_ZERO");
    assert_eq!(
        E::Overflow(OverflowStage::Output).to_string(),
        "MATH_OVERFLOW (Output)"
    );
}

// {
//   "責務": "schema・識別子・予算・期限の拒否を確認する",
//   "処理": ["範囲外の予算と過去の期限を渡す"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn request_and_budget_limits() {
    let valid = request(Operation::Factorial, vec![int(5)]);

    let mut other = valid.clone();
    other.schema = "math.compute/v2".to_owned();
    assert_eq!(compute(&other, &budget()), Err(MathError::UnknownSchema));
    let mut long = valid.clone();
    long.request_ref = "a".repeat(257);
    assert_eq!(compute(&long, &budget()), Err(MathError::InvalidRequest));

    let invalid = [
        ComputeBudget {
            max_operands: 129,
            ..budget()
        },
        ComputeBudget {
            max_input_bits: 257,
            ..budget()
        },
        ComputeBudget {
            max_intermediate_bits: 513,
            ..budget()
        },
        ComputeBudget {
            max_output_bits: 0,
            ..budget()
        },
        ComputeBudget {
            time_limit: Duration::ZERO,
            ..budget()
        },
        ComputeBudget {
            time_limit: Duration::from_secs(2),
            ..budget()
        },
    ];
    for limit in invalid {
        assert_eq!(compute(&valid, &limit), Err(MathError::InvalidBudget));
    }

    let expired = ComputeBudget {
        deadline: Some(Instant::now()),
        ..budget()
    };
    assert_eq!(compute(&valid, &expired), Err(MathError::DeadlineExceeded));

    let narrow = ComputeBudget {
        max_output_bits: 6,
        ..budget()
    };
    assert_eq!(
        compute(&valid, &narrow),
        Err(MathError::Overflow(OverflowStage::Output))
    );
}

// {
//   "責務": "digestと参照の再現性を確認する",
//   "処理": ["同じ値は同じ、違う値・指数は違うことを比べる"],
//   "引数": {},
//   "戻り値": []
// }
#[test]
fn provenance_is_reproducible() {
    use Operation::*;
    let digest = |operation, operand| run(operation, vec![operand]).unwrap().source_inputs_digest;
    let first = run(Pow { exponent: 2 }, vec![int(2)]).unwrap();
    assert!(first.exact);
    assert_eq!(first.algorithm_id, "exact.pow.v1");
    assert_eq!(first.request_ref, "test");
    assert_eq!(first.source_inputs_digest.len(), 64);
    assert_eq!(
        first.calculation_ref,
        format!(
            "math.compute/v1/exact.pow.v1/{}",
            first.source_inputs_digest
        )
    );
    assert_eq!(
        digest(Pow { exponent: 2 }, ratio(4, 2)),
        first.source_inputs_digest
    );
    assert_ne!(
        digest(Pow { exponent: 3 }, int(2)),
        first.source_inputs_digest
    );
    assert_ne!(
        digest(Pow { exponent: 2 }, int(-2)),
        first.source_inputs_digest
    );
}
