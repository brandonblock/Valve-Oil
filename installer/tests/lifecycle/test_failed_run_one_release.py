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

Printers a restore by a release before 26.12.06.1 already left that way need the next install to repair those records:
a host file that is byte for byte what some Valve Oil build wrote there is Valve Oil's again, recorded as it is and
replaced by the installing build's, and uninstall then puts QIDI's originals back. A file that matches no build stays
the operator's. The stale record cases check both.

On 2026-12-20 a Plus 5 whose kernel had held about 250 MB for days ran out of memory twice during an update, and the
kernel stopped the installer partway through System changes (#837). An update on a printer short of memory must not
start, and one the kernel stopped must say why.
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import shutil
import sqlite3
import time
import types
import unittest
import urllib.error
import zipfile
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from installer.runtime import (addons, auto_update, filament_library, host_file_versions, host_memory, klipper_tree,
                               messages, moonraker_file_manager, safety, status_service, system_optimizations,
                               vo_services)
from installer.runtime.auto_update import LOCK_HELD_ENV
from installer.runtime.backup import list_installer_backups
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.errors import InstallerError, NotEnoughMemoryError
from installer.runtime.manifest import load_manifest
from installer.runtime.models import ExtraModuleSpec
from installer.runtime.reporter import PlainReporter
from installer.runtime.restore_helper import run_restore_helper
from installer.runtime.rollback import clear_recovery_sentinel
from installer.runtime.runner import run_install
from installer.runtime.state_file import COPY_FILE, RECORD_FILE, load_installed_state
from installer.runtime.system_optimizations import KEPT_LEDGER_FILE, SYSTEM_ROOT_ENV, SystemOptimizationError
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import (
    REPO_ROOT,
    as_earlier_releases_wrote_state,
    build_env,
    copy_base_runtime,
    fake_host_run,
    fake_klipper_tree,
    fake_system_root,
    moonraker_urlopen,
    snapshot_tree,
    temp_path,
)

MANIFEST = load_manifest(REPO_ROOT / "installer/package.yaml")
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


# The 12 files Valve Oil creates among the 14 host files the Smart 5's record called modified on 2026-12-09, each with
# the hash its record held, 26.12.03.2's, and the hash of the file there, a later dev build's.
SMART5_STALE_FILES = (
    ("moonraker_fixes_module", "fb594fcc20a08dfff162bb51b0bda877b1fe1863464d04c7a79d050749abcbc4",
     "6a9a8cfd7eb1ceeeaf744fcbf9a35b6636a3b2ec9fc6b33878c5846414c37457"),
    ("moonraker_priority", "addc497a725f525f968d3e6e66346f50eddf61f11273a19904d640ab54dce181",
     "a397bd62bb3261b60cca4379a476d56af33e90d84e23c34b42f228cfdd8bd2fe"),
    ("qidi_tuning_replacement", "aa5066ec77124d03bf6c5d41f2d6b28237c73513080fa1043d4b35f8fc02576d",
     "b3b84a46e8afa687c964bc62312933bcf44a49ef9bafd74df995b9c1c2871599"),
    ("irqbalance_pinned_irqs", "0d092e8f7533f3c67ffd1a4d111c951eb1606c379cbfd6f8bb5937d19d87bb36",
     "4496f446435044410a8fe72fefd03bfd22b4704fd0e6dd0bc8897bf5d481d0db"),
    ("remote_screen_unit", "7314d0bb654cd247d0b2bbb0f9c734364fed1cce3f53b977180002b64e945f1a",
     "d01c1792b57baf567259443f53ce0963d04efdd0a668aca69042a7010bfb20d6"),
    ("addons_service_unit", "269ac154b9bcabbc93289ca165aa5791714c977ee61d9353b00a48ed9a7dc593",
     "dc6f4782b313048149be0c6d09335fcbcc3686da4f68864c3a89886da12b195c"),
    ("status_service_unit", "e9944aef84a6f10fe54e9120142acad2f0f671fb2521e7f61543c2c9b83c7003",
     "48f2c2e08aa589561679dae1115da6506397d8d5756d2745dcaa20df1a41f419"),
    ("boot_animation_player", "de8b3004025c14e92006826f8f6a52ec4087fcecebbb88feb009cf355e7c441b",
     "8792cbb53c3a47c5bac259855ad4406ab4c20524b1fb879b67098db73eae16a7"),
    ("box_monitor", "4185999d713e3ad077c3320f44be8cca0d960ac0cc9fb1baf9f32f45ace5e0b0",
     "96461582f5e7b30bc0efd26863ea439f7e7aefa0af541fc248b230db23cad816"),
    ("box_monitor_rule", "46238685349744af9f2b2919290210daad37c2b52d2f5ace3c05620c6cff637a",
     "8207d68520a7c2bcdd0ce13cc19b1c70c60e13422b02325b4ed31c114a7aac87"),
    ("auto_update_service", "1ee7267406ec5564d5f1aa232ee9ed9d0ed450db0232a97a479fb59bb737f924",
     "60788fffcb207fc9ba34c767feda963efb2954bb9c1bc61900323fbad5d0e54f"),
    ("vo_klipper_launcher", "06e7ce83909b2e1348ede0c6205c2b9a7505f06e6ca8a1a9d931431d829f19a8",
     "9acfdbdf1613e145f010d343a867c336404dcdf135055b070859eb76e9d7cc2e"),
)


class _Klipper:
    """Klipper behind the stand-in Moonraker: a start runs Valve Oil's Klipper while the drop-in runs the launcher, and
    QIDI's otherwise, and is ready only when the tree it runs has each Valve Oil module the configuration loads, as
    installed in QIDI's Klipper with that configuration."""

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
        dropin = self.root / klipper_tree.DROPIN_FILE.lstrip("/")
        valve_oil = dropin.is_file() and klipper_tree.LAUNCHER_FILE in dropin.read_text(encoding="utf-8")
        running = tree if valve_oil else self.paths.managed_klipper_root
        # Klipper stops on a section of the configuration that no module of the Klipper it runs provides.
        if any(not (running / "klippy/extras" / f"{section}.py").is_file() for section in self.sections()):
            return False
        if not valve_oil:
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
        """Every file of the printer an install or update may change, by its hash, less the records of its runs. The
        filament library by its rows: a failed run puts them back, and SQLite's own bookkeeping in the file changes."""
        files = {}
        for name, base in (("printer_data", paths.printer_data_root), ("system", root)):
            for relative, data in snapshot_tree(base).items():
                if not relative.startswith(RUN_RECORDS):
                    if (base / relative) == filament_library.database_path(paths.printer_data_root):
                        connection = sqlite3.connect(f"{(base / relative).as_uri()}?immutable=1", uri=True)
                        try:
                            data = "\n".join(connection.iterdump()).encode()
                        finally:
                            connection.close()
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

    def _stale(self, *, middle: str | None = None):
        """What a restore by a release before 26.12.06.1 left on the Smart 5: the earlier release installed, with its
        own launcher for Valve Oil's Klipper, cache patch of QIDI's Moonraker file_manager.py, and services program,
        then the later release, with middle as its launcher when given, as a dev build's, then the earlier release's
        installed state put back from the backup that install made, which records the earlier release's host files.
        The ledger copy kept in printer_data still records the later one's. Returns the printer, with QIDI's
        file_manager.py and the earlier release's ledger."""
        paths, env, root, earlier, later, klipper = self._printer()
        file_manager = root / MANIFEST.system_optimizations.moonraker_file_manager.file.lstrip("/")
        qidi = file_manager.read_bytes()
        cache = system_optimizations.GUARDED_FILE_PATCHES[moonraker_file_manager.OPERATION]
        # Releases before 26.12.06.1 ran the metadata extractor without nice.
        old, new = moonraker_file_manager._NICE_EDIT
        earlier_cache = dataclasses.replace(cache, patch=lambda text: cache.patch(text).replace(new, old))
        launcher = klipper_tree.launcher_source()
        with mock.patch.object(klipper_tree, "launcher_source", return_value=launcher + "# the earlier release's\n"), \
                mock.patch.dict(system_optimizations.GUARDED_FILE_PATCHES,
                                {moonraker_file_manager.OPERATION: earlier_cache}):
            self._install(paths, env, root, earlier, klipper)
        self.assertIn(old, file_manager.read_text(encoding="utf-8"))
        with mock.patch.object(klipper_tree, "launcher_source", return_value=middle or launcher):
            self._install(paths, env, root, later, klipper)
        backup = list_installer_backups(paths.printer_data_root, install_label_prefix=MANIFEST.backup.label_prefix)[-1]
        with zipfile.ZipFile(backup.path) as archive:
            for name in (RECORD_FILE, COPY_FILE):
                target = paths.printer_data_root / name
                if name in archive.namelist():
                    target.write_bytes(archive.read(name))
                else:
                    target.unlink(missing_ok=True)
        stale = load_installed_state(paths.printer_data_root / MANIFEST.state_file).system_ledger
        self.assertEqual(stale["outcomes"][klipper_tree.LAUNCHER_OPERATION]["postflight"]["sha256"],
                         hashlib.sha256((launcher + "# the earlier release's\n").encode()).hexdigest())
        return paths, env, root, later, klipper, qidi, stale

    def _forget_later_record(self, paths, stale) -> None:
        """An install by a release before this fix ran after the restore, which kept the earlier record too."""
        (paths.printer_data_root / KEPT_LEDGER_FILE).write_text(json.dumps({"system_ledger": stale}) + "\n",
                                                                 encoding="utf-8")

    def _records_disagreeing(self, paths, root) -> list[str]:
        """The host files the installed state records with a hash they don't have."""
        ledger = load_installed_state(paths.printer_data_root / MANIFEST.state_file).system_ledger
        wrong = []
        for operation_id, outcome in ledger["outcomes"].items():
            postflight = outcome.get("postflight")
            if operation_id in ledger["restore_preimages"] and isinstance(postflight, dict) and "sha256" in postflight:
                path = root / postflight["path"].lstrip("/")
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != postflight["sha256"]:
                    wrong.append(postflight["path"])
        return sorted(wrong)

    def _uninstall(self, paths, env, root) -> str:
        output = io.StringIO()
        compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
        run_uninstall(paths, MANIFEST, compatibility, PlainReporter(output), input_stream=io.StringIO("yes\nyes\nno\n"),
                      urlopen=moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg"),
                      environ=env, run=fake_host_run(root))
        return output.getvalue()

    def test_an_install_repairs_the_records_a_restore_by_an_earlier_release_left(self):
        """The host files are the installing release's own, and nothing else records them. The install records them as
        they are, says so for each, and uninstall then removes Valve Oil's files and puts QIDI's file_manager.py back."""
        paths, env, root, later, klipper, qidi, stale = self._stale()
        self._forget_later_record(paths, stale)
        stale_files = self._records_disagreeing(paths, root)
        file_manager = MANIFEST.system_optimizations.moonraker_file_manager.file
        self.assertEqual(stale_files, sorted([klipper_tree.LAUNCHER_FILE, vo_services.PROGRAM_FILE, file_manager]))
        before = self._release(paths, root)
        output = io.StringIO()
        run_install(paths, later, PlainReporter(output), dry_run=True, input_stream=io.StringIO(),
                    urlopen=klipper.urlopen(paths.config_root / "saved_variables.cfg"), environ=env,
                    run=fake_host_run(root))
        self.assertIn(f"would repair Valve Oil's record of {klipper_tree.LAUNCHER_FILE}", output.getvalue())
        self.assertNotIn("would preserve modified", output.getvalue())
        self.assertEqual(self._release(paths, root), before)
        output = io.StringIO()
        self._install(paths, env, root, later, klipper, stream=output)

        self.assertNotIn("after install and was preserved", output.getvalue())
        self.assertEqual(sorted(line for line in output.getvalue().splitlines() if "was repaired" in line), sorted(
            f"Valve Oil's record of {path} was out of date and was repaired." for path in stale_files))
        self.assertEqual(self._records_disagreeing(paths, root), [])
        after = self._release(paths, root)
        self.assertEqual(sorted(name for name in {*before, *after}
                                if name.startswith("system/") and before.get(name) != after.get(name)), [])
        output = io.StringIO()
        self._install(paths, env, root, later, klipper, stream=output)
        self.assertNotIn("was repaired", output.getvalue())

        self._uninstall(paths, env, root)
        self.assertEqual((root / file_manager.lstrip("/")).read_bytes(), qidi)
        for path in (klipper_tree.LAUNCHER_FILE, vo_services.PROGRAM_FILE):
            self.assertFalse((root / path.lstrip("/")).exists(), path)

    def test_an_install_repairs_a_record_of_a_file_another_build_wrote(self):
        """The launcher is a dev build's, neither the earlier release's nor the installing one's. It is recognized from
        the list of the files each build up to #610 created, or from the ledger copy kept in printer_data while that
        still records it, and replaced with the installing release's."""
        middle = klipper_tree.launcher_source() + "# a dev build's\n"
        for source in ("the list of builds", "the kept ledger copy"):
            with self.subTest(source):
                paths, env, root, later, klipper, _, stale = self._stale(middle=middle)
                listed = set(host_file_versions._written())
                if source == "the list of builds":
                    self._forget_later_record(paths, stale)
                    listed.add((klipper_tree.LAUNCHER_OPERATION, hashlib.sha256(middle.encode()).hexdigest()))
                output = io.StringIO()
                with mock.patch.object(host_file_versions, "_written", return_value=frozenset(listed)):
                    self._install(paths, env, root, later, klipper, stream=output)

                self.assertNotIn("after install and was preserved", output.getvalue())
                self.assertIn(f"Valve Oil's record of {klipper_tree.LAUNCHER_FILE} was out of date and was repaired.",
                              output.getvalue())
                launcher = root / klipper_tree.LAUNCHER_FILE.lstrip("/")
                self.assertEqual(launcher.read_text(encoding="utf-8"), klipper_tree.launcher_source())
                self.assertEqual(self._records_disagreeing(paths, root), [])
                self._uninstall(paths, env, root)
                self.assertFalse(launcher.exists())

    def test_an_install_keeps_a_file_the_operator_changed_under_a_stale_record(self):
        """A launcher no Valve Oil build wrote is the operator's, though its record is stale too. The install and
        uninstall leave it as it is."""
        paths, env, root, later, klipper, _, stale = self._stale()
        self._forget_later_record(paths, stale)
        launcher = root / klipper_tree.LAUNCHER_FILE.lstrip("/")
        edited = klipper_tree.launcher_source() + "# the operator's own line\n"
        launcher.write_text(edited, encoding="utf-8")
        output = io.StringIO()
        self._install(paths, env, root, later, klipper, stream=output)

        self.assertIn("launcher for Valve Oil's Klipper was modified after install and was preserved.",
                      output.getvalue())
        self.assertNotIn(klipper_tree.LAUNCHER_FILE, output.getvalue())
        self.assertEqual(launcher.read_text(encoding="utf-8"), edited)
        self.assertEqual(self._records_disagreeing(paths, root), [klipper_tree.LAUNCHER_FILE])
        self._uninstall(paths, env, root)
        self.assertEqual(launcher.read_text(encoding="utf-8"), edited)

    def test_an_update_short_of_memory_changes_nothing_and_says_to_restart(self):
        """#837's printer had 41 MB of available memory and 152 MB of free swap when its update was stopped partway by
        the kernel. An install there stops before it changes anything and tells the operator to restart."""
        paths, env, root, earlier, later, klipper = self._printer()
        self._install(paths, env, root, earlier, klipper)
        klipper.start()
        before = self._release(paths, root)
        meminfo = temp_path("vo-meminfo-") / "meminfo"
        meminfo.write_text("MemTotal: 498620 kB\nMemAvailable: 41500 kB\nSwapTotal: 262140 kB\nSwapFree: 152500 kB\n",
                           encoding="utf-8")
        with mock.patch.object(host_memory, "MEMINFO", meminfo):
            with self.assertRaises(NotEnoughMemoryError) as refused:
                self._install(paths, {**env, LOCK_HELD_ENV: "1"}, root, later, klipper)
            self.assertEqual(self._auto_update(paths, env, root, later, klipper, fake_host_run(root)), ["the install"])
        self.assertEqual(refused.exception.message, messages.NOT_ENOUGH_MEMORY.format(free=114, required=120))
        after = self._release(paths, root)
        self.assertEqual(sorted(name for name in {*before, *after} if before.get(name) != after.get(name)), [])
        self.assertEqual(klipper.state, "ready")

    def test_an_update_short_of_memory_stops_octoeverywhere_until_it_ends(self):
        """#848's Q2 has no swap, and its update was refused at 192 MB free with OctoEverywhere and OctoApp holding about
        70 MB, although earlier updates on it had gone through. That much now goes through. With less, the install
        stops OctoEverywhere to make room and starts it again when it ends, also when it is refused after all, and an
        install the kernel stopped partway leaves it for the next run to start. Tailscale stays up, as the operator may
        follow the update over it."""
        paths, env, root, earlier, later, klipper = self._printer()
        self._install(paths, env, root, earlier, klipper)
        klipper.start()
        host = fake_host_run(root)
        for addon in (addons.OCTOEVERYWHERE, addons.TAILSCALE):
            code = root / addons.addon_paths(addon.id).code.lstrip("/")
            code.mkdir(parents=True)
            (code / addons.MARKER).write_text(json.dumps({"id": addon.id}), encoding="utf-8")
            host.write_service_state(addon.unit, {"exists": True, "enabled": "enabled", "active": "active"})
        record = root / addons.ROOT.lstrip("/") / addons.STOPPED_FOR_MEMORY
        meminfo = temp_path("vo-meminfo-") / "meminfo"

        def free(mb):
            meminfo.write_text(f"MemTotal: 498620 kB\nMemAvailable: {mb * 1024} kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n",
                               encoding="utf-8")

        def states():
            return [host.service_state(addon.unit)["active"] for addon in (addons.OCTOEVERYWHERE, addons.TAILSCALE)]

        stops = []

        def run(command, **kwargs):
            result = host(command, **kwargs)
            if "stop" in command and addons.OCTOEVERYWHERE.unit in command:
                stops.append(states())
                free(freed_to)
            return result

        lock_held = {**env, LOCK_HELD_ENV: "1"}
        # The add-ons here are only markers, which an install would otherwise try to update to the package's builds.
        with mock.patch.object(host_memory, "MEMINFO", meminfo), \
                mock.patch("installer.runtime.runner.maybe_update_installed_addons"):
            free(192)
            freed_to = 192
            self._install(paths, lock_held, root, later, klipper, run=run)
            self.assertEqual(stops, [])
            # Short even with OctoEverywhere stopped: refused, and OctoEverywhere is started again.
            free(100)
            freed_to = 110
            with self.assertRaises(NotEnoughMemoryError) as refused:
                self._install(paths, lock_held, root, later, klipper, run=run)
            self.assertEqual(refused.exception.message, messages.NOT_ENOUGH_MEMORY.format(free=110, required=120))
            self.assertEqual(stops, [["inactive", "active"]])
            self.assertEqual(states(), ["active", "active"])
            self.assertFalse(record.exists())
            # Enough once it's stopped: the install goes through and starts it again.
            free(100)
            freed_to = 160
            self._install(paths, lock_held, root, later, klipper, run=run)
            self.assertEqual(len(stops), 2)
            self.assertEqual(states(), ["active", "active"])
            self.assertFalse(record.exists())
            # A run the kernel stopped after it stopped OctoEverywhere: the next run starts it.
            free(192)
            host.write_service_state(addons.OCTOEVERYWHERE.unit, {"exists": True, "enabled": "enabled",
                                                                  "active": "inactive"})
            record.write_text(json.dumps({"stopped": [addons.OCTOEVERYWHERE.id]}), encoding="utf-8")
            self._install(paths, lock_held, root, later, klipper, run=run)
            self.assertEqual(len(stops), 2)
            self.assertEqual(states(), ["active", "active"])
            self.assertFalse(record.exists())

    def test_the_list_of_builds_recognizes_the_smart_5s_files(self):
        """Both the earlier release's file each stale record on the Smart 5 named and the dev build's file that was
        there are Valve Oil's to the list, so an install repairs those records on any printer left as the Smart 5 was."""
        for operation_id, recorded, there in SMART5_STALE_FILES:
            with self.subTest(operation_id):
                self.assertTrue(host_file_versions.created(operation_id, recorded))
                self.assertTrue(host_file_versions.created(operation_id, there))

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
