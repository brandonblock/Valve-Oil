"""The printer's time zone: the install sets it once while the printer is on UTC, auto-update.sh --timezone and the
UIs set it any time, and uninstall puts back the zone it had before."""
from __future__ import annotations

import io
import json
import os
import subprocess
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from installer.runtime import printer_time_zone, update_window
from installer.runtime.models import RuntimePaths
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import temp_path


class _Answer:
    def __init__(self, body: str):
        self.body = body.encode()

    def read(self, size=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def lookups(answers: dict[str, object]):
    """A urlopen that answers each lookup URL from `answers`, an exception being raised; others fail."""
    asked = []

    def urlopen(request: urllib.request.Request, timeout=0):
        asked.append(request.full_url)
        answer = answers.get(request.full_url, OSError("unreachable"))
        if isinstance(answer, Exception):
            raise answer
        return _Answer(answer)

    urlopen.asked = asked
    return urlopen


def forbidden(*args, **kwargs):
    raise AssertionError("no command runs under a test's stand-in for /")


class PrinterTimeZoneTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_path("printer-time-zone-")
        self.system = self.root / "system"
        (self.system / "etc").mkdir(parents=True)
        data = self.root / "printer_data"
        (data / "config").mkdir(parents=True)
        self.paths = RuntimePaths(
            bundle_root=self.root / "bundle", installer_root=self.root / "bundle/installer", printer_data_root=data,
            config_root=data / "config", firmware_manifest_path=self.root / "firmware.json",
            moonraker_url="http://moonraker.invalid", lock_path=self.root / "lock",
            recovery_sentinel_path=self.root / "sentinel", backup_root=self.root / "backups")
        self.environ = {printer_time_zone.SYSTEM_ROOT_ENV: str(self.system)}
        self.on("Etc/UTC")

    def on(self, name: str | None) -> None:
        link = self.system / "etc/localtime"
        if link.is_symlink() or link.exists():
            link.unlink()
        if name is not None:
            link.symlink_to(f"/usr/share/zoneinfo/{name}")

    def zone(self) -> str | None:
        return printer_time_zone.current_zone(self.system)

    def record(self) -> dict | None:
        path = self.paths.printer_data_root / printer_time_zone.RECORD_FILE
        return json.loads(path.read_text()) if path.exists() else None

    def window(self, payload: dict) -> None:
        (self.paths.printer_data_root / update_window.SETTINGS_FILE).write_text(json.dumps(payload))

    def window_file(self) -> dict:
        return json.loads((self.paths.printer_data_root / update_window.SETTINGS_FILE).read_text())

    def install(self, urlopen) -> str:
        report = io.StringIO()
        printer_time_zone.settle_at_install(self.paths, reporter=PlainReporter(report), environ=self.environ,
                                            run=forbidden, urlopen=urlopen)
        return report.getvalue()

    def test_the_zone_is_the_links_then_etc_timezone(self):
        self.assertEqual(self.zone(), "Etc/UTC")
        self.on("posix/America/Chicago")
        self.assertEqual(self.zone(), "America/Chicago")
        self.on(None)
        self.assertIsNone(self.zone())
        (self.system / "etc/timezone").write_text("Europe/Berlin\n")
        self.assertEqual(self.zone(), "Europe/Berlin")
        (self.system / "etc/timezone").write_text("Nowhere/Here\n")
        self.assertIsNone(self.zone())
        self.assertTrue(printer_time_zone.is_utc(None) and printer_time_zone.is_utc("UTC"))

    def test_an_install_on_utc_looks_the_zone_up(self):
        urlopen = lookups({"https://ipapi.co/timezone/": OSError("unreachable"),
                           "https://worldtimeapi.org/api/ip": '{"timezone": "Europe/Berlin", "utc_offset": "+01:00"}'})
        self.assertIn("Time zone: Europe/Berlin, from the printer's internet address.", self.install(urlopen))
        self.assertEqual(self.zone(), "Europe/Berlin")
        self.assertEqual((self.system / "etc/timezone").read_text(), "Europe/Berlin\n")
        self.assertEqual(self.record(), {"original": "Etc/UTC", "zone": "Europe/Berlin", "source": "lookup"})
        # Set once: the next install asks nothing and changes nothing.
        again = lookups({"https://ipapi.co/timezone/": "Asia/Tokyo"})
        self.assertEqual(self.install(again), "")
        self.assertEqual((again.asked, self.zone()), ([], "Europe/Berlin"))
        # Back on UTC after Valve Oil set it, as an operator may choose: still left alone.
        self.on("Etc/UTC")
        self.assertEqual(self.install(again), "")
        self.assertEqual((again.asked, self.zone()), ([], "Etc/UTC"))

    def test_an_install_takes_the_update_windows_zone_first(self):
        self.window({"window": {"start": 2, "end": 5}, "timezone": "America/Chicago", "timezone_source": "browser"})
        urlopen = lookups({"https://ipapi.co/timezone/": "Asia/Tokyo"})
        self.assertIn("Time zone: America/Chicago, from the browser's zone saved with the update window.",
                      self.install(urlopen))
        self.assertEqual((urlopen.asked, self.zone()), ([], "America/Chicago"))
        self.assertEqual(self.record(), {"original": "Etc/UTC", "zone": "America/Chicago", "source": "browser"})
        # The window keeps its hours and no zone of its own.
        self.assertEqual(self.window_file(), {"window": {"start": 2, "end": 5}})
        settings = update_window.load_settings(self.paths, self.system)
        self.assertEqual((settings.timezone, settings.timezone_source, settings.window_label()),
                         ("America/Chicago", "browser", "02:00–05:00 America/Chicago"))

    def test_an_install_offline_leaves_utc_and_tries_again(self):
        self.on(None)
        self.assertIn("Couldn't look up this printer's time zone, so it stays on UTC.",
                      self.install(lookups({"https://ipapi.co/timezone/": "Mars/Olympus_Mons"})))
        self.assertIsNone(self.zone())
        self.assertIsNone(self.record())
        urlopen = lookups({"https://ipapi.co/timezone/": "Asia/Tokyo\n"})
        self.install(urlopen)
        self.assertEqual(self.zone(), "Asia/Tokyo")
        self.assertEqual(self.record(), {"original": "Etc/UTC", "zone": "Asia/Tokyo", "source": "lookup"})

    def test_an_install_leaves_a_zone_the_operator_chose(self):
        self.on("Australia/Sydney")
        self.window({"window": None, "timezone": "America/Chicago", "timezone_source": "lookup"})
        urlopen = lookups({"https://ipapi.co/timezone/": "Asia/Tokyo"})
        self.assertEqual(self.install(urlopen), "")
        self.assertEqual((urlopen.asked, self.zone(), self.record()), ([], "Australia/Sydney", None))
        # The window is read in the printer's zone now, and drops its own.
        self.assertEqual(self.window_file(), {"window": None})
        settings = update_window.load_settings(self.paths, self.system)
        self.assertEqual((settings.timezone, settings.timezone_source), ("Australia/Sydney", None))

    def test_auto_update_timezone_sets_the_printer_and_keeps_the_original(self):
        with mock.patch.dict(os.environ, self.environ):
            update_window.set_timezone(self.paths, "America/Chicago", source="operator", run=forbidden)
            update_window.set_timezone(self.paths, "Europe/Berlin", source="operator", run=forbidden)
            with self.assertRaises(update_window.UpdateWindowError):
                update_window.set_timezone(self.paths, "Nowhere/Here", source="operator", run=forbidden)
            self.assertEqual(update_window.load_settings(self.paths).zone_label(), "Europe/Berlin")
        self.assertEqual(self.record(), {"original": "Etc/UTC", "zone": "Europe/Berlin", "source": "operator"})

    def test_the_printer_is_set_as_root_through_systemd_run(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "", None)

        printer_time_zone.set_zone(self.paths, "America/Chicago", source="operator", root=Path("/"), run=run)
        self.assertEqual(calls, [["systemd-run", "--quiet", "--wait", "--pipe", "--collect",
                                  "--property=KillMode=process", "timedatectl", "set-timezone", "America/Chicago"]])

        def refused(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, "Failed to start transient service unit: Access denied\n")

        with self.assertRaisesRegex(printer_time_zone.TimeZoneError, "Access denied"):
            printer_time_zone.set_zone(self.paths, "Asia/Tokyo", source="operator", root=Path("/"), run=refused)
        self.assertEqual(self.record()["zone"], "America/Chicago")

    def test_uninstall_puts_the_zone_back(self):
        self.install(lookups({"https://ipapi.co/timezone/": "Europe/Berlin"}))
        with mock.patch.dict(os.environ, self.environ):
            update_window.set_timezone(self.paths, "America/Chicago", source="operator", run=forbidden)
        report = io.StringIO()
        printer_time_zone.restore_at_uninstall(self.paths, reporter=PlainReporter(report), environ=self.environ,
                                               run=forbidden)
        self.assertIn("Time zone put back to Etc/UTC.", report.getvalue())
        self.assertEqual((self.zone(), self.record()), ("Etc/UTC", None))

    def test_uninstall_without_a_record_leaves_the_zone(self):
        self.on("Asia/Tokyo")
        printer_time_zone.restore_at_uninstall(self.paths, reporter=PlainReporter(io.StringIO()),
                                               environ=self.environ, run=forbidden)
        self.assertEqual(self.zone(), "Asia/Tokyo")


if __name__ == "__main__":
    unittest.main()
