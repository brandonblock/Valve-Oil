//! Shake&Tune's `helpers/common_func.py`.

use super::dsp::{argmax, convolve, max, mean, min, searchsorted_left, std, Mode};

/// What `compute_mechanical_parameters` finds: the resonant frequency, the damping ratio, the peak's index, and
/// whether the spectrum's maximum lies below `min_freq`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Mechanical {
    pub fr: Option<f64>,
    pub zeta: Option<f64>,
    pub index: Option<usize>,
    pub max_under_min_freq: bool,
}

/// Shake&Tune's `compute_mechanical_parameters`, with the half-power points at half the peak of the power spectrum
/// (upstream takes max/√2, which reads damping about 36% low: Shake&Tune issue 147).
pub fn compute_mechanical_parameters(psd: &[f64], freqs: &[f64], min_freq: Option<f64>) -> Mechanical {
    let mut out = Mechanical {
        fr: None,
        zeta: None,
        index: None,
        max_under_min_freq: false,
    };
    let min_index = match min_freq {
        Some(f) => {
            let i = searchsorted_left(freqs, f);
            if i >= freqs.len() {
                return out;
            }
            if argmax(psd) < i {
                out.max_under_min_freq = true;
            }
            i
        }
        None => 0,
    };
    if psd.len() <= min_index {
        return out;
    }
    let peak = argmax(&psd[min_index..]) + min_index;
    let fr = freqs[peak];
    out.fr = Some(fr);
    out.index = Some(peak);
    let half_power = psd[peak] / 2.;
    let below = psd[..peak].iter().rposition(|&p| p <= half_power);
    let above = psd[peak..].iter().position(|&p| p <= half_power).map(|i| i + peak);
    let (Some(lo), Some(hi)) = (below, above) else {
        return out;
    };
    let f_lo = freqs[lo] + (half_power - psd[lo]) * (freqs[lo + 1] - freqs[lo]) / (psd[lo + 1] - psd[lo]);
    let f_hi = freqs[hi - 1] + (half_power - psd[hi - 1]) * (freqs[hi] - freqs[hi - 1]) / (psd[hi] - psd[hi - 1]);
    let bandwidth = f_hi - f_lo;
    let bw1 = (bandwidth / fr).powf(2.);
    let bw2 = (bandwidth / fr).powf(4.);
    let denominator = 4. + 4. * bw1 - bw2;
    let inner = 1. / denominator;
    if denominator == 0. || inner.is_nan() || inner < 0. {
        return out;
    }
    let rest = 0.5 - inner.sqrt();
    if rest.is_nan() || rest < 0. {
        return out;
    }
    out.zeta = Some(rest.sqrt());
    out
}

/// Shake&Tune's `detect_peaks`: (peak indices into `data`, their `indices` values). A peak's refined position is
/// the largest value within `vicinity` of it, counted from the start of that range (upstream counts from
/// `peak - vicinity`, which lands before the start for a peak in the first `vicinity` points).
pub fn detect_peaks(
    data: &[f64],
    indices: &[f64],
    detection_threshold: f64,
    relative_height_threshold: Option<f64>,
    window_size: usize,
    vicinity: usize,
) -> (Vec<usize>, Vec<f64>) {
    if data.len() < window_size || data.is_empty() {
        return (Vec::new(), Vec::new());
    }
    let kernel = vec![1. / window_size as f64; window_size];
    let valid = convolve(data, &kernel, Mode::Valid);
    let pad = mean(&data[..window_size]);
    let mut smoothed = vec![pad; window_size / 2];
    smoothed.extend(valid);
    let n = smoothed.len();
    let mut peaks: Vec<usize> = (1..n.saturating_sub(1))
        .filter(|&i| {
            smoothed[i - 1] < smoothed[i] && smoothed[i] > smoothed[i + 1] && smoothed[i] > detection_threshold
        })
        .collect();
    if let Some(relative) = relative_height_threshold {
        peaks.retain(|&p| {
            let lo = p.saturating_sub(vicinity);
            let hi = (p + vicinity + 1).min(n);
            smoothed[p] - min(&smoothed[lo..hi]) > relative * smoothed[p]
        });
    }
    let refined: Vec<usize> = peaks
        .iter()
        .map(|&p| {
            let lo = p.saturating_sub(vicinity);
            let hi = (p + vicinity + 1).min(data.len());
            if lo >= hi {
                return p.min(data.len() - 1);
            }
            lo + argmax(&data[lo..hi])
        })
        .collect();
    let freqs = refined.iter().map(|&i| indices[i]).collect();
    (refined, freqs)
}

/// Shake&Tune's `identify_low_energy_zones`: (start, end, mean energy as % of the maximum), lowest first.
pub fn identify_low_energy_zones(power: &[f64], detection_threshold: f64) -> Vec<(usize, usize, f64)> {
    if power.is_empty() {
        return Vec::new();
    }
    let mean_energy = mean(power) + (max(power) - min(power)) / 4.;
    let threshold = mean_energy - detection_threshold * std(power);
    let mut valleys = Vec::new();
    let mut in_valley = false;
    let mut start = 0;
    for (i, &v) in power.iter().enumerate() {
        if !in_valley && v < threshold {
            in_valley = true;
            start = i;
        } else if in_valley && v >= threshold {
            in_valley = false;
            valleys.push((start, i));
        }
    }
    if in_valley {
        valleys.push((start, power.len() - 1));
    }
    let max_signal = max(power);
    let mut out: Vec<(usize, usize, f64)> = valleys
        .into_iter()
        .filter(|&(s, e)| e > s)
        .map(|(s, e)| (s, e, mean(&power[s..e]) / max_signal * 100.))
        .filter(|v| !v.2.is_nan())
        .collect();
    out.sort_by(|a, b| a.2.total_cmp(&b.2));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The power spectrum of a single mode, |H(f)|², with damping ratio zeta.
    fn single_mode(fr: f64, zeta: f64) -> (Vec<f64>, Vec<f64>) {
        let freqs: Vec<f64> = (0..4000).map(|i| i as f64 * 0.05).collect();
        let psd = freqs
            .iter()
            .map(|f| {
                let r = f / fr;
                1. / ((1. - r * r).powi(2) + (2. * zeta * r).powi(2))
            })
            .collect();
        (freqs, psd)
    }

    #[test]
    fn damping_ratio_comes_from_the_half_power_points() {
        for zeta in [0.03, 0.05, 0.08, 0.12, 0.2] {
            let (freqs, psd) = single_mode(48., zeta);
            let m = compute_mechanical_parameters(&psd, &freqs, None);
            let found = m.zeta.unwrap();
            assert!((found - zeta).abs() / zeta < 0.02, "zeta {zeta}: found {found}");
            // |H|² peaks at fr·√(1 − 2ζ²)
            assert!((m.fr.unwrap() - 48. * (1. - 2. * zeta * zeta).sqrt()).abs() < 0.1);
        }
    }

    #[test]
    fn peaks_near_the_start_stay_in_range() {
        // Upstream refines this peak to index 1 (2 + argmax - 3)
        let data = [1., 2., 9., 2., 1., 1., 1., 1., 1., 1.];
        let indices: Vec<f64> = (0..10).map(|i| i as f64 * 10.).collect();
        let (peaks, freqs) = detect_peaks(&data, &indices, 0., None, 3, 3);
        assert_eq!(peaks, [2]);
        assert_eq!(freqs, [20.]);
    }
}
