# VO screen

The VO screen is Valve Oil's touchscreen app for the Max 4, Plus 5, and Smart 5. It is this library crate, run as
`vo-services screen` (`vo_screen::run`), so it ships in the program Valve Oil's services run from. The plan, the
approved mockups, and the performance budget are in `openspec/changes/add-vo-screen/`. Every screen is built from its
approved mockup (React source in the mockup page, drawn with VO UI's `ui/src/styles.css`), and does only what VO UI
does, with VO UI's commands.

## Build and check

It builds and checks with the rest of `rust/` (`rust/README.md`). In `rust/`, `cargo test -p vo-screen` runs its
tests, and `python3 scripts/build_vo_services.py --install` rebuilds the printers' program, which is committed. The
crate keeps its own `rustfmt.toml`. It talks to Moonraker through `vo_moonraker` (`src/data/moonraker.rs` adapts it to
the app's events) and names printer paths and devices through `vo_common`, so the interface tests can stand files in
for the framebuffer, touchscreen, and backlight.

## Drawing a screen without a printer

```sh
cargo run --release -p vo-services -- screen render crates/vo-screen/tests/fixtures/printing.json /tmp/printing.png
```

`render` draws a state saved as JSON (see `src/fixture.rs` for what it holds) to a PNG at the panel's 800x480, to
compare with the screen's mockup. `--repeat N` times a frame where nothing changed, `--whole N` a frame drawn whole,
`--profile N` each kind of drawing step, `--bands N` each kind as the renderer draws it, a band at a time, and
`--updates N` frames as a print's status changes them. Keep comparison output out of the repository.

Every fixture in `tests/fixtures/` is also a test: `tests/redraw.rs` checks that each screen, drawn only where it
changed as its status changes and after every other screen, gives the same pixels as drawing it whole. Add a fixture
for each new screen or state.

## How a screen is written

A screen is a function from the state (`src/data/state.rs`) to a frame. It lays out `Rect`s in CSS pixels, the
mockups' units, inside `screens::frame::CONTENT`, and records VO UI's components from `src/ui/widgets.rs` into a
`Ui`: `card`, `button` (plain, primary, danger, chosen), `estop`, `pill`, `section_label`, `rail_item`, `bar`,
`spool`, `spark`, `confirm`, and text placed in CSS line boxes (`text`, `text_fit`, `text_right`, `text_runs`,
`wrap`). Untouched text gets Tailwind's line height of 1.5 (`widgets::lh`); `leading-tight` and `leading-none` are
1.25 and 1. Colors come from `ui.theme`, VO UI's dark theme with the printer's accent. Larger components have their
own files in `src/ui/`: `keypad`, `keyboard`, `picker`, `segments` (tabs in the top bar), `slider`, `toast`, and
`toggle`.

A screen that keeps something of its own while it shows, such as Control's step size, an open keypad, or a target
waiting for taps to stop, keeps it in `View` (Control's is `screens::control::ControlView`) and gets its own
`Action` variant that wraps the screen's actions.

Controls send an `Action` (`src/screens/mod.rs`); the app carries it out in `src/app.rs` with the Moonraker call or
Klipper command VO UI sends, kept in `src/data/commands.rs` with a test against VO UI's. A screen never draws pixels
itself: the renderer compares each frame's steps with the last and redraws only what changed, so a screen rebuilds
its whole frame whenever the state changes.

The frame (rail and top bar) is drawn after the screen, so it covers anything a screen scrolls under the top bar; a
scrolling screen covers the rest of what scrolled out with `screens::files::mask`, and a finger's drag reaches it as
a `Gesture::Drag`. Pickers and other things that open over a screen are drawn after the frame. `ui::toggle` is VO
UI's switch and `ui::picker` a list of choices over the screen, for what a `<select>` does in VO UI.

Objects a screen reads must be subscribed: add them to `SUBSCRIBE` in `src/data/printer.rs`. Each subscribed field
that changes costs the printer a message, and the screen a frame, though Klipper sends its status once a second and each
update makes one frame, with the charts' sample (`src/app/pace.rs`), while a touch's comes at once. An object only one page needs, such as the
toolhead's position on Objects, goes in `Printer::extra` while that page shows and comes out after.

Memory has the least room of the budget. A screen drops what it holds when the operator leaves it (Files drops its
listing and pictures), and two seconds after a screen is left, `panel::memory::trim_program` drops the program's pages
the new screen doesn't run, which the other services' code and the start-up warm-up would otherwise keep counted.

## Measuring on a printer

`bench/measure.sh` measures CPU, memory, time to the first frame, and tap-to-panel time for scripted taps on Home,
Home with a print's status stream (`bench/print_relay.py`, which passes Moonraker through and replaces Klipper's
status with a print's once a second, as Klipper sends it, so nothing moves or heats), Files, Box, Settings, and
standby. It stops the touchscreen app that runs, the installed VO screen or QIDI's, while it runs and starts it after.
Copy `installer/system/vo_services/vo-services` and both files to a folder in `/tmp` on the printer (not `/dev/shm`,
which can't run programs) and run `sh measure.sh <folder> [seconds] [screens]`. `TAPS` sets how many times it taps
each way (10) and `GAP` the seconds between taps (1.5). `SAVER` runs it with that screensaver in place of the saved
one, through the relay with Klipper's own status, so standby can be measured with each. With `VO_SCREEN_LOG` set, as the bench sets it, each tap's frame
also gets a `tap-stages` line in the log: the time from the touch to the loop taking it up, handling it, waiting for
the frame, building it, finding what changed, rasterizing, and copying to the panel, with the page faults and context
switches the main thread took meanwhile.
