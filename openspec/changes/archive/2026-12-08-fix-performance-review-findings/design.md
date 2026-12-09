# Design

## Context

A performance review of the installer, the services, and the VO screen, checked against the source and measured on a Smart 5 and a Plus 5, found the four problems the proposal lists. This change fixes them without changing what any of them does for the operator.

## Decisions

### The GIF compare reads the archive once and refuses symlinks first

The manifest names the archive relative to `installer/` (`system/qidiclient-static-gifs.tar.gz`). The apply, the preimage capture, and the postflight join it to `paths.installer_root`, and `_gifs_match_archive` joined it to the runtime's parent folder, which is the same place. The symlink refusal used the bare relative path, so it looked for `system/` in the bundle root, found nothing, and skipped its loop. Both now go through one resolver, and one parse of the archive gives the member list the refusal walks and the hashes the compare checks. A run that reaches the compare reads the archive twice in all, once to validate its checksum before the run and once here, not three times. A symlinked GIF now stops the run at the compare with `Refusing to write through symlink`, as it already stopped at the preimage capture when its target didn't match.

### No memory ceiling in the units

`MemoryMax=` needs the memory controller, and none of the printers' kernels have it. The Smart 5 lists `cpuset cpu` in `/sys/fs/cgroup/cgroup.controllers` and no `memory` row in `/proc/cgroups`, and the observations record the same for the Plus 5 and the Max 4. systemd accepts the line and enforces nothing, so the lines are removed and the specs say the program holds its memory and measurement checks it. `CPUQuota=` stays, since the `cpu` controller is there.

Removing them changes the unit files, so it was checked first how a changed unit reaches a printer. The units are guarded host patches with a restart service (`qidi_agent.restart_service`, `touchscreen.VO_SCREEN`) and aren't among `REBOOT_RECOMMENDING_OPERATIONS`. An update writes the unit, reloads systemd, and restarts that service, as for any change to these units. The only reboot the installer schedules is for the Rockchip root-sync drop-in. This release rebuilds the program anyway, which restarts every one of these services.

### One frame for each of Klipper's updates

Klipper's status timer runs once a second on QIDI's Klipper and on Valve Oil's (`SUBSCRIPTION_REFRESH_TIME = 1.`), and Moonraker passes each update on as it comes. The screen's chart sample ran on a second of its own, so each second drew one frame for the update and one for the sample, and `Pace`'s half-second hold, meant to merge four updates a second, only kept the two apart.

`pace::Sampler` now takes the sample with a status update that comes within half a second before it is due, and then sets its own clock 1.25 s after that update, past the next update expected. While updates come, each takes the sample and draws once. When they stop, the clock takes it every second as before. When updates first come between the clock's samples, the clock moves once to follow them, which delays that one sample by up to three quarters of a second. The clock moves on a whole second each time it takes a sample with an update, or later when updates come later, so updates faster than a second still give one sample a second. The hold stays, so an update that comes within half a second of a frame, as one after a new subscription can, waits for the rest of that half second.

The toolhead marker on Objects moved at most once a second, which with updates one second apart could skip every other one when an update came a few milliseconds early. It now waits at least half a second between moves, which lets each update through.

### Measuring a service's CPU from its cgroup

`scripts/measure_vo_services.sh` summed `utime` and `stime` of the processes in a unit at the start and end of its window. A command a service starts and reaps inside the window is in neither sample, and a service whose process exits counts negative. `cpu.stat` `usage_usec` in the unit's cgroup counts every process that ran in it, in microseconds, so the script reads that, and keeps the old figure for the processes alive at both ends as `own_%`, with the difference as `helpers_%`. A request through `busctl` or `systemctl` is answered in `dbus.service` and `init.scope`, which also do everything else on the system, so the script shows them over the same window as shared lines and leaves them out of the services' total. Memory stays per process from `/proc`, since there is no memory controller to read it from. On a Smart 5 at idle the two scripts over the same 60 s gave 0.16% for the five services by the old count and 0.20% from the cgroups. `vo-qidi-block`'s commands were 0.05% of a core that the old count missed, and `dbus.service` and `init.scope` used 0.08% and 0.19% over the window.

The Python services the budget compares against were measured the old way and can't be measured again. The new figure counts more than the old one did, so the comparison holds where the new figure is below theirs.

## The Printing figure, measured again

The add-vo-screen design's table gives the Max 4's Printing row as 0.98% of a core, measured with the relay sending four updates a second. The Max 4 isn't used for this change, so Printing was measured again on the Smart 5 (Valve Oil's Klipper, idle, nothing moving or heating), the way the table was. `bench/measure.sh` ran `vo-services screen` from `/tmp` without the service's limits, with the installed VO screen stopped for the run and started after, settled on Home with the relay's print stream, measured CPU over 60 s, and then took 40 scripted taps. Each build and rate ran twice, in turn:

| Smart 5, Printing | CPU (core) | Memory, peak | Tap, median, 90th percentile, worst |
|---|---|---|---|
| Build before this change, relay at 4 updates a second | 1.33%, 1.22% | 6.8 MB, 8.6 MB | 1.4 to 2.5 ms, 13.8 to 14.9 ms, 18.1 to 19.7 ms |
| Build before this change, relay at 1 update a second | 0.73%, 0.73% | 6.7 to 6.9 MB, 8.6 MB | 2.5 to 3.8 ms, 12.9 to 13.3 ms, 16.5 to 16.8 ms |
| This change, relay at 1 update a second | 0.60%, 0.63% | 6.7 to 6.9 MB, 8.6 MB | 1.7 to 1.8 ms, 13.5 ms, 16.7 to 17.3 ms |

A print at Klipper's real rate costs the Smart 5 0.62% of a core with this change, under half the 1.28% the four-a-second stream measured, and well inside the 2% budget. About four fifths of the drop is the rate and one fifth is drawing once a second instead of twice. Scaling the Max 4's 0.98% by the Smart 5's ratio (0.62 / 1.28) gives about 0.47% for the Max 4. A real print also brings console lines and Box changes the relay doesn't send, so the Max 4 figure is an estimate until a Max 4 is measured the same way.
