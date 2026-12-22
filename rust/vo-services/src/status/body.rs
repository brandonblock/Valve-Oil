//! The status (`GET api/status`): the pending-work status file the update check and update runs write, with what can
//! change between checks read live. Its schema is installer/runtime/valve_oil_status.py's, schema 1.

use std::fs;
use std::os::unix::fs::MetadataExt;

use serde_json::{json, Map, Value};

use super::jobs::{CheckNow, Jobs};
use super::klipper;
use super::live::{self, installer_lock_held, Live};
use super::screen;
use super::settings::{self, UpdateSettings};
use super::support;
use super::timer;
use super::util::{
    exists, host, is_file, opt, py_equals, py_int, read_json, record, records, same_text, text, Object,
    MAX_STATUS_BYTES, MAX_TEXT,
};

pub const STATUS_FILE: &str = "/home/qidi/printer_data/.vo_status.json";
const PROGRESS_FILE: &str = "/home/qidi/printer_data/.vo_progress.json";
const ADMISSION_FILE: &str = "/home/qidi/printer_data/.vo_board_admission.json";
const MACRO_GLOBALS: &str = "/home/qidi/printer_data/config/vo-macros/globals.cfg";
pub const FIRMWARE_MANIFEST: &str = "/home/qidi/update/firmware_manifest.json";
pub const BUNDLE: &str = "/home/qidi/valve-oil";
pub const BOOTSTRAP: &str = "/home/qidi/valve-oil/installer/runtime/bootstrap.py";
/// installer/runtime/firmware_update.py: the QIDI firmware update's pending record.
pub const FIRMWARE_UPDATE_RECORD: &str = "/home/qidi/printer_data/.vo_firmware_update_pending.json";
const SENTINEL: &str = "/home/qidi/printer_data/.vo_recovery_required";
/// installer/runtime/safety.py: these records mean recovery comes first, and say what to run, as
/// installer/runtime/firmware_update.py RECOVERY_STEPS and SENTINEL_STEP do.
pub const RECOVERY_FILES: [(&str, &str); 4] = [
    (
        "/home/qidi/printer_data/.vo_mainboard_firmware_pending.json",
        "a mainboard firmware write wasn't verified; run ./mainboard-firmware.sh rescue first",
    ),
    (
        "/home/qidi/printer_data/.vo_box_firmware_pending.json",
        "a Box firmware write wasn't verified; run ./box-firmware.sh rescue first",
    ),
    (
        "/home/qidi/printer_data/.vo_thr_firmware_pending.json",
        "a THR firmware flash didn't finish; turn the printer off and on, or run ./install.sh, and Valve Oil finishes it",
    ),
    (SENTINEL, "an earlier install's recovery didn't complete; restore a backup with ./restore.sh first"),
];
pub const ISSUE_URL_PREFIX: &str = "https://github.com/thelegendtubaguy/valve-oil/issues/new?";
const ISSUE_FORM_URL: &str = "https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml";
const MAX_ISSUE_URL: usize = 8000;
const PENDING_KINDS: [&str; 3] = ["release", "firmware", "board"];
const BOARD_STATES: [&str; 6] = [
    "current",
    "needs_image",
    "unrecognized_firmware",
    "unrecognized_bootloader",
    "held",
    "unknown",
];
const RUN_STATES: [&str; 4] = ["running", "succeeded", "failed", "interrupted"];
const PROGRESS_STATES: [&str; 5] = ["running", "succeeded", "failed", "interrupted", "handed_off"];
const PROGRESS_ORIGINS: [&str; 5] = ["ssh", "usb", "automatic", "update_now", "firmware_update"];
const MAX_PROGRESS_STEPS: usize = 40;

pub const INSTALLER_MISSING: &str = "Valve Oil's installer is not in /home/qidi/valve-oil";
pub const RUN_IN_PROGRESS: &str = "another update is still running";
pub const INSTALLER_BUSY: &str = "another installer run is in progress";
pub const CHECK_RUNNING: &str = "an update check is running";
pub const FIRMWARE_UPDATE_PENDING: &str =
    "a QIDI firmware update hasn't finished; finish it with Update now or ./install.sh first";

/// installer/runtime/valve_oil_status.py BLOCKERS: the printer's state, which this service reads live.
pub fn live_message(code: &str) -> Option<&'static str> {
    Some(match code {
        live::PRINTING => "a print is running or paused",
        live::HEATERS_ON => "a heater is set to a temperature",
        live::BUSY => "Klipper is running a command, such as a calibration",
        live::UNKNOWN => "Klipper didn't report whether the printer is idle",
        live::NOT_READY => "Klipper isn't ready; fix the error Fluidd shows, or run the Valve Oil installer",
        _ => return None,
    })
}

fn action_message(code: &str) -> &'static str {
    match code {
        "run_in_progress" => RUN_IN_PROGRESS,
        "installer_busy" => INSTALLER_BUSY,
        "check_running" => CHECK_RUNNING,
        "firmware_update_pending" => FIRMWARE_UPDATE_PENDING,
        _ => INSTALLER_MISSING,
    }
}

pub fn blocker(code: &str, message: &str) -> Value {
    json!({"code": code, "message": message})
}

fn blockers(codes: &[&str]) -> Vec<Value> {
    codes
        .iter()
        .map(|code| blocker(code, live_message(code).unwrap_or_else(|| action_message(code))))
        .collect()
}

fn allowed(blocked: Vec<Value>) -> Value {
    json!({"allowed": blocked.is_empty(), "blocked_by": blocked})
}

/// What holds an action back now, read once for every action an answer reports on.
pub struct Holds {
    pub live: Live,
    /// An update run or a job.
    pub busy: bool,
    /// An update check.
    pub checking: bool,
    /// An installer run holds its lock ([`installer_lock_held`]).
    pub locked: bool,
    /// The installed bundle is there.
    pub installer: bool,
    /// A QIDI firmware update hasn't finished.
    pub firmware_update: bool,
    /// Which of [`RECOVERY_FILES`] are there.
    recovery: [bool; RECOVERY_FILES.len()],
}

impl Holds {
    pub fn read(live: Live, busy: bool, checking: bool, locked: bool) -> Holds {
        Holds {
            live,
            busy,
            checking,
            locked,
            installer: is_file(BOOTSTRAP),
            firmware_update: exists(FIRMWARE_UPDATE_RECORD),
            recovery: RECOVERY_FILES.map(|(path, _)| exists(path)),
        }
    }

    /// The messages of the recovery records there, joined, or None.
    pub fn recovery(&self, skip_sentinel: bool) -> Option<String> {
        let found: Vec<&str> = RECOVERY_FILES
            .iter()
            .zip(self.recovery)
            .filter(|((path, _), there)| *there && !(skip_sentinel && *path == SENTINEL))
            .map(|((_, message), _)| *message)
            .collect();
        (!found.is_empty()).then(|| found.join("; "))
    }
}

/// The status file when it has this schema, else an empty one.
pub fn status_file() -> Object {
    match read_json(STATUS_FILE, MAX_STATUS_BYTES) {
        Some(Value::Object(data)) if py_equals(data.get("schema"), 1) => data,
        _ => Object::new(),
    }
}

/// The API's status: the status file, with what can change between checks read live.
pub fn status_body(jobs: &Jobs, checks: &CheckNow) -> Value {
    status_and_live(jobs, checks).0
}

/// The status, and the printer's state it was made from.
pub fn status_and_live(jobs: &Jobs, checks: &CheckNow) -> (Value, Live) {
    let data = status_file();
    let release = record(data.get("release"));
    let installed = installed_release().or_else(|| text(release.get("installed")));
    let printer = record(data.get("printer"));
    let check = record(data.get("check"));
    let (admission, admitted_at) = admission();
    let enabled = settings::auto_update_enabled();
    let update_settings = UpdateSettings::read();
    let experimental = settings::experimental_updates();
    let selected_channel = if experimental { "dev" } else { "release" };
    let builds = settings::builds();
    let (installed_build, available_build, source_checked) =
        settings::update_builds(builds.as_ref(), installed.as_deref(), selected_channel);
    let outside = !update_settings.in_window();
    let live = live::live_printer();
    let job = jobs.read();
    let check_now = checks.read();
    let holds = Holds::read(
        live,
        Jobs::active(job.as_ref()) || run_active(record(data.get("run"))),
        CheckNow::active(&check_now) || timer::check_running(),
        installer_lock_held(),
    );
    let live = &holds.live;
    let mut pending: Vec<Object> = records(data.get("pending"))
        .filter_map(pending_item)
        .filter(|item| still_waiting(item, installed.as_deref()))
        .collect();
    let (channel, commit) = support::release_build(builds.as_ref(), installed.as_deref());
    // A release the last check found on the other feed isn't waiting any more, and one found waiting from the other
    // feed than the installed build's goes once a manual install has put a build from the selected feed in place.
    pending.retain(|item| {
        item["kind"] != json!("release")
            || (source_checked != Some(false)
                && !(item["source_change"] == json!(true) && channel.as_deref() == Some(selected_channel)))
    });
    let window = outside.then(|| update_settings.blocker());
    for item in &mut pending {
        let recorded = item["blocked_by"].as_array().cloned().unwrap_or_default();
        item.insert(
            "blocked_by".into(),
            Value::Array(live_blockers(recorded, live, enabled, window.clone())),
        );
    }
    let mut auto_update = Map::new();
    auto_update.insert("enabled".into(), json!(enabled));
    auto_update.insert("experimental".into(), json!(experimental));
    auto_update.insert("installed_build".into(), json!(installed_build));
    auto_update.insert("available_build".into(), json!(available_build));
    auto_update.insert("source_checked".into(), json!(source_checked));
    auto_update.insert("scheduled".into(), json!(is_file(timer::TIMER)));
    auto_update.extend(update_settings.fields());
    auto_update.insert("in_window".into(), json!(!outside));
    let last_check = CheckNow::shown(&check_now).map_or(Value::Null, Value::Object);
    let mut check_now = check_now_block(&holds);
    check_now.insert("last".into(), last_check);
    let manifest = firmware_manifest();
    let mut body = Map::new();
    body.insert("schema".into(), json!(1));
    body.insert("updated_at".into(), opt(text(data.get("updated_at"))));
    body.insert(
        "release".into(),
        json!({"installed": installed, "channel": channel, "commit": commit}),
    );
    body.insert(
        "printer".into(),
        json!({
            "id": text(printer.get("id")).or_else(|| text(admission.get("printer"))),
            "name": text(printer.get("name")),
            "firmware": qidi_firmware(manifest.as_ref()).or_else(|| text(printer.get("firmware"))),
            "target_firmware": text(printer.get("target_firmware")).or_else(|| text(admission.get("target_firmware"))),
        }),
    );
    body.insert("auto_update".into(), Value::Object(auto_update));
    let result = check
        .get("result")
        .filter(|result| *result == "ok" || *result == "failed")
        .cloned()
        .unwrap_or(Value::Null);
    body.insert(
        "check".into(),
        json!({
            "at": text(check.get("at")),
            "result": result,
            "message": text(check.get("message")).unwrap_or_default(),
            "next_at": timer::next_check_at(),
            "running": holds.checking,
        }),
    );
    body.insert("check_now".into(), Value::Object(check_now));
    body.insert(
        "pending".into(),
        Value::Array(pending.into_iter().map(Value::Object).collect()),
    );
    body.insert(
        "boards".into(),
        Value::Array(
            boards(records(data.get("boards")), &admission, admitted_at)
                .into_iter()
                .map(Value::Object)
                .collect(),
        ),
    );
    body.insert("run".into(), run(data.get("run")).map_or(Value::Null, Value::Object));
    body.insert("progress".into(), progress().map_or(Value::Null, Value::Object));
    body.insert(
        "job".into(),
        jobs.shown(job, data.get("run")).map_or(Value::Null, Value::Object),
    );
    body.insert("busy".into(), json!(holds.busy || holds.locked));
    body.insert(
        "printer_busy".into(),
        json!(live.as_ref().is_some_and(|codes| codes.contains(&live::PRINTING))),
    );
    body.insert("update_now".into(), update_now(&holds));
    body.insert("uninstall".into(), uninstall(&holds));
    body.insert("klipper".into(), klipper::body());
    body.insert("screen".into(), screen::body(&holds));
    let printer_id = text(printer.get("id")).or_else(|| text(admission.get("printer")));
    body.insert(
        "usb_drive".into(),
        super::usb_drive::body(printer_id.as_deref(), installed.as_deref(), &holds),
    );
    body.insert("clock".into(), super::clock::status());
    let mut body = Value::Object(body);
    let url = support::issue_url(&body, manifest.as_ref());
    body["support"] = json!({ "issue_url": url });
    (body, holds.live)
}

/// Why a waiting update hasn't run: nothing while automatic updates are off; otherwise what the check recorded, with
/// the printer's state as it is now when Moonraker answers, and the update window as it is now.
fn live_blockers(recorded: Vec<Value>, live: &Live, enabled: bool, outside: Option<Value>) -> Vec<Value> {
    if !enabled {
        return Vec::new();
    }
    let recorded: Vec<Value> = recorded
        .into_iter()
        .filter(|blocker| blocker["code"] != json!("outside_window"))
        .collect();
    let window: Vec<Value> = outside.into_iter().collect();
    let Some(codes) = live else {
        return window.into_iter().chain(recorded).collect();
    };
    let kept = recorded
        .into_iter()
        .filter(|blocker| blocker["code"].as_str().and_then(live_message).is_none());
    blockers(codes).into_iter().chain(window).chain(kept).collect()
}

/// Whether POST api/check-now starts a check now: every reason it would refuse.
fn check_now_block(holds: &Holds) -> Map<String, Value> {
    let mut codes = Vec::new();
    if holds.checking {
        codes.push("check_running");
    }
    if holds.busy {
        codes.push("run_in_progress");
    } else if holds.locked {
        codes.push("installer_busy");
    }
    if !holds.installer {
        codes.push("installer_missing");
    }
    match allowed(blockers(&codes)) {
        Value::Object(map) => map,
        _ => unreachable!(),
    }
}

fn action_codes(holds: &Holds) -> Vec<&'static str> {
    if holds.busy {
        vec!["run_in_progress"]
    } else if holds.locked {
        vec!["installer_busy"]
    } else if holds.checking {
        vec!["check_running"]
    } else {
        Vec::new()
    }
}

/// Whether POST api/update-now starts a run now: every reason it would refuse, or the run would stop at once.
fn update_now(holds: &Holds) -> Value {
    let mut codes = action_codes(holds);
    codes.extend(holds.live.as_deref().unwrap_or(&[live::UNKNOWN]));
    let mut blocked = blockers(&codes);
    // While a firmware update is recorded, update now continues it, and only a board's rescue has to come first
    // (installer/runtime/firmware_update.py resume_blocker); its installer step deals with an installer recovery.
    if let Some(message) = holds.recovery(holds.firmware_update) {
        blocked.push(blocker("recovery_required", &message));
    }
    if !holds.installer {
        blocked.push(blocker("installer_missing", INSTALLER_MISSING));
    }
    allowed(blocked)
}

/// Whether POST api/uninstall starts one now: every reason it would refuse, or the uninstall would stop at once. The
/// uninstall's own check lets a Klipper halted on an error through (safety.ensure_printer_idle allow_halted).
fn uninstall(holds: &Holds) -> Value {
    let mut codes = action_codes(holds);
    codes.extend(
        holds
            .live
            .as_deref()
            .unwrap_or(&[live::UNKNOWN])
            .iter()
            .filter(|code| **code != live::NOT_READY),
    );
    if holds.firmware_update {
        codes.push("firmware_update_pending");
    }
    let mut blocked = blockers(&codes);
    if let Some(message) = holds.recovery(false) {
        blocked.push(blocker("recovery_required", &message));
    }
    if !holds.installer {
        blocked.push(blocker("installer_missing", INSTALLER_MISSING));
    }
    allowed(blocked)
}

fn pending_item(item: &Object) -> Option<Object> {
    let kind = item
        .get("kind")
        .and_then(Value::as_str)
        .filter(|kind| PENDING_KINDS.contains(kind))?;
    let release = kind == "release";
    let blocked: Vec<Value> = records(item.get("blocked_by"))
        .filter_map(|blocker| {
            let code = text(blocker.get("code"))?;
            Some(json!({"code": code, "message": text(blocker.get("message")).unwrap_or_else(|| code.clone())}))
        })
        .collect();
    let mut out = Map::new();
    out.insert("kind".into(), json!(kind));
    out.insert("version".into(), opt(text(item.get("version"))));
    out.insert("current".into(), opt(text(item.get("current"))));
    out.insert("board".into(), opt(text(item.get("board"))));
    out.insert(
        "reinstall".into(),
        json!(release && item.get("reinstall") == Some(&json!(true))),
    );
    out.insert(
        "source_change".into(),
        json!(release && item.get("source_change") == Some(&json!(true))),
    );
    out.insert("blocked_by".into(), Value::Array(blocked));
    if release {
        out.insert("notes".into(), Value::Array(release_notes(item.get("notes"))));
        out.insert("notes_url".into(), opt(github_page(item.get("notes_url"))));
    }
    Some(out)
}

/// A page on GitHub, the only links the notes carry.
fn github_page(value: Option<&Value>) -> Option<String> {
    text(value).filter(|url| url.starts_with("https://github.com/"))
}

/// A waiting release's What's Changed lines, as the check wrote them (installer/runtime/release_notes.py): each release
/// after the installed one, newest first, with its changes' titles and pull request pages.
fn release_notes(notes: Option<&Value>) -> Vec<Value> {
    records(notes)
        .filter_map(|note| {
            let version = text(note.get("version"))?;
            let changes: Vec<Value> = records(note.get("changes"))
                .filter_map(|change| {
                    let title = text(change.get("title"))?;
                    Some(json!({"title": title, "url": opt(github_page(change.get("url")))}))
                })
                .collect();
            (!changes.is_empty()).then(|| json!({"version": version, "changes": changes}))
        })
        .collect()
}

/// A manual install of the waiting release, or of a later one, ends the wait before the next check rewrites the file.
/// Installing the same release again doesn't change its version, so that install removes a reinstall item itself. An
/// item from the other feed can carry the installed version; status_body drops it once the installed build is from
/// the selected feed.
fn still_waiting(item: &Object, installed: Option<&str>) -> bool {
    let flag = |name: &str| item[name] == json!(true);
    let Some(installed) = installed.filter(|installed| !installed.is_empty()) else {
        return true;
    };
    if flag("reinstall") || flag("source_change") || item["kind"] != json!("release") {
        return true;
    }
    let version = item["version"].as_str();
    if version == Some(installed) {
        return false;
    }
    match (version.and_then(version_key), version_key(installed)) {
        (Some(waiting), Some(running)) => compare_versions(&waiting, &running) == std::cmp::Ordering::Greater,
        _ => true,
    }
}

/// A version's numbers (`\d+(?:\.\d+)*`), without leading zeros, compared as Python compares tuples of ints.
pub(super) fn version_key(version: &str) -> Option<Vec<String>> {
    let parts: Vec<&str> = version.split('.').collect();
    if parts
        .iter()
        .any(|part| part.is_empty() || !part.bytes().all(|byte| byte.is_ascii_digit()))
    {
        return None;
    }
    Some(
        parts
            .iter()
            .map(|part| {
                let trimmed = part.trim_start_matches('0');
                if trimmed.is_empty() { "0" } else { trimmed }.to_string()
            })
            .collect(),
    )
}

pub(super) fn compare_versions(left: &[String], right: &[String]) -> std::cmp::Ordering {
    for (a, b) in left.iter().zip(right) {
        let order = a.len().cmp(&b.len()).then_with(|| a.cmp(b));
        if order != std::cmp::Ordering::Equal {
            return order;
        }
    }
    left.len().cmp(&right.len())
}

/// The boards from whichever is newer: the status file's, or the last install's admission record.
fn boards<'a>(
    recorded: impl Iterator<Item = &'a Object>,
    admission: &Object,
    admitted_at: Option<String>,
) -> Vec<Object> {
    let recorded: Vec<Object> = recorded.filter_map(board).collect();
    let checked = recorded
        .iter()
        .filter_map(|board| board["checked_at"].as_str())
        .max()
        .map(str::to_string);
    let Some(admitted_at) = admitted_at.filter(|at| checked.as_ref().is_none_or(|checked| at > checked)) else {
        return recorded;
    };
    let admitted: Vec<Object> = records(admission.get("boards"))
        .filter_map(|entry| {
            let mut source = Map::new();
            for (to, from) in [
                ("id", "board"),
                ("state", "state"),
                ("firmware", "version"),
                ("build", "application"),
                ("bootloader", "bootloader_sha256"),
                ("issue_url", "issue_url"),
                ("report", "report"),
                ("detail", "detail"),
            ] {
                source.insert(to.into(), entry.get(from).cloned().unwrap_or(Value::Null));
            }
            source.insert("checked_at".into(), json!(admitted_at));
            source.insert(
                "waiting_for_firmware_update".into(),
                entry.get("waiting_for_firmware_update").cloned().unwrap_or(Value::Null),
            );
            board(&source)
        })
        .collect();
    // An install reads the THR, the mainboard, and the Boxes. A board it doesn't read, the Max 4's closed-loop drivers,
    // stays as last recorded, ahead of the Boxes.
    let id = |board: &Object| board["id"].as_str().unwrap_or("").to_string();
    let kept = recorded
        .into_iter()
        .filter(|board| !matches!(id(board).as_str(), "thr" | "mcu") && !is_box(&id(board)));
    let (boxes, others): (Vec<Object>, Vec<Object>) = admitted.into_iter().partition(|board| is_box(&id(board)));
    others.into_iter().chain(kept).chain(boxes).collect()
}

fn box_number(board_id: &str) -> Option<&str> {
    board_id
        .strip_prefix("box")
        .filter(|number| !number.is_empty() && number.bytes().all(|byte| byte.is_ascii_digit()))
}

fn is_box(board_id: &str) -> bool {
    box_number(board_id).is_some()
}

fn board(board: &Object) -> Option<Object> {
    let id = text(board.get("id"))?;
    let state = board
        .get("state")
        .and_then(Value::as_str)
        .filter(|state| BOARD_STATES.contains(state))
        .unwrap_or("unknown");
    let mut out = Map::new();
    out.insert("id".into(), json!(id));
    out.insert("state".into(), json!(state));
    for key in [
        "name",
        "firmware",
        "build",
        "pinned",
        "bootloader",
        "report",
        "detail",
        "checked_at",
    ] {
        out.insert(key.into(), opt(text(board.get(key))));
    }
    // A link too long to pass on still leads to the same form, without the filled-in report.
    let url = match board.get("issue_url") {
        Some(Value::String(url)) if url.starts_with(ISSUE_URL_PREFIX) => {
            Some(if url.chars().count() <= MAX_ISSUE_URL {
                url.clone()
            } else {
                ISSUE_FORM_URL.to_string()
            })
        }
        _ => None,
    };
    out.insert("issue_url".into(), json!(url));
    if out["name"].is_null() {
        let name = match (box_number(&id), id.as_str()) {
            (Some(number), _) => format!("Box {number}"),
            (None, "thr") => "THR".into(),
            (None, "mcu") => "Mainboard".into(),
            (None, "closed_loop") => "Closed-loop drivers".into(),
            (None, other) => other.to_string(),
        };
        out.insert("name".into(), json!(name));
    }
    out.insert(
        "waiting_for_firmware_update".into(),
        json!(board.get("waiting_for_firmware_update") == Some(&json!(true))),
    );
    Some(out)
}

/// The admission record and when it was written, or ({}, None).
fn admission() -> (Object, Option<String>) {
    match read_json(ADMISSION_FILE, MAX_STATUS_BYTES) {
        Some(Value::Object(data)) if py_equals(data.get("schema_version"), 1) => {
            match fs::metadata(host(ADMISSION_FILE)) {
                Ok(info) => (data, Some(vo_common::jobs::utc(info.mtime()))),
                Err(_) => (Object::new(), None),
            }
        }
        _ => (Object::new(), None),
    }
}

fn run(value: Option<&Value>) -> Option<Object> {
    let run = record(value);
    text(run.get("id"))?;
    let state = run
        .get("state")
        .and_then(Value::as_str)
        .filter(|state| RUN_STATES.contains(state))?;
    let state = if state == "running" && !run_active(run) {
        "interrupted"
    } else {
        state
    };
    let firmware_update = text(run.get("firmware_update"));
    let mut out = Map::new();
    out.insert("id".into(), run["id"].clone());
    out.insert("kind".into(), opt(text(run.get("kind"))));
    out.insert("state".into(), json!(state));
    out.insert("step".into(), json!(text(run.get("step")).unwrap_or_default()));
    out.insert(
        "step_label".into(),
        json!(text(run.get("step_label")).unwrap_or_default()),
    );
    out.insert("started_at".into(), opt(text(run.get("started_at"))));
    out.insert("finished_at".into(), opt(text(run.get("finished_at"))));
    out.insert("message".into(), json!(text(run.get("message")).unwrap_or_default()));
    out.insert("resumed".into(), json!(run.get("resumed") == Some(&json!(true))));
    out.insert("firmware_update".into(), json!(firmware_update.is_some()));
    out.insert("can_continue".into(), json!(can_continue(firmware_update.as_deref())));
    Some(out)
}

/// The install running now, or the last one, step by step; a running one whose process is gone was interrupted.
fn progress() -> Option<Object> {
    let data = read_json(PROGRESS_FILE, MAX_STATUS_BYTES);
    let data = record(data.as_ref());
    if !py_equals(data.get("schema"), 1) {
        return None;
    }
    let state = data
        .get("state")
        .and_then(Value::as_str)
        .filter(|state| PROGRESS_STATES.contains(state))?;
    let steps: Vec<Value> = match data.get("steps") {
        Some(Value::Array(steps)) => steps
            .iter()
            .filter_map(|step| step.as_str().filter(|step| !step.is_empty()))
            .map(|step| json!(super::util::cut(step, MAX_TEXT)))
            .take(MAX_PROGRESS_STEPS)
            .collect(),
        _ => Vec::new(),
    };
    let index = py_int(data.get("index")).filter(|index| *index >= 0 && *index as usize <= steps.len());
    let state = if state == "running" && !run_active(data) {
        "interrupted"
    } else {
        state
    };
    let log = text(data.get("log")).filter(|log| run_log_name(log));
    let origin = data
        .get("origin")
        .and_then(Value::as_str)
        .filter(|origin| PROGRESS_ORIGINS.contains(origin));
    let mut out = Map::new();
    out.insert("state".into(), json!(state));
    out.insert("origin".into(), json!(origin));
    out.insert("steps".into(), Value::Array(steps));
    out.insert("index".into(), json!(index.unwrap_or(0)));
    for key in ["detail", "from_version", "to_version", "started_at", "finished_at"] {
        out.insert(key.into(), opt(text(data.get(key))));
    }
    out.insert("log".into(), opt(log));
    Some(out)
}

/// `^valve-oil-[a-z-]+-\d{8}-\d{6}(-\d+)?\.log$` (installer/runtime/run_log.py), with `$` taking a final newline as
/// Python's `re.match` does.
fn run_log_name(name: &str) -> bool {
    let name = name.strip_suffix('\n').unwrap_or(name);
    let Some(rest) = name
        .strip_prefix("valve-oil-")
        .and_then(|rest| rest.strip_suffix(".log"))
    else {
        return false;
    };
    let digits = |text: &str, count: Option<usize>| {
        !text.is_empty()
            && text.bytes().all(|byte| byte.is_ascii_digit())
            && count.is_none_or(|count| text.len() == count)
    };
    // The kind is letters and dashes, so the date, time, and any number are the last dash-separated parts.
    let parts: Vec<&str> = rest.split('-').collect();
    for numbered in [true, false] {
        let tail = if numbered { 3 } else { 2 };
        if parts.len() < tail + 1 {
            continue;
        }
        let (kind, numbers) = parts.split_at(parts.len() - tail);
        let fits =
            digits(numbers[0], Some(8)) && digits(numbers[1], Some(6)) && (!numbered || digits(numbers[2], None));
        let kind = kind.join("-");
        if fits && !kind.is_empty() && kind.bytes().all(|byte| byte.is_ascii_lowercase() || byte == b'-') {
            return true;
        }
    }
    false
}

/// Whether the firmware update `record_id` is kept, failed, for Update now or ./install.sh to continue: its pending
/// record has this release's format, and no release found it couldn't carry it on (its "continuable").
fn can_continue(record_id: Option<&str>) -> bool {
    let Some(record_id) = record_id else {
        return false;
    };
    if host(FIRMWARE_UPDATE_RECORD).is_symlink() {
        return false;
    }
    match read_json(FIRMWARE_UPDATE_RECORD, MAX_STATUS_BYTES) {
        Some(Value::Object(record)) => {
            py_equals(record.get("schema"), 1)
                && record.get("id") == Some(&json!(record_id))
                && record.get("state") == Some(&json!("failed"))
                && record.get("continuable") != Some(&json!(false))
        }
        _ => false,
    }
}

pub fn run_active(run: &Object) -> bool {
    if run.get("state") != Some(&json!("running")) {
        return false;
    }
    let boot = vo_common::jobs::boot_id();
    same_text(run.get("boot_id"), boot.as_deref()) && py_int(run.get("pid")).is_some_and(vo_common::jobs::alive)
}

/// The release the macros the installer put in Klipper's config carry; QIDI's firmware update deletes them.
fn installed_release() -> Option<String> {
    let bytes = fs::read(host(MACRO_GLOBALS)).ok()?;
    let content = String::from_utf8(bytes).ok()?;
    let content = content.replace("\r\n", "\n").replace('\r', "\n");
    for line in content.split_inclusive('\n') {
        if let Some(value) = line.strip_prefix("variable_package_version:") {
            let value = vo_common::pytext::strip(value).trim_matches('"').trim_matches('\'');
            return text(Some(&json!(value)));
        }
    }
    None
}

/// QIDI's record of the firmware it installed, by board.
pub fn firmware_manifest() -> Option<Value> {
    read_json(FIRMWARE_MANIFEST, MAX_STATUS_BYTES)
}

fn qidi_firmware(manifest: Option<&Value>) -> Option<String> {
    text(manifest?.get("SOC")?.as_object()?.get("version"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn run_log_names_are_the_installers() {
        assert!(run_log_name("valve-oil-install-20261118-091402.log"));
        assert!(run_log_name("valve-oil-update-now-20261118-091402-2.log"));
        assert!(!run_log_name("../../config/printer.cfg"));
        assert!(!run_log_name("valve-oil-Install-20261118-091402.log"));
        assert!(!run_log_name("valve-oil-install-2026111-091402.log"));
    }

    #[test]
    fn versions_compare_as_tuples_of_numbers() {
        let key = |text: &str| version_key(text).unwrap();
        use std::cmp::Ordering::*;
        assert_eq!(compare_versions(&key("26.11.12.1"), &key("26.11.11.3")), Greater);
        assert_eq!(compare_versions(&key("26.11.9.1"), &key("26.11.11.3")), Less);
        assert_eq!(compare_versions(&key("26.11"), &key("26.11.0")), Less);
        assert_eq!(compare_versions(&key("026.1"), &key("26.1")), Equal);
        assert!(version_key("26.11.x").is_none());
        assert!(version_key("").is_none());
    }

    #[test]
    fn boards_are_named() {
        let named = board(&json!({"id": "box2", "state": "nope"}).as_object().unwrap().clone()).unwrap();
        assert_eq!(
            (named["name"].as_str(), named["state"].as_str()),
            (Some("Box 2"), Some("unknown"))
        );
        let other = board(&json!({"id": "boxer"}).as_object().unwrap().clone()).unwrap();
        assert_eq!(other["name"], "boxer");
        assert!(board(&json!({"id": ""}).as_object().unwrap().clone()).is_none());
    }
}
