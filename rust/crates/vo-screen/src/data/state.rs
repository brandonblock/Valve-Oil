//! Everything the screens read, in one place: the printer, the printer's identity, the last print, file metadata,
//! thumbnails, and Spoolman's spool. The app fills it from Moonraker and the status service; screens only read it, so
//! a screen can be drawn from a state loaded from a file (`vo-screen render`).

use super::filaments::Filament;
use super::job::{FileMeta, PastJob};
use super::printer::Printer;
use super::qbox::FilamentList;
use crate::gfx::color::Color;
use crate::gfx::image::Image;
use serde_json::Value;
use std::collections::HashMap;
use std::rc::Rc;

/// The printer's identity as VO UI sets it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Identity {
    /// Fluidd's `uiSettings.general.instanceName`.
    pub name: String,
    /// The model the installer detected (the status service's `printer.name`), shown when there is no name.
    pub model: String,
    /// `valve_oil_ui` `identity.color`.
    pub accent: Option<Color>,
    /// `valve_oil_ui` `identity.icon`, an SVG document.
    pub icon: Option<String>,
}

impl Identity {
    /// What the top bar calls the printer.
    pub fn title(&self) -> &str {
        if !self.name.trim().is_empty() {
            self.name.trim()
        } else {
            &self.model
        }
    }
}

/// A G-code file's thumbnail at the size the screens draw it, its faded copy, and where the part sits in it
/// (top and bottom as fractions of its height).
#[derive(Clone, Debug)]
pub struct Thumb {
    pub image: Rc<Image>,
    pub faded: Rc<Image>,
    pub part: (f32, f32),
}

/// The active Spoolman spool.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Spool {
    pub id: u64,
    pub remaining_weight: Option<f64>,
    pub initial_weight: Option<f64>,
}

#[derive(Default)]
pub struct State {
    /// Moonraker's socket is connected.
    pub connected: bool,
    pub printer: Printer,
    pub identity: Identity,
    /// The G-code commands Klipper knows (`printer.gcode.help`), for what VO UI checks before offering a control.
    pub commands: Vec<String>,
    /// Fluidd's "Confirm emergency stop", shared with VO UI.
    pub confirm_estop: bool,
    /// The printer's clock is 12-hour: Fluidd's time format is `hours12` (status/clock.rs in vo-services).
    pub twelve_hour: bool,
    /// Fluidd's "Require confirm when activating FORCE_MOVE" turned off, shared with VO UI: "Move without homing"
    /// turns on without asking.
    pub skip_unhomed_warning: bool,
    /// The temperature presets made in VO UI (Fluidd's `dashboard.tempPresets`).
    pub presets: Vec<super::control::Preset>,
    pub filament_list: Option<FilamentList>,
    /// QIDI's firmware filament database (01.01.07.01), when read.
    pub filament_db: Option<Vec<Filament>>,
    /// The database was read and lists no filaments.
    pub filament_db_error: bool,
    /// Recent console lines, for a failed Box step's error.
    pub console: Vec<String>,
    pub last_job: Option<PastJob>,
    /// File metadata by file name.
    pub meta: HashMap<String, FileMeta>,
    /// Thumbnails by file name.
    pub thumbs: HashMap<String, Thumb>,
    /// Moonraker has its Spoolman component.
    pub spoolman: bool,
    /// Moonraker's timelapse is enabled in its settings, so a print keeps the case light on for its frames.
    pub timelapse_enabled: bool,
    pub spool: Option<Spool>,
    /// The Files screen's folder, results, and thumbnails, and the print setup's file.
    pub files: super::files::Files,
    /// Valve Oil's status, the Wi-Fi, the VO screen's own settings, and versions, for Settings and Klipper stopped.
    pub system: super::system::System,
    /// What the screensavers read: recent prints, the history's numbers, and G-code for Rain.
    pub saver: super::saver::SaverData,
    /// The time screens draw at, seconds since the epoch.
    pub now: f64,
}

impl State {
    /// Takes Fluidd's `uiSettings` (`server.database.get_item` namespace `fluidd`, key `uiSettings`); true when what the
    /// screens show from it changed.
    pub fn set_fluidd_settings(&mut self, v: &Value) -> bool {
        let general = &v["general"];
        let name = general["instanceName"].as_str().unwrap_or("");
        let confirm = general["confirmOnEstop"].as_bool().unwrap_or(false);
        let skip = general["forceMoveToggleWarning"].as_bool() == Some(false);
        let presets = super::control::Preset::list(&v["dashboard"]["tempPresets"]);
        let twelve = general["timeFormat"].as_str() == Some("hours12");
        let changed = self.identity.name != name
            || self.twelve_hour != twelve
            || self.confirm_estop != confirm
            || self.skip_unhomed_warning != skip
            || self.presets != presets;
        if self.identity.name != name {
            self.identity.name = name.to_string();
        }
        self.confirm_estop = confirm;
        self.twelve_hour = twelve;
        self.skip_unhomed_warning = skip;
        self.presets = presets;
        changed
    }

    /// Takes VO UI's `identity` (namespace `valve_oil_ui`, key `identity`): `{color, icon}`.
    /// True when either changed.
    pub fn set_identity(&mut self, v: &Value) -> bool {
        let accent = v["color"].as_str().and_then(Color::parse);
        let icon = v["icon"].as_str().filter(|s| s.len() <= crate::gfx::svg::MAX_BYTES);
        let changed = self.identity.accent != accent || self.identity.icon.as_deref() != icon;
        self.identity.accent = accent;
        // Compared before it's copied: the icon can be tens of kilobytes, asked for every minute.
        if self.identity.icon.as_deref() != icon {
            self.identity.icon = icon.map(String::from);
        }
        changed
    }
}
