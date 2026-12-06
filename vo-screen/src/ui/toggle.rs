//! The mockups' `Toggle`: a 56 by 32 switch, filled with the accent and its knob right when on, inset with a strong
//! line and its knob left when off. Faded when it can't be changed now.

use super::frame::Ui;
use super::step::{Ring, Step};
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;

pub const WIDTH: f32 = 56.0;
pub const HEIGHT: f32 = 32.0;
/// The knob's color on the accent, as the mockup's `#1b1407`.
const KNOB_ON: Color = Color::hex(0x1b1407);

/// A toggle with its top-left at (x, y) that sends `action` when tapped and `enabled`.
pub fn toggle<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, y: f32, on: bool, action: A, enabled: bool) {
    let t = ui.theme;
    let fade = |c: Color| if enabled { c } else { c.with_alpha(c.a as f32 / 255.0 * 0.45) };
    let r = Rect::new(x, y, WIDTH, HEIGHT);
    let (fill, ring, knob, knob_x) = if on {
        (t.accent, None, KNOB_ON, x + 28.0)
    } else {
        (t.inset, Some(Ring::inset(fade(t.line_strong), 1.0)), t.ink_3, x + 4.0)
    };
    ui.push(Step::Box { r, radius: HEIGHT / 2.0, fill: fade(fill), ring });
    ui.push(Step::Box { r: Rect::new(knob_x, y + 4.0, 24.0, 24.0), radius: 12.0, fill: fade(knob), ring: None });
    if enabled {
        // A little larger than drawn, so a thumb finds it.
        ui.hit(r.inset(-8.0), action);
    }
}
