//! Moonraker's HTTP API on the loopback, as the Python services used it through `urllib`: a JSON answer, or an error
//! for a status outside 2xx, a refused connection, or no answer in time.

use std::fmt;
use std::net::SocketAddr;
use std::time::Duration;

use serde_json::Value;
use ureq::config::Config;
use ureq::http::Uri;
use ureq::unversioned::resolver::{DefaultResolver, ResolvedSocketAddrs, Resolver};
use ureq::unversioned::transport::{DefaultConnector, NextTimeout};

/// Why a request has no answer.
#[derive(Debug)]
pub enum Error {
    /// The server answered with this status.
    Status(u16, String),
    /// No connection, or no answer in time.
    Transport(String),
    /// An answer in 2xx that isn't JSON, as Python's `json.load` failed on it (a ValueError, not an OSError).
    Invalid(String),
}

impl fmt::Display for Error {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Status(status, _) => write!(formatter, "HTTP Error {status}"),
            Error::Transport(message) | Error::Invalid(message) => write!(formatter, "{message}"),
        }
    }
}

impl std::error::Error for Error {}

/// Takes an address as it is, such as the loopback's, which ureq's own resolver starts a thread for at each request.
#[derive(Debug)]
struct Literal(DefaultResolver);

impl Resolver for Literal {
    fn resolve(&self, uri: &Uri, config: &Config, timeout: NextTimeout) -> Result<ResolvedSocketAddrs, ureq::Error> {
        let Some(address) = uri
            .authority()
            .and_then(|authority| authority.as_str().parse::<SocketAddr>().ok())
        else {
            return self.0.resolve(uri, config, timeout);
        };
        let mut addresses = self.empty();
        addresses.push(address);
        Ok(addresses)
    }
}

/// A client for one server, such as Moonraker at [`crate::URL`].
#[derive(Clone)]
pub struct Client {
    agent: ureq::Agent,
    base: String,
}

impl Client {
    pub fn new(base: &str) -> Client {
        let config = ureq::Agent::config_builder().http_status_as_error(false).build();
        let resolver = Literal(DefaultResolver::default());
        let agent = ureq::Agent::with_parts(config, DefaultConnector::new(), resolver);
        Client {
            agent,
            base: base.trim_end_matches('/').to_string(),
        }
    }

    /// GET `path` (with its query) and read the answer as JSON.
    pub fn get_json(&self, path: &str, timeout: Duration) -> Result<Value, Error> {
        let response = self
            .agent
            .get(format!("{}{}", self.base, path))
            .config()
            .timeout_global(Some(timeout))
            .build()
            .call();
        answer(response)
    }

    /// DELETE `path` (with its query) and read the answer as JSON.
    pub fn delete_json(&self, path: &str, timeout: Duration) -> Result<Value, Error> {
        let response = self
            .agent
            .delete(format!("{}{}", self.base, path))
            .config()
            .timeout_global(Some(timeout))
            .build()
            .call();
        answer(response)
    }

    /// POST `body` as JSON (as Python's `json.dumps` writes it) to `path`, or an empty body when there is none, and
    /// read the answer as JSON.
    pub fn post_json(&self, path: &str, body: Option<&Value>, timeout: Duration) -> Result<Value, Error> {
        let request = self
            .agent
            .post(format!("{}{}", self.base, path))
            .config()
            .timeout_global(Some(timeout))
            .build();
        let response = match body {
            Some(body) => request
                .header("Content-Type", "application/json")
                .send(vo_common::pyjson::dumps(body).as_bytes()),
            None => request.send_empty(),
        };
        answer(response)
    }
}

fn answer(response: Result<ureq::http::Response<ureq::Body>, ureq::Error>) -> Result<Value, Error> {
    let mut response = response.map_err(|error| Error::Transport(error.to_string()))?;
    let status = response.status().as_u16();
    let text = response
        .body_mut()
        .read_to_string()
        .map_err(|error| Error::Transport(error.to_string()))?;
    if !(200..300).contains(&status) {
        return Err(Error::Status(status, text));
    }
    serde_json::from_str(&text).map_err(|error| Error::Invalid(error.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::thread;

    /// A one-request stand-in for Moonraker's HTTP API that answers `status` and `body` and returns the request.
    fn serve_once(status: u16, body: &'static str) -> (String, thread::JoinHandle<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let handle = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = Vec::new();
            let mut chunk = [0u8; 4096];
            loop {
                let count = stream.read(&mut chunk).unwrap();
                request.extend_from_slice(&chunk[..count]);
                let text = String::from_utf8_lossy(&request).to_string();
                if let Some((head, rest)) = text.split_once("\r\n\r\n") {
                    let length = head
                        .lines()
                        .find_map(|line| {
                            line.to_ascii_lowercase()
                                .strip_prefix("content-length: ")
                                .map(str::to_string)
                        })
                        .and_then(|value| value.trim().parse::<usize>().ok())
                        .unwrap_or(0);
                    if rest.len() >= length {
                        break;
                    }
                }
            }
            write!(
                stream,
                "HTTP/1.1 {status} X\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            )
            .unwrap();
            String::from_utf8_lossy(&request).to_string()
        });
        (base, handle)
    }

    #[test]
    fn a_json_answer_is_read() {
        let (base, server) = serve_once(200, r#"{"result": {"status": {"print_stats": {"state": "standby"}}}}"#);
        let value = Client::new(&base)
            .get_json("/printer/objects/query?print_stats=state", Duration::from_secs(5))
            .unwrap();
        assert_eq!(value["result"]["status"]["print_stats"]["state"], "standby");
        assert!(server
            .join()
            .unwrap()
            .starts_with("GET /printer/objects/query?print_stats=state HTTP/1.1"));
    }

    #[test]
    fn a_servers_name_is_looked_up() {
        let (base, server) = serve_once(200, r#"{"result": 1}"#);
        let value = Client::new(&base.replace("127.0.0.1", "localhost")).get_json("/", Duration::from_secs(5));
        assert_eq!(value.unwrap()["result"], 1);
        server.join().unwrap();
    }

    #[test]
    fn a_post_sends_its_json_body() {
        let (base, server) = serve_once(200, r#"{"result": "ok"}"#);
        let value = Client::new(&base)
            .post_json(
                "/machine/services/restart",
                Some(&json!({"service": "klipper"})),
                Duration::from_secs(5),
            )
            .unwrap();
        assert_eq!(value, json!({"result": "ok"}));
        let request = server.join().unwrap();
        assert!(request.starts_with("POST /machine/services/restart"));
        assert!(request.ends_with(r#"{"service": "klipper"}"#));
    }

    #[test]
    fn a_status_outside_2xx_is_an_error() {
        let (base, server) = serve_once(503, r#"{"error": "Klippy Disconnected"}"#);
        match Client::new(&base).get_json("/printer/info", Duration::from_secs(5)) {
            Err(Error::Status(503, body)) => assert!(body.contains("Klippy")),
            other => panic!("{other:?}"),
        }
        server.join().unwrap();
    }

    #[test]
    fn an_answer_that_isnt_json_is_told_apart() {
        let (base, server) = serve_once(200, "<html>");
        assert!(matches!(
            Client::new(&base).get_json("/", Duration::from_secs(5)),
            Err(Error::Invalid(_))
        ));
        server.join().unwrap();
    }

    #[test]
    fn nothing_listening_is_an_error() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        drop(listener);
        assert!(matches!(
            Client::new(&base).get_json("/", Duration::from_secs(2)),
            Err(Error::Transport(_))
        ));
    }
}
