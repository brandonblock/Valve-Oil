//! What the printer is doing now: Klipper's state through Moonraker, or from Klipper's API socket when Moonraker
//! doesn't answer, so a stalled Moonraker doesn't hold Uninstall (issue #489); and whether an installer run holds its
//! lock.

use std::fs;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_moonraker::http::{Client, Error};

use super::util::{host, record, text, Object};

pub const INSTALLER_LOCK: &str = "/home/qidi/printer_data/.vo_installer.lock";
const ANSWER: Duration = Duration::from_secs(2);

/// The printer-state blockers that hold now, as the installer's checks see them.
pub const PRINTING: &str = "printing";
pub const HEATERS_ON: &str = "heaters_on";
/// Klipper runs a command outside a print, such as a calibration (safety.command_running).
pub const BUSY: &str = "klipper_busy";
pub const UNKNOWN: &str = "printer_state_unknown";
pub const NOT_READY: &str = "klipper_not_ready";

/// The blockers that hold now (`live_printer`): printing (or paused), heaters_on, klipper_busy,
/// klipper_not_ready, or printer_state_unknown, or none; None when Moonraker and Klipper can't be read.
pub type Live = Option<Vec<&'static str>>;

/// Moonraker's HTTP API through one client for the whole service, whose connections are kept open between requests
/// instead of a new TCP connection for each.
pub fn moonraker() -> Client {
    static CLIENT: OnceLock<Client> = OnceLock::new();
    CLIENT
        .get_or_init(|| Client::new(&vo_common::net::local(vo_moonraker::URL)))
        .clone()
}

/// Python's `urllib.parse.quote(name, safe="")`.
pub fn quote(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + text.len() / 2);
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'.' | b'-' | b'~') {
            out.push(byte as char);
        } else {
            const DIGITS: &[u8; 16] = b"0123456789ABCDEF";
            out.push('%');
            out.push(DIGITS[usize::from(byte >> 4)] as char);
            out.push(DIGITS[usize::from(byte & 15)] as char);
        }
    }
    out
}

/// Klipper's status of the named objects through Moonraker, or from Klipper's API socket when Moonraker doesn't
/// answer; what Moonraker answers, even an error, stands. A name written `object=field` asks for that field only. Err
/// for anything that can't be read.
pub fn objects(names: &[&str]) -> Result<Object, ()> {
    let query = names
        .iter()
        .map(|name| match name.split_once('=') {
            Some((object, field)) => format!("{}={}", quote(object), quote(field)),
            None => quote(name),
        })
        .collect::<Vec<_>>()
        .join("&");
    let status = match moonraker().get_json(&format!("/printer/objects/query?{query}"), ANSWER) {
        Ok(mut answer) => answer
            .get_mut("result")
            .and_then(|result| result.get_mut("status"))
            .map(Value::take)
            .ok_or(())?,
        Err(Error::Transport(_)) => {
            let wanted: Map<String, Value> = names
                .iter()
                .map(|name| match name.split_once('=') {
                    Some((object, field)) => (object.to_string(), json!([field])),
                    None => (name.to_string(), Value::Null),
                })
                .collect();
            klipper_api("objects/query", json!({ "objects": wanted }))?
                .get("status")
                .cloned()
                .ok_or(())?
        }
        Err(_) => return Err(()),
    };
    match status {
        Value::Object(map) => Ok(map),
        _ => Err(()),
    }
}

/// One request on Klipper's API socket; its result, which must be an object.
fn klipper_api(method: &str, params: Value) -> Result<Object, ()> {
    match vo_moonraker::rpc::request_once(&host(vo_moonraker::KLIPPER_SOCKET), method, params, ANSWER) {
        Ok(Value::Object(result)) => Ok(result),
        _ => Err(()),
    }
}

/// Klipper's state ("ready", "error", ...), or None when it can't be read.
pub fn klipper_state() -> Option<String> {
    match moonraker().get_json("/printer/info", ANSWER) {
        Ok(answer) => text(answer.get("result").and_then(|result| result.get("state"))),
        Err(Error::Transport(_)) => klipper_api("info", json!({}))
            .ok()
            .and_then(|info| text(info.get("state"))),
        Err(_) => None,
    }
}

/// The heaters Klipper listed at the last answer, whose targets are asked for with the print state, so one query
/// answers a poll. Klipper sends one answer per pass of its status timer, about once a second, and a second query in a
/// row waits for the next pass.
static HEATERS: Mutex<Vec<String>> = Mutex::new(Vec::new());

/// The last [`live_printer`] answer and when it was read.
static LAST: Mutex<Option<(Instant, Live)>> = Mutex::new(None);

/// The boards whose firmware Printer details names, by their firmware manifest key, and their Klipper objects. The
/// USB Boxes in box.cfg follow, numbered as box.cfg numbers them (`BOX1` for `mcu mcu_box1`).
const BOARDS: [(&str, &str); 2] = [("MCU", "mcu"), ("THR", "mcu THR")];
const BOX_CFG: &str = "/home/qidi/printer_data/config/box.cfg";

/// The firmware each board last told Klipper it runs, from the print state's query. A Klipper that can't reach any
/// board leaves what they last answered.
static BOARD_VERSIONS: Mutex<Vec<(String, String)>> = Mutex::new(Vec::new());

/// The firmware the boards last reported, by firmware manifest key; empty before Klipper has answered.
pub fn board_versions() -> Vec<(String, String)> {
    BOARD_VERSIONS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .clone()
}

/// Each board's key and Klipper object: the mainboard, the THR, and each USB Box box.cfg names.
fn boards() -> Vec<(String, String)> {
    let mut boards: Vec<(String, String)> = BOARDS
        .iter()
        .map(|(key, name)| (key.to_string(), name.to_string()))
        .collect();
    if let Ok(text) = fs::read_to_string(host(BOX_CFG)) {
        for line in text.lines() {
            let Some(number) = line
                .strip_prefix("[mcu mcu_box")
                .and_then(|rest| rest.trim_end().strip_suffix(']'))
                .filter(|number| (1..=2).contains(&number.len()) && number.bytes().all(|byte| byte.is_ascii_digit()))
            else {
                continue;
            };
            boards.push((format!("BOX{number}"), format!("mcu mcu_box{number}")));
        }
    }
    boards
}

fn remember_board_versions(boards: &[(String, String)], status: &Object) {
    let found: Vec<(String, String)> = boards
        .iter()
        .filter_map(|(key, name)| {
            text(record(status.get(name)).get("mcu_version")).map(|version| (key.clone(), version))
        })
        .collect();
    if !found.is_empty() {
        *BOARD_VERSIONS.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = found;
    }
}

/// The printer's state read at most `max_age` ago, for an answer that only shows it. What decides an action reads
/// [`live_printer`].
pub fn recent(max_age: Duration) -> Live {
    if let Some((at, live)) = LAST.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).as_ref() {
        if at.elapsed() < max_age {
            return live.clone();
        }
    }
    live_printer()
}

/// The printer's state as the installer's checks see it (firmware_update.printer_blockers).
pub fn live_printer() -> Live {
    let live = read_printer();
    *LAST.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = Some((Instant::now(), live.clone()));
    live
}

fn read_printer() -> Live {
    const STATE: [&str; 7] = [
        "print_stats",
        "virtual_sdcard",
        "webhooks",
        "heaters",
        "idle_timeout=state",
        "manual_probe=is_active",
        "bed_screws=is_active",
    ];
    let remembered = HEATERS.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).clone();
    let boards = boards();
    let firmware: Vec<String> = boards.iter().map(|(_, name)| format!("{name}=mcu_version")).collect();
    let mut wanted: Vec<&str> = STATE.to_vec();
    wanted.extend(firmware.iter().map(String::as_str));
    for name in &remembered {
        if !wanted.contains(&name.as_str()) {
            wanted.push(name);
        }
    }
    let status = objects(&wanted).ok()?;
    remember_board_versions(&boards, &status);
    let state = match record(status.get("print_stats")).get("state") {
        Some(Value::String(state)) if !state.is_empty() => state.as_str(),
        // A Klipper halted on an error has no print state; nothing is updated onto it.
        _ => {
            return Some(vec![if klipper_state().as_deref() == Some("error") {
                NOT_READY
            } else {
                UNKNOWN
            }])
        }
    };
    let Some(Value::Bool(active)) = record(status.get("virtual_sdcard")).get("is_active") else {
        return Some(vec![UNKNOWN]);
    };
    if *active || matches!(state, "printing" | "paused" | "extracting") {
        return Some(vec![PRINTING]);
    }
    if record(status.get("webhooks")).get("state") != Some(&json!("ready")) {
        return Some(vec![NOT_READY]);
    }
    let idle = if command_running(&status) {
        vec![BUSY]
    } else {
        Vec::new()
    };
    let heaters = match record(status.get("heaters")).get("available_heaters") {
        Some(Value::Array(names)) => names,
        _ => return Some(vec![UNKNOWN]),
    };
    let names: Option<Vec<String>> = heaters
        .iter()
        .map(|name| name.as_str().filter(|name| !name.is_empty()).map(str::to_string))
        .collect();
    let Some(names) = names else {
        return Some(vec![UNKNOWN]);
    };
    if names != remembered {
        *HEATERS.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = names.clone();
    }
    if names.is_empty() {
        return Some(idle);
    }
    // The targets from the same answer when it has every heater's, else from a query of their own as before: a heater
    // Klipper didn't list last time, or one it answered without a target.
    let answered = names == remembered
        && names
            .iter()
            .all(|name| finite(record(status.get(name)).get("target")).is_some());
    let targets = if answered {
        status
    } else {
        let wanted: Vec<&str> = names.iter().map(String::as_str).collect();
        let Ok(targets) = objects(&wanted) else {
            return Some(vec![UNKNOWN]);
        };
        targets
    };
    for name in &names {
        match finite(record(targets.get(name)).get("target")) {
            None => return Some(vec![UNKNOWN]),
            Some(target) if target != 0.0 => return Some(vec![HEATERS_ON]),
            Some(_) => {}
        }
    }
    Some(idle)
}

/// safety.command_running: Klipper runs a command or moves, or one of its by-hand helpers waits on the operator.
fn command_running(status: &Object) -> bool {
    let active = |name: &str| record(status.get(name)).get("is_active") == Some(&json!(true));
    record(status.get("idle_timeout")).get("state") == Some(&json!("Printing"))
        || active("manual_probe")
        || active("bed_screws")
}

/// A number that isn't a bool, NaN, or infinite (`_finite`).
fn finite(value: Option<&Value>) -> Option<f64> {
    value.and_then(Value::as_f64).filter(|number| number.is_finite())
}

/// Whether an installer run holds its lock, from the kernel's lock table, without taking the lock. Shared holds (a
/// print start in Klipper, an update check that only reads, the Box monitor's probe) don't count.
pub fn installer_lock_held() -> bool {
    let Ok(info) = fs::metadata(host(INSTALLER_LOCK)) else {
        return false;
    };
    let Ok(table) = fs::read_to_string(host("/proc/locks")) else {
        return false;
    };
    use std::os::unix::fs::MetadataExt;
    let (major, minor) = device_numbers(info.dev());
    let device = format!("{major:02x}:{minor:02x}:{}", info.ino());
    table.lines().any(|line| {
        let fields: Vec<&str> = line.split_whitespace().collect();
        fields.len() > 5 && fields[1] == "FLOCK" && fields[3] == "WRITE" && fields[5] == device
    })
}

/// A device number's major and minor numbers, as Python's `os.major` and `os.minor` give them.
fn device_numbers(device: u64) -> (u64, u64) {
    if cfg!(target_os = "macos") {
        ((device >> 24) & 0xff, device & 0xff_ffff)
    } else {
        (
            ((device >> 32) & 0xffff_f000) | ((device >> 8) & 0x0fff),
            ((device >> 12) & 0xffff_ff00) | (device & 0xff),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_are_quoted_as_python_quotes_them() {
        assert_eq!(quote("heater_generic chamber"), "heater_generic%20chamber");
        assert_eq!(quote("a/b~c.d-e"), "a%2Fb~c.d-e");
        assert_eq!(quote("é"), "%C3%A9");
    }

    #[test]
    fn numbers_are_finite_numbers_only() {
        assert_eq!(finite(Some(&json!(0))), Some(0.0));
        assert_eq!(finite(Some(&json!(60.5))), Some(60.5));
        assert_eq!(finite(Some(&json!(true))), None);
        assert_eq!(finite(Some(&json!("60"))), None);
        assert_eq!(finite(None), None);
    }

    #[test]
    fn device_numbers_split_as_linux_splits_them() {
        if !cfg!(target_os = "macos") {
            assert_eq!(device_numbers(0xb301), (0xb3, 0x01));
            assert_eq!(device_numbers((0x103 << 8) | 0x2f), (0x103, 0x2f));
        }
    }
}
