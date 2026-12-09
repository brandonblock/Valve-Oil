//! A number keypad over a dimmed screen, as the mockups' `Keypad` draws it: a card 400 wide with a title and the
//! accepted range, the entry right-aligned with a cursor, digits, Off (unless left out), and backspace in three columns,
//! then Cancel and Set.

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
    /// The card between the keys, which does nothing (touching outside the card cancels).
    Card,
}

/// What the keypad shows.
pub struct KeypadLook<'s> {
    pub title: &'s str,
    /// The accepted range, as "30 to 68 °C".
    pub range: &'s str,
    /// The entry: digits, or "Off".
    pub entry: &'s str,
    /// The entry is the value the keypad opened with, which the first digit replaces (drawn selected).
    pub selected: bool,
    /// The entry was refused: the range shows in red, as VO UI refuses a target with the range in a message.
    pub error: bool,
    pub can_set: bool,
    /// The Off key is offered; without it its place is left empty.
    pub off: bool,
}

/// The longest number the keypad takes.
pub const MAX_DIGITS: usize = 3;

/// The entry after `key`: digits are added up to [`MAX_DIGITS`] (a leading 0 replaced), Delete takes the last off.
/// Off, Cancel, Set, and the card leave it as it is; the caller acts on them.
pub fn press(entry: &str, key: Key) -> String {
    match key {
        Key::Digit(d) if entry == "0" => d.to_string(),
        Key::Digit(d) if entry.len() < MAX_DIGITS => format!("{entry}{d}"),
        Key::Delete => entry[..entry.len().saturating_sub(1)].to_string(),
        _ => entry.to_string(),
    }
}

const W: f32 = 400.0;
const PAD: f32 = 16.0;
const GAP: f32 = 12.0;
const KEY_H: f32 = 52.0;
const KEY_GAP: f32 = 8.0;
const ENTRY_SIZE: f32 = 34.0;

/// The keypad's card, centred in `screen`.
pub fn keypad_card(screen: Rect) -> Rect {
    let entry_h = lh(ENTRY_SIZE) + 16.0;
    let h = PAD + lh(18.0) + GAP + entry_h + GAP + 4.0 * KEY_H + 3.0 * KEY_GAP + GAP + KEY_H + PAD;
    screen.center(W, h)
}

/// Draws the keypad over `screen`; each key sends `on_key(key)`.
pub fn keypad<A: Clone + PartialEq>(ui: &mut Ui<A>, screen: Rect, look: &KeypadLook, on_key: impl Fn(Key) -> A) {
    widgets::dim(ui, screen);
    ui.hit(screen, on_key(Key::Cancel));
    let r = keypad_card(screen);
    widgets::card(ui, r);
    ui.hit(r, on_key(Key::Card));
    let inner = r.inset(PAD);
    let t = ui.theme;
    let (ink, ink_3, bad, inset, accent, tint) = (t.ink, t.ink_3, t.bad, t.inset, t.accent, t.accent_tint);

    // The title and the range on one baseline.
    let base = baseline(inner.y, lh(18.0), 18.0);
    widgets::text(ui, inner.x, inner.y, lh(18.0), look.title, TextStyle::new(18.0, BOLD), ink);
    let range_style = TextStyle::new(14.0, 400);
    let rw = ui.measure(look.range, &range_style);
    ui.push(Step::Text {
        x: inner.right() - rw,
        baseline: base,
        text: look.range.to_string(),
        style: range_style,
        color: if look.error { bad } else { ink_3 },
    });

    // The entry, right-aligned before the cursor.
    let entry = Rect::new(inner.x, inner.y + lh(18.0) + GAP, inner.w, lh(ENTRY_SIZE) + 16.0);
    widgets::rounded(ui, entry, 12.0, inset);
    let cursor_x = entry.right() - 16.0 - 34.0;
    let style = TextStyle::new(ENTRY_SIZE, BOLD);
    let tw = ui.measure(look.entry, &style);
    let text_top = entry.y + 8.0;
    if look.selected && !look.entry.is_empty() {
        let sel = Rect::new(cursor_x - 2.0 - tw - 3.0, entry.center_y() - 21.0, tw + 6.0, 42.0);
        widgets::rounded(ui, sel, 6.0, tint);
    }
    widgets::text(ui, cursor_x - 2.0 - tw, text_top, lh(ENTRY_SIZE), look.entry, style, ink);
    ui.push(Step::Box {
        r: Rect::new(cursor_x, entry.center_y() - 17.0, 3.0, 34.0),
        radius: 0.0,
        fill: accent,
        ring: None,
    });

    // Digits, Off, 0, and backspace.
    let keys = [
        Key::Digit(1),
        Key::Digit(2),
        Key::Digit(3),
        Key::Digit(4),
        Key::Digit(5),
        Key::Digit(6),
        Key::Digit(7),
        Key::Digit(8),
        Key::Digit(9),
        Key::Off,
        Key::Digit(0),
        Key::Delete,
    ];
    let grid_y = entry.bottom() + GAP;
    let kw = (inner.w - 2.0 * KEY_GAP) / 3.0;
    let digits = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"];
    for (i, key) in keys.iter().enumerate() {
        if *key == Key::Off && !look.off {
            continue;
        }
        let (col, row) = ((i % 3) as f32, (i / 3) as f32);
        let kr = Rect::new(inner.x + col * (kw + KEY_GAP), grid_y + row * (KEY_H + KEY_GAP), kw, KEY_H);
        let label = match key {
            Key::Digit(d) => Label::new(digits[*d as usize], 20.0),
            Key::Off => Label::new("Off", 20.0),
            _ => Label::new("", 20.0).icon(Icon::Delete, 22.0),
        };
        widgets::button(ui, kr, ButtonKind::Plain, label, on_key(*key), true);
    }
    let row = Rect::new(inner.x, inner.bottom() - KEY_H, inner.w, KEY_H);
    let half = (row.w - KEY_GAP) / 2.0;
    widgets::button(
        ui,
        Rect::new(row.x, row.y, half, KEY_H),
        ButtonKind::Plain,
        Label::new("Cancel", 16.0),
        on_key(Key::Cancel),
        true,
    );
    let set = Rect::new(row.x + half + KEY_GAP, row.y, half, KEY_H);
    widgets::button(ui, set, ButtonKind::Primary, Label::new("Set", 16.0), on_key(Key::Set), look.can_set);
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
        assert_eq!(press("25", Key::Card), "25");
    }
}
