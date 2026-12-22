"""Install, update, rollback, and uninstall manage vo-services, the program Valve Oil's moved services run from, and the
units and Python files of the services it replaces (openspec/specs/host-optimizations, "The services' program is
installed and removed with the package"). Each moved service gets the same tests: vo-qidi-block, a root Type=notify
service, vo-remote-screen, a sandboxed one that ran from Moonraker's virtualenv, vo-qidi-agent, which ran from five
Python files, and vo-addons and vo-status, whose jobs outlive them. vo-ssh-console and vo-shares start from
their sockets, vo-filaments, new with Valve Oil's filament library, runs the library's service, and vo-notify sends
notifications."""
from __future__ import annotations

import dataclasses
import io
import json
import types
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from installer.runtime import (
    addons_service,
    box_config,
    filaments_service,
    install_flow,
    notify_service,
    qidi_agent,
    remote_screen,
    screen_switch,
    shares_service,
    ssh_console,
    status_service,
    system_optimizations,
    touchscreen,
    update_screen,
    vo_screen_service,
    vo_services,
)
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.system_optimizations import (
    SYSTEM_ROOT_ENV,
    GUARDED_FILE_PATCHES,
    SystemOptimizationApplyError,
    apply_system_optimizations,
)
from installer.tests.helpers import (
    REPO_ROOT,
    build_env,
    copy_base_runtime,
    fake_host_run,
    fake_system_root,
    moonraker_urlopen,
)

PROGRAM = vo_services.PROGRAM_FILE
EARLIER_BUILD = b"\x7fELF" + b"\0" * 60 + vo_services.MARKER + b"\0an earlier build\0"


@dataclasses.dataclass(frozen=True)
class Python:
    """One of the Python files a service ran from before it moved, and what a release before the move put there."""
    file: str
    operation: str
    label: str
    earlier: str


@dataclasses.dataclass(frozen=True)
class Moved:
    """A service that moved into vo-services: its old Python files, the one its unit ran first, its unit, and what a
    release before the move installed."""
    pythons: tuple[Python, ...]
    unit: str
    unit_file: str
    unit_operation: str
    unit_content: str
    subcommand: str
    # The install order of the service's operations after the program's.
    operations: tuple[str, ...]
    earlier_exec_start: str

    @property
    def python(self) -> Python:
        return self.pythons[0]

    @property
    def earlier_unit(self) -> str:
        return self.unit_content.replace(f"ConditionPathExists={PROGRAM}", f"ConditionPathExists={self.python.file}").replace(
            f"ExecStart={PROGRAM} {self.subcommand}", f"ExecStart={self.earlier_exec_start}")


def agent_python(payload) -> Python:
    return Python(file=payload.file, operation=payload.operation, label=qidi_agent.LABELS[payload.operation],
                  earlier=payload.marker + f"\"\"\"{payload.name} as a release before the move had it.\"\"\"\n")


QIDI_BLOCK = Moved(
    pythons=(agent_python(qidi_agent.BLOCK_PYTHON),), unit=qidi_agent.BLOCK_UNIT,
    unit_file=qidi_agent.BLOCK_UNIT_FILE, unit_operation=qidi_agent.BLOCK_UNIT_OPERATION,
    unit_content=qidi_agent.BLOCK_UNIT_CONTENT, subcommand="qidi-block",
    operations=(qidi_agent.BLOCK_PYTHON.operation, qidi_agent.BLOCK_UNIT_OPERATION),
    earlier_exec_start=f"/usr/bin/python3 -I -S {qidi_agent.BLOCK_PYTHON.file}",
)
REMOTE_SCREEN = Moved(
    pythons=(Python(file=remote_screen.SERVER_FILE, operation=remote_screen.SERVER_OPERATION,
                    label=remote_screen.SERVER_LABEL,
                    earlier=remote_screen.SERVER_MARKER + "\"\"\"Serve the QIDI touchscreen.\"\"\"\nprint('serving')\n"),),
    unit=remote_screen.UNIT, unit_file=remote_screen.UNIT_FILE,
    unit_operation=remote_screen.UNIT_OPERATION, unit_content=remote_screen.UNIT_CONTENT, subcommand="remote-screen",
    operations=(remote_screen.UNIT_OPERATION, remote_screen.SERVER_OPERATION),
    earlier_exec_start=f"/home/qidi/moonraker-env/bin/python3 {remote_screen.SERVER_FILE}",
)
QIDI_AGENT = Moved(
    pythons=tuple(agent_python(payload) for payload in (qidi_agent.AGENT_PYTHON, *qidi_agent.AGENT_HELPERS)),
    unit=qidi_agent.UNIT, unit_file=qidi_agent.UNIT_FILE, unit_operation=qidi_agent.UNIT_OPERATION,
    unit_content=qidi_agent.UNIT_CONTENT, subcommand="qidi-agent",
    operations=(*qidi_agent.AGENT_PYTHON_OPERATIONS, qidi_agent.UNIT_OPERATION),
    earlier_exec_start=f"/usr/bin/python3 -I {qidi_agent.AGENT_PYTHON.file}",
)

ADDONS = Moved(
    pythons=(Python(file=addons_service.SERVER_FILE, operation=addons_service.SERVER_OPERATION,
                    label=addons_service.SERVER_LABEL,
                    earlier=addons_service.SERVER_MARKER + "\"\"\"Valve Oil add-ons service for Fluidd.\"\"\"\n"),),
    unit=addons_service.UNIT, unit_file=addons_service.UNIT_FILE,
    unit_operation=addons_service.UNIT_OPERATION, unit_content=addons_service.UNIT_CONTENT, subcommand="addons",
    operations=(addons_service.UNIT_OPERATION, addons_service.SERVER_OPERATION),
    earlier_exec_start=f"/usr/bin/python3 -I {addons_service.SERVER_FILE}",
)

STATUS = Moved(
    pythons=(Python(file=status_service.SERVER_FILE, operation=status_service.SERVER_OPERATION,
                    label=status_service.SERVER_LABEL,
                    earlier=status_service.SERVER_MARKER + "\"\"\"Valve Oil status and settings service.\"\"\"\n"),),
    unit=status_service.UNIT, unit_file=status_service.UNIT_FILE,
    unit_operation=status_service.UNIT_OPERATION, unit_content=status_service.UNIT_CONTENT, subcommand="status",
    operations=(status_service.UNIT_OPERATION, status_service.SERVER_OPERATION),
    earlier_exec_start=f"/usr/bin/python3 -I {status_service.SERVER_FILE}",
)


class MovedServiceTests:
    service: Moved

    def setUp(self) -> None:
        printer_root = copy_base_runtime(homing_patched=True)
        self.root = fake_system_root()
        self.env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot = printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.commands: list[list[str]] = []
        self.fail_start = False
        self.ledger = {"policy": {"system_optimizations": "disabled", "ai_detection": "unset"}, "restore_preimages": {}, "actions": []}

    def host(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def run_host(self, command, **kwargs):
        actual = list(command[4:] if list(command[:4]) == ["sudo", "-S", "-p", ""] else command)
        self.commands.append(actual)
        if actual == ["systemctl", "restart", self.service.unit] and self.fail_start and self.new_service_in_place():
            # A service that exits at once, or a Type=notify one that exits before READY=1, fails its start.
            return CompletedProcess(command, 1, stdout=f"Job for {self.service.unit} failed.")
        return fake_host_run(self.root)(command, **kwargs)

    def new_service_in_place(self) -> bool:
        """Whether the unit runs this release's program, the start that fails in the rollback tests."""
        program = self.host(PROGRAM)
        return (f"ExecStart={PROGRAM}" in self.host(self.service.unit_file).read_text() and program.is_file()
                and program.read_bytes() == vo_services.bundled())

    def earlier_release_patches(self) -> dict:
        """The service's patches as a release before the move made them."""
        def created(content):
            return lambda current: content if current in ("", content) else (_ for _ in ()).throw(AssertionError(current))
        return {
            **{python.operation: dataclasses.replace(
                GUARDED_FILE_PATCHES[python.operation], patch=created(python.earlier), removes=False)
               for python in self.service.pythons},
            self.service.unit_operation: dataclasses.replace(
                GUARDED_FILE_PATCHES[self.service.unit_operation], patch=created(self.service.earlier_unit)),
        }

    def apply(self, *, patches: dict | None = None, operations=None) -> str:
        output = io.StringIO()
        operations = operations or (vo_services.OPERATION, *self.service.operations)
        with mock.patch.object(system_optimizations, "_selected_operation_ids", return_value=operations), \
                mock.patch.dict(GUARDED_FILE_PATCHES, patches or {}):
            self.ledger = apply_system_optimizations(
                paths=self.paths, spec=self.manifest.system_optimizations, ledger=self.ledger,
                reporter=PlainReporter(output), input_stream=io.StringIO(), environ=self.env, source="test",
                run=self.run_host, urlopen=moonraker_urlopen())
        return output.getvalue()

    def install_earlier_release(self) -> None:
        with mock.patch.object(system_optimizations, "_vo_services_current", return_value=True):
            self.apply(patches=self.earlier_release_patches(), operations=self.service.operations)
        self.assert_pythons_as_the_earlier_release_left_them()
        self.commands.clear()

    def assert_pythons_as_the_earlier_release_left_them(self) -> None:
        for python in self.service.pythons:
            self.assertEqual(self.host(python.file).read_text(), python.earlier, python.file)

    def assert_pythons_gone(self) -> None:
        for python in self.service.pythons:
            self.assertFalse(self.host(python.file).exists(), python.file)

    def uninstall(self) -> None:
        state = types.SimpleNamespace(system_ledger=self.ledger)
        system_optimizations.restore_system_optimizations(
            paths=self.paths, manifest=self.manifest, state=state, reporter=PlainReporter(io.StringIO()),
            input_stream=io.StringIO(), environ=self.env, include_optional=True, run=self.run_host,
            urlopen=moonraker_urlopen())

    def restarts(self) -> list[str]:
        return [command[-1] for command in self.commands if command[:2] == ["systemctl", "restart"]]

    def assert_runs_from_the_program(self) -> None:
        program = self.host(PROGRAM)
        self.assertEqual(program.read_bytes(), vo_services.bundled())
        self.assertEqual(program.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.host(self.service.unit_file).read_text(), self.service.unit_content)
        self.assertIn(f"ExecStart={PROGRAM} {self.service.subcommand}\n", self.service.unit_content)

    def test_install_puts_the_program_in_place_and_uninstall_removes_it(self) -> None:
        self.apply()
        self.assert_runs_from_the_program()
        self.assert_pythons_gone()
        self.assertEqual(self.restarts(), [self.service.unit])
        self.assertEqual(self.ledger["restore_preimages"][vo_services.OPERATION], {"path": PROGRAM, "exists": False})

        # A second install finds everything current and changes and restarts nothing.
        before = self.host(PROGRAM).stat()
        self.commands.clear()
        self.apply()
        self.assertEqual(self.restarts(), [])
        self.assertEqual(self.host(PROGRAM).stat().st_ino, before.st_ino)

        self.uninstall()
        self.assertFalse(self.host(PROGRAM).exists())
        self.assertFalse(self.host(vo_services.DIRECTORY).exists())
        self.assertFalse(self.host(self.service.unit_file).exists())
        self.assertIn(["systemctl", "disable", "--now", "--no-reload", self.service.unit], self.commands)

    def dry_run(self) -> str:
        output = io.StringIO()
        operations = (vo_services.OPERATION, *self.service.operations)
        with mock.patch.object(system_optimizations, "_selected_operation_ids", return_value=operations):
            system_optimizations.maybe_emit_system_dry_run(
                paths=self.paths, manifest=self.manifest, reporter=PlainReporter(output),
                prior_state=types.SimpleNamespace(system_ledger=self.ledger),
                cli_options=system_optimizations.SystemOptimizationCliOptions(), environ=self.env,
                run=self.run_host)
        return output.getvalue()

    def test_a_dry_run_names_the_python_files_only_while_they_are_there(self) -> None:
        self.install_earlier_release()
        planned = self.dry_run()
        for python in self.service.pythons:
            self.assertIn(f"  - would apply {python.operation}", planned)
        self.apply()
        planned = self.dry_run()
        self.assertIn(f"  - {self.service.unit_operation}: already current", planned)
        for python in self.service.pythons:
            self.assertNotIn(f"  - {python.operation}:", planned)
            self.assertNotIn(f"would apply {python.operation}", planned)

    def test_an_update_moves_the_service_and_removes_its_python_file(self) -> None:
        self.install_earlier_release()
        self.apply()
        self.assert_runs_from_the_program()
        self.assert_pythons_gone()
        self.assertEqual(self.restarts(), [self.service.unit])
        # The Python files were the package's from the start, so uninstall has nothing of them to put back.
        for python in self.service.pythons:
            self.assertEqual(self.ledger["restore_preimages"][python.operation], {"path": python.file, "exists": False})
        self.uninstall()
        self.assert_pythons_gone()
        for path in (PROGRAM, self.service.unit_file, vo_services.DIRECTORY):
            self.assertFalse(self.host(path).exists(), path)

    def test_a_python_file_an_operator_changed_is_kept_and_not_run(self) -> None:
        self.install_earlier_release()
        changed = self.service.python.earlier + "# my change\n"
        self.host(self.service.python.file).write_text(changed)
        output = self.apply()
        self.assertIn(f"{self.service.python.label} was modified after install and was preserved.", output)
        self.assertEqual(self.host(self.service.python.file).read_text(), changed)
        for python in self.service.pythons[1:]:
            self.assertFalse(self.host(python.file).exists(), python.file)
        self.assert_runs_from_the_program()

    def test_a_service_that_doesnt_start_puts_the_earlier_release_back(self) -> None:
        self.install_earlier_release()
        self.fail_start = True
        with self.assertRaises(SystemOptimizationApplyError) as failed:
            self.apply()
        self.assertIn(self.service.unit, str(failed.exception.message) + "\n".join(map(" ".join, self.commands)))
        self.assert_pythons_as_the_earlier_release_left_them()
        self.assertEqual(self.host(self.service.unit_file).read_text(), self.service.earlier_unit)
        self.assertFalse(self.host(PROGRAM).exists())
        self.assertFalse(self.host(vo_services.DIRECTORY).exists())
        # The earlier unit is enabled and running again, not left stopped.
        failed_at = self.commands.index(["systemctl", "restart", self.service.unit])
        after = self.commands[failed_at + 1:]
        self.assertIn(["systemctl", "enable", "--no-reload", self.service.unit], after)
        self.assertIn(["systemctl", "restart", self.service.unit], after)
        self.assertNotIn(["systemctl", "disable", "--now", "--no-reload", self.service.unit], after)
        # The ledger is as the earlier release left it, so the next install tries again from there.
        self.assertNotIn(vo_services.OPERATION, self.ledger["restore_preimages"])
        self.fail_start = False
        self.apply()
        self.assert_runs_from_the_program()

    def test_an_earlier_build_is_replaced_and_comes_back_on_rollback(self) -> None:
        with mock.patch.object(vo_services, "bundled", return_value=EARLIER_BUILD):
            self.apply()
        self.assertEqual(self.host(PROGRAM).read_bytes(), EARLIER_BUILD)
        self.fail_start = True
        with self.assertRaises(SystemOptimizationApplyError):
            self.apply()
        self.assertEqual(self.host(PROGRAM).read_bytes(), EARLIER_BUILD)
        self.fail_start = False
        self.commands.clear()
        self.apply()
        self.assert_runs_from_the_program()
        self.assertEqual(self.restarts(), [self.service.unit])
        # Still the package's from the start, so uninstall removes it.
        self.assertEqual(self.ledger["restore_preimages"][vo_services.OPERATION], {"path": PROGRAM, "exists": False})

    def test_a_file_the_package_didnt_put_there_is_kept_and_the_service_runs_as_before(self) -> None:
        self.install_earlier_release()
        foreign = b"#!/bin/sh\necho someone else's program\n"
        self.host(PROGRAM).parent.mkdir(parents=True)
        self.host(PROGRAM).write_bytes(foreign)
        output = self.apply()
        self.assertIn(vo_services.UNRECOGNIZED, output)
        self.assertEqual(self.host(PROGRAM).read_bytes(), foreign)
        self.assert_pythons_as_the_earlier_release_left_them()
        self.assertEqual(self.host(self.service.unit_file).read_text(), self.service.earlier_unit)
        self.assertEqual(self.restarts(), [])


class QidiBlockMoveTests(MovedServiceTests, unittest.TestCase):
    service = QIDI_BLOCK


class QidiAgentMoveTests(MovedServiceTests, unittest.TestCase):
    service = QIDI_AGENT

    def test_the_unit_keeps_its_user_and_priority(self) -> None:
        unit = self.service.unit_content
        for line in ("Type=simple", "User=qidi", "Restart=always", "RestartSec=5", "Nice=10", "CPUAffinity=0",
                     "After=moonraker.service network.target", "WantedBy=multi-user.target"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} qidi-agent\n", unit)
        self.assertNotIn("python", unit)


class RemoteScreenMoveTests(MovedServiceTests, unittest.TestCase):
    service = REMOTE_SCREEN

    def test_the_unit_keeps_its_sandbox_and_leaves_moonrakers_virtualenv(self) -> None:
        unit = self.service.unit_content
        for line in ("User=qidi", "SupplementaryGroups=video input", "Nice=10", "CPUAffinity=0", "CPUQuota=60%",
                     "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=read-only", "PrivateTmp=yes",
                     "Restart=on-failure", "RestartSec=10", "Type=simple"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} remote-screen\n", unit)


class AddonsMoveTests(MovedServiceTests, unittest.TestCase):
    service = ADDONS

    def test_the_unit_keeps_its_user_priority_and_lets_jobs_outlive_it(self) -> None:
        unit = self.service.unit_content
        for line in ("Type=simple", "User=qidi", "Restart=on-failure", "RestartSec=10", "KillMode=process", "Nice=10",
                     "CPUAffinity=0", "After=network.target", "WantedBy=multi-user.target"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} addons\n", unit)
        self.assertNotIn("python", unit)


class StatusMoveTests(MovedServiceTests, unittest.TestCase):
    service = STATUS

    def test_the_unit_keeps_its_user_priority_and_lets_updates_outlive_it(self) -> None:
        unit = self.service.unit_content
        for line in ("Type=simple", "User=qidi", "Restart=on-failure", "RestartSec=10", "KillMode=process", "Nice=10",
                     "CPUAffinity=0", "After=network.target", "WantedBy=multi-user.target"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} status\n", unit)
        self.assertNotIn("python", unit)


class VoScreenProgramTests(unittest.TestCase):
    """The VO screen is `vo-services screen`, with no file of its own to run: its unit goes in only once the program is
    in place, and a new program restarts it as the touchscreen app chosen."""

    def setUp(self) -> None:
        printer_root = copy_base_runtime(homing_patched=True)
        self.root = fake_system_root(include_qidiclient=True)
        self.env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot = printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.commands: list[list[str]] = []
        self.ledger = {"policy": {"system_optimizations": "disabled", "ai_detection": "unset"}, "restore_preimages": {}, "actions": []}

    def run_host(self, command, **kwargs):
        actual = list(command[4:] if list(command[:4]) == ["sudo", "-S", "-p", ""] else command)
        self.commands.append(actual)
        return fake_host_run(self.root)(command, **kwargs)

    def apply(self, operations) -> str:
        output = io.StringIO()
        with mock.patch.object(system_optimizations, "_selected_operation_ids", return_value=operations):
            self.ledger = apply_system_optimizations(
                paths=self.paths, spec=self.manifest.system_optimizations, ledger=self.ledger,
                reporter=PlainReporter(output), input_stream=io.StringIO(), environ=self.env, source="test",
                run=self.run_host, urlopen=moonraker_urlopen())
        return output.getvalue()

    def uninstall(self) -> None:
        state = types.SimpleNamespace(system_ledger=self.ledger)
        system_optimizations.restore_system_optimizations(
            paths=self.paths, manifest=self.manifest, state=state, reporter=PlainReporter(io.StringIO()),
            input_stream=io.StringIO(), environ=self.env, include_optional=True, run=self.run_host,
            urlopen=moonraker_urlopen())

    def test_the_unit_goes_in_with_the_program_and_a_new_program_restarts_the_vo_screen(self) -> None:
        screen = (vo_screen_service.CHECK_OPERATION, vo_screen_service.FALLBACK_UNIT_OPERATION,
                  vo_screen_service.UNIT_OPERATION, vo_screen_service.QIDI_DROPIN_OPERATION)
        unit = self.root / vo_screen_service.UNIT_FILE.lstrip("/")
        self.apply(screen)
        self.assertFalse(unit.exists(), "never a unit whose program isn't there")
        with mock.patch.object(vo_services, "bundled", return_value=EARLIER_BUILD):
            self.apply((vo_services.OPERATION, *screen))
        self.assertEqual(unit.read_text(), vo_screen_service.UNIT_CONTENT)
        # The VO screen is on the touchscreen; a new program restarts it, and only it.
        state = self.root / "systemd" / f"{touchscreen.VO_SCREEN}.json"
        state.write_text(json.dumps({**json.loads(state.read_text()), "active": "active"}))
        self.commands.clear()
        self.apply((vo_services.OPERATION, *screen))
        self.assertEqual(self.root.joinpath(PROGRAM.lstrip("/")).read_bytes(), vo_services.bundled())
        restarted = [command[-1] for command in self.commands if command[:2] == ["systemctl", "restart"]]
        self.assertIn(touchscreen.VO_SCREEN, restarted)
        self.assertNotIn(touchscreen.QIDI_APP, restarted)


    SCREEN = (vo_screen_service.CHECK_OPERATION, vo_screen_service.FALLBACK_UNIT_OPERATION,
              vo_screen_service.UNIT_OPERATION, vo_screen_service.QIDI_DROPIN_OPERATION,
              vo_screen_service.BACKLIGHT_RULE_OPERATION)
    SCREEN_FILES = (vo_screen_service.CHECK_FILE, vo_screen_service.FALLBACK_UNIT_FILE, vo_screen_service.UNIT_FILE,
                    vo_screen_service.QIDI_DROPIN_FILE, vo_screen_service.BACKLIGHT_RULE_FILE)

    @staticmethod
    def screen(width: int, height: int):
        return mock.patch.object(update_screen, "read_geometry", return_value=update_screen.Geometry(
            width, height, 4, ((16, 8), (8, 8), (0, 8)), width * 4, 0))

    def screen_files(self) -> list[bool]:
        return [(self.root / path.lstrip("/")).is_file() for path in self.SCREEN_FILES]

    def test_every_install_puts_the_vo_screen_in(self) -> None:
        # A touchscreen the VO screen can't draw on stops the install before this (vo_screen_service
        # .ensure_supported_panel), and one whose size can't be read gets the VO screen.
        unreadable = mock.patch.object(update_screen, "read_geometry", side_effect=OSError(2, "No such file"))
        for size, screen in (("800x480", self.screen(800, 480)), ("480x800", self.screen(480, 800)),
                             ("480x272", self.screen(480, 272)), ("unreadable", unreadable)):
            with self.subTest(size), screen:
                self.setUp()
                self.apply((vo_services.OPERATION, *self.SCREEN))
                self.assertEqual(self.screen_files(), [True] * 5)
                self.assertEqual([operation in self.ledger["restore_preimages"] for operation in self.SCREEN],
                                 [True] * 5)
                self.assertTrue(touchscreen.installed(self.root))


DUTY_FILES = (box_config.MONITOR_FILE, box_config.UNIT_FILE, box_config.RULE_FILE, qidi_agent.UNIT_FILE,
              qidi_agent.USB_MOUNT.file, qidi_agent.USB_UNIT_FILE, qidi_agent.USB_RULE_FILE,
              qidi_agent.MAKERBASE_RULE_FILE)


class AppDutyTests(unittest.TestCase):
    """The services that do the touchscreen app's duties: the agent, the USB mounter with QIDI's automount switched
    off, and the Box monitor, beside the block of QIDI's servers."""

    def setUp(self) -> None:
        printer_root = copy_base_runtime(homing_patched=True)
        self.root = fake_system_root()
        self.env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot = printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.commands: list[list[str]] = []
        self.ledger = {"policy": {"system_optimizations": "disabled", "ai_detection": "unset"}, "restore_preimages": {}, "actions": []}

    def run_host(self, command, **kwargs):
        actual = list(command[4:] if list(command[:4]) == ["sudo", "-S", "-p", ""] else command)
        self.commands.append(actual)
        return fake_host_run(self.root)(command, **kwargs)

    @staticmethod
    def operations() -> tuple[str, ...]:
        return (vo_services.OPERATION, box_config.MONITOR_OPERATION, box_config.UNIT_OPERATION,
                box_config.RULE_OPERATION, *qidi_agent.OPERATIONS)

    def apply(self, operations=None) -> str:
        output = io.StringIO()
        with mock.patch.object(system_optimizations, "_selected_operation_ids",
                               return_value=operations or self.operations()):
            self.ledger = apply_system_optimizations(
                paths=self.paths, spec=self.manifest.system_optimizations, ledger=self.ledger,
                reporter=PlainReporter(output), input_stream=io.StringIO(), environ=self.env, source="test",
                run=self.run_host, urlopen=moonraker_urlopen())
        return output.getvalue()

    def uninstall(self) -> None:
        state = types.SimpleNamespace(system_ledger=self.ledger)
        system_optimizations.restore_system_optimizations(
            paths=self.paths, manifest=self.manifest, state=state, reporter=PlainReporter(io.StringIO()),
            input_stream=io.StringIO(), environ=self.env, include_optional=True, run=self.run_host,
            urlopen=moonraker_urlopen())

    def restarted(self) -> list[str]:
        return [command[-1] for command in self.commands if command[:2] == ["systemctl", "restart"]]

    def assert_files(self, present: bool) -> None:
        for path in DUTY_FILES:
            self.assertEqual((self.root / path.lstrip("/")).is_file(), present, path)

    def test_the_box_monitor_agent_and_usb_mounter_go_in_and_come_out_with_valve_oil(self) -> None:
        for run in ("install", "update"):
            with self.subTest(run):
                self.commands.clear()
                self.apply()
                self.assert_files(True)
                self.assertEqual((self.root / qidi_agent.BLOCK_UNIT_FILE.lstrip("/")).read_text(),
                                 qidi_agent.BLOCK_UNIT_CONTENT)
                self.assertEqual(qidi_agent.UNIT in self.restarted(), run == "install")
                self.assertEqual(box_config.UNIT in self.restarted(), run == "install")
        self.uninstall()
        for path in (*DUTY_FILES, qidi_agent.BLOCK_UNIT_FILE, vo_services.PROGRAM_FILE):
            self.assertFalse((self.root / path.lstrip("/")).exists(), path)

    def test_a_q2_gets_the_vo_screen_as_the_other_printers_do(self) -> None:
        # The VO screen's files go in on the Q2's 480x272 touchscreen, unasked, as on the other printers, and trying
        # it again isn't refused for the printer.
        self.paths.firmware_manifest_path.write_text(
            json.dumps({"SOC": {"version": "01.01.03.04", "file": "QD_Q2_SOC_01.01.03.04.deb"}}), encoding="utf-8")
        with VoScreenProgramTests.screen(480, 272):
            vo_screen_service.ensure_supported_panel(self.root)
            self.apply((vo_services.OPERATION, *VoScreenProgramTests.SCREEN, *self.operations()))
            self.assertTrue(all((self.root / path.lstrip("/")).is_file() for path in VoScreenProgramTests.SCREEN_FILES))
            self.assertTrue(touchscreen.installed(self.root))
            for new_install in (True, False):
                with self.subTest(new_install=new_install), mock.patch(
                        "installer.runtime.board_firmware.existing_installation", return_value=not new_install):
                    overview = install_flow.plan_install(
                        self.paths, self.manifest, environ=self.env, urlopen=moonraker_urlopen(),
                        run=lambda command, **kwargs: CompletedProcess(command, 3, "inactive\n"))
                    self.assertEqual(overview.printer_id, "q2")
                    self.assertEqual([question.id for question in overview.questions
                                      if question.id != install_flow.AUTO_UPDATES], [])
            self.assertNotIn("vo_screen_unavailable", screen_switch.blockers(self.paths, root=self.root))


class SocketUnitCase:
    """The service and socket of `SERVICE`, which runs only when used: install enables only the socket, a new program or
    unit restarts the socket, which restarts the service only if it runs, and uninstall stops the socket and with it the
    service."""

    SERVICE: types.ModuleType
    OPERATIONS: tuple[str, ...]

    def setUp(self) -> None:
        printer_root = copy_base_runtime(homing_patched=True)
        self.root = fake_system_root()
        self.env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot = printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.commands: list[list[str]] = []
        self.fail_socket = False
        self.ledger = {"policy": {"system_optimizations": "disabled", "ai_detection": "unset"}, "restore_preimages": {}, "actions": []}

    def host(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def run_host(self, command, **kwargs):
        actual = list(command[4:] if list(command[:4]) == ["sudo", "-S", "-p", ""] else command)
        self.commands.append(actual)
        if actual == ["systemctl", "restart", self.SERVICE.SOCKET] and self.fail_socket:
            return CompletedProcess(command, 1, stdout=f"Job for {self.SERVICE.SOCKET} failed.")
        return fake_host_run(self.root)(command, **kwargs)

    def apply(self, operations: tuple[str, ...] | None = None) -> str:
        output = io.StringIO()
        with mock.patch.object(system_optimizations, "_selected_operation_ids", return_value=operations or self.OPERATIONS):
            self.ledger = apply_system_optimizations(
                paths=self.paths, spec=self.manifest.system_optimizations, ledger=self.ledger,
                reporter=PlainReporter(output), input_stream=io.StringIO(), environ=self.env, source="test",
                run=self.run_host, urlopen=moonraker_urlopen())
        return output.getvalue()

    def uninstall(self) -> None:
        state = types.SimpleNamespace(system_ledger=self.ledger)
        system_optimizations.restore_system_optimizations(
            paths=self.paths, manifest=self.manifest, state=state, reporter=PlainReporter(io.StringIO()),
            input_stream=io.StringIO(), environ=self.env, include_optional=True, run=self.run_host,
            urlopen=moonraker_urlopen())

    def started(self) -> list[str]:
        return [command[-1] for command in self.commands if command[:2] in (["systemctl", "restart"], ["systemctl", "start"])]

    def test_the_units_go_in_only_with_the_program(self) -> None:
        self.apply(self.OPERATIONS[1:])
        self.assertFalse(self.host(self.SERVICE.SERVICE_FILE).exists())
        self.assertFalse(self.host(self.SERVICE.SOCKET_FILE).exists())

    def test_install_enables_the_socket_only_and_uninstall_stops_and_removes_both(self) -> None:
        self.apply()
        self.assertEqual(self.host(self.SERVICE.SERVICE_FILE).read_text(), self.SERVICE.SERVICE_CONTENT)
        self.assertEqual(self.host(self.SERVICE.SOCKET_FILE).read_text(), self.SERVICE.SOCKET_CONTENT)
        self.assertIn(["systemctl", "enable", "--no-reload", self.SERVICE.SOCKET], self.commands)
        self.assertNotIn(["systemctl", "enable", "--no-reload", self.SERVICE.SERVICE], self.commands)
        # The service itself never starts at install; the socket does, once.
        self.assertEqual(self.started(), [self.SERVICE.SOCKET])

        self.commands.clear()
        self.apply()
        self.assertEqual(self.started(), [])

        self.uninstall()
        self.assertIn(["systemctl", "disable", "--now", "--no-reload", self.SERVICE.SOCKET], self.commands)
        self.assertFalse(self.host(self.SERVICE.SERVICE_FILE).exists())
        self.assertFalse(self.host(self.SERVICE.SOCKET_FILE).exists())
        self.assertNotIn(self.SERVICE.SOCKET, self.started())

    def test_a_new_program_restarts_the_socket(self) -> None:
        with mock.patch.object(vo_services, "bundled", return_value=EARLIER_BUILD):
            self.apply()
        self.commands.clear()
        self.apply()
        self.assertEqual(self.started().count(self.SERVICE.SOCKET), 1)
        self.assertNotIn(self.SERVICE.SERVICE, self.started())

    def test_a_unit_an_operator_wrote_is_kept(self) -> None:
        mine = "[Service]\nExecStart=/bin/true\n"
        self.host(self.SERVICE.SERVICE_FILE).parent.mkdir(parents=True, exist_ok=True)
        self.host(self.SERVICE.SERVICE_FILE).write_text(mine)
        output = self.apply()
        self.assertIn(f"Existing {self.SERVICE.SERVICE_FILE} is unrecognized and was preserved.", output)
        self.assertEqual(self.host(self.SERVICE.SERVICE_FILE).read_text(), mine)
        self.uninstall()
        self.assertEqual(self.host(self.SERVICE.SERVICE_FILE).read_text(), mine)

    def test_a_socket_that_doesnt_start_takes_the_install_back(self) -> None:
        self.fail_socket = True
        with self.assertRaises(SystemOptimizationApplyError):
            self.apply()
        for path in (self.SERVICE.SERVICE_FILE, self.SERVICE.SOCKET_FILE, PROGRAM):
            self.assertFalse(self.host(path).exists(), path)


class SshConsoleTests(SocketUnitCase, unittest.TestCase):
    """The SSH console (openspec/specs/valve-oil-system, "The console's service is installed with the package and runs
    only when used")."""

    SERVICE = ssh_console
    OPERATIONS = (vo_services.OPERATION, ssh_console.SERVICE_OPERATION, ssh_console.SOCKET_OPERATION)

    def test_the_unit_runs_the_shells_as_qidi_off_klippers_cpus(self) -> None:
        unit = ssh_console.SERVICE_CONTENT
        for line in ("Type=notify", "User=qidi", "KillMode=control-group", "Nice=10", "CPUAffinity=0 3",
                     f"PartOf={ssh_console.SOCKET}", "RuntimeDirectory=vo-ssh-console"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} ssh-console\n", unit)
        self.assertNotIn("[Install]", unit)
        self.assertIn(f"\nListenStream=127.0.0.1:{ssh_console.LISTEN_PORT}\n", ssh_console.SOCKET_CONTENT)


class ServiceUnitCase:
    """The unit of a service that is new with vo-services, `SERVICE`: it goes in only with the program, starts at install,
    restarts when the program changes, keeps a unit an operator wrote, and goes at uninstall."""

    SERVICE: types.ModuleType
    OPERATIONS: tuple[str, ...]

    def setUp(self) -> None:
        printer_root = copy_base_runtime(homing_patched=True)
        self.root = fake_system_root()
        self.env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot = printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.commands: list[list[str]] = []
        self.fail_start = False
        self.ledger = {"policy": {"system_optimizations": "disabled", "ai_detection": "unset"}, "restore_preimages": {}, "actions": []}

    def host(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def run_host(self, command, **kwargs):
        actual = list(command[4:] if list(command[:4]) == ["sudo", "-S", "-p", ""] else command)
        self.commands.append(actual)
        if actual == ["systemctl", "restart", self.SERVICE.UNIT] and self.fail_start:
            return CompletedProcess(command, 1, stdout=f"Job for {self.SERVICE.UNIT} failed.")
        return fake_host_run(self.root)(command, **kwargs)

    def apply(self, operations=None, restart_units=()) -> str:
        output = io.StringIO()
        with mock.patch.object(system_optimizations, "_selected_operation_ids", return_value=operations or self.OPERATIONS):
            self.ledger = apply_system_optimizations(
                paths=self.paths, spec=self.manifest.system_optimizations, ledger=self.ledger,
                reporter=PlainReporter(output), input_stream=io.StringIO(), environ=self.env, source="test",
                run=self.run_host, urlopen=moonraker_urlopen(), restart_units=restart_units)
        return output.getvalue()

    def uninstall(self) -> None:
        state = types.SimpleNamespace(system_ledger=self.ledger)
        system_optimizations.restore_system_optimizations(
            paths=self.paths, manifest=self.manifest, state=state, reporter=PlainReporter(io.StringIO()),
            input_stream=io.StringIO(), environ=self.env, include_optional=True, run=self.run_host,
            urlopen=moonraker_urlopen())

    def started(self) -> list[str]:
        return [command[-1] for command in self.commands if command[:2] in (["systemctl", "restart"], ["systemctl", "start"])]

    def test_the_unit_goes_in_only_with_the_program(self) -> None:
        self.apply(self.OPERATIONS[1:])
        self.assertFalse(self.host(self.SERVICE.UNIT_FILE).exists())

    def test_install_starts_the_service_a_new_program_restarts_it_and_uninstall_removes_it(self) -> None:
        with mock.patch.object(vo_services, "bundled", return_value=EARLIER_BUILD):
            self.apply()
        self.assertEqual(self.host(self.SERVICE.UNIT_FILE).read_text(), self.SERVICE.UNIT_CONTENT)
        self.assertIn(["systemctl", "enable", "--no-reload", self.SERVICE.UNIT], self.commands)
        self.assertEqual(self.started().count(self.SERVICE.UNIT), 1)

        self.commands.clear()
        self.apply()
        self.assertEqual(self.started().count(self.SERVICE.UNIT), 1)
        self.commands.clear()
        self.apply()
        self.assertEqual(self.started(), [])

        self.uninstall()
        self.assertIn(["systemctl", "disable", "--now", "--no-reload", self.SERVICE.UNIT], self.commands)
        self.assertFalse(self.host(self.SERVICE.UNIT_FILE).exists())

    def test_a_unit_an_operator_wrote_is_kept(self) -> None:
        mine = "[Service]\nExecStart=/bin/true\n"
        self.host(self.SERVICE.UNIT_FILE).parent.mkdir(parents=True, exist_ok=True)
        self.host(self.SERVICE.UNIT_FILE).write_text(mine)
        output = self.apply()
        self.assertIn(f"Existing {self.SERVICE.UNIT_FILE} is unrecognized and was preserved.", output)
        self.assertEqual(self.host(self.SERVICE.UNIT_FILE).read_text(), mine)
        self.uninstall()
        self.assertEqual(self.host(self.SERVICE.UNIT_FILE).read_text(), mine)

    def test_a_service_that_doesnt_start_takes_the_install_back(self) -> None:
        self.fail_start = True
        with self.assertRaises(SystemOptimizationApplyError):
            self.apply()
        for path in (self.SERVICE.UNIT_FILE, PROGRAM):
            self.assertFalse(self.host(path).exists(), path)


def nginx_location(name: str) -> list[str]:
    """A location's lines in the package's nginx block, without comments."""
    block = remote_screen.NGINX_BLOCK
    start = block.index(f"    location {name} {{\n")
    return [line.strip() for line in block[start:block.index("\n    }\n", start)].splitlines()[1:]
            if not line.strip().startswith("#")]


class FilamentsServiceTests(ServiceUnitCase, unittest.TestCase):
    """The filament library's service (openspec/changes/add-valve-oil-filament-library, design "Contract")."""

    OPERATIONS = (vo_services.OPERATION, filaments_service.UNIT_OPERATION)
    SERVICE = filaments_service

    def test_the_install_restarts_the_service_for_the_library_it_changed(self) -> None:
        # It reads the database and writes the touchscreen's copy when it starts, so the shipped filaments an install
        # replaced reach both only through a restart. One that fails doesn't fail the install.
        self.apply()
        self.commands.clear()
        self.fail_start = True
        self.apply(restart_units=(filaments_service.UNIT,))
        self.assertEqual(self.started(), [filaments_service.UNIT])
        self.assertTrue(self.host(filaments_service.UNIT_FILE).exists())

    def test_the_service_runs_as_qidi_and_writes_only_the_library_folder(self) -> None:
        unit = filaments_service.UNIT_CONTENT
        for line in ("User=qidi", "ProtectSystem=strict", "ProtectHome=read-only", "NoNewPrivileges=yes",
                     f"ReadWritePaths=-{filaments_service.LIBRARY_DIR}", "Nice=10", "CPUAffinity=0"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} filaments\n", unit)
        self.assertIn(filaments_service.UNIT, vo_services.UNITS)

    def test_nginx_authorizes_the_library_as_it_does_the_add_ons(self) -> None:
        addons, filaments = nginx_location("/vo-addons/"), nginx_location("/vo-filaments/")
        self.assertEqual(filaments[0], "auth_request /vo-filaments-auth;")
        self.assertEqual(filaments[1], f"proxy_pass http://127.0.0.1:{filaments_service.LISTEN_PORT}/;")
        self.assertIn("client_max_body_size 64k;", filaments)
        self.assertEqual(nginx_location("= /vo-filaments-auth"), nginx_location("= /vo-addons-auth"))
        self.assertEqual(addons[0], "auth_request /vo-addons-auth;")


class NotifyServiceTests(ServiceUnitCase, unittest.TestCase):
    """The notifications service (openspec/specs/valve-oil-system, "The printer sends notifications")."""

    OPERATIONS = (vo_services.OPERATION, notify_service.UNIT_OPERATION)
    SERVICE = notify_service

    def test_the_unit_runs_as_qidi_and_nginx_authorizes_it(self) -> None:
        unit = notify_service.UNIT_CONTENT
        for line in ("User=qidi", "ProtectSystem=strict", "NoNewPrivileges=yes", "ReadWritePaths=/home/qidi",
                     "Nice=19", "CPUAffinity=0"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} notify\n", unit)
        self.assertIn(notify_service.UNIT, vo_services.UNITS)
        notify = nginx_location("/vo-notify/")
        self.assertEqual(notify[0], "auth_request /vo-notify-auth;")
        self.assertEqual(notify[1], f"proxy_pass http://127.0.0.1:{notify_service.LISTEN_PORT}/;")
        self.assertEqual(nginx_location("= /vo-notify-auth"), nginx_location("= /vo-addons-auth"))

    def test_uninstall_removes_the_cache_and_keeps_the_destinations(self) -> None:
        cache = self.paths.printer_data_root.parent / notify_service.CACHE
        (cache / "apprise-1").mkdir(parents=True)
        destinations = self.paths.printer_data_root / "valve_oil/notifications.json"
        destinations.parent.mkdir(exist_ok=True)
        destinations.write_text("{}")
        notify_service.remove_cache(self.paths)
        self.assertFalse(cache.exists())
        self.assertTrue(destinations.exists())
        notify_service.remove_cache(self.paths)


class SharesServiceTests(SocketUnitCase, unittest.TestCase):
    """The network share's service (openspec/specs/valve-oil-system, "Share connections never pile up")."""

    SERVICE = shares_service
    OPERATIONS = (vo_services.OPERATION, shares_service.SERVICE_OPERATION, shares_service.SOCKET_OPERATION)

    def test_the_unit_ends_a_use_with_the_service_and_nginx_authorizes_it(self) -> None:
        unit = shares_service.SERVICE_CONTENT
        for line in ("Type=notify", "User=qidi", "KillMode=control-group", "TimeoutStopSec=5", "Restart=no",
                     f"PartOf={shares_service.SOCKET}", "NoNewPrivileges=yes", "ProtectSystem=strict",
                     "AmbientCapabilities=CAP_NET_BIND_SERVICE", "CapabilityBoundingSet=CAP_NET_BIND_SERVICE"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertIn(f"\nExecStart={PROGRAM} shares\n", unit)
        self.assertNotIn("[Install]", unit)
        self.assertIn(f"\nListenStream=127.0.0.1:{shares_service.LISTEN_PORT}\n", shares_service.SOCKET_CONTENT)
        self.assertIn(shares_service.SOCKET, vo_services.UNITS)
        shares = nginx_location("/vo-shares/")
        self.assertEqual(shares[0], "auth_request /vo-shares-auth;")
        self.assertEqual(shares[1], f"proxy_pass http://127.0.0.1:{shares_service.LISTEN_PORT}/;")
        self.assertEqual(nginx_location("= /vo-shares-auth"), nginx_location("= /vo-addons-auth"))

    def test_uninstall_removes_the_cache_and_keeps_the_settings_and_copies(self) -> None:
        cache = self.paths.printer_data_root.parent / shares_service.CACHE
        cache.mkdir(parents=True)
        settings = self.paths.printer_data_root / "valve_oil/share.json"
        copy = self.paths.printer_data_root / "gcodes/Share/part.gcode"
        for kept in (settings, copy):
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_text("{}")
        shares_service.remove_cache(self.paths)
        self.assertFalse(cache.exists())
        self.assertTrue(settings.exists() and copy.exists())
        shares_service.remove_cache(self.paths)


if __name__ == "__main__":
    unittest.main()
