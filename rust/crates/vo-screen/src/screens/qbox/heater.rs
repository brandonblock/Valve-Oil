//! A Box's heater (mockups `box-dry` and `box-drying`), as VO UI's heater dialog runs it. Dry is QIDI's timed drying
//! (`BOX_START_DRYING`), for between prints with every slot empty; Heat holds a temperature until it's turned off, up
//! to the lowest Box limit among the Box's filaments. While the heater runs, the page is that run and the one way to
//! stop it.

use super::BoxAction;
use crate::data::box_model::{self as model, dry_left, gnum, humidity_level, BoxModel, Humidity};
use crate::data::format;
use crate::data::qbox::Climate;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::segments::{self, Segment};
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, REGULAR};

const TEMPS: [u32; 6] = [40, 45, 50, 55, 60, 65];
const DRY_HOURS: [u32; 4] = [4, 8, 12, 24];
/// QIDI's filament list dries every filament at 45 °C for 12 hours.
const DRY_TEMP: f64 = 45.0;
const DRY_TIME: f64 = 12.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Dry,
    Heat,
}

/// The heater page's choices.
#[derive(Clone, Debug, PartialEq)]
pub struct HeaterSetup {
    pub number: usize,
    pub mode: Mode,
    pub dry_temp: f64,
    pub dry_hours: f64,
    pub heat_to: f64,
}

fn config_max(s: &State, b: &BoxModel, number: usize) -> f64 {
    model::heater_config_max(&s.printer, b.climate(number).and_then(|c| c.heater.as_deref()))
}

/// The highest Heat target: the Box's filaments' lowest limit, capped by the heater's configuration.
pub fn heat_max(s: &State, b: &BoxModel, number: usize) -> f64 {
    model::heater_max(b, number, config_max(s, b, number))
}

impl HeaterSetup {
    /// As VO UI's dialog opens: Dry when the firmware has it and no print runs; Heat at the current target or 45 °C.
    pub fn open(s: &State, b: &BoxModel, number: usize) -> HeaterSetup {
        let c = b.climate(number);
        let max = heat_max(s, b, number);
        let heating = c.and_then(|c| c.target.filter(|t| *t > 0.0 && !c.drying));
        HeaterSetup {
            number,
            mode: if b.can_dry && !b.in_print() { Mode::Dry } else { Mode::Heat },
            dry_temp: DRY_TEMP.min(config_max(s, b, number)),
            dry_hours: DRY_TIME,
            heat_to: heating.unwrap_or(max.min(45.0)),
        }
    }

    pub fn apply(&mut self, b: &BoxModel, a: BoxAction) {
        match a {
            BoxAction::Mode(Mode::Dry) if b.can_dry && !b.in_print() => self.mode = Mode::Dry,
            BoxAction::Mode(Mode::Heat) => self.mode = Mode::Heat,
            BoxAction::DryTemp(t) => self.dry_temp = t as f64,
            BoxAction::DryHours(h) => self.dry_hours = h as f64,
            BoxAction::HeatTo(t) => self.heat_to = t as f64,
            _ => {}
        }
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State, b: &BoxModel, h: &HeaterSetup) {
    let Some(c) = b.climate(h.number) else { return };
    if c.drying {
        drying(ui, s, b, h, c);
    } else if c.target.is_some_and(|t| t > 0.0) {
        heating(ui, s, b, h, c);
    } else {
        setup(ui, s, b, h, c);
    }
}

/// A row of temperature chips up to `max`, the chosen one marked.
fn temps(ui: &mut Ui<Action>, r: Rect, chosen: f64, max: f64, make: impl Fn(u32) -> BoxAction, enabled: bool) {
    let shown: Vec<u32> = TEMPS.iter().copied().filter(|t| *t as f64 <= max).collect();
    chips(ui, r, shown.iter().map(|t| (format!("{t}°"), *t as f64 == chosen, make(*t).into())).collect(), enabled);
}

fn chips(ui: &mut Ui<Action>, r: Rect, list: Vec<(String, bool, Action)>, enabled: bool) {
    let n = list.len().max(1) as f32;
    let w = (r.w - 8.0 * (n - 1.0)) / n;
    for (k, (text, on, action)) in list.into_iter().enumerate() {
        let kind = if on { ButtonKind::On } else { ButtonKind::Plain };
        widgets::button(
            ui,
            Rect::new(r.x + k as f32 * (w + 8.0), r.y, w, r.h),
            kind,
            Label::new(&text, 16.0),
            action,
            enabled,
        );
    }
}

/// VO UI's `.hd-warn`: an orange-tinted note with a warning sign. Returns its height.
fn warn(ui: &mut Ui<Action>, x: f32, y: f32, w: f32, text: &str, max_lines: usize) -> f32 {
    let t = ui.theme;
    let style = TextStyle::new(13.0, REGULAR);
    let line = 13.0 * 1.4;
    let lines = widgets::wrap(ui, text, &style, w - 24.0 - 15.0 - 8.0, max_lines);
    let h = 18.0 + line * lines.len() as f32;
    ui.push(Step::Box { r: Rect::new(x, y, w, h), radius: 10.0, fill: t.warn.with_alpha(0.12), ring: None });
    ui.push(Step::Icon { icon: Icon::TriangleAlert, x: x + 12.0, y: y + 9.0 + 1.0, size: 15.0, color: t.warn });
    let ink = t.ink;
    for (i, l) in lines.iter().enumerate() {
        widgets::text(ui, x + 12.0 + 15.0 + 8.0, y + 9.0 + i as f32 * line, line, l, style, ink);
    }
    h
}

fn humidity_color(ui: &Ui<Action>, h: Option<f64>) -> Color {
    let t = ui.theme;
    match h.map(humidity_level) {
        Some(Humidity::Normal) => t.info,
        Some(Humidity::SlightlyHigh) => t.warn,
        Some(Humidity::High) => t.bad,
        None => t.ink_3,
    }
}

/// Dry or Heat while the heater is off: the choices at the left, the Box now at the right.
fn setup(ui: &mut Ui<Action>, s: &State, b: &BoxModel, h: &HeaterSetup, c: &Climate) {
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    let (left, right) = CONTENT.split_right(220.0, 12.0);
    widgets::card(ui, left);
    widgets::card(ui, right);
    let inner = left.inset(16.0);
    let cfg = config_max(s, b, h.number);
    let max = heat_max(s, b, h.number);
    let blocked = model::dry_blocker(b, h.number);
    let mode = if b.can_dry { h.mode } else { Mode::Heat };
    let mut y = inner.y;
    if b.can_dry {
        let dry = mode == Mode::Dry;
        let options = vec![
            Segment {
                label: Label::new("Dry", 16.0),
                on: dry,
                action: BoxAction::Mode(Mode::Dry).into(),
                enabled: !b.in_print(),
            },
            Segment {
                label: Label::new("Heat", 16.0),
                on: !dry,
                action: BoxAction::Mode(Mode::Heat).into(),
                enabled: true,
            },
        ];
        segments::segments(ui, inner.x, y, 44.0, 20.0, options);
        y += 50.0 + 12.0;
    }
    let start = Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0);
    match mode {
        Mode::Dry => {
            widgets::section_label(ui, inner.x, y, "Temperature");
            y += lh(11.0) + 12.0;
            temps(ui, Rect::new(inner.x, y, inner.w, 48.0), h.dry_temp, cfg, BoxAction::DryTemp, true);
            y += 48.0 + 12.0;
            widgets::section_label(ui, inner.x, y, "Time");
            y += lh(11.0) + 12.0;
            let list = DRY_HOURS
                .iter()
                .map(|hr| (format!("{hr} h"), *hr as f64 == h.dry_hours, BoxAction::DryHours(*hr).into()))
                .collect();
            chips(ui, Rect::new(inner.x, y, inner.w, 48.0), list, true);
            let text = format!("Dry {} h at {} °C", gnum(h.dry_hours), gnum(h.dry_temp));
            let ok = b.ready && blocked.is_none() && h.dry_temp > 0.0;
            widgets::button(
                ui,
                start,
                ButtonKind::Primary,
                Label::new(&text, 17.0).icon(Icon::Flame, 20.0),
                BoxAction::StartDry.into(),
                ok,
            );
        }
        Mode::Heat if max <= 0.0 => {
            let limiters = model::heat_limiters(b, h.number);
            let mut types: Vec<String> = Vec::new();
            for sl in &limiters {
                let name = sl.kind.clone().or(sl.name.clone()).unwrap_or_else(|| "filament".into());
                if !types.contains(&name) {
                    types.push(name);
                }
            }
            let where_ = model::list_and(&limiters.iter().map(|sl| sl.label.clone()).collect::<Vec<_>>());
            let mut text = format!(
                "QIDI's filament settings give {} a Box heating limit of 0 °C, so Heat stays off while it's in {where_}.",
                model::list_and(&types)
            );
            if b.can_dry {
                text += if b.in_print() { " To dry it, use Dry after the print." } else { " To dry it, use Dry." };
            }
            warn(ui, inner.x, y, inner.w, &text, 4);
        }
        Mode::Heat => {
            widgets::section_label(ui, inner.x, y, "Temperature");
            y += lh(11.0) + 12.0;
            temps(ui, Rect::new(inner.x, y, inner.w, 48.0), h.heat_to, max, BoxAction::HeatTo, true);
            y += 48.0 + 12.0;
            let limiters = model::heat_limiters(b, h.number);
            if !limiters.is_empty() && max < cfg {
                let mut types: Vec<String> = Vec::new();
                for sl in &limiters {
                    let name = sl.kind.clone().or(sl.name.clone()).unwrap_or_else(|| "filament".into());
                    if !types.contains(&name) {
                        types.push(name);
                    }
                }
                let where_ = model::list_and(&limiters.iter().map(|sl| sl.label.clone()).collect::<Vec<_>>());
                let note = format!("Up to {} °C, QIDI's limit for {} in {where_}.", gnum(max), model::list_and(&types));
                let st = TextStyle::new(14.0, REGULAR);
                for l in widgets::wrap(ui, &note, &st, inner.w, 2) {
                    widgets::text(ui, inner.x, y, lh(14.0), &l, st, ink_3);
                    y += lh(14.0);
                }
            }
            let text = format!("Heat to {} °C", gnum(h.heat_to));
            let ok = b.ready && h.heat_to > 0.0 && h.heat_to <= max;
            widgets::button(
                ui,
                start,
                ButtonKind::Primary,
                Label::new(&text, 17.0).icon(Icon::Flame, 20.0),
                BoxAction::StartHeat.into(),
                ok,
            );
        }
    }

    // The Box now.
    let inner = right.inset(16.0);
    let mut y = inner.y;
    widgets::section_label(ui, inner.x, y, &format!("Box {} now", h.number));
    y += lh(11.0) + 12.0;
    let temp = c.temperature.map_or("—".to_string(), |v| format!("{v:.0}°"));
    widgets::text(ui, inner.x, y, 34.0, &temp, TextStyle::new(34.0, BOLD), ink);
    y += 34.0 + 12.0;
    let hum = c.humidity.map_or("—".to_string(), |v| format!("{v:.0}%"));
    let hc = humidity_color(ui, c.humidity);
    ui.push(Step::Icon { icon: Icon::Droplets, x: inner.x, y: y + (lh(18.0) - 18.0) / 2.0, size: 18.0, color: hc });
    widgets::text(ui, inner.x + 18.0 + 6.0, y, lh(18.0), &hum, TextStyle::new(18.0, BOLD), ink);
    y += lh(18.0) + 12.0;
    let foot = if b.can_dry { "Drying is for between prints. Heat keeps the Box warm during one." } else { "" };
    let foot_st = TextStyle::new(13.0, REGULAR);
    let foot_lines = widgets::wrap(ui, foot, &foot_st, inner.w, 4);
    let foot_top = inner.bottom() - foot_lines.len() as f32 * lh(13.0);
    match (mode, &blocked) {
        (Mode::Dry, Some(why)) => {
            let lines = (((foot_top - 8.0 - y - 18.0) / (13.0 * 1.4)).floor() as usize).max(1);
            warn(ui, inner.x, y, inner.w, why, lines);
        }
        _ => {
            let text = match mode {
                Mode::Dry if b.dry_rolls => "The spools turn every 5 minutes while drying.",
                Mode::Dry => "The spools stay still.",
                Mode::Heat => "Holds until you turn it off.",
            };
            let st = TextStyle::new(14.0, REGULAR);
            for l in widgets::wrap(ui, text, &st, inner.w, 4) {
                widgets::text(ui, inner.x, y, lh(14.0), &l, st, ink_2);
                y += lh(14.0);
            }
        }
    }
    let mut fy = foot_top;
    for l in foot_lines {
        widgets::text(ui, inner.x, fy, lh(13.0), &l, foot_st, ink_3);
        fy += lh(13.0);
    }
}

/// The run's headline and a short line beside it on one baseline.
fn headline(ui: &mut Ui<Action>, x: f32, y: f32, title: &str, aside: &str) {
    let t = ui.theme;
    let (ink, ink_2) = (t.ink, t.ink_2);
    let base = baseline(y, lh(22.0), 22.0);
    widgets::text_runs(
        ui,
        x,
        base,
        &[(title, TextStyle::new(22.0, BOLD), ink, 0.0), (aside, TextStyle::new(15.0, REGULAR), ink_2, 12.0)],
    );
}

/// The three readings in inset tiles.
fn readings(ui: &mut Ui<Action>, r: Rect, tiles: [(&str, String); 3]) {
    let t = ui.theme;
    let (inset, ink) = (t.inset, t.ink);
    let w = (r.w - 24.0) / 3.0;
    for (k, (label, value)) in tiles.iter().enumerate() {
        let tr = Rect::new(r.x + k as f32 * (w + 12.0), r.y, w, r.h);
        widgets::rounded(ui, tr, 12.0, inset);
        widgets::section_label(ui, tr.x + 12.0, tr.y + 12.0, label);
        widgets::text_fit(
            ui,
            tr.x + 12.0,
            tr.y + 12.0 + lh(11.0),
            lh(30.0),
            value,
            TextStyle::new(30.0, BOLD),
            ink,
            tr.w - 24.0,
        );
    }
}

/// How far the Box has come from room temperature to its target; full within a degree.
fn warmed(c: &Climate) -> f32 {
    let target = c.target.unwrap_or(0.0);
    let now = c.temperature.unwrap_or(0.0);
    if target - now <= 1.0 {
        1.0
    } else {
        ((now - 25.0) / (target - 25.0).max(1.0)).clamp(0.0, 1.0) as f32
    }
}

fn temp_of(c: &Climate) -> String {
    let target = gnum(c.target.unwrap_or(0.0));
    match c.temperature {
        Some(now) if c.target.unwrap_or(0.0) - now <= 1.0 => format!("At {target} °C"),
        Some(now) => format!("{now:.0} of {target} °C"),
        None => format!("— of {target} °C"),
    }
}

/// QIDI's timed drying running: the Box, humidity, time left, the bar, when it ends, and Stop drying.
fn drying(ui: &mut Ui<Action>, s: &State, b: &BoxModel, h: &HeaterSetup, c: &Climate) {
    let t = ui.theme;
    let ink_2 = t.ink_2;
    widgets::card(ui, CONTENT);
    let inner = CONTENT.inset(20.0);
    let mut y = inner.y;
    let target = gnum(c.target.unwrap_or(0.0));
    let aside = if b.dry_rolls { "The spools turn every 5 minutes" } else { "The spools stay still" };
    headline(ui, inner.x, y, &format!("Drying at {target} °C"), aside);
    y += lh(22.0) + 16.0;
    let timer = dry_left(s.box_dry.get(&h.number), Some(c), s.now);
    let temp = c.temperature.map_or("—".to_string(), |v| format!("{v:.0}°"));
    let hum = c.humidity.map_or("—".to_string(), |v| format!("{v:.0}%"));
    let third = match timer {
        Some((left, _)) if left > 0.0 => ("Left", format::duration(left)),
        Some(_) => ("Left", "Ending".to_string()),
        None => ("Target", format!("{target}°")),
    };
    let tile_h = 12.0 + lh(11.0) + lh(30.0) + 12.0;
    readings(ui, Rect::new(inner.x, y, inner.w, tile_h), [("Box", temp), ("Humidity", hum), third]);
    y += tile_h + 16.0;
    let (fraction, caption) = match timer {
        Some((left, hours)) => {
            let total = hours * 3600.0;
            let mut words = Vec::new();
            words.push(if left > 0.0 { format!("Ends at {}", format::clock(s.now + left)) } else { "Ending".into() });
            if c.target.unwrap_or(0.0) - c.temperature.unwrap_or(0.0) > 1.0 {
                words.push(temp_of(c));
            }
            ((1.0 - left / total).clamp(0.0, 1.0) as f32, words.join(" · "))
        }
        None => (warmed(c), temp_of(c)),
    };
    widgets::bar(ui, Rect::new(inner.x, y, inner.w, 12.0), fraction);
    y += 12.0 + 16.0;
    widgets::text(ui, inner.x, y, lh(15.0), &caption, TextStyle::new(15.0, REGULAR), ink_2);
    let stop = Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0);
    widgets::button(ui, stop, ButtonKind::Danger, Label::new("Stop drying", 17.0), BoxAction::StopDry.into(), b.ready);
}

/// Heat holding a temperature: the readings, how close it is, other temperatures to change to, and Turn off.
fn heating(ui: &mut Ui<Action>, s: &State, b: &BoxModel, h: &HeaterSetup, c: &Climate) {
    widgets::card(ui, CONTENT);
    let inner = CONTENT.inset(20.0);
    let mut y = inner.y;
    let target = c.target.unwrap_or(0.0);
    headline(ui, inner.x, y, &format!("Heating to {} °C", gnum(target)), "Holds until you turn it off.");
    y += lh(22.0) + 16.0;
    let temp = c.temperature.map_or("—".to_string(), |v| format!("{v:.0}°"));
    let hum = c.humidity.map_or("—".to_string(), |v| format!("{v:.0}%"));
    let tile_h = 12.0 + lh(11.0) + lh(30.0) + 12.0;
    readings(
        ui,
        Rect::new(inner.x, y, inner.w, tile_h),
        [("Box", temp), ("Humidity", hum), ("Target", format!("{}°", gnum(target)))],
    );
    y += tile_h + 16.0;
    widgets::bar(ui, Rect::new(inner.x, y, inner.w, 12.0), warmed(c));
    y += 12.0 + 16.0;
    let max = heat_max(s, b, h.number);
    let (off, change) =
        Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0).split_left((inner.w - 12.0) / 2.0, 12.0);
    if max > 0.0 {
        widgets::section_label(ui, inner.x, y, "Change to");
        y += lh(11.0) + 12.0;
        temps(ui, Rect::new(inner.x, y, inner.w, 48.0), h.heat_to, max, BoxAction::HeatTo, true);
    }
    widgets::button(ui, off, ButtonKind::Danger, Label::new("Turn off", 17.0), BoxAction::HeatOff.into(), b.ready);
    if max > 0.0 && h.heat_to != target {
        let text = format!("Heat to {} °C", gnum(h.heat_to));
        widgets::button(
            ui,
            change,
            ButtonKind::Primary,
            Label::new(&text, 17.0).icon(Icon::Flame, 20.0),
            BoxAction::StartHeat.into(),
            b.ready,
        );
    }
}
