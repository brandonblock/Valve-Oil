//! A canvas over one region of the upright 800x480 screen. Drawing calls take screen coordinates; whatever falls
//! outside the region is cut off, so drawing a frame region by region gives the same pixels as drawing it whole.
//!
//! A pixel is blue, green, red, and 255 in memory, the printers' framebuffers' order, so a finished region goes to
//! the panel without converting it.

use crate::gfx::color::Color;
use crate::gfx::geom::{IRect, Rect};
use crate::gfx::icons::{Icons, Mask};
use crate::gfx::image::Image;
use crate::gfx::text::{Fonts, TextStyle};
use std::rc::Rc;
use tiny_skia::{FillRule, Paint, Path, PathBuilder, PixmapMut, Stroke, StrokeDash, Transform};

/// Cached layers kept at most; a screen has a few spools.
const LAYER_LIMIT: usize = 48;
/// Still pictures kept at most: the Spools screensaver shows eight spools at a time.
const STILL_LIMIT: usize = 16;

/// The kept coverage buffer ([`Icons::coverage`]), `n` long and zeroed. Shapes take it one at a time.
fn coverage(icons: &Icons, n: usize) -> std::cell::RefMut<'_, Vec<f32>> {
    let mut cov = icons.coverage.borrow_mut();
    cov.clear();
    // A rare large shape's room isn't held for good.
    if cov.capacity() > COVERAGE_KEPT.max(n) {
        cov.shrink_to(COVERAGE_KEPT.max(n));
    }
    cov.resize(n, 0.0);
    cov
}

/// The coverage buffer's room kept: a Box spool's circle, about 130 px square.
const COVERAGE_KEPT: usize = 16 * 1024;

/// How far a Bézier control point sits along a quarter circle's tangent.
const KAPPA: f32 = 0.552_284_8;

pub struct Canvas<'a> {
    pixmap: PixmapMut<'a>,
    region: IRect,
    pub fonts: &'a Fonts,
    pub icons: &'a Icons,
}

/// A path for a rectangle with each corner rounded by its own radius: top-left, top-right, bottom-right, bottom-left.
pub fn rrect_path(r: Rect, radii: [f32; 4]) -> Option<Path> {
    if r.w <= 0.0 || r.h <= 0.0 {
        return None;
    }
    let limit = r.w.min(r.h) / 2.0;
    let [tl, tr, br, bl] = radii.map(|v| v.clamp(0.0, limit));
    let (x0, y0, x1, y1) = (r.x, r.y, r.right(), r.bottom());
    let mut pb = PathBuilder::new();
    pb.move_to(x0 + tl, y0);
    pb.line_to(x1 - tr, y0);
    if tr > 0.0 {
        pb.cubic_to(x1 - tr + tr * KAPPA, y0, x1, y0 + tr - tr * KAPPA, x1, y0 + tr);
    }
    pb.line_to(x1, y1 - br);
    if br > 0.0 {
        pb.cubic_to(x1, y1 - br + br * KAPPA, x1 - br + br * KAPPA, y1, x1 - br, y1);
    }
    pb.line_to(x0 + bl, y1);
    if bl > 0.0 {
        pb.cubic_to(x0 + bl - bl * KAPPA, y1, x0, y1 - bl + bl * KAPPA, x0, y1 - bl);
    }
    pb.line_to(x0, y0 + tl);
    if tl > 0.0 {
        pb.cubic_to(x0, y0 + tl - tl * KAPPA, x0 + tl - tl * KAPPA, y0, x0 + tl, y0);
    }
    pb.close();
    pb.finish()
}

/// A rounded rectangle measured pixel by pixel: which pixels it covers whole, and how much of the others.
struct RoundedRect {
    r: Rect,
    /// Top-left, top-right, bottom-right, bottom-left, each at most half the shorter side.
    radii: [f32; 4],
    cx: f32,
    cy: f32,
}

impl RoundedRect {
    fn new(r: Rect, radii: [f32; 4]) -> RoundedRect {
        let limit = r.w.min(r.h) / 2.0;
        RoundedRect { r, radii: radii.map(|v| v.clamp(0.0, limit)), cx: r.center_x(), cy: r.center_y() }
    }

    /// The pixels of row `py` it covers whole, as `[start, end)`; empty when none.
    fn solid_span(&self, py: i32) -> (i32, i32) {
        let (top, bottom) = (py as f32, py as f32 + 1.0);
        if top < self.r.y || bottom > self.r.bottom() {
            return (0, 0);
        }
        self.straight_span(py)
    }

    /// The pixels of row `py` clear of the corners, as `[start, end)`: their coverage depends on the row alone.
    fn straight_span(&self, py: i32) -> (i32, i32) {
        let (top, bottom) = (py as f32, py as f32 + 1.0);
        let [tl, tr, br, bl] = self.radii;
        let near_top = |radius: f32| top < self.r.y + radius;
        let near_bottom = |radius: f32| bottom > self.r.bottom() - radius;
        let left = if near_top(tl) { tl } else { 0.0 }.max(if near_bottom(bl) { bl } else { 0.0 });
        let right = if near_top(tr) { tr } else { 0.0 }.max(if near_bottom(br) { br } else { 0.0 });
        let (a, b) = ((self.r.x + left).ceil() as i32, (self.r.right() - right).floor() as i32);
        if a < b {
            (a, b)
        } else {
            (0, 0)
        }
    }

    /// Whether row `py` lies whole inside it, clear of every corner, where each pixel's coverage depends only on its
    /// column and on which half of the box the row is in.
    fn middle(&self, py: i32) -> bool {
        let [tl, tr, br, bl] = self.radii;
        py as f32 >= self.r.y + tl.max(tr) && py as f32 + 1.0 <= self.r.bottom() - bl.max(br)
    }

    /// Whether row `py`'s pixel centres are in its upper half, which takes the top corners' radii.
    fn upper(&self, py: i32) -> bool {
        py as f32 + 0.5 < self.cy
    }

    /// Of row `py`, the pixels it certainly covers whole, as `[start, end)`, and the span outside which it certainly
    /// covers none, from where the row crosses each side's corner arc: two square roots a side. Each bound keeps a
    /// pixel's margin, so a pixel near an arc is always left to [`RoundedRect::coverage`].
    fn row_bounds(&self, py: i32) -> ((i32, i32), (i32, i32)) {
        let y = py as f32 + 0.5;
        let [tl, tr, br, bl] = self.radii;
        let (left, right) = if y < self.cy { (tl, tr) } else { (bl, br) };
        // For a side's radius: how far past the straight edge's end (`qx` in `coverage`) a pixel centre on this row is
        // still covered whole, and still covered at all. None when no pixel of that half is.
        let reach = |radius: f32| {
            let qy = (y - self.cy).abs() - (self.r.h / 2.0 - radius);
            let (inside, outside) = (radius - 0.5, radius + 0.5);
            let whole = match qy {
                q if q > inside => None,
                q if q <= 0.0 => Some(inside),
                q => Some((inside * inside - q * q).sqrt()),
            };
            let any = match qy {
                q if q >= outside => None,
                q if q <= 0.0 => Some(outside),
                q => Some((outside * outside - q * q).sqrt()),
            };
            (whole, any)
        };
        let ((left_whole, left_any), (right_whole, right_any)) = (reach(left), reach(right));
        // Where each side's straight edge ends; a pixel centre at x is `qx` = start - x past the left one.
        let start = self.cx - (self.r.w / 2.0 - left);
        let end = self.cx + (self.r.w / 2.0 - right);
        // The first pixel whose centre is in the right half.
        let half = (self.cx - 0.5).ceil() as i32;
        let whole = match (left_whole, right_whole) {
            (Some(l), Some(r)) => ((start - l + 0.5).ceil() as i32, (end + r - 1.5).floor() as i32 + 1),
            _ => (0, 0),
        };
        let any = (
            left_any.map_or(half, |l| (start - l - 1.5).floor() as i32 + 1),
            right_any.map_or(half, |r| (end + r + 0.5).ceil() as i32),
        );
        (whole, any)
    }

    /// How much of pixel (px, py) it covers, 0 to 1, from the distance of the pixel's centre to its edge.
    #[inline]
    fn coverage(&self, px: i32, py: i32) -> f32 {
        let (x, y) = (px as f32 + 0.5, py as f32 + 0.5);
        let [tl, tr, br, bl] = self.radii;
        let radius = match (x < self.cx, y < self.cy) {
            (true, true) => tl,
            (false, true) => tr,
            (false, false) => br,
            (true, false) => bl,
        };
        let qx = (x - self.cx).abs() - (self.r.w / 2.0 - radius);
        let qy = (y - self.cy).abs() - (self.r.h / 2.0 - radius);
        if qx <= 0.0 || qy <= 0.0 {
            // Beside a straight edge: the distance is to that edge.
            return (0.5 + radius - qx.max(qy)).clamp(0.0, 1.0);
        }
        // In a corner: by the distance to the arc's centre, worked out only near the arc.
        let d2 = qx * qx + qy * qy;
        let (inside, outside) = ((radius - 0.5).max(0.0), radius + 0.5);
        if d2 <= inside * inside {
            1.0
        } else if d2 >= outside * outside {
            0.0
        } else {
            (outside - d2.sqrt()).clamp(0.0, 1.0)
        }
    }
}

/// A circle's path.
pub fn circle_path(cx: f32, cy: f32, r: f32) -> Option<Path> {
    PathBuilder::from_circle(cx, cy, r.max(0.01))
}

/// tiny-skia's paint for a color. It writes red, green, blue, alpha, so it is given the color with red and blue
/// changed over, and what it draws lands in the canvas's order.
fn paint(color: Color) -> Paint<'static> {
    let mut p = Paint::default();
    p.set_color(tiny_skia::Color::from_rgba8(color.b, color.g, color.r, color.a));
    p.anti_alias = true;
    p
}

/// An opaque pixel as the canvas stores it: B, G, R, 255 bytes in memory.
#[inline]
fn pack(c: Color) -> u32 {
    u32::from_ne_bytes([c.b, c.g, c.r, 255])
}

/// Sets every pixel of `span` to `px`, eight pixels a store. The program is optimized for size when it's linked, which
/// leaves `[u32]::fill` storing one pixel at a time, three cycles a pixel on the printers' cores.
#[inline]
pub fn fill_span(span: &mut [u32], px: u32) {
    #[cfg(target_arch = "aarch64")]
    {
        use std::arch::aarch64::{vdupq_n_u32, vst1q_u32};
        let mut chunks = span.chunks_exact_mut(8);
        // SAFETY: NEON is part of every aarch64 core; each store writes four u32s inside an eight-u32 chunk.
        unsafe {
            let v = vdupq_n_u32(px);
            for c in &mut chunks {
                vst1q_u32(c.as_mut_ptr(), v);
                vst1q_u32(c.as_mut_ptr().add(4), v);
            }
        }
        chunks.into_remainder().iter_mut().for_each(|p| *p = px);
    }
    #[cfg(not(target_arch = "aarch64"))]
    span.fill(px);
}

/// `src` (an opaque packed color) over the opaque `dst` at alpha `a` (0 to 255), two channels at a time.
#[inline]
fn blend(dst: u32, src: u32, a: u32) -> u32 {
    let ia = 255 - a;
    let rb = (src & 0x00ff_00ff) * a + (dst & 0x00ff_00ff) * ia + 0x0080_0080;
    let g = ((src >> 8) & 0xff) * a + ((dst >> 8) & 0xff) * ia + 0x80;
    let rb = ((rb + ((rb >> 8) & 0x00ff_00ff)) >> 8) & 0x00ff_00ff;
    let g = ((g + (g >> 8)) >> 8) & 0xff;
    0xff00_0000 | rb | g << 8
}

/// A premultiplied `src` scaled by `k` (0 to 256) over the opaque `dst`.
#[inline]
fn over(dst: u32, src: u32, k: u32) -> u32 {
    let sa = ((src >> 24) * k) >> 8;
    if sa == 0 {
        return dst;
    }
    let ia = 255 - sa;
    let scale = |shift: u32| {
        let s = (((src >> shift) & 0xff) * k) >> 8;
        let d = (dst >> shift) & 0xff;
        let v = d * ia + 128;
        (s + ((v + (v >> 8)) >> 8)).min(255)
    };
    0xff00_0000 | scale(0) | scale(8) << 8 | scale(16) << 16
}

/// The runs [`shade_row`] gives a row between a box's corners, kept without allocating: the C library's allocator
/// costs about a microsecond on the printers' cores, and a box is drawn once for each band it crosses.
struct Runs {
    len: usize,
    runs: [(i32, i32, u32); 16],
}

impl Runs {
    /// The row's runs, or None when there are more than it holds.
    fn of(shape: &RoundedRect, hole: Option<&RoundedRect>, py: i32, area: IRect, ca: u32) -> Option<Runs> {
        let mut out = Runs { len: 0, runs: [(0, 0, 0); 16] };
        let mut fits = true;
        shade_row(shape, hole, py, area, ca, |a, b, alpha| match out.runs.get_mut(out.len) {
            Some(slot) => {
                *slot = (a, b, alpha);
                out.len += 1;
            }
            None => fits = false,
        });
        fits.then_some(out)
    }

    fn iter(&self) -> impl Iterator<Item = &(i32, i32, u32)> {
        self.runs[..self.len].iter()
    }
}

/// Row `py` of a rounded rectangle less an optional hole, in `area`, as runs of pixels `[start, end)` and the alpha
/// (0 to 255) each is blended at: pixels covered whole at `ca`, pixels where both shapes' edges run straight at one
/// coverage worked out once, and each pixel near an edge or arc at its own.
fn shade_row(
    shape: &RoundedRect,
    hole: Option<&RoundedRect>,
    py: i32,
    area: IRect,
    ca: u32,
    mut emit: impl FnMut(i32, i32, u32),
) {
    let (whole, any) = shape.row_bounds(py);
    let (hole_whole, hole_any) = hole.map_or(((0, 0), (0, 0)), |h| h.row_bounds(py));
    let mut flat = shape.straight_span(py);
    if let Some(h) = hole {
        let (a, b) = h.straight_span(py);
        flat = (flat.0.max(a), flat.1.min(b));
    }
    let flat_alpha = if flat.0 < flat.1 {
        let mut c = shape.coverage(flat.0, py);
        if let Some(h) = hole {
            c = (c - h.coverage(flat.0, py)).max(0.0);
        }
        (c * ca as f32 + 0.5) as u32
    } else {
        0
    };
    let within = |x: i32, (a, b): (i32, i32)| x >= a && x < b;
    let edges = [whole.0, whole.1, hole_whole.0, hole_whole.1, hole_any.0, hole_any.1, flat.0, flat.1];
    let (mut x, end) = (area.x.max(any.0), area.right().min(any.1));
    while x < end {
        let next = edges.iter().copied().filter(|&e| e > x).fold(end, i32::min);
        if within(x, hole_whole) {
            // Inside the hole: nothing.
        } else if within(x, whole) && !within(x, hole_any) {
            emit(x, next, ca);
        } else if within(x, flat) {
            emit(x, next, flat_alpha);
        } else {
            for p in x..next {
                let mut cov = shape.coverage(p, py);
                if let Some(h) = hole {
                    cov = (cov - h.coverage(p, py)).max(0.0);
                }
                if cov > 0.0 {
                    emit(p, p + 1, (cov * ca as f32 + 0.5) as u32);
                }
            }
        }
        x = next;
    }
}

/// Coverage of a line through points that only move right, as a sparkline's do, column by column: in each pixel
/// column the line is a vertical run as thick as the stroke across its slope, covering each pixel by how much of it
/// the run overlaps. One square root a column instead of one a pixel.
fn sweep_columns(points: &[(f32, f32)], half: f32, area: IRect, cov: &mut [f32]) {
    let mut seg = 0;
    for px in area.x..area.right() {
        let x = px as f32 + 0.5;
        if x < points[0].0 - half || x > points[points.len() - 1].0 + half {
            continue;
        }
        while seg + 2 < points.len() && points[seg + 1].0 < x {
            seg += 1;
        }
        let ((ax, ay), (bx, by)) = (points[seg], points[seg + 1]);
        let slope = (by - ay) / (bx - ax);
        let y = ay + (x.clamp(ax, bx) - ax) * slope;
        // A run as thick as the stroke measured across the line, and at least the segment's rise in this column.
        let thick = half * (1.0 + slope * slope).sqrt().min(4.0);
        let rise = (slope.abs() / 2.0).min(4.0);
        let (top, bottom) = (y - thick - rise, y + thick + rise);
        for py in (top.floor() as i32).max(area.y)..(bottom.ceil() as i32).min(area.bottom()) {
            let c = (bottom.min(py as f32 + 1.0) - top.max(py as f32)).clamp(0.0, 1.0);
            let slot = &mut cov[((py - area.y) * area.w + px - area.x) as usize];
            if c > *slot {
                *slot = c;
            }
        }
    }
}

impl<'a> Canvas<'a> {
    /// A canvas drawing `region` of the screen into `data`, `region.w * region.h` pixels.
    pub fn new(data: &'a mut [u32], region: IRect, fonts: &'a Fonts, icons: &'a Icons) -> Canvas<'a> {
        let bytes: &'a mut [u8] = bytemuck::cast_slice_mut(data);
        let pixmap =
            PixmapMut::from_bytes(bytes, region.w as u32, region.h as u32).expect("canvas buffer matches its region");
        Canvas { pixmap, region, fonts, icons }
    }

    pub fn region(&self) -> IRect {
        self.region
    }

    fn transform(&self) -> Transform {
        Transform::from_translate(-self.region.x as f32, -self.region.y as f32)
    }

    /// The pixels, row by row, as packed u32s.
    fn pixels(&mut self) -> &mut [u32] {
        bytemuck::cast_slice_mut(self.pixmap.data_mut())
    }

    pub fn clear(&mut self, color: Color) {
        let px = pack(color);
        fill_span(self.pixels(), px);
    }

    pub fn fill_path(&mut self, path: &Path, color: Color, rule: FillRule) {
        let t = self.transform();
        self.pixmap.fill_path(path, &paint(color), rule, t, None);
    }

    /// Strokes a path `width` wide with round joins and caps, dashed as `dash` (on, off) when given. tiny-skia's
    /// stroker is slow on the printers' cores; lines and circles have their own [`Canvas::polyline`] and
    /// [`Canvas::circle`].
    pub fn stroke_path(&mut self, path: &Path, color: Color, width: f32, dash: Option<(f32, f32)>) {
        let mut stroke = Stroke {
            width,
            line_join: tiny_skia::LineJoin::Round,
            line_cap: tiny_skia::LineCap::Round,
            ..Stroke::default()
        };
        if let Some((on, off)) = dash {
            stroke.line_cap = tiny_skia::LineCap::Butt;
            stroke.dash = StrokeDash::new(vec![on, off], 0.0);
        }
        let t = self.transform();
        self.pixmap.stroke_path(path, &paint(color), &stroke, t, None);
    }

    /// A rectangle in one color, its edges anti-aliased.
    pub fn fill_rect(&mut self, r: Rect, color: Color) {
        self.shade_rrect(r, [0.0; 4], None, color);
    }

    /// A rounded rectangle in one color.
    pub fn fill_rrect(&mut self, r: Rect, radius: f32, color: Color) {
        self.shade_rrect(r, [radius; 4], None, color);
    }

    /// The band between two rounded rectangles, as a CSS border or a `box-shadow` spread draws it.
    pub fn fill_band(&mut self, outer: Rect, outer_radius: f32, inner: Rect, inner_radius: f32, color: Color) {
        self.shade_rrect(outer, [outer_radius; 4], Some((inner, [inner_radius.max(0.0); 4])), color);
    }

    /// Fills a rounded rectangle, less a rounded hole when given, by each pixel's coverage. Pixels certainly covered
    /// whole or not at all, and runs of pixels that share a coverage, are filled without working it out a pixel at a
    /// time, and the rows between the corners are worked out once for the whole box, so a box costs little more than
    /// its pixels.
    fn shade_rrect(&mut self, r: Rect, radii: [f32; 4], hole: Option<(Rect, [f32; 4])>, color: Color) {
        if color.a == 0 || r.w <= 0.0 || r.h <= 0.0 {
            return;
        }
        let shape = RoundedRect::new(r, radii);
        let hole = hole.filter(|(h, _)| h.w > 0.0 && h.h > 0.0).map(|(h, radii)| RoundedRect::new(h, radii));
        let area = r.outer().intersect(&self.region);
        if area.is_empty() {
            return;
        }
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let src = pack(color);
        let ca = color.a as u32;
        let px = self.pixels();
        // The runs of a row between the corners, and which halves of the box and the hole they were worked out in.
        let mut middle: Option<((bool, bool), Option<Runs>)> = None;
        for py in area.y..area.bottom() {
            let row = &mut px[(py - oy) as usize * stride..][..stride];
            let mut paint = |a: i32, b: i32, alpha: u32| {
                let span = &mut row[(a - ox) as usize..(b - ox) as usize];
                match alpha {
                    0 => {}
                    255 => fill_span(span, src),
                    a => span.iter_mut().for_each(|p| *p = blend(*p, src, a)),
                }
            };
            if shape.middle(py) && hole.as_ref().is_none_or(|h| h.middle(py)) {
                let key = (shape.upper(py), hole.as_ref().is_some_and(|h| h.upper(py)));
                if middle.as_ref().is_none_or(|(k, _)| *k != key) {
                    middle = Some((key, Runs::of(&shape, hole.as_ref(), py, area, ca)));
                }
                match &middle {
                    Some((_, Some(runs))) => runs.iter().for_each(|&(a, b, alpha)| paint(a, b, alpha)),
                    _ => shade_row(&shape, hole.as_ref(), py, area, ca, paint),
                }
            } else {
                shade_row(&shape, hole.as_ref(), py, area, ca, paint);
            }
        }
    }

    /// Blends a coverage buffer covering `area` (row by row, 0 to 1) in one color.
    fn blend_coverage(&mut self, area: IRect, cov: &[f32], color: Color) {
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let (src, ca) = (pack(color), color.a as f32);
        let px = self.pixels();
        for y in 0..area.h as usize {
            let row =
                &mut px[(area.y as usize + y - oy as usize) * stride + (area.x - ox) as usize..][..area.w as usize];
            for (p, c) in row.iter_mut().zip(&cov[y * area.w as usize..][..area.w as usize]) {
                if *c > 0.0 {
                    *p = blend(*p, src, (c * ca + 0.5) as u32);
                }
            }
        }
    }

    /// A line through `points`, `width` wide with round joins and ends, dashed (on, off) along its length when
    /// given. Each pixel takes its distance to the nearest segment, so joins never draw twice.
    pub fn polyline(&mut self, points: &[(f32, f32)], width: f32, color: Color, dash: Option<(f32, f32)>) {
        if points.len() < 2 || color.a == 0 {
            return;
        }
        let half = width / 2.0;
        let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for &(x, y) in points {
            x0 = x0.min(x);
            y0 = y0.min(y);
            x1 = x1.max(x);
            y1 = y1.max(y);
        }
        let area = Rect::new(x0, y0, x1 - x0, y1 - y0).inset(-(half + 1.0)).outer().intersect(&self.region);
        if area.is_empty() {
            return;
        }
        let icons = self.icons;
        let mut cov = coverage(icons, (area.w * area.h) as usize);
        if dash.is_none() && points.windows(2).all(|p| p[1].0 > p[0].0) {
            sweep_columns(points, half, area, &mut cov);
            self.blend_coverage(area, &cov, color);
            return;
        }
        let (inner, outer) = ((half - 0.5).max(0.0), half + 0.5);
        let mut along = 0.0;
        for pair in points.windows(2) {
            let ((ax, ay), (bx, by)) = (pair[0], pair[1]);
            let (dx, dy) = (bx - ax, by - ay);
            let len2 = dx * dx + dy * dy;
            let len = len2.sqrt();
            let inv = if len2 > 0.0 { 1.0 / len2 } else { 0.0 };
            let seg =
                Rect::new(ax.min(bx), ay.min(by), dx.abs(), dy.abs()).inset(-(half + 1.0)).outer().intersect(&area);
            for py in seg.y..seg.bottom() {
                let y = py as f32 + 0.5;
                let line = &mut cov[((py - area.y) * area.w) as usize..][..area.w as usize];
                for px in seg.x..seg.right() {
                    let x = px as f32 + 0.5;
                    let t = (((x - ax) * dx + (y - ay) * dy) * inv).clamp(0.0, 1.0);
                    let (qx, qy) = (ax + t * dx - x, ay + t * dy - y);
                    let d2 = qx * qx + qy * qy;
                    if d2 >= outer * outer {
                        continue;
                    }
                    let mut c = if d2 <= inner * inner { 1.0 } else { outer - d2.sqrt() };
                    if let Some((on, off)) = dash {
                        if (along + t * len).rem_euclid(on + off) >= on {
                            c = 0.0;
                        }
                    }
                    let slot = &mut line[(px - area.x) as usize];
                    if c > *slot {
                        *slot = c;
                    }
                }
            }
            along += len;
        }
        self.blend_coverage(area, &cov, color);
    }

    /// A circle, filled and/or stroked `width` wide on its edge, the stroke dashed (on, off) around it from its
    /// rightmost point clockwise, as SVG dashes a circle.
    pub fn circle(
        &mut self,
        cx: f32,
        cy: f32,
        r: f32,
        fill: Option<Color>,
        stroke: Option<(Color, f32, Option<(f32, f32)>)>,
    ) {
        let reach = r + stroke.map_or(0.0, |(_, w, _)| w / 2.0) + 1.0;
        let area = Rect::new(cx - reach, cy - reach, 2.0 * reach, 2.0 * reach).outer().intersect(&self.region);
        if area.is_empty() {
            return;
        }
        let n = (area.w * area.h) as usize;
        let icons = self.icons;
        let mut cov = coverage(icons, n);
        if let Some(color) = fill {
            let (inside, outside) = ((r - 0.5).max(0.0).powi(2), (r + 0.5).powi(2));
            for py in area.y..area.bottom() {
                let dy = py as f32 + 0.5 - cy;
                for px in area.x..area.right() {
                    let dx = px as f32 + 0.5 - cx;
                    let d2 = dx * dx + dy * dy;
                    let c = if d2 <= inside {
                        1.0
                    } else if d2 >= outside {
                        0.0
                    } else {
                        r + 0.5 - d2.sqrt()
                    };
                    cov[((py - area.y) * area.w + px - area.x) as usize] = c;
                }
            }
            self.blend_coverage(area, &cov, color);
        }
        if let Some((color, width, dash)) = stroke {
            let half = width / 2.0;
            let (near, far) = ((r - half - 0.5).max(0.0).powi(2), (r + half + 0.5).powi(2));
            for py in area.y..area.bottom() {
                let dy = py as f32 + 0.5 - cy;
                for px in area.x..area.right() {
                    let dx = px as f32 + 0.5 - cx;
                    let d2 = dx * dx + dy * dy;
                    let mut c = 0.0;
                    if d2 > near && d2 < far {
                        c = (half + 0.5 - (d2.sqrt() - r).abs()).clamp(0.0, 1.0);
                        if let Some((on, off)) = dash {
                            if c > 0.0
                                && (dy.atan2(dx).rem_euclid(std::f32::consts::TAU) * r).rem_euclid(on + off) >= on
                            {
                                c = 0.0;
                            }
                        }
                    }
                    cov[((py - area.y) * area.w + px - area.x) as usize] = c;
                }
            }
            self.blend_coverage(area, &cov, color);
        }
    }

    /// A circle filled with white fading from `alpha` at (fx, fy) to nothing at `fade` of `gr` from it, as the
    /// spool's highlight (a radial gradient) draws it.
    pub fn highlight(&mut self, cx: f32, cy: f32, r: f32, (fx, fy, gr): (f32, f32, f32), alpha: f32, fade: f32) {
        let area = Rect::new(cx - r - 1.0, cy - r - 1.0, 2.0 * r + 2.0, 2.0 * r + 2.0).outer().intersect(&self.region);
        if area.is_empty() {
            return;
        }
        let icons = self.icons;
        let mut cov = coverage(icons, (area.w * area.h) as usize);
        let reach = (fade * gr).powi(2);
        for py in area.y..area.bottom() {
            for px in area.x..area.right() {
                let (x, y) = (px as f32 + 0.5, py as f32 + 0.5);
                let f2 = (x - fx).powi(2) + (y - fy).powi(2);
                if f2 >= reach {
                    continue;
                }
                let inside = (r + 0.5 - ((x - cx).powi(2) + (y - cy).powi(2)).sqrt()).clamp(0.0, 1.0);
                let a = alpha * (1.0 - f2.sqrt() / gr / fade).clamp(0.0, 1.0);
                cov[((py - area.y) * area.w + px - area.x) as usize] = inside * a;
            }
        }
        self.blend_coverage(area, &cov, Color::WHITE);
    }

    /// Draws what `draw` draws inside `bounds` from a cached layer, made the first time by drawing it over black and
    /// over white and reading its colors and coverage from the two. For steps that take long to draw and come back
    /// unchanged, such as spools, when a screen is drawn again.
    pub fn layer(&mut self, key: u64, bounds: IRect, draw: impl Fn(&mut Canvas)) {
        if bounds.is_empty() {
            return;
        }
        let cached = self.icons.layers.borrow().get(&key).cloned();
        let image = match cached {
            Some(image) => image,
            None => {
                let n = (bounds.w * bounds.h) as usize;
                let (mut black, mut white) = (vec![0u32; n], vec![0u32; n]);
                for (buf, bg) in [(&mut black, Color::BLACK), (&mut white, Color::WHITE)] {
                    let mut c = Canvas::new(buf, bounds, self.fonts, self.icons);
                    c.clear(bg);
                    draw(&mut c);
                }
                let mut bgra = Vec::with_capacity(n * 4);
                for (b, w) in black.iter().zip(&white) {
                    let (b, w) = (b.to_ne_bytes(), w.to_ne_bytes());
                    // Over black a pixel is its premultiplied color; over white, that plus white times what shows.
                    let shows = (0..3).map(|c| w[c] as u32 - (b[c] as u32).min(w[c] as u32)).sum::<u32>() / 3;
                    let alpha = 255 - shows.min(255) as u8;
                    bgra.extend_from_slice(&[b[0].min(alpha), b[1].min(alpha), b[2].min(alpha), alpha]);
                }
                let image = Rc::new(Image::from_bgra(key, bounds.w as usize, bounds.h as usize, bgra));
                let mut layers = self.icons.layers.borrow_mut();
                if layers.len() >= LAYER_LIMIT {
                    layers.clear();
                }
                layers.insert(key, image.clone());
                image
            }
        };
        self.image(&image, bounds.x, bounds.y, bounds.to_rect(), [0.0; 4], 1.0);
    }

    /// Draws what `draw` draws over an opaque `background` inside `bounds`, from a picture of it kept under `key`, made
    /// the first time by drawing it with the box's top-left at the origin; `draw` gets the box's top-left corner.
    /// Shapes placed relative to that corner by whole pixels come out the same wherever the box is, so the picture
    /// is kept wherever it's drawn, and a still part that moves a whole pixel at a time, such as a spool on a
    /// drifting screensaver, is drawn once. Only for parts drawn over that background and nothing else: the picture
    /// is copied over what's there.
    pub fn still(&mut self, key: u64, bounds: IRect, background: Color, draw: impl Fn(&mut Canvas, f32, f32)) {
        if bounds.is_empty() || !bounds.intersects(&self.region) {
            return;
        }
        let cached = self.icons.stills.borrow().get(&key).cloned();
        let image = match cached {
            Some(image) => image,
            None => {
                let at = IRect::new(0, 0, bounds.w, bounds.h);
                let mut data = vec![0u32; (bounds.w * bounds.h) as usize];
                {
                    let mut c = Canvas::new(&mut data, at, self.fonts, self.icons);
                    c.clear(background);
                    draw(&mut c, 0.0, 0.0);
                }
                let bgra = bytemuck::cast_slice::<u32, u8>(&data).to_vec();
                let image = Rc::new(Image::from_bgra(key, bounds.w as usize, bounds.h as usize, bgra));
                let mut stills = self.icons.stills.borrow_mut();
                if stills.len() >= STILL_LIMIT {
                    stills.clear();
                }
                stills.insert(key, image.clone());
                image
            }
        };
        self.image(&image, bounds.x, bounds.y, bounds.to_rect(), [0.0; 4], 1.0);
    }

    /// A one-color coverage mask with its top-left corner at (x, y).
    pub fn mask(&mut self, mask: &Mask, x: i32, y: i32, color: Color) {
        self.coverage(&mask.coverage, mask.width, mask.height, x, y, color);
    }

    fn coverage(&mut self, coverage: &[u8], w: usize, h: usize, x: i32, y: i32, color: Color) {
        let target = IRect::new(x, y, w as i32, h as i32).intersect(&self.region);
        if target.is_empty() {
            return;
        }
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let (src, ca) = (pack(color), color.a as u32);
        let px = self.pixels();
        for row in target.y..target.bottom() {
            let from = &coverage[(row - y) as usize * w + (target.x - x) as usize..][..target.w as usize];
            let to = &mut px[(row - oy) as usize * stride + (target.x - ox) as usize..][..target.w as usize];
            for (p, &c) in to.iter_mut().zip(from) {
                match (c, ca) {
                    (0, _) => {}
                    (255, 255) => *p = src,
                    _ => *p = blend(*p, src, (c as u32 * ca + 127) / 255),
                }
            }
        }
    }

    /// A line of text starting at `x` on `baseline`.
    pub fn text(&mut self, x: f32, baseline: f32, text: &str, style: &TextStyle, color: Color) {
        for g in self.fonts.layout(text, style, x, baseline) {
            let b = &g.bitmap;
            self.coverage(&b.coverage, b.width, b.height, g.x, g.y, color);
        }
    }

    /// An icon `size` pixels square with its top-left corner at (x, y), rounded to whole pixels.
    pub fn icon(&mut self, icon: crate::gfx::icons::Icon, x: f32, y: f32, size: f32, color: Color) {
        let mask = self.icons.mask(icon, size);
        self.mask(&mask, x.round() as i32, y.round() as i32, color);
    }

    /// A picture with its top-left corner at (x, y), inside `clip` with corners rounded by `radii` (top-left,
    /// top-right, bottom-right, bottom-left), at `opacity`.
    pub fn image(&mut self, image: &Image, x: i32, y: i32, clip: Rect, radii: [f32; 4], opacity: f32) {
        let shape = RoundedRect::new(clip, radii);
        let pic = IRect::new(x, y, image.width as i32, image.height as i32);
        let area = clip.outer().intersect(&pic).intersect(&self.region);
        if area.is_empty() || opacity <= 0.0 {
            return;
        }
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let src = image.bgra();
        let k_full = (opacity.clamp(0.0, 1.0) * 256.0) as u32;
        let copy = image.opaque && k_full == 256;
        let px = self.pixels();
        for py in area.y..area.bottom() {
            let solid = shape.solid_span(py);
            let from = &src[(py - y) as usize * image.width * 4..][..image.width * 4];
            let row = &mut px[(py - oy) as usize * stride..][..stride];
            // An opaque picture's solid span is copied in one block, and only the pixels either side of it blended.
            let (a, b) = (solid.0.max(area.x), solid.1.min(area.right()));
            let copied = if copy && a < b {
                let to: &mut [u8] = bytemuck::cast_slice_mut(&mut row[(a - ox) as usize..(b - ox) as usize]);
                to.copy_from_slice(&from[(a - x) as usize * 4..(b - x) as usize * 4]);
                (a, b)
            } else {
                (area.right(), area.right())
            };
            for sx in (area.x..copied.0).chain(copied.1..area.right()) {
                let k = if sx >= solid.0 && sx < solid.1 {
                    k_full
                } else {
                    (shape.coverage(sx, py) * k_full as f32) as u32
                };
                if k > 0 {
                    let p = &mut row[(sx - ox) as usize];
                    let i = (sx - x) as usize * 4;
                    *p = over(*p, u32::from_le_bytes([from[i], from[i + 1], from[i + 2], from[i + 3]]), k);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn draw(region: IRect, f: impl Fn(&mut Canvas)) -> Vec<u32> {
        let fonts = Fonts::new();
        let icons = Icons::default();
        let mut data = vec![0u32; (region.w * region.h) as usize];
        let mut c = Canvas::new(&mut data, region, &fonts, &icons);
        c.clear(Color::hex(0x0b0f15));
        f(&mut c);
        data
    }

    impl Canvas<'_> {
        /// Fills a rounded rectangle, less a rounded hole when given, by each pixel's coverage. Pixels well inside are
        /// filled without working out their coverage, so a box costs little more than its pixels.
        fn shade_rrect_reference(&mut self, r: Rect, radii: [f32; 4], hole: Option<(Rect, [f32; 4])>, color: Color) {
            if color.a == 0 || r.w <= 0.0 || r.h <= 0.0 {
                return;
            }
            let shape = RoundedRect::new(r, radii);
            let hole = hole.filter(|(h, _)| h.w > 0.0 && h.h > 0.0).map(|(h, radii)| RoundedRect::new(h, radii));
            let area = r.outer().intersect(&self.region);
            if area.is_empty() {
                return;
            }
            let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
            let src = pack(color);
            let ca = color.a as u32;
            let px = self.pixels();
            for py in area.y..area.bottom() {
                let row = &mut px[(py - oy) as usize * stride..][..stride];
                let solid = if hole.is_none() { shape.solid_span(py) } else { (0, 0) };
                let skip = hole.as_ref().map_or((0, 0), |h| h.solid_span(py));
                // Where both edges run straight, every pixel of the row has the same coverage: work it out once.
                let mut flat = shape.straight_span(py);
                if let Some(h) = &hole {
                    let (a, b) = h.straight_span(py);
                    flat = (flat.0.max(a), flat.1.min(b));
                }
                let flat_cov = if flat.0 < flat.1 {
                    let mut c = shape.coverage(flat.0, py);
                    if let Some(h) = &hole {
                        c = (c - h.coverage(flat.0, py)).max(0.0);
                    }
                    (c * ca as f32 + 0.5) as u32
                } else {
                    0
                };
                let mut x = area.x;
                while x < area.right() {
                    if x >= skip.0 && x < skip.1 {
                        x = skip.1;
                        continue;
                    }
                    if x >= solid.0 && x < solid.1 {
                        let end = solid.1.min(area.right());
                        let span = &mut row[(x - ox) as usize..(end - ox) as usize];
                        if ca == 255 {
                            span.fill(src);
                        } else {
                            span.iter_mut().for_each(|p| *p = blend(*p, src, ca));
                        }
                        x = end;
                        continue;
                    }
                    if x >= flat.0 && x < flat.1 {
                        let mut end = flat.1.min(area.right());
                        if skip.0 > x {
                            end = end.min(skip.0);
                        }
                        if solid.0 > x {
                            end = end.min(solid.0);
                        }
                        let span = &mut row[(x - ox) as usize..(end - ox) as usize];
                        match flat_cov {
                            0 => {}
                            255 => span.fill(src),
                            a => span.iter_mut().for_each(|p| *p = blend(*p, src, a)),
                        }
                        x = end;
                        continue;
                    }
                    let mut cov = shape.coverage(x, py);
                    if let Some(h) = &hole {
                        cov = (cov - h.coverage(x, py)).max(0.0);
                    }
                    if cov > 0.0 {
                        let p = &mut row[(x - ox) as usize];
                        *p = blend(*p, src, (cov * ca as f32 + 0.5) as u32);
                    }
                    x += 1;
                }
            }
        }
    }

    /// Boxes, borders, and rings at fractional positions, with every radius and alpha, cut by regions, give the same
    /// pixels as filling them the way the canvas did before rows were worked out by spans.
    #[test]
    fn rounded_boxes_match_coverage_a_pixel_at_a_time() {
        let fonts = Fonts::new();
        let icons = Icons::default();
        let mut seed = 0x2545_f491_4f6c_dd1du64;
        let mut next = move || {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 11) as f32 / (1u64 << 53) as f32
        };
        for case in 0..1500 {
            let region = if case % 3 == 0 { IRect::new(0, 0, 96, 80) } else { IRect::new(7, 11, 61, 37) };
            let r = Rect::new(next() * 30.0 - 4.0, next() * 25.0 - 4.0, 1.0 + next() * 70.0, 1.0 + next() * 60.0);
            let pick = |v: f32| match (v * 6.0) as u32 {
                0 => 0.0,
                1 => 0.4,
                2 => 6.0,
                3 => 14.0,
                _ => v * 40.0,
            };
            let radii = if case % 4 == 0 {
                [pick(next()), pick(next()), pick(next()), pick(next())]
            } else {
                [pick(next()); 4]
            };
            let hole = (case % 2 == 1).then(|| {
                let t = 0.5 + next() * 4.0;
                (r.inset(t), radii.map(|v| (v - t).max(0.0)))
            });
            let color = Color { a: [255, 255, 128, 31, 200][case % 5], ..Color::hex(0x3987e5) };
            let mut fast = vec![0u32; (region.w * region.h) as usize];
            let mut slow = fast.clone();
            for (buf, reference) in [(&mut fast, false), (&mut slow, true)] {
                let mut c = Canvas::new(buf, region, &fonts, &icons);
                c.clear(Color::hex(0x0b0f15));
                if reference {
                    c.shade_rrect_reference(r, radii, hole, color);
                } else {
                    c.shade_rrect(r, radii, hole, color);
                }
            }
            assert!(fast == slow, "case {case}: {r:?} {radii:?} {hole:?} alpha {}", color.a);
        }
    }

    #[test]
    fn spans_fill_every_pixel_and_no_more() {
        for len in 0..20 {
            let mut buf = vec![7u32; len + 2];
            fill_span(&mut buf[1..len + 1], 0xff11_2233);
            assert_eq!(buf[0], 7);
            assert_eq!(buf[len + 1], 7);
            assert!(buf[1..len + 1].iter().all(|&p| p == 0xff11_2233), "{len} pixels");
        }
    }

    /// Drawing a region gives the same pixels as cutting that region out of the whole screen. (tiny-skia's own
    /// strokes don't, which is one reason damage grows to hold every step it touches.)
    #[test]
    fn regions_match_the_whole() {
        let scene = |c: &mut Canvas| {
            c.fill_rrect(Rect::new(10.0, 10.0, 100.0, 60.0), 14.0, Color::hex(0x161c25));
            c.fill_band(
                Rect::new(9.0, 9.0, 102.0, 62.0),
                15.0,
                Rect::new(10.0, 10.0, 100.0, 60.0),
                14.0,
                Color::hex(0x2b3440),
            );
            c.text(20.5, 50.0, "41° Ag", &TextStyle::new(20.0, 700), Color::hex(0xf0f0f0));
            c.icon(crate::gfx::icons::Icon::House, 80.0, 20.0, 24.0, Color::hex(0xf2b05a));
            c.polyline(&[(12.0, 65.0), (60.0, 61.3), (105.0, 66.7)], 2.0, Color::hex(0x3987e5), None);
            c.circle(40.0, 40.0, 12.0, Some(Color::hex(0xf2f2f2)), Some((Color::hex(0xf2b05a), 1.5, Some((3.0, 3.0)))));
        };
        let whole = draw(IRect::new(0, 0, 120, 80), scene);
        let part_rect = IRect::new(17, 23, 70, 45);
        let part = draw(part_rect, scene);
        for y in 0..part_rect.h {
            for x in 0..part_rect.w {
                let a = ((y + part_rect.y) * 120 + x + part_rect.x) as usize;
                let b = (y * part_rect.w + x) as usize;
                assert_eq!(whole[a], part[b], "pixel {} {}", x + part_rect.x, y + part_rect.y);
            }
        }
    }
}
