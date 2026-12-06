//! The Moonraker calls and Klipper commands the VO screen sends, each as VO UI sends it (the source is named on
//! each), so both UIs act the same.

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

/// Klipper stopped's restarts (`App.tsx` `KlippyStrip`): `printer.firmware_restart` and `printer.restart`.
pub fn firmware_restart() -> Call {
    Call::new("printer.firmware_restart", Value::Null)
}

pub fn restart_klipper() -> Call {
    Call::new("printer.restart", Value::Null)
}

/// A value saved to Moonraker's database, as VO UI's `postItem` saves it.
pub fn post_item(namespace: &str, key: &str, value: Value) -> Call {
    Call::new("server.database.post_item", json!({ "namespace": namespace, "key": key, "value": value }))
}

/// The printer's name (`components/settings/General.tsx`): Fluidd's `general.instanceName`, trimmed.
pub fn printer_name(name: &str) -> Call {
    post_item("fluidd", "uiSettings.general.instanceName", json!(name.trim()))
}

/// The accent (`state/identity.ts` `useAccentColor`): `identity.color` in `valve_oil_ui`, as `#rrggbb`.
pub fn accent(rgb: u32) -> Call {
    post_item("valve_oil_ui", "identity.color", json!(format!("#{rgb:06x}")))
}

/// The VO screen's brightness and sleep (`state/vo-screen-settings.ts`): whole percent from 50 to 100, and minutes.
pub fn screen_brightness(percent: f64) -> Call {
    post_item("valve_oil_ui", "vo_screen.brightness", json!(percent.round().clamp(50.0, 100.0) as u32))
}

pub fn screen_sleep(minutes: u32) -> Call {
    post_item("valve_oil_ui", "vo_screen.sleep_minutes", json!(minutes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_match_vo_ui() {
        assert_eq!(
            printer_name(" Garage Max "),
            Call::new(
                "server.database.post_item",
                json!({"namespace": "fluidd", "key": "uiSettings.general.instanceName", "value": "Garage Max"})
            )
        );
        assert_eq!(accent(0x30a6a6).params["value"], json!("#30a6a6"));
        assert_eq!(accent(0x30a6a6).params["key"], json!("identity.color"));
        assert_eq!(screen_brightness(20.0).params["value"], json!(50));
        assert_eq!(
            screen_sleep(30).params,
            json!({"namespace": "valve_oil_ui", "key": "vo_screen.sleep_minutes", "value": 30})
        );
        assert_eq!(firmware_restart().method, "printer.firmware_restart");
        assert_eq!(restart_klipper().method, "printer.restart");
    }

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
