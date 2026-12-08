//! Shake&Tune's `helpers/common_func.py`.

use super::dsp::{argmax, convolve, mean, min, searchsorted_left, Mode};

/// What `compute_mechanical_parameters` finds: the resonant frequency, the damping ratio, the peak's index, whether
/// the spectrum's maximum lies below `min_freq`, and whether the strongest bin never falls to half its height above
/// it (so the peak goes on beyond the spectrum).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Mechanical {
    pub fr: Option<f64>,
    pub zeta: Option<f64>,
    pub index: Option<usize>,
    pub max_under_min_freq: bool,
    pub max_above_range: bool,
}

/// Shake&Tune's `compute_mechanical_parameters`, with the half-power points at half the peak of the power spectrum
/// (upstream takes max/√2, which reads damping about 36% low: Shake&Tune issue 147).
pub fn compute_mechanical_parameters(psd: &[f64], freqs: &[f64], min_freq: Option<f64>) -> Mechanical {
    let mut out = Mechanical {
        fr: None,
        zeta: None,
        index: None,
        max_under_min_freq: false,
        max_above_range: false,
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
    out.fr = Some(freqs[peak]);
    out.index = Some(peak);
    out.max_above_range = !psd[peak..].iter().any(|&p| p <= psd[peak] / 2.);
    out.zeta = damping_ratio(psd, freqs, peak, false);
    out
}

/// [`compute_mechanical_parameters`] with the resonance taken from the strongest peak that falls to half its height
/// on both sides inside the spectrum (WobbleScope's `estimate_resonance_in_range`). When the strongest bin is only the
/// slope of a peak above the spectrum's top it has no such points, and the next strongest peak that has them is used.
/// With none, the strongest bin is kept. `max_above_range` tells that the strongest bin was passed over or doesn't
/// fall to half its height above it.
pub fn resonance_in_range(psd: &[f64], freqs: &[f64], min_freq: f64) -> Mechanical {
    let strongest = compute_mechanical_parameters(psd, freqs, Some(min_freq));
    let Some(index) = strongest.index else {
        return strongest;
    };
    let resolved = |peak: usize| edges(psd, peak, false).is_some();
    if resolved(index) {
        return strongest;
    }
    let first = searchsorted_left(freqs, min_freq);
    let mut peaks: Vec<usize> = (first.max(1)..psd.len().saturating_sub(1))
        .filter(|&i| psd[i] > psd[i - 1] && psd[i] >= psd[i + 1] && resolved(i))
        .collect();
    peaks.sort_by(|a, b| psd[*b].total_cmp(&psd[*a]));
    let Some(&peak) = peaks.first() else {
        return strongest;
    };
    Mechanical {
        fr: Some(freqs[peak]),
        zeta: damping_ratio(psd, freqs, peak, false),
        index: Some(peak),
        max_above_range: true,
        ..strongest
    }
}

/// The resonance of an input shaper test: the strongest bin, with its damping ratio measured from a width that stops
/// where the spectrum turns up again towards a second peak (WobbleScope's `estimate_damping`). Upstream measures two
/// close peaks as one wide one.
pub fn shaper_resonance(psd: &[f64], freqs: &[f64]) -> Mechanical {
    let mut out = compute_mechanical_parameters(psd, freqs, None);
    if let Some(peak) = out.index {
        out.zeta = damping_ratio(psd, freqs, peak, true);
    }
    out
}

/// How far the spectrum must climb out of a dip, as a share of the peak, for the dip to be the valley before a second
/// peak and not a ripple on the peak's skirt.
const VALLEY_RISE: f64 = 0.1;

#[derive(Clone, Copy)]
enum Edge {
    /// The first bin at or below half the peak
    Half(usize),
    /// A local minimum still above half the peak, where the spectrum rises towards another peak
    Valley(usize),
}

/// Whether the dip at `at` of the smoothed spectrum is a valley: walking on (through `ahead`) it climbs at least a
/// tenth of the peak above the dip before it falls to `half`.
fn is_valley(smooth: &[f64], at: usize, ahead: impl Iterator<Item = usize>, half: f64, peak: f64) -> bool {
    let top = ahead
        .take_while(|&j| smooth[j] > half)
        .map(|j| smooth[j])
        .fold(smooth[at], f64::max);
    top - smooth[at] >= VALLEY_RISE * peak
}

/// A 3-bin moving average, the ends repeated.
fn smooth3(psd: &[f64]) -> Vec<f64> {
    let last = psd.len() - 1;
    (0..psd.len())
        .map(|i| (psd[i.saturating_sub(1)] + psd[i] + psd[(i + 1).min(last)]) / 3.)
        .collect()
}

/// The edges of the peak at `peak` at half its height. With `stop_at_valleys`, a walk that meets a valley ends there.
/// Valleys are judged on a 3-bin moving average of the spectrum, as a sweep's PSD ripples from bin to bin by more than
/// a tenth of the peak, which WobbleScope's rule would read as a valley next to the peak.
fn edges(psd: &[f64], peak: usize, stop_at_valleys: bool) -> Option<(Edge, Edge)> {
    let half = psd[peak] / 2.;
    if !stop_at_valleys {
        let below = psd[..peak].iter().rposition(|&p| p <= half)?;
        let above = psd[peak..].iter().position(|&p| p <= half)? + peak;
        return Some((Edge::Half(below), Edge::Half(above)));
    }
    let s = smooth3(psd);
    let below = (0..peak).rev().find_map(|i| {
        if psd[i] <= half {
            Some(Edge::Half(i))
        } else if i > 0 && s[i - 1] > s[i] && is_valley(&s, i, (0..i).rev(), half, psd[peak]) {
            Some(Edge::Valley(i))
        } else {
            None
        }
    })?;
    let above = (peak + 1..psd.len()).find_map(|i| {
        if psd[i] <= half {
            Some(Edge::Half(i))
        } else if i + 1 < psd.len() && s[i + 1] > s[i] && is_valley(&s, i, i + 1..psd.len(), half, psd[peak]) {
            Some(Edge::Valley(i))
        } else {
            None
        }
    })?;
    Some((below, above))
}

/// The damping ratio of the peak at `peak`, from its half-power bandwidth, or None when an edge is missing or the
/// formula has no real result.
fn damping_ratio(psd: &[f64], freqs: &[f64], peak: usize, stop_at_valleys: bool) -> Option<f64> {
    let fr = freqs[peak];
    let half = psd[peak] / 2.;
    let (lo, hi) = edges(psd, peak, stop_at_valleys)?;
    let f_lo = match lo {
        Edge::Half(lo) => freqs[lo] + (half - psd[lo]) * (freqs[lo + 1] - freqs[lo]) / (psd[lo + 1] - psd[lo]),
        Edge::Valley(lo) => freqs[lo],
    };
    let f_hi = match hi {
        Edge::Half(hi) => freqs[hi - 1] + (half - psd[hi - 1]) * (freqs[hi] - freqs[hi - 1]) / (psd[hi] - psd[hi - 1]),
        Edge::Valley(hi) => freqs[hi],
    };
    let bandwidth = f_hi - f_lo;
    let bw1 = (bandwidth / fr).powf(2.);
    let bw2 = (bandwidth / fr).powf(4.);
    let denominator = 4. + 4. * bw1 - bw2;
    let inner = 1. / denominator;
    if denominator == 0. || inner.is_nan() || inner < 0. {
        return None;
    }
    let rest = 0.5 - inner.sqrt();
    if rest.is_nan() || rest < 0. {
        return None;
    }
    Some(rest.sqrt())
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
    let mut refined: Vec<usize> = Vec::new();
    for &p in &peaks {
        let index = refine(data, p, vicinity);
        // Upstream lists a bin once for every smoothed peak that refines to it
        if !refined.contains(&index) {
            refined.push(index);
        }
    }
    let freqs = refined.iter().map(|&i| indices[i]).collect();
    (refined, freqs)
}

/// The largest value of `data` within `vicinity` of `p`, the first on ties.
fn refine(data: &[f64], p: usize, vicinity: usize) -> usize {
    let lo = p.saturating_sub(vicinity);
    let hi = (p + vicinity + 1).min(data.len());
    if lo >= hi {
        return p.min(data.len() - 1);
    }
    lo + argmax(&data[lo..hi])
}

/// Peaks over the whole length of `data` (WobbleScope's `detect_peaks_whole_prominent`, ported from
/// mjonuschat/wobblescope, GPL-3.0-or-later). Upstream's moving average starts `window / 2` bins in and never reaches
/// the last half window, so a peak near either end is missed. Here the average is centred on every bin (an even
/// window gives its two end bins half weight) and the curve is padded with its end values. A peak whose top is two
/// or more equal smoothed values is reported at the first of them. A peak must rise above `threshold`, and stand more
/// than `min_prominence` of its own smoothed height above the higher of the lowest points on either side before a
/// higher point, so a ripple on a flat stretch isn't one. Each peak is moved to the largest raw value within
/// `vicinity` bins and listed once.
pub fn detect_peaks_whole(
    data: &[f64],
    threshold: f64,
    window: usize,
    vicinity: usize,
    min_prominence: f64,
) -> Vec<usize> {
    if data.len() < 3 {
        return Vec::new();
    }
    let smoothed = smooth_centred(data, window.max(1));
    let mut peaks = Vec::new();
    for p in 1..smoothed.len() - 1 {
        if smoothed[p - 1] < smoothed[p]
            && smoothed[p] >= smoothed[p + 1]
            && smoothed[p] > threshold
            && prominence(&smoothed, p) > min_prominence * smoothed[p]
        {
            let index = refine(data, p, vicinity);
            if !peaks.contains(&index) {
                peaks.push(index);
            }
        }
    }
    peaks
}

fn smooth_centred(data: &[f64], window: usize) -> Vec<f64> {
    let half = window / 2;
    let last = data.len() - 1;
    let end_weight = if window.is_multiple_of(2) { 0.5 } else { 1. };
    (0..data.len())
        .map(|i| {
            let sum: f64 = (0..=2 * half)
                .map(|k| {
                    let at = (i + k).saturating_sub(half).min(last);
                    let weight = if k == 0 || k == 2 * half { end_weight } else { 1. };
                    weight * data[at]
                })
                .sum();
            sum / window as f64
        })
        .collect()
}

/// How far `smoothed[p]` stands above the higher of the lowest values reached on each side before a higher value or
/// the end of the curve.
fn prominence(smoothed: &[f64], p: usize) -> f64 {
    let top = smoothed[p];
    let side = |values: &mut dyn Iterator<Item = f64>| {
        let mut lowest = top;
        for v in values {
            if v > top {
                break;
            }
            lowest = lowest.min(v);
        }
        lowest
    };
    let left = side(&mut smoothed[..p].iter().rev().copied());
    let right = side(&mut smoothed[p + 1..].iter().copied());
    top - left.max(right)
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

    #[test]
    fn a_bin_is_listed_once() {
        // Two smoothed maxima that refine to the same raw peak
        let data = [0., 1., 0.5, 1.2, 0.4, 10., 0.4, 1.2, 0.5, 1., 0.];
        let indices: Vec<f64> = (0..11).map(f64::from).collect();
        let (peaks, _) = detect_peaks(&data, &indices, 0., None, 1, 5);
        assert_eq!(peaks, [5]);
    }

    #[test]
    fn the_motor_resonance_is_a_peak_inside_the_range() {
        // A resolved peak at 48 Hz, and the slope of a stronger one above the top
        let (freqs, mut psd) = single_mode(48., 0.05);
        for (f, p) in freqs.iter().zip(psd.iter_mut()) {
            *p += 400. * (f / 200.).powi(8);
        }
        let strongest = compute_mechanical_parameters(&psd, &freqs, Some(30.));
        assert!(strongest.fr.unwrap() > 199. && strongest.max_above_range);
        let found = resonance_in_range(&psd, &freqs, 30.);
        assert!((found.fr.unwrap() - 48.).abs() < 0.5, "{found:?}");
        assert!(found.zeta.is_some() && found.max_above_range);
    }

    #[test]
    fn the_shaper_damping_width_stops_in_the_valley_before_a_second_peak() {
        let (freqs, one) = single_mode(48., 0.05);
        let (_, two) = single_mode(54., 0.05);
        let psd: Vec<f64> = one.iter().zip(&two).map(|(a, b)| a + 0.9 * b).collect();
        let merged = compute_mechanical_parameters(&psd, &freqs, None).zeta.unwrap();
        let alone = shaper_resonance(&psd, &freqs).zeta.unwrap();
        assert!((alone - 0.05).abs() < 0.015, "{alone}");
        assert!(merged > 1.5 * alone, "{merged} {alone}");
    }
}
