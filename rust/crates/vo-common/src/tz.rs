//! The printer's time zones, as Python's `zoneinfo` reads them: an IANA name is a zone when its TZif file under
//! `/usr/share/zoneinfo` reads, and the hour there comes from its transitions, then from the POSIX TZ string at the
//! file's end for times after the last one.
//!
//! The printer's own zone is the one `/etc/localtime` links to (`timedatectl set-timezone` makes that link), else the
//! name in `/etc/timezone` (installer/runtime/printer_time_zone.py reads it the same way). The C library reads
//! `/etc/localtime` once and keeps it, so a program that runs for days and must follow a change keeps a [`Local`].

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime};

use crate::paths::host;

pub const ZONEINFO: &str = "/usr/share/zoneinfo";
pub const LOCALTIME: &str = "/etc/localtime";
pub const TIMEZONE: &str = "/etc/timezone";
/// The zone a stock printer is on, and what the operator picks for UTC.
pub const UTC: &str = "Etc/UTC";
/// The regions of the zones an operator picks from, as the zone names start.
pub const REGIONS: [&str; 9] = [
    "Africa",
    "America",
    "Antarctica",
    "Asia",
    "Atlantic",
    "Australia",
    "Europe",
    "Indian",
    "Pacific",
];

/// `^[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){0,2}$` (update_window.ZONE_NAME).
pub fn plausible_name(name: &str) -> bool {
    let mut parts = name.split('/');
    let first = parts.next().unwrap_or("");
    let allowed = |byte: u8| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'+' | b'-');
    if !first.as_bytes().first().is_some_and(u8::is_ascii_alphabetic) || !first.bytes().all(allowed) {
        return false;
    }
    let rest: Vec<&str> = parts.collect();
    rest.len() <= 2 && rest.iter().all(|part| !part.is_empty() && part.bytes().all(allowed))
}

/// The zone named `name`, when the printer knows it (`update_window.zone`).
pub fn zone(name: &str) -> Option<Zone> {
    if !plausible_name(name) {
        return None;
    }
    let path = host(&format!("{ZONEINFO}/{name}"));
    if !path.is_file() {
        return None;
    }
    Zone::parse(&fs::read(path).ok()?)
}

/// Whether `name` is UTC as a stock printer has it: no zone at all, `Etc/UTC`, or `UTC`.
pub fn is_utc(name: Option<&str>) -> bool {
    matches!(name, None | Some("Etc/UTC") | Some("UTC"))
}

/// The zone name an `/etc/localtime` link's target names: what follows its last `zoneinfo/`, without `posix/` or
/// `right/`, when the printer knows that zone.
pub fn name_from_link(target: &str) -> Option<String> {
    let (_, name) = target.rsplit_once("zoneinfo/")?;
    let name = name
        .strip_prefix("posix/")
        .or_else(|| name.strip_prefix("right/"))
        .unwrap_or(name);
    zone(name).map(|_| name.to_string())
}

/// The printer's zone name: the `/etc/localtime` link's, else `/etc/timezone`'s, when the printer knows it.
pub fn printer_zone_name() -> Option<String> {
    zone_name_at(&host(LOCALTIME), &host(TIMEZONE))
}

fn zone_name_at(localtime: &Path, timezone: &Path) -> Option<String> {
    if let Ok(target) = fs::read_link(localtime) {
        if let Some(name) = name_from_link(&target.to_string_lossy()) {
            return Some(name);
        }
    }
    let text = fs::read_to_string(timezone).ok()?;
    let name = text.trim();
    zone(name).map(|_| name.to_string())
}

/// Every zone an operator picks from: the zones `zone.tab` lists in [`REGIONS`] (each place once, without the old
/// names kept for compatibility), or every zone file in those regions when there is no `zone.tab`, and [`UTC`]; sorted.
pub fn zone_names() -> Vec<String> {
    zone_names_in(&host(ZONEINFO))
}

fn zone_names_in(root: &Path) -> Vec<String> {
    let in_region = |name: &str| {
        name.split_once('/')
            .is_some_and(|(region, _)| REGIONS.contains(&region))
            && plausible_name(name)
            && root.join(name).is_file()
    };
    let mut names: Vec<String> = match fs::read_to_string(root.join("zone.tab")) {
        Ok(table) => table
            .lines()
            .filter(|line| !line.starts_with('#'))
            .filter_map(|line| line.split('\t').nth(2))
            .filter(|name| in_region(name))
            .map(str::to_string)
            .collect(),
        Err(_) => {
            let mut found = Vec::new();
            for region in REGIONS {
                walk(&root.join(region), region, &mut found);
            }
            found.retain(|name| in_region(name));
            found
        }
    };
    if root.join(UTC).is_file() {
        names.push(UTC.to_string());
    }
    names.sort();
    names.dedup();
    names
}

/// The regions whose usual clock is 12-hour: CLDR 49's `supplemental/timeData` regions whose `_preferred` is `h`.
pub const TWELVE_HOUR_REGIONS: [&str; 99] = [
    "AE", "AG", "AL", "AS", "AU", "BB", "BD", "BH", "BM", "BN", "BO", "BS", "BT", "CA", "CO", "CR", "CU", "CY", "DJ",
    "DM", "DO", "DZ", "EC", "EG", "EH", "ER", "ET", "FJ", "FM", "GD", "GH", "GM", "GR", "GT", "GU", "GY", "HK", "HN",
    "IN", "IQ", "JM", "JO", "KH", "KI", "KN", "KP", "KR", "KW", "KY", "LB", "LC", "LR", "LS", "LY", "MH", "MO", "MP",
    "MR", "MW", "MX", "MY", "NA", "NI", "NZ", "OM", "PA", "PE", "PG", "PH", "PK", "PR", "PS", "PW", "QA", "SA", "SB",
    "SD", "SG", "SL", "SO", "SS", "SV", "SY", "SZ", "TC", "TD", "TN", "TO", "TT", "TW", "UM", "US", "VC", "VE", "VG",
    "VI", "VU", "WS", "YE",
];

/// Whether `country`'s usual clock is 12-hour.
pub fn twelve_hour(country: &str) -> bool {
    TWELVE_HOUR_REGIONS.binary_search(&country).is_ok()
}

/// The country of the zone `name`, as `zone.tab` lists it, else the first `zone1970.tab` gives it; None for a zone
/// neither lists, such as UTC.
pub fn country(name: &str) -> Option<String> {
    country_in(&host(ZONEINFO), name)
}

fn country_in(root: &Path, name: &str) -> Option<String> {
    ["zone.tab", "zone1970.tab"].iter().find_map(|table| {
        let table = fs::read_to_string(root.join(table)).ok()?;
        table
            .lines()
            .filter(|line| !line.starts_with('#'))
            .find_map(|line| {
                let mut fields = line.split('\t');
                let codes = fields.next()?;
                (fields.nth(1)? == name).then(|| codes.split(',').next().unwrap_or("").to_string())
            })
            .filter(|code| code.len() == 2 && code.bytes().all(|byte| byte.is_ascii_uppercase()))
    })
}

fn walk(dir: &Path, prefix: &str, found: &mut Vec<String>) {
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let name = format!("{prefix}/{}", entry.file_name().to_string_lossy());
        match entry.file_type() {
            Ok(kind) if kind.is_dir() => walk(&entry.path(), &name, found),
            Ok(_) => found.push(name),
            Err(_) => {}
        }
    }
}

/// The printer's local zone for a program that keeps running: `/etc/localtime` is looked at again at most every
/// `every` (its link's target and its file's modification time, a `readlink` and a `stat`), and read again when either
/// changed. Without a zone it is UTC.
pub struct Local {
    path: PathBuf,
    every: Duration,
    checked: Option<Instant>,
    seen: Option<(Option<PathBuf>, Option<SystemTime>)>,
    zone: Option<Zone>,
}

impl Local {
    /// The printer's, looked at again every 30 s, so a clock redrawn each minute shows a change at its next minute.
    pub fn new() -> Local {
        Local::at(host(LOCALTIME), Duration::from_secs(30))
    }

    pub fn at(path: PathBuf, every: Duration) -> Local {
        Local {
            path,
            every,
            checked: None,
            seen: None,
            zone: None,
        }
    }

    /// The offset from UTC in seconds at `time`, seconds since 1970 in UTC.
    pub fn offset(&mut self, time: i64) -> i64 {
        let now = Instant::now();
        if self.checked.is_none_or(|at| now.duration_since(at) >= self.every) {
            self.checked = Some(now);
            let seen = (
                fs::read_link(&self.path).ok(),
                fs::metadata(&self.path).and_then(|meta| meta.modified()).ok(),
            );
            if self.seen.as_ref() != Some(&seen) {
                self.zone = fs::read(&self.path).ok().and_then(|bytes| Zone::parse(&bytes));
                self.seen = Some(seen);
            }
        }
        self.zone.as_ref().map_or(0, |zone| zone.offset(time))
    }
}

impl Default for Local {
    fn default() -> Local {
        Local::new()
    }
}

/// (year, month, day, hour, minute, weekday from 0 for Sunday) of `time`, seconds since 1970, as a clock on UTC reads.
pub fn civil(time: i64) -> (i64, u32, u32, u32, u32, u32) {
    let days = time.div_euclid(86_400);
    let seconds = time.rem_euclid(86_400);
    // Hinnant's civil_from_days.
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    let year = yoe + era * 400 + i64::from(month <= 2);
    let weekday = (days + 4).rem_euclid(7) as u32;
    (
        year,
        month,
        day,
        (seconds / 3600) as u32,
        (seconds % 3600 / 60) as u32,
        weekday,
    )
}

#[derive(Clone, Debug)]
pub struct Zone {
    transitions: Vec<i64>,
    /// The offset from UTC that starts at each transition.
    offsets: Vec<i64>,
    /// The offset before the first transition.
    before: i64,
    rule: Option<Rule>,
}

impl Zone {
    /// A zone from a TZif file's bytes.
    pub fn parse(bytes: &[u8]) -> Option<Zone> {
        let header = Header::read(bytes, 0)?;
        let mut zone = header.data(bytes, 44, 4)?;
        let mut end = 44 + header.length(4);
        if header.version >= b'2' {
            let second = Header::read(bytes, end)?;
            zone = second.data(bytes, end + 44, 8)?;
            end += 44 + second.length(8);
            if bytes.get(end) == Some(&b'\n') {
                let footer = &bytes[end + 1..];
                let close = footer.iter().position(|byte| *byte == b'\n')?;
                let text = std::str::from_utf8(&footer[..close]).ok()?;
                if !text.is_empty() {
                    zone.rule = Some(Rule::parse(text)?);
                }
            }
        }
        Some(zone)
    }

    /// The offset from UTC in seconds at `time`, seconds since 1970 in UTC.
    pub fn offset(&self, time: i64) -> i64 {
        match self.transitions.partition_point(|start| *start <= time) {
            0 if !self.transitions.is_empty() => self.before,
            count if count == self.transitions.len() && self.rule.is_some() => {
                self.rule.as_ref().map_or(self.before, |rule| rule.offset(time))
            }
            0 => self.before,
            count => self.offsets[count - 1],
        }
    }

    /// The hour of the day at `time` here.
    pub fn hour(&self, time: i64) -> u32 {
        ((time + self.offset(time)).rem_euclid(86_400) / 3600) as u32
    }
}

struct Header {
    version: u8,
    isutcnt: usize,
    isstdcnt: usize,
    leapcnt: usize,
    timecnt: usize,
    typecnt: usize,
    charcnt: usize,
}

impl Header {
    fn read(bytes: &[u8], at: usize) -> Option<Header> {
        let header = bytes.get(at..at + 44)?;
        if &header[..4] != b"TZif" {
            return None;
        }
        let count = |index: usize| {
            let start = 20 + index * 4;
            u32::from_be_bytes(header[start..start + 4].try_into().expect("4 bytes")) as usize
        };
        Some(Header {
            version: header[4],
            isutcnt: count(0),
            isstdcnt: count(1),
            leapcnt: count(2),
            timecnt: count(3),
            typecnt: count(4),
            charcnt: count(5),
        })
    }

    fn length(&self, time_size: usize) -> usize {
        self.timecnt * time_size
            + self.timecnt
            + self.typecnt * 6
            + self.charcnt
            + self.leapcnt * (time_size + 4)
            + self.isstdcnt
            + self.isutcnt
    }

    fn data(&self, bytes: &[u8], at: usize, time_size: usize) -> Option<Zone> {
        if self.typecnt == 0 {
            return None;
        }
        let body = bytes.get(at..at + self.length(time_size))?;
        let times = &body[..self.timecnt * time_size];
        let indexes = &body[self.timecnt * time_size..self.timecnt * (time_size + 1)];
        let types = &body[self.timecnt * (time_size + 1)..self.timecnt * (time_size + 1) + self.typecnt * 6];
        let transitions = times
            .chunks(time_size)
            .map(|chunk| match time_size {
                8 => i64::from_be_bytes(chunk.try_into().expect("8 bytes")),
                _ => i64::from(i32::from_be_bytes(chunk.try_into().expect("4 bytes"))),
            })
            .collect();
        let kinds: Vec<(i64, bool)> = types
            .chunks(6)
            .map(|chunk| {
                (
                    i64::from(i32::from_be_bytes(chunk[..4].try_into().expect("4 bytes"))),
                    chunk[4] != 0,
                )
            })
            .collect();
        let offsets = indexes
            .iter()
            .map(|index| kinds.get(*index as usize).map(|kind| kind.0))
            .collect::<Option<Vec<i64>>>()?;
        // Before the first transition: the first standard time, or the first type.
        let before = kinds.iter().find(|kind| !kind.1).unwrap_or(&kinds[0]).0;
        Some(Zone {
            transitions,
            offsets,
            before,
            rule: None,
        })
    }
}

/// A POSIX TZ string, such as `CST6CDT,M3.2.0,M11.1.0` or `<+09>-9`.
#[derive(Clone, Debug, PartialEq)]
struct Rule {
    standard: i64,
    daylight: Option<(i64, Date, i64, Date, i64)>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Date {
    /// `Mm.w.d`: day d (0 is Sunday) of week w (5 is the last) of month m.
    Month(u32, u32, u32),
    /// `Jn`: day n from 1, February 29 never counted.
    Julian(u32),
    /// `n`: day n from 0, February 29 counted.
    Day(u32),
}

impl Rule {
    fn parse(text: &str) -> Option<Rule> {
        let mut rest = text;
        name(&mut rest)?;
        // POSIX offsets are west of Greenwich; UTC offsets are east.
        let standard = -clock(&mut rest)?;
        if rest.is_empty() {
            return Some(Rule {
                standard,
                daylight: None,
            });
        }
        name(&mut rest)?;
        let daylight = if rest.starts_with(',') {
            standard + 3600
        } else {
            -clock(&mut rest)?
        };
        let mut rules = rest.strip_prefix(',')?.split(',');
        let (start, start_time) = date_time(rules.next()?)?;
        let (end, end_time) = date_time(rules.next()?)?;
        if rules.next().is_some() {
            return None;
        }
        Some(Rule {
            standard,
            daylight: Some((daylight, start, start_time, end, end_time)),
        })
    }

    fn offset(&self, time: i64) -> i64 {
        let Some((daylight, start, start_time, end, end_time)) = self.daylight else {
            return self.standard;
        };
        let year = year_of(time + self.standard);
        let begins = start.day(year) * 86_400 + start_time - self.standard;
        let ends = end.day(year) * 86_400 + end_time - daylight;
        let summer = if begins < ends {
            begins <= time && time < ends
        } else {
            !(ends <= time && time < begins)
        };
        if summer {
            daylight
        } else {
            self.standard
        }
    }
}

fn name(rest: &mut &str) -> Option<()> {
    if let Some(quoted) = rest.strip_prefix('<') {
        let close = quoted.find('>')?;
        *rest = &quoted[close + 1..];
        return Some(());
    }
    let length = rest.bytes().take_while(u8::is_ascii_alphabetic).count();
    if length < 3 {
        return None;
    }
    *rest = &rest[length..];
    Some(())
}

/// `[+-]hh[:mm[:ss]]` in seconds.
fn clock(rest: &mut &str) -> Option<i64> {
    let (sign, text) = match rest.as_bytes().first()? {
        b'-' => (-1, &rest[1..]),
        b'+' => (1, &rest[1..]),
        _ => (1, *rest),
    };
    let length = text
        .bytes()
        .take_while(|byte| byte.is_ascii_digit() || *byte == b':')
        .count();
    let mut seconds = 0;
    let mut parts = 0;
    for (index, part) in text[..length].split(':').enumerate() {
        if part.is_empty() || index > 2 {
            return None;
        }
        seconds += part.parse::<i64>().ok()? * [3600, 60, 1][index];
        parts += 1;
    }
    if parts == 0 {
        return None;
    }
    *rest = &text[length..];
    Some(sign * seconds)
}

fn date_time(text: &str) -> Option<(Date, i64)> {
    let (date, time) = match text.split_once('/') {
        Some((date, time)) => {
            let mut rest = time;
            let seconds = clock(&mut rest)?;
            if !rest.is_empty() {
                return None;
            }
            (date, seconds)
        }
        None => (text, 7200),
    };
    let date = if let Some(month) = date.strip_prefix('M') {
        let numbers: Vec<u32> = month.split('.').map(|part| part.parse().ok()).collect::<Option<_>>()?;
        match numbers[..] {
            [month, week, day] if (1..=12).contains(&month) && (1..=5).contains(&week) && day <= 6 => {
                Date::Month(month, week, day)
            }
            _ => return None,
        }
    } else if let Some(day) = date.strip_prefix('J') {
        Date::Julian(day.parse().ok().filter(|day| (1..=365).contains(day))?)
    } else {
        Date::Day(date.parse().ok().filter(|day| *day <= 365)?)
    };
    Some((date, time))
}

impl Date {
    /// The day it falls on in `year`, as days since 1970.
    fn day(self, year: i64) -> i64 {
        let january = days_from_civil(year, 1, 1);
        match self {
            Date::Julian(day) => {
                let day = i64::from(day);
                january + day - 1 + i64::from(leap(year) && day > 59)
            }
            Date::Day(day) => january + i64::from(day),
            Date::Month(month, week, weekday) => {
                let first = days_from_civil(year, month, 1);
                // 1970-01-01 was a Thursday (4).
                let first_weekday = (first + 4).rem_euclid(7);
                let mut day = first + (i64::from(weekday) - first_weekday).rem_euclid(7) + (i64::from(week) - 1) * 7;
                let next = if month == 12 {
                    days_from_civil(year + 1, 1, 1)
                } else {
                    days_from_civil(year, month + 1, 1)
                };
                while day >= next {
                    day -= 7;
                }
                day
            }
        }
    }
}

fn leap(year: i64) -> bool {
    year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
}

/// Days since 1970-01-01 (Howard Hinnant's days_from_civil).
fn days_from_civil(year: i64, month: u32, day: u32) -> i64 {
    let year = if month <= 2 { year - 1 } else { year };
    let era = year.div_euclid(400);
    let yoe = year - era * 400;
    let month = i64::from(month);
    let doy = (153 * (if month > 2 { month - 3 } else { month + 9 }) + 2) / 5 + i64::from(day) - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

fn year_of(time: i64) -> i64 {
    let days = time.div_euclid(86_400);
    // Hinnant's civil_from_days, the year only.
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    yoe + era * 400 + i64::from(mp >= 10)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(year: i64, month: u32, day: u32, hour: i64) -> i64 {
        days_from_civil(year, month, day) * 86_400 + hour * 3600
    }

    #[test]
    fn names_are_checked_before_a_file_is_read() {
        assert!(plausible_name("America/Chicago"));
        assert!(plausible_name("UTC"));
        assert!(plausible_name("America/Argentina/Buenos_Aires"));
        assert!(plausible_name("Etc/GMT+5"));
        assert!(!plausible_name("../../etc/passwd"));
        assert!(!plausible_name("/etc/passwd"));
        assert!(!plausible_name("America/"));
        assert!(!plausible_name("a/b/c/d"));
        assert!(!plausible_name("5am"));
        assert!(!plausible_name(""));
    }

    #[test]
    fn posix_rules_give_the_offset_through_the_year() {
        let chicago = Rule::parse("CST6CDT,M3.2.0,M11.1.0").unwrap();
        assert_eq!(chicago.offset(at(2026, 1, 15, 12)), -6 * 3600);
        assert_eq!(chicago.offset(at(2026, 7, 1, 12)), -5 * 3600);
        // 2026: DST from March 8 08:00 UTC to November 1 07:00 UTC.
        assert_eq!(chicago.offset(at(2026, 3, 8, 8) - 1), -6 * 3600);
        assert_eq!(chicago.offset(at(2026, 3, 8, 8)), -5 * 3600);
        assert_eq!(chicago.offset(at(2026, 11, 1, 7) - 1), -5 * 3600);
        assert_eq!(chicago.offset(at(2026, 11, 1, 7)), -6 * 3600);
        let sydney = Rule::parse("AEST-10AEDT,M10.1.0,M4.1.0/3").unwrap();
        assert_eq!(sydney.offset(at(2026, 1, 15, 0)), 11 * 3600);
        assert_eq!(sydney.offset(at(2026, 7, 15, 0)), 10 * 3600);
        assert_eq!(Rule::parse("<+09>-9").unwrap().offset(0), 9 * 3600);
        assert_eq!(Rule::parse("<-0330>3:30").unwrap().offset(0), -(3 * 3600 + 1800));
        let berlin = Rule::parse("CET-1CEST,M3.5.0,M10.5.0/3").unwrap();
        // 2026: the last Sunday of March is the 29th, of October the 25th.
        assert_eq!(berlin.offset(at(2026, 3, 29, 1) - 1), 3600);
        assert_eq!(berlin.offset(at(2026, 3, 29, 1)), 7200);
        assert_eq!(berlin.offset(at(2026, 10, 25, 1)), 3600);
        assert!(Rule::parse("X5").is_none());
        assert!(Rule::parse("EST5EDT,M13.1.0,M11.1.0").is_none());
    }

    /// A zoneinfo tree with `names`, each a copy of a UTC zone file, or nothing when the host has no zone files.
    fn tree(names: &[&str], table: Option<&str>) -> Option<tempdir::Dir> {
        let utc = fs::read("/usr/share/zoneinfo/Etc/UTC").ok()?;
        let dir = tempdir::Dir::new("vo-tz");
        for name in names {
            let path = dir.path().join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, &utc).unwrap();
        }
        if let Some(table) = table {
            fs::write(dir.path().join("zone.tab"), table).unwrap();
        }
        Some(dir)
    }

    mod tempdir {
        pub struct Dir(std::path::PathBuf);
        impl Dir {
            pub fn new(prefix: &str) -> Dir {
                use std::sync::atomic::{AtomicU32, Ordering};
                static COUNT: AtomicU32 = AtomicU32::new(0);
                let path = std::env::temp_dir().join(format!(
                    "{prefix}-{}-{}",
                    std::process::id(),
                    COUNT.fetch_add(1, Ordering::Relaxed)
                ));
                std::fs::create_dir_all(&path).unwrap();
                Dir(path)
            }
            pub fn path(&self) -> &std::path::Path {
                &self.0
            }
        }
        impl Drop for Dir {
            fn drop(&mut self) {
                let _ = std::fs::remove_dir_all(&self.0);
            }
        }
    }

    #[test]
    fn a_zone_has_its_country_from_zone_tab_else_zone1970_tab() {
        let dir = tempdir::Dir::new("vo-tz-country");
        fs::write(
            dir.path().join("zone.tab"),
            "# comment\nUS\t+415100-0873900\tAmerica/Chicago\tCentral\nDE\t+5230+01322\tEurope/Berlin\n",
        )
        .unwrap();
        fs::write(
            dir.path().join("zone1970.tab"),
            "#codes\tcoord\tTZ\nUS\t+415100-0873900\tAmerica/Chicago\nAU,AQ\t-3352+15113\tAustralia/Sydney\n",
        )
        .unwrap();
        assert_eq!(country_in(dir.path(), "America/Chicago").as_deref(), Some("US"));
        assert_eq!(country_in(dir.path(), "Europe/Berlin").as_deref(), Some("DE"));
        assert_eq!(country_in(dir.path(), "Australia/Sydney").as_deref(), Some("AU"));
        assert_eq!(country_in(dir.path(), "Etc/UTC"), None);
        assert_eq!(country_in(dir.path(), "UTC"), None);
        fs::remove_file(dir.path().join("zone.tab")).unwrap();
        fs::remove_file(dir.path().join("zone1970.tab")).unwrap();
        assert_eq!(country_in(dir.path(), "America/Chicago"), None);
    }

    #[test]
    fn the_twelve_hour_regions_are_sorted_and_cldrs() {
        assert!(TWELVE_HOUR_REGIONS.windows(2).all(|pair| pair[0] < pair[1]));
        for region in ["US", "CA", "AU", "IN", "PH", "NZ", "KR"] {
            assert!(twelve_hour(region), "{region}");
        }
        for region in ["GB", "DE", "FR", "JP", "BR", "IE", "CN", ""] {
            assert!(!twelve_hour(region), "{region}");
        }
    }

    #[test]
    fn the_list_is_zone_tab_in_the_regions_and_utc() {
        let names = [
            "America/Chicago",
            "America/Argentina/Cordoba",
            "America/Buenos_Aires",
            "Europe/Berlin",
            "Etc/UTC",
            "Etc/GMT+5",
            "US/Central",
            "posix/America/Chicago",
            "Arctic/Longyearbyen",
        ];
        let table =
            "# comment\nUS\t+415100-0873900\tAmerica/Chicago\tCentral\nAR\t-3124-06411\tAmerica/Argentina/Cordoba\n\
                     DE\t+5230+01322\tEurope/Berlin\nSJ\t+7800+01600\tArctic/Longyearbyen\nXX\t+0+0\tAsia/Nowhere\n";
        let Some(dir) = tree(&names, Some(table)) else { return };
        assert_eq!(
            zone_names_in(dir.path()),
            [
                "America/Argentina/Cordoba",
                "America/Chicago",
                "Etc/UTC",
                "Europe/Berlin"
            ]
        );
        // Without zone.tab, every file in the regions, the old names too.
        fs::remove_file(dir.path().join("zone.tab")).unwrap();
        assert_eq!(
            zone_names_in(dir.path()),
            [
                "America/Argentina/Cordoba",
                "America/Buenos_Aires",
                "America/Chicago",
                "Etc/UTC",
                "Europe/Berlin"
            ]
        );
    }

    #[test]
    fn the_printers_zone_is_the_links_then_etc_timezone() {
        if !std::path::Path::new("/usr/share/zoneinfo/America/Chicago").is_file() {
            return;
        }
        let dir = tempdir::Dir::new("vo-tz-etc");
        let (link, file) = (dir.path().join("localtime"), dir.path().join("timezone"));
        assert_eq!(zone_name_at(&link, &file), None);
        fs::write(&file, "Europe/Berlin\n").unwrap();
        assert_eq!(zone_name_at(&link, &file).as_deref(), Some("Europe/Berlin"));
        std::os::unix::fs::symlink("/usr/share/zoneinfo/America/Chicago", &link).unwrap();
        assert_eq!(zone_name_at(&link, &file).as_deref(), Some("America/Chicago"));
        assert_eq!(
            name_from_link("../usr/share/zoneinfo/posix/Asia/Tokyo").as_deref(),
            Some("Asia/Tokyo")
        );
        assert_eq!(name_from_link("/usr/share/zoneinfo/Nowhere/Here"), None);
        assert_eq!(name_from_link("/etc/hosts"), None);
        fs::write(&file, "Nowhere/Here\n").unwrap();
        fs::remove_file(&link).unwrap();
        assert_eq!(zone_name_at(&link, &file), None);
        assert!(is_utc(None) && is_utc(Some("Etc/UTC")) && is_utc(Some("UTC")));
        assert!(!is_utc(Some("Europe/London")));
    }

    #[test]
    fn local_time_follows_a_changed_link() {
        if !std::path::Path::new("/usr/share/zoneinfo/America/Chicago").is_file() {
            return;
        }
        let dir = tempdir::Dir::new("vo-tz-local");
        let link = dir.path().join("localtime");
        let mut local = Local::at(link.clone(), Duration::ZERO);
        let noon = at(2026, 1, 15, 12);
        assert_eq!(local.offset(noon), 0);
        std::os::unix::fs::symlink("/usr/share/zoneinfo/America/Chicago", &link).unwrap();
        assert_eq!(local.offset(noon), -6 * 3600);
        fs::remove_file(&link).unwrap();
        std::os::unix::fs::symlink("/usr/share/zoneinfo/Asia/Tokyo", &link).unwrap();
        assert_eq!(local.offset(noon), 9 * 3600);
        // Not looked at again until `every` has passed.
        let mut slow = Local::at(link.clone(), Duration::from_secs(3600));
        assert_eq!(slow.offset(noon), 9 * 3600);
        fs::remove_file(&link).unwrap();
        std::os::unix::fs::symlink("/usr/share/zoneinfo/America/Chicago", &link).unwrap();
        assert_eq!(slow.offset(noon), 9 * 3600);
    }

    #[test]
    fn civil_dates() {
        assert_eq!(civil(0), (1970, 1, 1, 0, 0, 4));
        assert_eq!(civil(at(2026, 12, 7, 14) + 32 * 60), (2026, 12, 7, 14, 32, 1));
        assert_eq!(civil(at(2024, 2, 29, 23)), (2024, 2, 29, 23, 0, 4));
        assert_eq!(civil(-1), (1969, 12, 31, 23, 59, 3));
    }

    #[test]
    fn the_hosts_zone_files_read_when_there_are_any() {
        let Ok(bytes) = fs::read("/usr/share/zoneinfo/America/Chicago") else {
            return;
        };
        let chicago = Zone::parse(&bytes).unwrap();
        assert_eq!(chicago.offset(at(2026, 1, 15, 12)), -6 * 3600);
        assert_eq!(chicago.offset(at(2026, 7, 1, 12)), -5 * 3600);
        assert_eq!(chicago.offset(at(2040, 7, 1, 12)), -5 * 3600);
        assert_eq!(chicago.offset(at(1950, 1, 1, 12)), -6 * 3600);
        assert_eq!(chicago.hour(at(2026, 1, 15, 12)), 6);
        assert!(Zone::parse(b"not a zone").is_none());
    }
}
