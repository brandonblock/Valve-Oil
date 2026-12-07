//! The capture file Valve Oil's Klipper module writes while a tool records (`.vost`, version 1).
//!
//! A sequence of records, each one line of JSON ending in `\n`, a sample record followed by its samples:
//! - first: `{"format": "vo-shaketune-capture", "version": 1, "tool": ..., "created": ..., "params": {...}}`
//! - samples: `{"m": "<measurement>", "n": <count>}` and `count` × (time, x, y, z) as little-endian f64
//! - last: `{"end": true}`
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

struct Measurement {
    name: String,
    /// (offset of the first sample, sample count) of each record
    chunks: Vec<(u64, u64)>,
}

pub struct Capture {
    pub tool: String,
    pub created: String,
    pub params: Value,
    measurements: Vec<Measurement>,
    source: BufReader<Box<dyn Source>>,
}

impl Capture {
    pub fn open(source: Box<dyn Source>) -> Result<Capture, String> {
        let mut reader = BufReader::new(source);
        let header = read_line(&mut reader, MAX_HEADER)?.ok_or("The capture is empty.")?;
        if header.get("format").and_then(Value::as_str) != Some(FORMAT) {
            return Err("The file isn't a Shake&Tune capture.".into());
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
        while let Some(record) = read_line(&mut reader, MAX_RECORD)? {
            if record.get("end").and_then(Value::as_bool) == Some(true) {
                ended = true;
                break;
            }
            let name = record
                .get("m")
                .and_then(Value::as_str)
                .ok_or("A capture record names no measurement.")?;
            let count = record
                .get("n")
                .and_then(Value::as_u64)
                .ok_or("A capture record has no sample count.")?;
            let offset = reader.stream_position().map_err(|e| e.to_string())?;
            let bytes = count.checked_mul(SAMPLE_BYTES).ok_or("A capture record is too long.")?;
            let end = offset.checked_add(bytes).ok_or("A capture record is too long.")?;
            let size = reader.seek(SeekFrom::End(0)).map_err(|e| e.to_string())?;
            if end > size {
                return Err("The capture is incomplete: its recording stopped partway.".into());
            }
            reader.seek(SeekFrom::Start(end)).map_err(|e| e.to_string())?;
            match measurements.iter_mut().find(|m| m.name == name) {
                Some(m) => m.chunks.push((offset, count)),
                None => measurements.push(Measurement {
                    name: name.to_string(),
                    chunks: vec![(offset, count)],
                }),
            }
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
        })
    }

    /// Measurement names in the order they were first recorded.
    pub fn names(&self) -> Vec<String> {
        self.measurements.iter().map(|m| m.name.clone()).collect()
    }

    pub fn load(&mut self, name: &str) -> Result<Samples, String> {
        let chunks = match self.measurements.iter().find(|m| m.name == name) {
            Some(m) => m.chunks.clone(),
            None => return Err(format!("The capture has no measurement {name}.")),
        };
        let total: u64 = chunks.iter().map(|c| c.1).sum();
        let total = usize::try_from(total).map_err(|_| "A measurement is too long.")?;
        let mut samples = Samples {
            t: Vec::with_capacity(total),
            x: Vec::with_capacity(total),
            y: Vec::with_capacity(total),
            z: Vec::with_capacity(total),
        };
        let mut buffer = vec![0u8; 32 * 4096];
        for (offset, count) in chunks {
            self.source.seek(SeekFrom::Start(offset)).map_err(|e| e.to_string())?;
            let mut left = count as usize;
            while left > 0 {
                let take = left.min(4096);
                let bytes = &mut buffer[..take * 32];
                self.source
                    .read_exact(bytes)
                    .map_err(|_| "The capture is incomplete.".to_string())?;
                for sample in bytes.chunks_exact(32) {
                    let value = |i: usize| f64::from_le_bytes(sample[i * 8..i * 8 + 8].try_into().unwrap());
                    samples.t.push(value(0));
                    samples.x.push(value(1));
                    samples.y.push(value(2));
                    samples.z.push(value(3));
                }
                left -= take;
            }
        }
        if samples
            .t
            .iter()
            .chain(&samples.x)
            .chain(&samples.y)
            .chain(&samples.z)
            .any(|v| !v.is_finite())
        {
            return Err(format!("Measurement {name} holds a value that isn't a number."));
        }
        Ok(samples)
    }
}

fn read_line(reader: &mut BufReader<Box<dyn Source>>, limit: usize) -> Result<Option<Value>, String> {
    let mut line = Vec::new();
    let read = reader
        .by_ref()
        .take(limit as u64 + 1)
        .read_until(b'\n', &mut line)
        .map_err(|e| e.to_string())?;
    if read == 0 {
        return Ok(None);
    }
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
