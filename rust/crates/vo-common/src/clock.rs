//! The services' own waits, which the interface tests shorten.
//!
//! Under `VO_SERVICES_TEST_ROOT` (see [`crate::paths`]), `VO_SERVICES_TEST_TIME_SCALE` multiplies every wait a service
//! makes of its own, its intervals, retries, and settling times, so a test of a 40 s wait takes a fraction of it and
//! still sees what the service does in order and proportion. `installer/tests/interface/pylauncher.py` scales a Python
//! service's `asyncio.sleep` the same way. On the printer neither is set and a wait is as long as it says.

use std::sync::OnceLock;
use std::time::Duration;

use crate::paths::TEST_ROOT_ENV;

/// The environment variable that scales the services' waits in the interface tests.
pub const TIME_SCALE_ENV: &str = "VO_SERVICES_TEST_TIME_SCALE";

fn scale() -> f64 {
    static SCALE: OnceLock<f64> = OnceLock::new();
    *SCALE.get_or_init(|| {
        if std::env::var_os(TEST_ROOT_ENV).is_none_or(|root| root.is_empty()) {
            return 1.0;
        }
        std::env::var(TIME_SCALE_ENV)
            .ok()
            .and_then(|value| value.parse::<f64>().ok())
            .filter(|value| value.is_finite() && *value > 0.0)
            .unwrap_or(1.0)
    })
}

/// A wait of `seconds`, as long as it says on the printer.
pub fn seconds(seconds: f64) -> Duration {
    Duration::from_secs_f64((seconds * scale()).max(0.0))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn waits_are_as_long_as_they_say_outside_the_tests() {
        // Neither variable is set while cargo runs the unit tests.
        assert_eq!(seconds(40.0), Duration::from_secs(40));
        assert_eq!(seconds(0.5), Duration::from_millis(500));
    }
}
