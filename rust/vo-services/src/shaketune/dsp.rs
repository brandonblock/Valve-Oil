//! numpy's arithmetic as the analysis uses it, and the power spectra: Klipper's `ShaperCalibrate._psd` and
//! `calc_freq_response`, and Shake&Tune's `compute_spectrogram`.

use std::f64::consts::PI;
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
    let mut near = 0;
    x.iter().map(|&v| interp_near(v, xp, fp, &mut near)).collect()
}

/// `interp` of one value. `near` is the interval the last value fell in, as rising values mostly fall in it or the next.
fn interp_near(x: f64, xp: &[f64], fp: &[f64], near: &mut usize) -> f64 {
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
    let holds = |j: usize| j + 1 < n && xp[j] <= x && x < xp[j + 1];
    let j = if holds(*near) {
        *near
    } else if holds(*near + 1) {
        *near + 1
    } else {
        xp.partition_point(|&p| p <= x) - 1
    };
    *near = j;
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
    // Each output is the sum over i of a[i] * v[k - i], added up from the lowest i
    let mut full = vec![0.; n + m - 1];
    for (j, w) in v.iter().enumerate().rev() {
        for (o, x) in full[j..].iter_mut().zip(a) {
            *o += x * w;
        }
    }
    let kept = match mode {
        Mode::Same => (m - 1) / 2..(m - 1) / 2 + n,
        Mode::Valid => m - 1..n,
    };
    full.truncate(kept.end);
    full.drain(..kept.start);
    full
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
    let n = s.len();
    if n == 0 {
        return f64::NAN;
    }
    let pos = q / 100. * (n - 1) as f64;
    let lo = pos.floor() as usize;
    let frac = pos - lo as f64;
    let (_, &mut low, above) = s.select_nth_unstable_by(lo, f64::total_cmp);
    let high = above.iter().copied().min_by(f64::total_cmp).unwrap_or(low);
    // numpy's _lerp
    let d = high - low;
    let lerp = low + d * frac;
    if frac >= 0.5 {
        high - d * (1. - frac)
    } else {
        lerp
    }
}

pub fn median(a: &[f64]) -> f64 {
    let mut s = a.to_vec();
    let n = s.len();
    if n == 0 {
        return f64::NAN;
    }
    let (below, &mut middle, _) = s.select_nth_unstable_by(n / 2, f64::total_cmp);
    match below.iter().copied().max_by(f64::total_cmp) {
        Some(lower) if n.is_multiple_of(2) => (lower + middle) / 2.,
        _ => middle,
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

/// Real FFTs of one length, 1 or an even number, giving |X_k|² for k in 0..=n/2. Each is one complex FFT of n/2 points,
/// the even values as the real parts and the odd as the imaginary, separated after.
pub struct PowerFft {
    fft: Arc<dyn Fft<f64>>,
    buffer: Vec<Complex<f64>>,
    scratch: Vec<Complex<f64>>,
    /// e^(−2πik/n) for k in 0..=n/4
    twiddles: Vec<Complex<f64>>,
}

impl PowerFft {
    pub fn new(n: usize) -> PowerFft {
        let fft = FftPlanner::new().plan_fft_forward(n / 2);
        PowerFft {
            buffer: vec![Complex::new(0., 0.); n / 2],
            scratch: vec![Complex::new(0., 0.); fft.get_inplace_scratch_len()],
            twiddles: (0..=n / 4)
                .map(|k| Complex::from_polar(1., -2. * PI * k as f64 / n as f64))
                .collect(),
            fft,
        }
    }

    /// The power of n values for the bins `out` has room for.
    pub fn power(&mut self, input: &[f64], out: &mut [f64]) {
        let pairs = input.chunks_exact(2).map(|pair| Complex::new(pair[0], pair[1]));
        self.of(pairs, input[0], out);
    }

    /// [`PowerFft::power`] of the values less their `mean`, each by its weight in `window`.
    pub fn windowed(&mut self, values: &[f64], mean: f64, window: &[f64], out: &mut [f64]) {
        let pairs = values
            .chunks_exact(2)
            .zip(window.chunks_exact(2))
            .map(|(value, weight)| Complex::new(weight[0] * (value[0] - mean), weight[1] * (value[1] - mean)));
        self.of(pairs, window[0] * (values[0] - mean), out);
    }

    /// The power of the values in `pairs`, or of the `first` when it is the only one.
    fn of(&mut self, pairs: impl Iterator<Item = Complex<f64>>, first: f64, out: &mut [f64]) {
        let half = self.buffer.len();
        if half == 0 {
            out[0] = first * first;
            return;
        }
        for (slot, pair) in self.buffer.iter_mut().zip(pairs) {
            *slot = pair;
        }
        self.fft.process_with_scratch(&mut self.buffer, &mut self.scratch);
        for (k, twiddle) in self.twiddles.iter().enumerate() {
            // Twice the even values' spectrum and twice the odd values', turned. Their sum is bin k and their
            // difference is bin n/2 - k's conjugate.
            let (z, mirror) = (self.buffer[k], self.buffer[(half - k) % half].conj());
            let even = z + mirror;
            let odd = z - mirror;
            let turned = twiddle * Complex::new(odd.im, -odd.re);
            if let Some(slot) = out.get_mut(k) {
                *slot = (even + turned).norm_sqr() * 0.25;
            }
            if let Some(slot) = out.get_mut(half - k) {
                *slot = (even - turned).norm_sqr() * 0.25;
            }
        }
    }
}

/// Half-overlapping windows of one length, each with its mean removed and a Kaiser window (β 6), and their power. The
/// window and the FFT are made once for every recording of an analysis.
pub struct Welch {
    nfft: usize,
    window: Vec<f64>,
    /// The sum of the window's squares
    energy: f64,
    fft: PowerFft,
    power: Vec<f64>,
}

impl Welch {
    pub fn new(nfft: usize) -> Welch {
        let window = kaiser(nfft, 6.);
        Welch {
            nfft,
            energy: window.iter().map(|w| w * w).sum(),
            window,
            fft: PowerFft::new(nfft),
            power: vec![0.; nfft / 2 + 1],
        }
    }

    /// `welch`, made again when it is for another length.
    fn sized(welch: &mut Option<Welch>, nfft: usize) -> &mut Welch {
        if welch.as_ref().is_none_or(|w| w.nfft != nfft) {
            *welch = Some(Welch::new(nfft));
        }
        welch.as_mut().unwrap()
    }

    fn bins(&self) -> usize {
        self.nfft / 2 + 1
    }

    /// Calls `each` with every window's number and |X_k|², and returns how many there are.
    fn windows(&mut self, x: &[f64], mut each: impl FnMut(usize, &[f64])) -> usize {
        let overlap = self.nfft / 2;
        let step = self.nfft - overlap;
        let count = x.len().saturating_sub(overlap) / step;
        for w in 0..count {
            let part = &x[w * step..w * step + self.nfft];
            let m = mean(part);
            self.fft.windowed(part, m, &self.window, &mut self.power);
            each(w, &self.power);
        }
        count
    }

    /// The sum of [`psd`]'s windows over `x`, and how many there are.
    fn sum(&mut self, x: &[f64], fs: f64) -> (Vec<f64>, usize) {
        let mut total = vec![0.; self.bins()];
        let factor = 1.0 / self.energy / fs;
        let count = self.windows(x, |_, power| add_power(&mut total, power, factor));
        (total, count)
    }

    /// Klipper's `ShaperCalibrate._psd`: Welch's method. Returns (freqs, psd).
    pub fn psd(&mut self, x: &[f64], fs: f64) -> (Vec<f64>, Vec<f64>) {
        let (mut total, count) = self.sum(x, fs);
        total.iter_mut().for_each(|v| *v /= count as f64);
        (rfftfreq(self.nfft, 1. / fs), total)
    }

    /// The three axes' spectra and their sum.
    pub fn calibration(&mut self, data: &Samples, fs: f64) -> CalibrationData {
        let (freq_bins, psd_x) = self.psd(&data.x, fs);
        let (_, psd_y) = self.psd(&data.y, fs);
        let (_, psd_z) = self.psd(&data.z, fs);
        CalibrationData::of(freq_bins, [psd_x, psd_y, psd_z])
    }
}

/// Adds a window's power to `total`, scaled, and doubled but for the first and last bins.
fn add_power(total: &mut [f64], power: &[f64], factor: f64) {
    let last = power.len() - 1;
    total[0] += power[0] * factor;
    if last > 0 {
        let doubled = factor * 2.;
        for (t, p) in total[1..last].iter_mut().zip(&power[1..last]) {
            *t += p * doubled;
        }
        total[last] += power[last] * factor;
    }
}

/// [`Welch::psd`] for one spectrum.
#[cfg(test)]
pub fn psd(x: &[f64], fs: f64, nfft: usize) -> (Vec<f64>, Vec<f64>) {
    Welch::new(nfft).psd(x, fs)
}

/// Klipper's `calc_freq_response` over several stretches of a recording (sample ranges, each at least `nfft` long):
/// the Welch windows of every stretch, averaged over all of them, at the whole recording's sample rate (WobbleScope's
/// `CalibrationData::from_stretches`).
pub fn calc_freq_response_stretches(
    welch: &mut Option<Welch>,
    data: &Samples,
    stretches: &[std::ops::Range<usize>],
    nfft: usize,
) -> Result<CalibrationData, String> {
    let n = data.len();
    if n < 2 || stretches.is_empty() {
        return Err("A measurement holds too few samples.".into());
    }
    let fs = n as f64 / (data.t[n - 1] - data.t[0]);
    let welch = Welch::sized(welch, nfft);
    let bins = welch.bins();
    let mut sums = [vec![0.; bins], vec![0.; bins], vec![0.; bins]];
    let mut count = 0;
    for r in stretches {
        if r.end > n || r.len() < nfft {
            return Err("A constant-speed stretch is shorter than its analysis window.".into());
        }
        let mut windows = 0;
        for (sum, column) in sums.iter_mut().zip([&data.x, &data.y, &data.z]) {
            let (part, w) = welch.sum(&column[r.clone()], fs);
            for (s, p) in sum.iter_mut().zip(&part) {
                *s += p;
            }
            windows = w;
        }
        count += windows;
    }
    let psds = sums.map(|v| v.iter().map(|p| p / count as f64).collect::<Vec<f64>>());
    Ok(CalibrationData::of(rfftfreq(nfft, 1. / fs), psds))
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

/// A recording's sample rate and [`usual_window`], as `calc_freq_response` takes them.
fn rate_and_window(data: &Samples) -> Result<(f64, usize), String> {
    let n = data.len();
    if n < 2 {
        return Err("A measurement holds too few samples.".into());
    }
    let fs = n as f64 / (data.t[n - 1] - data.t[0]);
    if !(fs.is_finite() && fs > 0.) {
        return Err("A measurement's sample times don't advance.".into());
    }
    let nfft = usual_window(fs);
    if n <= nfft {
        return Err("A measurement is too short to analyze.".into());
    }
    Ok((fs, nfft))
}

/// Klipper's `ShaperCalibrate.calc_freq_response`. `welch` is kept for the next recording.
pub fn calc_freq_response(welch: &mut Option<Welch>, data: &Samples) -> Result<CalibrationData, String> {
    let (fs, nfft) = rate_and_window(data)?;
    Ok(Welch::sized(welch, nfft).calibration(data, fs))
}

/// [`calc_freq_response`] and [`spectrogram`], which read the same windows, in one pass.
pub fn response_and_spectrogram(data: &Samples, max_freq: f64) -> Result<(CalibrationData, Spectrogram), String> {
    let (fs, nfft) = rate_and_window(data)?;
    let mut welch = Welch::new(nfft);
    let mut totals = [vec![0.; welch.bins()], vec![0.; welch.bins()], vec![0.; welch.bins()]];
    let factor = 1.0 / welch.energy / fs;
    let mut count = 0;
    let spectrogram = spectrogram_with(&mut welch, data, fs, max_freq, |axis, power| {
        add_power(&mut totals[axis], power, factor);
        count += usize::from(axis == 0);
    });
    let psds = totals.map(|v| v.iter().map(|p| p / count as f64).collect::<Vec<f64>>());
    Ok((CalibrationData::of(rfftfreq(nfft, 1. / fs), psds), spectrogram))
}

impl CalibrationData {
    fn of(freq_bins: Vec<f64>, [psd_x, psd_y, psd_z]: [Vec<f64>; 3]) -> CalibrationData {
        let psd_sum = psd_x
            .iter()
            .zip(&psd_y)
            .zip(&psd_z)
            .map(|((a, b), c)| a + b + c)
            .collect();
        CalibrationData {
            freq_bins,
            psd_sum,
            psd_x,
            psd_y,
            psd_z,
        }
    }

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

/// Shake&Tune's `compute_spectrogram`, up to `max_freq`.
pub fn spectrogram(data: &Samples, max_freq: f64) -> Result<Spectrogram, String> {
    let n = data.len();
    if n < 2 {
        return Err("Not enough data samples".into());
    }
    let fs = n as f64 / (data.t[n - 1] - data.t[0]);
    let nperseg = usual_window(fs);
    if n < nperseg {
        return Err(format!("Input data too short for nperseg={nperseg}"));
    }
    Ok(spectrogram_with(
        &mut Welch::new(nperseg),
        data,
        fs,
        max_freq,
        |_, _| {},
    ))
}

/// The spectrogram, with `each` called for every window's axis and |X_k|².
fn spectrogram_with(
    welch: &mut Welch,
    data: &Samples,
    fs: f64,
    max_freq: f64,
    mut each: impl FnMut(usize, &[f64]),
) -> Spectrogram {
    let nperseg = welch.nfft;
    let step = nperseg - nperseg / 2;
    let n_segments = 1 + (data.len() - nperseg) / step;
    let t: Vec<f64> = (0..n_segments)
        .map(|i| (i * step) as f64 / fs + nperseg as f64 / (2. * fs))
        .collect();
    let mut f = rfftfreq(nperseg, 1. / fs);
    f.truncate(f.iter().take_while(|&&f| f <= max_freq).count());
    let mut pdata = vec![vec![0.; n_segments]; f.len()];
    let window_norm = 1.0 / (fs * welch.energy);
    let last = nperseg / 2;
    for (axis, column) in [&data.x, &data.y, &data.z].into_iter().enumerate() {
        welch.windows(column, |i, power| {
            for (k, (row, p)) in pdata.iter_mut().zip(power).enumerate() {
                let v = p * window_norm;
                row[i] += if k > 0 && k < last { v * 2. } else { v };
            }
            each(axis, power);
        });
    }
    (pdata, t, f)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn half_length_ffts_give_the_whole_spectrum() {
        for n in [1usize, 2, 4, 6, 8, 64] {
            let x: Vec<f64> = (0..n).map(|i| ((i * i * 7 + 3 * i + 1) % 23) as f64 - 9.).collect();
            let mut power = vec![0.; n / 2 + 1];
            PowerFft::new(n).power(&x, &mut power);
            let energy: f64 = x.iter().map(|v| v * v).sum();
            for (k, p) in power.iter().enumerate() {
                let bin: Complex<f64> = (0..n)
                    .map(|i| Complex::from_polar(x[i], -2. * PI * (i * k % n) as f64 / n as f64))
                    .sum();
                assert!((p - bin.norm_sqr()).abs() < 1e-12 * energy * n as f64, "{n} {k}");
            }
            // The live view asks for the first bins only.
            for bins in 1..=power.len() {
                let mut first = vec![0.; bins];
                PowerFft::new(n).windowed(&x, 0., &vec![1.; n], &mut first);
                assert_eq!(first, power[..bins], "{n}");
            }
        }
    }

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
