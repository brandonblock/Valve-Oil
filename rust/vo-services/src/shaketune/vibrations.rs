//! Shake&Tune's machine vibrations profile (`vibrations_computation.py`), with the speed × angle map interpolated
//! in one pass per motor, extrapolating linearly at both ends (Shake&Tune PR 279).

use std::f64::consts::PI;

use serde_json::{json, Map, Value};
use vo_common::pyjson::float_repr;

use super::capture::Capture;
use super::common::{compute_mechanical_parameters, detect_peaks, identify_low_energy_zones};
use super::dsp::{calc_freq_response, convolve, corrcoef, interp, linspace, max, min, trapz, trapz_unit, var, Mode};
use super::{param_f64, Output};

const PEAKS_DETECTION_THRESHOLD: f64 = 0.05;
const PEAKS_RELATIVE_HEIGHT_THRESHOLD: f64 = 0.04;
const SPEEDS_VALLEY_DETECTION_THRESHOLD: f64 = 0.7;
const SPEEDS_AROUND_PEAK_DELETION: f64 = 3.;
const ANGLES_VALLEY_DETECTION_THRESHOLD: f64 = 1.1;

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

/// (angles, speeds, vibrations as [angle][speed])
fn dir_speed_spectrogram(
    measured_speeds: &[f64],
    sums: &[(f64, Vec<(f64, f64)>)],
    kinematics: &str,
    main_angles: &[f64; 2],
) -> (Vec<f64>, Vec<f64>, Vec<Vec<f64>>) {
    let angles = linspace(0., 360., 720);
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
        out.push(v1.iter().zip(&v2).map(|(a, b)| a + b).collect());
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

/// (min, max, variance, vibration metric) per speed, smoothed.
fn speed_powers(spectrogram: &[Vec<f64>]) -> [Vec<f64>; 4] {
    let speeds = spectrogram[0].len();
    let column = |j: usize| -> Vec<f64> { spectrogram.iter().map(|row| row[j]).collect() };
    let mins: Vec<f64> = (0..speeds).map(|j| min(&column(j))).collect();
    let maxs: Vec<f64> = (0..speeds).map(|j| max(&column(j))).collect();
    let vars: Vec<f64> = (0..speeds).map(|j| var(&column(j))).collect();
    let (var_max, max_max) = (max(&vars), max(&maxs));
    let vars: Vec<f64> = vars.iter().map(|v| v / var_max * max_max).collect();
    let metric: Vec<f64> = maxs.iter().zip(&vars).map(|(a, b)| a * b).collect();
    let smooth = |data: &[f64]| -> Vec<f64> {
        let window = 7;
        let mut padded = vec![data[0]; window];
        padded.extend_from_slice(data);
        padded.extend(std::iter::repeat_n(data[data.len() - 1], window));
        convolve(&padded, &[1. / 15.; 15], Mode::Valid)
    };
    [smooth(&mins), smooth(&maxs), smooth(&vars), smooth(&metric)]
}

fn filter_and_split(
    speeds: &[f64],
    good: &[(usize, usize, f64)],
    peaks: &[(f64, usize)],
    deletion: usize,
) -> Vec<(usize, usize, f64)> {
    let mut filtered = Vec::new();
    for &(start, end, energy) in good {
        let (start_speed, end_speed) = (speeds[start], speeds[end]);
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
            if current < before_end {
                filtered.push((current, before_end, energy));
            }
            current = peak + deletion + 1;
        }
        if current < end {
            filtered.push((current, end, energy));
        }
    }
    filtered.sort_by_key(|r| r.0);
    let mut merged: Vec<(usize, usize, f64)> = Vec::new();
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
    let biased = 100. * correlation.powf(0.75) + 10.;
    if biased.is_nan() {
        f64::NAN
    } else {
        biased.min(100.)
    }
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
    for name in capture.names() {
        let (angle, speed) =
            angle_and_speed(&name).ok_or_else(|| format!("Measurement {name} does not match the expected format."))?;
        let samples = capture.load(&name)?;
        let response = calc_freq_response(&samples)?.cut(max_freq);
        let target = target_freqs.get_or_insert_with(|| response.freq_bins.clone());
        let psd = interp(target, &response.freq_bins, &response.psd_sum);
        set(entry(&mut psds, angle, Vec::new()), speed, psd);
        set(
            entry(&mut sums, angle, Vec::new()),
            speed,
            trapz(&response.psd_sum, &response.freq_bins),
        );
    }
    let target_freqs = target_freqs.ok_or("No valid data found in the provided measurements!")?;
    let mut measured_speeds: Vec<f64> = sums.iter().flat_map(|(_, s)| s.iter().map(|(k, _)| *k)).collect();
    measured_speeds.sort_by(f64::total_cmp);
    measured_speeds.dedup();
    for angle in main_angles {
        if get(&sums, angle).is_none() {
            return Err("Measurements not taken at the correct angles for the specified kinematics!".into());
        }
    }

    let (all_angles, all_speeds, spectrogram) =
        dir_speed_spectrogram(&measured_speeds, &sums, &kinematics, &main_angles);
    let all_angles_energy = angle_powers(&spectrogram);
    let [sp_min, sp_max, sp_var, metric] = speed_powers(&spectrogram);

    // Motor profiles
    let conv = [1. / 20.; 20];
    let mut motor_profiles: Vec<(f64, Vec<f64>)> = Vec::new();
    let mut weighted = vec![0.; target_freqs.len()];
    let mut total_weight = 0.;
    for angle in main_angles {
        let by_speed = get(&psds, angle).unwrap();
        let mut sum_curve = vec![0.; target_freqs.len()];
        for (_, psd) in by_speed {
            for (s, p) in sum_curve.iter_mut().zip(psd) {
                *s += p;
            }
        }
        let count = by_speed.len() as f64;
        let averaged: Vec<f64> = sum_curve.iter().map(|v| v / count).collect();
        let profile = convolve(&averaged, &conv, Mode::Same);
        let energy = all_angles_energy[angle as usize];
        let area = trapz(&profile, &target_freqs);
        let weight = (energy * energy) * (area * area);
        for (w, p) in weighted.iter_mut().zip(&profile) {
            *w += p * weight;
        }
        total_weight += weight;
        motor_profiles.push((angle, profile));
    }
    let global_profile: Vec<f64> = if total_weight != 0. {
        weighted.iter().map(|w| w / total_weight).collect()
    } else {
        weighted
    };

    let symmetry_factor = symmetry(&spectrogram, &main_angles);
    if symmetry_factor.is_nan() {
        out.say("Machine estimated vibration symmetry: n/a");
    } else {
        out.say(&format!("Machine estimated vibration symmetry: {symmetry_factor:.1}%"));
    }

    let (peaks, peaks_speeds) = detect_peaks(
        &metric,
        &all_speeds,
        PEAKS_DETECTION_THRESHOLD * max(&metric),
        Some(PEAKS_RELATIVE_HEIGHT_THRESHOLD),
        10,
        10,
    );
    let formatted: Vec<String> = peaks_speeds.iter().map(|s| format!("{s:.1}")).collect();
    out.say(&format!(
        "Vibrations peaks detected: {} @ {} mm/s (avoid setting a speed near these values in your slicer print profile)",
        peaks.len(),
        formatted.join(", ")
    ));

    let good_speeds = identify_low_energy_zones(&metric, SPEEDS_VALLEY_DETECTION_THRESHOLD);
    let deletion = (SPEEDS_AROUND_PEAK_DELETION / (all_speeds[1] - all_speeds[0])) as usize;
    let peak_indices: Vec<(f64, usize)> = peaks_speeds
        .iter()
        .map(|&s| (s, all_speeds.iter().position(|&v| v == s).unwrap_or(0)))
        .collect();
    let good_speeds = filter_and_split(&all_speeds, &good_speeds, &peak_indices, deletion);
    out.say(&format!(
        "Lowest vibrations speeds ({} ranges sorted from best to worse):",
        good_speeds.len()
    ));
    for (i, (start, end, _)) in good_speeds.iter().enumerate() {
        out.say(&format!(
            "{}: {:.1} to {:.1} mm/s",
            i + 1,
            all_speeds[*start],
            all_speeds[*end]
        ));
    }

    let good_angles = identify_low_energy_zones(&all_angles_energy, ANGLES_VALLEY_DETECTION_THRESHOLD);
    out.say(&format!(
        "Lowest vibrations angles ({} ranges sorted from best to worse):",
        good_angles.len()
    ));
    for (i, (start, end, energy)) in good_angles.iter().enumerate() {
        out.say(&format!(
            "{}: {:.1}° to {:.1}° (mean vibrations energy: {energy:.2}% of max)",
            i + 1,
            all_angles[*start],
            all_angles[*end]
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

    let mechanical = compute_mechanical_parameters(&global_profile, &target_freqs, Some(30.));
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

    let ranges = |r: &[(usize, usize, f64)]| -> Vec<Value> { r.iter().map(|(a, b, e)| json!([a, b, e])).collect() };
    out.data = json!({
        "all_speeds": all_speeds,
        "all_angles": all_angles,
        "all_angles_energy": all_angles_energy,
        "good_speeds": ranges(&good_speeds),
        "good_angles": ranges(&good_angles),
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
    });
    Ok(out)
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
}
