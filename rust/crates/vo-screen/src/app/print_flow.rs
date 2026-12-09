//! Carrying out the print screens' touches (`screens::print_flow`) with VO UI's commands: Tune's runs of taps sent as
//! one command each, the keypad, leaving objects out, continuing after a runout, Done, Pause at layer, holding Cancel,
//! and the toolhead's position subscribed only while Objects shows it.

use super::{App, Req};
use crate::data::commands::print as cmd;
use crate::data::commands::{self, Call};
use crate::data::job::Job;
use crate::data::printer::Klippy;
use crate::screens::print_flow::{
    self as pf, objects, pause_layer, tune, Knob, Overlay, Page, PrintAction, Screen, BUSY_AT_MOST, CANCEL_HOLD,
    SHOW_SENT,
};
use crate::screens::Action;
use crate::ui::keypad::{self, Key};
use serde_json::{Map, Value};
use std::time::Instant;

/// The least time between moves of the toolhead marker on Objects. Klipper reports the toolhead once a second, so the
/// marker follows each report, and one that comes sooner, as a new subscription can bring, waits for the next.
const TOOLHEAD_EVERY: std::time::Duration = std::time::Duration::from_millis(500);

/// What a print screen's request was for.
pub enum Reply {
    /// The subscription again, with or without what Objects needs.
    Subscribe,
    Resume,
    Continue,
}

impl App {
    /// Sends the runs of taps that have settled, forgets values Klipper now reports, cancels on a held Cancel, and
    /// keeps the print's pages and subscription to what's showing.
    pub(super) fn print_tick(&mut self, now: Instant) {
        let mut calls = Vec::new();
        let mut changed = false;
        let p = &self.state.printer;
        let v = &mut self.view.print;
        for e in v.pending.iter_mut() {
            if e.due.is_some_and(|due| due <= now) {
                let base = e.sent.map_or_else(|| pf::reported(p, &e.knob), |(sent, _)| sent);
                if let Some(script) = pf::command(p, &e.knob, e.value, base) {
                    calls.push(Call::gcode(script));
                    e.sent = Some((e.value, now));
                }
                e.due = None;
                changed = true;
            }
            if let Some((sent, at)) = e.sent {
                if pf::arrived(p, &e.knob, sent) || now.duration_since(at) > SHOW_SENT {
                    e.sent = None;
                    changed = true;
                }
            }
        }
        let before = v.pending.len();
        v.pending.retain(|e| e.due.is_some() || e.sent.is_some());
        changed |= v.pending.len() != before;

        if v.cancel_hold.is_some_and(|due| due <= now) {
            v.cancel_hold = None;
            self.view.dialog = None;
            calls.push(commands::print("cancel"));
            changed = true;
        }
        if v.resume_sent.is_some_and(|at| now.duration_since(at) > BUSY_AT_MOST) {
            v.resume_sent = None;
            changed = true;
        }
        if v.continuing.is_some_and(|(_, at)| now.duration_since(at) > BUSY_AT_MOST) {
            v.continuing = None;
            changed = true;
        }

        // The print's pages and what's over them end with the print; the chart stays, as Home opens it too.
        let job = Job::read(&self.state.printer);
        let ready = self.state.printer.klippy == Klippy::Ready;
        if !(job.state.active() && ready) {
            let v = &mut self.view.print;
            if v.page != Page::Main || matches!(v.overlay, Some(ref o) if *o != Overlay::Temps) {
                v.leave();
                changed = true;
            }
        }
        for call in calls {
            self.send(call);
        }
        self.objects_subscription(&job);
        if changed {
            self.dirty = true;
        }
    }

    /// Adds the toolhead and the current object to the subscription while Objects shows, and drops them after.
    fn objects_subscription(&mut self, job: &Job) {
        let showing = pf::screen(&self.state, &self.view.print, job) == Some(Screen::Objects);
        // The marker follows Klipper's once-a-second reports and no more often, since its crosshairs span the plate.
        let now = Instant::now();
        if !showing {
            self.view.print.toolhead = None;
        } else if self.view.print.toolhead.is_none_or(|(_, at)| now.duration_since(at) >= TOOLHEAD_EVERY) {
            let pos = self.state.printer.get("toolhead", "position");
            let reported = pos.get(0).and_then(Value::as_f64).zip(pos.get(1).and_then(Value::as_f64));
            if let Some(at) = reported {
                if self.view.print.toolhead.map(|(was, _)| was) != Some(at) {
                    self.dirty = true;
                }
                self.view.print.toolhead = Some((at, now));
            }
        }
        if showing == !self.state.printer.extra.is_empty() {
            return;
        }
        if !(self.state.connected && self.listing && self.state.printer.klippy == Klippy::Ready) {
            return;
        }
        let printer = &mut self.state.printer;
        if showing {
            printer.extra = objects::subscription().into_iter().map(|(k, v)| (k.to_string(), v)).collect();
        } else {
            printer.extra = Map::new();
            printer.status.remove("toolhead");
        }
        let sub = printer.subscription();
        self.request("printer.objects.subscribe", sub, Req::Print(Reply::Subscribe));
    }

    /// A finger went down: where a drag of Objects' list starts from.
    pub(super) fn print_press(&mut self) {
        let v = &mut self.view.print;
        v.cancel_hold = None;
        v.drag_from = if v.page == Page::Main { None } else { Some(v.list_top) };
    }

    /// A finger held still on `action`: Cancel held long enough cancels without asking, as VO UI's hold button.
    pub(super) fn held(&mut self, action: Action) {
        if action == Action::Cancel {
            let rest = CANCEL_HOLD.saturating_sub(self.gestures.hold);
            self.view.print.cancel_hold = Some(Instant::now() + rest);
        }
    }

    /// Dragging Objects' list scrolls it a row at a time.
    pub(super) fn print_drag(&mut self, from: (f32, f32), to: (f32, f32)) {
        let v = &mut self.view.print;
        let (Some(base), true) = (v.drag_from, v.page == Page::Objects) else { return };
        if !objects::list_rect().contains(from.0, from.1) {
            return;
        }
        let count = objects::parts(&self.state.printer).len();
        let last = count.saturating_sub(objects::rows_shown());
        let rows = ((from.1 - to.1) / objects::ROW).round() as isize;
        let top = (base as isize + rows).clamp(0, last as isize) as usize;
        if top != v.list_top {
            v.list_top = top;
            self.dirty = true;
        }
    }

    pub(super) fn leave_print_pages(&mut self) {
        self.view.print.leave();
    }

    /// Resume, once until Moonraker answers (VO UI's job card).
    pub(super) fn resume(&mut self) {
        if self.view.print.resume_sent.is_some() {
            return;
        }
        self.view.print.resume_sent = Some(Instant::now());
        let call = commands::print("resume");
        self.request(call.method, call.params, Req::Print(Reply::Resume));
    }

    pub(super) fn open_tune(&mut self) {
        self.view.tab = crate::screens::Tab::Home;
        self.view.print.page = Page::Tune;
        self.view.print.overlay = None;
    }

    pub(super) fn open_temps(&mut self) {
        self.view.print.overlay = Some(Overlay::Temps);
    }

    pub(super) fn print_act(&mut self, a: PrintAction) {
        let now = Instant::now();
        match a {
            PrintAction::Back => self.view.print.leave(),
            PrintAction::Objects => {
                self.view.print.page = Page::Objects;
                self.view.print.list_top = 0;
            }
            PrintAction::PauseAtLayer => {
                let draft = pause_layer::draft(&self.state.printer);
                self.view.print.overlay = Some(Overlay::PauseAtLayer(draft));
            }
            PrintAction::Step(knob, up) => {
                if let Some(value) = pf::next(&self.state, &self.view.print, &knob, up) {
                    self.view.print.tap(knob, value, now);
                }
            }
            PrintAction::Keypad(heater) => {
                self.view.print.overlay = Some(Overlay::Keypad { heater, entry: String::new(), refused: false });
            }
            PrintAction::Key(key) => self.keypad_key(key, now),
            PrintAction::ZStep(i) => self.view.print.z_step = i.min(pf::Z_STEPS.len() - 1),
            PrintAction::TempStep(i) => self.view.print.temp_step = i.min(pf::TEMP_STEPS.len() - 1),
            PrintAction::Ask(name) => self.view.print.overlay = Some(Overlay::LeaveOut(name)),
            PrintAction::LeaveOut(name) => {
                self.view.print.overlay = None;
                self.send(Call::gcode(cmd::exclude_object(&name)));
            }
            PrintAction::Continue(slot) => {
                let busy = self.view.print.continuing.is_some() || self.view.print.resume_sent.is_some();
                if !busy {
                    self.view.print.continuing = Some((slot, now));
                    let call = Call::gcode(cmd::runout_continue(slot));
                    self.request(call.method, call.params, Req::Print(Reply::Continue));
                }
            }
            PrintAction::Done => {
                self.view.print.leave();
                self.send(Call::gcode(cmd::RESET_FILE.to_string()));
            }
            PrintAction::Close => self.view.print.overlay = None,
            PrintAction::Ignore => {}
            PrintAction::Pause(edit) => {
                let Some(Overlay::PauseAtLayer(draft)) = self.view.print.overlay.clone() else { return };
                let p = &self.state.printer;
                if edit == pf::PauseEdit::Accept {
                    if pause_layer::layer_error(p, &draft).is_none() {
                        if let Some(script) = pause_layer::accept(p, &draft) {
                            self.send(Call::gcode(script));
                        }
                        self.view.print.overlay = None;
                    }
                } else {
                    self.view.print.overlay = Some(Overlay::PauseAtLayer(pause_layer::edit(p, &draft, edit)));
                }
            }
        }
    }

    /// A key on a heater's keypad: Off and Set send at once, as VO UI's target field does on Enter.
    fn keypad_key(&mut self, key: Key, now: Instant) {
        let Some(Overlay::Keypad { heater, entry, .. }) = self.view.print.overlay.clone() else { return };
        let set = |app: &mut App, target: f64| {
            let knob = Knob::Heater(heater.clone());
            app.view.print.tap(knob.clone(), target, now);
            if let Some(e) = app.view.print.pending.iter_mut().find(|e| e.knob == knob) {
                e.due = Some(now);
            }
            app.view.print.overlay = None;
        };
        match key {
            Key::Cancel => self.view.print.overlay = None,
            Key::Off => set(self, 0.0),
            Key::Set => {
                let (_, _, _, can_set) = tune::keypad_state(&self.state, &heater, &entry);
                match entry.parse::<f64>() {
                    Ok(v) if can_set => set(self, v.round()),
                    _ if entry.is_empty() => {}
                    _ => {
                        // The range in red, and why in VO UI's error toast.
                        if let Ok(v) = entry.parse::<f64>() {
                            let target = self.state.printer.num(&heater, "target").unwrap_or(0.0);
                            let range = pf::heater_range(&self.state.printer, &heater, target);
                            if let Some(why) = crate::data::heaters::target_error(v, range) {
                                self.toast(crate::ui::toast::Toast::error(why, now));
                            }
                        }
                        self.view.print.overlay = Some(Overlay::Keypad { heater, entry, refused: true });
                    }
                }
            }
            key => {
                let entry = keypad::press(&entry, key);
                self.view.print.overlay = Some(Overlay::Keypad { heater, entry, refused: false });
            }
        }
    }

    pub(super) fn print_reply(&mut self, why: Reply, result: Result<Value, String>) {
        self.dirty = true;
        match (why, result) {
            (Reply::Subscribe, Ok(v)) => self.state.printer.merge(&v["status"]),
            (Reply::Resume, _) => self.view.print.resume_sent = None,
            (Reply::Continue, _) => self.view.print.continuing = None,
            _ => {}
        }
    }
}
