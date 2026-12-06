//! The printer's time zones, as Python's `zoneinfo` reads them: an IANA name is a zone when its TZif file under
//! `/usr/share/zoneinfo` reads, and the hour there comes from its transitions, then from the POSIX TZ string at the
//! file's end for times after the last one.

use std::fs;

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
    let path = vo_common::paths::host(&format!("/usr/share/zoneinfo/{name}"));
    if !path.is_file() {
        return None;
    }
    Zone::parse(&fs::read(path).ok()?)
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
    fn parse(bytes: &[u8]) -> Option<Zone> {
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
