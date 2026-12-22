//! One console shell: a process on a pseudo-terminal, the last of its output, and the page showing it.

use std::collections::VecDeque;
use std::fs::File;
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Instant;

use super::peer::Peer;
use super::shell::Account;

/// How much of a shell's output is kept for a page that attaches.
pub const KEPT_OUTPUT: usize = 256 * 1024;

/// Why a shell ended, as the page is told.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reason {
    /// The shell exited by itself, with this status (a signal's number + 128).
    Exit(i32),
    /// The page's Disconnect.
    End,
    /// No page showed it for the detached limit.
    Detached,
    /// The service is stopping.
    Stopping,
}

pub struct Session {
    pub key: String,
    pub pid: i32,
    master: File,
    inner: Mutex<Inner>,
    /// Held while output is kept and passed to the page, and while a page attaches and is sent what was kept, so each
    /// piece of output reaches a page once and in order. The page is written outside `inner`, so a page that stops
    /// reading holds up only this shell's output, not the service's timers or other pages.
    sending: Mutex<()>,
}

pub struct Inner {
    /// The last [`KEPT_OUTPUT`] bytes, dropped from the front as more comes.
    output: VecDeque<u8>,
    /// Whether output was dropped from the front, so the kept bytes may start inside a line or a sequence.
    truncated: bool,
    pub peer: Option<Arc<Peer>>,
    pub locked: bool,
    pub last_input: Instant,
    pub detached_since: Option<Instant>,
    /// Set when the service ends the shell, so its exit is reported for that reason.
    pub ending: Option<Reason>,
    /// Set once the shell has exited, with why, so a page attaching after its page was told is told the same.
    pub ended: Option<Reason>,
}

impl Session {
    /// Start `account`'s shell on a new pseudo-terminal of `cols` by `rows`. The returned child is the shell.
    pub fn start(
        key: String,
        account: &Account,
        integration: Option<&Path>,
        cols: u16,
        rows: u16,
    ) -> io::Result<(Arc<Session>, Child, File)> {
        let (master, slave) = open_pty(cols, rows)?;
        let (program, args) = account.command(integration);
        let mut command = Command::new(&program);
        command
            .args(&args)
            .env_clear()
            .envs(account.environment())
            .current_dir(if account.home.is_dir() {
                account.home.as_path()
            } else {
                Path::new("/")
            })
            .stdin(Stdio::from(slave.try_clone()?))
            .stdout(Stdio::from(slave.try_clone()?))
            .stderr(Stdio::from(slave));
        // SAFETY: only async-signal-safe calls between fork and exec: a new session, with the terminal on standard
        // input as its controlling terminal.
        unsafe {
            command.pre_exec(|| {
                if libc::setsid() < 0 {
                    return Err(io::Error::last_os_error());
                }
                if libc::ioctl(0, libc::TIOCSCTTY as _, 0) < 0 {
                    return Err(io::Error::last_os_error());
                }
                Ok(())
            });
        }
        let child = command.spawn()?;
        let reader = master.try_clone()?;
        let session = Arc::new(Session {
            key,
            pid: child.id() as i32,
            master,
            sending: Mutex::new(()),
            inner: Mutex::new(Inner {
                output: VecDeque::new(),
                truncated: false,
                peer: None,
                locked: false,
                last_input: Instant::now(),
                detached_since: None,
                ending: None,
                ended: None,
            }),
        });
        Ok((session, child, reader))
    }

    pub fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Hold the order of output and attaching ([`Session::sending`]).
    pub fn sending(&self) -> MutexGuard<'_, ()> {
        self.sending.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Keep output and pass it to the page, unless the session is locked.
    pub fn output(&self, data: &[u8]) {
        let _sending = self.sending();
        let peer = {
            let mut inner = self.lock();
            inner.keep(data);
            if inner.locked {
                return;
            }
            inner.peer.clone()
        };
        if let Some(peer) = peer {
            if peer.send_binary(data).is_err() {
                peer.close();
            }
        }
    }

    /// The kept output to replay to a page, from the first full line when the start was dropped.
    pub fn replay(inner: &Inner) -> Vec<u8> {
        let (front, back) = inner.output.as_slices();
        let mut replay = [front, back].concat();
        if inner.truncated {
            match replay.iter().position(|&byte| byte == b'\n') {
                Some(newline) => replay.drain(..=newline),
                None => return Vec::new(),
            };
        }
        replay
    }

    /// Type into the shell.
    pub fn input(&self, data: &[u8]) -> io::Result<()> {
        (&self.master).write_all(data)
    }

    /// Tell the terminal its size; the shell's foreground program gets SIGWINCH and redraws.
    pub fn resize(&self, cols: u16, rows: u16) {
        let size = winsize(cols, rows);
        // SAFETY: TIOCSWINSZ reads one winsize from the pointer.
        unsafe { libc::ioctl(self.master.as_raw_fd(), libc::TIOCSWINSZ as _, &size) };
    }

    /// Hang up the shell and the program in the foreground, as a dropped SSH connection does.
    pub fn hang_up(&self, signal: libc::c_int) {
        // SAFETY: tcgetpgrp(3) and kill(2) on this session's terminal and process groups.
        unsafe {
            let foreground = libc::tcgetpgrp(self.master.as_raw_fd());
            if foreground > 0 && foreground != self.pid {
                libc::kill(-foreground, signal);
            }
            libc::kill(-self.pid, signal);
        }
    }
}

impl Inner {
    /// Add output to what is kept, dropping as much from the front as goes past [`KEPT_OUTPUT`].
    fn keep(&mut self, data: &[u8]) {
        let data = if data.len() > KEPT_OUTPUT {
            self.truncated = true;
            &data[data.len() - KEPT_OUTPUT..]
        } else {
            data
        };
        let extra = (self.output.len() + data.len()).saturating_sub(KEPT_OUTPUT);
        if extra > 0 {
            self.output.drain(..extra);
            self.truncated = true;
        }
        // Room grows by doubling, as it would by itself, but never past what is kept: the bytes go round all of it.
        let length = self.output.len() + data.len();
        if length > self.output.capacity() {
            let room = (2 * self.output.capacity()).clamp(length, KEPT_OUTPUT);
            self.output.reserve_exact(room - self.output.len());
        }
        self.output.extend(data);
    }
}

/// Read the shell's output until its terminal closes.
pub fn read_output(session: &Session, mut reader: File) {
    let mut buffer = [0u8; 16384];
    loop {
        match reader.read(&mut buffer) {
            Ok(0) => return,
            Ok(count) => session.output(&buffer[..count]),
            Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
            // Linux answers EIO once every holder of the terminal's other side has closed it.
            Err(_) => return,
        }
    }
}

fn winsize(cols: u16, rows: u16) -> libc::winsize {
    libc::winsize {
        ws_row: rows.clamp(2, 1000),
        ws_col: cols.clamp(2, 1000),
        ws_xpixel: 0,
        ws_ypixel: 0,
    }
}

/// A new pseudo-terminal's two sides, both closed on exec; the child gets the terminal side as its standard streams.
fn open_pty(cols: u16, rows: u16) -> io::Result<(File, File)> {
    let mut master: libc::c_int = -1;
    let mut slave: libc::c_int = -1;
    let size = winsize(cols, rows);
    // glibc takes the size as const and macOS as mut; openpty only reads it.
    let size_ptr = (&raw const size).cast_mut();
    // SAFETY: openpty(3) writes the two descriptors and reads the size; no name or settings are asked for.
    let status = unsafe {
        libc::openpty(
            &mut master,
            &mut slave,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            size_ptr,
        )
    };
    if status != 0 {
        return Err(io::Error::last_os_error());
    }
    for fd in [master, slave] {
        // SAFETY: fcntl(2) on the descriptors openpty just returned.
        unsafe { libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) };
    }
    // SAFETY: openpty returned these open descriptors, which the files now own.
    Ok(unsafe { (File::from_raw_fd(master), File::from_raw_fd(slave)) })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn inner(output: &[u8], truncated: bool) -> Inner {
        Inner {
            output: output.iter().copied().collect(),
            truncated,
            peer: None,
            locked: false,
            last_input: Instant::now(),
            detached_since: None,
            ending: None,
            ended: None,
        }
    }

    #[test]
    fn a_replay_starts_at_a_full_line_once_output_was_dropped() {
        assert_eq!(Session::replay(&inner(b"abc\ndef", false)), b"abc\ndef");
        assert_eq!(Session::replay(&inner(b"[0mabc\ndef", true)), b"def");
        assert_eq!(Session::replay(&inner(b"abc", true)), b"");
    }

    #[test]
    fn the_newest_output_is_kept_and_the_oldest_dropped() {
        let mut kept = inner(b"", false);
        let chunk: Vec<u8> = (0..4096u32).map(|index| (index % 251) as u8).collect();
        let mut all = Vec::new();
        for _ in 0..(KEPT_OUTPUT / chunk.len() + 10) {
            kept.keep(&chunk);
            all.extend_from_slice(&chunk);
        }
        kept.keep(b"x\nlast");
        all.extend_from_slice(b"x\nlast");
        assert!(kept.truncated);
        assert_eq!(kept.output.len(), KEPT_OUTPUT);
        assert_eq!(kept.output.capacity(), KEPT_OUTPUT);
        assert!(kept.output.iter().eq(all[all.len() - KEPT_OUTPUT..].iter()));
        let replay = Session::replay(&kept);
        let newline = all[all.len() - KEPT_OUTPUT..]
            .iter()
            .position(|&byte| byte == b'\n')
            .unwrap();
        assert_eq!(replay, all[all.len() - KEPT_OUTPUT + newline + 1..]);
    }

    #[test]
    fn sizes_stay_within_what_a_terminal_takes() {
        let size = winsize(0, 5000);
        assert_eq!((size.ws_col, size.ws_row), (2, 1000));
    }
}
