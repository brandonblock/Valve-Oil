//! The printer as Klipper reports it through Moonraker: object status merged from subscription updates, the objects
//! Klipper has (heaters, fans, and tools come from these, never from a printer model), and the last ten minutes of
//! each heater's temperature.

use crate::gfx::hash::FxHashMap;
use crate::ui::widgets::SparkMemo;
use serde_json::{json, Map, Value};
use std::collections::{HashMap, VecDeque};

/// Samples kept per heater: ten minutes at Moonraker's one a second.
pub const HISTORY: usize = 600;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Klippy {
    #[default]
    Unknown,
    Startup,
    Ready,
    Shutdown,
    Error,
    /// Moonraker is up but not connected to Klipper.
    Disconnected,
}

impl Klippy {
    pub fn parse(s: &str) -> Klippy {
        match s {
            "ready" => Klippy::Ready,
            "startup" => Klippy::Startup,
            "shutdown" => Klippy::Shutdown,
            "error" => Klippy::Error,
            "disconnected" => Klippy::Disconnected,
            _ => Klippy::Unknown,
        }
    }
}

/// One heater's (or sensor's) recent temperatures and targets, a sample a second.
#[derive(Debug, Default)]
pub struct TempLog {
    /// The sample number of `temps[0]`, counted on the printer's shared sample clock.
    pub first: u64,
    pub temps: VecDeque<f32>,
    pub targets: VecDeque<f32>,
    /// The sparkline last recorded from these samples, kept until a sample it shows arrives. A log replaced by
    /// Moonraker's temperature store starts without one.
    pub spark: SparkMemo,
}

impl TempLog {
    pub(crate) fn push(&mut self, temp: f32, target: f32) {
        self.temps.push_back(temp);
        self.targets.push_back(target);
        while self.temps.len() > HISTORY {
            self.temps.pop_front();
            self.targets.pop_front();
            self.first += 1;
        }
    }
}

/// A heater the screens show: its Klipper object, VO UI's name for it, and its chart color (`--series-n`).
#[derive(Clone, Debug, PartialEq)]
pub struct Heater {
    pub object: String,
    pub name: String,
    pub series: usize,
}

/// Klipper's state as Moonraker reports it.
#[derive(Debug, Default)]
pub struct Printer {
    pub klippy: Klippy,
    pub klippy_message: String,
    pub objects: Vec<String>,
    /// Object name to its fields, merged from every update. Keyed with FxHash: a frame looks objects up hundreds of
    /// times, and the names come from Klipper, not from anyone the screen must guard against.
    pub status: FxHashMap<String, Value>,
    /// Heater object to its recent temperatures.
    pub logs: HashMap<String, TempLog>,
    /// Samples taken so far on the shared clock.
    pub clock: u64,
    /// `configfile.settings` for the sections the screens read (lower-case names).
    pub settings: Map<String, Value>,
    /// Objects (and their fields, or null for all) a screen on show needs besides [`SUBSCRIBE`], such as the
    /// toolhead's position while Objects shows it.
    pub extra: Map<String, Value>,
    /// Control's Move tab is showing, so the toolhead's position and steppers are subscribed.
    pub watch_moves: bool,
}

/// Objects subscribed in full whatever the printer has, when it has them.
const SUBSCRIBE: &[&str] = &[
    "webhooks",
    "print_stats",
    "extruder",
    "heater_bed",
    "fan",
    "save_variables",
    "box_extras",
    "multi_color_controller",
    "filament_switch_sensor filament_switch_sensor",
    "vo_pause_timeout",
    "vo_start_stages",
    "vo_box_runout_continue",
    "vo_load_alert",
    "vo_box_rfid",
    "vo_box_heat",
    super::lights::CASELIGHT_PIN,
    super::lights::LIGHT_MACRO,
    crate::screens::probe_notice::OBJECT,
    "gcode_macro SET_PRINT_STATS_INFO",
];
/// Object types subscribed in full: every object whose name starts with one of these.
const SUBSCRIBE_TYPES: &[&str] = &["heater_generic ", "fan_generic ", "box_stepper ", "aht20_f "];
/// Objects subscribed to a few fields only, because their other fields change all the time.
const SUBSCRIBE_FIELDS: &[(&str, &[&str])] = &[
    ("motion_report", &["live_velocity", "live_extruder_velocity"]),
    // The print's speed, flow, and Z offset, not the positions that change with every move.
    ("gcode_move", &["speed_factor", "extrude_factor", "homing_origin"]),
    // Whether a file prints and how far through it is, not the file position that changes with every line.
    ("virtual_sdcard", &["is_active", "progress"]),
    ("display_status", &["progress"]),
    ("exclude_object", &["objects", "excluded_objects"]),
    // The print start's question about the external spool, without the start's saved parameters.
    (crate::screens::print_flow::spool_choice::MACRO, &["pending"]),
];
/// Configuration sections kept from `configfile.settings`: heater limits and the bed's size.
const SETTINGS: &[&str] = &["extruder", "heater_bed", "stepper_x", "stepper_y", super::lights::CASELIGHT_PIN];
/// Objects subscribed only while Control's Move tab shows them, since the toolhead's position changes with every move.
/// `idle_timeout` says whether Klipper is busy, which a move without homing waits out.
const SUBSCRIBE_MOVES: &[(&str, &[&str])] = &[
    ("toolhead", &["position", "homed_axes", "axis_minimum", "axis_maximum"]),
    ("stepper_enable", &["steppers"]),
    ("idle_timeout", &["state"]),
];

impl Printer {
    /// The `printer.objects.subscribe` objects for what this printer has: what the screens read and nothing else.
    /// Add an object here when a screen needs one; each subscribed field that changes costs a message.
    pub fn subscription(&self) -> Value {
        let mut objects = Map::new();
        for name in &self.objects {
            if SUBSCRIBE.contains(&name.as_str()) || SUBSCRIBE_TYPES.iter().any(|t| name.starts_with(t)) {
                objects.insert(name.clone(), Value::Null);
            } else if let Some((_, fields)) = SUBSCRIBE_FIELDS.iter().find(|(o, _)| o == name) {
                objects.insert(name.clone(), json!(fields));
            } else if let Some((_, fields)) = SUBSCRIBE_MOVES.iter().find(|(o, _)| self.watch_moves && o == name) {
                objects.insert(name.clone(), json!(fields));
            }
        }
        for (name, fields) in &self.extra {
            if self.has(name) {
                objects.insert(name.clone(), fields.clone());
            }
        }
        json!({ "objects": objects })
    }

    /// Takes `configfile.settings`, keeping only the sections the screens read.
    pub fn set_settings(&mut self, settings: &Value) {
        let Some(all) = settings.as_object() else { return };
        self.settings = all
            .iter()
            .filter(|(k, _)| SETTINGS.contains(&k.as_str()) || k.starts_with("heater_generic "))
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect();
    }

    /// Takes `printer.objects.list`'s answer.
    pub fn set_objects(&mut self, result: &Value) {
        self.objects = result["objects"]
            .as_array()
            .map(|a| a.iter().filter_map(|v| v.as_str().map(String::from)).collect())
            .unwrap_or_default();
        self.status.retain(|k, _| self.objects.contains(k) || k == "webhooks");
    }

    /// Merges a status (`printer.objects.subscribe`'s `status`, or a `notify_status_update`'s first param), as
    /// [`vo_moonraker::status::merge_fields`] does: whole fields, but `multi_color_controller`'s changes merged in.
    pub fn merge(&mut self, status: &Value) {
        self.merge_owned(status.clone());
    }

    /// [`Printer::merge`] for a status the caller is done with: its fields are moved in rather than copied.
    pub fn merge_owned(&mut self, status: Value) {
        let Value::Object(objects) = status else { return };
        for (name, fields) in objects {
            let Value::Object(fields) = fields else { continue };
            if name == "webhooks" {
                if let Some(state) = fields.get("state").and_then(Value::as_str) {
                    self.klippy = Klippy::parse(state);
                }
                if let Some(message) = fields.get("state_message").and_then(Value::as_str) {
                    self.klippy_message = message.to_string();
                }
            }
            let entry = self.status.entry(name.clone()).or_insert_with(|| Value::Object(Map::new()));
            if let Some(target) = entry.as_object_mut() {
                vo_moonraker::status::merge_fields_owned(&name, target, fields);
            }
        }
    }

    /// One field of one object.
    pub fn get(&self, object: &str, field: &str) -> &Value {
        self.status.get(object).and_then(|o| o.get(field)).unwrap_or(&Value::Null)
    }

    pub fn num(&self, object: &str, field: &str) -> Option<f64> {
        self.get(object, field).as_f64().filter(|v| v.is_finite())
    }

    pub fn text(&self, object: &str, field: &str) -> &str {
        self.get(object, field).as_str().unwrap_or("")
    }

    pub fn has(&self, object: &str) -> bool {
        self.objects.iter().any(|o| o == object)
    }

    /// A saved variable (`save_variables.variables`).
    pub fn variable(&self, name: &str) -> &Value {
        self.status
            .get("save_variables")
            .and_then(|s| s.get("variables"))
            .and_then(|v| v.get(name))
            .unwrap_or(&Value::Null)
    }

    /// The heaters to show, as VO UI's `heaterObjects` orders them: the nozzle, the bed, then other heaters, Box
    /// heaters last. Box heaters belong to the Box and are left out with `with_box`.
    pub fn heaters(&self, with_box: bool) -> Vec<Heater> {
        let generic = self.objects.iter().filter(|o| o.starts_with("heater_generic "));
        let is_box = |o: &&String| box_heater_number(o).is_some();
        let ordered: Vec<&String> = self
            .objects
            .iter()
            .filter(|o| *o == "extruder" || *o == "heater_bed")
            .collect::<Vec<_>>()
            .into_iter()
            .chain(generic.clone().filter(|o| !is_box(o)))
            .chain(generic.filter(is_box))
            .collect();
        // extruder before heater_bed whatever order Klipper listed them in.
        let mut ordered = ordered;
        ordered.sort_by_key(|o| match o.as_str() {
            "extruder" => 0,
            "heater_bed" => 1,
            o if box_heater_number(o).is_some() => 3,
            _ => 2,
        });
        ordered
            .into_iter()
            .enumerate()
            .filter(|(_, o)| with_box || box_heater_number(o).is_none())
            .map(|(i, o)| Heater { object: o.clone(), name: heater_name(o), series: i % 8 + 1 })
            .collect()
    }

    /// Records one sample for every heater from the current status, as Moonraker's temperature store does each
    /// second.
    pub fn sample(&mut self) {
        self.clock += 1;
        let heaters: Vec<String> = self.heaters(true).into_iter().map(|h| h.object).collect();
        for object in heaters {
            let (Some(temp), target) = (self.num(&object, "temperature"), self.num(&object, "target").unwrap_or(0.0))
            else {
                continue;
            };
            let clock = self.clock;
            let log = self.logs.entry(object).or_insert_with(|| TempLog { first: clock, ..TempLog::default() });
            log.push(temp as f32, target as f32);
        }
    }

    /// Takes `server.temperature_store`'s answer as each heater's history so far, its last samples ending now.
    pub fn load_temperature_store(&mut self, result: &Value) {
        let Some(sensors) = result.as_object() else { return };
        let floats = |v: &Value| -> Vec<f32> {
            v.as_array().map(|a| a.iter().filter_map(Value::as_f64).map(|v| v as f32).collect()).unwrap_or_default()
        };
        let series: Vec<(String, Vec<f32>, Vec<f32>)> = sensors
            .iter()
            .map(|(object, s)| (object.clone(), floats(&s["temperatures"]), floats(&s["targets"])))
            .filter(|(_, temps, _)| !temps.is_empty())
            .collect();
        // The clock must reach back far enough for the longest history.
        let longest = series.iter().map(|(_, t, _)| t.len().min(HISTORY) as u64).max().unwrap_or(0);
        self.clock = self.clock.max(longest);
        for (object, temps, targets) in series {
            let keep = temps.len().min(HISTORY);
            let skip = temps.len() - keep;
            let mut log = TempLog { first: self.clock + 1 - keep as u64, ..TempLog::default() };
            for (i, t) in temps.iter().enumerate().skip(skip) {
                log.temps.push_back(*t);
                log.targets.push_back(targets.get(i).copied().unwrap_or(0.0));
            }
            self.logs.insert(object, log);
        }
    }

    /// A heater's highest allowed target from Klipper's configuration (`max_temp`), if known.
    pub fn max_temp(&self, object: &str) -> Option<f64> {
        let section = object.to_lowercase();
        self.settings.get(&section).and_then(|s| s.get("max_temp")).and_then(Value::as_f64)
    }

    /// Whether a print is printing or paused.
    pub fn job_active(&self) -> bool {
        matches!(self.text("print_stats", "state"), "printing" | "paused")
    }
}

/// What a heater's temperature is doing (VO UI's `heaterTrend`).
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Trend {
    /// Within 1.5° of its target.
    Holding,
    /// Moving toward its target, about this many seconds away.
    Eta(f64),
    /// Moving this many degrees a minute.
    Rate(f64),
    /// Moving less than 0.2° a minute.
    Steady,
}

/// The trend from samples a second apart, newest last: the last 5 averaged against the 5 half a minute before.
/// None until there are enough samples, or across a gap (Moonraker records 0 °C while Klipper restarts). A heater
/// that's off says nothing unless it's cooling at least 1° a minute, so one drifting a degree with the room stays quiet.
pub fn trend<'a, T>(temps: T, target: f64) -> Option<Trend>
where
    T: IntoIterator<Item = &'a f32>,
    T::IntoIter: DoubleEndedIterator + ExactSizeIterator,
{
    const AVG: usize = 5;
    const SPAN: usize = 30;
    let temps = temps.into_iter();
    if temps.len() < SPAN + AVG {
        return None;
    }
    // The last SPAN + AVG samples, oldest first, read where they are kept.
    let mut tail = [0.0f32; SPAN + AVG];
    for (slot, v) in tail.iter_mut().rev().zip(temps.rev()) {
        *slot = *v;
    }
    if tail.iter().any(|v| v.is_nan() || *v <= 0.0) {
        return None;
    }
    let mean = |a: &[f32]| a.iter().map(|v| *v as f64).sum::<f64>() / a.len() as f64;
    let now = mean(&tail[SPAN..]);
    let before = mean(&tail[..AVG]);
    let per_min = (now - before) * 60.0 / SPAN as f64;
    if target > 0.0 {
        let left = target - now;
        if left.abs() <= 1.5 {
            return Some(Trend::Holding);
        }
        if left * per_min > 0.5 {
            let seconds = left / per_min * 60.0;
            if seconds < 3600.0 {
                return Some(Trend::Eta(seconds));
            }
        }
    }
    if target <= 0.0 {
        return (per_min <= -1.0).then_some(Trend::Rate(per_min));
    }
    if per_min.abs() < 0.2 {
        return Some(Trend::Steady);
    }
    Some(Trend::Rate(per_min))
}

/// A rate as VO UI's Temperatures card writes it: "+0.4°/min", "−4.2°/min", "−12°/min".
pub fn rate_text(per_min: f64) -> String {
    let r = per_min.abs();
    let sign = if per_min > 0.0 { "+" } else { "−" };
    if r < 10.0 {
        format!("{sign}{r:.1}°/min")
    } else {
        format!("{sign}{r:.0}°/min")
    }
}

/// The Box number of a Box heater (`heater_generic heater_box1`), as VO UI's `boxHeaterNumber`.
pub fn box_heater_number(object: &str) -> Option<u32> {
    object.strip_prefix("heater_generic heater_box")?.parse().ok()
}

/// VO UI's name for a heater object (`app.heaters` and `prettyName`).
pub fn heater_name(object: &str) -> String {
    match object {
        "extruder" => "Nozzle".into(),
        "heater_bed" => "Bed".into(),
        o => match box_heater_number(o) {
            Some(n) => format!("Box {n}"),
            None => pretty_name(o),
        },
    }
}

/// `prettyName`: the object's name without its type, in title case; QIDI's chamber is "Chamber".
pub fn pretty_name(object: &str) -> String {
    let name = object.split_once(' ').map_or(object, |(_, n)| n);
    if name.eq_ignore_ascii_case("chamber") {
        return "Chamber".into();
    }
    let mut out = String::with_capacity(name.len());
    let mut start = true;
    for c in name.replace('_', " ").chars() {
        if start && c.is_alphanumeric() {
            out.extend(c.to_uppercase());
        } else {
            out.push(c);
        }
        start = !c.is_alphanumeric();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn max4() -> Printer {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["webhooks", "heater_generic heater_box1", "extruder", "heater_bed", "heater_generic chamber", "fan_generic auxiliary_cooling_fan", "motion_report", "gcode_move", "virtual_sdcard", "box_stepper slot0", "gcode_macro T0", "toolhead", "idle_timeout"]}));
        p
    }

    #[test]
    fn heaters_come_from_klipper_in_vo_ui_order() {
        let p = max4();
        let names: Vec<(String, usize)> = p.heaters(false).into_iter().map(|h| (h.name, h.series)).collect();
        assert_eq!(names, vec![("Nozzle".into(), 1), ("Bed".into(), 2), ("Chamber".into(), 3)]);
        assert_eq!(p.heaters(true).last().unwrap().name, "Box 1");
        let mut plus5 = Printer::default();
        plus5.set_objects(&json!({"objects": ["extruder", "heater_bed"]}));
        assert_eq!(plus5.heaters(false).len(), 2, "no chamber heater, no chamber tile");
    }

    #[test]
    fn subscribes_only_what_screens_read() {
        let sub = max4().subscription();
        let objects = sub["objects"].as_object().unwrap();
        assert!(objects.contains_key("extruder") && objects.contains_key("heater_generic chamber"));
        assert!(objects.contains_key("box_stepper slot0") && objects.contains_key("fan_generic auxiliary_cooling_fan"));
        assert_eq!(objects["motion_report"], json!(["live_velocity", "live_extruder_velocity"]));
        assert_eq!(objects["gcode_move"], json!(["speed_factor", "extrude_factor", "homing_origin"]));
        assert_eq!(objects["virtual_sdcard"], json!(["is_active", "progress"]));
        assert!(!objects.contains_key("gcode_macro T0") && !objects.contains_key("toolhead"));
        assert!(!objects.contains_key("idle_timeout"));
        assert!(!objects.contains_key("print_stats"), "only objects the printer has");
        let mut moving = max4();
        moving.watch_moves = true;
        let sub = moving.subscription();
        assert_eq!(sub["objects"]["toolhead"], json!(["position", "homed_axes", "axis_minimum", "axis_maximum"]));
        assert_eq!(sub["objects"]["idle_timeout"], json!(["state"]));
    }

    #[test]
    fn keeps_heater_settings_only() {
        let mut p = max4();
        p.set_settings(&json!({"extruder": {"max_temp": 375}, "heater_generic chamber": {"max_temp": 68}, "stepper_x": {}, "extruder_stepper x": {}}));
        let kept: Vec<&String> = p.settings.keys().collect();
        assert_eq!(kept, ["extruder", "heater_generic chamber", "stepper_x"]);
        assert_eq!(p.max_temp("extruder"), Some(375.0));
    }

    #[test]
    fn page_objects_join_the_subscription_while_shown() {
        let mut p = max4();
        p.set_objects(&json!({"objects": ["exclude_object", "toolhead", "extruder"]}));
        let sub = p.subscription();
        assert_eq!(sub["objects"]["exclude_object"], json!(["objects", "excluded_objects"]));
        assert!(sub["objects"].get("toolhead").is_none());
        p.extra.insert("toolhead".into(), json!(["position"]));
        p.extra.insert("exclude_object".into(), Value::Null);
        let sub = p.subscription();
        assert_eq!(sub["objects"]["toolhead"], json!(["position"]));
        assert_eq!(sub["objects"]["exclude_object"], Value::Null);
    }

    #[test]
    fn keeps_only_the_settings_screens_read() {
        let mut p = max4();
        p.set_settings(&json!({"extruder": {"max_temp": 370}, "heater_generic chamber": {"max_temp": 70}, "printer": {"kinematics": "corexy"}}));
        assert_eq!(p.max_temp("extruder"), Some(370.0));
        assert_eq!(p.max_temp("heater_generic chamber"), Some(70.0));
        assert!(!p.settings.contains_key("printer"));
    }

    #[test]
    fn merges_fields() {
        let mut p = max4();
        p.merge(&json!({"extruder": {"temperature": 41.0, "target": 0.0}, "webhooks": {"state": "ready", "state_message": "Printer is ready"}}));
        p.merge(&json!({"extruder": {"temperature": 42.5}}));
        assert_eq!(p.num("extruder", "temperature"), Some(42.5));
        assert_eq!(p.num("extruder", "target"), Some(0.0));
        assert_eq!(p.klippy, Klippy::Ready);
        p.merge(&json!({"webhooks": {"state": "shutdown", "state_message": "MCU 'mcu' shutdown: Timer too close"}}));
        assert_eq!(p.klippy, Klippy::Shutdown);
        assert!(p.klippy_message.contains("Timer too close"));
    }

    #[test]
    fn box_controller_updates_keep_the_nested_keys_they_leave_out() {
        // The Max 4 sends `box` with only the changed keys once a second (box0_aht20_temp and the like).
        let mut p = max4();
        p.merge(&json!({"multi_color_controller": {"box": {"b_endstop_state": 0, "last_load_slot": "slot4", "box0_aht20_temp": 25.7}, "task": {"flow_id": null, "is_paused": false}}}));
        p.merge(&json!({"multi_color_controller": {"box": {"box0_aht20_temp": 25.76}}}));
        let b = p.get("multi_color_controller", "box");
        assert_eq!(b["b_endstop_state"], json!(0));
        assert_eq!(b["box0_aht20_temp"], json!(25.76));
        assert_eq!(p.get("multi_color_controller", "task")["is_paused"], json!(false));
        // A level further down, as `extra.filament_info`.
        p.merge(
            &json!({"multi_color_controller": {"extra": {"filament_info": {"filament_id": "QFA00", "min_temp": 190}}}}),
        );
        p.merge(&json!({"multi_color_controller": {"extra": {"filament_info": {"min_temp": 200}}}}));
        assert_eq!(
            p.get("multi_color_controller", "extra")["filament_info"],
            json!({"filament_id": "QFA00", "min_temp": 200})
        );
        // Other objects' fields still arrive whole.
        p.merge(&json!({"box_extras": {"buffer": {"photo0": true, "photo1": false}}}));
        p.merge(&json!({"box_extras": {"buffer": {"photo0": false}}}));
        assert_eq!(p.get("box_extras", "buffer"), &json!({"photo0": false}));
    }

    #[test]
    fn history_loads_then_grows_a_sample_a_second() {
        let mut p = max4();
        let temps: Vec<f64> = (0..1200).map(|i| 20.0 + i as f64 / 100.0).collect();
        p.load_temperature_store(&json!({"extruder": {"temperatures": temps, "targets": vec![0.0; 1200]}}));
        let log = &p.logs["extruder"];
        assert_eq!(log.temps.len(), HISTORY);
        assert_eq!(*log.temps.back().unwrap(), 31.99);
        assert_eq!(log.first + log.temps.len() as u64, p.clock + 1);
        p.merge(&json!({"extruder": {"temperature": 50.0, "target": 0.0}}));
        p.sample();
        let log = &p.logs["extruder"];
        assert_eq!(log.temps.len(), HISTORY);
        assert_eq!(*log.temps.back().unwrap(), 50.0);
        assert_eq!(log.first + log.temps.len() as u64, p.clock + 1);
    }

    #[test]
    fn trends() {
        let flat = vec![26.0f32; 40];
        assert_eq!(trend(&flat, 0.0), None);
        assert_eq!(trend(&[60.0; 40], 60.0), Some(Trend::Holding));
        assert_eq!(trend(&[100.0; 40], 250.0), Some(Trend::Steady));
        // An off nozzle drifting with the room (+0.8° a minute, then −0.8°) says nothing.
        let drift: Vec<f32> = (0..40).map(|i| 26.0 + i as f32 * 0.8 / 60.0).collect();
        assert_eq!(trend(&drift, 0.0), None);
        let drift: Vec<f32> = (0..40).map(|i| 28.0 - i as f32 * 0.8 / 60.0).collect();
        assert_eq!(trend(&drift, 0.0), None);
        assert_eq!(trend(&flat[..20], 0.0), None);
        let cooling: Vec<f32> = (0..40).map(|i| 60.0 - i as f32 * 0.07).collect();
        match trend(&cooling, 0.0) {
            Some(Trend::Rate(r)) => assert!((r + 4.2).abs() < 0.01, "{r}"),
            other => panic!("{other:?}"),
        }
        assert_eq!(rate_text(-4.2), "−4.2°/min");
        assert_eq!(rate_text(12.4), "+12°/min");
        let heating: Vec<f32> = (0..40).map(|i| 100.0 + i as f32).collect();
        assert!(matches!(trend(&heating, 250.0), Some(Trend::Eta(_))));
        assert_eq!(trend(&[249.5; 40], 250.0), Some(Trend::Holding));
        let mut gap = flat.clone();
        gap[20] = 0.0;
        assert_eq!(trend(&gap, 0.0), None);
        // Read from a log's ring buffer where it wraps, as the screens read it, the trend is the same.
        let mut ring: VecDeque<f32> = (0..600).map(|i| 300.0 - i as f32 * 0.07).collect();
        for i in 0..250 {
            ring.pop_front();
            ring.push_back(258.0 - i as f32 * 0.07);
        }
        assert!(ring.as_slices().1.len() >= 40, "the last samples are split from the first");
        let copied: Vec<f32> = ring.iter().copied().collect();
        assert_eq!(trend(&ring, 0.0), trend(&copied, 0.0));
        assert!(matches!(trend(&ring, 0.0), Some(Trend::Rate(_))));
    }

    #[test]
    fn pretty_names() {
        assert_eq!(pretty_name("heater_generic chamber"), "Chamber");
        assert_eq!(pretty_name("fan_generic auxiliary_cooling_fan"), "Auxiliary Cooling Fan");
        assert_eq!(heater_name("heater_generic heater_box2"), "Box 2");
    }
}
