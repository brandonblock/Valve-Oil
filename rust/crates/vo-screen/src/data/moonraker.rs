//! Moonraker for the app's event loop, over the services' client ([`vo_moonraker::rpc`]) on its Unix socket. A
//! thread connects, reconnecting with a growing wait; notifications and answers go to the app's event channel, so
//! callers never block on Moonraker. Requests are sent from any thread, and each answer comes back with its id.

use serde_json::Value;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::thread;
use vo_common::{clock, paths};
use vo_moonraker::rpc::{Connection, Error, Handler};

const BACKOFF_SECONDS: [f64; 6] = [0.25, 0.5, 1.0, 2.0, 5.0, 10.0];

/// What the connection hands the app.
#[derive(Debug, Clone, PartialEq)]
pub enum Incoming {
    /// The socket connected; anything subscribed before must be subscribed again.
    Connected,
    Disconnected,
    /// A notification: its method and params (always an array).
    Notify {
        method: String,
        params: Value,
    },
    /// The answer to request `id`: its result or Moonraker's error (code, message).
    Reply {
        id: u64,
        result: Result<Value, (i64, String)>,
    },
}

/// Where the connection's messages go: the app's channel.
type Deliver = Arc<dyn Fn(Incoming) + Send + Sync>;

/// A connection to Moonraker. Cheap to share; requests made while disconnected get no answer.
pub struct Moonraker {
    path: PathBuf,
    connection: Mutex<Option<Connection>>,
    ids: AtomicU64,
    deliver: Deliver,
    wanted: fn(&str) -> bool,
}

/// Passes Moonraker's notifications the app takes to it, params always an array.
struct Notifications {
    deliver: Deliver,
    wanted: fn(&str) -> bool,
}

impl Handler for Notifications {
    fn notification(&self, _connection: &Connection, method: &str, params: Option<Value>) {
        if !(self.wanted)(method) {
            return;
        }
        let params = match params {
            Some(Value::Array(params)) => Value::Array(params),
            Some(other) => Value::Array(vec![other]),
            None => Value::Array(vec![]),
        };
        (self.deliver)(Incoming::Notify { method: method.to_string(), params });
    }
}

impl Moonraker {
    /// Starts connecting to the socket at `path`; `send` gets every message, wrapped by `wrap`.
    pub fn start<E: Send + 'static>(path: PathBuf, send: Sender<E>, wrap: fn(Incoming) -> E) -> Arc<Moonraker> {
        Moonraker::start_for(path, send, wrap, |_| true)
    }

    /// [`Moonraker::start`], but notifications whose method `wanted` refuses are dropped on Moonraker's thread.
    pub fn start_for<E: Send + 'static>(
        path: PathBuf,
        send: Sender<E>,
        wrap: fn(Incoming) -> E,
        wanted: fn(&str) -> bool,
    ) -> Arc<Moonraker> {
        let deliver: Deliver = Arc::new(move |message| {
            let _ = send.send(wrap(message));
        });
        let me = Arc::new(Moonraker { path, connection: Mutex::new(None), ids: AtomicU64::new(1), deliver, wanted });
        let reader = me.clone();
        thread::Builder::new()
            .name("moonraker".into())
            .stack_size(64 * 1024)
            .spawn(move || reader.run())
            .expect("start the Moonraker thread");
        me
    }

    /// Sends a request and returns its id; the answer comes as [`Incoming::Reply`]. When the socket is down, or goes
    /// down before the answer, no reply comes: callers re-request after [`Incoming::Connected`].
    pub fn request(&self, method: &str, params: Value) -> u64 {
        let id = self.ids.fetch_add(1, Ordering::Relaxed);
        let Some(connection) = self.connection.lock().unwrap_or_else(|e| e.into_inner()).clone() else {
            return id;
        };
        let params = if params.is_null() { None } else { Some(params) };
        let deliver = self.deliver.clone();
        let _ = connection.call_then(method, params, move |result| {
            let result = match result {
                Ok(value) => Ok(value),
                Err(Error::Rpc(error)) => Err((error.code, error.message)),
                // The connection closed: Disconnected follows, and the app asks again once connected.
                Err(_) => return,
            };
            deliver(Incoming::Reply { id, result });
        });
        id
    }

    fn run(&self) {
        let handler = Arc::new(Notifications { deliver: self.deliver.clone(), wanted: self.wanted });
        let mut attempt = 0;
        loop {
            if let Ok(connection) = Connection::connect(&self.path, handler.clone()) {
                attempt = 0;
                *self.connection.lock().unwrap_or_else(|e| e.into_inner()) = Some(connection.clone());
                (self.deliver)(Incoming::Connected);
                connection.wait_closed();
                *self.connection.lock().unwrap_or_else(|e| e.into_inner()) = None;
                (self.deliver)(Incoming::Disconnected);
            }
            thread::sleep(clock::seconds(BACKOFF_SECONDS[attempt.min(BACKOFF_SECONDS.len() - 1)]));
            attempt += 1;
        }
    }
}

/// Moonraker's socket: `$VO_MOONRAKER_SOCKET` (for measuring against a stand-in), else the printer's.
pub fn default_socket() -> PathBuf {
    match std::env::var_os("VO_MOONRAKER_SOCKET") {
        Some(path) => PathBuf::from(path),
        None => paths::host(vo_moonraker::SOCKET),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::io::{Read, Write};
    use std::os::unix::net::UnixListener;
    use std::sync::mpsc;
    use std::time::Duration;

    const ETX: u8 = vo_moonraker::rpc::ETX;

    fn read_request(conn: &mut std::os::unix::net::UnixStream) -> Value {
        let mut got = Vec::new();
        let mut byte = [0u8; 1];
        while conn.read(&mut byte).unwrap() == 1 && byte[0] != ETX {
            got.push(byte[0]);
        }
        serde_json::from_slice(&got).unwrap()
    }

    #[test]
    fn talks_over_a_socket() {
        let dir = std::env::temp_dir().join(format!("vo-screen-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("moonraker.sock");
        let _ = std::fs::remove_file(&path);
        let listener = UnixListener::bind(&path).unwrap();
        let server = thread::spawn(move || {
            let (mut conn, _) = listener.accept().unwrap();
            let first = read_request(&mut conn);
            // A notification split across writes, then the answer.
            conn.write_all(br#"{"method":"notify_klippy_ready"#).unwrap();
            conn.write_all(b"\"}\x03").unwrap();
            conn.write_all(format!("{{\"result\":\"ok\",\"id\":{}}}\x03", first["id"]).as_bytes()).unwrap();
            let second = read_request(&mut conn);
            conn.write_all(
                format!("{{\"error\":{{\"code\":404,\"message\":\"Key not found\"}},\"id\":{}}}\x03", second["id"])
                    .as_bytes(),
            )
            .unwrap();
            conn.write_all(
                b"{\"method\":\"notify_status_update\",\"params\":[{\"extruder\":{\"temperature\":41.2}},12.5]}\x03",
            )
            .unwrap();
            (first, second)
        });
        let (tx, rx) = mpsc::channel();
        let mr = Moonraker::start(path.clone(), tx, |m| m);
        let next = || rx.recv_timeout(Duration::from_secs(5)).unwrap();
        assert_eq!(next(), Incoming::Connected);
        let id = mr.request("server.info", Value::Null);
        assert_eq!(next(), Incoming::Notify { method: "notify_klippy_ready".into(), params: json!([]) });
        assert_eq!(next(), Incoming::Reply { id, result: Ok(json!("ok")) });
        let id = mr.request("server.database.get_item", json!({"namespace": "fluidd", "key": "uiSettings"}));
        assert_eq!(next(), Incoming::Reply { id, result: Err((404, "Key not found".into())) });
        assert_eq!(
            next(),
            Incoming::Notify {
                method: "notify_status_update".into(),
                params: json!([{"extruder": {"temperature": 41.2}}, 12.5])
            }
        );
        let (first, second) = server.join().unwrap();
        assert_eq!(first, json!({"jsonrpc": "2.0", "method": "server.info", "id": first["id"]}));
        assert_eq!(second["params"], json!({"namespace": "fluidd", "key": "uiSettings"}));
        assert_eq!(next(), Incoming::Disconnected);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
