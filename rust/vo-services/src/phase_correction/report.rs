// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! The end of a session: the profile, the calibration and verification reports, and the console's closing lines
//! (`calibrate.py` `finish`, `verify.py` `finish`).

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use serde_json::{json, Map, Value};
use vo_common::paths;

use super::calibrate::{self, MotorResult, WeakRetry};
use super::lockin::{self, axes_verdict, phasor_um, Axes};
use super::metrics::{self, CalPoint};
use super::models::{self, Tables};
use super::num::{fmt_g, median, pyround, significant};
use super::profiles::{self, tables_json};
use super::session::{Failure, Session};
use super::verify::{self, PlannedRun};
use super::write_atomic;

pub const CALIBRATION_FORMAT: &str = "vo-phase-correction-calibration";
pub const VERIFY_FORMAT: &str = "vo-phase-correction-verify";
/// Reports of each kind kept in the results folder.
pub const KEEP_REPORTS: usize = 10;
const SIGNIFICANT: usize = 7;

/// Floats at 7 significant digits, and non-numbers as null.
pub fn rounded(value: Value) -> Value {
    match value {
        Value::Number(n) if n.is_f64() => {
            let x = n.as_f64().unwrap_or(f64::NAN);
            if x.is_finite() {
                json!(significant(x, SIGNIFICANT))
            } else {
                Value::Null
            }
        }
        Value::Array(mut a) => {
            a.iter_mut().for_each(|v| *v = rounded(v.take()));
            Value::Array(a)
        }
        Value::Object(mut o) => {
            o.iter_mut().for_each(|(_, v)| *v = rounded(v.take()));
            Value::Object(o)
        }
        other => other,
    }
}

/// The printer's local time as upstream writes it, `2026-12-08 01:24:11`.
pub fn local_time() -> String {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    let local = now + vo_common::tz::Local::new().offset(now);
    let (year, month, day, hour, minute, _) = vo_common::tz::civil(local);
    format!(
        "{year:04}-{month:02}-{day:02} {hour:02}:{minute:02}:{:02}",
        local.rem_euclid(60)
    )
}

/// Keeps the newest `KEEP_REPORTS` reports of a kind.
fn prune(dir: &Path, prefix: &str) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    let mut names: Vec<String> = entries
        .filter_map(|e| e.ok()?.file_name().into_string().ok())
        .filter(|n| n.starts_with(prefix) && n.ends_with(".json"))
        .collect();
    names.sort();
    let extra = names.len().saturating_sub(KEEP_REPORTS);
    for name in &names[..extra] {
        let _ = std::fs::remove_file(dir.join(name));
    }
}

fn write_report(session: &Session, prefix: &str, report: Value) -> Result<String, Failure> {
    let name = format!("{prefix}-{}.json", session.setup.session);
    let (path, printer) = session.results_file(&name);
    let text = serde_json::to_string(&rounded(report)).map_err(|e| Failure(e.to_string()))?;
    write_atomic(&path, &text).map_err(|e| Failure(format!("Can't write the report: {e}")))?;
    prune(&paths::host(&session.setup.results_dir), &format!("{prefix}-"));
    Ok(printer)
}

/// `axes_note`: the console warning when the axes check points to a wrong `axes_map`.
fn axes_note(name: &str, verdict: &Value, chip: &str) -> Option<String> {
    let warn = verdict.get("warn")?.as_array()?;
    if warn.is_empty() {
        return None;
    }
    let has = |k: &str| warn.iter().any(|w| w == k);
    let mut what = Vec::new();
    if has("across") {
        what.push(format!(
            "{:.1}x stronger across the motor's direction than along it",
            verdict["across_ratio"].as_f64().unwrap_or(0.0)
        ));
    }
    if has("z") {
        what.push(format!(
            "{:.1}x stronger in Z than along the motor's direction",
            verdict["z_ratio"].as_f64().unwrap_or(0.0)
        ));
    }
    Some(format!(
        "WARNING: {name}: the motor harmonics are {} ({} strokes without correction). The accelerometer's axes_map of \
         [{chip}] may be wrong, which makes the measurement see the wrong direction - check it and calibrate again",
        what.join(" and "),
        verdict["points"].as_u64().unwrap_or(0)
    ))
}

fn pair(c: super::num::C) -> Value {
    json!([c.re, c.im])
}

fn axes_for(session: &Session, name: &str) -> Value {
    axes_verdict(
        session
            .state
            .axes
            .get(name)
            .map(Vec::as_slice)
            .unwrap_or(&[] as &[Axes]),
    )
}

pub struct Finished {
    pub profile: Option<String>,
    pub report: String,
    pub accepted: Vec<String>,
    pub kept: Vec<String>,
    pub summary: Vec<String>,
}

fn notes_json(notes: &BTreeMap<(u32, u8), String>, harmonics: &[u32]) -> Value {
    let mut out = Map::new();
    for (d, name) in profiles::DIRS {
        let per: Map<String, Value> = harmonics
            .iter()
            .filter_map(|h| notes.get(&(*h, d)).map(|n| (h.to_string(), json!(n))))
            .collect();
        out.insert(name.into(), Value::Object(per));
    }
    Value::Object(out)
}

/// The calibration's end: the profile (when a motor has new tables), the report, and the closing lines.
pub fn finish_calibration(session: &Session, results: &[MotorResult]) -> Result<Finished, Failure> {
    let setup = &session.setup;
    let hs = &setup.harmonics;
    let when = local_time();
    let (mut accepted, mut kept) = (Vec::new(), Vec::new());
    let mut motors = Map::new();
    let mut lines = Vec::new();
    let mut warnings = Vec::new();
    let mut entries: BTreeMap<String, Value> = BTreeMap::new();
    for (mi, result) in results.iter().enumerate() {
        let motor = &session.motors[mi];
        let m = &motor.geometry;
        let name = m.name.clone();
        let usable = profiles::has_tables(&result.tables);
        if usable {
            profiles::check_limits(&result.tables, hs, &name).map_err(Failure)?;
            accepted.push(name.clone());
            entries.insert(
                name.clone(),
                profiles::entry(&motor.fingerprint, &when, &result.tables, hs, &setup.session),
            );
        } else {
            kept.push(name.clone());
        }
        let cal_points: Vec<CalPoint> = result
            .rows
            .iter()
            .map(|r| CalPoint {
                speed: r.speed,
                dir: r.dir,
                disp_um: r.disp_um,
                resid_um: r.resid_um,
                ok: r.result.ok,
                refined: r.result.refined,
            })
            .collect();
        let summary = metrics::calibration_summary(&cal_points);
        let checks = models::interval_checks(&result.check_points(), m.period);
        lines.push(calibrate::summary_line(&name, &summary, !usable));
        if let Some(note) = models::interval_note(&name, &checks) {
            lines.push(note.clone());
            warnings.push(note);
        }
        let axes = axes_for(session, &name);
        if let Some(note) = axes_note(&name, &axes, &setup.accel_chip) {
            lines.push(note.clone());
            warnings.push(note);
        }
        let points: Vec<Value> = result
            .rows
            .iter()
            .map(|r| {
                let x = &r.result;
                let h = r.h as f64;
                let mut p = json!({"speed": r.speed, "dir": r.dir, "h": r.h, "freq_hz": h * r.speed / m.period,
                    "before_um": r.disp_um, "after_um": r.resid_um,
                    "before_phasor_um": pair(phasor_um(x.d, h, r.speed, m.period)),
                    "after_phasor_um": pair(phasor_um(x.resid, h, r.speed, m.period)),
                    "ok": x.ok, "why": x.why, "retried": x.retried, "refined": x.refined});
                let o = p.as_object_mut().expect("an object");
                match x.weak_retry {
                    Some(WeakRetry::Done) => {
                        o.insert("weak_retry".into(), json!(true));
                    }
                    Some(WeakRetry::Failed) => {
                        o.insert("weak_retry".into(), json!("failed"));
                    }
                    None => {}
                }
                for (k, c) in [("c", x.c), ("d", x.d), ("G", x.g), ("resid", x.resid), ("base", x.base)] {
                    o.insert(k.into(), pair(c));
                }
                o.insert("noise".into(), json!(x.noise));
                o.insert("fit_rms".into(), json!(x.fit_rms));
                p
            })
            .collect();
        let tables: &Tables = &result.tables;
        motors.insert(
            name.clone(),
            json!({
            "period_mm": m.period, "u": m.u, "fingerprint": motor.fingerprint, "accel": m.accel,
            "speeds": motor.plan.iter().map(|p| p.0).collect::<Vec<_>>(),
            "skipped": motor.skipped.iter().map(|(v, why)| json!({"speed": v, "reason": why})).collect::<Vec<_>>(),
            "kept_previous": !usable, "points": points,
            "curve": metrics::cells_json(&metrics::calibration_curve(&cal_points)), "summary": summary,
            "tables": if usable { tables_json(tables, hs) } else { json!({"pos": {}, "neg": {}}) },
            "notes": if usable { notes_json(&result.notes, hs) } else { json!({"pos": {}, "neg": {}}) },
            "tables_id": profiles::tables_id(tables, hs), "interval_checks": checks, "axes_check": axes}),
        );
    }
    let mut profile_path = None;
    if !accepted.is_empty() {
        let mut steppers = Map::new();
        if let Some(old) = setup.profile.get("steppers").and_then(Value::as_object) {
            for (n, e) in old {
                steppers.insert(n.clone(), entries.remove(n).unwrap_or_else(|| e.clone()));
            }
        }
        for (n, e) in entries {
            steppers.insert(n, e);
        }
        let profile = json!({"version": profiles::PROFILE_VERSION, "plugin": "phase_correction", "saved": when,
            "harmonics": hs, "steppers": steppers, "calibration": setup.session});
        let (path, printer) = session.results_file("profile.json");
        profiles::save(&path, &profile).map_err(|e| Failure(format!("profile NOT SAVED ({e})")))?;
        profile_path = Some(printer);
    }
    let rate = median(&session.state.rates);
    let mut summary = vec![format!(
        "phase correction calibration done; profile {}",
        match &profile_path {
            Some(_) => "saved",
            None => "unchanged",
        }
    )];
    summary.extend(lines);
    if !accepted.is_empty() {
        summary.push("VO_PHASE_CORRECTION_VERIFY measures the real effect (off against on).".into());
    }
    let mut all_warnings = session.state.warnings.clone();
    all_warnings.extend(warnings);
    let report = json!({"format": CALIBRATION_FORMAT, "version": 1, "source": "valve-oil",
        "session": setup.session, "finished": vo_common::jobs::now_utc(), "harmonics": hs, "center": setup.center,
        "accel": setup.accel, "accel_rate": if rate.is_finite() { json!(rate) } else { json!(setup.accel_rate) },
        "profile": profile_path.as_ref().map(|_| "profile.json"), "summary": summary, "warnings": all_warnings,
        "meta": setup.meta, "motors": motors, "runs": session.state.log});
    let report = write_report(session, "calibration", report)?;
    Ok(Finished {
        profile: profile_path,
        report,
        accepted,
        kept,
        summary,
    })
}

/// The verification's end: the statistics, the report, and the closing lines.
pub fn finish_verification(session: &Session, _planned: &[PlannedRun]) -> Result<Finished, Failure> {
    let setup = &session.setup;
    let hs = &setup.harmonics;
    let (reference, arm) = (verify::REFERENCE, "on");
    let mut rows = session.state.rows.clone();
    let mut lines = Vec::new();
    let mut warnings = Vec::new();
    let mut motors = Map::new();
    let mut drop: BTreeSet<(String, i64, u64, i64)> = BTreeSet::new();
    let mut disturbed_out: BTreeMap<String, Value> = BTreeMap::new();
    for m in &setup.motors {
        let dist = verify::disturbed(&rows, &m.name, hs);
        if dist.is_empty() {
            continue;
        }
        let (keys, kept) = verify::drop_keys(&dist, setup.repeats);
        drop.extend(keys.iter().map(|(rep, v, sgn)| (m.name.clone(), *rep, *v, *sgn)));
        for r in rows.iter_mut() {
            for (rep, v, sgn, a, h) in &dist {
                if r["motor"] == m.name.as_str()
                    && r["rep"].as_i64() == Some(*rep)
                    && r["speed"].as_f64() == Some(*v)
                    && r["dir"].as_i64() == Some(*sgn)
                    && r["arm"] == a.as_str()
                {
                    r["disturbed"] = json!(h);
                }
            }
        }
        let count = |a: &str| dist.iter().filter(|d| d.3 == a).count();
        let n_all = rows.iter().filter(|r| r["motor"] == m.name.as_str()).count();
        let hs_hit: BTreeSet<u32> = dist.iter().map(|d| d.4).collect();
        lines.push(format!(
            "{}: {} of {n_all} strokes disturbed ({} far above the other repeats, the other harmonics normal: a bump or \
             sway, not the motor; off {}, on {}){}{}",
            m.name,
            dist.len(),
            hs_hit.iter().map(|h| format!("H{h}")).collect::<Vec<_>>().join(", "),
            count("off"),
            count("on"),
            if keys.is_empty() { "" } else { "; left out of the comparison with their pairs" },
            if kept.is_empty() {
                String::new()
            } else {
                format!(
                    "; not left out at {} mm/s (too many there: run again)",
                    kept.iter().map(|v| fmt_g(*v)).collect::<Vec<_>>().join(", ")
                )
            }
        ));
        if count("on") >= 3 && count("on") > 2 * count("off") {
            let w = format!(
                "WARNING {}: more disturbed strokes with on ({}) than off ({}): possibly the correction itself; run \
                 the verification again",
                m.name,
                count("on"),
                count("off")
            );
            lines.push(w.clone());
            warnings.push(w);
        }
        disturbed_out.insert(
            m.name.clone(),
            json!({"strokes": dist.iter().map(|d| json!([d.0, d.1, d.2, d.3, d.4])).collect::<Vec<_>>(),
                "kept_speeds": kept, "per_arm": {"off": count("off"), "on": count("on")}}),
        );
    }
    let srows: Vec<Value> = rows
        .iter()
        .filter(|r| {
            let key = (
                r["motor"].as_str().unwrap_or("").to_string(),
                r["rep"].as_i64().unwrap_or(0),
                r["speed"].as_f64().unwrap_or(0.0).to_bits(),
                r["dir"].as_i64().unwrap_or(0),
            );
            !drop.contains(&key)
        })
        .cloned()
        .collect();
    let edges = lockin::spec_edges();
    let mut link_rates: BTreeMap<String, Vec<BTreeMap<u64, f64>>> = BTreeMap::new();
    for (mi, m) in setup.motors.iter().enumerate() {
        let motor = &session.motors[mi];
        let speeds: Vec<f64> = motor.plan.iter().map(|p| p.0).collect();
        let harmonic = verify::compare(&srows, &m.name, &speeds, "disp_harm", reference, arm);
        let mut band = verify::compare(&srows, &m.name, &speeds, "disp_band", reference, arm);
        let band_hz = rows
            .iter()
            .find(|r| r["motor"] == m.name.as_str())
            .map(|r| r["band_hz"].clone())
            .unwrap_or(json!([lockin::BAND_HZ.0, lockin::BAND_HZ.1]));
        band["band_hz"] = band_hz;
        lines.extend(verify::motor_lines(&m.name, &speeds, &harmonic, &band));
        let unread = verify::unreadable(&srows, &m.name, &speeds, hs, reference);
        if !unread.is_empty() {
            let mut byh: BTreeMap<u64, Vec<String>> = BTreeMap::new();
            for c in &unread {
                byh.entry(c["h"].as_u64().unwrap_or(0))
                    .or_default()
                    .push(fmt_g(c["speed"].as_f64().unwrap_or(0.0)));
            }
            lines.push(format!(
                "{}: below the accelerometer's noise, these readings say little either way: {}",
                m.name,
                byh.iter()
                    .map(|(h, vs)| format!("H{h} at {} mm/s", vs.join(", ")))
                    .collect::<Vec<_>>()
                    .join("; ")
            ));
        }
        let worse = verify::worse_harmonics(&srows, &m.name, &speeds, hs, reference, arm);
        if !worse.is_empty() {
            let mut byh: BTreeMap<u64, Vec<&Value>> = BTreeMap::new();
            for c in &worse {
                byh.entry(c["h"].as_u64().unwrap_or(0)).or_default().push(c);
            }
            let text: Vec<String> = byh
                .iter()
                .map(|(h, cs)| {
                    let mut cs = cs.clone();
                    let gain = |c: &Value| c["ref_um"].as_f64().unwrap_or(0.0) - c["arm_um"].as_f64().unwrap_or(0.0);
                    cs.sort_by(|a, b| gain(a).total_cmp(&gain(b)));
                    format!(
                        "H{h} at {}{}",
                        cs.iter()
                            .take(4)
                            .map(|c| format!(
                                "{} mm/s {:.2} -> {:.2} um",
                                fmt_g(c["speed"].as_f64().unwrap_or(0.0)),
                                c["ref_um"].as_f64().unwrap_or(0.0),
                                c["arm_um"].as_f64().unwrap_or(0.0)
                            ))
                            .collect::<Vec<_>>()
                            .join(", "),
                        if cs.len() > 4 {
                            format!(" and {} more speeds", cs.len() - 4)
                        } else {
                            String::new()
                        }
                    )
                })
                .collect();
            let w = format!(
                "WARNING {}: the correction (on) makes {} worse than off - the motor's error changed since the \
                 calibration. Check again after a restart, then recalibrate this motor.",
                m.name,
                text.join("; ")
            );
            lines.push(w.clone());
            warnings.push(w);
        }
        let mut arms_spec = Map::new();
        for a in verify::ARMS {
            let per_speed: Vec<Value> = (0..speeds.len())
                .map(|si| match session.state.spectra.get(&format!("{mi}/{si}/{a}")) {
                    Some((sums, counts)) => Value::Array(
                        sums.iter()
                            .zip(counts)
                            .map(|(s, c)| {
                                if *c > 0 {
                                    json!(pyround((s / *c as f64).sqrt(), 5))
                                } else {
                                    Value::Null
                                }
                            })
                            .collect(),
                    ),
                    None => Value::Array(vec![Value::Null; edges.len() - 1]),
                })
                .collect();
            arms_spec.insert(a.into(), Value::Array(per_speed));
        }
        let mcu = m.mcu.clone().unwrap_or_else(|| "mcu".into());
        let rates = verify::link_rates(&rows, &m.name, &motor.plan);
        if !rates.is_empty() {
            link_rates.entry(mcu).or_default().push(rates);
        }
        motors.insert(
            m.name.clone(),
            json!({
            "period_mm": m.period, "speeds": speeds,
            "skipped": motor.skipped.iter().map(|(v, why)| json!({"speed": v, "reason": why})).collect::<Vec<_>>(),
            "harmonic": harmonic, "band": band,
            "per_harmonic": verify::sweep_curves(&srows, &m.name, &speeds, hs, &verify::ARMS),
            "spectra": {"edges": edges.iter().map(|e| pyround(*e, 2)).collect::<Vec<_>>(), "speeds": speeds,
                        "arms": arms_spec},
            "unreadable": unread, "worse": worse, "disturbed": disturbed_out.get(&m.name).cloned(),
            "axes_check": axes_for(session, &m.name)}),
        );
    }
    let mut link = Map::new();
    for (mcu, list) in link_rates {
        let mut speeds: BTreeSet<u64> = list[0].keys().copied().collect();
        for r in &list[1..] {
            speeds.retain(|v| r.contains_key(v));
        }
        let mut speeds: Vec<f64> = speeds.into_iter().map(f64::from_bits).collect();
        speeds.sort_by(f64::total_cmp);
        let kbs: Vec<f64> = speeds
            .iter()
            .map(|v| pyround(list.iter().map(|r| r[&v.to_bits()]).sum::<f64>(), 1))
            .collect();
        let info = setup.link.get(&mcu);
        let kind = info
            .and_then(|i| i.get("kind"))
            .and_then(Value::as_str)
            .unwrap_or("unknown")
            .to_string();
        let budget = info.and_then(|i| i.get("budget_kBs")).and_then(Value::as_f64);
        let warn_from = speeds
            .iter()
            .zip(&kbs)
            .find(|(_, k)| budget.is_some_and(|b| b > 0.0 && **k > verify::LINK_WARN * b))
            .map(|(v, _)| *v);
        let pts: Vec<String> = speeds
            .iter()
            .zip(&kbs)
            .map(|(v, k)| format!("{} KB/s at {} mm/s", fmt_g(*k), fmt_g(*v)))
            .collect();
        if !pts.is_empty() {
            let cap = match budget {
                Some(b) if b > 0.0 => format!("{kind}, about {} KB/s", fmt_g(b)),
                _ => kind.clone(),
            };
            lines.push(format!(
                "link to MCU '{mcu}' ({cap}): the correction adds {} (all its corrected motors turning)",
                pts.join(", ")
            ));
        }
        if let Some(v) = warn_from {
            let w = format!(
                "WARNING link to MCU '{mcu}' ({kind}): from about {} mm/s the corrected step data needs more than {:.0}% \
                 of what the link carries",
                fmt_g(v),
                100.0 * verify::LINK_WARN
            );
            lines.push(w.clone());
            warnings.push(w);
        }
        link.insert(
            mcu,
            json!({"kind": kind, "budget_kBs": budget, "speeds": speeds, "kBs": kbs,
            "warn_from": warn_from}),
        );
    }
    for m in &setup.motors {
        if let Some(note) = axes_note(&m.name, &axes_for(session, &m.name), &setup.accel_chip) {
            lines.push(note.clone());
            warnings.push(note);
        }
    }
    let tables_id: Map<String, Value> = setup
        .motors
        .iter()
        .map(|m| {
            let id = setup
                .profile_tables(&m.name)
                .ok()
                .and_then(|t| profiles::tables_id(&t, hs));
            (m.name.clone(), json!(id))
        })
        .collect();
    let rate = median(&session.state.rates);
    let mut all_warnings = session.state.warnings.clone();
    all_warnings.extend(warnings);
    let report = json!({"format": VERIFY_FORMAT, "version": 1, "source": "valve-oil", "session": setup.session,
        "finished": vo_common::jobs::now_utc(), "harmonics": hs, "repeats": setup.repeats, "arms": verify::ARMS,
        "reference": reference, "accel_rate": if rate.is_finite() { json!(rate) } else { json!(setup.accel_rate) },
        "tables_id": tables_id, "summary": lines, "warnings": all_warnings, "meta": setup.meta, "motors": motors,
        "link": if link.is_empty() { Value::Null } else { Value::Object(link) }, "rows": rows});
    let report = write_report(session, "verify", report)?;
    Ok(Finished {
        profile: None,
        report,
        accepted: Vec::new(),
        kept: Vec::new(),
        summary: lines,
    })
}
