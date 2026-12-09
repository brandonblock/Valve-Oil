# Design

## Context

The performance review's VO screen findings (`vo-screen-1` to `-11` and its small items) were checked against the source and their costs counted on a host build. This change takes every one that keeps what the screen does, and the two the operator decided: moving screensavers stay at one frame a second, and Settings stops asking for Valve Oil's status while nobody looks.

Left out: narrowing the subscription while the screen sleeps (`vo-screen-5`). The wake frame would show readings as old as the sleep for up to a second, and QIDI's Moonraker keeps Klipper polling the wider set until the narrowing subscribe is sent twice. The review counts that a behaviour change. The pace of status frames (`vo-screen-9`) is the performance fixes change's.

## Decisions

### Settings' screensaver pictures

The pictures are the screensavers themselves, drawn at 800x480 and scaled down, and most of their cost was two float box filters over 384,000 pixels each. They're now made in the loop's later passes, one a pass, and a pass that takes a touch makes none, so a tap's frame waits for none of them and the page shows its pictures a frame or a few later, as it already did after new data. Settings → Screen makes only the chosen screensaver's row picture. The page of them makes every offered one's card and row, the chosen one first, so the row is ready when the page closes.

Each picture shows its screensaver as it looked when Settings opened, as the pictures made on opening did before, and keeps a hash of its recorded frame. A check records each wanted screensaver (cheap) and draws only those whose hash changed, so the history answers and each Gallery picture that arrives remake only what they changed instead of all seven. Before, they were remade at the moment the data came, which for a moving screensaver differed only by a frame of its movement at a quarter of the size. The pictures go when Settings is left, as Files drops its listing.

`Image::shrunk` scales straight from the drawing with integer sums over the same source spans `Image::resized` works out, so it gives the same pixels without copying the drawing into a picture first. The sums of at most 225 bytes are exact in `f32`, and no average of them is within an `f32` rounding of a half without being one, so rounding half up in integers matches `round()` of the float quotient. A unit test checks the two agree.

### Spools

Each spool's flange, wound filament, rings, hub disc, and the accent ring of the slot feeding the toolhead are the same from frame to frame, and only the three hub holes turn. `Step::ShelfSpool` draws them once into a picture with the box's corner at the origin and keeps it by what it looks like, not where it is. A circle's coverage is worked out from `px + 0.5 - cx`, which is exact in `f32` for whole-pixel centres, so the picture is the same pixels wherever the minute's drift puts the spool. The spool sits on the screensaver's opaque black and nothing else, so the picture is copied, not blended, and the frame's pixels match drawing the circles. The holes and the hub's centre are drawn over it each frame as before. The pictures, about 50 kB each, are dropped when the screen wakes.

### The Gallery

It held every recent print's picture, about 0.44 MB each, from the first sleep until the service stopped. It now holds the print showing and the next while the Gallery shows, which gives the next 20 seconds to be read before its turn, and the print Settings' Gallery picture shows while Settings shows it. Pictures are dropped when the screen wakes, and one read for a screen that has since woken isn't kept. The current print is read first, where all twelve were read in the history's order before.

A timelapse frame is decoded by libjpeg-turbo at the smallest of its scales that keeps at least two source pixels for each pixel drawn, straight into the canvas's byte order, so a 1080p or 720p frame decodes to 960x540, about 2 MB, where it took 17 MB and 7.4 MB through a full-size decode and a copy. That is the one drawing whose pixels change. The photo is the same size and place, averaged from the scaled decode instead of the full one. On the Smart 5's own 1280x720 timelapse pictures the two differ by a PSNR of 40.6 and 41.2 dB, and side by side they can't be told apart. On screenshots of the VO screen saved as 720p and 1080p JPEGs, the worst case for sharp edges, it is 36.7 to 42.2 dB. On the host the scaled decode took 3.7 ms against 4.3 ms for 720p and 2.8 ms against 6.1 ms for 1080p.

### Home's thumbnails and metadata, and refused metadata

Home and the print's screens read the thumbnail and metadata of the job's file and the last print's only, so those two are kept and any other goes when a picture or metadata arrives, the last print changes, or the job's file changes. A file printed again is decoded again, once a print.

Metadata Moonraker refuses is asked for again after a minute, or at once when `notify_filelist_changed` names the file, the job's file changes, or Moonraker reconnects, instead of with every status update.

### Moving screensavers at one frame a second

The printers showed Logo, Rain, and Spools once a second, since only the one-second sample moves the screen's time, while the loop woke 10, 6, and 2 times a second to draw nothing. The wakeups go and the frames stay as they were. The spec's scenario says once a second.

### Settings and the status service

Settings → Screen, Updates, and About ask the status service every 10 seconds while they show. Standby never comes during a print, so Settings left open asked all print long, each ask costing the status service, Moonraker, and Klipper about 80 to 190 ms of CPU. The screen now stops asking for Settings once it has gone its sleep time without a touch, asleep or lit by a print, and asks at the next touch. With sleep set to Never it asks as before. Asking while Klipper is stopped or an update or uninstall runs is unchanged.

### Smaller costs

- Status updates and subscription answers are moved into the printer's state instead of copied field by field (`vo_moonraker::status::merge_fields_owned`, beside `merge_fields`, which vo-qidi-agent keeps).
- Moonraker's thread drops the notifications the app doesn't act on, such as the system load Moonraker sends every connection each second, instead of waking the loop with them.
- `gcode_move`, `virtual_sdcard`, and `display_status` are subscribed by the fields the screens read, so the positions and file position that change with every move aren't sent, parsed, and copied.
- The printer's identity and the screen's settings, asked every minute, draw a frame only when they changed, and the icon, up to 64 kB, is compared in place instead of copied each frame.
- The text caches keep two generations of 1,500 lines and 3,000 glyphs. A hit in the older moves to the newer, and a full newer one turns, so a print's passing numbers go a generation at a time and the lines on screen are never all reshaped at once, as clearing 6,000 entries whole did. Every fixture's screen after the warm-up uses about 950 lines and 2,500 glyphs.
- The damage tallies, the coverage buffer circles and lines are worked out in (kept up to 64 kB), and the turned panel's copy lines are kept between frames.
- The start-up warm-up draws each screen once, and the dialogs and a pressed rail item once over Home, where it drew each screen six times.
- The Spools screensaver reads the Box count without working out the whole Box, and the bench log writes each line in one piece.

## What the review's step 0 found

The review asked why the printers measured more idle CPU than the host model gave before sizing the smaller items. On the Smart 5 the installed VO screen, asleep on Rain, used 0.22% of a core on its main thread and 0.12% on Moonraker's thread over 60 s. A client subscribed as the screen counted two messages a second from Moonraker, a 138-byte status update and a 2,293-byte `notify_proc_stat_update` that the screen parsed, sent to its loop, and dropped. `strace` counted 2 `recvfrom`, 6 `futex`, and one `mmap` and `munmap` pair a second. So the load report is most of what the reader thread parses and one of the loop's two wakeups a second when nothing changes, which is why it no longer reaches the loop, and a buffer is mapped and unmapped each frame, which the kept tallies and buffers address. `perf` isn't installed on the printers, so instructions weren't counted.

## Measurements

On an idle Smart 5 (Valve Oil's Klipper, one Box, a 1280x720 camera, nothing moving or heating), with `bench/measure.sh`, the build before this change (dev at the time) and after, each from `/tmp`, with the installed VO screen stopped and started again after. Each figure is one 60 s window, at 10 ms of CPU a tick, so 0.02% is one tick. The bench writes the log the production service doesn't, which the before build wrote in pieces.

| Smart 5 | Before | After |
|---|---|---|
| Home, CPU | 0.42% | 0.32% |
| Taps onto Settings (21 each), median and worst | 344 ms, 368 ms | 10.9 ms, 19.3 ms |
| The same with Gallery chosen | 350 ms, 400 ms | 13.6 ms, 24.7 ms |
| Settings with Gallery chosen, resident and peak | 11.0 MB, 17.1 MB | 7.5 MB, 11.6 MB |
| Standby, Clock / Off | 0.25% / 0.20% | 0.22% / 0.18% |
| Standby, Logo | 0.57% | 0.33% |
| Standby, Spools (one Box) | 0.30% | 0.18% |
| Standby, Gallery / Stats / Rain (by a one-minute sleep time) | 0.33% / 0.37% / 0.37% | 0.30% / 0.30% / 0.27% |
| Start-up warm-up | 718 ms | 347 ms |

Logo drew 124 and 126 frames over the same run, so it shows the same once-a-second movement without the wakeups. The taps onto Settings no longer wait for the screensaver pictures. The worst one with Gallery chosen, 24.7 ms, came while the picture for its row decoded on the other thread, and the bench runs without the service's CPU placement. With the Gallery shown asleep the screen holds two pictures, about 0.9 MB, where it held up to twelve, 5.2 MB on the Max 4 and Smart 5 and 7 MB on the Plus 5, and decoding one peaks at about 2 MB instead of 17 MB for a 1080p frame (counted on the host).
