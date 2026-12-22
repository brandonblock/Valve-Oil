//! `vo-services filaments`: Valve Oil's filament library service, run as qidi by vo-filaments.service on
//! 127.0.0.1:7135 behind nginx's `/vo-filaments/`, which authorizes every request through Moonraker. It is the only
//! writer of the library's `operator` table (openspec/changes/add-valve-oil-filament-library/design.md, "Contract").
//!
//! - `GET /api/library`: the merged view with each filament's origin, Valve Oil's values for an edit, the slots
//!   holding it, the migration report, and the next free ID.
//! - `GET /api/qidi.json`: the touchscreen copy's filaments in QIDI's `filament-0.4.json` shape, for Fluidd's pickers:
//!   those the extruder reaches and those saved slots hold ([`library::offered`]).
//! - `POST /api/save`, `/api/delete`, `/api/reset`, and `/api/report/dismiss` change it ([`library`]).
//!
//! After every change, and at start, it writes the touchscreen copy QIDI's app reads, and restarts the app between
//! prints ([`follow`]). Each request runs on a thread of its own, and changes are made one at a time.

mod follow;
mod library;

use std::collections::BTreeSet;
use std::io;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use serde_json::{json, Map, Value};
use vo_common::paths::host;
use vo_http::{ActionCheck, Reply, Request, Server};
use vo_moonraker::http::Client;

use follow::{Follower, Inputs};
use library::Refusal;

const LISTEN: &str = "127.0.0.1:7135";
const DATABASE: &str = "/home/qidi/printer_data/valve_oil/filaments.db";
/// QIDI's app reads this copy in place of its own `filament-0.4.json`, and the VO screen reads it too.
const COPY: &str = "/home/qidi/printer_data/valve_oil/qidi-filaments.json";
/// Every ID any release shipped, from the installed package (`installer/filaments/ids.json`).
const REGISTRY: &str = "/home/qidi/valve-oil/installer/filaments/ids.json";
const SAVED_VARIABLES: &str = "/home/qidi/printer_data/config/saved_variables.cfg";
/// The POST check: `X-Valve-Oil: filaments`, same origin, and a JSON object of at most 64 KB.
const ACTION_CHECK: ActionCheck = ActionCheck {
    service: "filaments",
    max_body: 64 * 1024,
    refuse_transfer_encoding: false,
    bad_length_status: 400,
};

pub fn log(message: &str) {
    println!("{message}");
}

struct Paths {
    database: PathBuf,
    copy: PathBuf,
    registry: PathBuf,
    saved_variables: PathBuf,
}

impl Paths {
    fn printer() -> Paths {
        Paths {
            database: host(DATABASE),
            copy: host(COPY),
            registry: host(REGISTRY),
            saved_variables: host(SAVED_VARIABLES),
        }
    }
}

struct Service {
    paths: Paths,
    /// Held through each change and the copy's write that follows it.
    writing: Mutex<()>,
    follower: Arc<Follower>,
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services filaments");
        return 2;
    }
    let service = Arc::new(Service {
        paths: Paths::printer(),
        writing: Mutex::new(()),
        follower: Arc::new(Follower::new()),
    });
    let following = Arc::clone(&service);
    std::thread::Builder::new()
        .name("follow".into())
        .spawn(move || {
            let printer = follow::Host {
                moonraker: Client::new(&vo_common::net::local(vo_moonraker::URL)),
            };
            following.follower.run(&*following, &printer);
        })
        .expect("a thread for the touchscreen copy");
    let server = match Server::bind(&*vo_common::net::local(LISTEN)) {
        Ok(server) => server,
        Err(error) => {
            log(&format!("Couldn't listen on {LISTEN}: {error}"));
            return 1;
        }
    };
    log(&format!("Listening on {LISTEN}"));
    server.serve_replies(move |request| service.answer(request));
    0
}

impl Service {
    fn answer(&self, request: &mut Request) -> Reply {
        let route = route(request.path());
        let (status, body) = match request.method() {
            "GET" => {
                if route == ["qidi.json"] {
                    return match self.qidi_text() {
                        Ok(text) => {
                            Reply::bytes(200, "application/json", text.into_bytes()).header("Cache-Control", "no-store")
                        }
                        Err(refusal) => {
                            let (status, body) = refusal.answer();
                            Reply::json(status, &body)
                        }
                    };
                }
                self.get(&route)
            }
            "POST" => match ACTION_CHECK.check(request) {
                Ok(body) => self.post(&route, &body),
                Err(error) => (error.status, json!({"error": error.message})),
            },
            _ => (405, json!({"error": "Method not allowed."})),
        };
        Reply::json(status, &body)
    }

    fn get(&self, route: &[String]) -> (u16, Value) {
        if route != ["library"] {
            return (404, json!({"error": "Not found."}));
        }
        let answer = library::open(&self.paths.database)
            .and_then(|connection| library::library(&connection, &self.registry(), &self.slots()));
        match answer {
            Ok(body) => (200, body),
            Err(refusal) => refusal.answer(),
        }
    }

    fn post(&self, route: &[String], body: &Map<String, Value>) -> (u16, Value) {
        let route: Vec<&str> = route.iter().map(String::as_str).collect();
        if !matches!(route[..], ["save"] | ["delete"] | ["reset"] | ["report", "dismiss"]) {
            return (404, json!({"error": "Not found."}));
        }
        let writing = self.writing.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let answer = (|| -> Result<Value, Refusal> {
            let mut connection = library::open(&self.paths.database)?;
            let registry = self.registry();
            let slots = self.slots();
            let id = match route[..] {
                ["save"] => library::save(&mut connection, body, &registry)?,
                ["delete"] => library::delete(&mut connection, body, &slots)?,
                ["reset"] => library::reset(&mut connection, body)?,
                _ => {
                    library::dismiss_report(&connection)?;
                    return Ok(json!({"report": Value::Null}));
                }
            };
            self.follower
                .copy_written(&self.write_copy(&connection, &self.inputs()));
            match route[..] {
                ["save"] => Ok(json!({"filament": library::filament(&connection, &slots, &id)?})),
                _ => Ok(json!({"id": id})),
            }
        })();
        drop(writing);
        match answer {
            Ok(body) => (200, body),
            Err(refusal) => refusal.answer(),
        }
    }

    /// The copy's inputs now: `max_temp` as the follow thread last read it, and the slots as saved.
    fn inputs(&self) -> Inputs {
        Inputs {
            max_temp: self.follower.max_temp(),
            held: follow::Library::held(self),
        }
    }

    fn qidi_text(&self) -> Result<String, Refusal> {
        let connection = library::open(&self.paths.database)?;
        let inputs = self.inputs();
        Ok(library::copy_text(
            library::merged(&connection)?,
            inputs.max_temp,
            &inputs.held,
        ))
    }

    fn write_copy(&self, connection: &rusqlite::Connection, inputs: &Inputs) -> io::Result<bool> {
        let filaments = library::merged(connection).map_err(|refusal| io::Error::other(format!("{refusal:?}")))?;
        follow::write_copy(
            &self.paths.copy,
            &library::copy_text(filaments, inputs.max_temp, &inputs.held),
        )
    }

    /// The IDs every release shipped. Without the file, new IDs skip only those in the library, which is logged once.
    fn registry(&self) -> BTreeSet<String> {
        static LOGGED: AtomicBool = AtomicBool::new(false);
        match vo_common::jobs::read_json(&self.paths.registry, 4 * 1024 * 1024) {
            Some(Value::Object(ids)) => ids.keys().cloned().collect(),
            _ => {
                if !LOGGED.swap(true, Ordering::Relaxed) {
                    log(&format!(
                        "Couldn't read the ID registry {}",
                        self.paths.registry.display()
                    ));
                }
                BTreeSet::new()
            }
        }
    }

    fn slots(&self) -> Vec<(u32, String)> {
        std::fs::read_to_string(&self.paths.saved_variables)
            .map(|text| library::slot_filaments(&text))
            .unwrap_or_default()
    }
}

impl follow::Library for Service {
    fn held(&self) -> BTreeSet<String> {
        self.slots().into_iter().map(|(_, id)| id).collect()
    }

    /// The copy's write at start, after a failed one, or for new inputs, taken between changes.
    fn write_copy(&self, inputs: &Inputs) -> io::Result<bool> {
        let _writing = self.writing.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let connection =
            library::open(&self.paths.database).map_err(|refusal| io::Error::other(format!("{refusal:?}")))?;
        Service::write_copy(self, &connection, inputs)
    }
}

/// The API path's parts after `api/` (nginx strips its `/vo-filaments/` prefix), without empty ones; none for another
/// path.
fn route(path: &str) -> Vec<String> {
    let mut parts = path.trim_matches('/').split('/');
    if parts.next() != Some("api") {
        return Vec::new();
    }
    parts.filter(|part| !part.is_empty()).map(str::to_string).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn service(name: &str) -> (Service, PathBuf) {
        let dir = library::tests::temp(name);
        drop(library::tests::create(&dir.join("filaments.db")));
        fs::write(dir.join("ids.json"), r#"{"QFJ00": {"vendor": "Old", "type": "PLA"}}"#).unwrap();
        fs::write(
            dir.join("saved_variables.cfg"),
            "[Variables]\nfilament_slot1 = 'QFJ01'\n",
        )
        .unwrap();
        let service = Service {
            paths: Paths {
                database: dir.join("filaments.db"),
                copy: dir.join("qidi-filaments.json"),
                registry: dir.join("ids.json"),
                saved_variables: dir.join("saved_variables.cfg"),
            },
            writing: Mutex::new(()),
            follower: Arc::new(Follower::new()),
        };
        (service, dir)
    }

    fn post(service: &Service, route: &[&str], body: Value) -> (u16, Value) {
        let route: Vec<String> = route.iter().map(|part| part.to_string()).collect();
        service.post(&route, body.as_object().unwrap())
    }

    #[test]
    fn routes_are_the_parts_after_api() {
        assert_eq!(route("/api/library"), ["library"]);
        assert_eq!(route("/api/report/dismiss/"), ["report", "dismiss"]);
        assert!(route("/vo-filaments/api/library").is_empty());
    }

    #[test]
    fn a_save_answers_the_filament_and_rewrites_the_copy() {
        let (service, dir) = service("service-save");
        let entry = library::tests::entry("", "Acme", "PLA", [200, 220]);
        let (status, body) = post(
            &service,
            &["save"],
            json!({"id": null, "name": "Acme PLA", "entry": entry}),
        );
        assert_eq!(status, 200, "{body}");
        // QFJ00 is in the registry.
        assert_eq!(body["filament"]["id"], "QFJ01");
        assert_eq!(body["filament"]["origin"], "own");
        assert_eq!(body["filament"]["in_use"], json!(["slot1"]));
        let copy: Value = serde_json::from_str(&fs::read_to_string(dir.join("qidi-filaments.json")).unwrap()).unwrap();
        assert_eq!(copy["Acme PLA"]["filament_id"], "QFJ01");
        assert_eq!(
            service.qidi_text().unwrap(),
            fs::read_to_string(dir.join("qidi-filaments.json")).unwrap()
        );
        // The slot holding it keeps it from being deleted.
        let (status, body) = post(&service, &["delete"], json!({"id": "QFJ01"}));
        assert_eq!((status, body), (409, json!({"error": "in_use", "slots": ["slot1"]})));
        let (status, body) = service.get(&["library".to_string()]);
        assert_eq!(status, 200);
        assert_eq!(body["next_id"], "QFJ02");
    }

    #[test]
    fn qidi_json_and_the_copy_leave_out_what_the_nozzle_cant_reach_unless_a_slot_holds_it() {
        let (service, dir) = service("service-nozzle");
        let names = |text: &str| -> Vec<String> {
            let shape: Value = serde_json::from_str(text).unwrap();
            shape.as_object().unwrap().keys().cloned().collect()
        };
        // max_temp unknown: everything.
        assert_eq!(
            names(&service.qidi_text().unwrap()),
            ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]
        );
        service.follower.assume_max_temp(315.0);
        assert_eq!(names(&service.qidi_text().unwrap()), ["QIDI PLA Basic", "Generic PETG"]);
        fs::write(
            dir.join("saved_variables.cfg"),
            "[Variables]\nfilament_slot16 = 'QFG05'\n",
        )
        .unwrap();
        assert_eq!(
            names(&service.qidi_text().unwrap()),
            ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]
        );
        // The copy a change writes is the same, and the library itself keeps everything.
        let entry = library::tests::entry("QFA00", "QIDI", "PLA", [190, 245]);
        let (status, _) = post(
            &service,
            &["save"],
            json!({"id": "QFA00", "name": "QIDI PLA Basic", "entry": entry}),
        );
        assert_eq!(status, 200);
        let copy = fs::read_to_string(dir.join("qidi-filaments.json")).unwrap();
        assert_eq!(copy, service.qidi_text().unwrap());
        fs::write(dir.join("saved_variables.cfg"), "").unwrap();
        assert_eq!(names(&service.qidi_text().unwrap()), ["QIDI PLA Basic", "Generic PETG"]);
        assert_eq!(
            service.get(&["library".to_string()]).1["filaments"]
                .as_array()
                .unwrap()
                .len(),
            3
        );
    }

    #[test]
    fn refusals_answer_the_contracts_errors() {
        let (service, dir) = service("service-refuse");
        let entry = library::tests::entry("QFA00", "QIDI", "PLA", [190, 240]);
        let (status, body) = post(
            &service,
            &["save"],
            json!({"id": "QFA00", "name": "Generic PETG", "entry": entry}),
        );
        assert_eq!((status, body["error"].as_str()), (400, Some("name_taken")));
        let (status, body) = post(&service, &["save"], json!({"id": "QFA00", "name": "x", "entry": []}));
        assert_eq!((status, body["error"].as_str()), (400, Some("invalid")));
        assert_eq!(post(&service, &["delete"], json!({"id": "QFA00"})).0, 400);
        assert_eq!(post(&service, &["nothing"], json!({})).0, 404);
        assert_eq!(service.get(&["nothing".to_string()]).0, 404);
        // Nothing changed, so no copy was written.
        assert!(!dir.join("qidi-filaments.json").exists());
        assert_eq!(
            post(&service, &["report", "dismiss"], json!({})),
            (200, json!({"report": null}))
        );
    }

    #[test]
    fn without_a_database_the_library_is_unavailable() {
        let (mut service, dir) = service("service-missing");
        service.paths.database = dir.join("missing.db");
        assert_eq!(service.get(&["library".to_string()]).0, 503);
        assert!(follow::Library::write_copy(&service, &Inputs::default()).is_err());
        assert!(!dir.join("missing.db").exists());
    }
}
