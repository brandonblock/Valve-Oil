//! The print's commands as VO UI sends them: Tune (`components/printing/TunePanel.tsx`), leaving an object out
//! (`ExcludeObjects.tsx`, `control/gcode.ts`), pause at layer (`PauseAtLayer.tsx`), continuing after a runout
//! (`RunoutContinue.tsx`), and Done on a finished print (`screens/Home.tsx`).

use crate::data::gcode;
use crate::data::printer::Printer;

/// QIDI's fans and the M106 P index the printer's own fan macro takes for each, as Tune lists them; P2 drives both
/// auxiliary fans.
pub const QIDI_FANS: [(&str, &str, i32); 3] = [
    ("fan_generic cooling_fan", "Part fan", 0),
    ("fan_generic auxiliary_cooling_fan", "Aux fan", 2),
    ("fan_generic chamber_circulation_fan", "Exhaust fan", 3),
];

/// A fan Tune offers: its Klipper object, label, and M106 P index (None for a plain `[fan]`).
#[derive(Clone, Debug, PartialEq)]
pub struct TuneFan {
    pub object: String,
    pub label: &'static str,
    pub p: Option<i32>,
}

/// Tune's fans: QIDI's the printer has, else a plain `[fan]` as the part fan.
pub fn tune_fans(p: &Printer) -> Vec<TuneFan> {
    let qidi: Vec<TuneFan> = QIDI_FANS
        .iter()
        .filter(|(o, _, _)| p.has(o))
        .map(|(o, label, index)| TuneFan { object: o.to_string(), label, p: Some(*index) })
        .collect();
    if !qidi.is_empty() {
        return qidi;
    }
    if p.has("fan") {
        return vec![TuneFan { object: "fan".into(), label: "Part fan", p: None }];
    }
    Vec::new()
}

/// Speed: `M220 S<percent>`.
pub fn speed(percent: f64) -> String {
    format!("M220 S{}", gcode::number(percent.round()))
}

/// Flow: `M221 S<percent>`.
pub fn flow(percent: f64) -> String {
    format!("M221 S{}", gcode::number(percent.round()))
}

/// Z offset by the difference from the offset now, to the micron.
pub fn z_adjust(delta: f64) -> String {
    format!("SET_GCODE_OFFSET Z_ADJUST={} MOVE=1", gcode::number((delta * 1000.0).round() / 1000.0))
}

/// A fan at a percentage: `M106 P<n> S<0-255>`, or `M106 S`/`M107` for a plain `[fan]`.
pub fn fan(p: Option<i32>, percent: f64) -> String {
    let s255 = (percent.clamp(0.0, 100.0) / 100.0 * 255.0).round();
    match p {
        None if s255 > 0.0 => format!("M106 S{}", gcode::number(s255)),
        None => "M107".into(),
        Some(index) => format!("M106 P{index} S{}", gcode::number(s255)),
    }
}

/// `excludeObjectGcode`.
pub fn exclude_object(name: &str) -> String {
    let name: String = name.to_uppercase().chars().map(|c| if c.is_whitespace() { '_' } else { c }).collect();
    format!("EXCLUDE_OBJECT NAME={}", gcode::param(&name))
}

/// Continue a print paused by a runout from `slot`.
pub fn runout_continue(slot: usize) -> String {
    format!("VO_RUNOUT_CONTINUE SLOT={slot}")
}

/// Done on a finished, cancelled, or failed print.
pub const RESET_FILE: &str = "SDCARD_RESET_FILE";

/// Pause at layer's Accept: a line for each macro the printer has (`next` and `at` are the macros present).
pub fn pause_at_layer(next: Option<(bool, &str)>, at: Option<(bool, u32, &str)>) -> String {
    let mut lines = Vec::new();
    if let Some((on, call)) = next {
        lines.push(if on {
            format!("SET_PAUSE_NEXT_LAYER ENABLE=1 MACRO={}", gcode::param(call))
        } else {
            "SET_PAUSE_NEXT_LAYER ENABLE=0".into()
        });
    }
    if let Some((on, layer, call)) = at {
        lines.push(if on {
            format!("SET_PAUSE_AT_LAYER ENABLE=1 LAYER={layer} MACRO={}", gcode::param(call))
        } else {
            "SET_PAUSE_AT_LAYER ENABLE=0".into()
        });
    }
    lines.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn tune_matches_vo_ui() {
        assert_eq!(speed(105.0), "M220 S105");
        assert_eq!(flow(98.0), "M221 S98");
        assert_eq!(z_adjust(-0.005), "SET_GCODE_OFFSET Z_ADJUST=-0.005 MOVE=1");
        assert_eq!(z_adjust(0.010000000000000002), "SET_GCODE_OFFSET Z_ADJUST=0.01 MOVE=1");
        assert_eq!(fan(Some(0), 80.0), "M106 P0 S204");
        assert_eq!(fan(Some(3), 0.0), "M106 P3 S0");
        assert_eq!(fan(None, 50.0), "M106 S128");
        assert_eq!(fan(None, 0.0), "M107");
    }

    #[test]
    fn fans_from_klipper() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["fan_generic cooling_fan", "fan_generic chamber_circulation_fan", "fan"]}));
        let fans = tune_fans(&p);
        assert_eq!(
            fans.iter().map(|f| (f.label, f.p)).collect::<Vec<_>>(),
            vec![("Part fan", Some(0)), ("Exhaust fan", Some(3))]
        );
        p.set_objects(&json!({"objects": ["fan"]}));
        assert_eq!(tune_fans(&p), vec![TuneFan { object: "fan".into(), label: "Part fan", p: None }]);
        p.set_objects(&json!({"objects": []}));
        assert!(tune_fans(&p).is_empty());
    }

    #[test]
    fn objects_runout_and_done_match_vo_ui() {
        assert_eq!(exclude_object("planter_body_id_0_copy_1"), "EXCLUDE_OBJECT NAME=PLANTER_BODY_ID_0_COPY_1");
        assert_eq!(exclude_object("Benchy v2"), "EXCLUDE_OBJECT NAME=BENCHY_V2");
        assert_eq!(exclude_object("part;M112"), "EXCLUDE_OBJECT NAME=\"PART;M112\"");
        assert_eq!(exclude_object("a\"b"), "EXCLUDE_OBJECT NAME=\"A\\\"B\"");
        assert_eq!(runout_continue(2), "VO_RUNOUT_CONTINUE SLOT=2");
        assert_eq!(RESET_FILE, "SDCARD_RESET_FILE");
    }

    #[test]
    fn pause_at_layer_matches_vo_ui() {
        assert_eq!(
            pause_at_layer(Some((true, "PAUSE")), Some((false, 0, "PAUSE"))),
            "SET_PAUSE_NEXT_LAYER ENABLE=1 MACRO=PAUSE\nSET_PAUSE_AT_LAYER ENABLE=0"
        );
        assert_eq!(pause_at_layer(None, Some((true, 140, "M600"))), "SET_PAUSE_AT_LAYER ENABLE=1 LAYER=140 MACRO=M600");
    }
}
