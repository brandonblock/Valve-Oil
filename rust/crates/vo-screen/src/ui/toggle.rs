//! The mockups' `Toggle`, VO UI's switch: 56 by 32, the accent with a dark knob at the right when on, the inset color
//! with a strong line and a gray knob at the left when off. Faded when it can't be changed now.

use super::frame::Ui;
use super::step::{Ring, Step};
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;

pub const WIDTH: f32 = 56.0;
pub const HEIGHT: f32 = 32.0;
/// The knob's color on the accent, as the mockup's `#1b1407`.
const KNOB_ON: Color = Color::hex(0x1b1407);

/// Draws the switch with its top-left at (x, y). It records no touch target, for a row that is the target itself.
pub fn draw<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, y: f32, on: bool, enabled: bool) {
    let t = ui.theme;
    let r = Rect::new(x, y, WIDTH, HEIGHT);
    let (fill, ring, knob, knob_x) = if on {
        (t.accent, None, KNOB_ON, x + 28.0)
    } else {
        (t.inset, Some(Ring::inset(t.line_strong, 1.0)), t.ink_3, x + 4.0)
    };
    let fade = |c: Color| if enabled { c } else { c.with_alpha(c.a as f32 / 255.0 * 0.45) };
    ui.push(Step::Box {
        r,
        radius: HEIGHT / 2.0,
        fill: fade(fill),
        ring: ring.map(|g| Ring { color: fade(g.color), ..g }),
    });
    ui.push(Step::Box { r: Rect::new(knob_x, y + 4.0, 24.0, 24.0), radius: 12.0, fill: fade(knob), ring: None });
}

/// The switch with its top-left at (x, y). Tapping anywhere in `target` sends `action` when `enabled`.
pub fn toggle<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, y: f32, on: bool, target: Rect, action: A, enabled: bool) {
    draw(ui, x, y, on, enabled);
    if enabled {
        ui.hit(target, action);
    }
}

/// The switch's own touch target at (x, y): a little larger than drawn, so a thumb finds it.
pub fn target(x: f32, y: f32) -> Rect {
    Rect::new(x, y, WIDTH, HEIGHT).inset(-8.0)
}
