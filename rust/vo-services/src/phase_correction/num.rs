// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! Python's and numpy's number handling where the analysis depends on it: `round`, `%g`, complex division, medians.

use rustfft::num_complex::Complex64;

pub type C = Complex64;

/// Python's `round(x, digits)`: the correctly rounded decimal, ties to even on the exact value.
pub fn pyround(x: f64, digits: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.digits$}").parse().unwrap_or(x)
}

/// `round(x, digits)` of a numpy float, which numpy does as `rint(x * 10**digits) / 10**digits`.
pub fn npround(x: f64, digits: i32) -> f64 {
    let scale = 10f64.powi(digits);
    (x * scale).round_ties_even() / scale
}

/// Python's `round(x)` to a whole number, ties to even.
pub fn round_even(x: f64) -> f64 {
    let r = x.round();
    if (x - x.trunc()).abs() == 0.5 {
        2.0 * (x / 2.0).round()
    } else {
        r
    }
}

/// A float to `significant` digits, as `float("%.<n>g" % x)`.
pub fn significant(x: f64, significant: usize) -> f64 {
    if !x.is_finite() || x == 0.0 {
        return x;
    }
    let precision = significant.saturating_sub(1);
    format!("{x:.precision$e}").parse().unwrap_or(x)
}

/// Python's `"%g" % x`.
pub fn fmt_g(x: f64) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf".into() } else { "-inf".into() };
    }
    if x == 0.0 {
        return if x.is_sign_negative() { "-0".into() } else { "0".into() };
    }
    let sci = format!("{x:.5e}");
    let (mantissa, exponent) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exponent: i32 = exponent.parse().unwrap_or(0);
    if !(-4..6).contains(&exponent) {
        let mantissa = strip_zeros(mantissa);
        let sign = if exponent < 0 { '-' } else { '+' };
        format!("{mantissa}e{sign}{:02}", exponent.abs())
    } else {
        let decimals = (5 - exponent) as usize;
        strip_zeros(&format!("{x:.decimals$}")).to_string()
    }
}

fn strip_zeros(text: &str) -> &str {
    if text.contains('.') {
        text.trim_end_matches('0').trim_end_matches('.')
    } else {
        text
    }
}

/// Python's `"%+.0f%%" % (100 * x)`, or n/a.
pub fn pct(x: Option<f64>) -> String {
    match x {
        Some(x) => format!("{:+.0}%", 100.0 * x),
        None => "n/a".into(),
    }
}

/// Complex division as CPython divides (Smith's method), so a quotient's last bits follow upstream's.
pub fn cdiv(a: C, b: C) -> C {
    let (abs_r, abs_i) = (b.re.abs(), b.im.abs());
    if abs_r >= abs_i {
        if abs_r == 0.0 {
            return C::new(f64::NAN, f64::NAN);
        }
        let ratio = b.im / b.re;
        let denom = b.re + b.im * ratio;
        C::new((a.re + a.im * ratio) / denom, (a.im - a.re * ratio) / denom)
    } else {
        let ratio = b.re / b.im;
        let denom = b.re * ratio + b.im;
        C::new((a.re * ratio + a.im) / denom, (a.im * ratio - a.re) / denom)
    }
}

/// `cmath.phase`.
pub fn phase(c: C) -> f64 {
    c.im.atan2(c.re)
}

/// `cmath.rect`.
#[cfg(test)]
pub fn rect(r: f64, phi: f64) -> C {
    C::new(r * phi.cos(), r * phi.sin())
}

/// numpy's median: the middle value, or the mean of the middle two.
pub fn median(values: &[f64]) -> f64 {
    let mut v = values.to_vec();
    v.sort_by(f64::total_cmp);
    let n = v.len();
    if n == 0 {
        return f64::NAN;
    }
    if n % 2 == 1 {
        v[n / 2]
    } else {
        (v[n / 2 - 1] + v[n / 2]) / 2.0
    }
}

/// A sum with Neumaier's compensation, close to numpy's pairwise sum.
pub fn sum(values: impl IntoIterator<Item = f64>) -> f64 {
    let (mut s, mut c) = (0.0f64, 0.0f64);
    for x in values {
        let t = s + x;
        if s.abs() >= x.abs() {
            c += (s - t) + x;
        } else {
            c += (x - t) + s;
        }
        s = t;
    }
    s + c
}

pub fn mean(values: &[f64]) -> f64 {
    sum(values.iter().copied()) / values.len() as f64
}

pub fn csum(values: impl IntoIterator<Item = C>) -> C {
    let (mut re, mut im) = (Vec::new(), Vec::new());
    for v in values {
        re.push(v.re);
        im.push(v.im);
    }
    C::new(sum(re), sum(im))
}

/// splitmix64, the generator the reference script and the tests share, and the verification's random order.
#[derive(Debug, Clone)]
pub struct SplitMix(pub u64);

impl SplitMix {
    pub fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    /// [0, 1)
    pub fn uniform(&mut self) -> f64 {
        (self.next_u64() >> 11) as f64 * (1.0 / 9007199254740992.0)
    }

    /// Unit variance, uniform on [-√3, √3].
    #[cfg(test)]
    pub fn noise(&mut self) -> f64 {
        (2.0 * self.uniform() - 1.0) * 3f64.sqrt()
    }

    /// A Fisher–Yates shuffle.
    pub fn shuffle<T>(&mut self, items: &mut [T]) {
        for i in (1..items.len()).rev() {
            let j = (self.next_u64() % (i as u64 + 1)) as usize;
            items.swap(i, j);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_as_python_does() {
        assert_eq!(fmt_g(19.5), "19.5");
        assert_eq!(fmt_g(273.0), "273");
        assert_eq!(fmt_g(0.00001), "1e-05");
        assert_eq!(fmt_g(1234567.0), "1.23457e+06");
        assert_eq!(fmt_g(146.2), "146.2");
        assert_eq!(pyround(29.25, 1), 29.2);
        assert_eq!(pyround(2.675, 2), 2.67);
        assert_eq!(round_even(2.5), 2.0);
        assert_eq!(round_even(-1.5), -2.0);
        assert_eq!(round_even(0.4), 0.0);
        assert_eq!(pct(Some(-0.894)), "-89%");
        assert_eq!(significant(0.123456789123, 9), 0.123456789);
    }

    #[test]
    fn divides_as_python_does() {
        let q = cdiv(C::new(1.0, 2.0), C::new(3.0, -4.0));
        assert!((q - C::new(-0.2, 0.4)).norm() < 1e-15);
        assert_eq!(median(&[4.0, 1.0, 3.0, 2.0]), 2.5);
    }
}
