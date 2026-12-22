"""The crash runner's pieces, the unreached scan, and the counterexamples the first crash runs found, each cut where it
was found (installer/tests/safety/crash.py)."""
from __future__ import annotations

import ast
import contextlib
import json
import tempfile
import unittest
from pathlib import Path

from installer.tests.host.commands import Recorder
from installer.tests.safety import crash, scenarios, start_states, unreached
from installer.tests.safety.crash import Case, Step


def _step(seq: int, kind: str, stack: tuple[str, ...]) -> Step:
    return Step(seq, kind, (), stack[0], stack)


class CaseIdTests(unittest.TestCase):
    def test_every_kind_of_case_parses_back_from_its_id(self):
        for case in (Case("uncut", "install-max4-stock"), Case("cut", "install-max4-stock", 22),
                     Case("fail", "install-max4-stock", 281), Case("recovery-cut", "install-max4-stock", 811, 4)):
            self.assertEqual(Case.parse(case.id), case)
        with self.assertRaises(ValueError):
            Case.parse("crash/install-max4-stock/cut-")


class RunListTests(unittest.TestCase):
    def test_the_contract_and_the_run_list_agree(self):
        self.assertEqual(scenarios.check_run_list(), [])

    def test_every_operation_runs_on_every_printer_from_every_start_state_it_can_reach(self):
        import yaml

        contract = yaml.safe_load(start_states.START_STATES_FILE.read_text(encoding="utf-8"))
        operations = [entry["name"] for entry in contract["operations"]]
        run = {(item.operation, item.printer, item.start) for item in scenarios.scenarios()}
        for state in contract["start_states"]:
            for printer in state["printers"]:
                for operation in operations:
                    with self.subTest(operation=operation, printer=printer, start=state["name"]):
                        pair = (operation, state["name"])
                        # An operation that starts on an older firmware runs only on a printer that has one.
                        has_firmware = (operation not in scenarios.STARTS_ON
                                        or scenarios.STARTS_ON[operation](printer) is not None)
                        if pair in scenarios.NOT_RUN or pair in scenarios.NOT_COVERED or not has_firmware:
                            self.assertNotIn((operation, printer, state["name"]), run)
                        else:
                            self.assertIn((operation, printer, state["name"]), run)
        self.assertEqual({printer for _operation, printer, _start in run}, set(start_states.PRINTERS))
        self.assertEqual(len(run), len(scenarios.scenarios()))

    def test_a_firmware_update_starts_on_the_newest_firmware_the_release_updates_each_printer_from(self):
        manifest = start_states.load_manifest(start_states.REPO_ROOT / "installer/package.yaml")
        starts = {scenario.printer: scenario.firmware_version for scenario in scenarios.scenarios()
                  if scenario.operation == "firmware_update"}
        expected = {}
        for printer in manifest.printers:
            older = [key for key in printer.firmware if printer.target_firmware.can_update_from(key)]
            if older and printer.id in start_states.PRINTERS:
                expected[printer.id] = older[-1]
        self.assertEqual(starts, expected)
        self.assertTrue(expected)


class NamedRecoveryTests(unittest.TestCase):
    def test_a_refusal_is_recovered_by_the_command_it_names_and_by_nothing_when_it_names_none(self):
        self.assertIs(scenarios.named_recovery("Run ./install.sh --uninstall to finish."), scenarios.uninstall)
        self.assertIs(scenarios.named_recovery("Run ./restore.sh, then ./install.sh."), scenarios.restore)
        self.assertIs(scenarios.named_recovery("Run ./install.sh again."), scenarios.install)
        self.assertIsNone(scenarios.named_recovery("Cannot continue because you're missing these things."))


class CutChoiceTests(unittest.TestCase):
    def test_pr_depth_cuts_the_first_and_last_change_of_each_stack_and_after_the_last(self):
        loop, other = ("a.py:1 in f", "b.py:9 in g"), ("a.py:5 in h",)
        steps = [_step(0, "write", loop), _step(1, "flush", loop), _step(2, "write", loop), _step(3, "flush", loop),
                 _step(4, "write", loop), _step(5, "rename", other), _step(6, "write", loop)]
        self.assertEqual(crash.pr_cuts(steps), [0, 1, 3, 5, 6, 7])

    def test_pr_depth_fails_the_first_and_last_of_each_command_from_each_stack(self):
        stack = ("a.py:1 in f",)
        commands = [Step(index, "command", (argv,), stack[0], stack)
                    for index, argv in enumerate(("sync /a", "sync /b", "mv /a /b", "sync /c"))]
        self.assertEqual(crash.pr_failures(commands), [0, 2, 3])


class FailingCommandsTests(unittest.TestCase):
    def test_only_the_chosen_command_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            host = crash.FailingCommands(root, fail_at=1, recorder=Recorder(root))
            self.assertEqual(host(["mkdir", "-p", str(root / "a")]).returncode, 0)
            self.assertNotEqual(host(["mkdir", "-p", str(root / "b")]).returncode, 0)
            self.assertEqual(host(["mkdir", "-p", str(root / "c")]).returncode, 0)
            self.assertEqual(host.failed, f"mkdir -p {root / 'b'}")
            self.assertEqual(sorted(path.name for path in root.iterdir() if path.name in "abc"), ["a", "c"])

    def test_a_command_sudo_refuses_at_the_chosen_index_is_the_failed_command(self):
        # With the operator's password changed, sudo refuses the first probe before it runs, as in the uncut run;
        # the case is that refusal, not an operation that ran fewer commands.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "sudo.json").write_text(json.dumps({"qidi": {"password": "changed", "sudo": True}}),
                                            encoding="utf-8")
            host = crash.FailingCommands(root, fail_at=0, recorder=Recorder(root))
            self.assertNotEqual(host(["sudo", "-S", "-p", "", "-k", "-v"], input="qidi\n").returncode, 0)
            self.assertEqual(host.failed, "-k -v (refused by sudo)")
            host = crash.FailingCommands(root, fail_at=1, recorder=Recorder(root))
            host(["sudo", "-S", "-p", "", "-k", "-v"], input="qidi\n")
            self.assertIsNone(host.failed)


class UnreachedScanTests(unittest.TestCase):
    def _sites(self, source: str) -> list[unreached.Site]:
        return unreached._sites(ast.parse(source), "installer/runtime/x.py")

    def test_the_scan_finds_calls_that_change_the_printer_and_skips_reads(self):
        sites = self._sites(
            "def f(path, run):\n"
            "    path.write_text('x')\n"
            "    open(path, 'rb').read()\n"
            "    open(path, 'a').write('y')\n"
            "    'a-b'.replace('-', '_')\n"
            "    when.replace(tzinfo=None), dataclasses.replace(result, done=True)\n"
            "    os.replace(path, path)\n"
            "    run(['systemctl', 'restart', 'x'])\n"
            "    shutil.rmtree(\n"
            "        path)\n")
        self.assertEqual([(site.line, site.call) for site in sites],
                         [(2, "path.write_text(...)"), (4, "open(...)"), (7, "os.replace(...)"), (8, "run(...)"),
                          (9, "shutil.rmtree(...)")])
        self.assertEqual({site.function for site in sites}, {"f"})

    def test_a_frame_on_any_line_of_a_call_reaches_it(self):
        sites = self._sites("def f(path):\n    shutil.rmtree(\n        path)\n    path.unlink()\n")
        missed = unreached.unreached(sites, {"installer/runtime/x.py:3"})
        self.assertEqual([site.describe() for site in missed], ["installer/runtime/x.py:4 in f: path.unlink(...)"])

    def test_a_new_write_in_the_runner_is_found_with_its_line(self):
        source = (unreached.REPO_ROOT / "installer/runtime/runner.py").read_text(encoding="utf-8")
        lines = source.splitlines()
        lines.append("def _scratch(paths):\n    (paths.printer_data_root / 'scratch').write_text('x')")
        sites = unreached._sites(ast.parse("\n".join(lines)), "installer/runtime/runner.py")
        reached = {f"{site.file}:{site.line}" for site in sites}
        missed = unreached.unreached(sites, reached - {f"installer/runtime/runner.py:{len(lines) + 1}"})
        self.assertEqual([site.describe() for site in missed],
                         [f"installer/runtime/runner.py:{len(lines) + 1} in _scratch: "
                          "(paths.printer_data_root / 'scratch').write_text(...)"])


class _CounterexampleCuts(unittest.TestCase):
    """Cuts the first PR-depth runs of a Max 4 install from stock failed, at the same points in the run. The tests are
    in its subclasses, each with this setup, so the core test runner can run them on different workers."""

    @classmethod
    def setUpClass(cls):
        scenario = scenarios.by_id("install-max4-stock")
        cls.stack = contextlib.ExitStack()
        fix = start_states.fixture(scenario.printer, scenario.firmware_version)
        cls.stack.enter_context(fix.active())
        cls.context = crash._Context(scenario, fix)
        listed = crash._parallel(cls.context, [Case("uncut", scenario.id)], 1)[0]
        assert not listed.problems, listed.problems
        cls.context.listed, cls.context.baseline = listed, listed.baseline
        cls.steps = listed.steps

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def _index(self, predicate, start: int = 0) -> int:
        return next(step.seq for step in self.steps[start:] if predicate(step))

    def _holds(self, index: int, properties: tuple[str, ...]) -> None:
        result = crash._parallel(self.context, [Case("cut", self.context.scenario.id, index)], 1)[0]
        found = [(prop, text) for prop, text in result.problems if prop in (*properties, "harness")]
        self.assertEqual(found, [], f"cut before change {index}: {self.steps[index].describe()}")

    def _rollback(self) -> tuple[int, list[Step]]:
        """A cut before the patch after moonraker.asvc's, with the journal naming every patch before it for
        rollback, and the rollback the next install makes."""
        asvc = "/home/qidi/printer_data/moonraker.asvc"
        renamed = self._index(lambda step: step.kind == "rename" and step.paths[-1] == asvc)
        cut = self._index(lambda step: step.kind == "write" and step.paths[0].endswith(".tmp")
                          and ".vo-" in step.paths[0], renamed + 1)
        first = crash._parallel(self.context, [Case("cut", self.context.scenario.id, cut)], 1)[0]
        return cut, first.recovery_steps

    def _rollback_holds(self, cut: int, second: int, properties: tuple[str, ...]) -> None:
        result = crash._parallel(self.context, [Case("recovery-cut", self.context.scenario.id, cut, second)], 1)[0]
        found = [(prop, text) for prop, text in result.problems if prop in (*properties, "harness")]
        self.assertEqual(found, [])


class CounterexampleTests(_CounterexampleCuts):
    """Cuts in the install itself."""

    def test_saved_variables_the_install_saved_survive_a_later_cut(self):
        # Klipper's SAVE_VARIABLE writes the file without fsync, and nothing flushed it before.
        last = max(step.seq for step in self.steps
                   if step.kind == "write" and step.paths[0].endswith("/config/saved_variables.cfg"))
        self._holds(self._index(lambda step: step.kind != "flush", last + 1), ("S1.4",))

    def test_saved_variables_survive_a_cut_before_the_flush_after_a_save(self):
        # QIDI's SAVE_VARIABLE writes saved_variables.cfg in place without fsync, and a cut before the install's flush
        # left the operator's file empty.
        flushes = [step.seq for step in self.steps if step.kind == "flush"
                   and step.paths == ("/home/qidi/printer_data/config/saved_variables.cfg",)]
        self.assertTrue(flushes)
        for index in flushes:
            with self.subTest(cut=index):
                self._holds(index, ("S1.4", "S1.6"))

    def test_a_guarded_patch_is_whole_once_a_later_flush_of_its_folder_keeps_its_name(self):
        # moonraker.asvc came back empty once the journal's flush of printer_data kept the rename.
        renamed = self._index(lambda step: step.kind == "rename"
                              and step.paths[-1] == "/home/qidi/printer_data/moonraker.asvc")
        flushed = self._index(lambda step: step.kind == "flush" and step.paths == ("/home/qidi/printer_data",),
                              renamed)
        self._holds(flushed + 1, ("S1.3",))

    def test_a_file_two_patches_change_recovers_after_a_cut_before_the_second(self):
        # The guarded patch backed up the 3MF patch's output while that in-place write could still be lost, and the
        # recovery then refused metadata.py for good.
        metadata = "/home/qidi/moonraker/moonraker/components/file_manager/metadata.py"
        first = self._index(lambda step: step.kind == "write" and step.paths[0] == metadata)
        second = self._index(lambda step: step.kind == "write" and step.paths[0].startswith(metadata + ".vo-"), first)
        self._holds(second, ("S1.5",))

    def test_host_changes_stay_recorded_until_the_state_that_records_them_is_saved(self):
        # The journal was cleared after each change and the ledger saved only at the end, so a cut before the state
        # was saved left every host change with no record, which uninstall then left behind.
        saved = max(step.seq for step in self.steps
                    if step.kind == "rename" and step.paths[-1] == "/home/qidi/printer_data/config/vo_state.yaml")
        self._holds(saved, ("S1.5", "S1.6"))

    def test_a_section_replaced_whatever_it_holds_is_known_to_the_install_after_a_cut(self):
        # The install after the cut found QIDI's BED_MESH_CALIBRATE gone, took it for one the operator had removed, and
        # uninstall left bed_mesh.cfg without it.
        deleted = self._index(lambda step: step.kind == "rename" and step.paths[-1]
                              == "/home/qidi/printer_data/config/klipper-macros-qd/bed_mesh.cfg")
        self._holds(self._index(lambda step: step.kind != "flush", deleted + 1), ("S1.4", "S1.6"))

    def test_a_staged_file_a_failed_rm_left_is_removed(self):
        # `rm -f` of a guarded patch's staged copy failed, and neither the install nor uninstall removed what it left.
        for path in ("/usr/local/lib/valve-oil/vo-services.vo-", "/etc/ssh/sshd_config.d/vo-limits.conf.vo-"):
            index = next(step.seq for step in self.context.listed.commands
                         if step.paths and step.paths[0].startswith("rm -f " + path))
            with self.subTest(command=self.context.listed.commands[index].describe()):
                result = crash._parallel(self.context, [Case("fail", self.context.scenario.id, index)], 1)[0]
                found = [(prop, text) for prop, text in result.problems if prop in ("S1.6", "S1.8", "harness")]
                self.assertEqual(found, [])

    def test_a_service_unit_is_never_on_storage_without_the_program_it_runs(self):
        # vo-zram-swap.service lasted while the folder it runs its script from was lost.
        enabled = self._index(lambda step: step.kind == "service" and "vo-zram-swap.service" in step.describe()
                              and "verb=enable" in step.detail)
        self._holds(enabled + 1, ("S1.1",))


class RollbackCounterexampleTests(_CounterexampleCuts):
    """Cuts in the rollback the next install makes."""

    def test_a_rollback_of_a_guarded_patch_is_whole_after_a_cut_in_it(self):
        # The rollback put moonraker.asvc back unflushed, and a later flush of printer_data kept it empty.
        asvc = "/home/qidi/printer_data/moonraker.asvc"
        cut, steps = self._rollback()
        restored = next(step.seq for step in steps if step.kind == "rename" and step.paths[-1] == asvc)
        flushed = next(step.seq for step in steps[restored:]
                       if step.kind == "flush" and step.paths == ("/home/qidi/printer_data",))
        self._rollback_holds(cut, flushed + 1, ("S1.3",))

    def test_a_rollback_cut_after_it_put_back_both_patches_of_a_file_finishes_next_time(self):
        # Run again, the rollback found metadata.py at QIDI's original, which the later patch's preimage (the 3MF
        # patch's output) isn't, and refused it for good.
        metadata = "/home/qidi/moonraker/moonraker/components/file_manager/metadata.py"
        cut, steps = self._rollback()
        # The rollback's two renames onto metadata.py come first, before the install patches it again.
        restored = [step.seq for step in steps if step.kind == "rename" and step.paths[-1] == metadata][:2]
        after = next(step.seq for step in steps[restored[-1] + 1:] if step.kind != "flush")
        self._rollback_holds(cut, after, ("S1.5",))

    def test_a_file_a_rollback_removed_stays_removed_once_its_journal_is_cleared(self):
        # The rollback removed the files the install made without flushing their folders, then cleared its journal,
        # so a cut brought them back with nothing that knew them, and uninstall left them behind.
        zram = "/usr/local/lib/vo-zram-swap."
        cut = self._index(lambda step: step.kind == "write" and step.paths[0].startswith(zram))
        steps = crash._parallel(self.context, [Case("cut", self.context.scenario.id, cut)], 1)[0].recovery_steps
        removed = next(step.seq for step in steps if step.kind == "remove" and step.paths[0].startswith("/etc/")
                       and "_restore_preimage_for_operation" in " ".join(step.stack))
        journal = next(step.seq for step in steps[removed:] if step.kind == "remove"
                       and step.paths[0] == "/home/qidi/printer_data/.vo_system_journal.json")
        cleared = next(step.seq for step in steps[journal:]
                       if step.kind == "flush" and step.paths == ("/home/qidi/printer_data",))
        self._rollback_holds(cut, cleared + 1, ("S1.6",))


class SharedCutTests(_CounterexampleCuts):
    """One run of the operation cutting many cases."""

    def test_one_run_of_the_operation_cuts_as_a_run_for_each_cut_does(self):
        # crash.run cuts every case from one run of the operation in each worker, copying each cut out and covering a
        # cut whose copy is the same printer as an earlier one; each must judge as a run cut there alone does.
        flush = self._index(lambda step: step.kind == "flush", 40)
        indices = [0, 1, flush, flush + 1, len(self.steps)]
        cases = [Case("cut", self.context.scenario.id, index) for index in indices]
        alone = {result.case.index: result for result in crash._parallel(self.context, cases, 2)}
        shared = Path(tempfile.mkdtemp(prefix="vo-crash-test-states-"))
        self.addCleanup(__import__("shutil").rmtree, shared, ignore_errors=True)
        self.context.shared, self.context.jobs = shared, 2
        try:
            together = crash._cut_cases(self.context, cases)
            crash.share(together)
        finally:
            self.context.shared, self.context.jobs = None, 1
        self.assertTrue(any(result.covered_by for result in together))
        for result in together:
            first = alone[result.case.index]
            # Names with the time and a random part in them differ from run to run.
            self.assertEqual({key: [crash._normalise(path) for path in paths] for key, paths in result.lost.items()},
                             {key: [crash._normalise(path) for path in paths] for key, paths in first.lost.items()},
                             result.case.id)
            self.assertEqual(sorted(_normal(result.problems)), sorted(_normal(first.problems)), result.case.id)
            self.assertEqual(result.next_run, first.next_run, result.case.id)


class _UninstallCounterexampleCuts(unittest.TestCase):
    """Cuts and command failures of a Max 4 uninstall from an installed printer that left Valve Oil's changes behind,
    and the runs from other start states that did. The tests are in its subclasses, each with this setup, so the core
    test runner can run them on different workers."""

    @classmethod
    def setUpClass(cls):
        cls.stack = contextlib.ExitStack()
        cls.contexts = {}

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def _context(self, scenario_id: str):
        if scenario_id not in self.contexts:
            scenario = scenarios.by_id(scenario_id)
            fix = start_states.fixture(scenario.printer, scenario.firmware_version)
            self.stack.enter_context(fix.active())
            context = crash._Context(scenario, fix)
            listed = crash._parallel(context, [Case("uncut", scenario.id)], 1)[0]
            context.listed, context.baseline = listed, listed.baseline
            self.contexts[scenario_id] = (context, listed)
        return self.contexts[scenario_id]

    def _holds(self, scenario_id: str, case: Case, properties: tuple[str, ...] = ("S1.1", "S1.6")) -> None:
        context, _ = self._context(scenario_id)
        result = crash._parallel(context, [case], 1)[0]
        found = [(prop, text) for prop, text in result.problems if prop in (*properties, "harness")]
        self.assertEqual(found, [], case.id)

    def _cut_before(self, scenario_id: str, predicate) -> None:
        _, listed = self._context(scenario_id)
        index = next(step.seq for step in listed.steps if predicate(step))
        self._holds(scenario_id, Case("cut", scenario_id, index))

    def _fail(self, scenario_id: str, command: str, properties: tuple[str, ...] = ("S1.1", "S1.6")) -> None:
        _, listed = self._context(scenario_id)
        index = next(step.seq for step in listed.commands if step.paths and step.paths[0] == command)
        self._holds(scenario_id, Case("fail", scenario_id, index), properties)


class UninstallCounterexampleTests(_UninstallCounterexampleCuts):
    """Cuts and failed commands in an uninstall from an installed printer."""

    def test_the_next_uninstall_removes_what_a_failed_removal_left(self):
        for command in ("systemctl disable --now --no-reload vo-zram-swap.service",
                        "rm -rf -- /usr/local/lib/vo-zram-swap.vo-removing",
                        "rmdir --ignore-fail-on-non-empty /etc/systemd/system/rockchip.service.d"):
            with self.subTest(command=command):
                self._fail("uninstall-max4-installed", command)

    def test_klipper_loads_after_a_failed_command_before_the_modules_go(self):
        # The config went back to naming Valve Oil's modules while they were already removed.
        self._fail("uninstall-max4-installed", "rm -f /etc/default/cpufrequtils", ("S1.1",))

    def test_no_reboot_is_owed_once_the_root_mount_is_put_back(self):
        self._cut_before("uninstall-max4-installed", lambda step: step.kind == "remove"
                         and step.paths[0] == "/home/qidi/printer_data/.vo_host_reboot_required")


class UninstallCutTests(_UninstallCounterexampleCuts):
    """More cuts in an uninstall, and the runs from other start states."""

    def test_the_next_uninstall_removes_what_a_cut_before_a_folders_removal_left(self):
        for folder in ("/usr/local/lib/valve-oil", "/etc/systemd/system/irqbalance.service.d"):
            with self.subTest(folder=folder):
                self._cut_before("uninstall-max4-installed", lambda step: step.kind == "remove"
                                 and step.paths[0] == folder)

    def test_a_change_a_qidi_update_lost_stays_recorded_when_the_host_cant_be_read(self):
        # findmnt failed while the install recovered the root mount change from the earlier ledgers, which dropped it
        # for good, and uninstall then left the drop-in and the reboot notice.
        scenario_id = "install-max4-qidi_update"
        _, listed = self._context(scenario_id)
        index = next(step.seq for step in listed.commands if step.paths and step.paths[0].startswith("findmnt ")
                     and any(" in _recovered_system_ledger" in frame for frame in step.stack))
        self._holds(scenario_id, Case("fail", scenario_id, index))

    def test_an_uninstall_cut_in_the_rewrite_of_the_moved_state_finishes(self):
        # The state had moved to its Valve Oil name with an earlier release's paths in it, and with no earlier name
        # left the next run never rewrote them.
        self._cut_before("uninstall-max4-tltg_era", lambda step: step.kind == "write"
                         and step.paths[0].startswith("/home/qidi/printer_data/config/.vo_state.yaml."))

    def test_an_uninstall_cut_after_the_state_went_finishes(self):
        # The kept ledger copy is all that names the host changes, and a pending Klipper restart still runs.
        self._cut_before("uninstall-max4-installed", lambda step: step.kind == "remove"
                         and step.paths[0] == "/home/qidi/printer_data/.vo_system_ledger.json")

    def test_a_restore_of_the_backup_from_before_the_install_leaves_uninstall_able_to_undo_the_host(self):
        # restore.sh put back the config from before the install, and uninstall then found nothing to undo.
        self._holds("restore-max4-installed", Case("uncut", "restore-max4-installed"), ("S1.6",))


class TouchscreenAppCutTests(_UninstallCounterexampleCuts):
    """Cuts and failed commands while QIDI's touchscreen app, as an earlier release left it, goes back as QIDI ships it.
    The app is QIDI's only way to draw a screen after an uninstall."""

    PROPERTIES = ("S1.1", "S1.3", "S1.6")

    def test_a_cut_anywhere_leaves_a_whole_app_and_the_next_run_finishes(self):
        client = "/home/qidi/QIDI_Client/"
        for scenario_id in ("uninstall-smart5-tltg_era", "update_now-smart5-tltg_era"):
            _, listed = self._context(scenario_id)
            steps = [step for step in listed.steps if step.paths and step.paths[0].startswith(client)]
            app = [step for step in steps if step.paths[0].startswith(client + "bin")]
            # The copy is on storage with its mode and owner before it takes the app's place.
            self.assertEqual([step.kind for step in app], ["write", "chmod", "chown", "flush", "rename", "flush"])
            cuts = [step.seq for step in app]
            removed = [step.seq for step in steps if step.kind == "remove" and "/remove_img_4" in step.paths[0]]
            image = next(step.seq for step in steps if step.kind == "rename" and "/access/" in step.paths[0])
            # An image QIDI has, the last one it hasn't, and the folder that held those, then with everything back.
            cuts += [image, removed[-2], removed[-1], steps[-1].seq + 1]
            for cut in cuts:
                with self.subTest(scenario=scenario_id, cut=cut):
                    self._holds(scenario_id, Case("cut", scenario_id, cut), self.PROPERTIES)

    def test_a_failed_command_leaves_a_whole_app_and_the_next_run_finishes(self):
        for scenario_id in ("uninstall-smart5-tltg_era", "update_now-smart5-tltg_era"):
            _, listed = self._context(scenario_id)
            commands = [step for step in listed.commands if step.paths and "/home/qidi/QIDI_Client/" in step.paths[0]]
            for command in ("install ", "chown ", "sync ", "mv ", "rmdir "):
                index = next(step.seq for step in commands if step.paths[0].startswith(command))
                with self.subTest(scenario=scenario_id, command=command):
                    self._holds(scenario_id, Case("fail", scenario_id, index), self.PROPERTIES)



def _normal(problems):
    return [(prop, crash._normalise(text)) for prop, text in problems]


if __name__ == "__main__":
    unittest.main()
