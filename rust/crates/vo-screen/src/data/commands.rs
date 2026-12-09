//! The Moonraker calls and Klipper commands the VO screen sends, each as VO UI sends it (the source is named on
//! each), so both UIs act the same.

use super::files::PrintChoice;
pub mod print;

use super::printer::Printer;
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

/// The probe Z offset notice's "I understand": Valve Oil's `VO_PROBE_OFFSET_ACKNOWLEDGE`, as VO UI and Fluidd send it.
pub fn probe_offset_acknowledge() -> Call {
    Call::gcode(crate::screens::probe_notice::ACKNOWLEDGE.into())
}

/// A Box slot's unload (`state/box-model.ts` `boxCommands.unload`): QIDI's controller unloads with
/// `UNLOAD_FILAMENT_CONTROL`, cold when Valve Oil can cut without heating and the print isn't paused, the external
/// spool's too; a USB Box with `E_UNLOAD`.
pub fn unload(p: &Printer, commands: &[String], slot: usize) -> Call {
    let controller = p.status.contains_key("multi_color_controller") || p.has("multi_color_controller");
    if !controller {
        return Call::gcode(format!("E_UNLOAD slot={slot}"));
    }
    let can_cold = commands.iter().any(|c| c == "VO_CUT_FILAMENT");
    let paused = p.text("print_stats", "state") == "paused";
    let cold = if can_cold && !paused { " COLD=1" } else { "" };
    Call::gcode(format!("UNLOAD_FILAMENT_CONTROL SLOT={slot}{cold}"))
}

/// A tool's source for the print (`state/box-model.ts` `boxCommands.mapTool`): a Box slot, or the external spool's
/// slot 16, which Valve Oil's print start prints from for that print with the Box off until it ends.
pub fn map_tool(tool: u32, slot: usize) -> String {
    format!("SAVE_VARIABLE VARIABLE=value_t{tool} VALUE=\"'slot{slot}'\"")
}

/// The Box tab's Use QIDI Box (`boxCommands.setting('enable_box', on)`), saved at once, for every later print.
pub fn use_box(on: bool) -> Call {
    Call::gcode(format!("SAVE_VARIABLE VARIABLE=enable_box VALUE={}", on as u8))
}

/// Always quoted, so Klipper reads a name such as 1e5 or one with spaces as the text it is (`print-choice.ts`).
fn quoted(value: &str) -> String {
    format!("\"{}\"", value.replace('\\', "\\\\").replace('"', "\\\""))
}

/// `printChoiceCommand`: VO_PRINT_CHOICE for what `chosen` changes from `defaults`, or None when nothing changed.
pub fn print_choice(filename: &str, chosen: &PrintChoice, defaults: &PrintChoice) -> Option<String> {
    let mut words = Vec::new();
    if chosen.mesh != defaults.mesh {
        words.push(format!("MESH_PROFILE={}", quoted(&chosen.mesh)));
    }
    if let Some(on) = chosen.polar_cooler.filter(|on| Some(*on) != defaults.polar_cooler) {
        words.push(format!("POLAR_COOLER={}", on as u8));
    }
    (!words.is_empty()).then(|| format!("VO_PRINT_CHOICE FILE={} {}", quoted(filename), words.join(" ")))
}

/// `PRINT_CHOICE_CLEAR`: drops a choice whose print didn't start.
pub const PRINT_CHOICE_CLEAR: &str = "VO_PRINT_CHOICE CLEAR=1";

/// Start print (`PrintDialog`): `client.print('start', { filename })`.
pub fn print_start(filename: &str) -> Call {
    Call::new("printer.print.start", json!({ "filename": filename }))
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

pub fn screen_sleep_during_print(enabled: bool) -> Call {
    post_item("valve_oil_ui", "vo_screen.sleep_during_print", json!(enabled))
}

/// Settings → Printer's Motors off when idle (`state/vo-settings.ts` `voSettingCommand`), in minutes, 0 for never.
pub fn motors_off_minutes(minutes: u32) -> Call {
    Call::gcode(format!("SAVE_VARIABLE VARIABLE=vo_motors_off_minutes VALUE={minutes}"))
}

pub fn screensaver(saver: crate::data::system::Saver) -> Call {
    post_item("valve_oil_ui", "vo_screen.screensaver", json!(saver.id()))
}

pub fn caselight_sleep(enabled: bool) -> Call {
    post_item("valve_oil_ui", "vo_screen.caselight_sleep", json!(enabled))
}

/// Persists whether standby turned the case light off so restarts and reconnects still restore it.
pub fn caselight_slept(slept: bool) -> Call {
    post_item("valve_oil_ui", "vo_screen_caselight_slept", json!(slept))
}

pub fn set_pin(pin: &str, value: f64) -> Call {
    Call::gcode(format!("SET_PIN PIN={pin} VALUE={value}"))
}

#[cfg(test)]
mod tests {
    use super::super::qbox::EXTERNAL_SLOT;
    use super::*;

    #[test]
    fn print_setup_matches_vo_ui() {
        assert_eq!(map_tool(1, 2), "SAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot2'\"");
        assert_eq!(map_tool(0, EXTERNAL_SLOT), "SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot16'\"");
        assert_eq!(use_box(true), Call::gcode("SAVE_VARIABLE VARIABLE=enable_box VALUE=1".into()));
        assert_eq!(use_box(false), Call::gcode("SAVE_VARIABLE VARIABLE=enable_box VALUE=0".into()));
        let defaults = PrintChoice { mesh: String::new(), polar_cooler: Some(true) };
        assert_eq!(print_choice("a.gcode", &defaults, &defaults), None, "nothing changed sends nothing");
        let chosen = PrintChoice { mesh: "default".into(), polar_cooler: Some(false) };
        assert_eq!(
            print_choice(r#"sub/my "part".gcode"#, &chosen, &defaults).as_deref(),
            Some(r#"VO_PRINT_CHOICE FILE="sub/my \"part\".gcode" MESH_PROFILE="default" POLAR_COOLER=0"#)
        );
        let fresh = PrintChoice { mesh: String::new(), polar_cooler: None };
        let saved = PrintChoice { mesh: "1e5".into(), polar_cooler: None };
        assert_eq!(
            print_choice("a.gcode", &fresh, &saved).as_deref(),
            Some(r#"VO_PRINT_CHOICE FILE="a.gcode" MESH_PROFILE="""#)
        );
        assert_eq!(print_start("a.gcode").params, json!({"filename": "a.gcode"}));
        assert_eq!(print_start("a.gcode").method, "printer.print.start");
    }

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
        assert_eq!(motors_off_minutes(30), Call::gcode("SAVE_VARIABLE VARIABLE=vo_motors_off_minutes VALUE=30".into()));
        assert_eq!(motors_off_minutes(0), Call::gcode("SAVE_VARIABLE VARIABLE=vo_motors_off_minutes VALUE=0".into()));
        assert_eq!(firmware_restart().method, "printer.firmware_restart");
        assert_eq!(restart_klipper().method, "printer.restart");
    }

    #[test]
    fn unload_matches_vo_ui() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["multi_color_controller", "print_stats"]}));
        let cut = vec!["VO_CUT_FILAMENT".to_string()];
        assert_eq!(unload(&p, &cut, 1), Call::gcode("UNLOAD_FILAMENT_CONTROL SLOT=1 COLD=1".into()));
        assert_eq!(unload(&p, &cut, EXTERNAL_SLOT), Call::gcode("UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=1".into()));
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
