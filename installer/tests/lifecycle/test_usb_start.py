"""The USB installer started from the VO screen (installer/runtime/usb_start.py): the drive's checks, the staging the
hand-off package does without QIDI's Offline Update, and following the launcher until the installer holds the
touchscreen."""
from __future__ import annotations

import hashlib
import io
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from installer.runtime import usb_start
from installer.runtime.reporter import create_reporter
from installer.tests.helpers import temp_path
from installer.tests.usb_harness import STARTING_PNG, make_bundle
from scripts import usb_drive_image

INSTALLED = "26.12.10.1"


class UsbStartTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_path("usb-start-")
        self.home = self.root / "home/qidi"
        self.printer_data = self.home / "printer_data"
        (self.printer_data / "logs").mkdir(parents=True)
        self.drive = self.printer_data / "gcodes/USB"
        (self.drive / "QD_Update").mkdir(parents=True)
        (self.drive / "valve-oil").mkdir()
        self.run_dir = self.root / "run/valve-oil-usb"
        self.bundle = make_bundle(self.root / "bundle.tar.gz")
        self.sha256 = hashlib.sha256(self.bundle.read_bytes()).hexdigest()
        (self.drive / "valve-oil/valve-oil.tar.gz").write_bytes(self.bundle.read_bytes())
        self.paths = SimpleNamespace(printer_data_root=self.printer_data, installer_root=self.root)
        self.sudo_calls: list[list[str]] = []
        for target, value in ((usb_start, "is_mount"), (usb_start, "_printer_and_firmware"),
                              (usb_start, "_installed_version")):
            patcher = mock.patch.object(target, value, {
                "is_mount": lambda drive: True,
                "_printer_and_firmware": lambda paths, manifest, run: ("max4", "01.01.07.02"),
                "_installed_version": lambda paths, manifest: INSTALLED}[value])
            patcher.start()
            self.addCleanup(patcher.stop)

    def put_zip(self, name="QD_MAX4_ValveOil_26.12.11.1.zip", *, version: str | None = "26.12.11.1",
                printer="max4", sha256=None, launcher=True) -> str:
        data = usb_drive_image.printer_zip(
            printer_id=printer, zip_name=name, deb=b"deb", deb_file="handoff.deb",
            bundle_sha256=sha256 or self.sha256, restore_sets=[], starting_png=STARTING_PNG, version=version)
        if not launcher:
            import zipfile

            buffer = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(buffer, "w") as target:
                for info in source.infolist():
                    if not info.filename.endswith("launch.sh"):
                        target.writestr(info, source.read(info))
            data = buffer.getvalue()
        (self.drive / "QD_Update" / name).write_bytes(data)
        return name

    def sudo(self, command):
        self.sudo_calls.append(command)
        if command[0] == "systemd-run":
            return subprocess.CompletedProcess(command, 0)
        return subprocess.run(command, capture_output=True)

    def start(self, zip_name, *, unit_states=("active",), on_poll=None, sudo=None):
        """usb_start.start with systemctl answering `unit_states` in turn (the last repeats) and on_poll(n) run at each
        wait; the result and what it reported."""
        states = list(unit_states)
        polls = []

        def run(command, **kwargs):
            if command[:2] == ["systemctl", "is-active"]:
                return subprocess.CompletedProcess(command, 0, stdout=(states.pop(0) if len(states) > 1
                                                                       else states[0]) + "\n")
            raise AssertionError(f"unexpected command {command}")

        def sleep(seconds):
            polls.append(seconds)
            if on_poll is not None:
                on_poll(len(polls))
            if len(polls) > 50:
                raise AssertionError("never finished following the launcher")

        stream = io.StringIO()
        reporter = create_reporter(stream=stream, prefer_plain=True)
        result = usb_start.start(paths=self.paths, manifest=None, drive=self.drive, zip_name=zip_name,
                                 reporter=reporter, run=run, sudo=sudo or self.sudo, run_dir=self.run_dir,
                                 sleep=sleep)
        return result, stream.getvalue()

    def take_over(self, poll):
        """What the launcher and the installer's hold do: the launcher's marker, then the hold's."""
        cache = self.home / ".cache/valve-oil/usb"
        if poll == 1:
            (cache / "touchscreen-stopped").write_text("launch.sh\n")
        if poll == 3:
            (cache / "touchscreen-stopped").unlink()
            (self.printer_data / ".vo_install_screen").write_text("123\nboot\n")

    def test_a_drive_for_this_printer_starts_the_launcher_and_ends_once_the_installer_holds_the_screen(self):
        name = self.put_zip()

        started, output = self.start(name, on_poll=self.take_over)

        self.assertTrue(started, output)
        self.assertIn("The USB installer is on the touchscreen.", output.splitlines()[-1])
        cache = self.home / ".cache/valve-oil/usb"
        self.assertEqual((cache / "valve-oil.tar.gz").read_bytes(), self.bundle.read_bytes())
        self.assertEqual({path.name for path in self.run_dir.iterdir()}, {"launch.sh", "update_screen.py",
                                                                           "starting.png"})
        self.assertEqual((self.run_dir / "launch.sh").read_bytes(),
                         (usb_drive_image.USB_SOURCE / "launch.sh").read_bytes())
        self.assertEqual(self.run_dir.stat().st_mode & 0o777, 0o700)
        status = dict(line.split("=", 1) for line in (cache / "restore").read_text().splitlines())
        self.assertEqual(status["result"], "untouched")
        self.assertEqual((status["printer"], status["qidi_version"], status["drive"]),
                         ("max4", "01.01.07.02", str(self.drive)))
        self.assertFalse((cache / "launcher").exists())
        unit = next(command for command in self.sudo_calls if command[0] == "systemd-run")
        launcher = str(self.run_dir / "launch.sh")
        self.assertIn(f"--property=ExecStopPost=/bin/sh {launcher} cleanup", unit)
        self.assertIn("--collect", unit)
        self.assertEqual(unit[unit.index("/bin/sh"):],
                         ["/bin/sh", launcher, "start", str(self.printer_data), str(self.drive), self.sha256])

    def test_the_installed_release_on_the_drive_starts_too(self):
        started, output = self.start(self.put_zip(version=INSTALLED), on_poll=self.take_over)
        self.assertTrue(started, output)

    def test_a_drive_it_cant_start_from_changes_nothing_and_says_why(self):
        cases = {
            "older": (dict(version="26.12.09.1"), "older than the installed 26.12.10.1"),
            "made before the VO screen could start it": (dict(version=None), "older than the installed"),
            "another printer": (dict(printer="plus5"), "is for another printer"),
            "no launcher": (dict(launcher=False), "has no launch.sh"),
            "stale zip beside a newer bundle": (dict(sha256="0" * 64), "mixes Valve Oil releases"),
        }
        for case, (settings, expected) in cases.items():
            with self.subTest(case):
                self.setUp()
                started, output = self.start(self.put_zip(**settings))
                self.assertFalse(started)
                self.assertIn(expected, output.splitlines()[-1])
                self.assertFalse(any(command[0] == "systemd-run" for command in self.sudo_calls))
                self.assertFalse((self.home / ".cache/valve-oil/usb/restore").exists())
                self.assertFalse((self.home / ".cache/valve-oil/usb/valve-oil.tar.gz").exists())

        with self.subTest("no drive"):
            self.setUp()
            with mock.patch.object(usb_start, "is_mount", lambda drive: False):
                started, output = self.start(self.put_zip())
            self.assertFalse(started)
            self.assertIn("No USB drive", output)

        with self.subTest("not a Valve Oil package"):
            self.setUp()
            started, output = self.start("../escape.zip")
            self.assertFalse(started)
            self.assertIn("isn't a Valve Oil USB package", output)

        with self.subTest("already running"):
            self.setUp()
            self.run_dir.mkdir(parents=True)
            started, output = self.start(self.put_zip())
            self.assertFalse(started)
            self.assertIn("already running", output)

    def test_the_newer_zip_starts_beside_a_stale_one(self):
        # Issue #576: an older drive's zip left in QD_Update beside the newer bundle. Its pin doesn't match.
        self.put_zip("QD_MAX4_ValveOil_26.12.10.1.zip", version="26.12.10.1", sha256="1" * 64)
        started, output = self.start(self.put_zip(), on_poll=self.take_over)
        self.assertTrue(started, output)

    def test_a_drive_taken_out_while_the_bundle_is_copied_says_so(self):
        name = self.put_zip()
        (self.drive / "valve-oil/valve-oil.tar.gz").unlink()
        started, output = self.start(name)
        self.assertFalse(started)
        self.assertIn(f"no valve-oil/valve-oil.tar.gz", output)
        self.assertFalse((self.home / ".cache/valve-oil/usb/valve-oil.tar.gz.part").exists())

        (self.drive / "valve-oil/valve-oil.tar.gz").write_bytes(self.bundle.read_bytes())
        with mock.patch.object(Path, "open", side_effect=OSError(5, "Input/output error")):
            started, output = self.start(name)
        self.assertFalse(started)
        self.assertIn("Was the drive taken out?", output)

    def test_a_launcher_that_ends_before_the_installer_holds_the_screen_says_why(self):
        log = self.printer_data / "logs/valve-oil-usb-handoff.log"
        log.write_text("2026-12-09 10:00:00 launch: FAILED: an earlier run's failure\n")
        cases = {
            "failed": ("2026-12-09 10:01:00 launch: FAILED: could not unpack the bundle\n", False,
                       "could not unpack the bundle"),
            "nothing logged": ("", False, "stopped before it started"),
            "installer ran and ended": ("2026-12-09 10:01:00 launch: running: python3 bootstrap.py usb\n", True,
                                        "on the touchscreen"),
        }
        for case, (written, expected, message) in cases.items():
            with self.subTest(case):
                for path in (self.run_dir,):
                    subprocess.run(["rm", "-rf", str(path)], check=True)

                def ended(poll):
                    if poll == 1:
                        with log.open("a") as handle:
                            handle.write(written)

                started, output = self.start(self.put_zip(), unit_states=("active", "inactive"), on_poll=ended)
                self.assertEqual(started, expected, output)
                self.assertIn(message, output.splitlines()[-1])

    def test_systemd_run_failing_removes_the_staging(self):
        def sudo(command):
            if command[0] == "systemd-run":
                self.sudo_calls.append(command)
                return subprocess.CompletedProcess(command, 1)
            return self.sudo(command)

        started, output = self.start(self.put_zip(), sudo=sudo)
        self.assertFalse(started)
        self.assertIn("couldn't be started", output)
        self.assertFalse(self.run_dir.exists())


if __name__ == "__main__":
    unittest.main()
