//! The screens. [`build`] turns the state and what the operator is looking at ([`View`]) into a frame; touches on it
//! come back as [`Action`]s, which the app carries out.
//!
//! To add a screen: give it a [`Tab`] or a [`Dialog`], a module with a `draw(ui, state, look, view)` that lays out in
//! [`frame::CONTENT`] with the widgets in [`crate::ui::widgets`], the [`Action`]s its controls send, and a case in
//! [`build`]. The commands an action sends live in [`crate::app`], next to the Moonraker calls VO UI makes for them.

pub mod frame;
pub mod home;
pub mod klipper;
pub mod printing;
pub mod settings;
pub mod standby;

use crate::data::format;
use crate::data::job::{Job, JobState};
use crate::data::printer::Klippy;
use crate::data::state::{Identity, State};
use crate::gfx::color::{Color, Theme};
use crate::gfx::geom::Rect;
use crate::gfx::image::{image_id, Image};
use crate::gfx::text::Fonts;
use crate::ui::frame::{Frame, Ui};
use crate::ui::widgets::{self, ButtonKind, Label};
use std::rc::Rc;

/// The rail's screens.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Default)]
pub enum Tab {
    #[default]
    Home,
    Files,
    Box,
    Control,
    Settings,
}

/// A question over the screen.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Dialog {
    /// Stop, when Fluidd's "Confirm emergency stop" is on.
    Estop,
    /// Cancel the print.
    Cancel,
}

/// What the operator is looking at.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct View {
    pub tab: Tab,
    pub dialog: Option<Dialog>,
    /// Settings' tab, the keyboard, and its questions.
    pub settings: settings::Local,
    /// The standby screen is up.
    pub standby: bool,
}

/// What a touch asks for.
#[derive(Clone, Debug, PartialEq)]
pub enum Action {
    Tab(Tab),
    /// Stop: an emergency stop, after asking when the operator wants to be asked.
    Stop,
    /// The emergency stop confirmed.
    StopNow,
    /// Close the dialog.
    Dismiss,
    Pause,
    Resume,
    /// Ask whether to cancel the print.
    Cancel,
    /// Cancel confirmed.
    CancelNow,
    Tune,
    /// Print this file again (opens the print setup).
    PrintAgain(String),
    /// Unload a Box slot (16 is the external spool).
    Unload(usize),
    /// The heaters' chart.
    Temps,
    /// Klipper stopped's restarts.
    Klipper(klipper::Act),
    /// Something in Settings.
    Settings(settings::Act),
}

/// The theme and the rail's logo for the printer's identity. Rebuilt when the identity changes.
pub struct Look {
    pub theme: Theme,
    pub logo: Option<Rc<Image>>,
    /// The printer's icon at 34 by 34, or the oil can at 18 by 32, for Settings and standby.
    pub mark: Option<Rc<Image>>,
}

static FAVICON: &str = include_str!("../../../ui/public/favicon.svg");

impl Look {
    pub fn new(identity: &Identity) -> Look {
        let theme = Theme::dark(identity.accent);
        // The printer's icon at 40 by 40 when VO UI has one, as VO UI's logo shows it; else Valve Oil's oil can at
        // 22 by 40 in the accent color, as `tintedFavicon` colors it.
        let can = || match identity.accent {
            Some(_) => FAVICON.replace("#F2B05A", &hex(theme.accent)).replace("#E39A3E", &hex(theme.accent_2)),
            None => FAVICON.to_string(),
        };
        // (own icon size, oil can size).
        let draw = |own: (u32, u32), oil: (u32, u32)| {
            let found = identity
                .icon
                .as_deref()
                .and_then(|svg| crate::gfx::svg::render(svg, own.0, own.1).map(|p| (svg.to_string(), p)));
            let (svg, pixmap) = match found {
                Some(found) => found,
                None => {
                    let svg = can();
                    let pixmap = crate::gfx::svg::render(&svg, oil.0, oil.1)?;
                    (svg, pixmap)
                }
            };
            Some(Rc::new(Image::from_pixmap(&pixmap, image_id(&(svg, own, oil)))))
        };
        let logo = draw((40, 40), (22, 40));
        let mark = draw((34, 34), (18, 32));
        Look { theme, logo, mark }
    }
}

fn hex(c: Color) -> String {
    format!("#{:02x}{:02x}{:02x}", c.r, c.g, c.b)
}

/// The top bar's status line: VO UI's status pill, with the print's progress and finish time while printing.
pub fn status_line(s: &State) -> String {
    let p = &s.printer;
    if !s.connected {
        return if p.klippy == Klippy::Unknown { "Loading…".into() } else { "Offline".into() };
    }
    match p.klippy {
        Klippy::Ready => {}
        Klippy::Unknown => return "Loading…".into(),
        Klippy::Startup => return "Klipper startup".into(),
        Klippy::Error => return "Klipper error".into(),
        Klippy::Shutdown => return "Klipper shutdown".into(),
        Klippy::Disconnected => return "Klipper disconnected".into(),
    }
    let job = Job::read(p);
    let pct = (job.progress() * 100.0).floor();
    match job.state {
        JobState::Printing => match job.remaining(s.meta.get(&job.filename)) {
            Some(left) => format!("Printing · {pct}% · done at {}", format::clock(s.now + left)),
            None => format!("Printing · {pct}%"),
        },
        JobState::Paused if p.get("vo_pause_timeout", "resuming").as_bool() == Some(true) => "Resuming".into(),
        JobState::Paused => format!("Paused · {pct}%"),
        _ if !p.get("box_extras", "box_button_state").is_null()
            && p.get("box_extras", "box_button_state").as_bool() != Some(false)
            && p.get("box_extras", "box_button_state").as_u64() != Some(0) =>
        {
            "Box busy".into()
        }
        _ => "Ready".into(),
    }
}

/// The frame for the state and view.
pub fn build(s: &State, look: &Look, view: &View, fonts: &Fonts, pressed: Option<Action>) -> Frame<Action> {
    let mut ui = Ui::new(fonts, &look.theme, pressed);
    if view.standby {
        standby::draw(&mut ui, s, look);
        return ui.finish();
    }
    let job = Job::read(&s.printer);
    let printing = job.state.active() && s.printer.klippy == Klippy::Ready;
    let own_title = view.tab == Tab::Settings;
    let bar = frame::Bar { status: status_line(s), progress: printing.then(|| job.progress()), own_title };
    let title = frame::frame(&mut ui, s, look, view, &bar);
    match view.tab {
        Tab::Settings => settings::draw(&mut ui, s, look, &view.settings, title),
        _ if klipper::shown(s) => klipper::draw(&mut ui, s),
        Tab::Home if printing => printing::draw(&mut ui, s, &job),
        Tab::Home => home::draw(&mut ui, s),
        _ => not_built(&mut ui),
    }
    let screen = Rect::new(0.0, 0.0, 800.0, 480.0);
    match view.dialog {
        Some(Dialog::Estop) => widgets::confirm(
            &mut ui,
            screen,
            "Stop the printer now?",
            Label::new("Keep going", 16.0),
            (Label::new("Stop", 16.0).icon(crate::gfx::icons::Icon::OctagonX, 20.0), ButtonKind::Danger),
            Action::Dismiss,
            Action::StopNow,
        ),
        Some(Dialog::Cancel) => widgets::confirm(
            &mut ui,
            screen,
            "Cancel this print?",
            Label::new("Keep printing", 16.0),
            (Label::new("Cancel print", 16.0).icon(crate::gfx::icons::Icon::X, 20.0), ButtonKind::Danger),
            Action::Dismiss,
            Action::CancelNow,
        ),
        None => {}
    }
    ui.finish()
}

/// Screens still to be built show where they will be.
fn not_built(ui: &mut Ui<Action>) {
    let r = frame::CONTENT;
    widgets::card(ui, r);
    let ink_3 = ui.theme.ink_3;
    let style = crate::gfx::text::TextStyle::new(16.0, widgets::SEMIBOLD);
    let msg = "This screen isn't built yet.";
    let w = ui.measure(msg, &style);
    widgets::text(ui, r.center_x() - w / 2.0, r.center_y() - 10.0, 20.0, msg, style, ink_3);
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn status_lines() {
        let mut s = State { connected: true, ..State::default() };
        s.printer.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}}));
        assert_eq!(status_line(&s), "Ready");
        s.printer.merge(&json!({"print_stats": {"state": "printing", "print_duration": 10.0}, "virtual_sdcard": {"progress": 0.475}}));
        assert_eq!(status_line(&s), "Printing · 47%");
        s.printer.merge(&json!({"print_stats": {"state": "paused"}}));
        assert_eq!(status_line(&s), "Paused · 47%");
        s.printer.merge(&json!({"webhooks": {"state": "shutdown"}}));
        assert_eq!(status_line(&s), "Klipper shutdown");
        s.connected = false;
        assert_eq!(status_line(&s), "Offline");
    }

    #[test]
    fn printers_icon_replaces_the_oil_can() {
        let plain = Look::new(&Identity::default());
        let logo = plain.logo.as_ref().unwrap();
        assert_eq!((logo.width, logo.height), (22, 40));
        let own = Look::new(&Identity { icon: Some(r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="#30a6a6"/></svg>"##.into()), ..Identity::default() });
        let logo = own.logo.as_ref().unwrap();
        assert_eq!((logo.width, logo.height), (40, 40));
        let tinted = Look::new(&Identity { accent: Some(Color::hex(0x30a6a6)), ..Identity::default() });
        assert_ne!(tinted.logo.as_ref().unwrap().id, plain.logo.as_ref().unwrap().id);
        assert_eq!(tinted.theme.accent, Color::hex(0x30a6a6));
    }
}
