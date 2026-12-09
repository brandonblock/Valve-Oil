//! The printer's absolute paths, which tests move under a temporary root.
//!
//! Every file and program a service names by absolute path goes through [`host`]. On the printer it is the path
//! itself. The interface tests (`installer/tests/interface/`) set `VO_SERVICES_TEST_ROOT`, so a service run on a
//! development machine reads and writes a temporary tree and runs the fake commands there instead.

use std::ffi::OsString;
use std::path::PathBuf;
use std::sync::OnceLock;

/// The environment variable that moves every absolute path under a test root.
pub const TEST_ROOT_ENV: &str = "VO_SERVICES_TEST_ROOT";

/// The test root, read once: nothing changes the environment while a service runs.
pub(crate) fn test_root() -> Option<&'static OsString> {
    static ROOT: OnceLock<Option<OsString>> = OnceLock::new();
    ROOT.get_or_init(|| std::env::var_os(TEST_ROOT_ENV).filter(|root| !root.is_empty()))
        .as_ref()
}

/// `path` on this host, unchanged on the printer and under the test root in the interface tests.
pub fn host(path: &str) -> PathBuf {
    match test_root() {
        Some(root) if path.starts_with('/') => {
            let mut mapped = PathBuf::from(root);
            mapped.push(path.trim_start_matches('/'));
            mapped
        }
        _ => PathBuf::from(path),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths_stay_as_they_are_without_a_test_root() {
        // The variable is never set while cargo runs the unit tests.
        assert_eq!(host("/etc/hosts"), PathBuf::from("/etc/hosts"));
        assert_eq!(host("relative"), PathBuf::from("relative"));
    }
}
