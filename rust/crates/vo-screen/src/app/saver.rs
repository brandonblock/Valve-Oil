//! The app's side of the screensavers: reading what they show when the screen goes to sleep or the screensaver page
//! opens (Moonraker's history and totals, the prints' pictures, and the last print's G-code), waking at each moving
//! one's next frame, turning the backlight off for Off, and drawing each one small for the screensaver page.

use super::{App, Event, Req};
use crate::data::saver::{self, Rain};
use crate::data::system::Saver;
use crate::gfx::image::Image;
use crate::screens::saver as draw;
use crate::screens::settings::saver as page;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::rc::Rc;
use std::time::{Duration, Instant};

/// What the screensavers ask Moonraker.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum SaverReq {
    /// Recent jobs, for the Gallery.
    Gallery,
    Totals,
    /// The first job, for "since".
    First,
    /// The last week's jobs.
    Week,
}

/// What a screensaver thread read.
pub enum Loaded {
    Picture(String, Option<Image>),
    Rain(Option<Rain>),
}

/// The data is read again when it's older than this.
const REFRESH: f64 = 10.0 * 60.0;

impl App {
    /// Reads what the screensavers show, unless it was read in the last [`REFRESH`].
    pub(super) fn saver_load(&mut self) {
        let now = self.state.now;
        if self.state.saver.asked_at.is_some_and(|at| now - at < REFRESH) {
            self.saver_pictures();
            return;
        }
        self.state.saver.asked_at = Some(now);
        self.request(
            "server.history.list",
            json!({"limit": saver::HISTORY_READ, "order": "desc"}),
            Req::Saver(SaverReq::Gallery),
        );
        self.request("server.history.totals", Value::Null, Req::Saver(SaverReq::Totals));
        self.request("server.history.list", json!({"limit": 1, "order": "asc"}), Req::Saver(SaverReq::First));
        self.request(
            "server.history.list",
            json!({"limit": 500, "order": "asc", "since": now - 8.0 * 86400.0}),
            Req::Saver(SaverReq::Week),
        );
        self.saver_rain();
    }

    pub(super) fn saver_reply(&mut self, r: SaverReq, v: Value) {
        let data = &mut self.state.saver;
        match r {
            SaverReq::Gallery => {
                data.gallery = saver::gallery(&v);
                let keep: Vec<String> = data.gallery.iter().map(|g| g.filename.clone()).collect();
                data.pictures.retain(|name, _| keep.contains(name));
                self.saver_pictures();
            }
            SaverReq::Totals => data.totals = saver::totals(&v),
            SaverReq::First => data.since = saver::first_start(&v),
            SaverReq::Week => data.week = Some(saver::week(&v, self.state.now)),
        }
        self.saver_changed();
    }

    pub(super) fn saver_loaded(&mut self, l: Loaded) {
        match l {
            Loaded::Picture(name, image) => {
                self.loading.remove(&format!("saver-picture:{name}"));
                if let Some(img) = image {
                    self.state.saver.pictures.insert(name, Rc::new(img));
                }
            }
            Loaded::Rain(rain) => {
                self.loading.remove("saver-rain");
                self.state.saver.rain = rain;
            }
        }
        self.saver_changed();
    }

    /// New data: the screen shows it, and the screensaver page's drawings are made again.
    fn saver_changed(&mut self) {
        self.dirty = true;
        let settings_shown = self.view.tab == crate::screens::Tab::Settings
            && (self.view.settings.picker || self.view.settings.pane == crate::screens::settings::Pane::Screen);
        // Made again once the replies that came together are in, not once for each.
        if settings_shown && !self.view.standby && self.saver_previews_at.is_none() {
            self.saver_previews_at = Some(Instant::now() + Duration::from_millis(300));
        }
    }

    /// The Gallery's pictures not yet read, one after another on one thread, when the Gallery may show them.
    fn saver_pictures(&mut self) {
        let wanted = self.view.settings.picker || self.state.system.prefs.screensaver == Saver::Gallery;
        if !wanted {
            return;
        }
        let gcodes = self.roots.get("gcodes").cloned();
        let timelapse = self.roots.get("timelapse").cloned();
        let todo: Vec<_> = self
            .state
            .saver
            .gallery
            .iter()
            .filter(|g| !self.state.saver.pictures.contains_key(&g.filename))
            .filter(|g| !self.loading.contains(&format!("saver-picture:{}", g.filename)))
            .cloned()
            .collect();
        if todo.is_empty() {
            return;
        }
        for g in &todo {
            self.loading.insert(format!("saver-picture:{}", g.filename));
        }
        let tx = self.tx.clone();
        std::thread::Builder::new()
            .name("saver-pictures".into())
            .stack_size(512 * 1024)
            .spawn(move || {
                for g in todo {
                    let image = saver::picture(gcodes.as_deref(), timelapse.as_deref(), &g);
                    if tx.send(Event::Saver(Loaded::Picture(g.filename, image))).is_err() {
                        return;
                    }
                }
            })
            .ok();
    }

    /// Rain's lines, from the last print's file.
    fn saver_rain(&mut self) {
        let Some(job) = self.state.last_job.clone() else { return };
        let Some(root) = self.roots.get("gcodes") else { return };
        if !self.loading.insert("saver-rain".into()) {
            return;
        }
        let path: PathBuf = root.join(&job.filename);
        let tx = self.tx.clone();
        std::thread::Builder::new()
            .name("saver-rain".into())
            .stack_size(256 * 1024)
            .spawn(move || {
                let _ = tx.send(Event::Saver(Loaded::Rain(saver::read_rain(&path, &job.filename))));
            })
            .ok();
    }

    /// When the screensaver showing next changes, if it moves more often than the clock.
    pub(super) fn saver_due(&self) -> Option<Instant> {
        if !self.view.standby {
            return None;
        }
        let every = draw::interval(draw::shown(&self.state))?;
        let now = crate::data::format::now();
        let next = ((now / every).floor() + 1.0) * every;
        Some(Instant::now() + Duration::from_secs_f64((next - now).max(0.0)))
    }

    /// Makes the screensaver drawings again when new data asked for it.
    pub(super) fn saver_tick(&mut self, now: Instant) {
        if self.saver_previews_at.is_some_and(|at| now >= at) {
            self.saver_previews_at = None;
            self.saver_previews();
        }
    }

    /// Every screensaver drawn small for the screensaver page.
    pub(super) fn saver_previews(&mut self) {
        self.state.saver.previews = page::previews(&self.state, &self.look, &self.renderer.fonts, &self.renderer.icons);
        self.dirty = true;
    }

    /// The backlight percent now: off while Off shows, else the operator's brightness.
    pub(super) fn backlight_target(&self) -> f64 {
        if self.view.standby && self.state.system.prefs.screensaver == Saver::Off {
            0.0
        } else {
            crate::panel::backlight::percent(Some(self.state.system.prefs.brightness))
        }
    }
}
