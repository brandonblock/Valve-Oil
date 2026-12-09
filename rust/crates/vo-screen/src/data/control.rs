//! The commands Control sends, each written as VO UI writes it: moves and homing (`components/control/gcode.ts` and
//! `Move.tsx`), temperature presets (`state/preset-gcode.ts`, read from Fluidd's `uiSettings.dashboard.tempPresets`),
//! and fans (`components/printing/TunePanel.tsx` for a fan's speed, `components/control/Outputs.tsx` for Fans off).

use super::gcode::{number as gcode_number, param as encode_param};
use super::heaters::js_round;
use super::printer::Printer;
use serde_json::Value;

/// Fluidd's jog speeds, which VO UI uses: 130 mm/s for X and Y, 10 mm/s for Z.
pub const XY_SPEED: f64 = 130.0;
pub const Z_SPEED: f64 = 10.0;
/// The step sizes the VO screen offers, from VO UI's. Z jogs stop at [`Z_STEP_MAX`].
pub const STEPS: [f64; 4] = [0.1, 1.0, 10.0, 25.0];
/// VO UI's step until one is chosen.
pub const DEFAULT_STEP: usize = 2;
/// A long Z jog with the bed under the nozzle is the easiest crash to make, so Z steps stop at 25 mm.
pub const Z_STEP_MAX: f64 = 25.0;
/// VO UI's extrude lengths in mm (`E_LENGTHS` in its toolhead card), and its length until one is chosen (10 mm).
pub const E_LENGTHS: [f64; 4] = [5.0, 10.0, 25.0, 50.0];
pub const DEFAULT_E_LENGTH: usize = 1;
/// VO UI's extrude speed until one is typed, in mm/s.
pub const E_SPEED: f64 = 5.0;
/// The minimum extrude temperature VO UI shows when Klipper's configuration doesn't give one (Klipper's default).
pub const MIN_EXTRUDE_TEMP: f64 = 170.0;
/// How far short of each end of Z travel Top and Bottom stop.
pub const Z_END_MARGIN: f64 = 10.0;
/// How fast "Move without homing" moves an unhomed X or Y (VO UI's `UNHOMED_XY_SPEED`); Z moves at [`Z_SPEED`].
pub const UNHOMED_XY_SPEED: f64 = 50.0;
/// The command "Move without homing" needs, which Klipper has when `[force_move]` enables it.
pub const FORCE_MOVE_COMMAND: &str = "SET_KINEMATIC_POSITION";
/// Klipper's macro for client moves, used when the printer has it.
const CLIENT_MACRO: &str = "_CLIENT_LINEAR_MOVE";

/// The printer's client move macro, when it has one (VO UI's `useClientMacro`).
pub fn client_macro(p: &Printer) -> Option<&'static str> {
    p.has(&format!("gcode_macro {CLIENT_MACRO}")).then_some(CLIENT_MACRO)
}

/// `moveGcode`: a toolhead move through the client macro when the printer has one, else inside a saved G-code state.
/// Rates are mm/s.
pub fn move_gcode(movement: &[(char, f64)], rate: f64, absolute: bool, client_macro: Option<&str>) -> String {
    let sep = if client_macro.is_some() { "=" } else { "" };
    let words: Vec<String> = movement.iter().map(|(k, v)| format!("{k}{sep}{}", gcode_number(*v))).collect();
    let words = words.join(" ");
    let feed = gcode_number(rate * 60.0);
    match client_macro {
        Some(m) => format!("{} {words} F={feed}{}", m.to_uppercase(), if absolute { " ABSOLUTE=1" } else { "" }),
        None => format!(
            "SAVE_GCODE_STATE NAME=_ui_movement\nG9{}\nG1 {words} F{feed}\nRESTORE_GCODE_STATE NAME=_ui_movement",
            if absolute { 0 } else { 1 }
        ),
    }
}

/// `extrudeGcode`: an extrude (or, with a negative amount, a retract) through the client move macro when the printer
/// has one, else in relative extrusion mode inside a saved G-code state. The rate is mm/s.
pub fn extrude_gcode(amount: f64, rate: f64, client_macro: Option<&str>) -> String {
    let (e, feed) = (gcode_number(amount), gcode_number(rate * 60.0));
    match client_macro {
        Some(m) => format!("{} E={e} F={feed}", m.to_uppercase()),
        None => {
            format!("SAVE_GCODE_STATE NAME=_ui_retract\nM83\nG1 E{e} F{feed}\nRESTORE_GCODE_STATE NAME=_ui_retract")
        }
    }
}

/// Whether Klipper says the extruder is hot enough to move (`extruder.can_extrude`), as VO UI reads it.
pub fn can_extrude(p: &Printer) -> bool {
    p.get("extruder", "can_extrude").as_bool().unwrap_or(false)
}

/// The printer's minimum extrude temperature (`[extruder] min_extrude_temp`), as VO UI's "Heat the nozzle to" shows it.
pub fn min_extrude_temp(p: &Printer) -> f64 {
    p.settings
        .get("extruder")
        .and_then(|e| e.get("min_extrude_temp"))
        .and_then(Value::as_f64)
        .unwrap_or(MIN_EXTRUDE_TEMP)
}

/// `clampJog`: a jog shortened to stay inside the axis limits Klipper reports.
pub fn clamp_jog(position: Option<f64>, distance: f64, min: Option<f64>, max: Option<f64>) -> f64 {
    let Some(position) = position else { return distance };
    let mut target = position + distance;
    if let Some(max) = max.filter(|m| target > *m) {
        target = max;
    }
    if let Some(min) = min.filter(|m| target < *m) {
        target = min;
    }
    js_round((target - position) * 1000.0) / 1000.0
}

/// `zEnds`: where Top and Bottom send the bed, Z 10 and 10 mm short of max Z. Bottom is None when the printer reports
/// no max Z with room for it.
pub fn z_ends(max_z: Option<f64>) -> (f64, Option<f64>) {
    let bottom =
        max_z.filter(|m| m - Z_END_MARGIN > Z_END_MARGIN).map(|m| js_round((m - Z_END_MARGIN) * 1000.0) / 1000.0);
    (Z_END_MARGIN, bottom)
}

/// The toolhead's numbers Control reads, from `toolhead`.
pub struct Toolhead {
    pub position: [Option<f64>; 3],
    pub homed: String,
    pub min: [Option<f64>; 3],
    pub max: [Option<f64>; 3],
}

impl Toolhead {
    pub fn read(p: &Printer) -> Toolhead {
        let three = |field: &str| {
            let v = p.get("toolhead", field);
            [0, 1, 2].map(|i| v.get(i).and_then(Value::as_f64))
        };
        Toolhead {
            position: three("position"),
            homed: p.text("toolhead", "homed_axes").to_lowercase(),
            min: three("axis_minimum"),
            max: three("axis_maximum"),
        }
    }

    pub fn homed(&self, axis: char) -> bool {
        self.homed.contains(axis.to_ascii_lowercase())
    }
}

/// The index of an axis letter.
fn axis_index(axis: char) -> usize {
    match axis {
        'X' => 0,
        'Y' => 1,
        _ => 2,
    }
}

/// VO UI's `jog`: a relative move by `distance` (Z capped at [`Z_STEP_MAX`] by the caller), shortened at the end of
/// travel. None when the axis is already at its end, where VO UI says so instead of moving.
pub fn jog(p: &Printer, axis: char, distance: f64) -> Option<String> {
    let th = Toolhead::read(p);
    let i = axis_index(axis);
    let d = clamp_jog(th.position[i], distance, th.min[i], th.max[i]);
    if d == 0.0 {
        return None;
    }
    let rate = if axis == 'Z' { Z_SPEED } else { XY_SPEED };
    Some(move_gcode(&[(axis, d)], rate, false, client_macro(p)))
}

/// VO UI's `unhomedMove`: a relative move on an unhomed axis. Klipper refuses moves before homing, so this tells it
/// the unhomed axes sit mid-travel (homed axes keep their real position), makes the move, then turns the motors off.
/// On QIDI's Klipper SET_KINEMATIC_POSITION marks every axis homed and only a motors-off clears that again, so the
/// printer never keeps the made-up position. None when Klipper reports no axis limits.
pub fn unhomed_move(th: &Toolhead, axis: char, distance: f64) -> Option<String> {
    let mut set = Vec::new();
    for (i, a) in ['X', 'Y', 'Z'].into_iter().enumerate() {
        if !th.homed(a) {
            let (lo, hi) = (th.min[i]?, th.max[i]?);
            set.push(format!("{a}={:.1}", (lo + hi) / 2.0));
        }
    }
    let rate = if axis == 'Z' { Z_SPEED } else { UNHOMED_XY_SPEED };
    Some(format!(
        "SET_KINEMATIC_POSITION {}\nG91\nG1 {axis}{} F{}\nG90\nM84",
        set.join(" "),
        gcode_number(distance),
        gcode_number(rate * 60.0)
    ))
}

/// Whether any stepper is powered (VO UI's `useSteppersOn`). Printers without `stepper_enable` status count as on.
pub fn steppers_on(p: &Printer) -> bool {
    match p.get("stepper_enable", "steppers").as_object() {
        Some(steppers) => steppers.values().any(|v| v.as_bool() == Some(true)),
        None => true,
    }
}

// ---- temperature presets ----

/// One of a preset's values (Fluidd's `TemperaturePreset` values, with VO UI's `fan_speed`).
#[derive(Clone, Debug, PartialEq)]
pub struct PresetValue {
    pub name: String,
    pub value: f64,
    pub kind: String,
    pub active: bool,
}

/// A temperature preset as Fluidd and VO UI save it.
#[derive(Clone, Debug, PartialEq)]
pub struct Preset {
    pub name: String,
    pub values: Vec<PresetValue>,
    pub gcode: String,
}

/// The fan a preset can set the speed of, by its short name.
pub const AUX_FAN: &str = "auxiliary_cooling_fan";

impl Preset {
    /// The presets in Fluidd's `uiSettings.dashboard.tempPresets`.
    pub fn list(v: &Value) -> Vec<Preset> {
        v.as_array()
            .into_iter()
            .flatten()
            .filter_map(|p| {
                let name = p["name"].as_str()?.to_string();
                let values = p["values"]
                    .as_object()
                    .into_iter()
                    .flatten()
                    .map(|(k, v)| PresetValue {
                        name: k.clone(),
                        value: v["value"].as_f64().unwrap_or(0.0),
                        kind: v["type"].as_str().unwrap_or("").to_string(),
                        active: v["active"].as_bool().unwrap_or(false),
                    })
                    .collect();
                Some(Preset { name, values, gcode: p["gcode"].as_str().unwrap_or("").to_string() })
            })
            .collect()
    }

    /// `presetGcode`: each active heater's target, temperature fan's target, and fan's speed, then its own G-code.
    pub fn gcode(&self) -> String {
        let mut lines = Vec::new();
        for v in self.values.iter().filter(|v| v.active) {
            let short = v.name.rsplit(' ').next().unwrap_or(&v.name);
            match v.kind.as_str() {
                "heater" => {
                    lines.push(format!("SET_HEATER_TEMPERATURE HEATER={short} TARGET={}", gcode_number(v.value)))
                }
                "fan" => lines.push(format!(
                    "SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN={short} TARGET={}",
                    gcode_number(v.value)
                )),
                "fan_speed" => {
                    let pct = v.value.clamp(0.0, 100.0);
                    // M106 P2 sets the auxiliary fan, and the Max 4's second auxiliary fan with it.
                    if short == AUX_FAN {
                        lines.push(format!("M106 P2 S{}", gcode_number(js_round(pct * 255.0 / 100.0))));
                    } else {
                        lines.push(format!("SET_FAN_SPEED FAN={short} SPEED={}", gcode_number(pct / 100.0)));
                    }
                }
                _ => {}
            }
        }
        let own = self.gcode.trim();
        if !own.is_empty() {
            lines.push(own.to_string());
        }
        lines.join("\n")
    }
}

// ---- fans ----

/// A fan Control sets: its Klipper object, its name, and the M106 P index the printer's fan macro takes for it (None
/// for Klipper's plain `fan`, set with M106 and M107).
#[derive(Clone, Debug, PartialEq)]
pub struct Fan {
    pub object: String,
    pub name: &'static str,
    pub p: Option<u8>,
}

/// QIDI's fans with their M106 P index, as VO UI's Tune lists them; P2 drives both auxiliary fans.
const QIDI_FANS: [(&str, &str, u8); 3] = [
    ("fan_generic cooling_fan", "Part fan", 0),
    ("fan_generic auxiliary_cooling_fan", "Auxiliary fan", 2),
    ("fan_generic chamber_circulation_fan", "Chamber exhaust fan", 3),
];

/// The fans Control offers: QIDI's that the printer has, or else Klipper's part fan when it has one.
pub fn fans(p: &Printer) -> Vec<Fan> {
    let qidi: Vec<Fan> = QIDI_FANS
        .iter()
        .filter(|(o, _, _)| p.has(o))
        .map(|(o, name, idx)| Fan { object: o.to_string(), name, p: Some(*idx) })
        .collect();
    if !qidi.is_empty() {
        return qidi;
    }
    if p.has("fan") {
        return vec![Fan { object: "fan".into(), name: "Part fan", p: None }];
    }
    Vec::new()
}

/// A fan's speed in percent as Klipper reports it.
pub fn fan_percent(p: &Printer, object: &str) -> f64 {
    js_round(p.num(object, "speed").unwrap_or(0.0) * 100.0)
}

/// Tune's `FanTile`: the printer's M106 with the fan's P index, or plain M106 and M107 for `fan`.
pub fn fan_gcode(fan: &Fan, pct: f64) -> String {
    let s255 = js_round(pct.clamp(0.0, 100.0) / 100.0 * 255.0);
    match fan.p {
        None if s255 > 0.0 => format!("M106 S{}", gcode_number(s255)),
        None => "M107".into(),
        Some(p) => format!("M106 P{p} S{}", gcode_number(s255)),
    }
}

/// Outputs' `fanSpeedGcode`: how VO UI sets a fan it can set (`fan` or `fan_generic`) to `pct` percent.
pub fn fan_speed_gcode(object: &str, pct: f64, has_m106_macro: bool) -> String {
    let (kind, name) = object.split_once(' ').unwrap_or((object, object));
    if kind == "fan" {
        return format!("M106 S{}", gcode_number((pct * 2.55).ceil()));
    }
    if name == "chamber_circulation_fan" && has_m106_macro {
        return format!("M106 P3 S{}", gcode_number((pct * 2.55).ceil()));
    }
    format!("SET_FAN_SPEED FAN={} SPEED={}", encode_param(name), gcode_number(pct / 100.0))
}

/// VO UI's Fans off (Home's Fans and lights card): every fan VO UI can set that is running, set to 0, one command each,
/// in VO UI's order (`fan` first, then by name).
pub fn fans_off(p: &Printer) -> Vec<String> {
    let m106 = p.has("gcode_macro M106");
    let mut running: Vec<&String> = p
        .objects
        .iter()
        .filter(|o| *o == "fan" || o.strip_prefix("fan_generic ").is_some_and(|n| !n.starts_with('_')))
        .filter(|o| p.num(o, "speed").unwrap_or(0.0) > 0.0)
        .collect();
    running.sort_by_key(|o| (*o != "fan", o.as_str()));
    running.into_iter().map(|o| fan_speed_gcode(o, 0.0, m106)).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn numbers_as_klipper_reads_them() {
        assert_eq!(gcode_number(0.0000001), "0");
        assert_eq!(gcode_number(-0.0000005), "0");
        assert_eq!(gcode_number(0.000001), "0.000001");
        assert_eq!(gcode_number(25.5), "25.5");
        assert_eq!(gcode_number(7800.0), "7800");
        assert_eq!(gcode_number(0.1 + 0.2), "0.3");
        assert_eq!(encode_param("chamber"), "chamber");
        assert_eq!(encode_param("a b"), "\"a b\"");
    }

    // VO UI's gcode.test.ts for clampJog, moveGcode, and zEnds.
    #[test]
    fn clamp_jog_cases() {
        assert_eq!(clamp_jog(Some(385.0), 10.0, Some(-2.0), Some(392.0)), 7.0);
        assert_eq!(clamp_jog(Some(3.0), -10.0, Some(-2.0), Some(392.0)), -5.0);
        assert_eq!(clamp_jog(Some(100.0), 10.0, Some(-2.0), Some(392.0)), 10.0);
        assert_eq!(clamp_jog(Some(385.0), 10.0, None, None), 10.0);
    }

    #[test]
    fn move_gcode_cases() {
        let wrap = |g: &str, line: &str| {
            format!("SAVE_GCODE_STATE NAME=_ui_movement\n{g}\n{line}\nRESTORE_GCODE_STATE NAME=_ui_movement")
        };
        assert_eq!(move_gcode(&[('X', 10.0)], 130.0, false, None), wrap("G91", "G1 X10 F7800"));
        assert_eq!(move_gcode(&[('Y', -50.0)], 130.0, false, None), wrap("G91", "G1 Y-50 F7800"));
        assert_eq!(move_gcode(&[('Z', -0.05)], 10.0, false, None), wrap("G91", "G1 Z-0.05 F600"));
        assert_eq!(move_gcode(&[('Z', 25.5)], 10.0, true, None), wrap("G90", "G1 Z25.5 F600"));
        assert_eq!(move_gcode(&[('X', -2.0)], 130.0, true, None), wrap("G90", "G1 X-2 F7800"));
        let clamped = clamp_jog(Some(385.0), 10.0, Some(-2.0), Some(392.0));
        assert_eq!(move_gcode(&[('X', clamped)], 130.0, false, None), wrap("G91", "G1 X7 F7800"));
        let m = Some("_CLIENT_LINEAR_MOVE");
        assert_eq!(move_gcode(&[('X', -10.0)], 130.0, false, m), "_CLIENT_LINEAR_MOVE X=-10 F=7800");
        assert_eq!(move_gcode(&[('Z', 25.5)], 10.0, true, m), "_CLIENT_LINEAR_MOVE Z=25.5 F=600 ABSOLUTE=1");
        assert_eq!(move_gcode(&[('X', 0.0000001)], 130.0, true, None), wrap("G90", "G1 X0 F7800"));
        assert_eq!(move_gcode(&[('X', -0.0000005)], 130.0, true, m), "_CLIENT_LINEAR_MOVE X=0 F=7800 ABSOLUTE=1");
    }

    // VO UI's gcode.test.ts for extrudeGcode.
    #[test]
    fn extrude_gcode_cases() {
        let wrap = |line: &str| {
            format!("SAVE_GCODE_STATE NAME=_ui_retract\nM83\n{line}\nRESTORE_GCODE_STATE NAME=_ui_retract")
        };
        assert_eq!(extrude_gcode(25.0, 5.0, None), wrap("G1 E25 F300"));
        assert_eq!(extrude_gcode(-25.0, 5.0, None), wrap("G1 E-25 F300"));
        assert_eq!(extrude_gcode(-0.5, 0.5, None), wrap("G1 E-0.5 F30"));
        let m = Some("_CLIENT_LINEAR_MOVE");
        assert_eq!(extrude_gcode(25.0, 5.0, m), "_CLIENT_LINEAR_MOVE E=25 F=300");
        assert_eq!(extrude_gcode(-25.0, 5.0, m), "_CLIENT_LINEAR_MOVE E=-25 F=300");
        assert!(extrude_gcode(0.0000001, 5.0, None).contains("G1 E0 F300"));
    }

    #[test]
    fn z_ends_cases() {
        assert_eq!(z_ends(Some(342.0)), (10.0, Some(332.0)));
        assert_eq!(z_ends(Some(310.0)), (10.0, Some(300.0)));
        let m = Some("_CLIENT_LINEAR_MOVE");
        assert_eq!(
            move_gcode(&[('Z', z_ends(Some(342.0)).1.unwrap())], Z_SPEED, true, m),
            "_CLIENT_LINEAR_MOVE Z=332 F=600 ABSOLUTE=1"
        );
        assert_eq!(z_ends(None).1, None);
        assert_eq!(z_ends(Some(20.0)).1, None);
    }

    #[test]
    fn jogs_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["toolhead", "gcode_macro _CLIENT_LINEAR_MOVE"]}));
        p.merge(&json!({"toolhead": {"position": [385.0, 10.0, 5.0, 0.0], "axis_minimum": [-2.0, -2.0, 0.0, 0.0], "axis_maximum": [392.0, 392.0, 342.0, 0.0], "homed_axes": "xyz"}}));
        assert_eq!(jog(&p, 'X', 10.0).as_deref(), Some("_CLIENT_LINEAR_MOVE X=7 F=7800"));
        assert_eq!(jog(&p, 'Z', -10.0).as_deref(), Some("_CLIENT_LINEAR_MOVE Z=-5 F=600"));
        p.merge(&json!({"toolhead": {"position": [392.0, 10.0, 0.0, 0.0]}}));
        assert_eq!(jog(&p, 'X', 10.0), None, "at the end of travel nothing is sent");
        assert!(steppers_on(&p), "no stepper_enable status counts as on");
        p.merge(&json!({"stepper_enable": {"steppers": {"stepper_x": false, "stepper_y": false}}}));
        assert!(!steppers_on(&p));
    }

    // VO UI's `unhomedMove` in ToolheadCard.tsx.
    #[test]
    fn unhomed_moves_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["toolhead"]}));
        p.merge(&json!({"toolhead": {"position": [0.0, 0.0, 0.0, 0.0], "axis_minimum": [-2.0, -2.0, 0.0, 0.0], "axis_maximum": [392.0, 392.0, 342.0, 0.0], "homed_axes": ""}}));
        let th = Toolhead::read(&p);
        assert_eq!(
            unhomed_move(&th, 'X', -10.0).as_deref(),
            Some("SET_KINEMATIC_POSITION X=195.0 Y=195.0 Z=171.0\nG91\nG1 X-10 F3000\nG90\nM84")
        );
        p.merge(&json!({"toolhead": {"homed_axes": "xy"}}));
        let th = Toolhead::read(&p);
        assert_eq!(
            unhomed_move(&th, 'Z', 0.1).as_deref(),
            Some("SET_KINEMATIC_POSITION Z=171.0\nG91\nG1 Z0.1 F600\nG90\nM84"),
            "homed axes keep their position"
        );
        p.merge(&json!({"toolhead": {"axis_maximum": null}}));
        assert_eq!(unhomed_move(&Toolhead::read(&p), 'Z', 1.0), None);
    }

    // VO UI's preset-gcode.test.ts.
    fn preset(values: Value, gcode: &str) -> Preset {
        Preset::list(&json!([{"id": "pla", "name": "PLA", "values": values, "gcode": gcode}])).remove(0)
    }

    #[test]
    fn presets_match_vo_ui() {
        let p = preset(
            json!({"extruder": {"value": 220, "type": "heater", "active": true}, "heater_bed": {"value": 60, "type": "heater", "active": true}, "heater_box1": {"value": 45, "type": "heater", "active": true}}),
            "",
        );
        assert_eq!(p.gcode(), "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=220\nSET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60\nSET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=45");
        let p = preset(
            json!({"extruder": {"value": 220, "type": "heater", "active": false}, "heater_bed": {"value": 60, "type": "heater", "active": true}, "chamber": {"value": 0, "type": "heater", "active": false}}),
            "",
        );
        assert_eq!(p.gcode(), "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60");
        let p = preset(json!({"chamber_fan": {"value": 42.5, "type": "fan", "active": true}}), "");
        assert_eq!(p.gcode(), "SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=chamber_fan TARGET=42.5");
        let p = preset(
            json!({"chamber": {"value": 60, "type": "heater", "active": true}, "auxiliary_cooling_fan": {"value": 75, "type": "fan_speed", "active": true}}),
            "",
        );
        assert!(
            p.gcode().contains("SET_HEATER_TEMPERATURE HEATER=chamber TARGET=60") && p.gcode().contains("M106 P2 S191")
        );
        let aux = |v: f64, active: bool| {
            preset(json!({"auxiliary_cooling_fan": {"value": v, "type": "fan_speed", "active": active}}), "").gcode()
        };
        assert_eq!(aux(0.0, true), "M106 P2 S0");
        assert_eq!(aux(150.0, true), "M106 P2 S255");
        assert_eq!(aux(-5.0, true), "M106 P2 S0");
        assert_eq!(aux(75.0, false), "");
        let p = preset(
            json!({"fan_generic chamber_circulation_fan": {"value": 25, "type": "fan_speed", "active": true}}),
            "",
        );
        assert_eq!(p.gcode(), "SET_FAN_SPEED FAN=chamber_circulation_fan SPEED=0.25");
        let p = preset(json!({"heater_generic chamber": {"value": 55, "type": "heater", "active": true}}), "");
        assert_eq!(p.gcode(), "SET_HEATER_TEMPERATURE HEATER=chamber TARGET=55");
        let p = preset(
            json!({"heater_bed": {"value": 60, "type": "heater", "active": true}}),
            "\n  M106 S128\nSET_FAN_SPEED FAN=chamber SPEED=0.5\n",
        );
        assert_eq!(
            p.gcode(),
            "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60\nM106 S128\nSET_FAN_SPEED FAN=chamber SPEED=0.5"
        );
        assert_eq!(
            preset(json!({"extruder": {"value": 220, "type": "heater", "active": false}}), "G28").gcode(),
            "G28"
        );
        assert_eq!(preset(json!({"extruder": {"value": 220, "type": "heater", "active": false}}), "  \n").gcode(), "");
    }

    #[test]
    fn fans_match_vo_ui() {
        let mut max4 = Printer::default();
        max4.set_objects(&json!({"objects": ["fan_generic cooling_fan", "fan_generic auxiliary_cooling_fan", "fan_generic auxiliary_cooling_fan2", "fan_generic chamber_circulation_fan", "gcode_macro M106", "heater_fan hotend_fan"]}));
        let list = fans(&max4);
        let names: Vec<&str> = list.iter().map(|f| f.name).collect();
        assert_eq!(names, ["Part fan", "Auxiliary fan", "Chamber exhaust fan"], "one auxiliary fan");
        assert_eq!(fan_gcode(&list[0], 80.0), "M106 P0 S204");
        assert_eq!(fan_gcode(&list[1], 40.0), "M106 P2 S102");
        assert_eq!(fan_gcode(&list[2], 0.0), "M106 P3 S0");
        let mut plain = Printer::default();
        plain.set_objects(&json!({"objects": ["fan"]}));
        let part = &fans(&plain)[0];
        assert_eq!(fan_gcode(part, 50.0), "M106 S128");
        assert_eq!(fan_gcode(part, 0.0), "M107");
        assert!(fans(&Printer::default()).is_empty());

        assert_eq!(fans_off(&max4), Vec::<String>::new());
        max4.merge(&json!({"fan_generic cooling_fan": {"speed": 0.8}, "fan_generic auxiliary_cooling_fan2": {"speed": 0.4}, "fan_generic chamber_circulation_fan": {"speed": 0.2}, "heater_fan hotend_fan": {"speed": 1.0}}));
        assert_eq!(
            fans_off(&max4),
            ["SET_FAN_SPEED FAN=auxiliary_cooling_fan2 SPEED=0", "M106 P3 S0", "SET_FAN_SPEED FAN=cooling_fan SPEED=0"]
        );
        plain.merge(&json!({"fan": {"speed": 0.5}}));
        assert_eq!(fans_off(&plain), ["M106 S0"]);
    }
}
