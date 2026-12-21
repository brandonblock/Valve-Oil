//! A print scheduled to start later (`installer/klipper/extras/print_schedule.py`): the print options' Later, chosen as
//! a date and a time on the printer's clock up to [`MAX_AHEAD`] ahead, and Home's scheduled print and the notice of one
//! that didn't start.

use super::format;
use super::i18n::Language;
use super::printer::Printer;
use super::saver::local_day;

/// Valve Oil's print schedule: `file` ("" with nothing scheduled), `at` in seconds since the epoch, and `notice`.
pub const OBJECT: &str = "vo_print_schedule";
/// How far ahead a print may be scheduled, as the printer allows (`MAX_AHEAD`).
pub const MAX_AHEAD: f64 = 7.0 * 24.0 * 3600.0;
/// The minute stepper's step.
pub const MINUTE_STEP: u32 = 5;

/// The print scheduled now.
#[derive(Clone, Debug, PartialEq)]
pub struct Scheduled {
    pub file: String,
    pub at: f64,
}

/// Why a scheduled print was dropped without the operator cancelling it.
#[derive(Clone, Debug, PartialEq)]
pub enum Reason {
    PrintStarted,
    Missed,
    /// Klipper refused the start until the time ran out, with its message.
    Failed,
}

/// A scheduled print that didn't start, shown until the operator dismisses it. A reason the screen doesn't know shows
/// none, as in VO UI.
#[derive(Clone, Debug, PartialEq)]
pub struct Notice {
    pub file: String,
    pub at: f64,
    pub reason: Reason,
    pub message: String,
}

pub fn scheduled(p: &Printer) -> Option<Scheduled> {
    let file = p.text(OBJECT, "file");
    let at = p.num(OBJECT, "at")?;
    (!file.is_empty()).then(|| Scheduled { file: file.to_string(), at })
}

pub fn notice(p: &Printer) -> Option<Notice> {
    let n = p.get(OBJECT, "notice");
    let file = n["file"].as_str().filter(|f| !f.is_empty())?;
    let reason = match n["reason"].as_str() {
        Some("print_started") => Reason::PrintStarted,
        Some("missed") => Reason::Missed,
        Some("failed") => Reason::Failed,
        _ => return None,
    };
    Some(Notice {
        file: file.to_string(),
        at: n["at"].as_f64().unwrap_or(0.0),
        reason,
        message: n["message"].as_str().unwrap_or("").to_string(),
    })
}

impl Notice {
    /// The line under the notice: why it didn't start, or Klipper's message as it is.
    pub fn reason_text(&self, language: Language) -> String {
        match self.reason {
            Reason::PrintStarted => language.select("Another print started first.", "Сначала началась другая печать."),
            Reason::Missed => language.select(
                "The printer was off or Klipper was stopped at that time.",
                "В это время принтер был выключен или Klipper был остановлен.",
            ),
            Reason::Failed => self.message.as_str(),
        }
        .to_string()
    }
}

/// A start time chosen in the print options: a local day (days since 1970-01-01), an hour, and a minute.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct When {
    pub day: i64,
    pub hour: u32,
    pub minute: u32,
}

impl When {
    /// The next whole hour after `now`.
    pub fn next_hour(now: f64) -> When {
        let (_, _, _, hour, _) = format::local_time(now);
        let day = local_day(now);
        if hour >= 23 {
            When { day: day + 1, hour: 0, minute: 0 }
        } else {
            When { day, hour: hour + 1, minute: 0 }
        }
    }

    /// Seconds since the epoch.
    pub fn epoch(&self) -> f64 {
        format::local_epoch(self.day, self.hour, self.minute)
    }

    /// Whether the printer takes it at `now`: later than now and at most [`MAX_AHEAD`] ahead.
    pub fn allowed(&self, now: f64) -> bool {
        let at = self.epoch();
        at > now && at <= now + MAX_AHEAD
    }

    /// The day a step down or up goes to, from today to 7 days ahead, or None at either end.
    pub fn day_step(&self, now: f64, up: bool) -> Option<i64> {
        let today = local_day(now);
        let day = if up { self.day + 1 } else { self.day - 1 };
        (today..=today + 7).contains(&day).then_some(day)
    }

    pub fn hour_step(&self, up: bool) -> Option<u32> {
        if up {
            (self.hour < 23).then_some(self.hour + 1)
        } else {
            self.hour.checked_sub(1)
        }
    }

    /// The minute a step goes to, in [`MINUTE_STEP`]s; a minute between steps goes to the step beside it.
    pub fn minute_step(&self, up: bool) -> Option<u32> {
        let below = self.minute / MINUTE_STEP * MINUTE_STEP;
        if up {
            let next = below + MINUTE_STEP;
            (next < 60).then_some(next)
        } else if below < self.minute {
            Some(below)
        } else {
            self.minute.checked_sub(MINUTE_STEP)
        }
    }
}

const WEEKDAYS: [[&str; 7]; 6] = [
    ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
    ["вс", "пн", "вт", "ср", "чт", "пт", "сб"],
    ["V", "H", "K", "Sze", "Cs", "P", "Szo"],
    ["日", "一", "二", "三", "四", "五", "六"],
    ["日", "月", "火", "水", "木", "金", "土"],
    ["dim.", "lun.", "mar.", "mer.", "jeu.", "ven.", "sam."],
];
const MONTHS_EN: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTHS_RU: [&str; 12] =
    ["янв.", "февр.", "мар.", "апр.", "мая", "июн.", "июл.", "авг.", "сент.", "окт.", "нояб.", "дек."];
const MONTHS_HU: [&str; 12] =
    ["jan.", "febr.", "márc.", "ápr.", "máj.", "jún.", "júl.", "aug.", "szept.", "okt.", "nov.", "dec."];
const MONTHS_FR: [&str; 12] =
    ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];

/// A local day with its weekday, for Later's date: "Mon, Dec 21".
pub fn day_text(day: i64, language: Language) -> String {
    let (_, month, date, _, _, _) = vo_common::tz::civil(day * 86400);
    let month = month.clamp(1, 12) as usize - 1;
    // 1970-01-01 was a Thursday.
    let weekday = (day + 4).rem_euclid(7) as usize;
    match language {
        Language::English => format!("{}, {} {date}", WEEKDAYS[0][weekday], MONTHS_EN[month]),
        Language::Russian => format!("{}, {date} {}", WEEKDAYS[1][weekday], MONTHS_RU[month]),
        Language::Hungarian => format!("{} {date}., {}", MONTHS_HU[month], WEEKDAYS[2][weekday]),
        Language::Chinese => format!("{}月{date}日 周{}", month + 1, WEEKDAYS[3][weekday]),
        Language::Japanese => format!("{}月{date}日({})", month + 1, WEEKDAYS[4][weekday]),
        Language::French => format!("{} {date} {}", WEEKDAYS[5][weekday], MONTHS_FR[month]),
    }
}

/// A start time on the printer's clock, its date and its time, as VO UI's `fmtDayTime` gives it: "Dec 21, 3:00 PM".
pub fn when_text(epoch: f64, twelve: bool, language: Language) -> String {
    let (_, month, date, hour, minute) = format::local_time(epoch);
    let m = month.clamp(1, 12) as usize - 1;
    let time = format::hour_minute(hour, minute, twelve, language);
    match language {
        Language::English => format!("{} {date}, {time}", MONTHS_EN[m]),
        Language::Russian => format!("{date} {}, {time}", MONTHS_RU[m]),
        Language::Hungarian => format!("{} {date}. {time}", MONTHS_HU[m]),
        Language::Chinese | Language::Japanese => format!("{}月{date}日 {time}", m + 1),
        Language::French => format!("{date} {} à {time}", MONTHS_FR[m]),
    }
}

/// The hour stepper's value: "3 PM" on a 12-hour clock, "15" on a 24-hour one.
pub fn hour_text(hour: u32, twelve: bool, language: Language) -> String {
    if twelve {
        format::hour(hour, true, language)
    } else {
        format!("{hour:02}")
    }
}

/// The minute stepper's value: ":05".
pub fn minute_text(minute: u32) -> String {
    format!(":{minute:02}")
}

/// Under Later when a print is already scheduled.
pub fn replaces_text(s: &Scheduled, twelve: bool, language: Language) -> String {
    let file = format::display_name(&s.file);
    let time = when_text(s.at, twelve, language);
    match language {
        Language::English => format!("Replaces {file}, scheduled for {time}."),
        Language::Russian => format!("Заменит печать {file}, запланированную на {time}."),
        Language::Hungarian => format!("Lecseréli a(z) {time} időpontra ütemezett {file} nyomtatást."),
        Language::Chinese => format!("将替换已预约在 {time} 开始的 {file}。"),
        Language::Japanese => format!("{time} に予約済みの {file} を置き換えます。"),
        Language::French => format!("Remplace {file}, programmé pour le {time}."),
    }
}

/// The toast once a print is scheduled.
pub fn will_start_text(file: &str, at: f64, twelve: bool, language: Language) -> String {
    let file = format::display_name(file);
    let time = when_text(at, twelve, language);
    match language {
        Language::English => format!("{file} will start {time}."),
        Language::Russian => format!("Печать {file} начнётся {time}."),
        Language::Hungarian => format!("{file} indul: {time}."),
        Language::Chinese => format!("{file} 将于 {time} 开始。"),
        Language::Japanese => format!("{file} は {time} に開始します。"),
        Language::French => format!("{file} démarrera le {time}."),
    }
}

/// Home's line under the scheduled file.
pub fn starts_text(at: f64, twelve: bool, language: Language) -> String {
    let time = when_text(at, twelve, language);
    match language {
        Language::English => format!("Starts {time}"),
        Language::Russian => format!("Начало: {time}"),
        Language::Hungarian => format!("Indul: {time}"),
        Language::Chinese => format!("{time} 开始"),
        Language::Japanese => format!("{time} に開始"),
        Language::French => format!("Démarre le {time}"),
    }
}

/// Home's notice of a scheduled print that didn't start.
pub fn didnt_start_text(n: &Notice, twelve: bool, language: Language) -> String {
    let file = format::display_name(&n.file);
    let time = when_text(n.at, twelve, language);
    match language {
        Language::English => format!("{file} didn't start at {time}."),
        Language::Russian => format!("Печать {file} не запустилась в {time}."),
        Language::Hungarian => format!("{file} nem indult el ekkor: {time}."),
        Language::Chinese => format!("{file} 未能在 {time} 开始。"),
        Language::Japanese => format!("{file} は {time} に開始されませんでした。"),
        Language::French => format!("{file} n’a pas démarré le {time}."),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn printer(status: serde_json::Value) -> Printer {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": [OBJECT]}));
        p.merge(&json!({ OBJECT: status }));
        p
    }

    #[test]
    fn reads_the_schedule_and_its_notice() {
        let p = printer(json!({"file": "", "at": null, "notice": null}));
        assert_eq!((scheduled(&p), notice(&p)), (None, None));
        let p = printer(json!({"file": "sub/a.gcode", "at": 1796592720.0, "notice": null}));
        assert_eq!(scheduled(&p), Some(Scheduled { file: "sub/a.gcode".into(), at: 1796592720.0 }));
        let p = printer(json!({"file": "", "at": null,
            "notice": {"file": "a.gcode", "at": 1796592720.0, "reason": "failed", "message": "No file named a.gcode."}}));
        let n = notice(&p).unwrap();
        assert_eq!(n.reason, Reason::Failed);
        assert_eq!(n.reason_text(Language::English), "No file named a.gcode.");
        let p = printer(json!({"notice": {"file": "a.gcode", "at": 1.0, "reason": "missed", "message": ""}}));
        assert_eq!(
            notice(&p).unwrap().reason_text(Language::English),
            "The printer was off or Klipper was stopped at that time."
        );
        let p = printer(json!({"notice": {"file": "a.gcode", "at": 1.0, "reason": "print_started", "message": ""}}));
        assert_eq!(notice(&p).unwrap().reason_text(Language::English), "Another print started first.");
        let p = printer(json!({"notice": {"file": "a.gcode", "at": 1.0, "reason": "later", "message": ""}}));
        assert_eq!(notice(&p), None);
    }

    #[test]
    fn a_time_is_offered_from_today_to_seven_days_ahead() {
        let now = format::local_epoch(20_000, 14, 20);
        let next = When::next_hour(now);
        assert_eq!(next, When { day: 20_000, hour: 15, minute: 0 });
        assert!(next.allowed(now));
        assert_eq!(When::next_hour(format::local_epoch(20_000, 23, 30)), When { day: 20_001, hour: 0, minute: 0 });
        // Earlier today has passed, and the eighth day's later hours are too far.
        assert!(!When { day: 20_000, hour: 14, minute: 15 }.allowed(now));
        assert!(When { day: 20_007, hour: 14, minute: 20 }.allowed(now));
        assert!(!When { day: 20_007, hour: 14, minute: 25 }.allowed(now));
        assert_eq!(next.day_step(now, false), None);
        assert_eq!(When { day: 20_007, ..next }.day_step(now, true), None);
        assert_eq!(next.day_step(now, true), Some(20_001));
        assert_eq!(When { hour: 0, ..next }.hour_step(false), None);
        assert_eq!(When { hour: 23, ..next }.hour_step(true), None);
        assert_eq!(When { minute: 55, ..next }.minute_step(true), None);
        assert_eq!(When { minute: 0, ..next }.minute_step(false), None);
        assert_eq!(When { minute: 7, ..next }.minute_step(false), Some(5));
        assert_eq!(When { minute: 7, ..next }.minute_step(true), Some(10));
        assert_eq!(When { minute: 10, ..next }.minute_step(false), Some(5));
    }

    #[test]
    fn times_read_on_the_printers_clock() {
        // 2026-12-21 was a Monday.
        let day = super::super::saver::days_from_civil(2026, 12, 21);
        assert_eq!(day_text(day, Language::English), "Mon, Dec 21");
        assert_eq!(day_text(day, Language::Russian), "пн, 21 дек.");
        assert_eq!(day_text(day, Language::Hungarian), "dec. 21., H");
        assert_eq!(day_text(day, Language::Chinese), "12月21日 周一");
        assert_eq!(day_text(day, Language::Japanese), "12月21日(月)");
        let at = When { day, hour: 15, minute: 5 }.epoch();
        assert_eq!(when_text(at, true, Language::English), "Dec 21, 3:05 PM");
        assert_eq!(when_text(at, false, Language::Russian), "21 дек., 15:05");
        assert_eq!(when_text(at, false, Language::Hungarian), "dec. 21. 15:05");
        assert_eq!(when_text(at, false, Language::Japanese), "12月21日 15:05");
        assert_eq!(when_text(at, false, Language::English), "Dec 21, 15:05");
        assert_eq!(will_start_text("sub/a.gcode", at, false, Language::English), "a will start Dec 21, 15:05.");
        assert_eq!(starts_text(at, true, Language::English), "Starts Dec 21, 3:05 PM");
        let s = Scheduled { file: "b.gcode".into(), at };
        assert_eq!(replaces_text(&s, false, Language::English), "Replaces b, scheduled for Dec 21, 15:05.");
        let n = Notice { file: "b.gcode".into(), at, reason: Reason::Missed, message: String::new() };
        assert_eq!(didnt_start_text(&n, false, Language::English), "b didn't start at Dec 21, 15:05.");
        assert_eq!(hour_text(15, true, Language::English), "3 PM");
        assert_eq!(hour_text(9, false, Language::English), "09");
        assert_eq!(minute_text(5), ":05");
    }
}
