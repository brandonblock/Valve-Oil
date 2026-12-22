//! `vo-services qidi-agent`: Valve Oil's stand-in for what QIDI's touchscreen app does besides drawing the screen. Run
//! as qidi by vo-qidi-agent.service. Valve Oil patches those duties out of the reviewed app builds
//! (installer/runtime/qidiclient_firmware_popup.py), so they are done here whichever touchscreen app runs, or none:
//!
//! - the Moonraker extension agent QIDI's components call, under the app's own name and QIDI's firmware version,
//!   answering the app's methods in its result shapes;
//! - the print state power-loss resume reads, written as the app writes it ([`print_state`]);
//! - resuming a print after the Klipper errors the app resumes from ([`resume`]);
//! - saving box_count;
//! - the error list ([`errors`]), the print file list and statistics and the official filament list ([`files`]), and
//!   LAN discovery ([`lan`]);
//! - the plate thumbnails of .gcode.3mf files under printer_data/gcodes/.thumbs, where QIDI's Moonraker names them
//!   ([`thumbnails`]);
//! - and, not one of the app's duties, keeping the camera capturing every frame for a timelapse ([`camera_keeper`]).
//!
//! The app's QIDI cloud work, its P2P remote access, and its decryption of the cloud account for QIDI's MQTT component
//! are patched out of the app and done by nothing, since Valve Oil keeps the printer off QIDI's servers. So is the
//! app's pause for a spaghetti report from QIDI's AI service, since Valve Oil keeps that service stopped.
//!
//! It connects under the app's agent name, which QIDI's firmware manifest gives as its SOC file's name up to "_SOC_"
//! (QD_MAX4, QD_PLUS5, S5, QD_Q2), and speaks JSON-RPC to Moonraker over Moonraker's Unix socket.
//!
//! Moonraker's notifications are taken one at a time on the connection's reader thread, holding [`Inner`], as the
//! Python agent took them on its event loop. Whatever they lead to that waits for Moonraker runs on another thread.

mod camera_keeper;
mod errors;
pub(crate) mod files;
mod lan;
mod print_state;
mod resume;
mod thumbnails;

use std::path::PathBuf;
use std::sync::{mpsc, Arc, Condvar, Mutex, MutexGuard};
use std::thread;
use std::time::Duration;

use serde_json::{json, Map, Value};
use vo_common::{clock, paths, signals};
use vo_moonraker::rpc::{self, Connection, RpcError};

const FIRMWARE_MANIFEST: &str = "/home/qidi/update/firmware_manifest.json";
const PRINTER_DATA: &str = "/home/qidi/printer_data";
const SERIAL_BY_ID: &str = "/dev/serial/by-id";
const CPUINFO: &str = "/proc/cpuinfo";
const RECONNECT_SECONDS: f64 = 2.0;
const CALL_TIMEOUT: Duration = Duration::from_secs(30);
/// How the error of a call to a method Moonraker doesn't have starts.
const METHOD_NOT_FOUND: &str = "-32601 ";

fn log(message: &str) {
    println!("vo_qidi_agent: {message}");
}

// ---- Printer facts ------------------------------------------------------------------------------------------------

fn manifest() -> Option<Value> {
    serde_json::from_slice(&std::fs::read(paths::host(FIRMWARE_MANIFEST)).ok()?).ok()
}

/// QIDI's SOC version, the version the app reports.
fn firmware_version(manifest: Option<&Value>) -> Option<String> {
    let version = manifest?.get("SOC")?.get("version")?.as_str()?;
    (!version.is_empty()).then(|| version.to_string())
}

/// The app's agent name, from the SOC file QIDI's firmware manifest names.
fn agent_name(manifest: Option<&Value>) -> Option<String> {
    let soc_file = manifest?.get("SOC")?.get("file")?.as_str()?;
    let (name, _) = soc_file.split_once("_SOC_")?;
    (!name.is_empty()).then(|| name.to_string())
}

/// The CPU serial number, upper-cased, which the app uses as the device's ID.
fn serial_number() -> String {
    let Ok(bytes) = std::fs::read(paths::host(CPUINFO)) else {
        return String::new();
    };
    for line in String::from_utf8_lossy(&bytes).lines() {
        let (key, value) = line.split_once(':').unwrap_or((line, ""));
        if key.trim() == "Serial" {
            return value.trim().to_uppercase();
        }
    }
    String::new()
}

/// Whether a /dev/serial/by-id name is a USB QIDI Box, as the app and Valve Oil's Box monitor tell.
fn is_box(name: &str) -> bool {
    name.strip_prefix("usb-Klipper_")
        .is_some_and(|rest| rest.starts_with("02.03") || name.contains("QIDI_BOX_V"))
}

fn usb_box_count() -> i64 {
    let Ok(entries) = std::fs::read_dir(paths::host(SERIAL_BY_ID)) else {
        return 0;
    };
    entries
        .flatten()
        .filter(|entry| entry.file_name().to_str().is_some_and(is_box))
        .count() as i64
}

/// The Klipper objects and fields the agent follows. Each part asks for its own, and Moonraker gets their union, each
/// object's fields sorted, in the order the parts were set up.
fn subscribed() -> Map<String, Value> {
    let parts: [&[(&str, &[&str])]; 7] = [
        print_state::OBJECTS,
        resume::OBJECTS,
        &[("save_variables", &["variables"])],
        errors::OBJECTS,
        errors::BOARD_OBJECTS,
        lan::OBJECTS,
        camera_keeper::OBJECTS,
    ];
    let mut objects: Vec<(&str, Vec<&str>)> = Vec::new();
    for part in parts {
        for (name, fields) in part {
            match objects.iter_mut().find(|(known, _)| known == name) {
                Some((_, known)) => known.extend_from_slice(fields),
                None => objects.push((name, fields.to_vec())),
            }
        }
    }
    objects
        .into_iter()
        .map(|(name, mut fields)| {
            fields.sort_unstable();
            fields.dedup();
            (name.to_string(), json!(fields))
        })
        .collect()
}

// ---- The agent ----------------------------------------------------------------------------------------------------

/// What the agent's parts change as Moonraker's status and events come in, one at a time.
pub struct Inner {
    /// The latest value of every subscribed object, merged from Moonraker's updates.
    pub status: Map<String, Value>,
    pub klippy_state: Option<String>,
    print_state: print_state::Recorder,
    resume: resume::Watch,
    errors: errors::Errors,
    keeper: camera_keeper::Keeper,
    /// Moonraker connected since the SSDP sender last took its values.
    ssdp_stale: bool,
}

impl Inner {
    pub fn print_state(&self) -> Option<&str> {
        self.status.get("print_stats")?.get("state")?.as_str()
    }
}

pub struct Agent {
    pub name: String,
    pub version: String,
    pub serial: String,
    pub printer_data: PathBuf,
    connection: Mutex<Option<Connection>>,
    inner: Mutex<Inner>,
    events: Mutex<mpsc::Sender<(&'static str, Map<String, Value>)>>,
    writes: Writes,
    files: files::Files,
    thumbnails: thumbnails::Thumbnails,
}

#[derive(Debug)]
pub struct NotConnected;

impl std::fmt::Display for NotConnected {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "Moonraker is not connected")
    }
}

impl Agent {
    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn connection(&self) -> Option<Connection> {
        self.connection
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()
    }

    pub fn connected(&self) -> bool {
        self.connection().is_some()
    }

    /// A Moonraker call. Fails while Moonraker isn't connected.
    pub fn call(&self, method: &str, params: Option<Value>) -> Result<Value, String> {
        let connection = self.connection().ok_or_else(|| NotConnected.to_string())?;
        connection
            .call(method, params, CALL_TIMEOUT)
            .map_err(|error| error.to_string())
    }

    pub fn gcode(&self, script: &str) -> Result<Value, String> {
        self.call("printer.gcode.script", Some(json!({"script": script})))
    }

    /// A value of QIDI's config table, as the app reads it. QIDI's Moonraker answers
    /// {"status": "success", "result": {"<section>.<key>": value}}.
    pub fn config_get(&self, section: &str, key: &str, default: Value) -> Result<Value, String> {
        let reply = self.call(
            "server.database.config.select",
            Some(json!({"section": section, "key": key, "default": default})),
        )?;
        Ok(match reply.get("result").and_then(Value::as_object) {
            Some(values) => values.get(&format!("{section}.{key}")).cloned().unwrap_or(default),
            None => default,
        })
    }

    /// Send an error list event to every Moonraker client, after those before it.
    fn send_event(&self, event: &'static str, entry: Map<String, Value>) {
        let _ = self
            .events
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .send((event, entry));
    }

    /// Write a record's print_state rows, after those before them.
    fn write_print_state(&self, rows: Vec<(&'static str, String)>) {
        self.writes.push(rows);
    }

    // ---- Moonraker's side --------------------------------------------------------------------------------------

    fn status_update(self: &Arc<Self>, inner: &mut Inner, changes: &Map<String, Value>) {
        for (name, fields) in changes {
            match fields {
                Value::Object(fields) => {
                    let entry = inner
                        .status
                        .entry(name.clone())
                        .or_insert_with(|| Value::Object(Map::new()));
                    if !entry.is_object() {
                        *entry = Value::Object(Map::new());
                    }
                    let entry = entry.as_object_mut().expect("an object");
                    vo_moonraker::status::merge_fields(name, entry, fields);
                }
                other => {
                    inner.status.insert(name.clone(), other.clone());
                }
            }
        }
        print_state::update(self, inner, changes);
        resume::update(self, inner, changes);
        errors::status_update(self, inner, changes);
        camera_keeper::status_update(self, inner, changes);
    }

    /// Keep [`NOTIFICATIONS`] in step with the methods taken here.
    fn notification(self: &Arc<Self>, method: &str, params: Option<Value>) {
        match method {
            "notify_status_update" => {
                if let Some(Value::Object(changes)) = params.as_ref().and_then(|params| params.get(0)) {
                    let mut inner = self.lock();
                    self.status_update(&mut inner, changes);
                }
            }
            "notify_klippy_ready" => {
                self.lock().klippy_state = Some("ready".into());
                let agent = Arc::clone(self);
                thread::spawn(move || agent.subscribe());
                // box_count is saved with each Klipper start.
                let agent = Arc::clone(self);
                thread::spawn(move || agent.save_box_count());
            }
            "notify_klippy_shutdown" => self.lock().klippy_state = Some("shutdown".into()),
            "notify_klippy_disconnected" => self.lock().klippy_state = Some("disconnected".into()),
            "notify_gcode_response" => {
                let mut inner = self.lock();
                errors::gcode_response(self, &mut inner, params.as_ref());
            }
            "notify_filelist_changed" => {
                self.files.invalidate();
                self.thumbnails.file_change(params.as_ref());
                let mut inner = self.lock();
                errors::file_change(self, &mut inner, params.as_ref());
            }
            "notify_timelapse_event" => {
                let agent = Arc::clone(self);
                thread::spawn(move || camera_keeper::refresh(&agent));
            }
            _ => {}
        }
    }

    fn request(&self, method: &str) -> Result<Value, RpcError> {
        // The error list has no api. alias, as in the app; the file methods have one each.
        if method == "get_all_error_list" {
            return Ok(self.lock().errors.get_all());
        }
        match method.strip_prefix("api.").unwrap_or(method) {
            "qidiclient.files.list" => Ok(self.files.list(&self.printer_data)),
            "qidiclient.files.stats" => Ok(self.files.stats(&self.printer_data)),
            "qidiclient.config.offical_filament_list" => Ok(self.files.filament_list(&self.printer_data)),
            _ => Err(RpcError::new(-32601, format!("Method not found: {method}"))),
        }
    }

    fn subscribe(self: &Arc<Self>) {
        let objects = Value::Object(subscribed());
        match self.call("printer.objects.subscribe", Some(json!({"objects": objects}))) {
            Ok(result) => {
                let status = match result.get("status") {
                    Some(Value::Object(status)) => status.clone(),
                    _ => Map::new(),
                };
                let mut inner = self.lock();
                inner.status = Map::new();
                self.status_update(&mut inner, &status);
            }
            Err(error) => log(&format!("subscribing to Klipper's status failed: {error}")),
        }
    }

    fn klippy_state_now(&self) -> Option<String> {
        let info = self.call("server.info", None).ok()?;
        info.get("klippy_state")?.as_str().map(str::to_string)
    }

    /// What each part does as Moonraker connects, in the order the Python agent's parts did it.
    fn on_connected(self: &Arc<Self>) {
        let state = self.klippy_state_now();
        self.lock().klippy_state = state;
        self.subscribe();
        self.save_box_count();
        errors::query_klippy(self);
        {
            let mut inner = self.lock();
            errors::usb_check(self, &mut inner);
            inner.ssdp_stale = true;
        }
        camera_keeper::refresh(self);
    }

    /// Save box_count from the USB Boxes connected, as QIDI's patched app did: after connecting to Moonraker and each
    /// time Klipper becomes ready. Valve Oil's Box monitor writes box.cfg for a Box change and restarts Klipper when
    /// the printer is idle, so the count is saved with the box.cfg Klipper runs with.
    fn save_box_count(&self) {
        let saved = {
            let inner = self.lock();
            if !self.connected() || inner.klippy_state.as_deref() != Some("ready") {
                return;
            }
            inner
                .status
                .get("save_variables")
                .and_then(|value| value.get("variables"))
                .and_then(|value| value.get("box_count"))
                .cloned()
        };
        let count = usb_box_count();
        // Python's ==, for which True is 1 and 2.0 is 2.
        let same = match saved {
            Some(Value::Bool(saved)) => i64::from(saved) == count,
            Some(Value::Number(saved)) => saved.as_f64() == Some(count as f64),
            _ => false,
        };
        if same {
            return;
        }
        if let Err(error) = self.gcode(&format!("SAVE_VARIABLE VARIABLE=box_count VALUE={count}")) {
            log(&format!("saving box_count failed: {error}"));
        }
    }
}

struct Handler(Arc<Agent>);

impl rpc::Handler for Handler {
    fn request(&self, _connection: &Connection, method: &str, _params: Value) -> Result<Value, RpcError> {
        self.0.request(method)
    }

    fn notification(&self, _connection: &Connection, method: &str, params: Option<Value>) {
        self.0.notification(method, params);
    }

    fn takes(&self, method: &str) -> bool {
        NOTIFICATIONS.contains(&method)
    }
}

/// The notifications [`Agent::notification`] acts on.
const NOTIFICATIONS: [&str; 7] = [
    "notify_status_update",
    "notify_klippy_ready",
    "notify_klippy_shutdown",
    "notify_klippy_disconnected",
    "notify_gcode_response",
    "notify_filelist_changed",
    "notify_timelapse_event",
];

fn connect_once(agent: &Arc<Agent>, socket: &std::path::Path) -> Result<(), String> {
    let connection =
        Connection::connect(socket, Arc::new(Handler(Arc::clone(agent)))).map_err(|error| error.to_string())?;
    let identified = connection.call(
        "server.connection.identify",
        Some(json!({"client_name": agent.name, "version": agent.version, "type": "agent", "url": "local"})),
        CALL_TIMEOUT,
    );
    if let Err(error) = identified {
        connection.close();
        return Err(error.to_string());
    }
    *agent.connection.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(connection.clone());
    log(&format!(
        "connected to Moonraker as agent {} {}",
        agent.name, agent.version
    ));
    agent.on_connected();
    connection.wait_closed();
    *agent.connection.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = None;
    connection.close();
    Ok(())
}

/// The print_state rows waiting to be written, in the order they were first asked for, with one value per key: a row
/// asked for again before it was written is written once, with its newest value. When Moonraker keeps up, each record's
/// rows are written as they come; after Moonraker stalled (issue #489), the rows asked for meanwhile go once each, not
/// every value they held in turn.
#[derive(Default)]
struct Writes {
    rows: Mutex<Vec<(&'static str, String)>>,
    waiting: Condvar,
}

impl Writes {
    /// All of a record's rows at once, so they are written together.
    fn push(&self, record: Vec<(&'static str, String)>) {
        if record.is_empty() {
            return;
        }
        let mut rows = self.rows.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        for (key, value) in record {
            match rows.iter_mut().find(|(waiting, _)| *waiting == key) {
                Some(row) => row.1 = value,
                None => rows.push((key, value)),
            }
        }
        self.waiting.notify_one();
    }

    /// Every row waiting to be written, waiting for one.
    fn take(&self) -> Vec<(&'static str, String)> {
        let mut rows = self.rows.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        while rows.is_empty() {
            rows = self.waiting.wait(rows).unwrap_or_else(|poisoned| poisoned.into_inner());
        }
        std::mem::take(&mut *rows)
    }
}

/// Writes the rows that wait in one call, which QIDI's Moonraker saves in one transaction: a print saves a record about
/// once a second, of three or four rows, and each transaction flushes the database to the eMMC. A Moonraker without
/// that call gets them one at a time.
fn writer(agent: Arc<Agent>) {
    let mut batches = true;
    loop {
        let rows = agent.writes.take();
        let mut items: Vec<Value> = rows
            .into_iter()
            .map(|(key, value)| json!({"section": "print_state", "key": key, "value": value}))
            .collect();
        if batches {
            match agent.call(
                "server.database.config.update_batch",
                Some(json!({"items": items.as_slice()})),
            ) {
                Err(error) if error.starts_with(METHOD_NOT_FOUND) => batches = false,
                Err(error) => log(&format!("writing print_state failed: {error}")),
                Ok(_) => {}
            }
        }
        if !batches {
            for item in items.drain(..) {
                let key = item["key"].clone();
                if let Err(error) = agent.call("server.database.config.update", Some(item)) {
                    log(&format!("writing print_state.{key} failed: {error}"));
                }
            }
        }
    }
}

fn publisher(agent: Arc<Agent>, events: mpsc::Receiver<(&'static str, Map<String, Value>)>) {
    for (event, entry) in events {
        let code = entry
            .get("error_code")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let data = json!({"event": errors::EVENT, "data": {"event": event, "results": entry}});
        if let Err(error) = agent.call("printer.connection.send_event_to_all", Some(data)) {
            errors::log(&format!("sending {event} {code} failed: {error}"));
        }
    }
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services qidi-agent");
        return 2;
    }
    let stop = match signals::Stop::install() {
        Ok(stop) => stop,
        Err(error) => {
            log(&format!("can't catch signals: {error}"));
            return 1;
        }
    };
    let manifest = manifest();
    let Some(name) = agent_name(manifest.as_ref()) else {
        log(&format!(
            "QIDI's firmware manifest {FIRMWARE_MANIFEST} doesn't name the printer"
        ));
        return 1;
    };
    let (events, published) = mpsc::channel();
    let agent = Arc::new(Agent {
        name,
        version: firmware_version(manifest.as_ref()).unwrap_or_default(),
        serial: serial_number(),
        printer_data: paths::host(PRINTER_DATA),
        connection: Mutex::new(None),
        inner: Mutex::new(Inner {
            status: Map::new(),
            klippy_state: None,
            print_state: print_state::Recorder::new(),
            resume: resume::Watch::default(),
            errors: errors::Errors::new(),
            keeper: camera_keeper::Keeper::default(),
            ssdp_stale: false,
        }),
        events: Mutex::new(events),
        writes: Writes::default(),
        files: files::Files::default(),
        thumbnails: thumbnails::Thumbnails::default(),
    });
    {
        let agent = Arc::clone(&agent);
        thread::spawn(move || writer(agent));
    }
    {
        let agent = Arc::clone(&agent);
        thread::spawn(move || publisher(agent, published));
    }
    errors::start(&agent);
    lan::start(&agent);
    thumbnails::start(&agent);
    thread::spawn(move || {
        while !stop.wait(Duration::from_secs(3600)) {}
        std::process::exit(0);
    });
    let socket = paths::host(vo_moonraker::SOCKET);
    loop {
        if let Err(error) = connect_once(&agent, &socket) {
            log(&format!("Moonraker not reachable: {error}"));
        }
        thread::sleep(clock::seconds(RECONNECT_SECONDS));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_agent_is_named_as_the_app_from_qidis_firmware_manifest() {
        for (soc_file, name) in [
            ("QD_MAX4_SOC_01.01.07.02_20261123_Release_NA", Some("QD_MAX4")),
            ("QD_PLUS5_SOC_01.01.02.02_20261123_Release_NA", Some("QD_PLUS5")),
            ("S5_SOC_01.01.02.01_20261016_Release_NA", Some("S5")),
            ("_SOC_01", None),
            ("unnamed", None),
        ] {
            let manifest = json!({"SOC": {"file": soc_file, "version": "01.01.02.01"}});
            assert_eq!(agent_name(Some(&manifest)).as_deref(), name, "{soc_file}");
        }
        assert_eq!(agent_name(None), None);
        assert_eq!(firmware_version(Some(&json!({"SOC": {"version": ""}}))), None);
    }

    #[test]
    fn boxes_are_told_by_their_usb_names() {
        assert!(is_box("usb-Klipper_QIDI_BOX_V2_4B8E-if00"));
        assert!(is_box("usb-Klipper_02.03.00.11_3F2A-if00"));
        assert!(!is_box("usb-Klipper_rp2040_E6625C05E7-if00"));
        assert!(!is_box("usb-1a86_QIDI_BOX_V1-if00"));
    }
}
