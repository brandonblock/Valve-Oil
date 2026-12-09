//! Drawing steps: a frame is the list of these, in paint order. Each knows the pixels it can touch and, for flat
//! boxes, the area it paints in one color, which is what lets a change be redrawn without redrawing its card.

use crate::gfx::canvas::{rrect_path, Canvas};
use crate::gfx::color::Color;
use crate::gfx::geom::{IRect, Rect};
use crate::gfx::icons::Icon;
use crate::gfx::image::Image;
use crate::gfx::text::{Fonts, TextStyle};
use std::hash::{Hash, Hasher};
use std::rc::Rc;

/// A band around or inside a box: CSS `box-shadow: 0 0 0 <width>` (outset) or `inset 0 0 0 <width>` and `border`
/// (inside).
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Ring {
    pub color: Color,
    pub width: f32,
    pub outset: bool,
}

impl Ring {
    pub fn outset(color: Color, width: f32) -> Ring {
        Ring { color, width, outset: true }
    }

    pub fn inset(color: Color, width: f32) -> Ring {
        Ring { color, width, outset: false }
    }
}

/// One drawing step.
#[derive(Clone, PartialEq, Debug)]
pub enum Step {
    /// A box with rounded corners, filled, with an optional ring.
    Box { r: Rect, radius: f32, fill: Color, ring: Option<Ring> },
    /// One line of text from `x` on `baseline`.
    Text { x: f32, baseline: f32, text: String, style: TextStyle, color: Color },
    /// A lucide icon `size` square at (x, y).
    Icon { icon: Icon, x: f32, y: f32, size: f32, color: Color },
    /// A picture with its top-left at (x, y), shown inside `clip` with rounded corners, at an opacity.
    Image { image: Rc<Image>, x: i32, y: i32, clip: Rect, radii: [f32; 4], opacity: f32 },
    /// A line through points, `width` wide, solid or dashed (on, off).
    Polyline { points: Rc<[(f32, f32)]>, color: Color, width: f32, dash: Option<(f32, f32)> },
    /// A circle, filled and/or stroked (color, width, dash).
    Circle { cx: f32, cy: f32, r: f32, fill: Option<Color>, stroke: Option<(Color, f32, Option<(f32, f32)>)> },
    /// A filament spool as VO UI's `SpoolGlyph` draws it.
    Spool(SpoolLook),
    /// A closed shape through points, filled and/or outlined (color, width, dash), as an SVG `<polygon>`.
    Polygon { points: Rc<[(f32, f32)]>, fill: Option<Color>, stroke: Option<(Color, f32, Option<(f32, f32)>)> },
    /// The Spools screensaver's spool face-on without its turning hub holes, kept as a picture.
    ShelfSpool(ShelfSpool),
}

/// What the Spools screensaver's spool shows besides its hub holes: its flange, the filament wound on it with its
/// rings, the hub's disc, and the accent ring when it feeds the toolhead. Centred on a whole pixel, over the
/// screensaver's opaque background, so the picture of it holds wherever the screensaver drifts it.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct ShelfSpool {
    pub cx: i32,
    pub cy: i32,
    pub r: f32,
    /// The filament's color when the slot holds filament with a known color.
    pub color: Option<Color>,
    pub present: bool,
    pub loaded: bool,
    pub accent: Color,
    pub ink_3: Color,
    pub background: Color,
}

impl ShelfSpool {
    /// How far its drawing reaches from its centre, anti-aliasing included: the accent ring's edge when it feeds the
    /// toolhead, else the flange's.
    fn reach(&self) -> i32 {
        let edge = if self.loaded { self.r + 4.0 + 2.5 / 2.0 } else { self.r + 1.5 / 2.0 };
        (edge + 1.0).ceil() as i32
    }

    fn bounds(&self) -> IRect {
        let k = self.reach();
        IRect::new(self.cx - k, self.cy - k, 2 * k, 2 * k)
    }

    /// A hash of what it looks like, wherever it is.
    fn look_key(&self) -> u64 {
        let mut h = crate::gfx::hash::FxHasher::default();
        "shelf-spool".hash(&mut h);
        hash_f32(self.r, &mut h);
        (self.color, self.present, self.loaded, self.accent, self.ink_3, self.background).hash(&mut h);
        h.finish()
    }
}

/// What a spool glyph shows: VO UI's `SpoolGlyph` without its label.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct SpoolLook {
    pub cx: f32,
    pub cy: f32,
    pub r: f32,
    /// The filament's color when the slot holds filament with a known color.
    pub color: Option<Color>,
    /// Filament is at the slot (drawn as a solid ring when there is no color, dashed when there is none).
    pub present: bool,
    /// The slot feeding the toolhead: a dashed accent ring around it.
    pub loaded: bool,
    pub surface: Color,
    pub ink_3: Color,
    pub line_strong: Color,
    pub accent: Color,
}

fn hash_f32<H: Hasher>(v: f32, h: &mut H) {
    (v + 0.0).to_bits().hash(h);
}

fn hash_color<H: Hasher>(c: &Color, h: &mut H) {
    c.hash(h);
}

impl Step {
    fn hash_into<H: Hasher>(&self, h: &mut H) {
        std::mem::discriminant(self).hash(h);
        match self {
            Step::Box { r, radius, fill, ring } => {
                [r.x, r.y, r.w, r.h, *radius].iter().for_each(|v| hash_f32(*v, h));
                hash_color(fill, h);
                if let Some(ring) = ring {
                    hash_color(&ring.color, h);
                    hash_f32(ring.width, h);
                    ring.outset.hash(h);
                }
            }
            Step::Text { x, baseline, text, style, color } => {
                [*x, *baseline].iter().for_each(|v| hash_f32(*v, h));
                text.hash(h);
                style.key().hash(h);
                hash_color(color, h);
            }
            Step::Icon { icon, x, y, size, color } => {
                icon.hash(h);
                [*x, *y, *size].iter().for_each(|v| hash_f32(*v, h));
                hash_color(color, h);
            }
            Step::Image { image, x, y, clip, radii, opacity } => {
                (image.id, image.width, image.height, x, y).hash(h);
                [clip.x, clip.y, clip.w, clip.h, radii[0], radii[1], radii[2], radii[3], *opacity]
                    .iter()
                    .for_each(|v| hash_f32(*v, h));
            }
            Step::Polyline { points, color, width, dash } => {
                for (x, y) in points.iter() {
                    hash_f32(*x, h);
                    hash_f32(*y, h);
                }
                hash_color(color, h);
                hash_f32(*width, h);
                if let Some((a, b)) = dash {
                    hash_f32(*a, h);
                    hash_f32(*b, h);
                }
            }
            Step::Circle { cx, cy, r, fill, stroke } => {
                [*cx, *cy, *r].iter().for_each(|v| hash_f32(*v, h));
                fill.hash(h);
                if let Some((c, w, dash)) = stroke {
                    hash_color(c, h);
                    hash_f32(*w, h);
                    if let Some((a, b)) = dash {
                        hash_f32(*a, h);
                        hash_f32(*b, h);
                    }
                }
            }
            Step::Spool(s) => {
                [s.cx, s.cy, s.r].iter().for_each(|v| hash_f32(*v, h));
                (s.color, s.present, s.loaded, s.surface, s.ink_3, s.line_strong, s.accent).hash(h);
            }
            Step::Polygon { points, fill, stroke } => {
                for (x, y) in points.iter() {
                    hash_f32(*x, h);
                    hash_f32(*y, h);
                }
                fill.hash(h);
                if let Some((c, w, dash)) = stroke {
                    hash_color(c, h);
                    hash_f32(*w, h);
                    if let Some((a, b)) = dash {
                        hash_f32(*a, h);
                        hash_f32(*b, h);
                    }
                }
            }
            Step::ShelfSpool(s) => {
                (s.cx, s.cy).hash(h);
                s.look_key().hash(h);
            }
        }
    }

    /// A hash of everything that decides this step's pixels.
    pub fn key(&self) -> u64 {
        let mut h = crate::gfx::hash::FxHasher::default();
        self.hash_into(&mut h);
        h.finish()
    }

    /// The pixels this step can change, anti-aliasing included.
    pub fn bounds(&self, fonts: &Fonts) -> IRect {
        match self {
            Step::Box { r, ring, .. } => {
                let out = ring.filter(|ring| ring.outset).map_or(0.0, |ring| ring.width);
                r.inset(-out).outer().grow(1)
            }
            Step::Text { x, baseline, text, style, .. } => {
                text_bounds(*x, *baseline, fonts.measure(text, style), style)
            }
            Step::Icon { x, y, size, .. } => Rect::new(x.round(), y.round(), size.round(), size.round()).outer(),
            Step::Image { clip, .. } => clip.outer().grow(1),
            Step::Polyline { points, width, .. } => {
                let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                for (x, y) in points.iter() {
                    x0 = x0.min(*x);
                    y0 = y0.min(*y);
                    x1 = x1.max(*x);
                    y1 = y1.max(*y);
                }
                if points.is_empty() {
                    return IRect::default();
                }
                Rect::new(x0, y0, x1 - x0, y1 - y0).inset(-width).outer().grow(1)
            }
            Step::Circle { cx, cy, r, stroke, .. } => {
                let w = stroke.map_or(0.0, |(_, w, _)| w);
                Rect::new(cx - r, cy - r, 2.0 * r, 2.0 * r).inset(-w).outer().grow(1)
            }
            Step::Spool(s) => Rect::new(s.cx - s.r, s.cy - s.r, 2.0 * s.r, 2.0 * s.r).inset(-2.5).outer().grow(1),
            Step::Polygon { points, stroke, .. } => {
                if points.is_empty() {
                    return IRect::default();
                }
                let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                for (x, y) in points.iter() {
                    x0 = x0.min(*x);
                    y0 = y0.min(*y);
                    x1 = x1.max(*x);
                    y1 = y1.max(*y);
                }
                let w = stroke.map_or(0.0, |(_, w, _)| w);
                Rect::new(x0, y0, x1 - x0, y1 - y0).inset(-w).outer().grow(1)
            }
            Step::ShelfSpool(s) => s.bounds(),
        }
    }

    /// Whether this step paints all of `area` in one flat color: a box's inside, clear of its ring and of its rounded
    /// corners by a pixel. Drawing the step cut to such an area gives exactly the pixels drawing it whole gives there.
    pub fn flat_covers(&self, area: &IRect) -> bool {
        let Step::Box { r, radius, fill, ring } = self else { return false };
        if fill.a == 0 || area.is_empty() {
            return false;
        }
        let inside = ring.filter(|ring| !ring.outset).map_or(0.0, |ring| ring.width);
        let inner = r.inset(inside);
        if !inner.inner().contains_rect(area) {
            return false;
        }
        // In a corner's square, the area's corner nearest the box's must be inside the arc, with a pixel to spare.
        let round = (radius - inside).max(0.0);
        if round <= 0.0 {
            return true;
        }
        let (left, top, right, bottom) = (area.x as f32, area.y as f32, area.right() as f32, area.bottom() as f32);
        // (arc centre, the area's corner, and which way is out from the centre), for each corner.
        let corners = [
            (inner.x + round, inner.y + round, left, top, -1.0, -1.0),
            (inner.right() - round, inner.y + round, right, top, 1.0, -1.0),
            (inner.right() - round, inner.bottom() - round, right, bottom, 1.0, 1.0),
            (inner.x + round, inner.bottom() - round, left, bottom, -1.0, 1.0),
        ];
        corners.iter().all(|&(cx, cy, x, y, sx, sy)| {
            let (dx, dy) = (x - cx, y - cy);
            let in_square = dx * sx > 0.0 && dy * sy > 0.0;
            !in_square || (dx * dx + dy * dy).sqrt() <= round - 1.0
        })
    }

    /// Whether this step paints all of `area` in one opaque color, hiding whatever is under it there.
    pub fn opaque_over(&self, area: &IRect) -> bool {
        matches!(self, Step::Box { fill, .. } if fill.is_opaque()) && self.flat_covers(area)
    }

    pub fn draw(&self, c: &mut Canvas) {
        match self {
            Step::Box { r, radius, fill, ring } => {
                if let Some(ring) = ring.filter(|ring| ring.outset) {
                    c.fill_band(r.inset(-ring.width), radius + ring.width, *r, *radius, ring.color);
                }
                if fill.a > 0 {
                    c.fill_rrect(*r, *radius, *fill);
                }
                if let Some(ring) = ring.filter(|ring| !ring.outset) {
                    c.fill_band(*r, *radius, r.inset(ring.width), radius - ring.width, ring.color);
                }
            }
            Step::Text { x, baseline, text, style, color } => c.text(*x, *baseline, text, style, *color),
            Step::Icon { icon, x, y, size, color } => c.icon(*icon, *x, *y, *size, *color),
            Step::Image { image, x, y, clip, radii, opacity } => c.image(image, *x, *y, *clip, *radii, *opacity),
            // Sparklines move every few seconds, so a cached layer would mostly be drawn and thrown away.
            Step::Polyline { points, color, width, dash } => c.polyline(points, *width, *color, *dash),
            Step::Circle { cx, cy, r, fill, stroke } => c.circle(*cx, *cy, *r, *fill, *stroke),
            Step::Spool(s) => {
                let key = crate::gfx::hash::hash_of(&self.key());
                c.layer(key, self.bounds(c.fonts), |c| draw_spool(c, s))
            }
            Step::Polygon { points, fill, stroke } => {
                if let (Some(fill), Some(path)) = (fill, polygon_path(points)) {
                    c.fill_path(&path, *fill, tiny_skia::FillRule::EvenOdd);
                }
                if let Some((color, width, dash)) = stroke {
                    let mut closed: Vec<(f32, f32)> = points.to_vec();
                    if let Some(first) = points.first() {
                        closed.push(*first);
                    }
                    c.polyline(&closed, *width, *color, *dash);
                }
            }
            Step::ShelfSpool(s) => {
                let k = s.reach() as f32;
                c.still(s.look_key(), s.bounds(), s.background, |c, x, y| draw_shelf_spool(c, s, x + k, y + k))
            }
        }
    }
}

/// The Spools screensaver's spool, centred at (cx, cy), but for its hub holes, which turn.
fn draw_shelf_spool(c: &mut Canvas, s: &ShelfSpool, cx: f32, cy: f32) {
    let r = s.r;
    if s.loaded {
        c.circle(cx, cy, r + 4.0, None, Some((s.accent, 2.5, None)));
    }
    c.circle(cx, cy, r, Some(Color::hex(0x15181d)), Some((Color::hex(0x2a2f37), 1.5, None)));
    match s.color.filter(|_| s.present) {
        Some(color) => {
            c.circle(cx, cy, r * 0.84, Some(color), None);
            let light = (color.r as u32 + color.g as u32 + color.b as u32) > 3 * 0x99;
            let ring = if light { Color::BLACK.with_alpha(0.13) } else { Color::WHITE.with_alpha(0.13) };
            for k in [0.5, 0.58, 0.66, 0.74] {
                c.circle(cx, cy, r * k, None, Some((ring.over(color), 1.0, None)));
            }
        }
        None if s.present => c.circle(cx, cy, r * 0.78, None, Some((s.ink_3, 1.5, None))),
        None => c.circle(cx, cy, r * 0.78, None, Some((Color::hex(0x3a4049), 1.5, Some((5.0, 6.0))))),
    }
    c.circle(cx, cy, r * 0.38, Some(Color::hex(0x20242b)), Some((Color::hex(0x2f353e), 1.0, None)));
}

/// VO UI's `SpoolGlyph` (ui/src/components/Spool.tsx) without the hub label.
fn draw_spool(c: &mut Canvas, s: &SpoolLook) {
    let (cx, cy, r) = (s.cx, s.cy, s.r);
    let Some(color) = s.color.filter(|_| s.present) else {
        let (stroke, dash) = if s.present { (s.ink_3, None) } else { (s.line_strong, Some((4.0, 4.0))) };
        c.circle(cx, cy, r - 2.0, None, Some((stroke, 1.5, dash)));
        return;
    };
    let light = ((color.r as u32) << 16 | (color.g as u32) << 8 | color.b as u32) > 0x999999;
    let outline = color.luma() < 0.25;
    c.circle(cx, cy, r - 3.0, Some(color), outline.then_some((s.ink_3, 1.2, None)));
    // The highlight: white from 0.5 to 0 across the first 60% of a gradient centred up and left of the middle, drawn
    // at 0.5. In the circle's bounding box: centre at (0.35, 0.3), radius 0.8 of its side.
    let side = 2.0 * (r - 3.0);
    let (fx, fy, gr) = (cx - side / 2.0 + 0.35 * side, cy - side / 2.0 + 0.3 * side, 0.8 * side);
    c.highlight(cx, cy, r - 3.0, (fx, fy, gr), 0.25, 0.6);
    let ring = if light { Color::hex_alpha(0x000000, 2.0 / 15.0) } else { Color::hex_alpha(0xffffff, 2.0 / 15.0) };
    for i in 0..4 {
        c.circle(cx, cy, r * 0.44 + i as f32 * r * 0.11, None, Some((ring, 1.0, None)));
    }
    c.circle(cx, cy, r * 0.38, Some(s.surface), None);
    if s.loaded {
        c.circle(cx, cy, r + 1.0, None, Some((s.accent, 1.5, Some((3.0, 3.0)))));
    }
}

/// A step with its bounds and hash, as a frame keeps it.
#[derive(Clone, Debug)]
pub struct Item {
    pub step: Step,
    pub bounds: IRect,
    pub hash: u64,
}

/// The pixels a line of text `width` wide from `x` on `baseline` can change, anti-aliasing included.
fn text_bounds(x: f32, baseline: f32, width: f32, style: &TextStyle) -> IRect {
    let (up, down) = Fonts::reach(style);
    Rect::new(x - style.size * 0.1, baseline - up, width + style.size * 0.2, up + down).outer().grow(1)
}

impl Item {
    pub fn new(step: Step, fonts: &Fonts) -> Item {
        let bounds = step.bounds(fonts);
        Item::with_bounds(step, bounds)
    }

    /// A line of text whose width the caller measured already ([`Fonts::measure`]), so it isn't measured again.
    pub fn text(x: f32, baseline: f32, text: String, style: TextStyle, color: Color, width: f32) -> Item {
        let bounds = text_bounds(x, baseline, width, &style);
        Item::with_bounds(Step::Text { x, baseline, text, style, color }, bounds)
    }

    fn with_bounds(step: Step, bounds: IRect) -> Item {
        let mut h = crate::gfx::hash::FxHasher::default();
        step.hash_into(&mut h);
        bounds.hash(&mut h);
        Item { step, bounds, hash: h.finish() }
    }
}

fn polygon_path(points: &[(f32, f32)]) -> Option<tiny_skia::Path> {
    let (first, rest) = points.split_first()?;
    let mut pb = tiny_skia::PathBuilder::new();
    pb.move_to(first.0, first.1);
    for (x, y) in rest {
        pb.line_to(*x, *y);
    }
    pb.close();
    pb.finish()
}

/// A rounded rectangle path, re-exported for widgets that draw their own shapes.
pub fn rounded(r: Rect, radius: f32) -> Option<tiny_skia::Path> {
    rrect_path(r, [radius; 4])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn flat_areas_avoid_corners_and_rings() {
        let step = Step::Box {
            r: Rect::new(10.0, 10.0, 100.0, 50.0),
            radius: 14.0,
            fill: Color::hex(0x161c25),
            ring: Some(Ring::inset(Color::WHITE, 1.5)),
        };
        assert!(step.flat_covers(&IRect::from_edges(24, 12, 96, 58)), "between the corners, inside the ring");
        assert!(step.flat_covers(&IRect::from_edges(12, 24, 108, 46)));
        assert!(!step.flat_covers(&IRect::from_edges(11, 24, 50, 30)), "on the ring");
        assert!(step.flat_covers(&IRect::from_edges(17, 17, 40, 40)), "inside the corner's arc");
        assert!(!step.flat_covers(&IRect::from_edges(13, 13, 40, 40)), "outside it");
        assert!(step.flat_covers(&IRect::from_edges(80, 40, 103, 53)), "the bottom-right corner's arc");
        let clear = Step::Box { r: Rect::new(0.0, 0.0, 10.0, 10.0), radius: 0.0, fill: Color::TRANSPARENT, ring: None };
        assert!(!clear.flat_covers(&IRect::new(2, 2, 2, 2)));
    }

    #[test]
    fn same_step_same_hash() {
        let fonts = Fonts::new();
        let t = |s: &str| {
            Item::new(
                Step::Text {
                    x: 1.0,
                    baseline: 20.0,
                    text: s.into(),
                    style: TextStyle::new(14.0, 600),
                    color: Color::WHITE,
                },
                &fonts,
            )
        };
        assert_eq!(t("41°").hash, t("41°").hash);
        assert_ne!(t("41°").hash, t("42°").hash);
    }
}
