//! The add-on list: `addons.sh list --json`, which starts the installer runtime and takes several seconds on the
//! printer, so it is kept, also across restarts and boots in `list.json` beside the job files.
//!
//! The list is loaded when the service starts, unless the kept one was made by this program from what is on disk now,
//! and loaded again in the background when the package or anything the list depends on changes on disk; requests get
//! the current list meanwhile. A finished job loads it again before its result is reported, so the page never shows a
//! finished job beside its add-on's earlier state. Each installed add-on's service state is read when it is asked for
//! ([`service_states`]), not kept with the list, and kept for one page poll.

use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::{command, paths, pytext};

use super::{log, ADDONS_ROOT, ADDONS_SH};

const MANIFEST: &str = "/home/qidi/valve-oil/installer/package.yaml";
/// The list as last loaded, with what it was made from (installer/runtime keeps no other copy).
const KEPT: &str = "/home/qidi/.cache/valve-oil/addons/list.json";
const MAX_KEPT_BYTES: u64 = 1 << 20;
const SYSTEMCTL_TIMEOUT: Duration = Duration::from_secs(5);
const UNIT_DIR: &str = "/etc/systemd/system";
/// Installs made outside Valve Oil, which the list reports: installer/runtime/addons.py's `foreign_paths` of each
/// add-on. Only these are watched, not the home folder, whose time changes whenever a shell saves its history.
const FOREIGN_PATHS: [&str; 8] = [
    "/home/qidi/octoeverywhere",
    "/home/qidi/octoeverywhere-env",
    "/home/qidi/moonraker-obico",
    "/home/qidi/moonraker-obico-env",
    "/usr/sbin/tailscaled",
    "/var/lib/tailscale",
    "/usr/sbin/zerotier-one",
    "/var/lib/zerotier-one",
];
/// How long the add-ons' service states are kept: one of the page's polls, so viewers polling together, or the
/// faster polls while a change runs, start `systemctl` once.
const SERVICE_STATES_SECONDS: f64 = 9.0;
const LIST_TIMEOUT: Duration = Duration::from_secs(120);
const LIST_FAILED: &str = "Valve Oil's add-on list could not be read.";

type Entry = Map<String, Value>;
/// The modification times of what the list reads, which tell it changed.
type Signature = Vec<Option<(i64, i64)>>;

#[derive(Default)]
struct State {
    entries: Option<Vec<Entry>>,
    signature: Signature,
    refreshing: bool,
    error: Option<String>,
}

pub struct Catalog {
    state: Mutex<State>,
    loading: Mutex<()>,
}

impl Catalog {
    /// The list: the one kept from an earlier start when it still holds, else loading in the background from now.
    pub fn start() -> Arc<Catalog> {
        let catalog = Arc::new(Catalog {
            state: Mutex::new(State::default()),
            loading: Mutex::new(()),
        });
        let signature = signature();
        match kept(&signature) {
            Some(entries) => {
                let mut state = catalog.state();
                state.entries = Some(entries);
                state.signature = signature;
            }
            None => {
                let loader = Arc::clone(&catalog);
                thread::spawn(move || loader.reload(false));
            }
        }
        catalog
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The add-ons, and the error to show when the list couldn't be read. Waits for the first load; afterwards a
    /// change on disk starts a load in the background and this answers with the list as it was.
    pub fn entries(self: &Arc<Self>) -> (Vec<Entry>, Option<String>) {
        let loaded = self.state().entries.is_some();
        if !loaded {
            self.reload(false);
        } else {
            let mut state = self.state();
            if state.signature != signature() && !state.refreshing {
                state.refreshing = true;
                let loader = Arc::clone(self);
                thread::spawn(move || loader.reload(false));
            }
        }
        let state = self.state();
        (state.entries.clone().unwrap_or_default(), state.error.clone())
    }

    /// Load the list if what it reads changed, or always with `force`. A list that can't be read leaves the one before
    /// it in place, with the error.
    pub fn reload(&self, force: bool) {
        let _loading = self.loading.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let signature = signature();
        {
            let mut state = self.state();
            if !force && state.entries.is_some() && signature == state.signature {
                state.refreshing = false;
                return;
            }
        }
        let (entries, error) = match list() {
            Ok(entries) => {
                keep(&signature, &entries);
                (Some(entries), None)
            }
            Err(error) => {
                log(&format!("Add-on list failed: {error}"));
                (None, Some(LIST_FAILED.to_string()))
            }
        };
        let mut state = self.state();
        if entries.is_some() || state.entries.is_none() {
            state.entries = Some(entries.unwrap_or_default());
        }
        state.error = error;
        state.signature = signature;
        state.refreshing = false;
    }
}

fn list() -> Result<Vec<Entry>, String> {
    let output =
        command::run(&paths::host(ADDONS_SH), &["list", "--json"], LIST_TIMEOUT).map_err(|error| error.to_string())?;
    if output.timed_out {
        return Err(format!(
            "addons.sh list timed out after {} seconds",
            LIST_TIMEOUT.as_secs()
        ));
    }
    if !output.success() {
        let text = if output.stderr.is_empty() {
            &output.stdout
        } else {
            &output.stderr
        };
        let message = pytext::strip(text);
        return Err(if message.is_empty() {
            "addons.sh list failed".to_string()
        } else {
            message.to_string()
        });
    }
    let listed: Value = serde_json::from_str(&output.stdout).map_err(|error| error.to_string())?;
    match listed.get("addons") {
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| {
                item.as_object()
                    .cloned()
                    .ok_or_else(|| "an add-on that isn't an object".to_string())
            })
            .collect(),
        _ => Err("'addons'".to_string()),
    }
}

/// What `addons.sh list` reads: the package manifest, the add-on folders, their records, the unit files, and installs
/// made outside Valve Oil.
fn signature() -> Signature {
    let root = paths::host(ADDONS_ROOT);
    let mut records: Vec<_> = std::fs::read_dir(&root)
        .map(|entries| {
            entries
                .flatten()
                .map(|entry| entry.path().join(".vo-addon.json"))
                .filter_map(|path| modified(&path).map(|at| (path, at)))
                .collect()
        })
        .unwrap_or_default();
    records.sort();
    let mut signature = vec![modified(&paths::host(MANIFEST)), modified(&root)];
    signature.extend(records.iter().map(|(_, at)| Some(*at)));
    signature.push(modified(&paths::host(UNIT_DIR)));
    signature.extend(FOREIGN_PATHS.iter().map(|path| modified(&paths::host(path))));
    signature
}

/// The running program, as its file's identity: a list kept by another build of it isn't used.
fn program() -> &'static Value {
    static PROGRAM: OnceLock<Value> = OnceLock::new();
    PROGRAM.get_or_init(|| {
        // /proc/self/exe is the file running even once an update has replaced it.
        let info = std::fs::metadata("/proc/self/exe").or_else(|_| std::env::current_exe().and_then(std::fs::metadata));
        match info {
            Ok(info) => json!([info.dev(), info.ino(), info.size(), info.mtime(), info.mtime_nsec()]),
            Err(_) => Value::Null,
        }
    })
}

/// The kept list, when this program made it from what is on disk now.
fn kept(signature: &Signature) -> Option<Vec<Entry>> {
    if program().is_null() {
        return None;
    }
    let kept = vo_common::jobs::read_json(&paths::host(KEPT), MAX_KEPT_BYTES)?;
    if kept.get("program") != Some(program()) || kept.get("signature") != Some(&json!(signature)) {
        return None;
    }
    kept.get("addons")?
        .as_array()?
        .iter()
        .map(|entry| entry.as_object().cloned())
        .collect()
}

/// Keep the list for the next start; one that can't be written is loaded again then.
fn keep(signature: &Signature, entries: &[Entry]) {
    if program().is_null() {
        return;
    }
    let path: PathBuf = paths::host(KEPT);
    let value = json!({"program": program(), "signature": signature, "addons": entries});
    let written = path
        .parent()
        .map_or(Ok(()), std::fs::create_dir_all)
        .and_then(|_| vo_common::jobs::write_json(&path, &value));
    if let Err(error) = written {
        log(&format!("Couldn't keep the add-on list: {error}"));
    }
}

/// The service states last read: the units asked about, when, and `systemctl`'s lines.
type KeptStates = Option<(Vec<String>, Instant, Vec<String>)>;
static SERVICE_STATES: Mutex<KeptStates> = Mutex::new(None);

/// Forget the kept service states, after something may have started or stopped a service.
pub fn forget_service_states() {
    *SERVICE_STATES.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = None;
}

/// `systemctl is-active` for `units`, one line each, or as kept from a read of the same units within
/// [`SERVICE_STATES_SECONDS`].
fn unit_states(units: Vec<String>) -> Vec<String> {
    let mut kept = SERVICE_STATES.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    if let Some((asked, at, states)) = kept.as_ref() {
        if *asked == units && at.elapsed() < vo_common::clock::seconds(SERVICE_STATES_SECONDS) {
            return states.clone();
        }
    }
    let mut args = vec!["is-active"];
    args.extend(units.iter().map(String::as_str));
    let states: Vec<String> = command::run(Path::new("systemctl"), &args, SYSTEMCTL_TIMEOUT)
        .ok()
        .map(|output| output.stdout.lines().map(|line| line.trim().to_string()).collect())
        .unwrap_or_default();
    *kept = Some((units, Instant::now(), states.clone()));
    states
}

/// Each installed add-on's service state, as `systemctl is-active` gives it (installer/runtime/addons.py
/// service_active), in its entry's `service.active`: one `systemctl` for all of them, kept for one page poll.
pub fn service_states(entries: &mut [Entry]) {
    let units: Vec<String> = entries
        .iter()
        .filter_map(|entry| entry.get("service")?.get("name")?.as_str())
        .map(|name| format!("{name}.service"))
        .collect();
    if units.is_empty() {
        return;
    }
    let states = unit_states(units);
    let mut states = states.iter().map(String::as_str);
    for entry in entries.iter_mut() {
        let Some(Value::Object(service)) = entry.get_mut("service") else {
            continue;
        };
        if !service.get("name").is_some_and(Value::is_string) {
            continue;
        }
        let state = states.next().filter(|state| !state.is_empty()).unwrap_or("unknown");
        service.insert("active".into(), json!(state));
    }
}

fn modified(path: &Path) -> Option<(i64, i64)> {
    let metadata = std::fs::metadata(path).ok()?;
    Some((metadata.mtime(), metadata.mtime_nsec()))
}
