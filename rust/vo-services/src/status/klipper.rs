//! Which Klipper runs, QIDI's (~/klipper) or Valve Oil's (~/vo-klipper), and switching between them. The launcher in
//! front of klipper.service starts the Klipper the choice file names, records each start in its status file, and waits
//! for the ready acknowledgement Valve Oil's Klipper extra (vo_klipper) writes. Klipper's `VO_KLIPPER USE=` command
//! (installer/klipper/extras/klipper_switch.py) switches through POST api/klipper too.

use std::fs;
use std::hash::{DefaultHasher, Hash, Hasher};
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::{clock, command};
use vo_moonraker::http::Error;

use super::body::{self, blocker, FIRMWARE_UPDATE_RECORD, STATUS_FILE};
use super::jobs::Jobs;
use super::live::{self, ensure_no_print, installer_lock_held, moonraker, Live};
use super::util::{
    exists, host, is_file, log, read_json, record, remove, replace_file, text, Object, MAX_BODY, MAX_STATUS_BYTES,
};
use super::Refusal;

pub const CHOICE_FILE: &str = "/home/qidi/printer_data/.vo_klipper.json";
pub const STATUS_FILE_KLIPPER: &str = "/home/qidi/printer_data/.vo_klipper_status.json";
const READY_FILE: &str = "/home/qidi/printer_data/.vo_klipper_ready.json";
const LAUNCHER: &str = "/usr/local/lib/vo_klipper_launch.py";
const KLIPPER_PYTHON: &str = "/home/qidi/klippy-env/bin/python";
/// installer/runtime/klipper_tree.py TREE_ROOT.
const TREE: &str = "/home/qidi/vo-klipper";
/// What the launcher's `--check` reads besides the files above (installer/system/vo_klipper_launch.py DEFAULTS and
/// its file names). Keep [`fingerprint`] in step with `decide` there.
const MARKER: &str = "/home/qidi/vo-klipper/.vo-klipper.json";
const CHELPER: &str = "/home/qidi/vo-klipper/klippy/chelper";
const QIDI_KLIPPY: &str = "/home/qidi/klipper/klippy";
const INSTALLER_HOLD: &str = "/home/qidi/printer_data/.vo_klipper_hold.json";
const DROPIN: &str = "/etc/systemd/system/klipper.service.d/vo-klipper.conf";
const MAX_MARKER_BYTES: u64 = 4 << 20;
pub const CHOICES: [&str; 2] = ["valve_oil", "qidi"];
pub const SOURCES: [&str; 2] = ["ui", "console"];
const CHECK_CACHE_SECONDS: f64 = 60.0;
const CHECK_TIMEOUT: Duration = Duration::from_secs(15);
/// The answer to POST api/klipper goes out before Klipper restarts, so a console command that asked hears it.
const RESTART_DELAY: f64 = 1.0;
const NOT_INSTALLED: &str = "not installed";

fn switch_message(code: &str) -> &'static str {
    match code {
        "printing" => "a print is running or paused",
        "printer_state_unknown" => "Moonraker didn't answer, so whether a print is running isn't known",
        "run_in_progress" => "a Valve Oil update is running",
        "installer_busy" => "another installer run is in progress",
        "firmware_update_pending" => body::FIRMWARE_UPDATE_PENDING,
        _ => "Valve Oil's Klipper isn't available",
    }
}

/// The launcher's `--check`, kept until a file it reads changes or its cache runs out.
#[derive(Clone, Debug, PartialEq)]
pub struct Check {
    available: bool,
    unavailable_reason: Option<String>,
    reason: Option<String>,
    version: Option<String>,
}

type StatKey = Option<(i64, i64, u64, u64)>;

struct CheckCache {
    key: Vec<StatKey>,
    until: Option<Instant>,
    value: Option<Check>,
    /// The fingerprint of what the check read when it last answered ([`fingerprint`]); None when it didn't answer.
    fingerprint: Option<u64>,
    /// The marker's stat and the files it lists, read again when the marker changes.
    marker: Option<(FileKey, Vec<String>)>,
}

static CHECK_CACHE: Mutex<CheckCache> = Mutex::new(CheckCache {
    key: Vec::new(),
    until: None,
    value: None,
    fingerprint: None,
    marker: None,
});

/// The restart a switch asked for: running is reported as unknown until Moonraker has restarted Klipper, as the Klipper
/// it reports before then is the one being replaced.
struct Restart {
    error: Option<String>,
    restarting: bool,
}

static RESTART: Mutex<Restart> = Mutex::new(Restart {
    error: None,
    restarting: false,
});

fn restart_state() -> std::sync::MutexGuard<'static, Restart> {
    RESTART.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// The Klipper the operator chose; QIDI's when nothing readable says otherwise.
fn choice() -> &'static str {
    match read_json(CHOICE_FILE, MAX_BODY) {
        Some(Value::Object(data)) if data.get("use") == Some(&json!("valve_oil")) => "valve_oil",
        _ => "qidi",
    }
}

/// Write the choice file whole, flushed, so a power cut leaves the old choice or the new one.
fn save_choice(choice: &str, source: &str) -> std::io::Result<()> {
    let mut saved = Map::new();
    saved.insert("changed_at".into(), json!(super::util::now()));
    saved.insert("source".into(), json!(source));
    saved.insert("use".into(), json!(choice));
    let text = vo_common::pyjson::dumps(&Value::Object(saved)) + "\n";
    replace_file(&host(CHOICE_FILE), &text, 0o644, true)
}

fn stat_key(path: &str) -> StatKey {
    let info = fs::metadata(host(path)).ok()?;
    Some((info.mtime(), info.mtime_nsec(), info.size(), info.ino()))
}

fn run_check() -> Option<Object> {
    let launcher = host(LAUNCHER).to_string_lossy().into_owned();
    let output = command::run(
        &host(KLIPPER_PYTHON),
        &["-I", "-S", &launcher, "--check"],
        CHECK_TIMEOUT,
    )
    .ok()?;
    match serde_json::from_str::<Value>(&output.stdout) {
        Ok(Value::Object(data)) if output.success() => Some(data),
        _ => None,
    }
}

/// `{available, unavailable_reason, reason, version}` from the launcher's check, kept until a file it reads changes or
/// its cache runs out, as each check starts a Python. When the cache runs out, the check runs again only if
/// [`fingerprint`] of what it reads has changed since its last answer, so an unchanged printer starts no Python.
pub fn check() -> Check {
    checked(false)
}

/// As [`check`], with the files the check reads looked at now rather than when the cache runs out.
fn check_now() -> Check {
    checked(true)
}

fn checked(now_fresh: bool) -> Check {
    if !is_file(LAUNCHER) {
        return Check {
            available: false,
            unavailable_reason: Some(NOT_INSTALLED.into()),
            reason: None,
            version: None,
        };
    }
    let key: Vec<StatKey> = [LAUNCHER, CHOICE_FILE, STATUS_FILE_KLIPPER, TREE]
        .iter()
        .map(|path| stat_key(path))
        .collect();
    let mut cache = CHECK_CACHE.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let now = Instant::now();
    if let (Some(until), Some(value)) = (cache.until, &cache.value) {
        if !now_fresh && cache.key == key && now < until {
            return value.clone();
        }
    }
    let marker = marker_files(cache.marker.take());
    let print = fingerprint(&marker.1);
    cache.marker = Some(marker);
    if let (Some(value), Some(last)) = (&cache.value, cache.fingerprint) {
        if last == print {
            let value = value.clone();
            cache.key = key;
            cache.until = Some(now + clock::seconds(CHECK_CACHE_SECONDS));
            return value;
        }
    }
    let answer = run_check();
    let fingerprint = answer.is_some().then_some(print);
    let value = match answer {
        None => Check {
            available: false,
            unavailable_reason: Some("Valve Oil's Klipper launcher didn't answer its check".into()),
            reason: None,
            version: None,
        },
        Some(data) => {
            let available = data.get("available") == Some(&json!(true));
            Check {
                available,
                unavailable_reason: if available {
                    None
                } else {
                    Some(text(data.get("unavailable_reason")).unwrap_or_else(|| "unknown".into()))
                },
                reason: text(data.get("reason")),
                version: text(data.get("version")),
            }
        }
    };
    cache.key = key;
    cache.until = Some(now + clock::seconds(CHECK_CACHE_SECONDS));
    cache.value = Some(value.clone());
    cache.fingerprint = fingerprint;
    value
}

/// A file's lstat: its times, size, identity, and type, or None when it is missing.
type FileKey = Option<(i64, i64, i64, i64, u64, u64, u32)>;

fn file_key(info: &fs::Metadata) -> (i64, i64, i64, i64, u64, u64, u32) {
    (
        info.mtime(),
        info.mtime_nsec(),
        info.ctime(),
        info.ctime_nsec(),
        info.size(),
        info.ino(),
        info.mode(),
    )
}

fn lstat_key(path: &Path) -> FileKey {
    fs::symlink_metadata(path).ok().as_ref().map(file_key)
}

fn follow_key(path: &Path) -> FileKey {
    fs::metadata(path).ok().as_ref().map(file_key)
}

/// The paths the tree's marker lists, relative to the tree (`files`) or to QIDI's klippy (`qidi_modules`, marked with a
/// leading `qidi:`), kept while the marker's stat is the same.
fn marker_files(kept: Option<(FileKey, Vec<String>)>) -> (FileKey, Vec<String>) {
    let path = host(MARKER);
    let key = lstat_key(&path);
    if let Some((kept_key, files)) = kept {
        if kept_key == key {
            return (kept_key, files);
        }
    }
    let mut files = Vec::new();
    if let Some(Value::Object(marker)) = vo_common::jobs::read_json(&path, MAX_MARKER_BYTES) {
        if let Some(Value::Object(listed)) = marker.get("files") {
            files.extend(listed.keys().cloned());
        }
        if let Some(Value::Object(listed)) = marker.get("qidi_modules") {
            files.extend(listed.keys().map(|name| format!("qidi:{name}")));
        }
    }
    (key, files)
}

/// The launcher's `_safe`: a relative path with no empty, `.`, or `..` part.
fn safe(relative: &str) -> bool {
    !relative.is_empty()
        && !relative.starts_with('/')
        && relative.split('/').all(|part| !matches!(part, "" | "." | ".."))
}

/// A hash of the stat of everything the launcher's `--check` reads: its own files, the tree's marker and each file it
/// lists, the chelper folder's files, and the compiled modules in QIDI's klippy. Any change the check notices (a file
/// added, removed, or replaced, or its size or time changed) changes it.
fn fingerprint(marker_files: &[String]) -> u64 {
    let mut hasher = DefaultHasher::new();
    for path in [
        LAUNCHER,
        CHOICE_FILE,
        STATUS_FILE_KLIPPER,
        READY_FILE,
        TREE,
        MARKER,
        body::FIRMWARE_MANIFEST,
        FIRMWARE_UPDATE_RECORD,
        INSTALLER_HOLD,
        DROPIN,
    ] {
        let path = host(path);
        (lstat_key(&path), follow_key(&path)).hash(&mut hasher);
    }
    let tree = host(TREE);
    let qidi = host(QIDI_KLIPPY);
    for relative in marker_files {
        let (root, relative) = match relative.strip_prefix("qidi:") {
            Some(relative) => (&qidi, relative),
            None => (&tree, relative.as_str()),
        };
        if safe(relative) {
            (relative, lstat_key(&root.join(relative))).hash(&mut hasher);
        }
    }
    let chelper = host(CHELPER);
    let mut names: Vec<_> = fs::read_dir(&chelper)
        .map(|entries| {
            entries
                .filter_map(|entry| entry.ok().map(|entry| entry.file_name()))
                .collect()
        })
        .unwrap_or_default();
    names.sort();
    for name in names {
        (&name, follow_key(&chelper.join(&name))).hash(&mut hasher);
    }
    compiled_modules(&qidi, &mut hasher);
    hasher.finish()
}

/// The `.so` files under QIDI's klippy, as the launcher's `os.walk` finds them: not inside `__pycache__` or a linked
/// folder.
fn compiled_modules(folder: &Path, hasher: &mut DefaultHasher) {
    let Ok(entries) = fs::read_dir(folder) else {
        return;
    };
    let mut entries: Vec<_> = entries.filter_map(Result::ok).collect();
    entries.sort_by_key(|entry| entry.file_name());
    for entry in entries {
        let name = entry.file_name();
        let path = entry.path();
        if entry.file_type().is_ok_and(|kind| kind.is_dir()) {
            if name != "__pycache__" {
                compiled_modules(&path, hasher);
            }
        } else if name.to_string_lossy().ends_with(".so") {
            (&path, lstat_key(&path), follow_key(&path)).hash(hasher);
        }
    }
}

/// The Klipper Moonraker knows of: whether Moonraker answered, Klipper's state, and its klippy folder's parent.
#[derive(Clone, Debug)]
pub struct Process {
    moonraker: bool,
    state: Option<String>,
    path: Option<String>,
}

fn moonraker_result(path: &str) -> Option<Object> {
    match moonraker().get_json(path, Duration::from_secs(2)).ok()?.get("result")? {
        Value::Object(result) => Some(result.clone()),
        _ => None,
    }
}

pub fn process() -> Process {
    if let Some(info) = moonraker_result("/printer/info") {
        return Process {
            moonraker: true,
            state: text(info.get("state")),
            path: text(info.get("klipper_path")),
        };
    }
    // Moonraker answers this while Klipper isn't connected to it.
    match moonraker_result("/server/info") {
        Some(info) => Process {
            moonraker: true,
            state: text(info.get("klippy_state")),
            path: None,
        },
        None => Process {
            moonraker: false,
            state: None,
            path: None,
        },
    }
}

fn tree_of(path: Option<&str>) -> Option<&'static str> {
    let path = path?;
    let root = host(TREE).to_string_lossy().into_owned();
    Some(if path == root || path.starts_with(&format!("{root}/")) {
        "valve_oil"
    } else {
        "qidi"
    })
}

/// Whether a print is running or paused; None when that isn't known. A Klipper that isn't ready isn't printing.
fn printing(live: &Live, process: &Process) -> Option<bool> {
    if let Some(codes) = live {
        return Some(codes.contains(&live::PRINTING));
    }
    if process.moonraker && process.state.as_deref() != Some("ready") {
        return Some(false);
    }
    None
}

/// Every reason POST api/klipper wouldn't switch to `choice` now. Going back to QIDI's Klipper needs only no print
/// and no installer run, as QIDI's is the way out when Valve Oil's doesn't start.
fn blockers(choice: &str, printing: Option<bool>, busy: bool, locked: bool, check: &Check) -> Vec<Value> {
    let mut codes = match printing {
        None => vec!["printer_state_unknown"],
        Some(true) => vec!["printing"],
        Some(false) => Vec::new(),
    };
    if busy {
        codes.push("run_in_progress");
    } else if locked {
        codes.push("installer_busy");
    }
    let mut blocked: Vec<Value> = codes.iter().map(|code| blocker(code, switch_message(code))).collect();
    if choice != "valve_oil" {
        return blocked;
    }
    if exists(FIRMWARE_UPDATE_RECORD) {
        blocked.push(blocker(
            "firmware_update_pending",
            switch_message("firmware_update_pending"),
        ));
    }
    if let Some(message) = body::recovery(false) {
        blocked.push(blocker("recovery_required", &message));
    }
    if !check.available {
        let message = match &check.unavailable_reason {
            Some(reason) => format!("{}: {reason}", switch_message("valve_oil_unavailable")),
            None => switch_message("valve_oil_unavailable").to_string(),
        };
        blocked.push(blocker("valve_oil_unavailable", &message));
    }
    blocked
}

/// The status's klipper block. `locked`: whether an installer run holds its lock.
pub fn body(live: &Live, busy: bool, process: Option<Process>, locked: bool) -> Value {
    let selected = choice();
    let check = check();
    let launch = record(read_json(STATUS_FILE_KLIPPER, MAX_BODY * 4).as_ref());
    let process = process.unwrap_or_else(self::process);
    // Moonraker's Klipper is the one running; the launcher's record stands in while Klipper isn't connected to it.
    let launched = launch
        .get("running")
        .and_then(Value::as_str)
        .filter(|running| CHOICES.contains(running));
    let mut running = tree_of(process.path.as_deref())
        .or(launched.and_then(|running| CHOICES.iter().copied().find(|choice| *choice == running)));
    let (restarting, restart_error) = {
        let state = restart_state();
        (state.restarting, state.error.clone())
    };
    if restarting {
        running = None;
    }
    let mut fallback = None;
    if selected == "valve_oil" && running == Some("qidi") {
        fallback = (if launch.get("running") == Some(&json!("qidi")) {
            text(launch.get("reason"))
        } else {
            None
        })
        .or_else(|| check.reason.clone())
        .or_else(|| {
            if check.available {
                None
            } else {
                check.unavailable_reason.clone()
            }
        });
    }
    let to = if selected == "valve_oil" { "qidi" } else { "valve_oil" };
    let blocked = blockers(to, printing(live, &process), busy, locked, &check);
    json!({
        "available": check.available,
        "unavailable_reason": check.unavailable_reason,
        "selected": selected,
        "running": running,
        "fallback_reason": fallback,
        "version": check.version.clone().or_else(|| text(launch.get("version"))),
        "restart_error": restart_error,
        "switch": {"to": to, "allowed": blocked.is_empty(), "blocked_by": blocked},
    })
}

/// Record `choice` for the launcher and restart Klipper a moment later; a conflict when it can't switch now.
pub fn switch(choice: &str, source: &str, jobs: &Jobs) -> Result<Value, Refusal> {
    let run = match read_json(STATUS_FILE, MAX_STATUS_BYTES) {
        Some(Value::Object(data)) => record(data.get("run")),
        _ => Object::new(),
    };
    let busy = jobs.busy() || body::run_active(&run);
    let process = process();
    let live = live::live_printer();
    let locked = installer_lock_held();
    let blocked = blockers(choice, printing(&live, &process), busy, locked, &check_now());
    if !blocked.is_empty() {
        return Err(Refusal::conflict("Klipper can't be switched now", blocked));
    }
    let saved = save_choice(choice, source)
        // The launcher writes both again at the next start; a stale one would describe the Klipper before this switch.
        .and_then(|_| remove(&host(STATUS_FILE_KLIPPER)))
        .and_then(|_| remove(&host(READY_FILE)));
    if let Err(error) = saved {
        log(&format!("Klipper choice failed: {error}"));
        return Err(Refusal::request(500, "The Klipper choice could not be saved."));
    }
    {
        let mut state = restart_state();
        state.error = None;
        state.restarting = true;
    }
    log(&format!(
        "Klipper: {choice} chosen from the {source}; restarting Klipper"
    ));
    thread::spawn(restart_later);
    Ok(body(&live, busy, Some(process), locked))
}

fn restart_later() {
    thread::sleep(clock::seconds(RESTART_DELAY));
    let restarted = restart();
    {
        let mut state = restart_state();
        state.restarting = false;
        match &restarted {
            Ok(()) => {}
            Err(Failure::Print(reason)) => {
                state.error = Some(format!(
                    "Klipper wasn't restarted because {reason}; restart Klipper once no print is running to finish switching"
                ));
                log(&format!("Klipper restart for the switch refused: {reason}"));
            }
            Err(Failure::Moonraker(error)) => {
                state.error = Some("Moonraker didn't restart Klipper; restart Klipper to finish switching".into());
                log(&format!("Klipper restart failed: {error}"));
            }
        }
    }
    if restarted.is_ok() {
        if let Err(error) = firmware_restart_if_board_shut_down(60.0) {
            log(&format!("Klipper firmware restart after the switch failed: {error}"));
        }
    }
}

enum Failure {
    Print(&'static str),
    Moonraker(String),
}

/// Ask Moonraker to restart the Klipper service, as installer/runtime/process_restart.py does, once no print is
/// running: the switch was allowed a moment ago, and a print may have started since.
fn restart() -> Result<(), Failure> {
    ensure_no_print().map_err(Failure::Print)?;
    match moonraker().post_json(
        "/machine/services/restart",
        Some(&json!({"service": "klipper"})),
        Duration::from_secs(30),
    ) {
        Ok(_) | Err(Error::Invalid(_)) => Ok(()),
        Err(error) => Err(Failure::Moonraker(error.to_string())),
    }
}

/// A board left shut down by the Klipper before the switch stays so across a service restart (the Smart 5's mainboard
/// does), and the new Klipper stops with "Can not update MCU ... as it is shutdown" until a firmware restart. Give it
/// that one.
fn firmware_restart_if_board_shut_down(wait: f64) -> Result<(), String> {
    let deadline = Instant::now() + clock::seconds(wait);
    while Instant::now() < deadline {
        thread::sleep(clock::seconds(2.0));
        let Ok(answer) = moonraker().get_json("/printer/info", Duration::from_secs(5)) else {
            continue;
        };
        let info = record(answer.get("result"));
        let state = info.get("state").and_then(Value::as_str);
        let message = match info.get("state_message") {
            Some(Value::String(message)) => message.clone(),
            _ => String::new(),
        };
        match state {
            Some("ready" | "shutdown") => return Ok(()),
            Some("error") => {
                if message.contains("as it is shutdown") {
                    log("Klipper: a board is still shut down; firmware restart");
                    // A halted Klipper can't print; checked all the same.
                    ensure_no_print().map_err(str::to_string)?;
                    match moonraker().post_json("/printer/firmware_restart", None, Duration::from_secs(30)) {
                        Ok(_) | Err(Error::Invalid(_)) => {}
                        Err(error) => return Err(error.to_string()),
                    }
                }
                return Ok(());
            }
            _ => {}
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn marker_paths_are_safe_as_the_launcher_reads_them() {
        assert!(safe("klippy/klippy.py"));
        for unsafe_path in ["", "/etc/passwd", "klippy/../x", "./klippy", "klippy//x", "klippy/"] {
            assert!(!safe(unsafe_path), "{unsafe_path}");
        }
    }

    #[test]
    fn trees_are_told_apart_by_path() {
        assert_eq!(tree_of(None), None);
        assert_eq!(tree_of(Some("/home/qidi/vo-klipper")), Some("valve_oil"));
        assert_eq!(tree_of(Some("/home/qidi/vo-klipper/klippy")), Some("valve_oil"));
        assert_eq!(tree_of(Some("/home/qidi/vo-klipper2")), Some("qidi"));
        assert_eq!(tree_of(Some("/home/qidi/klipper")), Some("qidi"));
    }

    #[test]
    fn printing_is_unknown_only_without_moonraker_or_a_ready_klipper() {
        let process = |moonraker: bool, state: Option<&str>| Process {
            moonraker,
            state: state.map(str::to_string),
            path: None,
        };
        assert_eq!(
            printing(&Some(vec![live::PRINTING]), &process(true, Some("ready"))),
            Some(true)
        );
        assert_eq!(printing(&Some(Vec::new()), &process(false, None)), Some(false));
        assert_eq!(printing(&None, &process(true, Some("error"))), Some(false));
        assert_eq!(printing(&None, &process(true, Some("ready"))), None);
        assert_eq!(printing(&None, &process(false, None)), None);
    }
}
