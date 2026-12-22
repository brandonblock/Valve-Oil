//! The touchscreen copy and QIDI's app. The reviewed builds of QIDI's touchscreen app read the library from a copy in
//! QIDI's `filament-0.4.json` format, once, when they start. The copy holds the filaments the extruder's `max_temp`
//! reaches and every filament a saved slot holds ([`super::library::offered`]). It is written at service start, after
//! every change, and when `max_temp` or the slots' filaments change, and when its bytes changed QIDI's app is
//! restarted through Moonraker between prints:
//!
//! - only while `qidi-client.service` is active, as a stopped app reads the copy when it next starts;
//! - only while `print_stats.state` is neither `printing` nor `paused`;
//! - otherwise checked again every 30 s, as it is while Moonraker or systemd can't be asked.
//!
//! The slots' filaments are read every 30 s. `max_temp` is read from Moonraker every 30 s until it is known, then again
//! once Klipper has started again, which its API socket tells, as only a start can bring a new limit. Without that
//! socket it is read every 5 minutes. Until it is known the copy holds every filament, so QIDI's app always has a list.

use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::sync::{Condvar, Mutex};
use std::time::{Duration, Instant};

use serde_json::json;
use vo_moonraker::http::{Client, Error};

/// QIDI's app, which Moonraker's allowed services list names (installer/runtime/moonraker_allowed_services.py).
pub const QIDI_CLIENT: &str = "qidi-client";
const PRINT_STATE: &str = "/printer/objects/query?print_stats=state";
const SETTINGS: &str = "/printer/objects/query?configfile=settings";
/// How often a waiting restart, an unwritten copy, and the slots' filaments are looked at again.
const RETRY_SECONDS: f64 = 30.0;
/// How long after a change the restart waits for more, so saving several filaments restarts the app once.
const SETTLE_SECONDS: f64 = 5.0;
/// Klipper's API socket, which it removes and makes again at each start, a RESTART or FIRMWARE_RESTART among them
/// (`webhooks.py`).
const KLIPPER_SOCKET: &str = "/home/qidi/printer_data/comms/klippy.sock";
/// How often a known `max_temp` is read again when Klipper's socket can't tell its starts apart. Klipper writes its
/// whole settings for it, on the thread that runs the print, so not every round.
const SETTINGS_SECONDS: f64 = 300.0;

/// What the copy is made for besides the library.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Inputs {
    /// The extruder's `max_temp`, None until Moonraker has given it.
    pub max_temp: Option<f64>,
    /// The filament IDs saved slots hold.
    pub held: BTreeSet<String>,
}

/// The library side of the copy.
pub trait Library {
    /// The filament IDs saved slots hold.
    fn held(&self) -> BTreeSet<String>;
    /// Write the copy for `inputs`. Answers whether its bytes changed.
    fn write_copy(&self, inputs: &Inputs) -> io::Result<bool>;
}

/// Write `text` to `path` through a temporary file and a rename, unless the file already holds it. Answers whether it
/// was written.
pub fn write_copy(path: &Path, text: &str) -> io::Result<bool> {
    if fs::read(path).is_ok_and(|bytes| bytes == text.as_bytes()) {
        return Ok(false);
    }
    let temporary = path.with_extension("json.tmp");
    let mut file = File::create(&temporary)?;
    file.write_all(text.as_bytes())?;
    file.sync_all()?;
    drop(file);
    fs::rename(&temporary, path)?;
    Ok(true)
}

/// What the restart asks of the printer.
pub trait Printer: Send + Sync {
    /// `systemctl is-active qidi-client.service`'s answer, or None when systemd couldn't be asked.
    fn app_state(&self) -> Option<String>;
    /// `print_stats.state` from Moonraker, or why it couldn't be read.
    fn print_state(&self) -> Result<String, String>;
    /// Ask Moonraker to restart QIDI's app.
    fn restart_app(&self) -> Result<(), String>;
    /// The extruder's `max_temp` from Klipper's settings, or why it couldn't be read.
    fn max_temp(&self) -> Result<f64, String>;
    /// What tells Klipper's starts apart: its socket's inode and change time. None without one.
    fn klipper_start(&self) -> Option<Start>;
}

type Start = (u64, i64, i64);

/// The outcome of one try at restarting QIDI's app.
#[derive(Debug, PartialEq, Eq)]
pub enum Outcome {
    Restarted,
    /// The app isn't running, so it reads the copy when it starts.
    NotRunning,
    /// Not now: a print, or an answer missing. Tried again later.
    Wait(String),
}

pub fn try_restart(printer: &dyn Printer) -> Outcome {
    match printer.app_state().as_deref() {
        Some("active") => {}
        Some("inactive" | "failed") => return Outcome::NotRunning,
        Some(state) => return Outcome::Wait(format!("QIDI's app is {state}")),
        None => return Outcome::Wait("systemd couldn't be asked about QIDI's app".into()),
    }
    match printer.print_state() {
        Ok(state) if state == "printing" || state == "paused" => Outcome::Wait(format!("the print is {state}")),
        Ok(_) => match printer.restart_app() {
            Ok(()) => Outcome::Restarted,
            Err(error) => Outcome::Wait(format!("Moonraker didn't restart QIDI's app: {error}")),
        },
        Err(error) => Outcome::Wait(format!("the print state couldn't be read: {error}")),
    }
}

/// The printer as the service runs on it: systemd for the app's state, Moonraker for the rest.
pub struct Host {
    pub moonraker: Client,
}

impl Printer for Host {
    fn app_state(&self) -> Option<String> {
        let unit = format!("{QIDI_CLIENT}.service");
        let output =
            vo_common::command::run(Path::new("systemctl"), &["is-active", &unit], Duration::from_secs(5)).ok()?;
        let state = output.stdout.trim().to_string();
        (!output.timed_out && !state.is_empty() && !state.contains(char::is_whitespace)).then_some(state)
    }

    fn print_state(&self) -> Result<String, String> {
        let answer = self
            .moonraker
            .get_json(PRINT_STATE, Duration::from_secs(5))
            .map_err(|error| error.to_string())?;
        answer["result"]["status"]["print_stats"]["state"]
            .as_str()
            .map(str::to_string)
            .ok_or_else(|| "Moonraker's answer has no print_stats state".into())
    }

    fn restart_app(&self) -> Result<(), String> {
        match self.moonraker.post_json(
            "/machine/services/restart",
            Some(&json!({"service": QIDI_CLIENT})),
            Duration::from_secs(30),
        ) {
            Ok(_) | Err(Error::Invalid(_)) => Ok(()),
            Err(error) => Err(error.to_string()),
        }
    }

    fn max_temp(&self) -> Result<f64, String> {
        let answer = self
            .moonraker
            .get_json(SETTINGS, Duration::from_secs(10))
            .map_err(|error| error.to_string())?;
        answer["result"]["status"]["configfile"]["settings"]["extruder"]["max_temp"]
            .as_f64()
            .ok_or_else(|| "Klipper's settings have no [extruder] max_temp".into())
    }

    fn klipper_start(&self) -> Option<Start> {
        let socket = fs::metadata(vo_common::paths::host(KLIPPER_SOCKET)).ok()?;
        Some((socket.ino(), socket.ctime(), socket.ctime_nsec()))
    }
}

#[derive(Default)]
struct Pending {
    /// The copy needs writing: at start, after a write that failed, and when the inputs changed.
    copy: bool,
    /// The copy changed since QIDI's app last read it.
    restart: bool,
    changed_at: Option<Instant>,
    /// A change came while the follow thread waited.
    woken: bool,
    /// What the copy was last made for, and when and from which of Klipper's starts `max_temp` was last read.
    inputs: Inputs,
    settings_at: Option<Instant>,
    settings_from: Option<Start>,
    /// The last reason logged for waiting, so a wait through a long print is logged once.
    logged: Option<String>,
}

/// The work that follows a change, done on a thread of its own.
pub struct Follower {
    pending: Mutex<Pending>,
    wake: Condvar,
    settle: Duration,
    retry: Duration,
    settings_every: Duration,
}

impl Follower {
    pub fn new() -> Follower {
        Follower::with_waits(
            vo_common::clock::seconds(SETTLE_SECONDS),
            vo_common::clock::seconds(RETRY_SECONDS),
            vo_common::clock::seconds(SETTINGS_SECONDS),
        )
    }

    fn with_waits(settle: Duration, retry: Duration, settings_every: Duration) -> Follower {
        Follower {
            pending: Mutex::new(Pending {
                copy: true,
                ..Pending::default()
            }),
            wake: Condvar::new(),
            settle,
            retry,
            settings_every,
        }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Pending> {
        self.pending.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The extruder's `max_temp` as last read, for a copy written after a change.
    pub fn max_temp(&self) -> Option<f64> {
        self.lock().inputs.max_temp
    }

    /// Stand in for a `max_temp` read from Moonraker.
    #[cfg(test)]
    pub fn assume_max_temp(&self, max_temp: f64) {
        self.lock().inputs.max_temp = Some(max_temp);
    }

    /// After a change was written: `wrote` is the copy's write, which failed or changed the copy.
    pub fn copy_written(&self, wrote: &io::Result<bool>) {
        let mut pending = self.lock();
        match wrote {
            Ok(false) => return,
            Ok(true) => {
                pending.restart = true;
                pending.changed_at = Some(Instant::now());
            }
            Err(_) => pending.copy = true,
        }
        pending.woken = true;
        drop(pending);
        self.wake.notify_all();
    }

    /// Read the slots' filaments, and `max_temp` when it's due, and mark the copy for writing when either changed.
    fn refresh(&self, library: &dyn Library, printer: &dyn Printer) {
        let held = library.held();
        // Looked at before the settings are read, so a start meanwhile shows in the next round.
        let start = printer.klipper_start();
        let due = {
            let pending = self.lock();
            pending.inputs.max_temp.is_none()
                || match start {
                    Some(_) => start != pending.settings_from,
                    None => pending.settings_at.is_none_or(|at| at.elapsed() >= self.settings_every),
                }
        };
        let read = if due { printer.max_temp().ok() } else { None };
        let mut pending = self.lock();
        if read.is_some() {
            pending.settings_at = Some(Instant::now());
            pending.settings_from = start;
        }
        let max_temp = read.or(pending.inputs.max_temp);
        if let Some(max) = max_temp.filter(|_| max_temp != pending.inputs.max_temp) {
            super::log(&format!(
                "The touchscreen copy leaves out filaments beyond the extruder's max_temp of {max} °C"
            ));
        }
        let inputs = Inputs { max_temp, held };
        if inputs != pending.inputs {
            pending.inputs = inputs;
            pending.copy = true;
        }
    }

    /// One round: read the inputs, write the copy if it needs it, then try the restart once the change has settled.
    /// Answers whether anything is still pending.
    fn round(&self, library: &dyn Library, printer: &dyn Printer) -> bool {
        self.refresh(library, printer);
        let mut pending = self.lock();
        if pending.copy {
            let inputs = pending.inputs.clone();
            drop(pending);
            let wrote = library.write_copy(&inputs);
            pending = self.lock();
            match wrote {
                Ok(changed) => {
                    pending.copy = false;
                    if changed {
                        pending.restart = true;
                        pending.changed_at = Some(Instant::now());
                    }
                }
                Err(error) => {
                    let reason = format!("The touchscreen copy of the filament library couldn't be written: {error}");
                    if pending.logged.as_deref() != Some(reason.as_str()) {
                        super::log(&reason);
                        pending.logged = Some(reason);
                    }
                }
            }
        }
        if pending.restart {
            let since = pending.changed_at.map_or(self.settle, |at| at.elapsed());
            drop(pending);
            if since < self.settle {
                std::thread::sleep(self.settle - since);
            }
            let outcome = try_restart(printer);
            pending = self.lock();
            match outcome {
                Outcome::Restarted => {
                    super::log("Restarted QIDI's app, so it offers the changed filament library");
                    pending.restart = false;
                    pending.logged = None;
                }
                Outcome::NotRunning => {
                    pending.restart = false;
                    pending.logged = None;
                }
                Outcome::Wait(reason) => {
                    if pending.logged.as_deref() != Some(reason.as_str()) {
                        super::log(&format!("QIDI's app restarts later, as {reason}"));
                        pending.logged = Some(reason);
                    }
                }
            }
        }
        pending.copy || pending.restart
    }

    /// Follow changes until the process ends: a round, then up to 30 s until the next, or less when a change comes.
    pub fn run(&self, library: &dyn Library, printer: &dyn Printer) {
        loop {
            self.round(library, printer);
            let mut pending = self.lock();
            if !pending.woken {
                pending = self
                    .wake
                    .wait_timeout(pending, self.retry)
                    .unwrap_or_else(|poisoned| poisoned.into_inner())
                    .0;
            }
            pending.woken = false;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;
    use std::sync::Mutex as StdMutex;

    struct Fake {
        app: Option<&'static str>,
        print: StdMutex<Result<String, String>>,
        refuse: bool,
        restarts: StdMutex<u32>,
        max_temp: StdMutex<Result<f64, String>>,
        settings_reads: StdMutex<u32>,
        start: StdMutex<Option<Start>>,
    }

    impl Fake {
        fn new(app: Option<&'static str>, print: Result<&str, &str>) -> Fake {
            Fake {
                app,
                print: StdMutex::new(print.map(str::to_string).map_err(str::to_string)),
                refuse: false,
                restarts: StdMutex::new(0),
                max_temp: StdMutex::new(Ok(370.0)),
                settings_reads: StdMutex::new(0),
                start: StdMutex::new(None),
            }
        }

        fn restarts(&self) -> u32 {
            *self.restarts.lock().unwrap()
        }
    }

    impl Printer for Fake {
        fn app_state(&self) -> Option<String> {
            self.app.map(str::to_string)
        }

        fn print_state(&self) -> Result<String, String> {
            self.print.lock().unwrap().clone()
        }

        fn restart_app(&self) -> Result<(), String> {
            if self.refuse {
                return Err("HTTP Error 400".into());
            }
            *self.restarts.lock().unwrap() += 1;
            Ok(())
        }

        fn max_temp(&self) -> Result<f64, String> {
            *self.settings_reads.lock().unwrap() += 1;
            self.max_temp.lock().unwrap().clone()
        }

        fn klipper_start(&self) -> Option<Start> {
            *self.start.lock().unwrap()
        }
    }

    /// The library side: the slots' filaments, and each copy's inputs as written, with whether its bytes changed.
    struct FakeLibrary<F: Fn(&Inputs) -> io::Result<bool>> {
        held: StdMutex<BTreeSet<String>>,
        written: StdMutex<Vec<Inputs>>,
        write: F,
    }

    fn library<F: Fn(&Inputs) -> io::Result<bool>>(write: F) -> FakeLibrary<F> {
        FakeLibrary {
            held: StdMutex::new(BTreeSet::new()),
            written: StdMutex::new(Vec::new()),
            write,
        }
    }

    impl<F: Fn(&Inputs) -> io::Result<bool>> Library for FakeLibrary<F> {
        fn held(&self) -> BTreeSet<String> {
            self.held.lock().unwrap().clone()
        }

        fn write_copy(&self, inputs: &Inputs) -> io::Result<bool> {
            self.written.lock().unwrap().push(inputs.clone());
            (self.write)(inputs)
        }
    }

    impl<F: Fn(&Inputs) -> io::Result<bool>> FakeLibrary<F> {
        fn writes(&self) -> usize {
            self.written.lock().unwrap().len()
        }

        fn last(&self) -> Inputs {
            self.written.lock().unwrap().last().cloned().unwrap()
        }
    }

    fn quick() -> Follower {
        Follower::with_waits(Duration::ZERO, Duration::ZERO, Duration::from_secs(3600))
    }

    #[test]
    fn the_app_restarts_only_between_prints_while_it_runs() {
        for state in ["standby", "complete", "cancelled", "error"] {
            let fake = Fake::new(Some("active"), Ok(state));
            assert_eq!(try_restart(&fake), Outcome::Restarted, "{state}");
            assert_eq!(fake.restarts(), 1);
        }
        for state in ["printing", "paused"] {
            let fake = Fake::new(Some("active"), Ok(state));
            assert!(matches!(try_restart(&fake), Outcome::Wait(_)), "{state}");
            assert_eq!(fake.restarts(), 0);
        }
    }

    #[test]
    fn a_stopped_app_isnt_restarted() {
        for state in ["inactive", "failed"] {
            let fake = Fake::new(Some(state), Ok("standby"));
            assert_eq!(try_restart(&fake), Outcome::NotRunning);
            assert_eq!(fake.restarts(), 0);
        }
        // Starting or stopping: asked again later.
        let fake = Fake::new(Some("activating"), Ok("standby"));
        assert!(matches!(try_restart(&fake), Outcome::Wait(_)));
    }

    #[test]
    fn without_moonraker_or_systemd_the_restart_waits() {
        let fake = Fake::new(Some("active"), Err("Connection refused"));
        assert!(matches!(try_restart(&fake), Outcome::Wait(_)));
        let fake = Fake::new(None, Ok("standby"));
        assert!(matches!(try_restart(&fake), Outcome::Wait(_)));
        let mut fake = Fake::new(Some("active"), Ok("standby"));
        fake.refuse = true;
        assert!(matches!(try_restart(&fake), Outcome::Wait(_)));
    }

    #[test]
    fn a_change_during_a_print_restarts_the_app_once_the_print_ends() {
        let follower = quick();
        let fake = Fake::new(Some("active"), Ok("printing"));
        let write = library(|_| Ok(false));
        // At start the copy is written; unchanged, nothing more.
        assert!(!follower.round(&write, &fake));
        assert_eq!(write.writes(), 1);
        follower.copy_written(&Ok(true));
        assert!(follower.round(&write, &fake));
        *fake.print.lock().unwrap() = Ok("paused".into());
        assert!(follower.round(&write, &fake));
        assert_eq!(fake.restarts(), 0);
        *fake.print.lock().unwrap() = Ok("complete".into());
        assert!(!follower.round(&write, &fake));
        assert_eq!(fake.restarts(), 1);
        // A save that left the copy as it was restarts nothing.
        follower.copy_written(&Ok(false));
        let follower_pending = follower.lock().restart;
        assert!(!follower_pending);
        assert_eq!(write.writes(), 1);
    }

    #[test]
    fn a_copy_changed_at_start_restarts_the_app_and_a_failed_write_is_tried_again() {
        let follower = quick();
        let fake = Fake::new(Some("active"), Ok("standby"));
        let fail = Cell::new(true);
        let write = library(|_| {
            if fail.get() {
                Err(io::Error::other("no database"))
            } else {
                Ok(true)
            }
        });
        assert!(follower.round(&write, &fake));
        assert_eq!(fake.restarts(), 0);
        fail.set(false);
        assert!(!follower.round(&write, &fake));
        assert_eq!(fake.restarts(), 1);
    }

    #[test]
    fn the_restart_waits_for_changes_to_settle() {
        let follower = Follower::with_waits(Duration::from_millis(50), Duration::ZERO, Duration::from_secs(3600));
        let fake = Fake::new(Some("active"), Ok("standby"));
        let write = library(|_| Ok(false));
        assert!(!follower.round(&write, &fake));
        follower.copy_written(&Ok(true));
        let started = Instant::now();
        assert!(!follower.round(&write, &fake));
        assert!(started.elapsed() >= Duration::from_millis(40));
        assert_eq!(fake.restarts(), 1);
    }

    #[test]
    fn the_copy_follows_max_temp_once_moonraker_gives_it() {
        let follower = quick();
        let fake = Fake::new(Some("active"), Ok("standby"));
        *fake.max_temp.lock().unwrap() = Err("Connection refused".into());
        let write = library(|_| Ok(true));
        // Unknown at start: the copy is written unfiltered, so QIDI's app has a list.
        follower.round(&write, &fake);
        assert_eq!(write.last().max_temp, None);
        assert_eq!(fake.restarts(), 1);
        // Asked again each round until known, then the copy is filtered.
        *fake.max_temp.lock().unwrap() = Ok(315.0);
        follower.round(&write, &fake);
        assert_eq!((write.writes(), write.last().max_temp), (2, Some(315.0)));
        assert_eq!(fake.restarts(), 2);
        // Known, it isn't read again before it's due, and nothing more is written.
        let reads = *fake.settings_reads.lock().unwrap();
        follower.round(&write, &fake);
        assert_eq!(*fake.settings_reads.lock().unwrap(), reads);
        assert_eq!(write.writes(), 2);
        // Moonraker going away keeps the limit known.
        follower.lock().settings_at = None;
        *fake.max_temp.lock().unwrap() = Err("Connection refused".into());
        follower.round(&write, &fake);
        assert_eq!(write.writes(), 2);
        assert_eq!(follower.max_temp(), Some(315.0));
    }

    #[test]
    fn a_new_max_temp_after_a_klipper_restart_rewrites_the_copy_when_it_is_read_again() {
        let follower = Follower::with_waits(Duration::ZERO, Duration::ZERO, Duration::from_millis(30));
        let fake = Fake::new(Some("inactive"), Ok("standby"));
        *fake.max_temp.lock().unwrap() = Ok(315.0);
        let write = library(|_| Ok(true));
        follower.round(&write, &fake);
        assert_eq!(write.last().max_temp, Some(315.0));
        *fake.max_temp.lock().unwrap() = Ok(370.0);
        follower.round(&write, &fake);
        assert_eq!(write.writes(), 1, "read again only when due");
        std::thread::sleep(Duration::from_millis(40));
        follower.round(&write, &fake);
        assert_eq!((write.writes(), write.last().max_temp), (2, Some(370.0)));
    }

    #[test]
    fn max_temp_is_read_again_only_when_klipper_started_again() {
        // Without Klipper's socket this would read it every round.
        let follower = Follower::with_waits(Duration::ZERO, Duration::ZERO, Duration::ZERO);
        let fake = Fake::new(Some("inactive"), Ok("standby"));
        let reads = || *fake.settings_reads.lock().unwrap();
        let write = library(|_| Ok(true));
        *fake.start.lock().unwrap() = Some((7, 100, 0));
        *fake.max_temp.lock().unwrap() = Ok(315.0);
        follower.round(&write, &fake);
        follower.round(&write, &fake);
        assert_eq!((reads(), write.last().max_temp), (1, Some(315.0)));
        // Started again, possibly with the socket's inode reused, and not answering until the round after.
        *fake.start.lock().unwrap() = Some((7, 160, 0));
        *fake.max_temp.lock().unwrap() = Err("Klippy Host not connected".into());
        follower.round(&write, &fake);
        assert_eq!((reads(), write.last().max_temp), (2, Some(315.0)));
        *fake.max_temp.lock().unwrap() = Ok(370.0);
        follower.round(&write, &fake);
        follower.round(&write, &fake);
        assert_eq!((reads(), write.last().max_temp), (3, Some(370.0)));
    }

    #[test]
    fn a_slot_set_to_another_filament_rewrites_the_copy() {
        let follower = quick();
        let fake = Fake::new(Some("active"), Ok("printing"));
        let write = library(|_| Ok(true));
        follower.round(&write, &fake);
        assert!(write.last().held.is_empty());
        write.held.lock().unwrap().insert("QFG05".into());
        follower.round(&write, &fake);
        assert_eq!(write.writes(), 2);
        assert!(write.last().held.contains("QFG05"));
        // Unchanged slots write nothing; the restart waits for the print.
        follower.round(&write, &fake);
        assert_eq!(write.writes(), 2);
        assert_eq!(fake.restarts(), 0);
    }

    #[test]
    fn the_copy_is_replaced_whole_and_only_when_it_changed() {
        let dir = super::super::library::tests::temp("copy");
        let path = dir.join("qidi-filaments.json");
        assert!(write_copy(&path, "{}\n").unwrap());
        assert!(!write_copy(&path, "{}\n").unwrap());
        assert!(write_copy(&path, "{\"a\": {}}\n").unwrap());
        assert_eq!(fs::read_to_string(&path).unwrap(), "{\"a\": {}}\n");
        assert!(!dir.join("qidi-filaments.json.tmp").exists());
    }
}
