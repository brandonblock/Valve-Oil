//! The mockups' brightness slider: a 10 px inset track, the accent up to the value, and a 34 px knob ringed in the
//! accent. The knob's centre sits on the value, so it hangs half its width past either end.
//!
//! The slider records a touch target over its track; the app turns a tap or a drag there into a value with
//! [`value_at`].

use super::frame::Ui;
use super::step::{Ring, Step};
use crate::gfx::geom::Rect;

/// A slider in `r` (the track runs its full width, centred in its height) at `fraction` of the way along.
pub fn slider<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, fraction: f32, action: A) {
    let t = ui.theme;
    let f = fraction.clamp(0.0, 1.0);
    let track = Rect::new(r.x, r.center_y() - 5.0, r.w, 10.0);
    ui.push(Step::Box { r: track, radius: 5.0, fill: t.inset, ring: None });
    let filled = (track.w * f).round();
    if filled > 0.0 {
        ui.push(Step::Box { r: Rect::new(track.x, track.y, filled, track.h), radius: 5.0, fill: t.accent, ring: None });
    }
    let cx = track.x + filled;
    let knob = Rect::new(cx - 17.0, r.center_y() - 17.0, 34.0, 34.0);
    ui.push(Step::Box { r: knob, radius: 17.0, fill: t.page, ring: Some(Ring::inset(t.accent, 3.0)) });
    ui.hit(Rect::new(r.x - 17.0, r.y, r.w + 34.0, r.h), action);
}

/// Where along a slider's target (as [`slider`] records it) `x` is, from 0 to 1.
pub fn value_at(target: Rect, x: f32) -> f32 {
    let track = target.inset_xy(17.0, 0.0);
    ((x - track.x) / track.w.max(1.0)).clamp(0.0, 1.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn values_along_the_track() {
        let target = Rect::new(483.0, 75.0, 284.0, 44.0);
        assert_eq!(value_at(target, 500.0), 0.0);
        assert_eq!(value_at(target, 750.0), 1.0);
        assert_eq!(value_at(target, 625.0), 0.5);
    }
}
