//! VO UI's segmented control (`.seg`): short exclusive choices in a surface-colored tray with a 1 px line, 3 px
//! padding and gaps, the chosen one in the accent's tint with an accent ring, as the mockups draw Box tabs and Dry or
//! Heat.

use super::frame::Ui;
use super::step::{Ring, Step};
use super::widgets::{lh, CONTROL};
use crate::gfx::geom::Rect;
use crate::gfx::text::{baseline, TextStyle};

/// One choice: its label, what touching it sends, and whether it can be chosen now.
pub struct Segment<'s, A> {
    pub label: &'s str,
    pub action: A,
    pub enabled: bool,
}

/// The width the tray takes for `labels`, each button `pad_x` either side of `size` px text.
pub fn width<A: Clone + PartialEq>(ui: &Ui<A>, labels: &[&str], pad_x: f32, size: f32) -> f32 {
    let style = TextStyle::new(size, CONTROL);
    let buttons: f32 = labels.iter().map(|l| ui.measure(l, &style) + 2.0 * pad_x).sum();
    buttons + 3.0 * (labels.len() as f32 + 1.0)
}

/// Draws the tray with its top-left at (x, y), buttons `button_h` tall, the `chosen` one marked. Returns its width.
pub fn segments<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    x: f32,
    y: f32,
    button_h: f32,
    pad_x: f32,
    size: f32,
    options: Vec<Segment<A>>,
    chosen: usize,
) -> f32 {
    let t = ui.theme;
    let (surface, line, accent, accent_tint, accent_ink, ink_2, hover) =
        (t.surface, t.line, t.accent, t.accent_tint, t.accent_ink, t.ink_2, t.hover_2);
    let labels: Vec<&str> = options.iter().map(|o| o.label).collect();
    let w = width(ui, &labels, pad_x, size);
    ui.push(Step::Box {
        r: Rect::new(x, y, w, button_h + 6.0),
        radius: 12.0,
        fill: surface,
        ring: Some(Ring::inset(line, 1.0)),
    });
    let style = TextStyle::new(size, CONTROL);
    let mut bx = x + 3.0;
    for (i, o) in options.into_iter().enumerate() {
        let tw = ui.measure(o.label, &style);
        let r = Rect::new(bx, y + 3.0, tw + 2.0 * pad_x, button_h);
        let on = i == chosen;
        let pressed = o.enabled && !on && ui.is_pressed(&o.action);
        if on {
            ui.push(Step::Box { r, radius: 9.0, fill: accent_tint, ring: Some(Ring::inset(accent, 1.5)) });
        } else if pressed {
            ui.push(Step::Box { r, radius: 9.0, fill: hover, ring: None });
        }
        let mut ink = if on { accent_ink } else { ink_2 };
        if !o.enabled {
            ink = ink.with_alpha(0.45);
        }
        let line_h = lh(size);
        ui.push(Step::Text {
            x: r.x + pad_x,
            baseline: baseline(r.center_y() - line_h / 2.0, line_h, size),
            text: o.label.to_string(),
            style,
            color: ink,
        });
        if o.enabled {
            ui.hit(r, o.action);
        }
        bx += r.w + 3.0;
    }
    w
}
