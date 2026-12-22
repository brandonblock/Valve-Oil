//! Following the printer over Moonraker's socket while there is a destination.

use std::path::PathBuf;
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::{clock, files, jobs, net, paths::host};
use vo_moonraker::http::{self, Client};
use vo_moonraker::rpc::{self, Connection};
use vo_screen::data::i18n::Language;

use super::deliver::Courier;
use super::log;
use super::store::Store;
use super::text::{Kind, Voice};
use super::watch::{Event, Seen, Watch, What, OBJECTS};

/// Between tries to reach Moonraker, or Klipper through it, in seconds.
const RETRY: f64 = 10.0;
const CALL_TIMEOUT: Duration = Duration::from_secs(20);
const READ_TIMEOUT: Duration = Duration::from_secs(5);
const SEEN: &str = "seen.json";

enum Input {
    Status(Map<String, Value>),
    /// Klipper is ready, after a start or restart.
    Ready,
    Shutdown,
    /// Klipper's process ended.
    Gone,
    /// Moonraker's connection closed.
    Closed,
    /// The destinations changed.
    Destinations,
}

struct Handler(Sender<Input>);

impl rpc::Handler for Handler {
    fn notification(&self, _connection: &Connection, method: &str, params: Option<Value>) {
        let input = match method {
            "notify_status_update" => {
                let Some(Value::Array(mut params)) = params else { return };
                if params.is_empty() {
                    return;
                }
                let Value::Object(changes) = params.swap_remove(0) else {
                    return;
                };
                Input::Status(changes)
            }
            "notify_klippy_ready" => Input::Ready,
            "notify_klippy_shutdown" => Input::Shutdown,
            _ => Input::Gone,
        };
        let _ = self.0.send(input);
    }

    fn takes(&self, method: &str) -> bool {
        matches!(
            method,
            "notify_status_update" | "notify_klippy_ready" | "notify_klippy_shutdown" | "notify_klippy_disconnected"
        )
    }
}

pub struct Follower {
    store: Arc<Store>,
    courier: Arc<Courier>,
    seen: PathBuf,
    client: Client,
    inputs: Mutex<Option<Sender<Input>>>,
    voice: Mutex<Voice>,
    started: Instant,
}

impl Follower {
    pub fn new(store: Arc<Store>, courier: Arc<Courier>, cache: &std::path::Path) -> Follower {
        Follower {
            store,
            courier,
            seen: cache.join(SEEN),
            client: Client::new(&net::local(vo_moonraker::URL)),
            inputs: Mutex::new(None),
            voice: Mutex::new(Voice::default()),
            started: Instant::now(),
        }
    }

    /// Look at the destinations again.
    pub fn destinations_changed(&self) {
        if let Some(inputs) = &*self.inputs.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) {
            let _ = inputs.send(Input::Destinations);
        }
    }

    /// Seconds as [`clock::seconds`] counts them.
    fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64() / clock::seconds(1.0).as_secs_f64()
    }

    pub fn run(&self) {
        loop {
            if self.store.is_empty() {
                // What happens from here on isn't followed, so a later destination starts afresh.
                let _ = files::remove(&self.seen);
                self.courier.clear();
                self.store.wait_for_any();
            }
            if let Err(error) = self.follow() {
                log(&format!("Moonraker not reachable: {error}"));
            }
            if !self.store.is_empty() {
                std::thread::sleep(clock::seconds(RETRY));
            }
        }
    }

    /// Follow the printer until Moonraker closes the connection or no destination is left.
    fn follow(&self) -> std::io::Result<()> {
        let (sender, inputs) = mpsc::channel();
        *self.inputs.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(sender.clone());
        let connection = Connection::connect(&host(vo_moonraker::SOCKET), Arc::new(Handler(sender.clone())))?;
        let closing = connection.clone();
        std::thread::spawn(move || {
            closing.wait_closed();
            let _ = sender.send(Input::Closed);
        });
        let seen = jobs::read_json(&self.seen, 64 * 1024).and_then(|value| Seen::parse(&value));
        let mut watch = Watch::new(seen);
        let mut subscribed = self.subscribe(&connection, &mut watch);
        while !self.store.is_empty() {
            self.tell(&mut watch);
            let mut wait = watch.due().map(|due| due - self.now());
            if !subscribed {
                wait = Some(wait.unwrap_or(RETRY).min(RETRY));
            }
            let input = match wait {
                Some(wait) => inputs.recv_timeout(clock::seconds(wait.max(0.0))),
                None => inputs.recv().map_err(|_| RecvTimeoutError::Disconnected),
            };
            match input {
                Ok(Input::Status(changes)) => watch.changed(&changes),
                Ok(Input::Ready) => subscribed = self.subscribe(&connection, &mut watch),
                Ok(Input::Shutdown) => watch.shut_down(),
                Ok(Input::Gone) => {
                    watch.gone(self.now());
                    subscribed = false;
                }
                Ok(Input::Destinations) => {}
                Ok(Input::Closed) | Err(RecvTimeoutError::Disconnected) => break,
                Err(RecvTimeoutError::Timeout) if !subscribed => {
                    subscribed = self.subscribe(&connection, &mut watch);
                }
                Err(RecvTimeoutError::Timeout) => {}
            }
        }
        connection.close();
        Ok(())
    }

    /// Subscribe to the watch's objects. Fails while Klipper isn't connected to Moonraker.
    fn subscribe(&self, connection: &Connection, watch: &mut Watch) -> bool {
        let objects: Map<String, Value> = OBJECTS
            .iter()
            .map(|(name, fields)| (name.to_string(), json!(fields)))
            .collect();
        let answer = connection.call(
            "printer.objects.subscribe",
            Some(json!({"objects": objects})),
            CALL_TIMEOUT,
        );
        match answer {
            Ok(mut answer) => match answer.get_mut("status").map(Value::take) {
                Some(Value::Object(status)) => {
                    watch.subscribed(status);
                    true
                }
                _ => false,
            },
            Err(_) => false,
        }
    }

    /// Tell what happened, and keep what was told.
    fn tell(&self, watch: &mut Watch) {
        let before = watch.seen().cloned();
        let events = watch.look(self.now());
        self.courier.set_pause(watch.seen().and_then(|seen| seen.pause));
        for event in &events {
            let kind = Kind::of(&event.what);
            if self
                .store
                .all()
                .iter()
                .any(|destination| destination.kinds.contains(&kind))
            {
                self.publish(kind, event);
            }
        }
        if let Some(seen) = watch.seen().filter(|seen| before.as_ref() != Some(*seen)) {
            let saved = self
                .seen
                .parent()
                .map_or(Ok(()), std::fs::create_dir_all)
                .and_then(|()| files::replace(&self.seen, seen.json().to_string().as_bytes(), 0o600));
            if let Err(error) = saved {
                log(&format!("Couldn't save {}: {error}", self.seen.display()));
            }
        }
    }

    fn publish(&self, kind: Kind, event: &Event) {
        let pause = match &event.what {
            What::Attention { since, .. } => Some(*since),
            _ => None,
        };
        let took = match event.what {
            What::Finished => self.took(),
            _ => None,
        };
        self.courier.publish(kind, &self.voice().event(event, took), pause);
    }

    /// How long the print that just ended took.
    fn took(&self) -> Option<f64> {
        let answer = self
            .client
            .get_json("/printer/objects/query?print_stats=state,total_duration", READ_TIMEOUT)
            .ok()?;
        let stats = &answer["result"]["status"]["print_stats"];
        (stats["state"] == "complete")
            .then(|| stats["total_duration"].as_f64())
            .flatten()
    }

    /// The printer's name and the VO screen's language, as last read while Moonraker doesn't answer.
    pub fn voice(&self) -> Voice {
        let mut voice = self.voice.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(name) = self.setting("fluidd", "uiSettings.general.instanceName") {
            voice.printer = name.as_str().unwrap_or("").trim().to_string();
        }
        if let Some(language) = self.setting("valve_oil_ui", "vo_screen.language") {
            voice.language = Language::from_value(&language);
        }
        voice.clone()
    }

    /// A value of Moonraker's database, null when it has none, or None without an answer.
    fn setting(&self, namespace: &str, key: &str) -> Option<Value> {
        let path = format!("/server/database/item?namespace={namespace}&key={key}");
        match self.client.get_json(&path, READ_TIMEOUT) {
            Ok(answer) => Some(answer["result"]["value"].clone()),
            Err(http::Error::Status { .. }) => Some(Value::Null),
            Err(_) => None,
        }
    }
}
