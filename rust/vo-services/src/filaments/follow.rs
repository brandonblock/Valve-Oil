//! The VO screen's copy of the library, in QIDI's `filament-0.4.json` format. It holds the filaments the extruder's
//! `max_temp` reaches and every filament a saved slot holds ([`super::library::offered`]). It is written at service
//! start, after every change, and when `max_temp` or the slots' filaments change.
//!
//! The slots' filaments are read every 30 s. `max_temp` is read from Moonraker every 30 s until it is known, then again
//! once Klipper has started again, which its API socket tells, as only a start can bring a new limit. Without that
//! socket it is read every 5 minutes. Until it is known the copy holds every filament, so the VO screen always has a list.

use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::sync::{Condvar, Mutex};
use std::time::{Duration, Instant};

use vo_moonraker::http::Client;

const SETTINGS: &str = "/printer/objects/query?configfile=settings";
/// How often an unwritten copy and the slots' filaments are looked at again.
const RETRY_SECONDS: f64 = 30.0;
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
    /// Write the copy for `inputs`.
    fn write_copy(&self, inputs: &Inputs) -> io::Result<()>;
}

/// Write `text` to `path` through a temporary file and a rename, unless the file already holds it.
pub fn write_copy(path: &Path, text: &str) -> io::Result<()> {
    if fs::read(path).is_ok_and(|bytes| bytes == text.as_bytes()) {
        return Ok(());
    }
    let temporary = path.with_extension("json.tmp");
    let mut file = File::create(&temporary)?;
    file.write_all(text.as_bytes())?;
    file.sync_all()?;
    drop(file);
    fs::rename(&temporary, path)
}

/// What the copy's inputs ask of the printer.
pub trait Printer: Send + Sync {
    /// The extruder's `max_temp` from Klipper's settings, or why it couldn't be read.
    fn max_temp(&self) -> Result<f64, String>;
    /// What tells Klipper's starts apart: its socket's inode and change time. None without one.
    fn klipper_start(&self) -> Option<Start>;
}

type Start = (u64, i64, i64);

/// The printer as the service runs on it.
pub struct Host {
    pub moonraker: Client,
}

impl Printer for Host {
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
    /// A change's write failed while the follow thread waited.
    woken: bool,
    /// What the copy was last made for, and when and from which of Klipper's starts `max_temp` was last read.
    inputs: Inputs,
    settings_at: Option<Instant>,
    settings_from: Option<Start>,
    /// The last failure logged, so one that lasts is logged once.
    logged: Option<String>,
}

/// The work that follows a change, done on a thread of its own.
pub struct Follower {
    pending: Mutex<Pending>,
    wake: Condvar,
    retry: Duration,
    settings_every: Duration,
}

impl Follower {
    pub fn new() -> Follower {
        Follower::with_waits(
            vo_common::clock::seconds(RETRY_SECONDS),
            vo_common::clock::seconds(SETTINGS_SECONDS),
        )
    }

    fn with_waits(retry: Duration, settings_every: Duration) -> Follower {
        Follower {
            pending: Mutex::new(Pending {
                copy: true,
                ..Pending::default()
            }),
            wake: Condvar::new(),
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

    /// After a change's write of the copy, which is tried again when it failed.
    pub fn copy_written(&self, wrote: &io::Result<()>) {
        if wrote.is_err() {
            let mut pending = self.lock();
            pending.copy = true;
            pending.woken = true;
            drop(pending);
            self.wake.notify_all();
        }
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
                "The VO screen's copy leaves out filaments beyond the extruder's max_temp of {max} °C"
            ));
        }
        let inputs = Inputs { max_temp, held };
        if inputs != pending.inputs {
            pending.inputs = inputs;
            pending.copy = true;
        }
    }

    /// One round: read the inputs, then write the copy if it needs it. Answers whether that failed.
    fn round(&self, library: &dyn Library, printer: &dyn Printer) -> bool {
        self.refresh(library, printer);
        let mut pending = self.lock();
        if pending.copy {
            let inputs = pending.inputs.clone();
            drop(pending);
            let wrote = library.write_copy(&inputs);
            pending = self.lock();
            pending.copy = wrote.is_err();
            let failure = wrote
                .err()
                .map(|error| format!("The VO screen's copy of the filament library couldn't be written: {error}"));
            if let Some(reason) = failure.as_ref().filter(|_| failure != pending.logged) {
                super::log(reason);
            }
            pending.logged = failure;
        }
        pending.copy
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
        max_temp: StdMutex<Result<f64, String>>,
        settings_reads: StdMutex<u32>,
        start: StdMutex<Option<Start>>,
    }

    impl Fake {
        fn new() -> Fake {
            Fake {
                max_temp: StdMutex::new(Ok(370.0)),
                settings_reads: StdMutex::new(0),
                start: StdMutex::new(None),
            }
        }
    }

    impl Printer for Fake {
        fn max_temp(&self) -> Result<f64, String> {
            *self.settings_reads.lock().unwrap() += 1;
            self.max_temp.lock().unwrap().clone()
        }

        fn klipper_start(&self) -> Option<Start> {
            *self.start.lock().unwrap()
        }
    }

    /// The library side: the slots' filaments, and each copy's inputs as written.
    struct FakeLibrary<F: Fn(&Inputs) -> io::Result<()>> {
        held: StdMutex<BTreeSet<String>>,
        written: StdMutex<Vec<Inputs>>,
        write: F,
    }

    fn library<F: Fn(&Inputs) -> io::Result<()>>(write: F) -> FakeLibrary<F> {
        FakeLibrary {
            held: StdMutex::new(BTreeSet::new()),
            written: StdMutex::new(Vec::new()),
            write,
        }
    }

    impl<F: Fn(&Inputs) -> io::Result<()>> Library for FakeLibrary<F> {
        fn held(&self) -> BTreeSet<String> {
            self.held.lock().unwrap().clone()
        }

        fn write_copy(&self, inputs: &Inputs) -> io::Result<()> {
            self.written.lock().unwrap().push(inputs.clone());
            (self.write)(inputs)
        }
    }

    impl<F: Fn(&Inputs) -> io::Result<()>> FakeLibrary<F> {
        fn writes(&self) -> usize {
            self.written.lock().unwrap().len()
        }

        fn last(&self) -> Inputs {
            self.written.lock().unwrap().last().cloned().unwrap()
        }
    }

    fn quick() -> Follower {
        Follower::with_waits(Duration::ZERO, Duration::from_secs(3600))
    }

    #[test]
    fn a_failed_write_is_tried_again() {
        let follower = quick();
        let fake = Fake::new();
        let fail = Cell::new(true);
        let write = library(|_| {
            if fail.get() {
                Err(io::Error::other("no database"))
            } else {
                Ok(())
            }
        });
        assert!(follower.round(&write, &fake));
        fail.set(false);
        assert!(!follower.round(&write, &fake));
        assert_eq!(write.writes(), 2);
        // A change's own write asks for another only when it failed.
        follower.copy_written(&Ok(()));
        assert!(!follower.round(&write, &fake));
        assert_eq!(write.writes(), 2);
        follower.copy_written(&Err(io::Error::other("disk full")));
        assert!(!follower.round(&write, &fake));
        assert_eq!(write.writes(), 3);
    }

    #[test]
    fn the_copy_follows_max_temp_once_moonraker_gives_it() {
        let follower = quick();
        let fake = Fake::new();
        *fake.max_temp.lock().unwrap() = Err("Connection refused".into());
        let write = library(|_| Ok(()));
        // Unknown at start: the copy is written unfiltered, so the VO screen has a list.
        follower.round(&write, &fake);
        assert_eq!(write.last().max_temp, None);
        // Asked again each round until known, then the copy is filtered.
        *fake.max_temp.lock().unwrap() = Ok(315.0);
        follower.round(&write, &fake);
        assert_eq!((write.writes(), write.last().max_temp), (2, Some(315.0)));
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
        let follower = Follower::with_waits(Duration::ZERO, Duration::from_millis(30));
        let fake = Fake::new();
        *fake.max_temp.lock().unwrap() = Ok(315.0);
        let write = library(|_| Ok(()));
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
        let follower = Follower::with_waits(Duration::ZERO, Duration::ZERO);
        let fake = Fake::new();
        let reads = || *fake.settings_reads.lock().unwrap();
        let write = library(|_| Ok(()));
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
        let fake = Fake::new();
        let write = library(|_| Ok(()));
        follower.round(&write, &fake);
        assert!(write.last().held.is_empty());
        write.held.lock().unwrap().insert("QFG05".into());
        follower.round(&write, &fake);
        assert_eq!(write.writes(), 2);
        assert!(write.last().held.contains("QFG05"));
        // Unchanged slots write nothing.
        follower.round(&write, &fake);
        assert_eq!(write.writes(), 2);
    }

    #[test]
    fn the_copy_is_replaced_whole_and_only_when_it_changed() {
        let dir = super::super::library::tests::temp("copy");
        let path = dir.join("qidi-filaments.json");
        write_copy(&path, "{}\n").unwrap();
        let first = fs::metadata(&path).unwrap().ino();
        write_copy(&path, "{}\n").unwrap();
        assert_eq!(fs::metadata(&path).unwrap().ino(), first);
        write_copy(&path, "{\"a\": {}}\n").unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), "{\"a\": {}}\n");
        assert!(!dir.join("qidi-filaments.json.tmp").exists());
    }
}
