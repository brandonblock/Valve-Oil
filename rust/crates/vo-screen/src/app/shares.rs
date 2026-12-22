//! Files' Share tab, with the network share's service on the printer (`vo-services shares`), as VO UI uses it: its state
//! when Files opens, each second while a file is being copied, and otherwise never; a folder when it's opened; and a copy
//! when a file is picked, which then opens the print setup. Its answers can take as long as the server's limits, so
//! each request has a thread of its own, and at most one is out for each kind.

use super::{App, Event};
use crate::data::format::display_name;
use crate::data::i18n::{text, Language};
use crate::data::shares::{self, on_share, Copy, CopyState, Failure, Share};
use crate::data::status_service::{self, Answer};
use crate::screens::files::{FilesAction, FilesTab};
use crate::screens::Tab;
use crate::ui::toast::Toast;
use serde_json::{json, Value};
use std::time::{Duration, Instant};

const COPY_READ: Duration = Duration::from_secs(1);
/// Longer than the service takes at most: a turn's wait, a sign-in, and a listing.
const TIMEOUT: Duration = Duration::from_secs(60);

/// What a request was for.
#[derive(Clone, Debug, PartialEq)]
pub(super) enum Call {
    State,
    List(String),
    Copy,
    Cancel,
}

pub struct Reply {
    call: Call,
    result: Result<Answer, String>,
}

#[derive(Default)]
pub(super) struct Work {
    /// The service was asked for its state since Files opened.
    asked: bool,
    reading: bool,
    /// The folder being listed.
    listing: Option<String>,
    /// The next read of a copy under way.
    next: Option<Instant>,
    /// The copy picked on this visit to Files, which opens the print setup once it's whole.
    mine: Option<u64>,
}

impl App {
    fn share_call(&mut self, call: Call, route: &'static str, body: Option<Value>) {
        let tx = self.tx.clone();
        let asked = call.clone();
        let started = std::thread::Builder::new().name("share".into()).stack_size(128 * 1024).spawn(move || {
            let address = vo_common::net::local(shares::ADDRESS);
            let method = if body.is_some() { "POST" } else { "GET" };
            let result = status_service::request(&address, "shares", TIMEOUT, method, route, body.as_ref());
            let _ = tx.send(Event::Share(Reply { call, result }));
        });
        if started.is_err() {
            self.share_reply(Reply { call: asked, result: Err(String::new()) });
        }
    }

    /// Whether Files offers the share: one is set up and the printer has nothing under way.
    fn share_offered(&self) -> bool {
        crate::screens::files::share_offered(&self.state)
    }

    /// Before a frame of Files: its state on opening Files, the folder shown, and back to Files once the share can't be
    /// used.
    pub(super) fn share_fetch(&mut self) {
        if !self.shares.asked {
            self.shares.asked = true;
            self.share_read();
        }
        if self.view.files.tab != FilesTab::Share {
            return;
        }
        if !self.share_offered() {
            if self.view.setup.is_none() {
                self.files_act(FilesAction::Tab(FilesTab::Files));
            }
            return;
        }
        let shown = self.view.files.path.clone();
        let Some(path) = on_share(&shown) else { return };
        let files = &self.state.files;
        let listed = files.listing.as_ref().is_some_and(|l| l.path == shown);
        // The printer uses the share for one thing at a time, so the folder waits for a copy to end.
        let waits = self.state.share.copying().is_some() || self.state.share_starting || self.view.setup.is_some();
        if listed || files.error.is_some() || waits || self.shares.listing.is_some() {
            return;
        }
        let body = json!({ "path": path });
        self.shares.listing = Some(shown);
        self.share_call(Call::List(self.view.files.path.clone()), "list", Some(body));
    }

    fn share_read(&mut self) {
        if !self.shares.reading {
            self.shares.reading = true;
            self.share_call(Call::State, "state", None);
        }
    }

    /// When a copy under way is asked about next.
    pub(super) fn share_due(&self) -> Option<Instant> {
        self.shares.next
    }

    pub(super) fn share_tick(&mut self, now: Instant) {
        if self.shares.next.is_some_and(|at| now >= at) {
            self.shares.next = None;
            self.share_read();
        }
    }

    /// Files was left. A copy goes on, and opens nothing once it's whole.
    pub(super) fn share_leave(&mut self) {
        self.shares.asked = false;
        self.shares.next = None;
        self.shares.mine = None;
        if self.state.files.listing.as_ref().is_some_and(|l| on_share(&l.path).is_some()) {
            // Nothing tells of changes on the share, so the next visit reads it again.
            self.state.files.listing = None;
            self.state.files.order.clear();
        }
    }

    /// A file on the share was picked.
    pub(super) fn share_copy(&mut self, path: &str) {
        if self.state.share.copying().is_none() && !self.state.share_starting {
            self.state.share_starting = true;
            self.share_call(Call::Copy, "copy", Some(json!({ "path": path })));
        }
    }

    pub(super) fn share_cancel(&mut self) {
        if let Some(id) = self.state.share.copying().map(|c| c.id) {
            self.share_call(Call::Cancel, "cancel", Some(json!({ "id": id })));
        }
    }

    pub(super) fn share_reply(&mut self, reply: Reply) {
        let shown = self.view.tab == Tab::Files;
        self.dirty |= shown;
        let answer = match reply.result {
            Ok(Answer { status: 200, body }) => Ok(body),
            Ok(Answer { body, .. }) => Err(Failure::parse(&body)),
            Err(_) => Err(Failure::no_service()),
        };
        match (reply.call, answer) {
            (Call::State, answer) => {
                self.shares.reading = false;
                // A printer without the service has no share. One that doesn't answer during a copy is asked again.
                if let Ok(body) = answer {
                    self.state.share = Share::parse(&body);
                }
                self.share_followed();
            }
            (Call::List(path), answer) => {
                self.shares.listing = None;
                if !shown || path != self.view.files.path {
                    return;
                }
                match answer {
                    Ok(body) => {
                        let (listing, more) = shares::parse_listing(&path, &body);
                        let count = listing.dirs.len() + listing.files.len();
                        self.state.files.set_listing(listing);
                        self.state.files.error = None;
                        self.state.files.sort(self.view.files.sort);
                        if more {
                            self.toast(Toast::ok(only_first(count, self.state.language()), Instant::now()));
                        }
                    }
                    Err(why) => self.state.files.error = Some(why.message(self.state.language())),
                }
            }
            (Call::Copy, answer) => {
                self.state.share_starting = false;
                match answer.map(|body| Copy::parse(&body["copy"])) {
                    Ok(Some(copy)) => {
                        self.shares.mine = shown.then_some(copy.id);
                        self.state.share.copy = Some(copy);
                        self.share_followed();
                    }
                    Ok(None) => self.share_failed(&Failure::no_service()),
                    Err(why) => self.share_failed(&why),
                }
            }
            (Call::Cancel, Ok(_)) => self.share_read(),
            (Call::Cancel, Err(why)) => self.share_failed(&why),
        }
    }

    fn share_failed(&mut self, why: &Failure) {
        if self.view.tab == Tab::Files {
            self.toast(Toast::error(why.message(self.state.language()), Instant::now()));
        }
    }

    /// Asks again about a copy under way, and acts on the end of the one picked here.
    fn share_followed(&mut self) {
        if self.view.tab != Tab::Files {
            return;
        }
        let Some(copy) = self.state.share.copy.clone() else { return };
        if copy.state == CopyState::Copying {
            self.shares.next = Some(Instant::now() + COPY_READ);
            return;
        }
        if self.shares.mine != Some(copy.id) {
            return;
        }
        self.shares.mine = None;
        match &copy.state {
            CopyState::Done if self.view.setup.is_none() => self.open_setup(&copy.file, Tab::Files),
            CopyState::Failed(why) if why.code == "printing" => {
                let stopped = "The copy stopped because the printer started something else.";
                self.toast(Toast::error(text(self.state.language(), stopped), Instant::now()));
            }
            CopyState::Failed(why) if why.code != "cancelled" => self.share_failed(why),
            _ => {}
        }
    }
}

fn only_first(count: usize, language: Language) -> String {
    match language {
        Language::English => format!("Only the first {count} files and folders are shown."),
        Language::French => format!("Seuls les {count} premiers fichiers et dossiers sont affichés."),
        Language::Hungarian => format!("Csak az első {count} fájl és mappa látszik."),
        Language::Russian => format!("Показаны только первые файлы и папки: {count}."),
        Language::Chinese => format!("仅显示前 {count} 个文件和文件夹。"),
        Language::Japanese => format!("最初の {count} 件のファイルとフォルダーだけを表示しています。"),
    }
}

/// "Copying lid", as VO UI's `files.share.copying` has it.
pub(crate) fn copying(path: &str, language: Language) -> String {
    let name = display_name(path);
    match language {
        Language::English => format!("Copying {name}"),
        Language::French => format!("Copie de {name}"),
        Language::Hungarian => format!("{name} másolása"),
        Language::Russian => format!("Копирование {name}"),
        Language::Chinese => format!("正在复制 {name}"),
        Language::Japanese => format!("{name} をコピー中"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::moonraker::Moonraker;
    use crate::screens::Action;
    use crate::ui::frame::MemoryPanel;
    use std::path::{Path, PathBuf};
    use std::sync::mpsc;

    /// Files as it opens on a printer with a share set up, with no service behind it.
    fn app() -> App {
        let (tx, _rx) = mpsc::channel();
        let mr =
            Moonraker::start(PathBuf::from("/nonexistent/vo-screen-share-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(Path::new("tests/fixtures/files-share.json")).unwrap();
        app.state = state;
        app.view = view;
        app.state.connected = true;
        app.shares.asked = true;
        app
    }

    fn answer(app: &mut App, call: Call, status: u16, body: Value) {
        app.share_reply(Reply { call, result: Ok(Answer { status, body }) });
    }

    fn copy(state: &str, copied: u64) -> Value {
        json!({"id": 7, "path": "lid.gcode", "file": "Share/lid.gcode", "size": 1000, "copied": copied, "state": state})
    }

    fn state(copy: Value) -> Value {
        json!({"share": {"kind": "smb"}, "copy": copy})
    }

    fn picked() -> App {
        let mut app = app();
        app.act(Action::Files(FilesAction::File("//share/lid.gcode".into())));
        assert!(app.state.share_starting && app.view.setup.is_none(), "copied before the print setup opens");
        answer(&mut app, Call::Copy, 200, json!({"copy": copy("copying", 0)}));
        app
    }

    fn toast(app: &App) -> Option<&str> {
        app.view.toast.as_ref().map(|t| t.text.as_str())
    }

    #[test]
    fn a_picked_file_opens_its_print_setup_once_it_is_whole() {
        let mut app = picked();
        assert!(app.share_due().is_some(), "asked about again while it's copied");
        answer(&mut app, Call::State, 200, state(copy("copying", 500)));
        assert!(app.view.setup.is_none());
        app.shares.next = None;
        answer(&mut app, Call::State, 200, state(copy("done", 1000)));
        assert_eq!(app.view.setup.as_ref().map(|s| s.filename.as_str()), Some("Share/lid.gcode"));
        assert!(app.share_due().is_none(), "and never again");
    }

    #[test]
    fn leaving_files_lets_the_copy_go_on_and_opens_nothing() {
        let mut app = picked();
        app.act(Action::Tab(Tab::Home));
        assert!(app.share_due().is_none());
        app.act(Action::Tab(Tab::Files));
        answer(&mut app, Call::State, 200, state(copy("done", 1000)));
        assert!(app.view.setup.is_none() && toast(&app).is_none());
    }

    #[test]
    fn a_print_that_starts_stops_the_copy_and_hides_the_tab() {
        let mut app = picked();
        app.state.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        app.files_fetch();
        assert_eq!((app.view.files.tab, app.view.files.path.as_str()), (FilesTab::Files, ""));
        let mut failed = copy("failed", 500);
        failed["failure"] = json!({"code": "printing", "detail": ""});
        answer(&mut app, Call::State, 200, state(failed));
        assert_eq!(toast(&app), Some("The copy stopped because the printer started something else."));
        assert!(app.view.setup.is_none());
    }

    #[test]
    fn a_cancelled_copy_says_nothing_and_a_lost_one_why() {
        for (code, said) in [("cancelled", None), ("lost", Some("The server stopped answering."))] {
            let mut app = picked();
            let mut failed = copy("failed", 500);
            failed["failure"] = json!({"code": code, "detail": ""});
            answer(&mut app, Call::State, 200, state(failed));
            assert_eq!(toast(&app), said);
        }
    }

    #[test]
    fn a_server_that_is_off_is_asked_again_only_by_a_touch() {
        let mut app = app();
        app.act(Action::Files(FilesAction::Tab(FilesTab::Share)));
        app.files_fetch();
        assert_eq!(app.shares.listing.as_deref(), Some("//share"));
        answer(&mut app, Call::List("//share".into()), 502, json!({"error": "x", "code": "unreachable", "detail": ""}));
        assert!(app.state.files.error.as_ref().unwrap().starts_with("The server doesn’t answer."));
        app.files_fetch();
        assert_eq!(app.shares.listing, None);
        app.act(Action::Files(FilesAction::Folder("//share".into())));
        app.files_fetch();
        assert_eq!(app.shares.listing.as_deref(), Some("//share"));
        let entries =
            json!({"entries": [{"name": "lid.gcode", "folder": false, "size": 1, "modified": 1}], "more": true});
        answer(&mut app, Call::List("//share".into()), 200, entries);
        assert_eq!(app.state.files.listing.as_ref().unwrap().files.len(), 1);
        assert_eq!(toast(&app), Some("Only the first 1 files and folders are shown."));
        assert!(
            app.state.files.order.len() == 1
                && !app
                    .pending
                    .values()
                    .any(|r| matches!(r, super::super::Req::Files(super::super::files::FilesReq::Meta(..)))),
            "Moonraker isn't asked about files on the share"
        );
    }

    #[test]
    fn a_share_removed_in_vo_ui_goes_back_to_files() {
        let mut app = app();
        answer(&mut app, Call::State, 200, json!({"share": null, "copy": null}));
        app.files_fetch();
        assert_eq!(app.view.files.tab, FilesTab::Files);
    }
}
