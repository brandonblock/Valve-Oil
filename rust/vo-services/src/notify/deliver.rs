//! Sending messages through Apprise, one run of `installer/system/vo_notify.py` at a time.
//!
//! A message that fails is tried again, without its photo, as Wi-Fi can be away or a service down. A message about a
//! pause is dropped once the print goes on.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{clock, command, files, jobs, net, paths::host};

use super::log;
use super::store::{Destination, Store};
use super::text::{Kind, Text};

const PYTHON: &str = "/usr/bin/python3";
const SCRIPT: &str = "/home/qidi/valve-oil/installer/system/vo_notify.py";
const WHEELS: &str = "/home/qidi/valve-oil/installer/system/apprise";
const MEMINFO: &str = "/proc/meminfo";
/// The camera's server, whose `/snapshot` is its newest picture.
const CAMERA: &str = "http://127.0.0.1:8080";
const SNAPSHOT_LIMIT: u64 = 8 * 1024 * 1024;
const PHOTO: &str = "photo.jpg";
/// How long a run may take: unpacking Apprise the first time, or ten services that don't answer.
const RUN_TIMEOUT: Duration = Duration::from_secs(120);
/// How long after each failed try the next comes, in seconds. The last failure is final.
const RETRIES: [f64; 4] = [15.0, 60.0, 300.0, 900.0];
/// Apprise takes about 55 MB while it runs, and a print on a board short of memory comes first.
const MEMORY_NEEDED: u64 = 90 * 1024;

/// How the last message to a destination went.
#[derive(Clone, Debug)]
struct Last {
    at: String,
    error: Option<String>,
}

struct Message {
    destination: u64,
    text: Text,
    kind: Kind,
    /// When the pause it is about began.
    pause: Option<f64>,
    tries: usize,
    due: Instant,
}

pub struct Courier {
    store: Arc<Store>,
    cache: PathBuf,
    /// Held through each run of the helper.
    running: Mutex<()>,
    queue: Mutex<Vec<Message>>,
    queued: Condvar,
    /// When the pause the print waits in now began.
    pause: Mutex<Option<f64>>,
    last: Mutex<HashMap<u64, Last>>,
}

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

impl Courier {
    pub fn new(store: Arc<Store>, cache: PathBuf) -> Courier {
        Courier {
            store,
            cache,
            running: Mutex::new(()),
            queue: Mutex::new(Vec::new()),
            queued: Condvar::new(),
            pause: Mutex::new(None),
            last: Mutex::new(HashMap::new()),
        }
    }

    pub fn set_pause(&self, pause: Option<f64>) {
        *lock(&self.pause) = pause;
    }

    /// Queue `text` for every destination that wants `kind`.
    pub fn publish(&self, kind: Kind, text: &Text, pause: Option<f64>) {
        let mut queue = lock(&self.queue);
        for destination in self.store.all() {
            if destination.kinds.contains(&kind) {
                queue.push(Message {
                    destination: destination.id,
                    text: text.clone(),
                    kind,
                    pause,
                    tries: 0,
                    due: Instant::now(),
                });
            }
        }
        self.queued.notify_all();
    }

    /// Send the queued messages as they come due, for good.
    pub fn run(&self) {
        loop {
            let due = self.wait_due();
            self.send(due);
        }
    }

    fn wait_due(&self) -> Vec<Message> {
        let mut queue = lock(&self.queue);
        loop {
            let now = Instant::now();
            let due: Vec<Message> = queue.extract_if(.., |message| message.due <= now).collect();
            if !due.is_empty() {
                return due;
            }
            queue = match queue.iter().map(|message| message.due).min() {
                Some(next) => {
                    self.queued
                        .wait_timeout(queue, next.saturating_duration_since(now))
                        .unwrap_or_else(|poisoned| poisoned.into_inner())
                        .0
                }
                None => self.queued.wait(queue).unwrap_or_else(|poisoned| poisoned.into_inner()),
            };
        }
    }

    fn send(&self, messages: Vec<Message>) {
        let pause = *lock(&self.pause);
        let ready: Vec<(Message, Destination)> = messages
            .into_iter()
            .filter(|message| message.pause.is_none() || message.pause == pause)
            .filter_map(|message| {
                let destination = self.store.get(message.destination)?;
                Some((message, destination))
            })
            .collect();
        if ready.is_empty() {
            return;
        }
        let photo = ready
            .iter()
            .any(|(message, destination)| wants_photo(message, destination))
            .then(|| self.photo())
            .flatten();
        let outgoing: Vec<Value> = ready
            .iter()
            .enumerate()
            .map(|(index, (message, destination))| {
                let photo = photo.as_ref().filter(|_| wants_photo(message, destination));
                outgoing(index, destination, &message.text, message.kind.apprise(), photo)
            })
            .collect();
        let answer = self.helper("send", Some(&json!({"messages": outgoing})));
        if let Some(photo) = photo {
            let _ = std::fs::remove_file(photo);
        }
        for (index, (mut message, destination)) in ready.into_iter().enumerate() {
            let sent = result(&answer, index);
            self.record(destination.id, &sent);
            let Err(error) = sent else { continue };
            let retry = RETRIES.get(message.tries);
            log(&format!(
                "{} to {} failed{}: {error}",
                message.kind.id(),
                destination.name,
                if retry.is_some() { ", trying again" } else { "" },
            ));
            if let Some(wait) = retry {
                message.tries += 1;
                message.due = Instant::now() + clock::seconds(*wait);
                lock(&self.queue).push(message);
            }
        }
    }

    /// Send a test message now.
    pub fn test(&self, destination: &Destination, text: &Text) -> Result<(), String> {
        let photo = (destination.photo && destination.takes_photo)
            .then(|| self.photo())
            .flatten();
        let message = outgoing(0, destination, text, Kind::Started.apprise(), photo.as_ref());
        let answer = self.helper("send", Some(&json!({"messages": [message]})));
        if let Some(photo) = photo {
            let _ = std::fs::remove_file(photo);
        }
        let sent = result(&answer, 0);
        self.record(destination.id, &sent);
        sent
    }

    fn record(&self, id: u64, sent: &Result<(), String>) {
        lock(&self.last).insert(
            id,
            Last {
                at: jobs::now_utc(),
                error: sent.as_ref().err().cloned(),
            },
        );
    }

    /// How the last message to `id` went since the service started, or null.
    pub fn last(&self, id: u64) -> Value {
        match lock(&self.last).get(&id) {
            Some(last) => json!({"at": last.at, "error": last.error}),
            None => Value::Null,
        }
    }

    /// Run the helper's `job` and return its answer, or why there is none.
    pub fn helper(&self, job: &str, input: Option<&Value>) -> Result<Value, String> {
        let _running = lock(&self.running);
        if memory_available().is_some_and(|available| available < MEMORY_NEEDED) {
            return Err("The printer is short of memory right now.".into());
        }
        let [script, wheels] = [SCRIPT, WHEELS].map(|path| host(path).to_string_lossy().into_owned());
        let cache = self.cache.to_string_lossy();
        let input = input.map(|input| input.to_string().into_bytes());
        let done = command::run_in(
            &host(PYTHON),
            &["-I", &script, &wheels, &cache, job],
            None,
            input.as_deref(),
            RUN_TIMEOUT,
        )
        .map_err(|error| format!("Apprise couldn't run: {error}"))?;
        if done.timed_out {
            return Err(format!(
                "Apprise didn't finish within {} seconds.",
                RUN_TIMEOUT.as_secs()
            ));
        }
        let answer = serde_json::from_str::<Value>(&done.stdout).unwrap_or(Value::Null);
        if done.success() && answer.is_object() {
            return Ok(answer);
        }
        if let Some(error) = answer.get("error").and_then(Value::as_str) {
            return Err(error.to_string());
        }
        log(&format!(
            "Apprise's {job} ended with {:?}: {}",
            done.status,
            done.stderr.trim().lines().last().unwrap_or("")
        ));
        Err("Apprise stopped with an error.".into())
    }

    /// Remove the unpacked Apprise, which a printer without a destination doesn't need.
    pub fn clear(&self) {
        let _running = lock(&self.running);
        let Ok(entries) = std::fs::read_dir(&self.cache) else {
            return;
        };
        for entry in entries.flatten() {
            if entry.file_type().is_ok_and(|kind| kind.is_dir()) {
                let _ = std::fs::remove_dir_all(entry.path());
            }
        }
    }

    /// The camera's newest picture in a file for the helper; None without a camera.
    fn photo(&self) -> Option<PathBuf> {
        let mut response = ureq::get(format!("{}/snapshot", net::local(CAMERA)))
            .config()
            .timeout_global(Some(Duration::from_secs(10)))
            .build()
            .call()
            .ok()?;
        let bytes = response
            .body_mut()
            .with_config()
            .limit(SNAPSHOT_LIMIT)
            .read_to_vec()
            .ok()?;
        if !bytes.starts_with(&[0xFF, 0xD8]) {
            return None;
        }
        let path = self.cache.join(PHOTO);
        std::fs::create_dir_all(&self.cache).ok()?;
        files::replace(&path, &bytes, 0o600).ok()?;
        Some(path)
    }
}

fn wants_photo(message: &Message, destination: &Destination) -> bool {
    destination.photo && destination.takes_photo && message.tries == 0
}

fn outgoing(id: usize, destination: &Destination, text: &Text, kind: &str, photo: Option<&PathBuf>) -> Value {
    json!({"id": id, "url": destination.url, "title": text.title, "body": text.body, "kind": kind,
           "photo": photo.map(|photo| photo.to_string_lossy())})
}

/// How message `id` went in the helper's answer.
fn result(answer: &Result<Value, String>, id: usize) -> Result<(), String> {
    let answer = answer.as_ref().map_err(String::clone)?;
    let sent = answer["results"]
        .as_array()
        .and_then(|results| results.iter().find(|result| result["id"] == json!(id)));
    match sent {
        Some(sent) if sent["ok"] == json!(true) => Ok(()),
        Some(sent) => Err(sent["error"]
            .as_str()
            .unwrap_or("The service didn't take the message.")
            .to_string()),
        None => Err("Apprise stopped with an error.".into()),
    }
}

/// Available memory in kB, or None when the kernel doesn't say.
fn memory_available() -> Option<u64> {
    let text = std::fs::read_to_string(host(MEMINFO)).ok()?;
    let line = text.lines().find_map(|line| line.strip_prefix("MemAvailable:"))?;
    line.trim().trim_end_matches("kB").trim().parse().ok()
}
