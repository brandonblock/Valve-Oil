//! Shake&Tune's belts comparison (`belts_computation.py`), with the offset table from each belt's own peaks
//! (Shake&Tune PR 283), no similarity for a flat spectrum (issue 268), and the lowest mechanical health range
//! including 0.

use serde_json::{json, Value};

use super::capture::Capture;
use super::common::detect_peaks;
use super::dsp::{calc_freq_response, corrcoef, interp, linspace, max, median, percentile};
use super::{param_f64, Output};

const PEAKS_DETECTION_THRESHOLD: f64 = 0.1;
const DC_MAX_PEAKS: f64 = 2.;
const DC_MAX_UNPAIRED_PEAKS_ALLOWED: usize = 0;
const ALPHABET: &str = "αβγδεζηθικλμνξοπρστυφχψω";

pub struct Signal {
    pub freqs: Vec<f64>,
    pub psd: Vec<f64>,
    pub peaks: Vec<usize>,
}

/// (index, frequency, power) of a peak
type Peak = (usize, f64, f64);

fn signal(capture: &mut Capture, name: &str, common: &[f64], max_freq: f64) -> Result<Signal, String> {
    let samples = capture.load(name)?;
    let cd = calc_freq_response(&samples)?.cut(max_freq);
    let psd = interp(common, &cd.freq_bins, &cd.psd_sum);
    let (peaks, _) = detect_peaks(&psd, common, PEAKS_DETECTION_THRESHOLD * max(&psd), None, 20, 15);
    Ok(Signal {
        freqs: common.to_vec(),
        psd,
        peaks,
    })
}

/// The belt a measurement is: the part of its name after the first "_" (upstream's `belt_A`), or the whole name.
fn belt_label(name: &str) -> String {
    let belt = name
        .split_once('_')
        .map(|(_, b)| b.split('_').next().unwrap_or(b))
        .unwrap_or(name);
    let info = match belt {
        "A" => " (axis 1,-1)",
        "B" => " (axis 1, 1)",
        _ => "",
    };
    format!("{belt}{info}")
}

pub fn pair_peaks(s1: &Signal, s2: &Signal) -> (Vec<(Peak, Peak)>, Vec<usize>, Vec<usize>) {
    let mut distances = Vec::new();
    for &p1 in &s1.peaks {
        for &p2 in &s2.peaks {
            distances.push((s1.freqs[p1] - s2.freqs[p2]).abs());
        }
    }
    let threshold = if distances.is_empty() {
        10.
    } else {
        let iqr = percentile(&distances, 75.) - percentile(&distances, 25.);
        (median(&distances) + 1.5 * iqr).min(10.)
    };
    let mut paired = Vec::new();
    let mut unpaired1 = s1.peaks.clone();
    let mut unpaired2 = s2.peaks.clone();
    while !unpaired1.is_empty() && !unpaired2.is_empty() {
        let mut min_distance = threshold + 1.;
        let mut pair = None;
        for &p1 in &unpaired1 {
            for &p2 in &unpaired2 {
                let d = (s1.freqs[p1] - s2.freqs[p2]).abs();
                if d < min_distance {
                    min_distance = d;
                    pair = Some((p1, p2));
                }
            }
        }
        let Some((p1, p2)) = pair else { break };
        paired.push(((p1, s1.freqs[p1], s1.psd[p1]), (p2, s2.freqs[p2], s2.psd[p2])));
        unpaired1.retain(|&p| p != p1);
        unpaired2.retain(|&p| p != p2);
    }
    (paired, unpaired1, unpaired2)
}

pub fn mhi_lut(mhi: f64) -> &'static str {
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

fn compute_mhi(similarity: f64, s1: &Signal, s2: &Signal, paired: usize, un1: &[usize], un2: &[usize]) -> &'static str {
    let highest = max(&s1.psd).max(max(&s2.psd));
    let mut mhi = similarity;
    if paired as f64 >= DC_MAX_PEAKS {
        mhi *= DC_MAX_PEAKS / paired as f64;
    }
    if un1.len() + un2.len() > DC_MAX_UNPAIRED_PEAKS_ALLOWED {
        let mut penalty = 0.;
        for &p in un1 {
            penalty += s1.psd[p] / highest * 30.;
        }
        for &p in un2 {
            penalty += s2.psd[p] / highest * 30.;
        }
        mhi -= penalty;
    }
    mhi_lut(mhi.clamp(0., 100.))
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
    let max_freq = param_f64(&params, "max_freq", 200.);
    let kinematics = params.get("kinematics").and_then(Value::as_str).map(str::to_string);
    let mut out = Output::default();
    let common = linspace(0., max_freq, 500);
    let s1 = signal(capture, &names[0], &common, max_freq)?;
    let s2 = signal(capture, &names[1], &common, max_freq)?;
    let (paired, un1, un2) = pair_peaks(&s1, &s2);

    let mut similarity = None;
    let mut mhi = None;
    if matches!(
        kinematics.as_deref(),
        Some("limited_corexy" | "corexy" | "limited_corexz" | "corexz")
    ) {
        let correlation = corrcoef(&s1.psd, &s2.psd);
        if correlation.is_finite() {
            let value = (correlation * 100.).clamp(0., 100.);
            out.say(&format!("Belts estimated similarity: {value:.1}%"));
            let health = compute_mhi(value, &s1, &s2, paired.len(), &un1, &un2);
            out.say(&format!("Mechanical health: {health}"));
            similarity = Some(value);
            mhi = Some(health);
        } else {
            out.say("Belts estimated similarity: n/a (a belt's spectrum is flat)");
            out.say("Mechanical health: n/a");
        }
    }

    let highest = max(&s1.psd).max(max(&s2.psd));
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
        json!({"freqs": s.freqs, "psd": s.psd, "peaks": s.peaks, "paired_peaks": paired_json,
            "unpaired_peaks": unpaired})
    };
    out.data = json!({
        "signal1": signal_json(&s1, &un1),
        "signal2": signal_json(&s2, &un2),
        "signal1_belt": belt_label(&names[0]),
        "signal2_belt": belt_label(&names[1]),
        "similarity_factor": similarity,
        "mhi": mhi,
        "offsets": offsets,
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
        assert_eq!(
            mhi_lut(55.5),
            "Acceptable mechanical health".replace("Acceptable", "Good").as_str()
        );
    }

    #[test]
    fn belt_labels_come_from_names() {
        assert_eq!(belt_label("A"), "A (axis 1,-1)");
        assert_eq!(belt_label("belt_B"), "B (axis 1, 1)");
        assert_eq!(belt_label("CoreXZ_X"), "X");
    }

    #[test]
    fn paired_peaks_keep_each_belts_own_values() {
        let freqs = vec![10., 20., 30., 40.];
        let s1 = Signal {
            freqs: freqs.clone(),
            psd: vec![1., 5., 1., 1.],
            peaks: vec![1],
        };
        let s2 = Signal {
            freqs,
            psd: vec![1., 1., 3., 1.],
            peaks: vec![2],
        };
        let (paired, _, _) = pair_peaks(&s1, &s2);
        assert_eq!(paired, [((1, 20., 5.), (2, 30., 3.))]);
    }
}
