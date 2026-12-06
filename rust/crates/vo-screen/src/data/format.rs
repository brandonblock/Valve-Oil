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

/// Local (year, month, day, hour, minute) of an epoch time, by the printer's time zone (`/etc/localtime`).
pub fn local_time(epoch: f64) -> (i32, u32, u32, u32, u32) {
    #[allow(deprecated)] // 64-bit on every 64-bit target, musl included.
    let t = epoch as libc::time_t;
    // SAFETY: localtime_r only writes the tm it is given; a zeroed tm is a valid starting value.
    let mut tm: libc::tm = unsafe { std::mem::zeroed() };
    let ok = unsafe { !libc::localtime_r(&t, &mut tm).is_null() };
    if !ok {
        return (1970, 1, 1, 0, 0);
    }
    (tm.tm_year + 1900, tm.tm_mon as u32 + 1, tm.tm_mday as u32, tm.tm_hour as u32, tm.tm_min as u32)
}

/// The clock as the mockups show it: 24-hour "14:32".
pub fn clock(epoch: f64) -> String {
    let (_, _, _, h, m) = local_time(epoch);
    format!("{h}:{m:02}")
}

/// Seconds until the local minute changes after `epoch`, for waking the clock.
pub fn to_next_minute(epoch: f64) -> f64 {
    60.0 - epoch.rem_euclid(60.0)
}

#[cfg(test)]
mod tests {
    use super::*;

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
