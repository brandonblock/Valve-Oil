//! Shake&Tune's input shaper calibration (`shaper_computation.py`), with WobbleScope's corrections
//! (mjonuschat/wobblescope, GPL-3.0-or-later, `crates/core/src/fit.rs`, `resonance.rs` and `psd.rs`, ported here):
//! - The analysis reads up to 1.5 times the test's end frequency (never below `max_freq`), and the shaper search
//!   tries frequencies up to the end of the test when that is above 150 Hz. The result warns when the best shaper's
//!   frequency is the highest the search tried.
//! - A shaper whose formulas don't hold at the estimated damping ratio is listed with a warning, not fitted.
//! - The damping ratio's width stops where the spectrum turns up again towards a second peak, and comes from a PSD
//!   with twice the usual window when the sweep moves slowly enough that the longer window doesn't blur the peak.
//! - A recording with no signal is reported as flat.

use serde_json::{json, Value};

use super::capture::{Capture, Samples};
use super::common::{detect_peaks, shaper_resonance};
use super::dsp::{bit_length, calc_freq_response, max, psd, spectrogram, CalibrationData};
use super::shaper::{find_best_shaper, max_damping, top_test_freq, AUTOTUNE_SHAPERS, MAX_SHAPER_FREQ};
use super::{param_f64, param_opt_f64, Output};

const PEAKS_DETECTION_THRESHOLD: f64 = 0.05;
const PEAKS_EFFECT_THRESHOLD: f64 = 0.12;
const MAX_VIBRATIONS: f64 = 5.0;
/// How far above the test's end frequency the analysis reads, as a factor.
const SWEEP_CUTOFF_FACTOR: f64 = 1.5;
/// The most the sweep may move, in Hz, inside one window of the damping ratio's PSD.
const MAX_SWEEP_SMEAR_HZ: f64 = 1.3;

/// The frequencies the analysis reads up to and the shaper search tries below: (analysis, search).
fn frequency_limits(params: &Value, psd_reach: f64) -> (f64, f64) {
    let max_freq = param_f64(params, "max_freq", 200.);
    let tested = params
        .get("test_params")
        .and_then(|t| param_opt_f64(t, "max_freq"))
        .filter(|f| f.is_finite() && *f > 0.);
    match tested {
        Some(end) => (
            max_freq.max(end * SWEEP_CUTOFF_FACTOR),
            end.min(psd_reach).max(MAX_SHAPER_FREQ),
        ),
        None => (max_freq, MAX_SHAPER_FREQ),
    }
}

/// The normalized PSD the damping ratio is read from: with twice the usual window when the sweep moves at most
/// 1.3 Hz inside it, otherwise None.
fn damping_spectrum(samples: &Samples, hz_per_sec: Option<f64>) -> Option<CalibrationData> {
    let rate = hz_per_sec.filter(|r| r.is_finite() && *r > 0.)?;
    let n = samples.len();
    let fs = n as f64 / (samples.t[n - 1] - samples.t[0]);
    let window = (1usize << bit_length(fs * 0.5 - 1.)) * 2;
    if window as f64 / fs * rate > MAX_SWEEP_SMEAR_HZ || n <= window {
        return None;
    }
    let (freqs, px) = psd(&samples.x, fs, window);
    let (_, py) = psd(&samples.y, fs, window);
    let (_, pz) = psd(&samples.z, fs, window);
    let psd_sum = px.iter().zip(&py).zip(&pz).map(|((a, b), c)| a + b + c).collect();
    let mut data = CalibrationData {
        freq_bins: freqs,
        psd_sum,
        psd_x: px,
        psd_y: py,
        psd_z: pz,
    };
    data.normalize_to_frequencies();
    Some(data)
}

pub fn analyze(capture: &mut Capture) -> Result<Output, String> {
    let names = capture.names();
    let Some(first) = names.first() else {
        return Err("No valid data found in the provided measurements!".into());
    };
    let mut out = Output::default();
    if names.len() > 1 {
        out.say("Warning: incorrect number of measurements detected. Only the first one will be used!");
    }
    let params = capture.params.clone();
    let scv = param_f64(&params, "scv", 5.);
    let max_smoothing = param_opt_f64(&params, "max_smoothing");
    let samples = capture.load(first)?;
    let hz_per_sec = params.get("test_params").and_then(|t| param_opt_f64(t, "hz_per_sec"));

    // _calibrate_shaper
    let mut calibration = calc_freq_response(&samples)?;
    calibration.normalize_to_frequencies();
    let reach = calibration.freq_bins.last().copied().unwrap_or(0.);
    let (max_freq, search_end) = frequency_limits(&params, reach);
    let flat = !calibration
        .freq_bins
        .iter()
        .zip(&calibration.psd_sum)
        .any(|(f, p)| *f <= max_freq && *p > 0.);
    if flat {
        let (pdata, bins, t) = spectrogram(&samples)?;
        return Ok(flat_result(
            out,
            &params,
            &calibration.cut(max_freq),
            max_freq,
            (pdata, bins, t),
        ));
    }
    let mechanical = match damping_spectrum(&samples, hz_per_sec) {
        Some(long) => shaper_resonance(&long.psd_sum, &long.freq_bins),
        None => shaper_resonance(&calibration.psd_sum, &calibration.freq_bins),
    };
    let fr = mechanical.fr;
    let zeta = mechanical.zeta.unwrap_or(0.1);
    let (names, unfitted): (Vec<&str>, Vec<&str>) = AUTOTUNE_SHAPERS.iter().partition(|name| zeta < max_damping(name));
    let (choice, shapers) = find_best_shaper(
        &names,
        &calibration.freq_bins,
        &calibration.psd_sum,
        zeta,
        scv,
        max_smoothing,
        Some(max_freq),
        search_end,
    )
    .ok_or("No input shaper could be fitted to this measurement.")?;
    out.say(&format!(
        "Detected a square corner velocity of {scv:.1} and a damping ratio of {zeta:.3}. These values will be used to \
         compute the input shaper filter recommendations"
    ));
    for name in &unfitted {
        out.warn(&format!(
            "{} isn't fitted, because the damping ratio of {zeta:.3} is above the {} its formulas hold for",
            name.to_uppercase(),
            max_damping(name)
        ));
    }
    let top = top_test_freq(&choice.name, search_end);
    let at_search_limit = (choice.freq - top).abs() < 0.1;

    let (pdata, bins, t) = spectrogram(&samples)?;
    drop(samples);

    let cd = calibration.cut(max_freq);
    let freqs = &cd.freq_bins;
    let psd_max = max(&cd.psd_sum);
    let peaks_threshold = [PEAKS_DETECTION_THRESHOLD * psd_max, PEAKS_EFFECT_THRESHOLD * psd_max];
    let (peaks, peaks_freqs) = detect_peaks(&cd.psd_sum, freqs, peaks_threshold[0], None, 5, 3);
    let above = peaks.iter().filter(|&&p| cd.psd_sum[p] > peaks_threshold[1]).count();
    let formatted: Vec<String> = peaks_freqs.iter().map(|f| format!("{f:.1}")).collect();
    out.say(&format!(
        "Peaks detected on the graph: {} @ {} Hz ({above} above effect threshold)",
        peaks.len(),
        formatted.join(", ")
    ));

    let mut table = Vec::new();
    let mut shapers_json = Vec::new();
    let mut perf: Option<(&str, f64, f64)> = None; // name, accel, freq
    let mut perf_accel = 0.;
    let mut max_smoothing_computed: f64 = 0.;
    let mut klipper_freq = 0.;
    let mut klipper_accel = 0.;
    for s in &shapers {
        let vals = s.vals_on(freqs);
        table.push(
            json!({"type": s.name.to_uppercase(), "frequency": s.freq, "vibrations": s.vibrs,
            "smoothing": s.smoothing, "max_accel": s.max_accel}),
        );
        shapers_json.push(json!({"name": s.name, "freq": s.freq, "vals": vals, "vibrs": s.vibrs,
            "smoothing": s.smoothing, "score": s.score, "max_accel": s.max_accel}));
        max_smoothing_computed = max_smoothing_computed.max(s.smoothing);
        if s.name == choice.name {
            klipper_freq = s.freq;
            klipper_accel = s.max_accel;
        }
        if perf_accel < s.max_accel && s.vibrs * 100. < MAX_VIBRATIONS {
            perf = Some((&s.name, s.max_accel, s.freq));
            perf_accel = s.max_accel;
        }
    }

    out.say("Recommended filters:");
    let mut recommendations = Vec::new();
    let shaper_choices: Vec<String>;
    let mut recommended = Vec::new();
    match perf {
        Some((name, accel, freq)) if name != choice.name && accel >= klipper_accel => {
            let perf_line = format!("    -> For performance: {} @ {freq:.1} Hz", name.to_uppercase());
            let low_line = format!(
                "    -> For low vibrations: {} @ {klipper_freq:.1} Hz",
                choice.name.to_uppercase()
            );
            out.say(&format!("{perf_line} (with a damping ratio of {zeta:.3})"));
            out.say(&format!("{low_line} (with a damping ratio of {zeta:.3})"));
            recommendations.push(perf_line);
            recommendations.push(low_line);
            shaper_choices = vec![choice.name.to_uppercase(), name.to_uppercase()];
            recommended.push(json!({"role": "performance", "type": name, "freq": freq}));
            recommended.push(json!({"role": "low_vibrations", "type": choice.name, "freq": klipper_freq}));
        }
        _ => {
            let line = format!(
                "    -> Best shaper: {} @ {klipper_freq:.1} Hz",
                choice.name.to_uppercase()
            );
            out.say(&format!("{line} (with a damping ratio of {zeta:.3})"));
            recommendations.push(line);
            shaper_choices = vec![choice.name.to_uppercase()];
            recommended.push(json!({"role": "best", "type": choice.name, "freq": klipper_freq}));
        }
    }
    if at_search_limit {
        out.warn(&format!(
            "The best shaper is at {:.1} Hz, the highest frequency the search tried. The resonance may be higher, so \
             test up to a higher frequency.",
            choice.freq
        ));
    }

    let keep = t.iter().take_while(|&&f| f <= max_freq).count();
    let pdata: Vec<Vec<f64>> = pdata.into_iter().take(keep).collect();
    out.data = json!({
        "axis": params.get("axis").cloned().unwrap_or(Value::Null),
        "calibration_data": {"freq_bins": cd.freq_bins, "psd_sum": cd.psd_sum, "psd_x": cd.psd_x,
            "psd_y": cd.psd_y, "psd_z": cd.psd_z},
        "shapers": shapers_json,
        "shaper_table_data": {"shapers": table, "recommendations": recommendations, "damping_ratio": zeta},
        "shaper_choices": shaper_choices,
        "recommended": recommended,
        "peaks": peaks,
        "peaks_freqs": peaks_freqs,
        "peaks_threshold": peaks_threshold,
        "fr": fr,
        "zeta": zeta,
        "t": &t[..keep],
        "bins": bins,
        "pdata": pdata,
        "test_params": params.get("test_params").cloned().unwrap_or(Value::Null),
        "max_smoothing": max_smoothing,
        "scv": scv,
        "max_freq": max_freq,
        "max_scale": params.get("max_scale").cloned().unwrap_or(Value::Null),
        "compat": false,
        "max_smoothing_computed": max_smoothing_computed,
        "shaper_search_max_freq": search_end,
        "best_at_search_limit": at_search_limit,
        "unfitted_shapers": unfitted.iter().map(|n| json!({"name": n, "max_damping": max_damping(n)}))
            .collect::<Vec<_>>(),
        "flat": false,
    });
    Ok(out)
}

/// The result of a recording with no signal: its spectra and spectrogram, and no shapers.
fn flat_result(
    mut out: Output,
    params: &Value,
    cd: &CalibrationData,
    max_freq: f64,
    (pdata, bins, t): (Vec<Vec<f64>>, Vec<f64>, Vec<f64>),
) -> Output {
    out.warn("The recording is flat. The accelerometer measured no vibration, so no shaper can be fitted.");
    let keep = t.iter().take_while(|&&f| f <= max_freq).count();
    let pdata: Vec<Vec<f64>> = pdata.into_iter().take(keep).collect();
    out.data = json!({
        "axis": params.get("axis").cloned().unwrap_or(Value::Null),
        "calibration_data": {"freq_bins": cd.freq_bins, "psd_sum": cd.psd_sum, "psd_x": cd.psd_x,
            "psd_y": cd.psd_y, "psd_z": cd.psd_z},
        "shapers": [],
        "shaper_table_data": {"shapers": [], "recommendations": [], "damping_ratio": null},
        "shaper_choices": [],
        "recommended": [],
        "peaks": [],
        "peaks_freqs": [],
        "peaks_threshold": [0.0, 0.0],
        "fr": null,
        "zeta": null,
        "t": &t[..keep],
        "bins": bins,
        "pdata": pdata,
        "test_params": params.get("test_params").cloned().unwrap_or(Value::Null),
        "max_smoothing": param_opt_f64(params, "max_smoothing"),
        "scv": param_f64(params, "scv", 5.),
        "max_freq": max_freq,
        "max_scale": params.get("max_scale").cloned().unwrap_or(Value::Null),
        "compat": false,
        "max_smoothing_computed": 0.0,
        "shaper_search_max_freq": null,
        "best_at_search_limit": false,
        "unfitted_shapers": [],
        "flat": true,
    });
    out
}

#[cfg(test)]
mod tests {
    use super::super::reference::{measurement, synthetic};
    use super::*;

    /// A sweep from `f_start` to `f_end` at `hz_per_sec` through `modes` of (frequency, damping ratio, gain), with
    /// `tested` as the test's end frequency (null for none).
    fn sweep(f_start: f64, f_end: f64, hz_per_sec: f64, modes: Value, tested: impl Into<Value>) -> Output {
        let seconds = (f_end - f_start) / hz_per_sec;
        let spec = measurement(
            "X",
            1600.,
            seconds,
            5,
            json!({"sweep": {"f_start": f_start, "f_end": f_end, "accel_per_hz": 60.0, "modes": modes}}),
        );
        let params = json!({"axis": "x", "scv": 5.0, "max_smoothing": null, "max_freq": 200.0,
            "test_params": {"min_freq": f_start, "max_freq": tested.into(), "hz_per_sec": hz_per_sec}});
        analyze(&mut synthetic("input_shaper", params, &[spec], &[])).unwrap()
    }

    #[test]
    fn a_resonance_above_150_hz_is_searched_for() {
        let out = sweep(100., 220., 10., json!([[170.0, 0.05, 6.0]]), 220.);
        assert_eq!(out.data["shaper_search_max_freq"], json!(220.0));
        assert_eq!(out.data["max_freq"], json!(330.0));
        let best = out.data["recommended"].as_array().unwrap().last().unwrap()["freq"]
            .as_f64()
            .unwrap();
        assert!(best > 150., "{best}");
        let fr = out.data["fr"].as_f64().unwrap();
        assert!((fr - 170.).abs() < 3., "{fr}");
        assert_eq!(out.data["best_at_search_limit"], json!(false));
    }

    #[test]
    fn a_best_shaper_at_the_top_of_the_search_is_warned_about() {
        // A capture that doesn't record the test's end searches up to 150 Hz, below the resonance at 180 Hz
        let out = sweep(60., 200., 10., json!([[180.0, 0.05, 6.0]]), Value::Null);
        assert_eq!(out.data["shaper_search_max_freq"], json!(150.0));
        assert_eq!(
            out.data["best_at_search_limit"],
            json!(true),
            "{}",
            out.data["recommended"]
        );
        let warned = out
            .warnings
            .iter()
            .any(|w| w.contains("the highest frequency the search tried"));
        assert!(warned, "{:?}", out.warnings);
    }

    fn unfitted(out: &Output) -> Vec<String> {
        let names = out.data["unfitted_shapers"].as_array().unwrap();
        names.iter().map(|u| u["name"].as_str().unwrap().to_string()).collect()
    }

    #[test]
    fn shapers_that_cant_take_a_heavy_damping_are_listed_not_fitted() {
        // A mode with a damping ratio of 0.35 reads about 0.27 here, too much for 3hump_ei
        let out = sweep(10., 110., 9., json!([[50.0, 0.35, 6.0]]), 110.);
        let zeta = out.data["zeta"].as_f64().unwrap();
        assert!((0.2..0.3).contains(&zeta), "{zeta}");
        assert_eq!(unfitted(&out), ["3hump_ei"]);
        let fitted = out.data["shapers"].as_array().unwrap();
        let fitted: Vec<&str> = fitted.iter().map(|s| s["name"].as_str().unwrap()).collect();
        assert_eq!(fitted, ["zv", "mzv", "ei", "2hump_ei"]);
        let warned = out.warnings.iter().any(|w| w.starts_with("3HUMP_EI isn't fitted"));
        assert!(warned, "{:?}", out.warnings);
        // Heavier still, 2hump_ei and ei drop out too
        let out = sweep(10., 110., 9., json!([[50.0, 0.7, 6.0]]), 110.);
        let zeta = out.data["zeta"].as_f64().unwrap();
        assert!(zeta >= 0.3, "{zeta}");
        assert!(
            unfitted(&out).contains(&"2hump_ei".to_string()),
            "{zeta} {:?}",
            unfitted(&out)
        );
    }

    #[test]
    fn close_peaks_and_a_slow_sweep_read_the_first_peak_alone() {
        // At 1 Hz/s the damping ratio comes from the longer window, and its width stops in the valley before 57 Hz
        let modes = json!([[48.0, 0.05, 6.0], [57.0, 0.05, 5.0]]);
        let slow = sweep(30., 70., 1., modes.clone(), 70.).data["zeta"].as_f64().unwrap();
        let wide = {
            let spec = measurement(
                "X",
                1600.,
                40.,
                5,
                json!({"sweep": {"f_start": 30.0, "f_end": 70.0,
                "accel_per_hz": 60.0, "modes": modes}}),
            );
            let calibration = calc_freq_response(&super::super::reference::synth(&spec)).unwrap();
            let mut calibration = calibration;
            calibration.normalize_to_frequencies();
            super::super::common::compute_mechanical_parameters(&calibration.psd_sum, &calibration.freq_bins, None)
                .zeta
                .unwrap()
        };
        assert!(
            slow < 0.09 && wide > 1.3 * slow,
            "{slow} against upstream's width {wide}"
        );
    }

    #[test]
    fn an_all_zero_recording_is_reported_as_flat() {
        let spec = measurement("X", 1600., 3., 5, json!({"noise": 0.0, "gravity": [0.0, 0.0, 0.0]}));
        let params = json!({"axis": "x", "scv": 5.0, "max_freq": 200.0,
            "test_params": {"min_freq": 5.0, "max_freq": 100.0, "hz_per_sec": 1.0}});
        let out = analyze(&mut synthetic("input_shaper", params, &[spec], &[])).unwrap();
        assert_eq!(out.data["flat"], json!(true));
        assert_eq!(out.data["shapers"], json!([]));
        assert_eq!(out.warnings.len(), 1);
        assert!(out.data["pdata"]
            .as_array()
            .unwrap()
            .iter()
            .flat_map(|r| r.as_array().unwrap())
            .all(|v| v.as_f64() == Some(0.)));
    }
}
