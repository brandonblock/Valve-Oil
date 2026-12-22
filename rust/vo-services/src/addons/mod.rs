//! `vo-services addons`: Valve Oil's add-ons service for Valve Oil UI's Settings page, run as qidi by
//! vo-addons.service on 127.0.0.1:7131 behind nginx's `/vo-addons/`, which authorizes every request through Moonraker.
//!
//! - It lists the package's optional add-ons from `addons.sh list --json` ([`catalog`]) with the state of each
//!   installed remote-access add-on ([`remote`]), and installs, updates, relinks, or removes one by running the
//!   bundled `addons.sh` as root, one change at a time ([`jobs`]). A change runs in its own session and records its
//!   result in files, so it finishes and is reported even if this service restarts.
//! - It sets Moonraker's Spoolman address ([`spoolman`]).
//! - It answers the add-ons' own actions: an OctoEverywhere link code, Tailscale's login and logout, and joining and
//!   leaving ZeroTier networks.
//!
//! Each request runs on a thread of its own, as `ThreadingHTTPServer` ran them.

mod catalog;
mod jobs;
mod obico;
mod remote;
mod spoolman;
mod web;

use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_http::{ActionCheck, HttpError, Reply, Request, Server};
use vo_moonraker::http::Client;

use catalog::Catalog;
use jobs::Jobs;

const LISTEN: &str = "127.0.0.1:7131";
const BUNDLE: &str = "/home/qidi/valve-oil";
const ADDONS_SH: &str = "/home/qidi/valve-oil/addons.sh";
const ADDONS_ROOT: &str = "/home/qidi/vo-addons";
pub const MOONRAKER_PRINT_STATS: &str = "/printer/objects/query?print_stats=state&idle_timeout=state";
const ACTIONS: [&str; 4] = ["install", "update", "remove", "relink"];
/// Longest server address a relink accepts; addons.sh checks the address itself.
const MAX_SERVER_URL: usize = 200;
/// The POST check: `X-Valve-Oil: addons`, same origin, and a JSON object of at most 4 KB. A `Content-Length` that isn't a
/// number failed the Python service outright, so it is a 500 here.
const ACTION_CHECK: ActionCheck = ActionCheck {
    service: "addons",
    max_body: 4096,
    refuse_transfer_encoding: false,
    bad_length_status: 500,
};

pub fn log(message: &str) {
    println!("{message}");
}

/// Why a request was refused: a conflict with something running (409), or a status and message.
#[derive(Debug)]
pub enum Refusal {
    Conflict(String),
    Status(u16, String),
}

impl Refusal {
    pub fn conflict(message: &str) -> Refusal {
        Refusal::Conflict(message.to_string())
    }

    pub fn status(status: u16, message: &str) -> Refusal {
        Refusal::Status(status, message.to_string())
    }

    fn reply(&self) -> Reply {
        match self {
            Refusal::Conflict(message) => Reply::error(409, message),
            Refusal::Status(status, message) => Reply::error(*status, message),
        }
    }
}

impl From<HttpError> for Refusal {
    fn from(error: HttpError) -> Refusal {
        Refusal::Status(error.status, error.message)
    }
}

/// How old a print state the pages are shown may be. Starting a change reads it again.
const SHOWN_STATE_SECONDS: f64 = 2.0;

/// Moonraker's HTTP API through one client for the whole service, whose connections are kept open between requests.
pub fn moonraker() -> Client {
    static CLIENT: OnceLock<Client> = OnceLock::new();
    CLIENT
        .get_or_init(|| Client::new(&vo_common::net::local(vo_moonraker::URL)))
        .clone()
}

/// The print state ([`MOONRAKER_PRINT_STATS`]'s `status`) for a page, read at most [`SHOWN_STATE_SECONDS`] ago, so the
/// add-on list and the Spoolman card polled together ask Moonraker once; None when Moonraker didn't answer.
pub fn shown_print_state() -> Option<Value> {
    static LAST: Mutex<Option<(Instant, Option<Value>)>> = Mutex::new(None);
    let mut last = LAST.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    if let Some((at, state)) = last.as_ref() {
        if at.elapsed() < vo_common::clock::seconds(SHOWN_STATE_SECONDS) {
            return state.clone();
        }
    }
    let state = moonraker()
        .get_json(MOONRAKER_PRINT_STATS, Duration::from_secs(2))
        .ok()
        .map(|answer| answer["result"]["status"].clone());
    *last = Some((Instant::now(), state.clone()));
    state
}

/// Whether a print is running or paused, or Klipper is running G-code, such as a calibration, which idle_timeout
/// reports as "Printing". Building an add-on takes the CPU and memory those need; a heater that is on doesn't count.
/// A Moonraker that can't be read doesn't block, as a stopped Klipper can't be printing.
fn printer_busy() -> bool {
    match moonraker().get_json(MOONRAKER_PRINT_STATS, Duration::from_secs(2)) {
        Ok(answer) => busy_state(&answer["result"]["status"]),
        Err(_) => false,
    }
}

/// installer/runtime/addons_cli.py printer_busy reads the same answer the same way.
pub fn busy_state(status: &Value) -> bool {
    let state = |name: &str, key: &str| status.get(name).and_then(|object| object.get(key)).cloned();
    matches!(state("print_stats", "state"), Some(Value::String(state)) if state == "printing" || state == "paused")
        || state("idle_timeout", "state") == Some(json!("Printing"))
}

struct Service {
    catalog: Arc<Catalog>,
    jobs: Jobs,
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services addons");
        return 2;
    }
    let catalog = Catalog::start();
    let jobs = match Jobs::new(Arc::clone(&catalog)) {
        Ok(jobs) => jobs,
        Err(error) => {
            log(&format!("Couldn't keep add-on jobs: {error}"));
            return 1;
        }
    };
    let server = match Server::bind(&*vo_common::net::local(LISTEN)) {
        Ok(server) => server,
        Err(error) => {
            log(&format!("Couldn't listen on {LISTEN}: {error}"));
            return 1;
        }
    };
    log(&format!("Listening on {LISTEN}"));
    let service = Arc::new(Service { catalog, jobs });
    server.serve_replies(move |request| service.answer(request));
    0
}

impl Service {
    fn answer(&self, request: &mut Request) -> Reply {
        match request.method() {
            "GET" => self.get(request),
            "POST" => self.post(request).unwrap_or_else(|refusal| refusal.reply()),
            method => unsupported(method),
        }
    }

    fn get(&self, request: &Request) -> Reply {
        let route = route(request.path());
        if route == ["addons", "spoolman"] {
            return match spoolman::status(None) {
                Ok(status) => Reply::json(200, &status),
                Err(refusal) => refusal.reply(),
            };
        }
        if route != ["addons"] {
            return Reply::error(404, "Not found.");
        }
        // Before the list, which a finished job loads again before it is reported finished.
        let job = self.jobs.current();
        let (mut entries, error) = self.catalog.entries();
        catalog::service_states(&mut entries);
        for entry in &mut entries {
            let id = entry.get("id").and_then(Value::as_str).unwrap_or("").to_string();
            let installed = matches!(
                entry.get("state").and_then(Value::as_str),
                Some("installed" | "update_available")
            );
            let status = if installed { remote::status(&id) } else { None };
            entry.insert("status".into(), status.unwrap_or(Value::Null));
        }
        let mut body = Map::new();
        body.insert("busy".into(), json!(job.as_ref().is_some_and(jobs::running)));
        body.insert(
            "printer_busy".into(),
            json!(shown_print_state().is_some_and(|status| busy_state(&status))),
        );
        body.insert(
            "addons".into(),
            Value::Array(entries.into_iter().map(Value::Object).collect()),
        );
        body.insert("job".into(), job.map_or(Value::Null, Value::Object));
        if let Some(error) = error {
            body.insert("error".into(), json!(error));
        }
        Reply::json(200, &Value::Object(body))
    }

    fn post(&self, request: &mut Request) -> Result<Reply, Refusal> {
        let body = ACTION_CHECK.check(request)?;
        let route = route(request.path());
        if route.len() != 3 || route[0] != "addons" || !addon_id(&route[1]) {
            return Err(Refusal::status(404, "Not found."));
        }
        let (addon, action) = (route[1].as_str(), route[2].as_str());
        if (addon, action) == ("spoolman", "configure") {
            return Ok(Reply::json(200, &self.jobs.configure_spoolman(&body)?));
        }
        if let Some(answer) = remote::action(addon, action, &body) {
            return Ok(Reply::json(200, &answer?));
        }
        if !ACTIONS.contains(&action) {
            return Err(Refusal::status(404, "Not found."));
        }
        if !self
            .catalog
            .entries()
            .0
            .iter()
            .any(|entry| entry.get("id").and_then(Value::as_str) == Some(addon))
        {
            return Err(Refusal::status(404, &format!("Unknown add-on: {addon}")));
        }
        if action != "remove" && printer_busy() {
            return Err(Refusal::conflict(
                "Add-ons can be changed only while the printer isn't printing or calibrating.",
            ));
        }
        let job = self.jobs.start(addon, action, &options(action, &body)?)?;
        Ok(Reply::json(202, &json!({ "job": job })))
    }
}

/// The API path's parts after `api/` (nginx strips its `/vo-addons/` prefix), without empty ones; none for another path.
fn route(path: &str) -> Vec<String> {
    let mut parts = path.trim_matches('/').split('/');
    if parts.next() != Some("api") {
        return Vec::new();
    }
    parts.filter(|part| !part.is_empty()).map(str::to_string).collect()
}

/// An add-on ID as addons.sh names them: a lower-case letter, then up to 31 lower-case letters, digits, or dashes.
fn addon_id(text: &str) -> bool {
    let bytes = text.as_bytes();
    (1..=32).contains(&bytes.len())
        && bytes[0].is_ascii_lowercase()
        && bytes
            .iter()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || *byte == b'-')
}

/// addons.sh options for a request: a relink may name the server to link to.
fn options(action: &str, body: &Map<String, Value>) -> Result<Vec<String>, Refusal> {
    let server = match body.get("server") {
        None | Some(Value::Null) => return Ok(Vec::new()),
        Some(server) => server,
    };
    match server.as_str() {
        Some(text)
            if action == "relink"
                && !vo_common::pytext::strip(text).is_empty()
                && text.chars().count() <= MAX_SERVER_URL =>
        {
            Ok(vec![format!("--server={}", vo_common::pytext::strip(text))])
        }
        _ => Err(Refusal::status(400, "Invalid server address.")),
    }
}

/// The answer Python 3.9's `BaseHTTPRequestHandler` gave a method it has no handler for, its status named as the enum.
pub(crate) fn unsupported(method: &str) -> Reply {
    let message = format!("Unsupported method ({})", html_escape(&format!("'{method}'")));
    let page = format!(
        "<!DOCTYPE HTML PUBLIC \"-//W3C//DTD HTML 4.01//EN\"\n        \"http://www.w3.org/TR/html4/strict.dtd\">\n\
         <html>\n    <head>\n        <meta http-equiv=\"Content-Type\" content=\"text/html;charset=utf-8\">\n\
         \x20       <title>Error response</title>\n    </head>\n    <body>\n        <h1>Error response</h1>\n\
         \x20       <p>Error code: 501</p>\n        <p>Message: {message}.</p>\n\
         \x20       <p>Error code explanation: HTTPStatus.NOT_IMPLEMENTED - Server does not support this operation.</p>\n    </body>\n</html>\n"
    );
    let body = if method == "HEAD" {
        Vec::new()
    } else {
        page.into_bytes()
    };
    Reply::bytes(501, "text/html;charset=utf-8", body).header("Connection", "close")
}

/// `html.escape(text, quote=False)`.
fn html_escape(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn routes_are_the_parts_after_api() {
        assert_eq!(route("/api/addons/"), ["addons"]);
        assert_eq!(route("//api//addons/obico//install"), ["addons", "obico", "install"]);
        assert!(route("/addons").is_empty());
        assert!(route("/").is_empty());
    }

    #[test]
    fn addon_ids_are_short_lower_case_names() {
        assert!(addon_id("octoeverywhere"));
        assert!(addon_id("a1-b"));
        assert!(!addon_id("Obico"));
        assert!(!addon_id("1a"));
        assert!(!addon_id(""));
        assert!(!addon_id(&"a".repeat(33)));
        assert!(addon_id(&"a".repeat(32)));
    }

    #[test]
    fn prints_and_calibrations_are_busy_but_heaters_arent() {
        let status =
            |print: &str, idle: &str| json!({"print_stats": {"state": print}, "idle_timeout": {"state": idle}});
        assert!(busy_state(&status("printing", "Printing")));
        assert!(busy_state(&status("paused", "Idle")));
        assert!(busy_state(&status("standby", "Printing")));
        assert!(!busy_state(&status("standby", "Ready")));
        assert!(!busy_state(&json!([])));
        assert!(!busy_state(&json!({"print_stats": "printing"})));
    }
}
