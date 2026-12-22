//! Add-on changes, one at a time: `addons.sh <action> <add-on> --plain --yes` run as root through systemd-run, with its
//! record in `~/.cache/valve-oil/addons/job.json`, its output in `job.log`, and its exit status in `job.rc`.
//!
//! A job runs in its own session, so it outlives a restart of this service; a service that finds a running job it
//! didn't start watches its process until it is gone.

use std::fs::{self, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::io::AsRawFd;
use std::sync::{Arc, Mutex, MutexGuard, TryLockError};
use std::thread;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Map, Value};
use vo_common::jobs::{alive, JobFiles};
use vo_common::root::AsRoot;
use vo_common::{clock, paths};

use super::catalog::Catalog;
use super::{log, spoolman, Refusal, ADDONS_SH, BUNDLE};

const STATE_DIR: &str = "/home/qidi/.cache/valve-oil/addons";
const INSTALLER_LOCK: &str = "/home/qidi/printer_data/.vo_installer.lock";
const LOG_LINES: usize = 200;
const RUNNING: &str = "Another add-on change is still running.";
const STOPPED: &str = "The add-on change stopped before it finished.\n";

pub struct Jobs {
    lock: Arc<Mutex<()>>,
    files: JobFiles,
    catalog: Arc<Catalog>,
}

impl Jobs {
    pub fn new(catalog: Arc<Catalog>) -> io::Result<Jobs> {
        let files = JobFiles::new(STATE_DIR);
        fs::create_dir_all(&files.dir)?;
        let jobs = Jobs {
            lock: Arc::new(Mutex::new(())),
            files,
            catalog,
        };
        if let Some(job) = jobs.read().filter(running) {
            // A job started before this service restarted isn't its child; poll until its process is gone.
            let id = job.get("id").cloned().unwrap_or(Value::Null);
            let pid = job.get("pid").and_then(Value::as_i64).unwrap_or(0);
            let watcher = jobs.handle();
            thread::spawn(move || {
                while pid != 0 && alive(pid) {
                    thread::sleep(clock::seconds(1.0));
                }
                watcher.finish(&id);
            });
        }
        Ok(jobs)
    }

    fn handle(&self) -> Finisher {
        Finisher {
            lock: Arc::clone(&self.lock),
            files: self.files.clone(),
            catalog: Arc::clone(&self.catalog),
        }
    }

    fn read(&self) -> Option<Map<String, Value>> {
        read(&self.files)
    }

    /// The job as the page shows it: its record without its process, with the last lines of its output and the last
    /// line that isn't blank.
    pub fn current(&self) -> Option<Map<String, Value>> {
        let mut job = self.read()?;
        let lines = self.files.log_tail(LOG_LINES);
        let message = lines
            .iter()
            .rev()
            .find(|line| !vo_common::pytext::strip(line).is_empty())
            .cloned();
        job.insert("log".into(), json!(lines));
        job.insert("message".into(), json!(message.unwrap_or_default()));
        job.shift_remove("pid");
        Some(job)
    }

    pub fn busy(&self) -> bool {
        self.read().as_ref().is_some_and(running)
    }

    pub fn start(&self, addon: &str, action: &str, options: &[String]) -> Result<Map<String, Value>, Refusal> {
        let _held = lock(&self.lock);
        if self.busy() {
            return Err(Refusal::conflict(RUNNING));
        }
        let id = uuid4();
        let bundle = paths::host(BUNDLE).to_string_lossy().into_owned();
        let addons_sh = paths::host(ADDONS_SH).to_string_lossy().into_owned();
        let mut command = vec![addons_sh, action.to_string(), addon.to_string()];
        command.extend(options.iter().cloned());
        command.extend(["--plain".to_string(), "--yes".to_string()]);
        let command = AsRoot::new()
            .env("PYTHONUNBUFFERED", "1")
            .cwd(&bundle)
            .command(&command);
        let here = std::env::current_dir().unwrap_or_else(|_| "/".into());
        let mut child = self
            .files
            .start(&command, &here, "VO_ADDONS_RC", &[("PYTHONUNBUFFERED", "1")])
            .map_err(|error| Refusal::status(500, &format!("Couldn't start the add-on change: {error}")))?;
        let job = json!({
            "id": id,
            "addon": addon,
            "action": action,
            "state": "running",
            "started": now(),
            "finished": null,
            "pid": child.id(),
        });
        if let Err(error) = self.files.write(&job) {
            log(&format!("Couldn't record the add-on change: {error}"));
        }
        let finisher = self.handle();
        let id = job["id"].clone();
        thread::spawn(move || {
            let _ = child.wait();
            finisher.finish(&id);
        });
        log(&format!("Started {action} {addon}"));
        Ok(self.current().unwrap_or_default())
    }

    /// Set Spoolman's address. The check of the address runs before the locks, which keep add-on changes and installer
    /// runs from starting, so a slow Spoolman doesn't hold them.
    pub fn configure_spoolman(&self, body: &Map<String, Value>) -> Result<Value, Refusal> {
        let (server, previous) = spoolman::check_request(body)?;
        let _held = match self.lock.try_lock() {
            Ok(held) => held,
            Err(TryLockError::Poisoned(poisoned)) => poisoned.into_inner(),
            Err(TryLockError::WouldBlock) => return Err(Refusal::conflict(RUNNING)),
        };
        if self.busy() {
            return Err(Refusal::conflict(RUNNING));
        }
        let unavailable = || Refusal::status(503, "Couldn't lock Valve Oil's configuration.");
        let lock = OpenOptions::new()
            .append(true)
            .create(true)
            .open(paths::host(INSTALLER_LOCK))
            .map_err(|_| unavailable())?;
        // SAFETY: flock(2) on the open file's descriptor, which lives until the end of this function.
        if unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
            return Err(
                if io::Error::last_os_error().raw_os_error() == Some(libc::EWOULDBLOCK) {
                    Refusal::conflict("Valve Oil is busy. Wait until it finishes before configuring Spoolman.")
                } else {
                    unavailable()
                },
            );
        }
        spoolman::apply(&server, previous.as_deref())
    }
}

/// What finishes a job when its process ends, from the thread that waited for it.
struct Finisher {
    lock: Arc<Mutex<()>>,
    files: JobFiles,
    catalog: Arc<Catalog>,
}

impl Finisher {
    fn finish(&self, id: &Value) {
        let _held = lock(&self.lock);
        let Some(mut job) = read(&self.files).filter(|job| job.get("id") == Some(id)) else {
            return;
        };
        let code = self.files.exit_status();
        job.insert(
            "state".into(),
            json!(if code == Some(0) { "succeeded" } else { "failed" }),
        );
        job.insert("finished".into(), json!(now()));
        if code.is_none() {
            let appended = OpenOptions::new()
                .append(true)
                .create(true)
                .open(&self.files.log)
                .and_then(|mut output| output.write_all(STOPPED.as_bytes()));
            if let Err(error) = appended {
                log(&format!("Couldn't add to the add-on change's log: {error}"));
            }
        }
        self.catalog.reload(true);
        super::remote::forget();
        if let Err(error) = self.files.write(&Value::Object(job.clone())) {
            log(&format!("Couldn't record the add-on change: {error}"));
        }
        let field = |name: &str| job.get(name).and_then(Value::as_str).unwrap_or("").to_string();
        log(&format!(
            "Finished {} {}: {}",
            field("action"),
            field("addon"),
            field("state")
        ));
    }
}

/// Whether a job's record says it still runs.
pub fn running(job: &Map<String, Value>) -> bool {
    job.get("state") == Some(&json!("running"))
}

/// The job record when it is a JSON object.
fn read(files: &JobFiles) -> Option<Map<String, Value>> {
    match serde_json::from_slice(&fs::read(&files.record).ok()?).ok()? {
        Value::Object(job) => Some(job),
        _ => None,
    }
}

fn lock(mutex: &Mutex<()>) -> MutexGuard<'_, ()> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Seconds since 1970, as Python's `time.time()`.
fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs_f64())
        .unwrap_or(0.0)
}

/// A random UUID as `uuid.uuid4().hex` writes it.
fn uuid4() -> String {
    let mut bytes = [0u8; 16];
    if fs::File::open("/dev/urandom")
        .and_then(|mut random| random.read_exact(&mut bytes))
        .is_err()
    {
        // Never on the printer; a clock-based ID still tells jobs apart.
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|elapsed| elapsed.as_nanos())
            .unwrap_or(0);
        bytes = (nanos ^ (u128::from(std::process::id()) << 64)).to_le_bytes();
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_are_version_4_uuids() {
        let id = uuid4();
        assert_eq!(id.len(), 32);
        assert_eq!(&id[12..13], "4");
        assert!(matches!(&id[16..17], "8" | "9" | "a" | "b"));
        assert_ne!(id, uuid4());
    }
}
