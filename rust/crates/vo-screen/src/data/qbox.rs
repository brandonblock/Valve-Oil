//! QIDI Box slots as VO UI derives them (`ui/src/qidi/qidi-box.ts`, `qidi-box-task.ts`, and `state/box-model.ts`):
//! Box 1 holds slots 0 to 3 (1A to 1D), Box 2 slots 4 to 7, and so on; slot 16 is the external spool.

use super::printer::Printer;
use crate::gfx::color::Color;
use serde_json::Value;
use std::collections::HashMap;

pub const EXTERNAL_SLOT: usize = 16;

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Slot {
    pub index: usize,
    pub label: String,
    /// Filament is at the slot's inlet (the external spool always counts).
    pub present: bool,
    pub name: Option<String>,
    pub kind: Option<String>,
    pub vendor: Option<String>,
    pub color: Option<Color>,
    /// The saved filament ID: a QF ID from the firmware database on 01.01.07.01, a number from QIDI's list before.
    pub filament_id: Option<String>,
    /// The filament's nozzle range and Box heating limit.
    pub min_temp: Option<f64>,
    pub max_temp: Option<f64>,
    pub box_max_temp: Option<f64>,
    /// The Box is reading the spool's RFID tag.
    pub reading: bool,
}

/// A Box's humidity and temperature, and its heater while it heats.
#[derive(Clone, Debug, PartialEq)]
pub struct Climate {
    pub number: usize,
    pub humidity: Option<f64>,
    pub temperature: Option<f64>,
    pub target: Option<f64>,
    /// The Box's heater object (`heater_generic heater_boxN`) when Klipper reports one.
    pub heater: Option<String>,
    /// When Valve Oil's timed heat (`vo_box_heat`) turns the heater off, in epoch seconds by the printer's clock.
    pub ends_at: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Default)]
pub struct BoxState {
    pub box_count: usize,
    pub slots: Vec<Slot>,
    /// The slot feeding the extruder.
    pub loaded: Option<usize>,
    pub climates: Vec<Climate>,
    /// Tool names (T0...) mapped to each slot.
    pub tools: HashMap<usize, Vec<String>>,
}

impl BoxState {
    pub fn slot(&self, index: usize) -> Option<&Slot> {
        self.slots.iter().find(|s| s.index == index)
    }
}

/// Use QIDI Box, QIDI's saved `enable_box` (`box-model.ts` `enabled`): on only when it is 1.
pub fn box_enabled(p: &Printer) -> bool {
    let v = p.variable("enable_box");
    v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok())) == Some(1.0)
}

/// `qidiBoxSlotLabel`.
pub fn slot_label(index: usize) -> String {
    if index == EXTERNAL_SLOT {
        return "Ext".into();
    }
    format!("{}{}", index / 4 + 1, (b'A' + (index % 4) as u8) as char)
}

/// `qidiBoxSlotNumber`: saved slot references such as `value_tN` and `slot_sync` read `slotN`.
pub fn slot_number(value: &Value) -> Option<usize> {
    value.as_str()?.strip_prefix("slot")?.parse().ok()
}

/// `normalizeQidiColor`.
pub fn color(value: &Value) -> Option<Color> {
    let v = match value {
        Value::Array(a) => a.first()?,
        v => v,
    };
    let s = v.as_str()?.trim();
    let hex = s.strip_prefix('#').unwrap_or(s);
    if hex.len() == 6 && hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        Color::parse(&format!("#{hex}"))
    } else {
        None
    }
}

fn text(v: &Value) -> Option<String> {
    v.as_str().map(str::trim).filter(|s| !s.is_empty()).map(String::from)
}

/// Firmware 01.01.07.01's resolved filament for a slot.
fn resolved(p: &Printer, index: usize) -> Option<&Value> {
    if index == EXTERNAL_SLOT {
        return p.get("multi_color_controller", "extra").get("filament_info").filter(|v| !v.is_null());
    }
    let infos = p.get("box_extras", "boxes").get(index / 4)?.get("filament_info")?.as_array()?;
    infos
        .iter()
        .find(|i| i.get("index").and_then(Value::as_u64) == Some((index % 4) as u64))
        .or_else(|| infos.get(index % 4))
}

/// Earlier firmware's numeric IDs resolved through QIDI's `officiall_filas_list.cfg` (`list`, by section).
fn legacy(p: &Printer, list: Option<&FilamentList>, index: usize) -> Info {
    let id = id_text(p.variable(&format!("filament_slot{index}")));
    let section = id.as_ref().and_then(|id| list?.get(&format!("fila{id}")));
    let vendor = p.variable(&format!("vendor_slot{index}"));
    let vendor = vendor.as_u64().map(|v| v.to_string()).or_else(|| vendor.as_str().map(String::from));
    let color_id = p.variable(&format!("color_slot{index}"));
    let color_value = match color_id {
        Value::Number(n) => {
            list.and_then(|l| l.get("colordict")).and_then(|d| d.get(&n.to_string())).map(|s| Value::String(s.clone()))
        }
        Value::String(s) if s.chars().all(|c| c.is_ascii_digit()) => {
            list.and_then(|l| l.get("colordict")).and_then(|d| d.get(s)).map(|s| Value::String(s.clone()))
        }
        other => Some(other.clone()),
    };
    let num = |key: &str| section.and_then(|s| s.get(key)).and_then(|v| v.trim().parse::<f64>().ok());
    Info {
        name: section.and_then(|s| s.get("filament")).cloned(),
        kind: section.and_then(|s| s.get("type")).cloned(),
        vendor: vendor.and_then(|v| list?.get("vendor_list")?.get(&v).cloned()),
        color: color_value.as_ref().and_then(color),
        filament_id: id,
        min_temp: num("min_temp"),
        max_temp: num("max_temp"),
        box_max_temp: num("box_max_temp"),
    }
}

/// What a slot holds, from the firmware's resolved filament or QIDI's list.
struct Info {
    name: Option<String>,
    kind: Option<String>,
    vendor: Option<String>,
    color: Option<Color>,
    filament_id: Option<String>,
    min_temp: Option<f64>,
    max_temp: Option<f64>,
    box_max_temp: Option<f64>,
}

/// A saved or reported ID as text: numbers and strings alike, as `String(id)`.
fn id_text(v: &Value) -> Option<String> {
    match v {
        Value::Number(n) => Some(n.to_string()),
        Value::String(s) => Some(s.clone()),
        _ => None,
    }
}

/// A number or numeric text (`toNumber`).
fn number(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => s.trim().parse().ok(),
        _ => None,
    }
    .filter(|v: &f64| v.is_finite())
}

/// QIDI's filament list file: section name to its keys.
pub type FilamentList = HashMap<String, HashMap<String, String>>;

/// `parseQidiFilamentList`.
pub fn parse_filament_list(text: &str) -> FilamentList {
    let mut list = FilamentList::new();
    let mut section: Option<String> = None;
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if let Some(name) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            let name = name.trim().to_string();
            list.entry(name.clone()).or_default();
            section = Some(name);
        } else if let (Some(name), Some(eq)) = (&section, line.find('=')) {
            if eq > 0 {
                let value = line[eq + 1..].trim().replace(['\'', '"'], "");
                list.entry(name.clone()).or_default().insert(line[..eq].trim().to_string(), value);
            }
        }
    }
    list
}

/// How many Boxes are connected, as [`derive`] counts them (`save_variables.box_count`, at most 4).
pub fn box_count(p: &Printer) -> usize {
    p.variable("box_count")
        .as_f64()
        .or_else(|| p.variable("box_count").as_str().and_then(|s| s.parse().ok()))
        .unwrap_or(0.0)
        .clamp(0.0, 4.0) as usize
}

/// The Box as VO UI shows it, from Klipper's status and, on firmware before 01.01.07.01, QIDI's filament list.
pub fn derive(p: &Printer, list: Option<&FilamentList>) -> BoxState {
    let box_count = box_count(p);
    let indexes = (0..box_count * 4).chain(std::iter::once(EXTERNAL_SLOT));
    let slots: Vec<Slot> = indexes
        .map(|index| {
            let stepper = format!("box_stepper slot{index}");
            let present = index == EXTERNAL_SLOT || p.num(&stepper, "runout_button") == Some(0.0);
            let info = match resolved(p, index) {
                Some(info) => Info {
                    name: text(&info["filament_str"]),
                    kind: text(&info["filament_type"]),
                    vendor: text(&info["vendor_str"]),
                    color: color(&info["color_rgb_str"]),
                    filament_id: id_text(&info["filament_id"]),
                    min_temp: number(&info["min_temp"]),
                    max_temp: number(&info["max_temp"]),
                    box_max_temp: number(&info["box_max_temp"]),
                },
                None => legacy(p, list, index),
            };
            Slot {
                index,
                label: slot_label(index),
                present,
                name: info.name,
                kind: info.kind,
                vendor: info.vendor,
                color: info.color,
                filament_id: info.filament_id,
                min_temp: info.min_temp,
                max_temp: info.max_temp,
                box_max_temp: info.box_max_temp,
                reading: p.num(&stepper, "rfid_state") == Some(1.0),
            }
        })
        .collect();
    let detected = p.get("filament_switch_sensor filament_switch_sensor", "filament_detected").as_bool();
    let loaded = if box_count == 0 {
        (detected == Some(true)).then_some(EXTERNAL_SLOT)
    } else {
        loaded_slot(p, &slots, detected)
    };
    let mut climates = Vec::new();
    for b in 1..=box_count {
        let aht = format!("aht20_f heater_box{b}");
        let heater = format!("heater_generic heater_box{b}");
        let end = p.get("vo_box_heat", "end_times").get(b - 1).and_then(Value::as_f64);
        climates.push(Climate {
            number: b,
            humidity: p.num(&aht, "humidity").map(f64::round),
            temperature: p.num(&aht, "temperature").or_else(|| p.num(&heater, "temperature")),
            target: p.num(&heater, "target"),
            heater: p.status.contains_key(&heater).then_some(heater.clone()),
            ends_at: end,
        });
    }
    let mut tools: HashMap<usize, Vec<String>> = HashMap::new();
    for t in 0..16 {
        if let Some(slot) = slot_number(p.variable(&format!("value_t{t}"))) {
            tools.entry(slot).or_default().push(format!("T{t}"));
        }
    }
    BoxState { box_count, slots, loaded, climates, tools }
}

fn hub_sensor(p: &Printer) -> Option<f64> {
    p.num("box_extras", "b_endstop_state")
        .or_else(|| p.get("multi_color_controller", "box").get("b_endstop_state").and_then(Value::as_f64))
}

/// `qidiBoxHubSlot`: the Box slot whose filament is at the hub.
fn hub_slot(p: &Printer, slots: &[Slot]) -> Option<usize> {
    let present: Vec<usize> = slots.iter().filter(|s| s.index != EXTERNAL_SLOT && s.present).map(|s| s.index).collect();
    let box_slot = |v: &Value| slot_number(v).filter(|s| *s != EXTERNAL_SLOT);
    let mut named: Vec<usize> = [box_slot(p.variable("vo_box_hub_slot")), box_slot(p.variable("last_load_slot"))]
        .into_iter()
        .flatten()
        .filter(|s| present.contains(s))
        .collect();
    named.dedup();
    if !named.is_empty() {
        return if named.len() == 1 { Some(named[0]) } else { None };
    }
    if present.len() == 1 {
        Some(present[0])
    } else {
        None
    }
}

/// `qidiBoxLoadedSlot`: QIDI's `slot_sync` names the synced slot, but reads `slot-1` while a Box slot prints or
/// unloads; then filament at the toolhead with the hub sensor triggered is the hub's slot, else the external spool.
fn loaded_slot(p: &Printer, slots: &[Slot], detected: Option<bool>) -> Option<usize> {
    let sync = p.variable("slot_sync");
    if let Some(slot) = slot_number(sync) {
        return Some(slot);
    }
    if sync.as_str() != Some("slot-1") || detected != Some(true) {
        return None;
    }
    if hub_sensor(p) == Some(0.0) {
        hub_slot(p, slots)
    } else {
        Some(EXTERNAL_SLOT)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn printer(status: Value) -> Printer {
        let mut p = Printer::default();
        p.merge(&status);
        p
    }

    #[test]
    fn slots_from_resolved_filament() {
        let p = printer(json!({
            "save_variables": {"variables": {"box_count": 1, "slot_sync": "slot1", "value_t0": "slot1", "value_t1": "slot2"}},
            "box_stepper slot0": {"runout_button": 0},
            "box_stepper slot1": {"runout_button": 0},
            "box_stepper slot2": {"runout_button": 1},
            "box_extras": {"boxes": [{"filament_info": [
                {"index": 0, "filament_str": "QIDI PLA Rapido", "filament_type": "PLA", "color_rgb_str": "#2b2f36"},
                {"index": 1, "filament_str": "QIDI PLA Matte", "filament_type": "PLA", "vendor_str": "QIDI", "color_rgb_str": "F2F2F2"}
            ]}]},
            "aht20_f heater_box1": {"humidity": 14.4, "temperature": 26.1},
            "heater_generic heater_box1": {"temperature": 55.0, "target": 55.0},
            "vo_box_heat": {"end_times": [1796595720.0, null]}
        }));
        let b = derive(&p, None);
        assert_eq!(b.box_count, 1);
        assert_eq!(b.slots.len(), 5);
        assert_eq!(b.slots[1].label, "1B");
        assert_eq!(b.slots[1].name.as_deref(), Some("QIDI PLA Matte"));
        assert_eq!(b.slots[1].color, Some(Color::hex(0xf2f2f2)));
        assert!(b.slots[1].present && !b.slots[2].present);
        assert_eq!(b.slots[4].label, "Ext");
        assert_eq!(b.loaded, Some(1));
        assert_eq!(b.tools[&1], vec!["T0".to_string()]);
        assert_eq!(
            b.climates[0],
            Climate {
                number: 1,
                humidity: Some(14.0),
                temperature: Some(26.1),
                target: Some(55.0),
                heater: Some("heater_generic heater_box1".into()),
                ends_at: Some(1796595720.0)
            }
        );
    }

    #[test]
    fn loaded_while_qidi_says_slot_minus_one() {
        let base = json!({
            "save_variables": {"variables": {"box_count": 1, "slot_sync": "slot-1", "last_load_slot": "slot2"}},
            "box_stepper slot2": {"runout_button": 0},
            "filament_switch_sensor filament_switch_sensor": {"filament_detected": true},
            "box_extras": {"b_endstop_state": 0}
        });
        assert_eq!(derive(&printer(base.clone()), None).loaded, Some(2));
        let mut ext = base.clone();
        ext["box_extras"]["b_endstop_state"] = json!(1);
        assert_eq!(derive(&printer(ext), None).loaded, Some(EXTERNAL_SLOT));
        let none = json!({"save_variables": {"variables": {"box_count": 0}}, "filament_switch_sensor filament_switch_sensor": {"filament_detected": false}});
        assert_eq!(derive(&printer(none), None).loaded, None);
    }

    #[test]
    fn legacy_list() {
        let list = parse_filament_list(
            "[fila3]\nfilament = PLA Matte\ntype = PLA\n[colordict]\n5 = #FF8000\n[vendor_list]\n1 = 'QIDI'\n",
        );
        let p = printer(
            json!({"save_variables": {"variables": {"box_count": 1, "filament_slot0": 3, "color_slot0": 5, "vendor_slot0": 1}}}),
        );
        let s = &derive(&p, Some(&list)).slots[0];
        assert_eq!(
            (s.name.as_deref(), s.kind.as_deref(), s.vendor.as_deref()),
            (Some("PLA Matte"), Some("PLA"), Some("QIDI"))
        );
        assert_eq!(s.color, Some(Color::hex(0xff8000)));
    }
}
