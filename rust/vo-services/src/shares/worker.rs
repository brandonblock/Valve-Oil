//! `vo-services share-worker`: one listing of the share, or one copy from it, in a process of its own.
//!
//! [`super::run`] starts it, tells it what to do in a line of JSON on standard input, which holds the password, and ends
//! it at a time limit. It answers in lines of JSON on standard output:
//!
//! - `{"signed": <NFS version or null>}` once it is connected and signed in.
//! - `{"listing": {"entries": [{"name", "folder", "size", "modified"}], "more"}}`.
//! - `{"file": {"size", "modified"}}` for a file to copy. It copies once it reads `go`, and signs off if standard input
//!   ends instead.
//! - `{"copied": <bytes>}` after each [`vo_share::CHUNK`].
//! - `{"done": true}`, or `{"fault": <code>, "text": <the server's words>}`.
//!
//! A copy goes to the unnamed file it has as standard error, so it opens no file itself.
//!
//! It also ends without being told to. An alarm goes off a second after each limit the service has, which ends the
//! process even inside a call that waits on the server, and the kernel ends it when the service is gone.

use std::fs::File;
use std::io::{self, BufRead, Read, Write};
use std::os::fd::{FromRawFd, OwnedFd};
use std::time::Duration;

use serde_json::{json, Value};
use vo_common::clock;
use vo_share::{Fault, Kind, Share, Target, CHUNK};

use super::{COPY_SECONDS, LIST_SECONDS, SIGN_IN_SECONDS};

/// The memory a server can make the worker take, its program included.
#[cfg(target_os = "linux")]
const MOST_MEMORY: u64 = 128 * 1024 * 1024;
/// How much is copied before it is flushed, so the end of a large copy doesn't leave minutes of writing.
const FLUSH: u64 = 16 * 1024 * 1024;

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services share-worker, which vo-services shares starts");
        return 2;
    }
    alarm(SIGN_IN_SECONDS);
    match work() {
        Ok(()) => 0,
        Err(_) => 1,
    }
}

/// End this process a second after `seconds` from now, in place of the last alarm. The signal's default action ends it
/// whatever it is doing, and no code here changes that action.
fn alarm(seconds: f64) {
    let after: Duration = clock::seconds(seconds + 1.0);
    // SAFETY: setitimer(2) reads the struct, which outlives the call.
    unsafe {
        let mut timer: libc::itimerval = std::mem::zeroed();
        timer.it_value.tv_sec = after.as_secs() as _;
        timer.it_value.tv_usec = after.subsec_micros() as _;
        libc::setitimer(libc::ITIMER_REAL, &timer, std::ptr::null_mut());
    }
}

/// Take little of the printer, and end with the service, which is process `parent`.
#[cfg(target_os = "linux")]
fn restrain(parent: u32) -> io::Result<()> {
    const IOPRIO_WHO_PROCESS: libc::c_long = 1;
    const IDLE: libc::c_long = 3 << 13;
    // SAFETY: each call takes numbers, or a struct that outlives it.
    unsafe {
        if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL as libc::c_ulong) != 0 {
            return Err(io::Error::last_os_error());
        }
        // The service may have ended before that.
        if libc::getppid() as u32 != parent {
            return Err(io::Error::other("the service is gone"));
        }
        let limit = |most: u64| libc::rlimit {
            rlim_cur: most as _,
            rlim_max: most as _,
        };
        if libc::setrlimit(libc::RLIMIT_AS, &limit(MOST_MEMORY)) != 0
            || libc::setrlimit(libc::RLIMIT_CORE, &limit(0)) != 0
        {
            return Err(io::Error::last_os_error());
        }
        libc::setpriority(libc::PRIO_PROCESS, 0, 19);
        libc::syscall(libc::SYS_ioprio_set, IOPRIO_WHO_PROCESS, 0, IDLE);
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn restrain(_parent: u32) -> io::Result<()> {
    Ok(())
}

/// The file handed over as standard error, which becomes `/dev/null`, so nothing a library prints ends up in it.
fn take_file() -> io::Result<File> {
    let null = File::options().write(true).open("/dev/null")?;
    // SAFETY: standard error is open, the copy of it is new and owned by nothing else, and `null` is open.
    unsafe {
        let file = libc::fcntl(2, libc::F_DUPFD_CLOEXEC, 3);
        if file < 0 {
            return Err(io::Error::last_os_error());
        }
        let file = File::from(OwnedFd::from_raw_fd(file));
        use std::os::fd::AsRawFd;
        if libc::dup2(null.as_raw_fd(), 2) < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(file)
    }
}

fn say(value: &Value) -> io::Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")?;
    out.flush()
}

/// What to do, as [`super::run`] writes it.
pub fn ask(target: &Target, path: &str, copy: bool) -> Value {
    let (kind, version) = match target.kind {
        Kind::Smb => ("smb", None),
        Kind::Nfs(version) => ("nfs", version),
        Kind::Ftp => ("ftp", None),
    };
    json!({"parent": std::process::id(), "copy": copy, "path": path, "kind": kind, "version": version,
           "host": target.host, "port": target.port, "folder": target.folder, "user": target.user,
           "password": target.password})
}

fn target(ask: &Value) -> Option<Target> {
    let text = |key: &str| ask[key].as_str().map(str::to_string);
    Some(Target {
        kind: match ask["kind"].as_str()? {
            "smb" => Kind::Smb,
            "nfs" => Kind::Nfs(ask["version"].as_u64().and_then(|version| version.try_into().ok())),
            "ftp" => Kind::Ftp,
            _ => return None,
        },
        host: text("host")?,
        port: ask["port"].as_u64().and_then(|port| port.try_into().ok()),
        folder: text("folder")?,
        user: text("user")?,
        password: text("password")?,
    })
}

fn work() -> io::Result<()> {
    let mut input = io::stdin().lock();
    let mut line = String::new();
    input.read_line(&mut line)?;
    let ask: Value = serde_json::from_str(&line)?;
    restrain(ask["parent"].as_u64().unwrap_or(0) as u32)?;
    let target = target(&ask).ok_or_else(|| io::Error::other("no share given"))?;
    let path = ask["path"].as_str().unwrap_or("");
    let file = match ask["copy"] == json!(true) {
        true => Some(take_file()?),
        false => None,
    };
    let done = match vo_share::open(&target) {
        Err(fault) => Err(fault),
        Ok(mut share) => {
            say(&json!({"signed": share.version()}))?;
            let done = match file {
                None => {
                    alarm(LIST_SECONDS);
                    list(share.as_mut(), path)
                }
                Some(file) => {
                    alarm(COPY_SECONDS);
                    copy(share.as_mut(), path, file, &mut input)
                }
            };
            if done.is_ok() {
                say(&json!({"done": true}))?;
            }
            // The service gives signing off a second.
            alarm(0.0);
            share.close();
            done
        }
    };
    if let Err(fault) = done {
        let (code, text) = match fault {
            Fault::Unreachable(text) => ("unreachable", text),
            Fault::SignIn(text) => ("signin", text),
            Fault::NotFound(text) => ("notfound", text),
            Fault::Lost(text) => ("lost", text),
            Fault::Other(text) => ("other", text),
        };
        // A server can repeat what it was sent.
        let text = match target.password.is_empty() {
            true => text,
            false => text.replace(&target.password, "…"),
        };
        say(&json!({"fault": code, "text": text}))?;
    }
    Ok(())
}

fn here(error: io::Error) -> Fault {
    Fault::Other(error.to_string())
}

fn list(share: &mut dyn Share, path: &str) -> Result<(), Fault> {
    let listing = share.list(path)?;
    let entries: Vec<Value> = listing
        .entries
        .iter()
        .map(
            |entry| json!({"name": entry.name, "folder": entry.folder, "size": entry.size, "modified": entry.modified}),
        )
        .collect();
    say(&json!({"listing": {"entries": entries, "more": listing.more}})).map_err(here)
}

fn copy(share: &mut dyn Share, path: &str, mut file: File, input: &mut dyn BufRead) -> Result<(), Fault> {
    let (size, modified) = share.open(path)?;
    say(&json!({"file": {"size": size, "modified": modified}})).map_err(here)?;
    let mut answer = String::new();
    input.take(16).read_line(&mut answer).map_err(here)?;
    if answer != "go\n" {
        return Ok(());
    }
    let mut buffer = vec![0; CHUNK];
    let mut copied: u64 = 0;
    while copied < size {
        // A limit counts a whole block, so a server that sends a few bytes at a time reaches it.
        let block = CHUNK.min(usize::try_from(size - copied).unwrap_or(CHUNK));
        let mut filled = 0;
        while filled < block {
            match share.read(&mut buffer[filled..block])? {
                0 => return Err(Fault::Lost("the file ended early".into())),
                count => filled += count,
            }
        }
        file.write_all(&buffer[..block]).map_err(here)?;
        copied += block as u64;
        if copied.is_multiple_of(FLUSH) {
            file.sync_data().map_err(here)?;
        }
        alarm(COPY_SECONDS);
        say(&json!({"copied": copied})).map_err(here)?;
    }
    Ok(())
}
