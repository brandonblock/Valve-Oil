//! The printer's time zone: what it is and the zones it knows (`GET api/time-zone`), and setting it as root through
//! systemd-run (`POST api/time-zone`), as Valve Oil UI and the VO screen do.
//!
//! Every set writes the record installer/runtime/printer_time_zone.py also writes, `.vo_time_zone.json` in
//! printer_data: the zone the printer had before Valve Oil first set it (`original`, which uninstall puts back), the
//! zone last set, and where it came from. The first set keeps `original`, and every later one keeps it as it was.

use std::path::Path;
use std::sync::OnceLock;
use std::time::Duration;

use serde_json::{json, Map, Value};
use vo_common::root::{self, AsRoot};
use vo_common::{command, pyjson, tz};

use super::util::{host, log, read_json, replace_file, Object, MAX_BODY};
use super::wifi::ROOT_REFUSED;
use super::Refusal;

pub const RECORD_FILE: &str = "/home/qidi/printer_data/.vo_time_zone.json";
/// Where a zone came from: the install's lookup, a browser's zone posted with an update window, or an operator's pick.
pub const SOURCES: [&str; 3] = ["lookup", "browser", "operator"];
const SET_TIMEOUT: Duration = Duration::from_secs(30);

/// Valve Oil's record of setting the zone.
#[derive(Clone, Debug, PartialEq)]
pub struct Record {
    pub original: String,
    pub zone: String,
    pub source: String,
}

pub fn record() -> Option<Record> {
    let Some(Value::Object(data)) = read_json(RECORD_FILE, MAX_BODY) else {
        return None;
    };
    let text = |key: &str| data.get(key).and_then(Value::as_str).map(str::to_string);
    Some(Record {
        original: text("original").filter(|name| tz::plausible_name(name))?,
        zone: text("zone")?,
        source: text("source").filter(|source| SOURCES.contains(&source.as_str()))?,
    })
}

/// The printer's zone now, `Etc/UTC` when it has none.
pub fn current() -> String {
    tz::printer_zone_name().unwrap_or_else(|| tz::UTC.to_string())
}

/// Where the printer's zone came from, while it is still the zone Valve Oil last set.
pub fn source(current: &str) -> Option<String> {
    record()
        .filter(|record| record.zone == current)
        .map(|record| record.source)
}

/// Whether an install, or a browser's zone posted with a window, may still set the zone: the printer is on UTC and
/// Valve Oil never set it.
pub fn unset() -> bool {
    tz::is_utc(tz::printer_zone_name().as_deref()) && !host(RECORD_FILE).exists()
}

fn zones() -> &'static [String] {
    static ZONES: OnceLock<Vec<String>> = OnceLock::new();
    ZONES.get_or_init(tz::zone_names)
}

/// `GET api/time-zone`: the zone, where it came from, and every zone an operator picks from.
pub fn body() -> Value {
    let zone = current();
    let mut map = Map::new();
    map.insert("source".into(), json!(source(&zone)));
    map.insert("zone".into(), json!(zone));
    map.insert("zones".into(), json!(zones()));
    Value::Object(map)
}

/// `POST api/time-zone {"zone": "..."}`, an operator's pick.
pub fn post(body: &Object) -> Result<Value, Refusal> {
    let name = match (body.len(), body.get("zone")) {
        (1, Some(Value::String(name))) => name,
        _ => {
            return Err(Refusal::request(
                400,
                "Expected {\"zone\": \"<IANA name>\"}, such as {\"zone\": \"America/Chicago\"}.",
            ))
        }
    };
    set(name, "operator")?;
    Ok(self::body())
}

/// Set the printer's zone to `name` and record it as from `source`.
pub fn set(name: &str, source: &str) -> Result<(), Refusal> {
    if tz::zone(name).is_none() {
        return Err(Refusal::request(
            400,
            &format!("{name} isn't a time zone this printer knows."),
        ));
    }
    let before = current();
    let argv = AsRoot::new().command(&["timedatectl", "set-timezone", name]);
    let args: Vec<&str> = argv[1..].iter().map(String::as_str).collect();
    let done = command::run_in(Path::new(&argv[0]), &args, None, None, SET_TIMEOUT).ok();
    if !done.as_ref().is_some_and(|done| done.success()) {
        let refused = done
            .as_ref()
            .is_some_and(|done| !done.timed_out && root::refused(&done.stderr));
        let detail = done
            .as_ref()
            .map(|done| done.stderr.trim().to_string())
            .unwrap_or_default();
        log(&format!("Setting the time zone to {name} failed: {detail}"));
        return Err(Refusal::request(
            500,
            if refused {
                ROOT_REFUSED
            } else {
                "The time zone couldn't be set."
            },
        ));
    }
    let original = record().map_or(before.clone(), |record| record.original);
    let saved = json!({"original": original, "zone": name, "source": source});
    if let Err(error) = replace_file(
        &host(RECORD_FILE),
        &(pyjson::dumps_indented(&saved, 2, true) + "\n"),
        0o644,
        false,
    ) {
        log(&format!("The time zone record couldn't be written: {error}"));
    }
    log(&format!("Time zone {before} -> {name} ({source})"));
    super::clock::zone_changed();
    Ok(())
}
