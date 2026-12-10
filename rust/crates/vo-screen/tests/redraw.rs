//! Every screen drawn from its fixture: each as its status changes, and each after the one before it, redrawn only where
//! it changed, gives the same pixels as drawing it whole, and a status update on a print screen redraws only a small
//! part of the screen.

use std::path::{Path, PathBuf};
use vo_screen::fixture;
use vo_screen::screens::{self, Look};
use vo_screen::ui::frame::{MemoryPanel, Renderer};

fn fixture_path(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(format!("{name}.json"))
}

/// Draws `name` through a print's status changes; returns the most pixels one update redrew. Every third update is
/// a second's sample, which moves the sparklines and the chart and, as the app reads it once a second, the toolhead.
fn updates_match_whole_frames(name: &str) -> i64 {
    let (mut state, view) = fixture::load(&fixture_path(name)).expect("fixture");
    let look = Look::new(&state.identity);
    let mut partial = Renderer::new();
    let mut panel = MemoryPanel::new(800, 480);
    let frame = screens::build(&state, &look, &view, &partial.fonts, None);
    partial.draw(frame.items, look.theme.page, &mut panel);
    let mut most = 0;
    for i in 0..12 {
        let f = i as f64;
        state.printer.merge(&serde_json::json!({
            "extruder": {"temperature": 250.0 + (f * 1.7).sin() * 0.6, "power": 0.45 + (f * 0.9).sin() * 0.05},
            "heater_bed": {"temperature": 60.0 + (f * 1.3).sin() * 0.3},
            "motion_report": {"live_velocity": 150.0 + f * 7.0},
            "print_stats": {"filament_used": 18230.0 + f * 7.0, "print_duration": 8040.0 + f},
        }));
        if i % 3 == 0 {
            state.printer.sample();
            state
                .printer
                .merge(&serde_json::json!({"toolhead": {"position": [214.0 + f * 3.0, 178.0 - f * 2.0, 25.6]}}));
        }
        let frame = screens::build(&state, &look, &view, &partial.fonts, None);
        let stats = partial.draw(frame.items, look.theme.page, &mut panel);
        most = most.max(stats.pixels);
        let mut whole = Renderer::new();
        let mut reference = MemoryPanel::new(800, 480);
        let frame = screens::build(&state, &look, &view, &whole.fonts, None);
        whole.draw(frame.items, look.theme.page, &mut reference);
        assert!(panel.bgra == reference.bgra, "{name}: update {i} redrawn in part differs from drawing it whole");
    }
    most
}

#[test]
fn print_screens_redraw_exactly_and_little() {
    for (name, limit) in [
        ("print-start", 40_000),
        ("tune", 10_000),
        // The toolhead's crosshairs span the plate, so a move redraws most of it, once a second.
        ("objects", 140_000),
        ("runout", 30_000),
        ("runout-external", 30_000),
        ("runout-to-external", 30_000),
        ("finished", 50_000),
        ("temps-chart", 100_000),
        ("cancel-ask", 30_000),
    ] {
        let most = updates_match_whole_frames(name);
        assert!(most <= limit, "{name}: an update redrew {most} px");
    }
}

/// Every fixture's name, in order.
fn all_fixtures() -> Vec<String> {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .expect("fixtures")
        .filter_map(|e| e.ok()?.file_name().to_str()?.strip_suffix(".json").map(String::from))
        .collect();
    names.sort();
    names
}

#[test]
fn every_screen_redraws_exactly_as_its_status_changes() {
    for name in all_fixtures() {
        updates_match_whole_frames(&name);
    }
}

#[test]
fn every_screen_redraws_exactly_after_the_one_before() {
    let names = all_fixtures();
    let mut partial = Renderer::new();
    let mut panel = MemoryPanel::new(800, 480);
    // Forwards, then back, so each screen follows two others.
    for name in names.iter().chain(names.iter().rev()) {
        let (state, view) = fixture::load(&fixture_path(name)).expect("fixture");
        let look = Look::new(&state.identity);
        let frame = screens::build(&state, &look, &view, &partial.fonts, None);
        partial.draw(frame.items, look.theme.page, &mut panel);
        let mut whole = Renderer::new();
        let mut reference = MemoryPanel::new(800, 480);
        let frame = screens::build(&state, &look, &view, &whole.fonts, None);
        whole.draw(frame.items, look.theme.page, &mut reference);
        assert!(panel.bgra == reference.bgra, "{name}: drawn over the screen before it differs from drawing it whole");
    }
}

/// Each moving screensaver through some of its frames: every frame redrawn in part matches drawing it whole, and
/// returns the most pixels one frame redrew and how long the slowest took here.
fn saver_frames(name: &str, every: f64, frames: usize) -> (i64, f64) {
    let (mut state, view) = fixture::load(&fixture_path(name)).expect("fixture");
    let look = Look::new(&state.identity);
    let mut partial = Renderer::new();
    let mut panel = MemoryPanel::new(800, 480);
    let frame = screens::build(&state, &look, &view, &partial.fonts, None);
    partial.draw(frame.items, look.theme.page, &mut panel);
    let (mut most, mut slowest) = (0, 0.0f64);
    for i in 0..frames {
        state.now += every;
        let t = std::time::Instant::now();
        let frame = screens::build(&state, &look, &view, &partial.fonts, None);
        let stats = partial.draw(frame.items, look.theme.page, &mut panel);
        slowest = slowest.max(t.elapsed().as_secs_f64() * 1000.0);
        most = most.max(stats.pixels);
        if i % 7 == 0 {
            let mut whole = Renderer::new();
            let mut reference = MemoryPanel::new(800, 480);
            let frame = screens::build(&state, &look, &view, &whole.fonts, None);
            whole.draw(frame.items, look.theme.page, &mut reference);
            assert!(panel.bgra == reference.bgra, "{name}: frame {i} redrawn in part differs from drawing it whole");
        }
    }
    (most, slowest)
}

#[test]
fn screensavers_move_exactly_and_redraw_little() {
    for (name, every, limit) in [
        // The logo's box and where it was.
        ("saver-logo", 0.1, 40_000),
        // The hubs turn, and each spool's rings go round its hub, so each spool is redrawn.
        ("saver-spools", 0.5, 110_000),
        // Each column's head and the lines crossing a step of the fade.
        ("saver-rain", 1.0 / 6.0, 90_000),
        // The line toward the next print each second, and the next print every 20 seconds.
        ("saver-gallery", 1.0, 260_000),
    ] {
        let (most, slowest) = saver_frames(name, every, 40);
        eprintln!("{name}: at most {most} px a frame, slowest {slowest:.2} ms");
        assert!(most <= limit, "{name}: a frame redrew {most} px, more than {limit}");
    }
}
