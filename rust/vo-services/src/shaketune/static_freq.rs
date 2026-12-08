//! Shake&Tune's static frequency excitation (`static_frequency_computation.py`): the spectrogram of the recording.

use serde_json::{json, Value};

use super::capture::Capture;
use super::dsp::spectrogram;
use super::{param_f64, Output};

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
    let samples = capture.load(first)?;
    let (pdata, bins, t) = spectrogram(&samples)?;
    let keep = t.iter().take_while(|&&f| f <= max_freq).count();
    let pdata: Vec<Vec<f64>> = pdata.into_iter().take(keep).collect();
    let field = |name: &str| params.get(name).cloned().unwrap_or(Value::Null);
    out.data = json!({
        "freq": field("freq"),
        "duration": field("duration"),
        "accel_per_hz": field("accel_per_hz"),
        "t": &t[..keep],
        "bins": bins,
        "pdata": pdata,
        "max_freq": max_freq,
    });
    Ok(out)
}
