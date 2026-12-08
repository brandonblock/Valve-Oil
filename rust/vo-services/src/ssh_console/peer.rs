//! A page's WebSocket, written one frame at a time by whichever thread has something to say.

use std::io::{self, Write};
use std::net::{Shutdown, TcpStream};
use std::sync::Mutex;

use serde_json::Value;
use vo_common::pyjson;

use vo_http::websocket::{self, OP_BINARY, OP_CLOSE, OP_PING, OP_TEXT};

pub struct Peer {
    pub id: u64,
    /// The socket, apart from the writer's lock, so closing never waits on a blocked write.
    socket: TcpStream,
    writer: Mutex<TcpStream>,
}

impl Peer {
    pub fn new(id: u64, socket: TcpStream, writer: TcpStream) -> Peer {
        Peer {
            id,
            socket,
            writer: Mutex::new(writer),
        }
    }

    pub fn write(&self, data: &[u8]) -> io::Result<()> {
        self.writer
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .write_all(data)
    }

    pub fn send(&self, opcode: u8, payload: &[u8]) -> io::Result<()> {
        self.write(&websocket::frame(opcode, payload))
    }

    pub fn send_json(&self, message: &Value) -> io::Result<()> {
        self.send(OP_TEXT, pyjson::dumps_compact(message).as_bytes())
    }

    pub fn send_binary(&self, data: &[u8]) -> io::Result<()> {
        self.send(OP_BINARY, data)
    }

    pub fn ping(&self) {
        if self.send(OP_PING, b"").is_err() {
            self.close();
        }
    }

    /// Say goodbye and drop the connection; the page's reader thread then ends.
    pub fn close_with(&self, code: u16) {
        let _ = self.send(OP_CLOSE, &code.to_be_bytes());
        self.close();
    }

    pub fn close(&self) {
        let _ = self.socket.shutdown(Shutdown::Both);
    }
}
