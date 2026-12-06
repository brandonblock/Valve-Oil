//! Restarts Klipper's firmware and resumes the print after the Klipper errors QIDI's app resumes from.
//!
//! When Klipper's state message changes to one naming one of [`RESUME_ERRORS`] while a print is printing or paused past
//! its first layer, it waits for Klipper to have stopped (Moonraker's klippy_state shutdown or error; the app waits for
//! its own "error" state), sends FIRMWARE_RESTART, waits 2 s and then for Klipper to be ready, waits
//! [`RESUME_SETTLE_SECONDS`] more and for ready again, and resumes with printer.print.power_off_print, as the app does.
//! Unlike the app, when Klipper comes back stopped with "Failed automated reset of MCU", as it does when a board whose
//! USB link dropped without losing power still holds Klipper's configuration, it sends FIRMWARE_RESTART once more, as
//! that error asks. A wait that runs past its limit gives the resume up, so Klipper left stopped or never ready again
//! is left as it is. The limits count polls, as the app's did, not time.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;

use serde_json::{Map, Value};
use vo_common::clock;

use super::{log, Agent, Inner};

pub const OBJECTS: &[(&str, &[&str])] = &[
    ("webhooks", &["state", "state_message"]),
    ("print_stats", &["state", "info"]),
];

const RESUME_ERRORS: [&str; 3] = [
    "Lost communication with MCU",
    "Heater extruder not heating at expected rate",
    "Move queue overflow",
];
const RESUME_SETTLE_SECONDS: f64 = 40.0;
const RESUME_POLL_SECONDS: f64 = 1.0;
/// How long each wait may take before the resume is given up: Klipper stopping, and starting again.
const RESUME_STOP_SECONDS: f64 = 60.0;
const RESUME_START_SECONDS: f64 = 300.0;
/// Klipper states in which no print can be running.
const STOPPED: [&str; 2] = ["error", "shutdown"];
/// Klipper's error when it had to reset a board that still held its configuration; it asks for FIRMWARE_RESTART again.
const FAILED_RESET: &str = "Failed automated reset of MCU";

#[derive(Default)]
pub struct Watch {
    message: Option<String>,
    layer: i64,
    running: Option<Arc<AtomicBool>>,
}

pub fn update(agent: &Arc<Agent>, inner: &mut Inner, changes: &Map<String, Value>) {
    let layer = changes
        .get("print_stats")
        .and_then(|stats| stats.get("info"))
        .and_then(Value::as_object)
        .and_then(|info| info.get("current_layer"))
        .and_then(|layer| layer.as_i64().or_else(|| layer.as_f64().map(|layer| layer as i64)));
    if let Some(layer) = layer {
        inner.resume.layer = layer;
    }
    let Some(message) = changes
        .get("webhooks")
        .and_then(|webhooks| webhooks.get("state_message"))
        .and_then(Value::as_str)
    else {
        return;
    };
    if inner.resume.message.as_deref() == Some(message) {
        return;
    }
    inner.resume.message = Some(message.to_string());
    let printing = matches!(inner.print_state(), Some("printing" | "paused"));
    if !printing || !RESUME_ERRORS.iter().any(|error| message.contains(error)) {
        return;
    }
    if inner.resume.layer <= 1 {
        log(&format!(
            "Klipper stopped during a print before layer 2; not resuming: {message}"
        ));
        return;
    }
    if inner
        .resume
        .running
        .as_ref()
        .is_some_and(|running| running.load(Ordering::SeqCst))
    {
        return;
    }
    log(&format!(
        "Klipper stopped during a print at layer {}; resuming as QIDI's app does: {message}",
        inner.resume.layer
    ));
    let running = Arc::new(AtomicBool::new(true));
    inner.resume.running = Some(Arc::clone(&running));
    let agent = Arc::clone(agent);
    thread::spawn(move || {
        resume(&agent);
        running.store(false, Ordering::SeqCst);
    });
}

fn sleep(seconds: f64) {
    thread::sleep(clock::seconds(seconds));
}

fn wait_for(agent: &Agent, states: &[&str], limit: f64) -> bool {
    let mut waited = 0.0;
    while !agent
        .klippy_state_now()
        .is_some_and(|state| states.contains(&state.as_str()))
    {
        if waited >= limit {
            return false;
        }
        sleep(RESUME_POLL_SECONDS);
        waited += RESUME_POLL_SECONDS;
    }
    true
}

/// Whether Klipper stopped at its start after resetting a board that still held its configuration.
fn failed_reset(agent: &Agent) -> bool {
    agent
        .call("printer.info", None)
        .ok()
        .and_then(|info| info.get("state_message").cloned())
        .is_some_and(|message| match message {
            Value::String(text) => text.contains(FAILED_RESET),
            Value::Null => false,
            other => other.to_string().contains(FAILED_RESET),
        })
}

enum Restarted {
    Ready,
    Retry,
    GaveUp,
}

fn ready_after_restart(agent: &Agent, retry: bool) -> Restarted {
    let mut waited = 0.0;
    loop {
        let state = agent.klippy_state_now();
        if state.as_deref() == Some("ready") {
            return Restarted::Ready;
        }
        if retry && state.as_deref() == Some("error") && failed_reset(agent) {
            return Restarted::Retry;
        }
        if waited >= RESUME_START_SECONDS {
            return Restarted::GaveUp;
        }
        sleep(RESUME_POLL_SECONDS);
        waited += RESUME_POLL_SECONDS;
    }
}

fn resume(agent: &Agent) {
    if !wait_for(agent, &STOPPED, RESUME_STOP_SECONDS) {
        log("Klipper didn't stop; not resuming");
        return;
    }
    for retry in [true, false] {
        // FIRMWARE_RESTART would end a print that is running. vo_box_monitor checks the same before it restarts
        // Klipper.
        match agent.klippy_state_now() {
            Some(state) if STOPPED.contains(&state.as_str()) => {}
            state => {
                log(&format!(
                    "not resuming: Klipper is {}",
                    state
                        .as_deref()
                        .filter(|state| !state.is_empty())
                        .unwrap_or("unreachable")
                ));
                return;
            }
        }
        if let Err(error) = agent.gcode("FIRMWARE_RESTART") {
            log(&format!("FIRMWARE_RESTART failed; not resuming: {error}"));
            return;
        }
        sleep(2.0);
        match ready_after_restart(agent, retry) {
            Restarted::Ready => break,
            Restarted::GaveUp => {
                log("Klipper wasn't ready again after FIRMWARE_RESTART; not resuming");
                return;
            }
            Restarted::Retry => {
                log("Klipper reset a board as it started and asks for FIRMWARE_RESTART again; sending it once more")
            }
        }
    }
    sleep(RESUME_SETTLE_SECONDS);
    if !wait_for(agent, &["ready"], RESUME_START_SECONDS) {
        log("Klipper wasn't ready again after FIRMWARE_RESTART; not resuming");
        return;
    }
    match agent.call("printer.print.power_off_print", None) {
        Ok(_) => log("print resumed after the Klipper error"),
        Err(error) => log(&format!("resuming the print failed: {error}")),
    }
}
