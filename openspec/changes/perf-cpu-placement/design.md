# Design

## The interrupt layout found

Read on the idle Smart 5 and Plus 5 before this change (`/proc/interrupts`, `/proc/irq/*/smp_affinity_list`):

| Interrupt | Smart 5 | Plus 5 |
|---|---|---|
| `ttyS4` (toolhead), pinned | CPU 2, 1.45 M | CPU 2, 4.0 M |
| `ttyS1` (mainboard) | CPU 0, 7.05 M, unpinned | no `ttyS1` |
| `ehci_hcd:usb2`, pinned | CPU 3, 27 M | CPU 3, 79.5 M |
| `dw-mci` (first) | CPU 3, 23.3 M | CPU 0, 320 M |
| `dw-mci` (second) | CPU 2, 1.9 M | CPU 2, 9.8 M |
| `ff070000.i2c` | CPU 1 | |

The Max 4 and Plus 5 name their mainboard in `MCU_ID.cfg`, included from `printer.cfg`, as a USB device. The Smart 5 names `/dev/ttyS1` in `printer.cfg` and has a `MCU_ID.cfg` naming a USB device that `printer.cfg` doesn't include. irqbalance is 1.9.0 on both, which reads `IRQBALANCE_BANNED_CPULIST` and ignores the older `IRQBALANCE_BANNED_CPUS`.

## Decisions

**The port is read at install, from the files Klipper reads.** The installer follows `printer.cfg`'s `[include]` lines with Klipper's rules (glob, sorted, relative to the including file, later options win) and takes the `[mcu]` section's `serial:`. Only `/dev/ttyS<n>` counts. Reading `MCU_ID.cfg` on its own would take the Smart 5's stale USB entry. Reading at boot in the unit's shell would need the include rules in `sh`. A fixed `ttyS1` would make the Max 4 and Plus 5 wait all boot for a port nobody opens and ban an unused interrupt. The drop-in then names the port, so its content depends on the printer, and rollback accepts the drop-in made for any port (`PATCH_VARIANTS`).

**The mainboard's interrupt goes to CPU 1.** The toolhead's is on CPU 2, as QIDI placed it. With irqbalance kept off CPUs 1 and 2, CPU 1 has no other device interrupt, so nothing delays the mainboard's handler there. A hard interrupt preempts whatever runs on its CPU at any nice value, so Klipper's own threads pay the handler's time either way.

**irqbalance bans CPUs 1 and 2 with its environment.** The banned interrupts keep their masks. CPUs 0 and 3 take the eMMC, Wi-Fi, and Ethernet interrupts. Moonraker runs there, so its delivery time is part of the printer test. `default_smp_affinity` stays `f`, since on this GIC a new interrupt with mask `f` is delivered to CPU 0 anyway.

**The wait backs off, with no limit on tries.** A limit would leave the interrupt unpinned until the next boot when Klipper first opens the port late, as after a config error fixed by hand. One check a second for 60 tries, then one every 30 s, costs one `sleep` every 30 s on such a boot.

**The update check's priority comes back for what it starts.** The unit sets `Nice=10` and `CPUAffinity=0 3`. bootstrap forks the root helper as root and then switches to `qidi`, which can't lower its own nice value. So:

- The unit sets `Environment=VO_INSTALL_NICE=0`. The root helper, as it starts, takes nice 0 on every CPU. Every command it runs, the child install among them, starts as before.
- The unit sets `LimitNICE=+0`, which lets the `qidi` process go back to nice 0 and no lower. The check does so for each of its threads once it is about to act: after the enrollment, window, and printer checks pass, before it installs, starts QIDI's firmware update, or reads and flashes boards (the THR tool runs as its child). A check that only looks, or finds the printer printing, stays at nice 10 on CPUs 0 and 3.
- Valve Oil UI's Check now runs the same program at nice 19 without the variable, so it keeps nice 19.

`IOSchedulingClass=idle` isn't set. The eMMC uses `mq-deadline`, which ignores I/O priority classes.

**Moonraker's children.** The metadata extractor is on the path from an upload to a print start, so it runs at nice 0 (`nice -n 5` under Moonraker's -5), which still gives Moonraker three quarters of a contended CPU. It is changed in the existing guarded `MetadataStorage` patch, which now also upgrades the class an earlier release patched. A render runs for minutes after the print, so ffmpeg runs at nice 10 like Valve Oil's services. The Moonraker fixes module wraps `ShellCommandFactory.build_shell_command` and prefixes `/usr/bin/nice -n 15` to a command whose program is `ffmpeg`. This leaves `moonraker.conf` alone, keeps an operator's `ffmpeg_binary_path`, and covers the preview-image ffmpeg too. Frame captures (`wget`) keep Moonraker's priority, so frames are taken when the layer changes. `nice` execs the program, so the process Moonraker waits on, signals, and reads is ffmpeg itself. Both children keep CPUs 0 and 3.

**Moonraker's malloc settings, not Klipper's.** `MALLOC_ARENA_MAX=2` and `MALLOC_TRIM_THRESHOLD_=65536` go in Moonraker's `vo-priority.conf`, as in the add-ons' units. Klipper keeps glibc's defaults. Fewer arenas would make its reactor and serial threads contend for malloc locks, and eager trimming adds page faults to the reactor.

**One reboot.** Every drop-in here is on the reboot list (`REBOOT_RECOMMENDING_OPERATIONS`), except the update check's unit and the Moonraker fixes module, which need none. An install reboots once for all of them.
