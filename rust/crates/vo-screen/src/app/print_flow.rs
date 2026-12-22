//! Carrying out the print screens' touches (`screens::print_flow`) with VO UI's commands: Tune's runs of taps sent as
//! one command each, the keypad, leaving objects out, continuing after a runout, Done, Pause at layer, holding Cancel,
//! and the toolhead's position subscribed only while Objects shows it.

#[cfg(test)]
mod tests;

use super::{App, Req};
use crate::data::commands::print as cmd;
use crate::data::commands::{self, Call};
use crate::data::job::Job;
use crate::data::printer::Klippy;
use crate::screens::print_flow::{
    self as pf, chart, objects, pause_layer, runout, Knob, Overlay, Page, PrintAction, Screen, BUSY_AT_MOST,
    HOLD_TO_ACT, SHOW_SENT,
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
    Resume,
    Runout(Instant),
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
        if let Some(r) = pf::runout(p) {
            let visible = self.view.tab == crate::screens::Tab::Home
                && !self.view.standby
                && self.view.dialog.is_none()
                && v.page == Page::Main
                && v.overlay.is_none()
                && self.view.toast.is_none()
                && crate::screens::probe_notice::shown(&self.state).is_none()
                && p.klippy == Klippy::Ready
                && !pf::spool_choice::pending(p);
            changed |= v.recovery.tick(now, visible, &r, p);
        } else {
            v.recovery.frame_at = None;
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
        // The subscription follows `extra` at the end of the loop's pass (App::subscription_tick).
        if showing == !self.state.printer.extra.is_empty() {
            return;
        }
        let printer = &mut self.state.printer;
        if showing {
            printer.extra = objects::subscription().into_iter().map(|(k, v)| (k.to_string(), v)).collect();
        } else {
            printer.extra = Map::new();
            printer.status.remove("toolhead");
        }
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
            let rest = HOLD_TO_ACT.saturating_sub(self.gestures.hold);
            self.view.print.cancel_hold = Some(Instant::now() + rest);
        }
    }

    /// Dragging Objects' list scrolls it a row at a time.
    pub(super) fn print_drag(&mut self, from: (f32, f32), to: (f32, f32)) {
        let v = &mut self.view.print;
        let (Some(base), true) = (v.drag_from, v.page == Page::Objects) else { return };
        let (count, _) = objects::count(&self.state.printer);
        self.dirty |= objects::LIST.drag(&mut v.list_top, base, from, to, count);
    }

    pub(super) fn leave_print_pages(&mut self) {
        self.view.print.leave();
    }

    /// Resume, once until Moonraker answers (VO UI's job card).
    pub(super) fn resume(&mut self) {
        if pf::runout(&self.state.printer).is_some() {
            self.recover_print(None, Instant::now());
            return;
        }
        if self.view.print.resume_sent.is_some() {
            return;
        }
        self.view.print.resume_sent = Some(Instant::now());
        let call = commands::print("resume");
        self.request(call.method, call.params, Req::Print(Reply::Resume));
    }

    fn recover_print(&mut self, choice: Option<usize>, now: Instant) {
        let p = &self.state.printer;
        let Some(r) = pf::runout(p) else {
            return;
        };
        let v = &mut self.view.print;
        if !self.state.connected
            || !p.ready()
            || v.resume_sent.is_some()
            || v.recovery.blocked()
            || r.working(p).is_some()
            || choice.is_some_and(|slot| !r.choices.contains(&slot))
        {
            return;
        }
        v.recovery.pending = Some(runout::Request {
            slot: choice.unwrap_or(r.resume_slot),
            load: choice.is_some(),
            at: now,
            answered: None,
        });
        v.recovery.refused = None;
        v.recovery.unconfirmed = None;
        let call = match choice {
            Some(slot) => Call::gcode(cmd::runout_continue(slot)),
            None => commands::print("resume"),
        };
        self.request(call.method, call.params, Req::Print(Reply::Runout(now)));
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
            PrintAction::PolarCooler => {
                if let Some(on) = crate::data::control::polar_cooler(&self.state.printer) {
                    self.send(Call::gcode(crate::data::control::polar_cooler_switch(on)));
                }
            }
            PrintAction::Ask(name) => self.view.print.overlay = Some(Overlay::LeaveOut(name)),
            PrintAction::LeaveOut(name) => {
                self.view.print.overlay = None;
                self.send(Call::gcode(cmd::exclude_object(&name)));
            }
            PrintAction::Continue(slot) => self.recover_print(Some(slot), now),
            PrintAction::RetryRunout => self.recover_print(None, now),
            PrintAction::SpoolPage(page) => self.view.print.recovery.page = page,
            PrintAction::Slip(at, page) => {
                self.view.print.slip = Some((at, page));
                // Home stands in for Done, so QIDI's cancel doesn't leave the file loaded behind it.
                if page == pf::SlipPage::Home && pf::file_loaded(&Job::read(&self.state.printer)) {
                    self.view.print.leave();
                    self.send(Call::gcode(cmd::RESET_FILE.to_string()));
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

    /// A key on a heater's keypad: Off and Set send at once, as VO UI's target field does on Enter. Cancel, Off, and Set
    /// go back to the chart the keypad opened from.
    fn keypad_key(&mut self, key: Key, now: Instant) {
        let Some(Overlay::Keypad { heater, entry, .. }) = self.view.print.overlay.clone() else { return };
        let set = |app: &mut App, target: f64| {
            let knob = Knob::Heater(heater.clone());
            app.view.print.tap(knob.clone(), target, now);
            if let Some(e) = app.view.print.pending.iter_mut().find(|e| e.knob == knob) {
                e.due = Some(now);
            }
            app.view.print.overlay = Some(Overlay::Temps);
        };
        match key {
            Key::Cancel => self.view.print.overlay = Some(Overlay::Temps),
            Key::Off => set(self, 0.0),
            Key::Set => {
                let (_, _, _, can_set) = chart::keypad_state(&self.state, &heater, &entry);
                match entry.parse::<f64>() {
                    Ok(v) if can_set => set(self, v.round()),
                    _ if entry.is_empty() => {}
                    _ => {
                        // The range in red, and why in VO UI's error toast.
                        if let Ok(v) = entry.parse::<f64>() {
                            let target = self.state.printer.num(&heater, "target").unwrap_or(0.0);
                            let range = pf::heater_range(&self.state.printer, &heater, target);
                            if let Some(why) = crate::data::heaters::target_error(v, range, self.state.language()) {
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

    pub(super) fn print_reply(&mut self, why: Reply, error: Option<&str>) {
        let v = &mut self.view.print;
        match why {
            Reply::Resume => v.resume_sent = None,
            Reply::Runout(at) => {
                let r = &mut v.recovery;
                let late = r.unconfirmed == Some(at);
                if !late && !r.pending.is_some_and(|q| q.at == at) {
                    return;
                }
                // A late answer settles the request the card gave up on.
                r.unconfirmed = None;
                match error {
                    // The printer may still report the work it started; the card waits [`runout::ANSWER_GRACE`].
                    None => {
                        if let Some(q) = &mut r.pending {
                            q.answered = Some(Instant::now());
                        }
                    }
                    Some(message) => {
                        r.pending = None;
                        r.refused = Some(if message.is_empty() {
                            crate::data::i18n::text(self.state.language(), "The printer refused the request").to_owned()
                        } else {
                            message.to_owned()
                        });
                    }
                }
            }
        }
        self.dirty = true;
    }
}
