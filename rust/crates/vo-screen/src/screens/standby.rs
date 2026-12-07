//! Standby (mockup `Standby`, approved 2026-12-06): between prints, after the sleep time VO UI and Settings set with no
//! touch, a black screen with the printer's icon and name, a big clock, the heaters' temperatures, and "Tap to wake".
//! The backlight stays at the operator's brightness, as neither VO UI nor the plan dims it.
//!
//! What it shows changes once a minute and when a temperature's whole degree does, and [`key`] says when that is, so
//! the app doesn't even record a frame between.

use super::Look;
use crate::data::format;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::hash::FxHasher;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, BOLD, SEMIBOLD};
use std::hash::{Hash, Hasher};

/// "Nozzle 26° · Bed 25° · Chamber 24°", the heaters VO UI's Home shows.
pub fn temperatures(s: &State) -> String {
    s.printer
        .heaters(false)
        .iter()
        .filter_map(|h| s.printer.num(&h.object, "temperature").map(|t| format!("{} {:.0}°", h.name, t)))
        .collect::<Vec<_>>()
        .join(" · ")
}

/// A hash of everything standby draws: when it changes, so does the screen.
pub fn key(s: &State, look: &Look) -> u64 {
    let mut h = FxHasher::default();
    format::clock(s.now).hash(&mut h);
    temperatures(s).hash(&mut h);
    s.identity.title().hash(&mut h);
    look.mark.as_ref().map(|m| m.id).hash(&mut h);
    h.finish()
}

pub fn draw<A: Clone + PartialEq>(ui: &mut Ui<A>, s: &State, look: &Look) {
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    let screen = Rect::new(0.0, 0.0, 800.0, 480.0);
    ui.push(Step::Box { r: screen, radius: 0.0, fill: Color::BLACK, ring: None });

    // The column: the name row, 12, the 120 px clock, 12, the temperatures, centred on the screen.
    let name_row = 34.0;
    let temps_h = lh(17.0);
    let column = name_row + 12.0 + 120.0 + 12.0 + temps_h;
    let top = ((480.0 - column) / 2.0).round();

    let name = s.identity.title();
    let name_style = TextStyle::new(20.0, SEMIBOLD);
    let name_w = ui.measure(name, &name_style).min(600.0);
    let mark = look.mark.clone();
    let mark_w = mark.as_ref().map_or(0.0, |m| m.width as f32 + 12.0);
    let mut x = (400.0 - (mark_w + name_w) / 2.0).round();
    if let Some(m) = mark {
        let (w, h) = (m.width as f32, m.height as f32);
        let y = (top + (name_row - h) / 2.0).round();
        let clip = Rect::new(x, y, w, h);
        ui.push(Step::Image { image: m, x: x as i32, y: y as i32, clip, radii: [0.0; 4], opacity: 1.0 });
        x += w + 12.0;
    }
    widgets::text_fit(ui, x, top + (name_row - lh(20.0)) / 2.0, lh(20.0), name, name_style, ink_2, 600.0);

    let clock = format::clock(s.now);
    let clock_style = TextStyle::new(120.0, BOLD);
    let w = ui.measure(&clock, &clock_style);
    widgets::text(ui, 400.0 - w / 2.0, top + name_row + 12.0, 120.0, &clock, clock_style, ink);

    let temps = temperatures(s);
    let style = TextStyle::new(17.0, 400);
    let w = ui.measure(&temps, &style);
    widgets::text(ui, 400.0 - w / 2.0, top + name_row + 12.0 + 120.0 + 12.0, temps_h, &temps, style, ink_3);

    let wake = "Tap to wake";
    let style = TextStyle::new(14.0, 400);
    let w = ui.measure(wake, &style);
    widgets::text(ui, 400.0 - w / 2.0, 480.0 - 24.0 - lh(14.0), lh(14.0), wake, style, ink_3);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::state::Identity;
    use serde_json::json;

    #[test]
    fn changes_only_with_the_minute_or_a_whole_degree() {
        let mut s = State { now: 1796589120.0, ..State::default() };
        s.printer.set_objects(&json!({"objects": ["extruder", "heater_bed"]}));
        s.printer.merge(&json!({"extruder": {"temperature": 26.2}, "heater_bed": {"temperature": 25.1}}));
        let look = Look::new(&Identity::default());
        let a = key(&s, &look);
        assert_eq!(temperatures(&s), "Nozzle 26° · Bed 25°");
        s.printer.merge(&json!({"extruder": {"temperature": 26.4}}));
        s.now += 20.0;
        assert_eq!(key(&s, &look), a, "a tenth of a degree and 20 seconds show nothing new");
        s.printer.merge(&json!({"extruder": {"temperature": 26.6}}));
        assert_ne!(key(&s, &look), a);
    }
}
