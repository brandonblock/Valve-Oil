//! The update check's timer, from systemd's unit properties through `busctl`, which need no privilege: when it runs the
//! next check, and whether its check runs now. Each is kept for a while, as each read starts a process.

use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use vo_common::{clock, command};

use super::util::{is_file, unix_time};

pub const TIMER: &str = "/etc/systemd/system/vo-auto-update.timer";
const TIMER_OBJECT: &str = "/org/freedesktop/systemd1/unit/vo_2dauto_2dupdate_2etimer";
const CHECK_SERVICE_OBJECT: &str = "/org/freedesktop/systemd1/unit/vo_2dauto_2dupdate_2eservice";
const NEXT_CHECK_CACHE_SECONDS: f64 = 30.0;
const CHECK_STATE_CACHE_SECONDS: f64 = 3.0;
const BUSCTL_TIMEOUT: Duration = Duration::from_secs(2);

struct Cached<T> {
    until: Option<Instant>,
    value: T,
}

static NEXT_CHECK: Mutex<Cached<Option<String>>> = Mutex::new(Cached {
    until: None,
    value: None,
});
static CHECK_SERVICE: Mutex<Cached<bool>> = Mutex::new(Cached {
    until: None,
    value: false,
});

fn busctl(args: &[&str]) -> Option<command::Output> {
    command::run(Path::new("busctl"), args, BUSCTL_TIMEOUT).ok()
}

/// Whether the timer's update check runs now: its oneshot service is "activating" while it runs.
pub fn check_running() -> bool {
    if !is_file(TIMER) {
        return false;
    }
    let mut cache = CHECK_SERVICE.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let now = Instant::now();
    if cache.until.is_some_and(|until| now < until) {
        return cache.value;
    }
    let value = busctl(&[
        "get-property",
        "org.freedesktop.systemd1",
        CHECK_SERVICE_OBJECT,
        "org.freedesktop.systemd1.Unit",
        "ActiveState",
    ])
    .is_some_and(|output| output.success() && output.stdout.split_whitespace().eq(["s", "\"activating\""]));
    *cache = Cached {
        until: Some(now + clock::seconds(CHECK_STATE_CACHE_SECONDS)),
        value,
    };
    value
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
    let value = match timer_property("NextElapseUSecRealtime") {
        Some(realtime) => Some(iso(realtime as f64 / 1e6)),
        None => timer_property("NextElapseUSecMonotonic")
            .map(|monotonic| iso(unix_time() + monotonic as f64 / 1e6 - monotonic_now())),
    };
    *cache = Cached {
        until: Some(now + clock::seconds(NEXT_CHECK_CACHE_SECONDS)),
        value: value.clone(),
    };
    value
}

/// A uint64 property of the timer's org.freedesktop.systemd1.Timer interface; None when unset or unreadable.
fn timer_property(name: &str) -> Option<u64> {
    let output = busctl(&[
        "get-property",
        "org.freedesktop.systemd1",
        TIMER_OBJECT,
        "org.freedesktop.systemd1.Timer",
        name,
    ])?;
    let fields: Vec<&str> = output.stdout.split_whitespace().collect();
    let [kind, value] = fields[..] else {
        return None;
    };
    let number = vo_common::pytext::parse_int(value)?;
    (output.success() && kind == "t" && number > 0 && number < i128::from(u64::MAX)).then_some(number as u64)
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
}
