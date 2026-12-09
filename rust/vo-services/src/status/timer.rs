//! The update check's timer, from systemd's unit properties, which need no privilege: when it runs the next check
//! (`busctl`), and whether its check runs now ([`super::units`]). Each is kept for a while, as each read starts a
//! process.

use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use vo_common::{clock, command};

use super::units;
use super::util::{is_file, unix_time};

pub const TIMER: &str = "/etc/systemd/system/vo-auto-update.timer";
const TIMER_OBJECT: &str = "/org/freedesktop/systemd1/unit/vo_2dauto_2dupdate_2etimer";
const NEXT_CHECK_CACHE_SECONDS: f64 = 30.0;
const BUSCTL_TIMEOUT: Duration = Duration::from_secs(2);

struct Cached<T> {
    until: Option<Instant>,
    value: T,
}

static NEXT_CHECK: Mutex<Cached<Option<String>>> = Mutex::new(Cached {
    until: None,
    value: None,
});
/// Whether the timer's update check runs now: its oneshot service is "activating" while it runs.
pub fn check_running() -> bool {
    is_file(TIMER) && units::active_state(units::CHECK_SERVICE).as_deref() == Some("activating")
}

/// When the update check's timer next runs it (ISO 8601 UTC), or None when it isn't scheduled or can't be read.
pub fn next_check_at() -> Option<String> {
    if !is_file(TIMER) {
        return None;
    }
    let mut cache = NEXT_CHECK.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let now = Instant::now();
    if cache.until.is_some_and(|until| now < until) {
        return cache.value.clone();
    }
    let [realtime, monotonic] = timer_properties();
    let value = match realtime {
        Some(realtime) => Some(iso(realtime as f64 / 1e6)),
        None => monotonic.map(|monotonic| iso(unix_time() + monotonic as f64 / 1e6 - monotonic_now())),
    };
    *cache = Cached {
        until: Some(now + clock::seconds(NEXT_CHECK_CACHE_SECONDS)),
        value: value.clone(),
    };
    value
}

/// The timer's `NextElapseUSecRealtime` and `NextElapseUSecMonotonic` (org.freedesktop.systemd1.Timer), from one
/// `busctl`, which prints a line for each; None for one that is unset or unreadable. A timer with only monotonic
/// triggers, as this one is, has no realtime time.
fn timer_properties() -> [Option<u64>; 2] {
    let Ok(output) = command::run(
        Path::new("busctl"),
        &[
            "get-property",
            "org.freedesktop.systemd1",
            TIMER_OBJECT,
            "org.freedesktop.systemd1.Timer",
            "NextElapseUSecRealtime",
            "NextElapseUSecMonotonic",
        ],
        BUSCTL_TIMEOUT,
    ) else {
        return [None, None];
    };
    if !output.success() {
        return [None, None];
    }
    let mut lines = output.stdout.lines();
    [lines.next(), lines.next()].map(|line| line.and_then(uint64))
}

/// A busctl `t <number>` line, the number when it is a time (above 0 and below the "never" value).
fn uint64(line: &str) -> Option<u64> {
    let fields: Vec<&str> = line.split_whitespace().collect();
    let [kind, value] = fields[..] else {
        return None;
    };
    let number = vo_common::pytext::parse_int(value)?;
    (kind == "t" && number > 0 && number < i128::from(u64::MAX)).then_some(number as u64)
}

/// The system's monotonic clock in seconds, as Python's `time.clock_gettime(time.CLOCK_MONOTONIC)`.
pub(super) fn monotonic_now() -> f64 {
    let mut now = libc::timespec { tv_sec: 0, tv_nsec: 0 };
    // SAFETY: clock_gettime(2) fills the timespec it is given.
    unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut now) };
    now.tv_sec as f64 + now.tv_nsec as f64 / 1e9
}

fn iso(seconds: f64) -> String {
    vo_common::jobs::utc(seconds.floor() as i64)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times_are_utc_seconds() {
        assert_eq!(iso(1_800_000_000.9), "2027-01-15T08:00:00Z");
        assert!(monotonic_now() > 0.0);
    }

    #[test]
    fn timer_lines_are_times_only_when_set() {
        assert_eq!(uint64("t 1800000000000000"), Some(1_800_000_000_000_000));
        assert_eq!(uint64("t 0"), None);
        assert_eq!(uint64("t 18446744073709551615"), None);
        assert_eq!(uint64("s nope"), None);
        assert_eq!(uint64(""), None);
    }
}
