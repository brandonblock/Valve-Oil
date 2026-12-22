//! The capture file Valve Oil's Klipper module writes while a tool records (`.vost`, version 1).
//!
//! A sequence of records, each one line of JSON ending in `\n`, a sample record followed by its samples:
//! - first: `{"format": "vo-shaketune-capture", "version": 1, "tool": ..., "created": ..., "params": {...}}`
//! - samples: `{"m": "<measurement>", "n": <count>}` and `count` × (time, x, y, z) as little-endian f64
//! - a vibrations pass's constant-speed window, in print time: `{"m": "<measurement>", "cruise": [t0, t1]}`, one
//!   record per pass
//! - an axes map move's rest windows before and after it, in print time:
//!   `{"m": "<measurement>", "rest": [[t0, t1], [t2, t3]]}`
//! - last: `{"end": true}`
//!
//! A capture without cruise or rest records analyzes as captures did before they existed.
//!
//! Reading indexes the records first and loads one measurement's samples when asked, so an analysis holds only the
//! measurements it is working on.

use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};

use serde_json::Value;

pub const FORMAT: &str = "vo-shaketune-capture";
pub const VERSION: u64 = 1;
const SAMPLE_BYTES: u64 = 32;
const MAX_HEADER: usize = 4 << 20;
const MAX_RECORD: usize = 64 << 10;
/// Several records, so a seek past one's samples mostly stays in the buffer
const BUFFER: usize = 64 << 10;

pub trait Source: Read + Seek {}
impl<T: Read + Seek> Source for T {}

/// One measurement's samples, a column each.
#[derive(Debug, Default, Clone)]
pub struct Samples {
    pub t: Vec<f64>,
    pub x: Vec<f64>,
    pub y: Vec<f64>,
    pub z: Vec<f64>,
}

impl Samples {
    pub fn len(&self) -> usize {
        self.t.len()
    }
}

/// A window of print time, (start, end).
pub type Window = (f64, f64);

struct Measurement {
    name: String,
    /// (offset of the first sample, sample count) of each record
    chunks: Vec<(u64, u64)>,
    cruise: Vec<Window>,
    rest: Vec<Window>,
}

impl Measurement {
    fn new(name: &str) -> Measurement {
        Measurement {
            name: name.to_string(),
            chunks: Vec::new(),
            cruise: Vec::new(),
            rest: Vec::new(),
        }
    }
}

fn window(value: &Value) -> Option<Window> {
    let pair = value.as_array()?;
    let (start, end) = match pair.as_slice() {
        [a, b] => (a.as_f64()?, b.as_f64()?),
        _ => return None,
    };
    (start.is_finite() && end.is_finite() && start < end).then_some((start, end))
}

pub struct Capture {
    pub tool: String,
    pub created: String,
    pub params: Value,
    measurements: Vec<Measurement>,
    source: BufReader<Box<dyn Source>>,
    /// Where `source` is
    position: u64,
}

impl Capture {
    pub fn open(source: Box<dyn Source>) -> Result<Capture, String> {
        Capture::open_as(source, FORMAT, "a Shake&Tune capture")
    }

    /// A capture in this record format with another `format` (and version 1), such as phase correction's.
    pub fn open_as(mut source: Box<dyn Source>, format: &str, what: &str) -> Result<Capture, String> {
        let size = source.seek(SeekFrom::End(0)).map_err(|e| e.to_string())?;
        source.rewind().map_err(|e| e.to_string())?;
        let mut reader = BufReader::with_capacity(BUFFER, source);
        let mut offset = 0;
        let header = read_line(&mut reader, &mut offset, MAX_HEADER)?.ok_or("The capture is empty.")?;
        if header.get("format").and_then(Value::as_str) != Some(format) {
            return Err(format!("The file isn't {what}."));
        }
        if header.get("version").and_then(Value::as_u64) != Some(VERSION) {
            return Err("The capture's version isn't one this analysis reads.".into());
        }
        let tool = header
            .get("tool")
            .and_then(Value::as_str)
            .ok_or("The capture names no tool.")?
            .to_string();
        let created = header.get("created").and_then(Value::as_str).unwrap_or("").to_string();
        let params = header
            .get("params")
            .cloned()
            .unwrap_or(Value::Object(Default::default()));
        if !params.is_object() {
            return Err("The capture's parameters aren't an object.".into());
        }
        let mut measurements: Vec<Measurement> = Vec::new();
        let mut ended = false;
        while let Some(record) = read_line(&mut reader, &mut offset, MAX_RECORD)? {
            if record.get("end").and_then(Value::as_bool) == Some(true) {
                ended = true;
                break;
            }
            let name = record
                .get("m")
                .and_then(Value::as_str)
                .ok_or("A capture record names no measurement.")?;
            let index = match measurements.iter().position(|m| m.name == name) {
                Some(i) => i,
                None => {
                    measurements.push(Measurement::new(name));
                    measurements.len() - 1
                }
            };
            if let Some(cruise) = record.get("cruise") {
                let cruise = window(cruise).ok_or("A capture's cruise record isn't a window of two times.")?;
                measurements[index].cruise.push(cruise);
                continue;
            }
            if let Some(rest) = record.get("rest") {
                let rest = rest
                    .as_array()
                    .map(|windows| windows.iter().map(window).collect::<Option<Vec<Window>>>())
                    .and_then(|w| w.filter(|w| w.len() == 2))
                    .ok_or("A capture's rest record isn't two windows of two times.")?;
                measurements[index].rest = rest;
                continue;
            }
            let count = record
                .get("n")
                .and_then(Value::as_u64)
                .ok_or("A capture record has no sample count.")?;
            let bytes = count.checked_mul(SAMPLE_BYTES).ok_or("A capture record is too long.")?;
            let end = offset.checked_add(bytes).ok_or("A capture record is too long.")?;
            if end > size {
                return Err("The capture is incomplete: its recording stopped partway.".into());
            }
            reader.seek_relative(bytes as i64).map_err(|e| e.to_string())?;
            measurements[index].chunks.push((offset, count));
            offset = end;
        }
        if !ended {
            return Err("The capture is incomplete: its recording stopped partway.".into());
        }
        Ok(Capture {
            tool,
            created,
            params,
            measurements,
            source: reader,
            position: offset,
        })
    }

    /// Names of the measurements with samples, in the order they were first recorded.
    pub fn names(&self) -> Vec<String> {
        self.measurements
            .iter()
            .filter(|m| !m.chunks.is_empty())
            .map(|m| m.name.clone())
            .collect()
    }

    fn measurement(&self, name: &str) -> Option<&Measurement> {
        self.measurements.iter().find(|m| m.name == name)
    }

    /// The constant-speed windows of a measurement's passes, in the order recorded. Empty when the capture has none.
    pub fn cruise(&self, name: &str) -> Vec<Window> {
        self.measurement(name).map(|m| m.cruise.clone()).unwrap_or_default()
    }

    /// The rest windows before and after a measurement's move, or None when the capture has none.
    pub fn rest(&self, name: &str) -> Option<[Window; 2]> {
        match self.measurement(name).map(|m| m.rest.as_slice()) {
            Some(&[before, after]) => Some([before, after]),
            _ => None,
        }
    }

    pub fn load(&mut self, name: &str) -> Result<Samples, String> {
        let chunks = match self.measurement(name) {
            Some(m) if !m.chunks.is_empty() => m.chunks.clone(),
            _ => return Err(format!("The capture has no measurement {name}.")),
        };
        let total: u64 = chunks.iter().map(|c| c.1).sum();
        let total = usize::try_from(total).map_err(|_| "A measurement is too long.")?;
        let mut samples = Samples {
            t: Vec::with_capacity(total),
            x: Vec::with_capacity(total),
            y: Vec::with_capacity(total),
            z: Vec::with_capacity(total),
        };
        let mut finite = true;
        let mut buffer = vec![0u8; 32 * 4096];
        for (offset, count) in chunks {
            self.source
                .seek_relative(offset as i64 - self.position as i64)
                .map_err(|e| e.to_string())?;
            self.position = offset + count * SAMPLE_BYTES;
            let mut left = count as usize;
            while left > 0 {
                let take = left.min(4096);
                let bytes = &mut buffer[..take * 32];
                self.source
                    .read_exact(bytes)
                    .map_err(|_| "The capture is incomplete.".to_string())?;
                for sample in bytes.chunks_exact(32) {
                    let value = |i: usize| f64::from_le_bytes(sample[i * 8..i * 8 + 8].try_into().unwrap());
                    let (t, x, y, z) = (value(0), value(1), value(2), value(3));
                    finite &= t.is_finite() && x.is_finite() && y.is_finite() && z.is_finite();
                    samples.t.push(t);
                    samples.x.push(x);
                    samples.y.push(y);
                    samples.z.push(z);
                }
                left -= take;
            }
        }
        if !finite {
            return Err(format!("Measurement {name} holds a value that isn't a number."));
        }
        Ok(samples)
    }
}

/// The JSON of the line at `offset`, which moves past it.
fn read_line(reader: &mut BufReader<Box<dyn Source>>, offset: &mut u64, limit: usize) -> Result<Option<Value>, String> {
    let mut line = Vec::new();
    let read = reader
        .by_ref()
        .take(limit as u64 + 1)
        .read_until(b'\n', &mut line)
        .map_err(|e| e.to_string())?;
    if read == 0 {
        return Ok(None);
    }
    *offset += read as u64;
    if line.last() != Some(&b'\n') {
        if line.len() > limit {
            return Err("A capture record is too long.".into());
        }
        return Err("The capture is incomplete: its recording stopped partway.".into());
    }
    serde_json::from_slice(&line)
        .map(Some)
        .map_err(|_| "The capture holds a record that isn't JSON.".into())
}

/// A capture's bytes, for tests and the reference cases.
#[cfg(test)]
pub fn write(tool: &str, params: &Value, measurements: &[(String, Samples)], end: bool) -> Vec<u8> {
    write_with(tool, params, measurements, &[], end)
}

/// A capture's bytes with `records` (cruise or rest records) after the samples.
#[cfg(test)]
pub fn write_with(
    tool: &str,
    params: &Value,
    measurements: &[(String, Samples)],
    records: &[Value],
    end: bool,
) -> Vec<u8> {
    let mut out = Vec::new();
    let header = serde_json::json!({"format": FORMAT, "version": VERSION, "tool": tool,
        "created": "2026-12-06T21:30:00", "params": params});
    out.extend_from_slice(header.to_string().as_bytes());
    out.push(b'\n');
    for (name, s) in measurements {
        // Two records per measurement, as batches arrive
        let half = s.len() / 2;
        for range in [0..half, half..s.len()] {
            out.extend_from_slice(serde_json::json!({"m": name, "n": range.len()}).to_string().as_bytes());
            out.push(b'\n');
            for i in range {
                for v in [s.t[i], s.x[i], s.y[i], s.z[i]] {
                    out.extend_from_slice(&v.to_le_bytes());
                }
            }
        }
    }
    for record in records {
        out.extend_from_slice(record.to_string().as_bytes());
        out.push(b'\n');
    }
    if end {
        out.extend_from_slice(b"{\"end\": true}\n");
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    fn samples(n: usize, base: f64) -> Samples {
        let mut s = Samples::default();
        for i in 0..n {
            s.t.push(i as f64);
            s.x.push(base + i as f64);
            s.y.push(-(i as f64));
            s.z.push(9810.);
        }
        s
    }

    #[test]
    fn reads_measurements_from_their_records() {
        let bytes = write(
            "belts",
            &serde_json::json!({"kinematics": "corexy"}),
            &[("A".into(), samples(5, 0.)), ("B".into(), samples(3, 100.))],
            true,
        );
        let mut capture = Capture::open(Box::new(Cursor::new(bytes))).unwrap();
        assert_eq!(capture.tool, "belts");
        assert_eq!(capture.names(), ["A", "B"]);
        let b = capture.load("B").unwrap();
        assert_eq!(b.x, [100., 101., 102.]);
        assert_eq!(capture.load("A").unwrap().y, [0., -1., -2., -3., -4.]);
    }

    #[test]
    fn reads_cruise_and_rest_windows() {
        let records = [
            serde_json::json!({"m": "C", "cruise": [1.0, 2.0]}),
            serde_json::json!({"m": "A", "cruise": [0.5, 1.5]}),
            serde_json::json!({"m": "A", "cruise": [2.5, 3.5]}),
            serde_json::json!({"m": "B", "rest": [[0.0, 0.4], [1.6, 2.0]]}),
        ];
        let bytes = write_with(
            "vibrations",
            &serde_json::json!({}),
            &[("A".into(), samples(5, 0.)), ("B".into(), samples(3, 100.))],
            &records,
            true,
        );
        let mut capture = Capture::open(Box::new(Cursor::new(bytes))).unwrap();
        // A measurement with windows and no samples isn't one to analyze
        assert_eq!(capture.names(), ["A", "B"]);
        assert_eq!(capture.cruise("A"), [(0.5, 1.5), (2.5, 3.5)]);
        assert!(capture.cruise("B").is_empty());
        assert_eq!(capture.rest("B"), Some([(0.0, 0.4), (1.6, 2.0)]));
        assert_eq!(capture.rest("A"), None);
        assert!(capture.load("C").is_err());
        assert_eq!(capture.load("A").unwrap().len(), 5);
    }

    #[test]
    fn refuses_malformed_windows() {
        for record in [
            serde_json::json!({"m": "A", "cruise": [2.0, 1.0]}),
            serde_json::json!({"m": "A", "cruise": [1.0]}),
            serde_json::json!({"m": "A", "rest": [[0.0, 1.0]]}),
        ] {
            let measurements = [("A".to_string(), samples(5, 0.))];
            let bytes = write_with("axes_map", &serde_json::json!({}), &measurements, &[record], true);
            assert!(Capture::open(Box::new(Cursor::new(bytes))).is_err());
        }
    }

    #[test]
    fn refuses_an_incomplete_capture() {
        let bytes = write("belts", &serde_json::json!({}), &[("A".into(), samples(5, 0.))], false);
        let error = Capture::open(Box::new(Cursor::new(bytes.clone()))).err().unwrap();
        assert!(error.contains("incomplete"), "{error}");
        let mut cut = write("belts", &serde_json::json!({}), &[("A".into(), samples(5, 0.))], true);
        cut.truncate(bytes.len() - 40);
        assert!(Capture::open(Box::new(Cursor::new(cut))).is_err());
        assert!(Capture::open(Box::new(Cursor::new(b"{\"format\": \"other\"}\n".to_vec()))).is_err());
    }
}
