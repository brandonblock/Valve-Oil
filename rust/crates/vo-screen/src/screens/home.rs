//! Home between prints (mockup `home`, approved 2026-12-06): the heaters with what each is doing and their last ten
//! minutes, the last print with the slicer's picture and how it ended, the loaded filament with what's left on the
//! spool when Spoolman is on, and the Box strip with drying and humidity.

use super::frame::CONTENT;
use super::qbox::BoxAction;
use super::{Action, Tab};
use crate::data::format;
use crate::data::printer::{rate_text, trend, Heater, Klippy, Trend};
use crate::data::qbox::{self, BoxState, EXTERNAL_SLOT};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, Tone, BOLD, SEMIBOLD};

const GAP: f32 = 12.0;
/// 12 padding, the 21 name row, 6, the 30.84 reading row, 6, the 28 sparkline, 12.
const HEATER_ROW: f32 = 115.84;
/// The mockup's strip is 64 tall and runs off the screen's bottom; with 6 px padding instead of 10 it fits.
const BOX_ROW: f32 = 56.0;

pub fn draw(ui: &mut Ui<Action>, s: &State) {
    let c = CONTENT;
    let b = qbox::derive(&s.printer, s.filament_list.as_ref());
    let (heaters_row, rest) = c.split_top(HEATER_ROW, GAP);
    let middle = if b.box_count > 0 {
        let (middle, strip) = rest.split_bottom(BOX_ROW, GAP);
        box_strip(ui, strip, s, &b);
        middle
    } else {
        rest
    };
    heaters(ui, heaters_row, s);
    let third = (c.w - 2.0 * GAP) / 3.0;
    let (last, loaded) = middle.split_right(third, GAP);
    last_print(ui, last, s);
    loaded_card(ui, loaded, s, &b);
}

/// The heater tiles, one column each (three on a Max 4: nozzle, bed, chamber).
fn heaters(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let list: Vec<Heater> = s.printer.heaters(false).into_iter().take(4).collect();
    if list.is_empty() {
        return;
    }
    let n = list.len() as f32;
    let w = (r.w - GAP * (n - 1.0)) / n;
    for (i, h) in list.iter().enumerate() {
        idle_tile(ui, Rect::new(r.x + i as f32 * (w + GAP), r.y, w, r.h), s, h);
    }
}

/// The mockups' `IdleTile`.
fn idle_tile(ui: &mut Ui<Action>, r: Rect, s: &State, h: &Heater) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, accent_ink, color) = (t.ink, t.ink_2, t.ink_3, t.accent_ink, t.series(h.series));
    widgets::card(ui, r);
    ui.hit(r, Action::Temps);
    let inner = r.inset(12.0);
    let temp = s.printer.num(&h.object, "temperature");
    let target = s.printer.num(&h.object, "target").unwrap_or(0.0);
    // The name row, 18 tall: swatch, name, and the target or Off at the right.
    // The name row is as tall as the 14 px name's line, 21; the swatch is centred in it.
    widgets::swatch(ui, inner.x, inner.y + 1.5, color);
    widgets::text(ui, inner.x + 12.0, inner.y, lh(14.0), &h.name, TextStyle::new(14.0, SEMIBOLD), ink_2);
    let (right, right_color) =
        if target > 0.0 { (format!("→ {target:.0}°"), accent_ink) } else { ("Off".to_string(), ink_3) };
    widgets::text_right(
        ui,
        inner.right(),
        inner.y + (21.0 - lh(13.0)) / 2.0,
        lh(13.0),
        &right,
        TextStyle::new(13.0, 400),
        right_color,
    );
    // The reading and what it's doing, on one baseline.
    let base = baseline(inner.y + 27.0, 30.0, 30.0);
    let reading = temp.map_or("—".to_string(), |v| format!("{v:.0}°"));
    let log = s.printer.logs.get(&h.object);
    let values = log.map(|l| l.values()).unwrap_or_default();
    let doing = match trend(&values, target) {
        Some(Trend::Holding) => "Holding".to_string(),
        Some(Trend::Eta(secs)) => format!("Heating · {}", format::duration(secs)),
        Some(Trend::Rate(r)) if r < 0.0 => format!("Cooling {}", rate_text(r)),
        Some(Trend::Rate(r)) => format!("Warming {}", rate_text(r)),
        Some(Trend::Steady) => "Steady".to_string(),
        None => String::new(),
    };
    let num = TextStyle::new(30.0, BOLD);
    let w = ui.measure(&reading, &num);
    widgets::text_runs(
        ui,
        inner.x,
        base,
        &[(&reading, num, ink, 0.0), (&doing, TextStyle::new(13.0, 400), ink_2, 8.0)],
    );
    let _ = w;
    if let Some(log) = log {
        widgets::spark(
            ui,
            Rect::new(inner.x, inner.bottom() - 28.0, inner.w, 28.0),
            &values,
            log.first,
            color,
            None,
            10.0,
        );
    }
}

/// The mockups' `ReadyThumb`: the last print with its picture, how it ended, and Print again and Files.
fn last_print(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, inset) = (t.ink, t.ink_2, t.ink_3, t.inset);
    widgets::card(ui, r);
    let inner = r.inset(16.0);
    let (pic, info) = inner.split_left(150.0, 16.0);
    ui.push(Step::Box { r: pic, radius: 12.0, fill: inset, ring: None });
    let job = s.last_job.as_ref();
    if let Some(thumb) = job.and_then(|j| s.thumbs.get(&j.filename)) {
        let img = &thumb.image;
        let (x, y) = (pic.x.round() as i32, (pic.y + 16.0).round() as i32);
        ui.push(Step::Image { image: img.clone(), x, y, clip: pic, radii: [12.0; 4], opacity: 1.0 });
    }
    // The label row is as tall as the pill.
    let (_, pill_h) = widgets::pill_size(ui, "Completed");
    widgets::section_label(ui, info.x, info.y + (pill_h - lh(11.0)) / 2.0, "Last print");
    let buttons = Rect::new(info.x, info.bottom() - 52.0, info.w, 52.0);
    let Some(job) = job else {
        widgets::text(
            ui,
            info.x,
            info.y + pill_h + 4.0,
            lh(16.0),
            "No prints yet",
            TextStyle::new(16.0, SEMIBOLD),
            ink_2,
        );
        widgets::button(
            ui,
            buttons,
            ButtonKind::Plain,
            Label::new("Files", 16.0).icon(Icon::Folder, 18.0),
            Action::Tab(Tab::Files),
            true,
        );
        return;
    };
    let (status, tone) = match job.status.as_str() {
        "completed" => ("Completed", Tone::Good),
        "cancelled" => ("Cancelled", Tone::Warn),
        "error" | "klippy_shutdown" | "klippy_disconnect" | "server_exit" | "interrupted" => ("Failed", Tone::Bad),
        "in_progress" => ("Printing", Tone::Accent),
        _ => ("Ended", Tone::Muted),
    };
    let (pw, _) = widgets::pill_size(ui, status);
    widgets::pill(ui, info.right() - pw, info.y, status, tone);
    let mut y = info.y + pill_h + 4.0;
    let title_h = lh(20.0);
    widgets::text_fit(
        ui,
        info.x,
        y,
        title_h,
        &format::display_name(&job.filename),
        TextStyle::new(20.0, BOLD),
        ink,
        info.w,
    );
    y += title_h;
    let mut facts = vec![format::duration(job.print_duration)];
    let weight = job.meta.filament_weight_total.map(|g| format!("{g:.0} g"));
    let kind = job.meta.filament_type.clone();
    match (weight, kind) {
        (Some(w), Some(k)) => facts.push(format!("{w} {k}")),
        (Some(w), None) => facts.push(w),
        (None, Some(k)) => facts.push(k),
        (None, None) => {}
    }
    if let Some(lh) = job.meta.layer_height {
        facts.push(format!("{lh:.2} mm"));
    }
    let lh14 = lh(14.0);
    widgets::text_fit(ui, info.x, y, lh14, &facts.join(" · "), TextStyle::new(14.0, 400), ink_2, info.w);
    y += lh14;
    if let Some(end) = job.end_time {
        widgets::text_fit(ui, info.x, y, lh14, &format::ago(end, s.now), TextStyle::new(14.0, 400), ink_3, info.w);
    }
    let ready = s.printer.klippy == Klippy::Ready && !s.printer.job_active();
    let first = (buttons.w - 8.0) * 1.4 / 2.4;
    let (again, files) = buttons.split_left(first, 8.0);
    widgets::button(
        ui,
        again,
        ButtonKind::Primary,
        Label::new("Print again", 16.0).icon(Icon::RotateCcw, 18.0),
        Action::PrintAgain(job.filename.clone()),
        ready,
    );
    widgets::button(
        ui,
        files,
        ButtonKind::Plain,
        Label::new("Files", 16.0).icon(Icon::Folder, 18.0),
        Action::Tab(Tab::Files),
        true,
    );
}

/// The mockups' `LoadedGauge`: the filament feeding the toolhead, its spool, what's left on it when Spoolman knows,
/// and Unload.
fn loaded_card(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxState) {
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    widgets::card(ui, r);
    let inner = r.inset(16.0);
    widgets::section_label(ui, inner.x, inner.y, "Loaded");
    let row_y = inner.y + lh(11.0) + 6.0;
    let slot = b.loaded.and_then(|i| b.slot(i));
    let (color, present) = slot.map_or((None, false), |sl| (sl.color, sl.present));
    widgets::spool(ui, inner.x + 27.0, row_y + 27.0, 48.0, color, present, false);
    let text_x = inner.x + 54.0 + 12.0;
    let text_w = inner.right() - text_x;
    let name = match slot {
        Some(sl) => sl.name.clone().or_else(|| sl.kind.clone()).unwrap_or_else(|| "Unknown filament".into()),
        None => "Nothing loaded".into(),
    };
    let name_style = TextStyle::new(16.0, BOLD);
    let lines = widgets::wrap(ui, &name, &name_style, text_w, 2);
    let sub = slot.map(|sl| {
        let mut parts = Vec::new();
        if sl.index == EXTERNAL_SLOT {
            parts.push("External spool".to_string());
        } else {
            parts.push(format!("Box {}", sl.index / 4 + 1));
            parts.push(sl.label.clone());
        }
        if let Some(tools) = b.tools.get(&sl.index) {
            parts.push(tools.join(", "));
        }
        parts.join(" · ")
    });
    let block_h = lines.len() as f32 * 20.0 + if sub.is_some() { lh(13.0) } else { 0.0 };
    // The mockup's gaps are 8 with 4 more above the gauge; 6 keeps a two-line name and the gauge above Unload.
    let mut y = row_y + (54.0 - block_h).max(0.0) / 2.0;
    for line in &lines {
        widgets::text(ui, text_x, y, 20.0, line, name_style, ink);
        y += 20.0;
    }
    if let Some(sub) = &sub {
        widgets::text_fit(ui, text_x, y, lh(13.0), sub, TextStyle::new(13.0, 400), ink_2, text_w);
    }
    let mut y = row_y + 54.0f32.max(block_h) + 6.0;
    if let (true, Some(spool)) = (s.spoolman && slot.is_some(), s.spool.as_ref()) {
        if let Some(left) = spool.remaining_weight {
            let lh = lh(13.0);
            widgets::text(
                ui,
                inner.x,
                y,
                lh,
                &format!("{} left", format::weight(left)),
                TextStyle::new(13.0, BOLD),
                ink,
            );
            if let Some(total) = spool.initial_weight.filter(|w| *w > 0.0) {
                widgets::text_right(
                    ui,
                    inner.right(),
                    y,
                    lh,
                    &format!("of {}", format::weight(total)),
                    TextStyle::new(13.0, 400),
                    ink_3,
                );
                widgets::bar(ui, Rect::new(inner.x, y + lh + 4.0, inner.w, 8.0), (left / total) as f32);
            }
            y += lh + 12.0;
        }
    }
    let _ = y;
    // Unload as the Box tab allows it; the app then shows the Box tab, where its progress is.
    let model = crate::data::box_model::derive(s);
    let can_unload = slot
        .and_then(|sl| model.slot(sl.index))
        .is_some_and(|sl| crate::data::box_model::slot_actions(&model, sl).unload);
    let button = Rect::new(inner.x, inner.bottom() - 44.0, inner.w, 44.0);
    let index = slot.map_or(EXTERNAL_SLOT, |sl| sl.index);
    widgets::button(ui, button, ButtonKind::Plain, Label::new("Unload", 15.0), Action::Unload(index), can_unload);
}

/// The mockups' `BoxClimate` strip: each Box 1 slot's spool and material, the loaded one marked, and the Box's drying
/// and humidity at the right.
fn box_strip(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxState) {
    let t = ui.theme;
    let (ink, ink_2, accent, accent_tint, accent_ink) = (t.ink, t.ink_2, t.accent, t.accent_tint, t.accent_ink);
    widgets::card(ui, r);
    // The strip opens the Box tab on Box 1; a slot opens it on that slot.
    ui.hit(r, Action::Box(BoxAction::Open(None)));
    let inner = r.inset_xy(16.0, 6.0);
    let mid = inner.center_y();
    // Box 1 here; more Boxes are on the Box screen.
    let number = 1;
    let label = format!("Box {number}");
    let mut x = inner.x + widgets::section_label(ui, inner.x, mid - lh(11.0) / 2.0, &label) + 16.0;
    // The climate at the right first, so the slots know where to stop.
    let climate = b.climates.iter().find(|c| c.number == number);
    let right_x = climate.map_or(inner.right(), |c| {
        let lh1 = 14.0 * 1.25;
        let lh2 = 13.0 * 1.25;
        let top = mid - (lh1 + lh2) / 2.0;
        let temp = c.temperature.map_or(String::new(), |v| format!("{v:.0} °C"));
        let humidity = c.humidity.map(|v| format!("Humidity {v:.0}%"));
        let second = [humidity, (!temp.is_empty()).then_some(temp.clone())]
            .into_iter()
            .flatten()
            .collect::<Vec<_>>()
            .join(" · ");
        let heating = c.target.filter(|v| *v > 0.0);
        match heating {
            Some(target) => {
                let what = if c.drying { format!("Drying {target:.0}°") } else { format!("Heating {target:.0}°") };
                // The time left from Valve Oil's record of the dry, as VO UI shows it: QIDI's end_time stays where
                // it started on the Plus 5.
                let left = crate::data::box_model::dry_left(s.box_dry.get(&number), Some(c), s.now)
                    .filter(|(left, _)| *left > 0.0)
                    .map_or(String::new(), |(left, _)| format!(" · {}", format::duration(left)));
                let runs = [
                    (what.as_str(), TextStyle::new(14.0, SEMIBOLD), accent_ink, 0.0),
                    (left.as_str(), TextStyle::new(14.0, SEMIBOLD), ink, 0.0),
                ];
                let w1 = widgets::runs_width(ui, &runs);
                let w2 = ui.measure(&second, &TextStyle::new(13.0, 400));
                let w = w1.max(w2);
                widgets::text_runs(ui, inner.right() - w1, baseline(top, lh1, 14.0), &runs);
                widgets::text_right(ui, inner.right(), top + lh1, lh2, &second, TextStyle::new(13.0, 400), ink_2);
                inner.right() - w
            }
            None => {
                let one = [c.temperature.map(|v| format!("{v:.0} °C")), c.humidity.map(|v| format!("{v:.0}%"))]
                    .into_iter()
                    .flatten()
                    .collect::<Vec<_>>()
                    .join(" · ");
                let lh = lh(14.0);
                widgets::text_right(ui, inner.right(), mid - lh / 2.0, lh, &one, TextStyle::new(14.0, 400), ink_2)
            }
        }
    });
    for slot in b.slots.iter().filter(|sl| sl.index / 4 == number - 1 && sl.index != EXTERNAL_SLOT) {
        let name = if slot.present { slot.kind.clone().unwrap_or_else(|| "Unknown".into()) } else { "Empty".into() };
        let style = TextStyle::new(14.0, SEMIBOLD);
        let w = 8.0 + 36.0 + 8.0 + ui.measure(&name, &style) + 8.0;
        if x + w > right_x - 16.0 {
            break;
        }
        let chip = Rect::new(x, mid - 22.0, w, 44.0);
        ui.hit(chip, Action::Box(BoxAction::Open(Some(slot.index))));
        if b.loaded == Some(slot.index) {
            ui.push(Step::Box { r: chip, radius: 12.0, fill: accent_tint, ring: Some(Ring::inset(accent, 1.5)) });
        }
        widgets::spool(ui, x + 8.0 + 18.0, mid, 30.0, slot.color, slot.present, false);
        let lh = lh(14.0);
        widgets::text(ui, x + 8.0 + 36.0 + 8.0, mid - lh / 2.0, lh, &name, style, ink);
        x += w + 16.0;
    }
}
