//! The Box tab (mockups `box`, `box-slot-edit`, `box-dry`, `box-drying`, approved 2026-12-06): each Box's slots and
//! the selected slot's filament and actions, setting a slot's material, brand, and color, and the Box heater's Dry and
//! Heat. Everything does what VO UI's Box card does (`components/home-deck/BoxDeck.tsx`, `components/box/*`), with its
//! commands and guards. Use QIDI Box, which every later print follows, sits in the top bar over the slots.
//!
//! The Box tab's own state (which Box, which slot, and a page over the slots) lives in [`BoxView`], part of the
//! screens' `View`; [`act`] carries out a [`BoxAction`] and returns what the app sends.

mod edit;
mod heater;
mod parts;
mod slots;
pub mod tag;

use super::{Action, Tab, View};
use crate::data::box_model::{self as model, cmd, BoxModel, DryRun};
use crate::data::commands::{self, Call};
use crate::data::filaments;
use crate::data::qbox::{self, EXTERNAL_SLOT};
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, SEMIBOLD};
use serde_json::{json, Value};

pub use edit::Edit;
pub use heater::{HeaterSetup, Mode};

/// What the Box tab shows.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct BoxView {
    /// The Box chosen in the tabs (1-based); None follows the selected slot.
    pub unit: Option<usize>,
    /// The slot the operator picked; None follows the loaded slot.
    pub selected: Option<usize>,
    pub page: Page,
}

/// The slots, or a page over them with a back button.
#[derive(Clone, Debug, PartialEq, Default)]
pub enum Page {
    #[default]
    Slots,
    Edit(Edit),
    Heater(HeaterSetup),
}

/// A row of choices on the filament page that can open in full.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Row {
    Material,
    Brand,
    Filament,
}

/// What a touch on the Box tab asks for.
#[derive(Clone, Debug, PartialEq)]
pub enum BoxAction {
    /// Open the Box tab on a slot's Box with the slot selected, or on Box 1 (Home's Loaded card and Box strip).
    Open(Option<usize>),
    Unit(usize),
    Select(usize),
    Load(usize),
    Unload(usize),
    /// Out of the Box altogether, from the toolhead or the slot.
    Eject(usize),
    Cut,
    ReadTag(usize),
    Retry,
    StopFlow,
    /// The slot's filament page.
    Edit(usize),
    /// The filament page opened from an empty Box slot only to write a spool tag.
    OpenTagWrite(usize),
    /// Box N's heater page.
    Heater(usize),
    /// Use QIDI Box on or off, for every later print.
    UseBox(bool),
    Back,
    // The filament page.
    Material(String),
    Brand(String),
    Filament(String),
    Color(Color),
    ColorPage,
    More(Row),
    MorePage,
    Save,
    /// Save, then write the picked filament and color to the spool's tag.
    WriteTag,
    /// Close the tag card (the write carries on).
    TagClose,
    /// Back to the filament page after a failed write, to try again.
    TagAgain,
    // The heater page.
    Mode(Mode),
    DryTemp(u32),
    DryHours(u32),
    HeatTo(u32),
    StartDry,
    StartHeat,
    StopDry,
    HeatOff,
}

impl From<BoxAction> for Action {
    fn from(a: BoxAction) -> Action {
        Action::Box(a)
    }
}

/// What carrying out an action needs from the app.
#[derive(Clone, Debug, PartialEq)]
pub enum Effect {
    Send(Call),
    /// Read the Box heaters' configured limits (`configfile.settings`).
    HeaterSettings,
    /// The tag write's command, whose reply ends the write.
    TagWrite(Call),
}

fn gcode(script: String) -> Effect {
    Effect::Send(Call::gcode(script))
}

/// The slot shown in the panel: the one picked when it's on the Box shown, else Valve Oil's stranded slot, the loaded
/// slot, the first with filament, or the first (BoxDeck's fallback, per Box).
pub fn selected(b: &BoxModel, v: &BoxView) -> Option<usize> {
    let unit = unit(b, v);
    let on_unit = |i: usize| i == EXTERNAL_SLOT || (i / 4 + 1 == unit);
    if let Some(s) = v.selected.filter(|s| b.slot(*s).is_some() && on_unit(*s)) {
        return Some(s);
    }
    if b.base.box_count == 0 {
        return b.slot(EXTERNAL_SLOT).map(|s| s.index);
    }
    let in_unit = |i: &usize| *i != EXTERNAL_SLOT && i / 4 + 1 == unit;
    b.stranded_slot
        .filter(in_unit)
        .or(b.base.loaded.filter(in_unit))
        .or_else(|| b.base.slots.iter().map(|s| s.index).find(|i| in_unit(i) && b.slot(*i).is_some_and(|s| s.present)))
        .or_else(|| b.base.slots.iter().map(|s| s.index).find(in_unit))
}

/// The Box shown: the one chosen, else the selected or loaded slot's, else Box 1.
pub fn unit(b: &BoxModel, v: &BoxView) -> usize {
    let count = b.base.box_count.max(1);
    let of = |i: usize| (i != EXTERNAL_SLOT).then_some(i / 4 + 1);
    v.unit.or_else(|| v.selected.and_then(of)).or_else(|| b.base.loaded.and_then(of)).unwrap_or(1).clamp(1, count)
}

/// Draws the Box tab.
pub fn draw(ui: &mut Ui<Action>, s: &State, v: &BoxView) {
    let b = model::derive(s);
    match &v.page {
        Page::Edit(e) if b.slot(e.slot).is_some() => {
            edit::draw(ui, s, &b, e);
            if let Some(run) = &e.tag {
                tag::draw(ui, &s.printer, run, !b.busy && b.can_write_tag);
            }
        }
        Page::Heater(h) if b.climate(h.number).is_some_and(|c| c.heater.is_some()) => heater::draw(ui, s, &b, h),
        _ => slots::draw(ui, s, &b, v),
    }
}

/// The top bar's title and back button over a page, or None on the slots.
pub fn title(v: &BoxView) -> Option<String> {
    match &v.page {
        Page::Slots => None,
        Page::Edit(e) if e.tag_only => {
            Some(format!("Write tag · Box {} · {}", e.slot / 4 + 1, crate::data::qbox::slot_label(e.slot)))
        }
        Page::Edit(e) if e.slot == EXTERNAL_SLOT => Some("External spool filament".into()),
        Page::Edit(e) => Some(format!("Box {} · {} filament", e.slot / 4 + 1, crate::data::qbox::slot_label(e.slot))),
        Page::Heater(h) => Some(format!("Box {} heater", h.number)),
    }
}

const SWITCH_LABEL: &str = "Use QIDI Box";
const SWITCH_STYLE: TextStyle = TextStyle::new(15.0, SEMIBOLD);

/// Use QIDI Box in the top bar, (on, changeable), shown with a Box attached. It can't be changed while Klipper isn't
/// ready or a print is running or paused, as VO UI's Box card.
pub fn use_box_switch(s: &State) -> Option<(bool, bool)> {
    let p = &s.printer;
    if qbox::derive(p, None).box_count == 0 {
        return None;
    }
    let ready = s.connected && p.klippy == crate::data::printer::Klippy::Ready;
    let printing = matches!(p.text("print_stats", "state"), "printing" | "paused");
    Some((qbox::box_enabled(p), ready && !printing))
}

/// How wide Use QIDI Box is in the top bar.
pub fn switch_width(ui: &Ui<Action>) -> f32 {
    ui.measure(SWITCH_LABEL, &SWITCH_STYLE) + 10.0 + toggle::WIDTH
}

/// Draws Use QIDI Box in the top bar, ending at `right` and centred on `mid`; the label and the switch are one target.
pub fn draw_switch(ui: &mut Ui<Action>, right: f32, mid: f32, on: bool, enabled: bool) {
    let w = switch_width(ui);
    let x = right - w;
    let ink = if enabled { ui.theme.ink } else { ui.theme.ink_3 };
    widgets::text(ui, x, mid - lh(15.0) / 2.0, lh(15.0), SWITCH_LABEL, SWITCH_STYLE, ink);
    let target = Rect::new(x - 8.0, mid - 22.0, w + 16.0, 44.0);
    let tx = right - toggle::WIDTH;
    toggle::toggle(ui, tx, mid - toggle::HEIGHT / 2.0, on, target, BoxAction::UseBox(!on).into(), enabled);
}

/// What opening the Box tab needs: the heaters' limits, once Klipper has said what they are.
pub fn on_show(s: &State) -> Vec<Effect> {
    let has_heater = s.printer.objects.iter().any(|o| o.starts_with("heater_generic heater_box"));
    let known = s.printer.settings.keys().any(|k| k.starts_with("heater_generic heater_box"));
    if has_heater && !known {
        vec![Effect::HeaterSettings]
    } else {
        Vec::new()
    }
}

/// Keeps the Box heaters' sections of `configfile.settings`.
pub fn take_settings(s: &mut State, result: &Value) {
    if let Some(settings) = result["status"]["configfile"]["settings"].as_object() {
        for (k, v) in settings {
            if k.starts_with("heater_generic heater_box") {
                s.printer.settings.insert(k.clone(), v.clone());
            }
        }
    }
}

/// Carries out a Box action: changes what's shown and returns what to send, as VO UI sends it.
pub fn act(view: &mut View, s: &mut State, a: BoxAction) -> Vec<Effect> {
    let b = model::derive(s);
    let v = &mut view.qbox;
    let slot_of = |i: usize| b.slot(i).cloned();
    match a {
        BoxAction::Open(slot) => {
            view.tab = Tab::Box;
            view.dialog = None;
            v.page = Page::Slots;
            // On the slot's Box, or Box 1, the one Home's strip shows.
            v.selected = slot.or(v.selected);
            v.unit = Some(slot.filter(|i| *i != EXTERNAL_SLOT).map_or(1, |i| i / 4 + 1));
            return on_show(s);
        }
        BoxAction::Unit(n) => {
            v.unit = Some(n);
            v.selected = None;
        }
        BoxAction::Select(i) => v.selected = Some(i),
        BoxAction::UseBox(on) => {
            if matches!(use_box_switch(s), Some((_, true))) {
                return vec![Effect::Send(commands::use_box(on))];
            }
        }
        BoxAction::Load(i) => {
            if slot_of(i).is_some_and(|sl| model::slot_actions(&b, &sl).load) {
                return vec![gcode(cmd::load(&b, i))];
            }
        }
        BoxAction::Unload(i) => {
            if slot_of(i).is_some_and(|sl| model::slot_actions(&b, &sl).unload) {
                return vec![gcode(cmd::unload(&b, i))];
            }
        }
        BoxAction::Eject(i) => {
            if slot_of(i).is_some_and(|sl| model::slot_actions(&b, &sl).eject) {
                return vec![gcode(cmd::eject(&b, i))];
            }
        }
        BoxAction::Cut => {
            if b.can_cut && !b.mapping_locked {
                return vec![gcode(cmd::cut())];
            }
        }
        BoxAction::ReadTag(i) => {
            if slot_of(i).is_some_and(|sl| model::slot_actions(&b, &sl).rfid) {
                // From the filament page, reading the tag closes it, as VO UI's dialog does.
                v.page = Page::Slots;
                return vec![gcode(cmd::rfid(&b, i))];
            }
        }
        BoxAction::Retry if b.ready => return vec![gcode(cmd::retry())],
        BoxAction::StopFlow if b.ready => return vec![gcode(cmd::stop())],
        BoxAction::Retry | BoxAction::StopFlow => {}
        BoxAction::Edit(i) => {
            if let Some(sl) = slot_of(i).filter(|sl| model::slot_actions(&b, sl).edit) {
                v.selected = Some(i);
                v.page = Page::Edit(Edit::open(s, &b, &sl));
            }
        }
        BoxAction::OpenTagWrite(i) => {
            if let Some(sl) = slot_of(i).filter(|sl| !sl.present && model::slot_actions(&b, sl).write_tag) {
                v.selected = Some(i);
                v.page = Page::Edit(Edit::open_tag_write(s, &b, &sl));
            }
        }
        BoxAction::Heater(n) => {
            if b.ready && b.climate(n).is_some_and(|c| c.heater.is_some()) {
                v.page = Page::Heater(HeaterSetup::open(s, &b, n));
                return on_show(s);
            }
        }
        BoxAction::WriteTag => {
            let Page::Edit(e) = &mut v.page else { return Vec::new() };
            let Some(sl) = slot_of(e.slot) else { return Vec::new() };
            let (Some(filament), Some(color)) = (e.picked.filament.clone(), e.picked.color) else { return Vec::new() };
            if b.busy || !b.can_write_tag || e.tag.as_ref().is_some_and(|r| r.phase == tag::Phase::Running) {
                return Vec::new();
            }
            let colors = s.filament_list.as_ref().map(filaments::legacy_colors).unwrap_or_default();
            let saved_vendor = edit::saved_vendor(s, e.slot);
            let save = filaments::save_script(&sl, &e.picked, true, saved_vendor.as_deref(), &colors);
            let name = edit::picked_name(s, &b, e);
            e.tag = Some(tag::TagRun {
                slot: e.slot,
                after: tag::job(&s.printer).map_or(0, |j| j.run),
                filament: name,
                color,
                turns: tag::turns(&s.printer, e.slot),
                phase: tag::Phase::Running,
            });
            let write = Call::gcode(cmd::write_tag(e.slot, &filament, &[color]));
            return save.map(gcode).into_iter().chain([Effect::TagWrite(write)]).collect();
        }
        BoxAction::TagClose => {
            if matches!(&v.page, Page::Edit(e) if e.tag.is_some()) {
                v.page = Page::Slots;
            }
        }
        BoxAction::TagAgain => {
            if let Page::Edit(e) = &mut v.page {
                if e.tag.as_ref().is_some_and(|r| r.phase != tag::Phase::Running) {
                    e.tag = None;
                }
            }
        }
        BoxAction::Back => match &mut v.page {
            Page::Edit(e) if e.more.is_some() => e.more = None,
            _ => v.page = Page::Slots,
        },
        BoxAction::Save => {
            if let Page::Edit(e) = &v.page {
                let Some(sl) = slot_of(e.slot) else { return Vec::new() };
                if b.busy || e.tag_only || e.picked.filament.is_none() {
                    return Vec::new();
                }
                let database = b.has_controller && s.filament_db.is_some();
                let saved_vendor = edit::saved_vendor(s, e.slot);
                let colors = s.filament_list.as_ref().map(filaments::legacy_colors).unwrap_or_default();
                let script = filaments::save_script(&sl, &e.picked, database, saved_vendor.as_deref(), &colors);
                v.page = Page::Slots;
                return script.map(gcode).into_iter().collect();
            }
        }
        a @ (BoxAction::Material(_)
        | BoxAction::Brand(_)
        | BoxAction::Filament(_)
        | BoxAction::Color(_)
        | BoxAction::ColorPage
        | BoxAction::More(_)
        | BoxAction::MorePage) => {
            if let Page::Edit(e) = &mut v.page {
                if !b.busy {
                    e.apply(s, &b, a);
                }
            }
        }
        a @ (BoxAction::Mode(_) | BoxAction::DryTemp(_) | BoxAction::DryHours(_) | BoxAction::HeatTo(_)) => {
            if let Page::Heater(h) = &mut v.page {
                h.apply(&b, a);
            }
        }
        BoxAction::StartDry => {
            if let Page::Heater(h) = &v.page {
                let n = h.number;
                if !b.ready || !b.can_dry || model::dry_blocker(&b, n).is_some() || h.dry_temp <= 0.0 {
                    return Vec::new();
                }
                let (temp, hours) = (h.dry_temp, h.dry_hours);
                // The record first, then the command, as VO UI's startDryRun; then back to the slots, as its dialog
                // closes.
                s.box_dry.insert(n, DryRun { start: s.now, hours, temp });
                v.page = Page::Slots;
                return vec![Effect::Send(post_dry_runs(s)), gcode(cmd::dry(n, temp, hours))];
            }
        }
        BoxAction::StartHeat => {
            if let Page::Heater(h) = &v.page {
                let c = b.climate(h.number);
                let Some(heater) = c.and_then(|c| c.heater.clone()) else { return Vec::new() };
                let max = heater::heat_max(s, &b, h.number);
                if !b.ready || max <= 0.0 || h.heat_to <= 0.0 || h.heat_to > max {
                    return Vec::new();
                }
                let to = h.heat_to;
                v.page = Page::Slots;
                return vec![gcode(cmd::heater(&heater, to))];
            }
        }
        BoxAction::StopDry => {
            if let Page::Heater(h) = &v.page {
                if !b.ready {
                    return Vec::new();
                }
                let n = h.number;
                s.box_dry.remove(&n);
                let record = if s.box_dry.is_empty() {
                    Call {
                        method: "server.database.delete_item",
                        params: json!({"namespace": "valve_oil_ui", "key": "box_dry"}),
                    }
                } else {
                    post_dry_runs(s)
                };
                return vec![Effect::Send(record), gcode(cmd::stop_dry(n))];
            }
        }
        BoxAction::HeatOff => {
            if let Page::Heater(h) = &v.page {
                if let (true, Some(heater)) = (b.ready, b.climate(h.number).and_then(|c| c.heater.clone())) {
                    return vec![gcode(cmd::heater(&heater, 0.0))];
                }
            }
        }
    }
    Vec::new()
}

fn post_dry_runs(s: &State) -> Call {
    Call {
        method: "server.database.post_item",
        params: json!({"namespace": "valve_oil_ui", "key": "box_dry", "value": model::dry_runs_value(&s.box_dry)}),
    }
}

/// Picks the filament page's choices from a fixture: `{"page": "edit", "slot": 1, "color": "#rrggbb"}` or
/// `{"page": "heater", "box": 1, "mode": "dry", "temp": 55, "hours": 8}`.
pub fn view_from_json(v: &Value, s: &State) -> BoxView {
    let mut view = BoxView {
        unit: v["unit"].as_u64().map(|n| n as usize),
        selected: v["selected"].as_u64().map(|n| n as usize),
        page: Page::Slots,
    };
    let b = model::derive(s);
    match v["page"].as_str() {
        Some("edit") => {
            let i = v["slot"].as_u64().unwrap_or(0) as usize;
            if let Some(sl) = b.slot(i).cloned() {
                let mut e = if v["tag_only"].as_bool().unwrap_or(false) {
                    Edit::open_tag_write(s, &b, &sl)
                } else {
                    Edit::open(s, &b, &sl)
                };
                if let Some(c) = v["color"].as_str().and_then(Color::parse) {
                    e.picked.color = Some(c);
                }
                let name = edit::picked_name(s, &b, &e);
                let color = e.picked.color.unwrap_or(Color::WHITE);
                e.tag = tag::from_fixture(&v["tag"], i, name, color);
                view.page = Page::Edit(e);
            }
        }
        Some("heater") => {
            let n = v["box"].as_u64().unwrap_or(1) as usize;
            let mut h = HeaterSetup::open(s, &b, n);
            if v["mode"].as_str() == Some("heat") {
                h.mode = Mode::Heat;
            }
            if let Some(t) = v["temp"].as_f64() {
                h.dry_temp = t;
            }
            if let Some(hours) = v["hours"].as_f64() {
                h.dry_hours = hours;
            }
            view.page = Page::Heater(h);
        }
        _ => {}
    }
    view
}

#[cfg(test)]
mod tests;
