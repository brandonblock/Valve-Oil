//! The app's side of the probe Z offset notice (`screens::probe_notice`): sending "I understand", what Moonraker
//! answers, and keeping touches from reaching anything under the notice.

use super::{App, Req};
use crate::data::commands;
use crate::panel::touch::Gesture;
use crate::screens::probe_notice::{self, Ack, Act};
use crate::screens::{control, Action};
use std::time::{Duration, Instant};

/// How long after Moonraker answers the button waits for Klipper's status to close the notice before it's offered
/// again.
const CLOSING_AT_MOST: Duration = Duration::from_secs(5);

impl App {
    /// The notice shows: every touch goes to it.
    pub(super) fn probe_notice_shown(&self) -> bool {
        probe_notice::shown(&self.state).is_some()
    }

    /// A touch while the notice shows. Only its button acts; drags, holds, sliders, and scrolling under it do nothing.
    pub(super) fn probe_notice_gesture(&mut self, g: Gesture) {
        let hit = |hits: &[(crate::gfx::geom::Rect, Action)], x: f32, y: f32| {
            hits.iter().rev().find(|(r, _)| r.contains(x, y)).map(|(_, a)| a.clone())
        };
        // A Cancel held when the notice came up doesn't cancel when the hold runs out, or ask when it's let go.
        self.view.print.cancel_hold = None;
        match g {
            Gesture::Press(x, y) => self.pressed = hit(&self.hits, x, y),
            Gesture::Tap(x, y) => {
                self.pressed = None;
                if let Some(action @ Action::ProbeNotice(_)) = hit(&self.hits, x, y) {
                    self.act(action);
                }
            }
            Gesture::Hold(..) | Gesture::Drag { .. } => self.pressed = None,
            // A slider or fan dragged when the notice came up is let go as it would have been.
            Gesture::Release => {
                self.pressed = None;
                self.slide_released();
                for call in control::release(&mut self.view.control, &self.state, Instant::now()) {
                    self.send(call);
                }
                self.files_drag_end();
            }
        }
        self.dirty = true;
    }

    pub(super) fn probe_notice_act(&mut self, act: Act) {
        match act {
            Act::Acknowledge if self.probe_notice_shown() && !self.view.probe_notice.busy() => {
                self.view.probe_notice = Ack::Sending;
                let call = commands::probe_offset_acknowledge();
                self.request(call.method, call.params, Req::ProbeNotice);
            }
            Act::Acknowledge | Act::Covered => {}
        }
    }

    /// Moonraker's answer to "I understand": the notice closes when Klipper's status says so, or the refusal shows.
    pub(super) fn probe_notice_answered(&mut self, refused: Option<&str>) {
        self.view.probe_notice = match refused {
            None => Ack::Sent(Instant::now()),
            Some(message) => Ack::Failed(message.to_string()),
        };
        self.dirty = true;
    }

    /// Each pass of the loop: forgets the acknowledgement once the notice is gone, and offers the button again if
    /// Klipper's status still has it pending a while after Moonraker answered.
    pub(super) fn probe_notice_tick(&mut self, now: Instant) {
        let ack = &self.view.probe_notice;
        let reset = match ack {
            Ack::Idle => false,
            _ if !self.probe_notice_shown() => true,
            Ack::Sent(at) => now.duration_since(*at) >= CLOSING_AT_MOST,
            _ => false,
        };
        if reset {
            self.view.probe_notice = Ack::Idle;
            self.dirty = true;
        }
    }

    /// When [`App::probe_notice_tick`] next has something to do.
    pub(super) fn probe_notice_due(&self) -> Option<Instant> {
        match self.view.probe_notice {
            Ack::Sent(at) => Some(at + CLOSING_AT_MOST),
            _ => None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::*;
    use crate::data::moonraker::Incoming;
    use serde_json::json;

    fn pending(app: &mut App) {
        app.state.connected = true;
        app.state.printer.objects.push(probe_notice::OBJECT.into());
        app.notify(
            "notify_status_update",
            json!([{"webhooks": {"state": "ready"}, probe_notice::OBJECT: {"pending": true, "from": -0.08, "to": 0.0, "adjust": 0.08}}]),
        );
        app.draw(Instant::now());
    }

    fn acks(app: &App) -> usize {
        app.pending.values().filter(|r| matches!(r, Req::ProbeNotice)).count()
    }

    fn tap(app: &mut App, x: f32, y: f32) {
        app.gesture(Gesture::Press(x, y));
        app.gesture(Gesture::Tap(x, y));
        app.draw(Instant::now());
    }

    /// The middle of "I understand".
    fn button(app: &App) -> (f32, f32) {
        let (r, _) = app.hits.iter().find(|(_, a)| *a == Action::ProbeNotice(Act::Acknowledge)).expect("the button");
        (r.center_x(), r.center_y())
    }

    #[test]
    fn i_understand_sends_once_and_the_notice_closes_from_klippers_status() {
        let mut app = app();
        pending(&mut app);
        let (x, y) = button(&app);
        tap(&mut app, x, y);
        assert_eq!(acks(&app), 1);
        assert_eq!(app.view.probe_notice, Ack::Sending);
        assert!(app.hits.iter().all(|(_, a)| *a != Action::ProbeNotice(Act::Acknowledge)), "busy while it's sent");
        tap(&mut app, x, y);
        assert_eq!(acks(&app), 1, "not sent twice");

        let id = *app.pending.iter().find(|(_, r)| matches!(r, Req::ProbeNotice)).unwrap().0;
        app.moonraker(Incoming::Reply { id, result: Ok(json!("ok")) });
        assert!(app.view.probe_notice.busy(), "still busy until Klipper's status says it went");
        app.notify("notify_status_update", json!([{probe_notice::OBJECT: {"pending": false}}]));
        app.probe_notice_tick(Instant::now());
        assert_eq!(app.view.probe_notice, Ack::Idle);
        assert!(!app.probe_notice_shown());
    }

    #[test]
    fn a_refusal_shows_and_the_button_comes_back() {
        let mut app = app();
        pending(&mut app);
        let (x, y) = button(&app);
        tap(&mut app, x, y);
        let id = *app.pending.iter().find(|(_, r)| matches!(r, Req::ProbeNotice)).unwrap().0;
        app.moonraker(Incoming::Reply { id, result: Err((400, "Unknown command".into())) });
        assert_eq!(app.view.probe_notice, Ack::Failed("Unknown command".into()));
        assert!(app.view.toast.is_none(), "the refusal shows on the notice, not in a toast under it");
        app.draw(Instant::now());
        assert!(app.hits.iter().any(|(_, a)| *a == Action::ProbeNotice(Act::Acknowledge)));
    }

    #[test]
    fn touches_under_the_notice_do_nothing() {
        let mut app = app();
        pending(&mut app);
        let tab = app.view.tab;
        // The rail's Settings and the top bar's Stop.
        for (x, y) in [(42.0, 400.0), (740.0, 28.0)] {
            tap(&mut app, x, y);
        }
        app.gesture(Gesture::Drag { from: (400.0, 300.0), to: (400.0, 100.0) });
        app.gesture(Gesture::Release);
        assert_eq!(app.view.tab, tab);
        assert!(app.view.dialog.is_none());
        assert_eq!(acks(&app), 0);
        assert!(app.pending.values().all(|r| !matches!(r, Req::Action)), "nothing sent");
    }

    #[test]
    fn the_notice_wakes_the_screen_and_keeps_it_awake() {
        let mut app = app();
        app.state.connected = true;
        app.state.system.prefs.sleep_minutes = 1;
        app.view.standby = true;
        pending(&mut app);
        app.system_tick(Instant::now());
        assert!(!app.view.standby, "woken to show the notice");
        app.sys_touched_at(Instant::now() - Duration::from_secs(600));
        app.system_tick(Instant::now() + Duration::from_secs(600));
        assert!(!app.view.standby, "kept awake while it's pending");
    }
}
