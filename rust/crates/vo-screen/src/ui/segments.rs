//! `.seg`: a row of exclusive choices in a surface box with a 1 px line inside, 3 px padding and gaps. The chosen one
//! has the accent tint and ring, as the mockups' `Segments`; the others are ink-2 on nothing.

use super::frame::Ui;
use super::step::{Ring, Step};
use super::widgets::{self, Label, CONTROL};
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;

/// One choice: its label, whether it's the chosen one, what tapping it sends, and whether it can be tapped.
pub struct Segment<'s, A> {
    pub label: Label<'s>,
    pub on: bool,
    pub action: A,
    pub enabled: bool,
}

/// The width a choice takes with `pad` on either side.
pub fn segment_width<A: Clone + PartialEq>(ui: &Ui<A>, label: &Label, pad: f32) -> f32 {
    let tw = if label.text.is_empty() { 0.0 } else { ui.measure(label.text, &TextStyle::new(label.size, CONTROL)) };
    let iw = if label.icon.is_some() { label.icon_size } else { 0.0 };
    let gap = if iw > 0.0 && tw > 0.0 { 6.0 } else { 0.0 };
    2.0 * pad + iw + gap + tw
}

/// The whole control's width for `segments`, each `pad` either side.
pub fn width<A: Clone + PartialEq>(ui: &Ui<A>, segments: &[Segment<A>], pad: f32) -> f32 {
    let inner: f32 = segments.iter().map(|s| segment_width(ui, &s.label, pad)).sum();
    6.0 + inner + 3.0 * (segments.len().saturating_sub(1)) as f32
}

/// Draws the control with its top-left at (x, y), each choice `h` tall and `pad` either side. Returns its width.
pub fn segments<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    x: f32,
    y: f32,
    h: f32,
    pad: f32,
    segments: Vec<Segment<A>>,
) -> f32 {
    let t = ui.theme;
    let w = width(ui, &segments, pad);
    let (surface, line) = (t.surface, t.line);
    ui.push(Step::Box {
        r: Rect::new(x, y, w, h + 6.0),
        radius: 12.0,
        fill: surface,
        ring: Some(Ring::inset(line, 1.0)),
    });
    let mut cx = x + 3.0;
    for s in segments {
        let t = ui.theme;
        let sw = segment_width(ui, &s.label, pad);
        let r = Rect::new(cx, y + 3.0, sw, h);
        let pressed = s.enabled && ui.is_pressed(&s.action);
        let ink = if s.on {
            ui.push(Step::Box { r, radius: 9.0, fill: t.accent_tint, ring: Some(Ring::inset(t.accent, 1.5)) });
            t.accent_ink
        } else {
            if pressed {
                ui.push(Step::Box { r, radius: 9.0, fill: t.hover, ring: None });
            }
            if s.enabled {
                t.ink_2
            } else {
                t.ink_2.with_alpha(0.45)
            }
        };
        widgets::centered_label(ui, r, &s.label, CONTROL, 6.0, ink);
        if s.enabled && !s.on {
            ui.hit(r, s.action);
        }
        cx += sw + 3.0;
    }
    w
}
