//! Files (mockups `files-grid` and `files-list`, approved 2026-12-06): the gcodes root a folder at a time, as a grid
//! of slicer pictures or a list, switched in the corner and opening on the grid. Folders are chips in the top row
//! after All files and the folders above this one (USB is a folder in gcodes), so the row is the way back; folders
//! that don't fit there come first among the files. Each file shows its picture, filament, the slicer's time, and its
//! last result. Touching a file opens the print setup.
//!
//! The list scrolls with a finger. Only the files on the screen are drawn, have their metadata asked for, and keep a
//! decoded picture.

use super::frame::{BAR, CONTENT, RAIL};
use super::Action;
use crate::data::files::{filament_summary, file_tools, outcome, Entry, Outcome, Sort};
use crate::data::format;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{Fonts, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::picker::{self, Choice};
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL};

const GAP: f32 = 12.0;
const BAR_H: f32 = 48.0;
const COLS: usize = 4;
/// A grid card: 8 padding, the 150 picture, 6, the name's 18.75 line, 6, the 19.5 line under it, 8.
const CARD_H: f32 = 8.0 + 150.0 + 6.0 + 18.75 + 6.0 + 19.5 + 8.0;
const ROW_H: f32 = 66.0;
/// The size thumbnails are decoded at for the grid and the list.
pub const GRID_THUMB: u32 = 130;
pub const LIST_THUMB: u32 = 46;
/// The segmented grid/list switch: 3 padding around two 44 by 40 buttons 3 apart.
const SEG_W: f32 = 3.0 + 44.0 + 3.0 + 44.0 + 3.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default, Hash)]
pub enum Layout {
    #[default]
    Grid,
    List,
}

/// What the operator is looking at on Files.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct FilesView {
    /// The folder, relative to the gcodes root.
    pub path: String,
    pub layout: Layout,
    pub sort: Sort,
    /// How far the files are scrolled, in pixels.
    pub scroll: f32,
    /// The sort picker is open.
    pub sorting: bool,
}

/// What a touch on Files or the print setup asks for.
#[derive(Clone, Debug, PartialEq)]
pub enum FilesAction {
    /// Open a folder ("" for the gcodes root).
    Folder(String),
    Layout(Layout),
    SortMenu,
    Sort(Sort),
    /// Close a picker.
    CloseMenu,
    /// Open a file's print setup.
    File(String),
    /// The print setup's back arrow.
    Back,
    /// The print setup's Use QIDI Box.
    UseBox(bool),
    /// Choose (or, when chosen, clear) a tool's Box slot.
    Slot(u32, usize),
    MeshMenu,
    Mesh(String),
    PolarCooler(bool),
    Start,
}

fn act(a: FilesAction) -> Action {
    Action::Files(a)
}

/// A chip in the top row: its label, the folder it opens, whether it's this folder, and its icon.
struct Chip {
    label: String,
    path: String,
    on: bool,
    icon: Icon,
    w: f32,
}

/// Something in the grid or list.
#[derive(Clone, Copy)]
enum Item<'a> {
    Folder(&'a Entry),
    File(&'a Entry),
}

const CHIP_STYLE: TextStyle = TextStyle::new(15.0, CONTROL);

fn chip_width(fonts: &Fonts, label: &str) -> f32 {
    12.0 + 18.0 + 7.0 + fonts.measure(label, &CHIP_STYLE) + 12.0
}

fn folder_icon(path: &str) -> Icon {
    if path == "USB" {
        Icon::HardDrive
    } else {
        Icon::Folder
    }
}

/// Where the sort button sits, from the right edge of the row.
fn sort_rect(fonts: &Fonts, sort: Sort) -> Rect {
    let w = 12.0 + 18.0 + 7.0 + fonts.measure(sort.label(), &CHIP_STYLE) + 12.0;
    Rect::new(CONTENT.right() - SEG_W - 8.0 - w, CONTENT.y, w, BAR_H)
}

/// The top row's chips, and the folders that didn't fit there.
fn chips<'a>(fonts: &Fonts, s: &'a State, view: &FilesView) -> (Vec<Chip>, Vec<&'a Entry>) {
    let limit = sort_rect(fonts, view.sort).x - 8.0;
    let mut out = vec![];
    let all = "All files".to_string();
    out.push(Chip {
        w: chip_width(fonts, &all),
        label: all,
        path: String::new(),
        on: view.path.is_empty(),
        icon: Icon::Folder,
    });
    // The folders above this one and this one, dropping the outermost ones that don't fit.
    let segs: Vec<&str> = if view.path.is_empty() { vec![] } else { view.path.split('/').collect() };
    let mut crumbs: Vec<Chip> = (0..segs.len())
        .map(|i| {
            let path = segs[..=i].join("/");
            Chip {
                w: chip_width(fonts, segs[i]),
                label: segs[i].to_string(),
                on: i == segs.len() - 1,
                icon: folder_icon(&path),
                path,
            }
        })
        .collect();
    let used = |chips: &[Chip]| chips.iter().map(|c| c.w + 8.0).sum::<f32>();
    while crumbs.len() > 1 && CONTENT.x + used(&out) + used(&crumbs) - 8.0 > limit {
        crumbs.remove(0);
    }
    let before_last = CONTENT.x + used(&out) + used(&crumbs);
    if let Some(last) = crumbs.last_mut() {
        // A long name is cut to what's left.
        let room = limit - (before_last - last.w - 8.0);
        if last.w > room {
            let text = fonts.truncate(&last.label, &CHIP_STYLE, (room - 49.0).max(40.0));
            last.w = chip_width(fonts, &text);
            last.label = text;
        }
    }
    out.extend(crumbs);
    let mut rest = Vec::new();
    if let Some(listing) = s.files.listing.as_ref().filter(|l| l.path == view.path) {
        let mut x = CONTENT.x + used(&out);
        for d in &listing.dirs {
            let w = chip_width(fonts, &d.name);
            if rest.is_empty() && x + w <= limit {
                out.push(Chip {
                    w,
                    label: d.name.clone(),
                    path: d.path.clone(),
                    on: false,
                    icon: folder_icon(&d.path),
                });
                x += w + 8.0;
            } else {
                rest.push(d);
            }
        }
    }
    (out, rest)
}

/// The folders that didn't fit in the top row, then the files in the chosen order.
fn items<'a>(s: &'a State, view: &FilesView, rest: Vec<&'a Entry>) -> Vec<Item<'a>> {
    let mut out: Vec<Item> = rest.into_iter().map(Item::Folder).collect();
    if let Some(listing) = s.files.listing.as_ref().filter(|l| l.path == view.path) {
        out.extend(s.files.order.iter().filter_map(|&i| listing.files.get(i)).map(Item::File));
    }
    out
}

/// The area the grid or list scrolls in.
pub fn viewport() -> Rect {
    let top = CONTENT.y + BAR_H + GAP;
    Rect::new(CONTENT.x, top, CONTENT.w, CONTENT.bottom() - top)
}

fn grid_card_w() -> f32 {
    (CONTENT.w - GAP * (COLS as f32 - 1.0)) / COLS as f32
}

/// How far the files can scroll with `n` things in them.
pub fn max_scroll(layout: Layout, n: usize) -> f32 {
    let v = viewport();
    let content = match layout {
        Layout::Grid => {
            let rows = n.div_ceil(COLS) as f32;
            (rows * (CARD_H + GAP) - GAP).max(0.0)
        }
        Layout::List => n as f32 * ROW_H,
    };
    (content - v.h).max(0.0)
}

/// Where the `i`th thing sits, scrolled.
fn item_rect(layout: Layout, i: usize, scroll: f32) -> Rect {
    let v = viewport();
    match layout {
        Layout::Grid => {
            let (row, col) = (i / COLS, i % COLS);
            let w = grid_card_w();
            Rect::new(v.x + col as f32 * (w + GAP), v.y + row as f32 * (CARD_H + GAP) - scroll, w, CARD_H)
        }
        Layout::List => Rect::new(v.x, v.y + i as f32 * ROW_H - scroll, v.w, ROW_H),
    }
}

fn visible_range(layout: Layout, n: usize, scroll: f32) -> std::ops::Range<usize> {
    let v = viewport();
    let (pitch, per_row) = match layout {
        Layout::Grid => (CARD_H + GAP, COLS),
        Layout::List => (ROW_H, 1),
    };
    let first_row = (scroll / pitch).floor().max(0.0) as usize;
    let last_row = ((scroll + v.h) / pitch).ceil().max(0.0) as usize;
    (first_row * per_row).min(n)..(last_row * per_row).min(n)
}

/// The files on the screen now, with the size their pictures are drawn at: what the app asks metadata and decodes
/// pictures for.
pub fn visible_files(s: &State, view: &FilesView, fonts: &Fonts) -> (Vec<String>, u32) {
    let (_, rest) = chips(fonts, s, view);
    let all = items(s, view, rest);
    let scroll = view.scroll.clamp(0.0, max_scroll(view.layout, all.len()));
    let size = if view.layout == Layout::Grid { GRID_THUMB } else { LIST_THUMB };
    let paths = all[visible_range(view.layout, all.len(), scroll)]
        .iter()
        .filter_map(|it| match it {
            Item::File(e) => Some(e.path.clone()),
            Item::Folder(_) => None,
        })
        .collect();
    (paths, size)
}

/// How many things the grid or list holds, for the scroll limit.
pub fn item_count(s: &State, view: &FilesView, fonts: &Fonts) -> usize {
    let (_, rest) = chips(fonts, s, view);
    items(s, view, rest).len()
}

fn clip(r: Rect, to: Rect) -> Option<Rect> {
    let (x, y) = (r.x.max(to.x), r.y.max(to.y));
    let (right, bottom) = (r.right().min(to.right()), r.bottom().min(to.bottom()));
    (right > x && bottom > y).then(|| Rect::new(x, y, right - x, bottom - y))
}

/// Covers what scrolled past `v`'s top and bottom with the page, from `left` to `right`. The top bar, drawn after
/// the screen, covers anything above it.
pub fn mask(ui: &mut Ui<Action>, v: Rect, left: f32, right: f32) {
    let page = ui.theme.page;
    ui.push(Step::Box { r: Rect::new(left, BAR, right - left, v.y - BAR), radius: 0.0, fill: page, ring: None });
    ui.push(Step::Box {
        r: Rect::new(left, v.bottom(), right - left, 480.0 - v.bottom()),
        radius: 0.0,
        fill: page,
        ring: None,
    });
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &FilesView) {
    let fonts = ui.fonts;
    let (chip_list, rest) = chips(fonts, s, view);
    let all = items(s, view, rest);
    let v = viewport();
    let scroll = view.scroll.clamp(0.0, max_scroll(view.layout, all.len()));
    let listing = s.files.listing.as_ref().filter(|l| l.path == view.path);

    // The files first, then the page over what scrolled out, then the top row over that.
    if all.is_empty() {
        let msg = if let Some(e) = &s.files.error {
            format!("Couldn’t open this folder: {e}")
        } else if listing.is_none() {
            "Loading…".to_string()
        } else if view.path.is_empty() {
            "No files yet. Send one from your slicer.".to_string()
        } else {
            "This folder is empty.".to_string()
        };
        let style = TextStyle::new(16.0, widgets::SEMIBOLD);
        let ink_3 = ui.theme.ink_3;
        let lines = widgets::wrap(ui, &msg, &style, v.w - 48.0, 3);
        let mut y = v.y + 48.0;
        for line in lines {
            let w = ui.measure(&line, &style);
            widgets::text(ui, v.center_x() - w / 2.0, y, lh(16.0), &line, style, ink_3);
            y += lh(16.0);
        }
    } else {
        match view.layout {
            Layout::Grid => {
                for i in visible_range(Layout::Grid, all.len(), scroll) {
                    grid_card(ui, s, all[i], item_rect(Layout::Grid, i, scroll), v);
                }
                mask(ui, v, RAIL, 800.0);
            }
            Layout::List => {
                let t = ui.theme;
                let (surface, line) = (t.surface, t.line);
                ui.push(Step::Box { r: v, radius: 14.0, fill: surface, ring: None });
                for i in visible_range(Layout::List, all.len(), scroll) {
                    list_row(ui, s, all[i], item_rect(Layout::List, i, scroll), i > 0, v);
                }
                mask(ui, v, RAIL, 800.0);
                ui.push(Step::Box {
                    r: v,
                    radius: 14.0,
                    fill: Color::TRANSPARENT,
                    ring: Some(Ring::outset(line, 1.0)),
                });
            }
        }
    }
    // The top row.
    let mut x = CONTENT.x;
    for c in &chip_list {
        let r = Rect::new(x, CONTENT.y, c.w, BAR_H);
        let kind = if c.on { ButtonKind::On } else { ButtonKind::Plain };
        widgets::button(
            ui,
            r,
            kind,
            Label::new(&c.label, 15.0).icon(c.icon, 18.0),
            act(FilesAction::Folder(c.path.clone())),
            true,
        );
        x += c.w + 8.0;
    }
    let sort = sort_rect(fonts, view.sort);
    widgets::button(
        ui,
        sort,
        ButtonKind::Plain,
        Label::new(view.sort.label(), 15.0).icon(Icon::ArrowDownWideNarrow, 18.0),
        act(FilesAction::SortMenu),
        true,
    );
    segments(ui, Rect::new(CONTENT.right() - SEG_W, CONTENT.y + 1.0, SEG_W, 46.0), view.layout);
}

/// What opens over Files: the sort picker.
pub fn over(ui: &mut Ui<Action>, view: &FilesView) {
    if view.sorting {
        let choices: Vec<Choice<Action>> = Sort::ALL
            .iter()
            .map(|o| Choice { label: o.label(), action: act(FilesAction::Sort(*o)), chosen: *o == view.sort })
            .collect();
        picker::picker(ui, Rect::new(0.0, 0.0, 800.0, 480.0), "Sort files", &choices, act(FilesAction::CloseMenu));
    }
}

/// `.seg` with the grid and list buttons.
fn segments(ui: &mut Ui<Action>, r: Rect, layout: Layout) {
    let t = ui.theme;
    let (surface, line, ink_2, tint, accent, accent_ink, hover) =
        (t.surface, t.line, t.ink_2, t.accent_tint, t.accent, t.accent_ink, t.hover);
    ui.push(Step::Box { r, radius: 12.0, fill: surface, ring: Some(Ring::inset(line, 1.0)) });
    for (i, (l, icon)) in [(Layout::Grid, Icon::LayoutGrid), (Layout::List, Icon::List)].into_iter().enumerate() {
        let b = Rect::new(r.x + 3.0 + i as f32 * 47.0, r.y + 3.0, 44.0, 40.0);
        let action = act(FilesAction::Layout(l));
        let ink = if l == layout {
            ui.push(Step::Box { r: b, radius: 9.0, fill: tint, ring: Some(Ring::inset(accent, 1.5)) });
            accent_ink
        } else {
            if ui.is_pressed(&action) {
                ui.push(Step::Box { r: b, radius: 9.0, fill: hover, ring: None });
            }
            ink_2
        };
        ui.push(Step::Icon { icon, x: b.center_x() - 9.0, y: b.center_y() - 9.0, size: 18.0, color: ink });
        ui.hit(b, action);
    }
}

/// A file's result as a pill (`.pill` with the mockups' tones; Printed and Printing have none).
fn outcome_pill(ui: &mut Ui<Action>, x: f32, y: f32, size: f32, o: Outcome) -> f32 {
    let t = ui.theme;
    let (fill, ink) = match o {
        Outcome::New => (t.accent_tint, t.accent_ink),
        Outcome::Failed => (t.bad_tint, t.bad),
        Outcome::Cancelled => (t.warn_tint, t.warn),
        Outcome::Printed(_) | Outcome::Printing => (Color::TRANSPARENT, t.ink),
    };
    let label = o.label();
    let style = TextStyle::new(size, CONTROL);
    let w = 9.0 + ui.measure(&label, &style) + 11.0;
    let h = lh(size) + 8.0;
    if fill.a > 0 {
        ui.push(Step::Box { r: Rect::new(x, y, w, h), radius: h / 2.0, fill, ring: None });
    }
    widgets::text(ui, x + 9.0, y + 4.0, lh(size), &label, style, ink);
    w
}

fn pill_width(ui: &Ui<Action>, size: f32, o: Outcome) -> f32 {
    9.0 + ui.measure(&o.label(), &TextStyle::new(size, CONTROL)) + 11.0
}

/// The line under a file's name: the first filament's color, its types, and the slicer's time.
fn facts(s: &State, e: &Entry) -> (Option<Color>, String) {
    let Some(meta) = s.files.meta(&e.path) else { return (None, String::new()) };
    let color = file_tools(meta).0.first().and_then(|t| t.color);
    let parts: Vec<String> =
        [filament_summary(meta), meta.estimated_time.map(format::duration)].into_iter().flatten().collect();
    (color, parts.join(" · "))
}

/// The dot and facts on one line at `top`, 13 px in a 19.5 line.
fn facts_line(ui: &mut Ui<Action>, x: f32, top: f32, width: f32, color: Option<Color>, text: &str) {
    let ink_2 = ui.theme.ink_2;
    let mut tx = x;
    if let Some(c) = color {
        ui.push(Step::Box {
            r: Rect::new(x, top + (lh(13.0) - 10.0) / 2.0, 10.0, 10.0),
            radius: 5.0,
            fill: c,
            ring: None,
        });
        tx += 16.0;
    }
    widgets::text_fit(ui, tx, top, lh(13.0), text, TextStyle::new(13.0, 400), ink_2, (x + width - tx).max(0.0));
}

/// The picture in `pic`, centered, or an icon where there is none.
fn picture(
    ui: &mut Ui<Action>,
    s: &State,
    pic: Rect,
    path: Option<&str>,
    size: u32,
    icon: Icon,
    icon_size: f32,
    icon_color: Color,
) {
    match path.and_then(|p| s.files.thumb(p, size)) {
        Some(img) => {
            let (x, y) =
                ((pic.center_x() - img.width as f32 / 2.0).round(), (pic.center_y() - img.height as f32 / 2.0).round());
            ui.push(Step::Image {
                image: img.clone(),
                x: x as i32,
                y: y as i32,
                clip: pic,
                radii: [0.0; 4],
                opacity: 1.0,
            });
        }
        None => ui.push(Step::Icon {
            icon,
            x: pic.center_x() - icon_size / 2.0,
            y: pic.center_y() - icon_size / 2.0,
            size: icon_size,
            color: icon_color,
        }),
    }
}

/// The mockups' grid card.
fn grid_card(ui: &mut Ui<Action>, s: &State, item: Item, r: Rect, v: Rect) {
    let t = ui.theme;
    let (surface, line, inset, ink, ink_3, accent_ink) = (t.surface, t.line, t.inset, t.ink, t.ink_3, t.accent_ink);
    let action = match item {
        Item::Folder(e) => act(FilesAction::Folder(e.path.clone())),
        Item::File(e) => act(FilesAction::File(e.path.clone())),
    };
    let fill = if ui.is_pressed(&action) { surface.mix(Color::WHITE, 0.05) } else { surface };
    ui.push(Step::Box { r, radius: 14.0, fill, ring: Some(Ring::outset(line, 1.0)) });
    let pic = Rect::new(r.x + 8.0, r.y + 8.0, r.w - 16.0, 150.0);
    ui.push(Step::Box { r: pic, radius: 12.0, fill: inset, ring: None });
    let name_top = pic.bottom() + 6.0;
    let facts_top = name_top + 18.75 + 6.0;
    let tx = r.x + 12.0;
    let tw = r.w - 24.0;
    match item {
        Item::Folder(e) => {
            picture(ui, s, pic, None, GRID_THUMB, folder_icon(&e.path), 40.0, accent_ink);
            widgets::text_fit(ui, tx, name_top, 18.75, &e.name, TextStyle::new(15.0, BOLD), ink, tw);
            facts_line(ui, tx, facts_top, tw, None, "Folder");
        }
        Item::File(e) => {
            picture(ui, s, pic, Some(&e.path), GRID_THUMB, Icon::Layers, 26.0, ink_3);
            outcome_pill(ui, pic.x + 6.0, pic.y + 6.0, 12.0, outcome(&s.files.history, &e.path, e.modified));
            widgets::text_fit(
                ui,
                tx,
                name_top,
                18.75,
                &format::display_name(&e.name),
                TextStyle::new(15.0, BOLD),
                ink,
                tw,
            );
            let (color, text) = facts(s, e);
            facts_line(ui, tx, facts_top, tw, color, &text);
        }
    }
    if let Some(hit) = clip(r, v) {
        ui.hit(hit, action);
    }
}

/// How far a 14 px corner of `card` cuts into a line across it at `y`.
fn corner_cut(card: Rect, y: f32) -> f32 {
    let r = 14.0;
    let dy = if y < card.y + r {
        card.y + r - y
    } else if y > card.bottom() - r {
        y - (card.bottom() - r)
    } else {
        return 0.0;
    };
    r - (r * r - dy.min(r) * dy.min(r)).sqrt()
}

/// The mockups' list row.
fn list_row(ui: &mut Ui<Action>, s: &State, item: Item, r: Rect, border: bool, v: Rect) {
    let t = ui.theme;
    let (line, inset, ink, ink_3, hover, accent_ink) = (t.line, t.inset, t.ink, t.ink_3, t.hover_2, t.accent_ink);
    let action = match item {
        Item::Folder(e) => act(FilesAction::Folder(e.path.clone())),
        Item::File(e) => act(FilesAction::File(e.path.clone())),
    };
    if ui.is_pressed(&action) {
        ui.push(Step::Box { r: r.inset_xy(3.0, 3.0), radius: 10.0, fill: hover, ring: None });
    }
    if border {
        let cut = corner_cut(v, r.y);
        ui.push(Step::Box { r: Rect::new(r.x + cut, r.y, r.w - 2.0 * cut, 1.0), radius: 0.0, fill: line, ring: None });
    }
    let cy = r.y + (if border { 1.0 } else { 0.0 }) + (r.h - if border { 1.0 } else { 0.0 }) / 2.0;
    let pic = Rect::new(r.x + 12.0, cy - 26.0, 52.0, 52.0);
    ui.push(Step::Box { r: pic, radius: 8.0, fill: inset, ring: None });
    let chevron_x = r.right() - 12.0 - 20.0;
    ui.push(Step::Icon { icon: Icon::ChevronRight, x: chevron_x, y: cy - 10.0, size: 20.0, color: ink_3 });
    let tx = pic.right() + 12.0;
    let top = cy - (lh(16.0) + lh(13.0)) / 2.0;
    let (name, right, color, text) = match item {
        Item::Folder(e) => {
            picture(ui, s, pic, None, LIST_THUMB, folder_icon(&e.path), 24.0, accent_ink);
            (e.name.clone(), chevron_x - 12.0, None, "Folder".to_string())
        }
        Item::File(e) => {
            picture(ui, s, pic, Some(&e.path), LIST_THUMB, Icon::Layers, 18.0, ink_3);
            let o = outcome(&s.files.history, &e.path, e.modified);
            let pw = pill_width(ui, 13.0, o);
            let px = chevron_x - 12.0 - pw;
            outcome_pill(ui, px, cy - (lh(13.0) + 8.0) / 2.0, 13.0, o);
            let (color, text) = facts(s, e);
            (format::display_name(&e.name), px - 12.0, color, text)
        }
    };
    widgets::text_fit(ui, tx, top, lh(16.0), &name, TextStyle::new(16.0, BOLD), ink, right - tx);
    facts_line(ui, tx, top + lh(16.0), right - tx, color, &text);
    if let Some(hit) = clip(r, v) {
        ui.hit(hit, action);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::files::Listing;

    fn state(n: usize) -> State {
        let mut s = State::default();
        let e = |i: usize| Entry { name: format!("f{i}.gcode"), path: format!("f{i}.gcode"), modified: i as f64 };
        s.files.listing = Some(Listing {
            path: String::new(),
            dirs: vec![Entry { name: "USB".into(), path: "USB".into(), modified: 0.0 }],
            files: (0..n).map(e).collect(),
        });
        s.files.sort(Sort::Newest);
        s
    }

    #[test]
    fn only_files_on_screen_are_visible() {
        let fonts = Fonts::new();
        let s = state(40);
        let mut view = FilesView::default();
        let (paths, size) = visible_files(&s, &view, &fonts);
        assert_eq!(size, GRID_THUMB);
        assert_eq!(paths.len(), 8, "two rows of four, the second cut by the screen's bottom");
        assert_eq!(paths[0], "f39.gcode", "newest first");
        view.layout = Layout::List;
        let (paths, _) = visible_files(&s, &view, &fonts);
        assert_eq!(paths.len(), 6);
        view.scroll = 66.0 * 10.0;
        assert_eq!(visible_files(&s, &view, &fonts).0[0], "f29.gcode");
        assert_eq!(max_scroll(Layout::List, 40), 40.0 * 66.0 - viewport().h);
    }

    #[test]
    fn folders_fit_in_the_top_row_and_the_rest_go_first() {
        let fonts = Fonts::new();
        let mut s = state(2);
        let view = FilesView::default();
        let (chips_shown, rest) = chips(&fonts, &s, &view);
        assert_eq!(chips_shown.iter().map(|c| c.label.as_str()).collect::<Vec<_>>(), vec!["All files", "USB"]);
        assert!(rest.is_empty());
        let listing = s.files.listing.as_mut().unwrap();
        for i in 0..8 {
            listing.dirs.push(Entry {
                name: format!("Folder number {i}"),
                path: format!("Folder number {i}"),
                modified: 0.0,
            });
        }
        let (chips_shown, rest) = chips(&fonts, &s, &view);
        assert!(chips_shown.len() < 10 && !rest.is_empty());
        assert_eq!(chips_shown.len() - 1 + rest.len(), 9, "every folder is somewhere");
        let deep =
            FilesView { path: "USB/prints/2026/december/long folder name for parts".into(), ..FilesView::default() };
        let (chips_shown, _) = chips(&fonts, &s, &deep);
        assert_eq!(chips_shown[0].label, "All files");
        assert!(chips_shown.last().unwrap().on);
        let right = CONTENT.x + chips_shown.iter().map(|c| c.w + 8.0).sum::<f32>() - 8.0;
        assert!(right <= sort_rect(&fonts, Sort::Newest).x - 8.0 + 0.5, "the breadcrumb fits before Sort");
    }
}
