# Tasks

## 1. Interrupts

- [x] 1.1 Read the mainboard's port from the installed `printer.cfg` and its includes, as Klipper does, and pin a `/dev/ttyS<n>` port to CPU 1 in the `qidi-tuning` drop-in and ban it in the `irqbalance` drop-in. Rollback accepts the drop-in made for any port. Verify that every stock config in `installer/stock/` gives `ttyS1` for the Smart 5 and nothing for the Max 4, Plus 5, and Q2, and that an install over the Smart 5's config (with its stale `MCU_ID.cfg`) writes the pin and uninstall removes it (`test_system_optimization_flow.py`).
- [x] 1.2 Add `Environment=IRQBALANCE_BANNED_CPULIST=1-2` to the `irqbalance` drop-in. Verify on the Smart 5 and Plus 5 that irqbalance is 1.9.0 and reads that variable.
- [x] 1.3 Make the wait check every second for 60 tries, then every 30 s, with no limit. Verify by running both drop-ins' commands as systemd runs them, against a fake `/proc` and `/sys` where Klipper opens the ports late, under `sh` on the host and under `dash` on the Smart 5.

## 2. Priorities

- [x] 2.1 Give `vo-auto-update.service` `Nice=10`, `CPUAffinity=0 3`, `LimitNICE=+0`, and `VO_INSTALL_NICE=0`. The root helper takes nice 0 on every CPU as it starts, and the check does for each of its threads before it installs, starts QIDI's firmware update, or reads and flashes boards. Verify that an enrolled update's child install starts after the check went back to nice 0 on every CPU, that an unenrolled check and an enrolled check during a print change nothing, and that a run without the variable keeps its priority (`test_source_patch_lifecycle_matrix.py`, `test_root_helper.py`).
- [x] 2.2 Run the metadata extractor through `nice -n 5` in the `MetadataStorage` patch, upgrade an earlier release's patched class, and add the newly patched `file_manager.py` hashes to the Moonraker fixes module's file-read fix, which applies only to the files it knows. Verify that the cache exercise sees the prefixed command with QIDI's arguments, and that an earlier release's patched file, with LF and CRLF, becomes the same file a patch of QIDI's source makes (`test_moonraker_metadata_cache.py`).
- [x] 2.3 Prefix `/usr/bin/nice -n 15` to every ffmpeg command Moonraker builds, in the Moonraker fixes module. Verify that a stand-in `ffmpeg` run from a render command line runs 15 steps lower with the same arguments, and that frame captures and the extractor are unchanged (`test_moonraker_fixes.py`).
- [x] 2.4 Add `MALLOC_ARENA_MAX=2` and `MALLOC_TRIM_THRESHOLD_=65536` to Moonraker's priority drop-in.

## 3. Docs

- [x] 3.1 Update `docs/under-the-hood.md` and `docs/fixes.md`, and add the operator line to `CHANGELOG.md` 26.12.06.1.

## 4. Printer tests (operator)

Use the Smart 5 for 4.1 to 4.4 and the Plus 5 or Max 4 for 4.1, 4.2, and 4.5. `KPID=$(systemctl show -p MainPID --value klipper)`, `MPID=$(systemctl show -p MainPID --value moonraker)`.

- [ ] 4.1 Install with `scripts/build_copy_dry_run.sh --host <printer-ip> --install` on an idle printer. Pass: the install schedules one reboot and the printer comes back with Klipper ready.
- [ ] 4.2 After the reboot, with Klipper ready:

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
- [ ] 4.3 Interrupt counts on Klipper's CPUs, 60 s apart, idle with a camera stream open in Valve Oil UI. Pass: CPU 1 and CPU 2 gain counts only on `ttyS1`/`ttyS4`, the timer, and IPI lines, not on `dw-mci`, `eth0`, or a Wi-Fi line.

  ```sh
  cat /proc/interrupts > /dev/shm/i0; sleep 60; cat /proc/interrupts > /dev/shm/i1
  awk 'FNR==1{next} NR==FNR{a[$1]=$3" "$4; next} {split(a[$1],p," "); if(($3-p[1])+($4-p[2])>0) print $1, "cpu1+", $3-p[1], "cpu2+", $4-p[2], $NF}' /dev/shm/i0 /dev/shm/i1
  ```

- [ ] 4.4 A timelapse render with the VO screen showing. With timelapse on and **Park head** off, so nothing moves, send 200 `TIMELAPSE_TAKE_FRAME` lines from the console on the idle printer, then `curl -X POST localhost:7125/machine/timelapse/render`, and while it renders:

  ```sh
  for i in 1 2 3 4 5; do ps -eo pid,ni,psr,pcpu,args | grep -E '[f]fmpeg|[n]ice -n'; sleep 2; done
  ```

  Pass: ffmpeg shows `NI 10` and `PSR` 0 or 3, the video in `~/printer_data/timelapse` plays, and the VO screen keeps answering taps. Upload a large G-code file from Valve Oil UI and run the same `ps` with `metadata.py`. Pass: the extractor shows `NI 0`, and the file's thumbnail and estimate appear as before.
- [ ] 4.5 An enrolled update during the operator's next ordinary print and after it. During the print, at the top of the hour, sample `ps -L -o psr=,ni= -p $(pgrep -f 'bootstrap.py auto-update')` each second. Pass: only `PSR` 0 or 3 and `NI` 10. When a release installs on the idle printer afterwards, `ps -o ni,psr,args` on the child `install.sh` and any board tool shows `NI 0`, and the install finishes as before.
