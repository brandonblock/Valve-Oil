//! numpy's arithmetic as the analysis uses it, and the power spectra: Klipper's `ShaperCalibrate._psd` and
//! `calc_freq_response`, and Shake&Tune's `compute_spectrogram`.

use std::sync::Arc;

use rustfft::num_complex::Complex;
use rustfft::{Fft, FftPlanner};

use super::capture::Samples;

/// `int(v).bit_length()`
pub fn bit_length(v: f64) -> u32 {
    let v = v.trunc() as i64;
    64 - v.unsigned_abs().leading_zeros()
}

/// `np.i0`, as a power series.
pub fn bessel_i0(x: f64) -> f64 {
    let q = x * x / 4.;
    let mut term = 1.0;
    let mut sum = 1.0;
    let mut k = 1.0;
    loop {
        term *= q / (k * k);
        sum += term;
        if term < sum * 1e-17 {
            return sum;
        }
        k += 1.;
    }
}

/// `np.kaiser(m, beta)`
pub fn kaiser(m: usize, beta: f64) -> Vec<f64> {
    if m == 1 {
        return vec![1.];
    }
    let alpha = (m as f64 - 1.) / 2.0;
    let denominator = bessel_i0(beta);
    (0..m)
        .map(|n| {
            let r = (n as f64 - alpha) / alpha;
            bessel_i0(beta * (1. - r * r).max(0.).sqrt()) / denominator
        })
        .collect()
}

/// `np.fft.rfftfreq(n, d)`
pub fn rfftfreq(n: usize, d: f64) -> Vec<f64> {
    let val = 1.0 / (n as f64 * d);
    (0..n / 2 + 1).map(|k| k as f64 * val).collect()
}

/// `np.arange(start, stop, step)`
pub fn arange(start: f64, stop: f64, step: f64) -> Vec<f64> {
    let n = ((stop - start) / step).ceil();
    if n.is_nan() || n <= 0. {
        return Vec::new();
    }
    (0..n as usize).map(|i| start + i as f64 * step).collect()
}

/// `np.linspace(start, stop, num)`
pub fn linspace(start: f64, stop: f64, num: usize) -> Vec<f64> {
    if num == 0 {
        return Vec::new();
    }
    if num == 1 {
        return vec![start];
    }
    let step = (stop - start) / (num - 1) as f64;
    let mut out: Vec<f64> = (0..num).map(|i| i as f64 * step + start).collect();
    out[num - 1] = stop;
    out
}

/// `np.interp(x, xp, fp)`, clamped at both ends.
pub fn interp(x: &[f64], xp: &[f64], fp: &[f64]) -> Vec<f64> {
    x.iter().map(|&v| interp_one(v, xp, fp)).collect()
}

pub fn interp_one(x: f64, xp: &[f64], fp: &[f64]) -> f64 {
    let n = xp.len();
    if n == 0 {
        return f64::NAN;
    }
    if x.is_nan() {
        return x;
    }
    if x <= xp[0] {
        return fp[0];
    }
    if x >= xp[n - 1] {
        return fp[n - 1];
    }
    // xp[j] <= x < xp[j + 1]
    let j = xp.partition_point(|&p| p <= x) - 1;
    if xp[j] == x {
        return fp[j];
    }
    let slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
    let result = slope * (x - xp[j]) + fp[j];
    if result.is_nan() {
        let r2 = slope * (x - xp[j + 1]) + fp[j + 1];
        if r2.is_nan() && fp[j] == fp[j + 1] {
            return fp[j];
        }
        return r2;
    }
    result
}

/// `np.trapz(y, x)`
pub fn trapz(y: &[f64], x: &[f64]) -> f64 {
    (1..y.len()).map(|i| (x[i] - x[i - 1]) * (y[i] + y[i - 1]) / 2.0).sum()
}

/// `np.trapz(y)`
pub fn trapz_unit(y: &[f64]) -> f64 {
    (1..y.len()).map(|i| (y[i] + y[i - 1]) / 2.0).sum()
}

pub enum Mode {
    Same,
    Valid,
}

/// `np.convolve(a, v, mode)`
pub fn convolve(a: &[f64], v: &[f64], mode: Mode) -> Vec<f64> {
    let (a, v) = if v.len() > a.len() { (v, a) } else { (a, v) };
    let (n, m) = (a.len(), v.len());
    if m == 0 {
        return Vec::new();
    }
    let full_at = |k: usize| -> f64 {
        // sum over i of a[i] * v[k - i]
        let lo = k.saturating_sub(m - 1);
        let hi = k.min(n - 1);
        let mut s = 0.;
        for i in lo..=hi {
            s += a[i] * v[k - i];
        }
        s
    };
    match mode {
        Mode::Same => {
            let start = (m - 1) / 2;
            (start..start + n).map(full_at).collect()
        }
        Mode::Valid => (m - 1..n).map(full_at).collect(),
    }
}

pub fn sum(a: &[f64]) -> f64 {
    a.iter().sum()
}

pub fn mean(a: &[f64]) -> f64 {
    sum(a) / a.len() as f64
}

/// `np.var(a)`
pub fn var(a: &[f64]) -> f64 {
    let m = mean(a);
    a.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / a.len() as f64
}

pub fn std(a: &[f64]) -> f64 {
    var(a).sqrt()
}

pub fn max(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}

pub fn min(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::INFINITY, f64::min)
}

/// `np.argmax(a)`: the first maximum
pub fn argmax(a: &[f64]) -> usize {
    let mut best = 0;
    for (i, &v) in a.iter().enumerate() {
        if v > a[best] {
            best = i;
        }
    }
    best
}

/// `np.percentile(a, q)` with linear interpolation
pub fn percentile(a: &[f64], q: f64) -> f64 {
    let mut s = a.to_vec();
    s.sort_by(f64::total_cmp);
    let n = s.len();
    if n == 0 {
        return f64::NAN;
    }
    let pos = q / 100. * (n - 1) as f64;
    let lo = pos.floor() as usize;
    let hi = (lo + 1).min(n - 1);
    let frac = pos - lo as f64;
    // numpy's _lerp
    let d = s[hi] - s[lo];
    let lerp = s[lo] + d * frac;
    if frac >= 0.5 {
        s[hi] - d * (1. - frac)
    } else {
        lerp
    }
}

pub fn median(a: &[f64]) -> f64 {
    let mut s = a.to_vec();
    s.sort_by(f64::total_cmp);
    let n = s.len();
    if n == 0 {
        return f64::NAN;
    }
    if n % 2 == 1 {
        s[n / 2]
    } else {
        (s[n / 2 - 1] + s[n / 2]) / 2.
    }
}

/// `np.corrcoef(a, b)[0, 1]`
pub fn corrcoef(a: &[f64], b: &[f64]) -> f64 {
    let (ma, mb) = (mean(a), mean(b));
    let n = a.len() as f64;
    let mut cab = 0.;
    let mut caa = 0.;
    let mut cbb = 0.;
    for (x, y) in a.iter().zip(b) {
        cab += (x - ma) * (y - mb);
        caa += (x - ma) * (x - ma);
        cbb += (y - mb) * (y - mb);
    }
    let (cab, caa, cbb) = (cab / (n - 1.), caa / (n - 1.), cbb / (n - 1.));
    let r = cab / caa.sqrt() / cbb.sqrt();
    r.clamp(-1., 1.)
}

/// `np.searchsorted(a, v, side='left')`
pub fn searchsorted_left(a: &[f64], v: f64) -> usize {
    a.partition_point(|&x| x < v)
}

/// Real FFTs of one length, giving |X_k|² for k in 0..=n/2.
pub struct PowerFft {
    n: usize,
    fft: Arc<dyn Fft<f64>>,
    buffer: Vec<Complex<f64>>,
    scratch: Vec<Complex<f64>>,
}

impl PowerFft {
    pub fn new(n: usize) -> PowerFft {
        let fft = FftPlanner::new().plan_fft_forward(n);
        let scratch = vec![Complex::new(0., 0.); fft.get_inplace_scratch_len()];
        PowerFft {
            n,
            fft,
            buffer: vec![Complex::new(0., 0.); n],
            scratch,
        }
    }

    pub fn power(&mut self, input: &[f64], out: &mut [f64]) {
        for (b, &v) in self.buffer.iter_mut().zip(input) {
            *b = Complex::new(v, 0.);
        }
        self.fft.process_with_scratch(&mut self.buffer, &mut self.scratch);
        for (o, c) in out.iter_mut().zip(&self.buffer[..self.n / 2 + 1]) {
            *o = c.re * c.re + c.im * c.im;
        }
    }
}

/// Klipper's `ShaperCalibrate._psd`: Welch's method with a Kaiser window (β 6), half-overlapping windows with their
/// mean removed. Returns (freqs, psd).
pub fn psd(x: &[f64], fs: f64, nfft: usize) -> (Vec<f64>, Vec<f64>) {
    let (total, n_windows) = welch_sum(x, fs, nfft);
    let psd = total.iter().map(|v| v / n_windows as f64).collect();
    (rfftfreq(nfft, 1. / fs), psd)
}

/// The sum of `psd`'s windows over `x`, and how many there are.
fn welch_sum(x: &[f64], fs: f64, nfft: usize) -> (Vec<f64>, usize) {
    let window = kaiser(nfft, 6.);
    let scale = 1.0 / window.iter().map(|w| w * w).sum::<f64>();
    let overlap = nfft / 2;
    let step = nfft - overlap;
    let n_windows = if x.len() >= overlap {
        (x.len() - overlap) / step
    } else {
        0
    };
    let bins = nfft / 2 + 1;
    let mut fft = PowerFft::new(nfft);
    let mut total = vec![0.; bins];
    let mut segment = vec![0.; nfft];
    let mut power = vec![0.; bins];
    let factor = scale / fs;
    for w in 0..n_windows {
        let start = w * step;
        let part = &x[start..start + nfft];
        let m = mean(part);
        for ((s, &v), &win) in segment.iter_mut().zip(part).zip(&window) {
            *s = win * (v - m);
        }
        fft.power(&segment, &mut power);
        for (k, p) in power.iter().enumerate() {
            let mut v = p * factor;
            if k > 0 && k < bins - 1 {
                v *= 2.;
            }
            total[k] += v;
        }
    }
    (total, n_windows)
}

/// Klipper's `calc_freq_response` over several stretches of a recording (sample ranges, each at least `nfft` long):
/// the Welch windows of every stretch, averaged over all of them, at the whole recording's sample rate (WobbleScope's
/// `CalibrationData::from_stretches`).
pub fn calc_freq_response_stretches(
    data: &Samples,
    stretches: &[std::ops::Range<usize>],
    nfft: usize,
) -> Result<CalibrationData, String> {
    let n = data.len();
    if n < 2 || stretches.is_empty() {
        return Err("A measurement holds too few samples.".into());
    }
    let fs = n as f64 / (data.t[n - 1] - data.t[0]);
    let bins = nfft / 2 + 1;
    let mut sums = [vec![0.; bins], vec![0.; bins], vec![0.; bins]];
    let mut count = 0;
    for r in stretches {
        if r.end > n || r.len() < nfft {
            return Err("A constant-speed stretch is shorter than its analysis window.".into());
        }
        let mut windows = 0;
        for (sum, column) in sums.iter_mut().zip([&data.x, &data.y, &data.z]) {
            let (part, w) = welch_sum(&column[r.clone()], fs, nfft);
            for (s, p) in sum.iter_mut().zip(&part) {
                *s += p;
            }
            windows = w;
        }
        count += windows;
    }
    let [psd_x, psd_y, psd_z] = sums.map(|v| v.iter().map(|p| p / count as f64).collect::<Vec<f64>>());
    let psd_sum = (0..bins).map(|i| psd_x[i] + psd_y[i] + psd_z[i]).collect();
    Ok(CalibrationData {
        freq_bins: rfftfreq(nfft, 1. / fs),
        psd_sum,
        psd_x,
        psd_y,
        psd_z,
    })
}

/// The Welch window `calc_freq_response` uses at sample rate `fs`.
pub fn usual_window(fs: f64) -> usize {
    1usize << bit_length(fs * WINDOW_T_SEC - 1.)
}

/// Klipper's `CalibrationData`: power spectra per axis and their sum.
#[derive(Debug, Clone)]
pub struct CalibrationData {
    pub freq_bins: Vec<f64>,
    pub psd_sum: Vec<f64>,
    pub psd_x: Vec<f64>,
    pub psd_y: Vec<f64>,
    pub psd_z: Vec<f64>,
}

const MIN_FREQ: f64 = 5.;
const WINDOW_T_SEC: f64 = 0.5;

/// Klipper's `ShaperCalibrate.calc_freq_response`.
pub fn calc_freq_response(data: &Samples) -> Result<CalibrationData, String> {
    let n = data.len();
    if n < 2 {
        return Err("A measurement holds too few samples.".into());
    }
    let span = data.t[n - 1] - data.t[0];
    let fs = n as f64 / span;
    if !(fs.is_finite() && fs > 0.) {
        return Err("A measurement's sample times don't advance.".into());
    }
    let m = 1usize << bit_length(fs * WINDOW_T_SEC - 1.);
    if n <= m {
        return Err("A measurement is too short to analyze.".into());
    }
    let (freqs, px) = psd(&data.x, fs, m);
    let (_, py) = psd(&data.y, fs, m);
    let (_, pz) = psd(&data.z, fs, m);
    let psd_sum = px.iter().zip(&py).zip(&pz).map(|((a, b), c)| a + b + c).collect();
    Ok(CalibrationData {
        freq_bins: freqs,
        psd_sum,
        psd_x: px,
        psd_y: py,
        psd_z: pz,
    })
}

impl CalibrationData {
    /// Klipper's `normalize_to_frequencies`.
    pub fn normalize_to_frequencies(&mut self) {
        let freqs = self.freq_bins.clone();
        for psd in [&mut self.psd_sum, &mut self.psd_x, &mut self.psd_y, &mut self.psd_z] {
            for (p, &f) in psd.iter_mut().zip(&freqs) {
                *p /= f + 0.1;
                if f < 2. * MIN_FREQ {
                    let v = 2. * MIN_FREQ / (f + 0.1);
                    *p *= (-(v * v) + 1.).exp();
                }
            }
        }
    }

    /// The spectra up to `max_freq`.
    pub fn cut(&self, max_freq: f64) -> CalibrationData {
        let n = self.freq_bins.iter().take_while(|&&f| f <= max_freq).count();
        CalibrationData {
            freq_bins: self.freq_bins[..n].to_vec(),
            psd_sum: self.psd_sum[..n].to_vec(),
            psd_x: self.psd_x[..n].to_vec(),
            psd_y: self.psd_y[..n].to_vec(),
            psd_z: self.psd_z[..n].to_vec(),
        }
    }
}

/// (pdata as [frequency][segment], segment times, frequencies)
pub type Spectrogram = (Vec<Vec<f64>>, Vec<f64>, Vec<f64>);

/// Shake&Tune's `compute_spectrogram`.
pub fn spectrogram(data: &Samples) -> Result<Spectrogram, String> {
    let n = data.len();
    if n < 2 {
        return Err("Not enough data samples".into());
    }
    let fs = n as f64 / (data.t[n - 1] - data.t[0]);
    let nperseg = 1usize << bit_length(0.5 * fs - 1.);
    let noverlap = nperseg / 2;
    if n < nperseg {
        return Err(format!("Input data too short for nperseg={nperseg}"));
    }
    let window = kaiser(nperseg, 6.0);
    let step = nperseg - noverlap;
    let n_segments = 1 + (n - nperseg) / step;
    let n_freqs = nperseg / 2 + 1;
    let t: Vec<f64> = (0..n_segments)
        .map(|i| (i * step) as f64 / fs + nperseg as f64 / (2. * fs))
        .collect();
    let f = rfftfreq(nperseg, 1. / fs);
    let mut pdata = vec![vec![0.; n_segments]; n_freqs];
    let window_norm = 1.0 / (fs * window.iter().map(|w| w * w).sum::<f64>());
    let mut fft = PowerFft::new(nperseg);
    let mut buffer = vec![0.; nperseg];
    let mut power = vec![0.; n_freqs];
    for axis in [&data.x, &data.y, &data.z] {
        for i in 0..n_segments {
            let part = &axis[i * step..i * step + nperseg];
            let m = mean(part);
            for ((b, &v), &w) in buffer.iter_mut().zip(part).zip(&window) {
                *b = (v - m) * w;
            }
            fft.power(&buffer, &mut power);
            for (k, p) in power.iter().enumerate() {
                let mut v = p * window_norm;
                if nperseg.is_multiple_of(2) {
                    if k > 0 && k < n_freqs - 1 {
                        v *= 2.;
                    }
                } else if k > 0 {
                    v *= 2.;
                }
                pdata[k][i] += v;
            }
        }
    }
    Ok((pdata, t, f))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_numpy_helpers() {
        assert_eq!(bit_length(799.), 10);
        assert_eq!(bit_length(0.5), 0);
        assert_eq!(
            convolve(&[0., 1., 2., 3., 4.], &[1., 1., 1., 1.], Mode::Same),
            [1., 3., 6., 10., 9.]
        );
        assert_eq!(convolve(&[1., 2., 3.], &[0., 1., 0.5], Mode::Same), [1., 2.5, 4.]);
        assert_eq!(convolve(&[1., 2., 3., 4.], &[1., 1.], Mode::Valid), [3., 5., 7.]);
        assert_eq!(arange(0., 1., 0.25), [0., 0.25, 0.5, 0.75]);
        assert_eq!(linspace(0., 1., 5), [0., 0.25, 0.5, 0.75, 1.]);
        assert_eq!(interp(&[-1., 0.5, 3.], &[0., 1., 2.], &[0., 10., 20.]), [0., 5., 20.]);
        assert_eq!(percentile(&[1., 2., 3., 4.], 25.), 1.75);
        assert_eq!(median(&[3., 1., 2., 4.]), 2.5);
        // np.kaiser(5, 6)
        let k = kaiser(5, 6.);
        let expected = [0.01487334, 0.48295561, 1., 0.48295561, 0.01487334];
        for (a, b) in k.iter().zip(expected) {
            assert!((a - b).abs() < 1e-8, "{a} {b}");
        }
    }
}
