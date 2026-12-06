//! Heater targets as VO UI limits and steps them (`ui/src/components/control/heaters.ts` and `TargetStepper.tsx`):
//! QIDI's Klipper reports `target_min_temp` and `target_max_temp` for each heater, and a target stays within those
//! and the heater's `min_temp` and `max_temp`. 0 is off and always allowed.

use super::gcode;
use serde_json::Value;

/// The targets a heater accepts besides 0 (off).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct TargetRange {
    pub min: f64,
    pub max: f64,
    pub locked: bool,
}

/// `targetRange`: from the heater's configuration section, the Box filament limit for a Box heater, and its target.
pub fn target_range(config: Option<&Value>, box_limit: Option<f64>, target: f64) -> TargetRange {
    let field = |k: &str| config.and_then(|c| c.get(k)).and_then(Value::as_f64);
    let min_temp = field("min_temp").unwrap_or(0.0);
    let max_temp = field("max_temp").unwrap_or(500.0);
    let config_max = field("target_max_temp");
    let target_max = match box_limit {
        Some(limit) => Some(limit.min(config_max.unwrap_or(limit))),
        None => config_max,
    };
    let min = min_temp.max(field("target_min_temp").unwrap_or(min_temp));
    let max = max_temp.min(target_max.unwrap_or(max_temp));
    TargetRange { min, max, locked: target_max == Some(0.0) && target == 0.0 }
}

/// `targetSteps`: where a heater's − and + go from `target`, or None when that button does nothing. They step through
/// off (0), the lowest target, every multiple of `step` between, and the highest target; a target between stops goes
/// to the next stop each way, and + from off goes to `start` kept within the range.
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

/// `targetError`: why a target can't be set, or None when it can.
pub fn target_error(value: f64, range: TargetRange) -> Option<String> {
    if !value.is_finite() {
        return Some("Enter a number.".into());
    }
    if value == 0.0 {
        return None;
    }
    if range.locked || range.max <= 0.0 {
        return Some("This heater can’t be turned on with the filament loaded.".into());
    }
    if value < range.min {
        return Some(format!("Enter 0 or at least {} °C.", gcode::number(range.min)));
    }
    if value > range.max {
        return Some(format!("Enter 0 or at most {} °C.", gcode::number(range.max)));
    }
    None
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

/// `heaterGcode`: sets a heater's target; 0 turns it off.
pub fn heater_gcode(object: &str, target: f64) -> String {
    let name = object.strip_prefix("heater_generic ").unwrap_or(object);
    format!("SET_HEATER_TEMPERATURE HEATER={} TARGET={}", gcode::param(name), gcode::number(target))
}

/// JavaScript's `Math.round`: halves round up.
fn js_round(v: f64) -> f64 {
    (v + 0.5).floor()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn range(min: f64, max: f64, locked: bool) -> TargetRange {
        TargetRange { min, max, locked }
    }

    #[test]
    fn ranges() {
        let r = |v: Value| target_range(Some(&v), None, 0.0);
        assert_eq!(
            r(json!({"min_temp": 0, "max_temp": 375, "target_min_temp": 0, "target_max_temp": 999})),
            range(0.0, 375.0, false)
        );
        assert_eq!(
            r(json!({"min_temp": -100, "max_temp": 100, "target_min_temp": 0, "target_max_temp": 65})).max,
            65.0
        );
        assert_eq!(target_range(Some(&json!({"max_temp": 100, "target_max_temp": 65})), Some(50.0), 0.0).max, 50.0);
        assert!(target_range(Some(&json!({"max_temp": 100, "target_max_temp": 65})), Some(0.0), 0.0).locked);
        assert!(!target_range(Some(&json!({"max_temp": 100, "target_max_temp": 65})), Some(0.0), 40.0).locked);
        assert_eq!(r(json!({"min_temp": 0, "max_temp": 300, "target_min_temp": 40})).min, 40.0);
        assert_eq!(target_range(None, None, 0.0), range(0.0, 500.0, false));
    }

    #[test]
    fn errors() {
        let r = range(40.0, 65.0, false);
        assert_eq!(target_error(0.0, r), None);
        assert_eq!(target_error(0.0, range(40.0, 65.0, true)), None);
        assert!(target_error(30.0, r).is_some());
        assert!(target_error(70.0, r).is_some());
        assert_eq!(target_error(50.0, r), None);
        assert!(target_error(50.0, range(40.0, 65.0, true)).is_some());
    }

    /// VO UI's `targetSteps` table (`heaters.test.ts` on the target-stepping change), case for case.
    #[test]
    fn steps_match_vo_ui() {
        let chamber = range(30.0, 68.0, false);
        let nozzle = range(0.0, 350.0, false);
        let steps = |target: f64, r: TargetRange, step: f64, start: f64| target_steps(target, r, step, start);
        let s = |target: f64| steps(target, chamber, 5.0, 40.0);

        // A chamber up to its highest target and back onto the grid.
        assert_eq!(s(65.0), (Some(60.0), Some(68.0)));
        assert_eq!(s(68.0), (Some(65.0), None));
        // A target between stops to the next stop each way.
        assert_eq!(s(66.0), (Some(65.0), Some(68.0)));
        // A heater at its lowest target turns off.
        assert_eq!(s(30.0), (Some(0.0), Some(35.0)));
        // A heater that is off starts at its usual target, within the range.
        assert_eq!(s(0.0), (None, Some(40.0)));
        assert_eq!(steps(0.0, chamber, 5.0, 20.0).1, Some(30.0));
        assert_eq!(steps(0.0, chamber, 5.0, 90.0).1, Some(68.0));
        // A nozzle whose lowest target is off.
        assert_eq!(steps(345.0, nozzle, 5.0, 200.0), (Some(340.0), Some(350.0)));
        assert_eq!(steps(5.0, nozzle, 5.0, 200.0), (Some(0.0), Some(10.0)));
        assert_eq!(steps(0.0, nozzle, 5.0, 200.0), (None, Some(200.0)));
        // From a lowest target off the grid to the next multiple.
        assert_eq!(steps(33.0, range(33.0, 68.0, false), 5.0, 40.0), (Some(0.0), Some(35.0)));
        assert_eq!(steps(36.0, range(33.0, 68.0, false), 5.0, 40.0), (Some(35.0), Some(40.0)));
        // By 1.
        assert_eq!(steps(65.0, chamber, 1.0, 40.0), (Some(64.0), Some(66.0)));
        assert_eq!(steps(67.0, chamber, 1.0, 40.0), (Some(66.0), Some(68.0)));
        assert_eq!(steps(31.0, chamber, 1.0, 40.0), (Some(30.0), Some(32.0)));
        // A locked heater that is off does nothing, and one already heating turns off.
        assert_eq!(steps(0.0, range(0.0, 0.0, true), 5.0, 40.0), (None, None));
        assert_eq!(steps(40.0, range(0.0, 0.0, false), 5.0, 40.0), (Some(0.0), None));
        // A target above a Box filament limit comes down to the limit.
        let limited = target_range(Some(&json!({"max_temp": 100, "target_max_temp": 65})), Some(50.0), 60.0);
        assert_eq!(steps(60.0, limited, 5.0, 40.0), (Some(50.0), None));
        assert_eq!(steps(50.0, limited, 5.0, 40.0), (Some(45.0), None));
        // Up to the lowest target from below it.
        assert_eq!(s(20.0), (Some(0.0), Some(30.0)));
    }

    #[test]
    fn heater_commands_match_vo_ui() {
        assert_eq!(heater_gcode("extruder", 250.0), "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=250");
        assert_eq!(heater_gcode("heater_generic chamber", 0.0), "SET_HEATER_TEMPERATURE HEATER=chamber TARGET=0");
        assert_eq!(start_target("heater_generic heater_box1"), 45.0);
    }
}
