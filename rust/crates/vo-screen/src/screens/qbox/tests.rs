use super::*;
use crate::fixture;
use crate::gfx::color::Theme;
use crate::gfx::text::Fonts;
use crate::screens::{build, Look};
use std::path::Path;

fn load(name: &str) -> (State, View) {
    fixture::load(&Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name)).unwrap()
}

fn scripts(effects: &[Effect]) -> Vec<String> {
    effects
        .iter()
        .filter_map(|e| match e {
            Effect::Send(c) if c.method == "printer.gcode.script" => c.params["script"].as_str().map(String::from),
            _ => None,
        })
        .collect()
}

/// The actions a frame offers, to check what's enabled.
fn targets(s: &State, v: &View) -> Vec<Action> {
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    build(s, &look, v, &fonts, None).hits.into_iter().map(|(_, a)| a).collect()
}

#[test]
fn selection_follows_the_loaded_slot_then_the_operator() {
    let (mut s, mut v) = load("box.json");
    let b = model::derive(&s);
    assert_eq!(selected(&b, &v.qbox), Some(1));
    assert_eq!(unit(&b, &v.qbox), 1);
    act(&mut v, &mut s, BoxAction::Unit(2));
    assert_eq!(selected(&b, &v.qbox), Some(4), "Box 2's first slot with filament");
    v.qbox.selected = Some(EXTERNAL_SLOT);
    assert_eq!(selected(&b, &v.qbox), Some(EXTERNAL_SLOT));
}

#[test]
fn slot_buttons_send_what_vo_ui_sends() {
    let (mut s, mut v) = load("box.json");
    let offered = targets(&s, &v);
    // 1B is loaded: Unload, Cut, Read tag, and Filament, but not Load.
    assert!(!offered.contains(&BoxAction::Load(1).into()));
    for a in [BoxAction::Unload(1), BoxAction::Cut, BoxAction::ReadTag(1), BoxAction::Edit(1), BoxAction::Heater(1)] {
        assert!(offered.contains(&a.clone().into()), "{a:?}");
    }
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Unload(1))), vec!["UNLOAD_FILAMENT_CONTROL SLOT=1 COLD=1"]);
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Load(0))), vec!["LOAD_FILAMENT_CONTROL SLOT=0"]);
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Cut)), vec!["VO_CUT_FILAMENT"]);
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::ReadTag(2))), vec!["READ_RFID SLOT=2"]);
    // Load of the loaded slot, and anything on an empty slot, sends nothing.
    assert!(act(&mut v, &mut s, BoxAction::Load(1)).is_empty());
    assert!(act(&mut v, &mut s, BoxAction::ReadTag(3)).is_empty());
}

#[test]
fn nothing_runs_while_klipper_isnt_ready_or_during_a_print() {
    let (mut s, mut v) = load("box.json");
    s.printer.klippy = crate::data::printer::Klippy::Shutdown;
    let offered = targets(&s, &v);
    for a in [BoxAction::Unload(1), BoxAction::Cut, BoxAction::ReadTag(1), BoxAction::Heater(1)] {
        assert!(!offered.contains(&a.clone().into()), "{a:?} offered with Klipper stopped");
        assert!(act(&mut v, &mut s, a).iter().all(|e| !matches!(e, Effect::Send(_))));
    }
    let (mut s, mut v) = load("box.json");
    s.printer.merge(&serde_json::json!({"print_stats": {"state": "printing"}}));
    assert!(act(&mut v, &mut s, BoxAction::Load(0)).is_empty());
    let b = model::derive(&s);
    let slot = b.slot(0).unwrap().clone();
    assert!(!model::slot_actions(&b, &slot).load);
}

#[test]
fn failed_flow_offers_retry_and_stop() {
    let (mut s, mut v) = load("box-failed.json");
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Retry.into()) && offered.contains(&BoxAction::StopFlow.into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Retry)), vec!["FLOW_RETRY"]);
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::StopFlow)), vec!["FLOW_STOP"]);
}

#[test]
fn filament_page_saves_what_vo_ui_saves() {
    let (mut s, mut v) = load("box.json");
    act(&mut v, &mut s, BoxAction::Edit(1));
    let Page::Edit(e) = &v.qbox.page else { panic!("no filament page") };
    assert_eq!(e.picked.filament.as_deref(), Some("QFA02"));
    // PETG keeps no brand that doesn't make it, so it lands on QIDI's.
    act(&mut v, &mut s, BoxAction::Material("PETG".into()));
    act(&mut v, &mut s, BoxAction::Brand("Polymaker".into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    let sent = scripts(&act(&mut v, &mut s, BoxAction::Save));
    assert_eq!(
        sent,
        vec!["SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"QFB12\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['E5484D']\""]
    );
    assert_eq!(v.qbox.page, Page::Slots);
    // Nothing changed, nothing sent.
    act(&mut v, &mut s, BoxAction::Edit(1));
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());
    // Save waits while the Box is busy.
    act(&mut v, &mut s, BoxAction::Edit(1));
    act(&mut v, &mut s, BoxAction::Material("PETG".into()));
    s.printer.merge(&serde_json::json!({"box_extras": {"box_button_state": 1}}));
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());
}

#[test]
fn drying_records_then_starts_and_stops() {
    let (mut s, mut v) = load("box-dry.json");
    let Page::Heater(h) = &v.qbox.page else { panic!("no heater page") };
    assert_eq!((h.mode, h.dry_temp, h.dry_hours), (Mode::Dry, 55.0, 8.0));
    let effects = act(&mut v, &mut s, BoxAction::StartDry);
    let Effect::Send(record) = &effects[0] else { panic!() };
    assert_eq!(record.method, "server.database.post_item");
    assert_eq!(record.params["key"], "box_dry");
    assert_eq!(record.params["value"]["1"]["hours"], 8.0);
    assert_eq!(scripts(&effects), vec!["BOX_START_DRYING BOX=1 TEMP=55 TIME=8"]);
    assert_eq!(v.qbox.page, Page::Slots);

    let (mut s, mut v) = load("box-drying.json");
    let effects = act(&mut v, &mut s, BoxAction::StopDry);
    let Effect::Send(record) = &effects[0] else { panic!() };
    assert_eq!(record.method, "server.database.delete_item");
    assert_eq!(scripts(&effects), vec!["BOX_STOP_DRYING BOX=1"]);
}

#[test]
fn drying_is_blocked_by_fed_slots_and_prints() {
    let (mut s, mut v) = load("box.json");
    act(&mut v, &mut s, BoxAction::Heater(1));
    assert!(matches!(v.qbox.page, Page::Heater(_)));
    assert!(!targets(&s, &v).contains(&BoxAction::StartDry.into()), "1A to 1C are fed");
    assert!(act(&mut v, &mut s, BoxAction::StartDry).is_empty());
    // Heat goes up to the filaments' lowest Box limit, PLA's 50 °C here.
    act(&mut v, &mut s, BoxAction::Mode(Mode::Heat));
    act(&mut v, &mut s, BoxAction::HeatTo(60));
    assert!(act(&mut v, &mut s, BoxAction::StartHeat).is_empty());
    act(&mut v, &mut s, BoxAction::HeatTo(50));
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::StartHeat)),
        vec!["SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=50"]
    );
    // During a print Dry can't be chosen.
    let (mut s, mut v) = load("box.json");
    s.printer.merge(&serde_json::json!({"print_stats": {"state": "printing"}}));
    act(&mut v, &mut s, BoxAction::Heater(1));
    let Page::Heater(h) = &v.qbox.page else { panic!() };
    assert_eq!(h.mode, Mode::Heat);
    act(&mut v, &mut s, BoxAction::Mode(Mode::Dry));
    let Page::Heater(h) = &v.qbox.page else { panic!() };
    assert_eq!(h.mode, Mode::Heat);
}

#[test]
fn homes_unload_and_strip_open_the_box_tab() {
    let (mut s, mut v) = load("box.json");
    v.tab = Tab::Home;
    let effects = act(&mut v, &mut s, BoxAction::Open(Some(4)));
    assert!(scripts(&effects).is_empty());
    assert_eq!((v.tab, v.qbox.unit, v.qbox.selected), (Tab::Box, Some(2), Some(4)));
    act(&mut v, &mut s, BoxAction::Open(None));
    assert_eq!(v.qbox.unit, Some(1));
}

#[test]
fn external_spool_without_a_box() {
    let (mut s, mut v) = load("box-external.json");
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Load(EXTERNAL_SLOT).into()));
    assert!(!offered.contains(&BoxAction::Unload(EXTERNAL_SLOT).into()), "nothing at the toolhead");
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Load(EXTERNAL_SLOT))), vec!["LOAD_FILAMENT_CONTROL SLOT=16"]);
}

#[test]
fn every_box_page_draws() {
    for name in
        ["box.json", "box-slot-edit.json", "box-dry.json", "box-drying.json", "box-failed.json", "box-external.json"]
    {
        let (s, v) = load(name);
        assert!(!targets(&s, &v).is_empty(), "{name}");
    }
}

#[test]
fn slots_show_only_the_buttons_that_fit_where_the_filament_is() {
    let (mut s, mut v) = load("box.json");
    // 1B is at the toolhead: Unload, Eject, and Cut, and no Load at all.
    let offered = targets(&s, &v);
    for a in [BoxAction::Unload(1), BoxAction::Eject(1), BoxAction::Cut] {
        assert!(offered.contains(&a.clone().into()), "{a:?}");
    }
    // 1C waits at its slot: Load and Eject, no Unload or Cut.
    v.qbox.selected = Some(2);
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Load(2).into()) && offered.contains(&BoxAction::Eject(2).into()));
    assert!(!offered.contains(&BoxAction::Unload(2).into()) && !offered.contains(&BoxAction::Cut.into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Eject(2))), vec!["EJECT_FILAMENT_CONTROL SLOT=2 COLD=1"]);
    assert!(act(&mut v, &mut s, BoxAction::Eject(3)).is_empty(), "nothing to eject from an empty slot");
}

#[test]
fn write_tag_saves_the_slot_then_writes_its_tag() {
    let (mut s, mut v) = load("box-slot-edit.json");
    assert!(targets(&s, &v).contains(&BoxAction::WriteTag.into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    let effects = act(&mut v, &mut s, BoxAction::WriteTag);
    let Page::Edit(e) = &v.qbox.page else { panic!() };
    let run = e.tag.as_ref().expect("the tag card opens");
    assert_eq!(run.phase, tag::Phase::Running);
    assert_eq!(scripts(&effects), vec!["SAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['E5484D']\""], "saved first");
    let write = effects.iter().find_map(|e| match e {
        Effect::TagWrite(c) => c.params["script"].as_str().map(String::from),
        _ => None,
    });
    let write = write.expect("then the tag is written");
    assert!(write.starts_with("VO_BOX_RFID_WRITE SLOT=1 FILAMENT="), "{write}");
    assert!(write.ends_with("COLORS=E5484D"), "{write}");
    // A second tap while it writes sends nothing; closing the card leaves the write running.
    assert!(act(&mut v, &mut s, BoxAction::WriteTag).is_empty());
    act(&mut v, &mut s, BoxAction::TagClose);
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn empty_slot_writes_a_tag_without_saving_and_can_write_again() {
    // Without VO_BOX_RFID_WRITE, an empty slot (1D / slot 3) offers neither Filament nor Write tag.
    let (mut s, mut v) = load("box.json");
    act(&mut v, &mut s, BoxAction::Select(3));
    let offered = targets(&s, &v);
    assert!(!offered.contains(&BoxAction::OpenTagWrite(3).into()));
    assert!(!offered.contains(&BoxAction::Edit(3).into()));

    // With VO_BOX_RFID_WRITE, an empty slot offers Write tag, not Filament.
    let (mut s, mut v) = load("box-slot-edit.json");
    v.qbox.page = Page::Slots;
    act(&mut v, &mut s, BoxAction::Select(3));
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::OpenTagWrite(3).into()));
    assert!(!offered.contains(&BoxAction::Edit(3).into()));

    // Opening tag write starts with a valid filament and color, and hides Save / Read tag.
    act(&mut v, &mut s, BoxAction::OpenTagWrite(3));
    let page_targets = targets(&s, &v);
    assert!(page_targets.contains(&BoxAction::WriteTag.into()));
    assert!(!page_targets.contains(&BoxAction::Save.into()));
    assert!(!page_targets.contains(&BoxAction::ReadTag(3).into()));
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());

    // Writing on an empty slot skips SAVE_VARIABLE and lets the Box turn the spool.
    let effects = act(&mut v, &mut s, BoxAction::WriteTag);
    assert!(scripts(&effects).is_empty(), "empty slot must not save slot variables");
    let write = effects.iter().find_map(|e| match e {
        Effect::TagWrite(c) => c.params["script"].as_str().map(String::from),
        _ => None,
    });
    let write = write.expect("tag write command sent");
    assert!(write.starts_with("VO_BOX_RFID_WRITE SLOT=3 FILAMENT="), "{write}");
    {
        let Page::Edit(e) = &mut v.qbox.page else { panic!() };
        let run = e.tag.as_mut().expect("the tag card opens");
        assert!(run.turns, "empty slot turns the spool on the Box rollers");
        assert_eq!(run.phase, tag::Phase::Running);
        // Once done, the card offers Write again (for double-sided spools) alongside Done.
        run.phase = tag::Phase::Done;
    }
    let done_targets = targets(&s, &v);
    assert!(done_targets.contains(&BoxAction::WriteTag.into()));
    assert!(done_targets.contains(&BoxAction::TagClose.into()));

    // Tapping Write again immediately starts a fresh write with the same filament and color.
    let again = act(&mut v, &mut s, BoxAction::WriteTag);
    assert!(scripts(&again).is_empty());
    assert!(again.iter().any(|e| matches!(e, Effect::TagWrite(_))));
    let Page::Edit(e) = &v.qbox.page else { panic!() };
    assert_eq!(e.tag.as_ref().map(|r| &r.phase), Some(&tag::Phase::Running));
}
