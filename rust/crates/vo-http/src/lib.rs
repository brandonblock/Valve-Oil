//! A small synchronous HTTP server for Valve Oil's services, standing in for Python's `ThreadingHTTPServer`: each
//! request runs on a thread of its own while it lasts.
//!
//! ```no_run
//! use serde_json::json;
//! use vo_http::{Reply, Request, Server};
//! let server = Server::bind("127.0.0.1:7133").unwrap();
//! server.serve_replies(|request: &mut Request| match (request.method(), request.path()) {
//!     ("GET", "/api/status") => Reply::json(200, &json!({"ok": true})),
//!     _ => Reply::error(404, "Not found."),
//! });
//! ```

mod action;
pub mod websocket;

pub use action::{ActionCheck, HttpError};

use std::io::{self, Cursor, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream, ToSocketAddrs};
use std::os::fd::{FromRawFd, OwnedFd, RawFd};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::thread;

use serde_json::{json, Value};
use vo_common::pyjson;

/// A listening server.
pub struct Server {
    inner: Arc<tiny_http::Server>,
}

impl Server {
    /// Listen on `address`, such as `127.0.0.1:7133`.
    pub fn bind<A: ToSocketAddrs>(address: A) -> io::Result<Server> {
        let address = address
            .to_socket_addrs()?
            .next()
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "no address to listen on"))?;
        let server = tiny_http::Server::http(address).map_err(io::Error::other)?;
        Ok(Server {
            inner: Arc::new(server),
        })
    }

    /// Serve a socket that listens already, such as one systemd holds ([`vo_common::listen`]).
    pub fn listening(listener: TcpListener) -> io::Result<Server> {
        let server = tiny_http::Server::from_listener(listener, None).map_err(io::Error::other)?;
        Ok(Server {
            inner: Arc::new(server),
        })
    }

    /// The port it listens on.
    pub fn port(&self) -> u16 {
        self.inner
            .server_addr()
            .to_ip()
            .map(|address| address.port())
            .unwrap_or(0)
    }

    /// Hand each request to `handler` on a thread no other request has meanwhile, until the process ends. The handler
    /// answers it with [`Request::respond`] or takes the connection with [`Request::upgrade`].
    pub fn serve<H>(&self, handler: H)
    where
        H: Fn(Request) + Send + Sync + 'static,
    {
        let workers = Arc::new(Workers {
            server: Arc::clone(&self.inner),
            port: self.port(),
            handler,
            waiting: AtomicUsize::new(0),
        });
        workers.run(true);
    }

    /// Answer each request with the [`Reply`] `handler` returns.
    pub fn serve_replies<H>(&self, handler: H)
    where
        H: Fn(&mut Request) -> Reply + Send + Sync + 'static,
    {
        self.serve(move |mut request| {
            let reply = handler(&mut request);
            request.respond(reply);
        });
    }
}

/// The threads that take requests and answer them. One always waits for the next request, and one more is kept waiting,
/// so requests that come one at a time start no thread.
struct Workers<H> {
    server: Arc<tiny_http::Server>,
    port: u16,
    handler: H,
    waiting: AtomicUsize,
}

impl<H> Workers<H>
where
    H: Fn(Request) + Send + Sync + 'static,
{
    /// Take and answer requests until the server fails, or, unless this thread `stays`, until two others wait.
    fn run(self: Arc<Self>, stays: bool) {
        loop {
            self.waiting.fetch_add(1, Ordering::SeqCst);
            let request = self.server.recv();
            let last = self.waiting.fetch_sub(1, Ordering::SeqCst) == 1;
            let Ok(request) = request else {
                // Only one thread is told, so tell the next.
                self.server.unblock();
                return;
            };
            if last {
                let workers = Arc::clone(&self);
                thread::spawn(move || workers.run(false));
            }
            (self.handler)(Request {
                inner: request,
                port: self.port,
            });
            if !stays && self.waiting.load(Ordering::SeqCst) >= 2 {
                return;
            }
        }
    }
}

/// One request.
pub struct Request {
    inner: tiny_http::Request,
    /// The port the server listens on.
    port: u16,
}

impl Request {
    pub fn method(&self) -> &str {
        self.inner.method().as_str()
    }

    /// The request target as sent, query included.
    pub fn url(&self) -> &str {
        self.inner.url()
    }

    /// The path, without the query.
    pub fn path(&self) -> &str {
        self.url().split('?').next().unwrap_or("")
    }

    /// The query string, without the `?`.
    pub fn query(&self) -> Option<&str> {
        self.url().split_once('?').map(|(_, query)| query)
    }

    /// The first value of header `name`, matched without regard to case, as Python's `headers.get` returns it.
    pub fn header(&self, name: &str) -> Option<&str> {
        self.inner
            .headers()
            .iter()
            .find(|header| header.field.as_str().as_str().eq_ignore_ascii_case(name))
            .map(|header| header.value.as_str())
    }

    /// Up to `limit` bytes of the body.
    pub fn body(&mut self, limit: usize) -> io::Result<Vec<u8>> {
        let mut bytes = Vec::new();
        self.inner.as_reader().take(limit as u64).read_to_end(&mut bytes)?;
        Ok(bytes)
    }

    /// Send `reply`. A client that went away is not an error worth reporting.
    pub fn respond(self, reply: Reply) {
        let _ = self.inner.respond(reply.into_response());
    }

    /// Answer with `reply` (normally `101 Switching Protocols`) and take the connection, as a WebSocket does.
    pub fn upgrade(self, protocol: &str, reply: Reply) -> Box<dyn ReadWrite + Send> {
        Box::new(Upgraded(self.inner.upgrade(protocol, reply.into_response())))
    }

    /// Take the request as a WebSocket. A GET handshake from the same origin ([`websocket::same_origin`]) is answered
    /// `101 Switching Protocols` and its connection returned. Any other is answered 400, or 403 for another origin,
    /// and None returned.
    ///
    /// tiny_http hands over an upgraded connection as one stream that a thread can't read while another writes, and
    /// without read timeouts. The connection returned reads and writes the socket through another descriptor of it,
    /// found by its addresses, while the server's stream is kept unused until the connection drops.
    pub fn websocket(self) -> Option<websocket::Connection> {
        let header = |name| self.header(name).unwrap_or("");
        let key = header("Sec-WebSocket-Key").to_string();
        if self.method() != "GET"
            || !websocket::is_handshake(
                header("Upgrade"),
                header("Connection"),
                header("Sec-WebSocket-Version"),
                &key,
            )
        {
            self.respond(Reply::empty(400).header("Connection", "close"));
            return None;
        }
        if !websocket::same_origin(header("Origin"), header("Host")) {
            self.respond(Reply::empty(403).header("Connection", "close"));
            return None;
        }
        let peer = *self.inner.remote_addr()?;
        let port = self.port;
        let accept = websocket::accept_key(&key);
        let reply = Reply::empty(101).header("Sec-WebSocket-Accept", &accept);
        let server = self.upgrade("websocket", reply);
        let stream = socket_of(port, peer)?;
        Some(websocket::Connection::taken(stream, server))
    }
}

/// A descriptor of this process's TCP connection from `peer` to local `port`, as a stream of its own.
fn socket_of(port: u16, peer: SocketAddr) -> Option<TcpStream> {
    let descriptors: Vec<RawFd> = match std::fs::read_dir("/dev/fd") {
        Ok(entries) => entries
            .flatten()
            .filter_map(|entry| entry.file_name().to_str()?.parse().ok())
            .collect(),
        Err(_) => (0..1024).collect(),
    };
    descriptors.into_iter().find_map(|descriptor| {
        // A copy, which stays the socket it was even if the original closes meanwhile.
        // SAFETY: F_DUPFD_CLOEXEC only reads `descriptor`, which may be any number, and returns a new one or -1.
        let copy = unsafe { libc::fcntl(descriptor, libc::F_DUPFD_CLOEXEC, 0) };
        if copy < 0 {
            return None;
        }
        // SAFETY: `copy` is a descriptor this process just opened and nothing else owns.
        let stream = TcpStream::from(unsafe { OwnedFd::from_raw_fd(copy) });
        let local = stream.local_addr().ok()?;
        (local.port() == port && stream.peer_addr().ok()? == peer).then_some(stream)
    })
}

/// A connection taken from the server.
pub trait ReadWrite: Read + Write {}
impl<T: Read + Write> ReadWrite for T {}

struct Upgraded(Box<dyn tiny_http::ReadWrite + Send>);

impl Read for Upgraded {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        self.0.read(buffer)
    }
}

impl Write for Upgraded {
    fn write(&mut self, buffer: &[u8]) -> io::Result<usize> {
        self.0.write(buffer)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.0.flush()
    }
}

/// An answer.
pub struct Reply {
    status: u16,
    headers: Vec<(String, String)>,
    body: Box<dyn Read + Send>,
    length: Option<usize>,
}

impl Reply {
    /// `body` with `content_type`.
    pub fn bytes(status: u16, content_type: &str, body: Vec<u8>) -> Reply {
        let length = body.len();
        Reply {
            status,
            headers: vec![("Content-Type".into(), content_type.into())],
            body: Box::new(Cursor::new(body)),
            length: Some(length),
        }
    }

    /// `value` as Python's `json.dumps` writes it, with `Cache-Control: no-store`, as every Valve Oil service answers.
    pub fn json(status: u16, value: &Value) -> Reply {
        Reply::bytes(status, "application/json", pyjson::dumps(value).into_bytes()).header("Cache-Control", "no-store")
    }

    /// `{"error": message}`.
    pub fn error(status: u16, message: &str) -> Reply {
        Reply::json(status, &json!({ "error": message }))
    }

    /// `length` bytes read from `body` as it is sent, such as a file.
    pub fn stream(status: u16, content_type: &str, body: Box<dyn Read + Send>, length: usize) -> Reply {
        Reply {
            status,
            headers: vec![("Content-Type".into(), content_type.into())],
            body,
            length: Some(length),
        }
    }

    /// A reply with no body, such as `101 Switching Protocols`.
    pub fn empty(status: u16) -> Reply {
        Reply {
            status,
            headers: Vec::new(),
            body: Box::new(io::empty()),
            length: None,
        }
    }

    /// Add a header.
    pub fn header(mut self, name: &str, value: &str) -> Reply {
        self.headers.push((name.into(), value.into()));
        self
    }

    pub fn status(&self) -> u16 {
        self.status
    }

    fn into_response(self) -> tiny_http::Response<Box<dyn Read + Send>> {
        let headers = self
            .headers
            .iter()
            .filter_map(|(name, value)| tiny_http::Header::from_bytes(name.as_bytes(), value.as_bytes()).ok())
            .collect();
        // A known length is always sent as Content-Length, as Python's services sent it, where tiny_http would switch
        // a body over 32 KB to chunked encoding.
        tiny_http::Response::new(
            tiny_http::StatusCode(self.status),
            headers,
            self.body,
            self.length,
            None,
        )
        .with_chunked_threshold(usize::MAX)
    }
}

impl From<HttpError> for Reply {
    fn from(error: HttpError) -> Reply {
        Reply::error(error.status, &error.message)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpStream;

    pub(crate) fn exchange(port: u16, request: &str) -> String {
        let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
        stream.write_all(request.as_bytes()).unwrap();
        let mut answer = String::new();
        stream.read_to_string(&mut answer).unwrap();
        answer
    }

    pub(crate) fn start<H>(handler: H) -> u16
    where
        H: Fn(&mut Request) -> Reply + Send + Sync + 'static,
    {
        let server = Server::bind("127.0.0.1:0").unwrap();
        let port = server.port();
        thread::spawn(move || server.serve_replies(handler));
        port
    }

    #[test]
    fn json_answers_carry_pythons_bytes_and_headers() {
        let port = start(|request| {
            assert_eq!(request.path(), "/api/status");
            assert_eq!(request.query(), Some("x=1"));
            Reply::json(200, &json!({"state": "idle", "n": 1}))
        });
        let answer = exchange(port, "GET /api/status?x=1 HTTP/1.0\r\nHost: localhost\r\n\r\n");
        assert!(answer.starts_with("HTTP/1.0 200"), "{answer}");
        let lower = answer.to_ascii_lowercase();
        assert!(lower.contains("content-type: application/json\r\n"), "{answer}");
        assert!(lower.contains("cache-control: no-store\r\n"), "{answer}");
        assert!(lower.contains("content-length: 25\r\n"), "{answer}");
        assert!(answer.ends_with("\r\n\r\n{\"state\": \"idle\", \"n\": 1}"), "{answer}");
    }

    #[test]
    fn a_large_body_keeps_its_length() {
        let port = start(|_| Reply::bytes(200, "application/zip", vec![b'z'; 100_000]));
        let answer = exchange(port, "GET /x HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
        let lower = answer.to_ascii_lowercase();
        assert!(lower.contains("content-length: 100000\r\n"), "{}", &answer[..200]);
        assert!(!lower.contains("transfer-encoding"));
    }

    #[test]
    fn each_request_runs_on_its_own_thread() {
        let (sender, receiver) = std::sync::mpsc::channel::<()>();
        let receiver = std::sync::Mutex::new(receiver);
        let port = start(move |request| {
            if request.path() == "/slow" {
                // Answers only once the fast request has been answered.
                receiver.lock().unwrap().recv().unwrap();
            }
            Reply::json(200, &json!({}))
        });
        let slow = thread::spawn(move || exchange(port, "GET /slow HTTP/1.0\r\n\r\n"));
        assert!(exchange(port, "GET /fast HTTP/1.0\r\n\r\n").starts_with("HTTP/1.0 200"));
        sender.send(()).unwrap();
        assert!(slow.join().unwrap().starts_with("HTTP/1.0 200"));
    }

    fn handshake(origin: &str) -> String {
        format!(
            "GET /live HTTP/1.1\r\nHost: printer.local\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
             Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nOrigin: {origin}\r\n\r\n"
        )
    }

    #[test]
    fn a_websocket_is_read_on_one_thread_while_another_writes() {
        let server = Server::bind("127.0.0.1:0").unwrap();
        let port = server.port();
        thread::spawn(move || {
            server.serve(|request| {
                let Some(mut connection) = request.websocket() else {
                    return;
                };
                // The writer sends while the reader waits, then echoes what it read.
                let mut writer = connection.stream.try_clone().unwrap();
                let sending = thread::spawn(move || {
                    writer
                        .write_all(&websocket::frame(websocket::OP_TEXT, b"first"))
                        .unwrap();
                    writer
                });
                let (opcode, payload) = connection.read_message(100).unwrap();
                let mut writer = sending.join().unwrap();
                writer.write_all(&websocket::frame(opcode, &payload)).unwrap();
            })
        });
        assert!(exchange(port, &handshake("http://elsewhere")).starts_with("HTTP/1.1 403"));
        let refused = exchange(
            port,
            "GET /live HTTP/1.1\r\nHost: printer.local\r\nConnection: close\r\n\r\n",
        );
        assert!(refused.starts_with("HTTP/1.1 400"), "{refused}");
        let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
        stream.write_all(handshake("http://printer.local").as_bytes()).unwrap();
        let mut answer = Vec::new();
        let mut byte = [0u8; 1];
        while !answer.ends_with(b"\r\n\r\n") {
            stream.read_exact(&mut byte).unwrap();
            answer.push(byte[0]);
        }
        let head = String::from_utf8(answer).unwrap().to_ascii_lowercase();
        assert!(head.starts_with("http/1.1 101"), "{head}");
        assert!(
            head.contains("sec-websocket-accept: s3pplmbitxaq9kygzzhzrbk+xoo=\r\n"),
            "{head}"
        );
        assert!(head.contains("upgrade: websocket\r\n"), "{head}");
        let mut first = [0u8; 7];
        stream.read_exact(&mut first).unwrap();
        assert_eq!(&first, b"\x81\x05first");
        // A masked "hi" comes back unmasked.
        stream.write_all(&[0x81, 0x82, 1, 2, 3, 4, b'h' ^ 1, b'i' ^ 2]).unwrap();
        let mut echo = [0u8; 4];
        stream.read_exact(&mut echo).unwrap();
        assert_eq!(&echo, b"\x81\x02hi");
    }
}
