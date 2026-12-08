//! Preheat (mockup `preheat`), opened from Home's Preheat tile: VO UI's temperature presets on the left, each filling
//! in the targets on the right, and − and + to change them before Heat sends them, so a custom preheat is a preset
//! changed first. A preset Heat sends unchanged sends what applying it in VO UI sends. Cool down turns the heaters
//! off, as Control's does.

use super::control as screen;
use super::frame::CONTENT;
use super::Action;
use crate::data::commands::Call;
use crate::data::control::{self, Fan, Preset, AUX_FAN};
use crate::data::heaters::{self, TARGET_STEP};
use crate::data::printer::Printer;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};

/// The auxiliary fan's object, whose speed a preset can set.
const AUX_OBJECT: &str = "fan_generic auxiliary_cooling_fan";
/// The auxiliary fan's − and + step, in percent.
const AUX_STEP: f64 = 10.0;
/// The most presets the column has room for.
const MAX_PRESETS: usize = 5;
const GAP: f32 = 12.0;
const COLUMN: f32 = 236.0;

/// The page's choices: the preset picked, and each target (heaters in °C, the auxiliary fan in percent).
#[derive(Clone, Debug, PartialEq)]
pub struct Preheat {
    pub preset: Option<usize>,
    pub values: Vec<(String, f64)>,
}

/// What a touch on Preheat asks for.
#[derive(Clone, Debug, PartialEq)]
pub enum Act {
    Open,
    Back,
    Preset(usize),
    /// − (false) or + (true) on a target.
    Step(String, bool),
    Heat,
    CoolDown,
}

fn ui_act(a: Act) -> Action {
    Action::Preheat(a)
}

/// The targets the page sets: Control's heaters, then the auxiliary fan when the printer has it.
fn objects(p: &Printer) -> Vec<String> {
    let mut out: Vec<String> = screen::heaters(p).into_iter().map(|h| h.object).collect();
    if p.has(AUX_OBJECT) {
        out.push(AUX_OBJECT.to_string());
    }
    out
}

/// A preset's value for an object: a heater's target or the auxiliary fan's speed when the preset sets it, else off.
fn preset_value(preset: &Preset, object: &str) -> f64 {
    let short = object.rsplit(' ').next().unwrap_or(object);
    let (kind, key) = if object == AUX_OBJECT { ("fan_speed", AUX_FAN) } else { ("heater", short) };
    preset
        .values
        .iter()
        .find(|v| v.active && v.kind == kind && (v.name == object || v.name.rsplit(' ').next() == Some(key)))
        .map_or(0.0, |v| v.value)
}

fn values_of(p: &Printer, preset: &Preset) -> Vec<(String, f64)> {
    objects(p).into_iter().map(|o| (o.clone(), preset_value(preset, &o))).collect()
}

impl Preheat {
    /// The page as it opens: the first preset picked, or Klipper's targets when there are no presets.
    pub fn open(s: &State) -> Preheat {
        match s.presets.first() {
            Some(first) => Preheat { preset: Some(0), values: values_of(&s.printer, first) },
            None => Preheat {
                preset: None,
                values: objects(&s.printer)
                    .into_iter()
                    .map(|o| {
                        let v = if o == AUX_OBJECT {
                            control::fan_percent(&s.printer, &o)
                        } else {
                            s.printer.num(&o, "target").unwrap_or(0.0)
                        };
                        (o, v)
                    })
                    .collect(),
            },
        }
    }

    fn value(&self, object: &str) -> f64 {
        self.values.iter().find(|(o, _)| o == object).map_or(0.0, |(_, v)| *v)
    }

    /// What Heat sends: the preset as VO UI applies it when nothing was changed, else each target.
    pub fn script(&self, s: &State) -> String {
        if let Some(preset) = self.preset.and_then(|i| s.presets.get(i)) {
            if values_of(&s.printer, preset) == self.values {
                return preset.gcode();
            }
        }
        self.values
            .iter()
            .map(|(o, v)| {
                if o == AUX_OBJECT {
                    control::fan_gcode(&Fan { object: o.clone(), name: "Auxiliary fan", p: Some(2) }, *v)
                } else {
                    heaters::heater_gcode(o, *v)
                }
            })
            .collect::<Vec<_>>()
            .join("\n")
    }

    /// Something to heat or turn on.
    fn any_on(&self) -> bool {
        self.values.iter().any(|(_, v)| *v > 0.0)
    }
}

/// What − and + would set an object's value to.
fn steps(s: &State, object: &str, cur: f64) -> (Option<f64>, Option<f64>) {
    if object == AUX_OBJECT {
        let down = (cur > 0.0).then(|| ((cur - AUX_STEP) / AUX_STEP).ceil().max(0.0) * AUX_STEP);
        let up = (cur < 100.0).then(|| ((cur + AUX_STEP) / AUX_STEP).floor().min(10.0) * AUX_STEP);
        return (down, up);
    }
    let range = screen::range_of(&s.printer, object, s.printer.num(object, "target").unwrap_or(0.0));
    heaters::target_steps(cur, range, TARGET_STEP, heaters::start_target(object))
}

/// Carries out a touch on Preheat; returns the commands to send.
pub fn act(page: &mut Option<Preheat>, s: &State, a: Act) -> Vec<Call> {
    let busy = s.printer.job_active();
    match a {
        Act::Open if !busy => *page = Some(Preheat::open(s)),
        Act::Open => {}
        Act::Back => *page = None,
        Act::Preset(i) => {
            if let (Some(p), Some(preset)) = (page.as_mut(), s.presets.get(i)) {
                p.preset = Some(i);
                p.values = values_of(&s.printer, preset);
            }
        }
        Act::Step(object, up) => {
            if let Some(p) = page.as_mut() {
                let (down_to, up_to) = steps(s, &object, p.value(&object));
                if let Some(v) = if up { up_to } else { down_to } {
                    if let Some(slot) = p.values.iter_mut().find(|(o, _)| *o == object) {
                        slot.1 = v;
                    }
                }
            }
        }
        Act::Heat => {
            let Some(p) = page.as_ref().filter(|p| p.any_on() && !busy) else { return Vec::new() };
            let script = p.script(s);
            *page = None;
            if !script.is_empty() {
                return vec![Call::gcode(script)];
            }
        }
        Act::CoolDown => {
            *page = None;
            return vec![Call::gcode("TURN_OFF_HEATERS".into())];
        }
    }
    Vec::new()
}

/// A preset's targets in a line: "220° · 60° · Chamber 50° · Aux 50%".
fn summary(s: &State, preset: &Preset) -> String {
    values_of(&s.printer, preset)
        .into_iter()
        .filter(|(_, v)| *v > 0.0)
        .map(|(o, v)| match o.as_str() {
            AUX_OBJECT => format!("Aux {v:.0}%"),
            "extruder" | "heater_bed" => format!("{v:.0}°"),
            _ => format!("{} {v:.0}°", heater_name(&s.printer, &o)),
        })
        .collect::<Vec<_>>()
        .join(" · ")
}

fn heater_name(p: &Printer, object: &str) -> String {
    screen::heaters(p).into_iter().find(|h| h.object == object).map_or_else(|| object.to_string(), |h| h.name)
}

fn icon_of(object: &str) -> Icon {
    match object {
        "extruder" => Icon::Flame,
        "heater_bed" => Icon::Layers,
        AUX_OBJECT => Icon::Fan,
        _ => Icon::Thermometer,
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State, page: &Preheat) {
    let (left, right) = CONTENT.split_left(COLUMN, GAP);
    presets(ui, s, page, left);
    let (card, buttons) = right.split_bottom(56.0, GAP);
    targets(ui, s, page, card);
    let cool_w = 12.0 + 18.0 + 6.0 + ui.measure("Cool down", &TextStyle::new(16.0, widgets::CONTROL)) + 20.0;
    let (cool, heat) = buttons.split_left(cool_w, GAP);
    widgets::button(
        ui,
        cool,
        ButtonKind::Plain,
        Label::new("Cool down", 16.0).icon(Icon::Snowflake, 18.0),
        ui_act(Act::CoolDown),
        true,
    );
    widgets::button(
        ui,
        heat,
        ButtonKind::Primary,
        Label::new("Heat", 17.0).icon(Icon::Flame, 19.0),
        ui_act(Act::Heat),
        page.any_on(),
    );
}

/// The presets column: each a button with its name and targets, the picked one chosen.
fn presets(ui: &mut Ui<Action>, s: &State, page: &Preheat, r: Rect) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, accent_ink) = (t.ink, t.ink_2, t.ink_3, t.accent_ink);
    widgets::section_label(ui, r.x, r.y, "Presets");
    let top = r.y + lh(11.0) + 8.0;
    let list: Vec<&Preset> = s.presets.iter().take(MAX_PRESETS).collect();
    if list.is_empty() {
        let style = TextStyle::new(14.0, 400);
        let mut y = top;
        for line in widgets::wrap(ui, "No presets yet. Add them in Valve Oil UI’s Temperatures card.", &style, r.w, 4)
        {
            widgets::text(ui, r.x, y, lh(14.0), &line, style, ink_3);
            y += lh(14.0);
        }
        return;
    }
    let n = list.len().max(4) as f32;
    let h = ((r.bottom() - top) - 8.0 * (n - 1.0)) / n;
    for (i, preset) in list.iter().enumerate() {
        let b = Rect::new(r.x, top + i as f32 * (h + 8.0), r.w, h);
        let on = page.preset == Some(i);
        let kind = if on { ButtonKind::On } else { ButtonKind::Plain };
        widgets::button(ui, b, kind, Label::new("", 16.0), ui_act(Act::Preset(i)), true);
        let name_h = lh(18.0);
        let line_h = lh(13.0);
        let y = b.center_y() - (name_h + line_h) / 2.0;
        let name_color = if on { accent_ink } else { ink };
        widgets::text_fit(ui, b.x + 16.0, y, name_h, &preset.name, TextStyle::new(18.0, BOLD), name_color, b.w - 32.0);
        let line_color = if on { accent_ink } else { ink_2 };
        let line = summary(s, preset);
        widgets::text_fit(ui, b.x + 16.0, y + name_h, line_h, &line, TextStyle::new(13.0, 500), line_color, b.w - 32.0);
    }
}

/// The targets card: a row for each with − value +.
fn targets(ui: &mut Ui<Action>, s: &State, page: &Preheat, r: Rect) {
    let t = ui.theme;
    let (ink, ink_3, accent_ink, line, inset) = (t.ink, t.ink_3, t.accent_ink, t.line, t.inset);
    widgets::card(ui, r);
    let n = page.values.len().max(1) as f32;
    let h = r.h / n;
    for (i, (object, value)) in page.values.iter().enumerate() {
        let row = Rect::new(r.x, r.y + i as f32 * h, r.w, h);
        if i > 0 {
            ui.push(Step::Box { r: Rect::new(row.x, row.y, row.w, 1.0), radius: 0.0, fill: line, ring: None });
        }
        let cy = row.center_y();
        let on = *value > 0.0;
        let icon_color = if on { accent_ink } else { ink_3 };
        ui.push(Step::Icon { icon: icon_of(object), x: row.x + 16.0, y: cy - 10.0, size: 20.0, color: icon_color });
        let name = if object == AUX_OBJECT { "Aux fan".to_string() } else { heater_name(&s.printer, object) };
        widgets::text(ui, row.x + 48.0, cy - lh(17.0) / 2.0, lh(17.0), &name, TextStyle::new(17.0, SEMIBOLD), ink);
        let (down, up) = steps(s, object, *value);
        let plus = Rect::new(row.right() - 16.0 - 52.0, cy - 26.0, 52.0, 52.0);
        let field = Rect::new(plus.x - 8.0 - 100.0, cy - 26.0, 100.0, 52.0);
        let minus = Rect::new(field.x - 8.0 - 52.0, cy - 26.0, 52.0, 52.0);
        let step = |up| ui_act(Act::Step(object.clone(), up));
        widgets::button(
            ui,
            minus,
            ButtonKind::Plain,
            Label::new("", 22.0).icon(Icon::Minus, 22.0),
            step(false),
            down.is_some(),
        );
        ui.push(Step::Box { r: field, radius: 12.0, fill: inset, ring: None });
        let text = match (on, object == AUX_OBJECT) {
            (false, _) => "Off".to_string(),
            (true, true) => format!("{value:.0}%"),
            (true, false) => format!("{value:.0}°"),
        };
        let style = TextStyle::new(24.0, BOLD);
        let w = ui.measure(&text, &style);
        let color = if on { ink } else { ink_3 };
        widgets::text(ui, field.center_x() - w / 2.0, cy - lh(24.0) / 2.0, lh(24.0), &text, style, color);
        widgets::button(
            ui,
            plus,
            ButtonKind::Plain,
            Label::new("", 22.0).icon(Icon::Plus, 22.0),
            step(true),
            up.is_some(),
        );
    }
}

/// The page from a fixture's `view.preheat`: `{"preset": 1}`, or `{"preset": null, "values": {"extruder": 230}}`.
pub fn from_fixture(v: &serde_json::Value, s: &State) -> Option<Preheat> {
    if !v.is_object() {
        return None;
    }
    let mut p = Preheat::open(s);
    if let Some(i) = v["preset"].as_u64().map(|i| i as usize) {
        if let Some(preset) = s.presets.get(i) {
            p.preset = Some(i);
            p.values = values_of(&s.printer, preset);
        }
    }
    if let Some(values) = v["values"].as_object() {
        for (o, value) in values {
            if let (Some(slot), Some(value)) = (p.values.iter_mut().find(|(k, _)| k == o), value.as_f64()) {
                slot.1 = value;
            }
        }
    }
    Some(p)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn state() -> State {
        let mut s = State::default();
        s.printer.set_objects(&json!({"objects": ["webhooks", "print_stats", "extruder", "heater_bed", "heater_generic chamber", "fan_generic auxiliary_cooling_fan"]}));
        s.printer.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}, "extruder": {"target": 0.0}, "heater_bed": {"target": 0.0}}));
        s.presets = Preset::list(&json!([
            {"name": "PLA", "values": {"extruder": {"value": 220, "type": "heater", "active": true}, "heater_bed": {"value": 60, "type": "heater", "active": true}, "auxiliary_cooling_fan": {"value": 50, "type": "fan_speed", "active": true}}, "gcode": ""},
            {"name": "ABS", "values": {"extruder": {"value": 260, "type": "heater", "active": true}, "heater_bed": {"value": 100, "type": "heater", "active": true}, "heater_generic chamber": {"value": 50, "type": "heater", "active": true}}, "gcode": ""}
        ]));
        s
    }

    fn scripts(calls: Vec<Call>) -> Vec<String> {
        calls.iter().map(|c| c.params["script"].as_str().unwrap_or("").to_string()).collect()
    }

    #[test]
    fn an_unchanged_preset_sends_what_vo_ui_sends() {
        let s = state();
        let mut page = None;
        act(&mut page, &s, Act::Open);
        act(&mut page, &s, Act::Preset(1));
        let sent = scripts(act(&mut page, &s, Act::Heat));
        assert_eq!(sent, vec![s.presets[1].gcode()]);
        assert!(page.is_none(), "Heat closes the page");
    }

    #[test]
    fn a_changed_preset_sends_each_target() {
        let s = state();
        let mut page = None;
        act(&mut page, &s, Act::Open);
        assert_eq!(page.as_ref().unwrap().preset, Some(0));
        act(&mut page, &s, Act::Step("extruder".into(), true));
        act(&mut page, &s, Act::Step(AUX_OBJECT.into(), false));
        let sent = scripts(act(&mut page, &s, Act::Heat));
        assert_eq!(
            sent,
            vec![
                "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=225\nSET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60\nSET_HEATER_TEMPERATURE HEATER=chamber TARGET=0\nM106 P2 S102"
            ]
        );
    }

    #[test]
    fn nothing_to_heat_and_printing_send_nothing() {
        let mut s = state();
        s.presets.clear();
        let mut page = None;
        act(&mut page, &s, Act::Open);
        assert!(act(&mut page, &s, Act::Heat).is_empty(), "every target is off");
        s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        let mut page = None;
        act(&mut page, &s, Act::Open);
        assert!(page.is_none(), "Preheat doesn't open during a print");
    }
}
