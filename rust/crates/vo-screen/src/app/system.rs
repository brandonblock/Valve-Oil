//! The app's side of Settings, Klipper stopped, and standby: status-service requests on short-lived threads and what
//! their answers change (as VO UI's `state/valve-oil.ts`, `state/uninstall.ts`, Settings → Network, and Settings →
//! General's time zone handle them),
//! polling only while a screen shows what's polled, Klipper's state while it isn't ready, the backlight, and when the
//! screen goes to standby and wakes.

use super::{App, Event, Req};
use crate::data::commands;
use crate::data::lights;
use crate::data::printer::Klippy;
use crate::data::status_service::{self, Answer};
use crate::data::system::{ScreenPrefs, Versions};
use crate::data::time_zone;
use crate::data::vo_status::{self, parse_job};
use crate::data::wifi;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::panel::backlight;
use crate::panel::touch::Touch;
use crate::screens::settings::{self, screen, Act, Ask, Edit, Editing, Local as SettingsView, Pane, TimeZonePage};
use crate::screens::{klipper, Action, Tab, View};
use crate::ui::keyboard::Keys;
use crate::ui::slider;
use serde_json::{json, Value};
use std::path::Path;
use std::time::{Duration, Instant};

/// How often Klipper's state is asked for while it isn't ready, as VO UI asks.
const KLIPPY_POLL: Duration = Duration::from_secs(2);
/// The longest a name or password typed on the keyboard may be.
const TEXT_LIMIT: usize = wifi::MAX_PASSWORD;

/// A status-service request.
#[derive(Clone, Debug, PartialEq)]
pub enum Call {
    Status,
    CheckNow,
    UpdateNow,
    AutoUpdate,
    Uninstall,
    Screen,
    UsbInstall,
    Wifi,
    WifiScan,
    WifiJoin,
    TimeZone,
    SetTimeZone,
    SetClock,
}

/// A status-service answer, from its thread.
pub struct Reply {
    pub call: Call,
    pub result: Result<Answer, String>,
}

/// A Moonraker request for these screens.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum MrReq {
    /// `server.info` while Klipper isn't ready.
    KlippyState,
    /// `printer.info`: Klipper's message, version, and the host name.
    PrinterInfo,
    /// `server.info` for Moonraker's version.
    ServerInfo,
}

/// What the app keeps for these screens between events.
pub struct Local {
    next_status: Option<Instant>,
    status_busy: bool,
    wifi_busy: bool,
    time_zone_busy: bool,
    next_wifi: Option<Instant>,
    next_klippy: Instant,
    /// Whether the status was wanted at the last tick, to ask at once when it starts being wanted.
    status_wanted: bool,
    /// The Settings tab shown at the last tick.
    shown_pane: Option<Pane>,
    /// The last touch, or the last moment a print ran or Klipper wasn't ready.
    active_at: Instant,
    /// The last touch.
    touch_at: Instant,
    standby_key: Option<u64>,
    /// Standby asked for through the control file, kept whatever the sleep time is until a touch.
    pub(super) held_standby: bool,
    sliding: bool,
    /// The brightness the backlight was last set to.
    backlight: Option<f64>,
    /// Standby case-light lifecycle: tracks sleep turn-off, external overrides, and pending restore retries.
    caselight_sleep: CaselightSleep,
    /// True while a `SET_PIN` restore command is in flight to Moonraker.
    caselight_restore_inflight: bool,
    /// Waiting for a fresh `machine.timelapse.get_settings` reply before deciding whether standby turns the light off.
    caselight_sleep_pending: bool,
    /// True once `configfile.settings` has been loaded for the current Klipper session.
    settings_ready: bool,
    /// Whether Moonraker reported the `timelapse` component on connect.
    has_timelapse: bool,
    /// True while `machine.timelapse.get_settings` is in flight.
    timelapse_inflight: bool,
    /// Whether a print was running at the previous tick, to refresh timelapse settings on print start.
    was_printing: bool,
    /// Valve Oil's status was asked for once at start, to say why a USB installer this screen started didn't take the
    /// touchscreen over (the launcher starts the VO screen again when it fails), and its answer came.
    start_asked: bool,
    start_answered: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum CaselightSleep {
    /// Standby did not turn the case light off (or it was already restored or changed externally).
    Idle,
    /// Standby sent `SET_PIN 0` and is waiting for Klipper to report `value <= 0`.
    TurningOff,
    /// Klipper confirmed `value <= 0` after standby turned the case light off.
    Off,
    /// Wake or startup requested restoring the light, waiting until Moonraker, Klipper, and settings are ready.
    PendingRestore,
}

impl CaselightSleep {
    fn is_slept(self) -> bool {
        matches!(self, CaselightSleep::TurningOff | CaselightSleep::Off)
    }

    fn needs_restore(self) -> bool {
        self != CaselightSleep::Idle
    }

    /// Updates sleep state from a live `output_pin caselight` status notification while asleep.
    /// Returns `true` if an external change cancelled the pending wake restore.
    fn on_status_while_asleep(&mut self, value: f64) -> bool {
        match (*self, value > 0.0) {
            (CaselightSleep::TurningOff, false) => {
                *self = CaselightSleep::Off;
                false
            }
            (CaselightSleep::Off, true) => {
                *self = CaselightSleep::Idle;
                true
            }
            _ => false,
        }
    }
}

impl Local {
    pub fn new() -> Local {
        let now = Instant::now();
        Local {
            next_status: None,
            status_busy: false,
            wifi_busy: false,
            time_zone_busy: false,
            next_wifi: None,
            next_klippy: now,
            status_wanted: false,
            shown_pane: None,
            active_at: now,
            touch_at: now,
            standby_key: None,
            held_standby: false,
            sliding: false,
            backlight: None,
            caselight_sleep: CaselightSleep::Idle,
            caselight_restore_inflight: false,
            caselight_sleep_pending: false,
            settings_ready: false,
            has_timelapse: false,
            timelapse_inflight: false,
            was_printing: false,
            start_asked: false,
            start_answered: false,
        }
    }
}

/// Settings' tabs and the keyboard, drawn unseen once at startup so their first visit doesn't wait for glyphs.
pub fn warm_views() -> Vec<View> {
    let panes = [Pane::Screen, Pane::Updates, Pane::Network, Pane::About];
    let mut views: Vec<View> = panes
        .into_iter()
        .map(|pane| View {
            tab: Tab::Settings,
            settings: SettingsView { pane, ..Default::default() },
            ..View::default()
        })
        .collect();
    let edit = Edit { what: Editing::Name, keys: Keys::new("", TEXT_LIMIT), show: false, message: String::new() };
    let settings = SettingsView { edit: Some(edit), ..Default::default() };
    views.push(View { tab: Tab::Settings, settings, ..View::default() });
    views
}

/// The status-service request a confirmed question sends, as VO UI sends it: Update now (`state/valve-oil.ts`
/// `updateNow`), Uninstall (`state/uninstall.ts` `startUninstall`, keeping the OS optimizations unless they're to be
/// undone), and the touchscreen switch (`switchScreen`, said to come from the screen).
pub fn answer(ask: &Ask, undo_os: bool) -> (Call, &'static str, Value) {
    match ask {
        Ask::UpdateNow => (Call::UpdateNow, "update-now", json!({})),
        Ask::Uninstall => (Call::Uninstall, "uninstall", json!({ "keep_system_optimizations": !undo_os })),
        Ask::Screen(app) => (Call::Screen, "screen", json!({ "use": app, "source": "screen" })),
        Ask::UsbInstall(zip) => (Call::UsbInstall, "usb-install", json!({ "zip": zip })),
    }
}

fn ok(a: &Answer) -> bool {
    (200..300).contains(&a.status)
}

/// A refusal's text and the printer's reasons, from a failed request.
fn refusal(result: &Result<Answer, String>) -> (String, Vec<vo_status::Blocker>) {
    match result {
        Ok(a) => (
            vo_status::error_text(a.status, &a.body),
            if a.status == 409 { vo_status::blockers(&a.body["blocked_by"]) } else { Vec::new() },
        ),
        Err(e) => (e.clone(), Vec::new()),
    }
}

impl App {
    /// Calls the status service off the drawing thread; the answer comes back as [`Event::Status`].
    fn status_call(&self, call: Call, route: &'static str, body: Option<Value>) {
        let tx = self.tx.clone();
        std::thread::Builder::new()
            .name("status".into())
            .stack_size(128 * 1024)
            .spawn(move || {
                let result = match &body {
                    Some(b) => status_service::post(route, b),
                    None => status_service::get(route),
                };
                let _ = tx.send(Event::Status(Reply { call, result }));
            })
            .ok();
    }

    fn poll_status(&mut self) {
        if !self.sys.status_busy {
            self.sys.status_busy = true;
            self.status_call(Call::Status, "status", None);
        }
    }

    fn load_wifi(&mut self) {
        if !self.sys.wifi_busy {
            self.sys.wifi_busy = true;
            self.status_call(Call::Wifi, "wifi", None);
        }
    }

    fn load_time_zone(&mut self) {
        if !self.sys.time_zone_busy {
            self.sys.time_zone_busy = true;
            self.status_call(Call::TimeZone, "time-zone", None);
        }
    }

    fn print_paused(&self) -> bool {
        self.state.printer.text("print_stats", "state") == "paused"
    }

    fn print_running(&self) -> bool {
        let p = &self.state.printer;
        let state = p.text("print_stats", "state");
        state == "printing" || (state != "paused" && p.get("virtual_sdcard", "is_active").as_bool() == Some(true))
    }

    fn visible_pane(&self) -> Option<Pane> {
        let v = &self.view;
        (v.tab == Tab::Settings && v.settings.edit.is_none() && !v.standby).then_some(v.settings.pane)
    }

    /// Called every pass of the event loop: polling that's due, the panes coming into view, and standby.
    pub(super) fn system_tick(&mut self, now: Instant) {
        self.saver_tick(now, self.touched);
        // Klipper's state and message while it isn't ready, every 2 seconds, as VO UI's initKlippy.
        if self.state.connected && self.state.printer.klippy != Klippy::Ready && now >= self.sys.next_klippy {
            self.sys.next_klippy = now + KLIPPY_POLL;
            self.request("server.info", Value::Null, Req::System(MrReq::KlippyState));
            self.request("printer.info", Value::Null, Req::System(MrReq::PrinterInfo));
        }

        // A tab coming into view.
        let pane = self.visible_pane();
        if pane != self.sys.shown_pane {
            self.sys.shown_pane = pane;
            if pane != Some(Pane::Screen) {
                self.saver_previews_drop();
            }
            match pane {
                // The Screensaver row shows the chosen one drawn small, after the pane's first frame.
                Some(Pane::Screen) => {
                    self.saver_load();
                    self.saver_previews();
                }
                Some(Pane::Network) => {
                    self.load_wifi();
                }
                Some(Pane::About) => {
                    self.load_time_zone();
                    self.request("printer.info", Value::Null, Req::System(MrReq::PrinterInfo));
                    self.request("server.info", Value::Null, Req::System(MrReq::ServerInfo));
                }
                _ => {}
            }
        }
        // The Gallery's pictures: read when the Gallery or its small drawing shows, and dropped when neither does.
        self.saver_pictures();
        let settings = &self.view.settings;
        if self.view.tab != Tab::Settings
            && (settings.edit.is_some() || settings.ask.is_some() || settings.time_zone.is_some())
        {
            self.view.settings.edit = None;
            self.view.settings.ask = None;
            self.view.settings.time_zone = None;
            self.state.system.time_zone.error.clear();
        }

        // Valve Oil's status: while Screen, Updates, or About shows it and the screen hasn't gone the sleep time
        // without a touch (a print keeps it lit, but Settings left open doesn't ask all print long; a touch asks at
        // once), while Klipper stopped may need to hide its restarts for an update, and while an update or uninstall
        // runs.
        let u = &self.state.system.updates;
        let minutes = self.state.system.prefs.sleep_minutes;
        let dozing = minutes > 0 && now.duration_since(self.sys.touch_at) >= Duration::from_secs(minutes as u64 * 60);
        let wanted = (matches!(pane, Some(Pane::Screen | Pane::Updates | Pane::About)) && !dozing)
            || klipper::shown(&self.state)
            || u.expect_update
            || u.running()
            || u.uninstall_job.as_ref().is_some_and(|j| j.state == "running")
            || u.usb_job.as_ref().is_some_and(|j| j.state == "running");
        if !self.sys.start_asked && self.state.connected && !self.sys.status_busy {
            self.sys.start_asked = true;
            self.poll_status();
        }
        if wanted && !self.sys.status_wanted {
            self.state.system.updates.fresh = false;
            self.poll_status();
        } else if wanted && self.sys.next_status.is_some_and(|at| now >= at) {
            self.sys.next_status = None;
            self.poll_status();
        }
        self.sys.status_wanted = wanted;

        // The Wi-Fi every 2 seconds while a scan or a join runs and Network is open.
        let n = &self.state.system.network;
        let running = n.wifi.as_ref().is_some_and(|w| w.scan_state == "scanning" || w.join.state == "joining");
        if pane == Some(Pane::Network) && running && self.sys.next_wifi.is_some_and(|at| now >= at) {
            self.sys.next_wifi = None;
            self.load_wifi();
        }

        // Standby: after the sleep time without a touch while Klipper is ready and Moonraker is connected, between
        // prints unless `sleep_during_print` is on. A paused print wakes it, and so does the probe Z offset notice,
        // which keeps it lit until it's acknowledged.
        let print_paused = self.print_paused();
        let print_running = self.print_running();
        if print_running && !self.sys.was_printing {
            self.refresh_timelapse();
        }
        self.sys.was_printing = print_running;

        let can_sleep = can_enter_standby(
            self.state.printer.klippy == Klippy::Ready,
            self.state.connected,
            print_paused,
            print_running,
            self.state.system.prefs.sleep_during_print,
        ) && !self.probe_notice_shown();
        if !can_sleep {
            self.sys.active_at = now;
        }
        if self.view.standby && (!can_sleep || minutes == 0) && (!self.sys.held_standby || self.probe_notice_shown()) {
            self.view.standby = false;
            self.sys.caselight_sleep_pending = false;
            self.sys.active_at = now;
            self.dirty = true;
            self.wake_caselight();
            self.woke();
        } else if self.view.standby
            && print_running
            && self.state.timelapse_enabled
            && self.sys.caselight_sleep.is_slept()
        {
            // A timelapse print started while the screen was already asleep: restore the case light.
            self.sys.caselight_sleep_pending = false;
            self.wake_caselight();
        } else if !self.view.standby
            && can_sleep
            && minutes > 0
            && now.duration_since(self.sys.active_at) >= Duration::from_secs(minutes as u64 * 60)
        {
            self.view.standby = true;
            self.trim_at = Some(now + super::TRIM_AFTER);
            self.view.dialog = None;
            self.view.control.leave_move();
            self.view.settings.ask = None;
            self.view.settings.picker = false;
            self.pressed = None;
            self.sys.standby_key = None;
            self.dirty = true;
            if print_running
                && self.sys.has_timelapse
                && self.state.system.prefs.caselight_sleep
                && lights::has_caselight(&self.state.printer)
                && lights::caselight_on(&self.state.printer)
            {
                // Re-read timelapse settings right before turning off the light during a print.
                self.sys.caselight_sleep_pending = true;
                self.refresh_timelapse();
            } else {
                self.sleep_caselight(print_running);
            }
            self.saver_load();
            self.apply_backlight();
        }
    }

    /// A touch: wakes from standby without acting on what's under the finger. True when the touch was the wake-up.
    pub(super) fn wake(&mut self, t: &Touch, at: Instant) -> bool {
        if let Touch::Down(..) = t {
            self.sys.active_at = at;
            self.sys.touch_at = at;
            self.sys.held_standby = false;
            if self.view.standby {
                self.view.standby = false;
                self.sys.caselight_sleep_pending = false;
                self.dirty = true;
                self.wake_caselight();
                self.woke();
                return true;
            }
        }
        false
    }

    #[cfg(test)]
    pub(super) fn sys_status_wanted(&self) -> bool {
        self.sys.status_wanted
    }

    #[cfg(test)]
    pub(super) fn sys_touched_at(&mut self, at: Instant) {
        self.sys.touch_at = at;
    }

    /// The screen woke: the backlight comes back, and the screensaver's kept pictures go.
    fn woke(&mut self) {
        self.apply_backlight();
        self.renderer.icons.stills.borrow_mut().clear();
        self.saver_pictures();
    }

    /// Whether the standby frame would look as it did, so it needn't be recorded again.
    pub(super) fn standby_unchanged(&mut self) -> bool {
        if !self.view.standby {
            self.sys.standby_key = None;
            return false;
        }
        let key = crate::screens::saver::key(&self.state, &self.look);
        if self.sys.standby_key == Some(key) {
            return true;
        }
        self.sys.standby_key = Some(key);
        false
    }

    /// The slider's touch target under (x, y), if there is one.
    fn slider_at(&self, x: f32, y: f32) -> Option<Rect> {
        self.hits
            .iter()
            .rev()
            .find(|(r, _)| r.contains(x, y))
            .filter(|(_, a)| *a == Action::Settings(Act::Brightness))
            .map(|(r, _)| *r)
    }

    /// A press, drag, or tap on the brightness slider: the backlight follows at once, and the value is saved when
    /// the finger lifts. True when the touch was on the slider.
    pub(super) fn slide(&mut self, from: (f32, f32), to: (f32, f32), done: bool) -> bool {
        let Some(target) = self.slider_at(from.0, from.1) else { return false };
        let value = screen::brightness_at(slider::value_at(target, to.0));
        self.sys.sliding = !done;
        if value != self.state.system.prefs.brightness {
            self.state.system.prefs.brightness = value;
            self.apply_backlight();
            self.dirty = true;
        }
        if done {
            self.send(commands::screen_brightness(value));
        }
        true
    }

    /// The finger lifted after a drag: saves the brightness if it was the slider being dragged.
    pub(super) fn slide_released(&mut self) {
        if std::mem::take(&mut self.sys.sliding) {
            self.send(commands::screen_brightness(self.state.system.prefs.brightness));
        }
    }

    fn persist_caselight_slept(&mut self, slept: bool) {
        if self.state.connected {
            let call = commands::caselight_slept(slept);
            self.request(call.method, call.params, Req::CaselightBg);
        }
    }

    fn sleep_caselight(&mut self, print_running: bool) {
        if self.sys.caselight_sleep != CaselightSleep::Idle {
            return;
        }
        let has_light = lights::has_caselight(&self.state.printer);
        let value = self.state.printer.num(lights::CASELIGHT_PIN, "value").unwrap_or(0.0);
        if should_sleep_caselight(
            self.state.system.prefs.caselight_sleep,
            print_running,
            self.state.timelapse_enabled,
            has_light,
            value,
        ) {
            self.sys.caselight_sleep = CaselightSleep::TurningOff;
            let call = lights::set_caselight(0.0);
            self.request(call.method, call.params, Req::CaselightBg);
            self.persist_caselight_slept(true);
        }
    }

    fn wake_caselight(&mut self) {
        if !self.sys.caselight_sleep.needs_restore() {
            return;
        }
        self.sys.caselight_sleep = CaselightSleep::PendingRestore;
        self.try_restore_caselight();
    }

    fn try_restore_caselight(&mut self) {
        if self.sys.caselight_sleep != CaselightSleep::PendingRestore
            || self.sys.caselight_restore_inflight
            || !self.state.connected
            || self.state.printer.klippy != Klippy::Ready
            || !self.sys.settings_ready
        {
            return;
        }
        if !lights::has_caselight(&self.state.printer) {
            self.sys.caselight_sleep = CaselightSleep::Idle;
            self.persist_caselight_slept(false);
            return;
        }
        self.sys.caselight_restore_inflight = true;
        let call = lights::set_caselight(lights::caselight_scale(&self.state.printer));
        self.request(call.method, call.params, Req::CaselightRestore);
    }

    pub(super) fn caselight_restore_done(&mut self, ok: bool, error: Option<&str>) {
        self.sys.caselight_restore_inflight = false;
        if ok {
            if self.sys.caselight_sleep == CaselightSleep::PendingRestore {
                self.sys.caselight_sleep = CaselightSleep::Idle;
                self.persist_caselight_slept(false);
            }
        } else if let Some(msg) = error {
            self.note(format_args!("caselight restore failed: {msg}"));
        }
    }

    pub(super) fn caselight_status_changed(&mut self, value: f64) {
        if self.view.standby && self.sys.caselight_sleep.on_status_while_asleep(value) {
            self.persist_caselight_slept(false);
        }
    }

    pub(super) fn caselight_slept_loaded(&mut self, slept: bool) {
        if slept && self.sys.caselight_sleep == CaselightSleep::Idle && !self.view.standby {
            self.sys.caselight_sleep = CaselightSleep::PendingRestore;
            self.try_restore_caselight();
        }
    }

    pub(super) fn caselight_settings_ready(&mut self) {
        self.sys.settings_ready = true;
        self.try_restore_caselight();
    }

    pub(super) fn caselight_klippy_lost(&mut self) {
        self.sys.settings_ready = false;
    }

    pub(super) fn caselight_disconnected(&mut self) {
        self.sys.settings_ready = false;
        self.sys.caselight_restore_inflight = false;
        self.sys.timelapse_inflight = false;
        self.sys.caselight_sleep_pending = false;
    }

    pub(super) fn timelapse_component(&mut self, present: bool) {
        self.sys.has_timelapse = present;
        if present {
            self.refresh_timelapse();
        } else {
            self.state.timelapse_enabled = false;
        }
    }

    fn refresh_timelapse(&mut self) {
        if self.state.connected && self.sys.has_timelapse && !self.sys.timelapse_inflight {
            self.sys.timelapse_inflight = true;
            self.request("machine.timelapse.get_settings", Value::Null, Req::Timelapse);
        }
    }

    pub(super) fn timelapse_reply(&mut self, v: Option<&Value>) {
        self.sys.timelapse_inflight = false;
        if let Some(v) = v {
            self.state.timelapse_enabled = v["enabled"].as_bool().unwrap_or(false);
        }
        let print_running = self.print_running();
        if std::mem::take(&mut self.sys.caselight_sleep_pending) && self.view.standby {
            self.sleep_caselight(print_running);
        } else if self.view.standby
            && print_running
            && self.state.timelapse_enabled
            && self.sys.caselight_sleep.is_slept()
        {
            self.wake_caselight();
        }
    }

    pub(super) fn apply_backlight(&mut self) {
        let pct = self.backlight_target();
        if self.sys.backlight == Some(pct) {
            return;
        }
        self.sys.backlight = Some(pct);
        if let Err(e) = backlight::set(Path::new(backlight::DEVICE), pct) {
            self.note(format_args!("backlight not set: {e}"));
        }
    }

    /// The VO screen's settings as read from Moonraker's database (None when they were never saved).
    pub(super) fn screen_prefs(&mut self, v: Option<&Value>) {
        if self.sys.sliding {
            return;
        }
        let prefs = v.map(ScreenPrefs::from_value).unwrap_or_default();
        if prefs != self.state.system.prefs {
            self.state.system.prefs = prefs;
            if !self.state.system.prefs.caselight_sleep && self.sys.caselight_sleep.is_slept() {
                self.wake_caselight();
            }
            self.dirty = true;
        }
        self.apply_backlight();
    }

    pub(super) fn klipper_act(&mut self, a: klipper::Act) {
        // VO UI offers neither restart while Valve Oil updates, as one could interrupt a board flash.
        if self.state.system.updates.running() {
            return;
        }
        match a {
            klipper::Act::FirmwareRestart => self.send(commands::firmware_restart()),
            klipper::Act::Restart => self.send(commands::restart_klipper()),
        }
    }

    pub(super) fn settings_act(&mut self, a: Act) {
        self.dirty = true;
        let local = &mut self.view.settings;
        match a {
            Act::Pane(p) => {
                local.pane = p;
                local.picker = false;
                local.ask = None;
                local.page = 0;
                local.time_zone = None;
            }
            Act::TimeZone => {
                let Some(info) = &self.state.system.time_zone.info else { return };
                let region = time_zone::region(&info.zone).to_string();
                let top = settings::time_zone::top_for(&self.state, &region);
                local.time_zone = Some(TimeZonePage { region, top, drag_from: None });
                self.state.system.time_zone.error.clear();
                self.load_time_zone();
            }
            Act::Region(region) => {
                let top = settings::time_zone::top_for(&self.state, &region);
                if let Some(page) = local.time_zone.as_mut() {
                    *page = TimeZonePage { region, top, drag_from: None };
                }
            }
            Act::Zone(name) => {
                let tz = &mut self.state.system.time_zone;
                if tz.setting.is_some() || tz.info.as_ref().is_some_and(|i| i.zone == name) {
                    return;
                }
                tz.setting = Some(name.clone());
                tz.error.clear();
                self.status_call(Call::SetTimeZone, "time-zone", Some(json!({ "zone": name })));
            }
            Act::Clock(pick) => {
                let tz = &mut self.state.system.time_zone;
                if tz.clock_setting.is_some() {
                    return;
                }
                tz.clock_setting = Some(pick.clone());
                tz.clock_error.clear();
                self.status_call(Call::SetClock, "clock", Some(json!({ "clock": pick })));
            }
            Act::Brightness | Act::Stay => {}
            Act::Sleep(m) => {
                self.state.system.prefs.sleep_minutes = m;
                self.send(commands::screen_sleep(m));
            }
            Act::SleepDuringPrint(enabled) => {
                self.state.system.prefs.sleep_during_print = enabled;
                self.send(commands::screen_sleep_during_print(enabled));
            }
            Act::CaselightSleep(enabled) => {
                self.state.system.prefs.caselight_sleep = enabled;
                if !enabled {
                    self.wake_caselight();
                }
                self.send(commands::caselight_sleep(enabled));
            }
            Act::MotorsOff(m) => self.send(commands::motors_off_minutes(m)),
            Act::SaverPicker(open) => {
                local.picker = open;
                if open {
                    self.saver_load();
                }
                // The page's drawings, or the row's for the screensaver chosen there, after this frame.
                self.saver_previews();
            }
            Act::Saver(saver) => {
                self.state.system.prefs.screensaver = saver;
                self.send(commands::screensaver(saver));
            }
            Act::ScreenApp(app) => {
                if !self.state.system.updates.screen_disabled() {
                    local.ask = Some(Ask::Screen(app));
                }
            }
            Act::EditName => {
                let keys = Keys::new(&self.state.identity.name, TEXT_LIMIT);
                local.edit = Some(Edit { what: Editing::Name, keys, show: false, message: String::new() });
            }
            Act::Accent(i) => {
                let Some(rgb) = screen::PALETTE.get(i).copied() else { return };
                self.state.identity.accent = Some(Color::hex(rgb));
                self.send(commands::accent(rgb));
            }
            Act::CheckNow => {
                let u = &mut self.state.system.updates;
                if u.check_now_disabled() {
                    return;
                }
                u.check_now_pending = true;
                u.error.clear();
                u.blocked_by.clear();
                self.status_call(Call::CheckNow, "check-now", Some(json!({})));
            }
            Act::UpdateNow => {
                if !self.state.system.updates.update_now_disabled() {
                    local.ask = Some(Ask::UpdateNow);
                }
            }
            Act::AutoUpdate(on) | Act::Experimental(on) => {
                let experimental = matches!(a, Act::Experimental(_));
                let u = &mut self.state.system.updates;
                let current = u.status.as_ref().and_then(|s| if experimental { s.experimental } else { s.auto_update });
                if u.auto_disabled() || current == Some(on) {
                    return;
                }
                u.error.clear();
                u.blocked_by.clear();
                let body = if experimental {
                    u.experimental_request = Some(on);
                    json!({ "experimental": on })
                } else {
                    u.auto_request = Some(on);
                    json!({ "enabled": on })
                };
                self.status_call(Call::AutoUpdate, "auto-update", Some(body));
            }
            Act::Uninstall => {
                if !self.state.system.updates.uninstall_disabled() {
                    local.undo_os = true;
                    local.ask = Some(Ask::Uninstall);
                }
            }
            Act::UndoOs => local.undo_os = !local.undo_os,
            Act::UsbInstall => {
                let u = &self.state.system.updates;
                let zip = u.status.as_ref().and_then(|st| st.usb_drive.as_ref()).map(|d| d.zip.clone());
                if let Some(zip) = zip.filter(|_| !u.usb_disabled()) {
                    local.ask = Some(Ask::UsbInstall(zip));
                }
            }
            Act::CloseUsb => {
                let now = crate::data::format::now();
                let u = &mut self.state.system.updates;
                u.usb_closed = u.usb(now).map(|j| j.id);
                u.usb_job = None;
            }
            Act::DismissResult(id) => self.state.system.updates.dismissed.push(id),
            Act::CloseUninstall => {
                let u = &mut self.state.system.updates;
                u.uninstall_closed = u.uninstall().map(|j| j.id);
                u.uninstall_job = None;
                self.poll_status();
            }
            Act::Scan => self.scan(),
            Act::Join(ssid) => {
                let n = &self.state.system.network;
                let Some(net) = n.wifi.as_ref().and_then(|w| w.networks.iter().find(|x| x.ssid == ssid)) else {
                    return;
                };
                if !wifi::joinable(net) {
                    return;
                }
                if net.security.as_deref() == Some("open") {
                    self.join(&ssid, None);
                } else {
                    let keys = Keys::new("", TEXT_LIMIT);
                    let what = Editing::Password { ssid };
                    local.edit = Some(Edit { what, keys, show: false, message: String::new() });
                }
            }
            Act::Page(p) => local.page = p,
            Act::DismissJoin => {
                let n = &mut self.state.system.network;
                n.dismissed = n.wifi.as_ref().and_then(|w| w.join.finished_at.clone());
            }
            Act::Key(k) => {
                if let Some(edit) = local.edit.as_mut() {
                    edit.keys.press(k);
                    edit.message.clear();
                }
            }
            Act::Eye => {
                if let Some(edit) = local.edit.as_mut() {
                    edit.show = !edit.show;
                }
            }
            Act::Back => {
                local.edit = None;
                local.time_zone = None;
                self.state.system.time_zone.error.clear();
            }
            Act::Done => self.done(),
            Act::Cancel => local.ask = None,
            Act::Confirm => {
                let Some(ask) = local.ask.take() else { return };
                let undo = local.undo_os;
                let u = &mut self.state.system.updates;
                u.error.clear();
                u.blocked_by.clear();
                let allowed = match &ask {
                    Ask::UpdateNow => !u.update_now_disabled(),
                    Ask::Uninstall => !u.uninstall_disabled(),
                    Ask::Screen(_) => !u.screen_disabled(),
                    Ask::UsbInstall(_) => !u.usb_disabled(),
                };
                if !allowed {
                    return;
                }
                match &ask {
                    Ask::UpdateNow => u.update_now_pending = true,
                    Ask::Uninstall => u.uninstall_pending = true,
                    Ask::UsbInstall(_) => u.usb_pending = true,
                    Ask::Screen(app) => {
                        u.screen_request = Some(app.clone());
                        u.screen_error.clear();
                        u.screen_blocked_by.clear();
                    }
                }
                let (call, route, body) = answer(&ask, undo);
                self.status_call(call, route, Some(body));
            }
        }
    }

    /// Save on the keyboard: the name, or joining with the password.
    fn done(&mut self) {
        let Some(edit) = self.view.settings.edit.as_mut() else { return };
        match edit.what.clone() {
            Editing::Name => {
                let name = edit.keys.text.trim().to_string();
                self.view.settings.edit = None;
                if name != self.state.identity.name {
                    self.state.identity.name = name.clone();
                    self.send(commands::printer_name(&name));
                }
            }
            Editing::Password { ssid } => {
                if let Some(problem) = wifi::password_problem(&edit.keys.text) {
                    edit.message = problem.to_string();
                    return;
                }
                if self.state.system.network.join_pending {
                    return;
                }
                let password = edit.keys.text.clone();
                self.join(&ssid, Some(password));
            }
        }
    }

    fn scan(&mut self) {
        let n = &mut self.state.system.network;
        let allowed = n.wifi.as_ref().is_some_and(|w| w.scan_allowed && w.scan_state != "scanning");
        if !allowed || n.starting {
            return;
        }
        n.starting = true;
        n.error.clear();
        self.status_call(Call::WifiScan, "wifi-scan", Some(json!({})));
    }

    fn join(&mut self, ssid: &str, password: Option<String>) {
        let n = &mut self.state.system.network;
        n.join_pending = true;
        n.error.clear();
        self.status_call(Call::WifiJoin, "wifi-join", Some(json!({ "ssid": ssid, "password": password })));
    }

    /// A status-service answer.
    pub(super) fn status_reply(&mut self, r: Reply) {
        self.dirty = true;
        let now = crate::data::format::now();
        let answered = r.result.as_ref().is_ok_and(ok);
        match r.call {
            Call::Status => {
                self.sys.status_busy = false;
                self.status_answer(r.result, now);
                // The zone may have been changed elsewhere, as in VO UI, while About shows it.
                if self.visible_pane() == Some(Pane::About) {
                    self.load_time_zone();
                }
            }
            Call::CheckNow => {
                let u = &mut self.state.system.updates;
                u.check_now_pending = false;
                if answered {
                    let body = &r.result.as_ref().map(|a| a.body.clone()).unwrap_or_default();
                    if let Some(st) = u.status.as_mut() {
                        st.check_now = Some(vo_status::Allowed {
                            allowed: body["check_now"]["allowed"].as_bool().unwrap_or(false),
                            blocked_by: vo_status::blockers(&body["check_now"]["blocked_by"]),
                        });
                        st.check_running = body["check_now"]["last"]["state"] == "running";
                    }
                } else {
                    (u.error, u.blocked_by) = refusal(&r.result);
                }
                self.poll_status();
            }
            Call::UpdateNow => {
                let u = &mut self.state.system.updates;
                u.update_now_pending = false;
                if answered {
                    u.expect_update = true;
                    let job = r.result.as_ref().ok().and_then(|a| parse_job(&a.body["job"]));
                    if let (Some(job), Some(st)) = (job, u.status.as_mut()) {
                        st.busy = st.busy || job.state == "running";
                        st.job = Some(job);
                    }
                } else {
                    (u.error, u.blocked_by) = refusal(&r.result);
                }
                self.poll_status();
            }
            Call::AutoUpdate => {
                let u = &mut self.state.system.updates;
                u.auto_request = None;
                u.experimental_request = None;
                if answered {
                    if let Some(st) = r.result.as_ref().ok().and_then(|a| vo_status::parse(&a.body)) {
                        u.status = Some(st);
                    }
                } else {
                    let (e, _) = refusal(&r.result);
                    u.error = format!("Automatic updates couldn't be changed: {e}");
                }
                self.poll_status();
            }
            Call::Uninstall => {
                let u = &mut self.state.system.updates;
                u.uninstall_pending = false;
                match r.result.as_ref().ok().filter(|a| ok(a)).and_then(|a| parse_job(&a.body["job"])) {
                    Some(job) => u.uninstall_job = Some(job),
                    None if answered => u.error = "The uninstall couldn't be started: Invalid response".into(),
                    None => {
                        let (e, b) = refusal(&r.result);
                        u.error = if b.is_empty() {
                            format!("The uninstall couldn't be started: {e}")
                        } else {
                            String::new()
                        };
                        u.blocked_by = b;
                        if !u.blocked_by.is_empty() {
                            u.error = format!(
                                "Uninstall couldn't start. {}",
                                vo_status::uninstall_blocked_text(&u.blocked_by)
                            );
                            u.blocked_by.clear();
                        }
                    }
                }
                self.poll_status();
            }
            Call::UsbInstall => {
                let u = &mut self.state.system.updates;
                u.usb_pending = false;
                match r.result.as_ref().ok().filter(|a| ok(a)).and_then(|a| parse_job(&a.body["job"])) {
                    Some(job) => {
                        if let Some(st) = u.status.as_mut() {
                            st.busy = st.busy || job.state == "running";
                            st.job = Some(job.clone());
                        }
                        u.usb_job = Some(job);
                    }
                    None => {
                        let (e, b) = refusal(&r.result);
                        u.error = if b.is_empty() {
                            format!("The USB installer couldn't start: {e}")
                        } else {
                            let reasons: Vec<String> = b.iter().map(|b| vo_status::sentence(&b.message)).collect();
                            format!("The USB installer couldn't start. {}", reasons.join(" "))
                        };
                        u.blocked_by.clear();
                    }
                }
                self.poll_status();
            }
            Call::Screen => {
                let u = &mut self.state.system.updates;
                u.screen_request = None;
                if answered {
                    let job = r.result.as_ref().ok().and_then(|a| parse_job(&a.body["job"]));
                    if let (Some(job), Some(st)) = (job, u.status.as_mut()) {
                        st.job = Some(job);
                    }
                } else {
                    (u.screen_error, u.screen_blocked_by) = refusal(&r.result);
                }
                self.poll_status();
            }
            Call::Wifi => {
                self.sys.wifi_busy = false;
                let n = &mut self.state.system.network;
                n.loaded = true;
                match &r.result {
                    Ok(a) if ok(a) => {
                        n.lost = false;
                        n.failures = 0;
                        match wifi::parse(&a.body) {
                            Some(w) => {
                                n.absent = false;
                                n.error.clear();
                                n.wifi = Some(w);
                            }
                            None => n.absent = true,
                        }
                    }
                    Ok(a) if a.status == 404 => n.absent = true,
                    _ => {
                        let (e, _) = refusal(&r.result);
                        n.error = e;
                        n.failures += 1;
                        if n.wifi.as_ref().is_some_and(|w| w.join.state == "joining") {
                            n.lost = true;
                        }
                    }
                }
                // The first time Network opens with no list yet, it scans.
                let n = &mut self.state.system.network;
                let fresh = n.wifi.as_ref().is_some_and(|w| w.scan_state == "idle" && w.scan_allowed);
                if !n.scanned_on_open && n.wifi.is_some() {
                    n.scanned_on_open = true;
                    if fresh {
                        self.scan();
                    }
                }
                self.sys.next_wifi = Some(Instant::now() + Duration::from_secs_f64(wifi::POLL_SECS));
            }
            Call::TimeZone | Call::SetTimeZone => {
                let set = r.call == Call::SetTimeZone;
                let tz = &mut self.state.system.time_zone;
                if set {
                    tz.setting = None;
                } else {
                    self.sys.time_zone_busy = false;
                }
                tz.loaded = true;
                match &r.result {
                    Ok(a) if ok(a) => match time_zone::parse(&a.body) {
                        Some(info) => {
                            tz.absent = false;
                            tz.info = Some(info);
                        }
                        None if !set => tz.absent = true,
                        None => {}
                    },
                    Ok(a) if a.status == 404 && !set => tz.absent = true,
                    _ if set => {
                        let (e, _) = refusal(&r.result);
                        tz.error = e;
                    }
                    _ => {}
                }
                if set {
                    // The clocks read /etc/localtime again at once rather than at their next look.
                    crate::data::format::zone_changed();
                }
            }
            Call::SetClock => {
                let tz = &mut self.state.system.time_zone;
                tz.clock_setting = None;
                match r.result.as_ref().ok().filter(|a| ok(a)).and_then(|a| vo_status::parse_clock(&a.body["clock"])) {
                    Some(clock) => {
                        self.state.twelve_hour = clock.twelve_hour;
                        if let Some(st) = self.state.system.updates.status.as_mut() {
                            st.clock = Some(clock);
                        }
                    }
                    None => {
                        let (e, _) = refusal(&r.result);
                        tz.clock_error = e;
                    }
                }
            }
            Call::WifiScan | Call::WifiJoin => {
                let join = r.call == Call::WifiJoin;
                let n = &mut self.state.system.network;
                n.starting = false;
                n.join_pending = false;
                match &r.result {
                    Ok(a) if ok(a) => {
                        if let Some(w) = wifi::parse(&a.body) {
                            n.wifi = Some(w);
                        }
                        if join {
                            // The password goes with the keyboard once the printer has it.
                            self.view.settings.edit = None;
                        }
                    }
                    _ => {
                        let (e, _) = refusal(&r.result);
                        let refused = matches!(&r.result, Ok(a) if a.status == 409);
                        match self.view.settings.edit.as_mut().filter(|_| join) {
                            Some(edit) => edit.message = e,
                            None => n.error = e,
                        }
                        if refused {
                            self.load_wifi();
                        }
                    }
                }
                self.sys.next_wifi = Some(Instant::now() + Duration::from_secs_f64(wifi::POLL_SECS));
            }
        }
    }

    /// A finger went down: where a drag of the Time zone page's places starts from.
    pub(super) fn time_zone_press(&mut self) {
        if let Some(page) = self.view.settings.time_zone.as_mut() {
            page.drag_from = Some(page.top);
        }
    }

    /// Dragging the Time zone page's places scrolls them a row at a time.
    pub(super) fn time_zone_drag(&mut self, from: (f32, f32), to: (f32, f32)) {
        if self.view.tab != Tab::Settings || !settings::time_zone::list_rect().contains(from.0, from.1) {
            return;
        }
        let Some(page) = self.view.settings.time_zone.as_mut() else { return };
        let Some(base) = page.drag_from else { return };
        let count =
            self.state.system.time_zone.info.as_ref().map_or(0, |i| time_zone::places(&i.zones, &page.region).len());
        let last = count.saturating_sub(settings::time_zone::rows_shown());
        let rows = ((from.1 - to.1) / settings::time_zone::ROW).round() as isize;
        let top = (base as isize + rows).clamp(0, last as isize) as usize;
        if top != page.top {
            page.top = top;
            self.dirty = true;
        }
    }

    /// The status, or why it didn't come (VO UI's `poll`, `applyStatus`, and `onPollFailed`).
    fn status_answer(&mut self, result: Result<Answer, String>, now: f64) {
        let u = &mut self.state.system.updates;
        match result {
            Ok(a) if ok(&a) => match vo_status::parse(&a.body) {
                Some(st) => {
                    if let Some(name) = &st.printer_name {
                        if self.state.identity.model != *name {
                            self.state.identity.model = name.clone();
                        }
                    }
                    u.expect_update = st.busy;
                    if let Some(clock) = st.clock {
                        self.state.twelve_hour = clock.twelve_hour;
                    }
                    if let (Some(mine), Some(job)) = (u.uninstall_job.as_mut(), st.job.as_ref()) {
                        if job.id == mine.id {
                            *mine = job.clone();
                        }
                    }
                    if let (Some(mine), Some(job)) = (u.usb_job.as_mut(), st.job.as_ref()) {
                        if job.id == mine.id {
                            *mine = job.clone();
                        }
                    }
                    u.status = Some(st);
                    // The first answer after start: a USB installer started from here that is still starting, or
                    // didn't take the touchscreen over, shows on Settings → Updates.
                    if !self.sys.start_answered {
                        self.sys.start_answered = true;
                        if let Some(job) = u.usb(now) {
                            u.usb_job = Some(job);
                            self.view.tab = crate::screens::Tab::Settings;
                            self.view.settings.pane = Pane::Updates;
                        }
                    }
                    u.fresh = true;
                    u.unavailable = false;
                    u.failures = 0;
                    u.reconnecting_since = None;
                }
                None => {
                    u.status = None;
                    u.unavailable = true;
                    u.reconnecting_since = None;
                }
            },
            _ => {
                u.failures += 1;
                if u.expect_update || u.status.as_ref().is_some_and(|s| s.busy) {
                    u.reconnecting_since.get_or_insert(now);
                } else if u.status.is_none() || u.failures >= vo_status::FAILURES_BEFORE_UNAVAILABLE {
                    u.status = None;
                    u.unavailable = true;
                    u.reconnecting_since = None;
                }
            }
        }
        let u = &self.state.system.updates;
        let secs = if u.reconnecting_since.is_some() {
            vo_status::POLL_RECONNECT_SECS
        } else if u.status.as_ref().is_some_and(|s| s.busy || s.check_running) {
            vo_status::POLL_BUSY_SECS
        } else {
            vo_status::POLL_IDLE_SECS
        };
        self.sys.next_status = Some(Instant::now() + Duration::from_secs_f64(secs));
    }

    pub(super) fn system_reply(&mut self, r: MrReq, v: Value) {
        self.dirty = true;
        match r {
            MrReq::KlippyState => {
                let k = Klippy::parse(v["klippy_state"].as_str().unwrap_or(""));
                if k == Klippy::Ready {
                    if !self.listing {
                        self.klippy_ready();
                    }
                } else {
                    self.state.printer.klippy = k;
                }
            }
            MrReq::PrinterInfo => {
                if let Some(m) = v["state_message"].as_str() {
                    if self.state.printer.klippy != Klippy::Ready {
                        self.state.printer.klippy_message = m.to_string();
                    }
                }
                let versions = &mut self.state.system.versions;
                versions.klipper = Versions::klipper(&v).or(versions.klipper.take());
                versions.hostname = v["hostname"].as_str().map(String::from).or(versions.hostname.take());
            }
            MrReq::ServerInfo => {
                let versions = &mut self.state.system.versions;
                versions.moonraker = Versions::moonraker(&v).or(versions.moonraker.take());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn questions_send_what_vo_ui_sends() {
        assert_eq!(answer(&Ask::UpdateNow, true), (Call::UpdateNow, "update-now", json!({})));
        assert_eq!(answer(&Ask::Uninstall, true).2, json!({"keep_system_optimizations": false}));
        assert_eq!(answer(&Ask::Uninstall, false).2, json!({"keep_system_optimizations": true}));
        assert_eq!(
            answer(&Ask::Screen("qidi".into()), true),
            (Call::Screen, "screen", json!({"use": "qidi", "source": "screen"}))
        );
        assert_eq!(
            answer(&Ask::UsbInstall("QD_MAX4_ValveOil_26.12.11.1.zip".into()), true),
            (Call::UsbInstall, "usb-install", json!({"zip": "QD_MAX4_ValveOil_26.12.11.1.zip"}))
        );
    }

    /// `seconds` since the epoch as the status service writes times.
    fn utc(seconds: f64) -> String {
        let (days, rest) = ((seconds as i64).div_euclid(86_400), (seconds as i64).rem_euclid(86_400));
        // Howard Hinnant's civil_from_days.
        let z = days + 719_468;
        let era = z.div_euclid(146_097);
        let doe = z - era * 146_097;
        let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
        let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
        let mp = (5 * doy + 2) / 153;
        let day = doy - (153 * mp + 2) / 5 + 1;
        let month = if mp < 10 { mp + 3 } else { mp - 9 };
        let year = yoe + era * 400 + i64::from(month <= 2);
        format!("{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z", rest / 3600, rest / 60 % 60, rest % 60)
    }

    #[test]
    fn the_usb_installer_is_asked_for_once_then_started_and_its_refusal_said() {
        let mut app = app("tests/fixtures/settings-updates-usb-newer.json");
        app.settings_act(Act::UsbInstall);
        assert_eq!(app.view.settings.ask, Some(Ask::UsbInstall("QD_MAX4_ValveOil_26.12.11.1.zip".into())));
        app.settings_act(Act::Confirm);
        assert!(app.state.system.updates.usb_pending && app.state.system.updates.usb_disabled());
        let job = json!({"job": {"id": "usb-1", "kind": "usb_install", "state": "running", "started_at": null,
                                 "finished_at": null, "log": [], "message": "", "run_id": null}});
        app.status_reply(Reply { call: Call::UsbInstall, result: Ok(Answer { status: 202, body: job }) });
        let u = &app.state.system.updates;
        assert!(!u.usb_pending);
        assert_eq!(u.usb(crate::data::format::now()).map(|j| j.state), Some("running".into()));

        let mut app = app_with_usb_refused();
        assert_eq!(
            app.state.system.updates.error,
            "The USB installer couldn't start. A print is running, paused, or starting."
        );
        app.settings_act(Act::CloseUsb);
        assert!(app.state.system.updates.usb(crate::data::format::now()).is_none());
    }

    fn app_with_usb_refused() -> App {
        let mut app = app("tests/fixtures/settings-updates-usb-newer.json");
        app.settings_act(Act::UsbInstall);
        app.settings_act(Act::Confirm);
        let body = json!({"error": "The USB installer can't start: a print is running, paused, or starting.",
                          "blocked_by": [{"code": "printing", "message": "a print is running, paused, or starting"}]});
        app.status_reply(Reply { call: Call::UsbInstall, result: Ok(Answer { status: 409, body }) });
        app
    }

    #[test]
    fn a_usb_installer_that_failed_after_this_screen_stopped_shows_on_updates_when_it_starts_again() {
        let now = crate::data::format::now();
        for (finished, shown) in [(now - 60.0, true), (now - 3600.0, false)] {
            let mut app = app("tests/fixtures/settings-updates-usb-newer.json");
            app.view.tab = crate::screens::Tab::Home;
            app.view.settings.pane = Pane::Screen;
            let mut body: Value =
                serde_json::from_str(include_str!("../../tests/fixtures/settings-updates-usb-newer.json")).unwrap();
            body["vo_status"]["job"] = json!({"id": "usb-1", "kind": "usb_install", "state": "failed",
                "started_at": utc(finished - 30.0), "finished_at": utc(finished), "log": [],
                "message": "could not unpack the bundle", "run_id": null});
            let body = body["vo_status"].clone();
            app.status_reply(Reply { call: Call::Status, result: Ok(Answer { status: 200, body: body.clone() }) });
            assert_eq!(app.view.tab == crate::screens::Tab::Settings, shown);
            assert_eq!(app.state.system.updates.usb(now).is_some(), shown);
            // Only the first answer after start opens Updates.
            app.view.tab = crate::screens::Tab::Home;
            app.status_reply(Reply { call: Call::Status, result: Ok(Answer { status: 200, body }) });
            assert_eq!(app.view.tab, crate::screens::Tab::Home);
        }
    }

    #[test]
    fn refusals_carry_the_printers_reasons() {
        let refused = Ok(Answer {
            status: 409,
            body: json!({"error": "Update now can't start: a heater is on.", "blocked_by": [{"code": "heaters_on", "message": "a heater is on"}]}),
        });
        let (text, reasons) = refusal(&refused);
        assert_eq!(text, "Update now can't start: a heater is on.");
        assert_eq!(reasons.len(), 1);
        assert_eq!(refusal(&Err("status service: refused".into())).0, "status service: refused");
    }

    fn app(fixture: &str) -> App {
        use crate::data::moonraker::Moonraker;
        use crate::ui::frame::MemoryPanel;
        let (tx, _rx) = std::sync::mpsc::channel();
        let mr = Moonraker::start(
            std::path::PathBuf::from("/nonexistent/vo-screen-clock-test.sock"),
            tx.clone(),
            Event::Moonraker,
        );
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(std::path::Path::new(fixture)).unwrap();
        app.state = state;
        app.view = view;
        app
    }

    #[test]
    fn a_clock_pick_goes_to_the_status_service_and_its_answer_sets_the_clock() {
        let mut app = app("tests/fixtures/settings-about-12-hour.json");
        assert!(app.state.twelve_hour);
        app.settings_act(Act::Clock("24".into()));
        assert_eq!(app.state.system.time_zone.clock_setting.as_deref(), Some("24"));
        // A second tap while the first is on its way does nothing.
        app.settings_act(Act::Clock("12".into()));
        assert_eq!(app.state.system.time_zone.clock_setting.as_deref(), Some("24"));
        let body = json!({"clock": {"hours": 24, "follows_zone": false, "country": "US", "zone_hours": 12}});
        app.status_reply(Reply { call: Call::SetClock, result: Ok(Answer { status: 200, body }) });
        assert_eq!(app.state.system.time_zone.clock_setting, None);
        assert!(!app.state.twelve_hour);
        let clock = app.state.system.updates.status.as_ref().and_then(|st| st.clock).unwrap();
        assert!(!clock.follows_zone && clock.zone_twelve_hour);
        // A refusal is said under the row, and the clock stays.
        app.settings_act(Act::Clock("zone".into()));
        let body = json!({"error": "Moonraker didn't answer, so the clock wasn't changed."});
        app.status_reply(Reply { call: Call::SetClock, result: Ok(Answer { status: 503, body }) });
        assert_eq!(app.state.system.time_zone.clock_error, "Moonraker didn't answer, so the clock wasn't changed.");
        assert!(!app.state.twelve_hour);
    }

    #[test]
    fn warms_every_settings_tab_and_the_keyboard() {
        let views = warm_views();
        assert_eq!(views.len(), 5);
        assert!(views.iter().all(|v| v.tab == Tab::Settings));
        assert!(views.last().unwrap().settings.edit.is_some());
    }
}

fn can_enter_standby(
    klippy_ready: bool,
    connected: bool,
    print_paused: bool,
    print_running: bool,
    sleep_during_print: bool,
) -> bool {
    klippy_ready && connected && !print_paused && (!print_running || sleep_during_print)
}

fn should_sleep_caselight(
    caselight_sleep: bool,
    print_running: bool,
    timelapse_enabled: bool,
    has_caselight: bool,
    caselight_value: f64,
) -> bool {
    caselight_sleep && has_caselight && caselight_value > 0.0 && !(print_running && timelapse_enabled)
}

#[cfg(test)]
mod caselight_tests {
    use super::{can_enter_standby, should_sleep_caselight, CaselightSleep};

    #[test]
    fn sleeps_caselight_when_idle_or_printing_without_timelapse() {
        assert!(should_sleep_caselight(true, false, false, true, 1.0));
        assert!(should_sleep_caselight(true, false, true, true, 1.0));
        assert!(should_sleep_caselight(true, true, false, true, 1.0));
    }

    #[test]
    fn keeps_caselight_for_timelapse_or_when_off_or_disabled() {
        assert!(!should_sleep_caselight(true, true, true, true, 1.0));
        assert!(!should_sleep_caselight(false, false, false, true, 1.0));
        assert!(!should_sleep_caselight(true, false, false, false, 1.0));
        assert!(!should_sleep_caselight(true, false, false, true, 0.0));
    }

    #[test]
    fn paused_print_prevents_standby_even_when_sleep_during_print_is_on() {
        assert!(can_enter_standby(true, true, false, false, false));
        assert!(!can_enter_standby(true, true, false, true, false));
        assert!(can_enter_standby(true, true, false, true, true));
        assert!(!can_enter_standby(true, true, true, false, true));
        assert!(!can_enter_standby(true, true, true, true, true));
        assert!(!can_enter_standby(false, true, false, false, true));
        assert!(!can_enter_standby(true, false, false, false, true));
    }

    #[test]
    fn caselight_sleep_state_tracks_confirmation_and_external_override() {
        let mut st = CaselightSleep::TurningOff;
        // Touch before Klipper reports 0 still needs restore.
        assert!(st.needs_restore());
        // Klipper confirming our own SET_PIN 0 moves to Off without cancelling restore.
        assert!(!st.on_status_while_asleep(0.0));
        assert_eq!(st, CaselightSleep::Off);
        assert!(st.needs_restore());
        // Someone turning the light on from elsewhere while asleep cancels the restore.
        assert!(st.on_status_while_asleep(1.0));
        assert_eq!(st, CaselightSleep::Idle);
        assert!(!st.needs_restore());
        // Turning it back off from elsewhere leaves it Idle so waking doesn't turn it back on.
        assert!(!st.on_status_while_asleep(0.0));
        assert_eq!(st, CaselightSleep::Idle);
    }
}

#[cfg(test)]
mod caselight_app_tests {
    use super::super::tests::app;
    use super::*;
    use crate::data::moonraker::Incoming;
    use crate::panel::touch::Touch;
    use serde_json::json;

    fn count(app: &App, f: fn(&Req) -> bool) -> usize {
        app.pending.values().filter(|r| f(r)).count()
    }

    fn restores(app: &App) -> usize {
        count(app, |r| matches!(r, Req::CaselightRestore))
    }

    /// An idle printer with its case light on, settings read, asleep long enough to sleep at `now`.
    fn lit(now: Instant) -> App {
        let mut app = app();
        app.state.connected = true;
        app.state.printer.klippy = Klippy::Ready;
        app.state.printer.objects.push(lights::CASELIGHT_PIN.into());
        app.notify(
            "notify_status_update",
            json!([{"print_stats": {"state": "standby"}, lights::CASELIGHT_PIN: {"value": 1.0}}]),
        );
        app.reply(Req::Settings, json!({"status": {"configfile": {"settings": {}}}}));
        app.view.standby = false;
        app.sys.active_at = now - Duration::from_secs(11 * 60);
        app
    }

    fn reply_restore(app: &mut App) {
        let id = *app.pending.iter().find(|(_, r)| matches!(r, Req::CaselightRestore)).unwrap().0;
        app.moonraker(Incoming::Reply { id, result: Ok(json!("ok")) });
    }

    #[test]
    fn a_wake_while_moonraker_is_gone_restores_the_light_once_it_is_back() {
        let now = Instant::now();
        let mut app = lit(now);
        app.system_tick(now);
        assert!(app.view.standby);
        assert_eq!(app.sys.caselight_sleep, CaselightSleep::TurningOff);
        app.notify("notify_status_update", json!([{lights::CASELIGHT_PIN: {"value": 0.0}}]));
        assert_eq!(app.sys.caselight_sleep, CaselightSleep::Off);

        app.moonraker(Incoming::Disconnected);
        app.system_tick(now);
        assert!(!app.view.standby, "the drop wakes the screen");
        assert_eq!(app.sys.caselight_sleep, CaselightSleep::PendingRestore, "kept until the restore is sent");
        assert_eq!(restores(&app), 0);

        app.moonraker(Incoming::Connected);
        assert_eq!(restores(&app), 0, "not before Klipper's settings are read again");
        app.reply(Req::Settings, json!({"status": {"configfile": {"settings": {}}}}));
        assert_eq!(restores(&app), 1);
        reply_restore(&mut app);
        assert_eq!(app.sys.caselight_sleep, CaselightSleep::Idle);
    }

    #[test]
    fn a_touch_before_klipper_reports_the_light_off_still_restores_it() {
        let now = Instant::now();
        let mut app = lit(now);
        app.system_tick(now);
        assert!(app.wake(&Touch::Down(10.0, 10.0), now));
        assert_eq!(restores(&app), 1);
    }

    #[test]
    fn a_light_changed_elsewhere_while_asleep_is_left_alone() {
        let now = Instant::now();
        let mut app = lit(now);
        app.system_tick(now);
        app.notify("notify_status_update", json!([{lights::CASELIGHT_PIN: {"value": 0.0}}]));
        app.notify("notify_status_update", json!([{lights::CASELIGHT_PIN: {"value": 1.0}}]));
        app.notify("notify_status_update", json!([{lights::CASELIGHT_PIN: {"value": 0.0}}]));
        app.wake(&Touch::Down(10.0, 10.0), now);
        assert_eq!(restores(&app), 0);
    }

    #[test]
    fn a_restart_while_asleep_restores_the_light_from_the_saved_state() {
        let mut app = app();
        app.state.connected = true;
        app.state.printer.klippy = Klippy::Ready;
        app.state.printer.objects.push(lights::CASELIGHT_PIN.into());
        app.view.standby = false;
        app.reply(Req::CaselightSlept, json!({"value": true}));
        assert_eq!(restores(&app), 0, "not before Klipper's settings are read");
        app.reply(Req::Settings, json!({"status": {"configfile": {"settings": {}}}}));
        assert_eq!(restores(&app), 1);
    }

    #[test]
    fn a_paused_print_wakes_the_screen_with_sleep_during_prints_on() {
        let now = Instant::now();
        let mut app = lit(now);
        app.state.system.prefs.sleep_during_print = true;
        app.notify("notify_status_update", json!([{"print_stats": {"state": "printing"}}]));
        app.system_tick(now);
        assert!(app.view.standby);
        app.notify("notify_status_update", json!([{"print_stats": {"state": "paused"}}]));
        app.system_tick(now);
        assert!(!app.view.standby);
        assert_eq!(restores(&app), 1);
    }
}
