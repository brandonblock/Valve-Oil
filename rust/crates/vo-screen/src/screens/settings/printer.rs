//! Settings → Printer: Valve Oil's printer settings VO UI shows in its Settings → Printer, saved on the printer with
//! `SAVE_VARIABLE` as VO UI saves them. Motors off when idle is a row of choices, drawn as Screen's Sleep when idle.

use super::{row, Act};
use crate::data::printer::{Klippy, Printer};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, ButtonKind, Label, CONTROL};

/// `vo_motors_off_minutes`' choices (`MOTORS_OFF_MINUTES` in VO UI's `state/vo-settings.ts`); 0 is never.
pub const MOTORS_OFF_CHOICES: [u32; 5] = [0, 5, 10, 30, 60];
const MOTORS_OFF_DEFAULT: u32 = 5;

/// The saved minutes as VO UI reads them: one of the choices, or the default for anything else.
pub fn motors_off_minutes(p: &Printer) -> u32 {
    let v = p.variable("vo_motors_off_minutes");
    let n = v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok()));
    MOTORS_OFF_CHOICES.into_iter().find(|m| n == Some(*m as f64)).unwrap_or(MOTORS_OFF_DEFAULT)
}

pub fn draw(ui: &mut Ui<Action>, s: &State) {
    let c = CONTENT;
    let card = Rect::new(c.x, c.y, c.w, 61.0);
    widgets::card(ui, card);

    let r = row(ui, card, "Motors off when idle", None, true);
    let enabled = s.printer.klippy == Klippy::Ready && s.printer.has("vo_motors_off");
    let chosen = motors_off_minutes(&s.printer);
    let labels: Vec<String> =
        MOTORS_OFF_CHOICES.iter().map(|m| if *m == 0 { "Never".to_string() } else { format!("{m} m") }).collect();
    let widths: Vec<f32> = labels.iter().map(|l| 32.0 + ui.measure(l, &TextStyle::new(16.0, CONTROL))).collect();
    let mut x = r.right() - widths.iter().sum::<f32>() - 6.0 * (widths.len() - 1) as f32;
    for ((minutes, label), w) in MOTORS_OFF_CHOICES.iter().zip(&labels).zip(&widths) {
        let kind = if *minutes == chosen { ButtonKind::On } else { ButtonKind::Plain };
        let b = Rect::new(x, r.center_y() - 22.0, *w, 44.0);
        widgets::button(ui, b, kind, Label::new(label, 16.0), Action::Settings(Act::MotorsOff(*minutes)), enabled);
        x += w + 6.0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn reads_the_saved_minutes_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables"]}));
        assert_eq!(motors_off_minutes(&p), 5, "unsaved");
        for (saved, shown) in [(json!(30), 30), (json!(0), 0), (json!(60.0), 60), (json!(15), 5), (json!("soon"), 5)] {
            p.merge(&json!({"save_variables": {"variables": {"vo_motors_off_minutes": saved}}}));
            assert_eq!(motors_off_minutes(&p), shown, "{saved}");
        }
    }
}
