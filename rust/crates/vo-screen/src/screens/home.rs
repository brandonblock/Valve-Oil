//! Home between prints (mockup `home`): the heaters with what each is doing and their last ten minutes, and Preheat
//! beside them (Cool down while any heater has a target); the last print with the slicer's picture and how it ended;
//! the loaded filament with what's left on the spool when Spoolman is on, and Unload and Eject; and the fans, with a
//! Box's drying at the end while one dries. The Box's slots are on the Box tab, not here, so any number of Boxes fits.

use super::control::{self, Sub};
use super::frame::CONTENT;
use super::preheat;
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
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, Tone, BOLD, SEMIBOLD};

const GAP: f32 = 12.0;
/// 12 padding, the 21 name row, 6, the 30.84 reading row, 6, the 28 sparkline, 12.
const HEATER_ROW: f32 = 115.84;
/// The fans strip.
const STRIP_ROW: f32 = 58.0;
/// Preheat's tile beside the heaters.
const HEAT_TILE: f32 = 104.0;

pub fn draw(ui: &mut Ui<Action>, s: &State) {
    let c = CONTENT;
    let b = qbox::derive(&s.printer, s.filament_list.as_ref());
    let (heaters_row, rest) = c.split_top(HEATER_ROW, GAP);
    let fans = crate::data::control::fans(&s.printer);
    let drying = b.climates.iter().any(|c| c.target.is_some_and(|t| t > 0.0));
    let middle = if !fans.is_empty() || drying {
        let (middle, strip) = rest.split_bottom(STRIP_ROW, GAP);
        fans_strip(ui, strip, s, &b, &fans);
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

/// The heater tiles, one column each (three on a Max 4: nozzle, bed, chamber), and Preheat, or Cool down while any
/// heater has a target.
fn heaters(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let list: Vec<Heater> = control::heaters(&s.printer).into_iter().take(4).collect();
    if list.is_empty() {
        return;
    }
    let (r, tile) = r.split_right(HEAT_TILE, GAP);
    let heating = list.iter().any(|h| s.printer.num(&h.object, "target").unwrap_or(0.0) > 0.0);
    let (kind, label, icon, action) = if heating {
        (ButtonKind::Plain, "Cool down", Icon::Snowflake, Action::Control(control::Act::CoolDown))
    } else {
        (ButtonKind::Primary, "Preheat", Icon::Flame, Action::Preheat(preheat::Act::Open))
    };
    let ready = s.printer.klippy == Klippy::Ready;
    widgets::button(ui, tile, kind, Label::new("", 15.0), action, ready);
    // The icon over the label, as the mockup's tile stacks them.
    let ink = match (kind, ready) {
        (_, false) => ui.theme.ink_3,
        (ButtonKind::Primary, _) => ui.theme.on_accent,
        _ => ui.theme.ink,
    };
    let style = TextStyle::new(15.0, widgets::CONTROL);
    let block = 26.0 + 6.0 + lh(15.0);
    let top = tile.center_y() - block / 2.0;
    ui.push(Step::Icon { icon, x: tile.center_x() - 13.0, y: top, size: 26.0, color: ink });
    let w = ui.measure(label, &style);
    widgets::text(ui, tile.center_x() - w / 2.0, top + 32.0, lh(15.0), label, style, ink);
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
    let doing = match log.and_then(|l| trend(&l.temps, target)) {
        Some(Trend::Holding) => "Holding".to_string(),
        Some(Trend::Eta(secs)) => format!("Heating · {}", format::duration(secs)),
        Some(Trend::Rate(r)) if r < 0.0 => format!("Cooling {}", rate_text(r)),
        Some(Trend::Rate(r)) => format!("Warming {}", rate_text(r)),
        Some(Trend::Steady) => "Steady".to_string(),
        None => String::new(),
    };
    let num = TextStyle::new(30.0, BOLD);
    let small = TextStyle::new(13.0, 400);
    // Beside the narrower tiles next to Preheat, the trend drops its word when it doesn't fit.
    let room = inner.w - ui.measure(&reading, &num) - 8.0;
    let doing = if ui.measure(&doing, &small) <= room {
        doing
    } else {
        match log.and_then(|l| trend(&l.temps, target)) {
            Some(Trend::Eta(secs)) => format::duration(secs),
            Some(Trend::Rate(r)) => rate_text(r),
            _ => doing,
        }
    };
    widgets::text_runs(ui, inner.x, base, &[(&reading, num, ink, 0.0), (&doing, small, ink_2, 8.0)]);
    if let Some(log) = log {
        widgets::spark(ui, Rect::new(inner.x, inner.bottom() - 28.0, inner.w, 28.0), log, color, None, 10.0);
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
    // Only what fits where the filament is, as the Box tab shows it: Unload and Eject at the toolhead. With nothing
    // loaded, the Box tab, where every slot loads; with no Box, the external spool's Load or Unload.
    let model = crate::data::box_model::derive(s);
    let row = Rect::new(inner.x, inner.bottom() - 44.0, inner.w, 44.0);
    let shown_slot = slot.map(|sl| sl.index).or((b.box_count == 0).then_some(EXTERNAL_SLOT));
    let mut buttons: Vec<(&str, Icon, BoxAction, bool)> = Vec::new();
    if let Some(sl) = shown_slot.and_then(|i| model.slot(i)) {
        let shown = crate::data::box_model::shown_buttons(&model, sl);
        let a = crate::data::box_model::slot_actions(&model, sl);
        if shown.load {
            buttons.push(("Load", Icon::ArrowDownToLine, BoxAction::Load(sl.index), a.load));
        }
        if shown.unload {
            buttons.push(("Unload", Icon::ArrowUpFromLine, BoxAction::Unload(sl.index), a.unload));
        }
        if shown.eject {
            buttons.push(("Eject", Icon::Eject, BoxAction::Eject(sl.index), a.eject));
        }
    }
    if buttons.is_empty() {
        if b.box_count > 0 {
            let label = Label::new("Box", 15.0).icon(Icon::Box, 17.0);
            widgets::button(ui, row, ButtonKind::Plain, label, Action::Box(BoxAction::Open(None)), true);
        }
        return;
    }
    let n = buttons.len() as f32;
    let w = (row.w - 8.0 * (n - 1.0)) / n;
    for (k, (label, icon, action, on)) in buttons.into_iter().enumerate() {
        let r = Rect::new(row.x + k as f32 * (w + 8.0), row.y, w, row.h);
        widgets::button(ui, r, ButtonKind::Plain, Label::new(label, 15.0).icon(icon, 17.0), Action::Slot(action), on);
    }
}

/// A fan's short name on the strip.
fn fan_label(object: &str) -> &'static str {
    match object {
        "fan_generic auxiliary_cooling_fan" => "Aux",
        "fan_generic chamber_circulation_fan" => "Exhaust",
        _ => "Part",
    }
}

/// The fans at a glance, which open Control's Fans, and a Box's drying or heating at the right while one runs, which
/// opens that Box.
fn fans_strip(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxState, fans: &[crate::data::control::Fan]) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, accent_ink, line) = (t.ink, t.ink_2, t.ink_3, t.accent_ink, t.line);
    widgets::card(ui, r);
    let inner = r.inset_xy(16.0, 6.0);
    let mid = inner.center_y();
    // The drying at the right first, so the fans know where to stop.
    let heating: Vec<_> = b.climates.iter().filter(|c| c.target.is_some_and(|t| t > 0.0)).collect();
    let right;
    if let Some(first) = heating.first() {
        let lh1 = 14.0 * 1.25;
        let lh2 = 13.0 * 1.25;
        let top = mid - (lh1 + lh2) / 2.0;
        let left_of = |c: &crate::data::qbox::Climate| {
            crate::data::box_model::dry_left(s.box_dry.get(&c.number), Some(c), s.now)
                .map(|(l, _)| l)
                .filter(|l| *l > 0.0)
        };
        let (what, left, second) = if heating.len() == 1 {
            let target = first.target.unwrap_or(0.0);
            let what = if first.drying { format!("Drying {target:.0}°") } else { format!("Heating {target:.0}°") };
            let climate = [first.humidity.map(|v| format!("{v:.0}%")), first.temperature.map(|v| format!("{v:.0} °C"))]
                .into_iter()
                .flatten();
            let second =
                std::iter::once(format!("Box {}", first.number)).chain(climate).collect::<Vec<_>>().join(" · ");
            (what, left_of(first), second)
        } else {
            let soonest = heating
                .iter()
                .filter_map(|c| left_of(c))
                .fold(None, |m: Option<f64>, l| Some(m.map_or(l, |m| m.min(l))));
            let names = heating.iter().map(|c| format!("Box {}", c.number)).collect::<Vec<_>>().join(", ");
            (format!("{} Boxes drying", heating.len()), soonest, names)
        };
        let left = left.map_or(String::new(), |l| format!(" · {}", format::duration(l)));
        let runs = [
            (what.as_str(), TextStyle::new(14.0, SEMIBOLD), accent_ink, 0.0),
            (left.as_str(), TextStyle::new(14.0, SEMIBOLD), ink, 0.0),
        ];
        let w1 = widgets::runs_width(ui, &runs);
        let w2 = ui.measure(&second, &TextStyle::new(13.0, 400));
        let w = w1.max(w2);
        let x = inner.right() - w;
        widgets::text_runs(ui, x, baseline(top, lh1, 14.0), &runs);
        widgets::text(ui, x, top + lh1, lh2, &second, TextStyle::new(13.0, 400), ink_2);
        let icon_x = x - 10.0 - 18.0;
        ui.push(Step::Icon { icon: Icon::Droplets, x: icon_x, y: mid - 9.0, size: 18.0, color: accent_ink });
        let divider = icon_x - 16.0;
        ui.push(Step::Box { r: Rect::new(divider, r.y + 10.0, 1.0, r.h - 20.0), radius: 0.0, fill: line, ring: None });
        let open = BoxAction::Open(Some((first.number - 1) * 4));
        ui.hit(Rect::new(divider, r.y, r.right() - divider, r.h), Action::Box(open));
        right = divider - 16.0;
    } else {
        ui.push(Step::Icon {
            icon: Icon::ChevronRight,
            x: inner.right() - 20.0,
            y: mid - 10.0,
            size: 20.0,
            color: ink_3,
        });
        right = inner.right() - 20.0 - 16.0;
    }
    if fans.is_empty() {
        return;
    }
    ui.hit(Rect::new(r.x, r.y, right + 16.0 - r.x, r.h), Action::ControlTab(Sub::Fans));
    let mut x = inner.x + widgets::section_label(ui, inner.x, mid - lh(11.0) / 2.0, "Fans") + 16.0;
    for fan in fans {
        let pct = crate::data::control::fan_percent(&s.printer, &fan.object);
        let name = fan_label(&fan.object);
        let value = if pct > 0.0 { format!("{pct:.0}%") } else { "Off".to_string() };
        let (name_style, value_style) = (TextStyle::new(14.0, 400), TextStyle::new(15.0, BOLD));
        let w = 17.0 + 8.0 + ui.measure(name, &name_style) + 8.0 + ui.measure(&value, &value_style);
        if x + w > right {
            break;
        }
        let icon_color = if pct > 0.0 { accent_ink } else { ink_3 };
        ui.push(Step::Icon { icon: Icon::Fan, x, y: mid - 8.5, size: 17.0, color: icon_color });
        let tx = x + 17.0 + 8.0;
        widgets::text_runs(
            ui,
            tx,
            baseline(mid - lh(15.0) / 2.0, lh(15.0), 15.0),
            &[(name, name_style, ink_2, 0.0), (&value, value_style, if pct > 0.0 { ink } else { ink_3 }, 8.0)],
        );
        x += w + 16.0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;
    use crate::screens::{build, Look};
    use std::path::Path;

    fn offered(name: &str, edit: impl Fn(&mut State)) -> Vec<Action> {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name);
        let (mut s, v) = crate::fixture::load(&path).unwrap();
        edit(&mut s);
        let fonts = Fonts::new();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        build(&s, &look, &v, &fonts, None).hits.into_iter().map(|(_, a)| a).collect()
    }

    #[test]
    fn home_offers_preheat_the_loaded_slots_buttons_and_the_fans() {
        let hits = offered("home-ready.json", |_| {});
        assert!(hits.contains(&Action::Preheat(preheat::Act::Open)));
        assert!(
            hits.contains(&Action::Slot(BoxAction::Unload(1))) && hits.contains(&Action::Slot(BoxAction::Eject(1)))
        );
        assert!(!hits.iter().any(|a| matches!(a, Action::Slot(BoxAction::Load(_)))), "1B is at the toolhead");
        assert!(hits.contains(&Action::ControlTab(Sub::Fans)));
        assert!(hits.contains(&Action::Box(BoxAction::Open(Some(0)))), "the drying opens Box 1");
    }

    #[test]
    fn a_heater_with_a_target_turns_preheat_into_cool_down() {
        let hits = offered("home-heating.json", |_| {});
        assert!(hits.contains(&Action::Control(control::Act::CoolDown)));
        assert!(!hits.contains(&Action::Preheat(preheat::Act::Open)));
    }
}
