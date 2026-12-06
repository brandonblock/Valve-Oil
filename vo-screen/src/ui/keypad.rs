//! The number keypad over the screen (mockup `Keypad`, approved 2026-12-06 with Control's temperatures): a card 400
//! wide with a title and the range, the number typed so far with a cursor, keys 1 to 9, Off, 0, and delete, and
//! Cancel and Set.

use super::frame::Ui;
use super::step::Step;
use super::widgets::{self, lh, ButtonKind, Label, BOLD};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};

/// A key on the keypad.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Key {
    Digit(u8),
    Off,
    Delete,
    Cancel,
    Set,
}

/// The longest number the keypad takes.
pub const MAX_DIGITS: usize = 3;

/// The entry after `key`: digits are added up to [`MAX_DIGITS`] (a leading 0 replaced), Delete takes the last off.
/// Off, Cancel, and Set leave it as it is; the caller acts on them.
pub fn press(entry: &str, key: Key) -> String {
    match key {
        Key::Digit(d) if entry == "0" => d.to_string(),
        Key::Digit(d) if entry.len() < MAX_DIGITS => format!("{entry}{d}"),
        Key::Delete => entry[..entry.len().saturating_sub(1)].to_string(),
        _ => entry.to_string(),
    }
}

/// The keypad in the middle of `screen` over a dimmed screen. `entry` is what's typed; `range` is shown at the top
/// right, in red when `error`. Set is offered only when `can_set`. Touching outside the card sends Cancel's action.
pub fn keypad<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    screen: Rect,
    title: &str,
    range: &str,
    error: bool,
    entry: &str,
    can_set: bool,
    on: impl Fn(Key) -> A,
) {
    widgets::dim(ui, screen);
    ui.hit(screen, on(Key::Cancel));
    let r = screen.center(400.0, 448.0);
    widgets::card(ui, r);
    ui.hit(r, on(Key::Cancel));
    let t = ui.theme;
    let (ink, ink_3, bad, inset, accent_ink) = (t.ink, t.ink_3, t.bad, t.inset, t.accent_ink);
    let inner = r.inset(16.0);

    // The title and range on one baseline.
    let base = baseline(inner.y, lh(18.0), 18.0);
    let title_style = TextStyle::new(18.0, BOLD);
    ui.push(Step::Text { x: inner.x, baseline: base, text: title.to_string(), style: title_style, color: ink });
    let range_style = TextStyle::new(14.0, 400);
    let w = ui.measure(range, &range_style);
    let color = if error { bad } else { ink_3 };
    ui.push(Step::Text { x: inner.right() - w, baseline: base, text: range.to_string(), style: range_style, color });

    // The entry, right-aligned with the cursor after it.
    let field = Rect::new(inner.x, inner.y + lh(18.0) + 12.0, inner.w, 8.0 + lh(34.0) + 8.0);
    widgets::rounded(ui, field, 12.0, inset);
    let style = TextStyle::new(34.0, BOLD);
    let cursor = Rect::new(field.right() - 16.0 - 3.0, field.center_y() - 17.0, 3.0, 34.0);
    widgets::text_right(ui, cursor.x - 1.0, field.y + 8.0, lh(34.0), entry, style, ink);
    widgets::rounded(ui, cursor, 1.0, accent_ink);

    // 1 to 9, Off, 0, delete.
    let keys_top = field.bottom() + 12.0;
    let kw = (inner.w - 16.0) / 3.0;
    let labels = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "Off", "0", ""];
    for (i, text) in labels.iter().enumerate() {
        let (col, row) = ((i % 3) as f32, (i / 3) as f32);
        let k = Rect::new(inner.x + col * (kw + 8.0), keys_top + row * 60.0, kw, 52.0);
        let key = match i {
            9 => Key::Off,
            10 => Key::Digit(0),
            11 => Key::Delete,
            n => Key::Digit(n as u8 + 1),
        };
        let label =
            if key == Key::Delete { Label::new("", 20.0).icon(Icon::Delete, 22.0) } else { Label::new(text, 20.0) };
        widgets::button(ui, k, ButtonKind::Plain, label, on(key), true);
    }

    let row = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    let half = (row.w - 8.0) / 2.0;
    widgets::button(
        ui,
        Rect::new(row.x, row.y, half, row.h),
        ButtonKind::Plain,
        Label::new("Cancel", 16.0),
        on(Key::Cancel),
        true,
    );
    let set = Rect::new(row.x + half + 8.0, row.y, half, row.h);
    widgets::button(ui, set, ButtonKind::Primary, Label::new("Set", 16.0), on(Key::Set), can_set);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn typing() {
        assert_eq!(press("", Key::Digit(2)), "2");
        assert_eq!(press("25", Key::Digit(0)), "250");
        assert_eq!(press("250", Key::Digit(5)), "250", "three digits at most");
        assert_eq!(press("0", Key::Digit(6)), "6");
        assert_eq!(press("25", Key::Delete), "2");
        assert_eq!(press("", Key::Delete), "");
        assert_eq!(press("25", Key::Set), "25");
    }
}
