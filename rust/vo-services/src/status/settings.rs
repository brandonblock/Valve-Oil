//! Automatic updates: the enrollment marker the update check reads, experimental updates, the update window, read in
//! the printer's time zone, how often the check asks GitHub for a new release (installer/runtime/update_window.py owns
//! that file), and the builds the last check recorded.

use std::fs::{self, OpenOptions};
use std::io;
use std::os::unix::fs::OpenOptionsExt;

use serde_json::{json, Map, Value};
use vo_common::{files, pyjson};

use super::time_zone;
use super::util::{host, plain_file, read_json, replace_file, text, unix_time, Object, MAX_BODY, MAX_STATUS_BYTES};
use vo_common::tz;

pub const ENROLLMENT_FILE: &str = "/home/qidi/printer_data/.vo_auto_update_enrolled";
pub const SETTINGS_FILE: &str = "/home/qidi/printer_data/.vo_auto_update_settings.json";
pub const STATE_FILE: &str = "/home/qidi/printer_data/config/vo_auto_update_state.json";
pub const EXPERIMENTAL_FILE: &str = "/home/qidi/printer_data/.vo_experimental_updates";
const OUTSIDE_WINDOW: &str = "it's outside the update window";
/// How often the update check may ask GitHub for a new release, in hours (update_window.CHECK_HOURS), and the default.
pub const CHECK_HOURS: [i64; 6] = [1, 6, 12, 24, 168, 720];
pub const DEFAULT_CHECK_HOURS: i64 = 6;
/// The update feeds, and how the support issue names an install from each.
pub const INSTALL_SOURCES: [(&str, &str); 2] = [
    ("release", "Release install command from the README"),
    ("dev", "Dev prerelease"),
];

pub fn install_source(channel: Option<&str>) -> Option<&'static str> {
    INSTALL_SOURCES
        .iter()
        .find(|(name, _)| Some(*name) == channel)
        .map(|(_, label)| *label)
}

pub fn auto_update_enabled() -> bool {
    plain_file(&host(ENROLLMENT_FILE))
}

/// Write or remove the enrollment marker, as auto_update.py does; the check reads it at its next run.
pub fn set_auto_update(enabled: bool) -> io::Result<()> {
    if enabled {
        replace_file(&host(ENROLLMENT_FILE), "1\n", 0o600)
    } else {
        files::remove(&host(ENROLLMENT_FILE))
    }
}

pub fn experimental_updates() -> bool {
    host(EXPERIMENTAL_FILE).is_file()
}

pub fn set_experimental_updates(enabled: bool) -> io::Result<()> {
    // Separate from checksum state: an older stable installer can rewrite that file.
    let path = host(EXPERIMENTAL_FILE);
    if enabled {
        let marker = OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o644)
            .open(&path)?;
        let now = std::time::SystemTime::now();
        marker.set_times(fs::FileTimes::new().set_accessed(now).set_modified(now))?;
        marker.sync_all()?;
        files::sync_folder(&path)
    } else {
        files::remove(&path)
    }
}

/// The builds the last check recorded.
pub fn builds() -> Option<Object> {
    match read_json(STATE_FILE, MAX_STATUS_BYTES) {
        Some(Value::Object(data)) => Some(data),
        _ => None,
    }
}

/// The installed build, the `selected` feed's build at the last check, and whether that check read the selected feed.
pub fn update_builds(
    builds: Option<&Object>,
    version: Option<&str>,
    selected: &str,
) -> (Option<String>, Option<String>, Option<bool>) {
    let Some(data) = builds else {
        return (None, None, None);
    };
    let installed = match version {
        Some(version) if data.get("installed_version") == Some(&json!(version)) => {
            text(data.get("installed_checksum")).or_else(|| text(data.get("installed_build_id")))
        }
        _ => None,
    };
    let checked = data
        .get("available_channel")
        .and_then(Value::as_str)
        .filter(|channel| install_source(Some(channel)).is_some());
    let available = if checked == Some(selected) {
        text(data.get("available_checksum"))
    } else {
        None
    };
    (
        installed,
        available.filter(|available| available.chars().count() == 64),
        checked.map(|checked| checked == selected),
    )
}

/// A posted or saved window, `{"start", "end"}` in whole hours that differ, or None; Err for anything else.
pub fn window_from(value: Option<&Value>) -> Result<Option<(i64, i64)>, &'static str> {
    let map = match value {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::Object(map)) if map.len() == 2 && map.contains_key("start") && map.contains_key("end") => map,
        _ => return Err("Expected \"window\" to be {\"start\": <hour>, \"end\": <hour>} or null."),
    };
    let hour = |name: &str| {
        map.get(name)
            .and_then(Value::as_i64)
            .filter(|hour| (0..=23).contains(hour))
    };
    let (Some(start), Some(end)) = (hour("start"), hour("end")) else {
        return Err("The window's hours must be whole hours from 0 to 23.");
    };
    if start == end {
        return Err("The window must start and end at different hours.");
    }
    Ok(Some((start, end)))
}

/// A posted `check_hours`, one of CHECK_HOURS; Err for anything else.
pub fn check_hours_from(value: Option<&Value>) -> Result<i64, &'static str> {
    value
        .and_then(Value::as_i64)
        .filter(|hours| CHECK_HOURS.contains(hours))
        .ok_or("Expected \"check_hours\" to be 1, 6, 12, 24, 168, or 720.")
}

/// The window, the printer's time zone it is read in with where that came from, and how often the check asks GitHub.
#[derive(Clone, Debug, PartialEq)]
pub struct UpdateSettings {
    pub window: Option<(i64, i64)>,
    pub timezone: Option<String>,
    pub timezone_source: Option<String>,
    pub check_hours: i64,
}

impl UpdateSettings {
    pub fn read() -> UpdateSettings {
        let data = match read_json(SETTINGS_FILE, MAX_BODY) {
            Some(Value::Object(data)) => data,
            _ => Object::new(),
        };
        let window = window_from(data.get("window")).unwrap_or(None);
        let check_hours = check_hours_from(data.get("check_hours")).unwrap_or(DEFAULT_CHECK_HOURS);
        let timezone = time_zone::current();
        UpdateSettings {
            window,
            timezone_source: time_zone::source(&timezone),
            timezone: Some(timezone),
            check_hours,
        }
    }

    pub fn window_value(&self) -> Value {
        match self.window {
            Some((start, end)) => json!({"start": start, "end": end}),
            None => Value::Null,
        }
    }

    /// The fields as the status's auto_update block has them.
    pub fn fields(&self) -> Map<String, Value> {
        let mut map = Map::new();
        map.insert("window".into(), self.window_value());
        map.insert("timezone".into(), json!(self.timezone));
        map.insert("timezone_source".into(), json!(self.timezone_source));
        map.insert("check_hours".into(), json!(self.check_hours));
        map
    }

    /// Save the window and how often to ask GitHub for the update check, sorted and indented as update_window.py writes
    /// the file.
    pub fn save(&self) -> io::Result<()> {
        let saved = json!({"window": self.window_value(), "check_hours": self.check_hours});
        let text = pyjson::dumps_indented(&saved, 2, true) + "\n";
        replace_file(&host(SETTINGS_FILE), &text, 0o644)
    }

    /// Whether now is inside the window (true without one).
    pub fn in_window(&self) -> bool {
        let Some((start, end)) = self.window else {
            return true;
        };
        let now = unix_time().floor() as i64;
        let hour = match self.timezone.as_deref().and_then(tz::zone) {
            Some(zone) => i64::from(zone.hour(now)),
            None => now.rem_euclid(86_400) / 3600,
        };
        if start < end {
            start <= hour && hour < end
        } else {
            hour >= start || hour < end
        }
    }

    pub fn blocker(&self) -> Value {
        let (start, end) = self.window.unwrap_or((0, 0));
        json!({
            "code": "outside_window",
            "message": format!("{OUTSIDE_WINDOW}, {start:02}:00–{end:02}:00 {}", self.timezone.as_deref().unwrap_or("UTC")),
        })
    }

    /// How the service's log names the window, as Python wrote the dict.
    pub fn window_text(&self) -> String {
        match self.window {
            Some((start, end)) => format!("{{'start': {start}, 'end': {end}}}"),
            None => "None".into(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn windows_are_checked_as_posted() {
        assert_eq!(window_from(None), Ok(None));
        assert_eq!(window_from(Some(&json!({"start": 22, "end": 6}))), Ok(Some((22, 6))));
        assert!(window_from(Some(&json!({"start": 2, "end": 2})))
            .unwrap_err()
            .contains("different"));
        assert!(window_from(Some(&json!({"start": 2.0, "end": 3})))
            .unwrap_err()
            .contains("whole hours"));
        assert!(window_from(Some(&json!({"start": true, "end": 3})))
            .unwrap_err()
            .contains("whole hours"));
        assert!(window_from(Some(&json!({"start": 2, "end": 24})))
            .unwrap_err()
            .contains("whole hours"));
        assert!(window_from(Some(&json!([2, 5]))).unwrap_err().starts_with("Expected"));
        assert!(window_from(Some(&json!({"start": 2, "end": 3, "x": 1})))
            .unwrap_err()
            .starts_with("Expected"));
    }

    #[test]
    fn check_hours_are_one_of_the_choices() {
        assert_eq!(check_hours_from(Some(&json!(168))), Ok(168));
        for value in [json!(2), json!(6.0), json!("6"), json!(true), Value::Null] {
            assert!(check_hours_from(Some(&value)).is_err(), "{value}");
        }
        assert!(check_hours_from(None).is_err());
    }

    #[test]
    fn the_blocker_names_the_window_and_zone() {
        let settings = UpdateSettings {
            window: Some((2, 5)),
            timezone: None,
            timezone_source: None,
            check_hours: DEFAULT_CHECK_HOURS,
        };
        assert_eq!(
            settings.blocker()["message"],
            "it's outside the update window, 02:00–05:00 UTC"
        );
        assert_eq!(settings.window_text(), "{'start': 2, 'end': 5}");
    }
}
