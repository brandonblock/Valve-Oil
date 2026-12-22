//! Writes print_state.* to QIDI's config table while a print runs, as QIDI's app does. QIDI's power-loss resume reads
//! it.
//!
//! The app keeps the record it last wrote and the current one. Status fields fill the current record only while the
//! print is printing, except the bed target and the absolute-coordinate flags, which fill in any state. Each status
//! update carrying virtual_sdcard.file_position, once the file position has moved more than 1024 bytes past the record
//! last written, writes every field that differs from it, in [`FIELDS`] order. The app sent one config update each; they
//! go in one call here, so Moonraker's database saves the record whole or not at all. Moonraker sends
//! only the fields that changed, so when the print starts printing, or prints again after a pause, the current record
//! is filled from all of Klipper's status, which carries the fields a print may never change, such as the flow, the
//! speed factor, and the plate. Both records go back to the defaults when the print ends, is cancelled, fails, or goes
//! to standby, so a field equal to its default is never written. QIDI's Moonraker clears the rows itself when a job
//! starts or ends other than by an error.
//!
//! With the record goes [`TOOLHEAD_KEY`], where the toolhead is, which QIDI's app doesn't write. QIDI's Moonraker sends
//! every key of the section to Klipper's resume, whose script otherwise takes the toolhead to be at the recorded
//! G-code position. That is wrong after a pause, which raises Z and parks the head while nothing is recorded, so the
//! position is written with each record while printing and, at once, each time it changes while a print is paused.

use std::sync::Arc;

use serde_json::{Map, Value};
use vo_common::pyjson;

use super::{log, Agent, Inner};

pub const OBJECTS: &[(&str, &[&str])] = &[
    ("print_stats", &["state", "info"]),
    ("virtual_sdcard", &["file_position", "plate_index"]),
    (
        "gcode_move",
        &[
            "extrude_factor",
            "speed_2",
            "speed_factor_2",
            "absolute_coordinates",
            "absolute_extrude",
            "base_position",
            "gcode_position",
            "homing_position",
        ],
    ),
    ("extruder", &["target"]),
    ("heater_bed", &["target"]),
    ("heater_generic chamber", &["target"]),
    ("fan_generic cooling_fan", &["speed"]),
    ("fan_generic chamber_circulation_fan", &["speed"]),
    ("fan_generic auxiliary_cooling_fan", &["speed"]),
    ("exclude_object", &["excluded_objects", "objects"]),
    ("toolhead", &["position"]),
];

/// Where the toolhead is, as compact JSON, in the print_state section; Valve Oil's power-loss resume reads it.
const TOOLHEAD_KEY: &str = "vo_toolhead_position";

const RESET_STATES: [&str; 4] = ["standby", "complete", "error", "cancelled"];
const ALL_OBJECTS_LIMIT: usize = 64;
const FILE_POSITION_STEP: i64 = 1024;

#[derive(Clone, Debug, PartialEq)]
enum Field {
    /// Written as "%f".
    Float(f64),
    Int(i64),
    /// Written as "1" or "0".
    Flag(bool),
    Text(String),
}

/// The app's record, in the order it writes changed fields, with the value each takes when a print ends.
const FIELDS: [&str; 19] = [
    "extrude_factor",
    "speed",
    "speed_factor",
    "current_layer",
    "absolute_coord",
    "absolute_extrude",
    "base_position",
    "gcode_position",
    "homing_position",
    "extruder_target",
    "heater_bed_target",
    "chamber_target",
    "cooling_fan_speed",
    "chamber_circulation_fan_speed",
    "auxiliary_cooling_fan_speed",
    "file_position",
    "plate_index",
    "exclude_objects",
    "all_objects",
];

fn defaults() -> Vec<Field> {
    use Field::*;
    vec![
        Float(0.0),
        Float(50.0),
        Float(0.0),
        Int(0),
        Flag(true),
        Flag(true),
        Text(String::new()),
        Text(String::new()),
        Text(String::new()),
        Int(0),
        Int(0),
        Int(0),
        Float(0.0),
        Float(0.0),
        Float(0.0),
        Int(0),
        Text(String::new()),
        Text(String::new()),
        Text(String::new()),
    ]
}

fn index(key: &str) -> usize {
    FIELDS
        .iter()
        .position(|field| *field == key)
        .expect("a print_state field")
}

/// A print-state field as the app writes it to QIDI's config table.
fn written_form(field: &Field) -> String {
    match field {
        Field::Float(value) => percent_f(*value),
        Field::Int(value) => value.to_string(),
        Field::Flag(value) => if *value { "1" } else { "0" }.to_string(),
        Field::Text(value) => value.clone(),
    }
}

/// Python's "%f".
fn percent_f(value: f64) -> String {
    if value.is_nan() {
        return "nan".into();
    }
    if value.is_infinite() {
        return if value > 0.0 { "inf" } else { "-inf" }.into();
    }
    format!("{value:.6}")
}

/// A value through a 32-bit float and back, as the app keeps it.
fn f32_of(value: f64) -> f64 {
    value as f32 as f64
}

fn round_half_away(value: f64) -> i64 {
    let value = f32_of(value);
    if value >= 0.0 {
        (value + 0.5) as i64
    } else {
        -((-value + 0.5) as i64)
    }
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Number(number) => number.as_f64(),
        Value::Bool(flag) => Some(f64::from(u8::from(*flag))),
        Value::String(text) => text.trim().parse().ok(),
        _ => None,
    }
}

/// Python's int() of a JSON value.
fn integer(value: &Value) -> Option<i64> {
    match value {
        Value::Number(number) => number.as_i64().or_else(|| number.as_f64().map(|value| value as i64)),
        Value::Bool(flag) => Some(i64::from(*flag)),
        Value::String(text) => text.trim().parse().ok(),
        _ => None,
    }
}

/// Python's str() of a JSON value, for the plate index.
fn text(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        Value::Number(number) if number.is_f64() => pyjson::float_repr(number.as_f64().unwrap_or(0.0)),
        other => other.to_string(),
    }
}

fn object<'a>(changes: &'a Map<String, Value>, name: &str) -> Option<&'a Map<String, Value>> {
    changes.get(name).and_then(Value::as_object)
}

pub struct Recorder {
    current: Vec<Field>,
    written: Vec<Field>,
    state: Option<Value>,
    toolhead: Option<String>,
    toolhead_written: Option<String>,
}

impl Recorder {
    pub fn new() -> Recorder {
        Recorder {
            current: defaults(),
            written: defaults(),
            state: None,
            toolhead: None,
            toolhead_written: None,
        }
    }

    fn set(&mut self, key: &str, value: Field) {
        self.current[index(key)] = value;
    }

    fn reset(&mut self) {
        self.current = defaults();
        self.written = defaults();
        self.toolhead = None;
        self.toolhead_written = None;
    }

    /// The toolhead row, when its position changed since it was last written.
    fn toolhead_row(&mut self) -> Option<(&'static str, String)> {
        let position = self.toolhead.clone()?;
        if self.toolhead_written.as_ref() == Some(&position) {
            return None;
        }
        self.toolhead_written = Some(position.clone());
        Some((TOOLHEAD_KEY, position))
    }

    /// Fill the current record from `source`: the status update, or all of Klipper's status as a print starts.
    fn fill(&mut self, source: &Map<String, Value>, update: &Map<String, Value>) {
        let empty = Map::new();
        let movement = object(source, "gcode_move").unwrap_or(&empty);
        if let Some(value) = movement.get("extrude_factor").and_then(number) {
            self.set("extrude_factor", Field::Float(value));
        }
        if let Some(value) = movement.get("speed_2").and_then(integer) {
            self.set("speed", Field::Float(value as f64));
        }
        if let Some(value) = movement.get("speed_factor_2").and_then(number) {
            self.set("speed_factor", Field::Float(value));
        }
        for field in ["base_position", "gcode_position", "homing_position"] {
            if let Some(value) = movement.get(field) {
                self.set(field, Field::Text(pyjson::dumps_compact_sorted_unicode(value)));
            }
        }
        let layer = object(source, "print_stats")
            .and_then(|stats| stats.get("info"))
            .and_then(Value::as_object)
            .and_then(|info| info.get("current_layer"))
            .filter(|layer| !layer.is_null());
        if let Some(layer) = layer.and_then(integer) {
            self.set("current_layer", Field::Int(layer));
        }
        for (name, key) in [
            ("extruder", "extruder_target"),
            ("heater_generic chamber", "chamber_target"),
        ] {
            if let Some(target) = object(source, name)
                .and_then(|object| object.get("target"))
                .and_then(number)
            {
                self.set(key, Field::Int(round_half_away(target)));
            }
        }
        for (name, key) in [
            ("fan_generic cooling_fan", "cooling_fan_speed"),
            ("fan_generic chamber_circulation_fan", "chamber_circulation_fan_speed"),
            ("fan_generic auxiliary_cooling_fan", "auxiliary_cooling_fan_speed"),
        ] {
            if let Some(speed) = object(source, name)
                .and_then(|object| object.get("speed"))
                .and_then(number)
            {
                self.set(key, Field::Float(f32_of(speed)));
            }
        }
        if let Some(plate) = object(source, "virtual_sdcard")
            .and_then(|sdcard| sdcard.get("plate_index"))
            .filter(|plate| !plate.is_null())
        {
            self.set("plate_index", Field::Text(text(plate)));
        }
        let objects = object(source, "exclude_object").unwrap_or(&empty);
        if let Some(excluded) = objects.get("excluded_objects") {
            self.set(
                "exclude_objects",
                Field::Text(pyjson::dumps_compact_sorted_unicode(excluded)),
            );
        }
        if let Some(all) = objects.get("objects") {
            let count = match all {
                Value::Array(items) => items.len(),
                Value::Object(items) => items.len(),
                Value::String(text) => text.chars().count(),
                _ => 0,
            };
            if count <= ALL_OBJECTS_LIMIT {
                self.set("all_objects", Field::Text(pyjson::dumps_compact_sorted_unicode(all)));
            } else if object(update, "exclude_object").is_some_and(|objects| objects.contains_key("objects")) {
                log(&format!("Too many objects ({count}), skipping all_objects"));
            }
        }
    }

    /// Take a status update; returns the rows to write, in order.
    fn update(&mut self, changes: &Map<String, Value>, status: &Map<String, Value>) -> Vec<(&'static str, String)> {
        let mut started = false;
        if let Some(state) = object(changes, "print_stats").and_then(|stats| stats.get("state")) {
            if self.state.as_ref() != Some(state) {
                self.state = Some(state.clone());
                if state.as_str().is_some_and(|state| RESET_STATES.contains(&state)) {
                    self.reset();
                }
                started = state.as_str() == Some("printing");
            }
        }
        let state = self.state.as_ref().and_then(Value::as_str);
        let printing = state == Some("printing");
        // Paused, or any other state of a print that hasn't ended.
        let held = !printing && state.is_some_and(|state| !RESET_STATES.contains(&state));
        let source = if started { status } else { changes };
        if printing || held {
            if let Some(position) = object(source, "toolhead")
                .and_then(|toolhead| toolhead.get("position"))
                .filter(|position| position.is_array())
            {
                self.toolhead = Some(pyjson::dumps_compact_sorted_unicode(position));
            }
        }
        if let Some(movement) = object(changes, "gcode_move") {
            if let Some(value) = movement.get("absolute_coordinates") {
                self.set("absolute_coord", Field::Flag(truthy(value)));
            }
            if let Some(value) = movement.get("absolute_extrude") {
                self.set("absolute_extrude", Field::Flag(truthy(value)));
            }
        }
        if let Some(target) = object(changes, "heater_bed")
            .and_then(|bed| bed.get("target"))
            .and_then(number)
        {
            self.set("heater_bed_target", Field::Int(round_half_away(target)));
        }
        if held {
            return self.toolhead_row().into_iter().collect();
        }
        if printing {
            self.fill(source, changes);
        }
        let Some(position) = object(changes, "virtual_sdcard").and_then(|sdcard| sdcard.get("file_position")) else {
            return Vec::new();
        };
        if printing {
            if let Some(position) = integer(position) {
                self.set("file_position", Field::Int(position));
            }
        }
        let at = index("file_position");
        let (Field::Int(current), Field::Int(written)) = (&self.current[at], &self.written[at]) else {
            return Vec::new();
        };
        let mut rows = Vec::new();
        if current - written > FILE_POSITION_STEP {
            for (index, key) in FIELDS.iter().enumerate() {
                if self.current[index] != self.written[index] {
                    self.written[index] = self.current[index].clone();
                    rows.push((*key, written_form(&self.current[index])));
                }
            }
            rows.extend(self.toolhead_row());
        }
        rows
    }
}

/// Python's bool() of a JSON value.
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(items) => !items.is_empty(),
    }
}

pub fn update(agent: &Arc<Agent>, inner: &mut Inner, changes: &Map<String, Value>) {
    let rows = inner.print_state.update(changes, &inner.status);
    agent.write_print_state(rows);
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn map(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    #[test]
    fn values_are_written_in_the_apps_forms() {
        assert_eq!(percent_f(1.0 / 60.0), "0.016667");
        assert_eq!(percent_f(f32_of(0.6)), "0.600000");
        assert_eq!(round_half_away(219.6), 220);
        assert_eq!(round_half_away(-0.5), -1);
        assert_eq!(round_half_away(59.5), 60);
        assert_eq!(text(&json!(2)), "2");
        assert_eq!(text(&json!(2.0)), "2.0");
    }

    #[test]
    fn a_print_writes_what_changed_every_1024_bytes() {
        let mut recorder = Recorder::new();
        let start = map(
            json!({"print_stats": {"state": "printing", "info": {"current_layer": 3}},
                               "gcode_move": {"extrude_factor": 1.0, "speed_2": 250.7},
                               "virtual_sdcard": {"file_position": 900}}),
        );
        assert_eq!(recorder.update(&start, &start), vec![]);
        let rows = recorder.update(&map(json!({"virtual_sdcard": {"file_position": 2000}})), &start);
        assert_eq!(
            rows,
            vec![
                ("extrude_factor", "1.000000".to_string()),
                ("speed", "250.000000".to_string()),
                ("current_layer", "3".to_string()),
                ("file_position", "2000".to_string()),
            ]
        );
        assert_eq!(
            recorder.update(&map(json!({"virtual_sdcard": {"file_position": 3000}})), &start),
            vec![]
        );
        // The end of the print forgets both records.
        recorder.update(&map(json!({"print_stats": {"state": "complete"}})), &start);
        assert_eq!(recorder.current, defaults());
    }

    #[test]
    fn the_toolhead_is_recorded_with_the_record_and_at_once_while_paused() {
        let mut recorder = Recorder::new();
        let start = map(
            json!({"print_stats": {"state": "printing", "info": {"current_layer": 3}},
                               "toolhead": {"position": [10.0, 20.0, 5.12, 100.0]},
                               "virtual_sdcard": {"file_position": 900}}),
        );
        recorder.update(&start, &start);
        // Printing: only with the record, after its other rows.
        assert_eq!(
            recorder.update(
                &map(json!({"toolhead": {"position": [11.0, 20.0, 5.12, 101.0]}})),
                &start
            ),
            vec![]
        );
        let rows = recorder.update(&map(json!({"virtual_sdcard": {"file_position": 2000}})), &start);
        assert_eq!(rows.last(), Some(&(TOOLHEAD_KEY, "[11.0,20.0,5.12,101.0]".to_string())));
        // Paused: the pause's raise and park are written at once, and only when the head moved.
        recorder.update(&map(json!({"print_stats": {"state": "paused"}})), &start);
        assert_eq!(
            recorder.update(
                &map(json!({"toolhead": {"position": [135.0, 403.0, 10.12, 99.0]}})),
                &start
            ),
            vec![(TOOLHEAD_KEY, "[135.0,403.0,10.12,99.0]".to_string())]
        );
        assert_eq!(
            recorder.update(&map(json!({"heater_bed": {"target": 0.0}})), &start),
            vec![]
        );
        // The end of the print forgets it.
        recorder.update(&map(json!({"print_stats": {"state": "complete"}})), &start);
        assert_eq!(recorder.current, defaults());
    }
}
