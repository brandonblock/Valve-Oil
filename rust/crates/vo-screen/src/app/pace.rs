//! How often Klipper's status redraws the screen. Klipper sends its status once a second, on QIDI's Klipper and on
//! Valve Oil's, and the charts take their sample once a second too. [`Sampler`] takes the sample with the status
//! update that comes near its time, so each update makes one frame rather than a frame for the update and another for
//! the sample. Frames for status alone come at most every [`STATUS_EVERY`], which holds back an update that comes
//! sooner, such as the one a new subscription can bring, and draws it when that time is up, so the last change is never
//! left undrawn. A frame drawn for anything else, such as a touch, shows the status so far.

use std::time::{Duration, Instant};

/// The least time between frames drawn for Klipper's status alone.
pub const STATUS_EVERY: Duration = Duration::from_millis(500);
/// How often the charts take a sample.
pub const SAMPLE: Duration = Duration::from_secs(1);
/// How early a status update may take the sample.
const SAMPLE_EARLY: Duration = Duration::from_millis(500);
/// How long after the status update it expects the sample waits, so an update that comes a little late still takes it.
const SAMPLE_LATE: Duration = Duration::from_millis(250);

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

    /// Whether a status change waits for its frame.
    pub fn waiting(&self) -> bool {
        self.waiting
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

/// When the charts take their once-a-second sample. While status updates come, the sample is taken with one, up to
/// half a second early, and its clock waits a little past the next update expected. When updates stop, the clock takes
/// the sample on its own every second.
#[derive(Debug)]
pub struct Sampler {
    /// When the clock takes the sample if no status update takes it first.
    next: Instant,
    /// The clock took the last sample.
    by_clock: bool,
}

impl Sampler {
    pub fn new(now: Instant) -> Sampler {
        Sampler { next: now + SAMPLE, by_clock: true }
    }

    /// When the clock takes the next sample.
    pub fn due(&self) -> Instant {
        self.next
    }

    /// Whether to take the sample at `now`. `status` says a status update arrived that waits for its frame.
    pub fn take(&mut self, now: Instant, status: bool) -> bool {
        if status && now + SAMPLE_EARLY >= self.next {
            // The sample's clock moves on a second, or follows the updates when they come later than that, so it
            // keeps taking one sample a second however often updates come.
            self.next = (self.next + SAMPLE).max(now + SAMPLE + SAMPLE_LATE);
            self.by_clock = false;
            return true;
        }
        if status && self.by_clock {
            // Updates come between the clock's samples, so the clock moves to just after them. This sample comes up
            // to three quarters of a second late, once.
            self.next = now + SAMPLE + SAMPLE_LATE;
            self.by_clock = false;
            return false;
        }
        if now >= self.next {
            self.next += SAMPLE;
            if self.next <= now {
                self.next = now + SAMPLE;
            }
            self.by_clock = true;
            return true;
        }
        false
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

    /// The event loop's sampling, drawing, and waking, as `App::run` does them, over events at times from `t0`: the
    /// times frames were drawn at, until `until`.
    fn frames(app: &mut App, t0: Instant, events: Vec<(u64, Event)>, until: u64) -> Vec<u64> {
        let mut events = events.into_iter().peekable();
        let mut now = t0;
        let mut drawn = Vec::new();
        loop {
            app.sample_if_due(now);
            if app.draw_if_due(now) {
                drawn.push((now - t0).as_millis() as u64);
            }
            let wake = app.wake_at();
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
    fn each_of_klipper_s_updates_makes_one_frame_with_the_sample() {
        let t0 = Instant::now();
        let mut app = app(t0);
        let clock = app.state.printer.clock;
        // Once a second, as Klipper sends them, each a few milliseconds later than a whole second after the last.
        let at = |n: u64| 300 + n * 1003;
        let events = (0..10).map(|n| (at(n), status(n))).collect();
        let drawn = frames(&mut app, t0, events, at(9) + 1000);
        // The first update comes 300 ms after the first frame and waits out its half second. Its clock then moves
        // to follow the updates, and from the second on, each update draws one frame with the sample.
        let mut want = vec![0, 500];
        want.extend((1..10).map(at));
        assert_eq!(drawn, want);
        assert_eq!(app.state.printer.clock - clock, 9, "a sample for each update after the first");
        assert_eq!(app.sampler.due(), t0 + ms(at(9) + 1250), "the clock waits past the next update expected");
    }

    #[test]
    fn the_clock_takes_the_sample_when_updates_stop() {
        let t0 = Instant::now();
        let mut app = app(t0);
        let clock = app.state.printer.clock;
        let drawn = frames(&mut app, t0, vec![(1000, status(1)), (2000, status(2))], 5000);
        assert_eq!(drawn, [0, 1000, 2000, 3250, 4250]);
        assert_eq!(app.state.printer.clock - clock, 4);
    }

    #[test]
    fn updates_faster_than_a_second_draw_twice_a_second_and_sample_once() {
        let t0 = Instant::now();
        let mut app = app(t0);
        let clock = app.state.printer.clock;
        let events = (1..=12).map(|n| (n * 250, status(n))).collect();
        let drawn = frames(&mut app, t0, events, 3000);
        assert_eq!(drawn, [0, 500, 1000, 1500, 2000, 2500, 3000], "the first frame, then one each half second");
        assert_eq!(app.state.printer.num("extruder", "temperature"), Some(252.0));
        assert_eq!(app.state.printer.clock - clock, 3, "a sample at 1 s, 2 s, and 3 s");
    }

    #[test]
    fn the_last_update_is_drawn_when_its_window_ends() {
        let t0 = Instant::now();
        let mut app = app(t0);
        // The print finishing, a tenth of a second after a frame: it waits out the half second, then shows.
        let finished = json!([{"print_stats": {"state": "complete"}}]);
        let done = Event::Moonraker(Incoming::Notify { method: "notify_status_update".into(), params: finished });
        let drawn = frames(&mut app, t0, vec![(100, status(1)), (200, done)], 1000);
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
        let drawn = frames(&mut app, t0, events, 999);
        assert_eq!(drawn, [0, 150, 180], "the press and the tap show at once, and nothing is left for 500 ms");
    }

    #[test]
    fn an_idle_screen_isnt_woken() {
        let t0 = Instant::now();
        let mut app = app(t0);
        assert_eq!(frames(&mut app, t0, Vec::new(), 999), [0]);
        assert_eq!(app.wake_at(), t0 + ms(1000), "only the next second's sample wakes it");
    }
}
