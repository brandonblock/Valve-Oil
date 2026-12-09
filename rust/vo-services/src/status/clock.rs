//! The printer's 12- or 24-hour clock, which Valve Oil UI, the VO screen, and Fluidd show times in: Fluidd's own time
//! format, `uiSettings.general.timeFormat` in Moonraker's `fluidd` namespace (`hours12` is 12-hour; `iso`, `hours24`,
//! and no value at all are 24-hour).
//!
//! While the clock follows the printer's time zone, Valve Oil sets it from the zone's country: `hours12` where that
//! country's usual clock is 12-hour, else no value, so Fluidd's own default stays. It stops following when an operator
//! picks 12-hour or 24-hour (`POST api/clock`), or when the value becomes one Valve Oil didn't write, as a pick in
//! Fluidd's settings makes it. The record, `.vo_clock.json` in printer_data, says whether it follows and what Valve Oil
//! last wrote; without one the clock follows and Valve Oil wrote nothing, and it is written only once that changes. installer/runtime/uninstall.py reads it to
//! take back a value Valve Oil wrote.
//!
//! Settling runs every [`SETTLE_EVERY_SECONDS`] on a thread of its own ([`start`]), so the clock follows the zone with no
//! display open, and when the status is read, with Moonraker's value read at most every [`READ_EVERY_SECONDS`].

use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{pyjson, tz};

use super::live::{self, quote};
use super::util::{host, log, read_json, replace_file, Object, MAX_BODY};
use super::Refusal;

pub const RECORD_FILE: &str = "/home/qidi/printer_data/.vo_clock.json";
const NAMESPACE: &str = "fluidd";
const KEY: &str = "uiSettings.general.timeFormat";
pub const TWELVE: &str = "hours12";
const TWENTY_FOUR: &str = "hours24";
/// Fluidd's time formats, as its `TimeFormats` names them.
const FORMATS: [&str; 3] = ["iso", "hours12", "hours24"];
/// How often Fluidd's value is read, at most.
const READ_EVERY_SECONDS: f64 = 30.0;
/// How often the clock settles with nobody reading the status.
const SETTLE_EVERY_SECONDS: f64 = 60.0;
const TIMEOUT: Duration = Duration::from_secs(3);
const NO_ANSWER: &str = "Moonraker didn't answer, so the clock wasn't changed.";

/// Whether the clock follows the time zone, and the value Valve Oil last wrote (None: no value).
#[derive(Clone, Debug, PartialEq)]
pub struct Record {
    pub follows: bool,
    pub wrote: Option<String>,
}

impl Default for Record {
    fn default() -> Record {
        Record {
            follows: true,
            wrote: None,
        }
    }
}

impl Record {
    fn read() -> Record {
        let Some(Value::Object(data)) = read_json(RECORD_FILE, MAX_BODY) else {
            return Record::default();
        };
        let wrote = match data.get("wrote") {
            Some(Value::String(value)) if FORMATS.contains(&value.as_str()) => Some(value.clone()),
            _ => None,
        };
        Record {
            follows: data.get("follows").and_then(Value::as_bool).unwrap_or(true),
            wrote,
        }
    }

    fn save(&self) {
        let saved = json!({"follows": self.follows, "wrote": self.wrote});
        if let Err(error) = replace_file(
            &host(RECORD_FILE),
            &(pyjson::dumps_indented(&saved, 2, true) + "\n"),
            0o644,
            false,
        ) {
            log(&format!("The clock record couldn't be written: {error}"));
        }
    }
}

/// A change to Fluidd's value: write it, or remove it (None).
type Change = Option<&'static str>;

/// The value the zone's country gives.
fn wanted(country: Option<&str>) -> Option<&'static str> {
    country.filter(|country| tz::twelve_hour(country)).map(|_| TWELVE)
}

/// Settling: the record to keep and the change to make, from the record, Fluidd's value, and the zone's country.
fn plan(mut record: Record, value: Option<&str>, country: Option<&str>) -> (Record, Option<Change>) {
    if record.follows && value != record.wrote.as_deref() {
        // Something other than Valve Oil set it.
        record.follows = false;
    }
    if !record.follows {
        return (record, None);
    }
    let want = wanted(country);
    record.wrote = want.map(str::to_string);
    (record, (want != value).then_some(want))
}

/// An operator's pick: "zone", "12", or "24".
fn pick(choice: &str, value: Option<&str>, country: Option<&str>) -> (Record, Option<Change>) {
    match choice {
        "zone" => plan(
            Record {
                follows: true,
                wrote: value.map(str::to_string),
            },
            value,
            country,
        ),
        "12" => (
            Record {
                follows: false,
                wrote: None,
            },
            (value != Some(TWELVE)).then_some(Some(TWELVE)),
        ),
        _ => {
            let kept = matches!(value, Some("iso") | Some(TWENTY_FOUR));
            (
                Record {
                    follows: false,
                    wrote: None,
                },
                (!kept).then_some(Some(TWENTY_FOUR)),
            )
        }
    }
}

/// Fluidd's value as last read, and when.
struct Seen {
    at: Option<Instant>,
    /// None until Moonraker has answered once.
    value: Option<Option<String>>,
}

static SEEN: Mutex<Seen> = Mutex::new(Seen { at: None, value: None });

fn item_path() -> String {
    format!("/server/database/item?namespace={NAMESPACE}&key={}", quote(KEY))
}

/// Fluidd's value: Some(None) when it has none, None when Moonraker didn't answer.
fn read_value() -> Option<Option<String>> {
    match live::moonraker().get_json(&item_path(), TIMEOUT) {
        Ok(answer) => Some(answer["result"]["value"].as_str().map(str::to_string)),
        // Moonraker answers 404 for a key it doesn't hold.
        Err(vo_moonraker::http::Error::Status(404, _)) => Some(None),
        Err(_) => None,
    }
}

fn apply(change: Change) -> bool {
    let client = live::moonraker();
    let done = match change {
        Some(value) => client
            .post_json(
                "/server/database/item",
                Some(&json!({"namespace": NAMESPACE, "key": KEY, "value": value})),
                TIMEOUT,
            )
            .map(|_| ()),
        None => match client.delete_json(&item_path(), TIMEOUT) {
            Err(vo_moonraker::http::Error::Status(404, _)) => Ok(()),
            other => other.map(|_| ()),
        },
    };
    if let Err(error) = &done {
        log(&format!("Fluidd's time format couldn't be changed: {error}"));
    }
    done.is_ok()
}

fn country() -> Option<String> {
    tz::printer_zone_name().and_then(|zone| tz::country(&zone))
}

fn block(record: &Record, value: Option<&Option<String>>, country: Option<&str>) -> Value {
    let twelve = value.is_some_and(|value| value.as_deref() == Some(TWELVE));
    let zone_twelve = wanted(country).is_some();
    json!({
        "hours": if twelve { 12 } else { 24 },
        "follows_zone": record.follows,
        "country": country,
        "zone_hours": if zone_twelve { 12 } else { 24 },
    })
}

/// Settle now and every [`SETTLE_EVERY_SECONDS`] after.
pub fn start() {
    let started = std::thread::Builder::new().name("clock".into()).spawn(|| loop {
        status();
        std::thread::sleep(vo_common::clock::seconds(SETTLE_EVERY_SECONDS));
    });
    if let Err(error) = started {
        log(&format!("Couldn't start the clock: {error}"));
    }
}

/// The printer's zone changed here: settle at the next status read.
pub fn zone_changed() {
    SEEN.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).at = None;
}

/// Settle the clock and give the status's `clock` block: `{"hours": 12|24, "follows_zone", "country", "zone_hours"}`,
/// where `zone_hours` is the clock the zone gives.
pub fn status() -> Value {
    let mut seen = SEEN.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let country = country();
    if seen
        .at
        .is_none_or(|at| at.elapsed() >= vo_common::clock::seconds(READ_EVERY_SECONDS))
    {
        seen.at = Some(Instant::now());
        if let Some(value) = read_value() {
            seen.value = Some(value);
            let before = Record::read();
            let (record, change) = plan(
                before.clone(),
                seen.value.as_ref().and_then(Option::as_deref),
                country.as_deref(),
            );
            let applied = match change {
                Some(change) if apply(change) => {
                    log(&format!(
                        "Clock {} from the time zone ({})",
                        if change == Some(TWELVE) { "12-hour" } else { "24-hour" },
                        country.as_deref().unwrap_or("no country")
                    ));
                    seen.value = Some(change.map(str::to_string));
                    true
                }
                Some(_) => false,
                None => true,
            };
            if applied && record != before {
                record.save();
            }
        }
    }
    block(&Record::read(), seen.value.as_ref(), country.as_deref())
}

/// `POST api/clock {"clock": "zone"|"12"|"24"}`.
pub fn post(body: &Object) -> Result<Value, Refusal> {
    let choice = match (body.len(), body.get("clock").and_then(Value::as_str)) {
        (1, Some(choice @ ("zone" | "12" | "24"))) => choice,
        _ => {
            return Err(Refusal::request(
                400,
                "Expected {\"clock\": \"zone\"}, \"12\", or \"24\".",
            ))
        }
    };
    let mut seen = SEEN.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let Some(value) = read_value() else {
        return Err(Refusal::request(503, NO_ANSWER));
    };
    let country = country();
    let (record, change) = pick(choice, value.as_deref(), country.as_deref());
    let value = match change {
        Some(change) => {
            if !apply(change) {
                return Err(Refusal::request(503, NO_ANSWER));
            }
            change.map(str::to_string)
        }
        None => value,
    };
    record.save();
    log(&format!("Clock set to {choice}"));
    seen.at = Some(Instant::now());
    seen.value = Some(value);
    Ok(json!({"clock": block(&record, seen.value.as_ref(), country.as_deref())}))
}

/// The support bundle's printer details line.
pub fn details() -> String {
    let clock = status();
    let seen = SEEN.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    details_line(seen.value.as_ref(), &clock)
}

fn details_line(value: Option<&Option<String>>, clock: &Value) -> String {
    let Some(value) = value else {
        return "Clock: unknown, Moonraker didn't answer".into();
    };
    let hours = clock["hours"].as_i64().unwrap_or(24);
    if clock["follows_zone"] == json!(true) {
        let country = clock["country"].as_str().unwrap_or("no country");
        return format!("Clock: {hours}-hour, from the time zone ({country})");
    }
    let raw = match value.as_deref() {
        None => "unset",
        Some(raw) if FORMATS.contains(&raw) => raw,
        Some(_) => "other",
    };
    format!("Clock: {hours}-hour, chosen ({raw})")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn following(wrote: Option<&str>) -> Record {
        Record {
            follows: true,
            wrote: wrote.map(str::to_string),
        }
    }

    #[test]
    fn a_us_printer_that_never_set_it_gets_12_hours() {
        assert_eq!(
            plan(Record::default(), None, Some("US")),
            (following(Some(TWELVE)), Some(Some(TWELVE)))
        );
        // Then nothing changes.
        assert_eq!(
            plan(following(Some(TWELVE)), Some(TWELVE), Some("US")),
            (following(Some(TWELVE)), None)
        );
    }

    #[test]
    fn a_24_hour_country_or_no_country_writes_nothing() {
        assert_eq!(plan(Record::default(), None, Some("DE")), (following(None), None));
        assert_eq!(plan(Record::default(), None, None), (following(None), None));
    }

    #[test]
    fn a_value_set_before_is_a_choice() {
        let chosen = Record {
            follows: false,
            wrote: None,
        };
        assert_eq!(plan(Record::default(), Some("iso"), Some("US")), (chosen.clone(), None));
        // Fluidd changed it after Valve Oil wrote it.
        let (record, change) = plan(following(Some(TWELVE)), Some(TWENTY_FOUR), Some("US"));
        assert_eq!((record.follows, change), (false, None));
        // A choice stays when the zone moves.
        assert_eq!(plan(chosen.clone(), Some(TWENTY_FOUR), Some("US")).1, None);
    }

    #[test]
    fn following_a_zone_to_a_24_hour_country_removes_the_value() {
        assert_eq!(
            plan(following(Some(TWELVE)), Some(TWELVE), Some("DE")),
            (following(None), Some(None))
        );
    }

    #[test]
    fn the_details_line() {
        let following = json!({"hours": 12, "follows_zone": true, "country": "US"});
        let value = Some(TWELVE.to_string());
        assert_eq!(
            details_line(Some(&value), &following),
            "Clock: 12-hour, from the time zone (US)"
        );
        let utc = json!({"hours": 24, "follows_zone": true, "country": null});
        assert_eq!(
            details_line(Some(&None), &utc),
            "Clock: 24-hour, from the time zone (no country)"
        );
        let chosen = json!({"hours": 24, "follows_zone": false, "country": "US"});
        assert_eq!(
            details_line(Some(&Some("iso".into())), &chosen),
            "Clock: 24-hour, chosen (iso)"
        );
        assert_eq!(
            details_line(Some(&Some("<b>".into())), &chosen),
            "Clock: 24-hour, chosen (other)"
        );
        assert_eq!(details_line(None, &chosen), "Clock: unknown, Moonraker didn't answer");
    }

    #[test]
    fn picks() {
        let chosen = Record {
            follows: false,
            wrote: None,
        };
        assert_eq!(pick("12", None, Some("DE")), (chosen.clone(), Some(Some(TWELVE))));
        assert_eq!(pick("12", Some(TWELVE), Some("DE")), (chosen.clone(), None));
        assert_eq!(
            pick("24", Some(TWELVE), Some("US")),
            (chosen.clone(), Some(Some(TWENTY_FOUR)))
        );
        assert_eq!(pick("24", None, Some("US")), (chosen.clone(), Some(Some(TWENTY_FOUR))));
        assert_eq!(pick("24", Some("iso"), Some("US")), (chosen.clone(), None));
        // From time zone takes the value as it is, then settles from the zone.
        assert_eq!(
            pick("zone", Some(TWENTY_FOUR), Some("US")),
            (following(Some(TWELVE)), Some(Some(TWELVE)))
        );
        assert_eq!(pick("zone", Some(TWELVE), Some("DE")), (following(None), Some(None)));
        assert_eq!(pick("zone", Some("iso"), Some("DE")), (following(None), Some(None)));
    }
}
