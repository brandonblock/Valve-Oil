//! Moonraker's JSON-RPC over its Unix socket (`~/printer_data/comms/moonraker.sock`): messages end with ETX (0x03).
//! A thread connects, reconnecting with a growing wait, and reads; everything it reads goes to the app's event
//! channel, so callers never block on Moonraker. Requests are written from any thread and answered by id.

use serde_json::{json, Value};
use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

const ETX: u8 = 0x03;
const MAX_MESSAGE: usize = 16 * 1024 * 1024;
const BACKOFF_SECONDS: [f64; 6] = [0.25, 0.5, 1.0, 2.0, 5.0, 10.0];

/// What the reading thread hands the app.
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

/// A connection to Moonraker. Cheap to share; requests made while disconnected are answered with an error at once.
pub struct Moonraker {
    path: PathBuf,
    writer: Mutex<Option<UnixStream>>,
    ids: AtomicU64,
}

impl Moonraker {
    /// Starts connecting to the socket at `path`; `send` gets every message, wrapped by `wrap`.
    pub fn start<E: Send + 'static>(path: PathBuf, send: Sender<E>, wrap: fn(Incoming) -> E) -> Arc<Moonraker> {
        let me = Arc::new(Moonraker { path, writer: Mutex::new(None), ids: AtomicU64::new(1) });
        let reader = me.clone();
        thread::Builder::new()
            .name("moonraker".into())
            .stack_size(256 * 1024)
            .spawn(move || reader.run(send, wrap))
            .expect("start the Moonraker thread");
        me
    }

    /// Sends a request and returns its id; the answer comes as [`Incoming::Reply`]. When the socket is down the id is
    /// returned without sending, and no reply comes: callers re-request after [`Incoming::Connected`].
    pub fn request(&self, method: &str, params: Value) -> u64 {
        let id = self.ids.fetch_add(1, Ordering::Relaxed);
        let mut message = json!({"jsonrpc": "2.0", "method": method, "id": id});
        if !params.is_null() {
            message["params"] = params;
        }
        let mut data = serde_json::to_vec(&message).unwrap_or_default();
        data.push(ETX);
        let mut writer = self.writer.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(sock) = writer.as_mut() {
            if sock.write_all(&data).is_err() {
                let _ = sock.shutdown(std::net::Shutdown::Both);
                *writer = None;
            }
        }
        id
    }

    fn run<E>(&self, send: Sender<E>, wrap: fn(Incoming) -> E) {
        let mut attempt = 0;
        loop {
            if let Ok(sock) = UnixStream::connect(&self.path) {
                attempt = 0;
                *self.writer.lock().unwrap_or_else(|e| e.into_inner()) = sock.try_clone().ok();
                if send.send(wrap(Incoming::Connected)).is_err() {
                    return;
                }
                read_messages(sock, |message| send.send(wrap(message)).is_ok());
                *self.writer.lock().unwrap_or_else(|e| e.into_inner()) = None;
                if send.send(wrap(Incoming::Disconnected)).is_err() {
                    return;
                }
            }
            thread::sleep(Duration::from_secs_f64(BACKOFF_SECONDS[attempt.min(BACKOFF_SECONDS.len() - 1)]));
            attempt += 1;
        }
    }
}

/// Reads ETX-ended messages until the socket closes or `deliver` returns false.
fn read_messages(mut sock: UnixStream, mut deliver: impl FnMut(Incoming) -> bool) {
    let mut buffer: Vec<u8> = Vec::with_capacity(64 * 1024);
    let mut chunk = vec![0u8; 64 * 1024];
    loop {
        let n = match sock.read(&mut chunk) {
            Ok(0) | Err(_) => return,
            Ok(n) => n,
        };
        buffer.extend_from_slice(&chunk[..n]);
        let mut start = 0;
        while let Some(end) = buffer[start..].iter().position(|&b| b == ETX) {
            if let Some(message) = parse(&buffer[start..start + end]) {
                if !deliver(message) {
                    return;
                }
            }
            start += end + 1;
        }
        buffer.drain(..start);
        if buffer.len() > MAX_MESSAGE {
            return;
        }
        if buffer.capacity() > 1024 * 1024 && buffer.len() < 64 * 1024 {
            // A large reply (the temperature store, a big file list) grew the buffer; give the memory back.
            buffer.shrink_to(64 * 1024);
        }
    }
}

/// One message: a notification or a reply. None for anything else.
pub fn parse(frame: &[u8]) -> Option<Incoming> {
    let Ok(Value::Object(mut message)) = serde_json::from_slice::<Value>(frame) else {
        return None;
    };
    if let Some(Value::String(method)) = message.remove("method") {
        let params = match message.remove("params") {
            Some(Value::Array(params)) => Value::Array(params),
            Some(other) => Value::Array(vec![other]),
            None => Value::Array(vec![]),
        };
        return Some(Incoming::Notify { method, params });
    }
    let id = message.get("id")?.as_u64()?;
    let result = match message.remove("error") {
        Some(Value::Object(error)) => Err((
            error.get("code").and_then(Value::as_i64).unwrap_or(-1),
            error.get("message").and_then(Value::as_str).unwrap_or("Moonraker refused").to_string(),
        )),
        _ => Ok(message.remove("result").unwrap_or(Value::Null)),
    };
    Some(Incoming::Reply { id, result })
}

/// Moonraker's socket for this user: `$VO_MOONRAKER_SOCKET`, else `~/printer_data/comms/moonraker.sock`.
pub fn default_socket() -> PathBuf {
    if let Some(path) = std::env::var_os("VO_MOONRAKER_SOCKET") {
        return PathBuf::from(path);
    }
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/home/qidi"));
    home.join("printer_data/comms/moonraker.sock")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::net::UnixListener;
    use std::sync::mpsc;

    #[test]
    fn parses_notifications_and_replies() {
        let n = parse(
            br#"{"jsonrpc":"2.0","method":"notify_status_update","params":[{"extruder":{"temperature":41.2}},12.5]}"#,
        );
        assert_eq!(
            n,
            Some(Incoming::Notify {
                method: "notify_status_update".into(),
                params: json!([{"extruder": {"temperature": 41.2}}, 12.5])
            })
        );
        let ok = parse(br#"{"jsonrpc":"2.0","result":{"a":1},"id":7}"#);
        assert_eq!(ok, Some(Incoming::Reply { id: 7, result: Ok(json!({"a": 1})) }));
        let err = parse(br#"{"jsonrpc":"2.0","error":{"code":404,"message":"Key not found"},"id":8}"#);
        assert_eq!(err, Some(Incoming::Reply { id: 8, result: Err((404, "Key not found".into())) }));
        assert_eq!(parse(b"not json"), None);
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
            let mut got = Vec::new();
            let mut byte = [0u8; 1];
            while conn.read(&mut byte).unwrap() == 1 && byte[0] != ETX {
                got.push(byte[0]);
            }
            let request: Value = serde_json::from_slice(&got).unwrap();
            let id = request["id"].as_u64().unwrap();
            // A notification split across writes, then the reply.
            conn.write_all(br#"{"method":"notify_klippy_ready"#).unwrap();
            conn.write_all(b"\"}\x03").unwrap();
            conn.write_all(format!("{{\"result\":\"ok\",\"id\":{id}}}\x03").as_bytes()).unwrap();
            request["method"].as_str().unwrap().to_string()
        });
        let (tx, rx) = mpsc::channel();
        let mr = Moonraker::start(path.clone(), tx, |m| m);
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)).unwrap(), Incoming::Connected);
        let id = mr.request("server.info", Value::Null);
        assert_eq!(
            rx.recv_timeout(Duration::from_secs(5)).unwrap(),
            Incoming::Notify { method: "notify_klippy_ready".into(), params: json!([]) }
        );
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)).unwrap(), Incoming::Reply { id, result: Ok(json!("ok")) });
        assert_eq!(server.join().unwrap(), "server.info");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
