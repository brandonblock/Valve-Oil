//! What the service starts and follows: Update now and Uninstall (a job, one at a time), the update check Check now
//! starts, and the Diagnostics check. Jobs and checks run in their own sessions with their records in
//! `~/.cache/valve-oil/status/`, so each outlives a restart of this service, which follows it again.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::jobs::{alive, boot_id, JobFiles};
use vo_common::root::AsRoot;
use vo_common::{clock, pytext};

use super::body::{self, blocker, BUNDLE, CHECK_RUNNING, INSTALLER_MISSING, RUN_IN_PROGRESS, STATUS_FILE};
use super::support;
use super::util::{
    cut, host, is_file, log, now, py_equals, py_int, read_json, record, same_text, text, unix_time, Object, MAX_BODY,
};
use super::Refusal;

pub const STATE_DIR: &str = "/home/qidi/.cache/valve-oil/status";
pub const PYTHON: &str = "/usr/bin/python3";
const LOG_LINES: usize = 200;
/// How long after a job succeeded its log still goes out with the status: the pages show a successful update for a day
/// at most, and a running or failed one until it is closed.
const LOG_KEPT_SECONDS: f64 = 25.0 * 3600.0;
/// installer/runtime/update_now.py: the run records this job's ID in the status file's run.
const JOB_ENV: &str = "VO_STATUS_JOB";
const CHECK_TIME_LIMIT: Duration = Duration::from_secs(300);
const CHECK_STOPPED: &str = "The check stopped before it finished.";
const CHECK_TIMED_OUT: &str = "The check didn't finish within 5 minutes and was stopped.";
const DIAGNOSTICS: &str = "/home/qidi/valve-oil/installer/runtime/diagnostics.py";
const DIAGNOSTICS_SINCE: [&str; 3] = ["all", "day", "start"];
const DIAGNOSTICS_TIME_LIMIT: u64 = 90;
const DIAGNOSTICS_GRACE: u64 = 60;
const MAX_DIAGNOSTICS_BYTES: usize = 2 * 1024 * 1024;
pub const LOGS: &str = "/home/qidi/printer_data/logs";

fn lock(mutex: &Mutex<()>) -> MutexGuard<'_, ()> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn state_dir() -> PathBuf {
    host(STATE_DIR)
}

fn host_text(path: &str) -> String {
    host(path).to_string_lossy().into_owned()
}

/// A random UUID's 32 hexadecimal digits, as Python's `uuid.uuid4().hex`.
pub fn uuid4() -> String {
    let mut bytes = [0u8; 16];
    let read = File::open("/dev/urandom").and_then(|mut random| io::Read::read_exact(&mut random, &mut bytes));
    if read.is_err() {
        let seed = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|elapsed| elapsed.as_nanos())
            .unwrap_or(0)
            ^ u128::from(std::process::id());
        bytes = seed.to_le_bytes();
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// `nice -n 19` and `ionice -c 3`, as far as the printer has them on its PATH, for a check that runs at the lowest
/// CPU and disk priority.
pub(super) fn low_priority() -> Vec<String> {
    let mut command = Vec::new();
    if on_path("nice") {
        command.extend(["nice", "-n", "19"].map(String::from));
    }
    if on_path("ionice") {
        command.extend(["ionice", "-c", "3"].map(String::from));
    }
    command
}

/// Whether `name` is an executable file on PATH, as Python's `shutil.which` finds it.
fn on_path(name: &str) -> bool {
    use std::os::unix::fs::PermissionsExt;
    let path = std::env::var_os("PATH").unwrap_or_else(|| "/usr/bin:/bin".into());
    std::env::split_paths(&path).any(|dir| {
        let candidate = dir.join(name);
        fs::metadata(&candidate).is_ok_and(|info| info.is_file() && info.permissions().mode() & 0o111 != 0)
    })
}

/// Whether a record was made in this boot: its boot ID, or for a job an earlier release of this service recorded
/// without one, its start against the boot's.
fn this_boot(record: &Object) -> bool {
    if record.contains_key("boot_id") {
        return same_text(record.get("boot_id"), boot_id().as_deref());
    }
    let started = record.get("started_at").and_then(Value::as_str).and_then(parse_utc);
    let uptime = fs::read_to_string(host("/proc/uptime")).ok().and_then(|text| {
        text.split_whitespace()
            .next()
            .and_then(|first| first.parse::<f64>().ok())
    });
    match (started, uptime) {
        (Some(started), Some(uptime)) => started as f64 >= unix_time() - uptime,
        _ => true,
    }
}

/// `%Y-%m-%dT%H:%M:%SZ` in UTC as seconds since 1970.
fn parse_utc(text: &str) -> Option<i64> {
    let bytes = text.as_bytes();
    if bytes.len() != 20
        || bytes[4] != b'-'
        || bytes[7] != b'-'
        || bytes[10] != b'T'
        || bytes[13] != b':'
        || bytes[16] != b':'
        || bytes[19] != b'Z'
    {
        return None;
    }
    let number = |range: std::ops::Range<usize>| -> Option<i64> {
        let part = &text[range];
        part.bytes()
            .all(|byte| byte.is_ascii_digit())
            .then(|| part.parse().ok())
            .flatten()
    };
    let (year, month, day) = (number(0..4)?, number(5..7)?, number(8..10)?);
    let (hour, minute, second) = (number(11..13)?, number(14..16)?, number(17..19)?);
    let days_in_month = [
        31,
        if year % 4 == 0 && (year % 100 != 0 || year % 400 == 0) {
            29
        } else {
            28
        },
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    if !(1..=12).contains(&month)
        || day < 1
        || day > days_in_month[(month - 1) as usize]
        || hour > 23
        || minute > 59
        || second > 61
    {
        return None;
    }
    let y = if month <= 2 { year - 1 } else { year };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let doy = (153 * (if month > 2 { month - 3 } else { month + 9 }) + 2) / 5 + day - 1;
    let days = era * 146_097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719_468;
    Some(days * 86_400 + hour * 3600 + minute * 60 + second)
}

/// Write `record` through `<name>.tmp` and a rename, as Python's `json.dumps` writes it.
fn write_record(path: &Path, record: &Object) -> io::Result<()> {
    fs::create_dir_all(state_dir())?;
    vo_common::jobs::write_json(path, &Value::Object(record.clone()))
}

fn spawn_in_session(command: &mut Command) -> io::Result<Child> {
    // SAFETY: setsid(2) is async-signal-safe and touches no memory.
    unsafe {
        command.pre_exec(|| {
            if libc::setsid() < 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        });
    }
    command.spawn()
}

/// Stop a process this service started in its own session, and anything it started.
fn stop_process_group(pid: i64) {
    if pid <= 0 || pid > i64::from(libc::pid_t::MAX) {
        return;
    }
    for (signal, wait) in [(libc::SIGTERM, 10.0), (libc::SIGKILL, 0.0)] {
        // SAFETY: killpg(2) sends a signal to the session's process group, which this service started.
        if unsafe { libc::killpg(pid as libc::pid_t, signal) } != 0 {
            return;
        }
        let deadline = Instant::now() + clock::seconds(wait);
        while Instant::now() < deadline && alive(pid) {
            thread::sleep(clock::seconds(0.2));
        }
        if !alive(pid) {
            return;
        }
    }
}

// ---- Update now and Uninstall ----

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    UpdateNow,
    Uninstall,
    /// The VO screen started again after it fell back (installer/runtime/screen_switch.py).
    Screen,
    /// The USB installer started from the VO screen (installer/runtime/usb_start.py).
    UsbInstall,
}

impl Kind {
    fn of(record: &Object) -> Kind {
        match record.get("kind").and_then(Value::as_str) {
            Some("uninstall") => Kind::Uninstall,
            Some("screen") => Kind::Screen,
            Some("usb_install") => Kind::UsbInstall,
            _ => Kind::UpdateNow,
        }
    }

    fn id(self) -> &'static str {
        match self {
            Kind::UpdateNow => "update_now",
            Kind::Uninstall => "uninstall",
            Kind::Screen => "screen",
            Kind::UsbInstall => "usb_install",
        }
    }

    fn name(self) -> &'static str {
        match self {
            Kind::UpdateNow => "update now",
            Kind::Uninstall => "uninstall",
            Kind::Screen => "VO screen restart",
            Kind::UsbInstall => "USB installer",
        }
    }

    fn stopped(self) -> &'static str {
        match self {
            Kind::UpdateNow => "The update stopped before it finished.",
            Kind::Uninstall => "The uninstall stopped before it finished.",
            Kind::Screen => "The VO screen's restart stopped before it finished.",
            Kind::UsbInstall => "The USB installer stopped before it started.",
        }
    }
}

/// The installed bundle's update now, or its uninstall with every question answered (installer/runtime/cli.py):
/// `--yes` undoes the OS optimizations unless `--keep-system-optimizations` is added, and `--reboot-host` restarts the
/// printer at the end when undoing them needs it. KillMode=process keeps it running when it stops and removes this
/// service.
pub fn job_command(kind: Kind, keep_system_optimizations: bool) -> Vec<String> {
    let mut command = vec![host_text(PYTHON), "-I".into(), "-S".into(), host_text(body::BOOTSTRAP)];
    match kind {
        Kind::UpdateNow => command.extend(["update-now", "--plain"].map(String::from)),
        Kind::Screen => command.extend(["screen", "--plain"].map(String::from)),
        Kind::UsbInstall => command.extend(["usb-start", "--plain"].map(String::from)),
        Kind::Uninstall => {
            command.extend(["uninstall", "--yes", "--plain"].map(String::from));
            command.push(
                if keep_system_optimizations {
                    "--keep-system-optimizations"
                } else {
                    "--reboot-host"
                }
                .into(),
            );
        }
    }
    command
}

/// The installed bundle's start of the VO screen again, asked for from `source` (installer/runtime/screen_switch.py).
pub fn screen_command(source: &str) -> Vec<String> {
    let mut command = job_command(Kind::Screen, false);
    command.extend(["--source", source].map(String::from));
    command
}

/// The installed bundle's start of the drive's USB installer from `zip` in the drive's QD_Update folder
/// (installer/runtime/usb_start.py).
pub fn usb_install_command(zip: &str) -> Vec<String> {
    let mut command = job_command(Kind::UsbInstall, false);
    command.extend(["--drive", super::usb_drive::DRIVE, "--zip", zip].map(String::from));
    command
}

/// The update-now or uninstall run this service started last: one at a time, its output kept in `job.log`.
///
/// The job file outlives a reboot, so a job is running only while its process is, in the boot it started in: after a
/// power cut its process ID can belong to something else, which would leave the printer updating for good.
#[derive(Clone)]
pub struct Jobs {
    lock: Arc<Mutex<()>>,
    files: JobFiles,
    /// The log's last lines, with the identity of the log they were read from, so an unchanged log isn't read again.
    tail: Arc<Mutex<Option<KeptTail>>>,
}

/// A log file's identity and size: (device, inode, size, modification time in nanoseconds).
type LogKey = (u64, u64, u64, i64, i64);
type KeptTail = (LogKey, Vec<String>);
/// An answer, with the identity of the record it was made from.
type KeptAnswer = (Option<LogKey>, Arc<Vec<u8>>);

fn log_key(path: &Path) -> Option<LogKey> {
    use std::os::unix::fs::MetadataExt;
    let info = fs::metadata(path).ok()?;
    Some((info.dev(), info.ino(), info.len(), info.mtime(), info.mtime_nsec()))
}

/// Whether a job's log goes out with the status: always, except for a job that succeeded over [`LOG_KEPT_SECONDS`]
/// ago while the status file's run neither runs nor failed, which no page shows any more.
fn log_wanted(job: &Object, run: &Object, now: f64) -> bool {
    if job.get("state") != Some(&json!("succeeded")) {
        return true;
    }
    if matches!(
        run.get("state").and_then(Value::as_str),
        Some("running" | "failed" | "interrupted")
    ) {
        return true;
    }
    match job.get("finished_at").and_then(Value::as_str).and_then(parse_utc) {
        Some(finished) => now - finished as f64 <= LOG_KEPT_SECONDS,
        None => true,
    }
}

impl Jobs {
    pub fn new() -> io::Result<Jobs> {
        let jobs = Jobs {
            lock: Arc::new(Mutex::new(())),
            files: JobFiles::new(STATE_DIR),
            tail: Arc::new(Mutex::new(None)),
        };
        fs::create_dir_all(&jobs.files.dir)?;
        if let Some(job) = jobs
            .files
            .read()
            .filter(|job| job.get("state") == Some(&json!("running")))
        {
            let id = job["id"].clone();
            if this_boot(&job) {
                let pid = py_int(job.get("pid"));
                let watcher = jobs.clone();
                thread::spawn(move || {
                    // A run started before this service restarted isn't its child; poll until its process is gone.
                    while pid.is_some_and(alive) {
                        thread::sleep(clock::seconds(1.0));
                    }
                    watcher.finish(&id);
                });
            } else {
                jobs.finish(&id);
            }
        }
        Ok(jobs)
    }

    pub fn read(&self) -> Option<Object> {
        self.files.read()
    }

    /// The last job, as the status shows it; `run` is the status file's run, which names the job that started or
    /// continued it.
    pub fn shown(&self, job: Option<Object>, run: Option<&Value>) -> Option<Object> {
        let mut job = job?;
        let run = record(run);
        let names_this = run.get("job").is_some() && run.get("job") == job.get("id");
        if names_this && text(run.get("id")).is_some() && run.get("id") != job.get("run_id") {
            let _held = lock(&self.lock);
            job = self.files.read().unwrap_or(job);
            if job.get("id") == run.get("job") {
                job.insert("run_id".into(), run["id"].clone());
                let _ = self.files.write(&Value::Object(job.clone()));
            }
        }
        let lines = self.log_tail();
        let message = lines
            .iter()
            .rev()
            .find(|line| !pytext::strip(line).is_empty())
            .cloned()
            .unwrap_or_default();
        let mut out = Map::new();
        out.insert("id".into(), job.get("id").cloned().unwrap_or(Value::Null));
        out.insert("kind".into(), json!(Kind::of(&job).id()));
        out.insert("state".into(), job.get("state").cloned().unwrap_or(Value::Null));
        out.insert(
            "started_at".into(),
            job.get("started_at").cloned().unwrap_or(Value::Null),
        );
        out.insert(
            "finished_at".into(),
            job.get("finished_at").cloned().unwrap_or(Value::Null),
        );
        let log = if log_wanted(&job, run, unix_time()) {
            json!(lines)
        } else {
            json!([])
        };
        out.insert("log".into(), log);
        out.insert("message".into(), json!(message));
        out.insert("run_id".into(), json!(text(job.get("run_id"))));
        Some(out)
    }

    /// The log's last [`LOG_LINES`] lines, read again only when the log changed.
    fn log_tail(&self) -> Vec<String> {
        let key = log_key(&self.files.log);
        let mut kept = self.tail.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let (Some(key), Some((kept_key, lines))) = (key, kept.as_ref()) {
            if key == *kept_key {
                return lines.clone();
            }
        }
        let lines = self.files.log_tail(LOG_LINES);
        *kept = key.map(|key| (key, lines.clone()));
        lines
    }

    pub fn busy(&self) -> bool {
        Jobs::active(self.read().as_ref())
    }

    /// Whether `job` runs now.
    pub fn active(job: Option<&Object>) -> bool {
        job.is_some_and(|job| {
            job.get("state") == Some(&json!("running")) && this_boot(job) && py_int(job.get("pid")).is_some_and(alive)
        })
    }

    /// Start `command` as root through systemd-run, from its own session, so it outlives this request and a restart
    /// of this service; the shell only records its exit status.
    pub fn start(&self, status: &Value, kind: Kind, command: &[String]) -> Result<Object, Refusal> {
        let held = lock(&self.lock);
        if self.busy() || status["run"]["state"] == json!("running") {
            return Err(Refusal::conflict_plain(
                "An update is already running.",
                vec![blocker("run_in_progress", RUN_IN_PROGRESS)],
            ));
        }
        let id = uuid4();
        let bundle = host(BUNDLE);
        let started = fs::create_dir_all(&self.files.dir).and_then(|_| {
            let command = AsRoot::new()
                .cwd(&bundle.to_string_lossy())
                .env(JOB_ENV, &id)
                .env("PYTHONUNBUFFERED", "1")
                .command(command);
            self.files.start(
                &command,
                &bundle,
                "VO_STATUS_RC",
                &[(JOB_ENV, &id), ("PYTHONUNBUFFERED", "1")],
            )
        });
        let mut child = match started {
            Ok(child) => child,
            Err(error) => {
                let name = match kind {
                    Kind::UpdateNow => "Update now",
                    Kind::Uninstall => "Uninstall",
                    Kind::Screen => "The VO screen's restart",
                    Kind::UsbInstall => "The USB installer",
                };
                log(&format!("{name} failed to start: {error}"));
                return Err(Refusal::request(500, "Valve Oil's installer could not be started."));
            }
        };
        let mut job = Map::new();
        job.insert("id".into(), json!(id));
        job.insert("kind".into(), json!(kind.id()));
        job.insert("state".into(), json!("running"));
        job.insert("started_at".into(), json!(now()));
        job.insert("finished_at".into(), Value::Null);
        job.insert("pid".into(), json!(child.id()));
        job.insert("boot_id".into(), json!(boot_id()));
        job.insert("run_id".into(), Value::Null);
        if let Err(error) = self.files.write(&Value::Object(job)) {
            log(&format!("Couldn't record the job: {error}"));
        }
        let waiter = self.clone();
        let job_id = json!(id);
        thread::spawn(move || {
            let _ = child.wait();
            waiter.finish(&job_id);
        });
        log(&format!("Started {}", kind.name()));
        drop(held);
        Ok(self.shown(self.read(), None).unwrap_or_default())
    }

    fn finish(&self, id: &Value) {
        let _held = lock(&self.lock);
        let Some(mut job) = self.files.read().filter(|job| job.get("id") == Some(id)) else {
            return;
        };
        let code = self.files.exit_status();
        job.insert(
            "state".into(),
            json!(if code == Some(0) { "succeeded" } else { "failed" }),
        );
        job.insert("finished_at".into(), json!(now()));
        let kind = Kind::of(&job);
        if code.is_none() {
            let appended = OpenOptions::new()
                .append(true)
                .create(true)
                .open(&self.files.log)
                .and_then(|mut output| output.write_all(format!("{}\n", kind.stopped()).as_bytes()));
            if let Err(error) = appended {
                log(&format!("Couldn't add to the job's log: {error}"));
            }
        }
        if let Err(error) = self.files.write(&Value::Object(job.clone())) {
            log(&format!("Couldn't record the job: {error}"));
        }
        let state = job["state"].as_str().unwrap_or("");
        log(&format!("Finished {}: {state}", kind.name()));
    }
}

// ---- Check now ----

/// The update check Check now started last: one at a time, its output kept in `check.log`.
///
/// It runs in its own session, as a job does, so it outlives a restart of this service, which follows it again. It is
/// done once it published what it found, which the status file's check then holds; otherwise it failed, with its own
/// last line as the reason, such as another installer run holding the lock.
#[derive(Clone)]
pub struct CheckNow {
    lock: Arc<Mutex<()>>,
}

fn check_file() -> PathBuf {
    state_dir().join("check.json")
}

fn check_log() -> PathBuf {
    state_dir().join("check.log")
}

/// When the status file's check was published.
fn published_check() -> Option<String> {
    let data = read_json(STATUS_FILE, super::util::MAX_STATUS_BYTES)?;
    text(record(data.get("check")).get("at"))
}

impl CheckNow {
    pub fn new() -> io::Result<CheckNow> {
        let checks = CheckNow {
            lock: Arc::new(Mutex::new(())),
        };
        fs::create_dir_all(state_dir())?;
        let check = checks.read();
        if check.get("state") == Some(&json!("running")) {
            let id = check["id"].clone();
            if Self::alive(&check) {
                let pid = py_int(check.get("pid")).unwrap_or(0);
                let started = match check.get("started") {
                    Some(Value::Bool(flag)) => Some(f64::from(u8::from(*flag))),
                    Some(value) => value.as_f64(),
                    None => None,
                };
                let watcher = checks.clone();
                thread::spawn(move || watcher.watch(&id, pid, started));
            } else {
                // It ended while this service was away, or the printer restarted under it: done if it published.
                checks.finish(&id, None);
            }
        }
        Ok(checks)
    }

    pub fn read(&self) -> Object {
        match vo_common::jobs::read_json(&check_file(), MAX_BODY * 4) {
            Some(Value::Object(check)) if check.get("id").is_some_and(Value::is_string) => check,
            _ => Object::new(),
        }
    }

    fn alive(check: &Object) -> bool {
        same_text(check.get("boot_id"), boot_id().as_deref()) && py_int(check.get("pid")).is_some_and(alive)
    }

    /// `check` as the status shows it.
    pub fn shown(check: &Object) -> Option<Object> {
        if check.is_empty() {
            return None;
        }
        let mut state = check.get("state").cloned().unwrap_or(Value::Null);
        if state == json!("running") && !Self::alive(check) {
            state = json!("failed");
        }
        let mut out = Map::new();
        out.insert("state".into(), state);
        out.insert("started_at".into(), json!(text(check.get("started_at"))));
        out.insert("finished_at".into(), json!(text(check.get("finished_at"))));
        out.insert("error".into(), json!(text(check.get("error"))));
        Some(out)
    }

    /// Whether `check` runs now.
    pub fn active(check: &Object) -> bool {
        check.get("state") == Some(&json!("running")) && Self::alive(check)
    }

    pub fn start(&self, blocked: Vec<Value>) -> Result<Option<Object>, Refusal> {
        {
            let _held = lock(&self.lock);
            let blocked = if CheckNow::active(&self.read()) {
                vec![blocker("check_running", CHECK_RUNNING)]
            } else {
                blocked
            };
            if !blocked.is_empty() {
                return Err(Refusal::conflict("The update check can't start", blocked));
            }
            let id = uuid4();
            let child = fs::create_dir_all(state_dir()).and_then(|_| {
                let output = File::create(check_log())?;
                let mut argv = low_priority();
                argv.extend([host_text(PYTHON), "-I".into(), "-S".into(), host_text(body::BOOTSTRAP)]);
                argv.extend(["auto-update", "--run", "--check-only", "--plain"].map(String::from));
                let mut command = Command::new(&argv[0]);
                command
                    .args(&argv[1..])
                    .current_dir(host(BUNDLE))
                    .stdin(Stdio::null())
                    .stdout(output.try_clone()?)
                    .stderr(output)
                    .env("PYTHONUNBUFFERED", "1");
                spawn_in_session(&mut command)
            });
            let child = match child {
                Ok(child) => child,
                Err(error) => {
                    log(&format!("Update check failed to start: {error}"));
                    return Err(Refusal::request(500, "The update check could not be started."));
                }
            };
            let mut check = Map::new();
            check.insert("id".into(), json!(id));
            check.insert("state".into(), json!("running"));
            check.insert("started_at".into(), json!(now()));
            check.insert("started".into(), json!(unix_time()));
            check.insert("finished_at".into(), Value::Null);
            check.insert("error".into(), Value::Null);
            check.insert("pid".into(), json!(child.id()));
            check.insert("boot_id".into(), json!(boot_id()));
            check.insert("previous".into(), json!(published_check()));
            if let Err(error) = write_record(&check_file(), &check) {
                log(&format!("Couldn't record the update check: {error}"));
            }
            let waiter = self.clone();
            let check_id = json!(id);
            thread::spawn(move || waiter.wait(&check_id, child));
            log("Started an update check");
        }
        Ok(CheckNow::shown(&self.read()))
    }

    fn wait(&self, id: &Value, mut child: Child) {
        let pid = i64::from(child.id());
        let (sender, receiver) = mpsc::channel();
        thread::spawn(move || {
            let _ = sender.send(child.wait());
        });
        if receiver.recv_timeout(CHECK_TIME_LIMIT).is_ok() {
            self.finish(id, None);
            return;
        }
        stop_process_group(pid);
        let _ = receiver.recv();
        self.finish(id, Some(CHECK_TIMED_OUT));
    }

    fn watch(&self, id: &Value, pid: i64, started: Option<f64>) {
        // A check started before this service restarted isn't its child; poll until its process is gone.
        while alive(pid) {
            if started.is_some_and(|started| unix_time() - started > CHECK_TIME_LIMIT.as_secs_f64()) {
                stop_process_group(pid);
                self.finish(id, Some(CHECK_TIMED_OUT));
                return;
            }
            thread::sleep(clock::seconds(1.0));
        }
        self.finish(id, None);
    }

    fn finish(&self, id: &Value, reason: Option<&str>) {
        let _held = lock(&self.lock);
        let mut check = self.read();
        if check.get("id") != Some(id) || check.get("state") != Some(&json!("running")) {
            return;
        }
        // Timestamps are to the second, so a check published in the second this one started is told apart by being
        // another than the one there then.
        let published = published_check();
        let previous = check.get("previous").cloned().unwrap_or(Value::Null);
        let done = reason.is_none()
            && published.as_ref().is_some_and(|published| {
                json!(published) != previous
                    && check
                        .get("started_at")
                        .and_then(Value::as_str)
                        .is_some_and(|started| published.as_str() >= started)
            });
        let last = vo_common::jobs::tail(&check_log(), LOG_LINES)
            .iter()
            .rev()
            .map(|line| pytext::strip(line).to_string())
            .find(|line| !line.is_empty())
            .unwrap_or_default();
        check.insert("state".into(), json!(if done { "done" } else { "failed" }));
        check.insert("finished_at".into(), json!(now()));
        let error = if done {
            None
        } else {
            Some(
                reason
                    .map(str::to_string)
                    .or_else(|| (!last.is_empty()).then(|| cut(&last, super::util::MAX_TEXT)))
                    .unwrap_or_else(|| CHECK_STOPPED.to_string()),
            )
        };
        check.insert("error".into(), json!(error));
        if let Err(error) = write_record(&check_file(), &check) {
            log(&format!("Couldn't record the update check: {error}"));
        }
        log(&format!(
            "Finished an update check: {}",
            check["state"].as_str().unwrap_or("")
        ));
    }
}

// ---- Diagnostics ----

/// The Diagnostics check this service ran last: one at a time, its result kept in `diagnostics.json` and its report,
/// which the support bundle carries, in `diagnostics.txt`.
///
/// The check: `{state: "idle" | "running" | "done" | "failed", since, started_at, finished_at, error, result, report}`.
/// result is diagnostics.py's (its schema 1), report the text to attach to an issue, with the printer details first.
#[derive(Clone)]
pub struct Diagnostics {
    lock: Arc<Mutex<()>>,
    /// The last `GET api/diagnostics` answer, with the identity of the record it was made from: the record holds the
    /// whole report, up to 2 MB, and stays the same between checks.
    answer: Arc<Mutex<Option<KeptAnswer>>>,
}

fn diagnostics_file() -> PathBuf {
    state_dir().join("diagnostics.json")
}

pub fn diagnostics_report() -> PathBuf {
    state_dir().join("diagnostics.txt")
}

impl Diagnostics {
    pub fn new() -> Diagnostics {
        let diagnostics = Diagnostics {
            lock: Arc::new(Mutex::new(())),
            answer: Arc::new(Mutex::new(None)),
        };
        let mut check = diagnostics.read();
        if check.get("state") == Some(&json!("running")) {
            // This service restarted during a check, which stopped with it.
            check.insert("state".into(), json!("failed"));
            check.insert("finished_at".into(), json!(now()));
            check.insert("error".into(), json!("The check was interrupted."));
            let _ = write_record(&diagnostics_file(), &check);
        }
        diagnostics
    }

    fn read(&self) -> Object {
        match vo_common::jobs::read_json(&diagnostics_file(), (MAX_DIAGNOSTICS_BYTES + 65536) as u64) {
            Some(Value::Object(check))
                if matches!(
                    check.get("state").and_then(Value::as_str),
                    Some("running" | "done" | "failed")
                ) =>
            {
                check
            }
            _ => Object::new(),
        }
    }

    pub fn current(&self) -> Value {
        let check = self.read();
        if check.is_empty() {
            return idle();
        }
        Value::Object(check)
    }

    /// [`Self::current`] as the JSON `GET api/diagnostics` sends, made again only when the record changed.
    pub fn current_json(&self) -> Arc<Vec<u8>> {
        let key = log_key(&diagnostics_file());
        let mut answer = self.answer.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some((kept, body)) = answer.as_ref() {
            if key.is_some() && *kept == key {
                return Arc::clone(body);
            }
        }
        let body = Arc::new(vo_common::pyjson::dumps(&self.current()).into_bytes());
        *answer = Some((key, Arc::clone(&body)));
        body
    }

    pub fn start(&self, since: &Value, status: Value) -> Result<Value, Refusal> {
        let since = match since.as_str() {
            Some(since) if DIAGNOSTICS_SINCE.contains(&since) => since.to_string(),
            _ => {
                return Err(Refusal::request(
                    400,
                    "Expected {\"since\": \"all\"}, \"day\", or \"start\".",
                ))
            }
        };
        if !is_file(DIAGNOSTICS) {
            return Err(Refusal::request(409, &format!("{INSTALLER_MISSING}.")));
        }
        let check = {
            let _held = lock(&self.lock);
            if self.read().get("state") == Some(&json!("running")) {
                return Err(Refusal::request(409, "A check is already running."));
            }
            let mut check = idle();
            check["state"] = json!("running");
            check["since"] = json!(since);
            check["started_at"] = json!(now());
            if let Value::Object(map) = &check {
                let _ = write_record(&diagnostics_file(), map);
            }
            check
        };
        let runner = self.clone();
        let since_text = since.clone();
        thread::spawn(move || runner.run(&since_text, status));
        log(&format!("Started a Diagnostics check ({since})"));
        Ok(check)
    }

    fn run(&self, since: &str, status: Value) {
        let mut check = self.read();
        let installed = status["release"]["installed"].as_str().map(str::to_string);
        let outcome = run_diagnostics(since, installed.as_deref()).and_then(|mut result| {
            let report = format!(
                "Printer details:\n{}\n\n{}",
                support::printer_details(&status, body::firmware_manifest().as_ref()),
                result
                    .shift_remove("report")
                    .and_then(|report| report.as_str().map(str::to_string))
                    .unwrap_or_default()
            );
            let findings = result.get("findings").and_then(Value::as_array).map(Vec::len);
            check.insert("state".into(), json!("done"));
            check.insert("result".into(), Value::Object(result));
            check.insert("report".into(), json!(report));
            vo_common::files::replace(&diagnostics_report(), report.as_bytes(), 0o644)
                .map_err(|error| super::util::os_error_text(&error))?;
            match findings {
                Some(count) => log(&format!("Diagnostics check found {count} signatures")),
                None => return Err("'findings'".to_string()),
            }
            Ok(())
        });
        if let Err(reason) = outcome {
            log(&format!("Diagnostics check failed: {reason}"));
            let reason = text(Some(&json!(reason)));
            check.insert("state".into(), json!("failed"));
            check.insert(
                "error".into(),
                json!(match reason {
                    Some(reason) => format!("The check could not be run: {reason}"),
                    None => "The check could not be run.".to_string(),
                }),
            );
        }
        check.insert("finished_at".into(), json!(now()));
        let _held = lock(&self.lock);
        let _ = write_record(&diagnostics_file(), &check);
    }
}

fn idle() -> Value {
    json!({"state": "idle", "since": null, "started_at": null, "finished_at": null, "error": null, "result": null,
           "report": null})
}

/// Run the bundle's checker on the printer's logs at the lowest CPU and disk priority, returning its result with its
/// report; Err with why, as Python's exception said it.
fn run_diagnostics(since: &str, installed: Option<&str>) -> Result<Object, String> {
    let mut argv = low_priority();
    argv.extend([host_text(PYTHON), "-I".into(), host_text(DIAGNOSTICS)]);
    argv.extend(["--json", "--report", "--since", since, "--time-limit"].map(String::from));
    argv.push(DIAGNOSTICS_TIME_LIMIT.to_string());
    if let Some(installed) = installed.filter(|installed| support::plain(installed)) {
        argv.extend(["--installed".to_string(), installed.to_string()]);
    }
    argv.push(host_text(LOGS));
    let args: Vec<&str> = argv[1..].iter().map(String::as_str).collect();
    let limit = Duration::from_secs(DIAGNOSTICS_TIME_LIMIT + DIAGNOSTICS_GRACE);
    let done = vo_common::command::run_in(Path::new(&argv[0]), &args, Some(&host(BUNDLE)), None, limit)
        .map_err(|error| super::util::os_error_text(&error))?;
    if done.timed_out {
        let listed: Vec<String> = argv.iter().map(|part| super::util::py_repr(part)).collect();
        return Err(format!(
            "Command '[{}]' timed out after {} seconds",
            listed.join(", "),
            limit.as_secs()
        ));
    }
    if done.status != Some(0) || done.stdout.len() > MAX_DIAGNOSTICS_BYTES {
        let stderr = pytext::strip(&done.stderr).to_string();
        return Err(pytext::splitlines(&stderr)
            .last()
            .map_or("the checker failed".to_string(), |line| line.to_string()));
    }
    let result: Value = serde_json::from_str(&done.stdout).map_err(|error| {
        if pytext::strip(&done.stdout).is_empty() {
            "Expecting value: line 1 column 1 (char 0)".to_string()
        } else {
            error.to_string()
        }
    })?;
    match result {
        Value::Object(result)
            if py_equals(result.get("schema"), 1) && result.get("report").is_some_and(Value::is_string) =>
        {
            Ok(result)
        }
        _ => Err("the checker's result wasn't one this service reads".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times_read_back_as_written() {
        assert_eq!(parse_utc("2026-11-23T08:00:00Z"), Some(1_795_420_800 - 28_800 + 28_800));
        assert_eq!(parse_utc(&vo_common::jobs::utc(1_796_558_400)), Some(1_796_558_400));
        assert_eq!(parse_utc("None"), None);
        assert_eq!(parse_utc("2026-02-30T08:00:00Z"), None);
    }

    #[test]
    fn ids_are_uuid4_hex() {
        let id = uuid4();
        assert_eq!(id.len(), 32);
        assert!(id
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase()));
        assert_eq!(&id[12..13], "4");
        assert_ne!(uuid4(), id);
    }

    #[test]
    fn commands_are_the_bundles() {
        let update = job_command(Kind::UpdateNow, false);
        assert_eq!(
            update[1..],
            [
                "-I",
                "-S",
                "/home/qidi/valve-oil/installer/runtime/bootstrap.py",
                "update-now",
                "--plain"
            ]
        );
        assert_eq!(update[0], "/usr/bin/python3");
        assert_eq!(
            job_command(Kind::Uninstall, true).last().unwrap(),
            "--keep-system-optimizations"
        );
        assert_eq!(job_command(Kind::Uninstall, false).last().unwrap(), "--reboot-host");
    }
}
