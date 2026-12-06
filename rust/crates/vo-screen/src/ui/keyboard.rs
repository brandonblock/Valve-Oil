//! The on-screen keyboard (mockups `Keyboard`, approved 2026-12-06): three rows of letters, Shift and Backspace beside
//! the last, and a row with the symbols key and the space bar. The symbols key opens digits and punctuation, and
//! `#+=` the rest of printable ASCII, which is all a Wi-Fi password may hold.
//!
//! [`Keys`] is what's typed and how the keyboard is set; [`keyboard`] draws it in a box and records each key as a
//! touch target that sends `action(key)`. Screens keep a `Keys` and feed it the keys tapped with [`Keys::press`].

use super::frame::Ui;
use super::widgets::{self, ButtonKind, Label};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;

/// A key.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Key {
    Char(char),
    Shift,
    Backspace,
    Space,
    Page(Page),
}

/// The keyboard's pages.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Page {
    #[default]
    Letters,
    Symbols,
    More,
}

/// Shift: off, for the next letter, or held until tapped again.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Shift {
    #[default]
    Off,
    Once,
    Lock,
}

/// What's typed, and the keyboard's page and shift.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Keys {
    pub text: String,
    pub page: Page,
    pub shift: Shift,
    /// The most characters it takes.
    pub limit: usize,
}

impl Keys {
    pub fn new(text: &str, limit: usize) -> Keys {
        Keys { text: text.chars().take(limit).collect(), limit, ..Keys::default() }
    }

    /// Applies a tapped key.
    pub fn press(&mut self, key: Key) {
        match key {
            Key::Char(c) => {
                if self.text.chars().count() < self.limit {
                    let upper = self.page == Page::Letters && self.shift != Shift::Off;
                    self.text.push(if upper { c.to_ascii_uppercase() } else { c });
                }
                if self.shift == Shift::Once {
                    self.shift = Shift::Off;
                }
            }
            Key::Space => {
                if self.text.chars().count() < self.limit {
                    self.text.push(' ');
                }
            }
            Key::Backspace => {
                self.text.pop();
            }
            Key::Shift => {
                self.shift = match self.shift {
                    Shift::Off => Shift::Once,
                    Shift::Once => Shift::Lock,
                    Shift::Lock => Shift::Off,
                }
            }
            Key::Page(p) => self.page = p,
        }
    }
}

const LETTERS: [&str; 3] = ["qwertyuiop", "asdfghjkl", "zxcvbnm"];
const SYMBOLS: [&str; 3] = ["1234567890", "-/:;()$&@", ".,?!'\"#"];
const MORE: [&str; 3] = ["[]{}%^*+=_", "\\|~<>`", ".,?!'\"#"];

const GAP: f32 = 6.0;
const KEY_W: f32 = 62.0;
const SIDE_W: f32 = 84.0;
const PAGE_W: f32 = 96.0;

/// Draws the keyboard in `r`: four rows of equal height, 6 apart, keys 62 wide and centred.
pub fn keyboard<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, keys: &Keys, action: impl Fn(Key) -> A) {
    let rows = match keys.page {
        Page::Letters => LETTERS,
        Page::Symbols => SYMBOLS,
        Page::More => MORE,
    };
    let h = (r.h - 3.0 * GAP) / 4.0;
    let upper = keys.page == Page::Letters && keys.shift != Shift::Off;
    for (i, row) in rows.iter().enumerate() {
        let y = r.y + i as f32 * (h + GAP);
        let n = row.chars().count() as f32;
        let sides = if i == 2 { 2.0 * (SIDE_W + GAP) } else { 0.0 };
        let width = n * KEY_W + (n - 1.0) * GAP + sides;
        let mut x = r.center_x() - width / 2.0;
        if i == 2 {
            let (label, key, kind) = match keys.page {
                Page::Letters => {
                    let icon = if keys.shift == Shift::Lock { Icon::ArrowBigUpDash } else { Icon::ArrowBigUp };
                    let kind = if keys.shift == Shift::Off { ButtonKind::Plain } else { ButtonKind::On };
                    (Label::new("", 15.0).icon(icon, 18.0), Key::Shift, kind)
                }
                Page::Symbols => (Label::new("#+=", 15.0), Key::Page(Page::More), ButtonKind::Plain),
                Page::More => (Label::new("123", 15.0), Key::Page(Page::Symbols), ButtonKind::Plain),
            };
            widgets::button(ui, Rect::new(x, y, SIDE_W, h), kind, label, action(key), true);
            x += SIDE_W + GAP;
        }
        for c in row.chars() {
            let shown = if upper { c.to_ascii_uppercase() } else { c };
            let mut buf = [0u8; 4];
            let text = shown.encode_utf8(&mut buf);
            widgets::button(
                ui,
                Rect::new(x, y, KEY_W, h),
                ButtonKind::Plain,
                Label::new(text, 20.0),
                action(Key::Char(c)),
                true,
            );
            x += KEY_W + GAP;
        }
        if i == 2 {
            let label = Label::new("", 15.0).icon(Icon::Delete, 20.0);
            widgets::button(ui, Rect::new(x, y, SIDE_W, h), ButtonKind::Plain, label, action(Key::Backspace), true);
        }
    }
    let y = r.y + 3.0 * (h + GAP);
    let (page_label, page) = if keys.page == Page::Letters { ("123 #", Page::Symbols) } else { ("ABC", Page::Letters) };
    let page_key = Rect::new(r.x, y, PAGE_W, h);
    widgets::button(ui, page_key, ButtonKind::Plain, Label::new(page_label, 15.0), action(Key::Page(page)), true);
    let space = Rect::new(page_key.right() + GAP, y, r.right() - page_key.right() - GAP, h);
    widgets::button(ui, space, ButtonKind::Plain, Label::new("space", 15.0), action(Key::Space), true);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn typing() {
        let mut k = Keys::new("ab", 4);
        k.press(Key::Shift);
        k.press(Key::Char('c'));
        k.press(Key::Char('d'));
        assert_eq!(k.text, "abCd");
        k.press(Key::Char('e'));
        assert_eq!(k.text, "abCd", "the limit holds");
        k.press(Key::Backspace);
        k.press(Key::Page(Page::Symbols));
        k.press(Key::Char('#'));
        assert_eq!(k.text, "abC#");
        k.press(Key::Page(Page::Letters));
        k.press(Key::Shift);
        k.press(Key::Shift);
        assert_eq!(k.shift, Shift::Lock);
        k.press(Key::Backspace);
        k.press(Key::Char('x'));
        assert_eq!(k.text, "abCX");
        assert_eq!(k.shift, Shift::Lock, "a held shift stays");
    }

    #[test]
    fn every_printable_ascii_character_has_a_key() {
        let all: String = LETTERS.concat() + &SYMBOLS.concat() + &MORE.concat();
        for c in (0x21u8..=0x7e).map(char::from) {
            assert!(all.contains(c.to_ascii_lowercase()), "{c} has no key");
        }
    }
}
