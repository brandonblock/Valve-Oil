//! A small synchronous HTTP server for Valve Oil's services, standing in for Python's `ThreadingHTTPServer`: each
//! request runs on a thread of its own.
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

pub use action::{ActionCheck, HttpError};

use std::io::{self, Cursor, Read, Write};
use std::net::ToSocketAddrs;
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

    /// The port it listens on.
    pub fn port(&self) -> u16 {
        self.inner
            .server_addr()
            .to_ip()
            .map(|address| address.port())
            .unwrap_or(0)
    }

    /// Hand each request to `handler` on a thread of its own, until the process ends. The handler answers it with
    /// [`Request::respond`] or takes the connection with [`Request::upgrade`].
    pub fn serve<H>(&self, handler: H)
    where
        H: Fn(Request) + Send + Sync + 'static,
    {
        let handler = Arc::new(handler);
        for request in self.inner.incoming_requests() {
            let handler = Arc::clone(&handler);
            thread::spawn(move || handler(Request { inner: request }));
        }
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

/// One request.
pub struct Request {
    inner: tiny_http::Request,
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
}
