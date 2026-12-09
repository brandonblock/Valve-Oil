//! The `ActiveState` of the units the status reports on (the update check's service and the touchscreen apps), read
//! from systemd with one `systemctl show` for all of them, which needs no privilege. Kept for a few seconds, as each
//! read starts a process.

use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use vo_common::{clock, command};

use super::util::is_file;

pub const CHECK_SERVICE: &str = "vo-auto-update.service";
pub const VO_SCREEN: &str = "vo-screen.service";
pub const QIDI_CLIENT: &str = "qidi-client.service";
const CACHE_SECONDS: f64 = 3.0;
const TIMEOUT: Duration = Duration::from_secs(2);

struct Cached {
    until: Option<Instant>,
    units: Vec<&'static str>,
    states: Vec<Option<String>>,
}

static STATES: Mutex<Cached> = Mutex::new(Cached {
    until: None,
    units: Vec::new(),
    states: Vec::new(),
});

/// The units asked about: the update check's service only while its timer is installed, and the VO screen only while
/// its unit is, as neither can run without it.
fn asked() -> Vec<&'static str> {
    let mut units = Vec::new();
    if is_file(super::timer::TIMER) {
        units.push(CHECK_SERVICE);
    }
    if is_file(super::screen::UNIT_FILE) {
        units.push(VO_SCREEN);
    }
    units.push(QIDI_CLIENT);
    units
}

/// A unit's `ActiveState` ("active", "activating", ...); None when it isn't asked about or systemd couldn't be asked.
pub fn active_state(unit: &str) -> Option<String> {
    let units = asked();
    let index = units.iter().position(|asked| *asked == unit)?;
    active_states(&units).swap_remove(index)
}

/// Each unit's `ActiveState`, in the order of `units`; None for each when systemd couldn't be asked. A read for the
/// same units within a few seconds of the last is answered from it.
fn active_states(units: &[&'static str]) -> Vec<Option<String>> {
    let mut cache = STATES.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let now = Instant::now();
    if cache.units == units && cache.until.is_some_and(|until| now < until) {
        return cache.states.clone();
    }
    let states = read(units);
    *cache = Cached {
        until: Some(now + clock::seconds(CACHE_SECONDS)),
        units: units.to_vec(),
        states: states.clone(),
    };
    states
}

fn read(units: &[&str]) -> Vec<Option<String>> {
    if units.is_empty() {
        return Vec::new();
    }
    let mut args = vec!["show", "--property=ActiveState", "--value"];
    args.extend_from_slice(units);
    let unread = vec![None; units.len()];
    let Ok(output) = command::run(Path::new("systemctl"), &args, TIMEOUT) else {
        return unread;
    };
    parse(&output, units.len()).unwrap_or(unread)
}

/// One value per unit, in order: systemctl puts an empty line between units, and an `ActiveState` is never empty.
fn parse(output: &command::Output, count: usize) -> Option<Vec<Option<String>>> {
    if !output.success() {
        return None;
    }
    let states: Vec<Option<String>> = output
        .stdout
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .map(|line| Some(line.to_string()))
        .collect();
    (states.len() == count).then_some(states)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn output(status: i32, stdout: &str) -> command::Output {
        command::Output {
            status: Some(status),
            stdout: stdout.into(),
            ..Default::default()
        }
    }

    #[test]
    fn each_unit_has_its_line() {
        assert_eq!(
            parse(&output(0, "activating\n\nactive\n\ninactive\n"), 3),
            Some(vec![
                Some("activating".into()),
                Some("active".into()),
                Some("inactive".into())
            ])
        );
        assert_eq!(parse(&output(0, "active\n"), 2), None);
        assert_eq!(parse(&output(1, "active\n\nactive\n"), 2), None);
    }
}
