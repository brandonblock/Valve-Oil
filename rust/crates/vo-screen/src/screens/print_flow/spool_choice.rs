//! Paused at the print's start to ask about the external spool (OpenSpec change `external-spool-with-box`). Valve
//! Oil's print start found filament at the toolhead with the Box hub clear, in a print that uses several filaments or
//! doesn't say how many, and paused before any Box motion. Print from the external spool sends Resume, which Valve
//! Oil's RESUME takes as the answer. Cancel print is the print's own Cancel, which asks first or cancels when held.

use super::super::frame::CONTENT;
use super::super::printing;
use super::super::Action;
use super::PrintView;
use crate::data::files::truthy;
use crate::data::printer::Printer;
use crate::data::qbox::{self, EXTERNAL_SLOT};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD};

/// Valve Oil's macro holding the question while it waits.
pub const MACRO: &str = "gcode_macro _VO_START_SPOOL_CHOICE";
const GAP: f32 = 12.0;
const COLUMN: f32 = 232.0;
const TITLE: &str = "Filament is loaded from the external spool";
const BODY: &str =
    "The toolhead has filament and the Box hub is empty. Print every filament from the external spool, or cancel the print.";

/// The print is paused at its start, waiting for the answer.
pub fn pending(p: &Printer) -> bool {
    p.text("print_stats", "state") == "paused" && truthy(p.get(MACRO, "pending"))
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &PrintView) {
    let (card, column) = CONTENT.split_right(COLUMN, GAP);
    widgets::card(ui, card);
    printing::heater_column(ui, column, s);
    let t = ui.theme;
    let (ink, ink_2) = (t.ink, t.ink_2);
    let inner = card.inset(16.0);
    let b = qbox::derive(&s.printer, s.filament_list.as_ref());
    if let Some(ext) = b.slot(EXTERNAL_SLOT) {
        widgets::spool(ui, inner.x + 25.0, inner.y + 25.0, 44.0, ext.color, true, false);
    }
    let x = inner.x + 50.0 + GAP;
    let w = inner.right() - x;
    let title = TextStyle::new(20.0, BOLD);
    let mut y = inner.y;
    for line in widgets::wrap(ui, TITLE, &title, w, 2) {
        widgets::text(ui, x, y, lh(20.0), &line, title, ink);
        y += lh(20.0);
    }
    y += 6.0;
    let body = TextStyle::new(14.0, 400);
    for line in widgets::wrap(ui, BODY, &body, w, 4) {
        widgets::text(ui, x, y, lh(14.0), &line, body, ink_2);
        y += lh(14.0);
    }

    let resuming = s.printer.get("vo_pause_timeout", "resuming").as_bool() == Some(true) || view.resume_sent.is_some();
    let ready = s.printer.klippy == crate::data::printer::Klippy::Ready;
    let cancel = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    let print = Rect::new(inner.x, cancel.y - GAP - 52.0, inner.w, 52.0);
    if resuming {
        let label = Label::new("Resuming…", 16.0).icon(Icon::LoaderCircle, 18.0);
        widgets::button(ui, print, ButtonKind::Primary, label, Action::Resume, false);
    } else {
        let label = Label::new("Print from the external spool", 16.0).icon(Icon::Play, 18.0);
        widgets::button(ui, print, ButtonKind::Primary, label, Action::Resume, ready);
    }
    let label = Label::new("Cancel print", 16.0).icon(Icon::X, 20.0);
    widgets::button(ui, cancel, ButtonKind::Danger, label, Action::Cancel, ready);
}

#[cfg(test)]
mod tests {
    use super::super::{screen, Screen};
    use super::*;
    use crate::data::job::Job;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;
    use crate::screens::{build, Look, View};
    use serde_json::json;
    use std::path::Path;

    fn load() -> (State, View) {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/spool-choice.json");
        crate::fixture::load(&path).unwrap()
    }

    fn targets(s: &State, v: &View) -> Vec<Action> {
        let fonts = Fonts::new();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        build(s, &look, v, &fonts, None).hits.into_iter().map(|(_, a)| a).collect()
    }

    #[test]
    fn the_paused_start_asks_and_answers_with_resume_or_cancel() {
        let (mut s, v) = load();
        assert!(pending(&s.printer));
        assert_eq!(screen(&s, &v.print, &Job::read(&s.printer)), Some(Screen::SpoolChoice));
        let offered = targets(&s, &v);
        assert!(offered.contains(&Action::Resume), "Print from the external spool resumes");
        assert!(offered.contains(&Action::Cancel), "Cancel print asks, or cancels when held");
        assert!(!offered.contains(&Action::Tune));

        // While Resume runs, it waits; Cancel stays.
        s.printer.merge(&json!({"vo_pause_timeout": {"resuming": true}}));
        let offered = targets(&s, &v);
        assert!(!offered.contains(&Action::Resume) && offered.contains(&Action::Cancel));

        // Answered, or paused for something else: no question.
        let (mut s, v) = load();
        s.printer.merge(&json!({MACRO: {"pending": 0}}));
        assert!(!pending(&s.printer));
        assert_ne!(screen(&s, &v.print, &Job::read(&s.printer)), Some(Screen::SpoolChoice));
        let (mut s, _) = load();
        s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        assert!(!pending(&s.printer), "only while paused");
    }

    #[test]
    fn the_question_is_subscribed() {
        let (s, _) = load();
        assert_eq!(s.printer.subscription()["objects"][MACRO], json!(["pending"]));
    }
}
