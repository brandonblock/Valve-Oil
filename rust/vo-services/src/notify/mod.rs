//! `vo-services notify`: messages about the printer through the services set up in Valve Oil UI's Settings, run as qidi
//! by vo-notify.service on 127.0.0.1:7136 behind nginx's `/vo-notify/`, which authorizes every request through
//! Moonraker.
//!
//! - `GET /api/destinations`: the services set up, without their addresses' secrets, and how the last message went.
//! - `GET /api/services`: every service Apprise knows, with the fields its address is made of.
//! - `POST /api/save` (`id` or null, `name`, `url` or null to keep it, `events`, `photo`), `/api/delete` (`id`), and
//!   `/api/test` (`id`), which answers once the service took the message.
//!
//! [`follow`] watches the printer only while there is a destination, [`watch`] tells what happened, [`text`] words it,
//! and [`deliver`] sends it through Apprise with `installer/system/vo_notify.py`, which runs for each message and exits,
//! so Apprise takes no memory between messages.

mod deliver;
mod follow;
mod store;
mod text;
mod watch;

use std::sync::Arc;

use serde_json::{json, Map, Value};
use vo_common::paths::host;
use vo_http::{ActionCheck, Reply, Request, Server};

use deliver::Courier;
use follow::Follower;
use store::{Destination, Store};

const LISTEN: &str = "127.0.0.1:7136";
const DESTINATIONS: &str = "/home/qidi/printer_data/valve_oil/notifications.json";
/// Apprise unpacked, what was last told, and a photo on its way (`CACHE` in installer/runtime/notify_service.py).
const CACHE: &str = "/home/qidi/.cache/valve-oil/notify";
const MAX_DESTINATIONS: usize = 10;
const MAX_NAME: usize = 60;
const MAX_URL: usize = 2048;
const ACTION_CHECK: ActionCheck = ActionCheck {
    service: "notify",
    max_body: 16 * 1024,
    refuse_transfer_encoding: false,
    bad_length_status: 400,
};

pub fn log(message: &str) {
    println!("{message}");
}

struct Service {
    store: Arc<Store>,
    courier: Arc<Courier>,
    follower: Arc<Follower>,
}

type Answer = Result<Value, (u16, String)>;

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services notify");
        return 2;
    }
    let cache = host(CACHE);
    let store = Arc::new(Store::open(host(DESTINATIONS)));
    let courier = Arc::new(Courier::new(Arc::clone(&store), cache.clone()));
    let follower = Arc::new(Follower::new(Arc::clone(&store), Arc::clone(&courier), &cache));
    let service = Service {
        store,
        courier: Arc::clone(&courier),
        follower: Arc::clone(&follower),
    };
    let server = match Server::bind(&*vo_common::net::local(LISTEN)) {
        Ok(server) => server,
        Err(error) => {
            log(&format!("Couldn't listen on {LISTEN}: {error}"));
            return 1;
        }
    };
    std::thread::spawn(move || courier.run());
    std::thread::spawn(move || follower.run());
    log(&format!("Listening on {LISTEN}"));
    server.serve_replies(move |request| service.answer(request));
    0
}

impl Service {
    fn answer(&self, request: &mut Request) -> Reply {
        let path = request.path().trim_end_matches('/').to_string();
        let answer = match (request.method(), path.as_str()) {
            ("GET", "/api/destinations") => Ok(self.destinations()),
            ("GET", "/api/services") => self.courier.helper("services", None).map_err(unavailable),
            ("POST", "/api/save" | "/api/delete" | "/api/test") => ACTION_CHECK
                .check(request)
                .map_err(|error| (error.status, error.message))
                .and_then(|body| match path.as_str() {
                    "/api/save" => self.save(&body),
                    "/api/delete" => self.delete(&body),
                    _ => self.test(&body),
                }),
            ("GET" | "POST", _) => Err((404, "Not found.".into())),
            _ => Err((405, "Method not allowed.".into())),
        };
        match answer {
            Ok(body) => Reply::json(200, &body),
            Err((status, message)) => Reply::error(status, &message),
        }
    }

    fn destinations(&self) -> Value {
        let shown: Vec<Value> = self
            .store
            .all()
            .iter()
            .map(|destination| {
                let mut value = destination.shown();
                value["last"] = self.courier.last(destination.id);
                value
            })
            .collect();
        json!({"destinations": shown, "max": MAX_DESTINATIONS})
    }

    fn find(&self, body: &Map<String, Value>) -> Result<Destination, (u16, String)> {
        body.get("id")
            .and_then(Value::as_u64)
            .and_then(|id| self.store.get(id))
            .ok_or_else(|| (404, "This notification service was removed.".into()))
    }

    fn save(&self, body: &Map<String, Value>) -> Answer {
        let wrong = |message: &str| (400, message.to_string());
        let name = body
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        if name.is_empty() || name.chars().count() > MAX_NAME || name.chars().any(char::is_control) {
            return Err(wrong("Give it a name of up to 60 characters."));
        }
        let kinds = body
            .get("events")
            .and_then(store::kinds)
            .ok_or_else(|| wrong("Unknown events."))?;
        let photo = body.get("photo").and_then(Value::as_bool).unwrap_or(false);
        let known = match body.get("id") {
            None | Some(Value::Null) => None,
            Some(_) => Some(self.find(body)?),
        };
        if known.is_none() && self.store.all().len() >= MAX_DESTINATIONS {
            return Err(wrong("Remove a notification service before adding another."));
        }
        let mut destination = match (body.get("url").and_then(Value::as_str).map(str::trim), known) {
            (Some(url), known) if !url.is_empty() => {
                if url.len() > MAX_URL || url.chars().any(char::is_control) {
                    return Err(wrong("This address is too long."));
                }
                let checked = self
                    .courier
                    .helper("check", Some(&json!({"url": url})))
                    .map_err(unavailable)?;
                if checked["ok"] != json!(true) {
                    return Err((400, checked["error"].as_str().unwrap_or("").to_string()));
                }
                let text = |key: &str| checked[key].as_str().unwrap_or("").to_string();
                Destination {
                    id: known.map_or(0, |known| known.id),
                    name: String::new(),
                    url: url.to_string(),
                    service: text("service"),
                    takes_photo: checked["photo"] == json!(true),
                    address: text("address"),
                    kinds: Vec::new(),
                    photo: false,
                }
            }
            (_, Some(known)) => known,
            _ => return Err(wrong("Give the service's address.")),
        };
        destination.name = name;
        destination.kinds = kinds;
        destination.photo = photo && destination.takes_photo;
        let id = self
            .store
            .change(|all| match all.iter_mut().find(|known| known.id == destination.id) {
                Some(known) => {
                    *known = destination.clone();
                    known.id
                }
                None => {
                    destination.id = all.iter().map(|known| known.id).max().unwrap_or(0) + 1;
                    all.push(destination.clone());
                    destination.id
                }
            })
            .map_err(unsaved)?;
        self.follower.destinations_changed();
        Ok(json!({"id": id}))
    }

    fn delete(&self, body: &Map<String, Value>) -> Answer {
        let id = self.find(body)?.id;
        self.store
            .change(|all| all.retain(|destination| destination.id != id))
            .map_err(unsaved)?;
        self.follower.destinations_changed();
        Ok(json!({"id": id}))
    }

    fn test(&self, body: &Map<String, Value>) -> Answer {
        let destination = self.find(body)?;
        self.courier
            .test(&destination, &self.follower.voice().test())
            .map(|()| json!({"id": destination.id}))
            .map_err(|error| (502, error))
    }
}

fn unavailable(error: String) -> (u16, String) {
    (503, error)
}

fn unsaved(error: std::io::Error) -> (u16, String) {
    (500, format!("It couldn't be saved: {error}"))
}
