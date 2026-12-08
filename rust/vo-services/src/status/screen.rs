//! Which app owns the touchscreen, QIDI's or the VO screen, Valve Oil's own (installer/runtime/touchscreen.py), and
//! the switch between them, which runs the installed bundle's `screen` as a job (installer/runtime/screen_switch.py).
//!
//! The status's `screen` block: `selected` is the operator's choice ("valve_oil" without one); `installed` says the VO
//! screen's unit and the program it runs are in place; `running` is the app running now, or null. `fallback`, only
//! while the VO screen is selected, says it kept failing this boot or can't draw on this panel (`reason` "failed" or
//! "unsupported_panel"), so QIDI's app has the screen until the next boot, with the VO screen's last line in its
//! journal as `error`. `switch` says whether POST api/screen would switch to `to`, the app not on the screen (the VO
//! screen again while it has fallen back), and if not every reason. A heater that is on, or a Klipper stopped on an
//! error, doesn't stop it, since the switch only changes which app draws the screen.

use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{clock, command};

use super::body::{
    blocker, recovery, BOOTSTRAP, CHECK_RUNNING, FIRMWARE_UPDATE_RECORD, INSTALLER_BUSY, INSTALLER_MISSING,
    RUN_IN_PROGRESS,
};
use super::live::{self, installer_lock_held, Live};
use super::util::{exists, is_file, read_json, record, text, MAX_BODY};

pub const CHOICES: [&str; 2] = ["valve_oil", "qidi"];
pub const SOURCES: [&str; 2] = ["ui", "screen"];
const CHOICE_FILE: &str = "/home/qidi/printer_data/.vo_screen.json";
/// Written by the VO screen's fallback unit (installer/system/vo_screen_check.py); /run is cleared at boot.
const FALLBACK_FILE: &str = "/run/vo-screen-fallback.json";
const FALLBACK_REASONS: [&str; 2] = ["failed", "unsupported_panel"];
const UNIT_FILE: &str = "/etc/systemd/system/vo-screen.service";
/// The program the VO screen runs, `vo-services screen` (installer/runtime/vo_services.py PROGRAM_FILE).
const PROGRAM: &str = "/usr/local/lib/valve-oil/vo-services";
const UNITS: [(&str, &str); 2] = [
    ("valve_oil", "/org/freedesktop/systemd1/unit/vo_2dscreen_2eservice"),
    ("qidi", "/org/freedesktop/systemd1/unit/qidi_2dclient_2eservice"),
];
const RUNNING_CACHE_SECONDS: f64 = 3.0;
const BUSCTL_TIMEOUT: Duration = Duration::from_secs(2);

const PRINTING: &str = "a print is running, paused, or starting";
const STATE_UNKNOWN: &str = "Klipper didn't report whether a print is running";
const FIRMWARE_UPDATE: &str = "a QIDI firmware update hasn't finished";
const UNAVAILABLE: &str = "the VO screen isn't installed on this printer yet";

struct Running {
    until: Option<Instant>,
    value: Option<&'static str>,
}

static RUNNING: Mutex<Running> = Mutex::new(Running {
    until: None,
    value: None,
});

/// The touchscreen app chosen; the VO screen without a readable choice, as its start check reads it.
pub fn choice() -> &'static str {
    let data = read_json(CHOICE_FILE, MAX_BODY);
    let chosen = data.as_ref().and_then(|data| data.get("use")).and_then(Value::as_str);
    CHOICES
        .into_iter()
        .find(|choice| Some(*choice) == chosen)
        .unwrap_or("valve_oil")
}

/// The VO screen's unit and the program it runs are in place.
pub fn installed() -> bool {
    is_file(UNIT_FILE) && is_file(PROGRAM)
}

/// The VO screen's fallback this boot, with the reason and its last line in its journal.
fn fallback() -> Option<Value> {
    if !exists(FALLBACK_FILE) {
        return None;
    }
    let data = record(read_json(FALLBACK_FILE, MAX_BODY * 4).as_ref());
    let reason = data
        .get("reason")
        .and_then(Value::as_str)
        .filter(|reason| FALLBACK_REASONS.contains(reason))
        .unwrap_or("failed");
    Some(json!({"reason": reason, "error": text(data.get("error")), "at": text(data.get("at"))}))
}

/// The touchscreen app running, "valve_oil" or "qidi", from systemd's unit properties; None when neither runs. Kept
/// for a few seconds, as each read starts a process.
fn running() -> Option<&'static str> {
    let mut cache = RUNNING.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let now = Instant::now();
    if cache.until.is_some_and(|until| now < until) {
        return cache.value;
    }
    // Without its unit the VO screen can't run, and isn't asked about.
    let vo_screen = is_file(UNIT_FILE);
    let value = UNITS
        .into_iter()
        .filter(|(app, _)| *app != "valve_oil" || vo_screen)
        .find_map(|(app, unit)| {
            let args = [
                "get-property",
                "org.freedesktop.systemd1",
                unit,
                "org.freedesktop.systemd1.Unit",
                "ActiveState",
            ];
            let output = command::run(Path::new("busctl"), &args, BUSCTL_TIMEOUT).ok()?;
            let fields: Vec<&str> = output.stdout.split_whitespace().collect();
            (output.success() && matches!(fields[..], ["s", "\"active\""] | ["s", "\"activating\""])).then_some(app)
        });
    *cache = Running {
        until: Some(now + clock::seconds(RUNNING_CACHE_SECONDS)),
        value,
    };
    value
}

/// Every reason POST api/screen wouldn't switch to `choice` now.
pub fn blockers(choice: &str, live: &Live, busy: bool, checking: bool) -> Vec<Value> {
    let mut blocked = Vec::new();
    match live {
        None => blocked.push(blocker(live::UNKNOWN, STATE_UNKNOWN)),
        Some(codes) if codes.contains(&live::PRINTING) => blocked.push(blocker(live::PRINTING, PRINTING)),
        Some(_) => {}
    }
    if busy {
        blocked.push(blocker("run_in_progress", RUN_IN_PROGRESS));
    } else if installer_lock_held() {
        blocked.push(blocker("installer_busy", INSTALLER_BUSY));
    } else if checking {
        blocked.push(blocker("check_running", CHECK_RUNNING));
    }
    if exists(FIRMWARE_UPDATE_RECORD) {
        blocked.push(blocker("firmware_update_pending", FIRMWARE_UPDATE));
    }
    if choice == "valve_oil" && !installed() {
        blocked.push(blocker("vo_screen_unavailable", UNAVAILABLE));
    }
    if !is_file(BOOTSTRAP) {
        blocked.push(blocker("installer_missing", INSTALLER_MISSING));
    }
    if let Some(message) = recovery(false) {
        blocked.push(blocker("recovery_required", &message));
    }
    blocked
}

/// The status's `screen` block.
pub fn body(live: &Live, busy: bool, checking: bool) -> Value {
    let selected = choice();
    let running = running();
    let fallback = if selected == "valve_oil" { fallback() } else { None };
    // The switch offers the app that isn't on the screen, or with neither running, the one the start checks wouldn't
    // start: the VO screen again while it has fallen back, or until it is installed.
    let on_screen = running.unwrap_or(if fallback.is_some() || selected == "qidi" || !installed() {
        "qidi"
    } else {
        "valve_oil"
    });
    let to = if on_screen == "valve_oil" { "qidi" } else { "valve_oil" };
    let blocked = blockers(to, live, busy, checking);
    json!({
        "selected": selected,
        "installed": installed(),
        "running": running,
        "fallback": fallback,
        "switch": {"to": to, "allowed": blocked.is_empty(), "blocked_by": blocked},
    })
}
