//! A slider as the mockups draw one: a 10 px track in the inset color filled with the accent up to the value, and a
//! 34 px round thumb with a 3 px accent border centred on the value. The value is changed by dragging (the app turns a
//! drag into a value with [`slider_value`], or a touch along it with [`value_at`]) and is sent when the finger lifts,
//! as VO UI's sliders send theirs.

use super::frame::Ui;
use super::step::Step;
use crate::gfx::geom::Rect;

/// The thumb's diameter.
pub const THUMB: f32 = 34.0;

/// Draws a slider across `r` (its height is the thumb's area) at `fraction` from 0 to 1. Touching anywhere in `target`
/// sends `action`, so a drag can start from it.
pub fn slider<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, fraction: f32, target: Rect, action: A) {
    let t = ui.theme;
    let (inset, accent, page) = (t.inset, t.accent, t.page);
    let f = fraction.clamp(0.0, 1.0);
    let track = Rect::new(r.x, r.center_y() - 5.0, r.w, 10.0);
    ui.push(Step::Box { r: track, radius: 5.0, fill: inset, ring: None });
    let w = (track.w * f).round();
    if w > 0.0 {
        ui.push(Step::Box { r: Rect::new(track.x, track.y, w, track.h), radius: 5.0, fill: accent, ring: None });
    }
    // CSS's 3 px border inside the 34 px box: a 3 px stroke centred 1.5 px inside its edge.
    let half = THUMB / 2.0;
    ui.push(Step::Circle {
        cx: r.x + track.w * f,
        cy: r.center_y(),
        r: half - 1.5,
        fill: Some(page),
        stroke: Some((accent, 3.0, None)),
    });
    ui.hit(target, action);
}

/// The value a drag of `dx` pixels along a track `width` wide makes of `from`, in `min..=max` by `step`, as VO UI's
/// slider follows a finger: relative to where it landed, not jumping to it.
pub fn slider_value(from: f32, dx: f32, width: f32, min: f32, max: f32, step: f32) -> f32 {
    let raw = from + dx / width.max(1.0) * (max - min);
    let snapped = min + ((raw - min) / step).round() * step;
    snapped.clamp(min, max)
}

/// The touch target over a slider in `r`: its height, and half the thumb past either end, where the thumb can hang.
pub fn target(r: Rect) -> Rect {
    Rect::new(r.x - THUMB / 2.0, r.y, r.w + THUMB, r.h)
}

/// Where along a slider's [`target`] `x` is, from 0 to 1.
pub fn value_at(target: Rect, x: f32) -> f32 {
    let track = target.inset_xy(THUMB / 2.0, 0.0);
    ((x - track.x) / track.w.max(1.0)).clamp(0.0, 1.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn follows_the_finger_from_where_it_landed() {
        assert_eq!(slider_value(40.0, 0.0, 328.0, 0.0, 100.0, 1.0), 40.0);
        assert_eq!(slider_value(40.0, 164.0, 328.0, 0.0, 100.0, 1.0), 90.0);
        assert_eq!(slider_value(40.0, 400.0, 328.0, 0.0, 100.0, 1.0), 100.0);
        assert_eq!(slider_value(40.0, -400.0, 328.0, 0.0, 100.0, 1.0), 0.0);
    }

    #[test]
    fn values_along_the_track() {
        let target = Rect::new(483.0, 75.0, 284.0, 44.0);
        assert_eq!(value_at(target, 500.0), 0.0);
        assert_eq!(value_at(target, 750.0), 1.0);
        assert_eq!(value_at(target, 625.0), 0.5);
    }
}
