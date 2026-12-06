//! States from JSON files, for drawing a screen without a printer (`vo-screen render`) and for tests. The file holds
//! what Moonraker would have said:
//!
//! ```json
//! {
//!   "now": 1796900000,
//!   "view": {"tab": "home", "dialog": null},
//!   "objects": ["extruder", "heater_bed", "..."],
//!   "status": {"extruder": {"temperature": 41.2, "target": 0}, "webhooks": {"state": "ready"}},
//!   "temperature_store": {"extruder": {"temperatures": [], "targets": []}},
//!   "settings": {"extruder": {"filament_diameter": 1.75}},
//!   "identity": {"name": "", "model": "QIDI Max 4", "color": null, "icon": null},
//!   "confirm_estop": false,
//!   "history": {"jobs": [{"filename": "a.gcode", "status": "completed", "end_time": 0, "metadata": {}}]},
//!   "metadata": {"a.gcode": {"estimated_time": 9000, "thumbnails": []}},
//!   "thumbnails": {"a.gcode": "thumbs/a.png"},
//!   "spoolman": true,
//!   "spool": {"id": 1, "remaining_weight": 412, "initial_weight": 1000},
//!   "commands": ["VO_CUT_FILAMENT", "BOX_START_DRYING"],
//!   "filament_database": {"QIDI PLA Matte": {"filament_id": "QFA02", "type": "PLA", "filament_vendor": "QIDI"}},
//!   "filament_list": "[fila1]\nfilament = PLA Rapido\n",
//!   "box_dry": {"1": {"start": 1796890000, "hours": 8, "temp": 55}},
//!   "console": ["!! Code:QDE_004_006; Message:Extruder loading failure."]
//! }
//! ```
//!
//! The Box tab's page goes in `view.box`: `{"selected": 1, "page": "edit", "slot": 1}` or
//! `{"page": "heater", "box": 1, "temp": 55, "hours": 8}` (see `screens::qbox::view_from_json`).
//!
//! Thumbnail paths are relative to the file; an `.svg` thumbnail is drawn as a PNG one would be.

use crate::data::job::{FileMeta, PastJob};
use crate::data::state::{Spool, State, Thumb};
use crate::data::thumbs;
use crate::screens::{Dialog, Tab, View};
use serde_json::Value;
use std::path::Path;

pub fn load(path: &Path) -> Result<(State, View), String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let v: Value = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", path.display()))?;
    let dir = path.parent().unwrap_or(Path::new("."));
    Ok(from_value(&v, dir))
}

pub fn from_value(v: &Value, dir: &Path) -> (State, View) {
    let mut s = State {
        connected: v["connected"].as_bool().unwrap_or(true),
        now: v["now"].as_f64().unwrap_or_else(crate::data::format::now),
        ..State::default()
    };
    s.printer.set_objects(&serde_json::json!({ "objects": v["objects"] }));
    s.printer.merge(&v["status"]);
    if let Some(settings) = v["settings"].as_object() {
        s.printer.settings = settings.clone();
    }
    s.printer.load_temperature_store(&v["temperature_store"]);
    let id = &v["identity"];
    s.identity.name = id["name"].as_str().unwrap_or("").to_string();
    s.identity.model = id["model"].as_str().unwrap_or("").to_string();
    s.set_identity(id);
    s.confirm_estop = v["confirm_estop"].as_bool().unwrap_or(false);
    s.last_job = PastJob::from_history(&v["history"]);
    if let Some(meta) = v["metadata"].as_object() {
        for (name, m) in meta {
            s.meta.insert(name.clone(), FileMeta::parse(name, m));
        }
    }
    if let Some(thumbs) = v["thumbnails"].as_object() {
        for (name, p) in thumbs {
            if let Some(decoded) = p.as_str().and_then(|p| thumbs::decode_file(&dir.join(p))) {
                s.thumbs.insert(name.clone(), Thumb::from(decoded));
            }
        }
    }
    s.spoolman = v["spoolman"].as_bool().unwrap_or(false);
    s.spool = v["spool"].as_object().map(|o| Spool {
        id: o.get("id").and_then(Value::as_u64).unwrap_or(0),
        remaining_weight: o.get("remaining_weight").and_then(Value::as_f64),
        initial_weight: o.get("initial_weight").and_then(Value::as_f64),
    });
    s.commands = v["commands"]
        .as_array()
        .map(|a| a.iter().filter_map(Value::as_str).map(str::to_uppercase).collect())
        .unwrap_or_default();
    if !v["filament_database"].is_null() {
        s.filament_db = crate::data::filaments::parse_database(&v["filament_database"].to_string());
        s.filament_db_error = s.filament_db.as_ref().is_none_or(|d| d.is_empty());
    }
    s.filament_list = v["filament_list"].as_str().map(crate::data::qbox::parse_filament_list);
    s.box_dry = crate::data::box_model::dry_runs(&v["box_dry"]);
    s.console = v["console"]
        .as_array()
        .map(|a| a.iter().filter_map(Value::as_str).map(String::from).collect())
        .unwrap_or_default();
    let tab = match v["view"]["tab"].as_str().unwrap_or("home") {
        "files" => Tab::Files,
        "box" => Tab::Box,
        "control" => Tab::Control,
        "settings" => Tab::Settings,
        _ => Tab::Home,
    };
    let dialog = match v["view"]["dialog"].as_str() {
        Some("estop") => Some(Dialog::Estop),
        Some("cancel") => Some(Dialog::Cancel),
        _ => None,
    };
    let qbox = crate::screens::qbox::view_from_json(&v["view"]["box"], &s);
    (s, View { tab, dialog, qbox })
}
