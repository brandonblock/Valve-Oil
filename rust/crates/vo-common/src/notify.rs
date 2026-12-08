//! systemd's readiness notification for `Type=notify` units.

use std::os::unix::net::UnixDatagram;

/// Tell systemd the service is ready (`READY=1`). Does nothing outside a notify unit.
pub fn ready() -> bool {
    send("READY=1")
}

/// Send `state` to the socket systemd named in `NOTIFY_SOCKET`, as sd_notify(3) does. Returns whether it was sent.
pub fn send(state: &str) -> bool {
    let Some(path) = std::env::var_os("NOTIFY_SOCKET") else {
        return false;
    };
    let Ok(socket) = UnixDatagram::unbound() else {
        return false;
    };
    let bytes = path.as_encoded_bytes();
    if let Some(name) = bytes.strip_prefix(b"@") {
        return send_abstract(&socket, name, state);
    }
    socket.send_to(state.as_bytes(), &path).is_ok()
}

#[cfg(target_os = "linux")]
fn send_abstract(socket: &UnixDatagram, name: &[u8], state: &str) -> bool {
    use std::os::linux::net::SocketAddrExt;
    use std::os::unix::net::SocketAddr;
    match SocketAddr::from_abstract_name(name) {
        Ok(address) => socket.send_to_addr(state.as_bytes(), &address).is_ok(),
        Err(_) => false,
    }
}

#[cfg(not(target_os = "linux"))]
fn send_abstract(_socket: &UnixDatagram, _name: &[u8], _state: &str) -> bool {
    false
}
