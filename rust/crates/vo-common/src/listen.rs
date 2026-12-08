//! A listening TCP socket that systemd may already hold for a socket-activated service.
//!
//! systemd passes the sockets of a `.socket` unit to the service it starts as file descriptors from 3 up, naming the
//! process that should take them in `LISTEN_PID` and how many in `LISTEN_FDS` (sd_listen_fds(3)). A service started
//! any other way, as in the interface tests, binds the address itself.

use std::io;
use std::net::{TcpListener, ToSocketAddrs};
use std::os::fd::{FromRawFd, RawFd};

/// The first descriptor systemd passes.
const FIRST_FD: RawFd = 3;

/// The socket systemd passed this process, or else `address` bound here.
pub fn tcp<A: ToSocketAddrs>(address: A) -> io::Result<TcpListener> {
    let listen_pid = std::env::var("LISTEN_PID").ok();
    let listen_fds = std::env::var("LISTEN_FDS").ok();
    take_or_bind(
        passed(listen_pid.as_deref(), listen_fds.as_deref(), std::process::id()),
        address,
    )
}

fn take_or_bind<A: ToSocketAddrs>(fd: Option<RawFd>, address: A) -> io::Result<TcpListener> {
    let Some(fd) = fd else {
        return TcpListener::bind(address);
    };
    // A passed descriptor stays open across exec unless marked, and no child, such as a shell this service starts,
    // should hold the listening socket.
    // SAFETY: fcntl(2) on the descriptor systemd handed this process.
    unsafe { libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) };
    // SAFETY: systemd hands this process the descriptor as an open listening socket it owns from here on.
    Ok(unsafe { TcpListener::from_raw_fd(fd) })
}

/// The descriptor to take when `LISTEN_PID` names `pid` and `LISTEN_FDS` is at least 1.
fn passed(listen_pid: Option<&str>, listen_fds: Option<&str>, pid: u32) -> Option<RawFd> {
    let named = listen_pid?.trim().parse::<u32>().ok()? == pid;
    let count = listen_fds?.trim().parse::<u32>().ok()?;
    (named && count >= 1).then_some(FIRST_FD)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpStream;
    use std::os::fd::IntoRawFd;

    #[test]
    fn only_a_socket_passed_to_this_process_is_taken() {
        assert_eq!(passed(Some("42"), Some("1"), 42), Some(3));
        assert_eq!(passed(Some("42"), Some("2"), 42), Some(3));
        assert_eq!(passed(Some("41"), Some("1"), 42), None);
        assert_eq!(passed(Some("42"), Some("0"), 42), None);
        assert_eq!(passed(None, Some("1"), 42), None);
        assert_eq!(passed(Some("42"), None, 42), None);
        assert_eq!(passed(Some("x"), Some("1"), 42), None);
    }

    #[test]
    fn a_passed_socket_is_served() {
        // A bound socket handed over by descriptor, as systemd hands over descriptor 3; the test process already
        // uses 3 itself.
        let bound = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = bound.local_addr().unwrap().port();
        // An address that can't be bound shows the passed socket was used.
        let listener = take_or_bind(Some(bound.into_raw_fd()), "256.0.0.1:1").unwrap();
        assert_eq!(listener.local_addr().unwrap().port(), port);
        let mut client = TcpStream::connect(("127.0.0.1", port)).unwrap();
        let (mut server, _) = listener.accept().unwrap();
        client.write_all(b"hi").unwrap();
        let mut got = [0u8; 2];
        server.read_exact(&mut got).unwrap();
        assert_eq!(&got, b"hi");
    }
}
