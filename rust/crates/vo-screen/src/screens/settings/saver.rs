//! Choosing the screensaver (mockups `settings-screen-saver` and `screensaver-picker`, approved 2026-12-07): a row on
//! Settings → Screen with the chosen one drawn small, and a page of them all, each drawn small as it looks now, with
//! the chosen one ringed. The small drawings are the screensavers themselves, drawn offscreen and scaled down
//! ([`crate::app`] makes them after the page shows, one a pass of its loop, and only those whose frame changed).

use super::Act;
use crate::data::state::State;
use crate::data::system::Saver;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::image::Image;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, SEMIBOLD};
use std::rc::Rc;

/// The picker's cards: four across.
const COLUMNS: usize = 4;
const GAP: f32 = 12.0;

/// The screensavers offered: Spools only with a Box, and Image only once VO UI has saved a picture for it.
pub fn offered(s: &State) -> Vec<Saver> {
    let boxes = crate::data::qbox::box_count(&s.printer) > 0;
    let image = s.saver.image_file.is_some();
    Saver::ALL
        .into_iter()
        .filter(|sv| match sv {
            Saver::Spools => boxes,
            Saver::Image => image,
            _ => true,
        })
        .collect()
}

/// The size a picker card's drawing is made at.
pub fn preview_size() -> (usize, usize) {
    let w = card_width() - 16.0;
    (w.round() as usize, (w * 0.6).round() as usize)
}

fn card_width() -> f32 {
    (CONTENT.w - GAP * (COLUMNS as f32 - 1.0)) / COLUMNS as f32
}

/// The page's drawing of `saver`.
fn preview(s: &State, saver: Saver) -> Option<Rc<Image>> {
    s.saver.previews.iter().find(|p| p.saver == saver).and_then(|p| p.card.clone())
}

/// The row's smaller drawing of `saver`.
fn row_preview(s: &State, saver: Saver) -> Option<Rc<Image>> {
    s.saver.previews.iter().find(|p| p.saver == saver).and_then(|p| p.row.clone())
}

/// The row's drawing size.
pub const ROW_PREVIEW: (usize, usize) = (60, 36);

/// A drawing at (x, y), or black where there is none yet, with the mockup's 1 px line and rounded corners.
fn small(ui: &mut Ui<Action>, r: Rect, image: Option<Rc<Image>>, radius: f32) {
    let line = ui.theme.line;
    match image {
        Some(img) => ui.push(Step::Image {
            image: img,
            x: r.x.round() as i32,
            y: r.y.round() as i32,
            clip: r,
            radii: [radius; 4],
            opacity: 1.0,
        }),
        None => ui.push(Step::Box { r, radius, fill: Color::BLACK, ring: None }),
    }
    ui.push(Step::Box { r, radius, fill: Color::TRANSPARENT, ring: Some(Ring::inset(line, 1.0)) });
}

/// The Screensaver row's button: the chosen one drawn small, its name, and a chevron, ending at `right`.
pub fn row_button(ui: &mut Ui<Action>, s: &State, right: f32, cy: f32) {
    let saver = s.system.prefs.screensaver;
    let action = Action::Settings(Act::SaverPicker(true));
    let style = TextStyle::new(16.0, CONTROL);
    let label = ui.tr(saver.label());
    let w = 6.0 + 60.0 + 12.0 + ui.measure(label, &style) + 12.0 + 18.0 + 12.0;
    let b = Rect::new(right - w, cy - 24.0, w, 48.0);
    let t = ui.theme;
    let fill = if ui.is_pressed(&action) { t.hover_2 } else { t.inset };
    let (line_strong, ink, ink_3) = (t.line_strong, t.ink, t.ink_3);
    ui.push(Step::Box { r: b, radius: 10.0, fill, ring: Some(Ring::outset(line_strong, 1.0)) });
    let (pw, ph) = (ROW_PREVIEW.0 as f32, ROW_PREVIEW.1 as f32);
    small(ui, Rect::new(b.x + 6.0, b.center_y() - ph / 2.0, pw, ph), row_preview(s, saver), 6.0);
    let x = b.x + 6.0 + 60.0 + 12.0;
    widgets::text(ui, x, b.center_y() - lh(16.0) / 2.0, lh(16.0), label, style, ink);
    ui.push(Step::Icon {
        icon: Icon::ChevronRight,
        x: b.right() - 12.0 - 18.0,
        y: b.center_y() - 9.0,
        size: 18.0,
        color: ink_3,
    });
    ui.hit(b, action);
}

/// The page's top bar: back and its name.
pub fn title(ui: &mut Ui<Action>, r: Rect) {
    let ink = ui.theme.ink;
    let back = Rect::new(r.x, r.center_y() - 19.0, 44.0, 38.0);
    let label = Label::new(ui.tr(""), 15.0).icon(Icon::ArrowLeft, 20.0);
    widgets::button(ui, back, ButtonKind::Plain, label, Action::Settings(Act::SaverPicker(false)), true);
    let x = back.right() + 8.0;
    widgets::text(
        ui,
        x,
        r.center_y() - lh(18.0) / 2.0,
        lh(18.0),
        ui.tr("Screensaver"),
        TextStyle::new(18.0, BOLD),
        ink,
    );
}

/// The page: each screensaver drawn small with its name, the chosen one ringed and ticked.
pub fn draw(ui: &mut Ui<Action>, s: &State) {
    let savers = offered(s);
    let chosen = s.system.prefs.screensaver;
    let cw = card_width();
    let (pw, ph) = preview_size();
    let ch = 8.0 + ph as f32 + 8.0 + lh(16.0) + 8.0;
    let rows = savers.len().div_ceil(COLUMNS) as f32;
    let top = CONTENT.y + ((CONTENT.h - (rows * ch + (rows - 1.0) * GAP)) / 2.0).round();
    for (i, saver) in savers.iter().enumerate() {
        let (col, row) = ((i % COLUMNS) as f32, (i / COLUMNS) as f32);
        let r = Rect::new(CONTENT.x + col * (cw + GAP), top + row * (ch + GAP), cw, ch);
        let on = *saver == chosen;
        let t = ui.theme;
        if on {
            ui.push(Step::Box {
                r,
                radius: 14.0,
                fill: t.accent_tint.over(t.surface),
                ring: Some(Ring::inset(t.accent, 2.0)),
            });
        } else {
            widgets::card(ui, r);
        }
        small(ui, Rect::new(r.x + 8.0, r.y + 8.0, pw as f32, ph as f32), preview(s, *saver), 10.0);
        let t = ui.theme;
        let color = if on { t.accent_ink } else { t.ink };
        let ly = r.y + 8.0 + ph as f32 + 8.0;
        let mut x = r.x + 12.0;
        if *saver == Saver::Off {
            ui.push(Step::Icon { icon: Icon::Power, x, y: ly + (lh(16.0) - 15.0) / 2.0, size: 15.0, color: t.ink_3 });
            x += 15.0 + 6.0;
        }
        widgets::text(ui, x, ly, lh(16.0), ui.tr(saver.label()), TextStyle::new(16.0, SEMIBOLD), color);
        if on {
            ui.push(Step::Icon {
                icon: Icon::Check,
                x: r.right() - 12.0 - 17.0,
                y: ly + (lh(16.0) - 17.0) / 2.0,
                size: 17.0,
                color,
            });
        }
        ui.hit(r, Action::Settings(Act::Saver(*saver)));
    }
}

/// A screensaver drawn small: its card on the page, and its picture on the Screensaver row, each made when it shows.
#[derive(Clone, Debug)]
pub struct Preview {
    pub saver: Saver,
    /// A hash of the frame the drawings were made from.
    pub key: u64,
    pub card: Option<Rc<Image>>,
    pub row: Option<Rc<Image>>,
}

/// `saver`'s frame as it looks at `at`, and a hash of it. Settings draws its pictures as the screensavers look when it
/// opened, so a picture is remade only when what it shows changes, not with every second's frame.
pub fn record(
    s: &mut State,
    look: &crate::screens::Look,
    fonts: &crate::gfx::text::Fonts,
    saver: Saver,
    at: f64,
) -> (crate::ui::frame::Frame<Action>, u64) {
    use std::hash::Hasher;
    let now = s.now;
    s.now = at;
    let mut ui = Ui::<Action>::new(fonts, &look.theme, None).language(s.language());
    crate::screens::saver::draw_as(&mut ui, s, look, saver);
    s.now = now;
    let frame = ui.finish();
    let mut h = crate::gfx::hash::FxHasher::default();
    std::hash::Hash::hash(&saver, &mut h);
    for item in &frame.items {
        h.write_u64(item.hash);
    }
    let key = h.finish();
    (frame, key)
}

/// Draws a recorded frame at full size and scales it down to the card's and the row's sizes, as asked, a band of rows
/// at a time, so the full-size frame is never held whole.
pub fn make(
    frame: &crate::ui::frame::Frame<Action>,
    key: u64,
    card: bool,
    row: bool,
    fonts: &crate::gfx::text::Fonts,
    icons: &crate::gfx::icons::Icons,
) -> (Option<Rc<Image>>, Option<Rc<Image>>) {
    use crate::gfx::canvas::Canvas;
    use crate::gfx::geom::IRect;
    use crate::gfx::image::Shrink;
    use crate::ui::frame::{band_rows, SCREEN};
    let (w, h) = (SCREEN.w as usize, SCREEN.h as usize);
    let shrink = |size: (usize, usize)| (size, Shrink::new(w, h, size));
    let mut shrinks = [card.then(|| shrink(preview_size())), row.then(|| shrink(ROW_PREVIEW))];
    let rows = band_rows(SCREEN.w);
    let mut data = vec![0u32; (rows * SCREEN.w) as usize];
    for y in (0..SCREEN.h).step_by(rows as usize) {
        let band = IRect::new(0, y, SCREEN.w, rows.min(SCREEN.h - y));
        let data = &mut data[..(band.w * band.h) as usize];
        let mut canvas = Canvas::new(data, band, fonts, icons);
        canvas.clear(Color::BLACK);
        for item in frame.items.iter().filter(|item| item.bounds.intersects(&band)) {
            item.step.draw(&mut canvas);
        }
        shrinks.iter_mut().flatten().for_each(|(_, s)| s.add(data));
    }
    let [card, row] = shrinks.map(|made| {
        made.map(|((sw, sh), s)| Rc::new(s.finish(crate::gfx::image::image_id(&(key, sw, sh, "preview")))))
    });
    (card, row)
}

/// Every offered screensaver drawn small, both sizes, as Settings shows them once each is made.
pub fn previews(
    s: &mut State,
    look: &crate::screens::Look,
    fonts: &crate::gfx::text::Fonts,
    icons: &crate::gfx::icons::Icons,
) -> Vec<Preview> {
    offered(s)
        .into_iter()
        .map(|saver| {
            let at = s.now;
            let (frame, key) = record(s, look, fonts, saver, at);
            let (card, row) = make(&frame, key, true, true, fonts, icons);
            Preview { saver, key, card, row }
        })
        .collect()
}
