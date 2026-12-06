//! `vo-services remote-screen`: serves the QIDI touchscreen to the Printer screen card (vo-remote-screen.service).
//!
//! It listens on 127.0.0.1:7130 for one WebSocket route, `GET /ws`, which nginx proxies from `/vo-remote-screen/`
//! once Moonraker authorizes the client. A viewer gets a `hello` message with the screen's upright size and whether
//! it can press, or an `error` message saying why the screen is unavailable. The framebuffer is open and read only
//! while someone watches, and a JPEG is sent only when the screen changes. Touch messages are written to the
//! touchscreen's evdev node, which qidiclient reads as real presses. Each connection is a thread, with a second one
//! sending its frames; one more polls the screen while anyone watches.

mod framebuffer;
mod touch;
mod websocket;

use std::net::{Shutdown, TcpListener, TcpStream};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{paths, pyjson, signals::Stop};

use framebuffer::{Encoder, Framebuffer, Unavailable};
use touch::Touchscreen;
use websocket::{Connection, Ended, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG, OP_TEXT};

const LISTEN: &str = "127.0.0.1:7130";
const FRAMEBUFFER: &str = "/dev/fb0";
const POLL_INTERVAL: Duration = Duration::from_millis(100);
const MIN_FRAME_INTERVAL: Duration = Duration::from_millis(120);
/// Each poll compares every SAMPLE_STEP-th row, starting one row later each time.
const SAMPLE_STEP: usize = 8;
const MAX_VIEWERS: usize = 4;
const PING_INTERVAL: Duration = Duration::from_secs(15);
const HEADER_LIMIT: usize = 16384;
const HEADER_TIMEOUT: Duration = Duration::from_secs(10);
const MAX_MESSAGE: u64 = 4096;
/// A viewer that stops reading is dropped rather than holding its threads forever.
const WRITE_TIMEOUT: Duration = Duration::from_secs(60);
/// qidiclient reads queued touch events in batches and acts on the final state, so a press released in the same
/// batch is lost. Presses last at least MIN_PRESS and start at least MIN_GAP after the previous release.
const MIN_PRESS: Duration = Duration::from_millis(80);
const MIN_GAP: Duration = Duration::from_millis(50);
const USAGE: &str = "usage: vo-services remote-screen";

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
    let listener = match TcpListener::bind(LISTEN) {
        Ok(listener) => listener,
        Err(error) => {
            eprintln!("cannot listen on {LISTEN}: {error}");
            return 1;
        }
    };
    log(&format!("listening on {LISTEN}"));
    let server = Arc::new(Server::default());
    let accepting = Arc::clone(&server);
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let server = Arc::clone(&accepting);
            std::thread::spawn(move || server.handle(stream));
        }
    });
    while !stop.wait(Duration::from_secs(3600)) {}
    // Never leave the touchscreen pressed when the service stops.
    if let Some(touch) = server.lock().touch.clone() {
        let _ = touch.release(None);
    }
    0
}

#[derive(Default)]
struct Server {
    state: Mutex<State>,
    /// Wakes the capture thread when the last viewer leaves.
    changed: Condvar,
    next_id: AtomicU64,
}

#[derive(Default)]
struct State {
    viewers: Vec<Arc<Viewer>>,
    /// Connections between their checks and their hello, which count toward the limit.
    joining: usize,
    framebuffer: Option<Arc<Framebuffer>>,
    touch: Option<Arc<Touchscreen>>,
    touch_error: Option<String>,
    latest: Option<Arc<Vec<u8>>>,
    /// Changes each time the devices close, so a capture thread of an earlier session stops.
    session: u64,
    capturing: bool,
}

impl Server {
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
        {
            return websocket::reject(stream, 400, "Bad Request");
        }
        if !key.is_ascii() {
            return;
        }
        // Browsers always send Origin; refusing other origins keeps unrelated pages from driving the screen.
        let origin = request.header("origin");
        if !origin.is_empty() && websocket::split_url(origin).0.to_lowercase() != request.header("host").to_lowercase()
        {
            return websocket::reject(stream, 403, "Forbidden");
        }
        {
            let mut state = self.lock();
            if state.viewers.len() + state.joining >= MAX_VIEWERS {
                drop(state);
                return websocket::reject(stream, 503, "Service Unavailable");
            }
            state.joining += 1;
        }
        let accepted = format!(
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
             Sec-WebSocket-Accept: {}\r\n\r\n",
            websocket::accept_key(key)
        );
        let viewer = match (connection.stream.try_clone(), connection.stream.try_clone()) {
            (Ok(socket), Ok(writer)) => Arc::new(Viewer::new(
                self.next_id.fetch_add(1, Ordering::Relaxed),
                socket,
                writer,
            )),
            _ => {
                self.lock().joining -= 1;
                return;
            }
        };
        if viewer.write(accepted.as_bytes()).is_err() {
            self.lock().joining -= 1;
            return;
        }
        if !self.join(&viewer) {
            return;
        }
        let sender = {
            let viewer = Arc::clone(&viewer);
            std::thread::spawn(move || viewer.send_loop())
        };
        let ended = self.receive_loop(&viewer, &mut connection);
        if let Err(Ended::Io(error)) = &ended {
            if !matches!(
                error.kind(),
                std::io::ErrorKind::UnexpectedEof
                    | std::io::ErrorKind::ConnectionReset
                    | std::io::ErrorKind::ConnectionAborted
                    | std::io::ErrorKind::BrokenPipe
                    | std::io::ErrorKind::NotConnected
            ) {
                log(&format!("viewer error: {error}"));
            }
        }
        viewer.close();
        let _ = sender.join();
        self.leave(&viewer);
    }

    /// Open the devices if no one is watching yet, say hello, and add the viewer. False when the screen is
    /// unavailable, which the viewer has been told.
    fn join(self: &Arc<Self>, viewer: &Arc<Viewer>) -> bool {
        let mut state = self.lock();
        state.joining -= 1;
        if let Err(Unavailable(message)) = open_devices(&mut state) {
            drop(state);
            let _ = viewer.send_json(&json!({"type": "error", "message": message}));
            let _ = viewer.send(OP_CLOSE, &1011u16.to_be_bytes());
            return false;
        }
        let geometry = state
            .framebuffer
            .as_ref()
            .map(|framebuffer| framebuffer.geometry)
            .unwrap();
        let hello = json!({
            "type": "hello",
            "width": geometry.display_width,
            "height": geometry.display_height,
            "touch": state.touch.is_some(),
            "touch_error": state.touch_error,
        });
        // Written under the lock, so no frame reaches the viewer before it.
        if viewer.send_json(&hello).is_err() {
            if state.viewers.is_empty() {
                close_devices(&mut state);
            }
            return false;
        }
        state.viewers.push(Arc::clone(viewer));
        log(&format!("viewer connected ({} watching)", state.viewers.len()));
        if let Some(latest) = &state.latest {
            viewer.offer(Arc::clone(latest));
        }
        if !state.capturing {
            state.capturing = true;
            let session = state.session;
            let framebuffer = Arc::clone(state.framebuffer.as_ref().unwrap());
            let server = Arc::clone(self);
            std::thread::spawn(move || server.capture(session, framebuffer));
        }
        true
    }

    fn leave(&self, viewer: &Arc<Viewer>) {
        let mut state = self.lock();
        if let Some(touch) = &state.touch {
            let _ = touch.release(Some(viewer.id));
        }
        state.viewers.retain(|other| !Arc::ptr_eq(other, viewer));
        log(&format!("viewer disconnected ({} watching)", state.viewers.len()));
        if state.viewers.is_empty() {
            close_devices(&mut state);
            self.changed.notify_all();
        }
    }

    fn receive_loop(&self, viewer: &Viewer, connection: &mut Connection) -> Result<(), Ended> {
        connection.stream.set_read_timeout(None)?;
        loop {
            let (opcode, payload) = connection.read_message(MAX_MESSAGE)?;
            match opcode {
                OP_CLOSE => {
                    let _ = viewer.send(OP_CLOSE, &1000u16.to_be_bytes());
                    return Ok(());
                }
                OP_PING => viewer.send(OP_PONG, &payload)?,
                OP_TEXT => {
                    let text = std::str::from_utf8(&payload).map_err(|_| Ended::Protocol)?;
                    let message: Value = serde_json::from_str(text).map_err(|_| Ended::Protocol)?;
                    if message.get("type").and_then(Value::as_str) == Some("touch") {
                        self.touch(viewer, &message)?;
                    }
                }
                _ => {}
            }
        }
    }

    fn touch(&self, viewer: &Viewer, message: &Value) -> Result<(), Ended> {
        let (touch, geometry) = {
            let state = self.lock();
            match (&state.touch, &state.framebuffer) {
                (Some(touch), Some(framebuffer)) => (Arc::clone(touch), framebuffer.geometry),
                _ => return Ok(()),
            }
        };
        let action = message.get("action").and_then(Value::as_str);
        if action == Some("up") {
            let (owner, pressed_at, _) = touch.timing();
            if owner == Some(viewer.id) {
                if let Some(pressed_at) = pressed_at {
                    std::thread::sleep((pressed_at + MIN_PRESS).saturating_duration_since(Instant::now()));
                }
                touch.release(Some(viewer.id))?;
            }
            return Ok(());
        }
        let (Some(x), Some(y)) = (integer(message.get("x")), integer(message.get("y"))) else {
            return Ok(());
        };
        let (x, y) = geometry.framebuffer_point(x, y);
        match action {
            Some("down") => {
                if let (_, _, Some(released_at)) = touch.timing() {
                    std::thread::sleep((released_at + MIN_GAP).saturating_duration_since(Instant::now()));
                }
                touch.press(viewer.id, x, y)?;
            }
            Some("move") => touch.move_to(viewer.id, x, y)?,
            _ => {}
        }
        Ok(())
    }

    /// Poll the screen while this session's viewers watch, and offer each changed screen to them as a JPEG.
    fn capture(self: Arc<Self>, session: u64, framebuffer: Arc<Framebuffer>) {
        if let Err(Unavailable(message)) = self.capture_loop(session, &framebuffer) {
            // A capture failure ends every session; reconnecting opens the devices again.
            log(&format!("capture stopped: {message}"));
            let mut state = self.lock();
            if state.session == session {
                state.capturing = false;
                for viewer in &state.viewers {
                    viewer.close();
                }
            }
        }
    }

    fn capture_loop(&self, session: u64, framebuffer: &Framebuffer) -> Result<(), Unavailable> {
        let mut encoder = Encoder::new()?;
        let mut last: Option<Vec<u8>> = None;
        let mut current = Vec::with_capacity(framebuffer.frame_len());
        let mut start = 0;
        let mut phase = 0;
        let mut sent_at: Option<Instant> = None;
        while self.watching(session, Duration::ZERO) {
            let changed = last
                .as_ref()
                .is_none_or(|last| framebuffer.differs(start, last, phase, SAMPLE_STEP));
            phase = (phase + 1) % SAMPLE_STEP;
            if changed {
                if let Some(sent_at) = sent_at {
                    let delay = (sent_at + MIN_FRAME_INTERVAL).saturating_duration_since(Instant::now());
                    if !delay.is_zero() && !self.watching(session, delay) {
                        return Ok(());
                    }
                }
                start = framebuffer.capture(&mut current)?;
                if !last.as_ref().is_some_and(|last| framebuffer::same(last, &current)) {
                    let jpeg = Arc::new(encoder.encode(framebuffer, &current)?);
                    // The buffers trade places, so the next capture reuses the older one.
                    let older = last.replace(std::mem::take(&mut current));
                    current = older.unwrap_or_default();
                    sent_at = Some(Instant::now());
                    let mut state = self.lock();
                    if state.session != session {
                        return Ok(());
                    }
                    state.latest = Some(Arc::clone(&jpeg));
                    for viewer in &state.viewers {
                        viewer.offer(Arc::clone(&jpeg));
                    }
                }
            }
            if !self.watching(session, POLL_INTERVAL) {
                return Ok(());
            }
        }
        Ok(())
    }

    /// Wait up to `timeout`, and say whether the session still has viewers.
    fn watching(&self, session: u64, timeout: Duration) -> bool {
        let state = self.lock();
        let active = |state: &mut State| state.session == session && !state.viewers.is_empty();
        if timeout.is_zero() {
            let mut state = state;
            return active(&mut state);
        }
        let (mut state, _) = self
            .changed
            .wait_timeout_while(state, timeout, |state| active(state))
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        active(&mut state)
    }
}

fn open_devices(state: &mut State) -> Result<(), Unavailable> {
    if state.framebuffer.is_none() {
        state.framebuffer = Some(Arc::new(Framebuffer::open(&paths::host(FRAMEBUFFER))?));
    }
    if state.touch.is_none() {
        let geometry = state.framebuffer.as_ref().unwrap().geometry;
        match Touchscreen::open(geometry.width, geometry.height) {
            Ok(touch) => {
                state.touch = Some(Arc::new(touch));
                state.touch_error = None;
            }
            Err(Unavailable(message)) => state.touch_error = Some(message),
        }
    }
    Ok(())
}

fn close_devices(state: &mut State) {
    state.framebuffer = None;
    state.touch = None;
    state.latest = None;
    state.session += 1;
    state.capturing = false;
}

/// A JSON integer, as Python's isinstance(value, int) without bool takes it; floats such as 1.0 are not.
fn integer(value: Option<&Value>) -> Option<i64> {
    let number = value?.as_number()?;
    number.as_i64().or_else(|| number.as_u64().map(|_| i64::MAX))
}

/// One viewer's socket, written by its threads one frame at a time, and the newest screen it hasn't been sent.
struct Viewer {
    id: u64,
    /// The socket, apart from the writer's lock, so closing never waits on a blocked write.
    socket: TcpStream,
    writer: Mutex<TcpStream>,
    outbox: Mutex<Outbox>,
    ready: Condvar,
}

#[derive(Default)]
struct Outbox {
    frame: Option<Arc<Vec<u8>>>,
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
        }
    }

    fn write(&self, data: &[u8]) -> std::io::Result<()> {
        use std::io::Write;
        self.writer
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .write_all(data)
    }

    fn send(&self, opcode: u8, payload: &[u8]) -> std::io::Result<()> {
        self.write(&websocket::frame(opcode, payload))
    }

    fn send_json(&self, message: &Value) -> std::io::Result<()> {
        self.send(OP_TEXT, pyjson::dumps_compact(message).as_bytes())
    }

    /// A slow viewer skips to the newest frame instead of queueing old ones.
    fn offer(&self, frame: Arc<Vec<u8>>) {
        self.outbox
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .frame = Some(frame);
        self.ready.notify_one();
    }

    /// End the session: the sender stops and the receiver's read fails.
    fn close(&self) {
        self.outbox
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .closed = true;
        self.ready.notify_one();
        let _ = self.socket.shutdown(Shutdown::Both);
    }

    /// Send each offered frame, and a ping after PING_INTERVAL without one.
    fn send_loop(&self) {
        loop {
            let outbox = self.outbox.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
            let (mut outbox, _) = self
                .ready
                .wait_timeout_while(outbox, PING_INTERVAL, |outbox| outbox.frame.is_none() && !outbox.closed)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if outbox.closed {
                return;
            }
            let frame = outbox.frame.take();
            drop(outbox);
            let sent = match frame {
                Some(frame) => self.send(OP_BINARY, &frame),
                None => self.send(OP_PING, b""),
            };
            if sent.is_err() {
                self.close();
                return;
            }
        }
    }
}
