//! `.seg`: VO UI's segmented control, as the mockups' `Segments` draws it in the top bar: options 38 tall with 16 px
//! sides in a surface box with a 1 px line, 3 px padding and gaps, the chosen one in the accent's tint with an accent
//! ring.

use super::frame::Ui;
use super::step::{Ring, Step};
use super::widgets::{lh, CONTROL};
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};

/// One option: its icon, its name, what touching it sends, and whether it's the chosen one.
pub struct Segment<'s, A> {
    pub icon: Option<Icon>,
    pub text: &'s str,
    pub action: A,
    pub on: bool,
}

const PAD: f32 = 3.0;
const HEIGHT: f32 = 38.0;
const SIDE: f32 = 16.0;
const SIZE: f32 = 15.0;
const ICON: f32 = 17.0;
const GAP: f32 = 6.0;

/// The height the control takes.
pub const SEGMENTS_HEIGHT: f32 = HEIGHT + 2.0 * PAD;

/// Draws the options from (x, y), the control's top-left. Returns its width.
pub fn segments<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, y: f32, options: &[Segment<A>]) -> f32 {
    let t = ui.theme;
    let style = TextStyle::new(SIZE, CONTROL);
    let widths: Vec<f32> = options
        .iter()
        .map(|o| {
            let icon = if o.icon.is_some() { ICON + GAP } else { 0.0 };
            2.0 * SIDE + icon + ui.measure(o.text, &style)
        })
        .collect();
    let w = 2.0 * PAD + widths.iter().sum::<f32>() + PAD * (options.len().saturating_sub(1)) as f32;
    let (surface, line) = (t.surface, t.line);
    ui.push(Step::Box {
        r: Rect::new(x, y, w, SEGMENTS_HEIGHT),
        radius: 12.0,
        fill: surface,
        ring: Some(Ring::inset(line, 1.0)),
    });
    let mut pen = x + PAD;
    for (o, bw) in options.iter().zip(widths) {
        let r = Rect::new(pen, y + PAD, bw, HEIGHT);
        let t = ui.theme;
        let (fill, ring, ink) = if o.on {
            (t.accent_tint, Some(Ring::inset(t.accent, 1.5)), t.accent_ink)
        } else if ui.is_pressed(&o.action) {
            (t.hover, None, t.ink)
        } else {
            (Color::TRANSPARENT, None, t.ink_2)
        };
        if fill.a > 0 || ring.is_some() {
            ui.push(Step::Box { r, radius: 9.0, fill, ring });
        }
        let mut cx = r.x + SIDE;
        if let Some(icon) = o.icon {
            ui.push(Step::Icon { icon, x: cx, y: r.center_y() - ICON / 2.0, size: ICON, color: ink });
            cx += ICON + GAP;
        }
        let top = r.center_y() - lh(SIZE) / 2.0;
        ui.push(Step::Text {
            x: cx,
            baseline: baseline(top, lh(SIZE), SIZE),
            text: o.text.to_string(),
            style,
            color: ink,
        });
        ui.hit(r, o.action.clone());
        pen += bw + PAD;
    }
    w
}
