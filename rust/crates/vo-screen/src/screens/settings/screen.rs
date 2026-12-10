//! Settings → Screen (mockups `SettingsScreen` and `settings-screen-saver`): the VO screen's brightness, sleep, and
//! screensaver, which app owns the touchscreen, and the printer's icon, name, and accent. Brightness, sleep, and the
//! screensaver are VO UI's Settings → Touchscreen values, the app
//! switch is its status-service switch, and the name and accent are VO UI's Settings → General ones. The icon is set
//! in VO UI only.

use super::{row, Act};
use crate::data::state::State;
use crate::data::system::{BRIGHTNESS_MIN, SLEEP_CHOICES};
use crate::data::vo_status::screen_blocked_text;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::{Action, Look};
use crate::ui::frame::Ui;
use crate::ui::segments::{self, Segment};
use crate::ui::slider;
use crate::ui::step::Step;
use crate::ui::widgets::{self, ButtonKind, Label, CONTROL};

/// VO UI's suggested accents (`lib/identity.ts` `PALETTE`), in its order.
pub const PALETTE: [u32; 8] = [0xf0b158, 0xc94558, 0x30a6a6, 0x3f82cf, 0x8b5ec9, 0x3ea35f, 0xd161a2, 0x6f819b];
/// The check on the chosen swatch, as the mockup's `#1b1407`.
const CHECK: Color = Color::hex(0x1b1407);

/// The brightness slider's fraction for a percent from 50 to 100.
pub fn fraction(brightness: f64) -> f32 {
    ((brightness - BRIGHTNESS_MIN) / (100.0 - BRIGHTNESS_MIN)).clamp(0.0, 1.0) as f32
}

/// The percent a slider fraction picks, in VO UI's steps of 5.
pub fn brightness_at(fraction: f32) -> f64 {
    let v = BRIGHTNESS_MIN + fraction.clamp(0.0, 1.0) as f64 * (100.0 - BRIGHTNESS_MIN);
    ((v / 5.0).round() * 5.0).clamp(BRIGHTNESS_MIN, 100.0)
}

pub fn draw(ui: &mut Ui<Action>, s: &State, look: &Look) {
    let c = CONTENT;
    let u = &s.system.updates;
    let screen = u.status.as_ref().and_then(|st| st.screen.as_ref());
    let switching = u.screen_switching() || u.screen_request.is_some();
    // Under the app choice: the switch running, why it can't switch now, or the printer's refusal.
    let note = if switching {
        Some("Switching the touchscreen…".to_string())
    } else if !u.screen_error.is_empty() {
        Some(if u.screen_blocked_by.is_empty() {
            format!("The touchscreen wasn't switched: {}", u.screen_error)
        } else {
            screen_blocked_text(&u.screen_blocked_by)
        })
    } else {
        screen.filter(|sc| !sc.switch.allowed).map(|sc| screen_blocked_text(&sc.switch.blocked_by))
    };
    let app_h = super::row_height(ui, c.w, note.as_deref(), 55.0);
    let top = Rect::new(c.x, c.y, c.w, 52.0 + 52.0 + 52.0 + 54.0 + 1.0 + app_h);
    widgets::card(ui, top);

    // Brightness: 250 wide, 44 tall, 50 to 100 percent.
    let r = row(ui, Rect::new(top.x, top.y, top.w, 52.0), "Brightness", None, true);
    let track = Rect::new(r.right() - 250.0, r.center_y() - 22.0, 250.0, 44.0);
    let target = slider::target(track);
    slider::slider(ui, track, fraction(s.system.prefs.brightness), target, Action::Settings(Act::Brightness));

    // Sleep when idle: Never, 5 m, 10 m, 30 m.
    let r = row(ui, Rect::new(top.x, top.y + 52.0, top.w, 52.0), "Sleep when idle", None, false);
    let labels: Vec<String> =
        SLEEP_CHOICES.iter().map(|m| if *m == 0 { "Never".to_string() } else { format!("{m} m") }).collect();
    let widths: Vec<f32> = labels.iter().map(|l| 32.0 + ui.measure(l, &TextStyle::new(16.0, CONTROL))).collect();
    let mut x = r.right() - widths.iter().sum::<f32>() - 6.0 * (widths.len() - 1) as f32;
    for ((minutes, label), w) in SLEEP_CHOICES.iter().zip(&labels).zip(&widths) {
        let on = s.system.prefs.sleep_minutes == *minutes;
        let kind = if on { ButtonKind::On } else { ButtonKind::Plain };
        let b = Rect::new(x, r.center_y() - 22.0, *w, 44.0);
        widgets::button(ui, b, kind, Label::new(label, 16.0), Action::Settings(Act::Sleep(*minutes)), true);
        x += w + 6.0;
    }

    // Sleep during prints: lets the screen enter standby while printing.
    let r = row(ui, Rect::new(top.x, top.y + 104.0, top.w, 52.0), "Sleep during prints", None, false);
    let on = s.system.prefs.sleep_during_print;
    let b = Rect::new(r.right() - 88.0, r.center_y() - 20.0, 88.0, 40.0);
    widgets::button(
        ui,
        b,
        if on { ButtonKind::On } else { ButtonKind::Plain },
        Label::new(if on { "On" } else { "Off" }, 15.0),
        Action::Settings(Act::SleepDuringPrint(!on)),
        true,
    );

    // Screensaver: the chosen one drawn small; the page of them opens from it.
    let r = row(ui, Rect::new(top.x, top.y + 156.0, top.w, 54.0), "Screensaver", None, false);
    super::saver::row_button(ui, s, r.right(), r.center_y());

    // Touchscreen app: the VO screen or QIDI's app, through the status service's switch.
    let r = row(ui, Rect::new(top.x, top.y + 210.0, top.w, app_h + 1.0), "Touchscreen app", note.as_deref(), false);
    let selected = screen.map_or("valve_oil", |sc| sc.selected.as_str());
    let off = u.screen_disabled() || screen.is_none_or(|sc| !sc.switch.allowed);
    let fallback = screen.is_some_and(|sc| sc.fallback);
    let choices = [("valve_oil", "VO screen"), ("qidi", "QIDI's app")]
        .into_iter()
        .map(|(app, name)| Segment {
            label: Label::new(name, 15.0),
            // While QIDI's app stands in for the VO screen, choosing the VO screen again tries it again.
            on: selected == app && !(fallback && app == "valve_oil"),
            action: Action::Settings(Act::ScreenApp(app.to_string())),
            enabled: !off && (app != "valve_oil" || screen.is_some_and(|sc| sc.installed)),
        })
        .collect::<Vec<_>>();
    let w = segments::width(ui, &choices, 16.0);
    segments::segments(ui, r.right() - w, r.center_y() - 25.0, 44.0, 16.0, choices);

    // The printer: its icon (set in VO UI) beside its name, and its accent.
    let bottom = Rect::new(c.x, top.bottom() + 10.0, c.w, 56.0 + 56.0);
    widgets::card(ui, bottom);
    let r = row(ui, Rect::new(bottom.x, bottom.y, bottom.w, 56.0), "Printer name", None, true);
    let name = s.identity.title();
    let style = TextStyle::new(16.0, CONTROL);
    let w = (16.0 + ui.measure(name, &style).min(300.0) + 12.0 + 17.0 + 16.0).max(200.0);
    let b = Rect::new(r.right() - w, r.center_y() - 24.0, w, 48.0);
    name_button(ui, b, name);
    let tile = Rect::new(b.x - 8.0 - 48.0, r.center_y() - 24.0, 48.0, 48.0);
    let inset = ui.theme.inset;
    ui.push(Step::Box { r: tile, radius: 12.0, fill: inset, ring: None });
    if let Some(mark) = &look.mark {
        let (w, h) = (mark.width as f32, mark.height as f32);
        let (x, y) = ((tile.center_x() - w / 2.0).round(), (tile.center_y() - h / 2.0).round());
        let clip = Rect::new(x, y, w, h);
        ui.push(Step::Image { image: mark.clone(), x: x as i32, y: y as i32, clip, radii: [0.0; 4], opacity: 1.0 });
    }

    let r = row(ui, Rect::new(bottom.x, bottom.y + 56.0, bottom.w, 56.0), "Accent color", None, false);
    let mut x = r.right() - (8.0 * 44.0 + 7.0 * 6.0);
    let accent = s.identity.accent;
    for (i, hex) in PALETTE.iter().enumerate() {
        let color = Color::hex(*hex);
        let sw = Rect::new(x, r.center_y() - 22.0, 44.0, 44.0);
        let t = ui.theme;
        if accent == Some(color) {
            // `0 0 0 2px surface, 0 0 0 4px ink`.
            ui.push(Step::Box { r: sw.inset(-4.0), radius: 16.0, fill: t.ink, ring: None });
            ui.push(Step::Box { r: sw.inset(-2.0), radius: 14.0, fill: t.surface, ring: None });
        }
        ui.push(Step::Box { r: sw, radius: 12.0, fill: color, ring: None });
        if accent == Some(color) {
            ui.push(Step::Icon { icon: Icon::Check, x: sw.x + 12.0, y: sw.y + 12.0, size: 20.0, color: CHECK });
        }
        ui.hit(sw.inset(-3.0), Action::Settings(Act::Accent(i)));
        x += 50.0;
    }
}

/// The name as a `.btn` with the pencil at its right (`justify-between`).
fn name_button(ui: &mut Ui<Action>, b: Rect, name: &str) {
    let action = Action::Settings(Act::EditName);
    let t = ui.theme;
    let fill = if ui.is_pressed(&action) { t.hover_2 } else { t.inset };
    let (line_strong, ink, ink_3) = (t.line_strong, t.ink, t.ink_3);
    ui.push(Step::Box { r: b, radius: 10.0, fill, ring: Some(crate::ui::step::Ring::outset(line_strong, 1.0)) });
    let style = TextStyle::new(16.0, CONTROL);
    let lh = widgets::lh(16.0);
    widgets::text_fit(ui, b.x + 16.0, b.center_y() - lh / 2.0, lh, name, style, ink, b.w - 16.0 - 12.0 - 17.0 - 16.0);
    ui.push(Step::Icon {
        icon: Icon::Pencil,
        x: b.right() - 16.0 - 17.0,
        y: b.center_y() - 8.5,
        size: 17.0,
        color: ink_3,
    });
    ui.hit(b, action);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn brightness_steps() {
        assert_eq!(brightness_at(0.0), 50.0);
        assert_eq!(brightness_at(1.0), 100.0);
        assert_eq!(brightness_at(0.7), 85.0);
        assert_eq!(fraction(85.0), 0.7);
        assert_eq!(fraction(10.0), 0.0);
    }
}
