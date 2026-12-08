//! The Box as VO UI's Box card runs it (`ui/src/state/box-model.ts`, `qidi/qidi-box-task.ts`, `state/box-dry.ts`):
//! whether the Box is busy, each slot's actions, the running or failed flow, the heater's limits and drying blockers,
//! and the commands each control sends.

use super::printer::{Klippy, Printer};
use super::qbox::{self, slot_label, slot_number, BoxState, Climate, Slot, EXTERNAL_SLOT};
use super::state::State;
use serde_json::Value;
use std::collections::HashMap;

/// Recent console lines kept for a failed Box step's error.
pub const CONSOLE_LINES: usize = 60;

/// A running Box flow (`multi_color_controller.task`).
#[derive(Clone, Debug, PartialEq)]
pub struct Task {
    pub step: Option<String>,
    pub paused: bool,
}

/// Loaded slots that reload into each other, lettered in slot order.
#[derive(Clone, Debug, PartialEq)]
pub struct ReloadGroup {
    pub letter: char,
    pub members: Vec<usize>,
}

/// `BoxState` as VO UI derives it, with what Home's Box parts already read in `base`.
#[derive(Clone, Debug, PartialEq)]
pub struct BoxModel {
    pub base: BoxState,
    pub ready: bool,
    pub has_controller: bool,
    pub auto_reload: bool,
    pub reload_groups: HashMap<usize, ReloadGroup>,
    pub last_load_slot: Option<usize>,
    pub hub_sensor: Option<f64>,
    pub hub_slot: Option<usize>,
    pub toolhead_filament: Option<bool>,
    pub external_at_toolhead: bool,
    pub task: Option<Task>,
    pub task_text: Option<String>,
    pub warnings: Vec<String>,
    pub busy: bool,
    pub mapping_locked: bool,
    pub stranded_recovery: bool,
    pub stranded_slot: Option<usize>,
    pub print_state: String,
    pub can_cold: bool,
    pub can_dry: bool,
    pub dry_rolls: bool,
    pub can_cut: bool,
    /// `VO_BOX_RFID_WRITE` with QIDI's controller and its filament database (`canWriteTag`).
    pub can_write_tag: bool,
    pub from_tag: HashMap<usize, bool>,
    pub can_edit_filament: bool,
    pub filament_database_invalid: bool,
    pub flow_paused: bool,
    pub waiting_for_filament: bool,
    pub problems: Vec<String>,
}

impl BoxModel {
    pub fn slot(&self, index: usize) -> Option<&Slot> {
        self.base.slot(index)
    }

    pub fn climate(&self, number: usize) -> Option<&Climate> {
        self.base.climates.iter().find(|c| c.number == number)
    }

    pub fn in_print(&self) -> bool {
        matches!(self.print_state.as_str(), "printing" | "paused")
    }
}

/// `qidiBoxTask`: a finished flow resets its queue and step but never its flow ID, so activity is judged by those.
pub fn task(p: &Printer) -> Option<Task> {
    let t = p.get("multi_color_controller", "task");
    let queued = t.get("current_queue").and_then(Value::as_array).is_some_and(|a| !a.is_empty());
    let step = t.get("current_step").and_then(Value::as_str).filter(|s| !s.is_empty()).map(String::from);
    let paused = t.get("is_paused").and_then(Value::as_bool) == Some(true);
    let truthy_step = t.get("current_step").is_some_and(|v| match v {
        Value::String(s) => !s.is_empty(),
        Value::Null | Value::Bool(false) => false,
        Value::Number(n) => n.as_f64() != Some(0.0),
        _ => true,
    });
    (queued || truthy_step || paused).then_some(Task { step, paused })
}

/// `qidiBoxHubSensor`.
pub fn hub_sensor(p: &Printer) -> Option<f64> {
    p.num("box_extras", "b_endstop_state")
        .or_else(|| p.get("multi_color_controller", "box").get("b_endstop_state").and_then(Value::as_f64))
}

fn box_slot(v: &Value) -> Option<usize> {
    slot_number(v).filter(|s| *s != EXTERNAL_SLOT)
}

/// `qidiBoxHubSlot`.
fn hub_pick(p: &Printer, slots: &[Slot]) -> Option<usize> {
    let present: Vec<usize> = slots.iter().filter(|s| s.index != EXTERNAL_SLOT && s.present).map(|s| s.index).collect();
    let mut named: Vec<usize> = [box_slot(p.variable("vo_box_hub_slot")), box_slot(p.variable("last_load_slot"))]
        .into_iter()
        .flatten()
        .filter(|s| present.contains(s))
        .collect();
    named.dedup();
    if !named.is_empty() {
        return if named.len() == 1 { Some(named[0]) } else { None };
    }
    (present.len() == 1).then(|| present[0])
}

fn toolhead(p: &Printer) -> Option<bool> {
    p.get("filament_switch_sensor filament_switch_sensor", "filament_detected").as_bool()
}

fn out_of_print(p: &Printer) -> bool {
    !matches!(p.text("print_stats", "state"), "printing" | "paused")
}

/// What a step does and whose filament it moves.
fn step_info(step: &str) -> Option<(&'static str, Option<&'static str>)> {
    Some(match step {
        "BOX_HEAT" => ("heat", Some("active")),
        "BOX_CUT" => ("cut", None),
        "BOX_UNLOAD" => ("unload", Some("unloading")),
        "BOX_LOAD" => ("load", Some("active")),
        "BOX_WIPE" => ("wipe", None),
        "BOX_EJECT" => ("eject", Some("active")),
        "EXT_HEAT" => ("heat", Some("external")),
        "EXT_CUT" => ("cut", None),
        "EXT_UNLOAD" => ("unload", Some("external")),
        "EXT_BITE" => ("bite", None),
        "EXT_LOAD" => ("load", Some("external")),
        "EXT_WIPE" => ("wipe", None),
        _ => return None,
    })
}

/// `qidiBoxStepSlot`.
fn step_slot(p: &Printer, step: Option<&str>) -> Option<usize> {
    let controller = p.status.get("multi_color_controller");
    let field = |a: &str, b: &str| controller.and_then(|c| c.get(a)).and_then(|o| o.get(b)).unwrap_or(&Value::Null);
    match step.and_then(step_info).and_then(|(_, s)| s) {
        Some("external") => Some(EXTERNAL_SLOT),
        Some("unloading") => {
            let last = field("box", "last_load_slot");
            let last = if last.is_null() { p.variable("last_load_slot") } else { last };
            box_slot(last).or_else(|| box_slot(field("operation", "active_slot")))
        }
        Some("active") => box_slot(field("operation", "active_slot")),
        _ => None,
    }
}

/// The running or failed step's text in VO UI's English (`box.step.*`), naming its slot and, while heating, the
/// nozzle target.
pub fn task_text(p: &Printer, t: &Task) -> String {
    let slot = step_slot(p, t.step.as_deref()).map(slot_label);
    let target = p.num("extruder", "target").filter(|v| *v > 0.0).map(|v| v.round());
    let action = t.step.as_deref().and_then(step_info).map(|(a, _)| a);
    let external = t.step.as_deref().is_some_and(|s| s.starts_with("EXT_"));
    let wiping = p.get("vo_box_flow_recovery", "wiping").as_bool();
    let running = match action {
        None => return if t.paused { "Box step failed".into() } else { "Working…".into() },
        Some("wipe") if !t.paused && wiping == Some(false) => "Purging".to_string(),
        Some("heat") => {
            let mut s = "Heating nozzle".to_string();
            if let Some(temp) = target {
                s += &format!(" to {temp} °C");
            }
            if external {
                s += " for the external spool";
            } else if let Some(l) = &slot {
                s += &format!(" for {l}");
            }
            s
        }
        Some(a @ ("load" | "unload" | "eject")) => {
            let (verb, noun) = match a {
                "load" => ("Loading", "Loading filament"),
                "unload" => ("Unloading", "Unloading filament"),
                _ => ("Ejecting", "Ejecting filament"),
            };
            if external {
                format!("{verb} the external spool")
            } else if let Some(l) = &slot {
                format!("{verb} {l}")
            } else {
                noun.to_string()
            }
        }
        Some("cut") => "Cutting filament".into(),
        Some("wipe") => "Wiping nozzle".into(),
        Some("bite") => "Gripping the external spool's filament".into(),
        Some(_) => "Working…".into(),
    };
    if t.paused {
        format!("{running} failed")
    } else {
        running
    }
}

/// `Code:QDE_004_006; Message:Extruder loading failure.` as (code, message).
fn parse_error(line: &str) -> Option<(Option<String>, String)> {
    let line = line.replace("<br />", " ");
    let line = line.trim();
    let at = line.find("Code:")?;
    let rest = line[at + 5..].trim_start();
    let code_len = rest.find(|c: char| c != '_' && !c.is_ascii_alphanumeric()).unwrap_or(rest.len());
    let code = &rest[..code_len];
    let valid = code.starts_with("QDE_") && {
        let parts: Vec<&str> = code[4..].split('_').collect();
        parts.len() == 2 && parts.iter().all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
    };
    if !valid {
        return None;
    }
    let after = rest[code_len..].trim_start().strip_prefix(';')?.trim_start().strip_prefix("Message:")?;
    Some((Some(code.to_string()), after.trim().to_string()))
}

fn failed_step(line: &str) -> bool {
    line.split("Step ").skip(1).any(|rest| {
        let end = rest.find(char::is_whitespace).unwrap_or(rest.len());
        end > 0 && rest[end..].trim_start().starts_with("failed. Pausing flow")
    })
}

fn parse_raised(line: Option<&String>) -> Option<(Option<String>, String)> {
    let line = line?;
    let rest = line.strip_prefix("!!")?;
    let message = rest.trim_start().replace("<br />", " ").trim().to_string();
    (!message.is_empty() && parse_error(&message).is_none()).then_some((None, message))
}

/// `qidiBoxLastError`: the latest Box error since the flow before this one failed, else what Klipper raised right
/// after the failure.
pub fn last_error(messages: &[String]) -> Option<(Option<String>, String)> {
    let mut failures = 0;
    let mut raised = None;
    for i in (0..messages.len()).rev() {
        let raw = &messages[i];
        let line = raw.strip_prefix("!!").or_else(|| raw.strip_prefix("//")).map(str::trim_start).unwrap_or(raw);
        if failed_step(line) {
            failures += 1;
            if failures > 1 {
                return raised;
            }
            raised = parse_raised(messages.get(i + 1));
        }
        if let Some(e) = parse_error(line) {
            return Some(e);
        }
    }
    raised
}

/// `qidiBoxWarnings`.
pub fn warnings(v: &Value) -> Vec<String> {
    let Some(list) = v.as_array() else { return Vec::new() };
    let mut out: Vec<String> = Vec::new();
    for w in list {
        let text = match w {
            Value::Null => continue,
            Value::String(s) if s.is_empty() => continue,
            Value::String(s) => match parse_error(s) {
                Some((Some(code), message)) => format!("{message} ({code})"),
                _ => s.clone(),
            },
            Value::Object(o) => match o.get("message").filter(|v| !v.is_null()).or_else(|| o.get("msg")) {
                Some(text) if !text.is_null() => {
                    let t = text.as_str().map(String::from).unwrap_or_else(|| text.to_string());
                    match o.get("code").filter(|c| !c.is_null()) {
                        Some(code) => format!("{t} ({})", code.as_str().map(String::from).unwrap_or(code.to_string())),
                        None => t,
                    }
                }
                _ => w.to_string(),
            },
            other => other.to_string(),
        };
        if !out.contains(&text) {
            out.push(text);
        }
    }
    out
}

/// `qidiBoxReloadGroups`: loaded slots with the same color, filament, and vendor.
fn reload_groups(slots: &[Slot]) -> HashMap<usize, ReloadGroup> {
    let mut keys: Vec<((Option<crate::gfx::color::Color>, Option<String>, Option<String>), Vec<usize>)> = Vec::new();
    for s in slots.iter().filter(|s| s.index != EXTERNAL_SLOT && s.present) {
        let key = (s.color, s.name.clone(), s.vendor.clone());
        match keys.iter_mut().find(|(k, _)| *k == key) {
            Some((_, m)) => m.push(s.index),
            None => keys.push((key, vec![s.index])),
        }
    }
    let mut groups = HashMap::new();
    for (i, (_, members)) in keys.into_iter().filter(|(_, m)| m.len() > 1).enumerate() {
        let g = ReloadGroup { letter: (b'A' + i as u8) as char, members: members.clone() };
        for m in members {
            groups.insert(m, g.clone());
        }
    }
    groups
}

/// Whether a filament list was read: the firmware database (`Some(empty)` when it lists none) and QIDI's list.
pub fn derive(s: &State) -> BoxModel {
    let p = &s.printer;
    let base = qbox::derive(p, s.filament_list.as_ref());
    let ready = p.klippy == Klippy::Ready;
    let has_controller = p.status.contains_key("multi_color_controller") || p.has("multi_color_controller");
    let print_state = match p.text("print_stats", "state") {
        "" => "standby".to_string(),
        other => other.to_string(),
    };
    let t = task(p);
    let button = p.get("box_extras", "box_button_state");
    let button_busy = match button {
        Value::Null | Value::Bool(false) => false,
        Value::Number(n) => n.as_f64() != Some(0.0),
        Value::String(s) => !s.is_empty(),
        _ => true,
    };
    let busy = !ready || print_state == "printing" || button_busy || t.is_some();
    let toolhead_filament = toolhead(p);
    let hub = hub_sensor(p);
    let pick = hub_pick(p, &base.slots);
    let hub_slot = if hub != Some(0.0) {
        None
    } else {
        match base.loaded {
            Some(l) if l != EXTERNAL_SLOT => Some(l),
            _ => pick,
        }
    };
    let stranded = toolhead_filament == Some(false) && hub == Some(0.0) && out_of_print(p);
    let stranded_recovery = ready
        && has_controller
        && base.box_count > 0
        && !button_busy
        && t.as_ref().is_none_or(|t| t.paused)
        && stranded;
    let external_at_toolhead = toolhead_filament == Some(true) && hub.is_some_and(|h| h != 0.0) && out_of_print(p);
    let flow_paused = t.as_ref().is_some_and(|t| t.paused);
    let last = if flow_paused { last_error(&s.console) } else { None };
    let warns = warnings(p.get("multi_color_controller", "box_warning_info"));
    let mut problems: Vec<String> = Vec::new();
    if let Some((code, message)) = last {
        problems.push(match code {
            Some(c) => format!("{message} ({c})"),
            None => message,
        });
    }
    for w in &warns {
        if !problems.contains(w) {
            problems.push(w.clone());
        }
    }
    let auto_reload = p.variable("auto_reload_detect").as_f64() == Some(1.0)
        || p.variable("auto_reload_detect").as_str().and_then(|v| v.parse::<f64>().ok()) == Some(1.0);
    let mut from_tag = HashMap::new();
    for sl in base.slots.iter().filter(|s| s.present) {
        let info = if sl.index == EXTERNAL_SLOT {
            p.get("multi_color_controller", "extra").get("filament_info").cloned()
        } else {
            let infos = p.get("box_extras", "boxes").get(sl.index / 4).and_then(|b| b.get("filament_info"));
            infos.and_then(Value::as_array).and_then(|a| {
                a.iter()
                    .find(|i| i.get("index").and_then(Value::as_u64) == Some((sl.index % 4) as u64))
                    .or_else(|| a.get(sl.index % 4))
                    .cloned()
            })
        };
        let rfid = info.as_ref().and_then(|i| i.get("info_from_rfid")).and_then(|v| {
            v.as_f64().or_else(|| v.as_str().and_then(|s| s.parse().ok())).or_else(|| v.as_bool().map(f64::from))
        });
        if rfid == Some(1.0) {
            from_tag.insert(sl.index, true);
        }
    }
    let has = |c: &str| s.commands.iter().any(|k| k == c);
    let task_text = t.as_ref().map(|t| task_text(p, t));
    let waiting = t.as_ref().is_some_and(|t| matches!(t.step.as_deref(), Some("EXT_BITE" | "EXT_LOAD")))
        && toolhead_filament == Some(false);
    let database_ok = s.filament_db.as_ref().is_some_and(|d| !d.is_empty());
    BoxModel {
        ready,
        has_controller,
        auto_reload,
        reload_groups: if auto_reload { reload_groups(&base.slots) } else { HashMap::new() },
        last_load_slot: slot_number(p.variable("last_load_slot")),
        hub_sensor: hub,
        hub_slot,
        toolhead_filament,
        external_at_toolhead,
        task: t,
        task_text,
        warnings: warns,
        busy,
        mapping_locked: busy || print_state == "paused",
        stranded_recovery,
        stranded_slot: if stranded_recovery { pick } else { None },
        can_cold: has("VO_CUT_FILAMENT"),
        can_dry: has("BOX_START_DRYING") && has("BOX_STOP_DRYING"),
        dry_rolls: {
            let v = p.variable("box_drying_roll_enable");
            v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok())).is_none_or(|v| v != 0.0)
        },
        can_cut: has("VO_CUT_FILAMENT"),
        can_write_tag: has("VO_BOX_RFID_WRITE") && has_controller && database_ok,
        from_tag,
        can_edit_filament: if has_controller { database_ok } else { s.filament_list.is_some() },
        filament_database_invalid: has_controller && s.filament_db_error,
        flow_paused,
        waiting_for_filament: waiting,
        problems,
        print_state,
        base,
    }
}

/// With no Box, the external spool loads and unloads through QIDI's controller.
pub fn external_spool_loads(b: &BoxModel) -> bool {
    b.base.box_count == 0 && b.has_controller
}

/// With a Box, the external spool unloads filament at the toolhead while the hub is clear.
pub fn external_spool_unloads_with_box(b: &BoxModel) -> bool {
    b.base.box_count > 0 && b.has_controller
}

/// `externalIdle`: the external spool's filament isn't at the toolhead, as far as the printer can tell. No sensor sees
/// a spool on the external holder, so its saved filament is only what it will be once loaded, and it's shown as not
/// loaded: an empty spool with the filament dimmed.
pub fn external_idle(b: &BoxModel, slot: &Slot) -> bool {
    slot.index == EXTERNAL_SLOT && b.base.loaded != Some(slot.index) && b.toolhead_filament.is_some()
}

/// Which actions the slot allows now (`slotActions`).
#[derive(Clone, Debug, PartialEq, Default)]
pub struct SlotActions {
    pub load: bool,
    pub unload: bool,
    pub eject: bool,
    pub rfid: bool,
    pub edit: bool,
    pub write_tag: bool,
    pub cut: bool,
    pub hint: Option<String>,
}

pub fn slot_actions(b: &BoxModel, slot: &Slot) -> SlotActions {
    let is_box = slot.index != EXTERNAL_SLOT;
    let base = !b.busy && is_box && slot.present;
    let at_hub_loaded = b.hub_sensor == Some(0.0) && b.last_load_slot == Some(slot.index);
    let external = !is_box && !b.busy && external_spool_loads(b);
    let external_with_box =
        !is_box && !b.mapping_locked && external_spool_unloads_with_box(b) && b.external_at_toolhead;
    let mut unload = (base && at_hub_loaded) || (external && b.toolhead_filament == Some(true)) || external_with_box;
    let mut eject = base;
    // Filament stranded between the hub and the toolhead can be unloaded or ejected even while a failed flow is
    // paused, from the slot at the hub when that's known.
    if b.stranded_recovery && is_box && slot.present {
        let ok = b.stranded_slot.is_none_or(|s| s == slot.index);
        unload = ok;
        eject = ok;
    }
    SlotActions {
        load: (base && !at_hub_loaded) || (external && b.toolhead_filament == Some(false)),
        unload,
        eject,
        rfid: base,
        edit: !b.busy && slot.present && b.can_edit_filament,
        // A spool on an empty slot's rollers can be tagged before its filament is fed.
        write_tag: b.can_write_tag && is_box && !b.busy,
        cut: b.can_cut && !b.mapping_locked,
        hint: b.stranded_recovery.then(|| stranded_hint(b, slot)),
    }
}

fn stranded_hint(b: &BoxModel, slot: &Slot) -> String {
    match b.stranded_slot {
        None => "Filament is stopped between the hub and the toolhead. Unload pulls it back into the Box; Eject removes it from the Box.".into(),
        Some(at) if at == slot.index => format!("{}'s filament is stopped between the hub and the toolhead. Unload pulls it back into the Box; Eject removes it from the Box.", slot_label(at)),
        Some(at) => {
            let l = slot_label(at);
            format!("{l}'s filament is stopped between the hub and the toolhead. Unload or eject {l} first.")
        }
    }
}

/// Which of Load, Unload, Eject, and Cut a slot shows (`shownButtons`).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub struct Shown {
    pub load: bool,
    pub unload: bool,
    pub eject: bool,
    pub cut: bool,
}

/// The buttons that fit where the slot's filament is, as VO UI's `shownButtons`: Unload and Eject once it's at the
/// toolhead, Load and Eject while it's at its slot, and Cut only for the filament at the toolhead. An empty slot has
/// none of them. With no Box, the external spool shows Load or Unload as the toolhead sensor says, and both when it
/// says nothing.
pub fn shown_buttons(b: &BoxModel, slot: &Slot) -> Shown {
    let a = slot_actions(b, slot);
    if slot.index == EXTERNAL_SLOT {
        let loaded = b.base.loaded == Some(slot.index);
        if external_spool_loads(b) {
            let (load, unload) = match b.toolhead_filament {
                Some(true) => (false, true),
                Some(false) => (true, false),
                None => (true, true),
            };
            return Shown { load, unload, eject: false, cut: b.can_cut && loaded };
        }
        return Shown {
            load: false,
            unload: external_spool_unloads_with_box(b),
            eject: false,
            cut: b.can_cut && loaded,
        };
    }
    if !slot.present {
        return Shown::default();
    }
    // At the toolhead: QIDI's hub sensor has it from this slot, stranded filament from it, or QIDI's loaded slot.
    let at_toolhead = a.unload || (!a.load && b.base.loaded == Some(slot.index));
    Shown { load: !at_toolhead, unload: at_toolhead, eject: true, cut: b.can_cut && at_toolhead }
}

/// `slotOverline`: the slot, its tools, and whether it's loaded.
pub fn overline(b: &BoxModel, slot: &Slot) -> String {
    if b.base.box_count == 0 {
        return if b.base.loaded == Some(slot.index) { "Loaded to the toolhead".into() } else { "Not loaded".into() };
    }
    let mut parts: Vec<String> = if slot.index == EXTERNAL_SLOT {
        vec!["External spool".into()]
    } else {
        vec![format!("Box {}", slot.index / 4 + 1), slot.label.clone()]
    };
    parts.extend(b.base.tools.get(&slot.index).cloned().unwrap_or_default());
    if b.base.loaded == Some(slot.index) {
        parts.push("loaded".into());
    } else if external_idle(b, slot) {
        parts.push("not loaded".into());
    }
    parts.join(" · ")
}

/// `reloadText`.
pub fn reload_text(b: &BoxModel, slot: &Slot) -> String {
    if !b.auto_reload {
        return "Automatic reload is off".into();
    }
    match b.reload_groups.get(&slot.index) {
        None => "No auto-reload backup".into(),
        Some(g) => {
            let others: Vec<String> = g.members.iter().filter(|m| **m != slot.index).map(|m| slot_label(*m)).collect();
            format!("Auto-reload with {}", others.join(", "))
        }
    }
}

/// A slot tile's state (`slotStatus`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SlotStatus {
    Reading,
    Loaded,
    Hub,
    Ready,
    Empty,
}

pub fn slot_status(b: &BoxModel, slot: &Slot) -> SlotStatus {
    if slot.reading {
        SlotStatus::Reading
    } else if b.base.loaded == Some(slot.index) {
        SlotStatus::Loaded
    } else if b.hub_sensor == Some(0.0) && b.hub_slot == Some(slot.index) {
        SlotStatus::Hub
    } else if slot.present {
        SlotStatus::Ready
    } else {
        SlotStatus::Empty
    }
}

/// The filament as one name (SlotPanel): the vendor, then its name, unless the name already starts with it.
pub fn filament_name(slot: &Slot) -> Option<String> {
    if !slot.present {
        return Some("Empty".into());
    }
    let name = slot.name.as_ref().or(slot.kind.as_ref())?;
    Some(match &slot.vendor {
        Some(v) if !name.to_lowercase().starts_with(&v.to_lowercase()) => format!("{v} {name}"),
        _ => name.clone(),
    })
}

/// Slot details under its name: nozzle range, Box heating limit, tag reading or read, and automatic reload.
pub fn details(b: &BoxModel, slot: &Slot) -> Vec<String> {
    let mut out = Vec::new();
    if let (true, Some(min), Some(max)) = (slot.present, slot.min_temp, slot.max_temp) {
        out.push(format!("Nozzle {min}–{max} °C"));
    }
    if let (true, Some(t)) = (slot.present, slot.box_max_temp.filter(|t| *t > 0.0)) {
        out.push(format!("Heat up to {t} °C"));
    }
    if slot.reading {
        out.push("Reading RFID…".into());
    } else if b.from_tag.contains_key(&slot.index) {
        out.push("Set from the spool’s tag".into());
    }
    if slot.present && slot.index != EXTERNAL_SLOT {
        out.push(reload_text(b, slot));
    }
    out
}

/// The slots of Box `number` (1-based).
fn in_box(number: usize) -> std::ops::Range<usize> {
    (number - 1) * 4..number * 4
}

/// `dryBlocker`: why the Box can't start drying, or None.
pub fn dry_blocker(b: &BoxModel, number: usize) -> Option<String> {
    if b.in_print() {
        return Some("Drying can't start during a print.".into());
    }
    if b.task.is_some() {
        return Some("Wait for the Box to finish what it is doing.".into());
    }
    let range = in_box(number);
    let mut fed: Vec<usize> =
        b.base.slots.iter().filter(|s| range.contains(&s.index) && s.present).map(|s| s.index).collect();
    for i in [b.base.loaded, b.hub_slot].into_iter().flatten() {
        if range.contains(&i) && !fed.contains(&i) {
            fed.push(i);
        }
    }
    if fed.is_empty() {
        return None;
    }
    fed.sort();
    let labels: Vec<String> = fed.iter().map(|i| slot_label(*i)).collect();
    Some(format!(
        "Eject {} first. Drying turns every slot's motor, which would move filament fed into the Box. Leave the spools on the rollers.",
        list_and(&labels)
    ))
}

/// "1A", "1A and 1B", "1A, 1B, and 1C", as `Intl.ListFormat` in English.
pub fn list_and(items: &[String]) -> String {
    match items {
        [] => String::new(),
        [a] => a.clone(),
        [a, b] => format!("{a} and {b}"),
        [rest @ .., last] => format!("{}, and {last}", rest.join(", ")),
    }
}

/// The heater's configured limit: `target_max_temp`, else `max_temp`, else 65.
pub fn heater_config_max(p: &Printer, heater: Option<&str>) -> f64 {
    let Some(h) = heater else { return 65.0 };
    let section = p.settings.get(&h.to_lowercase());
    let read = |k: &str| section.and_then(|s| s.get(k)).and_then(Value::as_f64);
    read("target_max_temp").or_else(|| read("max_temp")).unwrap_or(65.0)
}

fn limited(b: &BoxModel, number: usize) -> impl Iterator<Item = &Slot> {
    let range = in_box(number);
    b.base.slots.iter().filter(move |s| range.contains(&s.index) && s.present && s.box_max_temp.is_some())
}

/// `boxHeaterMax`: the lowest Box limit among the Box's loaded filaments, capped by the heater's configuration.
pub fn heater_max(b: &BoxModel, number: usize, config_max: f64) -> f64 {
    let limit = limited(b, number)
        .filter_map(|s| s.box_max_temp)
        .fold(None, |m: Option<f64>, v| Some(m.map_or(v, |m| m.min(v))));
    limit.map_or(config_max, |l| l.min(config_max))
}

/// `boxHeatLimiters`: the slots with the lowest Box limit.
pub fn heat_limiters(b: &BoxModel, number: usize) -> Vec<&Slot> {
    let low = limited(b, number).filter_map(|s| s.box_max_temp).fold(f64::INFINITY, f64::min);
    limited(b, number).filter(|s| s.box_max_temp == Some(low)).collect()
}

/// A dry Valve Oil started (`valve_oil_ui` `box_dry`): when, for how long, and at what temperature.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct DryRun {
    pub start: f64,
    pub hours: f64,
    pub temp: f64,
}

/// Reads the `box_dry` record: `{"1": {start, hours, temp}}`.
pub fn dry_runs(v: &Value) -> HashMap<usize, DryRun> {
    let mut out = HashMap::new();
    for (k, r) in v.as_object().into_iter().flatten() {
        let (Ok(n), Some(start), Some(hours), Some(temp)) =
            (k.parse::<usize>(), r["start"].as_f64(), r["hours"].as_f64(), r["temp"].as_f64())
        else {
            continue;
        };
        out.insert(n, DryRun { start, hours, temp });
    }
    out
}

/// The record as VO UI writes it.
pub fn dry_runs_value(runs: &HashMap<usize, DryRun>) -> Value {
    let mut m = serde_json::Map::new();
    let mut keys: Vec<&usize> = runs.keys().collect();
    keys.sort();
    for k in keys {
        let r = runs[k];
        m.insert(k.to_string(), serde_json::json!({"start": r.start, "hours": r.hours, "temp": r.temp}));
    }
    Value::Object(m)
}

/// `dryLeft`: seconds left in a dry Valve Oil started, counted up to the whole minute, and its length in hours.
pub fn dry_left(run: Option<&DryRun>, c: Option<&Climate>, now: f64) -> Option<(f64, f64)> {
    let (c, run) = (c?, run?);
    if !c.drying || Some(run.temp) != c.target {
        return None;
    }
    let total = run.hours * 3600.0;
    let left = run.start + total - now;
    (left > -300.0).then(|| (total.min(((left / 60.0).ceil() * 60.0).max(0.0)), run.hours))
}

/// QIDI's Box humidity guide: below 40 %RH normal, below 60 slightly high, high above.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Humidity {
    Normal,
    SlightlyHigh,
    High,
}

pub fn humidity_level(h: f64) -> Humidity {
    if h < 40.0 {
        Humidity::Normal
    } else if h < 60.0 {
        Humidity::SlightlyHigh
    } else {
        Humidity::High
    }
}

/// A number as VO UI's `gcode` template writes it.
pub fn gnum(v: f64) -> String {
    let r = (v * 1e6).round() / 1e6;
    if r == r.trunc() {
        format!("{}", r as i64)
    } else {
        format!("{r}")
    }
}

/// The Box card's commands (`boxCommands`).
pub mod cmd {
    use super::*;

    fn cold(b: &BoxModel, slot: usize) -> &'static str {
        if b.can_cold && b.print_state != "paused" && slot != EXTERNAL_SLOT {
            " COLD=1"
        } else {
            ""
        }
    }

    pub fn load(b: &BoxModel, slot: usize) -> String {
        if b.has_controller {
            format!("LOAD_FILAMENT_CONTROL SLOT={slot}")
        } else {
            format!("E_LOAD slot={slot}")
        }
    }

    pub fn unload(b: &BoxModel, slot: usize) -> String {
        if b.has_controller {
            format!("UNLOAD_FILAMENT_CONTROL SLOT={slot}{}", cold(b, slot))
        } else {
            format!("E_UNLOAD slot={slot}")
        }
    }

    pub fn eject(b: &BoxModel, slot: usize) -> String {
        if b.has_controller {
            format!("EJECT_FILAMENT_CONTROL SLOT={slot}{}", cold(b, slot))
        } else {
            format!("E_BOX slot={slot}")
        }
    }

    /// `writeTag`: the database filament and up to four colors, as `RRGGBB` without the `#`.
    pub fn write_tag(slot: usize, filament: &str, colors: &[crate::gfx::color::Color]) -> String {
        let colors: Vec<String> = colors.iter().map(|c| format!("{:02X}{:02X}{:02X}", c.r, c.g, c.b)).collect();
        format!("VO_BOX_RFID_WRITE SLOT={slot} FILAMENT={filament} COLORS={}", colors.join(","))
    }

    pub fn rfid(b: &BoxModel, slot: usize) -> String {
        if b.has_controller {
            format!("READ_RFID SLOT={slot}")
        } else {
            format!("RFID_READ SLOT=slot{slot}")
        }
    }

    pub fn cut() -> String {
        "VO_CUT_FILAMENT".into()
    }

    pub fn retry() -> String {
        "FLOW_RETRY".into()
    }

    pub fn stop() -> String {
        "FLOW_STOP".into()
    }

    pub fn heater(heater: &str, target: f64) -> String {
        let name = heater.strip_prefix("heater_generic ").unwrap_or(heater);
        format!("SET_HEATER_TEMPERATURE HEATER={name} TARGET={}", gnum(target))
    }

    pub fn dry(number: usize, temp: f64, hours: f64) -> String {
        format!("BOX_START_DRYING BOX={number} TEMP={} TIME={}", gnum(temp), gnum(hours))
    }

    pub fn stop_dry(number: usize) -> String {
        format!("BOX_STOP_DRYING BOX={number}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn state(status: Value, commands: &[&str]) -> State {
        let mut s = State { connected: true, ..State::default() };
        let objects: Vec<String> = status.as_object().unwrap().keys().cloned().collect();
        s.printer.set_objects(&json!({ "objects": objects }));
        s.printer.merge(&status);
        s.commands = commands.iter().map(|c| c.to_string()).collect();
        s
    }

    fn one_box(extra: Value) -> Value {
        let mut v = json!({
            "webhooks": {"state": "ready"},
            "print_stats": {"state": "standby"},
            "multi_color_controller": {"task": {"current_queue": [], "current_step": "", "is_paused": false}},
            "save_variables": {"variables": {"box_count": 1, "slot_sync": "slot1", "last_load_slot": "slot1", "value_t0": "slot0", "value_t1": "slot1"}},
            "box_extras": {"b_endstop_state": 0, "box_button_state": 0},
            "filament_switch_sensor filament_switch_sensor": {"filament_detected": true},
            "box_stepper slot0": {"runout_button": 0},
            "box_stepper slot1": {"runout_button": 0},
            "box_stepper slot2": {"runout_button": 1},
            "box_stepper slot3": {"runout_button": 1},
            "heater_generic heater_box1": {"temperature": 26.0, "target": 0},
            "extruder": {"target": 0}
        });
        for (k, val) in extra.as_object().unwrap() {
            v[k] = val.clone();
        }
        v
    }

    #[test]
    fn actions_follow_vo_ui() {
        let s = state(one_box(json!({})), &["VO_CUT_FILAMENT"]);
        let b = derive(&s);
        assert!(!b.busy);
        let loaded = b.slot(1).unwrap();
        let a = slot_actions(&b, loaded);
        assert!(!a.load && a.unload && a.rfid && a.cut);
        let other = slot_actions(&b, b.slot(0).unwrap());
        assert!(other.load && !other.unload);
        let empty = slot_actions(&b, b.slot(2).unwrap());
        assert!(!empty.load && !empty.unload && !empty.rfid);
        assert_eq!(overline(&b, loaded), "Box 1 · 1B · T1 · loaded");
        assert_eq!(cmd::unload(&b, 1), "UNLOAD_FILAMENT_CONTROL SLOT=1 COLD=1");
        assert_eq!(cmd::load(&b, 0), "LOAD_FILAMENT_CONTROL SLOT=0");
        assert_eq!(cmd::rfid(&b, 0), "READ_RFID SLOT=0");
        assert_eq!(slot_status(&b, loaded), SlotStatus::Loaded);
        assert_eq!(cmd::eject(&b, 0), "EJECT_FILAMENT_CONTROL SLOT=0 COLD=1");
        // Only the buttons that fit where the filament is: Unload, Eject, and Cut at the toolhead; Load and Eject at
        // the slot; none for an empty slot.
        assert_eq!(shown_buttons(&b, loaded), Shown { load: false, unload: true, eject: true, cut: true });
        assert_eq!(shown_buttons(&b, b.slot(0).unwrap()), Shown { load: true, unload: false, eject: true, cut: false });
        assert!(slot_actions(&b, b.slot(0).unwrap()).eject);
        assert_eq!(shown_buttons(&b, b.slot(2).unwrap()), Shown::default());
        // The external spool with a Box: no Load, Unload only for filament at the toolhead with the hub clear.
        let ext = b.slot(EXTERNAL_SLOT).unwrap();
        assert_eq!(shown_buttons(&b, ext), Shown { load: false, unload: true, eject: false, cut: false });
        assert!(!slot_actions(&b, ext).unload);

        // During a print nothing loads, and Klipper not ready disables everything.
        let printing = derive(&state(one_box(json!({"print_stats": {"state": "printing"}})), &["VO_CUT_FILAMENT"]));
        assert!(printing.busy && !slot_actions(&printing, printing.slot(0).unwrap()).load);
        // Busy, each slot still shows the button for where its filament is, disabled.
        let shown = shown_buttons(&printing, printing.slot(1).unwrap());
        assert!(shown.unload && !shown.load);
        assert!(shown_buttons(&printing, printing.slot(0).unwrap()).load);
        let mut down = state(one_box(json!({})), &["VO_CUT_FILAMENT"]);
        down.printer.klippy = Klippy::Shutdown;
        let down = derive(&down);
        let a = slot_actions(&down, down.slot(1).unwrap());
        assert!(!a.load && !a.unload && !a.rfid && !a.cut && !a.edit);
    }

    #[test]
    fn external_spool_reads_not_loaded_unless_its_filament_is_at_the_toolhead() {
        // Slot 1B feeds the toolhead, so the external spool's saved filament is only what it will be once loaded.
        let b = derive(&state(one_box(json!({})), &[]));
        let ext = b.slot(EXTERNAL_SLOT).unwrap();
        assert!(external_idle(&b, ext));
        assert_eq!(overline(&b, ext), "External spool · not loaded");
        let mut v = one_box(json!({}));
        v["save_variables"]["variables"]["slot_sync"] = json!("slot16");
        let b = derive(&state(v, &[]));
        let ext = b.slot(EXTERNAL_SLOT).unwrap();
        assert!(!external_idle(&b, ext));
        assert_eq!(overline(&b, ext), "External spool · loaded");
        // Without a toolhead sensor reading it's shown as it was.
        let mut v = one_box(json!({}));
        v.as_object_mut().unwrap().remove("filament_switch_sensor filament_switch_sensor");
        v["save_variables"]["variables"]["slot_sync"] = json!("slot-1");
        let b = derive(&state(v, &[]));
        assert!(!external_idle(&b, b.slot(EXTERNAL_SLOT).unwrap()));
    }

    #[test]
    fn usb_box_and_no_box() {
        let mut v = one_box(json!({}));
        v.as_object_mut().unwrap().remove("multi_color_controller");
        let b = derive(&state(v, &[]));
        assert_eq!(cmd::load(&b, 2), "E_LOAD slot=2");
        assert_eq!(cmd::unload(&b, 2), "E_UNLOAD slot=2");
        assert_eq!(cmd::rfid(&b, 2), "RFID_READ SLOT=slot2");

        let none = json!({
            "webhooks": {"state": "ready"}, "print_stats": {"state": "standby"},
            "multi_color_controller": {}, "save_variables": {"variables": {"box_count": 0}},
            "filament_switch_sensor filament_switch_sensor": {"filament_detected": false}
        });
        let b = derive(&state(none, &[]));
        let ext = b.slot(EXTERNAL_SLOT).unwrap();
        // No Box: the toolhead sensor sees nothing, so Load only.
        assert_eq!(shown_buttons(&b, ext), Shown { load: true, unload: false, eject: false, cut: false });
        let a = slot_actions(&b, ext);
        assert!(a.load && !a.unload);
        assert_eq!(overline(&b, ext), "Not loaded");
        assert_eq!(cmd::unload(&b, EXTERNAL_SLOT), "UNLOAD_FILAMENT_CONTROL SLOT=16");
    }

    #[test]
    fn failed_flow_shows_the_error() {
        let mut s = state(
            one_box(
                json!({"multi_color_controller": {"task": {"current_queue": ["BOX_LOAD"], "current_step": "BOX_LOAD", "is_paused": true}, "operation": {"active_slot": "slot0"}}}),
            ),
            &[],
        );
        s.console = vec![
            "!! Code:QDE_004_001; Message:Old failure.".into(),
            "// Step BOX_LOAD failed. Pausing flow.".into(),
            "!! Code:QDE_004_006; Message:Extruder loading failure.".into(),
            "// Step BOX_LOAD failed. Pausing flow.".into(),
        ];
        let b = derive(&s);
        assert!(b.flow_paused && b.busy);
        assert_eq!(b.task_text.as_deref(), Some("Loading 1A failed"));
        assert_eq!(b.problems, vec!["Extruder loading failure. (QDE_004_006)".to_string()]);
        let raised =
            vec!["// Step BOX_LOAD failed. Pausing flow.".to_string(), "!! Communication timeout during homing".into()];
        assert_eq!(last_error(&raised), Some((None, "Communication timeout during homing".into())));
    }

    #[test]
    fn step_texts() {
        let p = state(
            one_box(
                json!({"extruder": {"target": 250.4}, "multi_color_controller": {"task": {"current_step": "BOX_HEAT"}, "operation": {"active_slot": "slot2"}}}),
            ),
            &[],
        );
        let t = task(&p.printer).unwrap();
        assert_eq!(task_text(&p.printer, &t), "Heating nozzle to 250 °C for 1C");
        let t = Task { step: Some("EXT_LOAD".into()), paused: false };
        assert_eq!(task_text(&p.printer, &t), "Loading the external spool");
        let t = Task { step: Some("WHATEVER".into()), paused: true };
        assert_eq!(task_text(&p.printer, &t), "Box step failed");
    }

    #[test]
    fn drying_rules() {
        let s = state(one_box(json!({})), &["BOX_START_DRYING", "BOX_STOP_DRYING"]);
        let b = derive(&s);
        assert!(b.can_dry);
        assert_eq!(
            dry_blocker(&b, 1).unwrap(),
            "Eject 1A and 1B first. Drying turns every slot's motor, which would move filament fed into the Box. Leave the spools on the rollers."
        );
        let printing = derive(&state(one_box(json!({"print_stats": {"state": "paused"}})), &[]));
        assert_eq!(dry_blocker(&printing, 1).unwrap(), "Drying can't start during a print.");
        assert_eq!(cmd::dry(1, 55.0, 8.0), "BOX_START_DRYING BOX=1 TEMP=55 TIME=8");
        assert_eq!(cmd::stop_dry(2), "BOX_STOP_DRYING BOX=2");
        assert_eq!(
            cmd::heater("heater_generic heater_box1", 50.0),
            "SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=50"
        );
        assert_eq!(list_and(&["1A".into(), "1B".into(), "1C".into()]), "1A, 1B, and 1C");
    }

    #[test]
    fn time_left_counts_up_to_the_minute() {
        let c = Climate {
            number: 1,
            humidity: None,
            temperature: Some(54.0),
            target: Some(55.0),
            heater: None,
            drying: true,
        };
        let run = DryRun { start: 1000.0, hours: 8.0, temp: 55.0 };
        assert_eq!(dry_left(Some(&run), Some(&c), 1000.0), Some((8.0 * 3600.0, 8.0)));
        assert_eq!(dry_left(Some(&run), Some(&c), 1000.0 + 30.0), Some((8.0 * 3600.0, 8.0)));
        assert_eq!(dry_left(Some(&run), Some(&c), 1000.0 + 61.0), Some((8.0 * 3600.0 - 60.0, 8.0)));
        let other = DryRun { temp: 50.0, ..run };
        assert_eq!(dry_left(Some(&other), Some(&c), 1000.0), None);
        assert_eq!(dry_left(Some(&run), Some(&c), 1000.0 + 8.0 * 3600.0 + 400.0), None);
        let v = dry_runs_value(&HashMap::from([(1, run)]));
        assert_eq!(dry_runs(&v)[&1], run);
    }

    #[test]
    fn heater_limits() {
        let mut s = state(one_box(json!({})), &[]);
        s.printer.settings.insert("heater_generic heater_box1".into(), json!({"max_temp": 60.0}));
        let mut b = derive(&s);
        assert_eq!(heater_config_max(&s.printer, Some("heater_generic heater_box1")), 60.0);
        assert_eq!(heater_max(&b, 1, 60.0), 60.0);
        b.base.slots[0].box_max_temp = Some(45.0);
        b.base.slots[1].box_max_temp = Some(50.0);
        assert_eq!(heater_max(&b, 1, 60.0), 45.0);
        assert_eq!(heat_limiters(&b, 1).iter().map(|s| s.index).collect::<Vec<_>>(), vec![0]);
        assert_eq!(humidity_level(39.0), Humidity::Normal);
        assert_eq!(humidity_level(59.0), Humidity::SlightlyHigh);
        assert_eq!(humidity_level(60.0), Humidity::High);
    }
}
