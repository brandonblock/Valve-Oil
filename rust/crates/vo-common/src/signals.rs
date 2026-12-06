//! SIGTERM and SIGINT as a stop request a service's loop can wait on.
//!
//! systemd stops a service with SIGTERM. [`Stop::install`] catches it and SIGINT, and [`Stop::wait`] sleeps until a
//! timeout or a stop request, whichever comes first, so a service's periodic loop ends at once instead of finishing
//! its sleep. The handler only sets a flag and writes a byte to a pipe.

use std::io;
use std::os::fd::RawFd;
use std::sync::atomic::{AtomicBool, AtomicI32, Ordering};
use std::time::{Duration, Instant};

static STOPPING: AtomicBool = AtomicBool::new(false);
static WAKE: AtomicI32 = AtomicI32::new(-1);
static READ: AtomicI32 = AtomicI32::new(-1);

extern "C" fn on_signal(_signal: libc::c_int) {
    STOPPING.store(true, Ordering::SeqCst);
    let fd = WAKE.load(Ordering::SeqCst);
    if fd >= 0 {
        // SAFETY: write(2) is async-signal-safe; the pipe is non-blocking, so a full pipe drops the byte.
        unsafe {
            libc::write(fd, b"x".as_ptr().cast(), 1);
        }
    }
}

/// A stop request from SIGTERM or SIGINT.
#[derive(Clone, Copy, Debug)]
pub struct Stop {
    read: RawFd,
}

impl Stop {
    /// Catch SIGTERM and SIGINT for the rest of the process. Installing again returns the same handle.
    pub fn install() -> io::Result<Stop> {
        let existing = READ.load(Ordering::SeqCst);
        if existing >= 0 {
            return Ok(Stop { read: existing });
        }
        let mut fds = [0 as libc::c_int; 2];
        // SAFETY: fds has room for the two descriptors pipe(2) writes.
        if unsafe { libc::pipe(fds.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        for fd in fds {
            // SAFETY: fd is a descriptor pipe(2) just returned.
            unsafe {
                libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
                libc::fcntl(fd, libc::F_SETFL, libc::fcntl(fd, libc::F_GETFL) | libc::O_NONBLOCK);
            }
        }
        WAKE.store(fds[1], Ordering::SeqCst);
        READ.store(fds[0], Ordering::SeqCst);
        for signal in [libc::SIGTERM, libc::SIGINT] {
            // SAFETY: the action is zeroed and then filled in; the handler only touches atomics and write(2).
            unsafe {
                let mut action: libc::sigaction = std::mem::zeroed();
                action.sa_sigaction = on_signal as *const () as libc::sighandler_t;
                action.sa_flags = libc::SA_RESTART;
                libc::sigemptyset(&mut action.sa_mask);
                if libc::sigaction(signal, &action, std::ptr::null_mut()) != 0 {
                    return Err(io::Error::last_os_error());
                }
            }
        }
        Ok(Stop { read: fds[0] })
    }

    /// Whether a stop was requested.
    pub fn requested(&self) -> bool {
        STOPPING.load(Ordering::SeqCst)
    }

    /// Sleep for `timeout`, or less when a stop is requested. Returns whether a stop was requested.
    pub fn wait(&self, timeout: Duration) -> bool {
        let deadline = Instant::now() + timeout;
        while !self.requested() {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            let mut poll = libc::pollfd {
                fd: self.read,
                events: libc::POLLIN,
                revents: 0,
            };
            let millis = left.as_millis().clamp(1, libc::c_int::MAX as u128) as libc::c_int;
            // SAFETY: one valid pollfd.
            let ready = unsafe { libc::poll(&mut poll, 1, millis) };
            if ready > 0 {
                let mut buffer = [0u8; 64];
                // SAFETY: buffer is 64 writable bytes; the descriptor is non-blocking.
                unsafe { libc::read(self.read, buffer.as_mut_ptr().cast(), buffer.len()) };
            }
        }
        self.requested()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_signal_ends_the_wait_at_once() {
        let stop = Stop::install().unwrap();
        assert!(!stop.wait(Duration::from_millis(1)));
        // SAFETY: the handler is installed, so the signal only sets the flag.
        unsafe { libc::raise(libc::SIGINT) };
        let started = Instant::now();
        assert!(stop.wait(Duration::from_secs(30)));
        assert!(started.elapsed() < Duration::from_secs(5));
    }
}
