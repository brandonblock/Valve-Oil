//! A Box slot's spool has a blank tag (`vo_box_rfid.blank_tags`): a card over the content asks which filament the
//! spool is, one slot at a time. Choose filament opens the Box tab's filament page for the slot, its saved filament
//! and color picked, where Set and write tag answers with `VO_BOX_RFID_BLANK_TAG`: the slot is set to it now, and the
//! tag is written the next time it comes past the reader. Not now puts the question off until the screen restarts,
//! and Don't ask for this spool sends `IGNORE=1`. The rail and the top bar stay in reach, Stop included.

use super::frame::{BAR, RAIL};
use super::qbox::Page;
use super::{Action, Tab, View};
use crate::data::box_model::{self as model, BlankTag};
use crate::data::i18n::Language;
use crate::data::printer::Klippy;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD};

/// What the card covers: everything but the rail and the top bar.
pub const AREA: Rect = Rect::new(RAIL, BAR, 800.0 - RAIL, 480.0 - BAR);
pub const BODY: &str =
    "Which filament is it? The slot is set to it now, and the tag is written the next time it comes past the reader.";
pub const CHOOSE: &str = "Choose filament";
pub const LATER: &str = "Not now";
pub const IGNORE: &str = "Don't ask for this spool";

/// The questions this screen holds back, each by slot and tag.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Asked {
    /// Put off with Not now, until the screen restarts.
    pub later: Vec<(usize, String)>,
    /// Answered or ignored here, until Klipper's status no longer asks or Klipper refuses the command.
    pub sent: Vec<(usize, String)>,
}

impl Asked {
    fn holds(&self, t: &BlankTag) -> bool {
        let key = |(slot, tag): &(usize, String)| *slot == t.slot && *tag == t.tag;
        self.later.iter().any(key) || self.sent.iter().any(key)
    }

    /// Forgets the sent answers Klipper no longer asks about: answered, ignored, or the question went.
    pub fn settle(&mut self, tags: &[BlankTag]) -> bool {
        let before = self.sent.len();
        self.sent.retain(|(slot, tag)| tags.iter().any(|t| t.open() && t.slot == *slot && t.tag == *tag));
        self.sent.len() != before
    }
}

/// What a touch on the card asks.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Act {
    /// Choose filament: the slot's filament page, to answer.
    Choose(usize),
    /// Not now, for the slot and tag.
    Later(usize, String),
    /// Don't ask for this spool, for the slot and tag.
    Ignore(usize, String),
    /// Anywhere else on the card or under it: nothing, so nothing under the card takes it.
    Covered,
}

/// The tag the Box tab's filament page is answering, while it shows.
pub fn answering(view: &View) -> Option<&str> {
    match &view.qbox.page {
        Page::Edit(e) if view.tab == Tab::Box => e.blank.as_deref(),
        _ => None,
    }
}

/// The question to ask: the first open one in slot order that this screen hasn't put off or answered, on a slot whose
/// filament can be set now, while Klipper is ready and Valve Oil takes the answer. Nothing while the screen sleeps,
/// while a dialog, a print page's overlay, or the filament page answering a blank tag shows.
pub fn shown(s: &State, view: &View) -> Option<BlankTag> {
    if !s.connected || s.printer.klippy != Klippy::Ready || view.standby || view.dialog.is_some() {
        return None;
    }
    if (view.tab == Tab::Home && view.print.overlay.is_some()) || answering(view).is_some() {
        return None;
    }
    let tags = model::blank_tags(&s.printer);
    if !tags.iter().any(BlankTag::open) {
        return None;
    }
    let b = model::derive(s);
    if !b.can_answer_blank_tag {
        return None;
    }
    tags.into_iter()
        .filter(|t| t.open() && !view.blank_tag.holds(t))
        .find(|t| b.slot(t.slot).is_some_and(|sl| model::edit_free(&b, sl)))
}

/// The card's title.
pub fn title(label: &str, language: Language) -> String {
    match language {
        Language::English => format!("{label}’s spool has a blank tag"),
        Language::Russian => format!("На катушке {label} пустая метка"),
        Language::Hungarian => format!("Üres tekercscímke · {label}"),
        Language::Chinese => format!("{label} 的料盘标签是空白的"),
        Language::Japanese => format!("{label}のスプールのタグは空です"),
        Language::French => format!("L’étiquette de la bobine {label} est vierge"),
    }
}

const CARD_W: f32 = 600.0;
const PAD: f32 = 24.0;
const ICON: f32 = 30.0;
const TITLE_SIZE: f32 = 21.0;
const BODY_SIZE: f32 = 16.0;
const BUTTON_H: f32 = 56.0;

/// Draws the question over the content area.
pub fn draw(ui: &mut Ui<Action>, q: &BlankTag) {
    let t = ui.theme;
    widgets::dim(ui, AREA);
    ui.hit(AREA, Action::BlankTag(Act::Covered));

    let inner_w = CARD_W - 2.0 * PAD;
    let title_x = ICON + 12.0;
    let title_style = TextStyle::new(TITLE_SIZE, BOLD);
    let title_lines = widgets::wrap(ui, &title(&q.label, ui.locale()), &title_style, inner_w - title_x, 2);
    let body_style = TextStyle::new(BODY_SIZE, 400);
    let body = widgets::wrap(ui, ui.tr(BODY), &body_style, inner_w, 4);
    let title_h = (title_lines.len() as f32 * lh(TITLE_SIZE)).max(ICON);
    let h = PAD + title_h + 12.0 + body.len() as f32 * lh(BODY_SIZE) + 22.0 + BUTTON_H + PAD;
    let card = AREA.center(CARD_W, h);
    widgets::card(ui, card);
    let inner = card.inset(PAD);

    let mut y = inner.y;
    ui.push(crate::ui::step::Step::Icon {
        icon: Icon::Nfc,
        x: inner.x,
        y: y + (lh(TITLE_SIZE) - ICON) / 2.0,
        size: ICON,
        color: t.accent,
    });
    for line in &title_lines {
        widgets::text(ui, inner.x + title_x, y, lh(TITLE_SIZE), line, title_style, t.ink);
        y += lh(TITLE_SIZE);
    }
    y = inner.y + title_h + 12.0;
    for line in &body {
        widgets::text(ui, inner.x, y, lh(BODY_SIZE), line, body_style, t.ink_2);
        y += lh(BODY_SIZE);
    }

    let row = Rect::new(inner.x, inner.bottom() - BUTTON_H, inner.w, BUTTON_H);
    let (ignore, later, choose) = (ui.tr(IGNORE), ui.tr(LATER), ui.tr(CHOOSE));
    widgets::button_row(
        ui,
        row,
        10.0,
        &[
            (ButtonKind::Plain, Label::new(ignore, 15.0), Action::BlankTag(Act::Ignore(q.slot, q.tag.clone())), true),
            (ButtonKind::Plain, Label::new(later, 15.0), Action::BlankTag(Act::Later(q.slot, q.tag.clone())), true),
            (
                ButtonKind::Primary,
                Label::new(choose, 15.0).icon(Icon::WriteTag, 18.0),
                Action::BlankTag(Act::Choose(q.slot)),
                true,
            ),
        ],
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;
    use crate::screens::{build, Dialog, Look};
    use serde_json::json;
    use std::path::Path;

    fn load(name: &str) -> (State, View) {
        crate::fixture::load(&Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name)).unwrap()
    }

    fn targets(s: &State, v: &View) -> Vec<Action> {
        let fonts = Fonts::new();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        build(s, &look, v, &fonts, None).hits.into_iter().map(|(_, a)| a).collect()
    }

    fn shown_slot(s: &State, v: &View) -> Option<usize> {
        shown(s, v).map(|t| t.slot)
    }

    #[test]
    fn asks_about_open_questions_only_one_at_a_time() {
        let (mut s, v) = load("box-blank-tag.json");
        let q = shown(&s, &v).expect("the fixture's question");
        assert_eq!((q.slot, q.label.as_str(), q.tag.as_str()), (0, "1A", "a1b2c3d4"));
        let offered = targets(&s, &v);
        for a in [Act::Choose(0), Act::Later(0, "a1b2c3d4".into()), Act::Ignore(0, "a1b2c3d4".into())] {
            assert!(offered.contains(&Action::BlankTag(a.clone())), "{a:?}");
        }
        assert!(!offered.contains(&Action::BlankTag(Act::Choose(4))), "one question at a time");

        // Answered (filament set): never asked again, here or anywhere.
        s.printer.merge(&json!({"vo_box_rfid": {"blank_tags": [
            {"slot": 0, "label": "1A", "tag": "a1b2c3d4", "filament": "QFA00", "colors": ["E5484D"]},
            {"slot": 4, "label": "2A", "tag": "e5f6a7b8"}
        ]}}));
        assert_eq!(shown_slot(&s, &v), Some(4), "the next open question");
        s.printer.merge(&json!({"vo_box_rfid": {"blank_tags": [
            {"slot": 0, "label": "1A", "tag": "a1b2c3d4", "filament": "QFA00", "colors": ["E5484D"]}
        ]}}));
        assert_eq!(shown(&s, &v), None);
        assert!(!targets(&s, &v).iter().any(|a| matches!(a, Action::BlankTag(_))));
    }

    #[test]
    fn not_now_and_sent_hide_that_slots_tag_only() {
        let (mut s, mut v) = load("box-blank-tag.json");
        s.printer.merge(&json!({"vo_box_rfid": {"blank_tags": [
            {"slot": 0, "label": "1A", "tag": "a1b2c3d4"},
            {"slot": 4, "label": "2A", "tag": "e5f6a7b8"}
        ]}}));
        v.blank_tag.later.push((0, "a1b2c3d4".into()));
        assert_eq!(shown_slot(&s, &v), Some(4));
        v.blank_tag.sent.push((4, "e5f6a7b8".into()));
        assert_eq!(shown_slot(&s, &v), None);
        // Another spool's blank tag in a slot put off asks again.
        s.printer.merge(&json!({"vo_box_rfid": {"blank_tags": [{"slot": 0, "label": "1A", "tag": "99999999"}]}}));
        assert_eq!(shown_slot(&s, &v), Some(0));
    }

    #[test]
    fn sent_answers_are_forgotten_once_klipper_no_longer_asks() {
        let open = |slot: usize, tag: &str| BlankTag {
            slot,
            label: crate::data::qbox::slot_label(slot),
            tag: tag.into(),
            filament: None,
            colors: Vec::new(),
            name: None,
        };
        let mut asked = Asked { later: vec![(1, "b".into())], sent: vec![(0, "a".into()), (4, "c".into())] };
        assert!(!asked.settle(&[open(0, "a"), open(4, "c")]), "still open: kept while Klipper reads the slot");
        let answered = BlankTag { filament: Some("QFA00".into()), ..open(0, "a") };
        assert!(asked.settle(&[answered]));
        assert!(asked.sent.is_empty(), "answered, and ignored (gone)");
        assert_eq!(asked.later, [(1, "b".into())], "Not now holds until the screen restarts");
    }

    #[test]
    fn waits_for_klipper_the_command_the_slot_and_what_the_operator_opened() {
        let (s, v) = load("box-blank-tag.json");
        assert!(shown(&s, &v).is_some());
        let (mut without, _) = load("box-blank-tag.json");
        without.commands.retain(|c| c != "VO_BOX_RFID_BLANK_TAG");
        assert!(shown(&without, &v).is_none(), "a Valve Oil without the command");
        let (mut stopped, _) = load("box-blank-tag.json");
        stopped.printer.merge(&json!({"webhooks": {"state": "shutdown"}}));
        assert!(shown(&stopped, &v).is_none());
        let (mut offline, _) = load("box-blank-tag.json");
        offline.connected = false;
        assert!(shown(&offline, &v).is_none());
        let (mut printing, _) = load("box-blank-tag.json");
        printing.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        assert!(shown(&printing, &v).is_none(), "the slot's filament can't be set while the Box is busy");
        assert!(shown(&s, &View { dialog: Some(Dialog::Estop), ..v.clone() }).is_none());
        assert!(shown(&s, &View { standby: true, ..v.clone() }).is_none());
    }

    #[test]
    fn the_rail_and_stop_stay_in_reach() {
        let (s, v) = load("box-blank-tag.json");
        let fonts = Fonts::new();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        let frame = build(&s, &look, &v, &fonts, None);
        assert_eq!(frame.hit_at(400.0, 100.0), Some(Action::BlankTag(Act::Covered)));
        assert_eq!(frame.hit_at(790.0, 470.0), Some(Action::BlankTag(Act::Covered)));
        assert!(!matches!(frame.hit_at(42.0, 400.0), Some(Action::BlankTag(_))), "the rail");
        assert!(!matches!(frame.hit_at(740.0, 28.0), Some(Action::BlankTag(_))), "the top bar");
    }

    #[test]
    fn titles_name_the_slot() {
        assert_eq!(title("2B", Language::English), "2B’s spool has a blank tag");
        for language in
            [Language::French, Language::Russian, Language::Hungarian, Language::Chinese, Language::Japanese]
        {
            assert!(title("2B", language).contains("2B"), "{language:?}");
        }
    }
}
