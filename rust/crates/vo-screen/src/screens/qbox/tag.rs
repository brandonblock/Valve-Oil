//! Writing a slot's spool tag from its filament page (mockup `tag-write`), as VO UI's `TagWriteDialog` writes it: the
//! slot is saved with the picked filament and color, then `VO_BOX_RFID_WRITE` writes them to the tag, while a card
//! over the page follows Valve Oil's write (`vo_box_rfid.job`) and says how it ended, in VO UI's words.

use super::BoxAction;
use crate::data::printer::Printer;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};
use serde_json::Value;

/// Where a write is.
#[derive(Clone, Debug, PartialEq)]
pub enum Phase {
    Running,
    Done,
    /// Failed, with the printer's message when the command itself failed.
    Failed(Option<String>),
}

/// A write started from the filament page.
#[derive(Clone, Debug, PartialEq)]
pub struct TagRun {
    pub slot: usize,
    /// The job number before this write; the write's job is a later one.
    pub after: u64,
    pub filament: String,
    pub color: Color,
    /// The Box turns the spool itself (nothing fed from the slot); else the operator turns it by hand.
    pub turns: bool,
    pub phase: Phase,
}

/// `vo_box_rfid.job`, as far as the card reads it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Job {
    pub run: u64,
    pub action: String,
    pub test: bool,
    pub seconds: Option<f64>,
    pub elapsed: f64,
    pub turn: f64,
    pub turned: f64,
    pub lost: f64,
    pub result: Option<(bool, bool, String, Option<String>)>,
}

pub fn job(p: &Printer) -> Option<Job> {
    let j = p.get("vo_box_rfid", "job");
    if !j.is_object() {
        return None;
    }
    let r = &j["result"];
    Some(Job {
        run: j["run"].as_u64().unwrap_or(0),
        action: j["action"].as_str().unwrap_or("").to_string(),
        test: j["test"].as_bool().unwrap_or(false),
        seconds: j["seconds"].as_f64(),
        elapsed: j["elapsed"].as_f64().unwrap_or(0.0),
        turn: j["turn"].as_f64().unwrap_or(0.0).abs(),
        turned: j["turned"].as_f64().unwrap_or(0.0),
        lost: j["lost"].as_f64().unwrap_or(0.0),
        result: r.is_object().then(|| {
            (
                r["written"].as_bool().unwrap_or(false),
                r["verified"].as_bool().unwrap_or(false),
                r["layout"].as_str().unwrap_or("").to_string(),
                r["reason"].as_str().map(String::from),
            )
        }),
    })
}

/// This write's job, once the printer reports it.
fn mine(p: &Printer, run: &TagRun) -> Option<Job> {
    job(p).filter(|j| j.run > run.after && j.action == "write" && !j.test)
}

/// Whether the Box turns the spool: matches `box_rfid.py`'s `_slot_empty` (QIDI counts the slot empty, neither
/// `slot_sync` nor `last_load_slot` names it, and its inlet sensor sees no filament).
pub fn turns(p: &Printer, slot: usize) -> bool {
    let name = format!("slot{slot}");
    let fed = p.variable(&name);
    if fed.as_f64().or_else(|| fed.as_str().and_then(|v| v.parse().ok())) != Some(0.0) {
        return false;
    }
    if p.variable("slot_sync").as_str() == Some(name.as_str())
        || p.variable("last_load_slot").as_str() == Some(name.as_str())
    {
        return false;
    }
    p.num(&format!("box_stepper {name}"), "runout_button") == Some(1.0)
}

/// `refusal`: why a tag wasn't written, in the operator's terms.
fn refusal(layout: &str, reason: Option<&str>) -> String {
    let brand = match layout {
        "anycubic" => Some("Anycubic"),
        "elegoo" => Some("Elegoo"),
        "creality" => Some("Creality"),
        "tigertag" => Some("TigerTag"),
        "opentag3d" => Some("OpenTag3D"),
        _ => None,
    };
    if let Some(brand) = brand {
        return format!("It holds {brand} data, which the Box already reads. Valve Oil writes only blank tags, QIDI spools’ tags, and tags it wrote before.");
    }
    match (layout, reason) {
        ("bambu", _) => "It’s a Bambu Lab tag, which the Box already reads. Bambu tags can’t be rewritten.".into(),
        ("locked", _) => "The tag is locked against writing.".into(),
        ("unsupported", _) => {
            "The Box can’t write this kind of tag. Use a MIFARE Classic 1K or NTAG213, 215, or 216 tag.".into()
        }
        (_, Some(r)) => format!("The tag {r}."),
        _ => "The tag holds data Valve Oil doesn’t write over.".into(),
    }
}

/// How a failed write ended: (bold first sentence, the rest).
fn failure(p: &Printer, run: &TagRun, message: Option<&str>) -> (String, String) {
    match mine(p, run).and_then(|j| j.result) {
        Some((false, _, layout, reason)) => ("Tag not written.".into(), refusal(&layout, reason.as_deref())),
        Some((true, false, _, _)) => {
            ("Tag not written.".into(), "The tag didn’t read back as written; it may have moved away mid-write.".into())
        }
        Some(_) => (String::new(), message.unwrap_or("").to_string()),
        None if message.is_none() || mine(p, run).is_some() => (
            "No tag came past the reader.".into(),
            "The Box reads a tag only on the side of the spool facing the reader. If the tag is on the other side, turn the spool over and try again.".into(),
        ),
        None => (String::new(), message.unwrap_or("").to_string()),
    }
}

/// The card over the filament page.
pub fn draw(ui: &mut Ui<Action>, p: &Printer, run: &TagRun, can_write: bool) {
    let screen = Rect::new(0.0, 0.0, 800.0, 480.0);
    let t = ui.theme;
    let (ink, ink_2, ink_3, accent_ink) = (t.ink, t.ink_2, t.ink_3, t.accent_ink);
    widgets::dim(ui, screen);
    // A touch outside the card closes it, as VO UI's dialog closes; the write carries on.
    ui.hit(screen, BoxAction::TagClose.into());
    let body = TextStyle::new(15.0, 400);
    let inner_w = 500.0 - 40.0;
    let message: Vec<(String, TextStyle, crate::gfx::color::Color)> = match &run.phase {
        Phase::Running => {
            let text = if run.turns {
                "The Box turns the spool backward until its tag comes past the reader, about one turn at most."
            } else {
                "Filament is fed from this slot, so the Box can’t turn the spool. Turn it slowly backward by hand for up to a minute."
            };
            vec![(text.to_string(), body, ink_2)]
        }
        Phase::Done => vec![
            ("Tag written and checked.".into(), TextStyle::new(15.0, BOLD), t.good),
            (
                format!("Whenever this spool is loaded into a Box slot, the slot is set to {}.", run.filament),
                body,
                ink_2,
            ),
            ("If the spool has a tag on the other side, flip it over before writing again.".into(), body, ink_2),
        ],
        Phase::Failed(m) => {
            let (lead, rest) = failure(p, run, m.as_deref());
            let mut out = Vec::new();
            if !lead.is_empty() {
                out.push((lead, TextStyle::new(15.0, BOLD), t.bad));
            }
            out.push((rest, body, ink_2));
            out
        }
    };
    let lines: Vec<(String, TextStyle, crate::gfx::color::Color)> = message
        .iter()
        .flat_map(|(text, style, color)| {
            widgets::wrap(ui, text, style, inner_w, 4).into_iter().map(move |l| (l, *style, *color))
        })
        .collect();
    let running = run.phase == Phase::Running;
    let lost = running && mine(p, run).is_some_and(|j| j.lost > 0.0);
    let progress_h = if running { 12.0 + lh(13.0) + 4.0 + 8.0 } else { 0.0 } + if lost { 6.0 + lh(13.0) } else { 0.0 };
    let h = 20.0 + 48.0 + 12.0 + lines.len() as f32 * lh(15.0) + progress_h + 16.0 + 52.0 + 20.0;
    let card = screen.center(500.0, h);
    widgets::card(ui, card);
    ui.hit(card, Action::Dismiss);
    let inner = card.inset(20.0);
    widgets::spool(ui, inner.x + 24.0, inner.y + 24.0, 48.0, Some(run.color), true, run.phase == Phase::Running);
    let tx = inner.x + 48.0 + 12.0;
    let label = format!("Write tag · Box {} · {}", run.slot / 4 + 1, crate::data::qbox::slot_label(run.slot));
    widgets::section_label(ui, tx, inner.y + 4.0, &label);
    let name_style = TextStyle::new(19.0, BOLD);
    widgets::text_fit(
        ui,
        tx,
        inner.y + 4.0 + lh(11.0) + 2.0,
        lh(19.0),
        &run.filament,
        name_style,
        ink,
        inner.right() - tx,
    );
    let mut y = inner.y + 48.0 + 12.0;
    for (line, style, color) in &lines {
        widgets::text(ui, inner.x, y, lh(15.0), line, *style, *color);
        y += lh(15.0);
    }
    if run.phase == Phase::Running {
        y += 12.0;
        let j = mine(p, run);
        let (now, right, pct) = match &j {
            Some(j) if run.turns && j.turn > 0.0 => (
                "Turning the spool to find its tag…",
                format!("{:.0} of {:.0} mm", j.turned, j.turn),
                j.turned / j.turn,
            ),
            Some(j) if !run.turns && j.seconds.is_some() => {
                let secs = j.seconds.unwrap_or(0.0);
                let left = (secs - j.elapsed).max(0.0).round();
                ("Turn the spool slowly backward by hand…", format!("{left:.0} s left"), j.elapsed / secs.max(1.0))
            }
            _ if run.turns => ("Turning the spool to find its tag…", String::new(), 0.0),
            _ => ("Turn the spool slowly backward by hand…", String::new(), 0.0),
        };
        let small = TextStyle::new(13.0, SEMIBOLD);
        widgets::text(ui, inner.x, y, lh(13.0), now, small, accent_ink);
        widgets::text_right(ui, inner.right(), y, lh(13.0), &right, TextStyle::new(13.0, 400), ink_3);
        y += lh(13.0) + 4.0;
        widgets::bar(ui, Rect::new(inner.x, y, inner.w, 8.0), pct.clamp(0.0, 1.0) as f32);
        if lost {
            let text = "The tag moved away before it could be written; trying again as it comes past.";
            widgets::text_fit(ui, inner.x, y + 8.0 + 6.0, lh(13.0), text, TextStyle::new(13.0, 400), ink_3, inner.w);
        }
    }
    let row = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    match &run.phase {
        Phase::Running => {
            widgets::button(ui, row, ButtonKind::Plain, Label::new("Hide", 16.0), BoxAction::TagClose.into(), true)
        }
        Phase::Done => {
            let (again, done) = row.split_left((row.w - 12.0) / 2.0, 12.0);
            widgets::button(
                ui,
                again,
                ButtonKind::Plain,
                Label::new("Write again", 16.0),
                BoxAction::WriteTag.into(),
                can_write,
            );
            widgets::button(ui, done, ButtonKind::Primary, Label::new("Done", 16.0), BoxAction::TagClose.into(), true);
        }
        Phase::Failed(_) => {
            let (close, again) = row.split_left((row.w - 12.0) / 2.0, 12.0);
            widgets::button(ui, close, ButtonKind::Plain, Label::new("Close", 16.0), BoxAction::TagClose.into(), true);
            let label = Label::new("Try again", 16.0);
            widgets::button(ui, again, ButtonKind::Primary, label, BoxAction::TagAgain.into(), true);
        }
    }
}

/// The toast when a write ends after its card was closed, as VO UI's.
pub fn ended_toast(slot: usize, filament: &str, ok: bool) -> String {
    let label = crate::data::qbox::slot_label(slot);
    if ok {
        format!("{label}’s spool tag now holds {filament}.")
    } else {
        format!("{label}’s spool tag wasn’t written.")
    }
}

/// A fixture's tag card: `{"phase": "running" | "done" | "failed", "message": "..."}` with the job in the status.
pub fn from_fixture(v: &Value, slot: usize, filament: String, color: Color) -> Option<TagRun> {
    let phase = match v["phase"].as_str()? {
        "done" => Phase::Done,
        "failed" => Phase::Failed(v["message"].as_str().map(String::from)),
        _ => Phase::Running,
    };
    Some(TagRun {
        slot,
        after: v["after"].as_u64().unwrap_or(0),
        filament,
        color,
        turns: v["turns"].as_bool().unwrap_or(false),
        phase,
    })
}
