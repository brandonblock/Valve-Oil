//! Valve Oil's status service (`installer/system/vo_status.py`) on 127.0.0.1:7133: `GET api/<route>` and
//! `POST api/<route>` with a JSON body, every request carrying `X-Valve-Oil: status` as VO UI's do. Updates,
//! uninstall, Wi-Fi, and the printer's model name come from here.

use serde_json::Value;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

pub const ADDRESS: &str = "127.0.0.1:7133";
const TIMEOUT: Duration = Duration::from_secs(15);
const MAX_BODY: usize = 4 * 1024 * 1024;

/// An answer: the HTTP status and the JSON body (Null when there was none).
#[derive(Debug, Clone, PartialEq)]
pub struct Answer {
    pub status: u16,
    pub body: Value,
}

/// `GET api/<route>`.
pub fn get(route: &str) -> Result<Answer, String> {
    request(&vo_common::net::local(ADDRESS), "status", TIMEOUT, "GET", route, None)
}

/// `POST api/<route>` with a JSON body.
pub fn post(route: &str, body: &Value) -> Result<Answer, String> {
    request(&vo_common::net::local(ADDRESS), "status", TIMEOUT, "POST", route, Some(body))
}

/// One request to a Valve Oil service at `address`, whose name its `X-Valve-Oil` header carries. Blocks for up to
/// `timeout`; call it off the drawing thread.
pub fn request(
    address: &str,
    service: &str,
    timeout: Duration,
    method: &str,
    route: &str,
    body: Option<&Value>,
) -> Result<Answer, String> {
    let addr: SocketAddr = address.parse().map_err(|e| format!("{address}: {e}"))?;
    let mut sock = TcpStream::connect_timeout(&addr, timeout).map_err(|e| format!("{service} service: {e}"))?;
    sock.set_read_timeout(Some(timeout)).ok();
    sock.set_write_timeout(Some(timeout)).ok();
    let payload = body.map(|b| serde_json::to_vec(b).unwrap_or_default()).unwrap_or_default();
    let mut head =
        format!("{method} /api/{route} HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Valve-Oil: {service}\r\nConnection: close\r\n");
    if body.is_some() {
        head += &format!("Content-Type: application/json\r\nContent-Length: {}\r\n", payload.len());
    }
    head += "\r\n";
    sock.write_all(head.as_bytes())
        .and_then(|_| sock.write_all(&payload))
        .map_err(|e| format!("{service} service: {e}"))?;
    let mut raw = Vec::new();
    sock.take(MAX_BODY as u64).read_to_end(&mut raw).map_err(|e| format!("{service} service: {e}"))?;
    parse_response(&raw)
}

/// An HTTP/1.1 response with `Connection: close`: status line, headers, and the body to the end (or chunked).
pub fn parse_response(raw: &[u8]) -> Result<Answer, String> {
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n").ok_or("status service: no response headers")?;
    let head = String::from_utf8_lossy(&raw[..split]);
    let mut lines = head.split("\r\n");
    let status = lines
        .next()
        .and_then(|l| l.split_whitespace().nth(1))
        .and_then(|s| s.parse::<u16>().ok())
        .ok_or("status service: bad status line")?;
    let chunked = lines.any(|l| {
        l.to_ascii_lowercase().starts_with("transfer-encoding:") && l.to_ascii_lowercase().contains("chunked")
    });
    let mut body = raw[split + 4..].to_vec();
    if chunked {
        body = dechunk(&body);
    }
    let body = if body.iter().all(u8::is_ascii_whitespace) {
        Value::Null
    } else {
        serde_json::from_slice(&body).map_err(|e| format!("status service: {e}"))?
    };
    Ok(Answer { status, body })
}

fn dechunk(mut data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    while let Some(eol) = data.windows(2).position(|w| w == b"\r\n") {
        let size =
            usize::from_str_radix(String::from_utf8_lossy(&data[..eol]).split(';').next().unwrap_or("").trim(), 16)
                .unwrap_or(0);
        if size == 0 {
            break;
        }
        let start = eol + 2;
        let end = (start + size).min(data.len());
        out.extend_from_slice(&data[start..end]);
        data = &data[(end + 2).min(data.len())..];
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::net::TcpListener;

    #[test]
    fn parses_plain_and_chunked() {
        let plain = b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{\"printer\":{\"name\":\"QIDI Max 4\"}}";
        assert_eq!(
            parse_response(plain).unwrap(),
            Answer { status: 200, body: json!({"printer": {"name": "QIDI Max 4"}}) }
        );
        let chunked =
            b"HTTP/1.1 409 Conflict\r\nTransfer-Encoding: chunked\r\n\r\n6\r\n{\"a\":1\r\n1\r\n}\r\n0\r\n\r\n";
        assert_eq!(parse_response(chunked).unwrap(), Answer { status: 409, body: json!({"a": 1}) });
        assert!(parse_response(b"garbage").is_err());
    }

    #[test]
    fn sends_the_header_vo_ui_sends() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap().to_string();
        let server = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().unwrap();
            let mut got = Vec::new();
            let mut buf = [0u8; 4096];
            // The whole request, headers and the two-byte body, before answering.
            while !got.ends_with(b"\r\n\r\n{}") {
                let n = conn.read(&mut buf).unwrap();
                if n == 0 {
                    break;
                }
                got.extend_from_slice(&buf[..n]);
            }
            conn.write_all(b"HTTP/1.0 200 OK\r\n\r\n{\"ok\":true}").unwrap();
            String::from_utf8_lossy(&got).to_string()
        });
        let answer = request(&addr, "status", TIMEOUT, "POST", "check-now", Some(&json!({}))).unwrap();
        assert_eq!(answer.body, json!({"ok": true}));
        let sent = server.join().unwrap();
        assert!(sent.starts_with("POST /api/check-now HTTP/1.1\r\n"));
        assert!(sent.contains("X-Valve-Oil: status\r\n"));
        assert!(sent.ends_with("\r\n\r\n{}"));
    }
}
