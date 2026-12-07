//! Where a tap's time goes, for the measuring log (`VO_SCREEN_LOG`): from the touch being read to its frame on the
//! panel, by stage, with the page faults and context switches the main thread took meanwhile. Only taken while the
//! log is open.

use std::time::Instant;

/// The main thread's page faults and context switches so far.
#[derive(Clone, Copy, Debug, Default)]
pub struct Usage {
    pub minor: i64,
    pub major: i64,
    pub voluntary: i64,
    pub involuntary: i64,
}

impl Usage {
    /// This thread's counts now.
    pub fn now() -> Usage {
        #[cfg(target_os = "linux")]
        let who = libc::RUSAGE_THREAD;
        #[cfg(not(target_os = "linux"))]
        let who = libc::RUSAGE_SELF;
        // SAFETY: getrusage fills the struct it's given; an all-zero rusage is a valid value to start from.
        let mut ru: libc::rusage = unsafe { std::mem::zeroed() };
        if unsafe { libc::getrusage(who, &mut ru) } != 0 {
            return Usage::default();
        }
        Usage {
            minor: ru.ru_minflt as i64,
            major: ru.ru_majflt as i64,
            voluntary: ru.ru_nvcsw as i64,
            involuntary: ru.ru_nivcsw as i64,
        }
    }

    fn since(self, before: Usage) -> Usage {
        Usage {
            minor: self.minor - before.minor,
            major: self.major - before.major,
            voluntary: self.voluntary - before.voluntary,
            involuntary: self.involuntary - before.involuntary,
        }
    }
}

/// A tap being answered: when its touch was read and when the loop took it up, and the thread's counts then.
#[derive(Clone, Copy, Debug)]
pub struct Tap {
    pub read: Instant,
    pub handling: Instant,
    pub handled: Option<Instant>,
    pub usage: Usage,
}

impl Tap {
    pub fn start(read: Instant) -> Tap {
        Tap { read, handling: Instant::now(), handled: None, usage: Usage::now() }
    }
}

/// The drawing's stages for the tap's frame, in microseconds, from [`crate::ui::frame::DrawStats`] and the app.
#[derive(Clone, Copy, Debug, Default)]
pub struct Stages {
    /// From the draw starting to the frame being recorded (fetches and the look).
    pub prep: u64,
    pub build: u64,
    pub damage: u64,
    pub raster: u64,
    pub panel: u64,
}

fn ms(micros: u64) -> f64 {
    micros as f64 / 1000.0
}

fn between(a: Instant, b: Instant) -> f64 {
    b.saturating_duration_since(a).as_secs_f64() * 1000.0
}

/// The log line for a tap whose frame started drawing at `drawing` and finished at `done`.
pub fn line(tap: &Tap, drawing: Instant, done: Instant, stages: Stages, since_trim: Option<f64>) -> String {
    let handled = tap.handled.unwrap_or(tap.handling);
    let usage = Usage::now().since(tap.usage);
    let trim = since_trim.map_or(String::from("never"), |t| format!("{t:.0} ms"));
    format!(
        "tap-stages input {:.2} handle {:.2} wait {:.2} prep {:.2} build {:.2} damage {:.2} raster {:.2} panel {:.2} \
         total {:.2} ms; faults minor {} major {}; switches voluntary {} involuntary {}; since trim {trim}",
        between(tap.read, tap.handling),
        between(tap.handling, handled),
        between(handled, drawing),
        ms(stages.prep),
        ms(stages.build),
        ms(stages.damage),
        ms(stages.raster),
        ms(stages.panel),
        between(tap.read, done),
        usage.minor,
        usage.major,
        usage.voluntary,
        usage.involuntary,
    )
}
