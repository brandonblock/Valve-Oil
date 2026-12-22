//! The one function every connection to a share is made by. `build.rs` turns the C clients' calls to `socket` into
//! calls to [`vo_share_socket`], and the FTP client calls [`connect`].

use std::io;
use std::net::{SocketAddr, TcpStream};
use std::os::fd::FromRawFd;
use std::sync::Mutex;

use libc::c_int;

/// A use of a share needs one or two connections: NFS v3 asks the server's port mapper and mount service first, and FTP
/// sends files over a second one.
const MOST_OPEN: usize = 3;

/// The connections made so far that may still be open.
static MADE: Mutex<Vec<c_int>> = Mutex::new(Vec::new());

fn is_socket(fd: c_int) -> bool {
    // SAFETY: fstat(2) fills the zeroed struct, and reports a closed descriptor as an error.
    unsafe {
        let mut stat: libc::stat = std::mem::zeroed();
        libc::fstat(fd, &mut stat) == 0 && stat.st_mode & libc::S_IFMT == libc::S_IFSOCK
    }
}

/// `socket(2)` for a share. The socket closes in programs this process starts, and with `SO_LINGER` at 0 the kernel
/// drops the connection the moment it's closed, also when this process is killed, and tells the server with a reset.
/// Nothing is left in a closing state on the printer. A fourth open connection is refused.
#[no_mangle]
pub extern "C" fn vo_share_socket(domain: c_int, kind: c_int, protocol: c_int) -> c_int {
    let mut made = MADE.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    made.retain(|fd| is_socket(*fd));
    if made.len() >= MOST_OPEN {
        set_errno(libc::EMFILE);
        return -1;
    }
    // SAFETY: socket(2), fcntl(2), and setsockopt(2) on the descriptor just made, with a linger struct that outlives
    // the call.
    unsafe {
        let fd = libc::socket(domain, kind, protocol);
        if fd < 0 {
            return fd;
        }
        let linger = libc::linger {
            l_onoff: 1,
            l_linger: 0,
        };
        let set = libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) == 0
            && libc::setsockopt(
                fd,
                libc::SOL_SOCKET,
                libc::SO_LINGER,
                std::ptr::addr_of!(linger).cast(),
                std::mem::size_of::<libc::linger>() as libc::socklen_t,
            ) == 0;
        if !set {
            let error = io::Error::last_os_error().raw_os_error().unwrap_or(libc::EIO);
            libc::close(fd);
            set_errno(error);
            return -1;
        }
        made.push(fd);
        fd
    }
}

fn set_errno(value: c_int) {
    // SAFETY: errno is this thread's own.
    unsafe {
        #[cfg(target_os = "linux")]
        {
            *libc::__errno_location() = value;
        }
        #[cfg(not(target_os = "linux"))]
        {
            *libc::__error() = value;
        }
    }
}

/// A connection to `address`, waiting as long as the kernel does. The caller's process has the time limit.
pub fn connect(address: SocketAddr) -> io::Result<TcpStream> {
    let family = if address.is_ipv4() {
        libc::AF_INET
    } else {
        libc::AF_INET6
    };
    let fd = vo_share_socket(family, libc::SOCK_STREAM, 0);
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: the descriptor was just made and is owned by nothing else.
    let stream = unsafe { TcpStream::from_raw_fd(fd) };
    // SAFETY: each address struct is zeroed, filled for its family, and outlives the call.
    let result = unsafe {
        match address {
            SocketAddr::V4(v4) => {
                let mut raw: libc::sockaddr_in = std::mem::zeroed();
                raw.sin_family = libc::AF_INET as libc::sa_family_t;
                raw.sin_port = v4.port().to_be();
                raw.sin_addr.s_addr = u32::from_ne_bytes(v4.ip().octets());
                let size = std::mem::size_of::<libc::sockaddr_in>() as libc::socklen_t;
                libc::connect(fd, std::ptr::addr_of!(raw).cast(), size)
            }
            SocketAddr::V6(v6) => {
                let mut raw: libc::sockaddr_in6 = std::mem::zeroed();
                raw.sin6_family = libc::AF_INET6 as libc::sa_family_t;
                raw.sin6_port = v6.port().to_be();
                raw.sin6_addr.s6_addr = v6.ip().octets();
                raw.sin6_scope_id = v6.scope_id();
                let size = std::mem::size_of::<libc::sockaddr_in6>() as libc::socklen_t;
                libc::connect(fd, std::ptr::addr_of!(raw).cast(), size)
            }
        }
    };
    if result != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(stream)
}

/// Held by each test that connects, as a use of a share has its process, and the count of its connections, to itself.
#[cfg(test)]
pub static ONE_USE: Mutex<()> = Mutex::new(());

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;
    use std::net::TcpListener;
    use std::os::fd::AsRawFd;

    #[test]
    fn a_closed_connection_is_reset_and_a_fourth_is_refused() {
        let _one = ONE_USE.lock().unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let open: Vec<TcpStream> = (0..MOST_OPEN).map(|_| connect(address).unwrap()).collect();
        // SAFETY: fcntl(2) on an open descriptor.
        assert_eq!(
            unsafe { libc::fcntl(open[0].as_raw_fd(), libc::F_GETFD) },
            libc::FD_CLOEXEC
        );
        assert_eq!(connect(address).unwrap_err().raw_os_error(), Some(libc::EMFILE));
        let mut served = listener.accept().unwrap().0;
        drop(open);
        let ended = served.read(&mut [0; 1]).unwrap_err();
        assert_eq!(ended.kind(), io::ErrorKind::ConnectionReset);
        connect(address).unwrap();
    }
}
