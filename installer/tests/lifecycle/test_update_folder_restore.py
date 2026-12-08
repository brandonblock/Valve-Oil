"""QIDI's update folder put back when its firmware manifest is missing (issue #565).

An operator ran a USB drive that had no files for the printer's QIDI firmware. QIDI's Offline Update emptied
/home/qidi/update, and with firmware_manifest.json gone install, uninstall, the update check, and Valve Oil's Klipper all
stopped. These tests hold the restore to its boundaries: only a missing manifest is restored, only files matching their
pins are written, the manifest goes in last, and a folder that can't be restored is left as it was with the fix named.
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from installer.runtime import update_folder
from installer.runtime.errors import FirmwareDetectionError, UpdateFolderMissingError
from installer.runtime.manifest import load_manifest
from installer.runtime.models import ImagePin, RestoreSet, RuntimePaths

REPO_ROOT = Path(__file__).resolve().parents[3]
VERSION = "01.01.07.02"
MANIFEST = json.dumps({"SOC": {"version": VERSION, "file": "QD_MAX4_SOC_01.01.07.02_20261123_Release_NA"},
                       "MCU": {"version": "02.01.01.12", "file": "QD_MAX4_MCU.bin"}}).encode()
BOARD = b"mainboard image " * 300
THR = b"toolhead image " * 200


def package_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("QD_MAX4_SOC_01.01.07.02_20261123_Release_NA", b"system package")
        for name, data in files.items():
            archive.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def pins(files: dict[str, bytes]) -> tuple:
    return tuple((name, ImagePin(len(data), hashlib.sha256(data).hexdigest())) for name, data in files.items())


class _Response:
    def __init__(self, data: bytes, total: int):
        self.data, self.status, self.headers = data, 206, {"Content-Range": f"bytes 0-0/{total}"}

    def read(self, _size=-1):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class Mirror:
    """The mirror's release assets by URL, answering range requests."""

    def __init__(self):
        self.archives: dict[str, bytes] = {}
        self.requests = 0

    def __call__(self, request, timeout=60):
        self.requests += 1
        data = self.archives.get(request.full_url)
        if data is None:
            raise OSError("unreachable")
        start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers["Range"]).groups())
        return _Response(data[start:end + 1], len(data))


class Printer:
    """A printer whose QIDI update folder was emptied, with QIDI's system package at `version` in dpkg."""

    def __init__(self, test: unittest.TestCase, *, version: str = VERSION, packages: tuple[str, ...] = ("qd-max4-system",),
                 sets: dict[str, dict[str, bytes]] | None = None):
        self.root = Path(tempfile.mkdtemp(prefix="vo-update-folder-"))
        test.addCleanup(shutil.rmtree, self.root, True)
        self.printer_data = self.root / "home/qidi/printer_data"
        self.printer_data.mkdir(parents=True)
        self.update = self.root / "home/qidi/update"
        self.update.mkdir()
        (self.update / update_folder.NO_RESTORE_MARKER).write_text("result=no-set\n")
        self.paths = RuntimePaths(
            bundle_root=REPO_ROOT, installer_root=REPO_ROOT / "installer", printer_data_root=self.printer_data,
            config_root=self.printer_data / "config", firmware_manifest_path=self.update / "firmware_manifest.json",
            moonraker_url="http://moonraker.invalid", lock_path=self.printer_data / ".vo_installer.lock",
            recovery_sentinel_path=self.printer_data / ".vo_recovery_required", backup_root=self.printer_data)
        self.version, self.packages = version, packages
        self.mirror = Mirror()
        sets = sets if sets is not None else {VERSION: {"firmware_manifest.json": MANIFEST, "QD_MAX4_MCU.bin": BOARD,
                                                          "QD_MAX4_THR.bin": THR}}
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        max4 = manifest.printer_for_firmware(VERSION)
        restore_sets = []
        for name, files in sets.items():
            restore_set = RestoreSet(name=name, firmware=name.split("_")[0], mirror="mirror/max4", release=f"r-{name}",
                                     archive=f"QD_MAX4_{name}_Release.zip", files=pins(files))
            self.mirror.archives[restore_set.url] = package_zip(files)
            restore_sets.append(restore_set)
        max4 = dataclasses.replace(max4, restore_sets=tuple(restore_sets))
        self.manifest = dataclasses.replace(
            manifest, printers=tuple(max4 if printer.id == "max4" else printer for printer in manifest.printers))
        self.sets = sets
        self.commands: list[list[str]] = []
        self.fail: str | None = None
        self.lines: list[str] = []

    def run(self, command, **_kwargs):
        assert command[:3] == ["dpkg-query", "-W", "-f"], command
        if command[-1] in self.packages:
            return subprocess.CompletedProcess(command, 0, stdout=self.version)
        return subprocess.CompletedProcess(command, 1, stdout="")

    def sudo(self, command):
        """Root's commands, done as the test user: chown and sync are root's alone."""
        self.commands.append(command)
        if self.fail is not None and command[0] == "mv" and command[-1].endswith(self.fail):
            return subprocess.CompletedProcess(command, 1)
        if command[0] == "chmod":
            os.chmod(command[2], int(command[1], 8))
        elif command[0] == "mv":
            os.replace(command[2], command[3])
        elif command[0] == "mkdir":
            Path(command[-1]).mkdir(parents=True, exist_ok=True)
        elif command[0] == "rm":
            target = Path(command[-1])
            shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
        return subprocess.CompletedProcess(command, 0)

    def restore(self, **kwargs):
        class Reporter:
            def line(inner, text):
                self.lines.append(text)

            def debug(inner, **fields):
                pass

        return update_folder.restore_if_missing(self.paths, self.manifest, reporter=Reporter(), sudo=self.sudo,
                                                run=self.run, urlopen=self.mirror, **kwargs)

    def folder(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.update.iterdir()} if self.update.is_dir() else {}

    def keep_copy(self, name: str = VERSION, files: dict[str, bytes] | None = None):
        copy = update_folder.copy_dir(self.paths)
        copy.mkdir()
        for file_name, data in (files or self.sets[name]).items():
            (copy / file_name).write_bytes(data)
        (copy / update_folder.COPY_SET_FILE).write_text(name + "\n")


class UpdateFolderRestoreTests(unittest.TestCase):
    def test_an_emptied_folder_comes_back_from_the_mirror_owned_by_root_with_the_manifest_last(self):
        printer = Printer(self)
        restored = printer.restore()
        self.assertEqual((restored.version, restored.source), (VERSION, update_folder.MIRROR))
        self.assertEqual(printer.folder(), printer.sets[VERSION])
        for name in printer.sets[VERSION]:
            self.assertEqual(stat.S_IMODE((printer.update / name).stat().st_mode), 0o644)
        renames = [Path(command[-1]).name for command in printer.commands
                   if command[0] == "mv" and not Path(command[-1]).name.startswith(update_folder.PART_PREFIX)]
        self.assertEqual(renames[-1], "firmware_manifest.json")
        self.assertEqual(sorted(renames[:-1]), ["QD_MAX4_MCU.bin", "QD_MAX4_THR.bin"])
        chowned = {Path(command[-1]).name for command in printer.commands if command[:2] == ["chown", "root:root"]}
        self.assertEqual(chowned, set(printer.sets[VERSION]))
        # The hand-off's "nothing restored" marker is gone, and the system package file isn't brought back.
        self.assertNotIn(update_folder.NO_RESTORE_MARKER, printer.folder())
        self.assertNotIn("QD_MAX4_SOC_01.01.07.02_20261123_Release_NA", printer.folder())
        self.assertFalse(any(printer.root.joinpath("home/qidi/.cache/valve-oil").glob("*/*")))

    def test_valve_oils_copy_is_used_without_the_network(self):
        printer = Printer(self)
        printer.keep_copy()
        printer.mirror.archives.clear()
        restored = printer.restore()
        self.assertEqual(restored.source, update_folder.COPY)
        self.assertEqual(printer.folder(), printer.sets[VERSION])
        self.assertEqual(printer.mirror.requests, 0)

    def test_a_copy_or_mirror_file_that_doesnt_match_its_pin_is_never_written(self):
        printer = Printer(self)
        printer.keep_copy(files={**printer.sets[VERSION], "QD_MAX4_THR.bin": b"planted"})
        url = next(iter(printer.mirror.archives))
        printer.mirror.archives[url] = package_zip({**printer.sets[VERSION], "QD_MAX4_MCU.bin": b"x" * len(BOARD)})
        before = printer.folder()
        with self.assertRaises(UpdateFolderMissingError) as caught:
            printer.restore()
        self.assertEqual(printer.folder(), before)
        self.assertEqual(printer.commands, [])
        self.assertIn(f"firmware {VERSION}", caught.exception.message)
        self.assertIn(str(printer.update), caught.exception.message)

    def test_no_source_answering_names_the_fix(self):
        printer = Printer(self)
        printer.mirror.archives.clear()
        with self.assertRaises(FirmwareDetectionError) as caught:
            printer.restore()
        self.assertIn("Connect the printer to the internet", caught.exception.message)
        self.assertIn(update_folder.FIRMWARE_DOWNLOAD_URL, caught.exception.message)

    def test_firmware_the_release_doesnt_list_or_cant_identify_isnt_restored(self):
        cases = {
            "unlisted": dict(version="01.01.09.01"),
            "two printers' packages": dict(packages=("qd-max4-system", "qd-plus5-system")),
            "no package": dict(packages=()),
        }
        for label, kwargs in cases.items():
            with self.subTest(label):
                printer = Printer(self, **kwargs)
                with self.assertRaises(UpdateFolderMissingError) as caught:
                    printer.restore()
                self.assertEqual(printer.commands, [])
                self.assertEqual(printer.mirror.requests, 0)
                if label == "unlisted":
                    self.assertIn("A newer Valve Oil may support it", caught.exception.message)
                    self.assertIn("01.01.09.01", caught.exception.message)

    def test_a_present_manifest_is_never_touched_whatever_it_names(self):
        printer = Printer(self)
        (printer.update / "firmware_manifest.json").write_bytes(b'{"SOC": {"version": "99.0"}}')
        printer.run = lambda *args, **kwargs: self.fail("dpkg was asked")
        self.assertIsNone(printer.restore())
        self.assertEqual(printer.commands, [])
        self.assertEqual(printer.mirror.requests, 0)

    def test_a_dry_run_writes_nothing(self):
        printer = Printer(self)
        before = printer.folder()
        self.assertEqual(printer.restore(dry_run=True).source, "")
        self.assertEqual((printer.folder(), printer.commands, printer.mirror.requests), (before, [], 0))

    def test_a_missing_folder_is_made_by_root(self):
        printer = Printer(self)
        shutil.rmtree(printer.update)
        printer.restore()
        self.assertEqual(printer.folder(), printer.sets[VERSION])
        self.assertIn(["chown", "root:root", str(printer.update)], printer.commands)
        self.assertIn(["chmod", update_folder.FOLDER_MODE, str(printer.update)], printer.commands)

    def test_a_write_stopped_before_the_manifest_leaves_no_manifest_and_the_next_run_finishes(self):
        printer = Printer(self)
        printer.fail = "/firmware_manifest.json"
        with self.assertRaises(Exception):
            printer.restore()
        self.assertNotIn("firmware_manifest.json", printer.folder())
        self.assertFalse([name for name in printer.folder() if name.startswith(update_folder.PART_PREFIX)])
        printer.fail = None
        printer.restore()
        self.assertEqual(printer.folder(), printer.sets[VERSION])

    def test_of_a_version_qidi_published_twice_the_copy_decides_and_the_mirror_takes_the_latest(self):
        older = {"firmware_manifest.json": MANIFEST, "QD_MAX4_MCU.bin": b"older mainboard"}
        newer = {"firmware_manifest.json": MANIFEST, "QD_MAX4_MCU.bin": b"newer mainboard"}
        sets = {f"{VERSION}_20261101": older, f"{VERSION}_20261123": newer}
        printer = Printer(self, sets=sets)
        self.assertEqual(printer.restore().set_name, f"{VERSION}_20261123")
        printer = Printer(self, sets=sets)
        printer.keep_copy(f"{VERSION}_20261101")
        self.assertEqual(printer.restore().set_name, f"{VERSION}_20261101")
        self.assertEqual(printer.folder(), older)


if __name__ == "__main__":
    unittest.main()


class InstallerRunsRestoreFirstTests(unittest.TestCase):
    """Install, uninstall, and restore-backup put the folder back before they read the firmware, and a dry run doesn't."""

    def test_each_run_reads_the_firmware_only_after_the_folder_is_back(self):
        from unittest import mock

        from installer.runtime.cli import main
        from installer.tests.helpers import build_env, stock_printer_data

        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        for argv in (["install", "--yes"], ["uninstall", "--yes"], ["restore-backup", "--backup", "x"],
                     ["install", "--yes", "--dry-run"]):
            with self.subTest(argv=argv):
                printer_data = stock_printer_data(manifest, VERSION)
                manifest_path = printer_data / "firmware_manifest.json"
                files = {"firmware_manifest.json": manifest_path.read_bytes(), "QD_MAX4_MCU.bin": BOARD}
                manifest_path.unlink()
                restore_set = RestoreSet(name=VERSION, firmware=VERSION, mirror="mirror/max4", release="r",
                                         archive="QD_MAX4.zip", files=pins(files))
                mirror = Mirror()
                mirror.archives[restore_set.url] = package_zip(files)
                seen = []

                def reads_firmware(*_args, **_kwargs):
                    seen.append(manifest_path.is_file())
                    return 0

                env = build_env(printer_data, moonraker_url="http://moonraker.invalid")
                with mock.patch("installer.runtime.update_folder.installed_firmware",
                                return_value=(manifest.printer_for_firmware(VERSION), VERSION)), \
                        mock.patch("installer.runtime.update_folder.restore_sets", return_value=[restore_set]), \
                        mock.patch("installer.runtime.qidi_package.mirror_urlopen", mirror), \
                        mock.patch("installer.runtime.cli._install", side_effect=reads_firmware), \
                        mock.patch("installer.runtime.cli.run_uninstall", side_effect=reads_firmware), \
                        mock.patch("installer.runtime.cli.run_restore_helper", side_effect=reads_firmware), \
                        mock.patch("installer.runtime.cli.repair_installer_ownership"), \
                        mock.patch("installer.runtime.cli.recover_pending_system_optimization"), \
                        mock.patch("installer.runtime.cli.maybe_schedule_recommended_reboot"), \
                        mock.patch("installer.runtime.cli.maybe_schedule_host_reboot"):
                    main([*argv, "--plain"], bundle_root=REPO_ROOT, environ=env, stream=io.StringIO())
                dry_run = "--dry-run" in argv
                self.assertEqual(seen, [not dry_run])
                self.assertEqual(manifest_path.is_file(), not dry_run)
                if not dry_run:
                    self.assertEqual((printer_data / "QD_MAX4_MCU.bin").read_bytes(), BOARD)


class UpdateCheckRestoreTests(unittest.TestCase):
    """Every update check puts the folder back first, enrolled or not and when it only looks; when it can't, the
    Valve Oil section says the folder is empty and how to fix it."""

    def _check(self, printer: Printer, *, enrolled: bool, act: bool):
        from unittest import mock

        from installer.runtime import auto_update
        from installer.runtime.auto_update import AutoUpdateError

        if enrolled:
            auto_update.enrollment_path(printer.paths).write_text("1\n")
        else:
            (printer.printer_data / "config").mkdir(exist_ok=True)
            (printer.printer_data / "config/vo_state.yaml").write_text("installed\n")
        reporter = type("Reporter", (), {"line": lambda self, text: printer.lines.append(text),
                                         "debug": lambda self, **fields: None})()

        def restore_for_run(paths, _manifest, **kwargs):
            # The check's own restore, on this printer's dpkg, mirror, and root.
            return update_folder.restore_if_missing(paths, printer.manifest, reporter=kwargs["reporter"],
                                                    sudo=printer.sudo, run=printer.run, urlopen=printer.mirror)

        with mock.patch("installer.runtime.update_folder.restore_for_run", side_effect=restore_for_run):
            return auto_update.run_auto_update_check(
                paths=printer.paths, reporter=reporter, environ={}, enrolled=enrolled, act=act,
                latest=AutoUpdateError("feed unreachable"))

    def test_the_check_restores_the_folder_before_anything_else(self):
        for enrolled, act in ((True, True), (False, True), (True, False)):
            with self.subTest(enrolled=enrolled, act=act):
                printer = Printer(self)
                result = self._check(printer, enrolled=enrolled, act=act)
                # The check went on past the restore, here to the unreachable release feed.
                self.assertEqual(result.action, "skipped-checksum-unavailable")
                self.assertEqual(printer.folder(), printer.sets[VERSION])

    def test_a_folder_the_check_cant_restore_is_named_in_the_valve_oil_section(self):
        from installer.runtime import valve_oil_status

        printer = Printer(self)
        printer.mirror.archives.clear()
        result = self._check(printer, enrolled=True, act=True)
        self.assertEqual(result.action, "update-folder-missing")
        check = valve_oil_status.load_status(printer.paths).check
        self.assertEqual(check.result, "failed")
        self.assertIn("QIDI's update folder", check.message)
        self.assertIn(f"firmware {VERSION}", check.message)


class ValveOilsCopyTests(unittest.TestCase):
    """The copy an install keeps is the one the restore and the USB hand-off fall back to."""

    def setUp(self):
        self.printer = Printer(self)
        for name, data in self.printer.sets[VERSION].items():
            (self.printer.update / name).write_bytes(data)
        self.max4 = self.printer.manifest.printer_for_firmware(VERSION)

    def refresh(self):
        return update_folder.refresh_copy(self.printer.paths, self.printer.manifest, self.max4, VERSION,
                                          reporter=None)

    def copy(self) -> dict[str, bytes]:
        copy = update_folder.copy_dir(self.printer.paths)
        return {path.name: path.read_bytes() for path in copy.iterdir()} if copy.is_dir() else {}

    def test_an_install_on_an_intact_folder_keeps_its_set_in_the_hand_offs_format(self):
        self.assertEqual(self.refresh(), "written")
        copy = self.copy()
        self.assertEqual(copy.pop(update_folder.COPY_SET_FILE), f"{VERSION}\n".encode())
        sums = copy.pop(update_folder.SUMS_NAME).decode().splitlines()
        self.assertEqual(copy, self.printer.sets[VERSION])
        self.assertEqual(sorted(sums), sorted(f"{hashlib.sha256(data).hexdigest()} {name}"
                                              for name, data in copy.items()))
        # The copy then restores the folder with no network.
        for path in list(self.printer.update.iterdir()):
            path.unlink()
        self.printer.mirror.archives.clear()
        self.assertEqual(self.printer.restore().source, update_folder.COPY)

    def test_a_folder_matching_no_set_keeps_this_firmwares_copy_and_drops_anothers(self):
        self.refresh()
        written = self.copy()
        (self.printer.update / "QD_MAX4_THR.bin").write_bytes(b"something else")
        self.assertEqual(self.refresh(), "kept")
        self.assertEqual(self.copy(), written)
        # After a QIDI firmware change, a copy for the earlier firmware is no use, and goes.
        (update_folder.copy_dir(self.printer.paths) / update_folder.COPY_SET_FILE).write_text("01.01.07.01\n")
        self.assertEqual(self.refresh(), "removed")
        self.assertEqual(self.copy(), {})


class InstallKeepsTheCopyTests(unittest.TestCase):
    def test_a_finished_install_keeps_the_copy_and_a_dry_run_doesnt(self):
        import contextlib
        from unittest import mock

        from installer.runtime.cli import main
        from installer.tests.helpers import build_env, stock_printer_data

        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run):
                printer_data = stock_printer_data(manifest, VERSION)
                files = {"firmware_manifest.json": (printer_data / "firmware_manifest.json").read_bytes(),
                         "QD_MAX4_MCU.bin": BOARD}
                (printer_data / "QD_MAX4_MCU.bin").write_bytes(BOARD)
                restore_set = RestoreSet(name=VERSION, firmware=VERSION, mirror="mirror/max4", release="r",
                                         archive="QD_MAX4.zip", files=pins(files))
                env = build_env(printer_data, moonraker_url="http://moonraker.invalid")
                with mock.patch("installer.runtime.update_folder.restore_sets", return_value=[restore_set]), \
                        mock.patch("installer.runtime.cli._install_held", return_value=None), \
                        mock.patch("installer.runtime.cli.boot_path.protect"), \
                        mock.patch("installer.runtime.cli.ensure_klipper_ready_for_new_install"), \
                        mock.patch("installer.runtime.cli.install_screen.held",
                                   side_effect=lambda **kwargs: contextlib.nullcontext()), \
                        mock.patch("installer.runtime.cli.repair_installer_ownership"), \
                        mock.patch("installer.runtime.cli.recover_pending_system_optimization"), \
                        mock.patch("installer.runtime.cli.maybe_schedule_recommended_reboot"), \
                        mock.patch("installer.runtime.cli.maybe_schedule_host_reboot"):
                    main(["install", "--yes", "--plain", *(["--dry-run"] if dry_run else [])], bundle_root=REPO_ROOT,
                         environ=env, stream=io.StringIO())
                copy = printer_data / update_folder.COPY_DIRECTORY
                self.assertEqual(copy.is_dir(), not dry_run)
                if not dry_run:
                    self.assertEqual((copy / "QD_MAX4_MCU.bin").read_bytes(), BOARD)
