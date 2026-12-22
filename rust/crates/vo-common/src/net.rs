//! The printer's network interfaces, and name lookups.
//!
//! Under `VO_SERVICES_TEST_ROOT` (see [`crate::paths`]) an interface's address comes from the file
//! `/sys/class/net/<interface>.ioctl-00008915` under the root, the `struct ifreq` that `SIOCGIFADDR` fills, and an
//! interface without that file has none. The machine's own interfaces are never asked then. A lookup [`resolve`]
//! makes is answered from
//! `VO_SERVICES_TEST_RESOLVE` when it names the host and port, so a test leads a service's HTTPS to a local stand-in.
//! [`local`] moves a fixed local port to the one `VO_SERVICES_TEST_PORTS` names, so tests run side by side.

use std::borrow::Cow;
use std::io;
use std::net::{Ipv4Addr, SocketAddr, ToSocketAddrs};

use crate::paths::{self, TEST_ROOT_ENV};

/// Linux's request for an interface's IPv4 address.
pub const SIOCGIFADDR: u64 = 0x8915;
/// The size of `struct ifreq` on Linux.
const IFREQ: usize = 40;

/// An interface's IPv4 address, from `SIOCGIFADDR`.
pub fn ipv4_address(interface: &str) -> io::Result<Ipv4Addr> {
    let mut ifreq = [0u8; IFREQ];
    let name = interface.as_bytes();
    let length = name.len().min(15);
    ifreq[..length].copy_from_slice(&name[..length]);
    if std::env::var_os(TEST_ROOT_ENV).is_some_and(|root| !root.is_empty()) {
        let answer = std::fs::read(paths::host(&format!(
            "/sys/class/net/{interface}.ioctl-{SIOCGIFADDR:08x}"
        )))
        .map_err(|_| io::Error::from_raw_os_error(libc::ENODEV))?;
        let count = answer.len().min(IFREQ);
        ifreq[..count].copy_from_slice(&answer[..count]);
    } else {
        query(&mut ifreq)?;
    }
    // struct ifreq: the name, then a struct sockaddr_in, whose address is 4 bytes in.
    Ok(Ipv4Addr::new(ifreq[20], ifreq[21], ifreq[22], ifreq[23]))
}

/// The environment variable that moves fixed local ports in the interface tests: `port=port`, separated by commas.
pub const TEST_PORTS_ENV: &str = "VO_SERVICES_TEST_PORTS";

/// A fixed local address or URL ending in `:port`, such as `127.0.0.1:7133` or `http://127.0.0.1:7125`, as it is. Under
/// `VO_SERVICES_TEST_ROOT` its port is moved to the one `VO_SERVICES_TEST_PORTS` names for it, if any.
pub fn local(address: &str) -> Cow<'_, str> {
    static PORTS: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    if crate::paths::test_root().is_none() {
        return Cow::Borrowed(address);
    }
    moved(
        address,
        PORTS.get_or_init(|| std::env::var(TEST_PORTS_ENV).unwrap_or_default()),
    )
}

fn moved<'a>(address: &'a str, ports: &str) -> Cow<'a, str> {
    let Some((host, port)) = address.rsplit_once(':') else {
        return Cow::Borrowed(address);
    };
    ports
        .split(',')
        .filter_map(|pair| pair.split_once('='))
        .find(|(from, _)| from.trim() == port)
        .map_or(Cow::Borrowed(address), |(_, to)| {
            Cow::Owned(format!("{host}:{}", to.trim()))
        })
}

/// The environment variable that answers name lookups in the interface tests: `name:port=address:port` to answer with
/// another address, or `name:port=wait` for a lookup that doesn't finish, separated by commas.
pub const TEST_RESOLVE_ENV: &str = "VO_SERVICES_TEST_RESOLVE";

/// The addresses `host` and `port` resolve to for a stream connection, in the resolver's order, as Python's
/// `socket.getaddrinfo(host, port, type=SOCK_STREAM)` gives them. The lookup can take as long as the resolver does.
pub fn resolve(host: &str, port: u16) -> io::Result<Vec<SocketAddr>> {
    if std::env::var_os(TEST_ROOT_ENV).is_some_and(|root| !root.is_empty()) {
        let wanted = format!("{host}:{port}");
        let answers = std::env::var(TEST_RESOLVE_ENV).unwrap_or_default();
        for answer in answers.split(',') {
            match answer.split_once('=') {
                Some((name, "wait")) if name == wanted => {
                    std::thread::sleep(std::time::Duration::from_secs(30));
                    return Err(io::Error::other("Temporary failure in name resolution"));
                }
                Some((name, target)) if name == wanted => {
                    return target
                        .parse::<SocketAddr>()
                        .map(|address| vec![address])
                        .map_err(io::Error::other)
                }
                _ => {}
            }
        }
    }
    Ok((host, port).to_socket_addrs()?.collect())
}

#[cfg(target_os = "linux")]
fn query(ifreq: &mut [u8; IFREQ]) -> io::Result<()> {
    use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
    use std::sync::OnceLock;

    // Kept open for the process: the QIDI agent asks every few seconds, and opening and closing a socket costs several
    // times the question.
    static SOCKET: OnceLock<OwnedFd> = OnceLock::new();
    let socket = match SOCKET.get() {
        Some(socket) => socket,
        None => {
            // SAFETY: a plain datagram socket, owned by nothing else.
            let socket = unsafe { libc::socket(libc::AF_INET, libc::SOCK_DGRAM | libc::SOCK_CLOEXEC, 0) };
            if socket < 0 {
                return Err(io::Error::last_os_error());
            }
            // SAFETY: the descriptor opened above.
            SOCKET.get_or_init(|| unsafe { OwnedFd::from_raw_fd(socket) })
        }
    };
    // The request's type differs between C libraries (int on musl, unsigned long on glibc).
    // SAFETY: ifreq is as large as struct ifreq, which SIOCGIFADDR fills.
    if unsafe { libc::ioctl(socket.as_raw_fd(), SIOCGIFADDR as _, ifreq.as_mut_ptr()) } < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn query(_ifreq: &mut [u8; IFREQ]) -> io::Result<()> {
    // Only the printers' Linux answers SIOCGIFADDR as above; elsewhere the program runs only in the tests.
    Err(io::Error::from_raw_os_error(libc::ENODEV))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_test_port_moves_only_the_port_it_names() {
        let ports = "7125=50001, 7133=50002";
        assert_eq!(moved("127.0.0.1:7133", ports), "127.0.0.1:50002");
        assert_eq!(moved("http://127.0.0.1:7125", ports), "http://127.0.0.1:50001");
        assert_eq!(moved("127.0.0.1:7131", ports), "127.0.0.1:7131");
        assert_eq!(moved("127.0.0.1:7131", ""), "127.0.0.1:7131");
    }
}
