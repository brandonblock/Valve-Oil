//! A list picker over the screen, for choices a `<select>` makes in VO UI: the screen dimmed as the confirm dialogs
//! dim it, a card with the question and one button per option, the chosen one in the accent. Touching outside the
//! card closes it.

use super::frame::Ui;
use super::widgets::{self, lh, ButtonKind, Label, BOLD};
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;

const ROW: f32 = 52.0;
const GAP: f32 = 8.0;
const PAD: f32 = 20.0;

/// An option: its label, what choosing it sends, and whether it's the one chosen now.
pub struct Choice<'s, A> {
    pub label: &'s str,
    pub action: A,
    pub chosen: bool,
}

/// The picker in the middle of `screen`. More than five options take two columns.
pub fn picker<A: Clone + PartialEq>(ui: &mut Ui<A>, screen: Rect, title: &str, choices: &[Choice<A>], dismiss: A) {
    widgets::dim(ui, screen);
    ui.hit(screen, dismiss.clone());
    let cols = if choices.len() > 5 { 2 } else { 1 };
    let rows = choices.len().div_ceil(cols).max(1);
    let w = if cols == 2 { 640.0 } else { 440.0 };
    let max_rows = ((screen.h - 2.0 * PAD - 2.0 * PAD - lh(20.0) - 12.0 + GAP) / (ROW + GAP)).floor().max(1.0) as usize;
    let rows = rows.min(max_rows);
    let h = PAD + lh(20.0) + 12.0 + rows as f32 * (ROW + GAP) - GAP + PAD;
    let card = screen.center(w, h);
    widgets::card(ui, card);
    ui.hit(card, dismiss);
    let inner = card.inset(PAD);
    let ink = ui.theme.ink;
    widgets::text_fit(ui, inner.x, inner.y, lh(20.0), title, TextStyle::new(20.0, BOLD), ink, inner.w);
    let top = inner.y + lh(20.0) + 12.0;
    let cw = (inner.w - GAP * (cols as f32 - 1.0)) / cols as f32;
    for (i, c) in choices.iter().take(rows * cols).enumerate() {
        let (row, col) = (i % rows, i / rows);
        let r = Rect::new(inner.x + col as f32 * (cw + GAP), top + row as f32 * (ROW + GAP), cw, ROW);
        let kind = if c.chosen { ButtonKind::On } else { ButtonKind::Plain };
        let label = ui.fit(c.label, &TextStyle::new(16.0, widgets::CONTROL), r.w - 24.0);
        widgets::button(ui, r, kind, Label::new(&label, 16.0), c.action.clone(), true);
    }
}
