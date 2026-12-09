//! Recording a frame ([`Ui`]) and putting it on a panel ([`Renderer`]).
//!
//! A screen is a function that records its steps and touch targets into a [`Ui`]. The renderer compares the steps
//! with the last frame's, redraws only the areas that changed into a scratch buffer, and writes those to the panel.

use super::damage::damage_with;
use super::step::{Item, Step};
use crate::gfx::canvas::Canvas;
use crate::gfx::color::{Color, Theme};
use crate::gfx::geom::{IRect, Rect};
use crate::gfx::icons::Icons;
use crate::gfx::text::{Fonts, TextStyle};
use std::time::Instant;

/// Pixels drawn at a time: 32 KB, the size of a Cortex-A35 core's data cache. On a Plus 5 a whole Files or Home frame
/// drew about a tenth faster than with 128 KB bands, and faster than with smaller or larger ones.
pub const BAND_PIXELS: i32 = 8 * 1024;

/// The upright screen every layout uses; panels turn it as they need.
pub const SCREEN: IRect = IRect::new(0, 0, 800, 480);

/// Where finished pixels go: a framebuffer, or memory for tests and previews.
pub trait Panel {
    /// Writes `bgra` (premultiplied, opaque, `region.w * region.h` pixels of blue, green, red, alpha bytes) to
    /// `region` of the upright screen.
    fn write(&mut self, region: IRect, bgra: &[u8]);

    /// Puts what was written on the display, once the first frame is in. Err with why it couldn't.
    fn show(&mut self) -> Result<(), String> {
        Ok(())
    }
}

/// A frame being recorded: drawing steps in paint order and touch targets, topmost last.
pub struct Ui<'a, A> {
    pub fonts: &'a Fonts,
    pub theme: &'a Theme,
    /// The target under a finger that is down now, drawn pressed.
    pub pressed: Option<A>,
    items: Vec<Item>,
    hits: Vec<(Rect, A)>,
}

impl<'a, A: Clone + PartialEq> Ui<'a, A> {
    pub fn new(fonts: &'a Fonts, theme: &'a Theme, pressed: Option<A>) -> Ui<'a, A> {
        Ui { fonts, theme, pressed, items: Vec::with_capacity(256), hits: Vec::new() }
    }

    /// A frame recorded into the lists of `spare`, a frame finished with, so their room is reused.
    pub fn reusing(fonts: &'a Fonts, theme: &'a Theme, pressed: Option<A>, spare: Frame<A>) -> Ui<'a, A> {
        let Frame { mut items, mut hits } = spare;
        items.clear();
        hits.clear();
        Ui { fonts, theme, pressed, items, hits }
    }

    /// Adds a drawing step on top of what's recorded.
    pub fn push(&mut self, step: Step) {
        self.items.push(Item::new(step, self.fonts));
    }

    /// Adds a line of text that was just measured: `width` is `self.measure(&text, &style)`.
    pub fn push_text(&mut self, x: f32, baseline: f32, text: String, style: TextStyle, color: Color, width: f32) {
        debug_assert_eq!(width.to_bits(), self.measure(&text, &style).to_bits(), "{text:?} measured otherwise");
        self.items.push(Item::text(x, baseline, text, style, color, width));
    }

    /// Adds a step recorded before, as a cached sparkline is.
    pub fn push_item(&mut self, item: Item) {
        self.items.push(item);
    }

    /// Makes `r` a touch target for `action`, above the targets recorded before it.
    pub fn hit(&mut self, r: Rect, action: A) {
        self.hits.push((r, action));
    }

    /// Whether `action`'s target is held down now.
    pub fn is_pressed(&self, action: &A) -> bool {
        self.pressed.as_ref() == Some(action)
    }

    /// The text's width in `style`.
    pub fn measure(&self, text: &str, style: &TextStyle) -> f32 {
        self.fonts.measure(text, style)
    }

    /// The text cut with an ellipsis to fit `width`.
    pub fn fit(&self, text: &str, style: &TextStyle, width: f32) -> String {
        self.fonts.truncate(text, style, width)
    }

    pub fn finish(self) -> Frame<A> {
        Frame { items: self.items, hits: self.hits }
    }
}

/// A recorded frame.
pub struct Frame<A> {
    pub items: Vec<Item>,
    pub hits: Vec<(Rect, A)>,
}

impl<A: Clone> Frame<A> {
    /// The topmost target under (x, y).
    pub fn hit_at(&self, x: f32, y: f32) -> Option<A> {
        self.hits.iter().rev().find(|(r, _)| r.contains(x, y)).map(|(_, a)| a.clone())
    }
}

/// What drawing one frame took.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct DrawStats {
    pub areas: usize,
    pub pixels: i64,
    pub micros: u64,
    /// Of `micros`, the time spent copying to the panel.
    pub panel_micros: u64,
    /// Of `micros`, the time spent comparing the frame with the last to find what changed.
    pub damage_micros: u64,
}

/// Draws frames onto a panel where they differ from the last one.
pub struct Renderer {
    last: Vec<Item>,
    /// The emptied list of the frame before the last, for the next frame to record into ([`Renderer::spare`]).
    spare: Vec<Item>,
    scratch: Vec<u32>,
    tallies: super::damage::Tallies,
    whole: bool,
    pub fonts: Fonts,
    pub icons: Icons,
}

impl Default for Renderer {
    fn default() -> Self {
        Renderer::new()
    }
}

impl Renderer {
    pub fn new() -> Renderer {
        Renderer {
            last: Vec::new(),
            spare: Vec::new(),
            scratch: Vec::new(),
            tallies: super::damage::Tallies::default(),
            whole: true,
            fonts: Fonts::new(),
            icons: Icons::default(),
        }
    }

    /// The emptied list of the frame before the last, for the next frame to record into ([`Ui::reusing`]).
    pub fn spare(&mut self) -> Vec<Item> {
        std::mem::take(&mut self.spare)
    }

    /// The next frame is drawn whole, as after the panel was drawn on by something else.
    pub fn invalidate(&mut self) {
        self.whole = true;
    }

    /// Draws `items` where they differ from the last frame, on a page of `background`.
    pub fn draw(&mut self, items: Vec<Item>, background: Color, panel: &mut dyn Panel) -> DrawStats {
        let started = Instant::now();
        let areas = if self.whole { vec![SCREEN] } else { damage_with(&mut self.tallies, &self.last, &items, SCREEN) };
        self.whole = false;
        let damage_micros = started.elapsed().as_micros() as u64;
        let mut stats = DrawStats { areas: areas.len(), damage_micros, ..DrawStats::default() };
        for area in &areas {
            stats.pixels += area.area();
            // A band of rows at a time, small enough to stay in the core's cache while it's drawn and copied out.
            let rows = (BAND_PIXELS / area.w.max(1)).max(1);
            let mut y = area.y;
            while y < area.bottom() {
                let band = IRect::new(area.x, y, area.w, rows.min(area.bottom() - y));
                y += band.h;
                let size = (band.w * band.h) as usize;
                if self.scratch.len() < size {
                    self.scratch.resize(size, 0);
                }
                let buf = &mut self.scratch[..size];
                {
                    let mut canvas = Canvas::new(buf, band, &self.fonts, &self.icons);
                    // Steps under one that paints the whole band in one opaque color can't show, nor can the page.
                    let first = items.iter().rposition(|item| item.step.opaque_over(&band));
                    if first.is_none() {
                        canvas.clear(background);
                    }
                    for item in items[first.unwrap_or(0)..].iter().filter(|item| item.bounds.intersects(&band)) {
                        item.step.draw(&mut canvas);
                    }
                }
                let copying = Instant::now();
                panel.write(band, bytemuck::cast_slice(buf));
                stats.panel_micros += copying.elapsed().as_micros() as u64;
            }
        }
        // The frame before keeps only its list's room: what its steps hold, such as pictures, goes now.
        self.spare = std::mem::replace(&mut self.last, items);
        self.spare.clear();
        stats.micros = started.elapsed().as_micros() as u64;
        stats
    }
}

impl Renderer {
    /// Draws `items` without showing them, so the glyphs and icons they use are ready before a tap needs them.
    pub fn warm(&mut self, items: &[Item], background: Color) {
        // In the drawing's bands, so the scratch buffer stays a band's size rather than the screen's.
        let rows = (BAND_PIXELS / SCREEN.w.max(1)).max(1);
        let mut y = SCREEN.y;
        while y < SCREEN.bottom() {
            let band = IRect::new(SCREEN.x, y, SCREEN.w, rows.min(SCREEN.bottom() - y));
            y += band.h;
            let size = (band.w * band.h) as usize;
            if self.scratch.len() < size {
                self.scratch.resize(size, 0);
            }
            let mut canvas = Canvas::new(&mut self.scratch[..size], band, &self.fonts, &self.icons);
            canvas.clear(background);
            for item in items.iter().filter(|item| item.bounds.intersects(&band)) {
                item.step.draw(&mut canvas);
            }
        }
    }
}

/// A panel in memory: the whole upright screen as B, G, R, A bytes, for tests and the headless renderer.
pub struct MemoryPanel {
    pub width: usize,
    pub height: usize,
    pub bgra: Vec<u8>,
    /// Every region written, in order.
    pub writes: Vec<IRect>,
}

impl MemoryPanel {
    pub fn new(width: usize, height: usize) -> MemoryPanel {
        MemoryPanel { width, height, bgra: vec![0; width * height * 4], writes: Vec::new() }
    }

    /// The screen as a PNG.
    pub fn png(&self) -> Vec<u8> {
        let mut rgba = self.bgra.clone();
        rgba.chunks_exact_mut(4).for_each(|p| p.swap(0, 2));
        let mut out = Vec::new();
        {
            let mut enc = png::Encoder::new(&mut out, self.width as u32, self.height as u32);
            enc.set_color(png::ColorType::Rgba);
            enc.set_depth(png::BitDepth::Eight);
            let mut w = enc.write_header().expect("png header");
            w.write_image_data(&rgba).expect("png data");
        }
        out
    }
}

impl Panel for MemoryPanel {
    fn write(&mut self, region: IRect, bgra: &[u8]) {
        self.writes.push(region);
        let row = region.w as usize * 4;
        for y in 0..region.h as usize {
            let dst = ((region.y as usize + y) * self.width + region.x as usize) * 4;
            self.bgra[dst..dst + row].copy_from_slice(&bgra[y * row..(y + 1) * row]);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ui::step::Ring;

    fn frame(fonts: &Fonts, temp: &str) -> Vec<Item> {
        let theme = Theme::dark(None);
        let mut ui: Ui<()> = Ui::new(fonts, &theme, None);
        ui.push(Step::Box {
            r: Rect::new(100.0, 62.0, 218.0, 112.0),
            radius: 14.0,
            fill: theme.surface,
            ring: Some(Ring::outset(theme.line, 1.0)),
        });
        ui.push(Step::Text {
            x: 114.0,
            baseline: 131.0,
            text: temp.into(),
            style: TextStyle::new(30.0, 700),
            color: theme.ink,
        });
        ui.finish().items
    }

    /// Drawing only what changed leaves the panel as drawing the whole frame does.
    #[test]
    fn partial_frames_match_whole_frames() {
        let fonts = Fonts::new();
        let bg = Theme::dark(None).page;
        let mut partial = Renderer::new();
        let mut panel = MemoryPanel::new(800, 480);
        partial.draw(frame(&fonts, "41°"), bg, &mut panel);
        let stats = partial.draw(frame(&fonts, "42°"), bg, &mut panel);
        assert_eq!(stats.areas, 1);
        assert!(stats.pixels < 60 * 60, "{stats:?}");
        let unchanged = partial.draw(frame(&fonts, "42°"), bg, &mut panel);
        assert_eq!(unchanged.areas, 0);

        let mut whole = Renderer::new();
        let mut reference = MemoryPanel::new(800, 480);
        whole.draw(frame(&fonts, "42°"), bg, &mut reference);
        assert!(panel.bgra == reference.bgra, "partial redraw differs from a whole redraw");
    }

    #[test]
    fn topmost_target_wins() {
        let fonts = Fonts::new();
        let theme = Theme::dark(None);
        let mut ui: Ui<u8> = Ui::new(&fonts, &theme, None);
        ui.hit(Rect::new(0.0, 0.0, 100.0, 100.0), 1);
        ui.hit(Rect::new(50.0, 50.0, 10.0, 10.0), 2);
        let f = ui.finish();
        assert_eq!(f.hit_at(55.0, 55.0), Some(2));
        assert_eq!(f.hit_at(10.0, 10.0), Some(1));
        assert_eq!(f.hit_at(200.0, 10.0), None);
    }
}
