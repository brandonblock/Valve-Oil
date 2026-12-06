//! A switch (mockup `Toggle`, approved 2026-12-06 with Print setup): 56 by 32, the accent with its knob at the right
//! when on, the inset color with a strong line and its knob at the left when off.

use super::frame::Ui;
use super::step::{Ring, Step};
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;

pub const WIDTH: f32 = 56.0;
pub const HEIGHT: f32 = 32.0;

/// The switch with its top-left at (x, y). It records no touch target; the row it sits in is the target.
pub fn toggle<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, y: f32, on: bool) {
    let t = ui.theme;
    let r = Rect::new(x, y, WIDTH, HEIGHT);
    if on {
        ui.push(Step::Box { r, radius: HEIGHT / 2.0, fill: t.accent, ring: None });
        let knob = Rect::new(x + 28.0, y + 4.0, 24.0, 24.0);
        ui.push(Step::Box { r: knob, radius: 12.0, fill: Color::hex(0x1b1407), ring: None });
    } else {
        ui.push(Step::Box { r, radius: HEIGHT / 2.0, fill: t.inset, ring: Some(Ring::inset(t.line_strong, 1.0)) });
        let knob = Rect::new(x + 4.0, y + 4.0, 24.0, 24.0);
        ui.push(Step::Box { r: knob, radius: 12.0, fill: t.ink_3, ring: None });
    }
}
