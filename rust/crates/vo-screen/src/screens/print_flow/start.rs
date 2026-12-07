//! The print start (mockup `print-start`, approved 2026-12-06): the print card with the start's stages beside the
//! slicer's faded picture, done ones ticked and the current one marked with its detail, Tune and Cancel, and the
//! heaters' column as Printing has it.

use super::super::frame::CONTENT;
use super::super::printing;
use super::Action;
use crate::data::job::Job;
use crate::data::start_stages::{Stage, StageState};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::image::Image;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, BOLD};
use std::cell::RefCell;
use std::rc::Rc;

const GAP: f32 = 12.0;
const COLUMN: f32 = 232.0;
const THUMB: f32 = 150.0;
const ROW: f32 = 26.0;
const NOW_ROW: f32 = 34.0;
const ROW_GAP: f32 = 5.0;
/// Rows shrink to this before the first done stages are left off.
const SMALLEST_ROW: f32 = 20.0;

thread_local! {
    /// The start's picture: the thumbnail in gray at 40% over the inset color, made once per thumbnail while the
    /// start shows and dropped after.
    static GRAY: RefCell<Option<(u64, Rc<Image>)>> = const { RefCell::new(None) };
}

/// Drops the start's picture, when the start isn't showing.
pub fn forget() {
    GRAY.with(|g| g.borrow_mut().take());
}

pub fn draw(ui: &mut Ui<Action>, s: &State, job: &Job, stages: &[Stage]) {
    let (card, column) = CONTENT.split_right(COLUMN, GAP);
    widgets::card(ui, card);
    let inner = card.inset(16.0);
    printing::title(ui, inner, s, job, None);

    let buttons = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    printing::tune_cancel(ui, buttons, s);

    let top = inner.y + 51.0 + GAP;
    let pic = Rect::new(inner.x, top, THUMB, THUMB);
    let inset = ui.theme.inset;
    ui.push(Step::Box { r: pic, radius: 12.0, fill: inset, ring: None });
    if let Some(thumb) = s.thumbs.get(&job.filename) {
        let gray = GRAY.with(|g| {
            let mut g = g.borrow_mut();
            match g.as_ref() {
                Some((id, img)) if *id == thumb.image.id => img.clone(),
                _ => {
                    let img = Rc::new(gray(&thumb.image, inset));
                    *g = Some((thumb.image.id, img.clone()));
                    img
                }
            }
        });
        let (x, y) = (pic.x.round() as i32, pic.y.round() as i32);
        ui.push(Step::Image { image: gray, x, y, clip: pic, radii: [12.0; 4], opacity: 1.0 });
    }

    let list = Rect::new(pic.right() + 16.0, top, inner.right() - pic.right() - 16.0, buttons.y - GAP - top);
    stage_list(ui, list, stages);
    printing::heater_column(ui, column, s);
}

/// The mockup's `opacity-40 grayscale` picture from a thumbnail already laid over the inset color: the part in gray
/// at 40% over the inset color, the background left as it is.
fn gray(image: &Image, inset: crate::gfx::color::Color) -> Image {
    let mut bgra = image.bgra().to_vec();
    let bg = [inset.b, inset.g, inset.r];
    for px in bgra.chunks_exact_mut(4) {
        if px[..3] == bg {
            continue;
        }
        let l = 0.2126 * px[2] as f32 + 0.7152 * px[1] as f32 + 0.0722 * px[0] as f32;
        for (c, b) in px.iter_mut().zip(bg) {
            *c = (l * 0.4 + b as f32 * 0.6).round() as u8;
        }
    }
    Image::from_bgra(crate::gfx::image::image_id(&(image.id, "start")), image.width, image.height, bgra)
}

/// The rows' height and how many of the first stages are left off, so the list fits `height`.
fn fit(stages: &[Stage], height: f32) -> (f32, usize) {
    let has_now = stages.iter().any(|st| st.state == StageState::Now);
    let mut skip = 0;
    loop {
        let n = stages.len() - skip;
        let plain = n - usize::from(has_now);
        let gaps = ROW_GAP * n.saturating_sub(1) as f32;
        let now = if has_now { NOW_ROW } else { 0.0 };
        let row = if plain == 0 { ROW } else { ((height - now - gaps) / plain as f32).min(ROW) };
        let done_first = stages.get(skip).is_some_and(|st| st.state == StageState::Done);
        if row >= SMALLEST_ROW || !done_first || n <= 1 {
            return (row.max(SMALLEST_ROW), skip);
        }
        skip += 1;
    }
}

/// VO UI's `StartStages`, drawn as the mockup's list.
fn stage_list(ui: &mut Ui<Action>, r: Rect, stages: &[Stage]) {
    let t = ui.theme;
    let (ink_2, ink_3, good, accent, accent_ink, accent_tint) =
        (t.ink_2, t.ink_3, t.good, t.accent, t.accent_ink, t.accent_tint);
    let (row_h, skip) = fit(stages, r.h);
    let mut y = r.y;
    for stage in &stages[skip..] {
        let now = stage.state == StageState::Now;
        let h = if now { NOW_ROW } else { row_h };
        let row = Rect::new(r.x, y, r.w, h);
        if now {
            ui.push(Step::Box { r: row, radius: 8.0, fill: accent_tint, ring: Some(Ring::inset(accent, 1.5)) });
        }
        let (icon, size, icon_color) = match stage.state {
            StageState::Done => (Icon::Check, 17.0, good),
            StageState::Now => (Icon::LoaderCircle, 17.0, accent_ink),
            StageState::Next => (Icon::Circle, 15.0, ink_3),
        };
        let x = row.x + 8.0;
        ui.push(Step::Icon { icon, x, y: row.center_y() - size / 2.0, size, color: icon_color });
        let name_x = x + size + 8.0;
        let (weight, color) = match stage.state {
            StageState::Now => (BOLD, accent_ink),
            StageState::Done => (400, ink_2),
            StageState::Next => (400, ink_3),
        };
        // The name whole, and the detail ("To 250°") when it fits beside it; the nozzle's card shows its target too.
        let style = TextStyle::new(15.0, weight);
        let name = stage.label();
        let room = row.right() - 8.0 - name_x;
        let line_top = row.center_y() - lh(15.0) / 2.0;
        let drawn = widgets::text_fit(ui, name_x, line_top, lh(15.0), &name, style, color, room);
        if let Some(detail) = stage.detail_text() {
            let detail_style = TextStyle::new(13.0, 400);
            let w = ui.measure(&detail, &detail_style);
            if drawn + 8.0 + w <= room {
                let top = row.center_y() - lh(13.0) / 2.0;
                widgets::text(ui, row.right() - 8.0 - w, top, lh(13.0), &detail, detail_style, ink_3);
            }
        }
        y += h + ROW_GAP;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn stages(n: usize, now: usize) -> Vec<Stage> {
        (0..n)
            .map(|i| Stage {
                name: format!("s{i}"),
                state: if i < now {
                    StageState::Done
                } else if i == now {
                    StageState::Now
                } else {
                    StageState::Next
                },
                detail: None,
            })
            .collect()
    }

    #[test]
    fn the_list_fits_its_room() {
        // The mockup's seven stages fit at full height.
        assert_eq!(fit(&stages(7, 3), 241.0), (ROW, 0));
        // Nine shrink their rows.
        let (row, skip) = fit(&stages(9, 5), 241.0);
        assert!((SMALLEST_ROW..ROW).contains(&row) && skip == 0, "{row} {skip}");
        // Many more leave the first done stages off.
        let (_, skip) = fit(&stages(14, 9), 241.0);
        assert!(skip > 0);
    }
}
