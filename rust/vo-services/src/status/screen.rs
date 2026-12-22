//! The touchscreen while Valve Oil is installed (installer/runtime/touchscreen.py). The VO screen, Valve Oil's own app,
//! is the only touchscreen app. When it keeps failing, or can't draw on the panel, its fallback unit draws a screen
//! that says why (installer/system/vo_screen_check.py), and POST api/screen tries the VO screen again by running the
//! installed bundle's `screen` as a job (installer/runtime/screen_switch.py).
//!
//! The status's `screen` block: `installed` says the VO screen's unit and the program it runs are in place and the unit
//! is enabled. `running` is what draws on the touchscreen now, "valve_oil", "fallback", or "qidi", or null when nothing
//! does. `fallback` says the VO screen kept failing this boot or can't draw on this panel (`reason` "failed" or
//! "unsupported_panel"), with its last line in its journal as `error`. `retry` says whether POST api/screen would try
//! the VO screen again now, and if not every reason. A heater that is on, or a Klipper stopped on an error, doesn't
//! stop it, since it only changes what draws on the screen.

use serde_json::{json, Value};

use super::body::{blocker, Holds, CHECK_RUNNING, INSTALLER_BUSY, INSTALLER_MISSING, RUN_IN_PROGRESS};
use super::live;
use super::units;
use super::util::{exists, host, is_file, read_json, record, text, MAX_BODY};

pub const SOURCES: [&str; 2] = ["ui", "screen"];
/// Written by the VO screen's fallback unit (installer/system/vo_screen_check.py); /run is cleared at boot.
const FALLBACK_FILE: &str = "/run/vo-screen-fallback.json";
const FALLBACK_REASONS: [&str; 2] = ["failed", "unsupported_panel"];
pub const UNIT_FILE: &str = "/etc/systemd/system/vo-screen.service";
/// The fallback unit's file, without which its screen isn't counted as running (an uninstall removes it).
pub const FALLBACK_UNIT_FILE: &str = "/etc/systemd/system/vo-screen-fallback.service";
/// The link `systemctl enable` makes for the unit, which the start check also requires.
const ENABLED: &str = "/etc/systemd/system/multi-user.target.wants/vo-screen.service";
/// The program the VO screen runs, `vo-services screen` (installer/runtime/vo_services.py PROGRAM_FILE).
const PROGRAM: &str = "/usr/local/lib/valve-oil/vo-services";
/// What may draw on the touchscreen, in the order `running` reports them.
const UNITS: [(&str, &str); 3] = [
    ("valve_oil", units::VO_SCREEN),
    ("fallback", units::VO_SCREEN_FALLBACK),
    ("qidi", units::QIDI_CLIENT),
];

const PRINTING: &str = "a print is running, paused, or starting";
const STATE_UNKNOWN: &str = "Klipper didn't report whether a print is running";
const FIRMWARE_UPDATE: &str = "a QIDI firmware update hasn't finished";
const UNAVAILABLE: &str = "the VO screen isn't installed on this printer yet";

/// The VO screen's unit and the program it runs are in place, and the unit is enabled, as its start check reads them.
pub fn installed() -> bool {
    is_file(UNIT_FILE) && is_file(PROGRAM) && host(ENABLED).symlink_metadata().is_ok()
}

/// The VO screen's fallback this boot, with the reason and its last line in its journal.
fn fallback() -> Option<Value> {
    if !exists(FALLBACK_FILE) {
        return None;
    }
    let data = read_json(FALLBACK_FILE, MAX_BODY * 4);
    let data = record(data.as_ref());
    let reason = data
        .get("reason")
        .and_then(Value::as_str)
        .filter(|reason| FALLBACK_REASONS.contains(reason))
        .unwrap_or("failed");
    Some(json!({"reason": reason, "error": text(data.get("error")), "at": text(data.get("at"))}))
}

/// What draws on the touchscreen, "valve_oil", "fallback", or "qidi", from systemd's unit states ([`units`]); None when
/// nothing does. Without its unit file the VO screen or its fallback can't run, and isn't asked about.
pub fn running() -> Option<&'static str> {
    let running = units::any_state(UNITS.map(|(_, unit)| unit), &["active", "activating"]);
    UNITS
        .iter()
        .zip(running)
        .find_map(|((app, _), running)| running.then_some(*app))
}

/// Every reason POST api/screen wouldn't try the VO screen again now, with whether it is [`installed`].
pub fn blockers(holds: &Holds, installed: bool) -> Vec<Value> {
    let mut blocked = Vec::new();
    match &holds.live {
        None => blocked.push(blocker(live::UNKNOWN, STATE_UNKNOWN)),
        Some(codes) if codes.contains(&live::PRINTING) => blocked.push(blocker(live::PRINTING, PRINTING)),
        Some(_) => {}
    }
    if holds.busy {
        blocked.push(blocker("run_in_progress", RUN_IN_PROGRESS));
    } else if holds.locked {
        blocked.push(blocker("installer_busy", INSTALLER_BUSY));
    } else if holds.checking {
        blocked.push(blocker("check_running", CHECK_RUNNING));
    }
    if holds.firmware_update {
        blocked.push(blocker("firmware_update_pending", FIRMWARE_UPDATE));
    }
    if !installed {
        blocked.push(blocker("vo_screen_unavailable", UNAVAILABLE));
    }
    if !holds.installer {
        blocked.push(blocker("installer_missing", INSTALLER_MISSING));
    }
    if let Some(message) = holds.recovery(false) {
        blocked.push(blocker("recovery_required", &message));
    }
    blocked
}

/// The status's `screen` block.
pub fn body(holds: &Holds) -> Value {
    let installed = installed();
    let blocked = blockers(holds, installed);
    json!({
        "installed": installed,
        "running": running(),
        "fallback": fallback(),
        "retry": {"allowed": blocked.is_empty(), "blocked_by": blocked},
    })
}
