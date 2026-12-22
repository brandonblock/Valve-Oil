//! The result file: the analysis's data at 5 significant digits, with spectrograms max-pooled to at most 300 × 300
//! cells and the axes map's time series cut to at most 1000 points each.

use std::fs;
use std::io::Write;
use std::path::Path;

use serde_json::{json, Value};

use super::capture::Capture;
use super::Output;
use crate::phase_correction::num::significant;

pub const FORMAT: &str = "vo-shaketune-result";
pub const VERSION: u64 = 1;
const MAX_CELLS: usize = 300;
const MAX_POINTS: usize = 1000;

pub fn document(capture: &Capture, name: &str, found: Output) -> Value {
    let mut data = found.data;
    reduce(&capture.tool, &mut data);
    let mut document = json!({
        "format": FORMAT,
        "version": VERSION,
        "tool": capture.tool,
        "name": name,
        "created": capture.created,
        "params": capture.params,
        "summary": found.summary,
        "warnings": found.warnings,
        "data": null,
    });
    // Moved in, as json! copies what it is given
    document["data"] = data;
    round(&mut document);
    document
}

/// What Klipper's module reads of a result: its summary, its warnings, and the few `data` fields it keeps, so Klipper
/// never parses the charts' data.
pub const HEAD_DATA: [&str; 3] = ["axis", "recommended", "zeta"];

pub fn head(document: &Value) -> Value {
    let data = document["data"].as_object().map(|data| {
        HEAD_DATA
            .iter()
            .filter_map(|key| data.get(*key).map(|value| (key.to_string(), value.clone())))
            .collect::<serde_json::Map<_, _>>()
    });
    json!({
        "summary": document["summary"],
        "warnings": document["warnings"],
        "data": data.map_or(Value::Null, Value::Object),
    })
}

pub fn write(path: &Path, document: &Value) -> Result<(), String> {
    let text = serde_json::to_string(document).map_err(|e| e.to_string())?;
    let file_name = path
        .file_name()
        .and_then(|n| n.to_str())
        .ok_or("The result's path has no file name.")?;
    let temporary = path.with_file_name(format!(".{file_name}.tmp"));
    let written = (|| {
        let mut file = fs::File::create(&temporary)?;
        file.write_all(text.as_bytes())?;
        file.write_all(b"\n")?;
        file.sync_all()?;
        fs::rename(&temporary, path)
    })();
    written.map_err(|e| {
        let _ = fs::remove_file(&temporary);
        format!("Can't write the result {}: {e}", path.display())
    })
}

/// Pools and cuts the tool's large arrays in place.
pub fn reduce(tool: &str, data: &mut Value) {
    match tool {
        "input_shaper" | "static_freq" => pool_spectrogram(data, "pdata", "t", "bins", None),
        "vibrations" => pool_spectrogram(
            data,
            "spectrogram_data",
            "all_angles",
            "all_speeds",
            Some(("spectrogram_angles", "spectrogram_speeds")),
        ),
        "axes_map" => {
            for field in ["acceleration_data", "velocity_data"] {
                if let Some(Value::Array(axes)) = data.get_mut(field) {
                    for axis in axes.iter_mut() {
                        *axis = bucket_series(axis);
                    }
                }
            }
        }
        _ => {}
    }
}

fn floats(v: &Value) -> Vec<f64> {
    v.as_array()
        .map(|a| a.iter().map(|x| x.as_f64().unwrap_or(f64::NAN)).collect())
        .unwrap_or_default()
}

/// Max-pools `field` (rows along `row_axis`, columns along `column_axis`) to at most 300 × 300, and the axes to the
/// mean of each pooled range. With `separate`, the pooled axes go in those fields and the originals stay.
fn pool_spectrogram(data: &mut Value, field: &str, row_axis: &str, column_axis: &str, separate: Option<(&str, &str)>) {
    let Some(object) = data.as_object_mut() else { return };
    // Taken out, so each row's values are freed as its numbers are read
    let cells: Vec<Vec<f64>> = match object.get_mut(field).map(Value::take) {
        Some(Value::Array(rows)) => rows.into_iter().map(|row| floats(&row)).collect(),
        _ => Vec::new(),
    };
    let rows = floats(object.get(row_axis).unwrap_or(&Value::Null));
    let columns = floats(object.get(column_axis).unwrap_or(&Value::Null));
    let (pooled, pooled_rows, pooled_columns) = pool(&cells, &rows, &columns);
    object.insert(field.into(), json!(pooled));
    let (row_name, column_name) = separate.unwrap_or((row_axis, column_axis));
    object.insert(row_name.into(), json!(pooled_rows));
    object.insert(column_name.into(), json!(pooled_columns));
}

fn pool(cells: &[Vec<f64>], rows: &[f64], columns: &[f64]) -> (Vec<Vec<f64>>, Vec<f64>, Vec<f64>) {
    let r = cells.len();
    let c = cells.first().map_or(0, Vec::len);
    let kr = r.div_ceil(MAX_CELLS).max(1);
    let kc = c.div_ceil(MAX_CELLS).max(1);
    let means = |axis: &[f64], k: usize| -> Vec<f64> {
        axis.chunks(k)
            .map(|chunk| chunk.iter().sum::<f64>() / chunk.len() as f64)
            .collect()
    };
    let mut out = Vec::new();
    for block in cells.chunks(kr) {
        let mut row = Vec::new();
        for j in (0..c).step_by(kc) {
            let mut best = f64::NEG_INFINITY;
            for line in block {
                for v in &line[j..(j + kc).min(c)] {
                    best = best.max(*v);
                }
            }
            row.push(best);
        }
        out.push(row);
    }
    (out, means(rows, kr), means(columns, kc))
}

/// `[time, [x, y, z]]` with at most 1000 points: 500 ranges, each as its first and last time, with each series'
/// minimum then maximum in that range.
fn bucket_series(axis: &Value) -> Value {
    let time = floats(&axis[0]);
    let series: Vec<Vec<f64>> = axis[1]
        .as_array()
        .map(|s| s.iter().map(floats).collect())
        .unwrap_or_default();
    let n = time.len();
    if n <= MAX_POINTS {
        return axis.clone();
    }
    let buckets = MAX_POINTS / 2;
    let mut times = Vec::with_capacity(MAX_POINTS);
    let mut out: Vec<Vec<f64>> = vec![Vec::with_capacity(MAX_POINTS); series.len()];
    for b in 0..buckets {
        let (start, end) = (b * n / buckets, (b + 1) * n / buckets);
        if start >= end {
            continue;
        }
        times.push(time[start]);
        times.push(time[end - 1]);
        for (s, o) in series.iter().zip(out.iter_mut()) {
            let part = &s[start..end];
            o.push(part.iter().copied().fold(f64::INFINITY, f64::min));
            o.push(part.iter().copied().fold(f64::NEG_INFINITY, f64::max));
        }
    }
    json!([times, out])
}

/// A float at 5 significant digits; null where it isn't a number.
pub fn round_value(v: f64) -> Value {
    if !v.is_finite() {
        return Value::Null;
    }
    if v == 0. {
        return json!(0.0);
    }
    json!(significant(v, 5))
}

fn round(value: &mut Value) {
    match value {
        Value::Number(n) if n.is_f64() => *value = round_value(n.as_f64().unwrap_or(f64::NAN)),
        Value::Array(a) => a.iter_mut().for_each(round),
        Value::Object(o) => o.iter_mut().for_each(|(_, v)| round(v)),
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_head_holds_what_klipper_reads_and_no_charts() {
        let document = json!({
            "format": FORMAT, "summary": ["Recommended shaper: mzv @ 52.4 Hz"], "warnings": ["w"],
            "data": {"axis": "x", "recommended": {"performance": {"type": "mzv"}}, "zeta": 0.065,
                     "pdata": [[1.0, 2.0]], "bins": [1.0]},
        });
        assert_eq!(
            head(&document),
            json!({
                "summary": ["Recommended shaper: mzv @ 52.4 Hz"], "warnings": ["w"],
                "data": {"axis": "x", "recommended": {"performance": {"type": "mzv"}}, "zeta": 0.065},
            })
        );
        // A tool whose data has none of them, such as the belts', gives an empty data.
        let belts = json!({"summary": [], "warnings": [], "data": {"similarity": 0.9}});
        assert_eq!(head(&belts)["data"], json!({}));
    }

    #[test]
    fn rounds_to_five_significant_digits() {
        assert_eq!(round_value(42.18754), json!(42.188));
        assert_eq!(round_value(0.000123456), json!(0.00012346));
        assert_eq!(round_value(123456789.), json!(123460000.0));
        assert_eq!(round_value(f64::NAN), Value::Null);
    }

    #[test]
    fn pools_large_spectrograms() {
        let cells: Vec<Vec<f64>> = (0..700)
            .map(|i| (0..10).map(|j| (i * 10 + j) as f64).collect())
            .collect();
        let rows: Vec<f64> = (0..700).map(|i| i as f64).collect();
        let columns: Vec<f64> = (0..10).map(|j| j as f64).collect();
        let (out, r, c) = pool(&cells, &rows, &columns);
        assert_eq!((out.len(), out[0].len()), (234, 10));
        assert_eq!(out[0][0], 20.);
        assert_eq!(r[0], 1.);
        assert_eq!(c, columns);
    }

    #[test]
    fn buckets_long_series() {
        let time: Vec<f64> = (0..5000).map(|i| i as f64).collect();
        let x: Vec<f64> = (0..5000).map(|i| (i % 10) as f64).collect();
        let axis = json!([time, [x, x, x]]);
        let out = bucket_series(&axis);
        assert_eq!(out[0].as_array().unwrap().len(), 1000);
        assert_eq!(out[1][0][0], json!(0.0));
        assert_eq!(out[1][0][1], json!(9.0));
    }
}
