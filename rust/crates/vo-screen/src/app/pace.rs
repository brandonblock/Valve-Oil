//! How often Klipper's status redraws the screen. While printing, Klipper reports four times a second, and each report
//! changes a reading somewhere, so a frame for each would record and draw the screen four times a second. Frames for
//! status alone come at most every [`STATUS_EVERY`], and one that arrives sooner is drawn when that time is up, so the
//! last change is never left undrawn. A frame drawn for anything else, such as a touch, shows the status so far.

use std::time::{Duration, Instant};

/// The least time between frames drawn for Klipper's status alone.
pub const STATUS_EVERY: Duration = Duration::from_millis(500);

#[derive(Debug, Default)]
pub struct Pace {
    /// When the last frame was drawn, for any reason.
    drawn: Option<Instant>,
    /// A status change arrived after it.
    waiting: bool,
}

impl Pace {
    /// Klipper's status changed.
    pub fn status(&mut self) {
        self.waiting = true;
    }

    /// When a frame is due for the status that arrived, if any did. Nothing is due when nothing waits, so an idle
    /// screen isn't woken for it.
    pub fn due(&self) -> Option<Instant> {
        match (self.waiting, self.drawn) {
            (false, _) => None,
            (true, Some(drawn)) => Some(drawn + STATUS_EVERY),
            // Nothing drawn yet: at once, the earliest time there is to ask for.
            (true, None) => Some(Instant::now()),
        }
    }

    /// Whether a frame is due at `now` for the status alone.
    pub fn ready(&self, now: Instant) -> bool {
        self.waiting && self.drawn.is_none_or(|drawn| now >= drawn + STATUS_EVERY)
    }

    /// A frame was drawn at `now`: it shows every status change so far.
    pub fn drew(&mut self, now: Instant) {
        self.drawn = Some(now);
        self.waiting = false;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::app::{App, Event};
    use crate::data::moonraker::{Incoming, Moonraker};
    use crate::panel::touch::Touch;
    use crate::ui::frame::MemoryPanel;
    use serde_json::json;
    use std::path::{Path, PathBuf};
    use std::sync::mpsc;

    fn ms(n: u64) -> Duration {
        Duration::from_millis(n)
    }

    #[test]
    fn nothing_is_due_until_a_status_arrives() {
        let t0 = Instant::now();
        let mut pace = Pace::default();
        assert_eq!(pace.due(), None);
        assert!(!pace.ready(t0));
        pace.drew(t0);
        assert_eq!(pace.due(), None, "a frame drawn leaves nothing to wake for");
        assert!(!pace.ready(t0 + ms(5000)));
        pace.status();
        assert_eq!(pace.due(), Some(t0 + STATUS_EVERY));
        assert!(pace.ready(t0 + ms(5000)), "a status after a quiet spell is drawn at once");
    }

    #[test]
    fn statuses_in_the_window_make_one_frame_at_its_end() {
        let t0 = Instant::now();
        let mut pace = Pace::default();
        pace.drew(t0);
        for at in [100, 250, 400, 499] {
            pace.status();
            assert!(!pace.ready(t0 + ms(at)), "{at} ms: waits");
            assert_eq!(pace.due(), Some(t0 + ms(500)));
        }
        assert!(pace.ready(t0 + ms(500)), "the last of them is drawn when the window ends");
        pace.drew(t0 + ms(500));
        assert_eq!(pace.due(), None);
    }

    /// The event loop's drawing and waking, as `App::run` does them, over events at times from `t0`: the times frames
    /// were drawn at, until `until`. The next second's sample is left out, being a frame of its own.
    fn frames(app: &mut App, t0: Instant, events: Vec<(u64, Event)>, until: u64) -> Vec<u64> {
        let never = t0 + ms(3_600_000);
        let mut events = events.into_iter().peekable();
        let mut now = t0;
        let mut drawn = Vec::new();
        loop {
            if app.draw_if_due(now) {
                drawn.push((now - t0).as_millis() as u64);
            }
            let wake = app.wake_at(never);
            match events.peek() {
                Some((at, _)) if t0 + ms(*at) <= wake => {
                    let (at, event) = events.next().unwrap();
                    now = t0 + ms(at);
                    app.handle(event);
                }
                _ if wake <= t0 + ms(until) => now = wake,
                _ => return drawn,
            }
        }
    }

    fn app(t0: Instant) -> App {
        let (tx, _rx) = mpsc::channel();
        let mr = Moonraker::start(PathBuf::from("/nonexistent/vo-screen-pace-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, t0);
        let (state, view) = crate::fixture::load(Path::new("tests/fixtures/printing.json")).unwrap();
        app.state = state;
        app.view = view;
        app
    }

    /// A print's status update, the nozzle a degree warmer each time.
    fn status(n: u64) -> Event {
        let params = json!([{"extruder": {"temperature": 240.0 + n as f64}, "print_stats": {"print_duration": n}}]);
        Event::Moonraker(Incoming::Notify { method: "notify_status_update".into(), params })
    }

    #[test]
    fn a_print_redraws_twice_a_second_for_four_updates() {
        let t0 = Instant::now();
        let mut app = app(t0);
        let events = (1..=12).map(|n| (n * 250, status(n))).collect();
        let drawn = frames(&mut app, t0, events, 10_000);
        assert_eq!(drawn, [0, 500, 1000, 1500, 2000, 2500, 3000], "the first frame, then one each half second");
        assert_eq!(app.state.printer.num("extruder", "temperature"), Some(252.0));
        assert_eq!(app.wake_at(t0 + ms(4000)), t0 + ms(4000), "nothing left to wake for");
    }

    #[test]
    fn the_last_update_is_drawn_when_its_window_ends() {
        let t0 = Instant::now();
        let mut app = app(t0);
        // The print finishing, a tenth of a second after a frame: it waits out the half second, then shows.
        let finished = json!([{"print_stats": {"state": "complete"}}]);
        let done = Event::Moonraker(Incoming::Notify { method: "notify_status_update".into(), params: finished });
        let drawn = frames(&mut app, t0, vec![(100, status(1)), (200, done)], 10_000);
        assert_eq!(drawn, [0, 500]);
        assert_eq!(app.pace.due(), None);
    }

    #[test]
    fn a_touch_draws_at_once_with_the_status_so_far() {
        let t0 = Instant::now();
        let mut app = app(t0);
        let events = vec![
            (100, status(1)),
            (150, Event::Touch(Touch::Down(400.0, 2.0), t0 + ms(150))),
            (180, Event::Touch(Touch::Up(400.0, 2.0), t0 + ms(180))),
        ];
        let drawn = frames(&mut app, t0, events, 10_000);
        assert_eq!(drawn, [0, 150, 180], "the press and the tap show at once, and nothing is left for 500 ms");
    }

    #[test]
    fn an_idle_screen_isnt_woken() {
        let t0 = Instant::now();
        let mut app = app(t0);
        assert_eq!(frames(&mut app, t0, Vec::new(), 10_000), [0]);
        let sample = t0 + ms(1000);
        assert_eq!(app.wake_at(sample), sample, "only the next second's sample wakes it");
    }
}
