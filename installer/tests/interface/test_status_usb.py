"""vo-status finds a Valve Oil USB drive for the VO screen and starts its installer (OpenSpec change
`vo-screen-usb-install`): the drive's zips for this printer read on each status, the bundle hashed once per drive while
no print runs, and `POST api/usb-install` starting the installed bundle's `usb-start` as a job, refused with every
reason."""
from __future__ import annotations

import hashlib
import json

from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.status_printer import BOOTSTRAP, PRINTER_DATA, STATUS_FILE, StatusCase
from scripts import usb_drive_image

DRIVE = f"{PRINTER_DATA}/gcodes/USB"
MOUNTED = f"/dev/root / ext4 rw 0 0\n/dev/sda1 {DRIVE} vfat rw,relatime 0 0\n"
BUNDLE = b"a Valve Oil bundle"
INSTALLED = "26.12.10.1"
NEWER = "QD_MAX4_ValveOil_26.12.11.1.zip"


class UsbDrive(StatusCase):
    def setUp(self) -> None:
        super().setUp()
        self.installed(INSTALLED)
        self.printer.write(STATUS_FILE, json.dumps({"schema": 1, "printer": {"id": "max4"}}))

    def drive(self, *zips: tuple[str, str | None, str, str | None], bundle: bytes | None = BUNDLE,
              mounted: bool = True) -> None:
        """The drive: each zip (name, version, printer, the bundle's SHA-256 it pins, or the bundle's own)."""
        self.printer.write("/proc/mounts", MOUNTED if mounted else "/dev/root / ext4 rw 0 0\n")
        self.printer.path(f"{DRIVE}/QD_Update").mkdir(parents=True, exist_ok=True)
        self.printer.path(f"{DRIVE}/valve-oil").mkdir(parents=True, exist_ok=True)
        if bundle is not None:
            self.printer.path(f"{DRIVE}/valve-oil/valve-oil.tar.gz").write_bytes(bundle)
        for name, version, printer, pin in zips:
            data = usb_drive_image.printer_zip(
                printer_id=printer, zip_name=name, deb=b"deb", deb_file="handoff.deb",
                bundle_sha256=pin or hashlib.sha256(BUNDLE).hexdigest(), restore_sets=[], starting_png=b"png",
                version=version)
            self.printer.path(f"{DRIVE}/QD_Update/{name}").write_bytes(data)

    def usb(self, until: str | None = None) -> dict | None:
        if until is None:
            return self.status()["usb_drive"]
        return self.wait_until(lambda: (drive := self.status()["usb_drive"]) and drive["state"] == until and drive,
                               f"the drive {until}")

    def test_no_drive_or_no_image_for_this_printer_reports_nothing(self) -> None:
        self.start()
        self.assertIsNone(self.usb())
        # A folder Moonraker made under gcodes isn't a drive.
        self.drive((NEWER, "26.12.11.1", "max4", None), mounted=False)
        self.assertIsNone(self.usb())
        self.printer.path(f"{DRIVE}/QD_Update/{NEWER}").unlink()
        self.drive(("QD_PLUS5_ValveOil_26.12.11.1.zip", "26.12.11.1", "plus5", None))
        self.assertIsNone(self.usb())
        self.assertEqual(self.post("/api/usb-install", {"zip": NEWER})[0], 404)

    def test_a_newer_release_starts_the_bundles_usb_start_as_a_job(self) -> None:
        # Issue #576: an older drive's zip left beside the newer bundle doesn't stand in the way.
        self.drive(("QD_MAX4_ValveOil_26.12.10.1.zip", "26.12.10.1", "max4", "1" * 64),
                   (NEWER, "26.12.11.1", "max4", None))
        self.start()
        drive = self.usb("ready")
        self.assertEqual(drive, {"zip": NEWER, "release": "26.12.11.1", "version": "26.12.11.1", "compared": "newer",
                                 "state": "ready", "allowed": True, "blocked_by": []})

        self.assertEqual(self.post("/api/usb-install", {"zip": NEWER, "force": True})[0], 400)
        self.assertEqual(self.post("/api/usb-install", {"zip": "QD_MAX4_ValveOil_26.12.10.1.zip"}),
                         (409, {"error": "The drive changed. Check it again."}))
        self.printer.set_fake_state("bootstrap", {"hold": True, "output": ["Copying Valve Oil 26.12.11.1…"]})
        status, body = self.post("/api/usb-install", {"zip": NEWER})
        self.assertEqual(status, 202, body)
        self.assertEqual((body["job"]["kind"], body["job"]["state"]), ("usb_install", "running"))
        [run] = self.wait_until(self.runs, "the run")
        self.assertEqual(run["args"], ["usb-start", "--plain", "--drive", DRIVE, "--zip", NEWER])
        self.assertEqual(self.codes(self.usb()["blocked_by"]), ["run_in_progress"])
        self.assertEqual(self.post("/api/usb-install", {"zip": NEWER})[0], 409)

        # A start that fails ends the job with the reason, its last line.
        self.printer.set_fake_state("bootstrap", {"hold": False, "after": ["could not unpack the bundle"],
                                                  "status": 1})
        job = self.wait_until(lambda: (job := self.status()["job"]) and job["state"] != "running" and job, "the job")
        self.assertEqual((job["kind"], job["state"], job["message"]), ("usb_install", "failed",
                                                                       "could not unpack the bundle"))

    def test_the_installed_release_is_offered_and_an_older_one_is_refused(self) -> None:
        self.drive((f"QD_MAX4_ValveOil_{INSTALLED}.zip", INSTALLED, "max4", None))
        self.start()
        self.assertEqual(self.usb("ready")["compared"], "same")

        for version in ("26.12.09.1", None):
            with self.subTest(version):
                self.printer.path(f"{DRIVE}/QD_Update/QD_MAX4_ValveOil_{INSTALLED}.zip").unlink(missing_ok=True)
                for path in self.printer.path(f"{DRIVE}/QD_Update").iterdir():
                    path.unlink()
                name = f"QD_MAX4_ValveOil_{version or '26.11.30.1'}.zip"
                self.drive((name, version, "max4", None))
                drive = self.usb("older")
                self.assertEqual((drive["compared"], drive["allowed"]), ("older", False))
                self.assertEqual(self.codes(drive["blocked_by"]), ["usb_older"])
                self.assertEqual(self.post("/api/usb-install", {"zip": name})[0], 409)
                self.assertEqual(self.runs(), [])

    def test_a_drive_whose_bundle_no_zip_pins_is_mixed(self) -> None:
        self.drive((NEWER, "26.12.11.1", "max4", "2" * 64))
        self.start()
        drive = self.usb("mixed")
        self.assertEqual(self.codes(drive["blocked_by"]), ["usb_mixed"])
        self.assertIn("empty its QD_Update folder", drive["blocked_by"][0]["message"])
        self.assertEqual(self.post("/api/usb-install", {"zip": NEWER})[0], 409)

    def test_a_printing_printer_isnt_hashed_and_nothing_starts(self) -> None:
        self.moonraker.objects["print_stats"] = {"state": "printing"}
        self.moonraker.objects["virtual_sdcard"] = {"is_active": True}
        self.drive((NEWER, "26.12.11.1", "max4", None))
        self.start()
        drive = self.usb("busy")
        self.assertEqual(self.codes(drive["blocked_by"]), ["printing"])
        self.assertEqual(drive["release"], "26.12.11.1")
        # Once the print is over, the bundle is hashed and the installer can start.
        self.moonraker.objects["print_stats"] = {"state": "complete"}
        self.moonraker.objects["virtual_sdcard"] = {"is_active": False}
        self.assertTrue(self.usb("ready")["allowed"])

    def test_a_running_usb_installer_or_firmware_update_blocks_another(self) -> None:
        self.drive((NEWER, "26.12.11.1", "max4", None))
        self.printer.path("/run/valve-oil-usb").mkdir(parents=True)
        self.start()
        self.assertEqual(self.codes(self.usb("ready")["blocked_by"]), ["usb_installer_running"])
        self.printer.path("/run/valve-oil-usb").rmdir()
        self.printer.write(f"{PRINTER_DATA}/.vo_firmware_update_pending.json", "{}")
        self.assertEqual(self.codes(self.usb("ready")["blocked_by"]), ["firmware_update_pending"])
        self.printer.path(BOOTSTRAP).unlink()
        self.assertEqual(self.codes(self.usb("ready")["blocked_by"]), ["firmware_update_pending", "installer_missing"])


for_each_implementation("status", globals(), UsbDrive)
