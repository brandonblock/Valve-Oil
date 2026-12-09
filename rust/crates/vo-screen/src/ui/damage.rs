//! Which parts of the screen a new frame changes.
//!
//! The steps in one frame and not the other mark where pixels change. Each such area is then grown until every step
//! touching it lies entirely inside it, so each step is drawn whole, except boxes, whose pixels are worked out one by
//! one so drawing one cut to the area is exact, and steps hidden in the area under a later opaque box (a dialog's
//! card). Areas that meet are merged. A frame identical to the last gives no areas and costs nothing to draw.

use super::step::{Item, Step};
use crate::gfx::geom::IRect;
use crate::gfx::hash::FxHashMap;

/// Above this share of the screen, the areas are drawn as one, if that one isn't much bigger than they are together.
const WHOLE_SHARE: f64 = 0.6;
const WHOLE_SLACK: f64 = 1.2;

/// The tallies [`damage`] counts steps in, kept between frames so a frame doesn't allocate them again.
#[derive(Default)]
pub struct Tallies {
    counts: FxHashMap<u64, i32>,
    gone: FxHashMap<u64, i32>,
}

/// The areas to redraw to turn `old` into `new` on a `screen`-sized panel.
pub fn damage(old: &[Item], new: &[Item], screen: IRect) -> Vec<IRect> {
    damage_with(&mut Tallies::default(), old, new, screen)
}

/// [`damage`], counting in tallies kept from frame to frame.
pub fn damage_with(tallies: &mut Tallies, old: &[Item], new: &[Item], screen: IRect) -> Vec<IRect> {
    let mut seeds = changed(tallies, old, new);
    if seeds.is_empty() {
        return seeds;
    }
    seeds.iter_mut().for_each(|r| *r = r.intersect(&screen));
    seeds.retain(|r| !r.is_empty());
    let mut areas = merge(seeds);
    loop {
        let mut grew = false;
        for area in areas.iter_mut() {
            for (i, item) in new.iter().enumerate() {
                let bounds = item.bounds.intersect(&screen);
                if !bounds.intersects(area) || area.contains_rect(&bounds) {
                    continue;
                }
                let touched = bounds.intersect(area);
                if item.step.flat_covers(&touched) {
                    continue;
                }
                // A box's pixels are worked out one by one from its shape, so drawing it cut to the area is exact
                // anywhere, rings and corners too: a dialog's card over a changing screen isn't drawn whole each time.
                if matches!(item.step, Step::Box { .. }) {
                    continue;
                }
                // Hidden there under a later opaque box (a dialog's card over the screen): its pixels in the area
                // don't show, so it needn't be drawn whole.
                if new[i + 1..].iter().any(|above| above.step.opaque_over(&touched)) {
                    continue;
                }
                *area = area.union(&bounds);
                grew = true;
            }
        }
        let before = areas.len();
        areas = merge(areas);
        if !grew && areas.len() == before {
            break;
        }
    }
    let total: i64 = areas.iter().map(IRect::area).sum();
    let all = areas.iter().fold(IRect::default(), |a, r| a.union(r));
    if total as f64 > screen.area() as f64 * WHOLE_SHARE && all.area() as f64 <= total as f64 * WHOLE_SLACK {
        return vec![all];
    }
    areas
}

/// Bounds of the steps only one of the two frames has, counting repeats.
fn changed(tallies: &mut Tallies, old: &[Item], new: &[Item]) -> Vec<IRect> {
    let Tallies { counts, gone } = tallies;
    counts.clear();
    gone.clear();
    for item in old {
        *counts.entry(item.hash).or_default() += 1;
    }
    let mut out = Vec::new();
    for item in new {
        match counts.get_mut(&item.hash) {
            Some(n) if *n > 0 => *n -= 1,
            _ => out.push(item.bounds),
        }
    }
    // What's left of the old frame is gone from the new one.
    gone.extend(counts.iter().filter(|(_, n)| **n > 0).map(|(k, n)| (*k, *n)));
    for item in old.iter().rev() {
        if let Some(n) = gone.get_mut(&item.hash) {
            if *n > 0 {
                *n -= 1;
                out.push(item.bounds);
            }
        }
    }
    out
}

/// Rectangles that overlap or touch, merged into their union until none do.
fn merge(mut rects: Vec<IRect>) -> Vec<IRect> {
    let mut i = 0;
    while i < rects.len() {
        let mut j = i + 1;
        let mut merged = false;
        while j < rects.len() {
            if rects[i].grow(1).intersects(&rects[j]) {
                let r = rects.swap_remove(j);
                rects[i] = rects[i].union(&r);
                merged = true;
            } else {
                j += 1;
            }
        }
        if !merged {
            i += 1;
        }
    }
    rects
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Color;
    use crate::gfx::geom::Rect;
    use crate::gfx::text::{Fonts, TextStyle};
    use crate::ui::step::Ring;

    const SCREEN: IRect = IRect::new(0, 0, 800, 480);

    fn card(fonts: &Fonts, x: f32) -> Item {
        Item::new(
            Step::Box {
                r: Rect::new(x, 60.0, 200.0, 110.0),
                radius: 14.0,
                fill: Color::hex(0x161c25),
                ring: Some(Ring::outset(Color::hex(0x2b3440), 1.0)),
            },
            fonts,
        )
    }

    fn text(fonts: &Fonts, x: f32, s: &str) -> Item {
        Item::new(
            Step::Text { x, baseline: 120.0, text: s.into(), style: TextStyle::new(30.0, 700), color: Color::WHITE },
            fonts,
        )
    }

    #[test]
    fn nothing_changed_nothing_drawn() {
        let fonts = Fonts::new();
        let frame = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°")];
        assert!(damage(&frame, &frame.clone(), SCREEN).is_empty());
    }

    #[test]
    fn a_changed_reading_stays_inside_its_card() {
        let fonts = Fonts::new();
        let old = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°")];
        let new = vec![card(&fonts, 100.0), text(&fonts, 114.0, "42°")];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        let area = areas[0];
        assert!(area.contains_rect(&old[1].bounds) && area.contains_rect(&new[1].bounds));
        assert!(!area.contains_rect(&new[0].bounds), "the card is drawn cut to the text, not whole: {area:?}");
    }

    #[test]
    fn grows_to_hold_steps_it_touches() {
        let fonts = Fonts::new();
        // A label overlapping the changed text's area is redrawn whole.
        let label = text(&fonts, 150.0, "Cooling");
        let old = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°"), label.clone()];
        let new = vec![card(&fonts, 100.0), text(&fonts, 114.0, "141°"), label.clone()];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        assert!(areas[0].contains_rect(&label.bounds));
    }

    #[test]
    fn steps_hidden_under_a_dialog_are_not_drawn_whole() {
        let fonts = Fonts::new();
        // A label under a card laid over it: a change on the card touches the label but doesn't grow to hold it.
        let label = text(&fonts, 90.0, "Cooling down");
        let dialog = card(&fonts, 100.0);
        let old = vec![label.clone(), dialog.clone(), text(&fonts, 114.0, "41°")];
        let new = vec![label.clone(), dialog.clone(), text(&fonts, 114.0, "42°")];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        assert!(!areas[0].contains_rect(&label.bounds), "{areas:?}");
    }

    #[test]
    fn a_change_at_a_cards_edge_redraws_the_card() {
        let fonts = Fonts::new();
        let old = vec![card(&fonts, 100.0)];
        let new = vec![card(&fonts, 101.0)];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas, vec![old[0].bounds.union(&new[0].bounds)]);
    }

    #[test]
    fn far_apart_changes_stay_apart() {
        let fonts = Fonts::new();
        let old =
            vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°"), card(&fonts, 500.0), text(&fonts, 514.0, "60°")];
        let new =
            vec![card(&fonts, 100.0), text(&fonts, 114.0, "42°"), card(&fonts, 500.0), text(&fonts, 514.0, "61°")];
        assert_eq!(damage(&old, &new, SCREEN).len(), 2);
    }

    #[test]
    fn removed_steps_are_redrawn_over() {
        let fonts = Fonts::new();
        let old = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°")];
        let new = vec![card(&fonts, 100.0)];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        assert!(areas[0].contains_rect(&old[1].bounds));
    }

    #[test]
    fn big_changes_become_one_area() {
        let fonts = Fonts::new();
        let old: Vec<Item> = (0..4)
            .map(|i| {
                Item::new(
                    Step::Box {
                        r: Rect::new(i as f32 * 200.0, 0.0, 190.0, 480.0),
                        radius: 0.0,
                        fill: Color::WHITE,
                        ring: None,
                    },
                    &fonts,
                )
            })
            .collect();
        let new: Vec<Item> = (0..4)
            .map(|i| {
                Item::new(
                    Step::Box {
                        r: Rect::new(i as f32 * 200.0, 0.0, 190.0, 480.0),
                        radius: 0.0,
                        fill: Color::BLACK,
                        ring: None,
                    },
                    &fonts,
                )
            })
            .collect();
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas, vec![IRect::from_edges(0, 0, 791, 480)]);
    }

    #[test]
    fn merges_touching_rects() {
        let merged = merge(vec![IRect::new(0, 0, 10, 10), IRect::new(10, 0, 10, 10), IRect::new(50, 50, 5, 5)]);
        assert_eq!(merged.len(), 2);
        assert!(merged.contains(&IRect::new(0, 0, 20, 10)));
    }
}
