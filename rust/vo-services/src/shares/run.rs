//! Runs one `share-worker` from its start until it is gone, whatever the server does.
//!
//! [`run`] returns only once the process has been waited for, and with it its connections, so its caller can start the
//! next. It ends the worker by force at a limit, when the printer gets busy, and when told to.

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::Value;
use vo_common::clock;
use vo_moonraker::http::Error;
use vo_share::Target;

use super::{worker, Refusal, COPY_SECONDS, LIST_SECONDS, SIGN_IN_SECONDS};
use crate::addons;

/// Seconds: how long the worker has to sign off, how often the printer's state is read, and how long the answer to that
/// may take.
const SIGN_OFF_SECONDS: f64 = 1.0;
const WATCH_SECONDS: f64 = 1.0;
const WATCH_ANSWER: Duration = Duration::from_secs(1);
/// Unanswered questions in a row after which the printer counts as busy.
const MISSED: u32 = 2;
/// The longest line a worker can send, a listing of [`vo_share::MOST_ENTRIES`] long names with room to spare.
const MOST_LINE: u64 = 8 * 1024 * 1024;

/// What ends or moves on a use of the share.
pub enum News {
    Line(String),
    /// The worker closed its output, as it does when it ends.
    End,
    /// The printer got busy, or its state can't be read.
    Busy,
    Cancel,
}

/// What a worker says that its caller acts on.
pub enum Event {
    Listing(Value),
    /// The size and date of the file to copy.
    File(u64, Option<i64>),
    Copied(u64),
}

/// How a worker goes on after an event.
pub enum Next {
    GoOn,
    /// Nothing more is needed from the share.
    Enough,
}

/// A worker, ended and waited for when dropped.
struct Worker(Child);

impl Drop for Worker {
    fn drop(&mut self) {
        // One that ended and wasn't waited for is still this process's own, so its number can't be another's.
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

/// Whether the printer is printing, paused, or running a command, or None when Moonraker doesn't say. A Klipper that
/// has stopped does none of them.
fn busy() -> Option<bool> {
    match addons::moonraker().get_json(addons::MOONRAKER_PRINT_STATS, WATCH_ANSWER) {
        Ok(answer) => Some(addons::busy_state(&answer["result"]["status"])),
        Err(Error::Status(400..=499 | 503, _)) => Some(false),
        Err(_) => None,
    }
}

/// Whether the share has to be left alone now.
pub fn must_wait() -> bool {
    (0..MISSED).find_map(|_| busy()).unwrap_or(true)
}

/// Read the printer's state until `stop` closes, and say when it gets busy.
fn watch(stop: &Receiver<()>, news: &Sender<News>) {
    let mut missed = 0;
    while stop.recv_timeout(clock::seconds(WATCH_SECONDS)) == Err(RecvTimeoutError::Timeout) {
        missed = match busy() {
            Some(true) => MISSED,
            Some(false) => 0,
            None => missed + 1,
        };
        if missed >= MISSED {
            let _ = news.send(News::Busy);
            return;
        }
    }
}

fn read(output: impl Read, news: &Sender<News>) {
    let mut output = BufReader::new(output);
    loop {
        let mut line = String::new();
        match output.by_ref().take(MOST_LINE).read_line(&mut line) {
            Ok(length) if length > 0 => {
                if news.send(News::Line(line)).is_err() {
                    return;
                }
            }
            _ => {
                let _ = news.send(News::End);
                return;
            }
        }
    }
}

/// This program, also while an update has put another in its place.
fn program() -> std::io::Result<std::path::PathBuf> {
    match cfg!(target_os = "linux") {
        true => Ok("/proc/self/exe".into()),
        false => std::env::current_exe(),
    }
}

/// List `path` on the share, or copy it to `file`. Every event goes to `on`. `news` and `sender` are one channel, whose
/// sender the caller can also use to cancel. Gives the NFS version in use.
pub fn run(
    target: &Target,
    path: &str,
    file: Option<&File>,
    (sender, news): (&Sender<News>, &Receiver<News>),
    mut on: impl FnMut(Event) -> Result<Next, Refusal>,
) -> Result<Option<u8>, Refusal> {
    if must_wait() {
        return Err(Refusal::of("printing"));
    }
    let unstarted = |error: std::io::Error| Refusal::with("other", error.to_string());
    let started = Instant::now();
    let mut command = Command::new(program().map_err(unstarted)?);
    command
        .arg("share-worker")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(match file {
            Some(file) => Stdio::from(file.try_clone().map_err(unstarted)?),
            None => Stdio::null(),
        });
    let mut worker = Worker(command.spawn().map_err(unstarted)?);
    // The command holds a copy of the file.
    drop(command);
    let mut input = worker.0.stdin.take().ok_or_else(|| Refusal::of("other"))?;
    let output = worker.0.stdout.take().ok_or_else(|| Refusal::of("other"))?;

    thread::scope(|scope| {
        let (stop, stopped) = mpsc::channel::<()>();
        scope.spawn(move || read(output, sender));
        scope.spawn(move || watch(&stopped, sender));
        let ask = format!("{}\n", worker::ask(target, path, file.is_some()));
        let result = match input.write_all(ask.as_bytes()) {
            Ok(()) => follow(started, file.is_some(), news, input, &mut on),
            Err(error) => Err(unstarted(error)),
        };
        // Both threads end with these: the reader at the end of the worker's output, and the watcher at once or after
        // the answer it waits for.
        drop(worker);
        drop(stop);
        result
    })
}

fn follow(
    started: Instant,
    copy: bool,
    news: &Receiver<News>,
    input: impl Write,
    on: &mut dyn FnMut(Event) -> Result<Next, Refusal>,
) -> Result<Option<u8>, Refusal> {
    let mut input = Some(input);
    let mut deadline = started + clock::seconds(SIGN_IN_SECONDS);
    let mut late = "unreachable";
    let mut version = None;
    let mut done = false;
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        let line = match news.recv_timeout(left) {
            // What was asked for is here, and only signing off isn't.
            Ok(News::End) | Err(_) if done => return Ok(version),
            Ok(News::Line(line)) => line,
            Ok(News::Busy) if !done => return Err(Refusal::of("printing")),
            Ok(News::Cancel) if !done => return Err(Refusal::of("cancelled")),
            Ok(News::Busy | News::Cancel) => continue,
            Ok(News::End) => return Err(Refusal::with("other", "the copy program ended")),
            Err(_) => return Err(Refusal::of(late)),
        };
        // Anything else is a library's own words.
        let Ok(said) = serde_json::from_str::<Value>(&line) else {
            continue;
        };
        let Some((what, value)) = said.as_object().and_then(|said| said.iter().next()) else {
            continue;
        };
        let event = match what.as_str() {
            "signed" => {
                version = value.as_u64().and_then(|version| version.try_into().ok());
                late = "lost";
                deadline = match copy {
                    true => Instant::now() + clock::seconds(COPY_SECONDS),
                    false => started + clock::seconds(LIST_SECONDS),
                };
                continue;
            }
            "listing" => Event::Listing(value.clone()),
            "file" => Event::File(value["size"].as_u64().unwrap_or(0), value["modified"].as_i64()),
            "copied" => {
                deadline = Instant::now() + clock::seconds(COPY_SECONDS);
                Event::Copied(value.as_u64().unwrap_or(0))
            }
            "done" => {
                done = true;
                deadline = Instant::now() + clock::seconds(SIGN_OFF_SECONDS);
                continue;
            }
            "fault" => {
                let code = ["unreachable", "signin", "notfound", "lost"]
                    .into_iter()
                    .find(|code| Some(*code) == value.as_str())
                    .unwrap_or("other");
                return Err(Refusal::with(code, said["text"].as_str().unwrap_or("")));
            }
            _ => continue,
        };
        let is_file = matches!(event, Event::File(..));
        match on(event)? {
            Next::GoOn if is_file => {
                let told = input.as_mut().map(|input| input.write_all(b"go\n"));
                if !matches!(told, Some(Ok(()))) {
                    return Err(Refusal::with("other", "the copy program ended"));
                }
            }
            Next::GoOn => {}
            Next::Enough => input = None,
        }
    }
}
