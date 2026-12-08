"""QIDI's start-up Box RFID read left out while an install runs (issue #576).

After each Klipper restart QIDI's start-up G-code reads every Box slot's spool tag and keeps Klipper busy, about 30 s for
each slot with filament whose tag it can't read. In one operator's install, one Box's four slots held Klipper for 127 s
after the install's restart, and the Box firmware step, waiting for Klipper to be idle, gave up and left both Boxes on
QIDI's firmware. An install holds the boot ID in printer_data for vo_box_rfid while it runs. It must remove the marker
however it ends, so the read comes back at the next Klipper start, and a dry run must not write it.
"""
from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import startup_rfid_skip
from installer.runtime.cli import main
from installer.runtime.manifest import load_manifest
from installer.tests.helpers import build_env, stock_printer_data

REPO_ROOT = Path(__file__).resolve().parents[3]
BOOT_ID = "6f1c2d3e-0000-4000-8000-000000000576"


class StartupRfidSkipTests(unittest.TestCase):
    def run_cli(self, argv, install):
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        printer_data = stock_printer_data(manifest, "01.01.07.02")
        boot_id = printer_data / "boot_id"
        boot_id.write_text(BOOT_ID + "\n")
        env = {**build_env(printer_data, moonraker_url="http://moonraker.invalid"), "VO_BOOT_ID_PATH": str(boot_id)}
        marker = printer_data / startup_rfid_skip.MARKER
        with mock.patch("installer.runtime.cli._install", side_effect=lambda *a, **k: install(marker)), \
                mock.patch("installer.runtime.cli.run_uninstall", side_effect=lambda *a, **k: install(marker)), \
                mock.patch("installer.runtime.update_folder.restore_for_run"), \
                mock.patch("installer.runtime.cli.repair_installer_ownership"), \
                mock.patch("installer.runtime.cli.recover_pending_system_optimization"), \
                mock.patch("installer.runtime.cli.maybe_schedule_recommended_reboot"), \
                mock.patch("installer.runtime.cli.maybe_schedule_host_reboot"):
            main([*argv, "--plain"], bundle_root=REPO_ROOT, environ=env, stream=io.StringIO())
        return marker

    def test_an_install_holds_this_boots_id_while_it_runs_and_removes_it_when_it_ends(self):
        seen = []
        marker = self.run_cli(["install", "--yes"], lambda path: seen.append(path.read_text().strip()))
        self.assertEqual(seen, [BOOT_ID])
        self.assertFalse(marker.exists())

    def test_an_install_that_fails_still_removes_it(self):
        markers = []

        def fails(path):
            markers.append((path, path.exists()))
            raise RuntimeError("install stopped")
        self.run_cli(["install", "--yes"], fails)
        (path, held), = markers
        self.assertTrue(held)
        self.assertFalse(path.exists())

    def test_a_dry_run_and_an_uninstall_never_skip_the_read(self):
        for argv in (["install", "--yes", "--dry-run"], ["uninstall", "--yes"]):
            with self.subTest(argv=argv):
                seen = []
                self.run_cli(argv, lambda path: seen.append(path.exists()))
                self.assertEqual(seen, [False])


if __name__ == "__main__":
    unittest.main()
