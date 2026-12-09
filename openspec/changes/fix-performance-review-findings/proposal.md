# Proposal

## Why

A performance review of Valve Oil found four things that are wrong or measured wrong.

- The check that refuses a symlinked touchscreen GIF before comparing it with the bundle's archive never runs. It opens the archive relative to the working directory, and every entry point runs from the bundle root, where the archive's manifest path doesn't resolve. The compare then reads through a symlinked GIF and can accept it as installed.
- `MemoryMax=` on `vo-qidi-agent` (96M), `vo-qidi-block` (32M), and the VO screen (64M) does nothing. The printers' kernels have no memory cgroup controller (`cgroup.controllers` is `cpuset cpu` on a Smart 5, and `openspec/observations/qidi-platform.md` records the same for the Plus 5 and Max 4). The specs promise a memory ceiling the kernel can't enforce.
- The VO screen assumes Klipper sends its status four times a second. Both Klippers send it once a second (`SUBSCRIPTION_REFRESH_TIME = 1.`). The half-second hold meant for merging four updates only split each update and the once-a-second chart sample into two frames, and the bench's print stream sent four updates a second, so the design's "Printing" figure overstates a real print.
- `scripts/measure_vo_services.sh` counts only the processes alive at both ends of its window, so commands a service starts and reaps (busctl, systemctl, ip, Python helpers) are missed, and a service whose process exits in the window counts negative.

## What Changes

- The GIF compare resolves the archive as the apply does, refuses a symlink at any archive member under the destination, and reads the archive once for both the refusal and the compare.
- The units drop `MemoryMax=`. The specs say the program holds its own memory and measurement checks it. A changed unit restarts its service on update, as any unit change does, and needs no reboot.
- The VO screen takes the chart sample with the status update that comes near its time, so each update makes one frame. The hold stays for updates that come sooner than half a second, such as one a new subscription brings. The toolhead marker on Objects follows each once-a-second report. The bench relay sends one update a second, and the bench stops whichever touchscreen app runs, the installed VO screen or QIDI's.
- The measuring script reads each service's CPU from its unit's cgroup (`cpu.stat`), keeps the per-process figure beside it with the difference as a helpers column, shows `dbus.service` and `init.scope` over the same window, and keeps memory per process from `/proc`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: the services' units have no memory ceiling, and the resource budget is measured with CPU from each unit's cgroup and memory from `/proc`.
- `valve-oil-screen`: "The VO screen yields to printing" holds memory to the budget by the program and measurement instead of a unit limit.

## Impact

- `installer/runtime/system_optimizations.py` and a host test in `installer/tests/host/test_system_optimization_flow.py`.
- `installer/runtime/qidi_agent.py`, `installer/runtime/vo_screen_service.py`, and their unit tests.
- `rust/crates/vo-screen/` (`src/app.rs`, `src/app/pace.rs`, `src/app/print_flow.rs`, `src/cli.rs`, `bench/`, `README.md`) and the committed `installer/system/vo_services/vo-services`.
- `scripts/measure_vo_services.sh`.
- No operator-facing change beyond the VO screen, which is new in this release.
