//! Wi-Fi for Valve Oil UI, and the qidi password.
//!
//! QIDI's firmware runs wpa_supplicant on wlan0 (makerbase-wlan0.service), and its touchscreen app scans and joins
//! through wpa_supplicant's control socket. installer/runtime/wifi_scan.py asks the same socket, as root, for the
//! network wlan0 is on and the networks it sees, and changes no network setting. installer/runtime/wifi_join.py joins a
//! network through the same socket, keeping the printer on its network until the new one works; it reads the request,
//! password included, from its input. The last scan and join are kept in memory until this service restarts.
//!
//! The password change checks the current password with `sudo -v`, as sudo asks the qidi user for its own, and sets the
//! new one with chpasswd as root. Both read it from their input, so it is on no command line and in no environment,
//! and neither password is logged or kept.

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
use super::util::{
    host, is_file, log, now, printable, py_repr, read_json, record, records, text, Object, MAX_STATUS_BYTES,
};
use super::Refusal;

const NET_CLASS: &str = "/sys/class/net";
const WIFI_INTERFACE: &str = "wlan0";
const ETHERNET_INTERFACE: &str = "eth0";
const WIFI_SCAN: &str = "/home/qidi/valve-oil/installer/runtime/wifi_scan.py";
const WIFI_JOIN: &str = "/home/qidi/valve-oil/installer/runtime/wifi_join.py";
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
}

fn idle_join() -> Object {
    record(Some(
        &json!({"state": "idle", "ssid": null, "started_at": null, "finished_at": null, "outcome": null,
                        "error": null, "address": null}),
    ))
}

struct State {
    scan: Object,
    join: Object,
}

/// Wi-Fi scans and joins: one at a time, the last of each kept in memory.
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
            })),
        }
    }

    fn lock(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The Wi-Fi body (GET api/wifi), with the printer's state read now unless `live` is given.
    pub fn body(&self, live: Option<&Live>) -> Value {
        let adapter = adapter();
        let (scan, join) = {
            let state = self.lock();
            (state.scan.clone(), state.join.clone())
        };
        let read;
        let live = match live {
            Some(live) => live,
            None => {
                read = live_printer();
                &read
            }
        };
        let blocked = blockers(
            adapter,
            scan["state"] == json!("scanning"),
            live,
            join["state"] == json!("joining"),
        );
        let ethernet = if ethernet_port() {
            link(ETHERNET_INTERFACE)
        } else {
            json!({"present": false, "up": false, "address": null})
        };
        json!({
            "adapter": adapter,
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
            let blocked = blockers(
                adapter,
                state.scan["state"] == json!("scanning"),
                &live,
                state.join["state"] == json!("joining"),
            );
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
            let blocked = blockers(
                adapter,
                state.scan["state"] == json!("scanning"),
                &live,
                state.join["state"] == json!("joining"),
            );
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
        let found = run_join(ssid, password)
            .unwrap_or_else(|error| record(Some(&json!({"outcome": "failed", "error": error, "address": null}))));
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

fn blockers(adapter: bool, scanning: bool, live: &Live, joining: bool) -> Vec<Value> {
    let mut codes = Vec::new();
    if scanning {
        codes.push("scan_running");
    }
    if joining {
        codes.push("join_running");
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
    let printer = match read_json(body::STATUS_FILE, MAX_STATUS_BYTES) {
        Some(Value::Object(data)) if super::util::py_equals(data.get("schema"), 1) => record(data.get("printer")),
        _ => Object::new(),
    };
    printer.get("ethernet_port") != Some(&json!(false))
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
        .iter()
        .filter_map(network)
        .take(MAX_NETWORKS)
        .collect();
    let current = network(&record(answer.get("current"))).map(|mut current| {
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
        return Ok(record(Some(
            &json!({"outcome": outcome, "error": error, "address": address}),
        )));
    }
    if let Some(error) = text(answer.get("error")) {
        return Err(error);
    }
    if root::refused(&done.stderr) {
        return Err(ROOT_REFUSED.into());
    }
    Err("The join failed.".into())
}

/// QIDI Moonraker's answer to a config table request: `{"status": "success", "result": {section.key: value}}`, or
/// `{"status": "error", "message"}`; None when there was no answer.
fn qidi_config(action: &str, request: Value) -> Option<Object> {
    let answer = live::moonraker()
        .post_json(
            &format!("/server/database/config/{action}"),
            Some(&request),
            Duration::from_secs(5),
        )
        .ok()?;
    match answer.get("result") {
        Some(Value::Object(result)) => Some(result.clone()),
        _ => None,
    }
}

/// Turn QIDI's touchscreen Wi-Fi switch on through QIDI Moonraker's config table, unless it's on already, as the app
/// reconnects Wi-Fi on each write; whether it's on. QIDI's touchscreen app keeps the switch in its config table
/// (general.wlan) and turns Wi-Fi off, at once and at every start, while it isn't "1"; the app takes a switch never set,
/// with no row, as on.
fn turn_qidi_wifi_switch_on() -> bool {
    if let Some(selected) = qidi_config("select", json!({"section": "general", "key": "wlan"})) {
        let status = selected.get("status").and_then(Value::as_str);
        let value = record(selected.get("result")).get("general.wlan").cloned();
        // str(value) == "1", as Python compared it.
        let on = matches!(&value, Some(Value::String(text)) if text == "1")
            || matches!(&value, Some(Value::Number(number)) if number.as_i64() == Some(1) && !number.is_f64());
        if status == Some("success") && on {
            return true;
        }
        let message = text(selected.get("message")).unwrap_or_default().to_lowercase();
        if status == Some("error") && message.contains("not found") {
            return true;
        }
    }
    qidi_config("update", json!({"section": "general", "key": "wlan", "value": "1"}))
        .is_some_and(|written| written.get("status") == Some(&json!("success")))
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

/// Whether sudo takes `password` as this user's; -k ignores a sudo ticket this service may hold.
fn current_password_accepted(password: &str) -> bool {
    let input = format!("{password}\n");
    command::run_in(
        Path::new("sudo"),
        &["-k", "-S", "-p", "", "-v"],
        None,
        Some(input.as_bytes()),
        PASSWORD_TIMEOUT,
    )
    .is_ok_and(|done| done.success())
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
