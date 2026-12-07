"""Links an operator or an add-on's installer put in the config folder, such as Shake&Tune's K-ShakeTune folder or a
linked macro file, are part of the operator's config.

The config backup refused any link but QIDI's vendor ones with "Runtime tree contains a symlink", so an install,
update, automatic update or uninstall on such a printer stopped before changing anything, and a QIDI firmware update
went on without a backup. A backup now holds each link as a link, with the text it points to and nothing it points to,
and a restore or a rollback makes the same link again.
"""
from __future__ import annotations

import io
import os
import stat
import unittest
import zipfile
from pathlib import Path

from installer.runtime.backup import (
    BackupArchiveError,
    ConfigLink,
    create_config_backup,
    load_backup_snapshot,
    restore_backup_snapshot,
    snapshot_runtime_tree,
)
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.rollback import RollbackJournal
from installer.runtime.runner import run_install
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import (
    REPO_ROOT,
    build_env,
    homing_fixture_bytes,
    moonraker_urlopen,
    stock_printer_data,
    temp_path,
)

FIRMWARE = "01.01.06.03"


def _links(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): os.readlink(path)
            for path in sorted(root.rglob("*")) if path.is_symlink()}


class ConfigLinkTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_path("vo-config-links-")
        self.printer_data = self.root / "printer_data"
        self.config = self.printer_data / "config"
        self.config.mkdir(parents=True)
        (self.config / "printer.cfg").write_text("[include K-ShakeTune/*.cfg]\n[printer]\n", encoding="utf-8")
        self.checkout = self.root / "klippain_shaketune"
        (self.checkout / "macros").mkdir(parents=True)
        (self.checkout / "macros/belts.cfg").write_text("[gcode_macro BELTS]\n", encoding="utf-8")
        (self.checkout / "extra.cfg").write_text("[gcode_macro EXTRA]\n", encoding="utf-8")
        # A linked folder, a linked file in a subfolder, a link to nothing, and QIDI's vendor link.
        (self.config / "K-ShakeTune").symlink_to(self.checkout / "macros")
        (self.config / "macros").mkdir()
        (self.config / "macros/extra.cfg").symlink_to("../../../klippain_shaketune/extra.cfg")
        (self.config / "gone.cfg").symlink_to(self.root / "removed.cfg")
        (self.config / "KAMP").symlink_to(self.root / "Klipper-Adaptive-Meshing-Purging/Configuration")
        self.operator_links = {
            "K-ShakeTune": str(self.checkout / "macros"),
            "gone.cfg": str(self.root / "removed.cfg"),
            "macros/extra.cfg": "../../../klippain_shaketune/extra.cfg",
        }

    def _backup(self) -> Path:
        return create_config_backup(printer_data_root=self.printer_data, source_directory="config",
                                    backup_label="vo-config-links")

    def test_a_backup_holds_each_link_as_a_link_and_nothing_it_points_to(self):
        backup = self._backup()

        with zipfile.ZipFile(backup) as archive:
            names = set(archive.namelist())
            links = {info.filename: archive.read(info).decode() for info in archive.infolist()
                     if stat.S_ISLNK(info.external_attr >> 16)}
        self.assertEqual(links, {f"config/{name}": target for name, target in self.operator_links.items()})
        self.assertIn("config/printer.cfg", names)
        self.assertNotIn("config/K-ShakeTune/belts.cfg", names)
        self.assertNotIn("config/KAMP", names)
        snapshot = load_backup_snapshot(backup_zip_path=backup, source_directory="config")
        self.assertEqual(snapshot["config/K-ShakeTune"], ConfigLink(str(self.checkout / "macros")))
        self.assertEqual(snapshot, snapshot_runtime_tree(printer_data_root=self.printer_data,
                                                         source_directory="config"))

    def test_a_restore_makes_the_same_links_and_keeps_the_vendor_link_in_place(self):
        backup = self._backup()
        for name in self.operator_links:
            (self.config / name).unlink()
        (self.config / "gone.cfg").write_text("a file where the link was\n", encoding="utf-8")

        restored = restore_backup_snapshot(backup_zip_path=backup, printer_data_root=self.printer_data,
                                           source_directory="config")

        self.assertEqual(_links(self.config), {**self.operator_links, "KAMP": os.readlink(self.config / "KAMP")})
        self.assertEqual(restored, snapshot_runtime_tree(printer_data_root=self.printer_data,
                                                         source_directory="config"))
        self.assertEqual((self.config / "K-ShakeTune/belts.cfg").read_text(encoding="utf-8"), "[gcode_macro BELTS]\n")

    def test_a_backup_that_puts_a_file_inside_a_link_is_refused_before_anything_is_written(self):
        outside = self.root / "outside"
        outside.mkdir()
        for members in (
            # The link first, then a file through it.
            (("config/printer.cfg", None), ("config/dir", str(outside)), ("config/dir/planted.cfg", None)),
            # The file first, then a link through it.
            (("config/printer.cfg", None), ("config/dir/planted.cfg", None), ("config/dir", str(outside))),
            # A link inside another link.
            (("config/printer.cfg", None), ("config/dir", str(outside)), ("config/dir/planted", "/etc")),
        ):
            with self.subTest(members=[name for name, _ in members]):
                crafted = self.root / "crafted.zip"
                with zipfile.ZipFile(crafted, "w") as archive:
                    for name, target in members:
                        if target is None:
                            archive.writestr(name, "[printer]\n")
                        else:
                            info = zipfile.ZipInfo(name)
                            info.create_system = 3
                            info.external_attr = (stat.S_IFLNK | 0o777) << 16
                            archive.writestr(info, target)
                before = snapshot_runtime_tree(printer_data_root=self.printer_data, source_directory="config")

                with self.assertRaises(BackupArchiveError):
                    restore_backup_snapshot(backup_zip_path=crafted, printer_data_root=self.printer_data,
                                            source_directory="config")

                self.assertEqual(list(outside.iterdir()), [])
                self.assertEqual(snapshot_runtime_tree(printer_data_root=self.printer_data,
                                                       source_directory="config"), before)

    def test_a_rollback_puts_links_back_as_links_without_touching_what_they_point_to(self):
        journal = RollbackJournal(self.printer_data / "recovery", printer_data_root=self.printer_data)
        journal.track_tree(self.config)
        before = snapshot_runtime_tree(printer_data_root=self.printer_data, source_directory="config")
        (self.config / "K-ShakeTune").unlink()
        (self.config / "K-ShakeTune").mkdir()
        (self.config / "K-ShakeTune/belts.cfg").write_text("a copy\n", encoding="utf-8")
        (self.config / "macros/extra.cfg").unlink()
        (self.config / "macros/extra.cfg").write_text("a copy\n", encoding="utf-8")
        (self.config / "gone.cfg").unlink()
        (self.config / "new.cfg").symlink_to(self.root / "elsewhere.cfg")

        journal.rollback()

        self.assertEqual(snapshot_runtime_tree(printer_data_root=self.printer_data, source_directory="config"), before)
        self.assertEqual(_links(self.config), {**self.operator_links, "KAMP": os.readlink(self.config / "KAMP")})
        self.assertEqual((self.checkout / "macros/belts.cfg").read_text(encoding="utf-8"), "[gcode_macro BELTS]\n")
        self.assertEqual((self.checkout / "extra.cfg").read_text(encoding="utf-8"), "[gcode_macro EXTRA]\n")


class InstallWithConfigLinksTests(unittest.TestCase):
    def test_install_and_uninstall_run_with_links_in_the_config_folder_and_keep_them(self):
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        printer_root = stock_printer_data(manifest, FIRMWARE, homing=homing_fixture_bytes(FIRMWARE))
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=build_env(
            printer_root, moonraker_url="http://moonraker.invalid/printer/objects/query?print_stats"))
        macros = printer_root.parent / "my_macros"
        macros.mkdir()
        (macros / "park.cfg").write_text("[gcode_macro MY_PARK]\ngcode:\n", encoding="utf-8")
        (paths.config_root / "my_macros").symlink_to(macros)
        (paths.config_root / "park.cfg").symlink_to("my_macros/park.cfg")
        links = {"my_macros": str(macros), "park.cfg": "my_macros/park.cfg"}
        urlopen = moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg")

        install = run_install(paths, manifest, PlainReporter(io.StringIO()), urlopen=urlopen)

        assert install.backup_zip_path is not None
        snapshot = load_backup_snapshot(backup_zip_path=install.backup_zip_path, source_directory="config")
        self.assertEqual({name: snapshot[f"config/{name}"] for name in links},
                         {name: ConfigLink(target) for name, target in links.items()})
        self.assertEqual({name: os.readlink(paths.config_root / name) for name in links}, links)

        compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
        run_uninstall(paths, manifest, compatibility, PlainReporter(io.StringIO()), input_stream=io.StringIO("Y\n"),
                      urlopen=urlopen)

        self.assertEqual({name: os.readlink(paths.config_root / name) for name in links}, links)
        self.assertEqual((macros / "park.cfg").read_text(encoding="utf-8"), "[gcode_macro MY_PARK]\ngcode:\n")


if __name__ == "__main__":
    unittest.main()
