"""Install, update, rollback, and uninstall manage vo-services, the program Valve Oil's moved services run from, and the
units and Python files of the services it replaces (openspec/specs/installer-lifecycle, "The services' program is
installed and removed with the package"). vo-qidi-block is the first service it runs."""
from __future__ import annotations

import dataclasses
import io
import types
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from installer.runtime import qidi_agent, system_optimizations, vo_services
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
PYTHON = qidi_agent.BLOCK_PYTHON.file
UNIT = qidi_agent.BLOCK_UNIT_FILE
BLOCK = qidi_agent.BLOCK_UNIT
OPERATIONS = (vo_services.OPERATION, qidi_agent.BLOCK_PYTHON.operation, qidi_agent.BLOCK_UNIT_OPERATION)
# What a release before the move installed, the Python file and a unit that runs it.
EARLIER_PYTHON = "# vo:qidi-block\n\"\"\"Keeps the printer from reaching QIDI.\"\"\"\nprint('blocking')\n"
EARLIER_UNIT = qidi_agent.BLOCK_UNIT_CONTENT.replace(
    f"ConditionPathExists={PROGRAM}", f"ConditionPathExists={PYTHON}").replace(
    f"ExecStart={PROGRAM} qidi-block", f"ExecStart=/usr/bin/python3 -I -S {PYTHON}")
EARLIER_BUILD = b"\x7fELF" + b"\0" * 60 + vo_services.MARKER + b"\0an earlier build\0"


def earlier_release_patches() -> dict:
    """The block's patches as a release before the move made them."""
    def created(content):
        return lambda current: content if current in ("", content) else (_ for _ in ()).throw(AssertionError(current))
    return {
        qidi_agent.BLOCK_PYTHON.operation: dataclasses.replace(
            GUARDED_FILE_PATCHES[qidi_agent.BLOCK_PYTHON.operation], patch=created(EARLIER_PYTHON), removes=False),
        qidi_agent.BLOCK_UNIT_OPERATION: dataclasses.replace(
            GUARDED_FILE_PATCHES[qidi_agent.BLOCK_UNIT_OPERATION], patch=created(EARLIER_UNIT)),
    }


class VoServicesInstallTests(unittest.TestCase):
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
        if actual == ["systemctl", "restart", BLOCK] and self.fail_start and self.new_service_in_place():
            # A Type=notify service that exits before READY=1 fails its start.
            return CompletedProcess(command, 1, stdout="Job for vo-qidi-block.service failed.")
        return fake_host_run(self.root)(command, **kwargs)

    def new_service_in_place(self) -> bool:
        """Whether the unit runs this release's program, the start that fails in the rollback tests."""
        program = self.host(PROGRAM)
        return (f"ExecStart={PROGRAM}" in self.host(UNIT).read_text() and program.is_file()
                and program.read_bytes() == vo_services.bundled())

    def apply(self, *, patches: dict | None = None, operations=OPERATIONS) -> str:
        output = io.StringIO()
        with mock.patch.object(system_optimizations, "_selected_operation_ids", return_value=operations), \
                mock.patch.dict(GUARDED_FILE_PATCHES, patches or {}):
            self.ledger = apply_system_optimizations(
                paths=self.paths, spec=self.manifest.system_optimizations, ledger=self.ledger,
                reporter=PlainReporter(output), input_stream=io.StringIO(), environ=self.env, source="test",
                block_qidi_updates=True, run=self.run_host, urlopen=moonraker_urlopen())
        return output.getvalue()

    def install_earlier_release(self) -> None:
        with mock.patch.object(system_optimizations, "_vo_services_current", return_value=True):
            self.apply(patches=earlier_release_patches(), operations=OPERATIONS[1:])
        self.assertEqual(self.host(PYTHON).read_text(), EARLIER_PYTHON)
        self.commands.clear()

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
        self.assertEqual(self.host(UNIT).read_text(), qidi_agent.BLOCK_UNIT_CONTENT)
        self.assertIn(f"ExecStart={PROGRAM} qidi-block\n", qidi_agent.BLOCK_UNIT_CONTENT)

    def test_install_puts_the_program_in_place_and_uninstall_removes_it(self) -> None:
        self.apply()
        self.assert_runs_from_the_program()
        self.assertFalse(self.host(PYTHON).exists())
        self.assertEqual(self.restarts(), [BLOCK])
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
        self.assertFalse(self.host(UNIT).exists())
        self.assertIn(["systemctl", "disable", "--now", "--no-reload", BLOCK], self.commands)

    def test_an_update_moves_the_service_and_removes_its_python_file(self) -> None:
        self.install_earlier_release()
        self.apply()
        self.assert_runs_from_the_program()
        self.assertFalse(self.host(PYTHON).exists())
        self.assertEqual(self.restarts(), [BLOCK])
        # The Python file was the package's from the start, so uninstall has nothing of it to put back.
        self.assertEqual(self.ledger["restore_preimages"][qidi_agent.BLOCK_PYTHON.operation], {"path": PYTHON, "exists": False})
        self.uninstall()
        for path in (PROGRAM, PYTHON, UNIT, vo_services.DIRECTORY):
            self.assertFalse(self.host(path).exists(), path)

    def test_a_python_file_an_operator_changed_is_kept_and_not_run(self) -> None:
        self.install_earlier_release()
        changed = EARLIER_PYTHON + "# my change\n"
        self.host(PYTHON).write_text(changed)
        output = self.apply()
        self.assertIn(f"{qidi_agent.LABELS[qidi_agent.BLOCK_PYTHON.operation]} was modified after install and was preserved.", output)
        self.assertEqual(self.host(PYTHON).read_text(), changed)
        self.assert_runs_from_the_program()

    def test_a_service_that_doesnt_start_puts_the_earlier_release_back(self) -> None:
        self.install_earlier_release()
        self.fail_start = True
        with self.assertRaises(SystemOptimizationApplyError) as failed:
            self.apply()
        self.assertIn("vo-qidi-block.service", str(failed.exception.message) + "\n".join(map(" ".join, self.commands)))
        self.assertEqual(self.host(PYTHON).read_text(), EARLIER_PYTHON)
        self.assertEqual(self.host(UNIT).read_text(), EARLIER_UNIT)
        self.assertFalse(self.host(PROGRAM).exists())
        self.assertFalse(self.host(vo_services.DIRECTORY).exists())
        # The earlier unit is enabled and running again, not left stopped.
        failed_at = self.commands.index(["systemctl", "restart", BLOCK])
        after = self.commands[failed_at + 1:]
        self.assertIn(["systemctl", "enable", "--no-reload", BLOCK], after)
        self.assertIn(["systemctl", "restart", BLOCK], after)
        self.assertNotIn(["systemctl", "disable", "--now", "--no-reload", BLOCK], after)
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
        self.assertEqual(self.restarts(), [BLOCK])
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
        self.assertEqual(self.host(PYTHON).read_text(), EARLIER_PYTHON)
        self.assertEqual(self.host(UNIT).read_text(), EARLIER_UNIT)
        self.assertEqual(self.restarts(), [])


if __name__ == "__main__":
    unittest.main()
