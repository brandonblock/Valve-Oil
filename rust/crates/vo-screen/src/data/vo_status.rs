//! Valve Oil's status (`GET api/status` on the status service), read as VO UI's `qidi/vo-status.ts` reads it, for the
//! parts the VO screen shows: the release and firmware, what's waiting, Update now and Check now with the printer's
//! reasons when they can't start, automatic and experimental updates, the install's steps, the last update's result,
//! uninstall, and which app owns the touchscreen. Missing or unreadable fields read as unknown, as VO UI's do.
//!
//! The wording is VO UI's English (`ui/src/i18n/locales/en/updates.json` and `settings.json`).

use serde_json::Value;

/// The status schema VO UI understands; another means the status isn't available.
pub const SCHEMA: u64 = 1;
/// How often the status is asked for while a screen shows it, and while an update or check runs (VO UI's
/// `voStatusPollInterval`).
pub const POLL_IDLE_SECS: f64 = 10.0;
pub const POLL_BUSY_SECS: f64 = 2.0;
pub const POLL_RECONNECT_SECS: f64 = 3.0;
/// Failed polls in a row before a status shown is dropped, when no update runs.
pub const FAILURES_BEFORE_UNAVAILABLE: u32 = 3;
/// How long a finished update's success is shown.
pub const SUCCESS_SHOWN_SECS: f64 = 24.0 * 3600.0;

/// A reason the printer gives for refusing an action.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Blocker {
    pub code: String,
    pub message: String,
}

/// Whether an action would start now, and every reason it wouldn't.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Allowed {
    pub allowed: bool,
    pub blocked_by: Vec<Blocker>,
}

/// Something waiting to be installed.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Pending {
    pub kind: String,
    pub version: Option<String>,
    pub current: Option<String>,
    pub board: Option<String>,
    pub reinstall: bool,
}

/// An update run as the status records it.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Run {
    pub id: String,
    pub kind: String,
    pub state: String,
    pub step: String,
    pub step_label: String,
    pub started_at: Option<f64>,
    pub finished_at: Option<f64>,
    pub message: String,
    pub resumed: bool,
    pub firmware_update: Option<bool>,
    pub can_continue: Option<bool>,
}

/// What the status service ran for a UI: Update now, Uninstall, or a touchscreen switch.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Job {
    pub id: String,
    /// `update_now`, `uninstall`, or `screen`.
    pub kind: String,
    /// `running`, `succeeded`, or `failed`.
    pub state: String,
    pub started_at: Option<f64>,
    pub finished_at: Option<f64>,
    pub message: String,
    pub run_id: Option<String>,
}

/// An install's steps (installer/runtime/progress.py), however it was started.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Progress {
    /// `running`, `succeeded`, `failed`, `interrupted`, or `handed_off`.
    pub state: String,
    pub origin: Option<String>,
    pub steps: Vec<String>,
    /// 1-based place of the current step; 0 before the first.
    pub index: usize,
    pub detail: Option<String>,
    pub from_version: Option<String>,
    pub to_version: Option<String>,
    pub started_at: Option<f64>,
    pub finished_at: Option<f64>,
}

/// Which app owns the touchscreen, and switching (POST api/screen).
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Screen {
    /// `valve_oil` or `qidi`.
    pub selected: String,
    pub installed: bool,
    pub running: Option<String>,
    pub fallback: bool,
    pub switch_to: String,
    pub switch: Allowed,
}

/// A USB drive with Valve Oil for this printer (`usb_drive`, vo-services status/usb_drive.rs), and whether
/// POST api/usb-install would start its installer now.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct UsbDrive {
    pub zip: String,
    /// The drive's release, as its package names it.
    pub release: String,
    /// `newer`, `same`, or `older` than the installed release; None when either can't be read.
    pub compared: Option<String>,
    /// `ready`, `checking`, `busy`, `mixed`, or `older`.
    pub state: String,
    pub start: Allowed,
}

/// The service's `usb_drive`, or None without a drive (or from a service without it).
pub fn parse_usb_drive(v: &Value) -> Option<UsbDrive> {
    let zip = opt_text(&v["zip"])?;
    let state = v["state"].as_str().filter(|s| ["ready", "checking", "busy", "mixed", "older"].contains(s))?;
    let compared = v["compared"].as_str().filter(|c| ["newer", "same", "older"].contains(c)).map(String::from);
    let blocked_by = blockers(&v["blocked_by"]);
    Some(UsbDrive {
        zip,
        release: text(&v["release"]),
        compared,
        state: state.into(),
        start: Allowed { allowed: v["allowed"] == Value::Bool(true) && blocked_by.is_empty(), blocked_by },
    })
}

/// The printer's clock as the status service says it (`clock` in `GET api/status`, vo-services status/clock.rs).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Clock {
    pub twelve_hour: bool,
    /// It follows the printer's time zone, rather than a clock someone picked.
    pub follows_zone: bool,
    /// The clock the time zone gives is 12-hour.
    pub zone_twelve_hour: bool,
}

/// The service's `clock` block, or None when it isn't one.
pub fn parse_clock(v: &Value) -> Option<Clock> {
    let hours = |v: &Value| v.as_u64().filter(|h| *h == 12 || *h == 24).map(|h| h == 12);
    Some(Clock {
        twelve_hour: hours(&v["hours"])?,
        follows_zone: v["follows_zone"].as_bool()?,
        zone_twelve_hour: hours(&v["zone_hours"])?,
    })
}

/// The update window's hours.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Window {
    pub start: u32,
    pub end: u32,
}

/// The status, as far as the VO screen reads it.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Status {
    pub release: Option<String>,
    pub channel: Option<String>,
    pub commit: Option<String>,
    pub printer_name: Option<String>,
    pub firmware: Option<String>,
    pub target_firmware: Option<String>,
    pub auto_update: Option<bool>,
    pub experimental: Option<bool>,
    pub source_checked: Option<bool>,
    pub window: Option<Window>,
    pub checked_at: Option<f64>,
    pub check_result: Option<String>,
    pub check_message: String,
    pub check_running: bool,
    pub check_now: Option<Allowed>,
    /// The check Check now started last: (state, started_at, error).
    pub check_now_last: Option<(String, Option<String>, Option<String>)>,
    pub check_at_text: Option<String>,
    pub pending: Vec<Pending>,
    pub run: Option<Run>,
    pub progress: Option<Progress>,
    pub job: Option<Job>,
    pub busy: bool,
    pub printer_busy: bool,
    pub update_now: Option<Allowed>,
    pub uninstall: Option<Allowed>,
    pub screen: Option<Screen>,
    pub usb_drive: Option<UsbDrive>,
    pub clock: Option<Clock>,
}

fn text(v: &Value) -> String {
    v.as_str().unwrap_or("").to_string()
}

fn opt_text(v: &Value) -> Option<String> {
    v.as_str().filter(|s| !s.is_empty()).map(String::from)
}

fn opt_bool(v: &Value) -> Option<bool> {
    v.as_bool()
}

fn opt_time(v: &Value) -> Option<f64> {
    v.as_str().and_then(parse_time)
}

/// The printer's reasons (`blocked_by`): entries without a code are skipped, and a missing message is the code.
pub fn blockers(v: &Value) -> Vec<Blocker> {
    v.as_array()
        .into_iter()
        .flatten()
        .filter_map(|b| {
            let code = opt_text(&b["code"])?;
            let message = opt_text(&b["message"]).unwrap_or_else(|| code.clone());
            Some(Blocker { code, message })
        })
        .collect()
}

fn allowed(v: &Value) -> Option<Allowed> {
    let allowed = v["allowed"].as_bool()?;
    Some(Allowed { allowed, blocked_by: blockers(&v["blocked_by"]) })
}

fn parse_run(v: &Value) -> Option<Run> {
    let id = opt_text(&v["id"])?;
    let state = v["state"].as_str().filter(|s| ["running", "succeeded", "failed", "interrupted"].contains(s))?;
    let kind = v["kind"].as_str().filter(|k| ["update_now", "automatic", "install"].contains(k)).unwrap_or("other");
    Some(Run {
        id,
        kind: kind.into(),
        state: state.into(),
        step: text(&v["step"]),
        step_label: text(&v["step_label"]),
        started_at: opt_time(&v["started_at"]),
        finished_at: opt_time(&v["finished_at"]),
        message: text(&v["message"]),
        resumed: v["resumed"] == Value::Bool(true),
        firmware_update: opt_bool(&v["firmware_update"]),
        can_continue: opt_bool(&v["can_continue"]),
    })
}

/// A job as the status or a POST's `{"job": ...}` holds it.
pub fn parse_job(v: &Value) -> Option<Job> {
    let id = opt_text(&v["id"])?;
    let state = v["state"].as_str().filter(|s| ["running", "succeeded", "failed"].contains(s))?;
    let kind =
        v["kind"].as_str().filter(|k| ["uninstall", "screen", "usb_install"].contains(k)).unwrap_or("update_now");
    Some(Job {
        id,
        kind: kind.into(),
        state: state.into(),
        started_at: opt_time(&v["started_at"]),
        finished_at: opt_time(&v["finished_at"]),
        message: text(&v["message"]),
        run_id: opt_text(&v["run_id"]),
    })
}

fn parse_progress(v: &Value) -> Option<Progress> {
    let state =
        v["state"].as_str().filter(|s| ["running", "succeeded", "failed", "interrupted", "handed_off"].contains(s))?;
    let steps: Vec<String> = v["steps"].as_array().into_iter().flatten().filter_map(opt_text).collect::<Vec<_>>();
    let index = v["index"].as_u64().map(|i| i as usize).filter(|i| *i <= steps.len()).unwrap_or(0);
    let origin = v["origin"].as_str().filter(|o| ["ssh", "usb", "automatic", "firmware_update"].contains(o));
    Some(Progress {
        state: state.into(),
        origin: origin.map(String::from),
        steps,
        index,
        detail: opt_text(&v["detail"]),
        from_version: opt_text(&v["from_version"]),
        to_version: opt_text(&v["to_version"]),
        started_at: opt_time(&v["started_at"]),
        finished_at: opt_time(&v["finished_at"]),
    })
}

fn parse_screen(v: &Value) -> Option<Screen> {
    let app = |v: &Value| v.as_str().filter(|a| *a == "valve_oil" || *a == "qidi").map(String::from);
    let selected = app(&v["selected"])?;
    let change = &v["switch"];
    let blocked_by = blockers(&change["blocked_by"]);
    let other = if selected == "valve_oil" { "qidi" } else { "valve_oil" };
    Some(Screen {
        installed: v["installed"] == Value::Bool(true),
        running: app(&v["running"]),
        fallback: v["fallback"].is_object(),
        switch_to: app(&change["to"]).unwrap_or_else(|| other.into()),
        switch: Allowed { allowed: change["allowed"] == Value::Bool(true) && blocked_by.is_empty(), blocked_by },
        selected,
    })
}

/// Reads the status, or None when it isn't one VO UI understands (another schema, or not an object).
pub fn parse(v: &Value) -> Option<Status> {
    if !v.is_object() || v["schema"].as_u64() != Some(SCHEMA) {
        return None;
    }
    let (release, printer, auto, check) = (&v["release"], &v["printer"], &v["auto_update"], &v["check"]);
    let run = parse_run(&v["run"]);
    let progress = parse_progress(&v["progress"]);
    let job = parse_job(&v["job"]);
    let last = &v["check_now"]["last"];
    let check_now_last = last["state"]
        .as_str()
        .filter(|s| ["running", "done", "failed"].contains(s))
        .map(|s| (s.to_string(), opt_text(&last["started_at"]), opt_text(&last["error"])));
    let window = match (&auto["window"]["start"], &auto["window"]["end"]) {
        (Value::Number(s), Value::Number(e)) => match (s.as_u64(), e.as_u64()) {
            (Some(s), Some(e)) if s < 24 && e < 24 && s != e => Some(Window { start: s as u32, end: e as u32 }),
            _ => None,
        },
        _ => None,
    };
    let screen_job_running = job.as_ref().is_some_and(|j| j.kind == "screen" && j.state == "running");
    let busy = (v["busy"] == Value::Bool(true) && !screen_job_running)
        || run.as_ref().is_some_and(|r| r.state == "running")
        || job.as_ref().is_some_and(|j| j.state == "running" && j.kind != "screen")
        || progress.as_ref().is_some_and(|p| p.state == "running");
    Some(Status {
        release: opt_text(&release["installed"]),
        channel: opt_text(&release["channel"]),
        commit: opt_text(&release["commit"]),
        printer_name: opt_text(&printer["name"]),
        firmware: opt_text(&printer["firmware"]),
        target_firmware: opt_text(&printer["target_firmware"]),
        auto_update: opt_bool(&auto["enabled"]),
        experimental: opt_bool(&auto["experimental"]),
        source_checked: opt_bool(&auto["source_checked"]),
        window,
        checked_at: opt_time(&check["at"]),
        check_at_text: opt_text(&check["at"]),
        check_result: opt_text(&check["result"]),
        check_message: text(&check["message"]),
        check_running: check["running"] == Value::Bool(true)
            || check_now_last.as_ref().is_some_and(|(s, _, _)| s == "running"),
        check_now: allowed(&v["check_now"]),
        check_now_last,
        pending: v["pending"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|p| {
                let kind = p["kind"].as_str().filter(|k| ["release", "firmware", "board"].contains(k))?;
                Some(Pending {
                    kind: kind.into(),
                    version: opt_text(&p["version"]),
                    current: opt_text(&p["current"]),
                    board: opt_text(&p["board"]),
                    reinstall: p["reinstall"] == Value::Bool(true),
                })
            })
            .collect(),
        run,
        progress,
        job,
        busy,
        printer_busy: v["printer_busy"] == Value::Bool(true),
        update_now: allowed(&v["update_now"]),
        uninstall: allowed(&v["uninstall"]),
        screen: parse_screen(&v["screen"]),
        usb_drive: parse_usb_drive(&v["usb_drive"]),
        clock: parse_clock(&v["clock"]),
    })
}

/// `2026-12-06T10:42:07Z`, with optional fractions and a `+HH:MM` offset, as seconds since the epoch.
pub fn parse_time(s: &str) -> Option<f64> {
    let s = s.trim();
    let (date, rest) = s.split_once(['T', ' '])?;
    let mut d = date.split('-');
    let (y, mo, day): (i64, i64, i64) = (d.next()?.parse().ok()?, d.next()?.parse().ok()?, d.next()?.parse().ok()?);
    let (clock, offset) = if let Some(c) = rest.strip_suffix('Z').or_else(|| rest.strip_suffix('z')) {
        (c, 0)
    } else if let Some(at) = rest.rfind(['+', '-']).filter(|at| *at >= 8) {
        let (c, off) = rest.split_at(at);
        let sign = if off.starts_with('-') { -1 } else { 1 };
        let (oh, om) = off[1..].split_once(':').unwrap_or((&off[1..3.min(off.len())], "0"));
        (c, sign * (oh.parse::<i64>().ok()? * 3600 + om.parse::<i64>().ok()? * 60))
    } else {
        (rest, 0)
    };
    let mut t = clock.split(':');
    let (h, m): (i64, i64) = (t.next()?.parse().ok()?, t.next()?.parse().ok()?);
    let sec: f64 = t.next().unwrap_or("0").parse().ok()?;
    // Days from the civil date (Howard Hinnant's days_from_civil).
    let yy = if mo <= 2 { y - 1 } else { y };
    let era = if yy >= 0 { yy } else { yy - 399 } / 400;
    let yoe = yy - era * 400;
    let doy = (153 * (mo + if mo > 2 { -3 } else { 9 }) + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + doe - 719468;
    Some((days * 86400 + h * 3600 + m * 60 - offset) as f64 + sec)
}

// ---- what the screen shows ----

/// What Update now would do.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UpdateAction {
    Continue,
    Install,
    Finish,
}

/// VO UI's `VoUpdateNowView`.
#[derive(Clone, Debug, PartialEq)]
pub struct UpdateNow {
    pub offered: bool,
    pub action: UpdateAction,
    pub allowed: bool,
    pub blocked_by: Vec<Blocker>,
}

/// VO UI's `VoUpdateView`: the update running now, or the last one's result.
#[derive(Clone, Debug, PartialEq)]
pub struct Update {
    pub id: String,
    pub kind: String,
    /// `running`, `succeeded`, `failed`, or `interrupted`.
    pub state: String,
    pub firmware: bool,
    pub can_continue: bool,
    pub step_label: String,
    pub message: String,
    pub resumed: bool,
    pub finished_at: Option<f64>,
}

const FIRMWARE_STEPS: [&str; 7] = ["stage", "closed_loop", "stop_services", "soc", "update_folder", "finish", "resume"];

fn is_firmware_run(run: &Run) -> bool {
    run.firmware_update.unwrap_or_else(|| {
        FIRMWARE_STEPS.contains(&run.step.as_str())
            || (run.step == "install" && run.step_label.contains("QIDI firmware"))
            || (run.step == "boards" && (run.kind != "automatic" || run.message.contains("./install.sh")))
    })
}

impl Status {
    /// A dev build's short commit, or "" for one that doesn't say; None for a release.
    pub fn dev_build(&self) -> Option<&str> {
        (self.channel.as_deref() == Some("dev")).then(|| self.commit.as_deref().unwrap_or(""))
    }

    /// Experimental updates were just turned on and no check has read the dev feed yet.
    pub fn source_changed(&self) -> bool {
        self.experimental == Some(true) && self.channel.as_deref() != Some("dev") && self.source_checked == Some(false)
    }

    /// VO UI's `updateView`.
    pub fn update(&self) -> Option<Update> {
        let job = self.job.as_ref().filter(|j| j.kind == "update_now");
        let named = matches!((&self.run, job), (Some(r), Some(j)) if j.run_id.as_deref() == Some(r.id.as_str()));
        let current = self.run.as_ref().filter(|r| {
            named || !matches!((job.and_then(|j| j.started_at), r.started_at), (Some(js), Some(rs)) if rs < js)
        });
        if let Some(run) = current {
            let state = if self.busy { "running".to_string() } else { run.state.clone() };
            let stopped = state != "running" && (run.state == "interrupted" || run.state == "failed");
            let can_continue =
                state == "failed" && run.state == "failed" && run.can_continue.unwrap_or(is_firmware_run(run));
            let own_log = job.is_some_and(|j| {
                named
                    || match (j.started_at, run.started_at) {
                        (Some(js), Some(rs)) => rs >= js && j.finished_at.is_none_or(|jf| rs <= jf),
                        _ => true,
                    }
            });
            let job_failed = job.filter(|j| own_log && j.state == "failed").map(|j| j.message.clone());
            return Some(Update {
                id: run.id.clone(),
                kind: run.kind.clone(),
                firmware: is_firmware_run(run),
                can_continue,
                step_label: if run.state == "running" || stopped { run.step_label.clone() } else { String::new() },
                message: if run.message.is_empty() { job_failed.unwrap_or_default() } else { run.message.clone() },
                resumed: run.resumed,
                finished_at: if state == "running" { None } else { run.finished_at },
                state,
            });
        }
        let job = job?;
        let state = if self.busy { "running".to_string() } else { job.state.clone() };
        Some(Update {
            id: job.id.clone(),
            kind: "update_now".into(),
            firmware: false,
            can_continue: false,
            step_label: String::new(),
            message: if state == "failed" { job.message.clone() } else { String::new() },
            resumed: false,
            finished_at: if state == "running" { None } else { job.finished_at },
            state,
        })
    }

    /// VO UI's `updateNowView`.
    pub fn update_now_view(&self) -> UpdateNow {
        let update = self.update();
        let waiting = !self.pending.is_empty() || self.source_changed();
        let unfinished = update.as_ref().is_some_and(|u| u.state == "failed" || u.state == "interrupted");
        let mut blocked_by = match &self.update_now {
            Some(live) => live.blocked_by.clone(),
            None => {
                let mut b = Vec::new();
                if self.busy {
                    b.push(Blocker {
                        code: "run_in_progress".into(),
                        message: "another update is still running".into(),
                    });
                }
                if self.printer_busy {
                    b.push(Blocker { code: "printing".into(), message: "a print is running or paused".into() });
                }
                b
            }
        };
        if self.busy && !blocked_by.iter().any(|b| b.code == "run_in_progress") {
            blocked_by.insert(
                0,
                Blocker { code: "run_in_progress".into(), message: "another update is still running".into() },
            );
        }
        let action = if update.as_ref().is_some_and(|u| u.can_continue) {
            UpdateAction::Continue
        } else if waiting {
            UpdateAction::Install
        } else {
            UpdateAction::Finish
        };
        UpdateNow {
            offered: waiting || unfinished,
            action,
            allowed: self.update_now.as_ref().is_none_or(|u| u.allowed) && blocked_by.is_empty(),
            blocked_by,
        }
    }

    /// Check now: (whether it can start now, its reasons other than a check running, why the last one failed).
    pub fn check_now_view(&self) -> Option<(bool, Vec<Blocker>, Option<String>)> {
        let c = self.check_now.as_ref()?;
        let (state, started, error) = self.check_now_last.clone().unwrap_or_default();
        let since = matches!((&started, &self.check_at_text), (Some(s), Some(at)) if at >= s);
        let failed = (state == "failed" && !since).then(|| error.unwrap_or_default());
        let blocked = c.blocked_by.iter().filter(|b| b.code != "check_running").cloned().collect();
        Some((c.allowed && !self.check_running, blocked, failed))
    }

    /// The last check's error, when it failed (a dev build's isn't reported, as VO UI's `checkFailed`).
    pub fn check_failed(&self) -> Option<String> {
        let dev = self.channel.as_deref() == Some("dev");
        (self.check_result.as_deref() == Some("failed") && (!dev || self.experimental.is_some()))
            .then(|| self.check_message.clone())
    }

    /// What's waiting, one line each, as VO UI's `waitingText`.
    pub fn waiting_lines(&self) -> Vec<String> {
        self.pending
            .iter()
            .map(|p| match p.kind.as_str() {
                "release" if p.reinstall => {
                    "Valve Oil needs to be installed again (its files on the printer are missing or changed)".into()
                }
                "release" => match (&p.version, &p.current) {
                    (None, _) => "A new Valve Oil release".into(),
                    (Some(v), Some(c)) => format!("Valve Oil {v} (this printer has {c})"),
                    (Some(v), None) => format!("Valve Oil {v}"),
                },
                "firmware" => match (&p.version, &p.current) {
                    (None, _) => "A QIDI firmware update".into(),
                    (Some(v), Some(c)) => format!("QIDI firmware {v} (this printer has {c})"),
                    (Some(v), None) => format!("QIDI firmware {v}"),
                },
                _ => match board_name(p.board.as_deref()) {
                    Some(name) => format!("New firmware for {name}"),
                    None => "New firmware for a board".into(),
                },
            })
            .collect()
    }

    /// The confirmation Update now asks, and whether it's a strong one (VO UI's `confirmText`).
    pub fn confirm_text(&self) -> (String, bool) {
        let view = self.update_now_view();
        let release = self.pending.iter().find(|p| p.kind == "release");
        let firmware_waiting = self.pending.iter().any(|p| p.kind != "release");
        match view.action {
            UpdateAction::Continue => (CONFIRM_CONTINUE.into(), true),
            UpdateAction::Finish => (CONFIRM_FINISH.into(), true),
            _ if firmware_waiting => (CONFIRM_FIRMWARE.into(), true),
            _ => match release {
                Some(Pending { reinstall: true, version: Some(v), .. }) => (
                    format!("Install Valve Oil {v} again now? Its files on the printer are missing or changed. Klipper restarts while it installs, so the printer can't be used for a few minutes."),
                    false,
                ),
                Some(Pending { reinstall: false, version: Some(v), .. }) => (
                    format!("Install Valve Oil {v} now? Klipper restarts while it installs, so the printer can't be used for a few minutes."),
                    false,
                ),
                _ => ("Install the latest Valve Oil release now? Klipper restarts while it installs, so the printer can't be used for a few minutes.".into(), false),
            },
        }
    }
}

const CONFIRM_CONTINUE: &str = "Continue the QIDI firmware update that stopped? The printer can't be used until the update finishes, which can take a while. Don't turn the printer off until the update finishes.";
const CONFIRM_FINISH: &str = "Finish the update that stopped? The printer can't be used until it finishes, which can take a while. Don't turn the printer off until the update finishes.";
const CONFIRM_FIRMWARE: &str = "Install everything that's waiting now, including QIDI firmware and board firmware? The printer can't be used until the update finishes, which can take a while. Don't turn the printer off until the update finishes.";

/// VO UI's names for the boards it knows.
pub fn board_name(id: Option<&str>) -> Option<String> {
    let id = id?;
    Some(match id {
        "thr" => "THR".into(),
        "mcu" => "the mainboard".into(),
        "closed_loop" => "the closed-loop motor drivers".into(),
        b if b.starts_with("box") && b[3..].parse::<u32>().is_ok() => format!("Box {}", &b[3..]),
        b => b.into(),
    })
}

/// The printer's text as a sentence: capitalized, ending in a full stop (VO UI's `voSentence`).
pub fn sentence(s: &str) -> String {
    let t = s.trim();
    let mut chars = t.chars();
    let Some(first) = chars.next() else { return String::new() };
    let mut out: String = first.to_uppercase().chain(chars).collect();
    if !out.ends_with(['.', '!', '?']) {
        out.push('.');
    }
    out
}

/// Why the USB drive's installer can't start now, as the approved mockup words it; None while it can, or while the
/// drive is still being checked (the card says so itself).
pub fn usb_reason(st: &Status, d: &UsbDrive) -> Option<String> {
    match d.state.as_str() {
        "older" => {
            return Some(match &st.release {
                Some(installed) => format!("Older than the installed {installed}"),
                None => "Older than the installed release".into(),
            })
        }
        "mixed" => {
            return Some(
                "This drive mixes Valve Oil releases. Empty its QD_Update folder and extract the download again."
                    .into(),
            )
        }
        _ => {}
    }
    let shown: Vec<&Blocker> = d.start.blocked_by.iter().filter(|b| b.code != "usb_checking").collect();
    if shown.is_empty() {
        return None;
    }
    let texts: Vec<String> = shown
        .iter()
        .map(|b| match b.code.as_str() {
            "printing" => "A print is running".to_string(),
            "heaters_on" => "A heater is on".to_string(),
            "run_in_progress" | "installer_busy" => "Another update is running".to_string(),
            "check_running" => "Valve Oil is checking for updates".to_string(),
            "usb_installer_running" => "The USB installer is already running".to_string(),
            "firmware_update_pending" => {
                "A QIDI firmware update hasn't finished. Finish it with Update now first".into()
            }
            "printer_state_unknown" => "Klipper hasn't said whether the printer is idle".to_string(),
            "installer_missing" => "Valve Oil's installer is missing from the printer".to_string(),
            _ => sentence(&b.message).trim_end_matches('.').to_string(),
        })
        .collect();
    let mut seen = Vec::new();
    for t in texts {
        if !seen.contains(&t) {
            seen.push(t);
        }
    }
    Some(seen.join(". "))
}

/// Update now's and Check now's reasons in VO UI's words (`updates.blocked`).
pub fn update_blocked_text(blocked_by: &[Blocker]) -> String {
    reasons(blocked_by, "Not available right now.", |b| {
        Some(match b.code.as_str() {
            "run_in_progress" => "Available once the running update finishes.",
            "installer_busy" => "Valve Oil is checking for updates or installing. Available once it finishes.",
            "check_running" => "Valve Oil is checking for updates. Available once the check finishes.",
            "printing" => "A print is running or paused. Available once it finishes.",
            "heaters_on" => "A heater is on. Available once every heater is off.",
            "printer_state_unknown" => "Klipper hasn't said whether the printer is idle. Available once it's ready.",
            "installer_missing" => {
                "Valve Oil's installer is missing from the printer. Install Valve Oil again to use Update now."
            }
            _ => return None,
        })
    })
}

/// Uninstall's reasons (`updates.uninstall.blocked`, then Update now's).
pub fn uninstall_blocked_text(blocked_by: &[Blocker]) -> String {
    let own = |b: &Blocker| match b.code.as_str() {
        "firmware_update_pending" => Some("A QIDI firmware update hasn't finished. Finish it with Update now first."),
        "installer_missing" => Some("Valve Oil's installer is missing from the printer. Uninstall over SSH instead."),
        _ => None,
    };
    if blocked_by.is_empty() {
        return "Not available right now.".into();
    }
    blocked_by
        .iter()
        .map(|b| match own(b) {
            Some(t) => t.to_string(),
            None => update_blocked_text(std::slice::from_ref(b)),
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// The touchscreen switch's reasons (`settings.touchscreen.blocked`).
pub fn screen_blocked_text(blocked_by: &[Blocker]) -> String {
    reasons(blocked_by, "Can't switch right now.", |b| {
        Some(match b.code.as_str() {
            "printing" => "A print is running, paused, or starting. Switch once it finishes.",
            "printer_state_unknown" => "The printer didn't say whether a print is running. Try again in a moment.",
            "run_in_progress" => "A Valve Oil update or uninstall is running. Switch once it finishes.",
            "installer_busy" => "Valve Oil's installer is running. Switch once it finishes.",
            "check_running" => "Valve Oil is checking for updates. Switch once it finishes.",
            "firmware_update_pending" => {
                "A QIDI firmware update hasn't finished. Finish it from Valve Oil's updates first."
            }
            "vo_screen_unavailable" => "The VO screen isn't on this printer.",
            "installer_missing" => "Valve Oil's installer is missing from the printer.",
            _ => return None,
        })
    })
    .replace("Not available now: ", "Can't switch now: ")
}

fn reasons(blocked_by: &[Blocker], none: &str, worded: impl Fn(&Blocker) -> Option<&'static str>) -> String {
    if blocked_by.is_empty() {
        return none.into();
    }
    blocked_by
        .iter()
        .map(|b| match worded(b) {
            Some(t) => t.to_string(),
            None if b.code == "recovery_required" => sentence(&b.message),
            None => format!("Not available now: {}.", b.message),
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// A failed request's text: the service's `error`, else its status.
pub fn error_text(status: u16, body: &Value) -> String {
    opt_text(&body["error"]).unwrap_or_else(|| if status == 0 { "No answer".into() } else { format!("{status}") })
}

/// "Updating Valve Oil from 26.11.30.1 to 26.12.06.1" (VO UI's `installTitle`).
pub fn install_title(p: &Progress) -> String {
    match (&p.from_version, &p.to_version) {
        (Some(f), Some(t)) if f != t => format!("Updating Valve Oil from {f} to {t}"),
        (Some(_), Some(t)) => format!("Installing Valve Oil {t} again"),
        (Some(_), None) => "Installing Valve Oil again".into(),
        (None, Some(t)) => format!("Installing Valve Oil {t}"),
        (None, None) => "Installing Valve Oil".into(),
    }
}

/// How an install was started (`updates.install.origin`).
pub fn origin_text(origin: Option<&str>) -> &'static str {
    match origin {
        Some("ssh") => "Started over SSH",
        Some("usb") => "Started from a USB drive",
        Some("automatic") => "Started by automatic updates",
        Some("firmware_update") => "Continuing after the QIDI firmware update",
        _ => "Valve Oil installer",
    }
}

/// `fmtElapsed`: "4:05" or "1:04:05".
pub fn elapsed(secs: f64) -> String {
    let total = secs.max(0.0).floor() as u64;
    let (h, m, s) = (total / 3600, (total % 3600) / 60, total % 60);
    if h > 0 {
        format!("{h}:{m:02}:{s:02}")
    } else {
        format!("{m}:{s:02}")
    }
}

/// An update's result headline (`updates.progress.result`).
pub fn result_title(u: &Update) -> String {
    if u.state == "failed" && u.firmware {
        return "The QIDI firmware update didn't finish".into();
    }
    let what = match (u.state.as_str(), u.kind.as_str()) {
        ("succeeded", "automatic") => "The automatic update finished",
        ("succeeded", "install") => "The Valve Oil installer finished",
        ("succeeded", _) => "The update finished",
        ("failed", "automatic") => "The automatic update failed",
        ("failed", "install") => "The Valve Oil installer failed",
        ("failed", _) => "The update failed",
        (_, "automatic") => "The automatic update stopped before it finished",
        (_, "install") => "The Valve Oil installer stopped before it finished",
        _ => "The update stopped before it finished",
    };
    what.into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_usb_drive_reads_as_vo_ui_would_and_says_why_it_cant_start() {
        assert_eq!(parse_usb_drive(&Value::Null), None);
        let v = serde_json::json!({"zip": "QD_MAX4_ValveOil_26.12.11.1.zip", "release": "26.12.11.1",
            "version": "26.12.11.1", "compared": "newer", "state": "ready", "allowed": true, "blocked_by": []});
        let d = parse_usb_drive(&v).unwrap();
        assert!(d.start.allowed && d.compared.as_deref() == Some("newer"));
        let st = Status { release: Some("26.12.10.1".into()), ..Status::default() };
        assert_eq!(usb_reason(&st, &d), None);
        let older = UsbDrive { state: "older".into(), ..d.clone() };
        assert_eq!(usb_reason(&st, &older).as_deref(), Some("Older than the installed 26.12.10.1"));
        let blocked = |codes: &[&str]| UsbDrive {
            state: "ready".into(),
            start: Allowed {
                allowed: false,
                blocked_by: codes
                    .iter()
                    .map(|c| Blocker { code: c.to_string(), message: format!("{c} here") })
                    .collect(),
            },
            ..d.clone()
        };
        assert_eq!(
            usb_reason(&st, &blocked(&["printing", "heaters_on"])).as_deref(),
            Some("A print is running. A heater is on")
        );
        assert_eq!(usb_reason(&st, &blocked(&["usb_checking"])), None);
        assert_eq!(usb_reason(&st, &blocked(&["recovery_required"])).as_deref(), Some("Recovery_required here"));
        // A refusal the service gives isn't hidden by an `allowed` that says otherwise.
        let v = serde_json::json!({"zip": "z.zip", "state": "ready", "allowed": true,
            "blocked_by": [{"code": "printing", "message": "a print"}]});
        assert!(!parse_usb_drive(&v).unwrap().start.allowed);
        assert_eq!(
            parse_job(&serde_json::json!({"id": "a", "kind": "usb_install", "state": "failed"})).unwrap().kind,
            "usb_install"
        );
    }
    use serde_json::json;

    fn status(extra: Value) -> Status {
        let mut v = json!({
            "schema": 1,
            "release": {"installed": "26.12.06.1", "channel": "release"},
            "printer": {"name": "QIDI Max 4", "firmware": "01.01.07.02"},
            "auto_update": {"enabled": true, "experimental": false, "window": {"start": 2, "end": 6}},
            "check": {"at": "2026-12-06T10:00:00Z", "result": "ok", "running": false},
            "check_now": {"allowed": true, "blocked_by": [], "last": null},
            "pending": [], "busy": false, "printer_busy": false,
            "update_now": {"allowed": true, "blocked_by": []},
            "uninstall": {"allowed": true, "blocked_by": []},
        });
        for (k, val) in extra.as_object().unwrap() {
            v[k] = val.clone();
        }
        parse(&v).unwrap()
    }

    #[test]
    fn reads_the_status() {
        let s = status(json!({}));
        assert_eq!(s.release.as_deref(), Some("26.12.06.1"));
        assert_eq!(s.window, Some(Window { start: 2, end: 6 }));
        assert_eq!(s.checked_at, Some(1796551200.0));
        assert!(!s.update_now_view().offered);
        assert!(parse(&json!({"schema": 2})).is_none());
    }

    #[test]
    fn times() {
        assert_eq!(parse_time("1970-01-01T00:00:00Z"), Some(0.0));
        assert_eq!(parse_time("2026-12-06T10:00:00+00:00"), Some(1796551200.0));
        assert_eq!(parse_time("2026-12-06T11:00:00.5+01:00"), Some(1796551200.5));
    }

    #[test]
    fn update_now_continues_a_failed_firmware_update() {
        let s = status(json!({
            "run": {"id": "r1", "kind": "update_now", "state": "failed", "step": "soc", "step_label": "QIDI firmware", "started_at": "2026-12-06T09:00:00Z"},
        }));
        let view = s.update_now_view();
        assert!(view.offered);
        assert_eq!(view.action, UpdateAction::Continue);
        assert!(s.confirm_text().1);
    }

    #[test]
    fn blockers_are_worded_as_vo_ui_words_them() {
        let s = status(json!({
            "pending": [{"kind": "release", "version": "26.12.07.1", "current": "26.12.06.1"}],
            "update_now": {"allowed": false, "blocked_by": [{"code": "printing", "message": "a print is running"}, {"code": "odd", "message": "something"}]},
        }));
        let view = s.update_now_view();
        assert!(view.offered && !view.allowed);
        assert_eq!(
            update_blocked_text(&view.blocked_by),
            "A print is running or paused. Available once it finishes. Not available now: something."
        );
        assert_eq!(s.waiting_lines(), vec!["Valve Oil 26.12.07.1 (this printer has 26.12.06.1)".to_string()]);
    }

    #[test]
    fn a_screen_switch_is_not_an_update() {
        let s = status(json!({
            "busy": true,
            "job": {"id": "j", "kind": "screen", "state": "running"},
            "screen": {"selected": "valve_oil", "installed": true, "running": "valve_oil", "switch": {"to": "qidi", "allowed": true, "blocked_by": []}},
        }));
        assert!(!s.busy);
        let screen = s.screen.unwrap();
        assert_eq!(screen.switch_to, "qidi");
        assert!(screen.switch.allowed);
    }
}
