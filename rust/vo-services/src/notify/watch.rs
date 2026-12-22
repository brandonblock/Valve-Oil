//! What happened to the print and Klipper, from Moonraker's status.
//!
//! [`Watch`] holds no connection and reads no clock, so its tests give it both. It compares the printer with what it
//! last told ([`Seen`], kept in a file), so a restart of the service, Moonraker, Klipper, or the printer neither
//! repeats a message nor misses the end of a print.

use serde_json::{json, Map, Value};

/// The Klipper objects and fields followed.
pub const OBJECTS: [(&str, &[&str]); 4] = [
    ("print_stats", &["state", "filename", "message"]),
    ("webhooks", &["state", "state_message"]),
    ("vo_load_alert", &["pause"]),
    ("vo_step_loss_monitor", &["cancellation"]),
];
/// How long an ended print waits for a better reason, in seconds: a print error or a slipped motor also cancels the
/// print, and a Klipper stop can follow either.
const SETTLE: f64 = 5.0;
/// How long Klipper stays stopped without a print before it is told, past a restart or a firmware update.
const IDLE_STOP: f64 = 30.0;

#[derive(Clone, Debug, PartialEq)]
pub enum What {
    Started,
    /// The print paused without the operator asking, with `vo_load_alert`'s reason and when it paused.
    Attention {
        reason: String,
        since: f64,
    },
    /// A print resumed after an [`What::Attention`].
    Resumed,
    Finished,
    Cancelled,
    /// The print was gone when Klipper came back: a power cut or a Klipper restart.
    Interrupted,
    /// Valve Oil cancelled the print because a motor slipped.
    Slipped,
    /// Klipper ended the print with an error.
    Error {
        message: String,
    },
    /// Klipper stopped, with or without a print.
    Stopped {
        message: String,
    },
}

impl What {
    /// Of two reasons for one end, the higher is told.
    fn rank(&self) -> u8 {
        match self {
            What::Stopped { .. } => 4,
            What::Error { .. } | What::Slipped => 3,
            What::Interrupted => 2,
            _ => 1,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct Event {
    pub what: What,
    /// The print's file, empty for a Klipper stop without a print.
    pub file: String,
}

/// What was told, so it isn't told again.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Seen {
    /// The running or paused print's file.
    pub print: Option<String>,
    /// When the pause last told began.
    pub pause: Option<f64>,
    pub stopped: bool,
}

impl Seen {
    pub fn json(&self) -> Value {
        json!({"print": self.print, "pause": self.pause, "stopped": self.stopped})
    }

    pub fn parse(value: &Value) -> Option<Seen> {
        let value = value.as_object()?;
        Some(Seen {
            print: value.get("print")?.as_str().map(str::to_string),
            pause: value.get("pause")?.as_f64(),
            stopped: value.get("stopped")?.as_bool()?,
        })
    }
}

struct Pending {
    event: Event,
    due: f64,
}

#[derive(Default)]
pub struct Watch {
    status: Map<String, Value>,
    /// None until the first look, which tells nothing.
    seen: Option<Seen>,
    /// An end waiting for a better reason.
    pending: Option<Pending>,
    /// The printer was followed without a gap since the last look, so a print that is gone was cancelled.
    followed: bool,
}

impl Watch {
    pub fn new(seen: Option<Seen>) -> Watch {
        Watch {
            seen,
            ..Watch::default()
        }
    }

    pub fn seen(&self) -> Option<&Seen> {
        self.seen.as_ref()
    }

    /// When [`Watch::look`] is due without a change.
    pub fn due(&self) -> Option<f64> {
        self.pending.as_ref().map(|pending| pending.due)
    }

    /// The whole status of a new subscription.
    pub fn subscribed(&mut self, status: Map<String, Value>) {
        self.status = status;
        self.followed = false;
    }

    /// A status update's changes.
    pub fn changed(&mut self, changes: &Map<String, Value>) {
        for (name, fields) in changes {
            let Value::Object(fields) = fields else { continue };
            let known = self.status.entry(name.clone()).or_insert_with(|| json!({}));
            if let Value::Object(known) = known {
                vo_moonraker::status::merge_fields(name, known, fields);
            }
        }
    }

    /// Klipper stopped, as Moonraker says it apart from the status.
    pub fn shut_down(&mut self) {
        let mut changes = Map::new();
        changes.insert("webhooks".into(), json!({"state": "shutdown"}));
        self.changed(&changes);
    }

    /// Klipper's process ended, and any print with it.
    pub fn gone(&mut self, now: f64) {
        self.status.clear();
        self.followed = false;
        if let Some(file) = self.seen.as_ref().and_then(|seen| seen.print.clone()) {
            self.propose(What::Interrupted, file, now + SETTLE);
        }
    }

    fn text(&self, object: &str, field: &str) -> &str {
        self.status
            .get(object)
            .and_then(|object| object.get(field))
            .and_then(Value::as_str)
            .unwrap_or("")
    }

    /// When the current pause began and why, when the operator didn't ask for it.
    fn pause(&self) -> Option<(f64, String)> {
        let pause = self.status.get("vo_load_alert")?.get("pause")?;
        Some((
            pause.get("since")?.as_f64()?,
            pause.get("reason")?.as_str()?.to_string(),
        ))
    }

    /// Whether the step-loss monitor cancelled `file`.
    fn slipped(&self, file: &str) -> bool {
        self.status
            .get("vo_step_loss_monitor")
            .and_then(|monitor| monitor.get("cancellation"))
            .is_some_and(|report| {
                report.get("filename").and_then(Value::as_str) == Some(file)
                    && report.get("cancelled").is_some_and(Value::is_number)
            })
    }

    fn propose(&mut self, what: What, file: String, due: f64) {
        match &mut self.pending {
            Some(pending) if what.rank() <= pending.event.what.rank() => {}
            Some(pending) => pending.event = Event { what, file },
            None => {
                self.pending = Some(Pending {
                    event: Event { what, file },
                    due,
                })
            }
        }
    }

    /// What to tell now.
    pub fn look(&mut self, now: f64) -> Vec<Event> {
        let mut events = Vec::new();
        let klipper = self.text("webhooks", "state").to_string();
        let state = self.text("print_stats", "state").to_string();
        let file = self.text("print_stats", "filename").to_string();
        let active = (matches!(state.as_str(), "printing" | "paused") && !file.is_empty()).then(|| file.clone());
        let stopped = matches!(klipper.as_str(), "shutdown" | "error");
        let ready = klipper == "ready" && !state.is_empty();
        let Some(mut seen) = self.seen.clone() else {
            if stopped || ready {
                self.seen = Some(Seen {
                    print: active.filter(|_| ready),
                    pause: self.pause().map(|(since, _)| since),
                    stopped,
                });
                self.followed = ready;
            }
            return events;
        };

        if stopped {
            self.followed = false;
            if !seen.stopped {
                let message = self.text("webhooks", "state_message").to_string();
                let wait = if seen.print.is_some() { SETTLE } else { IDLE_STOP };
                self.propose(
                    What::Stopped { message },
                    seen.print.clone().unwrap_or_default(),
                    now + wait,
                );
            }
        } else if ready {
            seen.stopped = false;
            // Klipper came back before a stop without a print was told.
            if seen.print.is_none() {
                self.pending = None;
            }
            self.look_at_print(now, &state, active, &mut seen, &mut events);
            self.followed = true;
        } else {
            // Starting, or not connected.
            self.followed = false;
        }
        if self.pending.as_ref().is_some_and(|pending| pending.due <= now) {
            events.extend(self.told(&mut seen));
        }
        self.seen = Some(seen);
        events
    }

    fn look_at_print(
        &mut self,
        now: f64,
        state: &str,
        active: Option<String>,
        seen: &mut Seen,
        events: &mut Vec<Event>,
    ) {
        // Another print began while the last one's end waited.
        if active.is_some() && self.pending.is_some() {
            events.extend(self.told(seen));
        }
        match (seen.print.clone(), active) {
            (Some(file), None) => match state {
                "complete" => {
                    self.propose(What::Finished, file, now);
                    events.extend(self.told(seen));
                }
                "error" => {
                    let message = self.text("print_stats", "message").to_string();
                    self.propose(What::Error { message }, file, now + SETTLE);
                }
                _ if self.slipped(&file) => self.propose(What::Slipped, file, now + SETTLE),
                "cancelled" => self.propose(What::Cancelled, file, now + SETTLE),
                _ if self.followed => self.propose(What::Cancelled, file, now + SETTLE),
                _ => self.propose(What::Interrupted, file, now + SETTLE),
            },
            (None, Some(file)) => {
                seen.print = Some(file.clone());
                seen.pause = None;
                if self.followed {
                    events.push(Event {
                        what: What::Started,
                        file,
                    });
                }
            }
            (Some(last), Some(file)) if last != file => {
                seen.print = Some(file);
                seen.pause = None;
            }
            _ => {}
        }
        let Some(file) = seen.print.clone() else { return };
        match (state, self.pause()) {
            ("paused", Some((since, reason))) if seen.pause != Some(since) => {
                seen.pause = Some(since);
                events.push(Event {
                    what: What::Attention { reason, since },
                    file,
                });
            }
            ("printing", _) if seen.pause.take().is_some() && self.followed => events.push(Event {
                what: What::Resumed,
                file,
            }),
            _ => {}
        }
    }

    /// The pending end, now told.
    fn told(&mut self, seen: &mut Seen) -> Option<Event> {
        let event = self.pending.take()?.event;
        seen.print = None;
        seen.pause = None;
        seen.stopped = matches!(event.what, What::Stopped { .. });
        Some(event)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn map(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    fn printer(state: &str) -> Value {
        json!({"webhooks": {"state": "ready", "state_message": "Printer is ready"},
               "print_stats": {"state": state, "filename": "cube.gcode", "message": ""},
               "vo_load_alert": {"pause": null}, "vo_step_loss_monitor": {"cancellation": null}})
    }

    /// A watch that has followed the printer in `state` since before now.
    fn following(state: &str) -> Watch {
        let mut watch = Watch::default();
        watch.subscribed(map(printer(state)));
        assert_eq!(watch.look(0.0), [], "the first look tells nothing");
        watch
    }

    fn change(watch: &mut Watch, now: f64, changes: Value) -> Vec<What> {
        watch.changed(&map(changes));
        watch.look(now).into_iter().map(|event| event.what).collect()
    }

    fn whats(watch: &mut Watch, now: f64) -> Vec<What> {
        watch.look(now).into_iter().map(|event| event.what).collect()
    }

    /// The watch a restarted service makes from the saved file.
    fn restarted(watch: &Watch) -> Watch {
        Watch::new(Seen::parse(&watch.seen().unwrap().json()))
    }

    #[test]
    fn a_print_starts_and_finishes_once() {
        let mut watch = following("standby");
        assert_eq!(
            change(&mut watch, 1.0, json!({"print_stats": {"state": "printing"}})),
            [What::Started]
        );
        assert_eq!(whats(&mut watch, 2.0), []);
        assert_eq!(
            change(&mut watch, 3.0, json!({"print_stats": {"state": "complete"}})),
            [What::Finished]
        );
        assert_eq!(
            change(
                &mut watch,
                4.0,
                json!({"print_stats": {"state": "standby", "filename": ""}})
            ),
            []
        );
        assert_eq!(watch.due(), None);
    }

    #[test]
    fn a_pause_that_needs_the_operator_is_told_once_and_its_resume_after_it() {
        let mut watch = following("printing");
        assert_eq!(change(&mut watch, 1.0, json!({"print_stats": {"state": "paused"}})), []);
        let pause = json!({"vo_load_alert": {"pause": {"reason": "tangled", "step": "", "since": 100.5}}});
        let told = What::Attention {
            reason: "tangled".into(),
            since: 100.5,
        };
        assert_eq!(change(&mut watch, 5.0, pause.clone()), [told]);
        assert_eq!(change(&mut watch, 6.0, pause.clone()), []);
        // A restart of the service during the pause.
        let mut again = restarted(&watch);
        let mut status = map(printer("paused"));
        status.extend(map(pause));
        again.subscribed(status);
        assert_eq!(again.look(0.0), []);
        let resumed = json!({"print_stats": {"state": "printing"}, "vo_load_alert": {"pause": null}});
        assert_eq!(change(&mut again, 9.0, resumed), [What::Resumed]);
        let next = json!({"print_stats": {"state": "paused"},
                          "vo_load_alert": {"pause": {"reason": "tangled", "step": "", "since": 220.0}}});
        assert_eq!(change(&mut again, 20.0, next).len(), 1);
    }

    #[test]
    fn the_operators_own_pause_and_resume_tell_nothing() {
        let mut watch = following("printing");
        assert_eq!(change(&mut watch, 1.0, json!({"print_stats": {"state": "paused"}})), []);
        assert_eq!(
            change(&mut watch, 60.0, json!({"print_stats": {"state": "printing"}})),
            []
        );
    }

    #[test]
    fn a_cancelled_print_is_told_after_it_settles() {
        let mut watch = following("printing");
        assert_eq!(
            change(&mut watch, 1.0, json!({"print_stats": {"state": "cancelled"}})),
            []
        );
        assert_eq!(watch.due(), Some(6.0));
        assert_eq!(
            change(
                &mut watch,
                2.0,
                json!({"print_stats": {"state": "standby", "filename": ""}})
            ),
            []
        );
        assert_eq!(whats(&mut watch, 6.0), [What::Cancelled]);
        // Without a cancelled state, a followed print that is gone was cancelled too.
        let mut watch = following("paused");
        assert_eq!(
            change(&mut watch, 1.0, json!({"print_stats": {"state": "standby"}})),
            []
        );
        assert_eq!(whats(&mut watch, 6.0), [What::Cancelled]);
    }

    #[test]
    fn a_print_begun_before_the_last_ones_end_settled_tells_both() {
        let mut watch = following("printing");
        change(&mut watch, 1.0, json!({"print_stats": {"state": "cancelled"}}));
        let events = change(&mut watch, 3.0, json!({"print_stats": {"state": "printing"}}));
        assert_eq!(events, [What::Cancelled, What::Started]);
        assert_eq!(whats(&mut watch, 10.0), []);
    }

    #[test]
    fn one_end_is_told_with_its_best_reason() {
        let mut watch = following("printing");
        let error = json!({"print_stats": {"state": "error", "message": "Move out of range"}});
        change(&mut watch, 1.0, error);
        change(&mut watch, 2.0, json!({"print_stats": {"state": "cancelled"}}));
        let told = What::Error {
            message: "Move out of range".into(),
        };
        assert_eq!(whats(&mut watch, 6.0), [told]);
        assert_eq!(whats(&mut watch, 60.0), []);

        let mut watch = following("printing");
        change(&mut watch, 1.0, json!({"print_stats": {"state": "cancelled"}}));
        let report = json!({"filename": "cube.gcode", "slipped": 90.0, "cancelled": 95.0});
        change(
            &mut watch,
            1.5,
            json!({"vo_step_loss_monitor": {"cancellation": report}}),
        );
        assert_eq!(whats(&mut watch, 6.0), [What::Slipped]);
    }

    #[test]
    fn a_klipper_stop_during_a_print_is_told_once_until_klipper_is_back() {
        let mut watch = following("printing");
        let stop = json!({"webhooks": {"state": "shutdown", "state_message": "MCU 'mcu' shutdown: Timer too close"}});
        change(&mut watch, 1.0, stop);
        let events = watch.look(6.0);
        assert_eq!(events.len(), 1);
        assert_eq!(events[0].file, "cube.gcode");
        assert!(matches!(&events[0].what, What::Stopped { message } if message.contains("Timer too close")));
        assert_eq!(whats(&mut watch, 60.0), []);
        // Restarted: the print is gone, which was told.
        watch.gone(70.0);
        watch.subscribed(map(printer("standby")));
        assert_eq!(watch.look(80.0), []);
        assert_eq!(watch.look(90.0), []);
        change(&mut watch, 100.0, json!({"webhooks": {"state": "shutdown"}}));
        assert_eq!(whats(&mut watch, 129.0), []);
        assert_eq!(whats(&mut watch, 130.0).len(), 1);
    }

    #[test]
    fn a_short_klipper_stop_without_a_print_tells_nothing() {
        let mut watch = following("standby");
        watch.shut_down();
        assert_eq!(watch.look(1.0), []);
        watch.gone(5.0);
        assert_eq!(watch.look(5.0), []);
        watch.subscribed(map(json!({"webhooks": {"state": "startup"}})));
        assert_eq!(watch.look(8.0), []);
        watch.subscribed(map(printer("standby")));
        assert_eq!(watch.look(12.0), []);
        assert_eq!(watch.due(), None);
    }

    #[test]
    fn a_print_gone_after_a_restart_was_interrupted() {
        // Klipper restarts under a print.
        let mut watch = following("printing");
        watch.gone(1.0);
        assert_eq!(watch.look(1.0), []);
        assert_eq!(whats(&mut watch, 6.0), [What::Interrupted]);
        watch.subscribed(map(printer("standby")));
        assert_eq!(watch.look(20.0), []);
        // The printer loses power.
        let mut watch = restarted(&following("paused"));
        watch.subscribed(map(
            json!({"webhooks": {"state": "startup"}, "print_stats": {"state": "standby"}}),
        ));
        assert_eq!(watch.look(0.0), []);
        assert_eq!(change(&mut watch, 9.0, json!({"webhooks": {"state": "ready"}})), []);
        assert_eq!(whats(&mut watch, 14.0), [What::Interrupted]);
        assert_eq!(whats(&mut watch, 30.0), []);
    }

    #[test]
    fn a_print_that_ends_while_moonraker_is_away_is_told_when_it_is_back() {
        let mut watch = restarted(&following("printing"));
        watch.subscribed(map(printer("printing")));
        assert_eq!(watch.look(0.0), []);
        watch.subscribed(map(printer("complete")));
        assert_eq!(whats(&mut watch, 30.0), [What::Finished]);
        assert_eq!(whats(&mut watch, 31.0), []);
    }

    #[test]
    fn the_first_look_tells_nothing_even_with_klipper_stopped() {
        let mut watch = Watch::default();
        watch.subscribed(map(
            json!({"webhooks": {"state": "error", "state_message": "Unknown section"}}),
        ));
        assert_eq!(watch.look(0.0), []);
        assert_eq!(watch.look(60.0), []);
        watch.subscribed(map(printer("standby")));
        assert_eq!(watch.look(90.0), []);
    }
}
