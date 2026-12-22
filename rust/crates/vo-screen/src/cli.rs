//! `vo-services screen`, the VO screen's subcommand.
//!
//! ```text
//! vo-services screen                 run on the touchscreen (vo-screen.service runs this)
//! vo-services screen render STATE.json OUT.png [--panel WxH] [--repeat N] [--whole N] [--profile N] [--bands N]
//!                                    [--updates N]
//!                                    draw the state in a JSON file to a PNG, without a printer, on an 800x480
//!                                    (default) or 480x272 panel
//! ```
//!
//! Exits with status 78 when the panel isn't one it can draw on, so the service puts up its fallback screen.

use crate::app;
use crate::fixture;
use crate::gfx::geom::Scale;
use crate::screens::{self, Look};
use crate::ui::frame::{Frame, MemoryPanel, Renderer, Ui};
use std::path::PathBuf;
use std::process::ExitCode;

/// Runs the subcommand with the arguments after `screen`.
pub fn run(args: &[String]) -> ExitCode {
    match args.first().map(String::as_str) {
        None | Some("run") => app::run(),
        Some("render") if args.len() >= 3 => render(&args[1..]),
        _ => {
            eprintln!(
                "usage: vo-services screen [run] | vo-services screen render STATE.json OUT.png [--panel WxH] \
                 [--repeat N] [--whole N] [--profile N] [--bands N] [--updates N]"
            );
            ExitCode::from(2)
        }
    }
}

/// Frames as a print's status changes them, once a second as Klipper sends it, each with the charts' sample. Each
/// update changes the readings, power, speed, flow, and filament.
fn updates(
    state: &mut crate::data::state::State,
    look: &Look,
    view: &screens::View,
    renderer: &mut Renderer,
    panel: &mut MemoryPanel,
    n: u32,
) {
    let (mut record, mut draw, mut areas, mut pixels) = (0.0, 0.0, 0usize, 0i64);
    let mut hits = Vec::new();
    for i in 0..n {
        let f = i as f64;
        state.printer.merge(&serde_json::json!({
            "extruder": {"temperature": 250.0 + (f * 1.7).sin() * 0.6, "power": 0.45 + (f * 0.9).sin() * 0.05},
            "heater_bed": {"temperature": 60.0 + (f * 1.3).sin() * 0.3, "power": 0.22 + (f * 0.7).sin() * 0.03},
            "motion_report": {"live_velocity": 150.0 + (f * 0.37).sin() * 80.0, "live_extruder_velocity": 5.0 + (f * 0.37).sin() * 2.0},
            "print_stats": {"filament_used": 18230.0 + f * 28.0, "print_duration": 8040.0 + f},
        }));
        state.printer.sample();
        let t = std::time::Instant::now();
        let frame = record_as_the_app_does(state, look, view, renderer, &mut hits);
        record += t.elapsed().as_secs_f64();
        let stats = renderer.draw(frame.items, look.theme.page, panel);
        draw += stats.micros as f64 / 1e6;
        areas += stats.areas;
        pixels += stats.pixels;
    }
    let per = |v: f64| v * 1000.0 / n as f64;
    eprintln!(
        "print updates: record {:.2} ms, draw {:.2} ms, {:.1} areas, {} px a frame",
        per(record),
        per(draw),
        areas as f64 / n as f64,
        pixels / n as i64
    );
}

/// A frame recorded as the app records one, into the lists of frames finished with.
fn record_as_the_app_does(
    state: &crate::data::state::State,
    look: &Look,
    view: &screens::View,
    renderer: &mut Renderer,
    hits: &mut Vec<(crate::gfx::geom::Rect, screens::Action)>,
) -> Frame<screens::Action> {
    let spare = Frame { items: renderer.spare(), hits: std::mem::take(hits) };
    let ui = Ui::reusing(&renderer.fonts, &look.theme, None, spare).language(state.language());
    let mut frame = screens::build_in(ui, state, look, view);
    *hits = std::mem::take(&mut frame.hits);
    frame
}

/// How long each kind of drawing step takes, drawing the whole frame `n` times.
fn profile(state: &crate::data::state::State, look: &Look, view: &screens::View, renderer: &Renderer, n: u32) {
    use crate::gfx::canvas::Canvas;
    use crate::ui::frame::SCREEN;
    let frame = screens::build(state, look, view, &renderer.fonts, None);
    let mut data = vec![0u32; (SCREEN.w * SCREEN.h) as usize];
    let mut totals: Vec<(String, f64, usize)> = Vec::new();
    let mut each = vec![0.0f64; frame.items.len()];
    let mut clear = 0.0;
    for _ in 0..n {
        let mut canvas = Canvas::new(&mut data, SCREEN, &renderer.fonts, &renderer.icons);
        let t = std::time::Instant::now();
        canvas.clear(look.theme.page);
        clear += t.elapsed().as_secs_f64();
        for (n, item) in frame.items.iter().enumerate() {
            let kind = format!("{:?}", item.step).split([' ', '(', '{']).next().unwrap_or("").to_string();
            let t = std::time::Instant::now();
            item.step.draw(&mut canvas);
            let took = t.elapsed().as_secs_f64();
            each[n] += took;
            match totals.iter_mut().find(|(k, _, _)| *k == kind) {
                Some(entry) => {
                    entry.1 += took;
                    entry.2 += 1;
                }
                None => totals.push((kind, took, 1)),
            }
        }
    }
    eprintln!("clear: {:.2} ms", clear * 1000.0 / n as f64);
    for (kind, took, count) in totals {
        eprintln!("{kind}: {:.2} ms for {} steps", took * 1000.0 / n as f64, count / n as usize);
    }
    let mut slowest: Vec<(f64, String)> = each
        .iter()
        .zip(&frame.items)
        .map(|(t, item)| (t * 1000.0 / n as f64, format!("{:?}", item.step).chars().take(110).collect()))
        .collect();
    slowest.sort_by(|a, b| b.0.total_cmp(&a.0));
    for (ms, step) in slowest.iter().take(8) {
        eprintln!("  {ms:.2} ms  {step}");
    }
}

/// How long each kind of drawing step takes as the renderer draws a whole frame, a band at a time, `n` times.
fn profile_bands(state: &crate::data::state::State, look: &Look, view: &screens::View, renderer: &Renderer, n: u32) {
    use crate::gfx::canvas::Canvas;
    use crate::gfx::geom::IRect;
    use crate::ui::frame::{band_rows, SCREEN};
    let frame = screens::build(state, look, view, &renderer.fonts, None);
    let rows = band_rows(SCREEN.w);
    let mut data = vec![0u32; (SCREEN.w * rows) as usize];
    let mut totals: Vec<(String, f64, usize)> = Vec::new();
    let kinds: Vec<String> = frame
        .items
        .iter()
        .map(|item| format!("{:?}", item.step).split([' ', '(', '{']).next().unwrap_or("").to_string())
        .collect();
    let (mut clear, mut all) = (0.0, 0.0);
    for _ in 0..n {
        let started = std::time::Instant::now();
        let mut y = 0;
        while y < SCREEN.h {
            let band = IRect::new(0, y, SCREEN.w, rows.min(SCREEN.h - y));
            y += band.h;
            let mut canvas =
                Canvas::new(&mut data[..(band.w * band.h) as usize], band, &renderer.fonts, &renderer.icons);
            let first = frame.items.iter().rposition(|item| item.step.opaque_over(&band));
            if first.is_none() {
                let t = std::time::Instant::now();
                canvas.clear(look.theme.page);
                clear += t.elapsed().as_secs_f64();
            }
            let from = first.unwrap_or(0);
            for (item, kind) in frame.items[from..].iter().zip(&kinds[from..]) {
                if !item.bounds.intersects(&band) {
                    continue;
                }
                let t = std::time::Instant::now();
                item.step.draw(&mut canvas);
                let took = t.elapsed().as_secs_f64();
                match totals.iter_mut().find(|(k, _, _)| k == kind) {
                    Some(entry) => {
                        entry.1 += took;
                        entry.2 += 1;
                    }
                    None => totals.push((kind.clone(), took, 1)),
                }
            }
        }
        all += started.elapsed().as_secs_f64();
    }
    let per = |v: f64| v * 1000.0 / n as f64;
    eprintln!("bands of {rows} rows: {:.2} ms a frame, clear {:.2} ms", per(all), per(clear));
    for (kind, took, count) in totals {
        eprintln!("  {kind}: {:.2} ms in {} band draws", per(took), count / n as usize);
    }
}

/// The scale for a panel size written `WxH`.
fn panel_scale(size: &str) -> Option<Scale> {
    let (w, h) = size.split_once('x')?;
    Scale::for_panel(w.parse().ok()?, h.parse().ok()?)
}

/// Draws a state file to a PNG; with `--repeat N`, draws it N more times and reports how long a frame with nothing
/// changed takes to record and compare.
fn render(args: &[String]) -> ExitCode {
    let (mut state, view) = match fixture::load(&PathBuf::from(&args[0])) {
        Ok(found) => found,
        Err(e) => {
            eprintln!("{e}");
            return ExitCode::from(1);
        }
    };
    let size = args.iter().position(|a| a == "--panel").map(|i| args.get(i + 1).map_or("", String::as_str));
    let scale = match size.map_or(Some(Scale::of_800x480()), panel_scale) {
        Some(scale) => scale,
        None => {
            eprintln!("--panel {}: not a panel size it draws on (800x480 or 480x272)", size.unwrap_or(""));
            return ExitCode::from(2);
        }
    };
    let look = Look::new(&state.identity);
    let mut renderer = Renderer::with_scale(scale);
    let screen = scale.panel();
    let mut panel = MemoryPanel::new(screen.w as usize, screen.h as usize);
    let frame = screens::build(&state, &look, &view, &renderer.fonts, None);
    let stats = renderer.draw(frame.items, look.theme.page, &mut panel);
    eprintln!("first frame: {} us", stats.micros);
    if let Some(n) =
        args.iter().position(|a| a == "--repeat").and_then(|i| args.get(i + 1)).and_then(|n| n.parse::<u32>().ok())
    {
        let (mut record, mut compare) = (0.0, 0.0);
        let mut hits = Vec::new();
        for _ in 0..n {
            let started = std::time::Instant::now();
            let frame = record_as_the_app_does(&state, &look, &view, &mut renderer, &mut hits);
            record += started.elapsed().as_secs_f64();
            let started = std::time::Instant::now();
            renderer.draw(frame.items, look.theme.page, &mut panel);
            compare += started.elapsed().as_secs_f64();
        }
        let us = |total: f64| total * 1e6 / n as f64;
        eprintln!("unchanged frame: record {:.1} us, compare {:.1} us", us(record), us(compare));
    }
    if let Some(n) =
        args.iter().position(|a| a == "--whole").and_then(|i| args.get(i + 1)).and_then(|n| n.parse::<u32>().ok())
    {
        let started = std::time::Instant::now();
        for _ in 0..n {
            renderer.invalidate();
            let frame = screens::build(&state, &look, &view, &renderer.fonts, None);
            renderer.draw(frame.items, look.theme.page, &mut panel);
        }
        eprintln!("whole frame: {:.1} us", started.elapsed().as_secs_f64() * 1e6 / n as f64);
    }
    if let Some(n) =
        args.iter().position(|a| a == "--updates").and_then(|i| args.get(i + 1)).and_then(|n| n.parse::<u32>().ok())
    {
        updates(&mut state, &look, &view, &mut renderer, &mut panel, n);
    }
    if let Some(n) =
        args.iter().position(|a| a == "--profile").and_then(|i| args.get(i + 1)).and_then(|n| n.parse::<u32>().ok())
    {
        profile(&state, &look, &view, &renderer, n);
    }
    if let Some(n) =
        args.iter().position(|a| a == "--bands").and_then(|i| args.get(i + 1)).and_then(|n| n.parse::<u32>().ok())
    {
        profile_bands(&state, &look, &view, &renderer, n);
    }
    if let Err(e) = std::fs::write(&args[1], panel.png()) {
        eprintln!("{}: {e}", args[1]);
        return ExitCode::from(1);
    }
    ExitCode::SUCCESS
}
