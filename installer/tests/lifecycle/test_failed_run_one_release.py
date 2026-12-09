"""A step of an install or update that fails after it changed the printer must leave the printer entirely on one release,
with a Klipper that starts. So must a restore of a backup an update made.

On 2026-12-06 a Smart 5's automatic update from 26.12.03.2 failed when a Valve Oil service didn't start. The rollback of
the system changes put back 26.12.03.2's Valve Oil Klipper while the newer release's configuration stayed, and Klipper
stopped on "Section 'vo_box_runout_continue' is not a valid config section". The next automatic run skipped the update
because Klipper wasn't ready, so the printer stayed down until an uninstall and a reinstall.

Each case installs an earlier release, then installs or automatically updates to a later one whose Valve Oil Klipper
modules and services program differ, failing one system change or the services' restart. It checks that every file is
as the earlier release left it, the update check's bundle included, and that Klipper, which here starts only when
Valve Oil's Klipper has every Valve Oil module the configuration loads, is ready.

On 2026-12-09 a Smart 5 updated from 26.12.03.2 to a newer build, then restored the backup the update made. Klipper
stopped on "Section 'vo_box_dry_guard' is not a valid config section", since the restored configuration was 26.12.03.2's
and Valve Oil's Klipper the newer build's. The restored installed state also recorded 26.12.03.2's host files, so every
install after it reported the newer launcher for Valve Oil's Klipper, and the other host files that had changed, as
"modified after install" and left them as they were. The restore cases check both.
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import shutil
import time
import types
import unittest
import urllib.error
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from installer.runtime import auto_update, klipper_tree, safety, status_service, system_optimizations, vo_services
from installer.runtime.auto_update import LOCK_HELD_ENV
from installer.runtime.backup import list_installer_backups
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.errors import InstallerError
from installer.runtime.manifest import load_manifest
from installer.runtime.models import ExtraModuleSpec
from installer.runtime.reporter import PlainReporter
from installer.runtime.restore_helper import run_restore_helper
from installer.runtime.rollback import clear_recovery_sentinel
from installer.runtime.runner import run_install
from installer.runtime.state_file import load_installed_state
from installer.runtime.system_optimizations import SYSTEM_ROOT_ENV, SystemOptimizationError
from installer.tests.helpers import (
    REPO_ROOT,
    as_earlier_releases_wrote_state,
    build_env,
    copy_base_runtime,
    fake_host_run,
    fake_klipper_tree,
    fake_system_root,
    load_source,
    moonraker_urlopen,
    snapshot_tree,
    temp_path,
)

MANIFEST = load_manifest(REPO_ROOT / "installer/package.yaml")
LAUNCHER = load_source("vo_klipper_launch_one_release", klipper_tree.LAUNCHER_PAYLOAD)
FIRMWARE = "01.01.06.03"
EARLIER, LATER = "26.12.03.2", "26.12.06.9"
# The earlier release's build of vo-services, the program Valve Oil's services run from.
EARLIER_PROGRAM = b"\x7fELF" + b"\0" * 60 + vo_services.MARKER + b"\0the earlier release's build\0"
# The later release's own Klipper module, which its configuration loads and the earlier release's Klipper doesn't have.
LATER_MODULE = "klippy/extras/vo_later_release.py"
# A module only the earlier release has, with the section in its macros that loads it, as 26.12.03.2's vo_box_dry_guard.
EARLIER_MODULE = "klippy/extras/vo_earlier_release.py"
EARLIER_SECTION = "vo_earlier_release"
# The services restarting once the system changes are in place, where vo-status doesn't start, as on the Smart 5.
RESTARTS = "restarting services"
# What a run writes that isn't the release: its configuration and host backups, and its logs.
RUN_RECORDS = (f"{MANIFEST.backup.label_prefix}-", f"{system_optimizations.SYSTEM_BACKUP_DIR}/", "logs/")


class _Klipper:
    """Klipper behind the stand-in Moonraker: a start runs what the launcher picks, and is ready only when the tree it
    runs has each Valve Oil module the configuration loads, as installed in QIDI's Klipper with that configuration."""

    def __init__(self, paths, root: Path, modules: tuple[str, ...]):
        self.paths, self.root, self.modules = paths, root, modules
        self.pid, self.state = 100, "ready"
        # Reads of Klipper's state still to answer as while it starts: Moonraker's "Klippy Host not connected".
        self.starting = 0

    def start(self) -> None:
        self.pid += 1
        self.state = "ready" if self.starts() else "error"

    def starts(self) -> bool:
        tree = self.root / klipper_tree.TREE_ROOT.lstrip("/")
        decision = LAUNCHER.decide({
            "qidi_klippy": str(self.root / klipper_tree.QIDI_KLIPPY.lstrip("/")),
            "tree_root": str(tree),
            "printer_data": str(self.paths.printer_data_root),
            "firmware_manifest": str(self.paths.firmware_manifest_path),
            "dropin": str(self.root / klipper_tree.DROPIN_FILE.lstrip("/")),
        })
        running = tree if decision["running"] == "valve_oil" else self.paths.managed_klipper_root
        # Klipper stops on a section of the configuration that no module of the Klipper it runs provides.
        if any(not (running / "klippy/extras" / f"{section}.py").is_file() for section in self.sections()):
            return False
        if decision["running"] != "valve_oil":
            return True
        for module in self.modules:
            loaded = self.paths.managed_klipper_root / module
            if loaded.is_file() and (not (tree / module).is_file() or (tree / module).read_bytes() != loaded.read_bytes()):
                return False
        return True

    def sections(self) -> set[str]:
        """The Valve Oil module sections in the configuration, [vo_name ...], each loading klippy/extras/vo_name.py."""
        found = set()
        for path in self.paths.config_root.rglob("*.cfg"):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("[vo_") and "]" in line:
                    found.add(line[1:line.index("]")].split()[0])
        return found

    def urlopen(self, saved_variables_path: Path):
        moonraker = moonraker_urlopen(saved_variables_path=saved_variables_path)

        def urlopen(request, timeout=0):
            url = getattr(request, "full_url", str(request))
            if self.starting and "/machine/" not in url and "/server/" not in url:
                self.starting -= 1
                if "/printer/info" in url:
                    return _Response({"result": {"state": "startup", "process_id": self.pid}})
                raise urllib.error.HTTPError(url, 503, "Klippy Host not connected", None, None)
            if "/machine/services/restart" in url:
                self.starting = 0
                self.start()
                return moonraker(request, timeout)
            if "/printer/info" in url:
                return _Response({"result": {"state": self.state, "process_id": self.pid}})
            return moonraker(request, timeout)

        return urlopen


class _Response:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self):
        return self._body


class FailedRunOneReleaseTests(unittest.TestCase):
    def _printer(self, *, earlier_module: bool = False):
        """earlier_module: the earlier release also has a Klipper module the later one dropped, and a section in its
        macros that loads it."""
        printer_root = copy_base_runtime(homing_patched=True)
        root = fake_system_root(include_moonraker_cache=True, include_fluidd_bundle=True, include_filament_config=True,
                                include_klipper_box_config=True, include_klipper_print_stats_manager=True,
                                include_klipper_chelper=True, include_nginx_site=True, include_moonraker_asvc=True,
                                include_moonraker_metadata=True, include_qidiclient=True)
        pinned, tree_source = fake_klipper_tree(root, MANIFEST, FIRMWARE)
        self.enterContext(tree_source)
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        env[SYSTEM_ROOT_ENV] = str(root)
        (printer_root / "boot-id").write_text("boot\n", encoding="utf-8")
        env["VO_BOOT_ID_PATH"] = str(printer_root / "boot-id")
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        module = temp_path("vo-later-module-") / "vo_later_release.py"
        module.write_text("# the later release's Klipper module\n", encoding="utf-8")
        earlier = dataclasses.replace(pinned, package=dataclasses.replace(pinned.package, version=EARLIER))
        if earlier_module:
            macros = temp_path("vo-earlier-macros-") / "macros"
            shutil.copytree(REPO_ROOT / "installer" / pinned.install.managed_tree.source, macros)
            (macros / "earlier_release.cfg").write_text(f"[{EARLIER_SECTION}]\n", encoding="utf-8")
            dropped = macros.parent / "vo_earlier_release.py"
            dropped.write_text("# the earlier release's Klipper module, which the later one dropped\n", encoding="utf-8")
            earlier = dataclasses.replace(earlier, install=dataclasses.replace(
                earlier.install,
                managed_tree=dataclasses.replace(earlier.install.managed_tree, source=str(macros)),
                extra_modules=(*earlier.install.extra_modules,
                               ExtraModuleSpec(id="earlier_release", source=str(dropped), destination=EARLIER_MODULE))))
        later = dataclasses.replace(
            pinned, package=dataclasses.replace(pinned.package, version=LATER),
            install=dataclasses.replace(pinned.install, extra_modules=(
                *pinned.install.extra_modules,
                ExtraModuleSpec(id="later_release", source=str(module), destination=LATER_MODULE))))
        modules = tuple(module.destination for module in later.install.extra_modules)
        klipper = _Klipper(paths, root, modules)
        return paths, env, root, earlier, later, klipper

    def _install(self, paths, env, root, manifest, klipper, run=None, stream=None):
        program = EARLIER_PROGRAM if manifest.package.version == EARLIER else vo_services.bundled()
        with mock.patch.object(vo_services, "bundled", return_value=program):
            run_install(paths, manifest, PlainReporter(stream or io.StringIO()), input_stream=io.StringIO(),
                        urlopen=klipper.urlopen(paths.config_root / "saved_variables.cfg"), environ=env,
                        run=run or fake_host_run(root))

    def _release(self, paths, root) -> dict[str, str]:
        """Every file of the printer an install or update may change, by its hash, less the records of its runs."""
        files = {}
        for name, base in (("printer_data", paths.printer_data_root), ("system", root)):
            for relative, data in snapshot_tree(base).items():
                if not relative.startswith(RUN_RECORDS):
                    files[f"{name}/{relative}"] = hashlib.sha256(data).hexdigest()
        return files

    # Each kind of run, and each half of its steps, is a test of its own, so the test runner runs the four at once.
    def test_a_failed_early_system_change_leaves_the_earlier_release(self):
        self._fails_back_to_the_earlier_release("install", half=0)

    def test_a_failed_late_system_change_or_restart_leaves_the_earlier_release(self):
        self._fails_back_to_the_earlier_release("install", half=1)

    def test_a_failed_early_system_change_in_an_automatic_update_leaves_the_earlier_release(self):
        self._fails_back_to_the_earlier_release("automatic update", half=0)

    def test_a_failed_late_system_change_or_restart_in_an_automatic_update_leaves_the_earlier_release(self):
        self._fails_back_to_the_earlier_release("automatic update", half=1)

    def _fails_back_to_the_earlier_release(self, kind: str, *, half: int) -> None:
        """Each step in one half of an install or automatic update of the later release, failing in turn, leaves the
        earlier release; the second half ends with the services' restart."""
        paths, env, root, earlier, later, klipper = self._printer()
        self._install(paths, env, root, earlier, klipper)
        # The earlier release wrote its installed state in YAML only, which the failed update must leave as it was,
        # with no JSON record beside it that release doesn't know.
        as_earlier_releases_wrote_state(paths.printer_data_root / MANIFEST.state_file)
        klipper.start()
        self.assertEqual(klipper.state, "ready")
        before = self._release(paths, root)
        saved = temp_path("vo-earlier-release-")
        for directory, name in ((paths.printer_data_root, "printer_data"), (root, "system")):
            shutil.copytree(directory, saved / name, symlinks=True)

        def earlier_release():
            for directory, name in ((paths.printer_data_root, "printer_data"), (root, "system")):
                shutil.rmtree(directory)
                shutil.copytree(saved / name, directory, symlinks=True)
            klipper.start()

        # The host operations the update runs, in order: each fails once after it ran, with every change before it in
        # place. Last, the services restart after the changes and one doesn't start, as on the Smart 5.
        steps = []
        record = system_optimizations._action_record

        def recording(*, operation_id, **kwargs):
            steps.append(operation_id)
            return record(operation_id=operation_id, **kwargs)

        with mock.patch.object(system_optimizations, "_action_record", recording):
            self._install(paths, env, root, later, klipper)
        self.assertIn(klipper_tree.OPERATION, steps)
        self.assertIn(vo_services.OPERATION, steps)
        failures = [*steps, RESTARTS]
        middle = len(failures) // 2
        for failure in (failures[:middle], failures[middle:])[half]:
            with self.subTest(kind=kind, failure=failure):
                earlier_release()
                failed = []

                def failing_step(*, operation_id, **kwargs):
                    if operation_id == failure and not failed:
                        failed.append(operation_id)
                        raise SystemOptimizationError(f"{operation_id} failed")
                    return record(operation_id=operation_id, **kwargs)

                host_run = fake_host_run(root)

                def failing_start(command, **kwargs):
                    if failure == RESTARTS and not failed and list(command)[-2:] == ["restart", status_service.UNIT]:
                        failed.append(failure)
                        return CompletedProcess(command, 1, stdout="", stderr="Job for vo-status.service failed.")
                    return host_run(command, **kwargs)

                with mock.patch.object(system_optimizations, "_action_record", failing_step):
                    if kind == "install":
                        try:
                            self._install(paths, env, root, later, klipper, run=failing_start)
                        except InstallerError:
                            failed.append("the install")
                    else:
                        failed.extend(self._auto_update(paths, env, root, later, klipper, failing_start))
                self.assertEqual(klipper.state, "ready")
                self.assertTrue(klipper.starts())
                after = self._release(paths, root)
                self.assertEqual(sorted(name for name in {*before, *after} if before.get(name) != after.get(name)), [])
                self.assertEqual(failed, [failure, "the install"])

    def _updated(self):
        """The earlier release installed, with its own launcher for Valve Oil's Klipper, then updated to the later one,
        with the operator's own config/operator.cfg holding "earlier" before the update and "later" after it. Returns
        the printer and the backup the update made."""
        paths, env, root, earlier, later, klipper = self._printer(earlier_module=True)
        operator_file = paths.config_root / "operator.cfg"
        earlier_launcher = klipper_tree.launcher_source() + "# the earlier release's launcher\n"
        with mock.patch.object(klipper_tree, "launcher_source", return_value=earlier_launcher):
            self._install(paths, env, root, earlier, klipper)
        as_earlier_releases_wrote_state(paths.printer_data_root / MANIFEST.state_file)
        operator_file.write_text("earlier\n", encoding="utf-8")
        klipper.start()
        self.assertEqual(klipper.state, "ready")
        self.assertIn(EARLIER_SECTION, klipper.sections())
        self._install(paths, env, root, later, klipper)
        klipper.start()
        self.assertEqual(klipper.state, "ready")
        self.assertNotIn(EARLIER_SECTION, klipper.sections())
        operator_file.write_text("later\n", encoding="utf-8")
        backup = list_installer_backups(paths.printer_data_root, install_label_prefix=MANIFEST.backup.label_prefix)[-1]
        return paths, env, root, later, klipper, backup.path

    def _restore(self, paths, env, root, later, klipper, backup: Path) -> int:
        """restore.sh with the later release's bundle, Klipper running: it stops Klipper and starts it again, and
        Klipper takes a few reads of its state to start, as on the Smart 5."""
        host_run = fake_host_run(root)

        def run(command, **kwargs):
            if list(command)[:3] == ["systemctl", "show", "klipper.service"]:
                return CompletedProcess(command, 0, stdout="ActiveState=active\n")
            result = host_run(command, **kwargs)
            if list(command)[-2:] == ["start", "klipper.service"]:
                klipper.start()
                klipper.starting = 4
            return result

        clock = types.SimpleNamespace(monotonic=time.monotonic, sleep=lambda _seconds: None)
        with mock.patch.object(safety, "time", clock):
            return run_restore_helper(paths, later, stream=io.StringIO(), input_stream=io.StringIO("RESTORE\n"),
                                      backup_path=str(backup), run=run, environ=env,
                                      urlopen=klipper.urlopen(paths.config_root / "saved_variables.cfg"))

    def test_a_restore_across_an_update_starts_klipper_on_one_release_with_the_backups_settings(self):
        """The backup an update made holds the earlier release's configuration, which loads a module the later
        release's Klipper doesn't have. Restored, Klipper starts on the later release's configuration, with the
        operator's own files as the backup holds them."""
        paths, env, root, later, klipper, backup = self._updated()
        self.assertEqual(self._restore(paths, env, root, later, klipper, backup), 0)

        self.assertEqual(klipper.state, "ready")
        self.assertTrue(klipper.starts())
        self.assertNotIn(EARLIER_SECTION, klipper.sections())
        self.assertEqual((paths.config_root / "operator.cfg").read_text(encoding="utf-8"), "earlier\n")
        self.assertEqual(load_installed_state(paths.printer_data_root / MANIFEST.state_file).package_version, LATER)

    def test_a_restore_across_an_update_records_the_host_files_that_are_there(self):
        """The restore leaves the host files the later release installed, so the installed state records them, and
        the next install changes none of them and calls none of them modified after install."""
        paths, env, root, later, klipper, backup = self._updated()
        self.assertEqual(self._restore(paths, env, root, later, klipper, backup), 0)

        state = load_installed_state(paths.printer_data_root / MANIFEST.state_file)
        launcher = root / klipper_tree.LAUNCHER_FILE.lstrip("/")
        outcome = state.system_ledger["outcomes"][klipper_tree.LAUNCHER_OPERATION]["postflight"]["sha256"]
        self.assertEqual(outcome, hashlib.sha256(launcher.read_bytes()).hexdigest())
        before = self._release(paths, root)
        output = io.StringIO()
        self._install(paths, env, root, later, klipper, stream=output)
        self.assertNotIn("after install and was preserved", output.getvalue())
        after = self._release(paths, root)
        self.assertEqual(sorted(name for name in {*before, *after}
                                if name.startswith("system/") and before.get(name) != after.get(name)), [])

    def test_a_restore_of_the_installed_releases_backup_installs_nothing(self):
        """A backup holding the installed release's configuration is put back as it is, with no install after it."""
        paths, env, root, later, klipper, _ = self._updated()
        self._install(paths, env, root, later, klipper)
        backup = list_installer_backups(paths.printer_data_root, install_label_prefix=MANIFEST.backup.label_prefix)[-1]
        operator = paths.config_root / "operator.cfg"
        operator.write_text("after the backup\n", encoding="utf-8")
        with mock.patch("installer.runtime.runner.run_install") as install:
            self.assertEqual(self._restore(paths, env, root, later, klipper, backup.path), 0)
        install.assert_not_called()
        self.assertEqual(operator.read_text(encoding="utf-8"), "later\n")
        self.assertEqual(klipper.state, "ready")

    def test_a_restore_finishing_a_recovery_puts_the_backup_back_exactly(self):
        """With the recovery sentinel a failed install's rollback left, the restore puts its backup back byte for byte
        and installs nothing, so the sentinel clears against the backup."""
        paths, env, root, later, klipper, backup = self._updated()
        paths.recovery_sentinel_path.write_text(f"error: test\nbackup_label: x\nbackup_zip_path: {backup}\n",
                                                encoding="utf-8")
        # The earlier release's configuration halts the later Klipper, which the activation would wait a minute for.
        with mock.patch("installer.runtime.runner.run_install") as install, \
                mock.patch("installer.runtime.restore_helper.maybe_restart_pending_service", return_value=False):
            self.assertEqual(self._restore(paths, env, root, later, klipper, backup), 0)
        install.assert_not_called()
        self.assertTrue(clear_recovery_sentinel(paths.recovery_sentinel_path, printer_data_root=paths.printer_data_root))

    def _auto_update(self, paths, env, root, later, klipper, run) -> list[str]:
        """The earlier release's update check installs the later release's bundle. Returns ["the install"] when that
        failed and the earlier release's bundle is back, for the update check that runs it next."""
        home = temp_path("vo-auto-update-")
        bundle = dataclasses.replace(paths, bundle_root=home / "valve-oil")
        bundle.bundle_root.mkdir()
        (bundle.bundle_root / "release").write_text(EARLIER, encoding="utf-8")

        def extract(_archive, extract_root):
            staged = extract_root / "valve-oil"
            staged.mkdir(parents=True)
            (staged / "install.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (staged / "release").write_text(LATER, encoding="utf-8")

        def installer(command, **kwargs):
            try:
                self._install(paths, {**env, LOCK_HELD_ENV: "1"}, root, later, klipper, run=run)
            except InstallerError:
                return CompletedProcess(command, 1)
            return CompletedProcess(command, 0)

        with mock.patch.object(auto_update, "_download_archive", lambda _url, path, **_kw: path.write_bytes(b"x")), \
                mock.patch.object(auto_update, "_verify_archive_checksum"), \
                mock.patch.object(auto_update, "_extract_validated_archive", extract), \
                mock.patch.object(auto_update, "_bundle_version", return_value=LATER), \
                mock.patch.object(auto_update, "installed_release", return_value=EARLIER):
            try:
                auto_update.run_latest_installer(paths=bundle, archive_url="file:///bundle.tar.gz",
                                                 expected_checksum="a" * 64, urlopen=mock.Mock(), run=installer,
                                                 environ=env)
            except auto_update.AutoUpdateError:
                if (bundle.bundle_root / "release").read_text(encoding="utf-8") == EARLIER:
                    return ["the install"]
        return []


if __name__ == "__main__":
    unittest.main()
