//! Settings → About's Time zone (mockups `SettingsAboutTimeZone`, `TimeZonePage`, and `TimeZonePageNested`, approved
//! 2026-12-07): the row with the printer's zone and its time, and the page it opens, with the regions on the left and
//! the chosen region's places with each one's time on the right. Tapping a place sets the printer's zone through the
//! status service, as VO UI's Settings → General does.

use super::{Act, TimeZonePage};
use crate::data::state::State;
use crate::data::time_zone::{self, TimeZone};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};

/// The row's card on About.
pub const ROW_CARD: f32 = 64.0;
/// A place's row in the list.
pub const ROW: f32 = 52.0;
const REGIONS_W: f32 = 250.0;
const REGION_H: f32 = 64.0;
const GAP: f32 = 12.0;
const REGION_GAP: f32 = 8.0;

/// The rows the list shows above the chosen place when the page opens on its region.
const ABOVE_CHOSEN: usize = 3;

/// The Time zone row at the top of About, in `r`: the zone and its time on a button that opens the page.
pub fn row(ui: &mut Ui<Action>, s: &State, r: Rect) {
    let t = ui.theme;
    let (ink, ink_3) = (t.ink, t.ink_3);
    widgets::card(ui, r);
    let inner = r.inset_xy(16.0, 0.0);
    widgets::text(
        ui,
        inner.x,
        inner.center_y() - lh(16.0) / 2.0,
        lh(16.0),
        "Time zone",
        TextStyle::new(16.0, SEMIBOLD),
        ink,
    );
    let tz = &s.system.time_zone;
    let Some(info) = &tz.info else {
        let text = if tz.loaded { "Unknown" } else { "…" };
        widgets::text_right(
            ui,
            inner.right(),
            inner.center_y() - lh(16.0) / 2.0,
            lh(16.0),
            text,
            TextStyle::new(16.0, 400),
            ink_3,
        );
        return;
    };
    let name = time_zone::label(&info.zone);
    let clock = tz.clock(&info.zone, s.now).unwrap_or_default();
    let style = TextStyle::new(16.0, SEMIBOLD);
    let clock_style = TextStyle::new(16.0, SEMIBOLD);
    let (name_w, clock_w) = (ui.measure(&name, &style), ui.measure(&clock, &clock_style));
    let w = 16.0 + name_w + 12.0 + clock_w + 12.0 + 18.0 + 16.0;
    let b = Rect::new(inner.right() - w, r.center_y() - 24.0, w, 48.0);
    widgets::button(ui, b, ButtonKind::Plain, Label::new("", 16.0), Action::Settings(Act::TimeZone), true);
    let top = b.center_y() - lh(16.0) / 2.0;
    let mut x = b.x + 16.0;
    x += widgets::text(ui, x, top, lh(16.0), &name, style, ink) + 12.0;
    x += widgets::text(ui, x, top, lh(16.0), &clock, clock_style, ink_3) + 12.0;
    ui.push(Step::Icon { icon: Icon::ChevronRight, x, y: b.center_y() - 9.0, size: 18.0, color: ink_3 });
}

/// The top bar on the page: back, and its name with the printer's refusal under it.
pub fn title(ui: &mut Ui<Action>, r: Rect, tz: &TimeZone) {
    let t = ui.theme;
    let (ink, bad) = (t.ink, t.bad);
    let back = Rect::new(r.x, r.center_y() - 19.0, 44.0, 38.0);
    widgets::button(
        ui,
        back,
        ButtonKind::Plain,
        Label::new("", 15.0).icon(Icon::ArrowLeft, 20.0),
        Action::Settings(Act::Back),
        true,
    );
    let x = back.right() + 8.0;
    let w = r.right() - x;
    if tz.error.is_empty() {
        widgets::text_fit(
            ui,
            x,
            r.center_y() - lh(18.0) / 2.0,
            lh(18.0),
            "Time zone",
            TextStyle::new(18.0, BOLD),
            ink,
            w,
        );
    } else {
        let top = r.center_y() - (16.0 * 1.25 + lh(12.5)) / 2.0;
        widgets::text_fit(ui, x, top, 16.0 * 1.25, "Time zone", TextStyle::new(16.0, BOLD), ink, w);
        widgets::text_fit(ui, x, top + 16.0 * 1.25, lh(12.5), &tz.error, TextStyle::new(12.5, 400), bad, w);
    }
}

/// The places' card, where dragging scrolls it.
pub fn list_rect() -> Rect {
    Rect::new(CONTENT.x + REGIONS_W + GAP, CONTENT.y, CONTENT.w - REGIONS_W - GAP, CONTENT.h)
}

/// The places' rows that fit.
pub fn rows_shown() -> usize {
    (list_rect().h / ROW).floor() as usize
}

/// The first row shown when the page opens on `region`: a few above the printer's zone when it's there, else the top.
pub fn top_for(s: &State, region: &str) -> usize {
    let Some(info) = &s.system.time_zone.info else { return 0 };
    let places = time_zone::places(&info.zones, region);
    let at = places.iter().position(|p| *p == info.zone).unwrap_or(0);
    at.saturating_sub(ABOVE_CHOSEN).min(places.len().saturating_sub(rows_shown()))
}

pub fn draw(ui: &mut Ui<Action>, s: &State, page: &TimeZonePage) {
    let c = CONTENT;
    let t = ui.theme.clone();
    let tz = &s.system.time_zone;
    let Some(info) = &tz.info else { return };
    let chosen = tz.setting.as_deref().unwrap_or(&info.zone);

    let regions = time_zone::regions(&info.zones);
    let cell = (REGIONS_W - REGION_GAP) / 2.0;
    for (i, region) in regions.iter().enumerate() {
        let r = Rect::new(
            c.x + (i % 2) as f32 * (cell + REGION_GAP),
            c.y + (i / 2) as f32 * (REGION_H + REGION_GAP),
            cell,
            REGION_H,
        );
        let kind = if *region == page.region { ButtonKind::On } else { ButtonKind::Plain };
        let act = Action::Settings(Act::Region(region.to_string()));
        widgets::button(ui, r, kind, Label::new(region, 16.0), act, tz.setting.is_none());
    }

    let r = list_rect();
    widgets::card(ui, r);
    let places = time_zone::places(&info.zones, &page.region);
    let shown = rows_shown();
    let top = page.top.min(places.len().saturating_sub(shown));
    for (i, name) in places.iter().skip(top).take(shown).enumerate() {
        let row = Rect::new(r.x, r.y + i as f32 * ROW, r.w, ROW);
        if i > 0 {
            ui.push(Step::Box { r: Rect::new(row.x, row.y, row.w, 1.0), radius: 0.0, fill: t.line, ring: None });
        }
        let on = *name == chosen;
        if on {
            // Inset, so the card's rounded corners stay clear on the first and last rows.
            ui.push(Step::Box { r: row.inset(3.0), radius: 10.0, fill: t.accent_tint, ring: None });
        }
        let inner = row.inset_xy(16.0, 0.0);
        let top_y = inner.center_y() - lh(16.0) / 2.0;
        let check_x = inner.right() - 20.0;
        if on {
            ui.push(Step::Icon {
                icon: Icon::Check,
                x: check_x,
                y: row.center_y() - 10.0,
                size: 20.0,
                color: t.accent_ink,
            });
        }
        let clock = tz.clock(name, s.now).unwrap_or_default();
        let clock_style = TextStyle::new(15.0, 400);
        let clock_right = check_x - 12.0;
        let clock_x = widgets::text_right(
            ui,
            clock_right,
            inner.center_y() - lh(15.0) / 2.0,
            lh(15.0),
            &clock,
            clock_style,
            if on { t.accent_ink } else { t.ink_2 },
        );
        let style = TextStyle::new(16.0, if on { BOLD } else { SEMIBOLD });
        widgets::text_fit(
            ui,
            inner.x,
            top_y,
            lh(16.0),
            &time_zone::place(name),
            style,
            if on { t.accent_ink } else { t.ink },
            clock_x - 12.0 - inner.x,
        );
        if tz.setting.is_none() && !on {
            ui.hit(row, Action::Settings(Act::Zone(name.to_string())));
        }
    }

    // Where the list is scrolled to, when it doesn't all fit.
    if places.len() > shown {
        let track = r.inset_xy(0.0, 6.0);
        let h = (track.h * shown as f32 / places.len() as f32).max(24.0);
        let room = track.h - h;
        let y = track.y + room * top as f32 / (places.len() - shown) as f32;
        ui.push(Step::Box { r: Rect::new(r.right() - 7.0, y, 4.0, h), radius: 2.0, fill: t.line_strong, ring: None });
    }
}
