//! Wi-Fi for Valve Oil UI, and the qidi password.
//!
//! QIDI's firmware runs wpa_supplicant on wlan0 (makerbase-wlan0.service), and its touchscreen app scans and joins
//! through wpa_supplicant's control socket. installer/runtime/wifi_scan.py asks the same socket, as root, for the
//! network wlan0 is on and the networks it sees, and changes no network setting. installer/runtime/wifi_join.py joins a
//! network through the same socket, keeping the printer on its network until the new one works; it reads the request,
//! password included, from its input. The last scan and join are kept in memory until this service restarts.
//!
//! installer/runtime/wifi_power.py turns Wi-Fi off and on through the same socket, as QIDI's touchscreen Wi-Fi switch
//! does, and the switch itself, general.wlan in QIDI Moonraker's config table, keeps the choice. Wi-Fi is turned off
//! only while the printer is connected over Ethernet, so it can't take the printer off the network. QIDI's app turns
//! Wi-Fi off at its start while its switch is off; while the VO screen has the touchscreen instead, this service does
//! that at its own start, and only on Ethernet ([`Wifi::keep_switch_at_start`]).
//!
//! The password change checks the current password with `sudo -v`, as sudo asks the qidi user for its own, or with `su`
//! where sudo refuses that user, and sets the new one with chpasswd as root. All read it from their input, so it is on
//! no command line and in no environment, and neither password is logged or kept.

use std::fs;
use std::net::Ipv4Addr;
use std::path::Path;
use std::sync::{Arc, Mutex, MutexGuard, TryLockError};
use std::thread;
use std::time::Duration;

use serde_json::{json, Map, Value};
use vo_common::root::{self, AsRoot};
use vo_common::{command, pyjson};

use super::body::{self, BUNDLE, INSTALLER_MISSING};
use super::jobs::PYTHON;
use super::live::{self, live_printer, Live};
use super::util::{host, is_file, log, now, printable, py_repr, record, records, text, Object};
use super::Refusal;

const NET_CLASS: &str = "/sys/class/net";
const WIFI_INTERFACE: &str = "wlan0";
const ETHERNET_INTERFACE: &str = "eth0";
const WIFI_SCAN: &str = "/home/qidi/valve-oil/installer/runtime/wifi_scan.py";
const WIFI_JOIN: &str = "/home/qidi/valve-oil/installer/runtime/wifi_join.py";
const WIFI_POWER: &str = "/home/qidi/valve-oil/installer/runtime/wifi_power.py";
/// The switch sends wpa_supplicant two commands, after systemd-run starts Python.
const WIFI_POWER_TIMEOUT: u64 = 30;
/// How long QIDI Moonraker's config table may take to answer GET api/wifi.
const SWITCH_READ_TIMEOUT: Duration = Duration::from_secs(2);
/// How long the start waits for the touchscreen app and QIDI Moonraker, how often it looks, and how long it then waits
/// for Ethernet. QIDI's app turned Wi-Fi off 50 seconds after a boot.
const START_WAIT_SECONDS: f64 = 600.0;
const START_POLL_SECONDS: f64 = 5.0;
const START_ETHERNET_SECONDS: f64 = 60.0;
const START_TRIES: u32 = 3;
const SWITCH_UNSAVED: &str = "Moonraker didn't save the Wi-Fi setting.";
const WIFI_SCAN_TIMEOUT: u64 = 45;
/// Longer than the join's own waits: connecting twice, an address each time, and putting the old network back.
const WIFI_JOIN_TIMEOUT: u64 = 300;
const WIFI_JOIN_OUTCOMES: [&str; 6] = [
    "joined",
    "wrong_password",
    "not_found",
    "timed_out",
    "no_address",
    "failed",
];
/// How old a printer state GET api/wifi shows may be: the page polls every 2 s during a scan or join.
const LIVE_AGE_SECONDS: f64 = 5.0;
const MAX_NETWORKS: usize = 60;
const MAX_SSID: usize = 64;
const WIFI_SECURITY: [&str; 4] = ["open", "wep", "wpa", "enterprise"];
pub const ROOT_REFUSED: &str = "systemd-run couldn't start it as root; QIDI's firmware lets the qidi user do that \
                                without a password, unless that was changed on this printer.";
const PASSWORD_MIN: usize = 8;
const PASSWORD_MAX: usize = 128;
const PASSWORD_TIMEOUT: Duration = Duration::from_secs(30);
const QIDI_DEFAULT_PASSWORD: &str = "qiditech";

fn wifi_message(code: &str) -> &'static str {
    match code {
        "scan_running" => "a Wi-Fi scan is running",
        "join_running" => "a Wi-Fi network is being joined",
        "switch_running" => "Wi-Fi is being turned on or off",
        "no_ethernet" => "the printer isn't connected over Ethernet",
        "no_wifi_adapter" => "this printer has no Wi-Fi adapter",
        "printing" => "a print is running or paused",
        _ => "Klipper didn't report whether a print is running",
    }
}

fn idle_scan() -> Object {
    record(Some(
        &json!({"state": "idle", "started_at": null, "finished_at": null, "error": null, "current": null,
                        "networks": []}),
    ))
    .clone()
}

fn idle_join() -> Object {
    record(Some(
        &json!({"state": "idle", "ssid": null, "started_at": null, "finished_at": null, "outcome": null,
                        "error": null, "address": null}),
    ))
    .clone()
}

struct State {
    scan: Object,
    join: Object,
    /// Wi-Fi is being turned on or off.
    switching: bool,
}

impl State {
    fn blockers(&self, adapter: bool, live: &Live) -> Vec<Value> {
        blockers(
            adapter,
            self.scan["state"] == json!("scanning"),
            live,
            self.join["state"] == json!("joining"),
            self.switching,
        )
    }
}

/// Wi-Fi scans, joins, and the switch: one at a time, the last scan and join kept in memory.
#[derive(Clone)]
pub struct Wifi {
    state: Arc<Mutex<State>>,
}

fn adapter() -> bool {
    host(&format!("{NET_CLASS}/{WIFI_INTERFACE}")).exists()
}

impl Wifi {
    pub fn new() -> Wifi {
        Wifi {
            state: Arc::new(Mutex::new(State {
                scan: idle_scan(),
                join: idle_join(),
                switching: false,
            })),
        }
    }

    fn lock(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The Wi-Fi body (GET api/wifi), with the printer's state read now unless `live` is given.
    pub fn body(&self, live: Option<&Live>) -> Value {
        let adapter = adapter();
        let (scan, join, switching) = {
            let state = self.lock();
            (state.scan.clone(), state.join.clone(), state.switching)
        };
        let read;
        let live = match live {
            Some(live) => live,
            None => {
                // Only shown here; a scan or join reads the printer again before it starts.
                read = live::recent(vo_common::clock::seconds(LIVE_AGE_SECONDS));
                &read
            }
        };
        let blocked = blockers(
            adapter,
            scan["state"] == json!("scanning"),
            live,
            join["state"] == json!("joining"),
            switching,
        );
        let ethernet = ethernet();
        let enabled = if adapter {
            qidi_switch(SWITCH_READ_TIMEOUT)
        } else {
            None
        };
        json!({
            "adapter": adapter,
            "enabled": enabled,
            "wifi": link(WIFI_INTERFACE),
            "ethernet": ethernet,
            "scan": scan,
            "join": join,
            "scan_allowed": blocked.is_empty(),
            "blocked_by": blocked,
        })
    }

    pub fn start(&self) -> Result<Value, Refusal> {
        let adapter = adapter();
        let live = live_printer();
        {
            let mut state = self.lock();
            let blocked = state.blockers(adapter, &live);
            if !blocked.is_empty() {
                return Err(Refusal::conflict("Wi-Fi can't be scanned now", blocked));
            }
            state.scan.insert("state".into(), json!("scanning"));
            state.scan.insert("started_at".into(), json!(now()));
            state.scan.insert("finished_at".into(), Value::Null);
            state.scan.insert("error".into(), Value::Null);
        }
        let body = self.body(Some(&live));
        let wifi = self.clone();
        thread::spawn(move || wifi.scan());
        log("Started a Wi-Fi scan");
        Ok(body)
    }

    fn scan(&self) {
        let mut result = Map::new();
        match run_scan() {
            Ok((current, networks)) => {
                log(&format!("Wi-Fi scan found {} networks", networks.len()));
                result.insert("state".into(), json!("done"));
                result.insert("error".into(), Value::Null);
                result.insert("current".into(), current.map_or(Value::Null, Value::Object));
                result.insert(
                    "networks".into(),
                    Value::Array(networks.into_iter().map(Value::Object).collect()),
                );
            }
            Err(error) => {
                log(&format!("Wi-Fi scan failed: {error}"));
                result.insert("state".into(), json!("failed"));
                result.insert("error".into(), json!(error));
            }
        }
        let mut state = self.lock();
        state.scan.extend(result);
        state.scan.insert("finished_at".into(), json!(now()));
    }

    /// Start joining a network the last scan saw; the password goes only to the root script's input.
    pub fn join(&self, request: &Object) -> Result<Value, Refusal> {
        let ssid = request.get("ssid");
        let password = request.get("password");
        let shape = request.keys().all(|key| key == "ssid" || key == "password")
            && ssid.and_then(Value::as_str).is_some_and(|ssid| !ssid.is_empty())
            && matches!(password, None | Some(Value::Null) | Some(Value::String(_)));
        if !shape {
            return Err(Refusal::request(
                400,
                "Expected {\"ssid\": \"...\", \"password\": \"...\"}.",
            ));
        }
        let ssid = ssid.and_then(Value::as_str).unwrap_or("").to_string();
        let mut password = password.and_then(Value::as_str).map(str::to_string);
        let adapter = adapter();
        let live = live_printer();
        {
            let mut state = self.lock();
            let blocked = state.blockers(adapter, &live);
            if !blocked.is_empty() {
                return Err(Refusal::conflict("Wi-Fi can't be joined now", blocked));
            }
            let network = state.scan["networks"]
                .as_array()
                .and_then(|networks| networks.iter().find(|network| network["ssid"] == json!(ssid)).cloned());
            let Some(network) = network else {
                return Err(Refusal::request(
                    400,
                    "The last scan didn't see that network. Scan again.",
                ));
            };
            let security = network["security"].as_str();
            if matches!(security, Some("enterprise" | "wep")) {
                return Err(Refusal::request(
                    400,
                    "The printer can't join an enterprise or WEP network.",
                ));
            }
            if security == Some("open") {
                password = None;
            } else if password.as_deref().is_none_or(str::is_empty) {
                return Err(Refusal::request(400, "This network needs a password."));
            } else if let Some(problem) = password.as_deref().and_then(wifi_password_problem) {
                return Err(Refusal::request(400, problem));
            }
            let mut join = idle_join();
            join.insert("state".into(), json!("joining"));
            join.insert("ssid".into(), json!(ssid));
            join.insert("started_at".into(), json!(now()));
            state.join = join;
        }
        let body = self.body(Some(&live));
        let wifi = self.clone();
        let joining = ssid.clone();
        thread::spawn(move || wifi.join_network(&joining, password.as_deref()));
        log(&format!("Joining Wi-Fi network {}", py_repr(&ssid)));
        Ok(body)
    }

    fn join_network(&self, ssid: &str, password: Option<&str>) {
        let found = run_join(ssid, password).unwrap_or_else(|error| {
            record(Some(&json!({"outcome": "failed", "error": error, "address": null}))).clone()
        });
        let joined = found["outcome"] == json!("joined");
        if joined {
            log(&format!(
                "Joined Wi-Fi network {} at {}",
                py_repr(ssid),
                found["address"].as_str().map_or("None".to_string(), str::to_string)
            ));
        } else {
            log(&format!(
                "Wi-Fi network {} wasn't joined ({}): {}",
                py_repr(ssid),
                found["outcome"].as_str().unwrap_or(""),
                found["error"].as_str().unwrap_or("None")
            ));
        }
        if joined && !turn_qidi_wifi_switch_on() {
            log(
                "QIDI's Wi-Fi switch couldn't be turned on; the touchscreen app turns Wi-Fi off at its next start if \
                 its switch is off",
            );
        }
        let mut state = self.lock();
        state
            .join
            .insert("state".into(), json!(if joined { "joined" } else { "failed" }));
        state.join.insert("finished_at".into(), json!(now()));
        state.join.extend(found);
        if joined {
            // The last scan's networks, with the joined one now the one the printer is on.
            let networks: Vec<Value> = state.scan["networks"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .into_iter()
                .map(|mut network| {
                    let current = network["ssid"] == json!(ssid);
                    network["current"] = json!(current);
                    network
                })
                .collect();
            let current = networks
                .iter()
                .find(|network| network["current"] == json!(true))
                .map(|network| {
                    let mut network = network.as_object().cloned().unwrap_or_default();
                    network.shift_remove("current");
                    Value::Object(network)
                });
            state.scan.insert("networks".into(), Value::Array(networks));
            state.scan.insert("current".into(), current.unwrap_or(Value::Null));
        }
    }
}

impl Wifi {
    /// Turn Wi-Fi off or on (POST api/wifi-power `{"enabled": false | true}`), and keep the choice in QIDI's switch. Off
    /// is refused unless the printer is connected over Ethernet. Off forgets the last scan, whose networks and current
    /// one no longer apply; on leaves the printer to reconnect, which takes a few seconds.
    pub fn power(&self, request: &Object) -> Result<Value, Refusal> {
        let enabled = match request.get("enabled") {
            Some(Value::Bool(enabled)) if request.len() == 1 => *enabled,
            _ => {
                return Err(Refusal::request(
                    400,
                    "Expected {\"enabled\": false} or {\"enabled\": true}.",
                ))
            }
        };
        let adapter = adapter();
        let live = live_printer();
        {
            let mut state = self.lock();
            let mut blocked = state.blockers(adapter, &live);
            if !enabled && !ethernet_connected() {
                blocked.push(body::blocker("no_ethernet", wifi_message("no_ethernet")));
            }
            if !blocked.is_empty() {
                let prefix = if enabled {
                    "Wi-Fi can't be turned on now"
                } else {
                    "Wi-Fi can't be turned off now"
                };
                return Err(Refusal::conflict(prefix, blocked));
            }
            state.switching = true;
        }
        let switched = if enabled { switch_on() } else { switch_off() };
        {
            let mut state = self.lock();
            state.switching = false;
            if !enabled && switched.is_ok() {
                state.scan = idle_scan();
            }
        }
        switched.map_err(|error| {
            log(&format!(
                "Wi-Fi wasn't turned {}: {error}",
                if enabled { "on" } else { "off" }
            ));
            Refusal::request(500, &error)
        })?;
        log(if enabled { "Turned Wi-Fi on" } else { "Turned Wi-Fi off" });
        Ok(self.body(Some(&live)))
    }

    /// While the VO screen is installed, turn Wi-Fi off at this service's start when QIDI's switch is off, as QIDI's
    /// app does at its own start, so the choice lasts through a reboot. It does so only on Ethernet. Without it Wi-Fi
    /// stays on and the switch is turned back on, so the printer stays on the network. Nothing is done while QIDI's app
    /// has the touchscreen, as it applies its switch itself.
    pub fn keep_switch_at_start(&self) {
        if !adapter() || !super::screen::installed() {
            return;
        }
        let wifi = self.clone();
        let started = thread::Builder::new()
            .name("wifi-switch".into())
            .spawn(move || wifi.keep_switch());
        if let Err(error) = started {
            log(&format!("Couldn't start the Wi-Fi switch check: {error}"));
        }
    }

    fn keep_switch(&self) {
        let sleep = |seconds| thread::sleep(vo_common::clock::seconds(seconds));
        let waited = std::time::Instant::now();
        loop {
            match super::screen::running() {
                Some("qidi") => return,
                Some(_) => match qidi_switch(SWITCH_READ_TIMEOUT) {
                    Some(true) => return,
                    Some(false) => break,
                    None => {}
                },
                None => {}
            }
            if waited.elapsed() >= vo_common::clock::seconds(START_WAIT_SECONDS) {
                log("The VO screen or QIDI's Wi-Fi switch didn't answer, so Wi-Fi was left as it is");
                return;
            }
            sleep(START_POLL_SECONDS);
        }
        let waited = std::time::Instant::now();
        while !ethernet_connected() && waited.elapsed() < vo_common::clock::seconds(START_ETHERNET_SECONDS) {
            sleep(1.0);
        }
        self.lock().switching = true;
        if ethernet_connected() {
            let mut tries = 0;
            loop {
                tries += 1;
                match run_power(false) {
                    Ok(()) => {
                        log("Turned Wi-Fi off, as its switch is off");
                        break;
                    }
                    Err(error) if tries >= START_TRIES => {
                        log(&format!("Wi-Fi wasn't turned off, though its switch is off: {error}"));
                        break;
                    }
                    Err(_) => sleep(10.0),
                }
            }
        } else if turn_qidi_wifi_switch_on() {
            log("Wi-Fi's switch is off but the printer isn't connected over Ethernet, so Wi-Fi stays on and its switch \
                 was turned on");
        } else {
            log("Wi-Fi's switch is off but the printer isn't connected over Ethernet, so Wi-Fi stays on");
        }
        self.lock().switching = false;
    }
}

/// Wi-Fi off now, then QIDI's switch off so it stays off. Wi-Fi goes back on when the switch can't be saved.
fn switch_off() -> Result<(), String> {
    run_power(false)?;
    if set_qidi_switch("0") {
        return Ok(());
    }
    let _ = run_power(true);
    Err(format!("{SWITCH_UNSAVED} Wi-Fi was left on."))
}

/// QIDI's switch on, which QIDI's app, while it runs, follows at once, then Wi-Fi on. The switch goes back off when
/// Wi-Fi can't be turned on.
fn switch_on() -> Result<(), String> {
    if !turn_qidi_wifi_switch_on() {
        return Err(SWITCH_UNSAVED.into());
    }
    run_power(true).inspect_err(|_| {
        set_qidi_switch("0");
    })
}

/// Why `password` can't be a WPA password: 8 to 63 printable ASCII characters, or 64 hexadecimal digits.
fn wifi_password_problem(password: &str) -> Option<&'static str> {
    let count = password.chars().count();
    if count == 64 && password.chars().all(|character| character.is_ascii_hexdigit()) {
        return None;
    }
    if !(8..=63).contains(&count) || !password.chars().all(|character| (' '..='~').contains(&character)) {
        return Some("A Wi-Fi password has 8 to 63 characters, letters, digits, spaces, and symbols only.");
    }
    None
}

fn blockers(adapter: bool, scanning: bool, live: &Live, joining: bool, switching: bool) -> Vec<Value> {
    let mut codes = Vec::new();
    if scanning {
        codes.push("scan_running");
    }
    if joining {
        codes.push("join_running");
    }
    if switching {
        codes.push("switch_running");
    }
    if !adapter {
        codes.push("no_wifi_adapter");
    }
    match live {
        None => codes.push("printer_state_unknown"),
        Some(live_codes) if live_codes.contains(&live::UNKNOWN) => codes.push("printer_state_unknown"),
        Some(live_codes) if live_codes.contains(&live::PRINTING) => codes.push("printing"),
        Some(_) => {}
    }
    codes
        .iter()
        .map(|code| body::blocker(code, wifi_message(code)))
        .collect()
}

/// Whether the printer has an Ethernet port an operator can reach, as the last update check recorded it from
/// package.yaml; true until a check has run.
fn ethernet_port() -> bool {
    record(body::status_file().get("printer")).get("ethernet_port") != Some(&json!(false))
}

/// The Ethernet link, as GET api/wifi shows it: none on a printer without a port an operator can reach.
fn ethernet() -> Value {
    if ethernet_port() {
        link(ETHERNET_INTERFACE)
    } else {
        json!({"present": false, "up": false, "address": null})
    }
}

/// Whether the printer is connected over Ethernet with an address, so turning Wi-Fi off leaves it on the network.
fn ethernet_connected() -> bool {
    let ethernet = ethernet();
    ethernet["up"] == json!(true) && ethernet["address"].is_string()
}

/// Whether the interface is there and connected, and its IPv4 address, read without privilege. A link whose only
/// address is link-local, which the printer gives itself when no network answers, is not connected.
fn link(name: &str) -> Value {
    let folder = host(&format!("{NET_CLASS}/{name}"));
    if !folder.exists() {
        return json!({"present": false, "up": false, "address": null});
    }
    let mut up =
        fs::read_to_string(folder.join("operstate")).is_ok_and(|state| vo_common::pytext::strip(&state) == "up");
    let mut address = if up {
        vo_common::net::ipv4_address(name).ok()
    } else {
        None
    };
    if address.is_some_and(|address: Ipv4Addr| address.is_link_local()) {
        up = false;
        address = None;
    }
    json!({"present": true, "up": up, "address": address.map(|address| address.to_string())})
}

/// A root run of the bundle's script with `input`, as `subprocess.run(as_root(...), ...)`.
fn run_script(script: &str, input: Option<&[u8]>, timeout: Duration) -> std::io::Result<command::Output> {
    let bundle = host(BUNDLE);
    let argv = AsRoot::new().cwd(&bundle.to_string_lossy()).command(&[
        host(PYTHON).to_string_lossy().into_owned(),
        "-I".into(),
        "-S".into(),
        host(script).to_string_lossy().into_owned(),
    ]);
    let args: Vec<&str> = argv[1..].iter().map(String::as_str).collect();
    command::run_in(Path::new(&argv[0]), &args, Some(&bundle), input, timeout)
}

/// `{current, networks}` from installer/runtime/wifi_scan.py, run as root; Err with why when it fails.
fn run_scan() -> Result<(Option<Object>, Vec<Object>), String> {
    if !is_file(WIFI_SCAN) {
        return Err(format!("{INSTALLER_MISSING}."));
    }
    let done = run_script(WIFI_SCAN, None, Duration::from_secs(WIFI_SCAN_TIMEOUT))
        .map_err(|_| "systemd-run couldn't be run.".to_string())?;
    if done.timed_out {
        return Err(format!("The scan didn't finish within {WIFI_SCAN_TIMEOUT} seconds."));
    }
    let answer = parse(&done.stdout);
    let answer = match answer {
        Some(Value::Object(answer)) if done.success() && !answer.contains_key("error") => answer,
        other => {
            if let Some(error) = other.as_ref().and_then(|answer| text(answer.get("error"))) {
                return Err(error);
            }
            if root::refused(&done.stderr) {
                return Err(ROOT_REFUSED.into());
            }
            return Err("The scan failed.".into());
        }
    };
    let networks = records(answer.get("networks"))
        .filter_map(network)
        .take(MAX_NETWORKS)
        .collect();
    let current = network(record(answer.get("current"))).map(|mut current| {
        current.shift_remove("current");
        current
    });
    Ok((current, networks))
}

/// What `json.loads(stdout or "null")` gave, or None when it isn't JSON.
fn parse(stdout: &str) -> Option<Value> {
    if stdout.is_empty() {
        return Some(Value::Null);
    }
    serde_json::from_str(stdout).ok()
}

/// `{outcome, error, address}` from installer/runtime/wifi_join.py, run as root with the request on its input; Err
/// when it couldn't run. The script carries on if this stops waiting, and puts the old network back when the new one
/// doesn't work.
fn run_join(ssid: &str, password: Option<&str>) -> Result<Object, String> {
    if !is_file(WIFI_JOIN) {
        return Err(format!("{INSTALLER_MISSING}."));
    }
    let request = pyjson::dumps(&json!({"ssid": ssid, "password": password})) + "\n";
    let done = run_script(
        WIFI_JOIN,
        Some(request.as_bytes()),
        Duration::from_secs(WIFI_JOIN_TIMEOUT),
    )
    .map_err(|_| "systemd-run couldn't be run.".to_string())?;
    if done.timed_out {
        return Err(format!(
            "The join didn't finish within {} minutes.",
            WIFI_JOIN_TIMEOUT / 60
        ));
    }
    let answer = match parse(&done.stdout) {
        Some(Value::Object(answer)) => answer,
        _ => Object::new(),
    };
    if let Some(outcome) = answer
        .get("outcome")
        .and_then(Value::as_str)
        .filter(|outcome| WIFI_JOIN_OUTCOMES.contains(outcome))
    {
        let joined = outcome == "joined";
        let address = answer
            .get("address")
            .and_then(Value::as_str)
            .filter(|address| joined && address.chars().count() <= 15);
        let error = if joined {
            None
        } else {
            Some(text(answer.get("error")).unwrap_or_else(|| "The network couldn't be joined.".into()))
        };
        return Ok(record(Some(&json!({"outcome": outcome, "error": error, "address": address}))).clone());
    }
    if let Some(error) = text(answer.get("error")) {
        return Err(error);
    }
    if root::refused(&done.stderr) {
        return Err(ROOT_REFUSED.into());
    }
    Err("The join failed.".into())
}

/// Turn Wi-Fi off or on with installer/runtime/wifi_power.py, run as root; Err with why when it didn't.
fn run_power(enabled: bool) -> Result<(), String> {
    if !is_file(WIFI_POWER) {
        return Err(format!("{INSTALLER_MISSING}."));
    }
    let request = pyjson::dumps(&json!({ "enabled": enabled })) + "\n";
    let done = run_script(
        WIFI_POWER,
        Some(request.as_bytes()),
        Duration::from_secs(WIFI_POWER_TIMEOUT),
    )
    .map_err(|_| "systemd-run couldn't be run.".to_string())?;
    if done.timed_out {
        return Err(format!("Wi-Fi didn't answer within {WIFI_POWER_TIMEOUT} seconds."));
    }
    let answer = match parse(&done.stdout) {
        Some(Value::Object(answer)) => answer,
        _ => Object::new(),
    };
    if done.success() && answer.get("enabled") == Some(&json!(enabled)) {
        return Ok(());
    }
    if let Some(error) = text(answer.get("error")) {
        return Err(error);
    }
    if root::refused(&done.stderr) {
        return Err(ROOT_REFUSED.into());
    }
    Err(if enabled {
        "Wi-Fi couldn't be turned on.".into()
    } else {
        "Wi-Fi couldn't be turned off.".into()
    })
}

/// QIDI Moonraker's answer to a config table request: `{"status": "success", "result": {section.key: value}}`, or
/// `{"status": "error", "message"}`; None when there was no answer.
fn qidi_config(action: &str, request: Value, timeout: Duration) -> Option<Object> {
    let answer = live::moonraker()
        .post_json(&format!("/server/database/config/{action}"), Some(&request), timeout)
        .ok()?;
    match answer.get("result") {
        Some(Value::Object(result)) => Some(result.clone()),
        _ => None,
    }
}

/// QIDI's touchscreen Wi-Fi switch, from QIDI Moonraker's config table; None when it didn't answer. QIDI's touchscreen
/// app keeps the switch there (general.wlan) and turns Wi-Fi off, at once and at every start, while it isn't "1"; the
/// app takes a switch never set, with no row, as on.
fn qidi_switch(timeout: Duration) -> Option<bool> {
    let selected = qidi_config("select", json!({"section": "general", "key": "wlan"}), timeout)?;
    match selected.get("status").and_then(Value::as_str) {
        Some("success") => {
            let value = record(selected.get("result")).get("general.wlan").cloned()?;
            // str(value) == "1", as Python compared it.
            Some(
                matches!(&value, Value::String(text) if text == "1")
                    || matches!(&value, Value::Number(number) if number.as_i64() == Some(1) && !number.is_f64()),
            )
        }
        Some("error") => text(selected.get("message"))
            .unwrap_or_default()
            .to_lowercase()
            .contains("not found")
            .then_some(true),
        _ => None,
    }
}

/// Write QIDI's Wi-Fi switch, "1" on or "0" off, which QIDI's app, while it runs, follows at once; whether it was saved.
fn set_qidi_switch(value: &str) -> bool {
    qidi_config(
        "update",
        json!({"section": "general", "key": "wlan", "value": value}),
        Duration::from_secs(5),
    )
    .is_some_and(|written| written.get("status") == Some(&json!("success")))
}

/// Turn QIDI's Wi-Fi switch on, unless it's on already, as the app reconnects Wi-Fi on each write; whether it's on.
fn turn_qidi_wifi_switch_on() -> bool {
    qidi_switch(Duration::from_secs(5)) == Some(true) || set_qidi_switch("1")
}

/// A scanned network as it's passed on, or None for one without a name it can use.
fn network(item: &Object) -> Option<Object> {
    let ssid = item
        .get("ssid")
        .and_then(Value::as_str)
        .filter(|ssid| !ssid.is_empty() && ssid.chars().count() <= MAX_SSID)?;
    let int = |name: &str, range: std::ops::RangeInclusive<i64>| {
        item.get(name)
            .filter(|value| value.is_i64() || value.is_u64())
            .and_then(Value::as_i64)
            .filter(|value| range.contains(value))
    };
    let mut out = Map::new();
    out.insert("ssid".into(), json!(ssid));
    out.insert("signal".into(), json!(int("signal", -150..=0)));
    out.insert("frequency".into(), json!(int("frequency", 1..=99_999)));
    out.insert(
        "security".into(),
        json!(item
            .get("security")
            .and_then(Value::as_str)
            .filter(|security| WIFI_SECURITY.contains(security))),
    );
    out.insert("current".into(), json!(item.get("current") == Some(&json!(true))));
    Some(out)
}

// ---- The qidi password ----

static PASSWORD_CHANGE: Mutex<()> = Mutex::new(());

/// Why `new` can't be the password, or None.
fn password_problem(new: &str) -> Option<String> {
    let count = new.chars().count();
    if count < PASSWORD_MIN {
        return Some(format!("The new password needs at least {PASSWORD_MIN} characters."));
    }
    if count > PASSWORD_MAX {
        return Some(format!("The new password can have at most {PASSWORD_MAX} characters."));
    }
    if new == QIDI_DEFAULT_PASSWORD {
        return Some("The new password can't be QIDI's default.".into());
    }
    if new.contains(':') || !new.chars().all(printable) {
        return Some("The new password can't have a colon or a control character.".into());
    }
    None
}

/// Change the qidi password to `new` once `current` checks out.
pub fn change_password(current: &str, new: &str) -> Result<(), Refusal> {
    if let Some(problem) = password_problem(new) {
        return Err(Refusal::password(400, "weak_password", &problem));
    }
    let _held = match PASSWORD_CHANGE.try_lock() {
        Ok(held) => held,
        Err(TryLockError::Poisoned(poisoned)) => poisoned.into_inner(),
        Err(TryLockError::WouldBlock) => {
            return Err(Refusal::password(
                409,
                "password_change_running",
                "A password change is already running.",
            ))
        }
    };
    if current.is_empty() || !current.chars().all(printable) || !current_password_accepted(current) {
        log("Password change refused: the current password was wrong");
        return Err(Refusal::password(
            403,
            "wrong_password",
            "The current password is wrong.",
        ));
    }
    let user = user_name();
    let argv = AsRoot::new().command(&["chpasswd"]);
    let args: Vec<&str> = argv[1..].iter().map(String::as_str).collect();
    let input = format!("{user}:{new}\n");
    let done = command::run_in(
        Path::new(&argv[0]),
        &args,
        None,
        Some(input.as_bytes()),
        PASSWORD_TIMEOUT,
    )
    .ok();
    if !done.as_ref().is_some_and(|done| done.success()) {
        let refused = done
            .as_ref()
            .is_some_and(|done| !done.timed_out && root::refused(&done.stderr));
        log(&format!(
            "Password change failed{}",
            if refused { ": systemd-run refused" } else { "" }
        ));
        return Err(Refusal::password(
            500,
            "failed",
            if refused {
                ROOT_REFUSED
            } else {
                "The password couldn't be changed."
            },
        ));
    }
    log(&format!("Changed the {user} password"));
    Ok(())
}

/// What sudo says, without reading a password, to a user sudoers grants nothing.
// Matched in the system's locale, C.UTF-8 on the Q2; in another, the password is refused as before.
const SUDO_REFUSES_USER: &str = "may not run sudo";

/// Whether `password` is this user's: sudo takes it, where -k ignores a sudo ticket this service may hold, or su does
/// on a printer whose sudoers grants this user nothing (the Q2).
pub(crate) fn current_password_accepted(password: &str) -> bool {
    let input = format!("{password}\n");
    let check = |program: &str, args: &[&str]| {
        command::run_in(Path::new(program), args, None, Some(input.as_bytes()), PASSWORD_TIMEOUT)
    };
    match check("sudo", &["-k", "-S", "-p", "", "-v"]) {
        Ok(done) if done.success() => true,
        // Without a terminal, su reads the password from its input.
        Ok(done) if done.stderr.contains(SUDO_REFUSES_USER) => {
            check("su", &[&user_name(), "-c", "true"]).is_ok_and(|done| done.success())
        }
        _ => false,
    }
}

/// This process's user's name, as `pwd.getpwuid(os.getuid()).pw_name`.
fn user_name() -> String {
    // SAFETY: getpwuid_r(3) fills the passwd entry from the buffer it is given, which outlives the read of its name.
    unsafe {
        let mut entry: libc::passwd = std::mem::zeroed();
        let mut found: *mut libc::passwd = std::ptr::null_mut();
        let mut buffer = vec![0 as libc::c_char; 4096];
        let status = libc::getpwuid_r(
            libc::getuid(),
            &mut entry,
            buffer.as_mut_ptr(),
            buffer.len(),
            &mut found,
        );
        if status == 0 && !found.is_null() && !entry.pw_name.is_null() {
            return std::ffi::CStr::from_ptr(entry.pw_name).to_string_lossy().into_owned();
        }
    }
    "qidi".into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wifi_passwords_are_wpas() {
        assert_eq!(wifi_password_problem("shop-secret-2"), None);
        assert_eq!(wifi_password_problem(&"a1".repeat(32)), None);
        assert!(wifi_password_problem("short").is_some());
        assert!(wifi_password_problem(&"x".repeat(64)).is_some());
        assert!(wifi_password_problem("naïve-secret").is_some());
    }

    #[test]
    fn printer_passwords_are_checked_before_anything_runs() {
        assert!(password_problem("new-Secret-2").is_none());
        assert!(password_problem("short").unwrap().contains("at least 8"));
        assert!(password_problem(&"x".repeat(129)).unwrap().contains("at most 128"));
        assert!(password_problem("qiditech").unwrap().contains("default"));
        assert!(password_problem("has:colon-in-it").unwrap().contains("colon"));
        assert!(password_problem("line\nbreak-in-it").unwrap().contains("colon"));
    }

    #[test]
    fn networks_are_checked_before_they_are_passed_on() {
        let item = |value: Value| network(value.as_object().unwrap());
        assert_eq!(
            item(
                json!({"ssid": "Home", "frequency": 2437, "signal": -48, "security": "wpa", "current": true, "bssid": "x"})
            ),
            record(Some(
                &json!({"ssid": "Home", "signal": -48, "frequency": 2437, "security": "wpa", "current": true})
            ))
            .clone()
            .into()
        );
        let odd = item(json!({"ssid": "Cafe", "frequency": "2412", "signal": true, "security": "psk", "current": 1}))
            .unwrap();
        assert_eq!(
            Value::Object(odd),
            json!({"ssid": "Cafe", "signal": null, "frequency": null, "security": null, "current": false})
        );
        assert!(item(json!({"ssid": "x".repeat(65)})).is_none());
        assert!(item(json!({"ssid": ""})).is_none());
        let edge = item(json!({"ssid": "Edge", "frequency": 100000, "signal": -151})).unwrap();
        assert_eq!(
            (edge["frequency"].clone(), edge["signal"].clone()),
            (Value::Null, Value::Null)
        );
    }
}
