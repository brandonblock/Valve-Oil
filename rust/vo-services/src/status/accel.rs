//! `GET /live`: the toolhead accelerometer, live, for Valve Oil UI's Motion tab (the OpenSpec change
//! `tune-motion-live`).
//!
//! While at least one viewer is connected, vo-status binds `~/printer_data/comms/vo_accel.sock`, asks `vo_shaketune`
//! through Klipper's API socket to stream to it (`vo_shaketune/live`, a 5 s lease renewed every 2 s), and sends the
//! viewers spectra, traces, and peaks ([`stream`]) from the `VOA1` datagrams, a tenth of a second of samples at a time
//! (Valve Oil's Klipper sends 0.5 s batches). When the last viewer leaves it ends the lease and closes the socket. It
//! streams nothing while a print is printing or paused, and ends the stream when one starts. After 10 minutes with no
//! test, hold, or tap test, the stream pauses until a viewer sends `resume`.
//!
//! A viewer sends JSON: `{"tap": true}` runs a tap test ([`tap`]), `{"resume": true}` resumes a paused stream, and
//! `{"hold": {"axis": "x", "freq": 42.5}}` sets the frequency `VO_SHAKETUNE_HOLD` holds. The viewer that sent it owns
//! the hold: vo-status renews it every second while that viewer is connected, and stops it when the viewer sends
//! `{"hold": null}` or leaves. It gets text frames `{"type": "state"}`, `{"type": "peaks"}`, and `{"type": "tap"}`.
//!
//! A ping goes to each viewer every 3 s, and a viewer heard nothing from for 8 s, not even a pong, is dropped, so a
//! viewer whose network went away stops the stream within 10 s.
//!
//! The session asks Klipper over one connection to its API socket, made again when it fails. While a print runs, nothing
//! streams, and Klipper is asked every [`PRINTING_CHECK_SECONDS`] instead of every [`RENEW_SECONDS`]. A paused stream
//! keeps the shorter check, so a test started from elsewhere shows from its start.

mod stream;
mod tap;

use std::io::{self, Read, Write};
use std::net::{Shutdown, TcpStream};
use std::os::unix::net::{UnixDatagram, UnixStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{clock, pyjson};
use vo_http::websocket::{self, Connection, Ended, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG, OP_TEXT};
use vo_http::{Reply, Request};
use vo_moonraker::rpc::{self, Error};

use super::util::{host, log, record, text};
use stream::{Analyzer, Frame, Playout, Sample};
use tap::{Event, Tap};

pub const SOCKET: &str = "/home/qidi/printer_data/comms/vo_accel.sock";
const MAX_VIEWERS: usize = 4;
const MAX_MESSAGE: u64 = 4096;
/// How long Klipper has to answer.
const ANSWER: Duration = Duration::from_secs(2);
/// The lease Klipper is asked for, and how often it is renewed.
const LEASE: u64 = 5;
const RENEW_SECONDS: f64 = 2.;
/// How often Klipper is asked while a print runs: the print's end starts the stream again within this.
const PRINTING_CHECK_SECONDS: f64 = 10.;
const HOLD_RENEW_SECONDS: f64 = 1.;
/// A stream with no test, hold, or tap test pauses after this long.
const IDLE_SECONDS: f64 = 600.;
/// Pings, and how long a viewer may be silent. These are waits for an answer, so the tests don't shorten them.
const PING_INTERVAL: Duration = Duration::from_secs(3);
const SILENCE: Duration = Duration::from_secs(8);
/// A viewer's unsent frames, past which the oldest picture goes.
const OUTBOX: usize = 32;
/// The messages written at once: a tick's traces, spectrum, and peaks.
const WRITTEN: usize = 3;
/// The largest datagram taken: about 8 s of samples.
const DATAGRAM: usize = 256 * 1024;
/// The longest the socket thread waits for a datagram before it looks for a tap test or the session's end.
const RECEIVE_WAIT: Duration = Duration::from_millis(200);
/// The same while nothing streams.
const RECEIVE_WAIT_IDLE: Duration = Duration::from_secs(1);
const RECEIVE_BUFFER: libc::c_int = 1024 * 1024;

const PRINTING: &str = "A print is running or paused.";
const IDLE: &str = "Paused after 10 minutes without a test.";
const NO_KLIPPER: &str = "Klipper isn't running.";
const NOT_READY: &str = "Klipper isn't ready.";

fn hub() -> &'static Arc<Hub> {
    static HUB: OnceLock<Arc<Hub>> = OnceLock::new();
    HUB.get_or_init(|| Arc::new(Hub::default()))
}

/// Answer `GET /live`: refuse a fifth viewer, or take the WebSocket and serve it until it closes.
pub fn serve(request: Request) {
    let hub = hub();
    {
        let mut shared = hub.lock();
        if shared.viewers.len() + shared.joining >= MAX_VIEWERS {
            drop(shared);
            return request.respond(Reply::error(503, "Too many viewers."));
        }
        shared.joining += 1;
    }
    let Some(connection) = request.websocket() else {
        hub.lock().joining -= 1;
        return;
    };
    hub.viewer(connection);
}

/// The stream's state, as the viewers are told it.
#[derive(Clone, Debug, PartialEq)]
struct State {
    state: &'static str,
    reason: Option<String>,
}

impl State {
    fn new(state: &'static str, reason: Option<&str>) -> State {
        State {
            state,
            reason: reason.map(str::to_string),
        }
    }

    fn message(&self) -> Value {
        json!({"type": "state", "state": self.state, "reason": self.reason})
    }
}

/// The hold a viewer owns.
struct Hold {
    owner: u64,
    /// A target not yet passed to Klipper.
    target: Option<(String, f64)>,
    renewed: Option<Instant>,
    /// Whether Klipper has said the hold runs, so its ending can be told.
    seen_running: bool,
}

#[derive(Default)]
struct Shared {
    viewers: Vec<Arc<Viewer>>,
    joining: usize,
    /// Changes when the last viewer leaves, so the threads of that session stop.
    session: u64,
    state: Option<State>,
    /// Something for the Klipper thread to do at once.
    kick: bool,
    resume: bool,
    tap_requested: bool,
    tap_active: bool,
    hold: Option<Hold>,
    stop_hold: bool,
}

#[derive(Default)]
struct Hub {
    shared: Mutex<Shared>,
    changed: Condvar,
    next_id: AtomicU64,
    /// Held by a session's socket thread and its Klipper thread for their lives, so a new session's wait for the last
    /// one's to end.
    socket_thread: Mutex<()>,
    klipper_thread: Mutex<()>,
}

impl Hub {
    fn lock(&self) -> MutexGuard<'_, Shared> {
        self.shared.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn active(shared: &Shared, session: u64) -> bool {
        shared.session == session && !shared.viewers.is_empty()
    }

    fn viewer(self: &Arc<Self>, mut connection: Connection) {
        let _ = connection.stream.set_nodelay(true);
        let _ = connection.stream.set_write_timeout(Some(Duration::from_secs(10)));
        let (Ok(socket), Ok(writer)) = (connection.stream.try_clone(), connection.stream.try_clone()) else {
            self.lock().joining -= 1;
            return;
        };
        let viewer = Arc::new(Viewer::new(
            self.next_id.fetch_add(1, Ordering::Relaxed),
            socket,
            writer,
        ));
        {
            let mut shared = self.lock();
            shared.joining -= 1;
            if let Some(state) = &shared.state {
                viewer.send_json(&state.message());
            }
            shared.viewers.push(Arc::clone(&viewer));
            log(&format!("Live viewer connected ({} watching)", shared.viewers.len()));
            if shared.viewers.len() == 1 {
                let session = shared.session;
                shared.kick = true;
                let hub = Arc::clone(self);
                std::thread::spawn(move || hub.receive(session));
                let hub = Arc::clone(self);
                std::thread::spawn(move || hub.control(session));
            }
        }
        let sender = {
            let viewer = Arc::clone(&viewer);
            std::thread::spawn(move || viewer.send_loop())
        };
        let ended = self.read_loop(&viewer, &mut connection);
        if let Err(Ended::Io(error)) = &ended {
            if !matches!(
                error.kind(),
                io::ErrorKind::UnexpectedEof
                    | io::ErrorKind::ConnectionReset
                    | io::ErrorKind::ConnectionAborted
                    | io::ErrorKind::BrokenPipe
                    | io::ErrorKind::NotConnected
            ) {
                log(&format!("Live viewer error: {error}"));
            }
        }
        viewer.close();
        let _ = sender.join();
        self.leave(&viewer);
    }

    fn leave(&self, viewer: &Arc<Viewer>) {
        let mut shared = self.lock();
        shared.viewers.retain(|other| !Arc::ptr_eq(other, viewer));
        if shared.hold.as_ref().is_some_and(|hold| hold.owner == viewer.id) {
            shared.hold = None;
            shared.stop_hold = true;
            shared.kick = true;
        }
        log(&format!("Live viewer disconnected ({} watching)", shared.viewers.len()));
        if shared.viewers.is_empty() {
            shared.session += 1;
            shared.state = None;
            shared.tap_requested = false;
        }
        self.changed.notify_all();
    }

    fn read_loop(&self, viewer: &Viewer, connection: &mut Connection) -> Result<(), Ended> {
        connection.stream.set_read_timeout(None)?;
        loop {
            let (opcode, payload) = connection.read_message(MAX_MESSAGE)?;
            viewer.heard();
            match opcode {
                OP_CLOSE => {
                    let _ = viewer.write(&websocket::frame(OP_CLOSE, &1000u16.to_be_bytes()));
                    return Ok(());
                }
                OP_PING => viewer.send(&[(OP_PONG, Arc::new(payload))]),
                OP_TEXT => {
                    let message: Value = std::str::from_utf8(&payload)
                        .ok()
                        .and_then(|text| serde_json::from_str(text).ok())
                        .ok_or(Ended::Protocol)?;
                    self.command(viewer, &message);
                }
                _ => {}
            }
        }
    }

    /// A viewer's message. Anything else is ignored.
    fn command(&self, viewer: &Viewer, message: &Value) {
        let mut shared = self.lock();
        if message.get("tap") == Some(&Value::Bool(true)) {
            shared.tap_requested = true;
        }
        if message.get("resume") == Some(&Value::Bool(true)) {
            shared.resume = true;
            shared.kick = true;
        }
        match message.get("hold") {
            Some(Value::Null) => {
                if shared.hold.as_ref().is_some_and(|hold| hold.owner == viewer.id) {
                    shared.hold = None;
                    shared.stop_hold = true;
                    shared.kick = true;
                }
            }
            Some(Value::Object(hold)) => {
                let axis = hold.get("axis").and_then(Value::as_str).map(str::to_ascii_lowercase);
                let freq = hold.get("freq").and_then(Value::as_f64);
                if let (Some(axis), Some(freq)) = (axis, freq) {
                    if matches!(axis.as_str(), "x" | "y") && freq.is_finite() && freq > 0. {
                        let seen_running = shared
                            .hold
                            .as_ref()
                            .is_some_and(|hold| hold.owner == viewer.id && hold.seen_running);
                        shared.hold = Some(Hold {
                            owner: viewer.id,
                            target: Some((axis, freq)),
                            renewed: None,
                            seen_running,
                        });
                        shared.stop_hold = false;
                        shared.kick = true;
                    }
                }
            }
            _ => {}
        }
        self.changed.notify_all();
    }

    /// Send the viewers `messages`, which wake each sender once.
    fn broadcast(&self, session: u64, messages: &[Message]) {
        let shared = self.lock();
        if shared.session != session {
            return;
        }
        for viewer in &shared.viewers {
            viewer.send(messages);
        }
    }

    fn broadcast_json(&self, session: u64, message: &Value) {
        self.broadcast(session, &[text_message(message)]);
    }

    /// The session's socket: bound while it lasts, each datagram analyzed and its frames sent, and tap tests run.
    fn receive(self: Arc<Self>, session: u64) {
        let _one = self
            .socket_thread
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let path = host(SOCKET);
        let socket = loop {
            if !Hub::active(&self.lock(), session) {
                return;
            }
            match bind(&path) {
                Ok(socket) => break socket,
                Err(error) => {
                    log(&format!("Couldn't listen on {}: {error}", path.display()));
                    let shared = self.lock();
                    let _ = self.changed.wait_timeout(shared, Duration::from_secs(1));
                }
            }
        };
        let mut analyzer = Analyzer::default();
        let mut playout = Playout::default();
        let mut tap: Option<Tap> = None;
        let mut buffer = vec![0u8; DATAGRAM];
        let mut frames = Vec::new();
        // The datagram being read, kept to reuse its buffers.
        let mut incoming = stream::Batch {
            sequence: 0,
            frequency: f64::NAN,
            errors: 0,
            overflows: 0,
            phase: String::new(),
            samples: Vec::new(),
        };
        loop {
            let (requested, streaming) = {
                let mut shared = self.lock();
                if !Hub::active(&shared, session) {
                    break;
                }
                shared.tap_active = tap.is_some();
                let streaming = shared.state.as_ref().is_none_or(|state| state.state == "streaming");
                (std::mem::take(&mut shared.tap_requested), streaming)
            };
            if requested {
                tap = Some(Tap::new(Instant::now(), analyzer.rate()));
                self.broadcast_json(session, &json!({"type": "tap", "state": "armed"}));
                // The baseline comes from the last samples, so the test listens at once.
                let last = analyzer.recent().next_back().map_or(0., |sample| sample.time);
                let mut primed: Vec<Sample> = analyzer
                    .recent()
                    .rev()
                    .take_while(|sample| sample.time > last - tap::BASELINE_SECONDS)
                    .collect();
                primed.reverse();
                self.feed_tap(session, &mut tap, &primed);
            }
            if tap.as_ref().is_some_and(|tap| tap.expired(Instant::now())) {
                tap = None;
                self.broadcast_json(session, &json!({"type": "tap", "state": "none"}));
            }
            let longest = if streaming || requested || tap.is_some() {
                RECEIVE_WAIT
            } else {
                RECEIVE_WAIT_IDLE
            };
            let wait = playout.wait(Instant::now(), longest).max(Duration::from_millis(1));
            let _ = socket.set_read_timeout(Some(wait));
            if let Ok(count) = socket.recv(&mut buffer) {
                if stream::parse_into(&buffer[..count], &mut incoming) {
                    playout.add(&incoming, analyzer.rate(), Instant::now());
                }
            }
            for batch in playout.due(Instant::now()) {
                self.feed_tap(session, &mut tap, &batch.samples);
                analyzer.push(&batch, &mut frames);
                playout.recycle(batch);
            }
            if !frames.is_empty() {
                let messages: Vec<Message> = frames
                    .drain(..)
                    .map(|frame| match frame {
                        Frame::Binary(bytes) => (OP_BINARY, Arc::new(bytes)),
                        Frame::Text(message) => text_message(&message),
                    })
                    .collect();
                self.broadcast(session, &messages);
            }
        }
        drop(socket);
        let _ = std::fs::remove_file(&path);
        self.lock().tap_active = false;
    }

    /// Feed a tap test samples, and tell the viewers when it hears a knock and what it found.
    fn feed_tap(&self, session: u64, tap: &mut Option<Tap>, samples: &[Sample]) {
        let Some(test) = tap.as_mut() else {
            return;
        };
        for sample in samples {
            match test.feed(sample) {
                Some(Event::Recording) => self.broadcast_json(session, &json!({"type": "tap", "state": "recording"})),
                Some(Event::Done(peaks)) => {
                    let message = json!({"type": "tap", "state": "done", "peaks": stream::peaks_json(&peaks)});
                    self.broadcast_json(session, &message);
                    *tap = None;
                    return;
                }
                None => {}
            }
        }
    }

    /// The session's Klipper side: the lease, the print check, the idle pause, and the hold.
    fn control(self: Arc<Self>, session: u64) {
        let _one = self
            .klipper_thread
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let mut link = KlipperLink::default();
        let mut leased = false;
        let mut paused = false;
        let mut activity = Instant::now();
        let mut checked: Option<Instant> = None;
        // How long until the next check: shorter while the stream runs, when the lease needs renewing.
        let mut every = clock::seconds(RENEW_SECONDS);
        // Klipper's answers missed in a row. One is ridden over, since the lease outlasts a missed renewal.
        let mut missed = 0u32;
        loop {
            let (active, resume, stop_hold, hold) = {
                let shared = self.lock();
                // A hold is renewed every HOLD_RENEW_SECONDS; otherwise nothing is due before the next check.
                let wait = if shared.hold.is_some() {
                    clock::seconds(HOLD_RENEW_SECONDS) / 2
                } else {
                    checked
                        .map_or(Duration::ZERO, |checked| every.saturating_sub(checked.elapsed()))
                        .clamp(Duration::from_millis(1), clock::seconds(PRINTING_CHECK_SECONDS))
                };
                let (mut shared, _) = self
                    .changed
                    .wait_timeout_while(shared, wait, |shared| Hub::active(shared, session) && !shared.kick)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                shared.kick = false;
                let active = Hub::active(&shared, session);
                let resume = std::mem::take(&mut shared.resume);
                let stop_hold = std::mem::take(&mut shared.stop_hold);
                let hold = shared.hold.as_mut().and_then(|hold| {
                    let due = hold.target.is_some()
                        || hold
                            .renewed
                            .is_none_or(|renewed| renewed.elapsed() >= clock::seconds(HOLD_RENEW_SECONDS));
                    due.then(|| {
                        hold.renewed = Some(Instant::now());
                        (hold.owner, hold.target.take())
                    })
                });
                (active, resume, stop_hold, hold)
            };
            if stop_hold {
                let _ = link.request("vo_shaketune/hold", json!({"stop": true}));
            }
            if let Some((owner, target)) = hold {
                let params = match target {
                    Some((axis, freq)) => json!({"axis": axis, "freq": freq}),
                    None => json!({"renew": true}),
                };
                let running = link
                    .request("vo_shaketune/hold", params)
                    .ok()
                    .and_then(|answer| answer.get("running").and_then(Value::as_bool));
                let mut shared = self.lock();
                if let Some(hold) = shared.hold.as_mut().filter(|hold| hold.owner == owner) {
                    match running {
                        Some(true) => hold.seen_running = true,
                        // The hold ended on its own: nothing more to renew.
                        Some(false) if hold.seen_running => shared.hold = None,
                        _ => {}
                    }
                }
            }
            if !active {
                break;
            }
            if resume {
                paused = false;
                activity = Instant::now();
            }
            if !resume && checked.is_some_and(|checked| checked.elapsed() < every) {
                continue;
            }
            checked = Some(Instant::now());
            let Some(state) = self.check(&mut link, &mut leased, &mut paused, &mut activity, &mut missed) else {
                continue;
            };
            every = clock::seconds(if state.state == "printing" {
                PRINTING_CHECK_SECONDS
            } else {
                RENEW_SECONDS
            });
            let mut shared = self.lock();
            if shared.session == session && shared.state.as_ref() != Some(&state) {
                for viewer in &shared.viewers {
                    viewer.send_json(&state.message());
                }
                shared.state = Some(state);
            }
        }
        if leased {
            let _ = link.request("vo_shaketune/live", json!({"lease": 0}));
        }
    }

    /// Read the printer, and renew the lease or end it: the state the viewers are told.
    /// The stream's state, or None to keep the last one when Klipper missed one answer: a busy moment in Klipper
    /// shouldn't flash "Klipper isn't running" while the lease still holds.
    fn check(
        &self,
        link: &mut KlipperLink,
        leased: &mut bool,
        paused: &mut bool,
        activity: &mut Instant,
        missed: &mut u32,
    ) -> Option<State> {
        let state = self.check_once(link, leased, paused, activity);
        match state {
            Err(_) if *missed == 0 && *leased => {
                *missed += 1;
                None
            }
            Err(state) => {
                *missed += 1;
                *leased = false;
                Some(state)
            }
            Ok(state) => {
                *missed = 0;
                Some(state)
            }
        }
    }

    /// One check: Err for Klipper not answering at all.
    fn check_once(
        &self,
        link: &mut KlipperLink,
        leased: &mut bool,
        paused: &mut bool,
        activity: &mut Instant,
    ) -> Result<State, State> {
        let end = |link: &mut KlipperLink, leased: &mut bool| {
            if std::mem::take(leased) {
                let _ = link.request("vo_shaketune/live", json!({"lease": 0}));
            }
        };
        let objects =
            json!({"objects": {"print_stats": ["state"], "webhooks": ["state"], "vo_shaketune": ["phase", "hold"]}});
        let answer = match link.request("objects/query", objects) {
            Ok(answer) => answer,
            Err(Error::Rpc(_)) => {
                end(link, leased);
                return Ok(State::new("unavailable", Some(NOT_READY)));
            }
            Err(_) => return Err(State::new("unavailable", Some(NO_KLIPPER))),
        };
        let status = record(answer.get("status"));
        if text(record(status.get("webhooks")).get("state")).as_deref() != Some("ready") {
            end(link, leased);
            return Ok(State::new("unavailable", Some(NOT_READY)));
        }
        let print = text(record(status.get("print_stats")).get("state"));
        if matches!(print.as_deref(), Some("printing" | "paused")) {
            end(link, leased);
            return Ok(State::new("printing", Some(PRINTING)));
        }
        let shaketune = record(status.get("vo_shaketune"));
        let testing = text(shaketune.get("phase")).is_some_and(|phase| !phase.is_empty());
        let holding = !matches!(shaketune.get("hold"), None | Some(Value::Null));
        let busy = {
            let shared = self.lock();
            testing || holding || shared.hold.is_some() || shared.tap_active || shared.tap_requested
        };
        if busy {
            *activity = Instant::now();
            *paused = false;
        }
        if !*paused && activity.elapsed() >= clock::seconds(IDLE_SECONDS) {
            *paused = true;
        }
        if *paused {
            end(link, leased);
            return Ok(State::new("idle", Some(IDLE)));
        }
        match link.request("vo_shaketune/live", json!({"lease": LEASE})) {
            Ok(_) => {
                *leased = true;
                Ok(State::new("streaming", None))
            }
            Err(Error::Rpc(error)) => {
                *leased = false;
                Ok(State::new("unavailable", Some(&error.message)))
            }
            Err(_) => Err(State::new("unavailable", Some(NO_KLIPPER))),
        }
    }
}

/// The session's connection to Klipper's API socket, kept between requests and made again when one fails.
#[derive(Default)]
struct KlipperLink {
    stream: Option<UnixStream>,
    /// What was read past the last answer.
    buffer: Vec<u8>,
    next_id: u64,
}

impl KlipperLink {
    /// Ask Klipper, as `rpc::request_once` does, on the kept connection. A kept connection Klipper closed since, as a
    /// restart does, fails at once, and the request goes once more on a new one.
    fn request(&mut self, method: &str, params: Value) -> Result<Value, Error> {
        let kept = self.stream.is_some();
        match self.send(method, &params) {
            Err(Error::Closed | Error::Io(_)) if kept => self.send(method, &params),
            answer => answer,
        }
    }

    fn send(&mut self, method: &str, params: &Value) -> Result<Value, Error> {
        let answer = self.exchange(method, params);
        if !matches!(answer, Ok(_) | Err(Error::Rpc(_))) {
            // What the connection holds now isn't known: the next request makes a new one.
            self.stream = None;
        }
        answer
    }

    fn exchange(&mut self, method: &str, params: &Value) -> Result<Value, Error> {
        let deadline = Instant::now() + ANSWER;
        if self.stream.is_none() {
            let stream = UnixStream::connect(host(vo_moonraker::KLIPPER_SOCKET))?;
            stream.set_write_timeout(Some(ANSWER))?;
            self.stream = Some(stream);
            self.buffer.clear();
        }
        let stream = self.stream.as_mut().unwrap();
        self.next_id += 1;
        let id = json!(self.next_id);
        let mut request = pyjson::dumps(&json!({"id": id, "method": method, "params": params})).into_bytes();
        request.push(0x03);
        stream.write_all(&request)?;
        let mut chunk = [0u8; 16384];
        loop {
            while let Some(end) = self.buffer.iter().position(|byte| *byte == 0x03) {
                let raw: Vec<u8> = self.buffer.drain(..=end).collect();
                let message: Value = serde_json::from_slice(&raw[..raw.len() - 1])
                    .map_err(|error| Error::Io(io::Error::new(io::ErrorKind::InvalidData, error)))?;
                if message.get("id") != Some(&id) {
                    continue;
                }
                if let Some(error) = message.get("error") {
                    return Err(Error::Rpc(rpc::RpcError::new(
                        error.get("code").and_then(Value::as_i64).unwrap_or(0),
                        error.get("message").and_then(Value::as_str).unwrap_or(""),
                    )));
                }
                return Ok(message.get("result").cloned().unwrap_or(Value::Null));
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Err(Error::Timeout);
            }
            stream.set_read_timeout(Some(left))?;
            match stream.read(&mut chunk) {
                Ok(0) => return Err(Error::Closed),
                Ok(count) => self.buffer.extend_from_slice(&chunk[..count]),
                Err(error) if matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut) => {
                    return Err(Error::Timeout)
                }
                Err(error) => return Err(Error::Io(error)),
            }
        }
    }
}

/// The datagram socket at `path`, in place of any left behind, with room for a few seconds of batches.
fn bind(path: &PathBuf) -> io::Result<UnixDatagram> {
    let _ = std::fs::remove_file(path);
    let socket = UnixDatagram::bind(path)?;
    socket.set_read_timeout(Some(RECEIVE_WAIT))?;
    use std::os::fd::AsRawFd;
    // SAFETY: setsockopt reads an int of the size given from a live local.
    unsafe {
        libc::setsockopt(
            socket.as_raw_fd(),
            libc::SOL_SOCKET,
            libc::SO_RCVBUF,
            (&RECEIVE_BUFFER as *const libc::c_int).cast(),
            std::mem::size_of::<libc::c_int>() as libc::socklen_t,
        );
    }
    Ok(socket)
}

/// One viewer: its socket, the frames waiting for it, and when it was last heard from.
struct Viewer {
    id: u64,
    /// The socket, apart from the writer's lock, so closing never waits on a blocked write.
    socket: TcpStream,
    writer: Mutex<TcpStream>,
    outbox: Mutex<Outbox>,
    ready: Condvar,
    heard: Mutex<Instant>,
}

/// A WebSocket message: its opcode and payload.
type Message = (u8, Arc<Vec<u8>>);

fn text_message(message: &Value) -> Message {
    (OP_TEXT, Arc::new(pyjson::dumps_compact(message).into_bytes()))
}

#[derive(Default)]
struct Outbox {
    messages: std::collections::VecDeque<Message>,
    closed: bool,
}

impl Viewer {
    fn new(id: u64, socket: TcpStream, writer: TcpStream) -> Viewer {
        Viewer {
            id,
            socket,
            writer: Mutex::new(writer),
            outbox: Mutex::new(Outbox::default()),
            ready: Condvar::new(),
            heard: Mutex::new(Instant::now()),
        }
    }

    fn outbox(&self) -> MutexGuard<'_, Outbox> {
        self.outbox.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn heard(&self) {
        *self.heard.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = Instant::now();
    }

    /// Queue messages. A viewer that falls behind loses its oldest pictures, never a text message.
    fn send(&self, messages: &[Message]) {
        let mut outbox = self.outbox();
        for message in messages {
            if outbox.messages.len() >= OUTBOX {
                if let Some(index) = outbox.messages.iter().position(|(opcode, _)| *opcode == OP_BINARY) {
                    outbox.messages.remove(index);
                }
            }
            outbox.messages.push_back(message.clone());
        }
        drop(outbox);
        self.ready.notify_one();
    }

    fn send_json(&self, message: &Value) {
        self.send(&[text_message(message)]);
    }

    /// End the session: the sender stops and the reader's read fails.
    fn close(&self) {
        self.outbox().closed = true;
        self.ready.notify_one();
        let _ = self.socket.shutdown(Shutdown::Both);
    }

    /// Send what is queued, a ping every PING_INTERVAL, and drop a viewer silent for SILENCE.
    fn send_loop(&self) {
        let mut pinged = Instant::now();
        // One buffer for every frame written, which musl's allocator would otherwise map and unmap each time.
        let mut buffer = Vec::new();
        let mut messages: Vec<Message> = Vec::with_capacity(WRITTEN);
        loop {
            let outbox = self.outbox();
            let wait = PING_INTERVAL
                .saturating_sub(pinged.elapsed())
                .min(Duration::from_secs(1));
            let (mut outbox, _) = self
                .ready
                .wait_timeout_while(outbox, wait, |outbox| outbox.messages.is_empty() && !outbox.closed)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if outbox.closed {
                return;
            }
            let count = outbox.messages.len().min(WRITTEN);
            messages.extend(outbox.messages.drain(..count));
            drop(outbox);
            let heard = *self.heard.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
            if heard.elapsed() >= SILENCE {
                self.close();
                return;
            }
            buffer.clear();
            if pinged.elapsed() >= PING_INTERVAL {
                pinged = Instant::now();
                websocket::frame_into(&mut buffer, OP_PING, &[]);
            }
            for (opcode, payload) in messages.drain(..) {
                websocket::frame_into(&mut buffer, opcode, &payload);
            }
            if !buffer.is_empty() && self.write(&buffer).is_err() {
                self.close();
                return;
            }
        }
    }

    fn write(&self, frames: &[u8]) -> io::Result<()> {
        self.writer
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .write_all(frames)
    }
}
