//! Shake&Tune's input shaper calibration (`shaper_computation.py`).

use serde_json::{json, Value};

use super::capture::Capture;
use super::common::{compute_mechanical_parameters, detect_peaks};
use super::dsp::{calc_freq_response, max, spectrogram};
use super::shaper::find_best_shaper;
use super::{param_f64, param_opt_f64, Output};

const PEAKS_DETECTION_THRESHOLD: f64 = 0.05;
const PEAKS_EFFECT_THRESHOLD: f64 = 0.12;
const MAX_VIBRATIONS: f64 = 5.0;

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
    let max_freq = param_f64(&params, "max_freq", 200.);
    let scv = param_f64(&params, "scv", 5.);
    let max_smoothing = param_opt_f64(&params, "max_smoothing");
    let samples = capture.load(first)?;

    // _calibrate_shaper
    let mut calibration = calc_freq_response(&samples)?;
    calibration.normalize_to_frequencies();
    let mechanical = compute_mechanical_parameters(&calibration.psd_sum, &calibration.freq_bins, None);
    let fr = mechanical.fr;
    let zeta = mechanical.zeta.unwrap_or(0.1);
    let (choice, shapers) = find_best_shaper(
        &calibration.freq_bins,
        &calibration.psd_sum,
        zeta,
        scv,
        max_smoothing,
        Some(max_freq),
    )
    .ok_or("No input shaper could be fitted to this measurement.")?;
    out.say(&format!(
        "Detected a square corner velocity of {scv:.1} and a damping ratio of {zeta:.3}. These values will be used to \
         compute the input shaper filter recommendations"
    ));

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
    });
    Ok(out)
}
