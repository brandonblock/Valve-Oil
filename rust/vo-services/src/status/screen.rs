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

use serde_json::{json, Value};

use super::body::{
    blocker, recovery, BOOTSTRAP, CHECK_RUNNING, FIRMWARE_UPDATE_RECORD, INSTALLER_BUSY, INSTALLER_MISSING,
    RUN_IN_PROGRESS,
};
use super::live::{self, Live};
use super::units;
use super::util::{exists, is_file, read_json, record, text, MAX_BODY};

pub const CHOICES: [&str; 2] = ["valve_oil", "qidi"];
pub const SOURCES: [&str; 2] = ["ui", "screen"];
const CHOICE_FILE: &str = "/home/qidi/printer_data/.vo_screen.json";
/// Written by the VO screen's fallback unit (installer/system/vo_screen_check.py); /run is cleared at boot.
const FALLBACK_FILE: &str = "/run/vo-screen-fallback.json";
const FALLBACK_REASONS: [&str; 2] = ["failed", "unsupported_panel"];
pub const UNIT_FILE: &str = "/etc/systemd/system/vo-screen.service";
/// The program the VO screen runs, `vo-services screen` (installer/runtime/vo_services.py PROGRAM_FILE).
const PROGRAM: &str = "/usr/local/lib/valve-oil/vo-services";
const UNITS: [(&str, &str); 2] = [("valve_oil", units::VO_SCREEN), ("qidi", units::QIDI_CLIENT)];

const PRINTING: &str = "a print is running, paused, or starting";
const STATE_UNKNOWN: &str = "Klipper didn't report whether a print is running";
const FIRMWARE_UPDATE: &str = "a QIDI firmware update hasn't finished";
const UNAVAILABLE: &str = "the VO screen isn't installed on this printer yet";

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

/// The touchscreen app running, "valve_oil" or "qidi", from systemd's unit states ([`units`]); None when neither runs.
/// Without its unit the VO screen can't run, and isn't asked about.
fn running() -> Option<&'static str> {
    UNITS.into_iter().find_map(|(app, unit)| {
        matches!(units::active_state(unit).as_deref(), Some("active" | "activating")).then_some(app)
    })
}

/// Every reason POST api/screen wouldn't switch to `choice` now.
/// `locked`: whether an installer run holds its lock ([`live::installer_lock_held`]).
pub fn blockers(choice: &str, live: &Live, busy: bool, checking: bool, locked: bool) -> Vec<Value> {
    let mut blocked = Vec::new();
    match live {
        None => blocked.push(blocker(live::UNKNOWN, STATE_UNKNOWN)),
        Some(codes) if codes.contains(&live::PRINTING) => blocked.push(blocker(live::PRINTING, PRINTING)),
        Some(_) => {}
    }
    if busy {
        blocked.push(blocker("run_in_progress", RUN_IN_PROGRESS));
    } else if locked {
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
pub fn body(live: &Live, busy: bool, checking: bool, locked: bool) -> Value {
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
    let blocked = blockers(to, live, busy, checking, locked);
    json!({
        "selected": selected,
        "installed": installed(),
        "running": running,
        "fallback": fallback,
        "switch": {"to": to, "allowed": blocked.is_empty(), "blocked_by": blocked},
    })
}
