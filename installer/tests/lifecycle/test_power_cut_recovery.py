"""A power cut, or the SSH session closing, can stop an install or uninstall anywhere. The next run must always be
able to finish: the printer is never left where every install and uninstall refuses to go on.

PowerCutRecoveryTests stop a run in a child process with os._exit at a chosen moment, with no rollback, cleanup, or
finally block, as a power cut does, then run what the operator would run next and check the printer ends as QIDI's.
That keeps every write the kernel hadn't flushed. UnflushedPowerCutTests also lose those, as the printer's file system
does (openspec/observations/qidi-platform.md), for the steps that put a bundle in ~/valve-oil and move the macros
folder to its Valve Oil name.
"""
from __future__ import annotations

import builtins
import dataclasses
import io
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from installer.runtime import auto_update, bootstrap, bundle_swap, earlier_names, klipper_cfg, runner
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.errors import UnfinishedInstallError
from installer.runtime.legacy_manual_install import INSTALL_STARTED_FILE, REPLACED_SECTIONS_FILE
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.runtime.state_file import load_installed_state, state_paths, write_installed_state
from installer.runtime.system_optimizations import (
    KEPT_LEDGER_FILE,
    SYSTEM_JOURNAL,
    SYSTEM_ROOT_ENV,
    recover_pending_system_optimization,
)
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import (
    without_klipper_tree_refusal,
    REPO_ROOT,
    build_env,
    copy_base_runtime,
    fake_host_run,
    fake_system_root,
    homing_fixture_bytes,
    moonraker_urlopen,
    stock_printer_data,
    temp_path,
)

MANIFEST = load_manifest(REPO_ROOT / "installer/package.yaml")
COMPATIBILITY = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
SENSOR = "filament_switch_sensor filament_switch_sensor"
MESH = "gcode_macro BED_MESH_CALIBRATE"


def _written(name: str):
    """The moment just after a file called `name` is in place."""
    return lambda path, landed: landed and Path(path).name == name


def _about_to_write(name: str):
    """The moment just before a file called `name` is put in place or removed."""
    return lambda path, landed: not landed and Path(path).name == name


@without_klipper_tree_refusal
class PowerCutRecoveryTests(unittest.TestCase):
    def _printer(self):
        printer_root = copy_base_runtime()
        root = fake_system_root(include_moonraker_cache=True, include_fluidd_bundle=True, include_filament_config=True,
                                include_klipper_box_config=True, include_klipper_print_stats_manager=True,
                                include_klipper_chelper=True, include_nginx_site=True, include_moonraker_asvc=True,
                                include_moonraker_metadata=True, include_qidiclient=True)
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        env[SYSTEM_ROOT_ENV] = str(root)
        (printer_root / "boot-id").write_text("boot\n", encoding="utf-8")
        env["VO_BOOT_ID_PATH"] = str(printer_root / "boot-id")
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        return paths, env, root

    def _urlopen(self, paths):
        return moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg")

    def _recover(self, paths, env, root):
        # What the CLI does before every install and uninstall.
        recover_pending_system_optimization(paths=paths, manifest=MANIFEST, reporter=PlainReporter(io.StringIO()),
                                            input_stream=io.StringIO(), environ=env, run=fake_host_run(root),
                                            urlopen=self._urlopen(paths))

    def _install(self, paths, env, root):
        self._recover(paths, env, root)
        run_install(paths, MANIFEST, PlainReporter(io.StringIO()), input_stream=io.StringIO("yes\nno\nno\n"),
                    urlopen=self._urlopen(paths), environ=env, run=fake_host_run(root))

    def _uninstall(self, paths, env, root):
        self._recover(paths, env, root)
        run_uninstall(paths, MANIFEST, COMPATIBILITY, PlainReporter(io.StringIO()), input_stream=io.StringIO("Y\nY\n"),
                      urlopen=self._urlopen(paths), environ=env, run=fake_host_run(root))

    def _cut(self, run, moment) -> None:
        """Run `run` in a child stopped dead at `moment`; fail unless the moment came."""
        pid = os.fork()
        if pid == 0:
            try:
                devnull = os.open(os.devnull, os.O_WRONLY)
                os.dup2(devnull, 1)
                os.dup2(devnull, 2)
                _stop_at(moment)
                run()
            finally:
                os._exit(3)  # the run ended, or failed, before the moment
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 77, "the run never reached the moment")

    def _assert_stock(self, paths, stock_homing: bytes) -> None:
        text = (paths.config_root / "printer.cfg").read_text(encoding="utf-8")
        self.assertNotIn("[include vo-macros/*.cfg]", text)
        self.assertTrue(klipper_cfg.has_section(text, SENSOR))
        self.assertEqual((paths.managed_klipper_root / "klippy/extras/homing.py").read_bytes(), stock_homing)
        self.assertFalse(any(path.exists() for path in state_paths(paths.printer_data_root / MANIFEST.state_file)))
        self.assertFalse((paths.printer_data_root / SYSTEM_JOURNAL).exists())
        self.assertFalse((paths.printer_data_root / INSTALL_STARTED_FILE).exists())
        self.assertFalse((paths.printer_data_root / KEPT_LEDGER_FILE).exists())
        self.assertFalse(paths.host_reboot_marker_path.exists())
        self.assertFalse(paths.restart_marker_path.exists())

    def test_the_next_install_finishes_an_install_stopped_anywhere(self):
        moments = {
            "before anything is changed": _written(INSTALL_STARTED_FILE),
            "after the Klipper restart was recorded": _written(".vo_klipper_restart_required"),
            "after printer.cfg was changed": _written("printer.cfg"),
            # The state's YAML copy is written first, then the JSON record.
            "before the state was written": _about_to_write(Path(MANIFEST.state_file).with_suffix(".yaml").name),
            "between the state's copy and its record": _written(Path(MANIFEST.state_file).with_suffix(".yaml").name),
            "during the system changes": _written(SYSTEM_JOURNAL),
        }
        for name, moment in moments.items():
            with self.subTest(name):
                paths, env, root = self._printer()
                stock_homing = (paths.managed_klipper_root / "klippy/extras/homing.py").read_bytes()
                self._cut(lambda: self._install(paths, env, root), moment)
                if name not in ("before anything is changed", "between the state's copy and its record",
                                "during the system changes"):
                    # Uninstall can't undo a new install that has no state yet, and says to finish it first.
                    with self.assertRaises(UnfinishedInstallError):
                        self._uninstall(paths, env, root)
                self._install(paths, env, root)
                self._uninstall(paths, env, root)
                self._assert_stock(paths, stock_homing)

    def test_the_next_uninstall_finishes_an_uninstall_stopped_anywhere(self):
        state = Path(MANIFEST.state_file).name
        moments = {
            "after the macros were removed": lambda path, landed: landed and Path(path).name == "vo-macros",
            "during the system restore": _written(SYSTEM_JOURNAL),
            "before the state was removed": _about_to_write(state),
            # Only the kept copy of the host changes' record is left to undo them.
            "after the state was removed": lambda path, landed: landed and Path(path).name == state
            and not os.path.lexists(path),
        }
        for name, moment in moments.items():
            with self.subTest(name):
                paths, env, root = self._printer()
                stock_homing = (paths.managed_klipper_root / "klippy/extras/homing.py").read_bytes()
                self._install(paths, env, root)
                self._cut(lambda: self._uninstall(paths, env, root), moment)
                self._uninstall(paths, env, root)
                self._assert_stock(paths, stock_homing)

    def _mesh_printer(self, firmware: str, name: str):
        """A stock printer without the host changes, and its file holding QIDI's adaptive mesh."""
        printer_root = stock_printer_data(MANIFEST, firmware, homing=homing_fixture_bytes("01.01.06.04"))
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT,
                                      environ=build_env(printer_root, moonraker_url="http://moonraker.invalid"))
        return paths, paths.config_root / "klipper-macros-qd" / name

    def _install_config(self, paths) -> None:
        run_install(paths, MANIFEST, PlainReporter(io.StringIO()), urlopen=self._urlopen(paths))

    def _uninstall_config(self, paths) -> None:
        run_uninstall(paths, MANIFEST, COMPATIBILITY, PlainReporter(io.StringIO()), input_stream=io.StringIO("Y\n"),
                      urlopen=self._urlopen(paths))
        self.assertFalse((paths.printer_data_root / REPLACED_SECTIONS_FILE).exists())

    def test_an_adaptive_mesh_deleted_before_a_power_cut_comes_back_at_uninstall(self):
        # The cut came after QIDI's BED_MESH_CALIBRATE was deleted and before the state recorded it. The next install
        # took it for one the operator had removed, and uninstall left the printer without it.
        for firmware, name in (("01.01.06.04", "bed_mesh.cfg"), ("q2-01.01.03.04", "KAMP_Settings.cfg")):
            for case in ("QIDI's", "edited", "update"):
                with self.subTest(firmware=firmware, case=case):
                    paths, macros = self._mesh_printer(firmware, name)
                    text = macros.read_text(encoding="utf-8")
                    if case == "edited":
                        body = klipper_cfg.section_copies(text, MESH)
                        text = text.replace(body, body.replace("gcode:", "variable_mine: 1\ngcode:", 1), 1)
                        macros.write_text(text, encoding="utf-8")
                    before = klipper_cfg.section_copies(text, MESH)
                    self.assertIsNotNone(before)
                    if case == "update":
                        # From a release that left QIDI's adaptive mesh in place, so its state doesn't name it.
                        self._install_config(paths)
                        macros.write_text(text, encoding="utf-8")
                        state_path = paths.printer_data_root / MANIFEST.state_file
                        state = load_installed_state(state_path)
                        write_installed_state(state_path, dataclasses.replace(state, patch_ledger=tuple(
                            entry for entry in state.patch_ledger if entry.section != MESH)))

                    self._cut(lambda: self._install_config(paths),
                              lambda path, landed: landed and Path(path) == macros)
                    self.assertFalse(klipper_cfg.has_section(macros.read_text(encoding="utf-8"), MESH))
                    # The next run may be cut too.
                    self._cut(lambda: self._install_config(paths),
                              _about_to_write(Path(MANIFEST.state_file).with_suffix(".yaml").name))
                    self._install_config(paths)
                    self.assertFalse(klipper_cfg.has_section(macros.read_text(encoding="utf-8"), MESH))
                    self.assertFalse((paths.printer_data_root / REPLACED_SECTIONS_FILE).exists())
                    self._uninstall_config(paths)
                    self.assertEqual(klipper_cfg.section_copies(macros.read_text(encoding="utf-8"), MESH), before)

    def test_an_adaptive_mesh_the_operator_removed_after_a_failed_install_stays_removed(self):
        paths, macros = self._mesh_printer("01.01.06.04", "bed_mesh.cfg")
        stock = macros.read_bytes()
        with mock.patch.object(runner, "verify_install_postflight", side_effect=OSError("disk")), \
                self.assertRaises(OSError):
            self._install_config(paths)
        self.assertEqual(macros.read_bytes(), stock)
        macros.write_text(klipper_cfg.delete_section_copies(macros.read_text(encoding="utf-8"), MESH), encoding="utf-8")

        self._install_config(paths)
        self._uninstall_config(paths)

        self.assertFalse(klipper_cfg.has_section(macros.read_text(encoding="utf-8"), MESH))


class PowerCut(BaseException):
    """Power went at this point. Not an Exception, so the run's own handlers don't take it for a failure."""


class _Disk:
    """What a power cut keeps under `root`: what was there when the run started, and since then only what was flushed.
    A file whose data wasn't fsynced or synced since it was written comes back empty, and a folder comes back with its
    entries as at its last flush, so a rename or removal not flushed in its folder is undone. os.sync() flushes
    everything. Power goes at the `cut_at`th flush, counting from 0; with None it never does."""

    def __init__(self, root: Path, cut_at: int | None = None):
        self.root, self.cut_at, self.flushes, self.cut = root, cut_at, 0, False
        self.folders: dict[int, dict[str, tuple[int, str, str | None]]] = {}
        self.files: dict[int, bytes] = {}
        self._keep_all()
        self.root_inode = os.lstat(root).st_ino

    def _flushing(self) -> bool:
        """Whether this flush lands; power goes instead at the `cut_at`th. The disk here is the model, so the real
        flush is left out, which would only slow the test."""
        if self.cut:
            return False
        if self.flushes == self.cut_at:
            self.cut = True
            raise PowerCut
        self.flushes += 1
        return True

    def sync(self) -> None:
        if self._flushing():
            self._keep_all()

    def fsync(self, fd: int) -> None:
        if not self._flushing():
            return
        inode = os.fstat(fd).st_ino
        for path in self._paths():
            if os.lstat(path).st_ino == inode:
                self._keep(path)
                return

    def _paths(self):
        for directory, dirnames, filenames in os.walk(self.root):
            yield Path(directory)
            yield from (Path(directory, name) for name in dirnames + filenames)

    def _keep_all(self) -> None:
        for path in self._paths():
            self._keep(path)

    def _keep(self, path: Path) -> None:
        info = os.lstat(path)
        if stat.S_ISDIR(info.st_mode):
            self.folders[info.st_ino] = {
                entry.name: (entry.inode(), "link" if entry.is_symlink() else "dir" if entry.is_dir() else "file",
                             os.readlink(entry.path) if entry.is_symlink() else None)
                for entry in os.scandir(path)}
        elif stat.S_ISREG(info.st_mode):
            self.files[info.st_ino] = path.read_bytes()

    def after_the_cut(self, into: Path) -> Path:
        """Write what came back at `into`, the folder `root` was, and return it."""
        def build(inode: int, path: Path) -> None:
            path.mkdir()
            for name, (child, kind, link) in self.folders.get(inode, {}).items():
                if kind == "link":
                    os.symlink(link, path / name)
                elif kind == "dir":
                    build(child, path / name)
                else:
                    (path / name).write_bytes(self.files.get(child, b""))

        build(self.root_inode, into)
        return into


def _tree(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _bundle(path: Path, release: str) -> dict[str, bytes]:
    """A small bundle whose update check and installer say which release they are."""
    files = {
        "auto-update.sh": f"#!/bin/sh\necho update check {release}\n".encode(),
        "install.sh": f"#!/bin/sh\necho installer {release} \"$@\"\n".encode(),
        "installer/package.yaml": f"package:\n  version: {release}\n".encode(),
        "installer/runtime/bundle_swap.py": f"# release {release}\n".encode(),
    }
    for name, data in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    return files


def _exchange(first: Path, second: Path) -> bool:
    """renameat2(RENAME_EXCHANGE), which macOS lacks, as three renames with no flush between them."""
    middle = Path(first).with_name(Path(first).name + ".exchange")
    os.rename(first, middle)
    os.rename(second, first)
    os.rename(middle, second)
    return True


class UnflushedPowerCutTests(unittest.TestCase):
    """A cut at each flush of a run, losing what wasn't flushed, then the next run."""

    def _cut_everywhere(self, setup, run, check) -> int:
        """For each fsync or sync `run` makes, a fresh `setup()` (returning the folder the disk covers and the run's
        arguments), `run` cut there, and `check` on what came back; then once more uncut. Returns how many cuts."""
        cut_at = 0
        while True:
            root, arguments = setup()
            disk = _Disk(root, cut_at)
            with mock.patch.object(os, "fsync", disk.fsync), mock.patch.object(os, "sync", disk.sync):
                try:
                    run(*arguments)
                except PowerCut:
                    pass
                except Exception:
                    if not disk.cut:
                        raise
            name = f"cut at flush {cut_at}" if disk.cut else "no cut"
            with self.subTest(name):
                check(disk.after_the_cut(temp_path("power-cut-") / root.name), cut=disk.cut)
            if not disk.cut:
                return cut_at
            cut_at += 1

    def _home(self, *, installed: bool = True) -> tuple[Path, Path, dict[str, bytes] | None]:
        home = temp_path("power-cut-home-") / "qidi"
        (home / "printer_data").mkdir(parents=True)
        old = None
        if installed:
            (home / "valve-oil").mkdir()
            old = _bundle(home / "valve-oil", "1")
        return home, home / "valve-oil", old

    def _assert_one_release(self, home: Path, releases) -> None:
        """~/valve-oil holds one whole release, whose update check and installer run, and the next run leaves nothing
        else beside it."""
        bundle = home / "valve-oil"
        if None in releases and not bundle.exists():
            # Nothing was installed before, and nothing is yet.
            with mock.patch.object(bundle_swap, "_alive", return_value=False):
                bundle_swap.remove_leftovers(bundle)
            self.assertEqual(sorted(path.name for path in home.iterdir()), ["printer_data"])
            return
        self.assertIn(_tree(bundle), [release for release in releases if release is not None])
        before = _tree(bundle)
        version = before["installer/package.yaml"].decode().split()[-1]
        # The update check and uninstall run from it.
        for command, says in ((["auto-update.sh"], f"update check {version}"),
                              (["install.sh", "--uninstall"], f"installer {version} --uninstall")):
            result = subprocess.run(["/bin/sh", str(bundle / command[0]), *command[1:]], capture_output=True, text=True,
                                    timeout=30)
            self.assertEqual(result.stdout.strip(), says)
        # After a cut, no process from before it runs.
        with mock.patch.object(bundle_swap, "_alive", return_value=False):
            bundle_swap.remove_leftovers(bundle)
        self.assertEqual(_tree(bundle), before)
        self.assertEqual(sorted(path.name for path in home.iterdir() if path.name != ".cache"), ["printer_data", "valve-oil"])

    def test_the_usb_launcher_and_install_latest_leave_one_whole_release(self):
        # Both run bundle_swap.py from the bundle they unpacked beside ~/valve-oil.
        for exchange in (True, False):
            for installed in (True, False):
                releases = []

                def setup():
                    home, target, old = self._home(installed=installed)
                    # Named for the launcher's shell, which runs until bundle_swap.py ends.
                    stage = home / f".valve-oil.swap-{os.getppid()}-unpack" / "valve-oil"
                    stage.mkdir(parents=True)
                    releases[:] = [old, _bundle(stage, "2")]
                    return home, (stage, target)

                with self.subTest(exchange=exchange, installed=installed), \
                        mock.patch.object(bundle_swap, "exchange_paths", _exchange if exchange else lambda *_: False):
                    cuts = self._cut_everywhere(
                        setup, lambda stage, target: self.assertEqual(bundle_swap.main([str(stage), str(target)]), 0),
                        lambda home, cut: self._assert_one_release(home, releases if cut else releases[1:]))
                    self.assertGreater(cuts, 1)

    def test_a_bundle_copied_into_the_home_folder_leaves_one_whole_release(self):
        # An install run from anywhere else copies its bundle to ~/valve-oil (bootstrap.copy_bundle).
        releases = []
        owner = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())

        def setup():
            home, target, old = self._home()
            source = temp_path("power-cut-source-") / "valve-oil"
            source.mkdir()
            releases[:] = [old, _bundle(source, "2")]
            return home, (source, target)

        self._cut_everywhere(setup, lambda source, target: bootstrap.copy_bundle(source, target, owner),
                             lambda home, cut: self._assert_one_release(home, releases if cut else releases[1:]))

        # install.sh runs bootstrap.py as a script, as root, which loads bundle_swap.py without compiling into the bundle.
        runtime = temp_path("power-cut-bootstrap-")
        for name in ("bootstrap.py", "bundle_swap.py"):
            (runtime / name).write_bytes((REPO_ROOT / "installer/runtime" / name).read_bytes())
        script = "import runpy, sys; print(runpy.run_path(sys.argv[1])['_bundle_swap']().__name__)"
        result = subprocess.run([sys.executable, "-I", "-S", "-c", script, str(runtime / "bootstrap.py")],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.stdout.strip(), "bundle_swap", result.stderr)
        self.assertEqual(sorted(path.name for path in runtime.iterdir()), ["bootstrap.py", "bundle_swap.py"])

    def test_an_update_leaves_one_whole_release_whether_its_installer_succeeds_or_fails(self):
        # Auto-update and Update now: a failed installer puts the previous bundle back.
        from installer.runtime.cli import resolve_runtime_paths

        for returncode in (0, 1):
            releases = []

            def setup():
                home, target, old = self._home()
                new = {}

                def extract(_archive, extract_root):
                    (extract_root / "valve-oil").mkdir(parents=True)
                    new.update(_bundle(extract_root / "valve-oil", "2"))

                releases[:] = [old, new]
                paths = resolve_runtime_paths(bundle_root=target,
                                              environ={"VO_PRINTER_DATA_ROOT": str(home / "printer_data")})
                return home, (paths, extract)

            def run(paths, extract):
                with mock.patch.object(auto_update, "_download_archive",
                                       side_effect=lambda _url, archive, **_: archive.write_bytes(b"archive")), \
                        mock.patch.object(auto_update, "_verify_archive_checksum"), \
                        mock.patch.object(auto_update, "_extract_validated_archive", side_effect=extract):
                    try:
                        auto_update.run_latest_installer(
                            paths=paths, archive_url="https://example.invalid/valve-oil.tar.gz",
                            expected_checksum="a" * 64, urlopen=mock.Mock(), environ={},
                            run=lambda *_args, **_kwargs: subprocess.CompletedProcess([], returncode))
                    except auto_update.AutoUpdateError:
                        if not returncode:
                            raise

            with self.subTest(installer_exit=returncode):
                self._cut_everywhere(
                    setup, run,
                    lambda home, cut: self._assert_one_release(home, releases if cut or returncode else releases[1:]))

    def test_the_next_run_puts_back_a_bundle_left_aside_between_two_renames(self):
        # Without an exchange, a journal commit between the two renames can leave only the old tree, aside.
        home, target, old = self._home()
        aside = target.with_name(".valve-oil.swap-999999999-old")
        os.rename(target, aside)
        (home / ".valve-oil.swap-999999999-new").mkdir()
        bundle_swap.remove_leftovers(target)
        self.assertEqual(_tree(target), old)
        self.assertEqual(sorted(path.name for path in home.iterdir()), ["printer_data", "valve-oil"])

    def test_the_macros_move_leaves_printer_cfg_including_a_folder_that_is_there(self):
        # Releases before 26.11.22.3 named the folder tltg-optimized-macros.
        from installer.runtime.cli import resolve_runtime_paths

        printer_cfg = "[include printer_base.cfg]\n%s\n\n[printer]\nkinematics: corexy\n"

        def setup():
            root = temp_path("power-cut-names-") / "printer_data"
            (root / earlier_names.EARLIER_MACROS).mkdir(parents=True)
            (root / earlier_names.EARLIER_MACROS / "macros.cfg").write_text("[gcode_macro VO]\n", encoding="utf-8")
            (root / "config/printer.cfg").write_text(printer_cfg % earlier_names.EARLIER_INCLUDE, encoding="utf-8")
            paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ={"VO_PRINTER_DATA_ROOT": str(root)})
            return root, (paths,)

        def check(root, cut):
            text = (root / "config/printer.cfg").read_text(encoding="utf-8")
            included = [folder for include, folder in ((earlier_names.EARLIER_INCLUDE, earlier_names.EARLIER_MACROS),
                                                       (earlier_names.INCLUDE, earlier_names.MACROS))
                        if include in text.splitlines() and (root / folder / "macros.cfg").is_file()]
            self.assertEqual(len(included), 1, text)
            self.assertEqual((root / included[0] / "macros.cfg").read_text(encoding="utf-8"), "[gcode_macro VO]\n")
            # The next run finishes the move.
            paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ={"VO_PRINTER_DATA_ROOT": str(root)})
            earlier_names.migrate_printer_data(paths)
            self.assertEqual((root / "config/printer.cfg").read_text(encoding="utf-8"), printer_cfg % earlier_names.INCLUDE)
            self.assertFalse((root / earlier_names.EARLIER_MACROS).exists())
            self.assertTrue((root / earlier_names.MACROS / "macros.cfg").is_file())

        self.assertGreater(self._cut_everywhere(setup, earlier_names.migrate_printer_data, check), 3)

    def test_the_next_run_rewrites_the_paths_the_moved_state_records(self):
        # A cut after the state moved to its Valve Oil name and before the paths in it were rewritten left no earlier
        # name, so no later run rewrote them and uninstall couldn't read the state.
        earlier = (f"id: {earlier_names.PACKAGE_ID[0]}\n"
                   "unit: /etc/systemd/system/tltg-status.service\n")
        current = (f"id: {earlier_names.PACKAGE_ID[1]}\n"
                   "unit: /etc/systemd/system/vo-status.service\n")

        def setup():
            root = temp_path("power-cut-names-") / "printer_data"
            (root / "config").mkdir(parents=True)
            (root / "config/tltg_optimized_state.yaml").write_text(earlier, encoding="utf-8")
            paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ={"VO_PRINTER_DATA_ROOT": str(root)})
            return root, (paths,)

        def check(root, cut):
            paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ={"VO_PRINTER_DATA_ROOT": str(root)})
            earlier_names.migrate_when_free(paths)
            self.assertEqual((root / "config/vo_state.yaml").read_text(encoding="utf-8"), current)
            self.assertFalse((root / "config/tltg_optimized_state.yaml").exists())
            self.assertFalse(earlier_names.earlier_names_present(paths))

        self.assertGreater(self._cut_everywhere(setup, earlier_names.migrate_printer_data, check), 1)


def _stop_at(moment) -> None:
    """Make every file change check `moment` before and after it lands, and stop the process when it says so."""
    def check(path, landed):
        if moment(os.fspath(path), landed):
            os._exit(77)

    def around(function, target_of):
        def wrapped(*args, **kwargs):
            target = target_of(*args)
            check(target, False)
            result = function(*args, **kwargs)
            check(target, True)
            return result
        return wrapped

    for name, target_of in (("replace", lambda src, dst, *_: dst), ("rename", lambda src, dst, *_: dst),
                            ("unlink", lambda path, *_: path), ("remove", lambda path, *_: path),
                            ("rmdir", lambda path, *_: path)):
        setattr(os, name, around(getattr(os, name), target_of))
    real_open = builtins.open

    def opener(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, bytes, os.PathLike)) and any(flag in mode for flag in "wax+"):
            check(file, False)
        return real_open(file, mode, *args, **kwargs)

    builtins.open = opener
    io.open = opener


if __name__ == "__main__":
    unittest.main()
