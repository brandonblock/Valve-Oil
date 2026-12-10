//! Paused after a runout (mockup `runout`, approved 2026-12-06): which slot or spool ran out and the sources
//! `vo_box_runout_continue` offers to continue from, in its order, each continuing the print with VO UI's
//! `VO_RUNOUT_CONTINUE`. The one QIDI's reload would pick comes first, and the external spool, after a Box slot
//! runout, last on a row of its own. Resume tries what ran out again. While a continue or resume runs, every choice
//! waits.

use super::super::frame::CONTENT;
use super::super::printing;
use super::super::Action;
use super::{PrintAction, PrintView, Runout};
use crate::data::qbox::{self, Slot, EXTERNAL_SLOT};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL};

const GAP: f32 = 12.0;
const COLUMN: f32 = 232.0;
const CHOICE: f32 = 64.0;

/// What the card says under its title: what continuing does, or what's loading.
fn hint(r: &Runout, label: &str, loading: Option<(usize, String)>) -> String {
    let family = &r.family;
    match loading {
        Some((EXTERNAL_SLOT, _)) => {
            "Heating the nozzle. Push the external spool's filament into the toolhead, and the print resumes \
             once it's loaded."
                .into()
        }
        Some((_, name)) => format!("Loading {name} and resuming the print…"),
        None if r.external() && family.is_empty() => {
            "The external spool has no filament set, so every loaded Box slot is offered. Or load the external \
             spool and resume."
                .into()
        }
        None if r.external() => format!("Continue from a {family} Box slot, or load the external spool and resume."),
        None if family.is_empty() => {
            format!(
                "{label}'s filament has no material set, so every loaded slot is offered. Resume tries {label} again."
            )
        }
        None => format!(
            "Continue from a {family} slot in any color, the external spool, or a new spool in {label}. Resume tries \
             {label} again."
        ),
    }
}

/// What the card says when no Box slot is offered.
fn none_offered(r: &Runout) -> String {
    match (r.external(), r.family.as_str()) {
        (true, "") => "No Box slot holds filament. Load the external spool and resume.".into(),
        (true, family) => format!("No Box slot holds {family}. Load the external spool and resume."),
        (false, "") => "No Box slot holds filament. Load a spool to continue.".into(),
        (false, family) => format!("No loaded slot holds {family}. Load a spool to continue."),
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &PrintView, r: &Runout) {
    let (card, column) = CONTENT.split_right(COLUMN, GAP);
    widgets::card(ui, card);
    printing::heater_column(ui, column, s);
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    let inner = card.inset(16.0);
    let b = qbox::derive(&s.printer, s.filament_list.as_ref());
    let out = b.slot(r.slot);
    let label = out.map_or_else(|| r.slot.to_string(), |o| o.label.clone());
    let resuming = s.printer.get("vo_pause_timeout", "resuming").as_bool() == Some(true) || view.resume_sent.is_some();
    let loading = r.continuing.or(view.continuing.map(|(slot, _)| slot));
    let busy = loading.is_some() || resuming;

    // What ran out, and what to do.
    if let Some(o) = out {
        // The filament that ran out, drawn as it was loaded.
        widgets::spool(ui, inner.x + 25.0, inner.y + 25.0, 44.0, o.color, o.color.is_some() || o.present, false);
    }
    let x = inner.x + 50.0 + GAP;
    let w = inner.right() - x;
    let title = if r.external() { "The external spool ran out".to_string() } else { format!("{label} ran out") };
    widgets::text_fit(ui, x, inner.y, lh(20.0), &title, TextStyle::new(20.0, BOLD), ink, w);
    let name = |slot: usize| b.slot(slot).map_or_else(|| slot.to_string(), |sl| sl.label.clone());
    let hint = hint(r, &label, loading.map(|slot| (slot, name(slot))));
    let style = TextStyle::new(14.0, 400);
    let lines = widgets::wrap(ui, &hint, &style, w, 4);
    for (i, line) in lines.iter().enumerate() {
        widgets::text(ui, x, inner.y + lh(20.0) + i as f32 * lh(14.0), lh(14.0), line, style, ink_2);
    }
    let mut y = (inner.y + lh(20.0) + lines.len() as f32 * lh(14.0)).max(inner.y + 50.0) + GAP;

    if !r.error.is_empty() && loading.is_none() {
        let h = 8.0 + lh(13.0) + 8.0;
        let box_r = Rect::new(inner.x, y, inner.w, h);
        ui.push(Step::Box { r: box_r, radius: 8.0, fill: t.bad_tint, ring: None });
        let style = TextStyle::new(13.0, 400);
        widgets::text_fit(ui, box_r.x + 10.0, box_r.y + 8.0, lh(13.0), &r.error, style, t.bad, box_r.w - 20.0);
        y = box_r.bottom() + GAP;
    }

    // Resume, Tune, Cancel.
    let row = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    let third = (row.w - 2.0 * GAP) / 3.0;
    let resume = Rect::new(row.x, row.y, third, row.h);
    if resuming {
        let label = Label::new("Resuming…", 16.0).icon(Icon::LoaderCircle, 18.0);
        widgets::button(ui, resume, ButtonKind::Plain, label, Action::Resume, false);
    } else if r.external() {
        let label = Label::new("Resume", 16.0).icon(Icon::Play, 18.0);
        widgets::button(ui, resume, ButtonKind::Plain, label, Action::Resume, !busy);
    } else {
        widgets::button(ui, resume, ButtonKind::Plain, Label::new("", 16.0), Action::Resume, !busy);
        let fade = if busy { 0.45 } else { 1.0 };
        let top = resume.center_y() - (lh(16.0) + 11.0 * 1.5) / 2.0;
        let main = Label::new("Resume", 16.0).icon(Icon::Play, 18.0);
        widgets::centered_label(
            ui,
            Rect::new(resume.x, top, resume.w, lh(16.0)),
            &main,
            CONTROL,
            6.0,
            ink.with_alpha(fade),
        );
        let sub = format!("tries {label} again");
        let sub_style = TextStyle::new(11.0, CONTROL);
        let fitted = ui.fit(&sub, &sub_style, resume.w - 12.0);
        let sw = ui.measure(&fitted, &sub_style);
        let color = ink_3.with_alpha(fade);
        widgets::text(ui, resume.center_x() - sw / 2.0, top + lh(16.0), 11.0 * 1.5, &fitted, sub_style, color);
    }
    printing::tune_cancel(ui, Rect::new(resume.right() + GAP, row.y, row.w - third - GAP, row.h), s);

    // The choices: the Box slots in as many columns as they need, then the external spool across the card.
    let slots: Vec<&Slot> = r.choices.iter().filter(|i| **i != EXTERNAL_SLOT).filter_map(|i| b.slot(*i)).collect();
    let external = r.choices.contains(&EXTERNAL_SLOT).then(|| b.slot(EXTERNAL_SLOT)).flatten();
    let note = if slots.is_empty() {
        Some((none_offered(r), ink_2))
    } else if r.external() && loading.is_none() {
        Some(("A Box slot loads through the Box hub, so its tube has to reach the toolhead.".to_string(), ink_3))
    } else {
        None
    };
    if let Some((text, color)) = note {
        let style = TextStyle::new(13.0, 400);
        for line in widgets::wrap(ui, &text, &style, inner.w, 2) {
            widgets::text(ui, inner.x, y, lh(13.0), &line, style, color);
            y += lh(13.0);
        }
        y += GAP;
    }
    let area = Rect::new(inner.x, y, inner.w, row.y - GAP - y);
    let rows = ((area.h + 8.0) / (CHOICE + 8.0)).floor() as usize;
    let rows = rows.saturating_sub(external.is_some() as usize).max(1);
    let mut cols = 2;
    while slots.len() > rows * cols && cols < 4 {
        cols += 1;
    }
    let cw = (area.w - 8.0 * (cols as f32 - 1.0)) / cols as f32;
    let shown = slots.len().min(rows * cols);
    for (i, slot) in slots.iter().take(shown).enumerate() {
        let (c, rw) = ((i % cols) as f32, (i / cols) as f32);
        let br = Rect::new(area.x + c * (cw + 8.0), area.y + rw * (CHOICE + 8.0), cw, CHOICE);
        let suggestion = r.suggested == Some(slot.index);
        let sub = if slot.index == r.slot {
            "New spool".to_string()
        } else if suggestion {
            "Same filament".to_string()
        } else {
            slot.name.clone().or_else(|| slot.kind.clone()).unwrap_or_else(|| "Unknown filament".into())
        };
        choice(ui, br, slot, &slot.label, &sub, suggestion, busy, loading == Some(slot.index));
    }
    if let Some(ext) = external {
        let rw = shown.div_ceil(cols) as f32;
        let br = Rect::new(area.x, area.y + rw * (CHOICE + 8.0), area.w, CHOICE);
        let sub = "Push its filament in when the nozzle is hot";
        choice(ui, br, ext, "External spool", sub, false, busy, loading == Some(EXTERNAL_SLOT));
    }
}

/// A slot to continue from: its spool, label, and a line under it; the suggestion in the accent.
fn choice(
    ui: &mut Ui<Action>,
    r: Rect,
    slot: &Slot,
    label: &str,
    sub: &str,
    suggestion: bool,
    busy: bool,
    loading: bool,
) {
    let t = ui.theme;
    let kind = if suggestion { ButtonKind::Primary } else { ButtonKind::Plain };
    let action = Action::Print(PrintAction::Continue(slot.index));
    widgets::button(ui, r, kind, Label::new("", 15.0), action, !busy);
    let fade = if busy { 0.45 } else { 1.0 };
    let (ink, sub_ink) = if suggestion { (t.on_accent, t.on_accent.with_alpha(0.8)) } else { (t.ink, t.ink_2) };
    let (ink, sub_ink) =
        (ink.with_alpha(fade * ink.a as f32 / 255.0), sub_ink.with_alpha(fade * sub_ink.a as f32 / 255.0));
    let x = r.x + 12.0;
    if loading {
        ui.push(Step::Icon { icon: Icon::LoaderCircle, x: x + 9.0, y: r.center_y() - 9.0, size: 18.0, color: ink });
    } else {
        widgets::spool(ui, x + 21.0, r.center_y(), 36.0, slot.color, slot.present, false);
    }
    let tx = x + 42.0 + 10.0;
    let w = r.right() - 12.0 - tx;
    let (h1, h2) = (15.0 * 1.25, 12.0 * 1.25);
    let top = r.center_y() - (h1 + h2) / 2.0;
    widgets::text_fit(ui, tx, top, h1, label, TextStyle::new(15.0, BOLD), ink, w);
    widgets::text_fit(ui, tx, top + h1, h2, sub, TextStyle::new(12.0, CONTROL), sub_ink, w);
}
