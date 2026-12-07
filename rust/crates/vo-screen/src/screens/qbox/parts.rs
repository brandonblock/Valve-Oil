//! Pieces the Box pages share: VO UI's spool with the slot on its hub, small pills, and rows of choices that show a
//! few and More for the rest, as VO UI's `PillRow`.

use crate::data::qbox::Slot;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL};

/// VO UI's `Spool` for a slot, `size` across and centred at (cx, cy): the filament's color and windings, the loaded
/// ring, the slot's label on the hub when `label`, and the dashed orange ring while its tag is read.
pub fn slot_spool(ui: &mut Ui<Action>, cx: f32, cy: f32, size: f32, slot: &Slot, loaded: bool, label: bool) {
    widgets::spool(ui, cx, cy, size, slot.color, slot.present, loaded && slot.present && slot.color.is_some());
    spool_label(ui, cx, cy, size, slot, label);
}

/// The external spool while its filament isn't at the toolhead (`box_model::external_idle`): an empty spool.
pub fn idle_spool(ui: &mut Ui<Action>, cx: f32, cy: f32, size: f32, slot: &Slot) {
    widgets::spool(ui, cx, cy, size, slot.color, false, false);
    spool_label(ui, cx, cy, size, slot, false);
}

fn spool_label(ui: &mut Ui<Action>, cx: f32, cy: f32, size: f32, slot: &Slot, label: bool) {
    let r = size / 2.0;
    if label {
        let colored = slot.present && slot.color.is_some();
        let fs = (r * 0.42).round().max(8.0);
        let (weight, color) = if colored { (BOLD, ui.theme.ink) } else { (650, ui.theme.ink_3) };
        let style = TextStyle::new(fs, weight);
        let w = ui.measure(&slot.label, &style);
        ui.push(Step::Text { x: cx - w / 2.0, baseline: cy + fs * 0.36, text: slot.label.clone(), style, color });
    }
    if slot.reading {
        let orange = ui.theme.warn;
        ui.push(Step::Circle { cx, cy, r: r + 1.0, fill: None, stroke: Some((orange, 2.0, Some((9.0, 6.0)))) });
    }
}

/// A `.pill` at `size` px with its top-left at (x, y), in `fill` (none when transparent) and `ink`. Returns its width.
pub fn pill(ui: &mut Ui<Action>, x: f32, y: f32, s: &str, size: f32, fill: Color, ink: Color) -> f32 {
    let w = pill_width(ui, s, size);
    let h = lh(size) + 8.0;
    if fill.a > 0 {
        ui.push(Step::Box { r: Rect::new(x, y, w, h), radius: h / 2.0, fill, ring: None });
    }
    widgets::text(ui, x + 9.0, y + 4.0, lh(size), s, TextStyle::new(size, CONTROL), ink);
    w
}

pub fn pill_width(ui: &Ui<Action>, s: &str, size: f32) -> f32 {
    9.0 + ui.measure(s, &TextStyle::new(size, CONTROL)) + 11.0
}

/// A row of choices: the options as (value, text), the picked one, and how many VO UI shows before More.
pub struct ChipRow<'a> {
    pub r: Rect,
    pub options: &'a [(String, String)],
    pub value: Option<&'a str>,
    pub show: usize,
    pub size: f32,
    pub enabled: bool,
}

/// `PillRow` on one line of equal chips: the first `show` and the picked one, then More for the rest; fewer when the
/// names don't fit.
pub fn chip_row(ui: &mut Ui<Action>, row: ChipRow, make: impl Fn(String) -> Action, more: Action) {
    let ChipRow { r, options, value, show, size, enabled } = row;
    let picked = value.and_then(|v| options.iter().position(|(o, _)| o == v));
    let style = TextStyle::new(size, CONTROL);
    let gap = 8.0;
    let mut count = if options.len() <= show + 1 { options.len() } else { show };
    let (shown, has_more) = loop {
        let mut shown: Vec<usize> = (0..count).collect();
        if let Some(p) = picked.filter(|p| *p >= count) {
            if let Some(last) = shown.last_mut() {
                *last = p;
            } else {
                shown.push(p);
            }
        }
        let has_more = count < options.len();
        let n = shown.len() + usize::from(has_more);
        let w = (r.w - gap * (n as f32 - 1.0)) / n as f32;
        let widest = shown.iter().map(|i| ui.measure(&options[*i].1, &style)).fold(0.0, f32::max);
        if widest + 12.0 <= w || count <= 1 {
            break (shown, has_more);
        }
        count -= 1;
    };
    let n = shown.len() + usize::from(has_more);
    if n == 0 {
        return;
    }
    let w = (r.w - gap * (n as f32 - 1.0)) / n as f32;
    for (k, i) in shown.iter().enumerate() {
        let (v, text) = &options[*i];
        let cr = Rect::new(r.x + k as f32 * (w + gap), r.y, w, r.h);
        let kind = if picked == Some(*i) { ButtonKind::On } else { ButtonKind::Plain };
        let fitted = ui.fit(text, &style, w - 12.0);
        widgets::button(ui, cr, kind, Label::new(&fitted, size), make(v.clone()), enabled);
    }
    if has_more {
        let cr = Rect::new(r.x + shown.len() as f32 * (w + gap), r.y, w, r.h);
        widgets::button(ui, cr, ButtonKind::Plain, Label::new("More", size), more, enabled);
    }
}

/// Every option of a row in a grid of 48 px chips, four across, paged when they don't fit, with Fewer to close it.
pub fn chip_grid(
    ui: &mut Ui<Action>,
    r: Rect,
    options: &[(String, String)],
    value: Option<&str>,
    page: usize,
    make: impl Fn(String) -> Action,
    next: Action,
    fewer: Action,
    enabled: bool,
) {
    const COLS: usize = 4;
    let gap = 8.0;
    let rows = (((r.h + gap) / (48.0 + gap)).floor() as usize).max(1);
    let cells = rows * COLS;
    // Fewer always, and More when the options run onto another page.
    let paged = options.len() + 1 > cells;
    let per_page = if paged { cells - 2 } else { cells - 1 };
    let pages = options.len().div_ceil(per_page.max(1)).max(1);
    let page = page % pages;
    let w = (r.w - gap * (COLS as f32 - 1.0)) / COLS as f32;
    let cell =
        |i: usize| Rect::new(r.x + (i % COLS) as f32 * (w + gap), r.y + (i / COLS) as f32 * (48.0 + gap), w, 48.0);
    let style = TextStyle::new(16.0, CONTROL);
    let mut k = 0;
    for (v, text) in options.iter().skip(page * per_page).take(per_page) {
        let kind = if value == Some(v.as_str()) { ButtonKind::On } else { ButtonKind::Plain };
        let fitted = ui.fit(text, &style, w - 12.0);
        widgets::button(ui, cell(k), kind, Label::new(&fitted, 16.0), make(v.clone()), enabled);
        k += 1;
    }
    if paged {
        widgets::button(ui, cell(k), ButtonKind::Plain, Label::new("More", 16.0), next, true);
        k += 1;
    }
    let ink_3 = ui.theme.ink_3;
    let fr = cell(k);
    widgets::button(ui, fr, ButtonKind::Plain, Label::new("", 16.0), fewer, true);
    let lh16 = lh(16.0);
    let tw = ui.measure("Fewer", &style);
    widgets::text(ui, fr.center_x() - tw / 2.0, fr.center_y() - lh16 / 2.0, lh16, "Fewer", style, ink_3);
}
