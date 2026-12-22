//! The error list QIDI's touchscreen app kept for Moonraker's clients, kept as the app kept it.
//!
//! The app kept a list of QIDI error entries in memory, answered the agent method get_all_error_list with it, and sent
//! each addition and removal as the agent event ui_assistant_message_update, which QIDI's Moonraker mqtt component
//! forwarded to QIDI's cloud. The app doesn't run while Valve Oil is installed, so this does it from what Moonraker shows;
//! Valve Oil keeps the printer off QIDI's cloud, so the events reach only Moonraker's clients.
//!
//! Entries are built as the app built them. Each code's definition is QIDI_Client/resource/qidi_client_error/<code>/
//! 0.json on the printer: error_type and weight give error_type and error_weight, and error_popup is whether it has a
//! popup_stlye key. The texts are always its en_US ones. A code with message variants (n.json, n >= 1) takes the texts
//! of the first variant whose message is part of the raw text, and otherwise the raw text for both. The list holds one
//! entry per code, in the order added. Adding a code already listed refreshes its timestamp and text without sending
//! anything; removing one sends the stored entry. A code without a definition is logged and skipped, as the app does.
//! The list starts empty with the service, and nothing is sent for what a restart forgets.
//!
//! Codes added and removed here, each on the signal and condition the app used:
//!
//! - QDC_100_005_000_001, a Klipper warning: added with each console line starting "!! ". Only the app's popup removed
//!   it, so it stays until the service restarts.
//! - QDC_100_005_015_001, a Klipper error: added with Klipper's state message while Klipper's state is neither ready nor
//!   startup, removed when it is either.
//! - QDC_400_004_005_001, a USB drive low on space: added while printer_data/gcodes/USB is mounted with less than
//!   1024 MB free, removed when it isn't mounted or has more. Checked when the mount changes and when Moonraker reports
//!   a file change on the drive.
//! - QDC_200_001_010_001, QDC_300_001_010_001, and QDC_300_001_010_002: added while print_stats_manager's sub_status is
//!   ext_filament_exhausted, box_filament_exhausted, or auto_reloading_failed, removed otherwise.
//! - QDC_200_001_005_001, 002, and 003: added while the Box task (multi_color_controller.task) is paused on EXT_BITE,
//!   EXT_WIPE, or EXT_CUT, removed otherwise.
//! - QDC_300_002_005_001 to 012 and QDC_300_005_005_002: added while multi_color_controller.box_warning_info holds the
//!   warning's exact text, removed while it doesn't.
//! - QDC_100_005_005_001, new mainboard or THR firmware: added while a board's reported version doesn't start with the
//!   version in QIDI's firmware manifest, so Valve Oil's own builds of it count as that version. The app judged each
//!   board as its version arrived, so the later one decided; this judges both together.
//!
//! Codes left out:
//!
//! - QDC_400_005_015_001, the printer service failing: the app added it after it couldn't reach Moonraker. This service
//!   is a Moonraker client and sends events through Moonraker, so it has nothing to send it through.
//! - QDC_400_004_010_001 and 002, QIDI's cloud MQTT and P2P connections: Valve Oil keeps the printer off QIDI's cloud,
//!   with QIDI's LAN-only mode on, where the app reported neither.
//! - QDC_500_005_005_001 and 002, QIDI's AI service's foreign-object and spaghetti reports: Valve Oil keeps that service
//!   stopped, so nothing reports either.
//! - QDC_100_005_005_002, 003, and 004: the closed-loop motor and buffer versions reach the app through its own checks,
//!   and Valve Oil keeps the printer off QIDI's servers, so 004, QIDI's online update, has nothing to offer.
//! - QDC_300_005_005_001, new Box firmware: the app compares each Box's version from its own device scan with the
//!   manifest's targets by Box generation. Valve Oil flashes its own Box images, and a comparison not taken from the app
//!   would send false notices to QIDI's cloud.
//! - The Plus 5 and Smart 5 definitions QDC_001_001_001_001 to QDC_013_001_001_001: no rule in the reviewed apps uses
//!   them.

use std::collections::HashMap;
use std::ffi::CString;
use std::sync::Arc;
use std::thread;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Map, Value};
use vo_common::{clock, paths};

use super::{Agent, Inner, FIRMWARE_MANIFEST};

const DEFINITIONS: &str = "/home/qidi/QIDI_Client/resource/qidi_client_error";
const MOUNTS: &str = "/proc/mounts";
const LANGUAGE: &str = "en_US";
pub const EVENT: &str = "ui_assistant_message_update";

const KLIPPER_WARNING: &str = "QDC_100_005_000_001";
const KLIPPER_ERROR: &str = "QDC_100_005_015_001";
const USB_LOW: &str = "QDC_400_004_005_001";
const BOARD_FIRMWARE: &str = "QDC_100_005_005_001";

const SUB_STATUS_CODES: [(&str, &str); 3] = [
    ("ext_filament_exhausted", "QDC_200_001_010_001"),
    ("box_filament_exhausted", "QDC_300_001_010_001"),
    ("auto_reloading_failed", "QDC_300_001_010_002"),
];
const BOX_TASK_CODES: [(&str, &str); 3] = [
    ("EXT_BITE", "QDC_200_001_005_001"),
    ("EXT_WIPE", "QDC_200_001_005_002"),
    ("EXT_CUT", "QDC_200_001_005_003"),
];
/// Klipper's MCU object for each board and its key in QIDI's firmware manifest.
const BOARDS: [(&str, &str); 2] = [("mcu", "MCU"), ("mcu THR", "THR")];

const USB_LOW_MB: f64 = 1024.0;
const USB_POLL_SECONDS: f64 = 30.0;
const KLIPPY_POLL_SECONDS: f64 = 5.0;

pub const OBJECTS: &[(&str, &[&str])] = &[
    ("webhooks", &["state", "state_message"]),
    ("print_stats_manager", &["sub_status"]),
    ("multi_color_controller", &["task", "box_warning_info"]),
];
pub const BOARD_OBJECTS: &[(&str, &[&str])] = &[("mcu", &["mcu_version"]), ("mcu THR", &["mcu_version"])];

pub fn log(message: &str) {
    println!("vo_qidi_errors: {message}");
}

/// The warning texts the app looks for in box_warning_info, as compiled into it, and their codes.
fn box_warning_codes() -> Vec<(String, String)> {
    let mut codes = Vec::new();
    for b in 1..=4 {
        codes.push((
            format!(
                "BOX {b} temperature and humidity sensor abnormal, heating and drying functions have been turned off."
            ),
            format!("QDC_300_002_005_{b:03}"),
        ));
    }
    for b in 1..=4 {
        codes.push((
            format!(
                "BOX {b} experienced a heating timeout during heating and has automatically turned off the heating. \
                 Please check if the lid is closed."
            ),
            format!("QDC_300_002_005_{:03}", b + 4),
        ));
    }
    for b in 1..=4 {
        codes.push((
            format!(
                "BOX {b} experienced heating timeout during drying and has automatically turned off drying. Please \
                 check if the lid is closed."
            ),
            format!("QDC_300_002_005_{:03}", b + 8),
        ));
    }
    codes.push((
        "A new BOX has been detected, and the current number of connected BOX has reached its limit. Please click to \
         manually reorder the BOX."
            .to_string(),
        "QDC_300_005_005_002".to_string(),
    ));
    codes
}

fn english(translations: Option<&Value>) -> Option<String> {
    let text = translations?.as_object()?.get(LANGUAGE)?.as_str()?;
    (!text.is_empty()).then(|| text.to_string())
}

/// Python's int() of a definition's number, 0 for what it refuses.
fn int(value: Option<&Value>) -> i64 {
    match value {
        Some(Value::Number(number)) => number
            .as_i64()
            .or_else(|| {
                number
                    .as_f64()
                    .filter(|value| value.is_finite())
                    .map(|value| value as i64)
            })
            .unwrap_or(0),
        Some(Value::Bool(flag)) => i64::from(*flag),
        Some(Value::String(text)) => text.trim().replace('_', "").parse().unwrap_or(0),
        _ => 0,
    }
}

type Definition = (Map<String, Value>, Vec<Map<String, Value>>);

fn read_json(path: &std::path::Path) -> Option<Value> {
    let bytes = match std::fs::read(path) {
        Ok(bytes) => bytes,
        Err(error) => {
            if error.kind() != std::io::ErrorKind::NotFound {
                log(&format!("reading {} failed: {error}", path.display()));
            }
            return None;
        }
    };
    match serde_json::from_slice(&bytes) {
        Ok(value) => Some(value),
        Err(error) => {
            log(&format!("reading {} failed: {error}", path.display()));
            None
        }
    }
}

/// A code's definition and its message variants, read from QIDI's resource folder.
fn read_definition(code: &str) -> Option<Definition> {
    let folder = paths::host(DEFINITIONS).join(code);
    let Some(Value::Object(definition)) = read_json(&folder.join("0.json")) else {
        return None;
    };
    let mut numbers: Vec<u64> = std::fs::read_dir(&folder)
        .map(|entries| {
            entries
                .flatten()
                .filter_map(|entry| {
                    let name = entry.file_name().into_string().ok()?;
                    let stem = name.strip_suffix(".json")?;
                    (!stem.is_empty() && stem.bytes().all(|byte| byte.is_ascii_digit()))
                        .then(|| stem.parse().ok())
                        .flatten()
                })
                .collect()
        })
        .unwrap_or_default();
    numbers.sort_unstable();
    let mut variants = Vec::new();
    for number in numbers {
        if number == 0 {
            continue;
        }
        if let Some(Value::Object(variant)) = read_json(&folder.join(format!("{number}.json"))) {
            if variant
                .get("message")
                .and_then(Value::as_str)
                .is_some_and(|message| !message.is_empty())
            {
                variants.push(variant);
            }
        }
    }
    Some((definition, variants))
}

fn now_millis() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|elapsed| (elapsed.as_secs_f64() * 1000.0) as i64)
        .unwrap_or(0)
}

/// The app's error list and what its rules last saw.
pub struct Errors {
    definitions: HashMap<String, Option<Definition>>,
    entries: Vec<Map<String, Value>>,
    /// Klipper's state and state message as last seen.
    webhooks: Map<String, Value>,
    /// Each board's reported version, by its manifest key, in the order they came.
    versions: Vec<(&'static str, String)>,
    usb_mounted: Option<bool>,
    box_warnings: Vec<(String, String)>,
}

impl Errors {
    pub fn new() -> Errors {
        Errors {
            definitions: HashMap::new(),
            entries: Vec::new(),
            webhooks: Map::new(),
            versions: Vec::new(),
            usb_mounted: None,
            box_warnings: box_warning_codes(),
        }
    }

    pub fn get_all(&self) -> Value {
        json!({"event": "GetAll", "results": self.entries})
    }

    fn definition(&mut self, code: &str) -> Option<&Definition> {
        self.definitions
            .entry(code.to_string())
            .or_insert_with(|| read_definition(code))
            .as_ref()
    }

    /// List a code with the raw text that raised it.
    fn add(&mut self, agent: &Agent, code: &str, raw: &str) {
        let Some((definition, variants)) = self.definition(code) else {
            log(&format!("no definition for {code}; not listing it"));
            return;
        };
        let mut message = english(definition.get("message_translation"));
        let mut process = english(definition.get("prossess_msg_translation"));
        if let Some(variant) = variants
            .iter()
            .find(|variant| raw.contains(variant["message"].as_str().unwrap_or("")))
        {
            message = english(variant.get("message_translation"));
            process = english(variant.get("prossess_msg_translation"));
        }
        let message = message.unwrap_or_else(|| raw.to_string());
        let process = process.unwrap_or_else(|| raw.to_string());
        let popup = definition.contains_key("popup_stlye");
        let error_type = int(definition.get("error_type"));
        let weight = int(definition.get("weight"));
        let timestamp = now_millis();
        if let Some(entry) = self.entries.iter_mut().find(|entry| entry["error_code"] == code) {
            entry.insert("error_message".into(), json!(message));
            entry.insert("prossess_message".into(), json!(process));
            entry.insert("timestamp".into(), json!(timestamp));
            return;
        }
        let entry = json!({
            "error_code": code,
            "error_message": message,
            "error_popup": popup,
            "error_type": error_type,
            "error_weight": weight,
            "prossess_message": process,
            "timestamp": timestamp,
        });
        let Value::Object(entry) = entry else { unreachable!() };
        log(&format!("listed {code}: {message}"));
        self.entries.push(entry.clone());
        agent.send_event("add", entry);
    }

    fn remove(&mut self, agent: &Agent, code: &str) {
        let Some(index) = self.entries.iter().position(|entry| entry["error_code"] == code) else {
            return;
        };
        let entry = self.entries.remove(index);
        log(&format!("cleared {code}"));
        agent.send_event("remove", entry);
    }

    /// Add or remove a code by a condition the app judged both ways.
    fn set(&mut self, agent: &Agent, code: &str, listed: bool, raw: &str) {
        if listed {
            self.add(agent, code, raw);
        } else {
            self.remove(agent, code);
        }
    }

    fn klippy(&mut self, agent: &Agent, webhooks: &Map<String, Value>) {
        let previous = self.webhooks.clone();
        for key in ["state", "state_message"] {
            if let Some(value) = webhooks.get(key) {
                self.webhooks.insert(key.into(), value.clone());
            }
        }
        if self.webhooks == previous {
            return;
        }
        let Some(state) = self.webhooks.get("state").filter(|state| !state.is_null()).cloned() else {
            return;
        };
        let message = self
            .webhooks
            .get("state_message")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let running = matches!(state.as_str(), Some("ready" | "startup"));
        self.set(agent, KLIPPER_ERROR, !running, &message);
    }

    fn boards(&mut self, agent: &Agent, changes: &Map<String, Value>) {
        let mut changed = false;
        for (name, key) in BOARDS {
            let Some(version) = changes
                .get(name)
                .and_then(|board| board.get("mcu_version"))
                .and_then(Value::as_str)
                .filter(|version| !version.is_empty())
            else {
                continue;
            };
            match self.versions.iter_mut().find(|(known, _)| *known == key) {
                Some((_, known)) if known == version => {}
                Some((_, known)) => {
                    *known = version.to_string();
                    changed = true;
                }
                None => {
                    self.versions.push((key, version.to_string()));
                    changed = true;
                }
            }
        }
        if !changed {
            return;
        }
        let manifest = std::fs::read(paths::host(FIRMWARE_MANIFEST))
            .ok()
            .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok());
        let target = |key: &str| -> Option<String> {
            let version = manifest
                .as_ref()?
                .as_object()?
                .get(key)?
                .as_object()?
                .get("version")?
                .as_str()?;
            Some(version.to_string())
        };
        let outdated = self.versions.iter().any(|(key, version)| {
            target(key).is_some_and(|target| !target.is_empty() && !version.starts_with(&target))
        });
        self.set(agent, BOARD_FIRMWARE, outdated, "");
    }

    /// `task` is the Box task as now known, when this update changed it: QIDI's Klipper sends only the task's fields
    /// that changed, so a pause can arrive without `current_step`.
    fn rules(&mut self, agent: &Agent, changes: &Map<String, Value>, task: Option<&Value>) {
        if let Some(Value::Object(webhooks)) = changes.get("webhooks") {
            if webhooks.contains_key("state") || webhooks.contains_key("state_message") {
                self.klippy(agent, webhooks);
            }
        }
        if let Some(sub_status) = changes
            .get("print_stats_manager")
            .and_then(Value::as_object)
            .and_then(|manager| manager.get("sub_status"))
        {
            for (status, code) in SUB_STATUS_CODES {
                self.set(agent, code, sub_status.as_str() == Some(status), "");
            }
        }
        let Some(Value::Object(controller)) = changes.get("multi_color_controller") else {
            return;
        };
        if let Some(Value::Object(task)) = task {
            let paused = task.get("is_paused") == Some(&Value::Bool(true));
            for (step, code) in BOX_TASK_CODES {
                let listed = paused && task.get("current_step").and_then(Value::as_str) == Some(step);
                self.set(agent, code, listed, "");
            }
        }
        if let Some(Value::Array(warnings)) = controller.get("box_warning_info") {
            let texts: Vec<&str> = warnings.iter().filter_map(Value::as_str).collect();
            let codes = std::mem::take(&mut self.box_warnings);
            for (text, code) in &codes {
                self.set(agent, code, texts.contains(&text.as_str()), "");
            }
            self.box_warnings = codes;
        }
    }
}

pub fn status_update(agent: &Arc<Agent>, inner: &mut Inner, changes: &Map<String, Value>) {
    let task = changes
        .get("multi_color_controller")
        .and_then(|controller| controller.get("task"))
        .and(inner.status.get("multi_color_controller"))
        .and_then(|controller| controller.get("task"))
        .cloned();
    inner.errors.rules(agent, changes, task.as_ref());
    inner.errors.boards(agent, changes);
}

pub fn gcode_response(agent: &Arc<Agent>, inner: &mut Inner, params: Option<&Value>) {
    let Some(Value::Array(lines)) = params else {
        return;
    };
    for line in lines.iter().filter_map(Value::as_str) {
        if line.starts_with("!! ") {
            inner.errors.add(agent, KLIPPER_WARNING, line);
        }
    }
}

/// Klipper's state from Moonraker, for the states a status subscription doesn't follow.
pub fn query_klippy(agent: &Arc<Agent>) {
    let Ok(Value::Object(info)) = agent.call("printer.info", None) else {
        return;
    };
    if let Some(state) = info.get("state") {
        let message = info.get("state_message").cloned().unwrap_or_else(|| json!(""));
        let webhooks: Map<String, Value> = [
            ("state".to_string(), state.clone()),
            ("state_message".to_string(), message),
        ]
        .into_iter()
        .collect();
        agent.lock().errors.klippy(agent, &webhooks);
    }
}

// ---- The USB drive --------------------------------------------------------------------------------------------------

fn usb_path(agent: &Agent) -> String {
    agent
        .printer_data
        .join("gcodes")
        .join("USB")
        .to_string_lossy()
        .into_owned()
}

fn mounted(path: &str) -> bool {
    let Ok(bytes) = std::fs::read(paths::host(MOUNTS)) else {
        return false;
    };
    String::from_utf8_lossy(&bytes).lines().any(|line| {
        let fields: Vec<&str> = line.split_whitespace().collect();
        fields.len() > 1 && fields[1].replace("\\040", " ") == path
    })
}

/// Free space for unprivileged users, in MB, as the app measured it.
fn free_mb(path: &str) -> Option<f64> {
    let path = CString::new(path).ok()?;
    // SAFETY: statvfs fills the zeroed structure for a NUL-terminated path.
    let mut stats: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(path.as_ptr(), &mut stats) } != 0 {
        return None;
    }
    Some(stats.f_bsize as f64 * stats.f_bavail as f64 / 1024.0 / 1024.0)
}

/// A USB drive at printer_data/gcodes/USB with under 1 GB free.
pub fn usb_check(agent: &Arc<Agent>, inner: &mut Inner) {
    let path = usb_path(agent);
    let is_mounted = mounted(&path);
    // A drive mounted since the last check gets its .3mf files' thumbnails; the scan at the start covers one already in.
    if is_mounted && inner.errors.usb_mounted == Some(false) {
        agent.thumbnails.scan_usb();
    }
    inner.errors.usb_mounted = Some(is_mounted);
    if !is_mounted {
        inner.errors.remove(agent, USB_LOW);
        return;
    }
    let Some(free) = free_mb(&path) else {
        return;
    };
    if free < USB_LOW_MB {
        inner.errors.add(agent, USB_LOW, "");
    } else if free > USB_LOW_MB {
        inner.errors.remove(agent, USB_LOW);
    }
}

pub fn file_change(agent: &Arc<Agent>, inner: &mut Inner, params: Option<&Value>) {
    let Some(Value::Array(changes)) = params else {
        return;
    };
    for change in changes {
        let path = change
            .get("item")
            .and_then(|item| item.get("path"))
            .and_then(Value::as_str);
        if path.is_some_and(|path| path == "USB" || path.starts_with("USB/")) {
            usb_check(agent, inner);
            return;
        }
    }
}

/// The two polls: Klipper's state every 5 s while it isn't ready, and the USB mount every 30 s.
pub fn start(agent: &Arc<Agent>) {
    let watcher = Arc::clone(agent);
    thread::spawn(move || loop {
        thread::sleep(clock::seconds(KLIPPY_POLL_SECONDS));
        let ready = watcher.lock().klippy_state.as_deref() == Some("ready");
        if watcher.connected() && !ready {
            query_klippy(&watcher);
        }
    });
    let watcher = Arc::clone(agent);
    thread::spawn(move || loop {
        thread::sleep(clock::seconds(USB_POLL_SECONDS));
        if !watcher.connected() {
            continue;
        }
        let path = usb_path(&watcher);
        let mut inner = watcher.lock();
        if Some(mounted(&path)) != inner.errors.usb_mounted {
            usb_check(&watcher, &mut inner);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn definition_numbers_read_as_pythons_int() {
        assert_eq!(int(Some(&json!(15))), 15);
        assert_eq!(int(Some(&json!("5"))), 5);
        assert_eq!(int(Some(&json!(" 7 "))), 7);
        assert_eq!(int(Some(&json!("1.5"))), 0);
        assert_eq!(int(Some(&json!(2.9))), 2);
        assert_eq!(int(Some(&json!(true))), 1);
        assert_eq!(int(Some(&Value::Null)), 0);
        assert_eq!(int(None), 0);
    }

    #[test]
    fn the_box_warnings_are_the_apps_texts() {
        let codes = box_warning_codes();
        assert_eq!(codes.len(), 13);
        assert_eq!(
            codes[4],
            (
                "BOX 1 experienced a heating timeout during heating and has automatically turned off the heating. \
                 Please check if the lid is closed."
                    .to_string(),
                "QDC_300_002_005_005".to_string()
            )
        );
        assert_eq!(codes[11].1, "QDC_300_002_005_012");
        assert!(codes[8]
            .0
            .starts_with("BOX 1 experienced heating timeout during drying and"));
    }
}
