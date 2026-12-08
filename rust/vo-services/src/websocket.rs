//! The little of HTTP and WebSocket (RFC 6455) the services' WebSocket routes need, the remote screen's and the SSH
//! console's: the upgrade request, the accept key, and frames.

use std::collections::HashMap;
use std::io::{self, Read, Write};
use std::net::TcpStream;
use std::time::{Duration, Instant};

pub const OP_TEXT: u8 = 0x1;
pub const OP_BINARY: u8 = 0x2;
pub const OP_CLOSE: u8 = 0x8;
pub const OP_PING: u8 = 0x9;
pub const OP_PONG: u8 = 0xA;
const GUID: &str = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";

/// A connection's socket with what has been read from it but not yet used.
pub struct Connection {
    pub stream: TcpStream,
    buffer: Vec<u8>,
}

/// A request's line and headers, names lower-cased; a later header replaces an earlier one of the same name.
pub struct Request {
    pub method: String,
    pub target: String,
    pub headers: HashMap<String, String>,
}

impl Request {
    pub fn header(&self, name: &str) -> &str {
        self.headers.get(name).map(String::as_str).unwrap_or("")
    }
}

/// Why a session ended other than by the peer.
#[derive(Debug)]
pub enum Ended {
    Io(io::Error),
    Protocol,
}

impl From<io::Error> for Ended {
    fn from(error: io::Error) -> Ended {
        Ended::Io(error)
    }
}

impl Connection {
    pub fn new(stream: TcpStream) -> Connection {
        Connection {
            stream,
            buffer: Vec::new(),
        }
    }

    /// The request head, through its blank line, within `limit` bytes and `timeout`; None for one that isn't.
    pub fn read_head(&mut self, limit: usize, timeout: Duration) -> Option<Vec<u8>> {
        let deadline = Instant::now() + timeout;
        let mut chunk = [0u8; 4096];
        loop {
            if let Some(end) = self.buffer.windows(4).position(|window| window == b"\r\n\r\n") {
                if end > limit {
                    return None;
                }
                let rest = self.buffer.split_off(end + 4);
                return Some(std::mem::replace(&mut self.buffer, rest));
            }
            // asyncio's readuntil gives up once the separator can't start within the limit.
            if self.buffer.len() + 1 > limit + 4 {
                return None;
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() || self.stream.set_read_timeout(Some(left)).is_err() {
                return None;
            }
            match self.stream.read(&mut chunk) {
                Ok(0) | Err(_) => return None,
                Ok(count) => self.buffer.extend_from_slice(&chunk[..count]),
            }
        }
    }

    fn read_exact(&mut self, out: &mut [u8]) -> io::Result<()> {
        let buffered = out.len().min(self.buffer.len());
        out[..buffered].copy_from_slice(&self.buffer[..buffered]);
        self.buffer.drain(..buffered);
        self.stream.read_exact(&mut out[buffered..])
    }

    /// The next message from the client: final, masked, without extensions, and at most `limit` bytes.
    pub fn read_message(&mut self, limit: u64) -> Result<(u8, Vec<u8>), Ended> {
        let mut head = [0u8; 2];
        self.read_exact(&mut head)?;
        let opcode = head[0] & 0x0F;
        let mut length = u64::from(head[1] & 0x7F);
        if head[0] & 0x80 == 0 || head[1] & 0x80 == 0 || head[0] & 0x70 != 0 {
            return Err(Ended::Protocol);
        }
        if length == 126 {
            let mut extended = [0u8; 2];
            self.read_exact(&mut extended)?;
            length = u64::from(u16::from_be_bytes(extended));
        } else if length == 127 {
            let mut extended = [0u8; 8];
            self.read_exact(&mut extended)?;
            length = u64::from_be_bytes(extended);
        }
        if length > limit {
            return Err(Ended::Protocol);
        }
        let mut mask = [0u8; 4];
        self.read_exact(&mut mask)?;
        let mut payload = vec![0u8; length as usize];
        self.read_exact(&mut payload)?;
        for (index, byte) in payload.iter_mut().enumerate() {
            *byte ^= mask[index % 4];
        }
        Ok((opcode, payload))
    }
}

/// The request line and headers of a head read as Latin-1; None when the request line isn't three parts.
pub fn parse_head(head: &[u8]) -> Option<Request> {
    let text: String = head.iter().map(|&byte| byte as char).collect();
    let mut lines = text.split("\r\n");
    let mut parts = lines.next()?.splitn(3, ' ');
    let (method, target) = (parts.next()?.to_string(), parts.next()?.to_string());
    parts.next()?;
    let mut headers = HashMap::new();
    for line in lines {
        if let Some((name, value)) = line.split_once(':') {
            headers.insert(name.trim().to_lowercase(), value.trim().to_string());
        }
    }
    Some(Request {
        method,
        target,
        headers,
    })
}

/// A URL's network location and path, as Python's urllib.parse.urlsplit splits them.
pub fn split_url(url: &str) -> (&str, &str) {
    let mut rest = url;
    if let Some(colon) = rest.find(':') {
        let scheme = &rest[..colon];
        if colon > 0
            && scheme.starts_with(|c: char| c.is_ascii_alphabetic())
            && scheme.chars().all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c))
        {
            rest = &rest[colon + 1..];
        }
    }
    let mut netloc = "";
    if let Some(after) = rest.strip_prefix("//") {
        let end = after.find(['/', '?', '#']).unwrap_or(after.len());
        netloc = &after[..end];
        rest = &after[end..];
    }
    let end = rest.find(['?', '#']).unwrap_or(rest.len());
    (netloc, &rest[..end])
}

/// Sec-WebSocket-Accept for a Sec-WebSocket-Key.
pub fn accept_key(key: &str) -> String {
    let digest = sha1_smol::Sha1::from(format!("{key}{GUID}")).digest().bytes();
    base64(&digest)
}

fn base64(data: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let bytes = [chunk[0], *chunk.get(1).unwrap_or(&0), *chunk.get(2).unwrap_or(&0)];
        let value = u32::from(bytes[0]) << 16 | u32::from(bytes[1]) << 8 | u32::from(bytes[2]);
        for index in 0..4 {
            if index <= chunk.len() {
                out.push(ALPHABET[(value >> (18 - 6 * index) & 0x3F) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

/// A final, unmasked server frame.
pub fn frame(opcode: u8, payload: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(payload.len() + 10);
    out.push(0x80 | opcode);
    match payload.len() {
        length if length < 126 => out.push(length as u8),
        length if length < 1 << 16 => {
            out.push(126);
            out.extend_from_slice(&(length as u16).to_be_bytes());
        }
        length => {
            out.push(127);
            out.extend_from_slice(&(length as u64).to_be_bytes());
        }
    }
    out.extend_from_slice(payload);
    out
}

/// A plain HTTP refusal, after which the connection closes.
pub fn reject(stream: &mut TcpStream, status: u16, reason: &str) {
    let _ = stream
        .write_all(format!("HTTP/1.1 {status} {reason}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").as_bytes());
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_accept_key_is_rfc_6455s() {
        assert_eq!(accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=");
        assert_eq!(base64(b"ab"), "YWI=");
        assert_eq!(base64(b"a"), "YQ==");
    }

    #[test]
    fn urls_split_as_urlsplit_splits_them() {
        assert_eq!(split_url("/ws?token=abc"), ("", "/ws"));
        assert_eq!(split_url("/ws#x"), ("", "/ws"));
        assert_eq!(split_url("http://Printer.local:81/x"), ("Printer.local:81", "/x"));
        assert_eq!(split_url("https://printer.local"), ("printer.local", ""));
        assert_eq!(split_url("null"), ("", "null"));
        assert_eq!(split_url("//host/ws"), ("host", "/ws"));
    }

    #[test]
    fn heads_parse_into_a_request_line_and_headers() {
        let request = parse_head(b"GET /ws HTTP/1.1\r\nHost: a\r\nUPGRADE :  WebSocket \r\nbad line\r\n\r\n").unwrap();
        assert_eq!((request.method.as_str(), request.target.as_str()), ("GET", "/ws"));
        assert_eq!(request.header("upgrade"), "WebSocket");
        assert_eq!(request.header("missing"), "");
        assert!(parse_head(b"GET /ws\r\n\r\n").is_none());
    }

    #[test]
    fn frames_use_the_shortest_length() {
        assert_eq!(frame(OP_PING, b""), vec![0x89, 0]);
        assert_eq!(frame(OP_BINARY, &[0; 200])[..4], [0x82, 126, 0, 200]);
        assert_eq!(
            frame(OP_BINARY, &[0; 70_000])[..10],
            [0x82, 127, 0, 0, 0, 0, 0, 1, 0x11, 0x70]
        );
    }
}
