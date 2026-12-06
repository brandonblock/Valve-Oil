//! The Moonraker calls and Klipper commands the VO screen sends, each as VO UI sends it (the source is named on
//! each), so both UIs act the same.

pub mod print;

use super::printer::Printer;
use super::qbox::EXTERNAL_SLOT;
use serde_json::{json, Value};

/// A Moonraker method and its params.
#[derive(Clone, Debug, PartialEq)]
pub struct Call {
    pub method: &'static str,
    pub params: Value,
}

impl Call {
    fn new(method: &'static str, params: Value) -> Call {
        Call { method, params }
    }

    /// `printer.gcode.script` with `script`, as VO UI's `runGcode`.
    pub fn gcode(script: String) -> Call {
        Call::new("printer.gcode.script", json!({ "script": script }))
    }
}

/// The top bar's Stop (`App.tsx`): `printer.emergency_stop`.
pub fn emergency_stop() -> Call {
    Call::new("printer.emergency_stop", Value::Null)
}

/// Pause, Resume, and Cancel (`screens/Home.tsx`): `client.print(action)`.
pub fn print(action: &'static str) -> Call {
    let method = match action {
        "pause" => "printer.print.pause",
        "resume" => "printer.print.resume",
        _ => "printer.print.cancel",
    };
    Call::new(method, Value::Null)
}

/// A Box slot's unload (`state/box-model.ts` `boxCommands.unload`): QIDI's controller unloads with
/// `UNLOAD_FILAMENT_CONTROL`, cold when Valve Oil can cut without heating and the print isn't paused (never for the
/// external spool); a USB Box with `E_UNLOAD`.
pub fn unload(p: &Printer, commands: &[String], slot: usize) -> Call {
    let controller = p.status.contains_key("multi_color_controller") || p.has("multi_color_controller");
    if !controller {
        return Call::gcode(format!("E_UNLOAD slot={slot}"));
    }
    let can_cold = commands.iter().any(|c| c == "VO_CUT_FILAMENT");
    let paused = p.text("print_stats", "state") == "paused";
    let cold = if can_cold && !paused && slot != EXTERNAL_SLOT { " COLD=1" } else { "" };
    Call::gcode(format!("UNLOAD_FILAMENT_CONTROL SLOT={slot}{cold}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unload_matches_vo_ui() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["multi_color_controller", "print_stats"]}));
        let cut = vec!["VO_CUT_FILAMENT".to_string()];
        assert_eq!(unload(&p, &cut, 1), Call::gcode("UNLOAD_FILAMENT_CONTROL SLOT=1 COLD=1".into()));
        assert_eq!(unload(&p, &cut, EXTERNAL_SLOT), Call::gcode("UNLOAD_FILAMENT_CONTROL SLOT=16".into()));
        assert_eq!(unload(&p, &[], 1), Call::gcode("UNLOAD_FILAMENT_CONTROL SLOT=1".into()));
        p.merge(&json!({"print_stats": {"state": "paused"}}));
        assert_eq!(unload(&p, &cut, 1), Call::gcode("UNLOAD_FILAMENT_CONTROL SLOT=1".into()));
        let usb = Printer::default();
        assert_eq!(unload(&usb, &cut, 2), Call::gcode("E_UNLOAD slot=2".into()));
    }

    #[test]
    fn print_controls() {
        assert_eq!(print("pause").method, "printer.print.pause");
        assert_eq!(print("resume").method, "printer.print.resume");
        assert_eq!(print("cancel").method, "printer.print.cancel");
        assert_eq!(emergency_stop().method, "printer.emergency_stop");
    }
}
