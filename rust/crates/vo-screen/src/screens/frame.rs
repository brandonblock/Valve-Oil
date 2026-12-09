//! The frame around every screen (mockup `Frame`, approved 2026-12-06): the navigation rail with the printer's icon
//! on the left, and the top bar with the printer's name, a status line, the clock, and Stop, with a progress line
//! along its bottom edge during a print.

use super::{Action, Look, Tab, View};
use crate::data::format;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, BOLD, SEMIBOLD};

/// The rail's width, its right border included.
pub const RAIL: f32 = 84.0;
/// The top bar's height, its bottom border included.
pub const BAR: f32 = 56.0;
/// The area screens lay out in: the frame's `main` with its 12 px padding.
pub const CONTENT: Rect = Rect::new(RAIL + 12.0, BAR + 12.0, 800.0 - RAIL - 24.0, 480.0 - BAR - 24.0);

const TABS: [(Tab, Icon, &str); 5] = [
    (Tab::Home, Icon::House, "Home"),
    (Tab::Files, Icon::Folder, "Files"),
    (Tab::Box, Icon::Box, "Box"),
    (Tab::Control, Icon::Move, "Control"),
    (Tab::Settings, Icon::SlidersHorizontal, "Settings"),
];

/// What the top bar says under the printer's name, and the print's progress from 0 to 1 when one runs.
#[derive(Default)]
pub struct Bar {
    pub status: String,
    pub progress: Option<f64>,
    /// The status in the warning color (a runout).
    pub warn: bool,
    /// A page's title with a back button that sends the action, in place of the name and status (mockup `Back`).
    pub back: Option<(String, Action)>,
    /// The screen draws its own title (tabs, or a back button and a title) in the area [`frame`] returns.
    pub own_title: bool,
}

/// The top bar's title area, left of the clock, which a screen with its own title draws in.
pub fn title_area(ui: &Ui<Action>, s: &State) -> Rect {
    let clock_w = ui.measure(&format::clock(s.now, s.twelve_hour), &TextStyle::new(15.0, SEMIBOLD));
    let title_x = RAIL + 16.0;
    Rect::new(title_x, 0.0, clock_right(ui, s) - clock_w - 12.0 - title_x, BAR - 1.0)
}

/// Stop sits in the top bar only while a print runs or is paused. Between prints there is nothing to stop, and a tap
/// would only shut Klipper down.
fn show_stop(s: &State) -> bool {
    s.printer.job_active()
}

/// Where the clock's right edge goes, left of Stop when Stop shows.
fn clock_right(ui: &Ui<Action>, s: &State) -> f32 {
    if show_stop(s) {
        800.0 - 16.0 - widgets::estop_width(ui, "Stop", 15.0) - 12.0
    } else {
        800.0 - 16.0
    }
}

/// Draws the rail and top bar; screens draw in [`CONTENT`]. Returns the top bar's title area, left of the clock.
pub fn frame(ui: &mut Ui<Action>, s: &State, look: &Look, view: &View, bar: &Bar) -> Rect {
    let t = ui.theme;
    let (rail_color, line, ink, ink_2, inset, accent) = (t.rail, t.line, t.ink, t.ink_2, t.inset, t.accent);

    // The rail: 84 wide with its 1 px border, 6 px padding across and 8 down, items 4 apart.
    ui.push(Step::Box { r: Rect::new(0.0, 0.0, RAIL - 1.0, 480.0), radius: 0.0, fill: rail_color, ring: None });
    ui.push(Step::Box { r: Rect::new(RAIL - 1.0, 0.0, 1.0, 480.0), radius: 0.0, fill: line, ring: None });
    if let Some(logo) = &look.logo {
        let (w, h) = (logo.width as f32, logo.height as f32);
        let (x, y) = ((6.0 + (71.0 - w) / 2.0).round(), (8.0 + (52.0 - h) / 2.0).round());
        let clip = Rect::new(x, y, w, h);
        ui.push(Step::Image { image: logo.clone(), x: x as i32, y: y as i32, clip, radii: [0.0; 4], opacity: 1.0 });
    }
    for (i, (tab, icon, name)) in TABS.iter().enumerate() {
        let r = Rect::new(6.0, 64.0 + i as f32 * 72.0, 71.0, 68.0);
        widgets::rail_item(ui, r, *icon, name, view.tab == *tab, Action::Tab(*tab));
    }

    // The top bar: 56 tall with its 1 px border, 16 px padding, 12 px gaps, on the page over anything scrolled
    // under it.
    let page = t.page;
    ui.push(Step::Box { r: Rect::new(RAIL, 0.0, 800.0 - RAIL, BAR - 1.0), radius: 0.0, fill: page, ring: None });
    ui.push(Step::Box { r: Rect::new(RAIL, BAR - 1.0, 800.0 - RAIL, 1.0), radius: 0.0, fill: line, ring: None });
    let mid = (BAR - 1.0) / 2.0;
    if show_stop(s) {
        let stop_w = widgets::estop_width(ui, "Stop", 15.0);
        let stop = Rect::new(800.0 - 16.0 - stop_w, mid - 20.0, stop_w, 40.0);
        widgets::estop(ui, stop, "Stop", 15.0, Action::Stop);
    }
    let clock = format::clock(s.now, s.twelve_hour);
    let clock_style = TextStyle::new(15.0, SEMIBOLD);
    let clock_x =
        widgets::text_right(ui, clock_right(ui, s), mid - lh(15.0) / 2.0, lh(15.0), &clock, clock_style, ink_2);
    let title_x = RAIL + 16.0;
    // The Box tab's Use QIDI Box sits left of the clock over the slots, and the title keeps clear of it.
    let use_box = (view.tab == Tab::Box && bar.back.is_none()).then(|| super::qbox::use_box_switch(s)).flatten();
    let reserved = use_box.map_or(0.0, |_| super::qbox::switch_width(ui) + 24.0);
    let title_w = clock_x - 12.0 - reserved - title_x;
    if let Some((on, enabled)) = use_box {
        super::qbox::draw_switch(ui, clock_x - 24.0, mid, on, enabled);
    }
    let name_h = 17.0 * 1.25;
    let name = s.identity.title();
    // Klipper stopped is said in red, as the Klipper stopped mockup has it, and a runout in the warning color.
    let klippy_down = s.connected
        && matches!(
            s.printer.klippy,
            crate::data::printer::Klippy::Shutdown
                | crate::data::printer::Klippy::Error
                | crate::data::printer::Klippy::Disconnected
        );
    let status_color = if klippy_down {
        t.bad
    } else if bar.warn {
        t.warn
    } else {
        ink_2
    };
    if let Some((title, action)) = &bar.back {
        // A 44 by 38 button with the arrow, 8 px, and the title in 18 px bold.
        let button = Rect::new(title_x, mid - 19.0, 44.0, 38.0);
        let label = widgets::Label::new("", 18.0).icon(Icon::ArrowLeft, 20.0);
        widgets::button(ui, button, widgets::ButtonKind::Plain, label, action.clone(), true);
        let x = button.right() + 8.0;
        let style = TextStyle::new(18.0, BOLD);
        widgets::text_fit(ui, x, mid - lh(18.0) / 2.0, lh(18.0), title, style, ink, clock_x - 12.0 - x);
    } else if view.tab == Tab::Control {
        super::control::title(ui, s, &view.control, title_x);
    } else if bar.own_title {
    } else if bar.status.is_empty() {
        widgets::text_fit(ui, title_x, mid - name_h / 2.0, name_h, name, TextStyle::new(17.0, BOLD), ink, title_w);
    } else {
        let top = mid - (name_h + lh(13.0)) / 2.0;
        widgets::text_fit(ui, title_x, top, name_h, name, TextStyle::new(17.0, BOLD), ink, title_w);
        let status = TextStyle::new(13.0, 400);
        widgets::text_fit(ui, title_x, top + name_h, lh(13.0), &bar.status, status, status_color, title_w);
    }
    if let Some(p) = bar.progress {
        let track = Rect::new(RAIL, BAR - 3.0, 800.0 - RAIL, 3.0);
        ui.push(Step::Box { r: track, radius: 0.0, fill: inset, ring: None });
        let w = (track.w * p.clamp(0.0, 1.0) as f32).round();
        if w > 0.0 {
            ui.push(Step::Box { r: Rect::new(track.x, track.y, w, track.h), radius: 0.0, fill: accent, ring: None });
        }
    }
    Rect::new(title_x, 0.0, title_w, BAR - 1.0)
}
