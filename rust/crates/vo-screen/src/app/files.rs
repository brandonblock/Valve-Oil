//! What Files and the print setup ask of Moonraker and the file system, with the calls VO UI makes for them: the
//! folder (`server.files.get_directory`), print history (`server.history.list`), each file's metadata
//! (`server.files.metadata`, and `server.files.metascan` once for a file that doesn't name its tools), the bed mesh
//! profiles, each tool's source, and Start print. Metadata is asked for only for files on the screen (or every file
//! of the folder while sorting by time), a few at a time; pictures are decoded one at a time and only for files on
//! the screen. Everything is dropped when the operator leaves Files.

use super::{App, Event, Req};
use crate::data::commands::{self, Call};
use crate::data::files::{self, match_slots, parse_listing, PastPrint, Sort, HISTORY_JOBS, HISTORY_PAGE};
use crate::data::job::FileMeta;
use crate::data::qbox;
use crate::gfx::image::Image;
use crate::screens::files::{self as screen, FilesAction};
use crate::screens::print_setup::{self, Setup};
use crate::screens::Tab;
use crate::ui::frame::Ui;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::path::PathBuf;

/// Metadata requests in flight at once.
const META_AT_ONCE: usize = 4;
/// While sorting by time, the order is redone after this many answers, and when the last arrives.
const RESORT_EVERY: usize = 25;

/// What a Files request was for.
pub enum FilesReq {
    Listing(String),
    History(usize),
    Meta(String),
    /// The print setup's metadata, read again whatever is cached, as VO UI's dialog does.
    SetupMeta(String),
    Rescan(String),
    Profiles,
    Start(StartStep),
}

/// The steps of Start print, in the order VO UI sends them.
#[derive(Clone, Debug, PartialEq)]
pub enum StartStep {
    Slots(String),
    Choice(String),
    Print,
}

/// A picture decoded on a worker.
pub struct Decoded {
    path: String,
    size: u32,
    image: Option<Image>,
}

/// Files' requests and workers under way.
#[derive(Default)]
pub struct Work {
    /// The folder being listed.
    listing: Option<String>,
    /// The folder shown changed and is read again, at most once a second as VO UI does.
    relist: bool,
    listed_at: Option<std::time::Instant>,
    /// History is being read.
    history: bool,
    history_read: bool,
    metas: HashSet<String>,
    answered: usize,
    /// Pictures wanted: path, size, file.
    thumbs: Vec<(String, u32, PathBuf)>,
    decoding: bool,
    start: Vec<StartStep>,
    choice_sent: bool,
    /// The file Start print is starting, kept should the operator leave the print setup meanwhile.
    start_file: String,
    /// The scroll when a drag began.
    drag: Option<f32>,
    rescanned: HashSet<String>,
    /// Pictures that couldn't be decoded, not tried again while Files is shown.
    failed: HashSet<(String, u32)>,
}

impl App {
    /// Back to nothing in flight, as after Moonraker reconnects.
    pub(super) fn files_reset(&mut self) {
        let rescanned = std::mem::take(&mut self.files.rescanned);
        self.files = Work { rescanned, ..Work::default() };
        if let Some(setup) = self.view.setup.as_mut() {
            setup.starting = false;
        }
    }

    /// Drops what Files held, when the operator leaves it.
    fn files_drop(&mut self) {
        self.state.files = files::Files::default();
        self.files.thumbs.clear();
        self.files.failed.clear();
        self.files.history_read = false;
    }

    /// After the rail changes screens.
    pub(super) fn files_tab(&mut self) {
        self.view.setup = None;
        self.view.files.sorting = false;
        if self.view.tab != Tab::Files {
            self.files_drop();
        }
    }

    /// Opens the print setup for `name`, coming back to `from`.
    pub(super) fn open_setup(&mut self, name: &str, from: Tab) {
        self.view.dialog = None;
        self.view.tab = Tab::Files;
        self.view.setup = Some(Setup { from, ..Setup::new(name) });
        self.request(
            "server.files.metadata",
            json!({ "filename": name }),
            Req::Files(FilesReq::SetupMeta(name.into())),
        );
        self.request(
            "printer.objects.query",
            json!({"objects": {"bed_mesh": ["profiles"]}}),
            Req::Files(FilesReq::Profiles),
        );
    }

    pub(super) fn files_act(&mut self, a: FilesAction) {
        let view = &mut self.view.files;
        match a {
            FilesAction::Tab(tab) => {
                view.tab = tab;
                view.scroll = 0.0;
                let path = screen::FilesView::tab_path(tab).to_string();
                self.files_act(FilesAction::Folder(path))
            }
            FilesAction::Up => {
                let parent = view.parent();
                self.files_act(FilesAction::Folder(parent))
            }
            FilesAction::Folder(path) => {
                if path != view.path {
                    view.path = path;
                    view.scroll = 0.0;
                    self.state.files.listing = None;
                    self.state.files.error = None;
                    self.state.files.order.clear();
                    self.state.files.meta.clear();
                    self.state.files.thumbs.clear();
                    self.files.thumbs.clear();
                }
                // Touching the folder shown reads it again after it couldn't be read.
                self.state.files.error = None;
            }
            FilesAction::Layout(l) => {
                view.layout = l;
                view.scroll = 0.0;
            }
            FilesAction::SortMenu => view.sorting = true,
            FilesAction::Sort(o) => {
                view.sort = o;
                view.sorting = false;
                view.scroll = 0.0;
                self.state.files.sort(o);
            }
            FilesAction::CloseMenu => {
                view.sorting = false;
                if let Some(setup) = self.view.setup.as_mut() {
                    setup.choosing_mesh = false;
                }
            }
            FilesAction::File(path) => self.open_setup(&path, Tab::Files),
            FilesAction::Back => {
                let from = self.view.setup.take().map_or(Tab::Files, |s| s.from);
                self.view.tab = from;
                if from != Tab::Files {
                    self.files_drop();
                }
            }
            FilesAction::Slot(_, _) | FilesAction::External => self.choose_source(a),
            FilesAction::MeshMenu => {
                if let Some(setup) = self.view.setup.as_mut() {
                    setup.choosing_mesh = true;
                }
            }
            FilesAction::Mesh(value) => {
                if let Some(setup) = self.view.setup.as_mut() {
                    setup.mesh = Some(value);
                    setup.choosing_mesh = false;
                }
            }
            FilesAction::PolarCooler(on) => {
                if let Some(setup) = self.view.setup.as_mut() {
                    setup.polar_cooler = Some(on);
                }
            }
            FilesAction::Start => self.start_print(),
        }
    }

    /// A tool's Box slot or the external spool chosen in the print setup, while Use QIDI Box is on.
    fn choose_source(&mut self, a: FilesAction) {
        let Some(setup) = self.view.setup.as_ref() else { return };
        let i = print_setup::info(&self.state, setup);
        let (Some((tools, _)), true, true) = (i.tools.clone(), i.has_box, i.use_box) else { return };
        let slots = i.qbox.slots.clone();
        let Some(setup) = self.view.setup.as_mut() else { return };
        match a {
            FilesAction::Slot(tool, slot) => print_setup::choose_slot(setup, &tools, &slots, tool, slot),
            FilesAction::External => print_setup::choose_external(setup, &tools, &slots),
            _ => {}
        }
    }

    /// Start print: each tool's source, the print's choices, then the print, each after the last succeeded.
    fn start_print(&mut self) {
        let Some(setup) = self.view.setup.as_ref() else { return };
        if !print_setup::info(&self.state, setup).can_start {
            return;
        }
        let (slots, choice) = print_setup::start_scripts(&self.state, setup);
        self.files.start = [slots.map(StartStep::Slots), choice.map(StartStep::Choice), Some(StartStep::Print)]
            .into_iter()
            .flatten()
            .collect();
        self.files.choice_sent = false;
        self.files.start_file = setup.filename.clone();
        if let Some(setup) = self.view.setup.as_mut() {
            setup.starting = true;
            setup.error = None;
        }
        self.next_start_step();
    }

    fn next_start_step(&mut self) {
        if self.files.start.is_empty() {
            // Started: Home shows the print, as VO UI goes home and says what it started.
            let name = crate::data::format::display_name(&self.files.start_file);
            self.toast(crate::ui::toast::Toast::ok(format!("Printing {name}"), std::time::Instant::now()));
            self.view.setup = None;
            self.view.tab = Tab::Home;
            self.files_drop();
            return;
        }
        let step = self.files.start.remove(0);
        let filename = self.files.start_file.clone();
        let call = match &step {
            StartStep::Slots(script) => Call::gcode(script.clone()),
            StartStep::Choice(script) => {
                self.files.choice_sent = true;
                Call::gcode(script.clone())
            }
            StartStep::Print => commands::print_start(&filename),
        };
        self.request(call.method, call.params, Req::Files(FilesReq::Start(step)));
    }

    pub(super) fn files_reply(&mut self, r: FilesReq, v: Value) {
        match r {
            FilesReq::Listing(path) => {
                self.files.listing = None;
                if path == self.view.files.path {
                    let listing = parse_listing(&path, &v);
                    let names: HashSet<&str> = listing.files.iter().map(|f| f.path.as_str()).collect();
                    self.state.files.meta.retain(|k, _| names.contains(k.as_str()));
                    self.state.files.listing = Some(listing);
                    self.state.files.error = None;
                    self.state.files.sort(self.view.files.sort);
                }
            }
            FilesReq::History(start) => {
                let jobs = v["jobs"].as_array().map(Vec::as_slice).unwrap_or(&[]);
                if start == 0 {
                    self.state.files.history.clear();
                }
                self.state.files.history.extend(jobs.iter().filter_map(PastPrint::parse));
                let next = start + HISTORY_PAGE;
                if jobs.len() == HISTORY_PAGE && next < HISTORY_JOBS && self.view.tab == Tab::Files {
                    self.request(
                        "server.history.list",
                        json!({"limit": HISTORY_PAGE, "start": next, "order": "desc"}),
                        Req::Files(FilesReq::History(next)),
                    );
                } else {
                    self.files.history = false;
                }
            }
            FilesReq::Meta(path) => {
                self.files.metas.remove(&path);
                self.files.answered += 1;
                let meta = FileMeta::parse(&path, &v);
                self.state.files.meta.insert(path, Some(meta));
                self.resort_by_time();
            }
            FilesReq::SetupMeta(path) | FilesReq::Rescan(path) => {
                let meta = FileMeta::parse(&path, &v);
                let named = !meta.tools.is_empty();
                self.state.files.meta.insert(path.clone(), Some(meta));
                let has_box = qbox::derive(&self.state.printer, None).box_count > 0;
                if let Some(setup) = self.view.setup.as_mut().filter(|s| s.filename == path) {
                    // Matched again for what the file now says, as VO UI matches once per file's tools.
                    setup.matched = false;
                }
                if has_box && !named && self.files.rescanned.insert(path.clone()) {
                    self.request(
                        "server.files.metascan",
                        json!({ "filename": path }),
                        Req::Files(FilesReq::Rescan(path)),
                    );
                }
            }
            FilesReq::Profiles => {
                let profiles = v["status"]["bed_mesh"]["profiles"]
                    .as_object()
                    .map(|o| o.keys().cloned().collect())
                    .unwrap_or_default();
                self.state.files.profiles = Some(profiles);
            }
            FilesReq::Start(_) => self.next_start_step(),
        }
    }

    pub(super) fn files_refused(&mut self, r: FilesReq, message: &str) {
        match r {
            FilesReq::Listing(path) => {
                self.files.listing = None;
                if path == self.view.files.path {
                    self.state.files.listing = None;
                    self.state.files.error = Some(message.to_string());
                }
            }
            FilesReq::History(_) => self.files.history = false,
            FilesReq::Meta(path) => {
                self.files.metas.remove(&path);
                self.files.answered += 1;
                self.state.files.meta.insert(path, None);
                self.resort_by_time();
            }
            FilesReq::SetupMeta(path) => {
                self.state.files.meta.entry(path).or_insert(None);
            }
            FilesReq::Rescan(_) => {}
            FilesReq::Profiles => self.state.files.profiles = Some(Vec::new()),
            FilesReq::Start(step) => {
                self.files.start.clear();
                if step == StartStep::Print && self.files.choice_sent {
                    self.send(Call::gcode(commands::PRINT_CHOICE_CLEAR.into()));
                }
                if let Some(setup) = self.view.setup.as_mut() {
                    setup.starting = false;
                    setup.error = Some(message.to_string());
                }
            }
        }
    }

    fn resort_by_time(&mut self) {
        if self.view.files.sort == Sort::Time
            && (self.files.metas.is_empty() || self.files.answered.is_multiple_of(RESORT_EVERY))
        {
            self.state.files.sort(Sort::Time);
        }
    }

    pub(super) fn files_done(&mut self, d: Decoded) {
        self.files.decoding = false;
        match d.image {
            Some(image) => {
                self.state.files.thumbs.insert((d.path, d.size), std::rc::Rc::new(image));
            }
            None => {
                self.files.failed.insert((d.path, d.size));
            }
        }
        self.dirty = true;
    }

    /// Moonraker says a file changed: what Files shows of it is read again.
    pub(super) fn files_changed(&mut self, params: &Value) {
        let parent = |p: &str| p.rsplit_once('/').map_or("", |(dir, _)| dir).to_string();
        let shown = self.view.files.path.clone();
        for key in ["item", "source_item"] {
            let item = &params[0][key];
            let Some(path) = item["path"].as_str().filter(|_| item["root"].as_str() == Some("gcodes")) else {
                continue;
            };
            self.state.files.meta.remove(path);
            self.state.files.thumbs.retain(|(p, _), _| p != path);
            // Only a change in the folder shown, or to the folder itself, reads it again.
            if parent(path) == shown || path == shown || shown.starts_with(&format!("{path}/")) {
                self.files.relist = true;
                self.dirty = true;
            }
        }
    }

    /// Moonraker says print history changed: a job added or finished is taken in place; anything else is read again.
    pub(super) fn files_history(&mut self, params: &Value) {
        if !self.files.history_read {
            return;
        }
        let change = &params[0];
        let job = PastPrint::parse(&change["job"]);
        match (change["action"].as_str(), job) {
            (Some("added"), Some(job)) => self.state.files.history.insert(0, job),
            (Some("finished"), Some(job)) => {
                match self.state.files.history.iter_mut().find(|j| j.job_id == job.job_id && !job.job_id.is_empty()) {
                    Some(old) => *old = job,
                    None => self.state.files.history.insert(0, job),
                }
            }
            _ => {
                self.files.history_read = false;
            }
        }
        self.state.files.history.truncate(HISTORY_JOBS);
    }

    fn request_listing(&mut self) {
        let path = self.view.files.path.clone();
        let rooted = if path.is_empty() { "gcodes".to_string() } else { format!("gcodes/{path}") };
        self.files.listing = Some(path.clone());
        self.files.relist = false;
        self.files.listed_at = Some(std::time::Instant::now());
        self.request(
            "server.files.get_directory",
            json!({"path": rooted, "extended": false}),
            Req::Files(FilesReq::Listing(path)),
        );
    }

    /// A finger dragging on Files or the print setup scrolls it.
    pub(super) fn files_drag(&mut self, from: (f32, f32), to: (f32, f32)) {
        if self.view.tab != Tab::Files || self.view.dialog.is_some() {
            return;
        }
        let fonts = &self.renderer.fonts;
        let target = match self.view.setup.as_mut() {
            Some(setup) if !setup.choosing_mesh => {
                let snapshot = setup.clone();
                let mut ui: Ui<crate::screens::Action> = Ui::new(fonts, &self.look.theme, None);
                let max = print_setup::max_scroll(&mut ui, &self.state, &snapshot);
                Some((&mut setup.scroll, max))
            }
            None if !self.view.files.sorting => {
                let n = screen::item_count(&self.state, &self.view.files);
                let max = screen::max_scroll(self.view.files.layout, n);
                Some((&mut self.view.files.scroll, max))
            }
            _ => None,
        };
        let Some((scroll, max)) = target else { return };
        let base = *self.files.drag.get_or_insert(*scroll);
        let next = (base + from.1 - to.1).clamp(0.0, max);
        if next != *scroll {
            *scroll = next;
            self.dirty = true;
        }
    }

    pub(super) fn files_drag_end(&mut self) {
        self.files.drag = None;
    }

    /// Before a frame: reads what Files or the print setup is about to show and doesn't have yet, and lets go of
    /// pictures no longer on the screen.
    pub(super) fn files_fetch(&mut self) {
        if self.view.tab != Tab::Files || !self.state.connected {
            return;
        }
        let mut keep: Vec<(String, u32)> = Vec::new();
        let mut want: Vec<(String, u32)> = Vec::new();
        if let Some(setup) = self.view.setup.clone() {
            keep.push((setup.filename.clone(), print_setup::THUMB));
            want.push((setup.filename.clone(), print_setup::THUMB));
            let meta = self.state.files.meta(&setup.filename).cloned();
            if let (false, Some(meta)) = (setup.matched, meta) {
                if !self.loading.contains("filament-list") {
                    let b = qbox::derive(&self.state.printer, self.state.filament_list.as_ref());
                    let mapping = if b.box_count > 0 {
                        match_slots(&files::file_tools(&meta).0, &b.slots)
                    } else {
                        Default::default()
                    };
                    if let Some(s) = self.view.setup.as_mut() {
                        s.mapping = mapping;
                        s.matched = true;
                    }
                }
            }
        } else {
            let listed = self.state.files.listing.as_ref().is_some_and(|l| l.path == self.view.files.path);
            let rested = self.files.listed_at.is_none_or(|at| at.elapsed() >= std::time::Duration::from_secs(1));
            let again = listed && self.files.relist && rested;
            if self.files.listing.is_none() && ((!listed && self.state.files.error.is_none()) || again) {
                self.request_listing();
            }
            if !self.files.history_read && !self.files.history {
                self.files.history_read = true;
                self.files.history = true;
                self.request(
                    "server.history.list",
                    json!({"limit": HISTORY_PAGE, "start": 0, "order": "desc"}),
                    Req::Files(FilesReq::History(0)),
                );
            }
            if self.state.files.sorted_by != Some(self.view.files.sort) {
                self.state.files.sort(self.view.files.sort);
            }
            let (paths, size) = screen::visible_files(&self.state, &self.view.files);
            // The files on the screen first, then, while sorting by time, every file of the folder.
            let room = META_AT_ONCE.saturating_sub(self.files.metas.len());
            let missing = |p: &&String| !self.state.files.meta.contains_key(*p) && !self.files.metas.contains(*p);
            let mut ask: Vec<String> = paths.iter().filter(missing).take(room).cloned().collect();
            if self.view.files.sort == Sort::Time && ask.len() < room {
                if let Some(listing) = &self.state.files.listing {
                    let rest = listing.files.iter().map(|f| &f.path).filter(missing).filter(|p| !ask.contains(*p));
                    ask.extend(rest.take(room - ask.len()).cloned().collect::<Vec<_>>());
                }
            }
            for path in ask {
                self.files.metas.insert(path.clone());
                let req = Req::Files(FilesReq::Meta(path.clone()));
                self.request("server.files.metadata", json!({ "filename": path }), req);
            }
            for p in paths {
                keep.push((p.clone(), size));
                want.push((p, size));
            }
        }
        // Pictures off the screen go; the ones on it are decoded, one at a time.
        self.state.files.thumbs.retain(|k, _| keep.contains(k));
        let root = self.roots.get("gcodes").cloned();
        self.files.thumbs = want
            .into_iter()
            .filter(|k| !self.state.files.thumbs.contains_key(k) && !self.files.failed.contains(k))
            .filter_map(|(path, size)| {
                let meta = self.state.files.meta(&path)?;
                let thumb = meta.thumbnail_for(size)?;
                Some((path.clone(), size, root.as_ref()?.join(meta.thumbnail_path(thumb))))
            })
            .collect();
        self.decode_next();
    }

    fn decode_next(&mut self) {
        if self.files.decoding || self.files.thumbs.is_empty() {
            return;
        }
        let (path, size, file) = self.files.thumbs.remove(0);
        self.files.decoding = true;
        let tx = self.tx.clone();
        let started = std::thread::Builder::new().name("thumbnail".into()).stack_size(256 * 1024).spawn(move || {
            let image = files::decode_thumb(&file, size);
            let _ = tx.send(Event::Files(Decoded { path, size, image }));
        });
        if started.is_err() {
            self.files.decoding = false;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::moonraker::{Incoming, Moonraker};
    use crate::screens::Action;
    use crate::ui::frame::MemoryPanel;
    use std::path::Path;
    use std::sync::mpsc;
    use std::time::Instant;

    fn app() -> App {
        let (tx, _rx) = mpsc::channel();
        let mr =
            Moonraker::start(PathBuf::from("/nonexistent/vo-screen-files-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(Path::new("tests/fixtures/print-setup.json")).unwrap();
        app.state = state;
        app.view = view;
        app
    }

    /// The Start step waiting for its answer, and its request id.
    fn waiting(app: &App) -> Option<(u64, StartStep)> {
        app.pending.iter().find_map(|(id, r)| match r {
            Req::Files(FilesReq::Start(step)) => Some((*id, step.clone())),
            _ => None,
        })
    }

    fn answer(app: &mut App, id: u64, result: Result<Value, (i64, String)>) {
        app.moonraker(Incoming::Reply { id, result });
    }

    #[test]
    fn start_sends_slots_then_the_print_and_goes_home() {
        let mut app = app();
        app.act(Action::Files(FilesAction::Start));
        let (id, step) = waiting(&app).expect("the slots are saved first");
        assert_eq!(
            step,
            StartStep::Slots(
                "SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot1'\"\nSAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot2'\""
                    .into()
            )
        );
        assert!(app.view.setup.as_ref().unwrap().starting);
        answer(&mut app, id, Ok(json!("ok")));
        let (id, step) = waiting(&app).unwrap();
        assert_eq!(step, StartStep::Print, "no choice sent when nothing changed");
        answer(&mut app, id, Ok(json!("ok")));
        assert!(waiting(&app).is_none());
        assert_eq!(app.view.tab, Tab::Home);
        assert!(app.view.setup.is_none());
    }

    #[test]
    fn external_spool_saves_slot16_for_every_tool_and_leaves_use_box() {
        let mut app = app();
        app.act(Action::Files(FilesAction::External));
        app.act(Action::Files(FilesAction::Start));
        let (id, step) = waiting(&app).expect("the sources are saved first");
        assert_eq!(
            step,
            StartStep::Slots(
                "SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot16'\"\nSAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot16'\""
                    .into()
            )
        );
        assert!(!app.pending.values().any(|r| matches!(r, Req::Action)), "enable_box isn't saved");
        answer(&mut app, id, Ok(json!("ok")));
        let (_, step) = waiting(&app).unwrap();
        assert_eq!(step, StartStep::Print);
    }

    #[test]
    fn box_off_starts_without_sources() {
        let mut app = app();
        app.state.printer.merge(&json!({"save_variables": {"variables": {"box_count": 1, "enable_box": 0}}}));
        app.act(Action::Files(FilesAction::External));
        app.act(Action::Files(FilesAction::Slot(0, 0)));
        assert_eq!(app.view.setup.as_ref().unwrap().mapping.get(&0), Some(&1), "nothing to choose with the Box off");
        app.act(Action::Files(FilesAction::Start));
        let (_, step) = waiting(&app).unwrap();
        assert_eq!(step, StartStep::Print, "no source saved");
    }

    #[test]
    fn a_failed_start_drops_the_choice_and_says_why() {
        let mut app = app();
        app.act(Action::Files(FilesAction::Mesh("default".into())));
        app.act(Action::Files(FilesAction::Start));
        let (id, _) = waiting(&app).unwrap();
        answer(&mut app, id, Ok(json!("ok")));
        let (id, step) = waiting(&app).unwrap();
        assert_eq!(
            step,
            StartStep::Choice("VO_PRINT_CHOICE FILE=\"headphone_stand.gcode\" MESH_PROFILE=\"default\"".into())
        );
        answer(&mut app, id, Ok(json!("ok")));
        let (id, step) = waiting(&app).unwrap();
        assert_eq!(step, StartStep::Print);
        let before = app.pending.values().filter(|r| matches!(r, Req::Action)).count();
        answer(&mut app, id, Err((400, "Klipper busy".into())));
        let after = app.pending.values().filter(|r| matches!(r, Req::Action)).count();
        assert_eq!(after, before + 1, "VO_PRINT_CHOICE CLEAR=1 sent");
        let setup = app.view.setup.as_ref().unwrap();
        assert!(!setup.starting);
        assert_eq!(setup.error.as_deref(), Some("Klipper busy"));
        assert_eq!(app.view.tab, Tab::Files);
    }

    #[test]
    fn slots_toggle_and_back_returns_where_it_came_from() {
        let mut app = app();
        app.act(Action::Files(FilesAction::Slot(0, 1)));
        assert_eq!(app.view.setup.as_ref().unwrap().mapping.get(&0), None, "touching the chosen slot clears it");
        app.act(Action::Files(FilesAction::Slot(0, 0)));
        assert_eq!(app.view.setup.as_ref().unwrap().mapping.get(&0), Some(&0));
        app.act(Action::Files(FilesAction::Back));
        assert_eq!(app.view.tab, Tab::Files);
        assert!(app.view.setup.is_none());
        app.act(Action::PrintAgain("planter_ribbed.gcode".into()));
        assert_eq!(app.view.setup.as_ref().unwrap().from, Tab::Home);
        app.act(Action::Files(FilesAction::Back));
        assert_eq!(app.view.tab, Tab::Home);
        assert!(app.state.files.listing.is_none(), "leaving Files lets go of what it held");
    }
}
