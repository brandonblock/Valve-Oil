//! Shake&Tune's machine vibrations profile (`vibrations_computation.py`), with the speed × angle map interpolated
//! in one pass per motor, extrapolating linearly at both ends (Shake&Tune PR 279), and WobbleScope's corrections
//! (mjonuschat/wobblescope, GPL-3.0-or-later, `crates/core/src/vibrations/`, ported here):
//! - With the capture's cruise windows, each step's spectrum comes from the constant-speed part of its passes only.
//!   A step whose cruise is shorter than the usual window uses half of it, and one shorter still is left out, and the
//!   result lists both.
//! - The map's angles run from 0 up to but not including 360°, so a good angle range across 0° is one range, and an
//!   energy extrapolated below 0 is raised to 0.
//! - The speed curves are smoothed, and the speeds to avoid found, over a width in mm/s, so the speed increment only
//!   sets the resolution.
//! - Ranges end at their last point, a range of a single point is dropped, and no good speed range is reported in
//!   words (upstream stops with an error).
//! - The motor profile is smoothed over 8 Hz, weighted by the energy at each motor's own angle, and its resonance is
//!   the strongest peak that falls to half its height on both sides inside the range.
//! - Opposite sides of the map score 0% symmetry.

use std::f64::consts::PI;

use serde_json::{json, Map, Value};
use vo_common::pyjson::float_repr;

use super::capture::{Capture, Samples, Window};
use super::common::{detect_peaks, resonance_in_range};
use super::dsp::{
    calc_freq_response, calc_freq_response_stretches, convolve, corrcoef, interp, linspace, max, mean, min, std, trapz,
    trapz_unit, usual_window, var, CalibrationData, Mode, Welch,
};
use super::{param_f64, Output};

const PEAKS_DETECTION_THRESHOLD: f64 = 0.05;
const PEAKS_RELATIVE_HEIGHT_THRESHOLD: f64 = 0.04;
const SPEEDS_VALLEY_DETECTION_THRESHOLD: f64 = 0.7;
const SPEEDS_AROUND_PEAK_DELETION: f64 = 3.;
const ANGLES_VALLEY_DETECTION_THRESHOLD: f64 = 1.1;
/// Upstream's 15 and 10 points of the speed grid of a default run (2 to 200 mm/s in steps of 2, 600 points), in mm/s
const SPEED_SMOOTHING_MM_S: f64 = 15. * 198. / 599.;
const PEAK_WINDOW_MM_S: f64 = 10. * 198. / 599.;
const MOTOR_SMOOTHING_HZ: f64 = 8.;
const MIN_ZONE_POINTS: usize = 2;

/// The angle and speed in a measurement's name, `vib_an45_00sp2_00` for 45° at 2 mm/s.
pub fn angle_and_speed(name: &str) -> Option<(f64, f64)> {
    fn number(s: &str) -> Option<(f64, &str)> {
        let whole: String = s.chars().take_while(char::is_ascii_digit).collect();
        let rest = s[whole.len()..].strip_prefix('_')?;
        let frac: String = rest.chars().take_while(char::is_ascii_digit).collect();
        if whole.is_empty() || frac.is_empty() {
            return None;
        }
        let value: f64 = format!("{whole}.{frac}").parse().ok()?;
        Some((value, &rest[frac.len()..]))
    }
    let mut from = 0;
    while let Some(i) = name[from..].find("an") {
        let at = from + i + 2;
        if let Some((angle, rest)) = number(&name[at..]) {
            if let Some(rest) = rest.strip_prefix("sp") {
                if let Some((speed, _)) = number(rest) {
                    return Some((angle, speed));
                }
            }
        }
        from = at;
    }
    None
}

/// Speeds and their values for one angle, in the order they were measured.
type ByAngle = Vec<(f64, Vec<(f64, Vec<f64>)>)>;

fn entry<T: Clone>(map: &mut Vec<(f64, T)>, key: f64, empty: T) -> &mut T {
    match map.iter().position(|(k, _)| *k == key) {
        Some(i) => &mut map[i].1,
        None => {
            map.push((key, empty));
            &mut map.last_mut().unwrap().1
        }
    }
}

fn set<T>(map: &mut Vec<(f64, T)>, key: f64, value: T) {
    match map.iter().position(|(k, _)| *k == key) {
        Some(i) => map[i].1 = value,
        None => map.push((key, value)),
    }
}

fn get<T>(map: &[(f64, T)], key: f64) -> Option<&T> {
    map.iter().find(|(k, _)| *k == key).map(|(_, v)| v)
}

fn interp_extrapolated(targets: &[f64], speeds: &[f64], curve: &[f64]) -> Vec<f64> {
    if speeds.len() == 1 {
        return vec![curve[0]; targets.len()];
    }
    let n = speeds.len();
    let left = (curve[1] - curve[0]) / (speeds[1] - speeds[0]);
    let right = (curve[n - 1] - curve[n - 2]) / (speeds[n - 1] - speeds[n - 2]);
    let mut out = interp(targets, speeds, curve);
    for (o, &t) in out.iter_mut().zip(targets) {
        if t < speeds[0] {
            *o = curve[0] + (t - speeds[0]) * left;
        } else if t > speeds[n - 1] {
            *o = curve[n - 1] + (t - speeds[n - 1]) * right;
        }
    }
    out
}

/// The map's 720 angles, every half degree from 0 up to but not including 360, so 0° isn't there twice.
fn grid_angles() -> Vec<f64> {
    (0..720).map(|i| i as f64 * 0.5).collect()
}

/// (angles, speeds, vibrations as [angle][speed]). Below the lowest measured speed the energy goes on along the line
/// through the two lowest, which can fall below 0, so a negative sum is raised to 0.
fn dir_speed_spectrogram(
    measured_speeds: &[f64],
    sums: &[(f64, Vec<(f64, f64)>)],
    kinematics: &str,
    main_angles: &[f64; 2],
) -> (Vec<f64>, Vec<f64>, Vec<Vec<f64>>) {
    let angles = grid_angles();
    let speeds = linspace(min(measured_speeds), max(measured_speeds), measured_speeds.len() * 6);
    let curve = |angle: f64| -> Vec<f64> {
        let by_speed = get(sums, angle).map(Vec::as_slice).unwrap_or(&[]);
        measured_speeds
            .iter()
            .map(|&s| get(by_speed, s).copied().unwrap_or(0.))
            .collect()
    };
    let curve1 = curve(main_angles[0]);
    let curve2 = curve(main_angles[1]);
    let cartesian = !matches!(kinematics, "corexy" | "limited_corexy");
    let sqrt_2_inv = 1. / 2f64.sqrt();
    let mut out = Vec::with_capacity(angles.len());
    for &angle in &angles {
        let radians = angle * (PI / 180.0);
        let (cos, sin) = (radians.cos(), radians.sin());
        let (k1, k2) = if cartesian {
            (cos, sin)
        } else {
            ((cos + sin) * sqrt_2_inv, (cos - sin) * sqrt_2_inv)
        };
        let s1: Vec<f64> = speeds.iter().map(|s| (k1 * s).abs()).collect();
        let s2: Vec<f64> = speeds.iter().map(|s| (k2 * s).abs()).collect();
        let v1 = interp_extrapolated(&s1, measured_speeds, &curve1);
        let v2 = interp_extrapolated(&s2, measured_speeds, &curve2);
        out.push(v1.iter().zip(&v2).map(|(a, b)| (a + b).max(0.)).collect());
    }
    (angles, speeds, out)
}

fn angle_powers(spectrogram: &[Vec<f64>]) -> Vec<f64> {
    let powers: Vec<f64> = spectrogram.iter().map(|row| trapz_unit(row)).collect();
    let n = powers.len();
    let mut extended = powers[n - 9..].to_vec();
    extended.extend_from_slice(&powers);
    extended.extend_from_slice(&powers[..9]);
    let convolved = convolve(&extended, &[1. / 15.; 15], Mode::Same);
    convolved[9..convolved.len() - 9].to_vec()
}

/// An odd number of points, at least 1, spanning about `width` mm/s on a grid of `step`.
fn points(width: f64, step: f64) -> usize {
    ((width / step).round() as usize).max(1) | 1
}

/// (min, max, variance, vibration metric) per speed, each smoothed over about 5 mm/s, padded with its end values.
fn speed_powers(spectrogram: &[Vec<f64>], step: f64) -> [Vec<f64>; 4] {
    let speeds = spectrogram[0].len();
    let (mut mins, mut maxs, mut vars) = (Vec::new(), Vec::new(), Vec::new());
    for j in 0..speeds {
        let column: Vec<f64> = spectrogram.iter().map(|row| row[j]).collect();
        mins.push(min(&column));
        maxs.push(max(&column));
        vars.push(var(&column));
    }
    let (var_max, max_max) = (max(&vars), max(&maxs));
    let vars: Vec<f64> = vars.iter().map(|v| v / var_max * max_max).collect();
    let metric: Vec<f64> = maxs.iter().zip(&vars).map(|(a, b)| a * b).collect();
    let width = points(SPEED_SMOOTHING_MM_S, step);
    let smooth = |data: &[f64]| -> Vec<f64> {
        let half = width / 2;
        let mut padded = vec![data[0]; half];
        padded.extend_from_slice(data);
        padded.extend(std::iter::repeat_n(data[data.len() - 1], half));
        convolve(&padded, &vec![1. / width as f64; width], Mode::Valid)
    };
    [smooth(&mins), smooth(&maxs), smooth(&vars), smooth(&metric)]
}

/// A stretch of a curve below the quiet threshold: (start, end one past its last point, mean as % of the maximum).
type Zone = (usize, usize, f64);

/// `identify_low_energy_zones`' stretches below `mean + (max - min) / 4 - threshold × std`, with `end` one past the
/// last point (upstream ends a stretch that runs to the end at its last point and leaves that point out of the mean).
fn valleys(power: &[f64], threshold: f64) -> Vec<(usize, usize)> {
    let limit = mean(power) + (max(power) - min(power)) / 4. - threshold * std(power);
    let mut out = Vec::new();
    let mut start = None;
    for (i, &v) in power.iter().enumerate() {
        match start {
            None if v < limit => start = Some(i),
            Some(s) if v >= limit => {
                out.push((s, i));
                start = None;
            }
            _ => {}
        }
    }
    if let Some(s) = start {
        out.push((s, power.len()));
    }
    out
}

fn zone(power: &[f64], start: usize, end: usize) -> Option<Zone> {
    let energy = mean(&power[start..end]) / max(power) * 100.;
    (!energy.is_nan()).then_some((start, end, energy))
}

/// Lowest energy first. Zones of equal energy (a symmetric map has them) come by their start.
fn by_energy(mut zones: Vec<Zone>) -> Vec<Zone> {
    zones.sort_by(|a, b| (a.2 * 1e9).round().total_cmp(&(b.2 * 1e9).round()).then(a.0.cmp(&b.0)));
    zones
}

/// The quiet zones of `power`, lowest first, each at least two points (a single step isn't a range to aim for).
fn low_energy_zones(power: &[f64], threshold: f64) -> Vec<Zone> {
    by_energy(
        valleys(power, threshold)
            .into_iter()
            .filter(|(s, e)| e - s >= MIN_ZONE_POINTS)
            .filter_map(|(s, e)| zone(power, s, e))
            .collect(),
    )
}

/// [`low_energy_zones`] on a circular curve: a quiet stretch across the end and the start is one zone, whose `end` is
/// before its `start`.
fn low_energy_zones_circular(power: &[f64], threshold: f64) -> Vec<Zone> {
    let found = valleys(power, threshold);
    let n = power.len();
    let wraps = found.len() >= 2 && found[0].0 == 0 && found[found.len() - 1].1 == n;
    let mut zones = Vec::new();
    let inner = if wraps {
        let (last_start, first_end) = (found[found.len() - 1].0, found[0].1);
        let sum: f64 = power[last_start..].iter().sum::<f64>() + power[..first_end].iter().sum::<f64>();
        let energy = sum / (n - last_start + first_end) as f64 / max(power) * 100.;
        if !energy.is_nan() {
            zones.push((last_start, first_end, energy));
        }
        &found[1..found.len() - 1]
    } else {
        &found[..]
    };
    zones.extend(
        inner
            .iter()
            .filter(|(s, e)| e - s >= MIN_ZONE_POINTS)
            .filter_map(|&(s, e)| zone(power, s, e)),
    );
    by_energy(zones)
}

/// Upstream's `_filter_and_split_ranges`: `deletion` points either side of a peak are cut out of the zone it falls in,
/// pieces under two points are dropped, and overlapping zones merge with the lower energy. In order of speed.
fn filter_and_split(speeds: &[f64], good: &[Zone], peaks: &[(f64, usize)], deletion: usize) -> Vec<Zone> {
    let mut filtered = Vec::new();
    let piece = |filtered: &mut Vec<Zone>, start: usize, end: usize, energy: f64| {
        if start < end && end - start >= MIN_ZONE_POINTS {
            filtered.push((start, end, energy));
        }
    };
    for &(start, end, energy) in good {
        let (start_speed, end_speed) = (speeds[start], speeds[end - 1]);
        let mut inside: Vec<usize> = peaks
            .iter()
            .filter(|(s, _)| start_speed <= *s && *s <= end_speed)
            .map(|(_, i)| *i)
            .collect();
        if inside.is_empty() {
            filtered.push((start, end, energy));
            continue;
        }
        inside.sort();
        let mut current = start;
        for peak in inside {
            let before_end = current.max(peak.saturating_sub(deletion));
            piece(&mut filtered, current, before_end, energy);
            current = peak + deletion + 1;
        }
        piece(&mut filtered, current, end, energy);
    }
    filtered.sort_by_key(|r| r.0);
    let mut merged: Vec<Zone> = Vec::new();
    for current in filtered {
        match merged.last_mut() {
            Some(last) if current.0 <= last.1 => {
                last.1 = last.1.max(current.1);
                last.2 = last.2.min(current.2);
            }
            _ => merged.push(current),
        }
    }
    merged
}

/// How alike the map is on either side of the motors' midpoint, 0 to 100. Opposite sides (a negative correlation)
/// score 0, where upstream's power of a negative number gives NaN. A flat side has no correlation and stays NaN.
fn symmetry(spectrogram: &[Vec<f64>], main_angles: &[f64; 2]) -> f64 {
    let total = spectrogram.len();
    let half = total / 2;
    let mut extended: Vec<&Vec<f64>> = spectrogram[total - half..].iter().collect();
    extended.extend(spectrogram.iter());
    let midpoint = (main_angles[0] + main_angles[1]) / 2.;
    let split = (midpoint * (total as f64 / 360.) + half as f64) as usize;
    let segment = half / 2;
    let flat = |rows: &[&Vec<f64>]| -> Vec<f64> { rows.iter().flat_map(|r| r.iter().copied()).collect() };
    let s1 = flat(&extended[split - segment..split]);
    let s2 = flat(&extended[split..split + segment]);
    let correlation = corrcoef(&s1, &s2);
    if correlation < 0. {
        return 0.;
    }
    let biased = 100. * correlation.powf(0.75) + 10.;
    if biased.is_nan() {
        f64::NAN
    } else {
        biased.clamp(0., 100.)
    }
}

/// The moving average over `2 × half + 1` bins centred on each bin, the bins past either end taking the end's value,
/// so a flat profile stays flat.
fn smooth_edges(curve: &[f64], half: usize) -> Vec<f64> {
    let last = curve.len() as isize - 1;
    let width = (2 * half + 1) as f64;
    (0..curve.len() as isize)
        .map(|i| {
            (i - half as isize..=i + half as isize)
                .map(|j| curve[j.clamp(0, last) as usize])
                .sum::<f64>()
                / width
        })
        .collect()
}

/// The motor profile of each main angle, its speeds' mean PSD smoothed over about 8 Hz, and their average weighted by
/// the square of the energy at that angle times the square of the profile's area. Upstream smooths over 20 bins (31 Hz)
/// with zero padding, which widens the resonance, and reads the energy at row `angle` of a map with a row every half
/// degree, so at half the angle.
fn motor_profiles(
    target_freqs: &[f64],
    psds: &ByAngle,
    angles_energy: &[f64],
    main_angles: &[f64; 2],
) -> (Vec<(f64, Vec<f64>)>, Vec<f64>) {
    let step = match target_freqs {
        [first, .., last] => (last - first) / (target_freqs.len() - 1) as f64,
        _ => 1.,
    };
    let half = (MOTOR_SMOOTHING_HZ / step).round() as usize / 2;
    let mut profiles = Vec::new();
    let mut weighted = vec![0.; target_freqs.len()];
    let mut total_weight = 0.;
    for &angle in main_angles {
        let by_speed = get(psds, angle).unwrap();
        let mut sum_curve = vec![0.; target_freqs.len()];
        for (_, psd) in by_speed {
            for (s, p) in sum_curve.iter_mut().zip(psd) {
                *s += p;
            }
        }
        let count = by_speed.len() as f64;
        let averaged: Vec<f64> = sum_curve.iter().map(|v| v / count).collect();
        let profile = smooth_edges(&averaged, half);
        let row = (angle / 360. * angles_energy.len() as f64).round() as usize % angles_energy.len();
        let energy = angles_energy[row];
        let area = trapz(&profile, target_freqs);
        let weight = (energy * energy) * (area * area);
        for (w, p) in weighted.iter_mut().zip(&profile) {
            *w += p * weight;
        }
        total_weight += weight;
        profiles.push((angle, profile));
    }
    let global = if total_weight != 0. {
        weighted.iter().map(|w| w / total_weight).collect()
    } else {
        weighted
    };
    (profiles, global)
}

/// The Welch window for a step whose shortest constant-speed stretch has `shortest` samples: the usual one when it
/// fits, else the largest power of two that fits if that is at least half the usual one, else None (WobbleScope's
/// `stretch_window`).
fn stretch_window(fs: f64, shortest: usize) -> Option<usize> {
    let usual = usual_window(fs);
    if shortest >= usual {
        return Some(usual);
    }
    let fitting = shortest.checked_ilog2().map(|b| 1usize << b)?;
    (fitting >= usual / 2).then_some(fitting)
}

/// How a step's spectrum was made.
enum Cruise {
    /// The whole recording, as upstream does, for a capture without cruise windows
    Whole,
    /// The constant-speed windows, with the usual Welch window
    Full,
    /// The constant-speed windows, with half the usual Welch window or less
    Short,
    /// Too short a constant-speed window to analyze
    TooShort,
}

/// A step's spectrum, from its constant-speed windows when the capture has them.
fn step_response(
    welch: &mut Option<Welch>,
    samples: &Samples,
    cruise: &[Window],
) -> Result<(Cruise, Option<CalibrationData>), String> {
    if cruise.is_empty() {
        return Ok((Cruise::Whole, Some(calc_freq_response(welch, samples)?)));
    }
    let n = samples.len();
    if n < 2 {
        return Err("A measurement holds too few samples.".into());
    }
    let index = |t: f64| samples.t.partition_point(|&x| x < t);
    let stretches: Vec<std::ops::Range<usize>> = cruise
        .iter()
        .map(|&(t0, t1)| index(t0)..index(t1))
        .filter(|r| !r.is_empty())
        .collect();
    let fs = n as f64 / (samples.t[n - 1] - samples.t[0]);
    let Some(shortest) = stretches.iter().map(|r| r.len()).min() else {
        return Ok((Cruise::TooShort, None));
    };
    let Some(nfft) = stretch_window(fs, shortest) else {
        return Ok((Cruise::TooShort, None));
    };
    let kind = if nfft < usual_window(fs) {
        Cruise::Short
    } else {
        Cruise::Full
    };
    Ok((
        kind,
        Some(calc_freq_response_stretches(welch, samples, &stretches, nfft)?),
    ))
}

/// Python's repr of a JSON value, as upstream prints a motors' difference dict.
fn py_repr(value: &Value) -> String {
    match value {
        Value::Null => "None".into(),
        Value::Bool(b) => if *b { "True" } else { "False" }.into(),
        Value::Number(n) => match (n.as_i64(), n.as_f64()) {
            (Some(i), _) if !n.is_f64() => i.to_string(),
            (_, Some(f)) => float_repr(f),
            _ => n.to_string(),
        },
        Value::String(s) => format!("'{s}'"),
        Value::Array(a) => format!("[{}]", a.iter().map(py_repr).collect::<Vec<_>>().join(", ")),
        Value::Object(o) => {
            format!(
                "{{{}}}",
                o.iter()
                    .map(|(k, v)| format!("'{k}': {}", py_repr(v)))
                    .collect::<Vec<_>>()
                    .join(", ")
            )
        }
    }
}

/// Upstream's `Motor.compare_to`: the second motor's settings that differ, or None.
pub fn compare_motors(a: &Value, b: &Value) -> Option<Value> {
    fn keys<'a>(a: &'a Value, b: &'a Value) -> Vec<&'a String> {
        let mut k: Vec<&String> = a
            .as_object()
            .into_iter()
            .chain(b.as_object())
            .flat_map(|o| o.keys())
            .collect();
        k.sort();
        k.dedup();
        k
    }
    let empty = Value::Object(Map::new());
    let field = |m: &Value, f: &str| m.get(f).cloned().unwrap_or_else(|| empty.clone());
    let (ca, cb) = (field(a, "config"), field(b, "config"));
    let mut config = Map::new();
    for k in keys(&ca, &cb) {
        let (va, vb) = (ca.get(k), cb.get(k));
        if va != vb {
            config.insert(k.clone(), vb.cloned().unwrap_or(Value::Null));
        }
    }
    let (ra, rb) = (field(a, "registers"), field(b, "registers"));
    let mut registers = Map::new();
    for k in keys(&ra, &rb) {
        let (r1, r2) = (ra.get(k).unwrap_or(&empty), rb.get(k).unwrap_or(&empty));
        if r1 != r2 {
            let mut diffs = Map::new();
            for sub in keys(r1, r2) {
                let (v1, v2) = (r1.get(sub), r2.get(sub));
                if v1 != v2 {
                    diffs.insert(sub.clone(), v2.cloned().unwrap_or(Value::Null));
                }
            }
            if !diffs.is_empty() {
                registers.insert(k.clone(), Value::Object(diffs));
            }
        }
    }
    let mut out = Map::new();
    if !config.is_empty() {
        out.insert("config".into(), Value::Object(config));
    }
    if !registers.is_empty() {
        out.insert("registers".into(), Value::Object(registers));
    }
    (!out.is_empty()).then_some(Value::Object(out))
}

pub fn analyze(capture: &mut Capture) -> Result<Output, String> {
    let params = capture.params.clone();
    let kinematics = params
        .get("kinematics")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let main_angles: [f64; 2] = match kinematics.as_str() {
        "cartesian" | "limited_cartesian" | "corexz" | "limited_corexz" => [0., 90.],
        "corexy" | "limited_corexy" => [45., 135.],
        _ => {
            return Err("Only Cartesian, CoreXY and CoreXZ kinematics are supported by this tool at the moment!".into())
        }
    };
    let max_freq = param_f64(&params, "max_freq", 1000.);
    let mut out = Output::default();

    let mut psds: ByAngle = Vec::new();
    let mut sums: Vec<(f64, Vec<(f64, f64)>)> = Vec::new();
    let mut target_freqs: Option<Vec<f64>> = None;
    let mut cruise_windows = false;
    let mut short_speeds: Vec<f64> = Vec::new();
    let mut skipped_speeds: Vec<f64> = Vec::new();
    let mut welch = None;
    for name in capture.names() {
        let (angle, speed) =
            angle_and_speed(&name).ok_or_else(|| format!("Measurement {name} does not match the expected format."))?;
        let samples = capture.load(&name)?;
        let (kind, response) = step_response(&mut welch, &samples, &capture.cruise(&name))?;
        let listed = |speeds: &mut Vec<f64>| {
            if !speeds.contains(&speed) {
                speeds.push(speed);
            }
        };
        match kind {
            Cruise::Whole => {}
            Cruise::Full => cruise_windows = true,
            Cruise::Short => {
                cruise_windows = true;
                listed(&mut short_speeds);
            }
            Cruise::TooShort => {
                cruise_windows = true;
                listed(&mut skipped_speeds);
            }
        }
        let Some(response) = response else { continue };
        let response = response.cut(max_freq);
        let target = target_freqs.get_or_insert_with(|| response.freq_bins.clone());
        let psd = interp(target, &response.freq_bins, &response.psd_sum);
        set(entry(&mut psds, angle, Vec::new()), speed, psd);
        set(
            entry(&mut sums, angle, Vec::new()),
            speed,
            trapz(&response.psd_sum, &response.freq_bins),
        );
    }
    short_speeds.sort_by(f64::total_cmp);
    skipped_speeds.sort_by(f64::total_cmp);
    let target_freqs = target_freqs.ok_or("No valid data found in the provided measurements!")?;
    let mut measured_speeds: Vec<f64> = sums.iter().flat_map(|(_, s)| s.iter().map(|(k, _)| *k)).collect();
    measured_speeds.sort_by(f64::total_cmp);
    measured_speeds.dedup();
    for angle in main_angles {
        if get(&sums, angle).is_none() {
            return Err("Measurements not taken at the correct angles for the specified kinematics!".into());
        }
    }
    if measured_speeds.len() < 2 {
        return Err(
            "The vibrations profile needs at least two speeds with a constant-speed stretch to analyze.".into(),
        );
    }
    if !skipped_speeds.is_empty() {
        out.warn(&format!(
            "Left out {} mm/s, whose constant-speed stretch is too short to analyze.",
            listing(&skipped_speeds)
        ));
    }
    if !short_speeds.is_empty() {
        out.say(&format!(
            "Analyzed {} mm/s with half the usual window, as their constant-speed stretch is shorter than one.",
            listing(&short_speeds)
        ));
    }

    let (all_angles, all_speeds, spectrogram) =
        dir_speed_spectrogram(&measured_speeds, &sums, &kinematics, &main_angles);
    let step = all_speeds[1] - all_speeds[0];
    let all_angles_energy = angle_powers(&spectrogram);
    let [sp_min, sp_max, sp_var, metric] = speed_powers(&spectrogram, step);
    let (motor_profiles, global_profile) = motor_profiles(&target_freqs, &psds, &all_angles_energy, &main_angles);

    let symmetry_factor = symmetry(&spectrogram, &main_angles);
    if symmetry_factor.is_nan() {
        out.say("Machine estimated vibration symmetry: n/a");
    } else {
        out.say(&format!("Machine estimated vibration symmetry: {symmetry_factor:.1}%"));
    }

    // The window and vicinity are a width in mm/s, so the speed increment only sets the resolution
    let peak_points = ((PEAK_WINDOW_MM_S / step).round() as usize).max(1);
    let (peaks, peaks_speeds) = detect_peaks(
        &metric,
        &all_speeds,
        PEAKS_DETECTION_THRESHOLD * max(&metric),
        Some(PEAKS_RELATIVE_HEIGHT_THRESHOLD),
        peak_points,
        peak_points,
    );
    let formatted: Vec<String> = peaks_speeds.iter().map(|s| format!("{s:.1}")).collect();
    out.say(&format!(
        "Vibrations peaks detected: {} @ {} mm/s (avoid setting a speed near these values in your slicer print profile)",
        peaks.len(),
        formatted.join(", ")
    ));

    let good_speeds = low_energy_zones(&metric, SPEEDS_VALLEY_DETECTION_THRESHOLD);
    let deletion = (SPEEDS_AROUND_PEAK_DELETION / step) as usize;
    let mut peak_indices: Vec<(f64, usize)> = Vec::new();
    for (&s, &i) in peaks_speeds.iter().zip(&peaks) {
        if !peak_indices.iter().any(|(v, _)| *v == s) {
            peak_indices.push((s, i));
        }
    }
    let good_speeds = filter_and_split(&all_speeds, &good_speeds, &peak_indices, deletion);
    if good_speeds.is_empty() {
        out.warn("No speed range is quiet enough to recommend.");
    } else {
        out.say(&format!(
            "Lowest vibrations speeds ({} ranges sorted from best to worse):",
            good_speeds.len()
        ));
    }
    for (i, (start, end, _)) in good_speeds.iter().enumerate() {
        out.say(&format!(
            "{}: {:.1} to {:.1} mm/s",
            i + 1,
            all_speeds[*start],
            all_speeds[*end - 1]
        ));
    }

    let good_angles = low_energy_zones_circular(&all_angles_energy, ANGLES_VALLEY_DETECTION_THRESHOLD);
    out.say(&format!(
        "Lowest vibrations angles ({} ranges sorted from best to worse):",
        good_angles.len()
    ));
    for (i, (start, end, energy)) in good_angles.iter().enumerate() {
        out.say(&format!(
            "{}: {:.1}° to {:.1}° (mean vibrations energy: {energy:.2}% of max)",
            i + 1,
            all_angles[*start],
            all_angles[(*end + all_angles.len() - 1) % all_angles.len()]
        ));
    }

    let motors = params.get("motors").cloned().unwrap_or(Value::Null);
    let mut differences = None;
    if let Some([a, b]) = motors.as_array().map(Vec::as_slice) {
        differences = compare_motors(a, b);
        if let (Some(d), true) = (&differences, matches!(kinematics.as_str(), "corexy" | "limited_corexy")) {
            out.warn("Warning: motors have different TMC configurations!");
            out.say(&py_repr(d));
        }
    }

    let mechanical = resonance_in_range(&global_profile, &target_freqs, 30.);
    if mechanical.max_under_min_freq {
        out.warn(
            "[WARNING] There are a lot of low frequency vibrations that can alter the readings. This is probably due \
             to the test being performed at too high an acceleration!",
        );
        out.say(
            "Try lowering the ACCEL value and/or increasing the SIZE value before restarting the macro to ensure that \
             only constant speeds are being recorded and that the dynamic behavior of the machine is not affecting \
             the measurements",
        );
    }
    if let Some(fr) = mechanical.fr {
        match mechanical.zeta {
            Some(zeta) => out.say(&format!(
                "Motors have a main resonant frequency at {fr:.1}Hz with an estimated damping ratio of {zeta:.3}"
            )),
            None => out.say(&format!(
                "Motors have a main resonant frequency at {fr:.1}Hz but it was impossible to estimate a damping ratio."
            )),
        }
    }
    if mechanical.max_above_range {
        out.warn(&format!(
            "The motors' strongest vibration reaches the top of the analyzed range ({max_freq:.0} Hz), so a stronger \
             resonance may lie above it."
        ));
    }

    // Ranges end at their last point
    let ranges =
        |r: &[Zone], n: usize| -> Vec<Value> { r.iter().map(|(a, b, e)| json!([a, (b + n - 1) % n, e])).collect() };
    out.data = json!({
        "all_speeds": all_speeds,
        "all_angles": all_angles,
        "all_angles_energy": all_angles_energy,
        "good_speeds": ranges(&good_speeds, all_speeds.len()),
        "good_angles": ranges(&good_angles, all_angles.len()),
        "kinematics": kinematics,
        "accel": params.get("accel").cloned().unwrap_or(Value::Null),
        "motors": motors,
        "motors_config_differences": differences,
        "symmetry_factor": symmetry_factor,
        "spectrogram_data": spectrogram,
        "sp_min_energy": sp_min,
        "sp_max_energy": sp_max,
        "sp_variance_energy": sp_var,
        "vibration_metric": metric,
        "num_peaks": peaks.len(),
        "vibration_peaks": peaks,
        "target_freqs": target_freqs,
        "main_angles": main_angles,
        "global_motor_profile": global_profile,
        "motor_profiles": motor_profiles.iter().map(|(a, p)| json!([a, p])).collect::<Vec<_>>(),
        "max_freq": max_freq,
        "motor_fr": mechanical.fr,
        "motor_zeta": mechanical.zeta,
        "motor_res_idx": mechanical.index,
        "motor_above_range": mechanical.max_above_range,
        "cruise_windows": cruise_windows,
        "short_cruise_speeds": short_speeds,
        "skipped_speeds": skipped_speeds,
    });
    Ok(out)
}

/// Speeds as "12.5, 200".
fn listing(speeds: &[f64]) -> String {
    speeds.iter().map(|s| format!("{s}")).collect::<Vec<_>>().join(", ")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_give_angle_and_speed() {
        assert_eq!(angle_and_speed("vib_an45_00sp2_00"), Some((45., 2.)));
        assert_eq!(angle_and_speed("vib_an135_00sp12_50"), Some((135., 12.5)));
        assert_eq!(angle_and_speed("vib_45"), None);
    }

    #[test]
    fn interpolation_extrapolates_and_counts_missing_speeds_as_zero() {
        let speeds = [2., 4., 6.];
        assert_eq!(
            interp_extrapolated(&[0., 3., 8.], &speeds, &[10., 20., 40.]),
            [0., 15., 60.]
        );
        let sums = vec![
            (45., vec![(2., 1.), (6., 3.)]),
            (135., vec![(2., 1.), (4., 2.), (6., 3.)]),
        ];
        let (_, _, map) = dir_speed_spectrogram(&speeds, &sums, "corexy", &[45., 135.]);
        assert_eq!(map.len(), 720);
        assert_eq!(map[0].len(), 18);
    }

    #[test]
    fn motor_differences_name_the_second_motors_values() {
        let a = json!({"config": {"run_current": 1.2, "microsteps": 16}, "registers": {"CHOPCONF": {"toff": 3}}});
        let b = json!({"config": {"run_current": 1.0, "microsteps": 16}, "registers": {"CHOPCONF": {"toff": 4}}});
        let d = compare_motors(&a, &b).unwrap();
        assert_eq!(
            py_repr(&d),
            "{'config': {'run_current': 1.0}, 'registers': {'CHOPCONF': {'toff': 4}}}"
        );
        assert_eq!(compare_motors(&a, &a), None);
    }

    #[test]
    fn energy_extrapolated_below_zero_is_raised_to_zero() {
        // Below 10 mm/s the line through 10 and 20 mm/s goes negative
        let speeds = [10., 20.];
        let sums = vec![(45., vec![(10., 1.), (20., 10.)]), (135., vec![(10., 1.), (20., 10.)])];
        let (angles, _, map) = dir_speed_spectrogram(&speeds, &sums, "corexy", &[45., 135.]);
        assert!(map.iter().flatten().all(|v| *v >= 0.));
        assert!(map.iter().flatten().any(|v| *v == 0.));
        // Every half degree from 0, and 360 isn't 0 again
        assert_eq!((angles[0], angles[1], angles[719]), (0., 0.5, 359.5));
    }

    #[test]
    fn a_quiet_range_across_0_degrees_is_one_range() {
        let power: Vec<f64> = (0..720)
            .map(|i| {
                let a = i as f64 * 0.5;
                if !(20. ..340.).contains(&a) {
                    1.
                } else {
                    10. + (a / 40.).sin()
                }
            })
            .collect();
        let zones = low_energy_zones_circular(&power, 1.1);
        assert_eq!(zones.len(), 1, "{zones:?}");
        let (start, end, _) = zones[0];
        assert_eq!((start, end), (680, 40));
        // Upstream lists it as two ranges
        assert_eq!(low_energy_zones(&power, 1.1).len(), 2);
    }

    #[test]
    fn ranges_end_at_their_last_point_and_one_point_isnt_a_range() {
        let power = [5., 1., 1., 1., 5., 5., 1., 5., 5., 1., 1.];
        // [1, 4) and [9, 11), and the single point at 6 is dropped
        assert_eq!(
            low_energy_zones(&power, 0.)
                .iter()
                .map(|z| (z.0, z.1))
                .collect::<Vec<_>>(),
            [(1, 4), (9, 11)]
        );
    }

    #[test]
    fn no_good_speed_range_is_an_empty_list_not_an_error() {
        // Upstream fails on the empty list
        let speeds: Vec<f64> = (0..10).map(f64::from).collect();
        assert!(filter_and_split(&speeds, &[(3, 6, 1.)], &[(4., 4)], 3).is_empty());
        assert!(filter_and_split(&speeds, &[], &[], 3).is_empty());
    }

    #[test]
    fn opposite_sides_score_zero_symmetry() {
        let mut map = vec![vec![0.]; 720];
        for k in 0..180 {
            map[(630 + k) % 720][0] = k as f64;
            map[90 + k][0] = -(k as f64);
        }
        assert_eq!(symmetry(&map, &[0., 90.]), 0.);
        let flat = vec![vec![1.]; 720];
        assert!(symmetry(&flat, &[0., 90.]).is_nan());
    }

    #[test]
    fn the_motor_weight_is_read_at_each_motors_own_angle() {
        let freqs: Vec<f64> = (0..100).map(|i| i as f64 * 1.5625).collect();
        let bump = |at: f64| -> Vec<f64> { freqs.iter().map(|f| (-((f - at) / 3.).powi(2)).exp()).collect() };
        let psds: ByAngle = vec![(45., vec![(10., bump(40.))]), (135., vec![(10., bump(80.))])];
        // All the energy at 135° (row 270). Upstream reads rows 45 and 135, which are 22.5° and 67.5°.
        let mut energy = vec![0.; 720];
        energy[270] = 1.;
        let (_, global) = motor_profiles(&freqs, &psds, &energy, &[45., 135.]);
        let peak = global
            .iter()
            .enumerate()
            .fold(0, |b, (i, v)| if *v > global[b] { i } else { b });
        assert!((freqs[peak] - 80.).abs() < 2., "{}", freqs[peak]);
    }

    #[test]
    fn the_motor_profile_keeps_a_narrow_resonance_narrow() {
        let flat = vec![2.; 50];
        assert_eq!(smooth_edges(&flat, 2), flat);
        let mut spike = vec![0.; 50];
        spike[25] = 1.;
        // 8 Hz at 1.5625 Hz bins is 5 bins, where upstream's 20 bins spread it over 31 Hz
        let smoothed = smooth_edges(&spike, 2);
        assert_eq!(smoothed.iter().filter(|v| **v > 0.).count(), 5);
    }

    #[test]
    fn speeds_to_avoid_dont_depend_on_the_speed_increment() {
        let found = |step: f64| -> Vec<f64> {
            let speeds: Vec<f64> = (0..).map(|i| 2. + i as f64 * step).take_while(|s| *s <= 200.).collect();
            let metric: Vec<f64> = speeds
                .iter()
                .map(|s| 1. + 5. * (-((s - 60.) / 3.).powi(2)).exp() + 4. * (-((s - 70.) / 3.).powi(2)).exp())
                .collect();
            let n = ((PEAK_WINDOW_MM_S / step).round() as usize).max(1);
            detect_peaks(&metric, &speeds, 0.05 * max(&metric), Some(0.04), n, n).1
        };
        let (fine, coarse) = (found(1. / 3.), found(1.));
        assert_eq!(fine.len(), 2, "{fine:?}");
        assert_eq!(coarse.len(), 2, "{coarse:?}");
        for (a, b) in fine.iter().zip(&coarse) {
            assert!((a - b).abs() <= 1., "{fine:?} {coarse:?}");
        }
    }

    /// A step's recording: a quiet 50 Hz tone during `cruise`, and a loud 300 Hz one (the ramps and turnarounds)
    /// outside it.
    fn step(angle: f64, speed: f64, cruise: &[Window]) -> (String, Samples) {
        let fs = 1600.;
        let mut s = Samples::default();
        for i in 0..4800 {
            let t = 100. + i as f64 / fs;
            let quiet = cruise.iter().any(|&(a, b)| a <= t && t < b);
            let v = if quiet {
                100. * (2. * PI * 50. * t).sin() * (1. + speed / 100.)
            } else {
                2000. * (2. * PI * 300. * t).sin()
            };
            s.t.push(t);
            s.x.push(v);
            s.y.push(0.7 * v);
            s.z.push(9810.);
        }
        let name = format!("vib_an{angle:.2}sp{speed:.2}").replace('.', "_");
        (name, s)
    }

    fn cruise_capture(cruise: &[Window], speeds: &[f64], with_records: bool) -> Capture {
        let mut measurements = Vec::new();
        let mut records = Vec::new();
        for angle in [45., 135.] {
            for &speed in speeds {
                let (name, samples) = step(angle, speed, cruise);
                if with_records {
                    for &(a, b) in cruise {
                        records.push(json!({"m": name, "cruise": [a, b]}));
                    }
                }
                measurements.push((name, samples));
            }
        }
        let params = json!({"kinematics": "corexy", "accel": 3000.0, "max_freq": 1000.0});
        let bytes = super::super::capture::write_with("vibrations", &params, &measurements, &records, true);
        Capture::open(Box::new(std::io::Cursor::new(bytes))).unwrap()
    }

    /// The global motor profile's value nearest `freq`.
    fn profile_at(out: &Output, freq: f64) -> f64 {
        let freqs = out.data["target_freqs"].as_array().unwrap();
        let i = freqs
            .iter()
            .enumerate()
            .min_by(|a, b| {
                (a.1.as_f64().unwrap() - freq)
                    .abs()
                    .total_cmp(&(b.1.as_f64().unwrap() - freq).abs())
            })
            .unwrap()
            .0;
        out.data["global_motor_profile"][i].as_f64().unwrap()
    }

    #[test]
    fn only_the_constant_speed_part_of_each_pass_is_analyzed() {
        let cruise = [(100.4, 101.2), (101.6, 102.4)];
        let with = analyze(&mut cruise_capture(&cruise, &[20., 40.], true)).unwrap();
        // An older capture, without cruise windows, analyzes the whole recording as before
        let without = analyze(&mut cruise_capture(&cruise, &[20., 40.], false)).unwrap();
        assert_eq!(with.data["cruise_windows"], true);
        assert_eq!(without.data["cruise_windows"], false);
        assert!(profile_at(&with, 300.) < 0.01 * profile_at(&with, 50.));
        assert!(profile_at(&without, 300.) > profile_at(&without, 50.));
        assert_eq!(with.data["short_cruise_speeds"], json!([]));
        assert_eq!(with.data["skipped_speeds"], json!([]));
    }

    #[test]
    fn short_cruises_take_half_a_window_and_shorter_ones_are_left_out() {
        // 0.4 s holds half the usual 0.64 s window, so all the speeds are listed as short
        let short = analyze(&mut cruise_capture(
            &[(100.4, 100.8), (101.6, 102.0)],
            &[20., 40.],
            true,
        ))
        .unwrap();
        assert_eq!(short.data["short_cruise_speeds"], json!([20.0, 40.0]));
        let bins = short.data["target_freqs"].as_array().unwrap();
        assert!((bins[1].as_f64().unwrap() - 3.125).abs() < 0.01);
        // 0.2 s doesn't
        let none = analyze(&mut cruise_capture(&[(100.4, 100.6)], &[20., 40.], true));
        assert!(none.is_err());
        // A third speed whose cruise is too short
        let mut measurements: Vec<(String, Samples)> = Vec::new();
        let mut records = Vec::new();
        for angle in [45., 135.] {
            for (speed, cruise) in [(20., (100.4, 101.2)), (40., (100.4, 101.2)), (60., (100.4, 100.6))] {
                let (n, s) = step(angle, speed, &[cruise]);
                records.push(json!({"m": n, "cruise": [cruise.0, cruise.1]}));
                measurements.push((n, s));
            }
        }
        let params = json!({"kinematics": "corexy", "accel": 3000.0, "max_freq": 1000.0});
        let bytes = super::super::capture::write_with("vibrations", &params, &measurements, &records, true);
        let skipped = analyze(&mut Capture::open(Box::new(std::io::Cursor::new(bytes))).unwrap()).unwrap();
        assert_eq!(skipped.data["skipped_speeds"], json!([60.0]));
        assert!(
            skipped.warnings.iter().any(|w| w.starts_with("Left out 60 mm/s")),
            "{:?}",
            skipped.warnings
        );
        assert_eq!(skipped.data["all_speeds"].as_array().unwrap().len(), 12);
    }
}
