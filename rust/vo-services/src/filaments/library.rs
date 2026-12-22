//! The library database, `installer/filaments/schema.sql`, which the installer creates: the `merged` view read, and the
//! `operator` table and `meta`'s report flag written. The service never creates tables.
//!
//! - `shipped` holds the release's filaments, each with the canonical hash of its values.
//! - `operator` holds the operator's edits of shipped filaments (`edited`, with the hash of the shipped values they
//!   were made from), their own filaments (`own`), and shipped filaments a later release dropped that are still kept
//!   (`retired`).
//! - `merged` lists what every reader offers, in order.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::time::Duration;

use rusqlite::{params, Connection, OpenFlags, OptionalExtension, TransactionBehavior};
use serde_json::{json, Map, Value};

/// The letters of the operator's own IDs, in the order they're taken (`QFJ00` to `QFM99`). Neither QIDI's families nor
/// the vendor catalog use them.
const OWN_LETTERS: [char; 3] = ['J', 'K', 'M'];
/// The longest filament name taken.
const MAX_NAME: usize = 100;
/// The highest nozzle temperature an entry may name.
const MAX_NOZZLE: i64 = 500;
/// The longest value list an entry may hold.
const MAX_LIST: usize = 16;
/// Fields every saved entry has, besides the ID, vendor, type, and nozzle temperatures. QIDI's lists and the vendor
/// catalog have them all; other `filament_dev_*` fields are checked when present.
const REQUIRED_LISTS: [&str; 6] = [
    "box_temperature_range_low",
    "box_temperature_range_high",
    "filament_dev_ams_drying_temperature",
    "filament_dev_ams_drying_time",
    "filament_dev_chamber_drying_bed_temperature",
    "filament_dev_chamber_drying_time",
];

/// A row of the `merged` view.
#[derive(Clone, Debug, PartialEq)]
pub struct Filament {
    pub id: String,
    pub name: String,
    pub entry: Map<String, Value>,
    pub origin: String,
}

/// Why a request was refused, answered as the Contract's error bodies.
#[derive(Debug, PartialEq)]
pub enum Refusal {
    /// The database couldn't be opened or read.
    Unavailable(String),
    Invalid(String),
    NameTaken(String),
    IdTaken(String),
    InUse(Vec<String>),
    NotFound(String),
}

impl Refusal {
    pub fn answer(&self) -> (u16, Value) {
        match self {
            Refusal::Unavailable(detail) => (503, json!({"error": "unavailable", "detail": detail})),
            Refusal::Invalid(detail) => (400, json!({"error": "invalid", "detail": detail})),
            Refusal::NameTaken(detail) => (400, json!({"error": "name_taken", "detail": detail})),
            Refusal::IdTaken(detail) => (400, json!({"error": "id_taken", "detail": detail})),
            Refusal::InUse(slots) => (409, json!({"error": "in_use", "slots": slots})),
            Refusal::NotFound(detail) => (404, json!({"error": "not_found", "detail": detail})),
        }
    }
}

impl From<rusqlite::Error> for Refusal {
    fn from(error: rusqlite::Error) -> Refusal {
        Refusal::Unavailable(error.to_string())
    }
}

fn invalid(detail: impl Into<String>) -> Refusal {
    Refusal::Invalid(detail.into())
}

/// The database, read and write but never created, with the Contract's busy timeout.
pub fn open(path: &Path) -> Result<Connection, Refusal> {
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let connection = Connection::open_with_flags(path, flags)?;
    connection.busy_timeout(Duration::from_millis(5000))?;
    Ok(connection)
}

/// The `merged` view in its order. A row whose entry isn't a JSON object is left out, as no reader could use it.
pub fn merged(connection: &Connection) -> Result<Vec<Filament>, Refusal> {
    let mut statement = connection.prepare("SELECT id, name, entry, origin FROM merged")?;
    let rows = statement.query_map([], |row| {
        Ok((
            row.get::<_, String>(0)?,
            row.get::<_, String>(1)?,
            row.get::<_, String>(2)?,
            row.get::<_, String>(3)?,
        ))
    })?;
    let mut out = Vec::new();
    for row in rows {
        let (id, name, entry, origin) = row?;
        match serde_json::from_str::<Value>(&entry) {
            Ok(Value::Object(entry)) => out.push(Filament {
                id,
                name,
                entry,
                origin,
            }),
            _ => super::log(&format!(
                "Filament {id} ({name}) has an entry that isn't a JSON object; left out"
            )),
        }
    }
    Ok(out)
}

/// The QIDI shape: the merged view as one object of display name to entry, in view order.
pub fn qidi_shape(filaments: Vec<Filament>) -> Value {
    let named = |filament: Filament| (filament.name, Value::Object(filament.entry));
    Value::Object(filaments.into_iter().map(named).collect())
}

/// The QIDI shape's text, indented as QIDI's own `filament-0.4.json` is.
pub fn qidi_text(filaments: Vec<Filament>) -> String {
    let mut text = vo_common::pyjson::dumps_indented(&qidi_shape(filaments), 4, false);
    text.push('\n');
    text
}

/// The nozzle maximum QIDI's flows heat to, `int(nozzle_temperature[1])` as Python reads it: a whole number, a float
/// cut to one, or whole-number text.
pub fn nozzle_max(entry: &Map<String, Value>) -> Option<i64> {
    match entry.get("nozzle_temperature")?.as_array()?.get(1)? {
        Value::Number(number) => number.as_i64().or_else(|| {
            number
                .as_f64()
                .filter(|value| value.is_finite())
                .map(|value| value.trunc() as i64)
        }),
        Value::String(text) => text.trim().parse().ok(),
        _ => None,
    }
}

/// What QIDI's touchscreen app and Fluidd's pickers are offered, in library order: the filaments whose nozzle maximum
/// the extruder's `max_temp` reaches, and every filament a saved slot holds, so it still resolves. Without `max_temp`,
/// or for an entry whose maximum doesn't read, the filament is kept.
pub fn offered(mut filaments: Vec<Filament>, max_temp: Option<f64>, held: &BTreeSet<String>) -> Vec<Filament> {
    filaments.retain(|filament| {
        held.contains(&filament.id)
            || match (nozzle_max(&filament.entry), max_temp) {
                (Some(nozzle), Some(max)) => nozzle as f64 <= max,
                _ => true,
            }
    });
    filaments
}

/// The touchscreen copy's text, which `/api/qidi.json` also serves: [`offered`] in the QIDI shape.
pub fn copy_text(filaments: Vec<Filament>, max_temp: Option<f64>, held: &BTreeSet<String>) -> String {
    qidi_text(offered(filaments, max_temp, held))
}

struct Shipped {
    position: i64,
    name: String,
    /// As stored: only the entries of edited filaments are looked into.
    entry: String,
    hash: String,
}

impl Shipped {
    fn entry(&self) -> Map<String, Value> {
        serde_json::from_str(&self.entry).unwrap_or_default()
    }
}

fn shipped(connection: &Connection) -> Result<HashMap<String, Shipped>, Refusal> {
    let mut statement = connection.prepare("SELECT id, position, name, entry, hash FROM shipped")?;
    let rows = statement.query_map([], |row| {
        Ok((
            row.get::<_, String>(0)?,
            row.get::<_, i64>(1)?,
            row.get::<_, String>(2)?,
            row.get::<_, String>(3)?,
            row.get::<_, String>(4)?,
        ))
    })?;
    let mut out = HashMap::new();
    for row in rows {
        let (id, position, name, entry, hash) = row?;
        out.insert(
            id,
            Shipped {
                position,
                name,
                entry,
                hash,
            },
        );
    }
    Ok(out)
}

struct Operator {
    origin: String,
    base_hash: Option<String>,
}

fn operator(connection: &Connection) -> Result<HashMap<String, Operator>, Refusal> {
    let mut statement = connection.prepare("SELECT id, origin, base_hash FROM operator")?;
    let rows = statement.query_map([], |row| {
        Ok((
            row.get::<_, String>(0)?,
            row.get::<_, String>(1)?,
            row.get::<_, Option<String>>(2)?,
        ))
    })?;
    let mut out = HashMap::new();
    for row in rows {
        let (id, origin, base_hash) = row?;
        out.insert(id, Operator { origin, base_hash });
    }
    Ok(out)
}

fn meta(connection: &Connection, key: &str) -> Result<Option<String>, Refusal> {
    Ok(connection
        .query_row("SELECT value FROM meta WHERE key = ?1", [key], |row| row.get(0))
        .optional()?)
}

/// What a saved Box slot or the external spool holds: `filament_slotN` from Klipper's `save_variables` file, whose
/// values are Python literals (`'QFA00'`), as (N, ID) in slot order.
pub fn slot_filaments(text: &str) -> Vec<(u32, String)> {
    let mut out = Vec::new();
    let mut in_variables = false;
    for line in text.lines() {
        let line = line.trim();
        if line.starts_with('[') {
            in_variables = line.eq_ignore_ascii_case("[variables]");
            continue;
        }
        let Some((key, value)) = line.split_once(['=', ':']) else {
            continue;
        };
        let Some(slot) = key
            .trim()
            .to_ascii_lowercase()
            .strip_prefix("filament_slot")
            .and_then(|n| n.parse().ok())
        else {
            continue;
        };
        if !in_variables {
            continue;
        }
        let value = value.trim();
        let unquoted = ['\'', '"']
            .into_iter()
            .find_map(|quote| value.strip_prefix(quote)?.strip_suffix(quote));
        out.push((slot, unquoted.unwrap_or(value).to_string()));
    }
    out.sort_by_key(|(slot, _)| *slot);
    out
}

/// The slots holding `id`, as `slotN`.
fn in_use(slots: &[(u32, String)], id: &str) -> Vec<String> {
    slots
        .iter()
        .filter(|(_, held)| held == id)
        .map(|(slot, _)| format!("slot{slot}"))
        .collect()
}

/// The first free ID of `QFJ00` to `QFJ99`, then `QFK..`, then `QFM..`.
pub fn allocate(taken: &HashSet<&str>) -> Option<String> {
    OWN_LETTERS
        .iter()
        .flat_map(|letter| (0..100).map(move |number| format!("QF{letter}{number:02}")))
        .find(|id| !taken.contains(id.as_str()))
}

/// Every ID a new filament can't take: the merged view's, every row's in the tables, and every ID a release shipped.
fn taken_ids<'a>(
    filaments: &'a [Filament],
    shipped: &'a HashMap<String, Shipped>,
    operator: &'a HashMap<String, Operator>,
    registry: &'a BTreeSet<String>,
) -> HashSet<&'a str> {
    filaments
        .iter()
        .map(|filament| filament.id.as_str())
        .chain(shipped.keys().map(String::as_str))
        .chain(operator.keys().map(String::as_str))
        .chain(registry.iter().map(String::as_str))
        .collect()
}

/// The report's `time`, which `report_dismissed` records, so a later install's report shows again.
fn report_time(report: &Value) -> String {
    match report.get("time") {
        Some(Value::String(time)) => time.clone(),
        Some(Value::Null) | None => String::new(),
        Some(time) => time.to_string(),
    }
}

/// `GET /api/library`.
pub fn library(
    connection: &Connection,
    registry: &BTreeSet<String>,
    slots: &[(u32, String)],
) -> Result<Value, Refusal> {
    let filaments = merged(connection)?;
    let shipped = shipped(connection)?;
    let operator = operator(connection)?;
    let report = meta(connection, "report")?.and_then(|text| serde_json::from_str::<Value>(&text).ok());
    let dismissed = meta(connection, "report_dismissed")?;
    let report = report.filter(|report| dismissed.as_deref() != Some(report_time(report).as_str()));
    let next_id = allocate(&taken_ids(&filaments, &shipped, &operator, registry));
    let items: Vec<Value> = filaments
        .into_iter()
        .map(|filament| item(filament, &shipped, &operator, slots))
        .collect();
    Ok(json!({"filaments": items, "report": report, "next_id": next_id}))
}

fn item(
    filament: Filament,
    shipped: &HashMap<String, Shipped>,
    operator: &HashMap<String, Operator>,
    slots: &[(u32, String)],
) -> Value {
    let base = (filament.origin == "edited")
        .then(|| shipped.get(&filament.id))
        .flatten();
    let changed = base.is_some_and(|base| {
        operator
            .get(&filament.id)
            .and_then(|row| row.base_hash.as_deref())
            .is_some_and(|hash| hash != base.hash)
    });
    json!({
        "id": filament.id,
        "name": filament.name,
        "origin": filament.origin,
        "entry": Value::Object(filament.entry),
        "shipped": base.map(|base| json!({"name": base.name, "entry": base.entry()})),
        "shipped_changed": changed,
        "in_use": in_use(slots, &filament.id),
    })
}

/// The library's answer for one filament, as `/api/save` gives it back.
pub fn filament(connection: &Connection, slots: &[(u32, String)], id: &str) -> Result<Value, Refusal> {
    let filament = merged(connection)?
        .into_iter()
        .find(|filament| filament.id == id)
        .ok_or_else(|| Refusal::NotFound(format!("{id} isn't in the library")))?;
    Ok(item(filament, &shipped(connection)?, &operator(connection)?, slots))
}

/// A QIDI filament ID: `QF`, a capital, and two digits, the shape QIDI's `box2base` accepts.
pub fn is_filament_id(id: &str) -> bool {
    let bytes = id.as_bytes();
    bytes.len() == 5
        && bytes.starts_with(b"QF")
        && bytes[2].is_ascii_uppercase()
        && bytes[3].is_ascii_digit()
        && bytes[4].is_ascii_digit()
}

/// A display name as saved: trimmed, not empty, without control characters.
fn checked_name(value: Option<&Value>) -> Result<String, Refusal> {
    let name = value
        .and_then(Value::as_str)
        .ok_or_else(|| invalid("name must be text"))?
        .trim();
    if name.is_empty() {
        return Err(invalid("name is empty"));
    }
    if name.chars().count() > MAX_NAME {
        return Err(invalid(format!("name is longer than {MAX_NAME} characters")));
    }
    if name.chars().any(char::is_control) {
        return Err(invalid("name has a control character"));
    }
    Ok(name.to_string())
}

/// A number as text, as QIDI stores its temperatures and times: whole unless `decimal`, and not negative.
fn number_text(value: &Value, decimal: bool) -> bool {
    let Some(text) = value.as_str().map(str::trim) else {
        return false;
    };
    if text.is_empty() {
        return false;
    }
    if decimal {
        text.parse::<f64>()
            .is_ok_and(|number| number.is_finite() && number >= 0.0)
            && text.bytes().all(|byte| byte.is_ascii_digit() || byte == b'.')
    } else {
        text.bytes().all(|byte| byte.is_ascii_digit())
    }
}

/// An entry's values as QIDI stores them. Times may have decimals (`"12.0"`); temperatures and flags are whole.
pub fn check_entry(entry: &Map<String, Value>) -> Result<(), Refusal> {
    for key in ["filament_id", "filament_vendor", "type"] {
        match entry.get(key).and_then(Value::as_str) {
            Some(text) if !text.trim().is_empty() => {}
            _ => return Err(invalid(format!("{key} must be text that isn't empty"))),
        }
    }
    let nozzle = entry.get("nozzle_temperature").and_then(Value::as_array);
    let pair = nozzle.filter(|values| values.len() == 2).and_then(|values| {
        let whole = |value: &Value| {
            value
                .as_i64()
                .filter(|number| !value.is_f64() && (0..=MAX_NOZZLE).contains(number))
        };
        Some((whole(&values[0])?, whole(&values[1])?))
    });
    match pair {
        Some((low, high)) if low <= high => {}
        Some(_) => return Err(invalid("nozzle_temperature's minimum is above its maximum")),
        None => {
            return Err(invalid(format!(
                "nozzle_temperature must be two whole numbers from 0 to {MAX_NOZZLE}"
            )))
        }
    }
    for key in REQUIRED_LISTS {
        if !entry.contains_key(key) {
            return Err(invalid(format!("{key} is missing")));
        }
    }
    for (key, value) in entry {
        let list = key.starts_with("box_temperature_range_") || key.starts_with("filament_dev_");
        if list {
            let decimal = key.ends_with("_time");
            let fits = value.as_array().is_some_and(|values| {
                !values.is_empty() && values.len() <= MAX_LIST && values.iter().all(|v| number_text(v, decimal))
            });
            if !fits {
                return Err(invalid(format!("{key} must be a list of numbers as text")));
            }
        }
    }
    for key in ["chamber_temperatures", "filament_is_support"] {
        if !entry.get(key).is_some_and(|value| number_text(value, false)) {
            return Err(invalid(format!("{key} must be a whole number as text")));
        }
    }
    if !matches!(
        entry.get("filament_is_support").and_then(Value::as_str).map(str::trim),
        Some("0" | "1")
    ) {
        return Err(invalid("filament_is_support must be \"0\" or \"1\""));
    }
    Ok(())
}

/// `POST /api/save`: adds an own filament for a null ID, writes the edit of a shipped one, or updates an operator
/// row. Answers the saved filament's ID.
pub fn save(
    connection: &mut Connection,
    body: &Map<String, Value>,
    registry: &BTreeSet<String>,
) -> Result<String, Refusal> {
    let id = match body.get("id") {
        None | Some(Value::Null) => None,
        Some(Value::String(id)) if is_filament_id(id) => Some(id.clone()),
        Some(_) => return Err(invalid("id must be a filament ID such as QFJ00, or null")),
    };
    let name = checked_name(body.get("name"))?;
    let mut entry = match body.get("entry") {
        Some(Value::Object(entry)) => entry.clone(),
        _ => return Err(invalid("entry must be an object")),
    };
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let filaments = merged(&transaction)?;
    let shipped = shipped(&transaction)?;
    let operator = operator(&transaction)?;
    let saved = match id {
        None => {
            let id = allocate(&taken_ids(&filaments, &shipped, &operator, registry))
                .ok_or_else(|| invalid("every ID from QFJ00 to QFM99 is taken"))?;
            entry.insert("filament_id".into(), Value::String(id.clone()));
            check_entry(&entry)?;
            check_name_free(&filaments, &name, None)?;
            let position: i64 =
                transaction.query_row("SELECT COALESCE(MAX(position), -1) + 1 FROM operator", [], |row| {
                    row.get(0)
                })?;
            transaction.execute(
                "INSERT INTO operator (id, origin, position, name, entry, base_hash) VALUES (?1, 'own', ?2, ?3, ?4, NULL)",
                params![id, position, name, entry_text(&entry)],
            )?;
            id
        }
        Some(id) => {
            if entry.get("filament_id").and_then(Value::as_str) != Some(id.as_str()) {
                return Err(invalid(format!("entry.filament_id must be {id}")));
            }
            check_entry(&entry)?;
            check_name_free(&filaments, &name, Some(&id))?;
            let base = shipped.get(&id);
            let same_as_shipped = base.is_some_and(|base| base.name == name && base.entry() == entry);
            match (operator.get(&id), base) {
                // An edit put back to Valve Oil's values is Valve Oil's again.
                (Some(row), Some(_)) if row.origin == "edited" && same_as_shipped => {
                    transaction.execute("DELETE FROM operator WHERE id = ?1", [&id])?;
                }
                (Some(row), base) => {
                    let base_hash = match (row.origin.as_str(), base) {
                        ("edited", Some(base)) => Some(base.hash.clone()),
                        _ => row.base_hash.clone(),
                    };
                    transaction.execute(
                        "UPDATE operator SET name = ?2, entry = ?3, base_hash = ?4 WHERE id = ?1",
                        params![id, name, entry_text(&entry), base_hash],
                    )?;
                }
                (None, Some(_)) if same_as_shipped => {}
                (None, Some(base)) => {
                    transaction.execute(
                        "INSERT INTO operator (id, origin, position, name, entry, base_hash) VALUES (?1, 'edited', ?2, ?3, ?4, ?5)",
                        params![id, base.position, name, entry_text(&entry), base.hash],
                    )?;
                }
                (None, None) if registry.contains(&id) => {
                    return Err(Refusal::IdTaken(format!(
                        "{id} belongs to a filament another release shipped"
                    )))
                }
                (None, None) => return Err(Refusal::NotFound(format!("{id} isn't in the library"))),
            }
            id
        }
    };
    transaction.commit()?;
    Ok(saved)
}

fn entry_text(entry: &Map<String, Value>) -> String {
    serde_json::to_string(entry).unwrap_or_default()
}

/// Names are unique in the merged view, except for the filament being saved.
fn check_name_free(filaments: &[Filament], name: &str, id: Option<&str>) -> Result<(), Refusal> {
    match filaments
        .iter()
        .find(|filament| filament.name == name && Some(filament.id.as_str()) != id)
    {
        Some(other) => Err(Refusal::NameTaken(format!("{} already has the name {name}", other.id))),
        None => Ok(()),
    }
}

fn requested_id(body: &Map<String, Value>) -> Result<String, Refusal> {
    match body.get("id").and_then(Value::as_str) {
        Some(id) if is_filament_id(id) => Ok(id.to_string()),
        _ => Err(invalid("id must be a filament ID")),
    }
}

/// `POST /api/delete`: deletes an own or retired filament no saved slot holds.
pub fn delete(
    connection: &mut Connection,
    body: &Map<String, Value>,
    slots: &[(u32, String)],
) -> Result<String, Refusal> {
    let id = requested_id(body)?;
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let origin: Option<String> = transaction
        .query_row("SELECT origin FROM operator WHERE id = ?1", [&id], |row| row.get(0))
        .optional()?;
    match origin.as_deref() {
        Some("own" | "retired") => {}
        Some(_) => {
            return Err(invalid(format!(
                "{id} is Valve Oil's filament, edited. Reset it instead."
            )))
        }
        None if shipped(&transaction)?.contains_key(&id) => {
            return Err(invalid(format!("{id} is Valve Oil's filament and can't be deleted")))
        }
        None => return Err(Refusal::NotFound(format!("{id} isn't in the library"))),
    }
    let using = in_use(slots, &id);
    if !using.is_empty() {
        return Err(Refusal::InUse(using));
    }
    transaction.execute("DELETE FROM operator WHERE id = ?1", [&id])?;
    transaction.commit()?;
    Ok(id)
}

/// `POST /api/reset`: deletes an edit, so the shipped filament shows again.
pub fn reset(connection: &mut Connection, body: &Map<String, Value>) -> Result<String, Refusal> {
    let id = requested_id(body)?;
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let origin: Option<String> = transaction
        .query_row("SELECT origin FROM operator WHERE id = ?1", [&id], |row| row.get(0))
        .optional()?;
    if origin.as_deref() != Some("edited") {
        return Err(invalid(format!("{id} isn't an edited filament")));
    }
    if !shipped(&transaction)?.contains_key(&id) {
        return Err(invalid(format!(
            "Valve Oil no longer ships {id}, so it has nothing to reset to"
        )));
    }
    transaction.execute("DELETE FROM operator WHERE id = ?1", [&id])?;
    transaction.commit()?;
    Ok(id)
}

/// `POST /api/report/dismiss`: records the shown report's time in `report_dismissed`.
pub fn dismiss_report(connection: &Connection) -> Result<(), Refusal> {
    let report = meta(connection, "report")?.and_then(|text| serde_json::from_str::<Value>(&text).ok());
    let time = report.as_ref().map(report_time).unwrap_or_default();
    connection.execute(
        "INSERT INTO meta (key, value) VALUES ('report_dismissed', ?1) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        [time],
    )?;
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    pub const SCHEMA: &str = include_str!("../../../../installer/filaments/schema.sql");

    pub fn entry(id: &str, vendor: &str, kind: &str, nozzle: [i64; 2]) -> Map<String, Value> {
        let value = json!({
            "filament_id": id,
            "filament_vendor": vendor,
            "type": kind,
            "nozzle_temperature": nozzle,
            "box_temperature_range_high": ["45"],
            "box_temperature_range_low": ["0"],
            "chamber_temperatures": "0",
            "filament_is_support": "0",
            "filament_dev_ams_drying_ams_limitations": ["1"],
            "filament_dev_ams_drying_temperature": ["45", "45"],
            "filament_dev_ams_drying_time": ["12", "12"],
            "filament_dev_chamber_drying_bed_temperature": ["70"],
            "filament_dev_chamber_drying_time": ["12.0"],
        });
        value.as_object().unwrap().clone()
    }

    /// A library as the installer leaves it, at `path`: QIDI PLA Basic, Generic PETG, and PPS-CF beyond most nozzles.
    pub fn create(path: &Path) -> Connection {
        let connection = Connection::open(path).unwrap();
        connection.execute_batch(SCHEMA).unwrap();
        let shipped = [
            (
                "QFA00",
                "QIDI PLA Basic",
                entry("QFA00", "QIDI", "PLA", [190, 240]),
                "hash-a00",
            ),
            (
                "QFB01",
                "Generic PETG",
                entry("QFB01", "Generic", "PETG", [230, 260]),
                "hash-b01",
            ),
            (
                "QFG05",
                "QIDI PPS-CF",
                entry("QFG05", "QIDI", "PPS-CF", [300, 350]),
                "hash-g05",
            ),
        ];
        for (position, (id, name, entry, hash)) in shipped.iter().enumerate() {
            connection
                .execute(
                    "INSERT INTO shipped (id, position, name, entry, hash) VALUES (?1, ?2, ?3, ?4, ?5)",
                    params![id, position as i64, name, entry_text(entry), hash],
                )
                .unwrap();
        }
        connection
    }

    /// A new folder for a test, named apart from every earlier run's.
    pub fn temp(name: &str) -> std::path::PathBuf {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("vo-filaments-{name}-{}-{nanos}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn setup(name: &str) -> Connection {
        let path = temp(name).join("filaments.db");
        drop(create(&path));
        open(&path).unwrap()
    }

    fn body(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    fn save_body(id: Option<&str>, name: &str, entry: Map<String, Value>) -> Map<String, Value> {
        body(json!({"id": id, "name": name, "entry": entry}))
    }

    fn registry(ids: &[&str]) -> BTreeSet<String> {
        ids.iter().map(|id| id.to_string()).collect()
    }

    fn ids(connection: &Connection) -> Vec<(String, String)> {
        merged(connection)
            .unwrap()
            .into_iter()
            .map(|f| (f.id, f.origin))
            .collect()
    }

    fn find(library: &Value, id: &str) -> Value {
        library["filaments"]
            .as_array()
            .unwrap()
            .iter()
            .find(|item| item["id"] == id)
            .cloned()
            .unwrap()
    }

    #[test]
    fn the_library_lists_the_merged_view_with_usage_and_the_next_id() {
        let connection = setup("read");
        let slots = slot_filaments("[Variables]\nfilament_slot0 = 'QFA00'\nfilament_slot16 = 'QFA00'\nfilament_slot3 = 'QFB01'\ncolor_slot0 = 'FFFFFF'\n");
        let library = library(&connection, &BTreeSet::new(), &slots).unwrap();
        let names: Vec<&str> = library["filaments"]
            .as_array()
            .unwrap()
            .iter()
            .map(|f| f["name"].as_str().unwrap())
            .collect();
        assert_eq!(names, ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]);
        let pla = find(&library, "QFA00");
        assert_eq!(pla["origin"], "valve_oil");
        assert_eq!(pla["in_use"], json!(["slot0", "slot16"]));
        assert_eq!(pla["shipped"], Value::Null);
        assert_eq!(pla["shipped_changed"], false);
        assert_eq!(pla["entry"]["nozzle_temperature"], json!([190, 240]));
        assert_eq!(library["report"], Value::Null);
        assert_eq!(library["next_id"], "QFJ00");
    }

    #[test]
    fn entries_beyond_any_nozzle_stay_in_the_library_and_the_qidi_shape() {
        let connection = setup("nozzle");
        let filaments = merged(&connection).unwrap();
        let shape = qidi_shape(filaments.clone());
        assert_eq!(shape["QIDI PPS-CF"]["nozzle_temperature"], json!([300, 350]));
        assert_eq!(
            shape.as_object().unwrap().keys().collect::<Vec<_>>(),
            ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]
        );
        let text = qidi_text(filaments);
        assert!(text.starts_with("{\n    \"QIDI PLA Basic\": {\n        \"filament_id\": \"QFA00\""));
        assert_eq!(serde_json::from_str::<Value>(&text).unwrap(), shape);
    }

    #[test]
    fn the_copy_offers_what_the_nozzle_reaches_and_what_a_slot_holds() {
        let connection = setup("offered");
        let filaments = merged(&connection).unwrap();
        let names = |max: Option<f64>, held: &[&str]| -> Vec<String> {
            let held: BTreeSet<String> = held.iter().map(|id| id.to_string()).collect();
            let text = copy_text(filaments.clone(), max, &held);
            let shape: Value = serde_json::from_str(&text).unwrap();
            shape.as_object().unwrap().keys().cloned().collect()
        };
        // A Smart 5's 315 C leaves out PPS-CF at 300 to 350 C.
        assert_eq!(names(Some(315.0), &[]), ["QIDI PLA Basic", "Generic PETG"]);
        // A slot holding it keeps it, in its place.
        assert_eq!(
            names(Some(315.0), &["QFG05"]),
            ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]
        );
        assert_eq!(
            names(Some(350.0), &[]),
            ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]
        );
        // Until max_temp is known, everything.
        assert_eq!(names(None, &[]), ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]);
        assert_eq!(names(Some(250.0), &[]), ["QIDI PLA Basic"]);
    }

    #[test]
    fn nozzle_maximums_read_as_python_int_reads_them() {
        let max = |value: Value| nozzle_max(json!({"nozzle_temperature": value}).as_object().unwrap());
        assert_eq!(max(json!([190, 240])), Some(240));
        assert_eq!(max(json!(["190", " 250 "])), Some(250));
        assert_eq!(max(json!([190, 260.7])), Some(260));
        assert_eq!(max(json!([190])), None);
        assert_eq!(max(json!(["190", "hot"])), None);
        assert_eq!(nozzle_max(&Map::new()), None);
    }

    #[test]
    fn saved_variables_are_read_as_python_literals() {
        let text =
            "[Variables]\nfilament_slot0 = 'QFA00'\nfilament_slot1 = \"QFJ02\"\nfilament_slot2 = 5\nbox_count = 1\n\
                    filament_slotx = 'QFA00'\n[other]\nfilament_slot4 = 'QFB01'\n";
        assert_eq!(
            slot_filaments(text),
            [(0, "QFA00".to_string()), (1, "QFJ02".to_string()), (2, "5".to_string())]
        );
        assert!(slot_filaments("").is_empty());
    }

    #[test]
    fn editing_a_shipped_filament_writes_an_edit_and_saving_shipped_values_removes_it() {
        let mut connection = setup("edit");
        let mut edited = entry("QFB01", "Generic", "PETG", [235, 265]);
        let id = save(
            &mut connection,
            &save_body(Some("QFB01"), "Generic PETG", edited.clone()),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(id, "QFB01");
        let library = library(&connection, &BTreeSet::new(), &[]).unwrap();
        let petg = find(&library, "QFB01");
        assert_eq!(petg["origin"], "edited");
        assert_eq!(petg["entry"]["nozzle_temperature"], json!([235, 265]));
        assert_eq!(petg["shipped"]["entry"]["nozzle_temperature"], json!([230, 260]));
        assert_eq!(petg["shipped_changed"], false);
        let base: String = connection
            .query_row("SELECT base_hash FROM operator WHERE id = 'QFB01'", [], |row| {
                row.get(0)
            })
            .unwrap();
        assert_eq!(base, "hash-b01");
        // Edited again, then back to Valve Oil's values.
        edited.insert("nozzle_temperature".into(), json!([240, 270]));
        save(
            &mut connection,
            &save_body(Some("QFB01"), "Generic PETG", edited),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(
            find(&library_of(&connection), "QFB01")["entry"]["nozzle_temperature"],
            json!([240, 270])
        );
        let shipped = entry("QFB01", "Generic", "PETG", [230, 260]);
        save(
            &mut connection,
            &save_body(Some("QFB01"), "Generic PETG", shipped),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(ids(&connection)[1], ("QFB01".to_string(), "valve_oil".to_string()));
        let rows: i64 = connection
            .query_row("SELECT COUNT(*) FROM operator", [], |row| row.get(0))
            .unwrap();
        assert_eq!(rows, 0);
    }

    fn library_of(connection: &Connection) -> Value {
        library(connection, &BTreeSet::new(), &[]).unwrap()
    }

    #[test]
    fn valve_oils_has_changed_when_the_shipped_hash_differs_from_the_edits_base() {
        let mut connection = setup("changed");
        save(
            &mut connection,
            &save_body(
                Some("QFA00"),
                "QIDI PLA Basic",
                entry("QFA00", "QIDI", "PLA", [200, 230]),
            ),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(find(&library_of(&connection), "QFA00")["shipped_changed"], false);
        // A later release ships new values for it.
        connection
            .execute(
                "UPDATE shipped SET entry = ?1, hash = 'hash-a00-new' WHERE id = 'QFA00'",
                [entry_text(&entry("QFA00", "QIDI", "PLA", [195, 245]))],
            )
            .unwrap();
        let pla = find(&library_of(&connection), "QFA00");
        assert_eq!(pla["shipped_changed"], true);
        assert_eq!(pla["entry"]["nozzle_temperature"], json!([200, 230]));
        assert_eq!(pla["shipped"]["entry"]["nozzle_temperature"], json!([195, 245]));
        // Saving the edit again makes it from the values now shipped.
        save(
            &mut connection,
            &save_body(
                Some("QFA00"),
                "QIDI PLA Basic",
                entry("QFA00", "QIDI", "PLA", [205, 230]),
            ),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(find(&library_of(&connection), "QFA00")["shipped_changed"], false);
    }

    #[test]
    fn adding_takes_the_next_free_id_and_writes_it_into_the_entry() {
        let mut connection = setup("add");
        let registry = registry(&["QFJ00", "QFJ02"]);
        let id = save(
            &mut connection,
            &save_body(None, "Acme PLA Matte", entry("", "Acme", "PLA", [200, 220])),
            &registry,
        )
        .unwrap();
        assert_eq!(id, "QFJ01");
        let library = library(&connection, &registry, &[]).unwrap();
        let own = find(&library, "QFJ01");
        assert_eq!(own["origin"], "own");
        assert_eq!(own["entry"]["filament_id"], "QFJ01");
        assert_eq!(own["shipped"], Value::Null);
        assert_eq!(library["next_id"], "QFJ03");
        let id = save(
            &mut connection,
            &save_body(None, "Acme PETG", entry("QFJ01", "Acme", "PETG", [230, 250])),
            &registry,
        )
        .unwrap();
        assert_eq!(id, "QFJ03");
        let names: Vec<String> = merged(&connection).unwrap().into_iter().map(|f| f.name).collect();
        assert_eq!(names[3..], ["Acme PLA Matte", "Acme PETG"]);
        // An own filament is updated in place.
        save(
            &mut connection,
            &save_body(
                Some("QFJ01"),
                "Acme PLA Matte+",
                entry("QFJ01", "Acme", "PLA", [200, 225]),
            ),
            &registry,
        )
        .unwrap();
        let own = find(&library_of(&connection), "QFJ01");
        assert_eq!(
            (own["name"].as_str(), own["origin"].as_str()),
            (Some("Acme PLA Matte+"), Some("own"))
        );
    }

    #[test]
    fn ids_run_from_qfj_through_qfk_to_qfm_and_then_out() {
        let mut taken: HashSet<String> = HashSet::new();
        let next = |taken: &HashSet<String>| allocate(&taken.iter().map(String::as_str).collect());
        assert_eq!(next(&taken).as_deref(), Some("QFJ00"));
        taken.extend((0..100).map(|n| format!("QFJ{n:02}")));
        assert_eq!(next(&taken).as_deref(), Some("QFK00"));
        taken.extend((0..100).map(|n| format!("QFK{n:02}")));
        taken.insert("QFM00".into());
        assert_eq!(next(&taken).as_deref(), Some("QFM01"));
        taken.extend((0..100).map(|n| format!("QFM{n:02}")));
        assert_eq!(next(&taken), None);
    }

    #[test]
    fn hidden_shipped_and_operator_ids_are_skipped_too() {
        let mut connection = setup("skip");
        // A shipped filament left out of the merged view by an own filament with its name, and a retired one.
        connection
            .execute(
                "INSERT INTO shipped (id, position, name, entry, hash) VALUES ('QFJ00', 9, 'Later PLA', '{}', 'h')",
                [],
            )
            .unwrap();
        connection
            .execute(
                "INSERT INTO operator (id, origin, position, name, entry) VALUES ('QFJ05', 'own', 1, 'Later PLA', ?1)",
                [entry_text(&entry("QFJ05", "Me", "PLA", [190, 220]))],
            )
            .unwrap();
        assert!(!ids(&connection).iter().any(|(id, _)| id == "QFJ00"));
        connection
            .execute(
                "INSERT INTO operator (id, origin, position, name, entry) VALUES ('QFJ01', 'retired', 0, 'Old PLA', ?1)",
                [entry_text(&entry("QFJ01", "Old", "PLA", [190, 220]))],
            )
            .unwrap();
        let id = save(
            &mut connection,
            &save_body(None, "Mine", entry("", "Me", "PLA", [190, 220])),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(id, "QFJ02");
    }

    #[test]
    fn names_are_unique_in_the_merged_view() {
        let mut connection = setup("names");
        let refused = save(
            &mut connection,
            &save_body(None, "Generic PETG", entry("", "Generic", "PETG", [230, 250])),
            &BTreeSet::new(),
        );
        assert!(matches!(refused, Err(Refusal::NameTaken(_))));
        let refused = save(
            &mut connection,
            &save_body(
                Some("QFA00"),
                " Generic PETG ",
                entry("QFA00", "QIDI", "PLA", [190, 240]),
            ),
            &BTreeSet::new(),
        );
        assert!(matches!(refused, Err(Refusal::NameTaken(_))));
        // Its own name is no clash.
        save(
            &mut connection,
            &save_body(
                Some("QFA00"),
                "QIDI PLA Basic",
                entry("QFA00", "QIDI", "PLA", [190, 245]),
            ),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(Refusal::NameTaken("x".into()).answer().0, 400);
        assert_eq!(Refusal::NameTaken("x".into()).answer().1["error"], "name_taken");
    }

    #[test]
    fn ids_must_match_and_unknown_ids_are_refused() {
        let mut connection = setup("ids");
        let refused = save(
            &mut connection,
            &save_body(
                Some("QFA00"),
                "QIDI PLA Basic",
                entry("QFB01", "QIDI", "PLA", [190, 240]),
            ),
            &BTreeSet::new(),
        );
        assert!(matches!(refused, Err(Refusal::Invalid(_))));
        let refused = save(
            &mut connection,
            &save_body(Some("QFX99"), "Someone's", entry("QFX99", "X", "PLA", [190, 240])),
            &registry(&["QFX99"]),
        );
        assert!(matches!(refused, Err(Refusal::IdTaken(_))));
        assert_eq!(Refusal::IdTaken("x".into()).answer().1["error"], "id_taken");
        let refused = save(
            &mut connection,
            &save_body(Some("QFJ50"), "Unknown", entry("QFJ50", "X", "PLA", [190, 240])),
            &BTreeSet::new(),
        );
        assert!(matches!(refused, Err(Refusal::NotFound(_))));
        let refused = save(
            &mut connection,
            &body(json!({"id": "QFA0", "name": "x", "entry": {}})),
            &BTreeSet::new(),
        );
        assert!(matches!(refused, Err(Refusal::Invalid(_))));
    }

    #[test]
    fn entries_need_the_contracts_fields_with_qidis_types() {
        let good = entry("QFJ00", "Acme", "PLA", [190, 240]);
        assert_eq!(check_entry(&good), Ok(()));
        let with = |key: &str, value: Value| {
            let mut entry = good.clone();
            entry.insert(key.into(), value);
            check_entry(&entry)
        };
        let without = |key: &str| {
            let mut entry = good.clone();
            entry.shift_remove(key);
            check_entry(&entry)
        };
        assert!(with("nozzle_temperature", json!([240, 190])).is_err());
        assert!(with("nozzle_temperature", json!(["190", "240"])).is_err());
        assert!(with("nozzle_temperature", json!([190.5, 240])).is_err());
        assert!(with("nozzle_temperature", json!([190.0, 240])).is_err());
        assert!(with("nozzle_temperature", json!([190])).is_err());
        assert!(with("nozzle_temperature", json!([-5, 240])).is_err());
        assert!(with("nozzle_temperature", json!([190, 501])).is_err());
        assert!(with("nozzle_temperature", json!([200, 200])).is_ok());
        assert!(with("filament_vendor", json!(" ")).is_err());
        assert!(with("type", json!(1)).is_err());
        assert!(with("box_temperature_range_high", json!([45])).is_err());
        assert!(with("box_temperature_range_high", json!([])).is_err());
        assert!(with("box_temperature_range_high", json!(["45.5"])).is_err());
        assert!(with("filament_dev_chamber_drying_time", json!(["8.5"])).is_ok());
        assert!(with("filament_dev_ams_drying_temperature", json!(["45.5"])).is_err());
        assert!(with("filament_dev_drying_softening_temperature", json!(["50"])).is_ok());
        assert!(with("filament_dev_drying_softening_temperature", json!("50")).is_err());
        assert!(with("chamber_temperatures", json!("55")).is_ok());
        assert!(with("chamber_temperatures", json!(55)).is_err());
        assert!(with("filament_is_support", json!("2")).is_err());
        assert!(with("compatible_printers", json!(["anything"])).is_ok());
        for key in [
            "filament_vendor",
            "nozzle_temperature",
            "box_temperature_range_low",
            "filament_dev_ams_drying_time",
            "chamber_temperatures",
        ] {
            assert!(without(key).is_err(), "{key}");
        }
        assert!(without("filament_dev_ams_drying_ams_limitations").is_ok());
    }

    #[test]
    fn names_are_trimmed_and_checked() {
        assert_eq!(checked_name(Some(&json!("  Acme PLA "))), Ok("Acme PLA".to_string()));
        assert!(checked_name(Some(&json!(" "))).is_err());
        assert!(checked_name(Some(&json!("a\nb"))).is_err());
        assert!(checked_name(Some(&json!("x".repeat(101)))).is_err());
        assert!(checked_name(None).is_err());
    }

    #[test]
    fn deleting_takes_own_and_retired_filaments_no_slot_holds() {
        let mut connection = setup("delete");
        let own = save(
            &mut connection,
            &save_body(None, "Acme PLA", entry("", "Acme", "PLA", [200, 220])),
            &BTreeSet::new(),
        )
        .unwrap();
        connection
            .execute(
                "INSERT INTO operator (id, origin, position, name, entry) VALUES ('QFC09', 'retired', 5, 'Dropped ABS', ?1)",
                [entry_text(&entry("QFC09", "QIDI", "ABS", [240, 270]))],
            )
            .unwrap();
        assert_eq!(ids(&connection).last().unwrap(), &(own.clone(), "own".to_string()));
        assert!(ids(&connection).contains(&("QFC09".to_string(), "retired".to_string())));
        let slots = [(2, own.clone()), (16, "QFC09".to_string())];
        assert_eq!(
            delete(&mut connection, &body(json!({"id": own})), &slots),
            Err(Refusal::InUse(vec!["slot2".into()]))
        );
        assert_eq!(
            Refusal::InUse(vec!["slot2".into()]).answer(),
            (409, json!({"error": "in_use", "slots": ["slot2"]}))
        );
        assert_eq!(
            delete(&mut connection, &body(json!({"id": "QFC09"})), &slots),
            Err(Refusal::InUse(vec!["slot16".into()]))
        );
        assert_eq!(delete(&mut connection, &body(json!({"id": own})), &[]), Ok(own.clone()));
        assert_eq!(
            delete(&mut connection, &body(json!({"id": "QFC09"})), &[]),
            Ok("QFC09".to_string())
        );
        assert_eq!(ids(&connection).len(), 3);
    }

    #[test]
    fn valve_oils_filaments_and_edits_cant_be_deleted() {
        let mut connection = setup("delete-other");
        let refused = delete(&mut connection, &body(json!({"id": "QFA00"})), &[]).unwrap_err();
        assert_eq!(refused.answer().0, 400);
        save(
            &mut connection,
            &save_body(
                Some("QFB01"),
                "Generic PETG",
                entry("QFB01", "Generic", "PETG", [235, 265]),
            ),
            &BTreeSet::new(),
        )
        .unwrap();
        assert_eq!(
            delete(&mut connection, &body(json!({"id": "QFB01"})), &[])
                .unwrap_err()
                .answer()
                .0,
            400
        );
        assert_eq!(
            delete(&mut connection, &body(json!({"id": "QFJ40"})), &[])
                .unwrap_err()
                .answer()
                .0,
            404
        );
        assert!(matches!(
            delete(&mut connection, &body(json!({})), &[]),
            Err(Refusal::Invalid(_))
        ));
        assert_eq!(find(&library_of(&connection), "QFB01")["origin"], "edited");
    }

    #[test]
    fn reset_takes_an_edit_back_to_valve_oils_values() {
        let mut connection = setup("reset");
        save(
            &mut connection,
            &save_body(
                Some("QFB01"),
                "Generic PETG HF",
                entry("QFB01", "Generic", "PETG", [235, 265]),
            ),
            &BTreeSet::new(),
        )
        .unwrap();
        assert!(matches!(
            reset(&mut connection, &body(json!({"id": "QFA00"}))),
            Err(Refusal::Invalid(_))
        ));
        assert_eq!(
            reset(&mut connection, &body(json!({"id": "QFB01"}))),
            Ok("QFB01".to_string())
        );
        let petg = find(&library_of(&connection), "QFB01");
        assert_eq!(
            (petg["name"].as_str(), petg["origin"].as_str()),
            (Some("Generic PETG"), Some("valve_oil"))
        );
        // An edit whose filament a release dropped has nothing to go back to.
        connection
            .execute(
                "INSERT INTO operator (id, origin, position, name, entry, base_hash) VALUES ('QFC09', 'edited', 5, 'Dropped ABS', ?1, 'h')",
                [entry_text(&entry("QFC09", "QIDI", "ABS", [240, 270]))],
            )
            .unwrap();
        assert!(matches!(
            reset(&mut connection, &body(json!({"id": "QFC09"}))),
            Err(Refusal::Invalid(_))
        ));
    }

    #[test]
    fn the_report_shows_until_dismissed_and_a_new_one_shows_again() {
        let connection = setup("report");
        connection
            .execute(
                "INSERT INTO meta (key, value) VALUES ('report', ?1)",
                [json!({"time": "2026-12-14T10:00:00Z", "imported": 2}).to_string()],
            )
            .unwrap();
        assert_eq!(library_of(&connection)["report"]["imported"], 2);
        dismiss_report(&connection).unwrap();
        assert_eq!(library_of(&connection)["report"], Value::Null);
        connection
            .execute(
                "UPDATE meta SET value = ?1 WHERE key = 'report'",
                [json!({"time": "2026-12-20T10:00:00Z", "imported": 0}).to_string()],
            )
            .unwrap();
        assert_eq!(library_of(&connection)["report"]["imported"], 0);
    }

    #[test]
    fn a_missing_database_is_unavailable_and_never_created() {
        let path = temp("missing").join("filaments.db");
        assert!(matches!(open(&path), Err(Refusal::Unavailable(_))));
        assert!(!path.exists());
    }
}
