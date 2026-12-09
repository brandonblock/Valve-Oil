//! The event loop. Moonraker's thread, the touchscreen's thread, and short-lived workers (thumbnails, the status
//! service) send [`Event`]s; the loop applies each to the state, carries out what touches ask, and draws a frame when
//! something changed. Klipper's status comes once a second and takes the charts' sample with it, so each update makes
//! one frame ([`pace`]); a touch's shows at once. Nothing animates: with nothing changing, the loop sleeps until the
//! next second's temperature sample.

mod pace;
mod print_flow;
mod probe;
mod probe_notice;
mod saver;
mod system;

use crate::data::commands::{self, Call};
use crate::data::format;
use crate::data::job::{FileMeta, PastJob};
use crate::data::moonraker::{self, Incoming, Moonraker};
use crate::data::printer::Klippy;
use crate::data::qbox::{self as data_qbox, FilamentList};
use crate::data::state::{Spool, State, Thumb};
use crate::data::status_service;
use crate::data::thumbs::{self, Decoded};
use crate::gfx::geom::Rect;
use crate::panel::fb::Framebuffer;
use crate::panel::touch::{self, Gesture, Gestures, Touch};
use crate::screens::qbox::{self, BoxAction, Effect};
use crate::screens::{self, control, Action, Dialog, Look, Tab, View};
use crate::ui::frame::{Panel, Renderer};
use crate::ui::toast::Toast;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::Arc;
use std::time::{Duration, Instant};
use vo_common::{notify, paths};

mod files;

/// Exit status for a panel the VO screen can't draw on: the service doesn't restart it, and QIDI's app takes the
/// screen.
pub const UNSUPPORTED_PANEL: u8 = 78;
/// How long the warning to wait for a move shows at most; it goes as soon as the move finishes.
const WAIT_SHOWN: Duration = Duration::from_millis(3500);
/// How often the printer's name, accent, and icon are read again, since Moonraker doesn't announce changes to them.
const IDENTITY_EVERY: Duration = Duration::from_secs(60);
/// Frame step for the RGB effect previews while Control → Lights is open.
const LIGHT_PREVIEW_STEP: Duration = Duration::from_millis(75);
/// How long a file whose metadata Moonraker refused waits before it's asked for again, unless Moonraker says the file
/// changed first.
const META_RETRY: Duration = Duration::from_secs(60);

pub enum Event {
    Moonraker(Incoming),
    Touch(Touch, Instant),
    Thumb(String, Option<Decoded>),
    Model(String),
    FilamentList(Option<FilamentList>),
    /// QIDI's firmware filament database: None when it couldn't be read or isn't JSON.
    FilamentDb(Option<Vec<crate::data::filaments::Filament>>),
    /// A line from the control file (`VO_SCREEN_CONTROL`), for measuring: `tap X Y`, or `standby`.
    Control(String),
    /// A Files picture decoded.
    Files(files::Decoded),
    /// A status-service answer for Settings or Klipper stopped.
    Status(system::Reply),
    /// A screensaver's picture or G-code, read.
    Saver(saver::Loaded),
}

/// What a request was for, so its reply goes to the right place.
enum Req {
    Info,
    Objects,
    Subscribe,
    /// The subscription changed for what's on screen; only the status is taken.
    Resubscribe,
    Settings,
    TempStore,
    Commands,
    History,
    Meta(String),
    Fluidd,
    Identity,
    Screen,
    Roots,
    SpoolId,
    Spool,
    Action,
    /// A home or a move without homing from Control, counted until Klipper finishes it.
    Move,
    /// A spool tag write, with its slot and filament for the toast when its card was closed.
    TagWrite(usize, String),
    Files(files::FilesReq),
    /// For the print's screens (`print_flow`).
    Print(print_flow::Reply),
    /// The Box heaters' configured limits.
    BoxSettings,
    /// Recent console lines.
    GcodeStore,
    /// For Settings, Klipper stopped, and standby.
    System(system::MrReq),
    /// For the screensavers.
    Saver(saver::SaverReq),
    /// The probe Z offset notice's "I understand".
    ProbeNotice,
    /// Moonraker timelapse settings.
    Timelapse,
    /// Persisted caselight-slept state read on connect.
    CaselightSlept,
    /// Restoring the case light after standby.
    CaselightRestore,
    /// Background caselight sleep command or DB persistence update.
    CaselightBg,
}

/// Runs the VO screen on the touchscreen until it's stopped.
pub fn run() -> ExitCode {
    let started = Instant::now();
    let fb_path = paths::host("/dev/fb0");
    let fb = match Framebuffer::open(&fb_path) {
        Ok(fb) => fb,
        Err(e) => {
            eprintln!("vo-screen: can't draw on {}: {e}", fb_path.display());
            return ExitCode::from(UNSUPPORTED_PANEL);
        }
    };
    let geometry = fb.geometry;
    let (tx, rx) = mpsc::channel();
    match touch::find(&paths::host("/sys/class/input")) {
        Some(device) => {
            if let Err(e) = touch::start(&device, geometry.width, geometry.height, tx.clone(), Event::Touch) {
                eprintln!("vo-screen: no touches: {e}");
            }
        }
        None => eprintln!("vo-screen: no touchscreen found"),
    }
    if let Some(path) = std::env::var_os("VO_SCREEN_CONTROL") {
        control_reader(PathBuf::from(path), tx.clone());
    }
    let mr = Moonraker::start_for(moonraker::default_socket(), tx.clone(), Event::Moonraker, App::handles);
    let model_tx = tx.clone();
    std::thread::Builder::new()
        .name("status".into())
        .stack_size(128 * 1024)
        .spawn(move || {
            if let Ok(answer) = status_service::get("status") {
                if let Some(name) = answer.body["printer"]["name"].as_str() {
                    let _ = model_tx.send(Event::Model(name.to_string()));
                }
            }
        })
        .ok();
    let mut app = App::new(Box::new(fb), mr, tx, started);
    app.run(rx);
    ExitCode::SUCCESS
}

/// Reads lines from a FIFO (or file) and passes them to the loop, for scripted taps while measuring.
fn control_reader(path: PathBuf, tx: Sender<Event>) {
    std::thread::Builder::new()
        .name("control".into())
        .stack_size(64 * 1024)
        .spawn(move || loop {
            let Ok(text) = std::fs::read_to_string(&path) else { return };
            for line in text.lines() {
                if tx.send(Event::Control(line.to_string())).is_err() {
                    return;
                }
            }
        })
        .ok();
}

/// How long after leaving a screen, or after drawing every screen once, the program's unused pages are dropped.
const TRIM_AFTER: std::time::Duration = std::time::Duration::from_secs(2);

pub struct App {
    state: State,
    view: View,
    look: Look,
    look_key: (Option<crate::gfx::color::Color>, Option<String>),
    renderer: Renderer,
    panel: Box<dyn Panel>,
    mr: Arc<Moonraker>,
    tx: Sender<Event>,
    pending: HashMap<u64, Req>,
    gestures: Gestures,
    pressed: Option<Action>,
    hits: Vec<(Rect, Action)>,
    /// Something changed that shows at once.
    dirty: bool,
    /// Klipper's status changes, drawn at most twice a second.
    pace: pace::Pace,
    /// When the charts take their sample.
    sampler: pace::Sampler,
    loading: HashSet<String>,
    roots: HashMap<String, PathBuf>,
    /// When Settings' screensaver drawings are next checked, after new data for them or as they come into view.
    saver_previews_at: Option<Instant>,
    /// Next animation tick for Control → Lights RGB effect previews.
    light_preview_at: Option<Instant>,
    /// The moment Settings' screensaver drawings show, from when it opened until it's left.
    previews_now: Option<f64>,
    /// The drawings left to check (screensaver, card, row), made one a pass.
    previews_todo: Vec<(crate::data::system::Saver, bool, bool)>,
    /// The Gallery's pictures last wanted, so they're read or dropped only when that changes.
    pictures_for: Option<Vec<String>>,
    /// A touch came in this pass of the loop, so its frame comes before other work.
    touched: bool,
    /// The file Klipper's job names, to notice when it changes.
    job_file: String,
    /// Files whose metadata Moonraker refused, and when: asked again after [`META_RETRY`], or sooner when Moonraker
    /// says the file changed, the job's file changes, or Moonraker reconnects.
    meta_refused: HashMap<String, Instant>,
    started: Instant,
    /// printer.objects.list is asked or answered on this connection.
    listing: bool,
    warmed: bool,
    /// When to drop the program's pages the screen on show doesn't run (`panel::memory`).
    trim_at: Option<Instant>,
    first_frame: bool,
    first_ready: bool,
    /// When the touch being answered was read, to log how long the panel took to show it.
    touch_at: Option<Instant>,
    /// The touch being answered, timed by stage for the log (`probe`); only while the log is open.
    tap: Option<probe::Tap>,
    /// When the program's pages were last dropped, for the log.
    trimmed_at: Option<Instant>,
    log: Option<std::fs::File>,
    files: files::Work,
    /// Settings', Klipper stopped's, and standby's timers and requests.
    sys: system::Local,
}

impl App {
    pub fn new(panel: Box<dyn Panel>, mr: Arc<Moonraker>, tx: Sender<Event>, started: Instant) -> App {
        let state = State { now: format::now(), ..State::default() };
        let look = Look::new(&state.identity);
        let log = std::env::var_os("VO_SCREEN_LOG")
            .and_then(|p| std::fs::OpenOptions::new().create(true).append(true).open(p).ok());
        App {
            state,
            view: View::default(),
            look,
            look_key: (None, None),
            renderer: Renderer::new(),
            panel,
            mr,
            tx,
            pending: HashMap::new(),
            gestures: Gestures::default(),
            pressed: None,
            hits: Vec::new(),
            dirty: true,
            pace: pace::Pace::default(),
            sampler: pace::Sampler::new(started),
            loading: HashSet::new(),
            roots: HashMap::new(),
            saver_previews_at: None,
            light_preview_at: None,
            previews_now: None,
            previews_todo: Vec::new(),
            pictures_for: None,
            touched: false,
            job_file: String::new(),
            meta_refused: HashMap::new(),
            started,
            listing: false,
            warmed: false,
            trim_at: None,
            first_frame: true,
            first_ready: true,
            touch_at: None,
            tap: None,
            trimmed_at: None,
            log,
            files: files::Work::default(),
            sys: system::Local::new(),
        }
    }

    fn note(&mut self, line: std::fmt::Arguments) {
        if let Some(log) = self.log.as_mut() {
            // Formatted first and written once: the file isn't buffered, and a write per piece is what got measured.
            let text = format!("{:.3} {line}\n", self.started.elapsed().as_secs_f64());
            let _ = log.write_all(text.as_bytes());
        }
    }

    /// Drops the program's pages the screen on show doesn't run (`panel::memory`). Returns the kilobytes dropped.
    fn trim(&mut self) -> u64 {
        self.trimmed_at = Some(Instant::now());
        crate::panel::memory::trim_program()
    }

    pub fn run(&mut self, rx: Receiver<Event>) {
        let mut next_identity = Instant::now() + IDENTITY_EVERY;
        loop {
            self.draw_if_due(Instant::now());
            self.touched = false;
            let wake = self.wake_at();
            match rx.recv_timeout(wake.saturating_duration_since(Instant::now())) {
                Ok(event) => {
                    self.handle(event);
                    // Everything that arrived meanwhile goes into the same frame.
                    while let Ok(event) = rx.try_recv() {
                        self.handle(event);
                    }
                }
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return,
            }
            if !self.warmed && !self.first_ready && !self.dirty {
                self.warm();
            }
            let now = Instant::now();
            if let Some(g) = self.gestures.poll(now) {
                self.gesture(g);
            }
            self.print_tick(now);
            self.probe_notice_tick(now);
            if self.trim_at.is_some_and(|at| now >= at) {
                // A screen left behind, or every screen drawn once: what it ran no longer needs to stay mapped.
                self.trim_at = None;
                let kb = self.trim();
                self.note(format_args!("dropped {kb} kB of the program's pages"));
            }
            if self.view.toast.as_ref().is_some_and(|t| now >= t.until) {
                self.view.toast = None;
                self.dirty = true;
            }
            let (calls, changed) = self.view.control.flush(&self.state.printer, now);
            self.dirty |= changed;
            for call in calls {
                self.send(call);
            }
            self.sample_if_due(now);
            if now >= next_identity {
                next_identity = now + IDENTITY_EVERY;
                self.request_identity();
            }
            if self.light_animating() {
                if self.light_preview_at.is_none_or(|at| now >= at) {
                    self.state.now = format::now();
                    self.dirty = true;
                    self.light_preview_at = Some(now + LIGHT_PREVIEW_STEP);
                }
            } else {
                self.light_preview_at = None;
            }
            self.system_tick(now);
        }
    }

    /// Whether Control → Lights shows an RGB preview that moves: the effect picker, or an effect other than Solid. Printer
    /// status moves only between prints; during one it shows the print's progress.
    fn light_animating(&self) -> bool {
        if self.view.standby
            || self.view.tab != Tab::Control
            || self.view.control.sub != control::Sub::Lights
            || !crate::data::lights::has_rgb(&self.state.printer)
        {
            return false;
        }
        if self.view.control.light_picker {
            return true;
        }
        match crate::data::lights::LightState::read(&self.state.printer).effect {
            Some(crate::data::lights::Effect::Status) => control::print_progress(&self.state).is_none(),
            Some(e) => e.has_period(),
            None => false,
        }
    }

    /// Draws a frame when something changed that shows at once, or when Klipper's status changed and its frame is
    /// due. True when it drew.
    fn draw_if_due(&mut self, now: Instant) -> bool {
        if !self.dirty && !self.pace.ready(now) {
            return false;
        }
        self.draw(now);
        true
    }

    /// Takes the charts' sample when it is due, or with a status update that comes near its time, which then draws in
    /// the same frame.
    fn sample_if_due(&mut self, now: Instant) {
        if self.sampler.take(now, self.pace.waiting()) {
            self.state.printer.sample();
            self.state.now = format::now();
            self.dirty = true;
        }
    }

    /// When the loop wakes if no event comes first: the next second's sample, or anything timed before it.
    fn wake_at(&self) -> Instant {
        [
            self.gestures.hold_due(),
            self.view.print.due(),
            self.view.control.due(),
            self.view.toast.as_ref().map(|t| t.until),
            self.trim_at,
            self.pace.due(),
            self.saver_previews_at,
            self.light_preview_at,
            self.probe_notice_due(),
        ]
        .into_iter()
        .flatten()
        .fold(self.sampler.due(), Instant::min)
    }

    fn draw(&mut self, now: Instant) {
        self.files_fetch();
        self.dirty = false;
        // The frame shows Klipper's status as it is now, whatever it's drawn for.
        self.pace.drew(now);
        // Compared in place: the icon can be an SVG of tens of kilobytes, copied only when it changed.
        let id = &self.state.identity;
        if self.look_key.0 != id.accent || self.look_key.1 != id.icon {
            self.look = Look::new(id);
            self.look_key = (id.accent, id.icon.clone());
        }
        if self.standby_unchanged() {
            return;
        }
        let built = Instant::now();
        let prep = built.saturating_duration_since(now);
        // Recorded into the lists of frames finished with, so a frame doesn't allocate them again.
        let spare = crate::ui::frame::Frame { items: self.renderer.spare(), hits: std::mem::take(&mut self.hits) };
        let ui = crate::ui::frame::Ui::reusing(&self.renderer.fonts, &self.look.theme, self.pressed.clone(), spare);
        let frame = screens::build_in(ui, &self.state, &self.look, &self.view);
        let recorded = built.elapsed();
        self.hits = frame.hits;
        let stats = self.renderer.draw(frame.items, self.look.theme.page, self.panel.as_mut());
        if stats.areas == 0 {
            return;
        }
        let done = Instant::now();
        let since = self.started.elapsed().as_secs_f64() * 1000.0;
        let touch = self.touch_at.take().map(|at| at.elapsed().as_secs_f64() * 1000.0);
        let ready = self.state.printer.klippy == Klippy::Ready && self.state.printer.status.contains_key("print_stats");
        let mark = if self.first_frame {
            self.first_frame = false;
            // The display shows the framebuffer, not the bootloader's logo, even when the boot animation didn't play.
            if let Err(e) = self.panel.show() {
                eprintln!("vo-screen: the display may still show the boot logo: {e}");
                self.note(format_args!("show failed: {e}"));
            }
            // The panel shows the VO screen: a notify unit is started.
            notify::ready();
            " first-frame"
        } else if ready && self.first_ready {
            self.first_ready = false;
            " first-ready-frame"
        } else {
            ""
        };
        let touch_note = touch.map_or(String::new(), |ms| format!(" touch-to-panel {ms:.1} ms"));
        self.note(format_args!(
            "frame{mark} at {since:.0} ms: record {:.2} ms, draw {} areas {} px {:.2} ms (panel {:.2} ms){touch_note}",
            recorded.as_secs_f64() * 1000.0,
            stats.areas,
            stats.pixels,
            stats.micros as f64 / 1000.0,
            stats.panel_micros as f64 / 1000.0
        ));
        if let Some(tap) = self.tap.take() {
            let stages = probe::Stages {
                prep: prep.as_micros() as u64,
                build: recorded.as_micros() as u64,
                damage: stats.damage_micros,
                raster: stats.micros.saturating_sub(stats.damage_micros + stats.panel_micros),
                panel: stats.panel_micros,
            };
            let since_trim = self.trimmed_at.map(|at| done.saturating_duration_since(at).as_secs_f64() * 1000.0);
            let line = probe::line(&tap, now, done, stages, since_trim);
            let tab = self.view.tab;
            self.note(format_args!("{line} on {tab:?}"));
        }
        if !mark.is_empty() {
            // Starting maps most of the program, the other services' code too; only what drawing runs stays.
            self.trim();
        }
    }

    /// Draws every tab and dialog once, unseen, after the first frame with Klipper's status, so a tap's first visit
    /// to a screen doesn't wait for its glyphs and icons to be rasterized.
    fn warm(&mut self) {
        self.warmed = true;
        let started = Instant::now();
        let tabs = [Tab::Home, Tab::Files, Tab::Box, Tab::Control, Tab::Settings];
        let subs = [control::Sub::Move, control::Sub::Heat, control::Sub::Fans, control::Sub::Lights];
        for (tab, sub) in tabs.into_iter().flat_map(|t| subs.map(move |s| (t, s))) {
            if tab != Tab::Control && sub != control::Sub::Move {
                continue;
            }
            let control = control::ControlView { sub, ..control::ControlView::default() };
            // The dialogs and a pressed rail item look the same over any screen, so they're drawn over the first.
            let extras: &[(Option<Dialog>, Option<Action>)] = if tab == Tab::Home {
                &[
                    (None, None),
                    (Some(Dialog::Estop), None),
                    (Some(Dialog::Cancel), None),
                    (None, Some(Action::Tab(tab))),
                ]
            } else {
                &[(None, None)]
            };
            for (dialog, pressed) in extras.iter().cloned() {
                let view = View { tab, dialog, control: control.clone(), ..View::default() };
                let frame = screens::build(&self.state, &self.look, &view, &self.renderer.fonts, pressed);
                self.renderer.warm(&frame.items, self.look.theme.page);
            }
            // Each screen's code is mapped as it is drawn; dropped again before the next, so the warm-up never holds
            // every screen's pages at once (panel::memory).
            self.trim();
        }
        let mut ui = crate::ui::frame::Ui::new(&self.renderer.fonts, &self.look.theme, None);
        screens::print_flow::warm(&mut ui, &self.state);
        let frame = ui.finish();
        self.renderer.warm(&frame.items, self.look.theme.page);
        for view in system::warm_views() {
            let frame = screens::build(&self.state, &self.look, &view, &self.renderer.fonts, None);
            self.renderer.warm(&frame.items, self.look.theme.page);
            self.trim();
        }
        self.note(format_args!("warmed in {:.1} ms", started.elapsed().as_secs_f64() * 1000.0));
        self.trim_at = Some(Instant::now() + TRIM_AFTER);
    }

    fn request(&mut self, method: &str, params: Value, why: Req) {
        let id = self.mr.request(method, params);
        self.pending.insert(id, why);
    }

    /// Shows a message at the top of the content area for a few seconds, in place of any before it.
    pub(crate) fn toast(&mut self, toast: Toast) {
        self.view.toast = Some(toast);
        self.dirty = true;
    }

    fn send(&mut self, call: Call) {
        self.request(call.method, call.params, Req::Action);
    }

    fn handle(&mut self, event: Event) {
        match event {
            Event::Moonraker(m) => self.moonraker(m),
            Event::Touch(t, at) => {
                self.touched = true;
                let tap = self.log.is_some().then(|| probe::Tap::start(at));
                if self.wake(&t, at) {
                    return;
                }
                if let Some(g) = self.gestures.touch(t, at) {
                    self.touch_at = Some(at);
                    self.gesture(g);
                    self.tap = tap.map(|tap| probe::Tap { handled: Some(Instant::now()), ..tap });
                }
            }
            Event::Thumb(name, decoded) => {
                self.loading.remove(&format!("thumb:{name}"));
                if let Some(d) = decoded {
                    self.state.thumbs.insert(name, Thumb::from(d));
                    self.keep_job_files();
                    self.dirty = true;
                }
            }
            Event::Model(name) => {
                self.state.identity.model = name;
                self.dirty = true;
            }
            Event::FilamentList(list) => {
                self.loading.remove("filament-list");
                self.state.filament_list = list;
                self.dirty = true;
            }
            Event::Files(decoded) => self.files_done(decoded),
            Event::FilamentDb(db) => {
                self.loading.remove("filament-db");
                self.state.filament_db_error = db.as_ref().is_none_or(|d| d.is_empty());
                self.state.filament_db = db;
                self.dirty = true;
            }
            Event::Status(reply) => self.status_reply(reply),
            Event::Saver(loaded) => self.saver_loaded(loaded),
            Event::Control(line) => {
                let words: Vec<&str> = line.split_whitespace().collect();
                if words[..] == ["standby"] {
                    // As the sleep time running out would, for measuring standby, whatever the sleep time is.
                    self.sys.held_standby = true;
                    self.view.standby = true;
                    self.trim_at = Some(Instant::now() + TRIM_AFTER);
                    self.dirty = true;
                    self.saver_load();
                } else if let ["tap", x, y] = words[..] {
                    if let (Ok(x), Ok(y)) = (x.parse::<f32>(), y.parse::<f32>()) {
                        let at = Instant::now();
                        self.handle(Event::Touch(Touch::Down(x, y), at));
                        self.draw(Instant::now());
                        self.handle(Event::Touch(Touch::Up(x, y), Instant::now()));
                    }
                }
            }
        }
    }

    fn gesture(&mut self, g: Gesture) {
        if self.probe_notice_shown() {
            return self.probe_notice_gesture(g);
        }
        let hit = |hits: &[(Rect, Action)], x: f32, y: f32| {
            hits.iter().rev().find(|(r, _)| r.contains(x, y)).map(|(_, a)| a.clone())
        };
        match g {
            Gesture::Press(x, y) => {
                self.pressed = hit(&self.hits, x, y);
                self.print_press();
                self.time_zone_press();
                self.dirty = true;
                self.files_drag_end();
            }
            Gesture::Tap(x, y) => {
                self.pressed = None;
                self.dirty = true;
                if self.slide((x, y), (x, y), true) {
                    return;
                }
                if let Some(action) = hit(&self.hits, x, y) {
                    self.act(action);
                }
            }
            Gesture::Hold(x, y) => {
                if let Some(action) = hit(&self.hits, x, y) {
                    self.held(action);
                }
            }
            Gesture::Drag { from, to } if self.slide(from, to, false) => {}
            Gesture::Drag { from, to } => {
                if let Some(Action::Control(a)) = hit(&self.hits, from.0, from.1) {
                    self.dirty |= control::drag(&mut self.view.control, &self.state, &a, from, to);
                }
                self.view.print.cancel_hold = None;
                self.print_drag(from, to);
                self.time_zone_drag(from, to);
                if self.pressed.take().is_some() {
                    self.dirty = true;
                }
                self.files_drag(from, to);
            }
            Gesture::Release => {
                self.slide_released();
                // Let go of Cancel before the hold finished: a tap, which asks (VO UI's hold button).
                if self.view.print.cancel_hold.take().is_some() {
                    self.view.dialog = Some(Dialog::Cancel);
                }
                for call in control::release(&mut self.view.control, &self.state, Instant::now()) {
                    self.send(call);
                }
                if self.pressed.take().is_some() {
                    self.dirty = true;
                }
                self.files_drag_end();
            }
        }
    }

    /// Carries out what a touch asked for, with VO UI's commands and confirmations.
    fn act(&mut self, action: Action) {
        self.dirty = true;
        match action {
            Action::Tab(tab) => {
                if tab != self.view.tab {
                    self.trim_at = Some(Instant::now() + TRIM_AFTER);
                    self.view.control.leave_move();
                }
                self.view.tab = tab;
                self.view.dialog = None;
                self.view.preheat = None;
                self.files_tab();
                self.leave_print_pages();
                if tab == Tab::Box {
                    // The rail opens the Box tab on its slots, never on a page left open earlier.
                    self.view.qbox.page = qbox::Page::Slots;
                    let effects = qbox::on_show(&self.state);
                    self.box_effects(effects);
                }
                self.view.control.close();
            }
            Action::Stop if self.state.confirm_estop => self.view.dialog = Some(Dialog::Estop),
            Action::Stop | Action::StopNow => {
                self.view.dialog = None;
                self.send(commands::emergency_stop());
            }
            Action::Dismiss => self.view.dialog = None,
            Action::DismissToast => self.view.toast = None,
            Action::Pause => self.send(commands::print("pause")),
            Action::Resume => self.resume(),
            Action::Cancel => self.view.dialog = Some(Dialog::Cancel),
            Action::CancelNow => {
                self.view.dialog = None;
                self.send(commands::print("cancel"));
            }
            // Home's Load, Unload, and Eject act as the Box tab's do, then show it there, where the Box's progress and
            // any failure are.
            Action::Slot(a) => {
                let slot = match a {
                    BoxAction::Load(i) | BoxAction::Unload(i) | BoxAction::Eject(i) => Some(i),
                    _ => None,
                };
                let mut effects = qbox::act(&mut self.view, &mut self.state, a);
                effects.extend(qbox::act(&mut self.view, &mut self.state, BoxAction::Open(slot)));
                self.box_effects(effects);
            }
            Action::ControlTab(sub) => {
                self.act(Action::Tab(Tab::Control));
                if sub != self.view.control.sub {
                    self.view.control.leave_move();
                }
                self.view.control.sub = sub;
            }
            Action::Preheat(a) => {
                for call in crate::screens::preheat::act(&mut self.view.preheat, &self.state, a) {
                    self.send(call);
                }
            }
            Action::Box(a) => {
                let effects = qbox::act(&mut self.view, &mut self.state, a);
                self.box_effects(effects);
            }
            Action::PrintAgain(name) => {
                self.leave_print_pages();
                self.open_setup(&name, Tab::Home);
            }
            Action::Files(a) => self.files_act(a),
            Action::Tune => self.open_tune(),
            Action::Temps => self.open_temps(),
            Action::Print(a) => self.print_act(a),
            Action::Control(control::Act::CaselightSleep(enabled)) => {
                self.settings_act(crate::screens::settings::Act::CaselightSleep(enabled));
            }
            Action::Control(a) => {
                for call in control::act(&mut self.view.control, &self.state, a, Instant::now()) {
                    if control::waits_for(&call) {
                        self.view.control.inflight += 1;
                        self.request(call.method, call.params, Req::Move);
                    } else {
                        self.send(call);
                    }
                }
                if let Some(said) = self.view.control.say.take() {
                    let now = Instant::now();
                    let mut toast = Toast::error(said, now);
                    // Waiting for a move is over within seconds, so its warning doesn't stay as long as an error.
                    if toast.text == control::WAIT {
                        toast.until = now + WAIT_SHOWN;
                    }
                    self.toast(toast);
                }
            }
            Action::Klipper(a) => self.klipper_act(a),
            Action::Settings(a) => self.settings_act(a),
            Action::ProbeNotice(a) => self.probe_notice_act(a),
        }
        self.watch_moves();
    }

    /// Subscribes to the toolhead while Control's Move tab shows it, and stops when it doesn't.
    fn watch_moves(&mut self) {
        let want = self.view.control.watching_moves(self.view.tab == Tab::Control);
        if want == self.state.printer.watch_moves {
            return;
        }
        self.state.printer.watch_moves = want;
        if self.listing && self.state.printer.klippy == Klippy::Ready && !self.state.printer.objects.is_empty() {
            let sub = self.state.printer.subscription();
            self.request("printer.objects.subscribe", sub, Req::Resubscribe);
        }
    }

    fn box_effects(&mut self, effects: Vec<Effect>) {
        for e in effects {
            match e {
                Effect::Send(call) => self.send(call),
                Effect::TagWrite(call) => {
                    let run = match &self.view.qbox.page {
                        qbox::Page::Edit(e) => e.tag.as_ref().map(|r| (r.slot, r.filament.clone())),
                        _ => None,
                    };
                    if let Some((slot, filament)) = run {
                        self.request(call.method, call.params, Req::TagWrite(slot, filament));
                    }
                }
                Effect::HeaterSettings => {
                    if self.loading.insert("box-settings".into()) {
                        self.request(
                            "printer.objects.query",
                            json!({"objects": {"configfile": ["settings"]}}),
                            Req::BoxSettings,
                        );
                    }
                }
            }
        }
    }

    /// A tag write's command ended: its card says how, or a toast does when the card was closed.
    fn tag_ended(&mut self, slot: usize, filament: &str, error: Option<String>) {
        let ok = error.is_none();
        if let qbox::Page::Edit(e) = &mut self.view.qbox.page {
            if let Some(run) = e.tag.as_mut().filter(|r| r.slot == slot && r.phase == qbox::tag::Phase::Running) {
                run.phase = if ok { qbox::tag::Phase::Done } else { qbox::tag::Phase::Failed(error) };
                self.dirty = true;
                return;
            }
        }
        let text = qbox::tag::ended_toast(slot, filament, ok);
        let toast = if ok { Toast::ok(text, Instant::now()) } else { Toast::error(text, Instant::now()) };
        self.toast(toast);
    }

    /// A home or a move without homing from Control finished; the warning to wait for it goes with it.
    fn move_done(&mut self) {
        let now = Instant::now();
        if self.view.control.move_done(now) && self.view.toast.as_ref().is_some_and(|t| t.text == control::WAIT) {
            self.view.toast = None;
        }
        self.dirty |= self.view.control.settle(&self.state.printer, now);
    }

    fn moonraker(&mut self, m: Incoming) {
        match m {
            Incoming::Connected => {
                self.state.connected = true;
                self.pending.clear();
                self.meta_refused.clear();
                self.view.control.inflight = 0;
                self.view.control.forced = None;
                self.files_reset();
                // Klipper's objects first: the subscription is what the first real frame waits for. When Klipper
                // isn't ready the request fails, and notify_klippy_ready asks again.
                self.klippy_ready();
                self.request("server.info", Value::Null, Req::Info);
                self.request("server.files.roots", Value::Null, Req::Roots);
                self.request_identity();
                self.dirty = true;
            }
            Incoming::Disconnected => {
                self.state.connected = false;
                self.listing = false;
                self.pending.clear();
                self.view.control.inflight = 0;
                self.view.control.forced = None;
                self.files_reset();
                self.caselight_disconnected();
                self.dirty = true;
            }
            Incoming::Notify { method, params } => self.notify(&method, params),
            Incoming::Reply { id, result } => {
                if let Some(why) = self.pending.remove(&id) {
                    match result {
                        Ok(v) => self.reply(why, v),
                        Err((code, message)) => self.refused(why, code, &message),
                    }
                }
            }
        }
    }

    fn request_identity(&mut self) {
        self.request("server.database.get_item", json!({"namespace": "fluidd", "key": "uiSettings"}), Req::Fluidd);
        self.request(
            "server.database.get_item",
            json!({"namespace": "valve_oil_ui", "key": "identity"}),
            Req::Identity,
        );
        // The VO screen's brightness and sleep, which VO UI may change too.
        self.request("server.database.get_item", json!({"namespace": "valve_oil_ui", "key": "vo_screen"}), Req::Screen);
        self.request(
            "server.database.get_item",
            json!({"namespace": "valve_oil_ui", "key": "vo_screen_caselight_slept"}),
            Req::CaselightSlept,
        );
    }

    /// Klipper is ready: learn its objects and subscribe; the rest is read once the subscription is answered.
    fn klippy_ready(&mut self) {
        self.listing = true;
        self.caselight_klippy_lost();
        self.request("printer.objects.list", Value::Null, Req::Objects);
    }

    fn reply(&mut self, why: Req, mut v: Value) {
        // The printer's name, accent, icon, and the screen's settings are asked for every minute and seldom change:
        // a frame only when they did.
        match why {
            Req::Fluidd => {
                self.dirty |= self.state.set_fluidd_settings(&v["value"]);
                return;
            }
            Req::Identity => {
                self.dirty |= self.state.set_identity(&v["value"]);
                return;
            }
            Req::Screen => {
                self.screen_prefs(Some(&v["value"]));
                return;
            }
            _ => {}
        }
        self.dirty = true;
        match why {
            Req::Info => {
                let state = v["klippy_state"].as_str().unwrap_or("");
                self.state.printer.klippy = Klippy::parse(state);
                let components = v["components"]
                    .as_array()
                    .map(|a| a.iter().filter_map(Value::as_str).map(String::from).collect::<Vec<_>>())
                    .unwrap_or_default();
                self.state.spoolman = components.iter().any(|c| c == "spoolman");
                if self.state.spoolman {
                    self.request("server.spoolman.get_spool_id", Value::Null, Req::SpoolId);
                }
                self.timelapse_component(components.iter().any(|c| c == "timelapse"));
                if self.state.printer.klippy == Klippy::Ready && !self.listing {
                    self.klippy_ready();
                }
            }
            Req::Objects => {
                self.state.printer.set_objects(&v);
                let sub = self.state.printer.subscription();
                self.request("printer.objects.subscribe", sub, Req::Subscribe);
            }
            Req::Subscribe => {
                self.state.printer.merge_owned(v.get_mut("status").map(Value::take).unwrap_or_default());
                self.state.printer.klippy = Klippy::Ready;
                self.request("printer.gcode.help", Value::Null, Req::Commands);
                self.request("server.history.list", json!({"limit": 1, "order": "desc"}), Req::History);
                self.request("server.temperature_store", json!({"include_monitors": false}), Req::TempStore);
                self.request("printer.objects.query", json!({"objects": {"configfile": ["settings"]}}), Req::Settings);
                self.after_status();
                self.load_filament_list();
                if self.box_or_controller() {
                    self.request(
                        "server.gcode_store",
                        json!({"count": crate::data::box_model::CONSOLE_LINES}),
                        Req::GcodeStore,
                    );
                }
            }
            Req::Resubscribe => {
                self.state.printer.merge_owned(v.get_mut("status").map(Value::take).unwrap_or_default())
            }
            Req::Settings => {
                self.state.printer.set_settings(&v["status"]["configfile"]["settings"]);
                self.caselight_settings_ready();
            }
            Req::TempStore => self.state.printer.load_temperature_store(&v),
            Req::Commands => {
                self.state.commands =
                    v.as_object().map(|o| o.keys().map(|k| k.to_uppercase()).collect()).unwrap_or_default()
            }
            Req::History => {
                self.state.last_job = PastJob::from_history(&v);
                self.keep_job_files();
                if let Some(job) = self.state.last_job.clone() {
                    self.load_thumbnail(&job.filename, &job.meta);
                }
            }
            Req::Meta(name) => {
                self.loading.remove(&format!("meta:{name}"));
                self.meta_refused.remove(&name);
                let meta = FileMeta::parse(&name, &v);
                self.load_thumbnail(&name, &meta);
                self.state.meta.insert(name, meta);
                self.keep_job_files();
            }
            Req::Fluidd | Req::Identity | Req::Screen => {}
            Req::System(r) => self.system_reply(r, v),
            Req::Saver(r) => self.saver_reply(r, v),
            Req::Timelapse => self.timelapse_reply(Some(&v)),
            Req::CaselightSlept => self.caselight_slept_loaded(v["value"].as_bool().unwrap_or(false)),
            Req::CaselightRestore => self.caselight_restore_done(true, None),
            Req::CaselightBg => {}
            Req::Roots => {
                for root in v.as_array().into_iter().flatten() {
                    if let (Some(name), Some(path)) = (root["name"].as_str(), root["path"].as_str()) {
                        self.roots.insert(name.to_string(), paths::host(path));
                    }
                }
                if let Some(job) = self.state.last_job.clone() {
                    self.load_thumbnail(&job.filename, &job.meta);
                }
                let current: Vec<(String, FileMeta)> =
                    self.state.meta.iter().map(|(k, m)| (k.clone(), m.clone())).collect();
                for (name, meta) in current {
                    self.load_thumbnail(&name, &meta);
                }
            }
            Req::SpoolId => match v["spool_id"].as_u64() {
                Some(id) => self.request(
                    "server.spoolman.proxy",
                    json!({"request_method": "GET", "path": format!("/v1/spool/{id}"), "use_v2_response": true}),
                    Req::Spool,
                ),
                None => self.state.spool = None,
            },
            Req::Spool => {
                let s = &v["response"];
                self.state.spool = s["id"].as_u64().map(|id| Spool {
                    id,
                    remaining_weight: s["remaining_weight"].as_f64(),
                    initial_weight: s["initial_weight"].as_f64(),
                });
            }
            Req::Action => {}
            Req::TagWrite(slot, filament) => self.tag_ended(slot, &filament, None),
            Req::Files(r) => self.files_reply(r, v),
            Req::Print(why) => self.print_reply(why, Ok(v)),
            Req::Move => self.move_done(),
            Req::ProbeNotice => self.probe_notice_answered(None),
            Req::BoxSettings => {
                self.loading.remove("box-settings");
                qbox::take_settings(&mut self.state, &v);
            }
            Req::GcodeStore => {
                let lines: Vec<String> = v["gcode_store"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter(|l| l["type"].as_str() != Some("command"))
                    .filter_map(|l| l["message"].as_str().map(String::from))
                    .collect();
                self.state.console = lines;
                self.trim_console();
            }
        }
    }

    fn trim_console(&mut self) {
        let n = self.state.console.len();
        if n > crate::data::box_model::CONSOLE_LINES {
            self.state.console.drain(..n - crate::data::box_model::CONSOLE_LINES);
        }
    }

    /// A Box is connected or QIDI's controller is there (the external spool without a Box).
    fn box_or_controller(&self) -> bool {
        let count = self.state.printer.variable("box_count");
        let count = count.as_f64().or_else(|| count.as_str().and_then(|v| v.parse().ok())).unwrap_or(0.0);
        count > 0.0 || self.state.printer.has("multi_color_controller")
    }

    fn refused(&mut self, why: Req, code: i64, message: &str) {
        match why {
            // A key that was never saved means the default (Moonraker answers -32601 over its socket, 404 over HTTP).
            Req::Fluidd | Req::Identity => {}
            Req::Screen => self.screen_prefs(None),
            Req::CaselightSlept | Req::CaselightBg => {}
            Req::Settings => {
                self.note(format_args!("request failed ({code}): {message}"));
                self.caselight_settings_ready();
            }
            Req::Timelapse => self.timelapse_reply(None),
            Req::CaselightRestore => self.caselight_restore_done(false, Some(message)),
            // Klipper isn't ready, or is restarting: asked again in 2 seconds.
            Req::System(_) => {}
            // Without Moonraker's history, the screensavers that need it show the clock.
            Req::Saver(_) => {}
            Req::Meta(name) => {
                self.loading.remove(&format!("meta:{name}"));
                self.meta_refused.insert(name, Instant::now());
            }
            Req::Objects | Req::Subscribe | Req::Resubscribe => self.listing = false,
            Req::BoxSettings => {
                self.loading.remove("box-settings");
            }
            Req::TagWrite(slot, filament) => self.tag_ended(slot, &filament, Some(message.to_string())),
            Req::Action | Req::Move => {
                if matches!(why, Req::Move) {
                    self.move_done();
                }
                // As VO UI's `attempt` reports a command that failed.
                self.note(format_args!("refused: {message}"));
                self.toast(Toast::error(message, Instant::now()));
            }
            Req::Files(r) => self.files_refused(r, message),
            Req::ProbeNotice => {
                self.note(format_args!("refused: {message}"));
                self.probe_notice_answered(Some(message));
            }
            Req::Print(why) => {
                self.note(format_args!("refused: {message}"));
                self.print_reply(why, Err(message.to_string()));
            }
            _ => self.note(format_args!("request failed ({code}): {message}")),
        }
    }

    /// The notifications [`App::notify`] acts on. Moonraker's thread passes on only these, so the others, such as
    /// the system's load each second, don't wake the loop.
    pub fn handles(method: &str) -> bool {
        matches!(
            method,
            "notify_status_update"
                | "notify_klippy_ready"
                | "notify_klippy_shutdown"
                | "notify_klippy_disconnected"
                | "notify_history_changed"
                | "notify_filelist_changed"
                | "notify_active_spool_set"
                | "notify_gcode_response"
        )
    }

    fn notify(&mut self, method: &str, mut params: Value) {
        if method == "notify_status_update" {
            let status = params.get_mut(0).map(Value::take).unwrap_or_default();
            let caselight =
                status.get(crate::data::lights::CASELIGHT_PIN).and_then(|o| o.get("value")).and_then(Value::as_f64);
            self.state.printer.merge_owned(status);
            if let Some(v) = caselight {
                self.caselight_status_changed(v);
            }
            self.after_status();
            self.pace.status();
            return;
        }
        let params = &params;
        match method {
            "notify_klippy_ready" => {
                self.state.printer.klippy = Klippy::Ready;
                self.klippy_ready();
                self.dirty = true;
            }
            "notify_klippy_shutdown" => {
                self.state.printer.klippy = Klippy::Shutdown;
                self.caselight_klippy_lost();
                self.dirty = true;
            }
            "notify_klippy_disconnected" => {
                self.state.printer.klippy = Klippy::Disconnected;
                self.caselight_klippy_lost();
                self.dirty = true;
            }
            "notify_history_changed" => {
                self.files_history(params);
                self.request("server.history.list", json!({"limit": 1, "order": "desc"}), Req::History)
            }
            "notify_filelist_changed" => {
                // A file whose metadata was refused is asked for again once Moonraker says it changed.
                for key in ["item", "source_item"] {
                    if let Some(path) = params[0][key]["path"].as_str() {
                        self.meta_refused.remove(path);
                    }
                }
                self.files_changed(params)
            }
            "notify_active_spool_set" => self.request("server.spoolman.get_spool_id", Value::Null, Req::SpoolId),
            // Console lines, for a failed Box step's error; the next frame shows it.
            "notify_gcode_response" => {
                if let Some(line) = params[0].as_str() {
                    self.state.console.push(line.to_string());
                    self.trim_console();
                }
            }
            _ => {}
        }
    }

    /// Reads what a status change makes necessary: the printing file's metadata, unless Moonraker refused it lately.
    fn after_status(&mut self) {
        let now = Instant::now();
        self.dirty |= self.view.control.settle(&self.state.printer, now);
        let name = self.state.printer.text("print_stats", "filename");
        if name != self.job_file {
            self.job_file = name.to_string();
            self.meta_refused.clear();
            self.keep_job_files();
        }
        let name = &self.job_file;
        if name.is_empty()
            || self.state.meta.contains_key(name)
            || self.meta_refused.get(name).is_some_and(|at| now.duration_since(*at) < META_RETRY)
            || !self.loading.insert(format!("meta:{name}"))
        {
            return;
        }
        let name = name.clone();
        self.request("server.files.metadata", json!({ "filename": name }), Req::Meta(name));
    }

    /// Thumbnails and metadata are kept for the job's file and the last print's only, the two Home and the print's
    /// screens show, so they don't pile up with every file printed.
    fn keep_job_files(&mut self) {
        let job = self.state.printer.text("print_stats", "filename");
        let last = self.state.last_job.as_ref().map(|j| j.filename.as_str());
        let keep = |name: &String| name == job || Some(name.as_str()) == last;
        self.state.thumbs.retain(|name, _| keep(name));
        self.state.meta.retain(|name, _| keep(name));
    }

    fn load_thumbnail(&mut self, name: &str, meta: &FileMeta) {
        if self.state.thumbs.contains_key(name) {
            return;
        }
        let (Some(root), Some(thumb)) = (self.roots.get("gcodes"), meta.thumbnail_for(thumbs::SIZE as u32)) else {
            return;
        };
        if !self.loading.insert(format!("thumb:{name}")) {
            return;
        }
        let path = root.join(meta.thumbnail_path(thumb));
        let (tx, name) = (self.tx.clone(), name.to_string());
        std::thread::Builder::new()
            .name("thumbnail".into())
            .stack_size(256 * 1024)
            .spawn(move || {
                let _ = tx.send(Event::Thumb(name, thumbs::decode_file(&path)));
            })
            .ok();
    }

    /// QIDI's filament list, which names slots on firmware before 01.01.07.01, and its firmware filament database,
    /// which a slot's filament page offers on 01.01.07.01. Both are read from Moonraker's `config` root after every
    /// Klipper start, as Klipper and QIDI's app read them then.
    fn load_filament_list(&mut self) {
        let Some(root) = self.roots.get("config").cloned() else { return };
        if !self.box_or_controller() {
            return;
        }
        if self.loading.insert("filament-list".into()) {
            let (tx, path) = (self.tx.clone(), root.join(crate::data::filaments::LEGACY_LIST_PATH));
            std::thread::Builder::new()
                .name("filament-list".into())
                .stack_size(128 * 1024)
                .spawn(move || {
                    let list = std::fs::read_to_string(path).ok().map(|t| data_qbox::parse_filament_list(&t));
                    let _ = tx.send(Event::FilamentList(list));
                })
                .ok();
        }
        if self.state.printer.has("multi_color_controller") && self.loading.insert("filament-db".into()) {
            let (tx, path) = (self.tx.clone(), root.join(crate::data::filaments::DATABASE_PATH));
            std::thread::Builder::new()
                .name("filament-db".into())
                .stack_size(256 * 1024)
                .spawn(move || {
                    let text = std::fs::read_to_string(path).ok();
                    let db = text.and_then(|t| crate::data::filaments::parse_database(&t));
                    let _ = tx.send(Event::FilamentDb(db));
                })
                .ok();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ui::frame::MemoryPanel;
    use std::path::Path;

    pub(super) fn app() -> App {
        let (tx, _rx) = mpsc::channel();
        let mr = Moonraker::start(PathBuf::from("/nonexistent/vo-screen-app-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(Path::new("tests/fixtures/home.json")).unwrap();
        app.state = state;
        app.view = view;
        app
    }

    fn thumb() -> Decoded {
        let img = || crate::gfx::image::Image::from_bgra(1, 1, 1, vec![0, 0, 0, 255]);
        Decoded { image: img(), faded: img(), part: (0.0, 1.0) }
    }

    fn metadata_asked(app: &App) -> usize {
        app.pending.values().filter(|r| matches!(r, Req::Meta(_))).count()
    }

    #[test]
    fn only_the_jobs_and_the_last_prints_pictures_are_kept() {
        let mut app = app();
        let last = app.state.last_job.as_ref().map(|j| j.filename.clone()).expect("the fixture's last print");
        for i in 0..20 {
            let name = format!("part{i}.gcode");
            app.notify("notify_status_update", json!([{"print_stats": {"filename": name}}]));
            app.handle(Event::Thumb(name.clone(), Some(thumb())));
            app.reply(Req::Meta(name.clone()), json!({"estimated_time": 60}));
        }
        let mut kept: Vec<&String> = app.state.thumbs.keys().chain(app.state.meta.keys()).collect();
        kept.sort();
        kept.dedup();
        assert_eq!(kept.len(), 2, "{kept:?}");
        assert!(kept.contains(&&"part19.gcode".to_string()) && kept.contains(&&last));
    }

    #[test]
    fn metadata_moonraker_refused_waits_for_a_change() {
        let mut app = app();
        let update = json!([{"print_stats": {"filename": "gone.gcode"}}]);
        app.notify("notify_status_update", update.clone());
        assert_eq!(metadata_asked(&app), 1);
        let id = *app.pending.iter().find(|(_, r)| matches!(r, Req::Meta(_))).unwrap().0;
        app.moonraker(Incoming::Reply { id, result: Err((404, "File not found".into())) });
        for _ in 0..10 {
            app.notify("notify_status_update", update.clone());
        }
        assert_eq!(metadata_asked(&app), 0, "not asked again with each update");
        app.notify(
            "notify_filelist_changed",
            json!([{"action": "create_file", "item": {"root": "gcodes", "path": "gone.gcode"}}]),
        );
        app.notify("notify_status_update", update.clone());
        assert_eq!(metadata_asked(&app), 1, "asked again once Moonraker says the file changed");
        let id = *app.pending.iter().find(|(_, r)| matches!(r, Req::Meta(_))).unwrap().0;
        app.moonraker(Incoming::Reply { id, result: Err((404, "File not found".into())) });
        app.meta_refused.values_mut().for_each(|at| *at -= META_RETRY);
        app.notify("notify_status_update", update);
        assert_eq!(metadata_asked(&app), 1, "and after a minute");
    }

    #[test]
    fn settings_left_open_stops_asking_valve_oils_status_after_the_sleep_time() {
        let mut app = app();
        app.state.connected = true;
        app.state.system.prefs.sleep_minutes = 5;
        app.act(Action::Tab(Tab::Settings));
        let start = Instant::now();
        app.system_tick(start);
        assert!(app.sys_status_wanted(), "Settings → Screen asks");
        // A print keeps the screen lit, so it never sleeps; ten minutes without a touch.
        app.state.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        app.sys_touched_at(start - Duration::from_secs(600));
        app.system_tick(start);
        assert!(!app.sys_status_wanted(), "not asked while nobody has touched it for the sleep time");
        app.wake(&Touch::Down(10.0, 10.0), start);
        app.system_tick(start);
        assert!(app.sys_status_wanted(), "a touch asks again at once");
    }
}
