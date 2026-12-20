//! The app's side of the blank spool tag question (`screens::blank_tag`): opening the Box tab's filament page to
//! answer, Not now, Don't ask for this spool, sending an answer, and keeping touches on the card from reaching what's
//! under it.

use super::{App, Req};
use crate::data::box_model::{self as model, cmd};
use crate::data::commands::Call;
use crate::panel::touch::Gesture;
use crate::screens::blank_tag::{self, Act};
use crate::screens::qbox::{self, BoxAction};
use crate::screens::{Action, Tab};
use crate::ui::toast::Toast;
use std::time::Instant;

impl App {
    /// A touch on the question's card. Taps act only on the card's buttons and a toast over it; everything else on the
    /// card does nothing. Touches on the rail and the top bar go on as usual. Returns whether the card took it.
    pub(super) fn blank_tag_gesture(&mut self, g: &Gesture) -> bool {
        let at = match *g {
            Gesture::Press(x, y) | Gesture::Tap(x, y) | Gesture::Hold(x, y) => (x, y),
            Gesture::Drag { from, .. } => from,
            Gesture::Release => return false,
        };
        if !blank_tag::AREA.contains(at.0, at.1) || blank_tag::shown(&self.state, &self.view).is_none() {
            return false;
        }
        let hit = self.hits.iter().rev().find(|(r, _)| r.contains(at.0, at.1)).map(|(_, a)| a.clone());
        match g {
            Gesture::Press(..) => self.pressed = hit,
            Gesture::Tap(..) => {
                self.pressed = None;
                if let Some(action @ (Action::BlankTag(_) | Action::DismissToast)) = hit {
                    self.act(action);
                }
            }
            _ => self.pressed = None,
        }
        self.dirty = true;
        true
    }

    pub(super) fn blank_tag_act(&mut self, act: Act) {
        let Some(question) = blank_tag::shown(&self.state, &self.view) else { return };
        match act {
            Act::Choose(slot) if slot == question.slot => {
                self.act(Action::Tab(Tab::Box));
                let effects = qbox::act(&mut self.view, &mut self.state, BoxAction::BlankTag(slot));
                self.box_effects(effects);
            }
            Act::Later(slot, tag) if slot == question.slot && tag == question.tag => {
                self.view.blank_tag.later.push((slot, tag));
            }
            Act::Ignore(slot, tag) if slot == question.slot && tag == question.tag => {
                self.blank_tag_send(slot, tag, Call::gcode(cmd::ignore_blank_tag(slot)));
            }
            _ => {}
        }
    }

    /// Sends an answer or `IGNORE=1`. The question stays away until Klipper's status no longer asks it, or comes back
    /// if Klipper refuses.
    pub(super) fn blank_tag_send(&mut self, slot: usize, tag: String, call: Call) {
        self.view.blank_tag.sent.push((slot, tag.clone()));
        self.request(call.method, call.params, Req::BlankTag(slot, tag));
        self.dirty = true;
    }

    /// Moonraker's answer to the command: a refusal asks again, with Klipper's message in a toast.
    pub(super) fn blank_tag_answered(&mut self, slot: usize, tag: &str, refused: Option<&str>) {
        let Some(message) = refused else { return };
        self.view.blank_tag.sent.retain(|(s, t)| !(*s == slot && t == tag));
        self.note(format_args!("refused: {message}"));
        self.toast(Toast::error(message, Instant::now()));
    }

    /// Each pass of the loop: forgets answers Klipper's status no longer asks about.
    pub(super) fn blank_tag_tick(&mut self) {
        if self.view.blank_tag.sent.is_empty() {
            return;
        }
        let tags = model::blank_tags(&self.state.printer);
        self.dirty |= self.view.blank_tag.settle(&tags);
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::*;
    use crate::data::moonraker::Incoming;
    use crate::screens::qbox::Page;
    use serde_json::json;
    use std::path::Path;

    fn blank_app() -> App {
        let mut app = app();
        let (state, view) = crate::fixture::load(Path::new("tests/fixtures/box-blank-tag.json")).unwrap();
        app.state = state;
        app.view = view;
        // Only 1A's question, so none follows it.
        app.state
            .printer
            .merge(&json!({"vo_box_rfid": {"blank_tags": [{"slot": 0, "label": "1A", "tag": "a1b2c3d4"}]}}));
        app.draw(Instant::now());
        app
    }

    fn tap_on(app: &mut App, action: Action) {
        let (r, _) = app.hits.iter().rev().find(|(_, a)| *a == action).unwrap_or_else(|| panic!("no {action:?}"));
        let (x, y) = (r.center_x(), r.center_y());
        app.gesture(Gesture::Press(x, y));
        app.gesture(Gesture::Tap(x, y));
        app.draw(Instant::now());
    }

    fn sent(app: &App) -> Vec<(u64, usize, String)> {
        app.pending
            .iter()
            .filter_map(|(id, r)| match r {
                Req::BlankTag(slot, tag) => Some((*id, *slot, tag.clone())),
                _ => None,
            })
            .collect()
    }

    fn question(app: &App) -> Option<usize> {
        blank_tag::shown(&app.state, &app.view).map(|t| t.slot)
    }

    #[test]
    fn choose_opens_the_slots_filament_page_and_set_sends_the_answer() {
        let mut app = blank_app();
        tap_on(&mut app, Action::BlankTag(Act::Choose(0)));
        assert_eq!(app.view.tab, Tab::Box);
        let Page::Edit(e) = &app.view.qbox.page else { panic!("no filament page") };
        assert_eq!((e.slot, e.blank.as_deref()), (0, Some("a1b2c3d4")));
        assert!(e.picked.filament.is_some() && e.picked.color.is_some(), "the slot's own filament and color");
        assert_eq!(question(&app), None, "no question over the page answering it");

        tap_on(&mut app, Action::Box(BoxAction::BlankTagSet));
        assert_eq!(app.view.qbox.page, Page::Slots);
        let asked = sent(&app);
        assert_eq!(asked.len(), 1);
        assert_eq!((asked[0].1, asked[0].2.as_str()), (0, "a1b2c3d4"));
        assert_eq!(question(&app), None, "not asked again while Klipper reads the slot");

        // Klipper's status says it's answered: nothing more to hold back.
        app.notify(
            "notify_status_update",
            json!([{"vo_box_rfid": {"blank_tags": [
                {"slot": 0, "label": "1A", "tag": "a1b2c3d4", "filament": "QFA00", "colors": ["FFFFFF"]}
            ]}}]),
        );
        app.blank_tag_tick();
        assert!(app.view.blank_tag.sent.is_empty());
        assert_eq!(question(&app), None);
    }

    #[test]
    fn a_refused_answer_asks_again_with_klippers_message() {
        let mut app = blank_app();
        tap_on(&mut app, Action::BlankTag(Act::Ignore(0, "a1b2c3d4".into())));
        let asked = sent(&app);
        assert_eq!(asked.len(), 1);
        assert_eq!(question(&app), None);
        app.moonraker(Incoming::Reply { id: asked[0].0, result: Err((400, "Slot 1A has no blank spool tag".into())) });
        assert_eq!(question(&app), Some(0), "asked again");
        assert!(app.view.toast.as_ref().is_some_and(|t| t.text.contains("no blank spool tag")));
    }

    #[test]
    fn not_now_hides_the_question_until_the_screen_restarts() {
        let mut app = blank_app();
        tap_on(&mut app, Action::BlankTag(Act::Later(0, "a1b2c3d4".into())));
        assert_eq!(question(&app), None);
        assert!(sent(&app).is_empty(), "nothing sent");
        app.blank_tag_tick();
        assert_eq!(question(&app), None, "kept until the screen restarts");
        assert!(!app.hits.iter().any(|(_, a)| matches!(a, Action::BlankTag(_))));
    }

    #[test]
    fn touches_on_the_card_reach_nothing_under_it_but_the_rail_works() {
        let mut app = blank_app();
        let page = app.view.qbox.page.clone();
        app.gesture(Gesture::Press(400.0, 90.0));
        app.gesture(Gesture::Tap(400.0, 90.0));
        app.draw(Instant::now());
        assert_eq!(app.view.qbox.page, page, "nothing under the card acted");
        assert!(sent(&app).is_empty());
        // The rail's Home.
        let (r, _) = app.hits.iter().find(|(_, a)| *a == Action::Tab(Tab::Home)).expect("the rail's Home").clone();
        app.gesture(Gesture::Press(r.center_x(), r.center_y()));
        app.gesture(Gesture::Tap(r.center_x(), r.center_y()));
        app.draw(Instant::now());
        assert_eq!(app.view.tab, Tab::Home);
        assert_eq!(question(&app), Some(0), "still asked on every tab");
    }
}
