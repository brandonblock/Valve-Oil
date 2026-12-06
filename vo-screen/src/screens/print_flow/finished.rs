//! A finished, cancelled, or failed print (mockup `finished`, approved 2026-12-06): how it ended, the slicer's
//! picture, the print time against the slicer's estimate, the filament used, Print again and Done, and the heaters
//! with what each is doing as they cool.

use super::super::frame::CONTENT;
use super::super::printing;
use super::super::Action;
use super::PrintAction;
use crate::data::format;
use crate::data::job::{Job, JobState};
use crate::data::printer::{trend, Heater, Trend};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, Tone, BOLD, CONTROL, SEMIBOLD};

const GAP: f32 = 12.0;
const COLUMN: f32 = 232.0;
const THUMB: f32 = 150.0;

/// How the print ended, as VO UI's job card says it, and the pill's tone.
pub fn ending(state: JobState) -> (&'static str, Tone) {
    match state {
        JobState::Complete => ("Finished", Tone::Good),
        JobState::Cancelled => ("Cancelled", Tone::Warn),
        _ => ("Stopped with an error", Tone::Bad),
    }
}

/// The two stats: (label, value, line under it).
pub fn stats(s: &State, job: &Job) -> [(String, String, String); 2] {
    let meta = s.meta.get(&job.filename);
    let slicer = meta
        .and_then(|m| m.estimated_time)
        .filter(|e| *e > 0.0)
        .map_or(String::new(), |e| format!("Slicer said {}", format::duration(e)));
    let total = meta.and_then(|m| m.filament_total).filter(|t| *t > 0.0);
    let used = if job.filament_used > 0.0 { Some(job.filament_used) } else { total };
    let length = used.map_or("—".to_string(), |mm| {
        if mm < 1000.0 {
            format!("{mm:.0} mm")
        } else {
            format!("{:.1} m", mm / 1000.0)
        }
    });
    // The slicer's weight for the whole file, in proportion to what was used.
    let grams = match (meta.and_then(|m| m.filament_weight_total), total, used) {
        (Some(w), Some(t), Some(u)) => Some(w * (u / t).min(1.0)),
        (Some(w), None, _) if job.state == JobState::Complete => Some(w),
        _ => None,
    };
    let weight = grams.map_or(String::new(), format::weight);
    [("Printing".into(), format::duration(job.print_duration), slicer), ("Filament".into(), length, weight)]
}

pub fn draw(ui: &mut Ui<Action>, s: &State, job: &Job) {
    let (card, column) = CONTENT.split_right(COLUMN, GAP);
    widgets::card(ui, card);
    let inner = card.inset(16.0);
    let t = ui.theme;
    let (ink, ink_2) = (t.ink, t.ink_2);

    // The title, and how it ended in a 14 px pill at the right.
    let (end, tone) = ending(job.state);
    let style = TextStyle::new(14.0, CONTROL);
    let pill_w = 9.0 + ui.measure(end, &style) + 11.0;
    printing::title(ui, inner, s, job, Some(pill_w));
    pill(ui, inner.right() - pill_w, inner.y, end, tone);

    let pic = Rect::new(inner.x, inner.y + 51.0 + GAP, THUMB, THUMB);
    let fraction = if job.state == JobState::Complete { 1.0 } else { job.height_fraction() as f32 };
    printing::thumb_fill(ui, pic, s, &job.filename, fraction);
    let x = pic.right() + 16.0;
    let w = inner.right() - x;
    // Each stat is an 11 px label, an 18 px value (leading-tight), and a 13 px line; 12 between, centred by the picture.
    let one = lh(11.0) + 18.0 * 1.25 + lh(13.0);
    let mut y = pic.y + (THUMB - (2.0 * one + GAP)) / 2.0;
    for (k, v, sub) in stats(s, job) {
        widgets::section_label(ui, x, y, &k);
        widgets::text_fit(ui, x, y + lh(11.0), 18.0 * 1.25, &v, TextStyle::new(18.0, BOLD), ink, w);
        widgets::text_fit(ui, x, y + lh(11.0) + 22.5, lh(13.0), &sub, TextStyle::new(13.0, 400), ink_2, w);
        y += one + GAP;
    }

    let row = Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0);
    let message = s.printer.text("print_stats", "message").trim().to_string();
    if !message.is_empty() && job.state == JobState::Error {
        let top = pic.bottom() + GAP;
        let h = (row.y - GAP - top).min(8.0 + 2.0 * lh(14.0) + 8.0);
        printing::message_box(ui, Rect::new(inner.x, top, inner.w, h), &message, true);
    }
    let half = (row.w - GAP) / 2.0;
    let done = Rect::new(row.x + half + GAP, row.y, half, row.h);
    // Print again only for a file in the G-code folder: QIDI's power-loss copy outside it isn't one to start.
    if !job.filename.starts_with('/') {
        let again = Label::new("Print again", 16.0).icon(Icon::RotateCcw, 20.0);
        let action = Action::PrintAgain(job.filename.clone());
        widgets::button(ui, Rect::new(row.x, row.y, half, row.h), ButtonKind::Primary, again, action, true);
    }
    let label = Label::new("Done", 16.0).icon(Icon::Check, 20.0);
    widgets::button(ui, done, ButtonKind::Plain, label, Action::Print(PrintAction::Done), true);

    heaters(ui, column, s);
}

/// `.pill` with 14 px text.
fn pill(ui: &mut Ui<Action>, x: f32, y: f32, s: &str, tone: Tone) {
    let t = ui.theme;
    let (fill, ink) = match tone {
        Tone::Good => (t.good_tint, t.good),
        Tone::Warn => (t.warn_tint, t.warn),
        Tone::Bad => (t.bad_tint, t.bad),
        Tone::Accent => (t.accent_tint, t.accent_ink),
        Tone::Muted => (t.inset, t.ink_2),
    };
    let style = TextStyle::new(14.0, CONTROL);
    let w = 9.0 + ui.measure(s, &style) + 11.0;
    let h = lh(14.0) + 8.0;
    ui.push(Step::Box { r: Rect::new(x, y, w, h), radius: h / 2.0, fill, ring: None });
    widgets::text(ui, x + 9.0, y + 4.0, lh(14.0), s, style, ink);
}

/// The mockup's `IdleRow` for each heater.
fn heaters(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let list: Vec<Heater> = s.printer.heaters(false).into_iter().take(4).collect();
    if list.is_empty() {
        return;
    }
    let n = list.len() as f32;
    let h = (r.h - GAP * (n - 1.0)) / n;
    for (i, heater) in list.iter().enumerate() {
        idle_row(ui, Rect::new(r.x, r.y + i as f32 * (h + GAP), r.w, h), s, heater);
    }
}

fn idle_row(ui: &mut Ui<Action>, r: Rect, s: &State, h: &Heater) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, accent_ink, color) = (t.ink, t.ink_2, t.ink_3, t.accent_ink, t.series(h.series));
    widgets::card(ui, r);
    ui.hit(r, Action::Temps);
    let inner = r.inset(12.0);
    let p = &s.printer;
    let temp = p.num(&h.object, "temperature");
    let target = p.num(&h.object, "target").unwrap_or(0.0);
    widgets::swatch(ui, inner.x, inner.y + 1.5, color);
    widgets::text(ui, inner.x + 12.0, inner.y, lh(14.0), &h.name, TextStyle::new(14.0, SEMIBOLD), ink_2);
    let (right, right_color) =
        if target > 0.0 { (format!("→ {target:.0}°"), accent_ink) } else { ("Off".into(), ink_3) };
    let style = TextStyle::new(13.0, 400);
    widgets::text_right(ui, inner.right(), inner.y + (21.0 - lh(13.0)) / 2.0, lh(13.0), &right, style, right_color);

    // The reading row (28 px, leading-none) spread between the name row and the 30 px sparkline.
    let free = (inner.h - 21.0 - 28.0 - 30.0).max(0.0) / 2.0;
    let base = baseline(inner.y + 21.0 + free, 28.0, 28.0);
    let reading = temp.map_or("—".to_string(), |v| format!("{v:.0}°"));
    let values = p.logs.get(&h.object).map(|l| l.values()).unwrap_or_default();
    let doing = match trend(&values, target) {
        Some(Trend::Holding) => "Holding".to_string(),
        Some(Trend::Eta(secs)) => format!("Heating · {}", format::duration(secs)),
        Some(Trend::Rate(r)) if r < 0.0 => "Cooling".to_string(),
        Some(Trend::Rate(_)) => "Warming".to_string(),
        Some(Trend::Steady) => "Steady".to_string(),
        None => String::new(),
    };
    widgets::text_runs(
        ui,
        inner.x,
        base,
        &[(&reading, TextStyle::new(28.0, BOLD), ink, 0.0), (&doing, TextStyle::new(13.0, 400), ink_3, 8.0)],
    );
    if let Some(log) = p.logs.get(&h.object) {
        let spark = Rect::new(inner.x, inner.bottom() - 30.0, inner.w, 30.0);
        widgets::spark(ui, spark, &values, log.first, color, (target > 0.0).then_some(target as f32), 10.0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::job::FileMeta;
    use serde_json::json;

    #[test]
    fn print_time_and_filament() {
        let mut s = State::default();
        s.printer.merge(&json!({"print_stats": {"state": "complete", "filename": "a.gcode", "print_duration": 17160.0, "filament_used": 41200.0}}));
        s.meta.insert(
            "a.gcode".into(),
            FileMeta {
                estimated_time: Some(17460.0),
                filament_total: Some(41200.0),
                filament_weight_total: Some(122.0),
                ..FileMeta::default()
            },
        );
        let job = Job::read(&s.printer);
        let [time, filament] = stats(&s, &job);
        assert_eq!((time.1.as_str(), time.2.as_str()), ("4 h 46 m", "Slicer said 4 h 51 m"));
        assert_eq!((filament.1.as_str(), filament.2.as_str()), ("41.2 m", "122 g"));
        s.printer.merge(&json!({"print_stats": {"state": "cancelled", "filament_used": 20600.0}}));
        let [_, filament] = stats(&s, &Job::read(&s.printer));
        assert_eq!(filament.2, "61 g", "a cancelled print used part of the file's filament");
        assert_eq!(ending(JobState::Error).0, "Stopped with an error");
    }
}
