//! `vo-services shares`: the network share for Files, in Valve Oil UI and on the VO screen (vo-shares.service).
//!
//! systemd listens on 127.0.0.1:7139 (vo-shares.socket) and starts the service on the first request. nginx proxies
//! `/vo-shares/` to it once Moonraker authorizes the client. It exits after [`EXIT_AFTER`] without a request or a use of
//! the share.
//!
//! - `GET /api/state`: the share set up, without its password, and the copy under way or last made.
//! - `POST /api/save` (`kind`, `server`, `folder`, `user`, and `password`, left out to keep it) opens the share and
//!   saves it, and `/api/remove` forgets it.
//! - `POST /api/list` (`path`) answers with a folder's `entries`, and `more` when it holds more than were read.
//! - `POST /api/copy` (`path`) starts a copy and `/api/cancel` (`id`) ends it. `/api/state` tells how it goes.
//!
//! A refusal has a `code` beside its `error`, which the pages word in their own language.
//!
//! The service never talks to the server itself. Each listing and each copy is a [`worker`] process of its own, which
//! [`run`] starts and ends, and there is one at a time ([`Slot`]). No connection outlives its worker, so whatever a
//! server does, there is never more than one use of it to clean up
//! (openspec/specs/valve-oil-system, "Share connections never pile up").

mod place;
mod run;
mod settings;
pub mod worker;

use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::paths::host;
use vo_common::signals::Stop;
use vo_common::{clock, files, listen, notify};
use vo_http::{ActionCheck, Reply, Request, Server};
use vo_share::{is_plain_path, is_print_file, Kind, Target};

use place::Place;
use run::{Event, News, Next};

const LISTEN: &str = "127.0.0.1:7139";
const SETTINGS: &str = "/home/qidi/printer_data/valve_oil/share.json";
const GCODES: &str = "/home/qidi/printer_data/gcodes";
/// `CACHE` in installer/runtime/shares_service.py.
const CACHE: &str = "/home/qidi/.cache/valve-oil/shares";
/// Seconds: how long the server has to take the connection and the sign-in, how long a listing may take in all, how
/// long a copy may take for each [`vo_share::CHUNK`], how long a request waits its turn, and how long the service waits
/// for something to do.
const SIGN_IN_SECONDS: f64 = 10.0;
const LIST_SECONDS: f64 = 20.0;
const COPY_SECONDS: f64 = 15.0;
const TURN_SECONDS: f64 = 20.0;
/// The most a copy waits for Moonraker to read what the print dialog shows of its file.
const SCAN_SECONDS: f64 = 60.0;
const EXIT_AFTER: f64 = 60.0;
const TICK: f64 = 1.0;
const MOST_WAITING: usize = 4;
/// What a copy leaves free, for Klipper's logs, uploads, and updates.
const KEEP_FREE: u64 = 1024 * 1024 * 1024;
const ACTION_CHECK: ActionCheck = ActionCheck {
    service: "shares",
    max_body: 16 * 1024,
    refuse_transfer_encoding: false,
    bad_length_status: 400,
};

fn log(message: &str) {
    println!("{message}");
}

/// Why something wasn't done.
#[derive(Clone, Debug)]
pub struct Refusal {
    code: &'static str,
    /// The server's or the system's own words, where there are any.
    detail: String,
}

impl Refusal {
    fn of(code: &'static str) -> Refusal {
        Refusal::with(code, "")
    }

    fn with(code: &'static str, detail: impl Into<String>) -> Refusal {
        Refusal {
            code,
            detail: detail.into(),
        }
    }

    fn status(&self) -> u16 {
        match self.code {
            "address" | "folder" | "password" | "path" => 400,
            "none" => 404,
            "printing" | "space" | "cancelled" => 409,
            "waiting" => 503,
            "storage" => 500,
            _ => 502,
        }
    }

    fn text(&self) -> &'static str {
        match self.code {
            "address" => "This isn't a server's name or address.",
            "folder" => "This isn't a folder on the server.",
            "password" => "Enter the password for the new server.",
            "path" => "This isn't a print file on the share.",
            "none" => "No network share is set up.",
            "printing" => "The share can't be used while the printer is busy.",
            "waiting" => "The share is busy with something else.",
            "space" => "There isn't enough free storage for this file.",
            "storage" => "The file couldn't be saved on the printer.",
            "cancelled" => "The copy was cancelled.",
            "unreachable" => "The server doesn't answer.",
            "signin" => "The server refused the user name or password.",
            "notfound" => "The server doesn't have this folder or file.",
            "lost" => "The server stopped answering.",
            _ => "The share couldn't be used.",
        }
    }

    fn json(&self) -> Value {
        json!({"error": self.text(), "code": self.code, "detail": self.detail})
    }
}

type Answer = Result<Value, Refusal>;

/// The last copy.
struct Copy {
    id: u64,
    path: String,
    size: Option<u64>,
    copied: u64,
    /// None while it runs.
    ended: Option<Result<(), Refusal>>,
}

impl Copy {
    fn shown(&self) -> Value {
        let mut value = json!({"id": self.id, "path": self.path, "file": Place::name(&self.path), "size": self.size,
                               "copied": self.copied});
        value["state"] = json!(match &self.ended {
            None => "copying",
            Some(Ok(())) => "done",
            Some(Err(_)) => "failed",
        });
        if let Some(Err(refusal)) = &self.ended {
            value["failure"] = refusal.json();
        }
        value
    }
}

/// A listing under way or waiting its turn, for everyone who asked for the same folder meanwhile.
#[derive(Default)]
struct Listing {
    answer: Mutex<Option<Answer>>,
    answered: Condvar,
}

struct State {
    /// Whether the share is in use.
    used: bool,
    waiting: usize,
    /// Ends the use under way.
    cancel: Option<Sender<News>>,
    listings: Vec<(String, Arc<Listing>)>,
    copy: Option<Copy>,
    /// Requests being answered, and when the last one was.
    requests: usize,
    last: Instant,
}

struct Slot {
    state: Mutex<State>,
    freed: Condvar,
}

fn locked<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// The use of the share, from the moment nothing of the last one is left until nothing of this one is.
struct Turn(Arc<Slot>);

impl Drop for Turn {
    fn drop(&mut self) {
        let mut state = locked(&self.0.state);
        state.used = false;
        state.cancel = None;
        state.last = Instant::now();
        self.0.freed.notify_all();
    }
}

impl Slot {
    fn new() -> Slot {
        Slot {
            state: Mutex::new(State {
                used: false,
                waiting: 0,
                cancel: None,
                listings: Vec::new(),
                copy: None,
                requests: 0,
                last: Instant::now(),
            }),
            freed: Condvar::new(),
        }
    }

    /// Wait for the share to be free.
    fn turn(self: &Arc<Self>) -> Result<Turn, Refusal> {
        let mut state = locked(&self.state);
        if state.used {
            if state.waiting >= MOST_WAITING {
                return Err(Refusal::of("waiting"));
            }
            state.waiting += 1;
            let waited = self
                .freed
                .wait_timeout_while(state, clock::seconds(TURN_SECONDS), |state| state.used);
            state = waited.unwrap_or_else(|poisoned| poisoned.into_inner()).0;
            state.waiting -= 1;
            if state.used {
                return Err(Refusal::of("waiting"));
            }
        }
        state.used = true;
        Ok(Turn(Arc::clone(self)))
    }

    fn idle(&self) -> bool {
        let state = locked(&self.state);
        !state.used && state.requests == 0 && state.last.elapsed() >= clock::seconds(EXIT_AFTER)
    }
}

/// Takes a listing off the list and answers those who wait for it, also when it panicked.
struct Listed<'a> {
    slot: &'a Slot,
    listing: Arc<Listing>,
}

impl Drop for Listed<'_> {
    fn drop(&mut self) {
        locked(&self.slot.state)
            .listings
            .retain(|(_, listing)| !Arc::ptr_eq(listing, &self.listing));
        locked(&self.listing.answer).get_or_insert_with(|| Err(Refusal::of("other")));
        self.listing.answered.notify_all();
    }
}

struct Service {
    slot: Arc<Slot>,
    share: Mutex<Option<Target>>,
    settings: PathBuf,
    place: Place,
    next: AtomicU64,
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services shares");
        return 2;
    }
    let stop = match Stop::install() {
        Ok(stop) => stop,
        Err(error) => {
            eprintln!("cannot catch signals: {error}");
            return 1;
        }
    };
    let server = listen::tcp(&*vo_common::net::local(LISTEN)).and_then(Server::listening);
    let server = match server {
        Ok(server) => server,
        Err(error) => {
            eprintln!("cannot listen on {LISTEN}: {error}");
            return 1;
        }
    };
    let settings = host(SETTINGS);
    let service = Arc::new(Service {
        slot: Arc::new(Slot::new()),
        share: Mutex::new(settings::read(&settings)),
        settings,
        place: Place {
            gcodes: host(GCODES),
            passing: host(CACHE),
        },
        // Different after a restart, so a page doesn't take a new copy for the one it started.
        next: AtomicU64::new(
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(1, |now| now.as_secs()),
        ),
    });
    service.place.clean();
    let slot = Arc::clone(&service.slot);
    std::thread::spawn(move || server.serve_replies(move |request| service.answer(request)));
    log(&format!("listening on {LISTEN}"));
    notify::ready();
    while !stop.wait(clock::seconds(TICK)) {
        if slot.idle() {
            log("nothing to do; exiting until the next request");
            return 0;
        }
    }
    // The worker ends with this process, which it watches, and systemd ends both.
    let worker = locked(&slot.state).cancel.clone();
    if let Some(cancel) = worker {
        let _ = cancel.send(News::Cancel);
        let state = locked(&slot.state);
        let _ = slot
            .freed
            .wait_timeout_while(state, Duration::from_secs(2), |state| state.used);
    }
    0
}

impl Service {
    fn answer(self: &Arc<Self>, request: &mut Request) -> Reply {
        locked(&self.slot.state).requests += 1;
        let reply = self.route(request);
        let mut state = locked(&self.slot.state);
        state.requests -= 1;
        state.last = Instant::now();
        reply
    }

    fn route(self: &Arc<Self>, request: &mut Request) -> Reply {
        let path = request.path().trim_end_matches('/').to_string();
        let answer = match (request.method(), path.as_str()) {
            ("GET", "/api/state") => Ok(self.state()),
            ("POST", "/api/save" | "/api/remove" | "/api/list" | "/api/copy" | "/api/cancel") => {
                match ACTION_CHECK.check(request) {
                    Err(error) => return Reply::error(error.status, &error.message),
                    Ok(body) => match path.as_str() {
                        "/api/save" => self.save(&body),
                        "/api/remove" => self.remove(),
                        "/api/list" => self.list(&body),
                        "/api/copy" => self.copy(&body),
                        _ => self.cancel(&body),
                    },
                }
            }
            ("GET" | "POST", _) => return Reply::error(404, "Not found."),
            _ => return Reply::error(405, "Method not allowed."),
        };
        match answer {
            Ok(body) => Reply::json(200, &body),
            Err(refusal) => Reply::json(refusal.status(), &refusal.json()),
        }
    }

    fn state(&self) -> Value {
        let share = locked(&self.share).as_ref().map(settings::shown);
        let copy = locked(&self.slot.state).copy.as_ref().map(Copy::shown);
        json!({"share": share, "copy": copy})
    }

    fn target(&self) -> Result<Target, Refusal> {
        locked(&self.share).clone().ok_or_else(|| Refusal::of("none"))
    }

    /// Use the share in this turn.
    fn use_share(
        &self,
        _turn: &Turn,
        target: &Target,
        path: &str,
        file: Option<&std::fs::File>,
        on: impl FnMut(Event) -> Result<Next, Refusal>,
    ) -> Result<Option<u8>, Refusal> {
        let (sender, news) = mpsc::channel();
        locked(&self.slot.state).cancel = Some(sender.clone());
        let result = run::run(target, path, file, (&sender, &news), on);
        if let Err(refusal) = &result {
            log(&format!("{} {}", refusal.text(), refusal.detail)
                .trim_end()
                .replace('\n', " "));
        }
        result
    }

    fn read_folder(&self, turn: &Turn, target: &Target, path: &str) -> Result<(Value, Option<u8>), Refusal> {
        let mut listing = None;
        let version = self.use_share(turn, target, path, None, |event| {
            if let Event::Listing(value) = event {
                listing = Some(value);
            }
            Ok(Next::GoOn)
        })?;
        Ok((listing.ok_or_else(|| Refusal::of("other"))?, version))
    }

    fn save(&self, body: &Map<String, Value>) -> Answer {
        let known = locked(&self.share).clone();
        let mut target = settings::asked(body, known.as_ref())?;
        let turn = self.slot.turn()?;
        let (_, version) = self.read_folder(&turn, &target, "")?;
        if let Kind::Nfs(_) = target.kind {
            target.kind = Kind::Nfs(version);
        }
        settings::write(&self.settings, &target).map_err(|error| Refusal::with("storage", error.to_string()))?;
        *locked(&self.share) = Some(target);
        Ok(self.state())
    }

    fn remove(&self) -> Answer {
        let mut share = locked(&self.share);
        files::remove(&self.settings).map_err(|error| Refusal::with("storage", error.to_string()))?;
        *share = None;
        drop(share);
        if let Some(cancel) = &locked(&self.slot.state).cancel {
            let _ = cancel.send(News::Cancel);
        }
        Ok(self.state())
    }

    fn list(&self, body: &Map<String, Value>) -> Answer {
        let path = body.get("path").and_then(Value::as_str).unwrap_or("");
        if !is_plain_path(path) {
            return Err(Refusal::of("path"));
        }
        let mut state = locked(&self.slot.state);
        if let Some((_, listing)) = state.listings.iter().find(|(asked, _)| asked == path) {
            let listing = Arc::clone(listing);
            if state.waiting >= MOST_WAITING {
                return Err(Refusal::of("waiting"));
            }
            state.waiting += 1;
            drop(state);
            // The one who started it answers in every case, and its waits have limits.
            let answer = listing
                .answered
                .wait_while(locked(&listing.answer), |answer| answer.is_none())
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .clone();
            locked(&self.slot.state).waiting -= 1;
            return answer.unwrap_or_else(|| Err(Refusal::of("other")));
        }
        let listing = Arc::new(Listing::default());
        state.listings.push((path.to_string(), Arc::clone(&listing)));
        drop(state);
        let listed = Listed {
            slot: &self.slot,
            listing,
        };
        let answer = self.slot.turn().and_then(|turn| {
            let target = self.target()?;
            self.read_folder(&turn, &target, path).map(|(listing, _)| listing)
        });
        *locked(&listed.listing.answer) = Some(answer.clone());
        answer
    }

    fn copy(self: &Arc<Self>, body: &Map<String, Value>) -> Answer {
        let path = body.get("path").and_then(Value::as_str).unwrap_or("").to_string();
        if !is_plain_path(&path) || !is_print_file(&path) {
            return Err(Refusal::of("path"));
        }
        let turn = self.slot.turn()?;
        let target = self.target()?;
        let id = self.next.fetch_add(1, Ordering::Relaxed);
        let copy = Copy {
            id,
            path: path.clone(),
            size: None,
            copied: 0,
            ended: None,
        };
        let shown = copy.shown();
        locked(&self.slot.state).copy = Some(copy);
        let service = Arc::clone(self);
        std::thread::spawn(move || {
            let ended = service.fetch(&turn, &target, &path);
            // Before the turn ends, so no page sees this copy still under way beside the next.
            service.change_copy(|copy| copy.ended = Some(ended));
        });
        Ok(json!({ "copy": shown }))
    }

    fn change_copy(&self, change: impl FnOnce(&mut Copy)) {
        if let Some(copy) = &mut locked(&self.slot.state).copy {
            change(copy);
        }
    }

    fn fetch(&self, turn: &Turn, target: &Target, path: &str) -> Result<(), Refusal> {
        let unsaved = |error: std::io::Error| Refusal::with("storage", error.to_string());
        let partial = self.place.partial().map_err(unsaved)?;
        let mut here = false;
        let mut whole = (0, None);
        self.use_share(turn, target, path, Some(&partial.file), |event| {
            match event {
                Event::File(size, modified) => {
                    whole = (size, modified);
                    self.change_copy(|copy| copy.size = Some(size));
                    if self.place.has(path, size, modified) {
                        here = true;
                        return Ok(Next::Enough);
                    }
                    let free = self.place.free().map_err(unsaved)?;
                    if free < size.saturating_add(KEEP_FREE) {
                        return Err(Refusal::of("space"));
                    }
                }
                Event::Copied(copied) => self.change_copy(|copy| copy.copied = copied),
                Event::Listing(_) => {}
            }
            Ok(Next::GoOn)
        })?;
        if here {
            return Ok(());
        }
        let (size, modified) = whole;
        if partial.file.metadata().map_err(unsaved)?.len() != size {
            return Err(Refusal::of("lost"));
        }
        self.place.publish(&partial, path, modified).map_err(unsaved)?;
        // Moonraker reads a new file's metadata by itself, but late for a print dialog that opens at once, which can't
        // start a print without it. This answers when that's read. The file is here whatever it answers.
        let _ = crate::addons::moonraker().post_json(
            "/server/files/metascan",
            Some(&json!({"filename": Place::name(path)})),
            clock::seconds(SCAN_SECONDS),
        );
        Ok(())
    }

    fn cancel(&self, body: &Map<String, Value>) -> Answer {
        let state = locked(&self.slot.state);
        let running = state
            .copy
            .as_ref()
            .is_some_and(|copy| copy.ended.is_none() && Some(copy.id) == body.get("id").and_then(Value::as_u64));
        if let Some(cancel) = state.cancel.as_ref().filter(|_| running) {
            let _ = cancel.send(News::Cancel);
        }
        Ok(json!({}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn one_use_at_a_time_and_four_wait() {
        let slot = Arc::new(Slot::new());
        let first = slot.turn().unwrap();
        let waiting: Vec<_> = (0..MOST_WAITING)
            .map(|_| {
                let slot = Arc::clone(&slot);
                std::thread::spawn(move || slot.turn().map(drop).is_ok())
            })
            .collect();
        while locked(&slot.state).waiting < MOST_WAITING {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert_eq!(slot.turn().err().unwrap().code, "waiting");
        drop(first);
        assert!(waiting.into_iter().all(|thread| thread.join().unwrap()));
        let state = locked(&slot.state);
        assert!(!state.used && state.waiting == 0);
    }

    #[test]
    fn a_listing_that_fails_answers_everyone() {
        let slot = Slot::new();
        let listing = Arc::new(Listing::default());
        locked(&slot.state).listings.push(("a".into(), Arc::clone(&listing)));
        drop(Listed {
            slot: &slot,
            listing: Arc::clone(&listing),
        });
        assert!(locked(&listing.answer).as_ref().is_some_and(Result::is_err));
        assert!(locked(&slot.state).listings.is_empty());
    }
}
