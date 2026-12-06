//! The add-on list: `addons.sh list --json`, which starts the installer runtime and takes several seconds on the
//! printer, so it is kept.
//!
//! The list is loaded when the service starts and loaded again in the background when the package or anything the
//! list depends on changes on disk; requests get the current list meanwhile. A finished job loads it again before its
//! result is reported, so the page never shows a finished job beside its add-on's earlier state.

use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::Duration;

use serde_json::{Map, Value};
use vo_common::{command, paths, pytext};

use super::{log, ADDONS_ROOT, ADDONS_SH};

const MANIFEST: &str = "/home/qidi/valve-oil/installer/package.yaml";
const UNIT_DIR: &str = "/etc/systemd/system";
const HOME: &str = "/home/qidi";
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
    /// The list, loading in the background from now.
    pub fn start() -> Arc<Catalog> {
        let catalog = Arc::new(Catalog {
            state: Mutex::new(State::default()),
            loading: Mutex::new(()),
        });
        let loader = Arc::clone(&catalog);
        thread::spawn(move || loader.reload(false));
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
            Ok(entries) => (Some(entries), None),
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
/// made outside Valve Oil in the home folder.
fn signature() -> Signature {
    let root = paths::host(ADDONS_ROOT);
    let mut records: Vec<_> = std::fs::read_dir(&root)
        .map(|entries| {
            entries
                .flatten()
                .map(|entry| entry.path().join(".vo-addon.json"))
                .filter(|path| path.exists())
                .collect()
        })
        .unwrap_or_default();
    records.sort();
    let mut signature = vec![modified(&paths::host(MANIFEST)), modified(&root)];
    signature.extend(records.iter().map(|path| modified(path)));
    signature.push(modified(&paths::host(UNIT_DIR)));
    signature.push(modified(&paths::host(HOME)));
    signature
}

fn modified(path: &Path) -> Option<(i64, i64)> {
    let metadata = std::fs::metadata(path).ok()?;
    Some((metadata.mtime(), metadata.mtime_nsec()))
}
