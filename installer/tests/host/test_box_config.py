from __future__ import annotations

import fcntl
import fnmatch
import json
import struct
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import box_config
from installer.tests.helpers import REPO_ROOT, _JsonResponse, moonraker_http, temp_path

MONITOR = box_config.monitor()


class Printer:
    """printer_data and /dev/serial/by-id, with a clock the monitor's waits advance and events at given times."""

    def __init__(self, box_cfg: str):
        root = temp_path("box-monitor-")
        self.data = root / "printer_data"
        (self.data / "config").mkdir(parents=True)
        self.box_cfg = self.data / "config/box.cfg"
        self.box_cfg.write_text(box_cfg, encoding="utf-8")
        self.by_id = root / "by-id"
        self.by_id.mkdir()
        # QIDI's firmware manifest names the printer; a Max 4 unless a test says otherwise.
        self.manifest = root / "firmware_manifest.json"
        self.name_printer("QD_MAX4_SOC_01.01.07.02_20261123_Release_NA")
        (self.by_id / "usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00").write_text("")
        self.now, self.events, self.restarts, self.busy = 0.0, [], 0, None
        self.print_started = False  # a print that started after the monitor's idle check

    def name_printer(self, soc_file: str | None) -> None:
        if soc_file is None:
            self.manifest.unlink(missing_ok=True)
        else:
            self.manifest.write_text(json.dumps({"SOC": {"version": "1", "file": soc_file}}), encoding="utf-8")

    def install_state(self, firmware: str) -> None:
        # The installer writes the same JSON to the record and its copy.
        for name in ("vo_state.json", "vo_state.yaml"):
            (self.data / "config" / name).write_text(json.dumps({"schema_version": 1, "runtime": {"firmware": firmware}}))

    def box(self, serial: str) -> str:
        return str(self.by_id / f"usb-Klipper_QIDI_BOX_V2_1.2.1_{serial}-if00")

    def plug(self, *serials: str) -> None:
        for serial in serials:
            Path(self.box(serial)).write_text("")

    def unplug(self, *serials: str) -> None:
        for serial in serials:
            Path(self.box(serial)).unlink()

    def at(self, seconds: float, action) -> None:
        self.events.append((self.now + seconds, action))

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for event in [event for event in self.events if event[0] <= self.now]:
            self.events.remove(event)
            event[1]()

    def run(self):
        def restart():
            if self.print_started:
                raise MONITOR.PrintRunning("a print is running or paused")
            self.restarts += 1

        return MONITOR.run(str(self.data), boxes_now=lambda: MONITOR.connected(str(self.by_id)),
                           busy=lambda: self.busy, restart=restart,
                           clock=lambda: self.now, sleep=self.sleep, say=lambda message: None,
                           by_id=str(self.by_id), manifest=str(self.manifest))

    def record(self) -> dict:
        return json.loads((self.data / MONITOR.RECORD).read_text())["boxes"]

    def waiting(self) -> dict | None:
        path = self.data / MONITOR.STATE
        return json.loads(path.read_text()).get("waiting") if path.exists() else None

    def left_out(self) -> list | None:
        path = self.data / MONITOR.STATE
        return json.loads(path.read_text()).get("left_out") if path.exists() else None

    def named(self, product: str, serial: str) -> str:
        return str(self.by_id / f"usb-Klipper_{product}_{serial}-if00")


class BoxConfigTests(unittest.TestCase):
    def test_monitor_and_driver_updates_wait_for_all_active_or_unknown_print_states(self):
        from installer.runtime import closed_loop_firmware

        cases = (("printing", False, "printing"), ("paused", False, "printing"),
                 ("extracting", False, "printing"), ("standby", True, "printing"),
                 ("standby", None, "printer_state_unknown"),
                 ("standby", False, None), ("complete", False, None))
        for state, active, expected in cases:
            with self.subTest(state=state, active=active):
                status = {"print_stats": {"state": state}, "virtual_sdcard": {"is_active": active},
                          "heaters": {"available_heaters": []}, "idle_timeout": {"state": "Idle"}}
                def get(url):
                    if url.endswith("/server/info"):
                        return {"klippy_state": "ready"}
                    self.assertIn("virtual_sdcard", url)
                    return {"status": status}

                with mock.patch.object(MONITOR, "_get", side_effect=get):
                    reason = MONITOR.printer_busy()
                self.assertEqual(reason, {"printing": "a print is running",
                                          "printer_state_unknown": "the print state is unknown", None: None}[expected])
                api = closed_loop_firmware.KlipperAPI(Path("unused-test-socket"))
                with mock.patch.object(api, "state", return_value="ready"), \
                        mock.patch.object(api, "query", side_effect=lambda *names: {
                            name: status[name] for name in names if name in status}):
                    self.assertEqual(closed_loop_firmware.idle_blocker(api), expected)


    def test_box_cfg_follows_the_boxes_in_qidis_layout_and_each_box_keeps_its_number(self):
        # QIDI's touchscreen app's box.cfg for two Boxes, with their serials redacted, is exactly what Valve Oil writes.
        qidi = (REPO_ROOT / "config/box.cfg").read_text(encoding="utf-8")
        redacted = qidi.split("serial: ")[1].split("\n")[0]
        self.assertEqual(MONITOR.generate([redacted, redacted]), qidi)
        self.assertEqual(MONITOR.generate([]), "# No Box Config\n")

        # An existing printer: the Boxes keep the numbers box.cfg gives them, against the order of their names, and
        # nothing is written or restarted.
        printer = Printer("")
        printer.plug("AAA", "BBB")
        printer.box_cfg.write_text(MONITOR.generate([printer.box("BBB"), printer.box("AAA")]), encoding="utf-8")
        before = printer.box_cfg.read_text()
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (before, 0))
        self.assertEqual(printer.record(), {printer.box("BBB"): 1, printer.box("AAA"): 2})
        self.assertEqual(oct((printer.data / MONITOR.RECORD).stat().st_mode & 0o777), "0o600")

        # A Box board reset drops both Boxes off USB for a few seconds: the list returns to what box.cfg holds.
        printer.unplug("AAA", "BBB")
        printer.at(1.0, lambda: printer.plug("BBB"))
        printer.at(4.0, lambda: printer.plug("AAA"))
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (before, 0))

        # Box 1 is disconnected: box.cfg lists Box 2 alone, without a gap, and Klipper restarts once.
        printer.unplug("BBB")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        self.assertEqual(printer.restarts, 1)
        self.assertEqual((printer.data / MONITOR.PREVIOUS).read_text(), before)

        # It comes back, on whatever port: both Boxes have their numbers and slots again.
        printer.plug("BBB")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), before)

        # A new Box takes the lowest number no connected Box has: Box 1's while Box 1 is away.
        printer.unplug("BBB")
        printer.plug("CCC")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("CCC"), printer.box("AAA")]))
        self.assertEqual(printer.record(), {printer.box("CCC"): 1, printer.box("AAA"): 2})

        # Every Box gone.
        printer.unplug("AAA", "CCC")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 4))

    def test_a_box_whose_firmware_klipper_cant_use_is_left_out_and_named(self):
        # Issue #836: a second Box on firmware older than QIDI's 02.03.01.21 lacks the auto-feed commands QIDI's
        # box_autofeed configures on every Box in the other printers' layout, so with it in box.cfg Klipper stopped at
        # its start and the printer couldn't print with the first Box either.
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        maker = printer.named("QIDI_BOX_V1_1.1.1", "NEW")
        Path(maker).write_text("")
        self.assertEqual(printer.run(), "box.cfg now lists 1 Box; Klipper restarted; Box 2 is left out")
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (MONITOR.generate([printer.box("AAA")]), 1))
        # Klipper's printer warnings name it by its number and USB product, never its serial number.
        self.assertEqual(printer.left_out(), [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}])
        self.assertNotIn("NEW", (printer.data / MONITOR.STATE).read_text())
        # Every firmware but QIDI's 02.03.01.21 and Valve Oil's builds is left out in that layout: QIDI's Q2 image
        # 02.03.01.13, older images named by their version, and any product no release knows yet.
        for product in ("QIDI_BOX_V2_1.1.3", "02.03.00.11", "QIDI_BOX_V3_1.0.0"):
            self.assertFalse(MONITOR.klipper_can_use(printer.named(product, "X")), product)
        self.assertTrue(MONITOR.klipper_can_use(printer.box("X")))
        # The Q2's layout configures no auto-feed, so its QIDI image 02.03.01.13 is listed there.
        self.assertTrue(MONITOR.klipper_can_use(printer.named("QIDI_BOX_V2_1.1.3", "X"), MONITOR.Q2_EXTRAS_TEMPLATE))
        self.assertFalse(MONITOR.klipper_can_use(printer.named("02.03.00.11", "X"), MONITOR.Q2_EXTRAS_TEMPLATE))

        # The monitor runs again, as at boot. Nothing changes, and the Box is still named.
        self.assertEqual(printer.run(), "box.cfg already lists the Boxes; Box 2 is left out")
        self.assertEqual((printer.restarts, printer.left_out()), (1, [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}]))
        # box-firmware.sh and the installer find it as the monitor numbers it, and the firmware update's box.cfg
        # leaves it out too.
        paths = type("Paths", (), {"printer_data_root": printer.data, "firmware_manifest_path": printer.manifest})()
        self.assertEqual(box_config.left_out(paths, [1], by_id=str(printer.by_id)), [(2, maker)])
        self.assertEqual(box_config.write_for_connected(paths, by_id=str(printer.by_id)), 1)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))

        # Flashed to firmware Klipper can use, it comes back under a new name with its serial number and number, and
        # Klipper restarts with both Boxes.
        Path(maker).unlink()
        printer.plug("NEW")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA"), printer.box("NEW")]))
        self.assertEqual((printer.restarts, printer.left_out()), (2, None))
        self.assertEqual(box_config.left_out(paths, [1, 2], by_id=str(printer.by_id)), [])

        # A Box left out while a print runs changes neither box.cfg nor Klipper, and is named at once.
        printer.unplug("NEW")
        printer.busy = "a print is running"
        printer.box_cfg.write_text(MONITOR.generate([printer.box("AAA")]), encoding="utf-8")
        Path(maker).write_text("")
        printer.run()
        self.assertEqual((printer.restarts, printer.waiting()), (2, None))
        self.assertEqual(printer.left_out(), [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}])
        # Unplugged, it is no longer named, and nothing restarts.
        Path(maker).unlink()
        printer.run()
        self.assertEqual((printer.restarts, printer.left_out()), (2, None))
        self.assertFalse((printer.data / MONITOR.STATE).exists())

        # The reporter's printer. A box.cfg written before this release lists the Box, and Klipper stopped on it, so
        # Moonraker reports no print. The monitor writes box.cfg without it and restarts Klipper.
        printer.busy = None
        Path(maker).write_text("")
        printer.box_cfg.write_text(MONITOR.generate([printer.box("AAA"), maker]), encoding="utf-8")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (MONITOR.generate([printer.box("AAA")]), 3))
        # A print running meanwhile holds the change, and the warning names both the change and the Box.
        printer.box_cfg.write_text(MONITOR.generate([printer.box("AAA"), maker]), encoding="utf-8")
        printer.busy = "a print is running"

        def print_ends():
            self.assertEqual(printer.waiting(), {"reason": "a print is running", "boxes": 2})
            self.assertEqual(printer.left_out(), [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}])
            printer.busy = None

        printer.at(600, print_ends)
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (MONITOR.generate([printer.box("AAA")]), 4))
        self.assertEqual((printer.waiting(), printer.left_out()), (None, [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}]))

        # A box.cfg in another layout is the operator's, so nothing is left out of it, and nothing is named.
        edited = MONITOR.generate([printer.box("AAA")]) + "[include my_box.cfg]\n"
        printer.box_cfg.write_text(edited, encoding="utf-8")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.left_out()), (edited, None))
        self.assertEqual(box_config.left_out(paths, [1], by_id=str(printer.by_id)), [])

    def test_mcu_id_and_save_config_backups_are_kept_as_qidis_app_kept_them(self):
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        mainboard = printer.by_id / "usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00"
        mcu_id = printer.data / "config/MCU_ID.cfg"
        mcu_id.write_text("[mcu]\nserial: /dev/serial/by-id/usb-Klipper_QIDI_MAIN_V2_1.0.11_M41N-if00\n"
                          "restart_method: command\n")
        backup = printer.data / "config/printer-20261120_054123.cfg"
        kept = [printer.data / "config/printer.cfg", printer.data / "config/my-printer-20261120.cfg"]
        for path in (backup, *kept):
            path.write_text("[printer]\n")

        # The app's exact file for the mainboard connected, and the backups go. Klipper restarts once, for the Box's
        # box.cfg, and not for MCU_ID.cfg, as the app didn't.
        printer.run()
        self.assertEqual(mcu_id.read_text(), f"[mcu]\nserial: {mainboard}\nrestart_method: command\n")
        self.assertFalse(backup.exists())
        self.assertTrue(all(path.exists() for path in kept))
        self.assertEqual(printer.restarts, 1)

        # Without a mainboard on USB, as on a Smart 5 whose mainboard is on a UART, nothing is touched.
        mainboard.unlink()
        backup.write_text("[printer]\n")
        printer.run()
        self.assertIn("1.0.12", mcu_id.read_text())
        self.assertTrue(backup.exists())

    def test_a_box_change_waits_for_an_idle_printer_and_for_board_work(self):
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        lock = (printer.data / MONITOR.INSTALLER_LOCK).open("a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        printer.busy = "a print is running"

        def install_ends():
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

        def print_ends():
            # Meanwhile nothing changed, and a printer warning said why.
            self.assertEqual(printer.box_cfg.read_text(), "# No Box Config\n")
            self.assertEqual(printer.waiting(), {"reason": "a print is running", "boxes": 1})
            printer.busy = None

        printer.at(60, install_ends)
        printer.at(600, print_ends)
        printer.run()
        self.assertGreaterEqual(printer.now, 600)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        self.assertEqual(printer.restarts, 1)
        self.assertIsNone(printer.waiting())

        # A firmware update or a board waiting for its rescue owns the boards until it ends.
        printer.unplug("AAA")
        rescue = printer.data / ".vo_box_firmware_pending.json"
        rescue.write_text("{}")
        printer.at(30, rescue.unlink)
        printer.run()
        self.assertGreaterEqual(printer.now, 630)
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 2))

    def test_a_print_started_after_the_idle_check_holds_klippers_restart_until_it_ends(self):
        # box.cfg is written once the printer is idle; a print that starts before the restart isn't ended by it.
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        printer.print_started = True
        printer.at(900, lambda: setattr(printer, "print_started", False))
        printer.run()
        self.assertGreaterEqual(printer.now, 900)
        self.assertEqual(printer.restarts, 1)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))

    def test_klipper_is_restarted_only_when_moonraker_reports_no_print(self):
        printing = {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": True}}
        cases = (("ready", printing, True), ("ready", {"print_stats": {"state": "paused"},
                                                      "virtual_sdcard": {"is_active": False}}, True),
                 ("ready", {"print_stats": {"state": "standby"}}, True),  # no print state: fails closed
                 ("ready", {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": False}}, False),
                 ("shutdown", printing, False))
        for klippy_state, status, refused in cases:
            restarts = []

            def urlopen(request, timeout=0):
                url = getattr(request, "full_url", str(request))
                if "/machine/services/restart" in url:
                    restarts.append(url)
                    return _JsonResponse({"result": "ok"})
                if "/server/info" in url:
                    return _JsonResponse({"result": {"klippy_state": klippy_state}})
                return _JsonResponse({"result": {"status": status}})

            with self.subTest(klippy_state=klippy_state, status=status), moonraker_http(urlopen) as moonraker:
                if refused:
                    with self.assertRaises(MONITOR.PrintRunning):
                        MONITOR.restart_klipper(moonraker)
                else:
                    MONITOR.restart_klipper(moonraker)
                self.assertEqual(len(restarts), 0 if refused else 1)

    def test_box_cfg_is_left_to_the_operator_when_valve_oil_doesnt_own_it(self):
        # QIDI's firmware package installs a box.cfg of comments, which lists no Box.
        printer = Printer("# [include box1.cfg]\r\n# [include box2.cfg]\r\n# [include box3.cfg]\r\n# [include box4.cfg]")
        printer.plug("AAA")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        # A box.cfg in another layout, such as one edited by hand, stays as it is.
        edited = MONITOR.generate([printer.box("AAA")]) + "[include my_box.cfg]\n"
        printer.box_cfg.write_text(edited, encoding="utf-8")
        printer.unplug("AAA")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (edited, 1))

    def test_a_box_keeps_its_number_when_its_firmware_changes_its_usb_name(self):
        # Flashing a Q2's Boxes from QIDI's 02.03.01.13 to the Valve Oil build renames them on USB (QIDI_BOX_V2_1.1.3
        # to QIDI_BOX_V2_1.2.1) while their serial numbers stay. Numbering the new names afresh would hand Box 1's slots
        # to Box 2 here, since BBB's new name sorts first.
        def named(product, serial):
            return str(printer.by_id / f"usb-Klipper_QIDI_BOX_V2_{product}_{serial}-if00")

        printer = Printer("")
        printer.name_printer("QD_Q2_SOC_01.01.03.04_20261123_Release_NA")
        old = [named("1.1.3", "ZZZ"), named("1.1.3", "BBB")]
        for path in old:
            Path(path).write_text("")
        printer.box_cfg.write_text(MONITOR.generate(old, MONITOR.Q2_EXTRAS_TEMPLATE), encoding="utf-8")
        printer.run()
        self.assertEqual(printer.record(), {old[0]: 1, old[1]: 2})
        # Both Boxes are flashed at once and come back under their new names.
        new = [named("1.2.1", "ZZZ"), named("1.2.1", "BBB")]
        for before, after in zip(old, new):
            Path(before).unlink()
            Path(after).write_text("")
        printer.run()
        self.assertEqual(printer.record(), {new[0]: 1, new[1]: 2})
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate(new, MONITOR.Q2_EXTRAS_TEMPLATE))
        # Restored to QIDI's firmware, Box 2 takes its old name back and keeps its number.
        Path(new[1]).unlink()
        Path(old[1]).write_text("")
        printer.run()
        self.assertEqual(printer.record(), {new[0]: 1, old[1]: 2})
        # A new Box still takes the lowest number no connected Box has, and a name without a serial number matches
        # no recorded Box.
        Path(new[0]).unlink()
        added = named("1.2.1", "CCC")
        Path(added).write_text("")
        printer.run()
        self.assertEqual(printer.record(), {added: 1, old[1]: 2})
        self.assertEqual([MONITOR.usb_serial(name) for name in (
            "usb-Klipper_QIDI_BOX_V2_1.2.1_B0X1-if00", "usb-Klipper_02.03.00.11_3F2A-if00", "usb-Klipper-if00",
            "usb-Klipper_QIDI_BOX_V2_1.2.1_B0X1")], ["B0X1", "3F2A", None, None])

    def test_the_q2_box_is_found_by_its_usb_name_and_listed_in_the_q2_apps_layout(self):
        # The Q2's Box runs QIDI's 1.1.3 firmware, whose USB product string differs from the other printers' Boxes.
        q2_box = "usb-Klipper_QIDI_BOX_V2_1.1.3_Q2B0X-if00"
        others = ["usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00", "usb-Klipper_stm32f103xe_THR-if00",
                  "usb-Klipper_rp2040_ACC-if00", "usb-1a86_USB_Serial-if00-port0"]
        self.assertTrue(MONITOR.is_box(q2_box))
        self.assertTrue(MONITOR.is_box("usb-Klipper_QIDI_BOX_V2_1.2.1_B0X1-if00"))
        self.assertEqual([name for name in others if MONITOR.is_box(name)], [])
        # udev's model is the USB product string: the rule's Box lines start the monitor for the Q2 Box and no other
        # board.
        models = [line.split('ENV{ID_MODEL}=="')[1].split('"')[0]
                  for line in box_config.RULE_CONTENT.splitlines() if 'ACTION=="add|remove"' in line]
        self.assertTrue(any(fnmatch.fnmatchcase("QIDI_BOX_V2_1.1.3", model) for model in models))
        self.assertFalse(any(fnmatch.fnmatchcase(other, model) for model in models
                             for other in ("QIDI_MAIN_V2_1.0.12", "stm32f103xe", "rp2040")))

        # The Q2's app writes buffer_pin into [box_extras] and no [box_autofeed]: its box.cfg for one Box, read on a
        # Q2 with the serial redacted, is exactly what Valve Oil writes there.
        qidi = (REPO_ROOT / "installer/tests/fixtures/qidi_box/q2-box.cfg").read_text(encoding="utf-8")
        redacted = qidi.split("serial: ")[1].split("\n")[0]
        self.assertEqual(MONITOR.generate([redacted], MONITOR.Q2_EXTRAS_TEMPLATE), qidi)
        self.assertEqual(MONITOR.parse(qidi, MONITOR.Q2_EXTRAS_TEMPLATE), [redacted])
        self.assertIsNone(MONITOR.parse(qidi))
        two = MONITOR.generate(["/dev/serial/by-id/a", "/dev/serial/by-id/b"], MONITOR.Q2_EXTRAS_TEMPLATE)
        self.assertIn("[box_extras]\nb_button_pin : ^mcu_box2:PB1\n", two)
        self.assertIn("\nbuffer_pin : ^mcu_box2:PB0\n[mcu mcu_box1]\n", two)
        self.assertNotIn("box_autofeed", two)
        self.assertEqual(MONITOR.generate([], MONITOR.Q2_EXTRAS_TEMPLATE), "# No Box Config\n")

        # The monitor picks the layout from QIDI's firmware manifest, the Q2's for a Q2 SOC file and the other
        # printers' for theirs, whatever Valve Oil's install state says. Its prefixes are the package's.
        from installer.runtime.manifest import load_manifest
        printers = load_manifest(REPO_ROOT / "installer/package.yaml").printers
        self.assertEqual(sorted((*MONITOR.Q2_SOC_FILE_PREFIXES, *MONITOR.OTHER_SOC_FILE_PREFIXES)),
                         sorted(printer.soc_file_prefix for printer in printers))
        self.assertEqual([printer.firmware_key_prefix for printer in printers
                          if printer.soc_file_prefix in MONITOR.Q2_SOC_FILE_PREFIXES],
                         list(MONITOR.Q2_FIRMWARE_KEY_PREFIXES))
        printer = Printer("# No Box Config\n")
        printer.install_state("q2-01.01.03.04")
        for soc_file, extras in (("QD_Q2_SOC_01.01.03.04_20261123_Release_NA", MONITOR.Q2_EXTRAS_TEMPLATE),
                                 ("QD_Q2C_SOC_01.01.03.04_20261123_Release_NA", MONITOR.Q2_EXTRAS_TEMPLATE),
                                 ("QD_MAX4_SOC_01.01.07.02_20261123_Release_NA", MONITOR.EXTRAS_TEMPLATE),
                                 ("QD_PLUS5_SOC_01.01.02.02", MONITOR.EXTRAS_TEMPLATE),
                                 ("S5_SOC_01.01.02.01", MONITOR.EXTRAS_TEMPLATE)):
            with self.subTest(soc_file=soc_file):
                printer.name_printer(soc_file)
                self.assertIs(MONITOR.extras_template(str(printer.data), str(printer.manifest)), extras)
        # Without a manifest naming a printer, as while QIDI's Offline Update has emptied the update folder, the
        # install state's firmware key does; with neither, only the Q2's screen size gets the Q2's layout.
        for soc_file in (None, "QD_Q3_SOC_01.01.01.01"):
            for firmware, extras in (("q2-01.01.03.04", MONITOR.Q2_EXTRAS_TEMPLATE),
                                     ("q2c-01.01.03.04", MONITOR.Q2_EXTRAS_TEMPLATE),
                                     ("01.01.07.02", MONITOR.EXTRAS_TEMPLATE), ("smart5-01.01.02.01", MONITOR.EXTRAS_TEMPLATE)):
                with self.subTest(soc_file=soc_file, firmware=firmware):
                    printer.name_printer(soc_file)
                    printer.install_state(firmware)
                    self.assertIs(MONITOR.extras_template(str(printer.data), str(printer.manifest)), extras)
        printer.name_printer(None)
        for name in ("vo_state.json", "vo_state.yaml"):
            (printer.data / "config" / name).unlink()
        self.assertIsNone(MONITOR.screen_size(str(printer.data / "no-framebuffer")))
        framebuffer = printer.data / "framebuffer"
        framebuffer.write_bytes(b"")
        visible = struct.pack("17I", 480, 272, 512, 544, *[0] * 13) + bytes(92)
        with mock.patch.object(MONITOR.fcntl, "ioctl", return_value=visible) as ioctl:
            self.assertEqual(MONITOR.screen_size(str(framebuffer)), (480, 272))
        self.assertEqual(ioctl.call_args.args[1:], (0x4600, bytes(160)))
        with mock.patch.object(MONITOR.fcntl, "ioctl", side_effect=PermissionError):
            self.assertIsNone(MONITOR.screen_size(str(framebuffer)))
        self.addCleanup(setattr, MONITOR, "screen_size", MONITOR.screen_size)
        for size, extras in ((None, MONITOR.EXTRAS_TEMPLATE), ((800, 480), MONITOR.EXTRAS_TEMPLATE),
                             ((480, 800), MONITOR.EXTRAS_TEMPLATE), ((480, 272), MONITOR.Q2_EXTRAS_TEMPLATE)):
            MONITOR.screen_size = lambda size=size: size
            self.assertIs(MONITOR.extras_template(str(printer.data), str(printer.manifest)), extras)
        # With nothing but the screen to go by, the monitor and the firmware update each write the Q2's layout on the
        # Q2's screen and the other printers' layout on any other.
        for size, extras in ((None, MONITOR.EXTRAS_TEMPLATE), ((480, 272), MONITOR.Q2_EXTRAS_TEMPLATE)):
            MONITOR.screen_size = lambda size=size: size
            for write in ("monitor", "update"):
                with self.subTest(size=size, write=write):
                    unnamed = Printer("# No Box Config\n")
                    unnamed.name_printer(None)
                    for name in ("vo_state.json", "vo_state.yaml"):
                        (unnamed.data / "config" / name).unlink(missing_ok=True)
                    unnamed.plug("AAA")
                    if write == "monitor":
                        unnamed.run()
                        self.assertEqual(unnamed.restarts, 1)
                    else:
                        paths = type("Paths", (), {"printer_data_root": unnamed.data,
                                                   "firmware_manifest_path": unnamed.manifest})()
                        self.assertEqual(box_config.write_for_connected(paths, by_id=str(unnamed.by_id)), 1)
                    self.assertEqual(unnamed.box_cfg.read_text(), MONITOR.generate([unnamed.box("AAA")], extras))
        # A Q2 whose screen couldn't be read got the other printers' layout; the next pass that can tell writes its own.
        unread = Printer("# No Box Config\n")
        unread.name_printer(None)
        for name in ("vo_state.json", "vo_state.yaml"):
            (unread.data / "config" / name).unlink(missing_ok=True)
        unread.plug("AAA")
        MONITOR.screen_size = lambda: None
        unread.run()
        self.assertEqual(unread.box_cfg.read_text(), MONITOR.generate([unread.box("AAA")]))
        MONITOR.screen_size = lambda: (480, 272)
        unread.run()
        self.assertEqual((unread.box_cfg.read_text(), unread.restarts),
                         (MONITOR.generate([unread.box("AAA")], MONITOR.Q2_EXTRAS_TEMPLATE), 2))
        # A printer that isn't told as a Q2 leaves a file in the Q2's layout alone, as any other layout.
        MONITOR.screen_size = lambda: None
        unread.run()
        self.assertEqual((unread.box_cfg.read_text(), unread.restarts),
                         (MONITOR.generate([unread.box("AAA")], MONITOR.Q2_EXTRAS_TEMPLATE), 2))
        MONITOR.screen_size = lambda: None
        # A copy that only points to the record is followed to it; a state that can't be parsed names no printer.
        copy, record = printer.data / "config/vo_state.yaml", printer.data / "config/vo_state.json"
        copy.write_text(json.dumps({"schema_version": 2, "record_file": "config/vo_state.json"}))
        record.write_text(json.dumps({"schema_version": 2, "runtime": {"firmware": "q2-01.01.03.04"}}))
        self.assertIs(MONITOR.extras_template(str(printer.data), str(printer.manifest)), MONITOR.Q2_EXTRAS_TEMPLATE)
        copy.write_text("runtime: {firmware")
        self.assertIs(MONITOR.extras_template(str(printer.data), str(printer.manifest)), MONITOR.EXTRAS_TEMPLATE)
        copy.unlink()
        record.unlink()
        printer.plug("AAA")
        # The layout is read again on each pass: a manifest back once QIDI's firmware update ends is used.
        pending = printer.data / ".vo_firmware_update_pending.json"
        pending.write_text("{}")
        printer.at(30, lambda: (printer.name_printer("QD_Q2_SOC_01.01.03.04.deb"), pending.unlink()))
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts),
                         (MONITOR.generate([printer.box("AAA")], MONITOR.Q2_EXTRAS_TEMPLATE), 1))
        # A Max 4 whose manifest is missing gets the Max 4 layout from its install state, as with the manifest.
        printer = Printer("# No Box Config\n")
        printer.name_printer(None)
        printer.install_state("01.01.07.02")
        printer.plug("AAA")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))

        # After QIDI's package resets box.cfg, the one Q2 Box is listed alone in the Q2's layout, by the firmware
        # update and by the monitor, which then leaves the file as it is.
        printer = Printer("# [include box1.cfg]\r\n# [include box2.cfg]\r\n# [include box3.cfg]\r\n# [include box4.cfg]")
        for name in [q2_box] + others[1:3]:
            (printer.by_id / name).write_text("")
        printer.name_printer("QD_Q2_SOC_01.01.03.04.deb")
        paths = type("Paths", (), {"printer_data_root": printer.data, "firmware_manifest_path": printer.manifest})()
        self.assertEqual(box_config.write_for_connected(paths, by_id=str(printer.by_id)), 1)
        written = printer.box_cfg.read_text()
        self.assertEqual(written, qidi.replace(redacted, str(printer.by_id / q2_box)))
        self.assertEqual(printer.run(), "box.cfg already lists the Boxes")
        self.assertEqual(printer.restarts, 0)
        # The Box is removed: the monitor writes the Q2's empty file and restarts Klipper.
        (printer.by_id / q2_box).unlink()
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 1))


if __name__ == "__main__":
    unittest.main()
