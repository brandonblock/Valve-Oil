//! Everything the screens read, in one place: the printer, the printer's identity, the last print, file metadata,
//! thumbnails, and Spoolman's spool. The app fills it from Moonraker and the status service; screens only read it, so
//! a screen can be drawn from a state loaded from a file (`vo-screen render`).

use super::filaments::Filament;
use super::job::{FileMeta, PastJob};
use super::printer::Printer;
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

pub use super::spoolman::Spool;

/// Spoolman's spool list for the spool page.
#[derive(Clone, Debug, PartialEq, Default)]
pub enum SpoolList {
    /// Not asked for: the spool page isn't showing.
    #[default]
    Closed,
    Loading,
    /// The unarchived spools.
    Loaded(super::spoolman::Spools),
    /// Spoolman, or Moonraker, couldn't give it, with the error when there was one.
    Failed(String),
}

impl SpoolList {
    pub fn spools(&self) -> &[Spool] {
        match self {
            SpoolList::Loaded(list) => list,
            _ => &[],
        }
    }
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
    /// Valve Oil's filament library (firmware 01.01.07.01 and later), when read, with the filaments the extruder
    /// reaches first ([`State::offer_filaments`]).
    pub filament_db: Option<Vec<Filament>>,
    /// How many of `filament_db`'s first filaments the extruder reaches, which the pickers offer.
    pub filament_offered: usize,
    /// The database was read and lists no filaments.
    pub filament_db_error: bool,
    /// Recent console lines, for a failed Box step's error.
    pub console: Vec<String>,
    pub last_job: Option<PastJob>,
    /// The power-loss resume's recorded layer and the jobs resumed or discarded here, for Home's offer.
    pub power_loss: super::power_loss::PowerLoss,
    /// File metadata by file name.
    pub meta: HashMap<String, FileMeta>,
    /// Thumbnails by file name.
    pub thumbs: HashMap<String, Thumb>,
    /// Moonraker has its Spoolman component.
    pub spoolman: bool,
    /// moonraker-timelapse's settings and the webcams, for Settings → Printer's Timelapse page. A print with the
    /// timelapse enabled keeps the case light on for its frames.
    pub timelapse: super::timelapse::Timelapse,
    pub spool: Option<Spool>,
    /// The spools the Box slots have (`vo_spoolman`), by ID, read one at a time.
    pub slot_spools: std::collections::BTreeMap<u64, Spool>,
    /// Spoolman's list, while the Box tab's spool page shows.
    pub spool_list: SpoolList,
    /// Fluidd's sort order for the list and its two warnings, read as the spool page opens.
    pub spool_sort: super::spoolman::SortOrder,
    pub spool_warn: super::spoolman::Warn,
    /// The Files screen's folder, results, and thumbnails, and the print setup's file.
    pub files: super::files::Files,
    /// The network share, for Files' Share tab, and whether a copy from it was asked for and hasn't begun.
    pub share: super::shares::Share,
    pub share_starting: bool,
    /// Valve Oil's status, the Wi-Fi, the VO screen's own settings, and versions, for Settings and Klipper stopped.
    pub system: super::system::System,
    /// What the screensavers read: recent prints, the history's numbers, and G-code for Rain.
    pub saver: super::saver::SaverData,
    /// The time screens draw at, seconds since the epoch.
    pub now: f64,
    /// The spool tag format last written, read as a tag write's card opens; its card starts on it.
    pub tag_format: super::box_model::TagFormat,
}

impl State {
    pub fn language(&self) -> crate::data::i18n::Language {
        self.system.prefs.language
    }

    /// Takes a read of the filament library. One that failed keeps the filaments read before, so a passing fault
    /// doesn't empty the pickers, and still says the library couldn't be read, as VO UI does.
    pub fn filament_library_read(&mut self, read: super::filaments::LibraryRead) {
        match read {
            super::filaments::LibraryRead::Filaments(db) => self.set_filament_db(Some(db)),
            super::filaments::LibraryRead::Missing => self.set_filament_db(None),
            super::filaments::LibraryRead::Failed => self.filament_db_error = true,
        }
    }

    /// Takes the filament library: None when the printer has none.
    pub fn set_filament_db(&mut self, db: Option<Vec<Filament>>) {
        self.filament_db_error = db.as_ref().is_none_or(|d| d.is_empty());
        self.filament_db = db;
        self.offer_filaments();
    }

    /// Puts the filaments whose nozzle maximum the extruder's `max_temp` reaches first, in their order, and the rest
    /// after, for the pickers to leave out. A slot holding one of the rest still finds it. Done again when Klipper's
    /// settings come.
    pub fn offer_filaments(&mut self) {
        let max = self.printer.max_temp("extruder");
        let Some(db) = self.filament_db.as_mut() else {
            self.filament_offered = 0;
            return;
        };
        db.sort_by_key(|f| !f.reaches(max));
        self.filament_offered = db.iter().take_while(|f| f.reaches(max)).count();
    }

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
