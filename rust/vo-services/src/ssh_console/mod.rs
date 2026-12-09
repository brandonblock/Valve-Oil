//! `vo-services ssh-console`: shells on the printer for Valve Oil UI's SSH console (vo-ssh-console.service).
//!
//! systemd listens on 127.0.0.1:7134 (vo-ssh-console.socket) and starts the service when a page first connects;
//! nginx proxies `/vo-ssh-console/` to it once Moonraker authorizes the client. The one route, `GET /ws`, is a
//! WebSocket: JSON text messages with a `type` for control, binary messages for what the terminal shows and what the
//! operator types (openspec/changes/archive/2026-12-08-add-ssh-console/design.md has the messages).
//!
//! A page signs in with the user's password, which `sudo -k -S -v` checks as Settings → Password's check does. While
//! the password is still QIDI's default, `ready` says so and a page signs in without one; the service checks the
//! default when the first page connects and again at each such sign-in. A signed-in page gets a new shell on a
//! pseudo-terminal with a key that attaches it again from the same browser. A shell keeps running while no page shows
//! it for up to DETACHED_LIMIT, locks after IDLE_LOCK without typing until the password is given again, and ends on
//! the page's `end` or when it exits. With no page connected, no shell, and no sign-in wait, the
//! service exits after EXIT_AFTER, and systemd starts it again on the next connection.

mod peer;
mod session;
mod shell;

use std::fs::File;
use std::io::Read;
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::Child;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{clock, command, listen, notify, signals::Stop};

use peer::Peer;
use session::{Reason, Session};
use shell::Account;
use vo_http::websocket::{self, Connection, Ended, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG, OP_TEXT};

const LISTEN: &str = "127.0.0.1:7134";
const MAX_SESSIONS: usize = 4;
/// Pages connected at once: one per shell, and as many again signing in or locked out.
const MAX_PEERS: usize = 2 * MAX_SESSIONS;
const MAX_MESSAGE: u64 = 64 * 1024;
const HEADER_LIMIT: usize = 16384;
const HEADER_TIMEOUT: Duration = Duration::from_secs(10);
/// A page that stops reading is dropped rather than holding a shell's output forever.
const WRITE_TIMEOUT: Duration = Duration::from_secs(60);
/// How long sudo may take to check a password.
const CHECK_TIMEOUT: Duration = Duration::from_secs(30);
const PASSWORD_MAX: usize = 128;
/// QIDI's password for `qidi`, which anyone can look up, so a console on a printer that still has it doesn't ask.
const QIDI_DEFAULT_PASSWORD: &str = "qiditech";
/// Seconds: how often the timers run, how often a page is pinged, how long a shell waits for a page, how long a
/// page may go without typing, how long sign-in waits after WRONG_LIMIT wrong passwords, how long a hung-up shell
/// has before it is killed, and how long the service waits with nothing to do before it exits.
const TICK: f64 = 1.0;
const PING_INTERVAL: f64 = 15.0;
const DETACHED_LIMIT: f64 = 600.0;
const IDLE_LOCK: f64 = 1800.0;
const SIGN_IN_WAIT: f64 = 30.0;
const HANG_UP_GRACE: f64 = 5.0;
const EXIT_AFTER: f64 = 60.0;
const WRONG_LIMIT: u32 = 3;
const USAGE: &str = "usage: vo-services ssh-console";

fn log(message: &str) {
    println!("{message}");
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("{USAGE}");
        return 2;
    }
    let stop = match Stop::install() {
        Ok(stop) => stop,
        Err(error) => {
            eprintln!("cannot catch signals: {error}");
            return 1;
        }
    };
    let listener = match listen::tcp(&*vo_common::net::local(LISTEN)) {
        Ok(listener) => listener,
        Err(error) => {
            eprintln!("cannot listen on {LISTEN}: {error}");
            return 1;
        }
    };
    let server = Arc::new(Server::new());
    let accepting = Arc::clone(&server);
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let server = Arc::clone(&accepting);
            std::thread::spawn(move || server.handle(stream));
        }
    });
    log(&format!("listening on {LISTEN}"));
    notify::ready();
    let mut last_ping = Instant::now();
    while !stop.wait(clock::seconds(TICK)) {
        if last_ping.elapsed() >= clock::seconds(PING_INTERVAL) {
            last_ping = Instant::now();
            server.ping();
        }
        if server.tick() {
            log("nothing to do; exiting until the next connection");
            return 0;
        }
    }
    server.stop();
    0
}

struct Server {
    state: Mutex<State>,
    /// One password check at a time, so the count of wrong ones is exact.
    signing_in: Mutex<()>,
    /// Whether the password was QIDI's default when last checked; None before the first check.
    default_password: Mutex<Option<bool>>,
    next_id: AtomicU64,
    account: Account,
    integration: Option<PathBuf>,
}

struct State {
    sessions: Vec<Arc<Session>>,
    peers: Vec<Arc<Peer>>,
    wrong: u32,
    wait_until: Option<Instant>,
    /// Since when there has been nothing to do.
    idle_since: Option<Instant>,
}

/// What a connected page is showing.
struct Page {
    peer: Arc<Peer>,
    session: Option<Arc<Session>>,
}

impl Server {
    fn new() -> Server {
        let account = Account::current();
        let integration = if account.is_bash() {
            shell::write_integration()
        } else {
            None
        };
        if account.is_bash() && integration.is_none() {
            log("cannot write the bash start-up; shells start without prompt marks");
        }
        Server {
            state: Mutex::new(State {
                sessions: Vec::new(),
                peers: Vec::new(),
                wrong: 0,
                wait_until: None,
                idle_since: Some(Instant::now()),
            }),
            signing_in: Mutex::new(()),
            default_password: Mutex::new(None),
            next_id: AtomicU64::new(1),
            account,
            integration,
        }
    }

    fn lock(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn handle(self: Arc<Self>, stream: TcpStream) {
        let _ = stream.set_nodelay(true);
        let _ = stream.set_write_timeout(Some(WRITE_TIMEOUT));
        let mut connection = Connection::new(stream);
        let Some(head) = connection.read_head(HEADER_LIMIT, HEADER_TIMEOUT) else {
            return;
        };
        let Some(request) = websocket::parse_head(&head) else {
            return;
        };
        let stream = &mut connection.stream;
        if request.method != "GET" || websocket::split_url(&request.target).1 != "/ws" {
            return websocket::reject(stream, 404, "Not Found");
        }
        let key = request.header("sec-websocket-key");
        if request.header("upgrade").to_lowercase() != "websocket"
            || !request
                .header("connection")
                .to_lowercase()
                .split(',')
                .any(|item| item.trim() == "upgrade")
            || request.header("sec-websocket-version") != "13"
            || key.is_empty()
            || !key.is_ascii()
        {
            return websocket::reject(stream, 400, "Bad Request");
        }
        // Browsers always send Origin; refusing other origins keeps other sites' pages from reaching a shell.
        let origin = request.header("origin");
        if !origin.is_empty() && websocket::split_url(origin).0.to_lowercase() != request.header("host").to_lowercase()
        {
            return websocket::reject(stream, 403, "Forbidden");
        }
        let (Ok(socket), Ok(writer)) = (connection.stream.try_clone(), connection.stream.try_clone()) else {
            return;
        };
        let peer = Arc::new(Peer::new(self.next_id.fetch_add(1, Ordering::Relaxed), socket, writer));
        {
            let mut state = self.lock();
            if state.peers.len() >= MAX_PEERS {
                drop(state);
                return websocket::reject(&mut connection.stream, 503, "Service Unavailable");
            }
            state.peers.push(Arc::clone(&peer));
            state.idle_since = None;
        }
        let accepted = format!(
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
             Sec-WebSocket-Accept: {}\r\n\r\n",
            websocket::accept_key(key)
        );
        let mut page = Page { peer, session: None };
        if page.peer.write(accepted.as_bytes()).is_ok() {
            let wait = self.wait_left();
            let ready = json!({"type": "ready", "wait": wait, "default_password": self.default_password(false)});
            if page.peer.send_json(&ready).is_ok() {
                let _ = self.receive_loop(&mut page, &mut connection);
            }
        }
        page.peer.close();
        self.leave(&page);
    }

    fn receive_loop(self: &Arc<Self>, page: &mut Page, connection: &mut Connection) -> Result<(), Ended> {
        connection.stream.set_read_timeout(None)?;
        loop {
            let (opcode, payload) = connection.read_message(MAX_MESSAGE)?;
            match opcode {
                OP_CLOSE => {
                    let _ = page.peer.send(OP_CLOSE, &1000u16.to_be_bytes());
                    return Ok(());
                }
                OP_PING => page.peer.send(OP_PONG, &payload)?,
                OP_BINARY => self.type_into(page, &payload),
                OP_TEXT => {
                    let text = std::str::from_utf8(&payload).map_err(|_| Ended::Protocol)?;
                    let message: Value = serde_json::from_str(text).map_err(|_| Ended::Protocol)?;
                    self.message(page, &message)?;
                }
                _ => {}
            }
        }
    }

    fn message(self: &Arc<Self>, page: &mut Page, message: &Value) -> Result<(), Ended> {
        let size = (dimension(message.get("cols")), dimension(message.get("rows")));
        let key = message.get("session").and_then(Value::as_str);
        match message.get("type").and_then(Value::as_str) {
            Some("sign_in") if message.get("default").and_then(Value::as_bool) == Some(true) => {
                self.sign_in(page, None, key, size)?;
            }
            Some("sign_in") => {
                let password = message.get("password").and_then(Value::as_str).unwrap_or("");
                self.sign_in(page, Some(password), key, size)?;
            }
            Some("attach") => match key.and_then(|key| self.find(key)) {
                Some(session) => self.attach(page, session, size),
                None => page.peer.send_json(&json!({"type": "unknown_session"}))?,
            },
            Some("resize") => {
                if let (Some(session), (Some(cols), Some(rows))) = (&page.session, size) {
                    session.resize(cols, rows);
                }
            }
            Some("end") => {
                if let Some(session) = &page.session {
                    self.end(session, Reason::End);
                }
            }
            _ => {}
        }
        Ok(())
    }

    fn type_into(&self, page: &Page, data: &[u8]) {
        let Some(session) = &page.session else {
            return;
        };
        {
            let mut inner = session.lock();
            let shown_here = inner.peer.as_ref().is_some_and(|peer| peer.id == page.peer.id);
            if inner.locked || !shown_here {
                return;
            }
            inner.last_input = Instant::now();
        }
        let _ = session.input(data);
    }

    /// Whether the password is QIDI's default: as last checked, or checked again with `again`.
    fn default_password(&self, again: bool) -> bool {
        let mut known = self
            .default_password
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if again || known.is_none() {
            *known = Some(password_accepted(QIDI_DEFAULT_PASSWORD));
        }
        *known == Some(true)
    }

    /// Signs a page in with `password`, or with QIDI's default for None. A sign-in with the default isn't counted
    /// as a wrong password or held by the wait after them, since anyone can look the default up; when the password
    /// has changed, the page gets `ready` again saying so and asks for it.
    fn sign_in(
        self: &Arc<Self>,
        page: &mut Page,
        password: Option<&str>,
        key: Option<&str>,
        size: (Option<u16>, Option<u16>),
    ) -> Result<(), Ended> {
        let _held = self.signing_in.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let Some(password) = password else {
            if self.default_password(true) {
                log("signed in with QIDI's default password");
                return self.signed_in(page, key, size);
            }
            let ready = json!({"type": "ready", "wait": self.wait_left(), "default_password": false});
            page.peer.send_json(&ready)?;
            return Ok(());
        };
        let wait = self.wait_left();
        if wait > 0 {
            page.peer.send_json(&json!({"type": "wrong_password", "wait": wait}))?;
            return Ok(());
        }
        if !password_accepted(password) {
            let wait = {
                let mut state = self.lock();
                state.wrong += 1;
                if state.wrong >= WRONG_LIMIT {
                    state.wrong = 0;
                    state.wait_until = Some(Instant::now() + clock::seconds(SIGN_IN_WAIT));
                }
                drop(state);
                self.wait_left()
            };
            log("sign-in refused: wrong password");
            page.peer.send_json(&json!({"type": "wrong_password", "wait": wait}))?;
            return Ok(());
        }
        self.signed_in(page, key, size)
    }

    /// After a sign-in: unlocks the page's shell when it has one, else starts one.
    fn signed_in(
        self: &Arc<Self>,
        page: &mut Page,
        key: Option<&str>,
        size: (Option<u16>, Option<u16>),
    ) -> Result<(), Ended> {
        self.lock().wrong = 0;
        if let Some(session) = key.and_then(|key| self.find(key)) {
            {
                let mut inner = session.lock();
                inner.locked = false;
                inner.last_input = Instant::now();
            }
            log("signed in again to a shell");
            self.attach(page, session, size);
            return Ok(());
        }
        let started = {
            let mut state = self.lock();
            if state.sessions.len() >= MAX_SESSIONS {
                None
            } else {
                let (cols, rows) = (size.0.unwrap_or(80), size.1.unwrap_or(24));
                match Session::start(new_key(), &self.account, self.integration.as_deref(), cols, rows) {
                    Ok((session, child, reader)) => {
                        state.sessions.push(Arc::clone(&session));
                        log(&format!(
                            "signed in; started a shell ({} running)",
                            state.sessions.len()
                        ));
                        Some(Ok((session, child, reader)))
                    }
                    Err(error) => Some(Err(error)),
                }
            }
        };
        match started {
            None => page.peer.send_json(&json!({"type": "full"}))?,
            Some(Err(error)) => {
                log(&format!("cannot start a shell: {error}"));
                page.peer
                    .send_json(&json!({"type": "ended", "reason": "exit", "status": 127}))?;
            }
            Some(Ok((session, child, reader))) => {
                self.watch(Arc::clone(&session), child, reader);
                self.attach(page, session, size);
            }
        }
        Ok(())
    }

    /// The threads that pass a shell's output on and notice it end.
    fn watch(self: &Arc<Self>, session: Arc<Session>, mut child: Child, reader: File) {
        let reading = Arc::clone(&session);
        std::thread::spawn(move || session::read_output(&reading, reader));
        let server = Arc::clone(self);
        std::thread::spawn(move || {
            let status = child.wait().ok();
            let code = status
                .map(|status| {
                    use std::os::unix::process::ExitStatusExt;
                    status.code().unwrap_or_else(|| 128 + status.signal().unwrap_or(0))
                })
                .unwrap_or(0);
            server.shell_ended(&session, code);
        });
    }

    /// Show `session` on this page, taking it from any other.
    fn attach(&self, page: &mut Page, session: Arc<Session>, size: (Option<u16>, Option<u16>)) {
        if let Some(previous) = page.session.take() {
            if !Arc::ptr_eq(&previous, &session) {
                self.detach(&previous, page.peer.id);
            }
        }
        let history = self.account.history();
        {
            let mut inner = session.lock();
            // A shell that exited between `find` and here: the page is told it ended, as its own page was.
            if let Some(reason) = inner.ended {
                let _ = page.peer.send_json(&ended_message(reason));
                return;
            }
            if let Some(other) = inner.peer.take() {
                if other.id != page.peer.id {
                    let _ = other.send_json(&json!({"type": "elsewhere"}));
                    other.close_with(1000);
                }
            }
            inner.peer = Some(Arc::clone(&page.peer));
            inner.detached_since = None;
            if inner.locked {
                let _ = page.peer.send_json(&json!({"type": "locked"}));
            } else {
                let attached = json!({"type": "attached", "session": session.key, "history": history});
                if page.peer.send_json(&attached).is_ok() {
                    let replay = Session::replay(&inner);
                    if !replay.is_empty() {
                        let _ = page.peer.send_binary(replay);
                    }
                }
            }
        }
        if let (Some(cols), Some(rows)) = size {
            session.resize(cols, rows);
        }
        page.session = Some(session);
    }

    fn detach(&self, session: &Session, peer_id: u64) {
        let mut inner = session.lock();
        if inner.peer.as_ref().is_some_and(|peer| peer.id == peer_id) {
            inner.peer = None;
            inner.detached_since = Some(Instant::now());
        }
    }

    fn leave(&self, page: &Page) {
        if let Some(session) = &page.session {
            self.detach(session, page.peer.id);
        }
        let mut state = self.lock();
        state.peers.retain(|peer| peer.id != page.peer.id);
        self.note_idle(&mut state);
    }

    fn find(&self, key: &str) -> Option<Arc<Session>> {
        // Keys are compared in full whatever they hold, so timing says nothing about a key.
        self.lock()
            .sessions
            .iter()
            .find(|session| constant_time_eq(session.key.as_bytes(), key.as_bytes()))
            .cloned()
    }

    /// Hang up a shell, and kill what is left of it after HANG_UP_GRACE.
    fn end(self: &Arc<Self>, session: &Arc<Session>, reason: Reason) {
        {
            let mut inner = session.lock();
            if inner.ending.is_some() {
                return;
            }
            inner.ending = Some(reason);
        }
        session.hang_up(libc::SIGHUP);
        let session = Arc::clone(session);
        let server = Arc::clone(self);
        std::thread::spawn(move || {
            std::thread::sleep(clock::seconds(HANG_UP_GRACE));
            if server.running(&session) {
                session.hang_up(libc::SIGKILL);
            }
        });
    }

    /// The shell exited: forget it, then tell its page why.
    fn shell_ended(&self, session: &Arc<Session>, code: i32) {
        // Whatever the shell left behind in its process group goes too.
        session.hang_up(libc::SIGHUP);
        // Forgotten before the page hears, so a page told its shell ended can't attach to it again.
        {
            let mut state = self.lock();
            state.sessions.retain(|other| !Arc::ptr_eq(other, session));
            log(&format!("a shell ended ({} running)", state.sessions.len()));
            self.note_idle(&mut state);
        }
        let peer = {
            let mut inner = session.lock();
            let reason = inner.ending.unwrap_or(Reason::Exit(code));
            inner.ended = Some(reason);
            let peer = inner.peer.take();
            if let Some(peer) = &peer {
                let _ = peer.send_json(&ended_message(reason));
            }
            peer
        };
        drop(peer);
    }

    fn running(&self, session: &Arc<Session>) -> bool {
        self.lock().sessions.iter().any(|other| Arc::ptr_eq(other, session))
    }

    fn note_idle(&self, state: &mut State) {
        let busy = !state.peers.is_empty() || !state.sessions.is_empty() || state.wait_until.is_some();
        if busy {
            state.idle_since = None;
        } else if state.idle_since.is_none() {
            state.idle_since = Some(Instant::now());
        }
    }

    /// Whole seconds left of the sign-in wait, 0 when there is none.
    fn wait_left(&self) -> u64 {
        let mut state = self.lock();
        match state.wait_until {
            Some(until) if until > Instant::now() => {
                let left = until.saturating_duration_since(Instant::now()).as_secs_f64();
                // In the printer's seconds, which the tests' time scale shortens.
                let unscaled = left / clock::seconds(1.0).as_secs_f64().max(f64::MIN_POSITIVE);
                unscaled.ceil() as u64
            }
            Some(_) => {
                state.wait_until = None;
                self.note_idle(&mut state);
                0
            }
            None => 0,
        }
    }

    fn ping(&self) {
        let peers = self.lock().peers.clone();
        for peer in peers {
            peer.ping();
        }
    }

    /// The timers. Returns whether the service has had nothing to do for EXIT_AFTER and should exit.
    fn tick(self: &Arc<Self>) -> bool {
        self.wait_left();
        let sessions = self.lock().sessions.clone();
        for session in &sessions {
            let (detached_too_long, lock_now) = {
                let inner = session.lock();
                let detached = inner
                    .detached_since
                    .is_some_and(|since| since.elapsed() >= clock::seconds(DETACHED_LIMIT));
                let idle = !inner.locked && inner.last_input.elapsed() >= clock::seconds(IDLE_LOCK);
                (detached && inner.ending.is_none(), idle)
            };
            if detached_too_long {
                log("a shell no page showed for 10 minutes was ended");
                self.end(session, Reason::Detached);
            } else if lock_now {
                let mut inner = session.lock();
                inner.locked = true;
                if let Some(peer) = &inner.peer {
                    let _ = peer.send_json(&json!({"type": "locked"}));
                }
                log("a shell locked after 30 minutes without typing");
            }
        }
        let mut state = self.lock();
        self.note_idle(&mut state);
        state
            .idle_since
            .is_some_and(|since| since.elapsed() >= clock::seconds(EXIT_AFTER))
    }

    /// The service is stopping: hang up every shell and give them a moment to go.
    fn stop(self: &Arc<Self>) {
        let sessions = self.lock().sessions.clone();
        for session in &sessions {
            self.end(session, Reason::Stopping);
        }
        let deadline = Instant::now() + clock::seconds(HANG_UP_GRACE);
        while !self.lock().sessions.is_empty() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(20));
        }
        for session in &self.lock().sessions {
            session.hang_up(libc::SIGKILL);
        }
    }
}

/// What a page is told when its shell ended.
fn ended_message(reason: Reason) -> Value {
    match reason {
        Reason::Exit(status) => json!({"type": "ended", "reason": "exit", "status": status}),
        Reason::End => json!({"type": "ended", "reason": "end"}),
        Reason::Detached | Reason::Stopping => json!({"type": "ended", "reason": "detached"}),
    }
}

/// A terminal size from a message: a whole number of columns or rows the terminal takes.
fn dimension(value: Option<&Value>) -> Option<u16> {
    value?
        .as_u64()
        .filter(|&count| count >= 1)
        .map(|count| count.min(1000) as u16)
}

/// Whether sudo takes `password` as this user's, read from its input, as Settings → Password checks it. `-k` ignores
/// any sudo ticket the service holds.
fn password_accepted(password: &str) -> bool {
    if password.is_empty() || password.len() > PASSWORD_MAX || password.chars().any(char::is_control) {
        return false;
    }
    let input = format!("{password}\n");
    command::run_in(
        Path::new("sudo"),
        &["-k", "-S", "-p", "", "-v"],
        None,
        Some(input.as_bytes()),
        CHECK_TIMEOUT,
    )
    .is_ok_and(|done| done.success())
}

/// 32 random bytes as hex.
fn new_key() -> String {
    let mut bytes = [0u8; 32];
    File::open("/dev/urandom")
        .and_then(|mut random| random.read_exact(&mut bytes))
        .expect("the kernel's random source is readable");
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |diff, (x, y)| diff | (x ^ y)) == 0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes_come_from_whole_numbers() {
        assert_eq!(dimension(Some(&json!(120))), Some(120));
        assert_eq!(dimension(Some(&json!(5000))), Some(1000));
        assert_eq!(dimension(Some(&json!(0))), None);
        assert_eq!(dimension(Some(&json!(1.5))), None);
        assert_eq!(dimension(Some(&json!("80"))), None);
        assert_eq!(dimension(None), None);
    }

    #[test]
    fn passwords_with_control_characters_are_never_checked() {
        assert!(!password_accepted(""));
        assert!(!password_accepted("a\nb"));
        assert!(!password_accepted(&"x".repeat(PASSWORD_MAX + 1)));
    }

    #[test]
    fn keys_are_64_hex_digits_and_differ() {
        let (a, b) = (new_key(), new_key());
        assert_eq!(a.len(), 64);
        assert!(a.bytes().all(|byte| byte.is_ascii_hexdigit()));
        assert_ne!(a, b);
        assert!(constant_time_eq(a.as_bytes(), a.as_bytes()));
        assert!(!constant_time_eq(a.as_bytes(), b.as_bytes()));
        assert!(!constant_time_eq(b"ab", b"abc"));
    }
}
