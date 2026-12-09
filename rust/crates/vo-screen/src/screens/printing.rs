//! Printing (mockup `printing`, approved 2026-12-06): the slicer's picture filling up as the print rises beside the
//! percentage, layer, and time left; tiles for speed, flow, filament used, and fans; Pause, Tune, and Cancel; and a
//! column with each heater's reading, power, and last ten minutes. Touching a heater opens the chart of all of them.
//! While the print is paused on its own, a card in place of the tiles says why and what to do.

use super::frame::CONTENT;
use super::print_flow::PrintView;
use super::Action;
use crate::data::box_model;
use crate::data::format;
use crate::data::job::{FileMeta, Job, JobState};
use crate::data::printer::{trend, Heater, Trend};
use crate::data::qbox::{self, EXTERNAL_SLOT};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};
use serde_json::Value;

const GAP: f32 = 12.0;
const COLUMN: f32 = 232.0;
const THUMB: f32 = 150.0;
/// Filament diameter when Klipper's configuration doesn't say.
const FILAMENT_DIAMETER: f64 = 1.75;

pub fn draw(ui: &mut Ui<Action>, s: &State, job: &Job, view: &PrintView) {
    let (card, column) = CONTENT.split_right(COLUMN, GAP);
    print_card(ui, card, s, job, view);
    heater_column(ui, column, s);
}

/// The mockups' `PrintTitle` at the top of `inner`, 51 tall: the file, what it prints with, and the feeding spool
/// (`right` keeps that much room at the right for something else instead of the spool).
pub fn title(ui: &mut Ui<Action>, inner: Rect, s: &State, job: &Job, right: Option<f32>) {
    let t = ui.theme;
    let (ink, ink_2) = (t.ink, t.ink_2);
    let meta = s.meta.get(&job.filename);
    let b = qbox::derive(&s.printer, s.filament_list.as_ref());
    let slot = b.loaded.and_then(|i| b.slot(i));
    let text_w = inner.w - 12.0 - right.unwrap_or(46.0);
    widgets::text_fit(
        ui,
        inner.x,
        inner.y,
        lh(20.0),
        &format::display_name(&job.filename),
        TextStyle::new(20.0, BOLD),
        ink,
        text_w,
    );
    let kind = slot.and_then(|sl| sl.kind.clone()).or_else(|| meta.and_then(|m| m.filament_type.clone()));
    let from = slot.map(|sl| {
        if sl.index == EXTERNAL_SLOT {
            "the external spool".to_string()
        } else {
            format!("Box {} · {}", sl.index / 4 + 1, sl.label)
        }
    });
    let sub = match (kind, from) {
        (Some(k), Some(f)) => format!("{k} from {f}"),
        (Some(k), None) => k,
        (None, Some(f)) => format!("From {f}"),
        (None, None) => String::new(),
    };
    widgets::text_fit(ui, inner.x, inner.y + lh(20.0), lh(14.0), &sub, TextStyle::new(14.0, 400), ink_2, text_w);
    if let Some(sl) = slot.filter(|_| right.is_none()) {
        widgets::spool(ui, inner.right() - 23.0, inner.y + 23.0, 40.0, sl.color, sl.present, false);
    }
}

/// The mockups' `PrintCard`.
fn print_card(ui: &mut Ui<Action>, r: Rect, s: &State, job: &Job, view: &PrintView) {
    let t = ui.theme;
    let (ink, ink_3) = (t.ink, t.ink_3);
    widgets::card(ui, r);
    let inner = r.inset(16.0);
    let meta = s.meta.get(&job.filename);
    title(ui, inner, s, job, None);

    // The picture filling up, and the numbers beside it.
    // The title block is 51 tall: a 30 px line of 20 px text and a 21 px line of 14 px text.
    let pic = Rect::new(inner.x, inner.y + 51.0 + GAP, THUMB, THUMB);
    thumb_fill(ui, pic, s, &job.filename, job.height_fraction() as f32);
    let nums = Rect::new(pic.right() + 16.0, pic.y, inner.right() - pic.right() - 16.0, THUMB);
    // The 52 px figure's row is 52.47 tall with the 20 px % on its baseline; then the bar and two 24 px lines.
    let block = 52.47 + 8.0 + 10.0 + 8.0 + 24.0 + 8.0 + 24.0;
    let mut y = nums.y + (nums.h - block) / 2.0;
    let pct = format!("{:.0}", (job.progress() * 100.0).floor());
    widgets::text_runs(
        ui,
        nums.x,
        baseline(y, 52.0, 52.0),
        &[(&pct, TextStyle::new(52.0, BOLD), ink, 0.0), ("%", TextStyle::new(20.0, BOLD), ink_3, 6.0)],
    );
    y += 52.47 + 8.0;
    widgets::bar(ui, Rect::new(nums.x, y, nums.w, 10.0), job.progress() as f32);
    y += 10.0 + 8.0;
    let line = TextStyle::new(16.0, SEMIBOLD);
    let base = baseline(y, 24.0, 16.0);
    match (job.current_layer, job.total_layers) {
        (Some(c), Some(total)) if total > 0 => {
            let (now, of) = (format!("Layer {c}"), format!("/ {total}"));
            widgets::text_runs(ui, nums.x, base, &[(&now, line, ink, 0.0), (&of, line, ink_3, 5.0)]);
        }
        _ => {
            let elapsed = format::duration(job.print_duration);
            widgets::text_runs(ui, nums.x, base, &[(&elapsed, line, ink, 0.0), ("printed", line, ink_3, 5.0)]);
        }
    }
    y += 24.0 + 8.0;
    let left = job.remaining(meta).map(format::duration).unwrap_or_else(|| "—".into());
    widgets::text_runs(ui, nums.x, baseline(y, 24.0, 16.0), &[(&left, line, ink, 0.0), ("left", line, ink_3, 5.0)]);

    // The live tiles, or while paused, why the print paused on its own, or Klipper's message (VO UI's job card shows
    // it while not printing).
    let tiles = Rect::new(inner.x, pic.bottom() + GAP, inner.w, 77.0);
    let message = s.printer.text("print_stats", "message").trim().to_string();
    let resuming = s.printer.get("vo_pause_timeout", "resuming").as_bool() == Some(true);
    let paused = job.state == JobState::Paused && !resuming;
    if let Some(reason) = pause_reason(s).filter(|_| paused) {
        pause_card(ui, tiles, &reason);
    } else if paused && !message.is_empty() {
        message_box(ui, tiles, &message, false);
    } else {
        let tile_w = (inner.w - 3.0 * 8.0) / 4.0;
        for (i, (k, v, unit, sub)) in live_tiles(s, job, meta).iter().enumerate() {
            live_tile(ui, Rect::new(inner.x + i as f32 * (tile_w + 8.0), tiles.y, tile_w, 77.0), k, v, unit, sub);
        }
    }

    // Pause or Resume, Tune, Cancel.
    let row = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    let w = (row.w - 2.0 * GAP) / 3.0;
    pause_button(ui, Rect::new(row.x, row.y, w, row.h), s, job, view);
    tune_cancel(ui, Rect::new(row.x + w + GAP, row.y, row.w - w - GAP, row.h), s);
}

/// The mockups' `ThumbFill` in `pic` (150 square): the slicer's picture faded, filled in from the bottom up to
/// `fraction` of the part with an accent line at the edge until it's whole.
pub fn thumb_fill(ui: &mut Ui<Action>, pic: Rect, s: &State, filename: &str, fraction: f32) {
    let t = ui.theme;
    let (inset, accent) = (t.inset, t.accent);
    ui.push(Step::Box { r: pic, radius: 12.0, fill: inset, ring: None });
    let Some(thumb) = s.thumbs.get(filename) else { return };
    let (x, y) = (pic.x.round() as i32, pic.y.round() as i32);
    if fraction >= 1.0 {
        ui.push(Step::Image { image: thumb.image.clone(), x, y, clip: pic, radii: [12.0; 4], opacity: 1.0 });
        return;
    }
    let edge = thumb.part.1 - fraction * (thumb.part.1 - thumb.part.0);
    let edge_y = (pic.y + edge * THUMB).round();
    ui.push(Step::Image { image: thumb.faded.clone(), x, y, clip: pic, radii: [12.0; 4], opacity: 1.0 });
    let lit = Rect::new(pic.x, edge_y, pic.w, pic.bottom() - edge_y);
    if lit.h > 0.0 {
        let top = if lit.y - pic.y < 12.0 { 12.0 } else { 0.0 };
        ui.push(Step::Image {
            image: thumb.image.clone(),
            x,
            y,
            clip: lit,
            radii: [top, top, 12.0, 12.0],
            opacity: 1.0,
        });
    }
    ui.push(Step::Box { r: Rect::new(pic.x + 8.0, edge_y, pic.w - 16.0, 2.0), radius: 1.0, fill: accent, ring: None });
}

/// Pause, or while paused Resume, or "Resuming…" from the tap until Klipper's resume ends (VO UI's job card).
pub fn pause_button(ui: &mut Ui<Action>, r: Rect, s: &State, job: &Job, view: &PrintView) {
    let ready = s.printer.klippy == crate::data::printer::Klippy::Ready;
    let paused = job.state == JobState::Paused;
    let resuming =
        paused && (s.printer.get("vo_pause_timeout", "resuming").as_bool() == Some(true) || view.resume_sent.is_some());
    let (label, action, kind) = if resuming {
        (Label::new("Resuming…", 16.0).icon(Icon::LoaderCircle, 20.0), Action::Resume, ButtonKind::Primary)
    } else if paused {
        (Label::new("Resume", 16.0).icon(Icon::Play, 20.0), Action::Resume, ButtonKind::Primary)
    } else {
        (Label::new("Pause", 16.0).icon(Icon::Pause, 20.0), Action::Pause, ButtonKind::Plain)
    };
    widgets::button(ui, r, kind, label, action, ready && !resuming);
}

/// Tune and Cancel side by side in `r`, 12 apart. Holding Cancel cancels at once; a tap asks first.
pub fn tune_cancel(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let ready = s.printer.klippy == crate::data::printer::Klippy::Ready;
    let w = (r.w - GAP) / 2.0;
    let tune = Label::new("Tune", 16.0).icon(Icon::SlidersHorizontal, 20.0);
    widgets::button(ui, Rect::new(r.x, r.y, w, r.h), ButtonKind::Plain, tune, Action::Tune, ready);
    let cancel = Label::new("Cancel", 16.0).icon(Icon::X, 20.0);
    widgets::button(ui, Rect::new(r.x + w + GAP, r.y, w, r.h), ButtonKind::Danger, cancel, Action::Cancel, ready);
}

/// Klipper's message in a warning box (red for an error), as many lines as fit.
pub fn message_box(ui: &mut Ui<Action>, r: Rect, message: &str, error: bool) {
    let t = ui.theme;
    let (fill, ink) = if error { (t.bad_tint, t.ink) } else { (t.warn_tint, t.ink) };
    ui.push(Step::Box { r, radius: 8.0, fill, ring: None });
    let inner = r.inset_xy(12.0, 8.0);
    let style = TextStyle::new(14.0, 400);
    let max = ((inner.h / lh(14.0)).floor() as usize).max(1);
    for (i, line) in widgets::wrap(ui, message, &style, inner.w, max).iter().enumerate() {
        widgets::text(ui, inner.x, inner.y + i as f32 * lh(14.0), lh(14.0), line, style, ink);
    }
}

/// Why the print paused on its own and what to do, as VO UI's pause card says it.
#[derive(Clone, Debug, PartialEq)]
pub struct PauseReason {
    pub title: &'static str,
    pub body: String,
    /// The Box's last error, after a Box step failed.
    pub error: Option<String>,
}

/// `vo_load_alert`'s reason for a pause the operator didn't ask for, unless a screen of its own shows it (a Box slot
/// runout, the start's spool question). None for the operator's own pause.
pub fn pause_reason(s: &State) -> Option<PauseReason> {
    let pause = s.printer.get("vo_load_alert", "pause");
    let step = pause.get("step").and_then(Value::as_str).unwrap_or("");
    let (title, body) = match pause.get("reason").and_then(Value::as_str)? {
        "external_runout" => (
            "The external spool ran out",
            "Its filament ran out at the toolhead. Load the external spool, then resume.".to_string(),
        ),
        "reload_failed" => (
            "The Box couldn't reload",
            "A Box slot ran out and the automatic reload didn't load another slot. Load a spool, then resume.".into(),
        ),
        "box_step" => {
            let step = box_model::failed_step_text(&s.printer, step);
            let error = box_model::last_error_text(&s.console);
            let body = format!("{step}. Fix it on the Box card, then resume.");
            return Some(PauseReason { title: "The QIDI Box stopped", body, error });
        }
        "step_loss" => ("A motor slipped", "The toolhead may be off position. Resume homes X and Y first.".into()),
        "paused_by_print" => (
            "The print paused itself",
            "The print file or a macro paused it, as for a filament change. Resume when you're ready.".into(),
        ),
        _ => return None,
    };
    Some(PauseReason { title, body, error: None })
}

/// The pause card in the warning color: the reason, what to do, and the Box's error, centred in `r`.
fn pause_card(ui: &mut Ui<Action>, r: Rect, reason: &PauseReason) {
    let t = ui.theme;
    ui.push(Step::Box { r, radius: 8.0, fill: t.warn_tint, ring: None });
    let inner = r.inset_xy(12.0, 7.0);
    let (title_h, line_h) = (14.0 * 1.25, 12.0 * 1.25);
    let style = TextStyle::new(12.0, 400);
    let room = (((inner.h - title_h) / line_h).floor() as usize).max(1);
    let error = reason.error.as_ref().filter(|_| room > 1);
    let body = widgets::wrap(ui, &reason.body, &style, inner.w, room - error.is_some() as usize);
    let lines = body.len() + error.is_some() as usize;
    let mut y = inner.center_y() - (title_h + lines as f32 * line_h) / 2.0;
    widgets::text_fit(ui, inner.x, y, title_h, reason.title, TextStyle::new(14.0, BOLD), t.warn, inner.w);
    y += title_h;
    for line in &body {
        widgets::text(ui, inner.x, y, line_h, line, style, t.ink);
        y += line_h;
    }
    if let Some(e) = error {
        widgets::text_fit(ui, inner.x, y, line_h, e, style, t.ink_2, inner.w);
    }
}

/// The four tiles: (label, value, unit, line under it).
fn live_tiles(s: &State, job: &Job, meta: Option<&FileMeta>) -> [(String, String, String, String); 4] {
    let p = &s.printer;
    let speed = p.num("motion_report", "live_velocity").unwrap_or(0.0);
    let diameter = p
        .settings
        .get("extruder")
        .and_then(|e| e.get("filament_diameter"))
        .and_then(|v| v.as_f64())
        .unwrap_or(FILAMENT_DIAMETER);
    let area = std::f64::consts::PI * (diameter / 2.0).powi(2);
    let flow = p.num("motion_report", "live_extruder_velocity").unwrap_or(0.0).max(0.0) * area;
    let used = format!("{:.1}", job.filament_used / 1000.0);
    let of = meta.and_then(|m| m.filament_total).map_or(String::new(), |total| format!("of {:.0} m", total / 1000.0));
    let part = if p.has("fan") { "fan" } else { "fan_generic cooling_fan" };
    let fan = p.num(part, "speed").map_or("—".to_string(), |v| format!("{:.0}", v * 100.0));
    let aux =
        p.num("fan_generic auxiliary_cooling_fan", "speed").map_or(String::new(), |v| format!("Aux {:.0}%", v * 100.0));
    [
        ("Speed".into(), format!("{speed:.0}"), String::new(), "mm/s".into()),
        ("Flow".into(), format!("{flow:.1}"), String::new(), "mm³/s".into()),
        ("Filament".into(), used, "m".into(), of),
        ("Part fan".into(), fan, "%".into(), aux),
    ]
}

/// The mockups' `LiveTile`.
fn live_tile(ui: &mut Ui<Action>, r: Rect, k: &str, v: &str, unit: &str, sub: &str) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, inset) = (t.ink, t.ink_2, t.ink_3, t.inset);
    ui.push(Step::Box { r, radius: 12.0, fill: inset, ring: None });
    let inner = r.inset_xy(10.0, 8.0);
    widgets::section_label(ui, inner.x, inner.y, k);
    let y = inner.y + lh(11.0);
    let runs = [
        (v, TextStyle::new(20.0, BOLD), ink, 0.0),
        (unit, TextStyle::new(13.0, 400), ink_3, if unit.is_empty() { 0.0 } else { 4.0 }),
    ];
    widgets::text_runs(ui, inner.x, baseline(y, 25.0, 20.0), &runs);
    widgets::text_fit(ui, inner.x, y + 25.0, lh(13.0), sub, TextStyle::new(13.0, 400), ink_2, inner.w);
}

/// The mockups' `ColSpark`: one card per heater.
pub fn heater_column(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let list: Vec<Heater> = s.printer.heaters(false).into_iter().take(4).collect();
    if list.is_empty() {
        return;
    }
    let n = list.len() as f32;
    let h = (r.h - GAP * (n - 1.0)) / n;
    for (i, heater) in list.iter().enumerate() {
        spark_row(ui, Rect::new(r.x, r.y + i as f32 * (h + GAP), r.w, h), s, heater);
    }
}

/// The mockups' `SparkRow`.
fn spark_row(ui: &mut Ui<Action>, r: Rect, s: &State, h: &Heater) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, inset, accent, color) = (t.ink, t.ink_2, t.ink_3, t.inset, t.accent, t.series(h.series));
    widgets::card(ui, r);
    ui.hit(r, Action::Temps);
    let inner = r.inset(12.0);
    let p = &s.printer;
    let temp = p.num(&h.object, "temperature");
    let target = p.num(&h.object, "target").unwrap_or(0.0);
    let power = p.num(&h.object, "power");
    // Three rows spread top to bottom: the 21 px name row, the 29.52 px reading row, and the 30 px sparkline.
    let free = (inner.h - 21.0 - 29.52 - 30.0).max(0.0) / 2.0;

    widgets::swatch(ui, inner.x, inner.y + 1.5, color);
    widgets::text(ui, inner.x + 12.0, inner.y, lh(14.0), &h.name, TextStyle::new(14.0, SEMIBOLD), ink_2);
    if let Some(power) = power.filter(|_| target > 0.0) {
        let bar = Rect::new(inner.right() - 30.0, inner.y + 8.5, 30.0, 4.0);
        ui.push(Step::Box { r: bar, radius: 2.0, fill: inset, ring: None });
        let w = (30.0 * power.clamp(0.0, 1.0) as f32).round();
        if w > 0.0 {
            ui.push(Step::Box { r: Rect::new(bar.x, bar.y, w, 4.0), radius: 0.0, fill: accent, ring: None });
        }
        let text = format!("{:.0}%", power * 100.0);
        widgets::text_right(
            ui,
            bar.x - 6.0,
            inner.y + (21.0 - lh(13.0)) / 2.0,
            lh(13.0),
            &text,
            TextStyle::new(13.0, SEMIBOLD),
            ink_2,
        );
    }

    let row_y = inner.y + 21.0 + free;
    let base = baseline(row_y, 28.0, 28.0);
    let reading = temp.map_or("—".to_string(), |v| format!("{v:.0}°"));
    let aim = if target > 0.0 { format!("→ {target:.0}") } else { "Off".to_string() };
    widgets::text_runs(
        ui,
        inner.x,
        base,
        &[(&reading, TextStyle::new(28.0, BOLD), ink, 0.0), (&aim, TextStyle::new(14.0, SEMIBOLD), ink_2, 8.0)],
    );
    let log = p.logs.get(&h.object);
    let doing = match log.and_then(|l| trend(&l.temps, target)) {
        Some(Trend::Holding) => "Holding".to_string(),
        Some(Trend::Eta(secs)) => format::duration(secs),
        Some(Trend::Rate(r)) => crate::data::printer::rate_text(r),
        Some(Trend::Steady) => "Steady".to_string(),
        None => String::new(),
    };
    let style = TextStyle::new(13.0, 400);
    let w = ui.measure(&doing, &style);
    ui.push_text(inner.right() - w, base, doing, style, ink_3, w);
    if let Some(log) = log {
        let spark = Rect::new(inner.x, inner.bottom() - 30.0, inner.w, 30.0);
        widgets::spark(ui, spark, log, color, (target > 0.0).then_some(target as f32), 10.0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn pause_reasons_read_as_vo_ui_says_them() {
        let mut s = State::default();
        s.printer.merge(&json!({"vo_load_alert": {"waiting": false, "pause": null}}));
        assert_eq!(pause_reason(&s), None, "the operator's own pause");
        for screen in ["box_runout", "spool_choice"] {
            s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": screen, "step": "", "since": 1.0}}}));
            assert_eq!(pause_reason(&s), None, "{screen} has a screen of its own");
        }
        s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": "external_runout", "step": "", "since": 1.0}}}));
        assert_eq!(pause_reason(&s).unwrap().title, "The external spool ran out");
        s.console = vec!["!! Code:QDE_004_006; Message:Extruder loading failure.".into()];
        s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": "box_step", "step": "EXT_CUT", "since": 1.0}}}));
        let r = pause_reason(&s).unwrap();
        assert_eq!(r.body, "Cutting filament failed. Fix it on the Box card, then resume.");
        assert_eq!(r.error.as_deref(), Some("Extruder loading failure. (QDE_004_006)"));
        s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": "box_step", "step": "BOX_NEW", "since": 1.0}}}));
        assert_eq!(pause_reason(&s).unwrap().body, "Step BOX_NEW. Fix it on the Box card, then resume.");
    }
}
