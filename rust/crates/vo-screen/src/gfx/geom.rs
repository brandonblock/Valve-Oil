//! Rectangles: `Rect` in CSS pixels for layout, `IRect` in whole pixels for damage and drawing.

/// A rectangle in logical (upright 800x480) pixels. Layout works in these, as CSS does.
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub struct Rect {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}

impl Rect {
    pub const fn new(x: f32, y: f32, w: f32, h: f32) -> Rect {
        Rect { x, y, w, h }
    }

    pub fn right(&self) -> f32 {
        self.x + self.w
    }

    pub fn bottom(&self) -> f32 {
        self.y + self.h
    }

    pub fn center_x(&self) -> f32 {
        self.x + self.w / 2.0
    }

    pub fn center_y(&self) -> f32 {
        self.y + self.h / 2.0
    }

    /// Shrunk by `d` on every side (grown when negative).
    pub fn inset(&self, d: f32) -> Rect {
        self.inset4(d, d, d, d)
    }

    /// Shrunk by `x` left and right and `y` top and bottom, as CSS's `padding: y x`.
    pub fn inset_xy(&self, x: f32, y: f32) -> Rect {
        self.inset4(y, x, y, x)
    }

    /// Shrunk by each side, in CSS order: top, right, bottom, left.
    pub fn inset4(&self, top: f32, right: f32, bottom: f32, left: f32) -> Rect {
        Rect::new(self.x + left, self.y + top, (self.w - left - right).max(0.0), (self.h - top - bottom).max(0.0))
    }

    /// The left `w` and what's right of it after `gap`.
    pub fn split_left(&self, w: f32, gap: f32) -> (Rect, Rect) {
        let w = w.min(self.w);
        (Rect::new(self.x, self.y, w, self.h), Rect::new(self.x + w + gap, self.y, (self.w - w - gap).max(0.0), self.h))
    }

    /// The right `w` and what's left of it before `gap`, as (rest, right).
    pub fn split_right(&self, w: f32, gap: f32) -> (Rect, Rect) {
        let w = w.min(self.w);
        (Rect::new(self.x, self.y, (self.w - w - gap).max(0.0), self.h), Rect::new(self.right() - w, self.y, w, self.h))
    }

    /// The top `h` and what's below it after `gap`.
    pub fn split_top(&self, h: f32, gap: f32) -> (Rect, Rect) {
        let h = h.min(self.h);
        (Rect::new(self.x, self.y, self.w, h), Rect::new(self.x, self.y + h + gap, self.w, (self.h - h - gap).max(0.0)))
    }

    /// The bottom `h` and what's above it before `gap`, as (rest, bottom).
    pub fn split_bottom(&self, h: f32, gap: f32) -> (Rect, Rect) {
        let h = h.min(self.h);
        (
            Rect::new(self.x, self.y, self.w, (self.h - h - gap).max(0.0)),
            Rect::new(self.x, self.bottom() - h, self.w, h),
        )
    }

    /// A `w` by `h` rectangle centered in this one.
    pub fn center(&self, w: f32, h: f32) -> Rect {
        Rect::new(self.x + (self.w - w) / 2.0, self.y + (self.h - h) / 2.0, w, h)
    }

    pub fn contains(&self, x: f32, y: f32) -> bool {
        x >= self.x && x < self.right() && y >= self.y && y < self.bottom()
    }

    /// The whole pixels this rectangle touches.
    pub fn outer(&self) -> IRect {
        IRect::from_edges(
            self.x.floor() as i32,
            self.y.floor() as i32,
            self.right().ceil() as i32,
            self.bottom().ceil() as i32,
        )
    }

    /// The whole pixels entirely inside this rectangle.
    pub fn inner(&self) -> IRect {
        IRect::from_edges(
            self.x.ceil() as i32,
            self.y.ceil() as i32,
            self.right().floor() as i32,
            self.bottom().floor() as i32,
        )
    }
}

/// A rectangle of whole pixels; `w` or `h` of 0 is empty.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug, Default)]
pub struct IRect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl IRect {
    pub const fn new(x: i32, y: i32, w: i32, h: i32) -> IRect {
        IRect { x, y, w, h }
    }

    /// From left, top, right, and bottom edges (right and bottom exclusive); empty when they cross.
    pub fn from_edges(left: i32, top: i32, right: i32, bottom: i32) -> IRect {
        IRect { x: left, y: top, w: (right - left).max(0), h: (bottom - top).max(0) }
    }

    pub fn right(&self) -> i32 {
        self.x + self.w
    }

    pub fn bottom(&self) -> i32 {
        self.y + self.h
    }

    pub fn is_empty(&self) -> bool {
        self.w <= 0 || self.h <= 0
    }

    pub fn area(&self) -> i64 {
        if self.is_empty() {
            0
        } else {
            self.w as i64 * self.h as i64
        }
    }

    pub fn intersects(&self, o: &IRect) -> bool {
        !self.is_empty()
            && !o.is_empty()
            && self.x < o.right()
            && o.x < self.right()
            && self.y < o.bottom()
            && o.y < self.bottom()
    }

    pub fn intersect(&self, o: &IRect) -> IRect {
        IRect::from_edges(self.x.max(o.x), self.y.max(o.y), self.right().min(o.right()), self.bottom().min(o.bottom()))
    }

    /// The smallest rectangle holding both; an empty one adds nothing.
    pub fn union(&self, o: &IRect) -> IRect {
        if self.is_empty() {
            return *o;
        }
        if o.is_empty() {
            return *self;
        }
        IRect::from_edges(self.x.min(o.x), self.y.min(o.y), self.right().max(o.right()), self.bottom().max(o.bottom()))
    }

    /// Whether `o` lies entirely inside this rectangle. Everything holds an empty rectangle.
    pub fn contains_rect(&self, o: &IRect) -> bool {
        o.is_empty() || (o.x >= self.x && o.y >= self.y && o.right() <= self.right() && o.bottom() <= self.bottom())
    }

    pub fn grow(&self, d: i32) -> IRect {
        IRect::from_edges(self.x - d, self.y - d, self.right() + d, self.bottom() + d)
    }

    pub fn to_rect(&self) -> Rect {
        Rect::new(self.x as f32, self.y as f32, self.w as f32, self.h as f32)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_like_flex_rows() {
        let r = Rect::new(84.0, 0.0, 716.0, 480.0);
        let (top, rest) = r.split_top(56.0, 0.0);
        assert_eq!(top, Rect::new(84.0, 0.0, 716.0, 56.0));
        assert_eq!(rest.y, 56.0);
        let (left, right) = rest.inset(12.0).split_right(232.0, 12.0);
        assert_eq!(right.x, 800.0 - 12.0 - 232.0);
        assert_eq!(left.right() + 12.0, right.x);
    }

    #[test]
    fn pixel_rects() {
        let r = Rect::new(10.5, 2.2, 5.0, 3.0);
        assert_eq!(r.outer(), IRect::new(10, 2, 6, 4));
        assert_eq!(r.inner(), IRect::new(11, 3, 4, 2));
        let a = IRect::new(0, 0, 10, 10);
        let b = IRect::new(5, 5, 10, 10);
        assert!(a.intersects(&b));
        assert_eq!(a.intersect(&b), IRect::new(5, 5, 5, 5));
        assert_eq!(a.union(&b), IRect::new(0, 0, 15, 15));
        assert!(!a.intersects(&IRect::new(10, 0, 5, 5)), "edges that only touch don't intersect");
        assert!(a.contains_rect(&IRect::new(2, 2, 8, 8)));
        assert!(!a.contains_rect(&b));
    }
}
