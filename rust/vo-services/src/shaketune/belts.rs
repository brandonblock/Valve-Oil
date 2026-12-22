//! Shake&Tune's belts comparison (`belts_computation.py`), with WobbleScope's corrections (mjonuschat/wobblescope,
//! GPL-3.0-or-later, `crates/core/src/belts.rs`, ported here):
//! - Peaks, the similarity, and the offset and penalty normalization are read only inside the swept band, the test's
//!   `min_freq` to `max_freq` (5 Hz to `max_freq` without one). The curves still cover 0 to `max_freq`.
//! - Peaks are found on each belt's own PSD bins, smoothed over a width in Hz, so `max_freq` doesn't change them. A
//!   peak near either end is found where it is and listed once, and a ripple on a flat stretch isn't a peak.
//! - Pairs are at most 10 Hz apart (upstream's comparison makes it 11), numbered by rising frequency, and each pair's
//!   difference is read from each belt's own peak (Shake&Tune PR 283).
//! - A flat curve scores 0% similarity, and the lowest mechanical health range includes 0.
//! - The belts' strength is compared over 10 Hz windows, and three windows in a row where the same belt is more than
//!   1.25 times as strong lower the mechanical health.

use serde_json::{json, Value};

use super::capture::Capture;
use super::common::detect_peaks_whole;
use super::dsp::{calc_freq_response, corrcoef, interp, linspace, median, percentile, Welch};
use super::{param_opt_f64, Output};

/// A peak must rise above this share of its own curve's largest value in the band.
const PEAK_THRESHOLD: f64 = 0.1;
/// The moving average's width, in bins of the coarser of the two PSDs.
const PEAK_WINDOW_BINS: f64 = 5.;
/// How far a peak is moved to the largest raw value, in bins.
const PEAK_VICINITY_BINS: f64 = 4.;
/// How far a peak must stand above its surroundings, as a share of its own height.
const PEAK_PROMINENCE: f64 = 0.1;
/// The farthest apart two peaks pair, in Hz.
const PAIR_CAP_HZ: f64 = 10.;
/// The band's lower end without a sweep: Klipper's default `min_freq`.
const SWEEP_FLOOR_HZ: f64 = 5.;
const GRID_POINTS: usize = 500;
const DC_MAX_PEAKS: usize = 2;
const UNPAIRED_PENALTY: f64 = 30.;
/// The weaker belt's share of the stronger's power below which the mechanical health is scaled down.
const TOLERANCE: f64 = 0.8;
const IMBALANCE_WINDOW_HZ: f64 = 10.;
const IMBALANCE_RUN: usize = 3;
/// A window counts only when its stronger belt has more than this share of the median window's power.
const IMBALANCE_FLOOR: f64 = 0.05;
const ALPHABET: &str = "αβγδεζηθικλμνξοπρστυφχψω";

pub struct Signal {
    /// The common grid, 500 points from 0 to `max_freq`
    pub freqs: Vec<f64>,
    /// The PSD on the grid
    pub psd: Vec<f64>,
    /// (grid index, the frequency the peak was found at) of each peak, by rising frequency
    pub peaks: Vec<(usize, f64)>,
}

/// The belt's own PSD up to `max_freq`.
struct Spectrum {
    freqs: Vec<f64>,
    psd: Vec<f64>,
}

/// (grid index, frequency, power) of a peak
type Peak = (usize, f64, f64);

fn spectrum(welch: &mut Option<Welch>, capture: &mut Capture, name: &str, max_freq: f64) -> Result<Spectrum, String> {
    let samples = capture.load(name)?;
    let cd = calc_freq_response(welch, &samples)?.cut(max_freq);
    Ok(Spectrum {
        freqs: cd.freq_bins,
        psd: cd.psd_sum,
    })
}

/// The median gap between neighbouring bins, 0 with fewer than two.
fn bin_spacing(freqs: &[f64]) -> f64 {
    let gaps: Vec<f64> = freqs.windows(2).map(|w| w[1] - w[0]).collect();
    if gaps.is_empty() {
        0.
    } else {
        median(&gaps)
    }
}

fn in_band(f: f64, band: (f64, f64)) -> bool {
    f >= band.0 && f <= band.1
}

/// The largest value of `values` at the points of `freqs` inside the band, NaN when any is NaN.
fn band_max(freqs: &[f64], values: &[f64], band: (f64, f64)) -> f64 {
    freqs
        .iter()
        .zip(values)
        .filter(|(f, _)| in_band(**f, band))
        .fold(f64::NEG_INFINITY, |m, (_, &v)| {
            if m.is_nan() || v.is_nan() {
                f64::NAN
            } else {
                m.max(v)
            }
        })
}

fn signal(own: &Spectrum, grid: &[f64], bin: f64, band: (f64, f64)) -> Signal {
    let psd = interp(grid, &own.freqs, &own.psd);
    let spacing = bin_spacing(&own.freqs);
    let points = |bins: f64| {
        if spacing > 0. {
            ((bins * bin / spacing).round() as usize).max(1)
        } else {
            1
        }
    };
    let threshold = PEAK_THRESHOLD * band_max(&own.freqs, &own.psd, band);
    let step = (grid[grid.len() - 1] - grid[0]) / (grid.len() - 1) as f64;
    let mut peaks: Vec<(usize, f64)> = detect_peaks_whole(
        &own.psd,
        threshold,
        points(PEAK_WINDOW_BINS),
        points(PEAK_VICINITY_BINS),
        PEAK_PROMINENCE,
    )
    .into_iter()
    .map(|i| own.freqs[i])
    .filter(|&f| in_band(f, band))
    .map(|f| ((((f - grid[0]) / step).round() as usize).min(grid.len() - 1), f))
    .collect();
    peaks.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.total_cmp(&b.1)));
    peaks.dedup_by_key(|p| p.0);
    Signal {
        freqs: grid.to_vec(),
        psd,
        peaks,
    }
}

/// The belt a measurement is: the part of its name after the first "_" (upstream's `belt_A`), or the whole name.
fn belt_id(name: &str) -> &str {
    name.split_once('_')
        .map(|(_, b)| b.split('_').next().unwrap_or(b))
        .unwrap_or(name)
}

fn belt_label(name: &str) -> String {
    let belt = belt_id(name);
    let info = match belt {
        "A" => " (axis 1,-1)",
        "B" => " (axis 1, 1)",
        _ => "",
    };
    format!("{belt}{info}")
}

/// Pairs peaks closest first, at most `min(median + 1.5 × IQR of all cross distances, 10 Hz)` apart, and returns the
/// pairs by rising frequency with each belt's leftover peaks (grid indices).
pub fn pair_peaks(s1: &Signal, s2: &Signal) -> (Vec<(Peak, Peak)>, Vec<usize>, Vec<usize>) {
    let mut distances = Vec::new();
    for &(_, f1) in &s1.peaks {
        for &(_, f2) in &s2.peaks {
            distances.push((f1 - f2).abs());
        }
    }
    let threshold = if distances.is_empty() {
        PAIR_CAP_HZ
    } else {
        let iqr = percentile(&distances, 75.) - percentile(&distances, 25.);
        (median(&distances) + 1.5 * iqr).min(PAIR_CAP_HZ)
    };
    let mut pairs: Vec<((usize, f64), (usize, f64))> = Vec::new();
    let mut left1 = s1.peaks.clone();
    let mut left2 = s2.peaks.clone();
    loop {
        let mut min_distance = f64::INFINITY;
        let mut best = None;
        for (a, &(_, f1)) in left1.iter().enumerate() {
            for (b, &(_, f2)) in left2.iter().enumerate() {
                let d = (f1 - f2).abs();
                if d <= threshold && d < min_distance {
                    min_distance = d;
                    best = Some((a, b));
                }
            }
        }
        let Some((a, b)) = best else { break };
        pairs.push((left1.remove(a), left2.remove(b)));
    }
    pairs.sort_by(|a, b| a.0 .0.cmp(&b.0 .0).then(a.1 .0.cmp(&b.1 .0)));
    let paired = pairs
        .into_iter()
        .map(|((i, f1), (j, f2))| ((i, f1, s1.psd[i]), (j, f2, s2.psd[j])))
        .collect();
    (
        paired,
        left1.into_iter().map(|p| p.0).collect(),
        left2.into_iter().map(|p| p.0).collect(),
    )
}

pub fn mhi_lut(mhi: f64) -> &'static str {
    if mhi.is_nan() {
        return "Unknown mechanical health";
    }
    let mhi = mhi.clamp(0., 100.);
    let ranges = [
        (70., 100., "Excellent mechanical health"),
        (55., 70., "Good mechanical health"),
        (45., 55., "Acceptable mechanical health"),
        (30., 45., "Potential signs of a mechanical issue"),
        (15., 30., "Likely a mechanical issue"),
        (0., 15., "Mechanical issue detected"),
    ];
    ranges
        .iter()
        .find(|(lower, upper, _)| (*lower < mhi || (*lower == 0. && mhi == 0.)) && mhi <= *upper)
        .map(|r| r.2)
        .unwrap_or("Unknown mechanical health")
}

/// The most lopsided stretch of the band.
#[derive(Debug, Clone, PartialEq)]
pub struct Imbalance {
    /// "found", "none_found" (enough windows and no run), or "unavailable" (a band under 30 Hz, or fewer than three
    /// windows above the floor)
    pub state: &'static str,
    /// The median over the run's three windows of the weaker belt's power over the stronger's, 0 to 1. 1 unless found.
    pub figure: f64,
    /// 1 or 2, the stronger signal
    pub stronger: Option<usize>,
    pub from_hz: f64,
    pub to_hz: f64,
}

impl Imbalance {
    fn unscaled(state: &'static str) -> Imbalance {
        Imbalance {
            state,
            figure: 1.,
            stronger: None,
            from_hz: 0.,
            to_hz: 0.,
        }
    }
}

/// WobbleScope's `window_imbalance`. The band is split into 10 Hz windows from its lower end, and a belt's window
/// power is the sum of its grid values `lo <= f < hi`. A window counts when its stronger belt has more than 5% of the
/// median window's stronger power. A run is three counting windows in a row with the same stronger belt, and the run
/// with the lowest median ratio wins, the lowest frequency on a tie.
pub fn imbalance(grid: &[f64], psd1: &[f64], psd2: &[f64], band: (f64, f64)) -> Imbalance {
    let (start, end) = (band.0.max(grid[0]), band.1.min(grid[grid.len() - 1]));
    let span = end - start;
    if span.is_nan() || span < IMBALANCE_RUN as f64 * IMBALANCE_WINDOW_HZ {
        return Imbalance::unscaled("unavailable");
    }
    let count = (span / IMBALANCE_WINDOW_HZ).floor() as usize;
    // (lo, stronger signal, stronger power, weaker over stronger)
    let windows: Vec<(f64, Option<usize>, f64, f64)> = (0..count)
        .map(|k| {
            let lo = start + k as f64 * IMBALANCE_WINDOW_HZ;
            let hi = start + (k + 1) as f64 * IMBALANCE_WINDOW_HZ;
            let power = |psd: &[f64]| -> f64 {
                grid.iter()
                    .zip(psd)
                    .filter(|(f, _)| **f >= lo && **f < hi)
                    .map(|(_, v)| *v)
                    .sum()
            };
            let (a, b) = (power(psd1), power(psd2));
            let (stronger, strong, weak) = if a > b {
                (Some(1), a, b)
            } else if b > a {
                (Some(2), b, a)
            } else {
                (None, a, b)
            };
            (lo, stronger, strong, if strong > 0. { weak / strong } else { 1. })
        })
        .collect();
    let strong: Vec<f64> = windows.iter().map(|w| w.2).collect();
    let floor = IMBALANCE_FLOOR * median(&strong);
    let eligible: Vec<bool> = windows.iter().map(|w| w.2 > floor).collect();
    if eligible.iter().filter(|e| **e).count() < IMBALANCE_RUN {
        return Imbalance::unscaled("unavailable");
    }
    let mut best: Option<(f64, usize)> = None;
    for k in 0..=windows.len() - IMBALANCE_RUN {
        let run = &windows[k..k + IMBALANCE_RUN];
        let belt = run[0].1;
        if belt.is_none() || !(k..k + IMBALANCE_RUN).all(|i| eligible[i] && windows[i].1 == belt) {
            continue;
        }
        let ratios: Vec<f64> = run.iter().map(|w| w.3).collect();
        let figure = median(&ratios);
        if best.is_none_or(|(lowest, _)| figure < lowest) {
            best = Some((figure, k));
        }
    }
    match best {
        Some((figure, k)) => Imbalance {
            state: "found",
            figure,
            stronger: windows[k].1,
            from_hz: windows[k].0,
            to_hz: windows[k].0 + IMBALANCE_RUN as f64 * IMBALANCE_WINDOW_HZ,
        },
        None => Imbalance::unscaled("none_found"),
    }
}

/// Upstream's `_compute_mhi`, with the similarity scaled by `min(1, figure / 0.8)` and unpaired peaks weighed
/// against the band's highest value.
fn compute_mhi(
    similarity: f64,
    figure: f64,
    s1: &Signal,
    s2: &Signal,
    paired: usize,
    unpaired: (&[usize], &[usize]),
    highest: f64,
) -> &'static str {
    let mut mhi = similarity * (figure / TOLERANCE).min(1.);
    if paired >= DC_MAX_PEAKS {
        mhi *= DC_MAX_PEAKS as f64 / paired as f64;
    }
    let penalty: f64 = unpaired
        .0
        .iter()
        .map(|&p| s1.psd[p])
        .chain(unpaired.1.iter().map(|&p| s2.psd[p]))
        .fold(0., |sum, level| sum + level / highest * UNPAIRED_PENALTY);
    mhi_lut((mhi - penalty).clamp(0., 100.))
}

/// The band the test swept, from its `test_params`, or 5 Hz to `max_freq` without one.
fn swept_band(params: &Value, max_freq: f64) -> (f64, f64) {
    let test = params.get("test_params").unwrap_or(&Value::Null);
    match (param_opt_f64(test, "min_freq"), param_opt_f64(test, "max_freq")) {
        (Some(lo), Some(hi)) if lo.is_finite() && hi.is_finite() && lo < hi => (lo, hi),
        _ => (SWEEP_FLOOR_HZ, max_freq),
    }
}

pub fn analyze(capture: &mut Capture) -> Result<Output, String> {
    let names = capture.names();
    if names.len() != 2 {
        return Err(format!(
            "This tool needs 2 measurements to work with (one for each belt)! Currently, it has {} measurements",
            names.len()
        ));
    }
    let params = capture.params.clone();
    let max_freq = param_opt_f64(&params, "max_freq").unwrap_or(200.);
    let kinematics = params.get("kinematics").and_then(Value::as_str).map(str::to_string);
    let band = swept_band(&params, max_freq);
    let mut out = Output::default();
    let grid = linspace(0., max_freq, GRID_POINTS);
    let mut welch = None;
    let own1 = spectrum(&mut welch, capture, &names[0], max_freq)?;
    let own2 = spectrum(&mut welch, capture, &names[1], max_freq)?;
    // Both curves are smoothed over the same width in Hz, that of the coarser PSD
    let bin = bin_spacing(&own1.freqs).max(bin_spacing(&own2.freqs));
    let s1 = signal(&own1, &grid, bin, band);
    let s2 = signal(&own2, &grid, bin, band);
    drop((own1, own2));
    let (paired, un1, un2) = pair_peaks(&s1, &s2);
    let highest = {
        let (a, b) = (band_max(&grid, &s1.psd, band), band_max(&grid, &s2.psd, band));
        if a.is_nan() || b.is_nan() {
            f64::NAN
        } else {
            a.max(b)
        }
    };
    let balance = imbalance(&grid, &s1.psd, &s2.psd, band);

    let mut similarity = None;
    let mut mhi = None;
    if matches!(
        kinematics.as_deref(),
        Some("limited_corexy" | "corexy" | "limited_corexz" | "corexz")
    ) {
        let in_band: Vec<usize> = (0..grid.len()).filter(|&i| in_band(grid[i], band)).collect();
        let pick = |psd: &[f64]| -> Vec<f64> { in_band.iter().map(|&i| psd[i]).collect() };
        let correlation = if in_band.len() < 2 {
            f64::NAN
        } else {
            corrcoef(&pick(&s1.psd), &pick(&s2.psd))
        };
        // A flat curve has no correlation: a dead or stuck sensor is a failed test
        let value = if correlation.is_nan() {
            0.
        } else {
            (correlation * 100.).clamp(0., 100.)
        };
        out.say(&format!("Belts estimated similarity: {value:.1}%"));
        let health = compute_mhi(value, balance.figure, &s1, &s2, paired.len(), (&un1, &un2), highest);
        out.say(&format!("Mechanical health: {health}"));
        similarity = Some(value);
        mhi = Some(health);
    }
    let ids = [belt_id(&names[0]), belt_id(&names[1])];
    let lowers = balance.state == "found" && balance.figure < TOLERANCE;
    if let (true, Some(strong)) = (lowers, balance.stronger) {
        out.warn(&format!(
            "Belt {} has {:.1}x belt {}'s power from {:.0} to {:.0} Hz",
            ids[strong - 1],
            1. / balance.figure,
            ids[2 - strong],
            balance.from_hz,
            balance.to_hz
        ));
    }

    let letters: Vec<char> = ALPHABET.chars().collect();
    let offsets: Vec<Value> = paired
        .iter()
        .enumerate()
        .map(|(i, (a, b))| {
            json!({"label": letters.get(i).map(|c| c.to_string()).unwrap_or_else(|| (i + 1).to_string()),
                "frequency_offset": (b.1 - a.1).abs(), "amplitude_offset": ((b.2 - a.2) / highest * 100.).abs()})
        })
        .collect();
    let paired_json: Vec<Value> = paired
        .iter()
        .map(|(a, b)| json!([[a.0, a.1, a.2], [b.0, b.1, b.2]]))
        .collect();
    let signal_json = |s: &Signal, unpaired: &[usize]| {
        let peaks: Vec<usize> = s.peaks.iter().map(|p| p.0).collect();
        json!({"freqs": s.freqs, "psd": s.psd, "peaks": peaks, "paired_peaks": paired_json,
            "unpaired_peaks": unpaired})
    };
    let found = balance.state == "found";
    out.data = json!({
        "signal1": signal_json(&s1, &un1),
        "signal2": signal_json(&s2, &un2),
        "signal1_belt": belt_label(&names[0]),
        "signal2_belt": belt_label(&names[1]),
        "similarity_factor": similarity,
        "mhi": mhi,
        "offsets": offsets,
        "imbalance": {
            "state": balance.state,
            "stronger": balance.stronger.filter(|_| found).map(|s| ids[s - 1]),
            "ratio": found.then(|| 1. / balance.figure),
            "from_hz": found.then_some(balance.from_hz),
            "to_hz": found.then_some(balance.to_hz),
            "lowers_health": lowers,
        },
        "band": [band.0, band.1],
        "kinematics": kinematics,
        "test_params": params.get("test_params").cloned().unwrap_or(Value::Null),
        "max_freq": max_freq,
        "max_scale": params.get("max_scale").cloned().unwrap_or(Value::Null),
    });
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_perfect_zero_is_a_mechanical_issue_not_unknown() {
        assert_eq!(mhi_lut(0.), "Mechanical issue detected");
        assert_eq!(mhi_lut(15.), "Mechanical issue detected");
        assert_eq!(mhi_lut(100.), "Excellent mechanical health");
        assert_eq!(mhi_lut(55.5), "Good mechanical health");
        assert_eq!(mhi_lut(f64::NAN), "Unknown mechanical health");
    }

    #[test]
    fn belt_labels_come_from_names() {
        assert_eq!(belt_label("A"), "A (axis 1,-1)");
        assert_eq!(belt_label("belt_B"), "B (axis 1, 1)");
        assert_eq!(belt_label("CoreXZ_X"), "X");
    }

    fn signal_with(peaks: &[f64], psd: f64) -> Signal {
        let freqs: Vec<f64> = (0..200).map(f64::from).collect();
        Signal {
            psd: vec![psd; freqs.len()],
            peaks: peaks.iter().map(|&f| (f as usize, f)).collect(),
            freqs,
        }
    }

    #[test]
    fn paired_peaks_keep_each_belts_own_values() {
        let mut s1 = signal_with(&[20.], 1.);
        s1.psd[20] = 5.;
        let mut s2 = signal_with(&[30.], 1.);
        s2.psd[30] = 3.;
        let (paired, _, _) = pair_peaks(&s1, &s2);
        assert_eq!(paired, [((20, 20., 5.), (30, 30., 3.))]);
    }

    #[test]
    fn peaks_pair_at_ten_hz_and_not_beyond() {
        // Upstream compares `distance < threshold + 1`, which pairs up to 11 Hz
        let (paired, _, _) = pair_peaks(&signal_with(&[40.], 1.), &signal_with(&[50.], 1.));
        assert_eq!(paired.len(), 1);
        let (paired, un1, un2) = pair_peaks(&signal_with(&[40.], 1.), &signal_with(&[50.5], 1.));
        assert!(paired.is_empty());
        assert_eq!((un1, un2), (vec![40], vec![50]));
    }

    #[test]
    fn pairs_are_listed_by_rising_frequency() {
        // The 80 Hz pair matches exactly, so the closest-first match finds it first
        let (paired, _, _) = pair_peaks(&signal_with(&[50., 80.], 1.), &signal_with(&[52., 80.], 1.));
        let firsts: Vec<f64> = paired.iter().map(|p| p.0 .1).collect();
        assert_eq!(firsts, [50., 80.]);
    }

    /// A PSD on Klipper's 1.5625 Hz bins up to 250 Hz with a Gaussian 2 Hz wide at each (frequency, height).
    fn modes(modes: &[(f64, f64)]) -> Spectrum {
        let freqs: Vec<f64> = (0..=160).map(|i| i as f64 * 1.5625).collect();
        let psd = freqs
            .iter()
            .map(|f| {
                modes
                    .iter()
                    .map(|(at, h)| h * (-((f - at) / 2.).powi(2) / 2.).exp())
                    .sum()
            })
            .collect();
        Spectrum { freqs, psd }
    }

    fn peaks_of(own: &Spectrum, max_freq: f64, band: (f64, f64)) -> Vec<f64> {
        let grid = linspace(0., max_freq, GRID_POINTS);
        signal(own, &grid, 1.5625, band).peaks.iter().map(|p| p.1).collect()
    }

    #[test]
    fn peaks_dont_depend_on_max_freq() {
        // Modes 7 Hz apart: upstream's 20-point window is 4 Hz at 100 Hz and 8 Hz at 200 Hz
        let own = modes(&[(50., 1.), (57., 1.)]);
        assert_eq!(peaks_of(&own, 100., (5., 100.)), peaks_of(&own, 200., (5., 200.)));
    }

    #[test]
    fn peaks_at_the_edges_are_found_once() {
        // A peak in the first bins and one in the last stretch, which upstream's average never reaches
        let own = modes(&[(6.25, 1.), (196.875, 1.)]);
        let found = peaks_of(&own, 200., (5., 200.));
        assert_eq!(found, [6.25, 196.875]);
    }

    #[test]
    fn peaks_outside_the_band_are_left_out() {
        let own = modes(&[(50., 1.), (170., 20.)]);
        assert_eq!(peaks_of(&own, 200., (20., 120.)), [50.]);
    }

    #[test]
    fn a_ripple_on_a_plateau_isnt_a_peak() {
        // A shoulder from the peak to 100 Hz, rippling a little
        let mut own = modes(&[(50., 1.)]);
        for (f, p) in own.freqs.iter().zip(own.psd.iter_mut()) {
            if (45. ..100.).contains(f) {
                *p += 0.5 + 0.02 * (f * 0.6).sin();
            }
        }
        assert_eq!(peaks_of(&own, 200., (5., 200.)), [50.]);
    }

    #[test]
    fn a_belt_twice_as_strong_over_30_hz_is_an_imbalance() {
        let grid = linspace(0., 200., GRID_POINTS);
        let one: Vec<f64> = grid.iter().map(|f| 1. + (f / 7.).sin().abs()).collect();
        let mut two = one.clone();
        for (f, p) in grid.iter().zip(two.iter_mut()) {
            if (115. ..145.).contains(f) {
                *p *= 2.;
            }
        }
        let found = imbalance(&grid, &one, &two, (5., 195.));
        assert_eq!(found.state, "found");
        assert_eq!(found.stronger, Some(2));
        assert!((found.figure - 0.5).abs() < 1e-9, "{}", found.figure);
        assert_eq!((found.from_hz, found.to_hz), (115., 145.));
        // Within 25% the health isn't touched
        let even = imbalance(&grid, &one, &one, (5., 195.));
        assert_eq!(even.state, "none_found");
        assert_eq!(even.figure, 1.);
        assert_eq!(imbalance(&grid, &one, &two, (100., 125.)).state, "unavailable");
    }
}
