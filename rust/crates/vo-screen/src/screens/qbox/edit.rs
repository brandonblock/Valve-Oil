//! A slot's filament (mockup `box-slot-edit`), as VO UI's filament dialog sets it: with the firmware database, the
//! material, then the brand, then the filament when the brand makes several of that material; on earlier firmware,
//! QIDI's numbered filaments and vendors. Then a color from VO UI's palette (QIDI's colors on earlier firmware), paged
//! to fit, and Save.

use super::parts::{self, ChipRow};
use super::{BoxAction, Row};
use crate::data::box_model::{self as model, BoxModel};
use crate::data::filaments::{self, Filament, Picked};
use crate::data::qbox::{Slot, EXTERNAL_SLOT};
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, SEMIBOLD};

/// The filament page's choices so far.
#[derive(Clone, Debug, PartialEq)]
pub struct Edit {
    pub slot: usize,
    pub picked: Picked,
    /// The material shown while no database filament is picked.
    pub material: String,
    pub color_page: usize,
    /// A row opened in full by More.
    pub more: Option<Row>,
    pub more_page: usize,
    /// Opened from an empty Box slot only to write a spool tag (no Save or Read tag).
    pub tag_only: bool,
    /// A tag write started from this page, with its card over it.
    pub tag: Option<super::tag::TagRun>,
}

/// The vendor ID saved for a slot on earlier firmware (`vendor_slotN`), as text.
pub fn saved_vendor(s: &State, slot: usize) -> Option<String> {
    match s.printer.variable(&format!("vendor_slot{slot}")) {
        serde_json::Value::Null => None,
        serde_json::Value::String(v) => Some(v.clone()),
        v => Some(v.to_string()),
    }
}

fn database<'a>(s: &'a State, b: &BoxModel) -> Option<&'a [Filament]> {
    if b.has_controller {
        s.filament_db.as_deref()
    } else {
        None
    }
}

/// The palette offered: VO UI's with the database, QIDI's colors before it. A saved color that isn't in VO UI's
/// palette comes first, so it stays chosen (the screen has no custom color picker).
fn palette(s: &State, b: &BoxModel, current: Option<Color>) -> Vec<Color> {
    if database(s, b).is_some() {
        let mut out: Vec<Color> = filaments::PALETTE.iter().map(|c| Color::hex(*c)).collect();
        if let Some(c) = current.filter(|c| !out.contains(c)) {
            out.insert(0, c);
        }
        out
    } else {
        s.filament_list.as_ref().map(filaments::legacy_colors).unwrap_or_default().into_iter().map(|(c, _)| c).collect()
    }
}

impl Edit {
    /// The page as VO UI's dialog opens: the slot's saved filament, vendor, and color.
    pub fn open(s: &State, b: &BoxModel, slot: &Slot) -> Edit {
        let db = database(s, b);
        let filament = match db {
            Some(db) => db.iter().find(|f| Some(&f.id) == slot.filament_id.as_ref()).map(|f| f.id.clone()),
            None => slot.filament_id.clone(),
        };
        let material = db
            .and_then(|db| {
                db.iter()
                    .find(|f| Some(&f.id) == filament.as_ref())
                    .map(|f| f.kind.clone())
                    .or_else(|| filaments::materials(db).into_iter().next())
            })
            .unwrap_or_default();
        Edit {
            slot: slot.index,
            picked: Picked { filament, vendor: saved_vendor(s, slot.index), color: slot.color },
            material,
            color_page: 0,
            more: None,
            more_page: 0,
            tag_only: false,
            tag: None,
        }
    }

    /// Opened from an empty Box slot to write a spool tag (VO UI's `TagWriteDialog`): falls back to the first
    /// database filament and first palette color (page 1) when the slot holds nothing saved.
    pub fn open_tag_write(s: &State, b: &BoxModel, slot: &Slot) -> Edit {
        let mut e = Self::open(s, b, slot);
        e.tag_only = true;
        if e.picked.filament.is_none() {
            if let Some(first) = database(s, b).and_then(|db| db.first()) {
                e.picked.filament = Some(first.id.clone());
                e.material = first.kind.clone();
            }
        }
        if e.picked.color.is_none() {
            e.picked.color = palette(s, b, slot.color).into_iter().next().or(Some(Color::WHITE));
        }
        e
    }

    fn current<'a>(&self, db: &'a [Filament]) -> Option<&'a Filament> {
        db.iter().find(|f| Some(&f.id) == self.picked.filament.as_ref())
    }

    /// The material shown: the picked filament's, else the one chosen.
    fn shown_material(&self, db: &[Filament]) -> String {
        self.current(db).map(|f| f.kind.clone()).unwrap_or_else(|| self.material.clone())
    }

    pub fn apply(&mut self, s: &State, b: &BoxModel, a: BoxAction) {
        let db = database(s, b);
        match a {
            BoxAction::Material(m) => {
                if let Some(db) = db {
                    let vendor = self.current(db).map(|f| f.vendor.clone());
                    if let Some(f) = filaments::pick_material(db, &m, vendor.as_deref()) {
                        self.picked.filament = Some(f.id.clone());
                    }
                }
                self.material = m;
                self.more = None;
            }
            BoxAction::Brand(v) => {
                match db {
                    Some(db) => {
                        if let Some(f) = filaments::pick_brand(db, &self.shown_material(db), &v) {
                            self.picked.filament = Some(f.id.clone());
                        }
                    }
                    None => self.picked.vendor = Some(v),
                }
                self.more = None;
            }
            BoxAction::Filament(id) => {
                self.picked.filament = Some(id);
                self.more = None;
            }
            BoxAction::Color(c) => self.picked.color = Some(c),
            BoxAction::ColorPage => self.color_page += 1,
            BoxAction::More(row) => {
                self.more = Some(row);
                self.more_page = 0;
            }
            BoxAction::MorePage => self.more_page += 1,
            _ => {}
        }
    }
}

/// The rows of choices: (row, label, options as (value, shown text), picked value, how many VO UI shows before More).
fn rows(s: &State, b: &BoxModel, e: &Edit) -> Vec<(Row, &'static str, Vec<(String, String)>, Option<String>, usize)> {
    match database(s, b) {
        Some(db) => {
            let material = e.shown_material(db);
            let current = e.current(db);
            let pairs = |v: Vec<String>| v.into_iter().map(|x| (x.clone(), x)).collect::<Vec<_>>();
            let mut out = vec![
                (Row::Material, "Material", pairs(filaments::materials(db)), Some(material.clone()), 8),
                (Row::Brand, "Brand", pairs(filaments::brands(db, &material)), current.map(|f| f.vendor.clone()), 6),
            ];
            let made = filaments::filaments(db, &material, current.map(|f| f.vendor.as_str()));
            if made.len() > 1 {
                let options = made.iter().map(|f| (f.id.clone(), filaments::short_name(f).to_string())).collect();
                out.push((Row::Filament, "Filament", options, current.map(|f| f.id.clone()), 8));
            }
            out
        }
        None => {
            let list = s.filament_list.as_ref();
            let fil = list.map(filaments::legacy_filaments).unwrap_or_default();
            let ven = list.map(filaments::legacy_vendors).unwrap_or_default();
            vec![
                (Row::Filament, "Filament", fil, e.picked.filament.clone(), 12),
                (Row::Brand, "Brand", ven, e.picked.vendor.clone(), 8),
            ]
        }
    }
}

fn pick(row: Row, value: String) -> BoxAction {
    match row {
        Row::Material => BoxAction::Material(value),
        Row::Brand => BoxAction::Brand(value),
        Row::Filament => BoxAction::Filament(value),
    }
}

/// The name shown beside Save: the picked filament's.
pub fn picked_name(s: &State, b: &BoxModel, e: &Edit) -> String {
    let id = e.picked.filament.as_ref();
    let name = match database(s, b) {
        Some(db) => db.iter().find(|f| Some(&f.id) == id).map(|f| f.name.clone()),
        None => id.and_then(|id| s.filament_list.as_ref()?.get(&format!("fila{id}"))?.get("filament").cloned()),
    };
    name.unwrap_or_else(|| "Choose a filament".into())
}

pub fn draw(ui: &mut Ui<Action>, s: &State, b: &BoxModel, e: &Edit) {
    let c = CONTENT;
    let Some(slot) = b.slot(e.slot) else { return };
    let enabled = !b.busy;
    let (top, bottom) = c.split_bottom(52.0, 10.0);
    let rows = rows(s, b, e);

    // Read tag, Write tag, the picked filament, and Save (or picked filament and primary Write tag on an empty slot).
    let a = model::slot_actions(b, slot);
    let mut left = bottom.x;
    let primary = if e.tag_only {
        let style = TextStyle::new(16.0, widgets::CONTROL);
        let w = (20.0 + 18.0 + 7.0 + ui.measure("Write tag", &style) + 20.0).max(160.0);
        let rect = Rect::new(bottom.right() - w, bottom.y, w, 52.0);
        let on = enabled && b.can_write_tag && e.picked.filament.is_some() && e.picked.color.is_some();
        widgets::button(
            ui,
            rect,
            ButtonKind::Primary,
            Label::new("Write tag", 16.0).icon(Icon::WriteTag, 18.0),
            BoxAction::WriteTag.into(),
            on,
        );
        rect
    } else {
        if slot.index != EXTERNAL_SLOT {
            let style = TextStyle::new(15.0, widgets::CONTROL);
            let w = 20.0 + 18.0 + 7.0 + ui.measure("Read tag", &style) + 20.0;
            widgets::button(
                ui,
                Rect::new(bottom.x, bottom.y, w, 52.0),
                ButtonKind::Plain,
                Label::new("Read tag", 15.0).icon(Icon::Nfc, 18.0),
                BoxAction::ReadTag(slot.index).into(),
                a.rfid,
            );
            left += w + 12.0;
            // Write tag writes the picked filament and color to the spool's tag, after saving them to the slot.
            if b.can_write_tag {
                let w = 20.0 + 18.0 + 7.0 + ui.measure("Write tag", &style) + 20.0;
                let on = enabled && e.picked.filament.is_some() && e.picked.color.is_some();
                widgets::button(
                    ui,
                    Rect::new(left, bottom.y, w, 52.0),
                    ButtonKind::Plain,
                    Label::new("Write tag", 15.0).icon(Icon::WriteTag, 18.0),
                    BoxAction::WriteTag.into(),
                    on,
                );
                left += w + 12.0;
            }
        }
        let save = Rect::new(bottom.right() - 140.0, bottom.y, 140.0, 52.0);
        widgets::button(
            ui,
            save,
            ButtonKind::Primary,
            Label::new("Save", 16.0),
            BoxAction::Save.into(),
            enabled && e.picked.filament.is_some(),
        );
        save
    };
    let name = picked_name(s, b, e);
    let name_style = TextStyle::new(15.0, SEMIBOLD);
    let max_w = primary.x - 12.0 - left - 34.0 - 8.0;
    let fitted = ui.fit(&name, &name_style, max_w.max(0.0));
    let w = ui.measure(&fitted, &name_style);
    let start = if e.tag_only { left } else { primary.x - 12.0 - w - 8.0 - 34.0 };
    let mid = bottom.center_y();
    widgets::spool(ui, start + 17.0, mid, 34.0, e.picked.color, true, false);
    widgets::text(ui, start + 42.0, mid - lh(15.0) / 2.0, lh(15.0), &fitted, name_style, ui.theme.ink);

    // A row opened in full.
    if let Some(row) = e.more {
        if let Some((_, label, options, value, _)) = rows.iter().find(|r| r.0 == row) {
            widgets::section_label(ui, top.x, top.y, label);
            let grid = Rect::new(top.x, top.y + lh(11.0) + 10.0, top.w, top.h - lh(11.0) - 10.0);
            let make = |v: String| -> Action { pick(row, v).into() };
            parts::chip_grid(
                ui,
                grid,
                options,
                value.as_deref(),
                e.more_page,
                make,
                BoxAction::MorePage.into(),
                BoxAction::Back.into(),
                enabled,
            );
        }
        return;
    }

    let mut y = top.y;
    for (i, (row, label, options, value, show)) in rows.iter().enumerate() {
        if i > 0 {
            y += 4.0;
        }
        widgets::section_label(ui, top.x, y, label);
        y += lh(11.0) + 10.0;
        let r = Rect::new(top.x, y, top.w, 48.0);
        let make = |v: String| -> Action { pick(*row, v).into() };
        parts::chip_row(
            ui,
            ChipRow { r, options, value: value.as_deref(), show: *show, size: 16.0, enabled },
            make,
            BoxAction::More(*row).into(),
        );
        y += 48.0 + 10.0;
    }
    y += 4.0;
    widgets::section_label(ui, top.x, y, "Color");
    y += lh(11.0) + 10.0;
    let grid = Rect::new(top.x, y, top.w, top.bottom() - y);
    swatches(ui, grid, &palette(s, b, slot.color), e, enabled);
}

/// The colors as 9 columns of 44 px swatches, as many rows as fit; when they don't all fit, the last cell turns the
/// page.
fn swatches(ui: &mut Ui<Action>, r: Rect, colors: &[Color], e: &Edit, enabled: bool) {
    const COLS: usize = 9;
    let gap = 8.0;
    let rows = (((r.h + gap) / (44.0 + gap)).floor() as usize).max(1);
    let cells = rows * COLS;
    let w = (r.w - gap * (COLS as f32 - 1.0)) / COLS as f32;
    let paged = colors.len() > cells;
    let per_page = if paged { cells - 1 } else { cells };
    let pages = colors.len().div_ceil(per_page).max(1);
    // Open on the picked color's page until the operator turns it.
    let home = e.picked.color.and_then(|c| colors.iter().position(|x| *x == c)).map_or(0, |i| i / per_page);
    let page = (home + e.color_page) % pages;
    let shown = colors.iter().skip(page * per_page).take(per_page);
    let t = ui.theme;
    let (page_bg, accent) = (t.page, t.accent);
    let cell =
        |i: usize| Rect::new(r.x + (i % COLS) as f32 * (w + gap), r.y + (i / COLS) as f32 * (44.0 + gap), w, 44.0);
    for (i, color) in shown.enumerate() {
        let cr = cell(i);
        let on = e.picked.color == Some(*color);
        if on {
            ui.push(Step::Box { r: cr.inset(-4.0), radius: 16.0, fill: accent, ring: None });
            ui.push(Step::Box { r: cr.inset(-2.0), radius: 14.0, fill: page_bg, ring: None });
        }
        let ring = (!on).then(|| Ring::inset(Color::hex_alpha(0xffffff, 0.12), 1.0));
        let fill = if enabled { *color } else { color.with_alpha(0.45) };
        ui.push(Step::Box { r: cr, radius: 12.0, fill, ring });
        if on {
            let ink = if color.luma() > 0.5 { Color::hex(0x222222) } else { Color::WHITE };
            ui.push(Step::Icon {
                icon: Icon::Check,
                x: cr.center_x() - 10.0,
                y: cr.center_y() - 10.0,
                size: 20.0,
                color: ink,
            });
        }
        if enabled {
            ui.hit(cr, BoxAction::Color(*color).into());
        }
    }
    if paged {
        let more = cell(cells - 1);
        widgets::button(
            ui,
            more,
            ButtonKind::Plain,
            Label::new("", 15.0).icon(Icon::ChevronRight, 22.0),
            BoxAction::ColorPage.into(),
            true,
        );
    }
}
