//! The printer's network interfaces, and name lookups.
//!
//! Under `VO_SERVICES_TEST_ROOT` (see [`crate::paths`]) an interface's address comes from the file
//! `/sys/class/net/<interface>.ioctl-00008915` under the root, the `struct ifreq` that `SIOCGIFADDR` fills, and an
//! interface without that file has none, as `installer/tests/interface/pylauncher.py` answers a Python service. The
//! machine's own interfaces are never asked then. A lookup [`resolve`] makes is answered from
//! `VO_SERVICES_TEST_RESOLVE` when it names the host and port, so a test leads a service's HTTPS to a local stand-in.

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
    // SAFETY: a plain datagram socket, closed below.
    let socket = unsafe { libc::socket(libc::AF_INET, libc::SOCK_DGRAM | libc::SOCK_CLOEXEC, 0) };
    if socket < 0 {
        return Err(io::Error::last_os_error());
    }
    // The request's type differs between C libraries (int on musl, unsigned long on glibc).
    // SAFETY: ifreq is as large as struct ifreq, which SIOCGIFADDR fills.
    let result = unsafe { libc::ioctl(socket, SIOCGIFADDR as _, ifreq.as_mut_ptr()) };
    let error = io::Error::last_os_error();
    // SAFETY: socket is the descriptor opened above.
    unsafe { libc::close(socket) };
    if result < 0 {
        return Err(error);
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn query(_ifreq: &mut [u8; IFREQ]) -> io::Result<()> {
    // Only the printers' Linux answers SIOCGIFADDR as above; elsewhere the program runs only in the tests.
    Err(io::Error::from_raw_os_error(libc::ENODEV))
}
