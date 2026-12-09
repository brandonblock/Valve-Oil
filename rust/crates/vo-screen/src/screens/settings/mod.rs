//! Settings (mockups `SettingsScreen`, `SettingsUpdates`, `SettingsNetwork`, `NameEdit`, and `WifiJoin`, approved
//! 2026-12-06): tabs in the top bar for the screen and the printer's identity, Valve Oil's updates and uninstall, the
//! network, Valve Oil's printer settings, and the time zone and versions, with the on-screen keyboard for the printer's name and a Wi-Fi password. Each does what VO
//! UI's Settings, Updates, and Network do, through the same Moonraker calls and status-service actions.

pub mod about;
pub mod edit;
pub mod network;
pub mod printer;
pub mod saver;
pub mod screen;
pub mod time_zone;
pub mod updates;

use super::{Action, Look};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::keyboard::{Key, Keys};
use crate::ui::segments::{self, Segment};
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};

/// Settings' tabs.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Default)]
pub enum Pane {
    #[default]
    Screen,
    Updates,
    Network,
    Printer,
    About,
}

/// What the keyboard is for.
#[derive(Clone, Debug, PartialEq)]
pub enum Editing {
    /// The printer's name (Fluidd's `general.instanceName`).
    Name,
    /// A password for a Wi-Fi network.
    Password { ssid: String },
}

/// The keyboard's screen: what it edits, what's typed, whether a password shows, and the printer's answer.
#[derive(Clone, Debug, PartialEq)]
pub struct Edit {
    pub what: Editing,
    pub keys: Keys,
    pub show: bool,
    pub message: String,
}

/// A question Settings asks before acting, as VO UI asks it.
#[derive(Clone, Debug, PartialEq)]
pub enum Ask {
    UpdateNow,
    Uninstall,
    /// Put this app on the touchscreen (`valve_oil` or `qidi`).
    Screen(String),
    /// Open the USB installer from the drive's package with this name in its QD_Update folder.
    UsbInstall(String),
}

/// About's Time zone page: the region shown, the first place shown, and that row when a drag began.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct TimeZonePage {
    pub region: String,
    pub top: usize,
    pub drag_from: Option<usize>,
}

/// What Settings shows: its tab, the keyboard, the Time zone page, a question, and the page of networks.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Local {
    pub pane: Pane,
    pub edit: Option<Edit>,
    pub time_zone: Option<TimeZonePage>,
    pub ask: Option<Ask>,
    /// Uninstall's "Also undo the OS optimizations", on until unticked.
    pub undo_os: bool,
    pub page: usize,
    /// The screensaver page is open, over Screen.
    pub picker: bool,
}

impl Local {
    /// From a state file's `view` (`vo-screen render`; see [`crate::fixture`]).
    pub fn from_fixture(v: &serde_json::Value) -> Local {
        let pane = match v["pane"].as_str() {
            Some("updates") => Pane::Updates,
            Some("network") => Pane::Network,
            Some("printer") => Pane::Printer,
            Some("about") => Pane::About,
            _ => Pane::Screen,
        };
        let e = &v["edit"];
        let edit = e["what"].as_str().map(|what| {
            let what = match what {
                "password" => Editing::Password { ssid: e["ssid"].as_str().unwrap_or("").to_string() },
                _ => Editing::Name,
            };
            Edit {
                what,
                keys: Keys::new(e["text"].as_str().unwrap_or(""), crate::data::wifi::MAX_PASSWORD),
                show: e["show"].as_bool().unwrap_or(false),
                message: e["message"].as_str().unwrap_or("").to_string(),
            }
        });
        let ask = match v["ask"].as_str() {
            Some("update_now") => Some(Ask::UpdateNow),
            Some("uninstall") => Some(Ask::Uninstall),
            Some("usb_install") => Some(Ask::UsbInstall(String::new())),
            Some(s) => s.strip_prefix("screen:").map(|app| Ask::Screen(app.to_string())),
            None => None,
        };
        // `time_zone`: `{"region": "America", "top": 20}`.
        let t = &v["time_zone"];
        let time_zone = t["region"].as_str().map(|region| TimeZonePage {
            region: region.to_string(),
            top: t["top"].as_u64().unwrap_or(0) as usize,
            drag_from: None,
        });
        Local { pane, edit, time_zone, ask, undo_os: true, page: 0, picker: v["picker"].as_bool().unwrap_or(false) }
    }
}

/// What a touch in Settings asks for.
#[derive(Clone, Debug, PartialEq)]
pub enum Act {
    Pane(Pane),
    /// The brightness slider; the app reads where along it from the touch.
    Brightness,
    Sleep(u32),
    SleepDuringPrint(bool),
    CaselightSleep(bool),
    /// Motors off when idle, in minutes; 0 for never.
    MotorsOff(u32),
    /// Open or close the screensaver page.
    SaverPicker(bool),
    /// Choose the screensaver.
    Saver(crate::data::system::Saver),
    /// Ask to put this app on the touchscreen.
    ScreenApp(String),
    EditName,
    /// One of VO UI's palette colors, by its place in [`screen::PALETTE`].
    Accent(usize),
    CheckNow,
    UpdateNow,
    AutoUpdate(bool),
    Experimental(bool),
    Uninstall,
    UndoOs,
    /// Ask to open the USB installer from the drive.
    UsbInstall,
    /// Close a failed start of the USB installer.
    CloseUsb,
    /// Close an update's result.
    DismissResult(String),
    /// Close a stopped uninstall.
    CloseUninstall,
    Scan,
    /// Join a network: the keyboard for a password, or at once for an open one.
    Join(String),
    /// Show another page of networks.
    Page(usize),
    /// Close the last join's outcome.
    DismissJoin,
    Key(Key),
    /// Show or hide the password.
    Eye,
    /// Save the name, or join with the password.
    Done,
    /// Open About's Time zone page.
    TimeZone,
    /// Show a region's places on the Time zone page.
    Region(String),
    /// Set the printer's zone.
    Zone(String),
    /// Pick the printer's clock: `zone`, `12`, or `24`.
    Clock(String),
    /// Leave the keyboard or the Time zone page.
    Back,
    /// The question's answer.
    Confirm,
    Cancel,
    /// A touch on a question's card, away from its buttons: nothing.
    Stay,
}

/// The tabs in the top bar, as the mockup's `Segments`.
const PANES: [(Pane, Icon, &str); 5] = [
    (Pane::Screen, Icon::Monitor, "Screen"),
    (Pane::Updates, Icon::RefreshCw, "Updates"),
    (Pane::Network, Icon::Wifi, "Network"),
    (Pane::Printer, Icon::Printer, "Printer"),
    (Pane::About, Icon::Info, "About"),
];

pub fn draw(ui: &mut Ui<Action>, s: &State, look: &Look, local: &Local, title: Rect) {
    if let Some(edit) = &local.edit {
        edit::title(ui, title, edit);
        edit::draw(ui, s, edit);
        return;
    }
    if local.picker {
        saver::title(ui, title);
        saver::draw(ui, s);
        return;
    }
    if let Some(page) = &local.time_zone {
        time_zone::title(ui, title, &s.system.time_zone);
        time_zone::draw(ui, s, page);
        return;
    }
    let tabs = PANES
        .iter()
        .map(|(pane, icon, name)| Segment {
            label: Label::new(name, 15.0).icon(*icon, 17.0),
            on: local.pane == *pane,
            action: Action::Settings(Act::Pane(*pane)),
            enabled: true,
        })
        .collect();
    segments::segments(ui, title.x, title.center_y() - 22.0, 38.0, 16.0, tabs);
    match local.pane {
        Pane::Screen => screen::draw(ui, s, look),
        Pane::Updates => updates::draw(ui, s),
        Pane::Network => network::draw(ui, s, local),
        Pane::Printer => printer::draw(ui, s),
        Pane::About => about::draw(ui, s),
    }
    if let Some(ask) = &local.ask {
        dialog(ui, s, local, ask);
    }
}

/// A row in a card (the mockups' `Row`): 16 px across, its name in 16 px semibold and an optional 13 px line under it,
/// with a line above it unless it's the first. Returns the row's inner box, for its control at the right.
pub fn row(ui: &mut Ui<Action>, r: Rect, name: &str, sub: Option<&str>, first: bool) -> Rect {
    let t = ui.theme;
    let (line, ink, ink_3) = (t.line, t.ink, t.ink_3);
    if !first {
        ui.push(Step::Box { r: Rect::new(r.x, r.y, r.w, 1.0), radius: 0.0, fill: line, ring: None });
    }
    let body = Rect::new(r.x, r.y + if first { 0.0 } else { 1.0 }, r.w, r.h - if first { 0.0 } else { 1.0 });
    let inner = body.inset_xy(16.0, 6.0);
    let subs: Vec<String> =
        sub.map(|s| widgets::wrap(ui, s, &TextStyle::new(13.0, 400), inner.w * 0.62, 2)).unwrap_or_default();
    let h = lh(16.0) + subs.len() as f32 * lh(13.0);
    let mut y = body.center_y() - h / 2.0;
    widgets::text(ui, inner.x, y, lh(16.0), name, TextStyle::new(16.0, SEMIBOLD), ink);
    y += lh(16.0);
    for l in &subs {
        widgets::text(ui, inner.x, y, lh(13.0), l, TextStyle::new(13.0, 400), ink_3);
        y += lh(13.0);
    }
    inner
}

/// The height a row with `sub` needs: at least `min`, more when its sub takes two lines.
pub fn row_height(ui: &Ui<Action>, r_w: f32, sub: Option<&str>, min: f32) -> f32 {
    let lines =
        sub.map(|s| widgets::wrap(ui, s, &TextStyle::new(13.0, 400), (r_w - 32.0) * 0.62, 2).len()).unwrap_or(0);
    min.max(12.0 + lh(16.0) + lines as f32 * lh(13.0))
}

/// Text wrapped to `w` at `x`, from `y`, at most `max` lines. Returns the height drawn.
pub fn para(
    ui: &mut Ui<Action>,
    x: f32,
    y: f32,
    w: f32,
    s: &str,
    style: TextStyle,
    color: crate::gfx::color::Color,
    max: usize,
) -> f32 {
    let line = lh(style.size);
    let lines = widgets::wrap(ui, s, &style, w, max);
    for (i, l) in lines.iter().enumerate() {
        widgets::text(ui, x, y + i as f32 * line, line, l, style, color);
    }
    lines.len() as f32 * line
}

/// A question as VO UI's dialogs ask it: a title, what it does (in a warning tint when it's a strong one), for
/// uninstall the OS optimizations choice, and Cancel beside the action.
fn dialog(ui: &mut Ui<Action>, s: &State, local: &Local, ask: &Ask) {
    let screen = Rect::new(0.0, 0.0, 800.0, 480.0);
    let u = &s.system.updates;
    let mut act = Label::new("", 16.0);
    let mut cancel_label = "Cancel";
    let mut w = 600.0;
    let (title, body, strong, act_label, kind): (String, String, bool, &str, ButtonKind) = match ask {
        Ask::UpdateNow => {
            let st = u.status.clone().unwrap_or_default();
            let (text, strong) = st.confirm_text();
            let label = if st.update_now_view().action == crate::data::vo_status::UpdateAction::Continue {
                "Continue the update"
            } else {
                "Update now"
            };
            (label.into(), text, strong, label, ButtonKind::Primary)
        }
        Ask::Uninstall => {
            ("Uninstall Valve Oil".into(), UNINSTALL_CONFIRM.into(), true, "Uninstall", ButtonKind::Danger)
        }
        Ask::Screen(app) => {
            let selected = u.status.as_ref().and_then(|st| st.screen.as_ref()).map(|sc| sc.selected.clone());
            let (title, body) = if selected.as_deref() == Some(app.as_str()) {
                (
                    "Try the VO screen again?",
                    "QIDI's app stops and the VO screen starts again. If it stops again, QIDI's app comes back.",
                )
            } else if app == "qidi" {
                ("Use QIDI's app?", "The touchscreen goes blank for a few seconds while the VO screen stops and QIDI's app starts. You can switch back in Valve Oil UI → Settings → Touchscreen.")
            } else {
                (
                    "Use the VO screen?",
                    "The touchscreen goes blank for a few seconds while QIDI's app stops and the VO screen starts.",
                )
            };
            (title.into(), body.into(), false, "Switch", ButtonKind::Primary)
        }
        Ask::UsbInstall(_) => {
            // The approved mockup's sheet (`usb-confirm`): narrower, Back, and the drive's icon on the action.
            let release = u.status.as_ref().and_then(|st| st.usb_drive.as_ref()).map(|d| d.release.clone());
            let body = format!(
                "Valve Oil {} from the drive. Nothing changes until you tap Install.",
                release.unwrap_or_default()
            );
            act = act.icon(Icon::HardDrive, 20.0);
            cancel_label = "Back";
            w = 460.0;
            ("Open the USB installer?".into(), body, false, "Open installer", ButtonKind::Primary)
        }
    };
    let act = Label { text: act_label, ..act };
    widgets::dim(ui, screen);
    ui.hit(screen, Action::Settings(Act::Cancel));
    let t = ui.theme;
    let (ink, ink_3, warn, warn_tint) = (t.ink, t.ink_3, t.warn, t.warn_tint);
    let inner_w = w - 40.0;
    let body_style = TextStyle::new(15.0, 400);
    let body_w = if strong { inner_w - 24.0 - 26.0 } else { inner_w };
    let body_lines = widgets::wrap(ui, &body, &body_style, body_w, 12);
    let body_h = body_lines.len() as f32 * lh(15.0) + if strong { 20.0 } else { 0.0 };
    let undo = matches!(ask, Ask::Uninstall);
    let undo_sub = "Puts back QIDI's settings for swap, the CPU, storage, package sources, and the services Valve Oil turned off. If that needs a restart, the printer restarts when the uninstall finishes.";
    let undo_lines =
        if undo { widgets::wrap(ui, undo_sub, &TextStyle::new(13.0, 400), inner_w - 34.0, 3) } else { Vec::new() };
    let undo_h = if undo { 12.0 + lh(15.0) + undo_lines.len() as f32 * lh(13.0) } else { 0.0 };
    let h = 20.0 + lh(20.0) + 12.0 + body_h + undo_h + 16.0 + 56.0 + 20.0;
    let r = screen.center(w, h.min(470.0));
    widgets::card(ui, r);
    ui.hit(r, Action::Settings(Act::Stay));
    let inner = r.inset(20.0);
    widgets::text_fit(ui, inner.x, inner.y, lh(20.0), &title, TextStyle::new(20.0, BOLD), ink, inner.w);
    let mut y = inner.y + lh(20.0) + 12.0;
    if strong {
        let tint = Rect::new(inner.x, y, inner.w, body_h);
        ui.push(Step::Box { r: tint, radius: 8.0, fill: warn_tint, ring: None });
        ui.push(Step::Icon { icon: Icon::TriangleAlert, x: inner.x + 12.0, y: y + 12.0, size: 16.0, color: warn });
        for (i, l) in body_lines.iter().enumerate() {
            widgets::text(ui, inner.x + 38.0, y + 10.0 + i as f32 * lh(15.0), lh(15.0), l, body_style, ink);
        }
    } else {
        for (i, l) in body_lines.iter().enumerate() {
            widgets::text(ui, inner.x, y + i as f32 * lh(15.0), lh(15.0), l, body_style, ink);
        }
    }
    y += body_h;
    if undo {
        y += 12.0;
        let line = Rect::new(inner.x, y, inner.w, undo_h - 12.0);
        let icon = if local.undo_os { Icon::SquareCheck } else { Icon::Square };
        let color = if local.undo_os { t.accent } else { ink_3 };
        ui.push(Step::Icon { icon, x: inner.x, y: y + 1.0, size: 22.0, color });
        widgets::text(
            ui,
            inner.x + 34.0,
            y,
            lh(15.0),
            "Also undo the OS optimizations",
            TextStyle::new(15.0, SEMIBOLD),
            ink,
        );
        for (i, l) in undo_lines.iter().enumerate() {
            let ly = y + lh(15.0) + i as f32 * lh(13.0);
            widgets::text(ui, inner.x + 34.0, ly, lh(13.0), l, TextStyle::new(13.0, 400), ink_3);
        }
        ui.hit(line, Action::Settings(Act::UndoOs));
    }
    let buttons = Rect::new(inner.x, r.bottom() - 20.0 - 56.0, inner.w, 56.0);
    let half = (buttons.w - 12.0) / 2.0;
    widgets::button(
        ui,
        Rect::new(buttons.x, buttons.y, half, buttons.h),
        ButtonKind::Plain,
        Label::new(cancel_label, 16.0),
        Action::Settings(Act::Cancel),
        true,
    );
    widgets::button(
        ui,
        Rect::new(buttons.x + half + 12.0, buttons.y, half, buttons.h),
        kind,
        act,
        Action::Settings(Act::Confirm),
        true,
    );
}

const UNINSTALL_CONFIRM: &str = "Uninstall Valve Oil from this printer? It puts back everything Valve Oil changed in QIDI's files: QIDI's Fluidd, Klipper and Moonraker files, and QIDI's touchscreen app, which offers QIDI's firmware updates again. It removes Valve Oil UI and this screen, and turns automatic updates off. It also puts QIDI's firmware back on the toolhead board (THR), the mainboard, and the USB Boxes that run Valve Oil's. The QIDI firmware version stays as it is. Klipper and Moonraker restart several times while it runs, so the printer can't be used for up to ten minutes. Keep it powered on until it finishes.";
