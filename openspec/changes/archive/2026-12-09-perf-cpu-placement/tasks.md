# Tasks

## 1. Interrupts

- [x] 1.1 Read the mainboard's port from the installed `printer.cfg` and its includes, as Klipper does, and pin a `/dev/ttyS<n>` port to CPU 1 in the `qidi-tuning` drop-in and ban it in the `irqbalance` drop-in. Rollback accepts the drop-in made for any port. Verify that every stock config in `installer/stock/` gives `ttyS1` for the Smart 5 and nothing for the Max 4, Plus 5, and Q2, and that an install over the Smart 5's config (with its stale `MCU_ID.cfg`) writes the pin and uninstall removes it (`test_system_optimization_flow.py`).
- [x] 1.2 Add `Environment=IRQBALANCE_BANNED_CPULIST=1-2` to the `irqbalance` drop-in. Verify on the Smart 5 and Plus 5 that irqbalance is 1.9.0 and reads that variable.
- [x] 1.3 Make the wait check every second for 60 tries, then every 30 s, with no limit. Verify by running both drop-ins' commands as systemd runs them, against a fake `/proc` and `/sys` where Klipper opens the ports late, under `sh` and `dash`.

## 2. Priorities

- [x] 2.1 Give `vo-auto-update.service` `Nice=10`, `CPUAffinity=0 3`, `LimitNICE=+0`, and `VO_INSTALL_NICE=0`. The root helper takes nice 0 on every CPU as it starts, and the check does for each of its threads before it installs, starts QIDI's firmware update, or reads and flashes boards. Verify that an enrolled update's child install starts after the check went back to nice 0 on every CPU, that an unenrolled check and an enrolled check during a print change nothing, and that a run without the variable keeps its priority (`test_source_patch_lifecycle_matrix.py`, `test_root_helper.py`).
- [x] 2.2 Run the metadata extractor through `nice -n 5` in the `MetadataStorage` patch, upgrade an earlier release's patched class, and add the newly patched `file_manager.py` hashes to the Moonraker fixes module's file-read fix, which applies only to the files it knows. Verify that the cache exercise sees the prefixed command with QIDI's arguments, and that an earlier release's patched file, with LF and CRLF, becomes the same file a patch of QIDI's source makes (`test_moonraker_metadata_cache.py`).
- [x] 2.3 Prefix `/usr/bin/nice -n 15` to every ffmpeg command Moonraker builds, in the Moonraker fixes module. Verify that a stand-in `ffmpeg` run from a render command line runs 15 steps lower with the same arguments, and that frame captures and the extractor are unchanged (`test_moonraker_fixes.py`).
- [x] 2.4 Add `MALLOC_ARENA_MAX=2` and `MALLOC_TRIM_THRESHOLD_=65536` to Moonraker's priority drop-in.

## 3. Docs

- [x] 3.1 Update `docs/under-the-hood.md` and `docs/fixes.md`, and add the operator line to `CHANGELOG.md` 26.12.06.1.

## 4. Printer tests (operator)

Use the Smart 5 for 4.1 to 4.4 and the Plus 5 or Max 4 for 4.1, 4.2, and 4.5. `KPID=$(systemctl show -p MainPID --value klipper)`, `MPID=$(systemctl show -p MainPID --value moonraker)`.

- [x] 4.1 Install with `scripts/build_copy_dry_run.sh --host <printer-ip> --install` on an idle printer. Pass: the install schedules one reboot and the printer comes back with Klipper ready. (Smart 5, 2026-12-09, a 26.12.06.1 dev build installed at 08:33Z: the install updated the `qidi-tuning` and `irqbalance` drop-ins and scheduled one reboot at 08:39:42Z. The printer booted at 08:40:06Z and Moonraker reported Klipper ready at 08:40:38Z. Later installs of dev, the last 671f9748, found both drop-ins current and scheduled no reboot.)
- [x] 4.2 After the reboot, with Klipper ready:

  ```sh
  grep -E 'ttyS|usb|mmc|dw-mci|eth|wlan|sdio' /proc/interrupts
  for t in /sys/class/tty/ttyS*; do i=$(cat $t/irq); echo "$t irq=$i cpus=$(cat /proc/irq/$i/smp_affinity_list 2>/dev/null)"; done
  for f in /proc/irq/*/smp_affinity_list; do echo "$f $(cat $f)"; done | grep -v -E ' (0-3|0|3|0,3)$'
  ps -o pid,args -C irqbalance
  for u in klipper moonraker qidi-client nginx crowsnest vo-auto-update; do echo "$u $(systemctl show -p Nice -p CPUAffinity -p LimitNICE -p Environment $u.service | tr '\n' ' ')"; done
  tr '\0' '\n' < /proc/$MPID/environ | grep MALLOC
  pgrep -a -P $(systemctl show -p MainPID --value qidi-tuning)
  ```

  Pass: on the Smart 5 `ttyS1` lists CPU 1 and `ttyS4` CPU 2, the USB controllers CPU 3, and every other interrupt listed outside 0-3 is on 0, 3, or 0,3. irqbalance has `--banirq` for `ttyS4`, the USB controllers, and on the Smart 5 `ttyS1`. On the Plus 5 and Max 4 nothing new is pinned. `vo-auto-update` shows `Nice=10 CPUAffinity=0 3`, and Moonraker's environment has both malloc settings. `qidi-tuning` has no `sleep` child.

  Result (2026-12-09, dev 671f9748, after the reboot above): on the Smart 5 `ttyS1` (IRQ 21) is on CPU 1 and `ttyS4` (IRQ 22) on CPU 2, `ehci_hcd:usb2` and `ohci_hcd:usb3` on CPU 3, and the only other interrupts outside 0-3 are the per-CPU `arm-pmu` lines (IRQ 16 and 17, no counts). irqbalance runs with `--banirq=22 --banirq=21 --banirq=33 --banirq=34`. On the Plus 5 `ttyS4` is on CPU 2, there is no `ttyS1`, and irqbalance bans `ttyS4` and the two USB controllers, as before. On both `vo-auto-update` shows `Nice=10 CPUAffinity=0 3`, `LimitNICE=20` (+0) and `VO_INSTALL_NICE=0`, Moonraker's environment has `MALLOC_ARENA_MAX=2` and `MALLOC_TRIM_THRESHOLD_=65536`, and `qidi-tuning` has no main process, so no `sleep` child.
- [x] 4.3 Interrupt counts on Klipper's CPUs, 60 s apart, idle with a camera stream open in Valve Oil UI. Pass: CPU 1 and CPU 2 gain counts only on `ttyS1`/`ttyS4`, the timer, and IPI lines, not on `dw-mci`, `eth0`, or a Wi-Fi line.

  ```sh
  cat /proc/interrupts > /dev/shm/i0; sleep 60; cat /proc/interrupts > /dev/shm/i1
  awk 'FNR==1{next} NR==FNR{a[$1]=$3" "$4; next} {split(a[$1],p," "); if(($3-p[1])+($4-p[2])>0) print $1, "cpu1+", $3-p[1], "cpu2+", $4-p[2], $NF}' /dev/shm/i0 /dev/shm/i1
  ```

  Result (Smart 5, 2026-12-09, dev 671f9748, a 1280x720 camera stream open for the whole minute, 212 MB received): CPU 1 gained 8,944 timer, 3,927 `ttyS1` and 11,193 IPI counts, CPU 2 10,468 timer, 641 `ttyS4` and 22,257 IPI counts, and neither gained any on `dw-mci`, `eth0` or USB. The camera's `ehci_hcd:usb2` counted 15,004 on CPU 3, and the eMMC and Wi-Fi `dw-mci` lines counted on CPUs 0 and 3.

- [x] 4.4 A timelapse render with the VO screen showing. With timelapse on and **Park head** off, so nothing moves, send 200 `TIMELAPSE_TAKE_FRAME` lines from the console on the idle printer, then `curl -X POST localhost:7125/machine/timelapse/render`, and while it renders:

  ```sh
  for i in 1 2 3 4 5; do ps -eo pid,ni,psr,pcpu,args | grep -E '[f]fmpeg|[n]ice -n'; sleep 2; done
  ```

  Pass: ffmpeg shows `NI 10` and `PSR` 0 or 3, the video in `~/printer_data/timelapse` plays, and the VO screen keeps answering taps. Upload a large G-code file from Valve Oil UI and run the same `ps` with `metadata.py`. Pass: the extractor shows `NI 0`, and the file's thumbnail and estimate appear as before.

  Result (Smart 5, 2026-12-09, dev 671f9748, Park head off, nothing moved): 200 `TIMELAPSE_TAKE_FRAME` lines gave a 205-frame render. ffmpeg ran at `NI 10` on `PSR 3` in every sample, with no `nice` process left, and the 1280x720 H.264 video decodes without error. Taps on the VO screen during the render drew their next frame 96 to 167 ms later. A 22.9 MB `.gcode.3mf` uploaded through Moonraker's upload endpoint ran `metadata.py` at `NI 0` on `PSR 3`, and its estimate (10,487 s) and 512x512 thumbnail match the same file's. The test video, picture, frames and upload were removed afterwards.
