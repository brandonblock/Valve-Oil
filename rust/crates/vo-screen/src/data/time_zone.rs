//! The printer's time zone from the status service (`GET api/time-zone`, `POST api/time-zone`): the zone, where it
//! came from, and every zone the printer knows, which Settings → About's Time zone page lists by region and place.

use serde_json::Value;
use std::cell::RefCell;
use std::collections::HashMap;
use vo_common::tz::{self, Zone};

/// The region `Etc/UTC` is listed under, after the named ones.
pub const UTC_REGION: &str = "UTC";

#[derive(Clone, Debug, PartialEq, Default)]
pub struct Info {
    pub zone: String,
    /// `lookup`, `browser`, or `operator` while the zone is still the one Valve Oil set.
    pub source: Option<String>,
    pub zones: Vec<String>,
}

/// The service's body, or None when it isn't one.
pub fn parse(v: &Value) -> Option<Info> {
    let zone = v["zone"].as_str().filter(|z| !z.is_empty())?.to_string();
    let zones = v["zones"].as_array()?.iter().filter_map(Value::as_str).map(String::from).collect();
    Some(Info { zone, source: v["source"].as_str().map(String::from), zones })
}

/// The region a zone is listed under: its first part, or UTC for `Etc/UTC` and `UTC`.
pub fn region(name: &str) -> &str {
    if tz::is_utc(Some(name)) {
        return UTC_REGION;
    }
    name.split_once('/').map_or(name, |(region, _)| region)
}

/// The regions to pick from: the named ones that have zones, in order, then UTC.
pub fn regions(zones: &[String]) -> Vec<&'static str> {
    let mut out: Vec<&'static str> =
        tz::REGIONS.iter().copied().filter(|r| zones.iter().any(|z| region(z) == *r)).collect();
    out.push(UTC_REGION);
    out
}

/// A region's zones, in the order the service lists them.
pub fn places<'z>(zones: &'z [String], of: &str) -> Vec<&'z str> {
    if of == UTC_REGION {
        return vec![tz::UTC];
    }
    zones.iter().map(String::as_str).filter(|z| region(z) == of && !tz::is_utc(Some(z))).collect()
}

/// A place as its row shows it: `Argentina / Buenos Aires` for `America/Argentina/Buenos_Aires`, `UTC` for UTC.
pub fn place(name: &str) -> String {
    if tz::is_utc(Some(name)) {
        return UTC_REGION.to_string();
    }
    let rest = name.split_once('/').map_or(name, |(_, rest)| rest);
    rest.replace('_', " ").replace('/', " / ")
}

/// A zone as the About row shows it: `America/New York`, `UTC` for UTC.
pub fn label(name: &str) -> String {
    if tz::is_utc(Some(name)) {
        return UTC_REGION.to_string();
    }
    name.replace('_', " ")
}

/// What Settings → About's Time zone has from the status service.
#[derive(Clone, Debug, Default)]
pub struct TimeZone {
    pub info: Option<Info>,
    /// The first answer came, or failed.
    pub loaded: bool,
    /// The status service has no time zone (an older Valve Oil).
    pub absent: bool,
    pub error: String,
    /// The zone being set.
    pub setting: Option<String>,
    /// The clock being picked (`zone`, `12`, or `24`), and the printer's refusal of the last pick.
    pub clock_setting: Option<String>,
    pub clock_error: String,
    /// Zones read for their clocks, kept while the screen runs.
    read: RefCell<HashMap<String, Option<Zone>>>,
}

impl TimeZone {
    /// From a state file's `time_zone` (`vo-screen render`).
    pub fn from_fixture(v: &Value) -> TimeZone {
        TimeZone { info: parse(v), loaded: true, ..TimeZone::default() }
    }

    /// The time at `epoch` in the zone `name`, as the clock shows it, or None when the printer doesn't know it.
    pub fn clock(&self, name: &str, epoch: f64, twelve: bool) -> Option<String> {
        let mut read = self.read.borrow_mut();
        let zone = read.entry(name.to_string()).or_insert_with(|| tz::zone(name)).as_ref()?;
        let time = epoch.floor() as i64;
        let (_, _, _, hour, minute, _) = tz::civil(time + zone.offset(time));
        Some(super::format::hour_minute(hour, minute, twelve))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn zones() -> Vec<String> {
        ["America/Argentina/Buenos_Aires", "America/Chicago", "Europe/Berlin", "Etc/UTC"]
            .iter()
            .map(|z| z.to_string())
            .collect()
    }

    #[test]
    fn reads_the_body() {
        let info = parse(&json!({"zone": "America/Chicago", "source": "lookup", "zones": zones()})).unwrap();
        assert_eq!(info.zone, "America/Chicago");
        assert_eq!(info.source.as_deref(), Some("lookup"));
        assert_eq!(info.zones.len(), 4);
        assert!(parse(&json!({"zone": "America/Chicago"})).is_none());
        assert!(parse(&json!({"zones": []})).is_none());
    }

    #[test]
    fn regions_and_places() {
        let zones = zones();
        assert_eq!(regions(&zones), vec!["America", "Europe", "UTC"]);
        assert_eq!(places(&zones, "America"), vec!["America/Argentina/Buenos_Aires", "America/Chicago"]);
        assert_eq!(places(&zones, "UTC"), vec!["Etc/UTC"]);
        assert_eq!(region("Etc/UTC"), "UTC");
        assert_eq!(place("America/Argentina/Buenos_Aires"), "Argentina / Buenos Aires");
        assert_eq!(place("Etc/UTC"), "UTC");
        assert_eq!(label("America/New_York"), "America/New York");
    }
}
