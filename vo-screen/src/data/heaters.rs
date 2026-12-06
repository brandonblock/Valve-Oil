//! Heater targets as VO UI limits and steps them (`components/control/heaters.ts` and `TargetStepper.tsx`): the
//! targets a heater accepts from Klipper's configuration, where − and + go, and the command that sets a target.

use super::control::{encode_param, gcode_number};
use serde_json::Value;

/// The targets a heater accepts besides 0 (off), as VO UI's `TargetRange`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct TargetRange {
    pub min: f64,
    pub max: f64,
    pub locked: bool,
}

/// JavaScript's `Math.round`: halves go up, also below zero.
pub fn js_round(v: f64) -> f64 {
    (v + 0.5).floor()
}

/// VO UI's `targetRange`: the heater's `min_temp` and `max_temp`, narrowed by QIDI's `target_min_temp` and
/// `target_max_temp`, and for a Box heater by `box_limit`, the loaded filaments' limit. A limit of 0 locks the heater
/// unless it is already heating. `config` is the heater's `configfile.settings` section.
pub fn target_range(config: &Value, box_limit: Option<f64>, target: f64) -> TargetRange {
    let num = |k: &str| config.get(k).and_then(Value::as_f64);
    let min_temp = num("min_temp").unwrap_or(0.0);
    let max_temp = num("max_temp").unwrap_or(500.0);
    let config_target_max = num("target_max_temp");
    let target_max = match box_limit {
        Some(limit) => Some(limit.min(config_target_max.unwrap_or(limit))),
        None => config_target_max,
    };
    let min = min_temp.max(num("target_min_temp").unwrap_or(min_temp));
    let max = max_temp.min(target_max.unwrap_or(max_temp));
    TargetRange { min, max, locked: target_max == Some(0.0) && target == 0.0 }
}

/// Where a heater's − and + go from `target`, or None when that button does nothing (VO UI's `targetSteps`). They
/// step through off (0), the lowest target the heater accepts, every multiple of `step` above that and below the
/// highest, and the highest. + from off goes to `start`, kept within the range. A locked heater can only be turned off.
pub fn target_steps(target: f64, range: TargetRange, step: f64, start: f64) -> (Option<f64>, Option<f64>) {
    let cur = js_round(target);
    let s = js_round(step).max(1.0);
    let lo = range.min.ceil().max(0.0);
    let hi = range.max.floor();
    let open = !range.locked && hi > 0.0 && hi >= lo;
    let down = if cur <= 0.0 {
        None
    } else if !open || cur <= lo {
        Some(0.0)
    } else if cur > hi {
        Some(hi)
    } else {
        Some(lo.max(((cur / s).ceil() - 1.0) * s))
    };
    let up = if !open || cur >= hi {
        None
    } else if cur <= 0.0 {
        Some(hi.min(lo.max(1.0).max(js_round(start))))
    } else if cur < lo {
        Some(lo)
    } else {
        Some(hi.min(((cur / s).floor() + 1.0) * s))
    };
    (down, up)
}

/// Whether `value` can be set as the target (VO UI's `targetError` finding nothing). 0 always turns the heater off.
pub fn target_ok(value: f64, range: TargetRange) -> bool {
    if !value.is_finite() {
        return false;
    }
    if value == 0.0 {
        return true;
    }
    !(range.locked || range.max <= 0.0) && value >= range.min && value <= range.max
}

/// `heaterGcode`: sets a heater's target; 0 turns it off.
pub fn heater_gcode(object: &str, target: f64) -> String {
    let name = object.strip_prefix("heater_generic ").unwrap_or(object);
    format!("SET_HEATER_TEMPERATURE HEATER={} TARGET={}", encode_param(name), gcode_number(target))
}

/// `startTarget`: where + starts a heater that's off.
pub fn start_target(object: &str) -> f64 {
    match object {
        "extruder" => 200.0,
        "heater_bed" => 60.0,
        o if o.contains("heater_box") => 45.0,
        _ => 40.0,
    }
}

/// The step − and + take (`TargetStepper`'s default).
pub const TARGET_STEP: f64 = 5.0;

#[cfg(test)]
mod tests {
    //! VO UI's `heaters.test.ts`, case for case.
    use super::*;
    use serde_json::json;

    fn r(min: f64, max: f64, locked: bool) -> TargetRange {
        TargetRange { min, max, locked }
    }

    #[test]
    fn target_range_cases() {
        // Keeps the nozzle within max_temp when QIDI reports a looser target_max_temp.
        assert_eq!(
            target_range(
                &json!({"min_temp": 0, "max_temp": 375, "target_min_temp": 0, "target_max_temp": 999}),
                None,
                0.0
            ),
            r(0.0, 375.0, false)
        );
        // Limits a Box heater to target_max_temp.
        assert_eq!(
            target_range(
                &json!({"min_temp": -100, "max_temp": 100, "target_min_temp": 0, "target_max_temp": 65}),
                None,
                0.0
            )
            .max,
            65.0
        );
        // Narrows a Box heater to its loaded filament limit.
        assert_eq!(target_range(&json!({"max_temp": 100, "target_max_temp": 65}), Some(50.0), 0.0).max, 50.0);
        // Locks a Box heater whose filament forbids heating, unless it is already heating.
        assert!(target_range(&json!({"max_temp": 100, "target_max_temp": 65}), Some(0.0), 0.0).locked);
        assert!(!target_range(&json!({"max_temp": 100, "target_max_temp": 65}), Some(0.0), 40.0).locked);
        // Raises the minimum to target_min_temp.
        assert_eq!(target_range(&json!({"min_temp": 0, "max_temp": 300, "target_min_temp": 40}), None, 0.0).min, 40.0);
    }

    #[test]
    fn target_error_cases() {
        let range = r(40.0, 65.0, false);
        // Always allows 0 to turn the heater off.
        assert!(target_ok(0.0, range));
        assert!(target_ok(0.0, TargetRange { locked: true, ..range }));
        // Refuses targets outside the range.
        assert!(!target_ok(30.0, range));
        assert!(!target_ok(70.0, range));
        assert!(target_ok(50.0, range));
        // Refuses any target while locked.
        assert!(!target_ok(50.0, TargetRange { locked: true, ..range }));
    }

    fn steps(target: f64, range: TargetRange, step: f64, start: f64) -> (Option<f64>, Option<f64>) {
        target_steps(target, range, step, start)
    }

    #[test]
    fn target_steps_cases() {
        let chamber = r(30.0, 68.0, false);
        let nozzle = r(0.0, 350.0, false);
        let s = |t: f64| steps(t, chamber, 5.0, 40.0);
        // Steps a chamber up to its highest target and back onto the grid.
        assert_eq!(s(65.0), (Some(60.0), Some(68.0)));
        assert_eq!(s(68.0), (Some(65.0), None));
        // Takes a target between stops to the next stop each way.
        assert_eq!(s(66.0), (Some(65.0), Some(68.0)));
        // Turns a heater at its lowest target off.
        assert_eq!(s(30.0), (Some(0.0), Some(35.0)));
        // Starts a heater that is off at its usual target, within the range.
        assert_eq!(s(0.0), (None, Some(40.0)));
        assert_eq!(steps(0.0, chamber, 5.0, 20.0).1, Some(30.0));
        assert_eq!(steps(0.0, chamber, 5.0, 90.0).1, Some(68.0));
        // Steps a nozzle whose lowest target is off.
        assert_eq!(steps(345.0, nozzle, 5.0, 200.0), (Some(340.0), Some(350.0)));
        assert_eq!(steps(5.0, nozzle, 5.0, 200.0), (Some(0.0), Some(10.0)));
        assert_eq!(steps(0.0, nozzle, 5.0, 200.0), (None, Some(200.0)));
        // Steps from a lowest target off the grid to the next multiple.
        assert_eq!(steps(33.0, r(33.0, 68.0, false), 5.0, 40.0), (Some(0.0), Some(35.0)));
        assert_eq!(steps(36.0, r(33.0, 68.0, false), 5.0, 40.0), (Some(35.0), Some(40.0)));
        // Steps by 1.
        assert_eq!(steps(65.0, chamber, 1.0, 40.0), (Some(64.0), Some(66.0)));
        assert_eq!(steps(67.0, chamber, 1.0, 40.0), (Some(66.0), Some(68.0)));
        assert_eq!(steps(31.0, chamber, 1.0, 40.0), (Some(30.0), Some(32.0)));
        // Does nothing with a locked heater that is off, and turns one already heating off.
        assert_eq!(steps(0.0, r(0.0, 0.0, true), 5.0, 40.0), (None, None));
        assert_eq!(steps(40.0, r(0.0, 0.0, false), 5.0, 40.0), (Some(0.0), None));
        // Brings a target above a Box filament limit down to the limit.
        let range = target_range(&json!({"max_temp": 100, "target_max_temp": 65}), Some(50.0), 60.0);
        assert_eq!(steps(60.0, range, 5.0, 40.0), (Some(50.0), None));
        assert_eq!(steps(50.0, range, 5.0, 40.0), (Some(45.0), None));
        // Goes up to the lowest target from below it.
        assert_eq!(s(20.0), (Some(0.0), Some(30.0)));
    }

    #[test]
    fn heater_commands_match_vo_ui() {
        assert_eq!(heater_gcode("extruder", 250.0), "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=250");
        assert_eq!(heater_gcode("heater_generic chamber", 0.0), "SET_HEATER_TEMPERATURE HEATER=chamber TARGET=0");
        assert_eq!(
            heater_gcode("heater_generic my heater", 40.0),
            "SET_HEATER_TEMPERATURE HEATER=\"my heater\" TARGET=40"
        );
        assert_eq!(start_target("extruder"), 200.0);
        assert_eq!(start_target("heater_bed"), 60.0);
        assert_eq!(start_target("heater_generic heater_box1"), 45.0);
        assert_eq!(start_target("heater_generic chamber"), 40.0);
    }
}
