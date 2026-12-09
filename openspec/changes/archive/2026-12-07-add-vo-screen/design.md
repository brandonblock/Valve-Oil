## Context

`qidiclient` draws the touchscreen with LVGL and holds `/dev/fb0` and the touch device. `take-over-qidi-app-duties` and `always-run-qidi-app-duties` moved everything else it did into Valve Oil's services, which run whichever app is on the screen, so stopping it loses nothing.

Every supported printer has an 800×480 panel with Goodix capacitive touch. The Max 4's framebuffer is 800×480 landscape; the Plus 5's and the Smart 5's are 480×800 with the panel mounted turned (read from `/sys/class/graphics/fb0` on each, 2026-12-06). The Plus 5's and Smart 5's glass is smaller than the Max 4's, so the same pixels are smaller under a finger; no printer reports its physical size. The host is four Cortex-A35 cores at about 1.1 GHz with about 480 MB of memory, and Klipper's main thread already uses about a quarter of a core while printing.

PR #497 built the VO screen in Python on the USB installer's drawing code, with the lifecycle below. Its branch at `fa7092c7` keeps that work: the choice and start checks (`installer/runtime/touchscreen.py`, `vo_screen_service.py`, `screen_switch.py`, `installer/system/vo_screen_check.py`), the switch's status-service endpoint and VO UI section, the Settings, Klipper-stopped, and sleep screens, and their tests. The rewrite may take any of it back where it still fits. None of it shipped.

Measured on the printers (2026-12-06), Home and Printing with the same Moonraker data:

| Plus 5 | Python, after partial redraw | Rust spike |
|---|---|---|
| CPU idle (about 1 update/s) | 4.1% of a core | 0.55% |
| CPU printing (4 updates/s) | 5.8% | 1.35% |
| CPU printing with a tap every 1.5 s | 16.9% | 2.25% |
| Memory (RSS) | 35 MB | 7.4 MB |
| Start to first Home frame | 3.0 s | 0.7 s |
| Tap to last byte on the panel | 194 ms | 16 ms |
| A frame where nothing changed | 14 to 17 ms | about 2 ms |

Python's floor is its own: 1.5 s and most of the 35 MB to import before drawing anything, and a frame's layout costs 14 ms or more even when nothing changed.

## Goals / Non-Goals

**Goals:** an operator can run a print, manage Box filament, and recover from an error without QIDI's app; the VO screen looks like VO UI; it never costs a print CPU or memory it needs and answers a tap at once; the operator chooses which app owns the screen, exactly one runs, and the screen is never blank; the VO screen holds no ownership VO UI doesn't.

**Non-Goals:** a switch in Fluidd or QIDI's app; per-printer feature lists in the screen; cloud slicing; AI detection; replacing VO UI; installing from a USB drive while the VO screen is on; matching the Python prototype's pixels.

## Decisions

### Names

The VO screen is the touchscreen app (`vo-screen.service`, "VO screen" in docs). VO UI is the web UI at `/valve-oil/`. The VO remote screen is the stream of the physical screen (`vo-remote-screen.service`, `/vo-remote-screen/`). Nothing else uses these names.

### A Rust program

The VO screen is the `screen` subcommand of `vo-services`, the statically linked Rust program for `aarch64-unknown-linux-musl` that Valve Oil's background services run from, with no runtime beyond the kernel. It talks to Moonraker over its Unix socket, to the status service over loopback HTTP, and to the framebuffer, backlight, and touch device directly. It starts no other process. The Python prototype is not shipped or kept as a reference.

The spike that measured the numbers above used `serde_json` and `flate2` and plain threads, with no async runtime. The program records each frame as drawing steps and draws and writes to the panel only where the steps changed, which the Python prototype showed cuts the work most frames need to nothing.

### Source, build, and checks

The source is the library crate `rust/crates/vo-screen/` in the `rust/` workspace, and `vo-services` runs it for `vo-services screen`. The workspace's build, checks, and install apply to it as to every service (`rust/README.md`, and the archived change `2026-12-06-vo-services-in-rust`). `scripts/build_vo_services.py --install` builds the program in its pinned container, so the same source gives the same bytes, and the build is committed as `installer/system/vo_services/vo-services`, which the installer puts on the printer. The `rust` check in `scripts/check_changed.py` runs `cargo fmt --check`, `cargo clippy` with warnings as errors, `cargo test`, the interface tests in `installer/tests/interface/` (`test_screen.py` runs the screen against a framebuffer and backlight that are files), the crates' license notices from `scripts/rust_licenses.py`, and the reproducible build. The crate shares the workspace's Moonraker client (`vo_moonraker`) and its printer paths, device ioctls, readiness, and test-scaled waits (`vo_common`). The screen's process reads little of the program the other subcommands use, so the budget below is measured on `vo-services screen` itself.

The program uses `serde_json`, `libc`, `png`, `tiny-skia` and `resvg` (shapes, and SVG icons drawn without fetching anything in them), `rustybuzz` (Montserrat's kerning and tabular figures, each weight an instance of the variable font), and `ab_glyph_rasterizer`. It runs plain threads for Moonraker's socket, the touchscreen, and short jobs such as decoding a thumbnail, and no async runtime. Montserrat (`scripts/fonts/`) and the lucide icons the mockups use are built into it, as is VO UI's favicon, so the build reads those two files from outside `rust/`. `vo-services screen render STATE.json OUT.png` draws a screen from a state saved as JSON, without a printer, which is how screens are compared with their mockups.

### Drawing only what changed

A screen records each frame as drawing steps and touch targets. The steps that differ from the last frame's mark where pixels change. Each such area grows until every step touching it lies inside it, except where it lies in a box's flat inside, which is drawn cut to the area. Only those areas are drawn, into one scratch buffer, and copied into the mapped framebuffer, turned on the Plus 5 and Smart 5. Nothing animates. A frame is built when Moonraker reports a change, a finger touches, or once a second for the clock and the heaters' history, and a frame where nothing changed draws nothing.

Where an approved mockup runs past the panel's edge, as Home's Box strip does by 18 pixels, the build keeps its layout and takes the difference out of padding, so the screen fits.

### Looks like VO UI

The VO screen takes VO UI's look, not its own: the colors, type, spacing, corner radii, and components of VO UI's dark theme (`ui/src/styles.css`), and the same layout of a thing that appears in both, such as a Box slot, a heater, or the print card. A mockup of each screen is drawn at 800×480 and shown at the size of each printer's glass, and nothing is built until the operator has approved it. The approved mockups are the page `ui/dev/vo-screen/`, drawn with VO UI's stylesheet and its components, such as the spool, so the build copies one source of truth.

A screen that needs something VO UI doesn't have yet waits for VO UI to get it in its own change: the start's stages, the fixed target stepping, and the VO screen's brightness and standby settings. The printer's identity is VO UI's. The name is Fluidd's `general.instanceName`, and the accent and icon are `identity.color` and `identity.icon` in the `valve_oil_ui` namespace. The VO screen writes the name and the accent there and only reads the icon, since a touchscreen can't pick an SVG file.

### Performance budget

On every printer, with the service's `Nice=`, CPU quota, and CPU pinning: at most 1% of a core idle and 2% while printing, at most 10 MB resident, a tap shown on the panel within 20 ms, and the first frame within 1 s of starting. The spike meets each with room.

The build with every approved screen met it on 2026-12-07, measured with `rust/crates/vo-screen/bench/measure.sh` running `vo-services screen` from `/tmp` without the service's limits, while the printer was idle. Each run settled on one screen, measured its CPU for 60 seconds, then took 40 scripted taps 1.5 seconds apart between that screen and Home (Home and Files for Home itself). Printing is Home with a print's status stream from `bench/print_relay.py`. Memory is the resident size on the screen, with the peak since starting. A tap is timed from the touch to the last byte written to the panel. Each tap draws two frames, the control pressed and then what it changed, and both are counted, so the median is mostly pressed controls and the 90th percentile and worst are whole screens changing.

| Max 4 | CPU (core) | Memory, peak | First frame | Tap, median, 90th percentile, worst |
|---|---|---|---|---|
| Home | 0.58% | 5.1 MB, 8.3 MB | 56 ms | 3.0 ms, 9.6 ms, 12.8 ms |
| Printing (print stream) | about 0.47% (see below) | 6.4 MB, 8.5 MB | 54 ms | 3.1 ms, 9.9 ms, 10.7 ms |
| Files with pictures | 0.42% | 6.3 MB, 8.1 MB | 52 ms | 2.8 ms, 9.2 ms, 10.8 ms |
| Box | 0.43% | 6.6 MB, 7.4 MB | 54 ms | 2.8 ms, 8.4 ms, 11.9 ms |
| Control | 0.30% | 5.4 MB, 7.5 MB | 49 ms | 2.7 ms, 10.9 ms, 15.2 ms |
| Settings | 0.28% | 5.2 MB, 7.4 MB | 53 ms | 2.9 ms, 9.3 ms, 11.5 ms |
| Standby | 0.33% | 5.9 MB, 7.4 MB | 52 ms | none (a tap wakes it) |

The Printing row first read 0.98%, measured with `bench/print_relay.py` sending four status updates a second. Klipper sends one a second, and the screen then drew two frames for each update. The fix-performance-review-findings change makes each update one frame and measured Printing again on a Smart 5 with the relay at one update a second. It used 0.62% of a core there against 1.28% for this build at four a second, and the Max 4's row is scaled by that ratio. The figures are in that change's design.

On the Plus 5 and Smart 5, whose panels are turned, Home for 60 seconds took 0.65% and 0.75% of a core in 6.9 MB and 6.6 MB (peaks 7.0 MB and 7.1 MB), with the first frame drawn upright 66 ms and 57 ms after starting.

Memory had the least room. The program is shared with the other services, and the kernel maps its file pages around each one run, so the screen counted 5.5 MB of the program's pages, most of them other services' code, and peaked at 10.3 to 10.6 MB. The screen now drops the program's pages after its first frames, after drawing each screen once at start, two seconds after the operator leaves a screen, and in standby (`panel::memory`), so only what it runs comes back. It draws in bands the size of the core's data cache instead of a whole screen, and copies to a turned panel a tile of columns at a time, which halved the Smart 5's idle CPU.

The log has each tap's frame by stage (`tap-stages` in `VO_SCREEN_LOG`). The slow taps are a whole screen changing, and rasterizing sets their time. On the Max 4 their median was 8 to 10 ms, of which rasterizing took 5.4 to 7.3 ms, building the frame 0.7 to 1.8 ms, and the copy to the panel about 1 ms, with finding what changed, handling the touch, and waiting for the frame each under 0.6 ms. They take no major page faults and at most three minor ones, even when every tap comes a second after the program's pages are dropped, which adds about half a millisecond. The worst are the same frames with the core taken by other processes for a few milliseconds, two to four involuntary switches. The program is optimized for size when it's linked, which left plain fills storing a pixel at a time, about 2.8 ns a pixel on the Cortex-A35. Filling spans with NEON stores, eight pixels at once, and drawing boxes and text without allocating took the 90th percentile from 10.8 to 12.6 ms down to 8.4 to 10.9 ms. Runs during an install's copy to the printer, or with SSH sessions polling it, reached 22 to 28 ms.

### One choice, two apps

The operator's choice lives in `~/printer_data/.vo_screen.json` (`{"use": "valve_oil" | "qidi", "changed_at", "source"}`), written whole and flushed. A missing or unreadable file means the VO screen. The install prompt and `--keep-stock-screen` write it, and every installer run reads it.

While Valve Oil is installed both services stay installed and enabled, and each runs a check before it starts that skips the app that isn't chosen. `Conflicts=` is not used, because with it any start of `qidi-client` (Fluidd's service control, a QIDI firmware update, Valve Oil's own restarts) stops the VO screen and then skips `qidi-client`, leaving the screen blank. Every place the package stops or starts the touchscreen goes through one helper that acts on the chosen app: the installer's screen hold, the restart after Moonraker, uninstall, QIDI firmware updates and their boot resume, board flashing, and the boot animation's end.

On systemd 247, `ExecCondition=` exiting 1 to 254 skips a start without failing the unit, but `Restart=always`, which QIDI's unit has, restarts a skipped start every `RestartSec`, forever. Valve Oil's drop-in on `qidi-client.service` sets `Restart=on-failure` with `RestartForceExitStatus=0 SIGHUP SIGINT SIGTERM SIGPIPE`, which restarts the app after every exit `always` restarts on and leaves a skipped start stopped (measured with transient units on a Max 4).

### The switch

The switch is an installer operation that the status service starts, as for Update now. VO UI and the VO screen ask for it. It refuses while a print is running, paused, or starting, while an installer run holds the lock, or while a QIDI firmware update is pending, and reports why as `blocked_by`. It stops the running app, writes the choice, and starts the chosen app. A power cut at any point leaves the old choice or the new one, and the next boot starts whichever is recorded.

### Never blank

The VO screen's unit restarts on failure with a start limit. When the limit is hit, an `OnFailure=` unit records the fallback under `/run` and starts `qidi-client`, whose check allows it while that record exists. The choice stays on the VO screen, VO UI shows the VO screen's last error, and the next boot tries it again. A panel the VO screen can't draw on exits with status 78, which the unit doesn't restart, so QIDI's app takes the screen at once.

### Runs without root

The VO screen runs as `qidi` with the `video` and `input` groups, as `vo-services screen` from the program the installer puts at `/usr/local/lib/valve-oil/vo-services`, which only root can change, and restarts with the other services when the program changes. A udev rule gives the `video` group the backlight's brightness file. The unit sets `Nice=`, a CPU quota, a memory ceiling, and CPU affinity off Klipper's cores.

### Same ownership as VO UI

The VO screen calls the same Moonraker methods, Klipper commands, and status-service actions as VO UI, with the same guards: moves, homing, motors off, and SAVE_CONFIG refused while printing, cancel and cool-down confirmed. It builds heater, fan, and tool controls from what Klipper reports, not from printer models. Updates, uninstall, the switch, and Wi-Fi go through the status service. Print-start stages come from `vo_start_stages`, as on VO UI's print card (`add-print-start-stages`), and runout from `print_stats_manager.sub_status`. The VO screen's own settings (brightness, sleep) are kept in Moonraker's database in VO UI's `valve_oil_ui` namespace.

### USB installs

The USB installer runs from QIDI's Offline Update page. With the VO screen on, an operator switches to QIDI's app or uninstalls Valve Oil first, and the docs say so.

## Risks / Trade-offs

- [A second language in the project] → one program with few dependencies, built by one command in the release pipeline, with its own tests in `scripts/check_changed.py`.
- [The VO screen takes CPU or memory from a print] → the budget above, measured on each printer before release, and the unit's limits.
- [Two programs on the framebuffer] → the start checks allow one app; every package path acts on the chosen app.
- [The VO screen drifts from VO UI] → screens are built from approved mockups in VO UI's look, and a feature reaches the VO screen only after VO UI has it.
- [QIDI firmware updates change `qidi-client.service`] → the drop-in lives in its own directory, and the installer and the hourly update check put it back like the other guarded host patches.

## Open Questions

- Each printer's visible screen size, for touch-target sizes.
