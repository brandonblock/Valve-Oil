//! Klipper v0.14's input shapers (`shaper_defs.py`, with `mathutil`'s pseudo-inverse) and their fitting
//! (`shaper_calibrate.py`: `fit_shaper`, `find_best_shaper`), as Shake&Tune calls them.

use std::f64::consts::PI;
use std::sync::OnceLock;

use super::dsp::{arange, interp};

pub const SHAPER_VIBRATION_REDUCTION: f64 = 20.;
pub const DEFAULT_DAMPING_RATIO: f64 = 0.1;
const MAX_FREQ: f64 = 200.;
pub const MAX_SHAPER_FREQ: f64 = 150.;
const TEST_DAMPING_RATIOS: [f64; 3] = [0.075, 0.1, 0.15];
pub const AUTOTUNE_SHAPERS: [&str; 5] = ["zv", "mzv", "ei", "2hump_ei", "3hump_ei"];

/// (amplitudes, times)
pub type Shaper = (Vec<f64>, Vec<f64>);

fn min_freq(name: &str) -> f64 {
    match name {
        "zv" => 21.,
        "mzv" => 23.,
        "zvd" | "ei" => 29.,
        "2hump_ei" => 39.,
        _ => 48.,
    }
}

/// The damping ratio a shaper's formulas hold up to, exclusive (`max_damping_ratio` in Klipper's `shaper_defs.py`).
pub fn max_damping(name: &str) -> f64 {
    match name {
        "ei" | "zvd" => 0.4,
        "2hump_ei" => 0.3,
        "3hump_ei" => 0.2,
        _ => 0.99,
    }
}

// ---------------------------------------------------------------------------------------------------- mathutil
fn mat_transp(a: &[Vec<f64>]) -> Vec<Vec<f64>> {
    (0..a[0].len()).map(|i| a.iter().map(|row| row[i]).collect()).collect()
}

fn dot(a: &[f64], b: &[f64]) -> f64 {
    let mut s = 0.;
    for (x, y) in a.iter().zip(b) {
        s += x * y;
    }
    s
}

/// `mat_mul_transp(a)`: a × aᵀ
fn mat_mul_transp(a: &[Vec<f64>]) -> Vec<Vec<f64>> {
    let n = a.len();
    let mut res = vec![vec![0.; n]; n];
    for i in 0..n {
        for j in 0..=i {
            let v = dot(&a[i], &a[j]);
            res[i][j] = v;
            res[j][i] = v;
        }
    }
    res
}

fn gaussian_solve(a: &[Vec<f64>], rhs: &[Vec<f64>]) -> Option<Vec<Vec<f64>>> {
    let mut res: Vec<Vec<f64>> = rhs.to_vec();
    let mut m: Vec<Vec<f64>> = a.to_vec();
    let rows = m.len();
    for i in (0..rows).rev() {
        let mut j = 0;
        for k in 0..=i {
            if m[k][i].abs() > m[j][i].abs() {
                j = k;
            }
        }
        if i != j {
            m.swap(i, j);
            res.swap(i, j);
        }
        if m[i][i].abs() < 1e-10 {
            return None;
        }
        let recipr = 1. / m[i][i];
        m[i] = m[i][..i].iter().map(|v| v * recipr).collect();
        res[i] = res[i].iter().map(|v| v * recipr).collect();
        for j in 0..i {
            let c = m[j][i];
            let mi = m[i].clone();
            m[j] = m[j].iter().zip(&mi).map(|(a, b)| a - c * b).collect();
            let ri = res[i].clone();
            res[j] = res[j].iter().zip(&ri).map(|(a, b)| a - c * b).collect();
        }
    }
    let mut rest = mat_transp(&res);
    for r in rest.iter_mut() {
        for i in 1..rows {
            let s = dot(&m[i], &r[..i]);
            r[i] -= s;
        }
    }
    Some(mat_transp(&rest))
}

fn pseudo_inverse(m: &[Vec<f64>]) -> Option<Vec<Vec<f64>>> {
    let mt = mat_transp(m);
    let mtm = mat_mul_transp(&mt);
    gaussian_solve(&mtm, &mt)
}

// -------------------------------------------------------------------------------------------------- shaper_defs
fn zv(freq: f64, damping: f64) -> Shaper {
    let df = (1. - damping * damping).sqrt();
    let k = (-damping * PI / df).exp();
    let t_d = 1. / (freq * df);
    (vec![1., k], vec![0., 0.5 * t_d])
}

fn zvd(freq: f64, damping: f64) -> Shaper {
    let df = (1. - damping * damping).sqrt();
    let k = (-damping * PI / df).exp();
    let t_d = 1. / (freq * df);
    (vec![1., 2. * k, k * k], vec![0., 0.5 * t_d, t_d])
}

fn mzv_coeffs(n: usize, t: f64) -> Option<Shaper> {
    let nf = n as f64;
    if n < 3 || nf <= 2. * t + 1. + 1e-7 {
        return None;
    }
    let tau = t * (nf - 2.) / (nf - 2. * t - 1.);
    let times: Vec<f64> = (0..n).map(|i| i as f64 * t / (nf - 1.)).collect();
    let mut m = vec![vec![1.; n]];
    let mut f = vec![1.];
    for i in 0..n - 1 {
        let w: Vec<f64> = times.iter().map(|tj| 2. * PI * (1. + i as f64 / tau) * tj).collect();
        m.push(w.iter().map(|v| v.cos()).collect());
        m.push(w.iter().map(|v| v.sin()).collect());
        f.push(0.);
        f.push(0.);
    }
    let m_inv = pseudo_inverse(&m)?;
    // mat_mat_mul([F], mat_transp(M_inv))[0]
    let a: Vec<f64> = m_inv.iter().map(|row| dot(&f, row)).collect();
    if a.iter().any(|&v| v < -0.00001) {
        return None;
    }
    Some((a, times))
}

fn mzv(freq: f64, damping: f64) -> Option<Shaper> {
    // The search asks for every frequency, and the coefficients are the same for all of them
    static COEFFS: OnceLock<Option<Shaper>> = OnceLock::new();
    let n = 3;
    let t = 0.75;
    let (mut a, mut times) = COEFFS.get_or_init(|| mzv_coeffs(n, t)).clone()?;
    let df = (1. - damping * damping).sqrt();
    let k = (-2. * t * damping * PI / ((n as f64 - 1.) * df)).exp();
    let t_d = 1. / (freq * df);
    let mut kp = k;
    for i in 1..n {
        times[i] *= t_d;
        a[i] *= kp;
        kp *= k;
    }
    Some((a, times))
}

fn ei(freq: f64, damping: f64) -> Shaper {
    let v_tol = 1. / SHAPER_VIBRATION_REDUCTION;
    let df = (1. - damping * damping).sqrt();
    let t_d = 1. / (freq * df);
    let dr = damping;
    let a1 = (0.24968 + 0.24961 * v_tol) + ((0.80008 + 1.23328 * v_tol) + (0.49599 + 3.17316 * v_tol) * dr) * dr;
    let a3 = (0.25149 + 0.21474 * v_tol) + ((-0.83249 + 1.41498 * v_tol) + (0.85181 - 4.90094 * v_tol) * dr) * dr;
    let a2 = 1. - a1 - a3;
    let t2 = 0.4999
        + (((0.46159 + 8.57843 * v_tol) * v_tol)
            + (((4.26169 - 108.644 * v_tol) * v_tol) + ((1.75601 + 336.989 * v_tol) * v_tol) * dr) * dr)
            * dr;
    (vec![a1, a2, a3], vec![0., t2 * t_d, t_d])
}

fn from_expansion(freq: f64, damping: f64, t: &[[f64; 4]], a: &[[f64; 4]]) -> Shaper {
    let tau = 1. / freq;
    let mut times = Vec::new();
    let mut amps = Vec::new();
    for i in 0..a.len() {
        let k = 4;
        let mut u = t[i][k - 1];
        let mut v = a[i][k - 1];
        for j in 0..k - 1 {
            u = u * damping + t[i][k - j - 2];
            v = v * damping + a[i][k - j - 2];
        }
        times.push(u * tau);
        amps.push(v);
    }
    (amps, times)
}

fn hump2_ei(freq: f64, damping: f64) -> Shaper {
    let t = [
        [0., 0., 0., 0.],
        [0.49890, 0.16270, -0.54262, 6.16180],
        [0.99748, 0.18382, -1.58270, 8.17120],
        [1.49920, -0.09297, -0.28338, 1.85710],
    ];
    let a = [
        [0.16054, 0.76699, 2.26560, -1.22750],
        [0.33911, 0.45081, -2.58080, 1.73650],
        [0.34089, -0.61533, -0.68765, 0.42261],
        [0.15997, -0.60246, 1.00280, -0.93145],
    ];
    from_expansion(freq, damping, &t, &a)
}

fn hump3_ei(freq: f64, damping: f64) -> Shaper {
    let t = [
        [0., 0., 0., 0.],
        [0.49974, 0.23834, 0.44559, 12.4720],
        [0.99849, 0.29808, -2.36460, 23.3990],
        [1.49870, 0.10306, -2.01390, 17.0320],
        [1.99960, -0.28231, 0.61536, 5.40450],
    ];
    let a = [
        [0.11275, 0.76632, 3.29160, -1.44380],
        [0.23698, 0.61164, -2.57850, 4.85220],
        [0.30008, -0.19062, -2.14560, 0.13744],
        [0.23775, -0.73297, 0.46885, -2.08650],
        [0.11244, -0.45439, 0.96382, -1.46000],
    ];
    from_expansion(freq, damping, &t, &a)
}

pub fn init_shaper(name: &str, freq: f64, damping: f64) -> Option<Shaper> {
    match name {
        "zv" => Some(zv(freq, damping)),
        "mzv" => mzv(freq, damping),
        "zvd" => Some(zvd(freq, damping)),
        "ei" => Some(ei(freq, damping)),
        "2hump_ei" => Some(hump2_ei(freq, damping)),
        "3hump_ei" => Some(hump3_ei(freq, damping)),
        _ => None,
    }
}

// ---------------------------------------------------------------------------------------------- shaper_calibrate
/// `_estimate_shaper`: the shaper's response at a frequency, as a function of it. Every shaper's first pulse is at 0,
/// where the sine is 0 and the cosine 1, and its last has nothing left to decay.
fn estimate_shaper(shaper: &Shaper, damping_ratio: f64) -> impl Fn(f64) -> f64 + '_ {
    let (a, t) = shaper;
    let inv_d = 1. / a.iter().sum::<f64>();
    let end = t.len() - 1;
    let last = t[end];
    let df = (1. - damping_ratio * damping_ratio).sqrt();
    move |f| {
        let omega = 2. * PI * f;
        let damping = damping_ratio * omega;
        let omega_d = omega * df;
        let mut s = 0.;
        let mut c = a[0] * (-damping * last).exp();
        for i in 1..=end {
            let w = if i == end {
                a[i]
            } else {
                a[i] * (-damping * (last - t[i])).exp()
            };
            s += w * (omega_d * t[i]).sin();
            c += w * (omega_d * t[i]).cos();
        }
        (s * s + c * c).sqrt() * inv_d
    }
}

/// What `estimate_remaining_vibrations` reads of a spectrum, the same for every shaper.
struct Target {
    threshold: f64,
    all: f64,
    /// (frequency, power) of the bins above the threshold. No shaper raises a bin, so the others never count.
    bins: Vec<(f64, f64)>,
}

impl Target {
    fn new(freqs: &[f64], psd: &[f64]) -> Target {
        let threshold = psd.iter().copied().fold(f64::NEG_INFINITY, f64::max) / SHAPER_VIBRATION_REDUCTION;
        // A response can round to a hair over 1, so a bin that close under the threshold is kept
        let floor = threshold * (1. - 1e-9);
        Target {
            threshold,
            all: psd.iter().map(|p| (p - threshold).max(0.)).sum(),
            bins: freqs
                .iter()
                .copied()
                .zip(psd.iter().copied())
                .filter(|b| b.1 > floor)
                .collect(),
        }
    }

    fn remaining_vibrations(&self, shaper: &Shaper, damping_ratio: f64) -> f64 {
        let response = estimate_shaper(shaper, damping_ratio);
        let remaining: f64 = self
            .bins
            .iter()
            .map(|&(f, p)| (response(f) * p - self.threshold).max(0.))
            .sum();
        remaining / self.all
    }
}

pub fn shaper_smoothing(shaper: &Shaper, accel: f64, scv: f64) -> f64 {
    let half_accel = accel * 0.5;
    let (a, t) = shaper;
    let inv_d = 1. / a.iter().sum::<f64>();
    let n = t.len();
    let ts = (0..n).fold(0., |s, i| s + a[i] * t[i]) * inv_d;
    let mut offset_90 = 0.;
    let mut offset_180 = 0.;
    for i in 0..n {
        if t[i] >= ts {
            offset_90 += a[i] * (scv + half_accel * (t[i] - ts)) * (t[i] - ts);
        }
        offset_180 += a[i] * half_accel * (t[i] - ts).powi(2);
    }
    offset_90 *= inv_d * 2f64.sqrt();
    offset_180 *= inv_d;
    offset_90.max(offset_180)
}

fn bisect(func: impl Fn(f64) -> bool) -> f64 {
    let mut left = 1.;
    let mut right = 1.;
    if !func(1e-9) {
        return 0.;
    }
    while !func(left) {
        right = left;
        left *= 0.5;
    }
    if right == left {
        while func(right) {
            right *= 2.;
        }
    }
    while right - left > 1e-8 {
        let middle = (left + right) * 0.5;
        if func(middle) {
            left = middle;
        } else {
            right = middle;
        }
    }
    left
}

pub fn find_shaper_max_accel(shaper: &Shaper, scv: f64) -> f64 {
    bisect(|accel| shaper_smoothing(shaper, accel, scv) <= 0.12)
}

/// Klipper's `CalibrationResult`, whose `vals` and `max_accel` are worked out when asked for, as the search tries
/// thousands of shapers and only the best of each type is shown.
#[derive(Debug, Clone)]
pub struct Fitted {
    pub name: &'static str,
    pub freq: f64,
    pub vibrs: f64,
    pub smoothing: f64,
    pub score: f64,
    shaper: Shaper,
    /// Klipper's shaper_freq_bins: arange(min_freq, max_freq, 0.2)
    grid: (f64, f64),
}

impl Fitted {
    pub fn max_accel(&self, scv: f64) -> f64 {
        find_shaper_max_accel(&self.shaper, scv)
    }

    /// Klipper's `vals`, the shaper's worst response over the test damping ratios, from the spectrum's `freq_bins` onto
    /// its own frequencies, interpolated onto `freqs` as Shake&Tune does.
    pub fn vals_on(&self, freq_bins: &[f64], freqs: &[f64]) -> Vec<f64> {
        let bins = &freq_bins[..up_to(freq_bins, self.grid.1)];
        let mut response = vec![0.; bins.len()];
        for dr in TEST_DAMPING_RATIOS {
            let estimate = estimate_shaper(&self.shaper, dr);
            for (r, &f) in response.iter_mut().zip(bins) {
                *r = f64::max(*r, estimate(f));
            }
        }
        let grid = arange(self.grid.0, self.grid.1, 0.2);
        let vals: Vec<f64> = interp(&grid, bins, &response).into_iter().map(|v| v.max(0.)).collect();
        interp(freqs, &grid, &vals)
    }
}

/// How many of the ascending `freqs` are at most `max_freq`.
fn up_to(freqs: &[f64], max_freq: f64) -> usize {
    freqs.iter().take_while(|&&f| f <= max_freq).count()
}

/// (the selected fit, every fit tried), or None when none could be made.
#[allow(clippy::too_many_arguments)]
fn fit_shaper(
    name: &'static str,
    freq_bins: &[f64],
    psd_sum: &[f64],
    damping_ratio: f64,
    scv: f64,
    max_smoothing: Option<f64>,
    max_freq: Option<f64>,
    freq_end: f64,
) -> Option<(Fitted, Vec<Fitted>)> {
    let damping_ratio = if damping_ratio != 0. {
        damping_ratio
    } else {
        DEFAULT_DAMPING_RATIO
    };
    let freq_start = min_freq(name).min(freq_end - 1e-7);
    let test_freqs = arange(freq_start, freq_end, 0.2);
    let test_max = test_freqs.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let max_freq = max_freq.filter(|&f| f != 0.).unwrap_or(MAX_FREQ).max(test_max);
    let min_freq_all = max_freq.min(freq_bins.iter().copied().fold(f64::INFINITY, f64::min));
    let keep = up_to(freq_bins, max_freq);
    let target = Target::new(&freq_bins[..keep], &psd_sum[..keep]);

    let mut best: Option<usize> = None;
    let mut results: Vec<Fitted> = Vec::new();
    for &test_freq in test_freqs.iter().rev() {
        let mut shaper_vibrations = 0.;
        let Some(shaper) = init_shaper(name, test_freq, damping_ratio) else {
            continue;
        };
        let smoothing = shaper_smoothing(&shaper, 5000., scv);
        if let (Some(max_s), Some(b)) = (max_smoothing.filter(|&m| m != 0.), best) {
            if smoothing > max_s {
                return Some((results[b].clone(), results));
            }
        }
        for dr in TEST_DAMPING_RATIOS {
            let vibrations = target.remaining_vibrations(&shaper, dr);
            if vibrations > shaper_vibrations {
                shaper_vibrations = vibrations;
            }
        }
        let score = smoothing * (shaper_vibrations.powf(1.5) + shaper_vibrations * 0.2 + 0.01);
        results.push(Fitted {
            name,
            freq: test_freq,
            vibrs: shaper_vibrations,
            smoothing,
            score,
            shaper,
            grid: (min_freq_all, max_freq),
        });
        let last = results.len() - 1;
        if best.is_none_or(|b| results[b].vibrs > results[last].vibrs) {
            best = Some(last);
        }
    }
    let b = best?;
    let best_res = &results[b];
    let mut selected = b;
    for (i, res) in results.iter().enumerate().rev() {
        if res.vibrs < best_res.vibrs * 1.1 + 0.0005 && res.score < results[selected].score {
            selected = i;
        }
    }
    Some((results[selected].clone(), results))
}

/// The top of the frequencies a shaper search tries: those below `freq_end` in 0.2 Hz steps from the shaper's lowest.
pub fn top_test_freq(name: &str, freq_end: f64) -> f64 {
    let freq_start = min_freq(name).min(freq_end - 1e-7);
    arange(freq_start, freq_end, 0.2).last().copied().unwrap_or(freq_start)
}

/// Klipper's `find_best_shaper` over `shapers`, trying frequencies below `freq_end` (Klipper's `shaper_freqs` end):
/// (the recommended shaper, the best fit of each shaper type).
#[allow(clippy::too_many_arguments)]
pub fn find_best_shaper(
    shapers: &[&'static str],
    freq_bins: &[f64],
    psd_sum: &[f64],
    damping_ratio: f64,
    scv: f64,
    max_smoothing: Option<f64>,
    max_freq: Option<f64>,
    freq_end: f64,
) -> Option<(Fitted, Vec<Fitted>)> {
    let mut best: Option<Fitted> = None;
    let mut all = Vec::new();
    for &name in shapers {
        let Some((mut shaper, results)) = fit_shaper(
            name,
            freq_bins,
            psd_sum,
            damping_ratio,
            scv,
            max_smoothing,
            max_freq,
            freq_end,
        ) else {
            continue;
        };
        let take = match &best {
            None => true,
            Some(b) => {
                shaper.score * 1.2 < b.score || (shaper.score * 1.05 < b.score && shaper.smoothing * 1.1 < b.smoothing)
            }
        };
        if take {
            best = Some(shaper.clone());
        }
        for s in results.iter().rev() {
            let b = best.as_ref().unwrap();
            if s.vibrs < b.vibrs && s.smoothing < b.smoothing {
                best = Some(s.clone());
                shaper = s.clone();
            }
        }
        all.push(shaper);
    }
    let mut best = best?;
    if best.name == "zv" {
        if let Some(t) = all.iter().find(|t| t.name != "zv" && t.vibrs * 1.1 < best.vibrs) {
            best = t.clone();
        }
    }
    Some((best, all))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shapers_match_klipper() {
        // Values from Klipper's shaper_defs at 50 Hz and damping 0.1
        let (a, t) = mzv(50., 0.1).unwrap();
        assert!(a.len() == 3 && (t[2] - 0.75 / (50. * (1. - 0.01f64).sqrt())).abs() < 1e-12);
        assert!(a.iter().all(|&v| v > 0.));
        let (a, _) = ei(50., 0.1);
        assert!((a.iter().sum::<f64>() - 1.).abs() < 1e-12);
        assert_eq!(hump3_ei(50., 0.).0.len(), 5);
    }

    #[test]
    fn no_shaper_raises_a_frequency() {
        // The search skips the bins that count only if a shaper amplified them
        for name in AUTOTUNE_SHAPERS {
            for damping in (0..40).map(|i| i as f64 * 0.01).filter(|&d| d < max_damping(name)) {
                let shaper = init_shaper(name, 50., damping).unwrap();
                assert!(shaper.0.iter().all(|&a| a >= 0.), "{name} at {damping}: {shaper:?}");
                for dr in TEST_DAMPING_RATIOS {
                    let response = estimate_shaper(&shaper, dr);
                    let highest = (0..2000).map(|i| response(i as f64 * 0.2)).fold(0., f64::max);
                    assert!(highest <= 1. + 1e-12, "{name} at {damping}: {highest}");
                }
            }
        }
    }

    #[test]
    fn max_accel_bisects_the_smoothing() {
        let shaper = zv(40., 0.1);
        let accel = find_shaper_max_accel(&shaper, 5.);
        assert!((shaper_smoothing(&shaper, accel, 5.) - 0.12).abs() < 1e-6);
    }
}
