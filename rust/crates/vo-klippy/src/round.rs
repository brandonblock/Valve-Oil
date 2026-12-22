//! Python's `round(v, 6)` for a float, bit for bit.
//!
//! Python rounds the exact binary value to six decimal places, ties to even, and reads the decimal back as the nearest
//! double. The fast path scales by 1e6 and rounds to an integer. It gives up when the scaled value lands so near a tie
//! that the scaling's own rounding could have moved it across, and the exact path then scales the value's integer
//! significand. Neither uses `core`'s formatting and parsing of floats, whose code and tables are about 40 kB.

const SIGN: u64 = 1 << 63;
/// 2^52, from which every double is an integer.
const TWO_52: f64 = 4_503_599_627_370_496.0;
/// 2^33, from which rounding leaves a double as it is.
const TWO_33: f64 = 8_589_934_592.0;
/// 2^50, the largest scaled value the fast path takes.
const TWO_50: f64 = 1_125_899_906_842_624.0;
/// 2^-50. Scaling by 1e6 is off by at most 2^-53 of the result, so a margin of 2^-50 of it is eight times that.
const MARGIN: f64 = 1.0 / TWO_50;

fn magnitude(x: f64) -> f64 {
    f64::from_bits(x.to_bits() & !SIGN)
}

/// `value` with the sign of `of`, as Python's result keeps the sign of what it rounded (`round(-1e-9, 6)` is -0.0).
fn with_sign_of(value: f64, of: f64) -> f64 {
    f64::from_bits((value.to_bits() & !SIGN) | (of.to_bits() & SIGN))
}

/// Python's `round(x, 6)`. NaN and the infinities come back as they are, as in Python.
pub(crate) fn round6(x: f64) -> f64 {
    match round6_fast(x) {
        Some(rounded) => rounded,
        None => round6_exact(x),
    }
}

/// The fast path, or None where only the exact path can tell (near a tie, large, NaN, or infinite).
pub(crate) fn round6_fast(x: f64) -> Option<f64> {
    let scaled = magnitude(x) * 1e6;
    if scaled.is_nan() || scaled >= TWO_50 {
        return None;
    }
    // Adding and taking away 2^52 rounds a value below 2^52 to the nearest integer, and the difference is exact and at
    // most a half.
    let whole = (scaled + TWO_52) - TWO_52;
    let off = magnitude(scaled - whole);
    if 0.5 - off <= scaled * MARGIN {
        return None;
    }
    // The integer and 1e6 are both exact, so the division gives the double nearest the decimal, as Python's parse does.
    Some(with_sign_of(whole / 1e6, x))
}

/// The exact path, in integers.
pub(crate) fn round6_exact(x: f64) -> f64 {
    // From 2^33 doubles are at least 2^-19 apart, so none is nearer the decimal, at most 5e-7 away, than `x` itself.
    if !x.is_finite() || magnitude(x) >= TWO_33 {
        return x;
    }
    // |x| is mant * 2^-shift, and shift is at least 20 below 2^33.
    let bits = x.to_bits() & !SIGN;
    let mant = (bits & ((1 << 52) - 1)) | (1 << 52);
    let shift = 1075 - (bits >> 52);
    // The product is below 2^73, so a shift of 75 leaves less than half. A subnormal's shift is far above that.
    if shift >= 75 {
        return with_sign_of(0.0, x);
    }
    let scaled = u128::from(mant) * 1_000_000;
    let whole = (scaled >> shift) as u64;
    let rest = scaled & ((1 << shift) - 1);
    let half = 1 << (shift - 1);
    let up = rest > half || (rest == half && whole & 1 != 0);
    // At most 2^33 * 1e6, below 2^53, so the integer is exact and the division rounds once, as in the fast path.
    with_sign_of((whole + u64::from(up)) as f64 / 1e6, x)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tests::Rng;

    /// (x, Python 3's round(x, 6)) as bits, from CPython 3.15.
    const PYTHON: &[(u64, u64)] = &[
        (0x3f80000000000000, 0x3f7fff79c842fa51), // 0.0078125 -> 0.007812
        (0x3f98000000000000, 0x3f9800218def416c), // 0.0234375 -> 0.023438
        (0xbf80000000000000, 0xbf7fff79c842fa51), // -0.0078125 -> -0.007812
        (0x3fe0000000000000, 0x3fe0000000000000), // 0.5 -> 0.5
        (0x3e7ad7f29abcaf48, 0x0000000000000000), // 1e-07 -> 0.0
        (0xbe7ad7f29abcaf48, 0x8000000000000000), // -1e-07 -> -0.0
        (0x3ea07111652d2b5c, 0x0000000000000000), // 4.9e-07 -> 0.0
        (0x3ea0c6f7a0b5ed8d, 0x0000000000000000), // 5e-07 -> 0.0
        (0xbea0c6f7a0b5ed8d, 0x8000000000000000), // -5e-07 -> -0.0
        (0x3ea0c6f7a657146f, 0x3eb0c6f7a0b5ed8d), // 5.0000001e-07 -> 1e-06
        (0x0000000000000000, 0x0000000000000000), // 0.0 -> 0.0
        (0x8000000000000000, 0x8000000000000000), // -0.0 -> -0.0
        (0x3ff000008637bd06, 0x3ff000010c6f7a0b), // 1.0000005 -> 1.000001
        (0x40000000431bde83, 0x400000008637bd06), // 2.0000005 -> 2.000001
        (0x40fe240c9fcb923a, 0x40fe240c9fcb0c02), // 123456.7890125 -> 123456.789012
        (0x412e8480000010c7, 0x412e84800000218e), // 1000000.0000005 -> 1000000.000001
        (0x412e847fffffef39, 0x412e847fffffde72), // 999999.9999995 -> 999999.999999
        (0xc10324802ce1099a, 0xc10324802ce13f4b), // -32768 * LIS2DW scale -> -156816.021914
        (0x41032459e3e0afd8, 0x41032459e3e07a29), // 32767 * LIS2DW scale -> 156811.236268
        (0x40b7117c76153013, 0x40b7117c76188b11), // 1234 * LIS2DW scale -> 5905.486177
        (0xc07707ea35febf8e, 0xc07707ea35935fc4), // -77 * LIS2DW scale -> -368.49468
        (0x432fffffffffffff, 0x432fffffffffffff), // 4503599627370495.5 -> 4503599627370495.5
        (0x4330000000000000, 0x4330000000000000), // 4503599627370496.0 -> 4503599627370496.0
        (0x41d0c6f7a0b5ed8f, 0x41d0c6f7a0b5ed8d), // 1125899906.8426244 -> 1125899906.842624
        (0x7e37e43c8800759c, 0x7e37e43c8800759c), // 1e+300 -> 1e+300
        (0xfe37e43c8800759c, 0xfe37e43c8800759c), // -1e+300 -> -1e+300
        (0x0000000000000001, 0x0000000000000000), // 5e-324 -> 0.0
        (0x3ec4f8b588e368f1, 0x3ec92a737110e454), // 2.5e-06 -> 3e-06
        (0x3ecd5c31593e5fb7, 0x3ec92a737110e454), // 3.5e-06 -> 3e-06
        (0x3fbf9ad85dfa871a, 0x3fbf9acffa7eb6bf), // 0.1234565 -> 0.123456
    ];

    /// The rounding from Rust's `{:.6}`, which rounds the exact binary value with ties to even, and `parse`, which is
    /// correctly rounded, as Python's own `round` formats and parses.
    fn round6_formatted(x: f64) -> f64 {
        if !x.is_finite() || magnitude(x) >= TWO_52 {
            return x;
        }
        with_sign_of(format!("{x:.6}").parse().unwrap(), x)
    }

    const LIS2DW_SCALE: f64 = 9.80665 * 1.952 / 4.0;

    fn up(x: f64) -> f64 {
        f64::from_bits(x.to_bits() + 1)
    }

    fn down(x: f64) -> f64 {
        f64::from_bits(x.to_bits() - 1)
    }

    /// Checks the exact path and `round6` against the formatted decimal always, and the fast path where it answers.
    /// Returns whether the fast path answered.
    fn check(x: f64) -> bool {
        let exact = round6_formatted(x);
        assert_eq!(round6_exact(x).to_bits(), exact.to_bits(), "round6_exact({x:e})");
        assert_eq!(round6(x).to_bits(), exact.to_bits(), "round6({x:e})");
        match round6_fast(x) {
            Some(fast) => {
                assert_eq!(fast.to_bits(), exact.to_bits(), "fast path for {x:e}");
                true
            }
            None => false,
        }
    }

    #[test]
    fn matches_python() {
        for &(x, rounded) in PYTHON {
            let x = f64::from_bits(x);
            assert_eq!(round6(x).to_bits(), rounded, "round6({x:e})");
            assert_eq!(round6_exact(x).to_bits(), rounded, "round6_exact({x:e})");
            assert_eq!(round6_formatted(x).to_bits(), rounded, "round6_formatted({x:e})");
        }
    }

    #[test]
    fn formatting_rounds_ties_to_even() {
        assert_eq!(format!("{:.6}", 0.0078125), "0.007812");
        assert_eq!(format!("{:.6}", 0.0234375), "0.023438");
        assert_eq!(format!("{:.6}", -0.0078125), "-0.007812");
        assert_eq!(format!("{:.6}", 1.0 + 3.0 / 128.0), "1.023438");
        assert_eq!(format!("{:.6}", 5.0 / 128.0), "0.039062");
        assert_eq!(format!("{:.6}", -0.0), "-0.000000");
    }

    #[test]
    fn exact_ties_go_to_even() {
        // Every k/128 with k odd is an exact tie at six places.
        for k in (1..4096).step_by(2) {
            let x = f64::from(k) / 128.0;
            let even = {
                let millionths = f64::from(k) * 1e6 / 128.0;
                let below = millionths - 0.5;
                if below % 2.0 == 0.0 {
                    below
                } else {
                    below + 1.0
                }
            };
            assert_eq!(round6(x).to_bits(), (even / 1e6).to_bits(), "{x}");
            assert_eq!(round6(-x).to_bits(), (-even / 1e6).to_bits(), "{x}");
            assert!(round6_fast(x).is_none(), "{x} is a tie");
            check(up(x));
            check(down(x));
        }
    }

    #[test]
    fn special_values_pass_through() {
        assert!(round6(f64::NAN).is_nan());
        assert!(round6_exact(f64::NAN).is_nan());
        assert_eq!(round6(f64::INFINITY), f64::INFINITY);
        assert_eq!(round6(f64::NEG_INFINITY), f64::NEG_INFINITY);
        assert_eq!(round6(0.0).to_bits(), 0.0f64.to_bits());
        assert_eq!(round6(-0.0).to_bits(), (-0.0f64).to_bits());
        assert_eq!(round6(-1e-9).to_bits(), (-0.0f64).to_bits());
        assert_eq!(round6(f64::MAX).to_bits(), f64::MAX.to_bits());
        for x in [TWO_33, down(TWO_33), up(TWO_33), down(down(TWO_33)), up(up(TWO_33))] {
            check(x);
        }
        // The least shift that rounds to zero without scaling, and the shifts next to it.
        for exponent in 998..1003 {
            let x = f64::from_bits(exponent << 52);
            for x in [x, up(x), down(x), -x] {
                check(x);
            }
        }
        assert_eq!(round6(f64::MIN_POSITIVE).to_bits(), 0.0f64.to_bits());
    }

    #[test]
    fn every_lis2dw_value_matches() {
        let mut fast = 0;
        for raw in i16::MIN..=i16::MAX {
            for scale in [LIS2DW_SCALE, -LIS2DW_SCALE] {
                if check(f64::from(raw) * scale) {
                    fast += 1;
                }
            }
        }
        assert!(fast > 2 * 65536 * 99 / 100, "fast path took {fast} of {}", 2 * 65536);
    }

    #[test]
    fn random_values_match() {
        let mut rng = Rng(0x9e37_79b9_7f4a_7c15);
        let mut fast = 0;
        let count = 200_000;
        for _ in 0..count {
            // Times up to about 23 days of uptime, and accelerations.
            if check(rng.within(2e6)) {
                fast += 1;
            }
            if check(rng.within(2e5)) {
                fast += 1;
            }
            check(rng.within(1.0));
            check(rng.within(1e-5));
            // Either side of 2^33, where the exact path starts to leave values as they are.
            check(rng.within(2e10));
            // Any finite double.
            let any = f64::from_bits(rng.next_u64());
            if any.is_finite() {
                check(any);
            }
        }
        assert!(fast > 2 * count * 99 / 100, "fast path took {fast} of {}", 2 * count);
    }

    #[test]
    fn values_near_ties_match() {
        let mut rng = Rng(0x0123_4567_89ab_cdef);
        for _ in 0..100_000 {
            // A half millionth, as near as a double gets, and its neighbours.
            let millionths = (rng.next_u64() % 4_000_000_000_000) as f64 - 2e12;
            let near = (millionths + 0.5) / 1e6;
            for x in [near, up(near), down(near), up(up(near)), down(down(near))] {
                check(x);
            }
        }
    }

    #[test]
    fn klippy_times_match() {
        // Sample times as the decoder makes them, 1600 Hz from a large time base.
        let mut rng = Rng(42);
        for _ in 0..1000 {
            let time_base = rng.within(1e6).abs() + 1e5;
            let chip_base = (rng.next_u64() % 1_000_000_000) as f64 + 0.25;
            let inv_freq = 1.0 / (1600.0 + rng.within(5.0));
            let seq = (rng.next_u64() % 100_000_000) as i64;
            let msg_cdiff = (seq * 8) as f64 - chip_base;
            for i in 0..8 {
                check(time_base + (msg_cdiff + f64::from(i)) * inv_freq);
            }
        }
    }
}
