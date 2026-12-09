//! Numbers and times worded as VO UI words them (`ui/src/lib/format.ts`, English strings).

/// `fmtDuration`: "4 h 05 m", "12 min", "30 s", or "—".
pub fn duration(seconds: f64) -> String {
    if !seconds.is_finite() || seconds < 0.0 {
        return "—".into();
    }
    let s = seconds.round() as u64;
    let (h, m) = (s / 3600, (s % 3600) / 60);
    if h > 0 {
        format!("{h} h {m:02} m")
    } else if m > 0 {
        format!("{m} min")
    } else {
        format!("{s} s")
    }
}

/// `fmtAgo`: how long before `now` an epoch time was.
pub fn ago(epoch: f64, now: f64) -> String {
    let d = now - epoch;
    if d < 90.0 {
        "just now".into()
    } else if d < 3600.0 {
        format!("{} min ago", (d / 60.0).round())
    } else if d < 86400.0 {
        format!("{} h ago", (d / 3600.0).round())
    } else if d < 86400.0 * 14.0 {
        let n = (d / 86400.0).round();
        if n == 1.0 {
            "1 day ago".into()
        } else {
            format!("{n} days ago")
        }
    } else {
        let (y, mo, day, _, _) = local_time(epoch);
        format!("{mo}/{day}/{y}")
    }
}

/// `displayName`: a file's name without folders and without `.gcode` or `.gcode.3mf`.
pub fn display_name(path: &str) -> String {
    let base = path.rsplit('/').next().unwrap_or(path);
    let lower = base.to_ascii_lowercase();
    for ext in [".gcode.3mf", ".gcode"] {
        if lower.ends_with(ext) {
            return base[..base.len() - ext.len()].to_string();
        }
    }
    base.to_string()
}

/// A weight in grams as VO UI's Spoolman card shows it: "412 g", "1 kg", "1.2 kg".
pub fn weight(grams: f64) -> String {
    if grams >= 1000.0 {
        let kg = grams / 1000.0;
        if (kg - kg.round()).abs() < 0.05 {
            format!("{} kg", kg.round())
        } else {
            format!("{kg:.1} kg")
        }
    } else {
        format!("{} g", grams.round())
    }
}

/// Seconds since the epoch now.
pub fn now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

/// The printer's zone, followed when it changes (the C library's `localtime_r` reads `/etc/localtime` once and keeps it).
static LOCAL: std::sync::Mutex<Option<vo_common::tz::Local>> = std::sync::Mutex::new(None);

/// The printer's offset from UTC in seconds at `time`.
fn local_offset(time: i64) -> i64 {
    let mut local = LOCAL.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    local.get_or_insert_with(vo_common::tz::Local::new).offset(time)
}

/// Look at `/etc/localtime` again at the next local time, as after setting the zone.
pub fn zone_changed() {
    *LOCAL.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = None;
}

/// Local (year, month, day, hour, minute) of an epoch time, by the printer's time zone (`/etc/localtime`).
pub fn local_time(epoch: f64) -> (i32, u32, u32, u32, u32) {
    let time = epoch.floor() as i64;
    let (year, month, day, hour, minute, _) = vo_common::tz::civil(time + local_offset(time));
    (year as i32, month, day, hour, minute)
}

/// The clock: "14:32" on a 24-hour printer, as the mockups show it, and "2:32 PM" on a 12-hour one.
pub fn clock(epoch: f64, twelve: bool) -> String {
    let (_, _, _, h, m) = local_time(epoch);
    hour_minute(h, m, twelve)
}

/// An hour and minute on the printer's clock.
pub fn hour_minute(h: u32, m: u32, twelve: bool) -> String {
    if !twelve {
        return format!("{h}:{m:02}");
    }
    let half = if h < 12 { "AM" } else { "PM" };
    let h = if h.is_multiple_of(12) { 12 } else { h % 12 };
    format!("{h}:{m:02} {half}")
}

/// Seconds until the local minute changes after `epoch`, for waking the clock.
pub fn to_next_minute(epoch: f64) -> f64 {
    60.0 - epoch.rem_euclid(60.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn both_clocks() {
        assert_eq!(hour_minute(14, 32, false), "14:32");
        assert_eq!(hour_minute(9, 5, false), "9:05");
        assert_eq!(hour_minute(0, 0, false), "0:00");
        assert_eq!(hour_minute(14, 32, true), "2:32 PM");
        assert_eq!(hour_minute(9, 5, true), "9:05 AM");
        assert_eq!(hour_minute(0, 0, true), "12:00 AM");
        assert_eq!(hour_minute(12, 0, true), "12:00 PM");
        assert_eq!(hour_minute(23, 59, true), "11:59 PM");
    }

    #[test]
    fn durations() {
        assert_eq!(duration(4.0 * 3600.0 + 5.0 * 60.0 + 10.0), "4 h 05 m");
        assert_eq!(duration(12.0 * 60.0 + 3.0), "12 min");
        assert_eq!(duration(30.0), "30 s");
        assert_eq!(duration(-1.0), "—");
    }

    #[test]
    fn agos() {
        assert_eq!(ago(1000.0, 1030.0), "just now");
        assert_eq!(ago(0.0, 600.0), "10 min ago");
        assert_eq!(ago(0.0, 7200.0), "2 h ago");
        assert_eq!(ago(0.0, 86400.0), "1 day ago");
        assert_eq!(ago(0.0, 2.2 * 86400.0), "2 days ago");
    }

    #[test]
    fn names_and_weights() {
        assert_eq!(display_name("sub/planter_ribbed.gcode"), "planter_ribbed");
        assert_eq!(display_name("a.gcode.3mf"), "a");
        assert_eq!(display_name("notes.txt"), "notes.txt");
        assert_eq!(weight(412.4), "412 g");
        assert_eq!(weight(1000.0), "1 kg");
        assert_eq!(weight(1250.0), "1.2 kg");
    }
}
