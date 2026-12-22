// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `measure.py`'s signal processing: the cruise of a capture, detrending, the harmonic lock-in, its noise, the axes
//! check, the probe fit, and `verify.py`'s displacement spectrum.

use std::f64::consts::PI;
use std::sync::Arc;

use rustfft::FftPlanner;
use serde_json::{json, Value};

use super::num::{cdiv, csum, median, pyround, sum, C};

/// Noise floor of the lock-in: the same demodulation at orders between the motor harmonics.
pub const NOISE_ORDERS: [f64; 5] = [1.5, 2.5, 3.5, 5.5, 7.5];
/// Usable accelerometer band, as a share of its sample rate.
pub const FMAX_FRACTION: f64 = 0.375;
/// Harmonics below this frequency are read with a Hann window.
pub const WINDOW_BELOW_HZ: f64 = 45.0;
pub const AXES_ACROSS_WARN: f64 = 1.5;
pub const AXES_Z_WARN: f64 = 1.5;
pub const AXES_SNR: f64 = 3.0;
pub const AXES_MIN_POINTS: usize = 3;
/// Log bins of the saved spectra: `np.geomspace(15.0, 1500.0, 101)`.
pub const SPEC_START: f64 = 15.0;
pub const SPEC_STOP: f64 = 1500.0;
pub const SPEC_EDGE_COUNT: usize = 101;
/// "All vibration" band of the verification.
pub const BAND_HZ: (f64, f64) = (20.0, 1400.0);
/// Noise bandwidth of the Hann window in FFT bins.
pub const HANN_ENBW: f64 = 1.5;
const MIN_SAMPLES: usize = 50;
const MIN_CRUISE_SAMPLES: usize = 40;

/// The samples of one run, and its cruise.
#[derive(Debug, Clone)]
pub struct Cruise {
    pub t: Vec<f64>,
    /// acceleration along the motor's toolhead direction
    pub acc: Vec<f64>,
    pub xyz: [Vec<f64>; 3],
    pub theta: Vec<f64>,
    pub fs: f64,
    /// the analysed samples, `first..first + count`
    pub first: usize,
    pub count: usize,
}

impl Cruise {
    /// `samples`: time, x, y, z. `u`: toolhead displacement per motor mm. The cruise runs from `window.0` to
    /// `window.1` (print time), and the electrical angle is `angle0 + rate × (t − window.0)`.
    pub fn new(
        mut samples: Vec<[f64; 4]>,
        u: [f64; 3],
        window: (f64, f64),
        angle0: f64,
        rate: f64,
        chip: &str,
    ) -> Result<Cruise, String> {
        if samples.len() < MIN_SAMPLES {
            return Err(format!("no accelerometer samples from [{chip}]"));
        }
        samples.sort_by(|a, b| a[0].total_cmp(&b[0]));
        let t: Vec<f64> = samples.iter().map(|s| s[0]).collect();
        let diffs: Vec<f64> = t.windows(2).map(|w| w[1] - w[0]).collect();
        let fs = 1.0 / median(&diffs);
        let norm = (u[0] * u[0] + u[1] * u[1]).sqrt();
        let acc = samples.iter().map(|s| (s[1] * u[0] + s[2] * u[1]) / norm).collect();
        let xyz = [1, 2, 3].map(|i| samples.iter().map(|s| s[i]).collect::<Vec<f64>>());
        let theta = t.iter().map(|&ti| angle0 + rate * (ti - window.0)).collect();
        let lo = t.partition_point(|&ti| ti < window.0);
        let hi = t.partition_point(|&ti| ti <= window.1);
        let ok = hi.saturating_sub(lo);
        if ok < MIN_CRUISE_SAMPLES {
            return Err(format!("cruise too short ({ok} samples)"));
        }
        let k = (0.1 * ok as f64) as usize;
        Ok(Cruise {
            t,
            acc,
            xyz,
            theta,
            fs,
            first: lo + k,
            count: ok - 2 * k,
        })
    }

    pub fn range(&self) -> std::ops::Range<usize> {
        self.first..self.first + self.count
    }

    pub fn fmax(&self) -> f64 {
        FMAX_FRACTION * self.fs
    }

    /// `Runner.lockin`: the harmonics `hs` along the motor's direction and the lock-in noise.
    pub fn lockin(&self, hs: &[u32], fe: f64) -> (Vec<(u32, C)>, f64) {
        let r = self.range();
        let a = &self.acc[r.clone()];
        let th = &self.theta[r];
        let ad = detrend(a);
        let out = lockin_detrended(&ad, th, hs, fe);
        let noise: Vec<f64> = NOISE_ORDERS
            .iter()
            .filter(|&&q| q * fe <= self.fmax())
            .map(|&q| (demodulate(&ad, &turns(th, q)).scale(2.0)).norm())
            .collect();
        let noise = if noise.is_empty() { vec![0.0] } else { noise };
        let rms = (sum(noise.iter().map(|x| x * x)) / noise.len() as f64).sqrt();
        (out, rms)
    }

    /// `axes_lockin` over the cruise.
    pub fn axes(&self, u: [f64; 3], harmonics: &[u32], v: f64, period: f64) -> Axes {
        let r = self.range();
        let xyz = [0, 1, 2].map(|i| &self.xyz[i][r.clone()]);
        axes_lockin(xyz, &self.theta[r], u, harmonics, v, period, self.fmax())
    }

    /// The 3-axis lock-in of `log_run`: detrended, rectangular.
    pub fn lockin3(&self, hs: &[u32]) -> Vec<(u32, [C; 3])> {
        let r = self.range();
        let th = &self.theta[r.clone()];
        let cols = [0, 1, 2].map(|i| detrend(&self.xyz[i][r.clone()]));
        hs.iter()
            .map(|&h| {
                let turns = turns(th, h as f64);
                (h, [0, 1, 2].map(|i| demodulate(&cols[i], &turns).scale(2.0)))
            })
            .collect()
    }

    /// `sample_gap` over the cruise.
    pub fn gap(&self) -> (f64, f64) {
        let r = self.range();
        sample_gap(&self.t, self.t[r.start], self.t[r.end - 1])
    }

    /// `Verification.disp_spectrum`.
    pub fn spectrum(&self) -> Spectrum {
        disp_spectrum(&self.acc[self.range()], self.fs)
    }
}

/// Samples minus their least-squares line (`np.polyfit(x, a, 1)`).
pub fn detrend(a: &[f64]) -> Vec<f64> {
    let n = a.len();
    if n < 3 {
        return a.to_vec();
    }
    let xm = (n as f64 - 1.0) / 2.0;
    let sxx = sum((0..n).map(|i| (i as f64 - xm) * (i as f64 - xm)));
    let sxa = sum((0..n).map(|i| (i as f64 - xm) * a[i]));
    let slope = sxa / sxx;
    let intercept = sum(a.iter().copied()) / n as f64 - slope * xm;
    (0..n).map(|i| a[i] - (slope * i as f64 + intercept)).collect()
}

/// The cosine and sine of order·θ at each sample.
fn turns(theta: &[f64], order: f64) -> Vec<C> {
    theta
        .iter()
        .map(|&th| {
            let ang = order * th;
            C::new(ang.cos(), ang.sin())
        })
        .collect()
}

/// mean(a · e^(−j·order·θ)), from the order's [`turns`]
fn demodulate(a: &[f64], turns: &[C]) -> C {
    csum(a.iter().zip(turns).map(|(&x, e)| C::new(x * e.re, -(x * e.im)))) / a.len() as f64
}

/// The Hann weights of `harmonic_lockin`: `np.hanning(n + 2)[1:-1]`, scaled to a mean of 1.
fn hann_inner(n: usize) -> Vec<f64> {
    let m = n + 2;
    let w: Vec<f64> = (1..m - 1)
        .map(|j| {
            let k = 1.0 - m as f64 + 2.0 * j as f64;
            0.5 + 0.5 * (PI * k / (m as f64 - 1.0)).cos()
        })
        .collect();
    let mean = sum(w.iter().copied()) / n as f64;
    w.iter().map(|x| x / mean).collect()
}

/// `harmonic_lockin`: the complex amplitude of each harmonic of the detrended samples at the angle θ, Hann
/// weighted below `WINDOW_BELOW_HZ`.
#[cfg(test)]
pub fn harmonic_lockin(a: &[f64], theta: &[f64], hs: &[u32], fe: f64) -> Vec<(u32, C)> {
    lockin_detrended(&detrend(a), theta, hs, fe)
}

/// [`harmonic_lockin`] of samples already detrended.
fn lockin_detrended(ad: &[f64], theta: &[f64], hs: &[u32], fe: f64) -> Vec<(u32, C)> {
    let mut window: Option<Vec<f64>> = None;
    hs.iter()
        .map(|&h| {
            let h_f = h as f64;
            let z = if h_f * fe < WINDOW_BELOW_HZ && ad.len() > 2 {
                let w = window.get_or_insert_with(|| hann_inner(ad.len()));
                let n = ad.len() as f64;
                csum(ad.iter().zip(theta).zip(w.iter()).map(|((&x, &th), &wi)| {
                    let ang = h_f * th;
                    let e = C::new(wi * ang.cos(), -(wi * ang.sin()));
                    e.scale(x)
                })) / n
            } else {
                demodulate(ad, &turns(theta, h_f))
            };
            (h, z.scale(2.0))
        })
        .collect()
}

/// Peak displacement (µm) of an acceleration amplitude at h × the electrical frequency.
pub fn displacement_um(z: C, h: f64, v: f64, period: f64) -> f64 {
    let f = h * v / period;
    let w = 2.0 * PI * f;
    1000.0 * z.norm() / (w * w)
}

/// A complex acceleration amplitude as displacement (µm, complex).
pub fn phasor_um(z: C, h: f64, v: f64, period: f64) -> C {
    let w = 2.0 * PI * h * v / period;
    z.scale(-1000.0 / (w * w))
}

/// One `axes_lockin` point.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Axes {
    pub along: f64,
    pub across: f64,
    pub z: f64,
    pub along_noise: f64,
    pub across_noise: f64,
    pub z_noise: f64,
    pub speed: f64,
}

impl Axes {
    pub fn to_json(self) -> Value {
        json!({"along": self.along, "along_noise": self.along_noise, "across": self.across,
            "across_noise": self.across_noise, "z": self.z, "z_noise": self.z_noise, "speed": self.speed})
    }

    pub fn from_json(value: &Value) -> Option<Axes> {
        let f = |k: &str| value.get(k).and_then(Value::as_f64);
        Some(Axes {
            along: f("along")?,
            across: f("across")?,
            z: f("z")?,
            along_noise: f("along_noise")?,
            across_noise: f("across_noise")?,
            z_noise: f("z_noise")?,
            speed: f("speed")?,
        })
    }
}

/// `axes_lockin`: the measurable harmonics along the motor's toolhead direction, across it, and in Z.
pub fn axes_lockin(
    xyz: [&[f64]; 3],
    theta: &[f64],
    u: [f64; 3],
    harmonics: &[u32],
    v: f64,
    period: f64,
    fmax: f64,
) -> Axes {
    let norm = (u[0] * u[0] + u[1] * u[1]).sqrt();
    let e = [u[0] / norm, u[1] / norm];
    let n = theta.len();
    let along: Vec<f64> = (0..n).map(|i| xyz[0][i] * e[0] + xyz[1][i] * e[1]).collect();
    let across: Vec<f64> = (0..n).map(|i| -xyz[0][i] * e[1] + xyz[1][i] * e[0]).collect();
    let fe = v / period;
    let measured = |orders: &mut dyn Iterator<Item = f64>| -> Vec<(f64, Vec<C>)> {
        orders
            .filter(|order| order * fe <= fmax)
            .map(|order| (order, turns(theta, order)))
            .collect()
    };
    let hs = measured(&mut harmonics.iter().map(|&h| h as f64));
    let qs = measured(&mut NOISE_ORDERS.iter().copied());
    let one = |a: &[f64]| -> (f64, f64) {
        let m = sum(a.iter().copied()) / n as f64;
        let a: Vec<f64> = a.iter().map(|x| x - m).collect();
        let disp =
            |(order, turns): &(f64, Vec<C>)| displacement_um(demodulate(&a, turns).scale(2.0), *order, v, period);
        let value = sum(hs.iter().map(|h| disp(h).powi(2))).sqrt();
        let noise = if qs.is_empty() {
            0.0
        } else {
            (hs.len() as f64 * (sum(qs.iter().map(|q| disp(q).powi(2))) / qs.len() as f64)).sqrt()
        };
        (value, noise)
    };
    let (al, aln) = one(&along);
    let (ac, acn) = one(&across);
    let (zz, zn) = one(xyz[2]);
    Axes {
        along: al,
        across: ac,
        z: zz,
        along_noise: aln,
        across_noise: acn,
        z_noise: zn,
        speed: v,
    }
}

/// `axes_verdict`: a motor's axes check over its uncorrected runs, or null with too few usable points.
pub fn axes_verdict(points: &[Axes]) -> Value {
    let using: Vec<&Axes> = points
        .iter()
        .filter(|p| {
            p.along > AXES_SNR * p.along_noise || p.across > AXES_SNR * p.across_noise || p.z > AXES_SNR * p.z_noise
        })
        .collect();
    if using.len() < AXES_MIN_POINTS {
        return Value::Null;
    }
    let rms = |f: fn(&Axes) -> f64| (sum(using.iter().map(|p| f(p).powi(2))) / using.len() as f64).sqrt();
    let along = rms(|p| p.along).max(1e-9);
    let (r_across, r_z) = (rms(|p| p.across) / along, rms(|p| p.z) / along);
    let mut warn = Vec::new();
    if r_across > AXES_ACROSS_WARN {
        warn.push("across");
    }
    if r_z > AXES_Z_WARN {
        warn.push("z");
    }
    json!({"points": using.len(), "along_um": pyround(rms(|p| p.along), 4),
        "across_um": pyround(rms(|p| p.across), 4), "z_um": pyround(rms(|p| p.z), 4),
        "across_ratio": pyround(r_across, 3), "z_ratio": pyround(r_z, 3), "warn": warn})
}

/// `fit_line`: least squares z = a + G·x over the probes: (a, G, rms residual).
pub fn fit_line(xs: &[C], zs: &[C]) -> (C, C, f64) {
    let n = xs.len() as f64;
    // the normal equations (AᴴA) w = Aᴴb with A = [1, x]
    let sx = csum(xs.iter().copied());
    let sxc = sx.conj();
    let sxx = sum(xs.iter().map(|x| x.norm_sqr()));
    let sb = csum(zs.iter().copied());
    let sxb = csum(xs.iter().zip(zs).map(|(x, z)| x.conj() * z));
    let det = C::new(n * sxx, 0.0) - sxc * sx;
    let a = cdiv(C::new(sxx, 0.0) * sb - sx * sxb, det);
    let g = cdiv(C::new(n, 0.0) * sxb - sxc * sb, det);
    let rms = (sum(xs.iter().zip(zs).map(|(x, z)| (z - (a + g * x)).norm_sqr())) / n).sqrt();
    (a, g, rms)
}

/// `sample_gap`: the largest gap between samples in [lo, hi] and their median interval.
pub fn sample_gap(t: &[f64], lo: f64, hi: f64) -> (f64, f64) {
    let s: Vec<f64> = t.iter().copied().filter(|&x| x >= lo && x <= hi).collect();
    if s.len() < 3 {
        return (0.0, 0.0);
    }
    let d: Vec<f64> = s.windows(2).map(|w| w[1] - w[0]).collect();
    (d.iter().copied().fold(f64::MIN, f64::max), median(&d))
}

/// The spectrum's log bin edges, `np.geomspace(15, 1500, 101)`.
pub fn spec_edges() -> Vec<f64> {
    let (a, b) = (SPEC_START.log10(), SPEC_STOP.log10());
    let div = (SPEC_EDGE_COUNT - 1) as f64;
    let step = (b - a) / div;
    let mut edges: Vec<f64> = (0..SPEC_EDGE_COUNT).map(|i| 10f64.powf(i as f64 * step + a)).collect();
    edges[0] = SPEC_START;
    edges[SPEC_EDGE_COUNT - 1] = SPEC_STOP;
    edges
}

/// A displacement amplitude spectrum: line frequencies (Hz) and amplitudes (µm).
#[derive(Debug, Clone, Default)]
pub struct Spectrum {
    pub f: Vec<f64>,
    pub disp: Vec<f64>,
}

/// `Verification.disp_spectrum`: Hann windowed, a sine of peak amplitude X shows as a line of height X.
pub fn disp_spectrum(a: &[f64], fs: f64) -> Spectrum {
    let n = a.len();
    let m = sum(a.iter().copied()) / n as f64;
    // np.hanning(n)
    let w: Vec<f64> = (0..n)
        .map(|j| {
            if n == 1 {
                return 1.0;
            }
            let k = 1.0 - n as f64 + 2.0 * j as f64;
            0.5 + 0.5 * (PI * k / (n as f64 - 1.0)).cos()
        })
        .collect();
    let scale = sum(w.iter().copied()) / 2.0;
    let mut buffer: Vec<C> = a.iter().zip(&w).map(|(x, wi)| C::new((x - m) * wi, 0.0)).collect();
    let fft: Arc<dyn rustfft::Fft<f64>> = FftPlanner::new().plan_fft_forward(n);
    fft.process(&mut buffer);
    let val = 1.0 / (n as f64 * (1.0 / fs));
    let top = fs * FMAX_FRACTION;
    let mut out = Spectrum::default();
    for (k, value) in buffer.iter().enumerate().take(n / 2 + 1) {
        let f = k as f64 * val;
        if f >= SPEC_START && f <= top {
            let w2 = 2.0 * PI * f;
            out.f.push(f);
            out.disp.push((value / scale).norm() / (w2 * w2) * 1000.0);
        }
    }
    out
}

/// `band_disp_um`: RMS displacement in [lo, hi], corrected for the window's noise bandwidth.
pub fn band_disp_um(s: &Spectrum, lo: f64, hi: f64) -> f64 {
    (sum(s
        .f
        .iter()
        .zip(&s.disp)
        .filter(|(f, _)| **f >= lo && **f <= hi)
        .map(|(_, d)| d * d))
        / 2.0
        / HANN_ENBW)
        .sqrt()
}

/// `binned`: the mean square line amplitude per log bin, None where no line falls.
pub fn binned(s: &Spectrum, edges: &[f64]) -> Vec<Option<f64>> {
    edges
        .windows(2)
        .map(|e| {
            let sel: Vec<f64> =
                s.f.iter()
                    .zip(&s.disp)
                    .filter(|(f, _)| **f >= e[0] && **f < e[1])
                    .map(|(_, d)| d * d)
                    .collect();
            if sel.is_empty() {
                None
            } else {
                Some(sum(sel.iter().copied()) / sel.len() as f64)
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_is_removed_and_a_tone_is_read() {
        let a: Vec<f64> = (0..100).map(|i| 3.0 + 0.5 * i as f64).collect();
        assert!(detrend(&a).iter().all(|x| x.abs() < 1e-9));
        let theta: Vec<f64> = (0..4000).map(|i| i as f64 * 0.05).collect();
        let a: Vec<f64> = theta.iter().map(|th| 7.0 * (2.0 * th + 0.3).cos()).collect();
        let z = harmonic_lockin(&a, &theta, &[2], 100.0)[0].1;
        assert!((z.norm() - 7.0).abs() < 0.05, "{z}");
        assert!((z.arg() - 0.3).abs() < 0.01, "{z}");
    }

    #[test]
    fn the_probe_fit_recovers_a_line() {
        let xs = [
            C::new(0.0, 0.0),
            C::new(0.01, 0.0),
            C::new(-0.005, 0.0087),
            C::new(-0.005, -0.0087),
        ];
        let (a0, g0) = (C::new(3.0, -1.0), C::new(200.0, 50.0));
        let zs: Vec<C> = xs.iter().map(|x| a0 + g0 * x).collect();
        let (a, g, rms) = fit_line(&xs, &zs);
        assert!((a - a0).norm() < 1e-9 && (g - g0).norm() < 1e-6 && rms < 1e-9);
    }
}
