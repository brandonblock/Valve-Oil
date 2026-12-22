//! The `ActiveState` of the units the status reports on (the update check's service and what draws on the touchscreen),
//! read from systemd with one `systemctl is-active` for all of them, which needs no privilege. Kept for just under the
//! status pages' 10 s poll, as each read starts a process, and read again after any action ([`forget`]). `is-active`
//! asks systemd for each unit's `ActiveState` alone; `systemctl show` would have systemd send every property of each
//! unit, which costs it more than the three `busctl` this replaced.

use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use vo_common::{clock, command};

use super::util::is_file;

pub const CHECK_SERVICE: &str = "vo-auto-update.service";
pub const VO_SCREEN: &str = "vo-screen.service";
/// The VO screen's `OnFailure=` unit, active while its screen is up.
pub const VO_SCREEN_FALLBACK: &str = "vo-screen-fallback.service";
pub const QIDI_CLIENT: &str = "qidi-client.service";
const CACHE_SECONDS: f64 = 9.0;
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

/// The units asked about: the update check's service only while its timer is installed, and the VO screen and its
/// fallback each only while its unit is, as none can run without it.
fn asked() -> Vec<&'static str> {
    let mut units = Vec::new();
    if is_file(super::timer::TIMER) {
        units.push(CHECK_SERVICE);
    }
    if is_file(super::screen::UNIT_FILE) {
        units.push(VO_SCREEN);
    }
    if is_file(super::screen::FALLBACK_UNIT_FILE) {
        units.push(VO_SCREEN_FALLBACK);
    }
    units.push(QIDI_CLIENT);
    units
}

/// Whether each of `wanted` has an `ActiveState` in `states`; not when it isn't asked about or systemd couldn't be asked.
pub fn any_state<const N: usize>(wanted: [&str; N], states: &[&str]) -> [bool; N] {
    let units = asked();
    let read = active_states(&units);
    wanted.map(|unit| {
        let state = units
            .iter()
            .position(|asked| *asked == unit)
            .and_then(|index| read[index].as_deref());
        state.is_some_and(|state| states.contains(&state))
    })
}

/// Forget the kept states, after an action that can start or stop a unit.
pub fn forget() {
    STATES.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).until = None;
}

/// Each unit's `ActiveState`, in the order of `units`; None for each when systemd couldn't be asked. A read for the
/// same units within [`CACHE_SECONDS`] of the last is answered from it.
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
    let mut args = vec!["is-active"];
    args.extend_from_slice(units);
    let unread = vec![None; units.len()];
    let Ok(output) = command::run(Path::new("systemctl"), &args, TIMEOUT) else {
        return unread;
    };
    parse(&output, units.len()).unwrap_or(unread)
}

/// One state per unit, in order. `is-active` exits with 3 when a unit isn't active, so the status says nothing; a line
/// per unit that names a state is the answer.
fn parse(output: &command::Output, count: usize) -> Option<Vec<Option<String>>> {
    const STATES: [&str; 8] = [
        "active",
        "reloading",
        "inactive",
        "failed",
        "activating",
        "deactivating",
        "maintenance",
        "unknown",
    ];
    if output.timed_out {
        return None;
    }
    let states: Vec<Option<String>> = output
        .stdout
        .lines()
        .map(str::trim)
        .map(|line| STATES.contains(&line).then(|| line.to_string()))
        .collect();
    (states.len() == count && states.iter().all(Option::is_some)).then_some(states)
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
            parse(&output(3, "activating\nactive\ninactive\n"), 3),
            Some(vec![
                Some("activating".into()),
                Some("active".into()),
                Some("inactive".into())
            ])
        );
        assert_eq!(parse(&output(0, "active\n"), 2), None);
        assert_eq!(parse(&output(1, "Failed to connect to bus\n"), 1), None);
    }
}
