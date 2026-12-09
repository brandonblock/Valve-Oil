//! The app's side of the screensavers: reading what they show when the screen goes to sleep or the screensaver page
//! opens (Moonraker's history and totals, the prints' pictures, and the last print's G-code), turning the backlight
//! off for Off, and drawing each one small for the screensaver page. A moving screensaver draws its next frame with
//! the once-a-second sample, as the clock does, so standby wakes the loop no more often than that.

use super::{App, Event, Req};
use crate::data::saver::{self, Rain};
use crate::data::system::Saver;
use crate::gfx::image::Image;
use crate::screens::saver as draw;
use crate::screens::settings::saver as page;
use crate::screens::settings::Pane;
use crate::screens::Tab;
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
                // What's wanted is worked out again from the new list.
                self.pictures_for = None;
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
                // A picture no longer wanted when it comes, such as the Gallery's after a touch woke the screen, goes.
                if let Some(img) = image.filter(|_| self.pictures_wanted().contains(&name)) {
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

    /// Whether Settings shows screensavers drawn small: the Screensaver row on Settings → Screen, or their page.
    fn previews_shown(&self) -> bool {
        let v = &self.view;
        v.tab == Tab::Settings
            && !v.standby
            && v.settings.edit.is_none()
            && (v.settings.picker || v.settings.pane == Pane::Screen)
    }

    /// New data: the screen shows it, and the screensaver page's drawings are checked again.
    fn saver_changed(&mut self) {
        self.dirty = true;
        if !self.previews_shown() {
            return;
        }
        // Checked once the replies that came together are in, not once for each; a check under way starts over.
        self.previews_todo.clear();
        if self.saver_previews_at.is_none() {
            self.saver_previews_at = Some(Instant::now() + Duration::from_millis(300));
        }
    }

    /// The Gallery's pictures to hold: the print showing and the next while the Gallery shows, and the print its small
    /// drawing shows while Settings shows that. Each is about 0.4 MB, so the rest aren't kept.
    fn pictures_wanted(&self) -> Vec<String> {
        let s = &self.state;
        let gallery = s.system.prefs.screensaver == Saver::Gallery;
        let mut items = Vec::new();
        if self.view.standby && gallery {
            items.extend([draw::slide_at(s, s.now), draw::next_slide(s, s.now)]);
        }
        if self.previews_shown() && (self.view.settings.picker || gallery) {
            items.push(draw::slide_at(s, self.previews_now.unwrap_or(s.now)));
        }
        let mut names: Vec<String> = items.into_iter().flatten().map(|g| g.filename.clone()).collect();
        names.dedup();
        names
    }

    /// Drops the Gallery's pictures that aren't wanted and reads those that are, one after another on one thread,
    /// when what's wanted changed: the screen slept or woke, Settings' drawings showed or went, or a print's turn came.
    pub(super) fn saver_pictures(&mut self) {
        let wanted = self.pictures_wanted();
        if self.pictures_for.as_ref() == Some(&wanted) {
            return;
        }
        self.state.saver.pictures.retain(|name, _| wanted.contains(name));
        self.pictures_for = Some(wanted.clone());
        let gcodes = self.roots.get("gcodes").cloned();
        let timelapse = self.roots.get("timelapse").cloned();
        let todo: Vec<_> = wanted
            .iter()
            .filter_map(|name| self.state.saver.gallery.iter().find(|g| &g.filename == name))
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

    /// Makes the screensaver drawings Settings shows whose frames changed, one a pass of the loop and never in the
    /// pass that takes a touch, so a tap's frame doesn't wait for them.
    pub(super) fn saver_tick(&mut self, now: Instant, touched: bool) {
        if !self.saver_previews_at.is_some_and(|at| now >= at) || touched {
            return;
        }
        if !self.previews_shown() {
            self.saver_previews_at = None;
            return;
        }
        if self.previews_todo.is_empty() {
            self.previews_todo = self.previews_wanted();
        }
        while let Some((saver, card, row)) = self.previews_todo.pop() {
            if self.saver_preview(saver, card, row) {
                break;
            }
        }
        self.saver_previews_at = (!self.previews_todo.is_empty()).then_some(now);
    }

    /// The drawings Settings shows, last first: every offered screensaver's card and row on the page of them, and the
    /// chosen one's row on Settings → Screen.
    fn previews_wanted(&self) -> Vec<(Saver, bool, bool)> {
        let chosen = self.state.system.prefs.screensaver;
        if !self.view.settings.picker {
            return vec![(chosen, false, true)];
        }
        let mut savers = page::offered(&self.state);
        savers.sort_by_key(|sv| *sv == chosen);
        savers.into_iter().map(|sv| (sv, true, true)).collect()
    }

    /// Makes `saver`'s drawings unless its frame is as when they were made. True when it drew.
    fn saver_preview(&mut self, saver: Saver, card: bool, row: bool) -> bool {
        let at = *self.previews_now.get_or_insert(self.state.now);
        let (frame, key) = page::record(&mut self.state, &self.look, &self.renderer.fonts, saver, at);
        let previews = &mut self.state.saver.previews;
        let old = previews.iter().position(|p| p.saver == saver).map(|i| previews.swap_remove(i));
        let old = old.filter(|p| p.key == key);
        let keep = |img: Option<&Rc<crate::gfx::image::Image>>| img.cloned();
        let (has_card, has_row) =
            (old.as_ref().and_then(|p| keep(p.card.as_ref())), old.as_ref().and_then(|p| keep(p.row.as_ref())));
        let (need_card, need_row) = (card && has_card.is_none(), row && has_row.is_none());
        let (made_card, made_row) = if need_card || need_row {
            page::make(&frame, key, need_card, need_row, &self.renderer.fonts, &self.renderer.icons)
        } else {
            (None, None)
        };
        self.state.saver.previews.push(page::Preview {
            saver,
            key,
            card: made_card.or(has_card),
            row: made_row.or(has_row),
        });
        if need_card || need_row {
            self.dirty = true;
        }
        need_card || need_row
    }

    /// Settings' screensaver drawings are checked after this pass's frame: the page or the Screensaver row came into
    /// view, or the chosen screensaver changed.
    pub(super) fn saver_previews(&mut self) {
        self.previews_now.get_or_insert(self.state.now);
        self.previews_todo.clear();
        self.saver_previews_at = Some(Instant::now());
    }

    /// Settings no longer shows screensavers drawn small: they go, as Files drops its listing.
    pub(super) fn saver_previews_drop(&mut self) {
        self.previews_todo.clear();
        self.saver_previews_at = None;
        self.previews_now = None;
        self.state.saver.previews = Vec::new();
        if !self.view.standby {
            self.renderer.icons.stills.borrow_mut().clear();
        }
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::moonraker::Moonraker;
    use crate::screens::settings::Act;
    use crate::screens::Action;
    use crate::ui::frame::MemoryPanel;
    use std::path::Path;
    use std::sync::mpsc;

    fn app(fixture: &str) -> App {
        let (tx, _rx) = mpsc::channel();
        let mr =
            Moonraker::start(PathBuf::from("/nonexistent/vo-screen-saver-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(Path::new(fixture)).unwrap();
        app.state = state;
        app.view = view;
        app.state.saver.previews.clear();
        app
    }

    /// The loop's work after its frame, as `run` does it.
    fn pass(app: &mut App, touched: bool) {
        app.draw_if_due(Instant::now());
        app.touched = touched;
        app.system_tick(Instant::now());
    }

    fn made(app: &App) -> Vec<(Saver, bool, bool)> {
        let mut v: Vec<_> =
            app.state.saver.previews.iter().map(|p| (p.saver, p.card.is_some(), p.row.is_some())).collect();
        v.sort_by_key(|(s, _, _)| s.id());
        v
    }

    #[test]
    fn a_tap_onto_settings_draws_before_the_screensaver_row() {
        let mut app = app("tests/fixtures/home.json");
        app.state.system.prefs.screensaver = Saver::Logo;
        pass(&mut app, false);
        app.act(Action::Tab(Tab::Settings));
        pass(&mut app, true);
        assert!(app.state.saver.previews.is_empty(), "nothing is drawn small in the pass that took the tap");
        pass(&mut app, false);
        assert_eq!(made(&app), [(Saver::Logo, false, true)], "then the chosen one's row only");
        // Leaving Settings drops it.
        app.act(Action::Tab(Tab::Home));
        pass(&mut app, true);
        assert!(app.state.saver.previews.is_empty());
    }

    #[test]
    fn the_page_makes_one_drawing_a_pass_and_only_what_changed() {
        let mut app = app("tests/fixtures/settings-screensaver.json");
        app.view.settings.picker = false;
        pass(&mut app, false);
        app.settings_act(Act::SaverPicker(true));
        let offered = page::offered(&app.state).len();
        let mut passes = 0;
        while app.saver_previews_at.is_some() {
            let before = app.state.saver.previews.iter().filter(|p| p.card.is_some()).count();
            pass(&mut app, false);
            let after = app.state.saver.previews.iter().filter(|p| p.card.is_some()).count();
            assert!(after <= before + 1, "at most one drawing a pass");
            passes += 1;
            assert!(passes <= offered + 1);
        }
        assert_eq!(made(&app).len(), offered);
        assert!(made(&app).iter().all(|(_, card, row)| *card && *row));
        // New data that changes only the Stats screensaver remakes only it.
        let keys: Vec<(Saver, u64)> = app.state.saver.previews.iter().map(|p| (p.saver, p.key)).collect();
        let ids = |app: &App| -> Vec<(Saver, u64)> {
            app.state.saver.previews.iter().map(|p| (p.saver, p.card.as_ref().unwrap().id)).collect()
        };
        let before = ids(&app);
        app.saver_reply(SaverReq::Totals, serde_json::json!({"job_totals": {"total_jobs": 999, "total_print_time": 7200.0, "total_filament_used": 1.0e6}}));
        app.saver_previews_at = Some(Instant::now());
        while app.saver_previews_at.is_some() {
            pass(&mut app, false);
        }
        let after = ids(&app);
        let changed: Vec<Saver> = before.iter().filter(|b| !after.contains(b)).map(|(s, _)| *s).collect();
        assert_eq!(changed, [Saver::Stats], "{keys:?}");
    }

    #[test]
    fn the_gallery_holds_the_print_showing_and_the_next_only_while_it_shows() {
        let mut app = app("tests/fixtures/saver-gallery.json");
        app.state.saver.pictures.clear();
        app.pictures_for = None;
        let wanted = app.pictures_wanted();
        let gallery = &app.state.saver.gallery;
        assert!(gallery.len() >= 2);
        assert_eq!(wanted.len(), 2, "{wanted:?}");
        assert_eq!(wanted[0], draw::slide_at(&app.state, app.state.now).unwrap().filename);
        // Awake, nothing is wanted, and what was read goes.
        app.view.standby = false;
        let img = Rc::new(Image::from_bgra(1, 1, 1, vec![0, 0, 0, 255]));
        app.state.saver.pictures.insert(wanted[0].clone(), img);
        app.saver_pictures();
        assert!(app.state.saver.pictures.is_empty());
        // A picture that comes after the screen woke isn't kept.
        app.saver_loaded(Loaded::Picture(wanted[1].clone(), Some(Image::from_bgra(2, 1, 1, vec![0, 0, 0, 255]))));
        assert!(app.state.saver.pictures.is_empty());
    }

    #[test]
    fn moonrakers_load_reports_dont_reach_the_loop() {
        assert!(App::handles("notify_status_update") && App::handles("notify_gcode_response"));
        assert!(!App::handles("notify_proc_stat_update"));
    }
}
