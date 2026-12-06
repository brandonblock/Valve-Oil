//! Running a command as root through `systemd-run`.
//!
//! QIDI's firmware lets the qidi user start transient units without a password
//! (`openspec/observations/qidi-platform.md`, "The qidi password and root"), so a qidi service gets root this way
//! whatever the qidi password is. `--wait` and `--pipe` keep the run's output and exit status with the caller, as if
//! it were the caller's child, and `KillMode=process` leaves what the run starts to outlive it running.

/// The `systemd-run` command line every root run starts with.
pub const SYSTEMD_RUN: [&str; 6] = [
    "systemd-run",
    "--quiet",
    "--wait",
    "--pipe",
    "--collect",
    "--property=KillMode=process",
];

/// What `systemd-run` prints when it couldn't start the run as root.
pub const REFUSED: [&str; 3] = [
    "Access denied",
    "Interactive authentication required",
    "Failed to start transient",
];

/// A command line that runs a command as root through `systemd-run`.
///
/// Options go on the command line in the order they are added, so a service keeps the exact command line its Python
/// version built.
#[derive(Clone, Debug, Default)]
pub struct AsRoot {
    options: Vec<String>,
}

impl AsRoot {
    pub fn new() -> AsRoot {
        AsRoot::default()
    }

    /// Run in `directory` (`--working-directory=`).
    pub fn cwd(mut self, directory: &str) -> AsRoot {
        self.options.push(format!("--working-directory={directory}"));
        self
    }

    /// Add `name=value` to the run's environment (`--setenv=`).
    pub fn env(mut self, name: &str, value: &str) -> AsRoot {
        self.options.push(format!("--setenv={name}={value}"));
        self
    }

    /// The full command line for `command`.
    pub fn command<S: AsRef<str>>(&self, command: &[S]) -> Vec<String> {
        SYSTEMD_RUN
            .iter()
            .map(|part| part.to_string())
            .chain(self.options.iter().cloned())
            .chain(command.iter().map(|part| part.as_ref().to_string()))
            .collect()
    }
}

/// Whether `output` from a root run says systemd-run refused to start it.
pub fn refused(output: &str) -> bool {
    REFUSED.iter().any(|marker| output.contains(marker))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn options_keep_their_order_before_the_command() {
        let line = AsRoot::new()
            .cwd("/home/qidi/valve-oil")
            .env("VO_JOB", "abc")
            .command(&["./install.sh", "--yes"]);
        assert_eq!(
            line,
            [
                "systemd-run",
                "--quiet",
                "--wait",
                "--pipe",
                "--collect",
                "--property=KillMode=process",
                "--working-directory=/home/qidi/valve-oil",
                "--setenv=VO_JOB=abc",
                "./install.sh",
                "--yes",
            ]
        );
    }

    #[test]
    fn a_refusal_is_recognized() {
        assert!(refused("Failed to start transient service unit: Access denied"));
        assert!(!refused("Running as unit: run-u12.service"));
    }
}
