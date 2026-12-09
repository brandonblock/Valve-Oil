"""The launcher klipper.service runs at every Klipper start (installer/system/vo_klipper_launch.py): it starts Valve
Oil's Klipper only when the operator chose it and the tree the installer built still fits the printer, and QIDI's
command unchanged otherwise, on any error included. The tree here is built by the installer's own staging, so these
cases also hold the installer and the launcher to the same marker."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import klipper_tree
from installer.runtime.manifest import load_manifest
from installer.tests.helpers import REPO_ROOT, fake_klipper_tree, load_source, temp_path

LAUNCHER = load_source("vo_klipper_launch", klipper_tree.LAUNCHER_PAYLOAD)
FIRMWARE = "01.01.07.01"
SOC = {"version": FIRMWARE, "file": "QD_MAX4_SOC_01.01.07.01_Release_NA"}
QIDI_ARGS = ["/home/qidi/klipper/klippy/klippy.py", "/home/qidi/printer_data/config/printer.cfg",
             "-I", "/home/qidi/printer_data/comms/klippy.serial", "-l", "/home/qidi/printer_data/logs/klippy.log",
             "-a", "/home/qidi/printer_data/comms/klippy.sock"]


class _Started(BaseException):
    """What a successful exec does: the launcher never returns."""


class LauncherTests(unittest.TestCase):
    def setUp(self):
        root = temp_path("vo-klipper-launcher-")
        manifest, tree_source = fake_klipper_tree(root, load_manifest(REPO_ROOT / "installer/package.yaml"), FIRMWARE,
                                                  unit=False)
        with tree_source:
            tree = klipper_tree.plan(
                source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE, package_version="test",
                extra_modules=(), qidi_modules=manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE),
            )
            klipper_tree.stage(tree, root / "home/qidi/vo-klipper", qidi_klippy=root / "home/qidi/klipper/klippy", soc=SOC)
        self.root = root
        self.data = root / "home/qidi/printer_data"
        self.data.mkdir(parents=True)
        self.tree = root / "home/qidi/vo-klipper"
        self.qidi = root / "home/qidi/klipper/klippy"
        self.paths = {
            "qidi_workdir": str(root / "home/qidi/klipper"),
            "qidi_klippy": str(self.qidi),
            "tree_root": str(self.tree),
            "printer_data": str(self.data),
            "firmware_manifest": str(root / "firmware_manifest.json"),
            "dropin": str(root / "vo-klipper.conf"),
        }
        (root / "firmware_manifest.json").write_text(json.dumps({"SOC": SOC}), encoding="utf-8")
        (root / "vo-klipper.conf").write_text(klipper_tree.DROPIN_CONTENT, encoding="utf-8")
        self.choose("valve_oil")

    def choose(self, use):
        (self.data / klipper_tree.CHOICE_FILE).write_text(json.dumps({"use": use}), encoding="utf-8")

    def start(self, argv=QIDI_ARGS, paths=None, execve=None):
        """One Klipper start: what was executed, with what arguments, environment, and folder."""
        started = {}

        def execv(program, args):
            started.update(program=program, args=args, env=None, cwd=chdir.call_args_list[-1].args[0])
            raise _Started

        def default_execve(program, args, env):
            started.update(program=program, args=args, env=env, cwd=chdir.call_args_list[-1].args[0])
            raise _Started

        with mock.patch.object(LAUNCHER.os, "chdir") as chdir, self.assertRaises(_Started):
            LAUNCHER.main(list(argv), paths={**self.paths, **(paths or {})}, execv=execv, execve=execve or default_execve)
        return started

    def status(self):
        return json.loads((self.data / klipper_tree.STATUS_FILE).read_text(encoding="utf-8"))

    def check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            LAUNCHER.main(["--check"], paths=self.paths)
        return json.loads(out.getvalue())

    def test_each_reason_to_run_qidis_klipper(self):
        def touch_later(path):
            os.utime(path, ns=(path.stat().st_mtime_ns + 5_000_000_000,) * 2)

        def replace_same_size(path):
            path.write_bytes(bytes(byte ^ 1 for byte in path.read_bytes()))

        cases = {
            # name: (change, selected, would_run, code, available)
            "chosen, and everything fits": (lambda: None, "valve_oil", "valve_oil", "selected", True),
            "no choice made": (lambda: (self.data / klipper_tree.CHOICE_FILE).unlink(), "qidi", "qidi", "not_selected", True),
            "QIDI's Klipper chosen": (lambda: self.choose("qidi"), "qidi", "qidi", "not_selected", True),
            "a choice that can't be read": (lambda: (self.data / klipper_tree.CHOICE_FILE).write_text("{", encoding="utf-8"),
                                            "qidi", "qidi", "choice_unreadable", True),
            "a QIDI firmware update pending": (lambda: (self.data / ".vo_firmware_update_pending.json").write_text("{}"),
                                               "valve_oil", "qidi", "firmware_update_pending", False),
            "an installer run holding QIDI's Klipper": (lambda: klipper_tree.hold(self.data),
                                                        "valve_oil", "qidi", "installer_hold", False),
            "no tree": (lambda: shutil.rmtree(self.tree), "valve_oil", "qidi", "not_installed", False),
            "a tree without its marker": (lambda: (self.tree / klipper_tree.MARKER).unlink(), "valve_oil", "qidi",
                                          "not_installed", False),
            "other firmware": (lambda: Path(self.paths["firmware_manifest"]).write_text(
                json.dumps({"SOC": {**SOC, "version": "01.01.07.02"}}), encoding="utf-8"), "valve_oil", "qidi",
                "firmware_changed", False),
            "no firmware manifest": (lambda: Path(self.paths["firmware_manifest"]).unlink(), "valve_oil", "qidi",
                                     "firmware_changed", False),
            "a QIDI module changed": (lambda: replace_same_size(self.qidi / "extras/box_stepper.so"), "valve_oil", "qidi",
                                      "qidi_modules_changed", False),
            "a QIDI module added": (lambda: (self.qidi / "extras/new.so").write_bytes(b"new"), "valve_oil", "qidi",
                                    "qidi_modules_changed", False),
            # As an earlier QIDI image left a compiled heater_feng beside heater_feng.py on some Max 4s: Valve Oil's
            # Klipper imports its own module of that name.
            "a compiled copy of a module the tree has its own of": (
                lambda: (self.qidi / "extras/heaters.cpython-39-aarch64-linux-gnu.so").write_bytes(b"heaters"),
                "valve_oil", "valve_oil", "selected", True),
            "a tree file changed": (lambda: replace_same_size(self.tree / "klippy/klippy.py"), "valve_oil", "qidi",
                                    "tree_changed", False),
            "a copied QIDI module removed": (lambda: (self.tree / "klippy/extras/box_stepper.so").unlink(), "valve_oil",
                                             "qidi", "tree_changed", False),
            "a tree file touched, its content the same": (lambda: touch_later(self.tree / "klippy/klippy.py"),
                                                          "valve_oil", "valve_oil", "selected", True),
            # Klipper would try to rebuild the library, and the printers have no compiler.
            "a C helper source newer than the library": (lambda: touch_later(self.tree / "klippy/chelper/serialqueue.c"),
                                                         "valve_oil", "qidi", "tree_changed", False),
            "no drop-in": (lambda: Path(self.paths["dropin"]).unlink(), "valve_oil", "qidi", "launcher_not_installed", False),
            "an inactive drop-in": (lambda: Path(self.paths["dropin"]).write_text(klipper_tree.DROPIN_INACTIVE),
                                    "valve_oil", "qidi", "launcher_not_installed", False),
        }
        for name, (change, selected, would_run, code, available) in cases.items():
            with self.subTest(name):
                self.setUp()
                change()
                checked = self.check()
                self.assertEqual((checked["selected"], checked["would_run"], checked["code"], checked["available"]),
                                 (selected, would_run, code, available))
                self.assertEqual(checked["reason"], LAUNCHER.REASONS[code])
                self.assertEqual(checked["unavailable_reason"] is None, available)
                # --check starts and writes nothing.
                self.assertFalse((self.data / klipper_tree.STATUS_FILE).exists())
                started = self.start()
                self.assertEqual(self.status()["running"], would_run)
                self.assertEqual(self.status()["reason"], LAUNCHER.REASONS[code])
                if would_run == "qidi":
                    self.assertEqual(started, {"program": "/home/qidi/klippy-env/bin/python",
                                               "args": ["/home/qidi/klippy-env/bin/python", *QIDI_ARGS], "env": None,
                                               "cwd": self.paths["qidi_workdir"]})
                    self.assertIsNone(self.status()["launch_id"])

    def test_valve_oils_klipper_starts_from_its_tree_with_qidis_arguments(self):
        started = self.start()
        status = self.status()
        self.assertEqual(started["args"], ["/home/qidi/klippy-env/bin/python", str(self.tree / "klippy/klippy.py"),
                                           *QIDI_ARGS[1:]])
        self.assertEqual(started["cwd"], str(self.tree))
        self.assertEqual(started["env"][LAUNCHER.LAUNCH_ENV], status["launch_id"])
        self.assertEqual((status["selected"], status["running"], status["attempts"], status["firmware"], status["version"]),
                         ("valve_oil", "valve_oil", 1, FIRMWARE, "v0.14.0-valve-oil-test"))
        # A command that doesn't name QIDI's klippy.py exactly once isn't changed.
        started = self.start(argv=QIDI_ARGS[1:])
        self.assertEqual(started["args"], ["/home/qidi/klippy-env/bin/python", *QIDI_ARGS[1:]])
        self.assertEqual(self.status()["code"], "arguments_unrecognized")

    def test_a_tree_staged_with_its_bytecode_still_starts(self):
        # Install compiles the tree with Klipper's Python, so Klipper's first start on it reads bytecode instead of
        # compiling every module. The bytecode is beside the files the marker records and changes none of them.
        for python in (Path(sys.executable), self.root / "missing-python"):
            with self.subTest(python=python.name):
                manifest, tree_source = fake_klipper_tree(self.root, load_manifest(REPO_ROOT / "installer/package.yaml"),
                                                          FIRMWARE, unit=False)
                shutil.rmtree(self.tree)
                with tree_source:
                    tree = klipper_tree.plan(
                        source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE, package_version="test",
                        extra_modules=(), qidi_modules=manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE),
                    )
                    klipper_tree.stage(tree, self.tree, qidi_klippy=self.qidi, soc=SOC, python=python)
                    self.assertEqual(klipper_tree.state(self.tree, tree), klipper_tree.CURRENT)
                    modules = [path for path in self.tree.rglob("*.py")]
                    compiled = [Path(importlib.util.cache_from_source(str(path))).is_file() for path in modules]
                    self.assertTrue(modules)
                    # A Python that can't run leaves the tree as it would be without the bytecode.
                    self.assertEqual(compiled, [python.exists()] * len(modules))
                    self.assertEqual(self.start()["args"][1], str(self.tree / "klippy/klippy.py"))
                    self.assertEqual(self.status()["running"], "valve_oil")

    def test_three_starts_without_ready_fall_back_until_chosen_again(self):
        for attempt in (1, 2, 3):
            self.start()
            self.assertEqual((self.status()["running"], self.status()["attempts"]), ("valve_oil", attempt))
        for _ in range(2):
            started = self.start()
            self.assertEqual(started["args"][1], QIDI_ARGS[0])
            self.assertEqual((self.status()["running"], self.status()["code"]), ("qidi", "not_ready"))
            self.assertEqual(self.check()["available"], True)
        # Choosing Valve Oil's Klipper again counts afresh; a start Klipper acknowledged doesn't count.
        os.utime(self.data / klipper_tree.CHOICE_FILE, ns=(1, 1))
        for _ in range(4):
            self.start()
            self.assertEqual((self.status()["running"], self.status()["attempts"]), ("valve_oil", 1))
            (self.data / klipper_tree.READY_FILE).write_text(json.dumps({"launch_id": self.status()["launch_id"]}))

    def test_any_error_starts_qidis_command_unchanged(self):
        expected = ["/home/qidi/klippy-env/bin/python", *QIDI_ARGS]
        # The launcher's own checks fail.
        started = self.start(paths={"tree_root": None})
        self.assertEqual((started["args"], started["env"], self.status()["code"]), (expected, None, "error"))
        # Valve Oil's Klipper can't be executed.

        def execve(program, args, env):
            raise OSError("exec format error")

        started = self.start(execve=execve)
        self.assertEqual((started["args"], started["env"], self.status()["code"]), (expected, None, "error"))
        # The status can't be written: Valve Oil's Klipper starts anyway.
        (self.data / klipper_tree.STATUS_FILE).unlink()
        (self.data / klipper_tree.STATUS_FILE).mkdir()
        started = self.start()
        self.assertEqual(started["args"][1], str(self.tree / "klippy/klippy.py"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            LAUNCHER.main(["--check"], paths={**self.paths, "tree_root": None})
        self.assertEqual(json.loads(out.getvalue())["would_run"], "qidi")


if __name__ == "__main__":
    unittest.main()


class InstallHoldTests(unittest.TestCase):
    """An install needs a ready Klipper; when Valve Oil's isn't, QIDI's runs for the install and Valve Oil's after."""

    def run_hold(self, running, states):
        from installer.runtime import runner
        data = temp_path("vo-klipper-hold-")
        (data / klipper_tree.STATUS_FILE).write_text(json.dumps({"running": running}), encoding="utf-8")
        paths = types.SimpleNamespace(printer_data_root=data, moonraker_url="http://moonraker")
        infos = iter(states)
        posts = []

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def urlopen(request, timeout=None):
            if isinstance(request, str):
                pid, state = next(infos)
                return Response(json.dumps({"result": {"process_id": pid, "state": state}}).encode())
            posts.append(request.full_url.split("moonraker", 1)[1])
            return Response(b"{}")

        lines = []
        held = runner._hold_valve_oil_klipper(paths=paths, reporter=types.SimpleNamespace(line=lines.append),
                                              urlopen=urlopen, sleep=lambda _s: None, attempts=5)
        return held, posts, data

    def test_a_halted_valve_oil_klipper_is_held_for_the_install(self):
        # The Smart 5's mainboard stays shut down across the service restart, so a firmware restart follows.
        held, posts, data = self.run_hold("valve_oil", [(10, "shutdown"), (10, "shutdown"), (11, "error"),
                                                         (11, "startup"), (11, "ready")])
        self.assertTrue(held)
        self.assertTrue((data / klipper_tree.HOLD_FILE).exists())
        self.assertEqual(posts, ["/machine/services/restart", "/printer/firmware_restart"])
        self.assertTrue(klipper_tree.release_hold(data))
        self.assertFalse((data / klipper_tree.HOLD_FILE).exists())

    def test_nothing_is_held_when_klipper_is_ready_or_qidis_runs(self):
        for running, states in (("valve_oil", [(10, "ready")]), ("qidi", [(10, "shutdown")])):
            with self.subTest(running=running):
                held, posts, data = self.run_hold(running, states)
                self.assertFalse(held)
                self.assertEqual(posts, [])
                self.assertFalse((data / klipper_tree.HOLD_FILE).exists())


class PackageTreeTests(unittest.TestCase):
    def test_the_prepared_c_declarations_are_the_trees_own(self):
        # chelper loads _chelper_cdef.py in place of parsing its declarations at every start, and only while it was
        # made from them; scripts/build_klipper_chelper.py makes it again after they change.
        chelper = klipper_tree.TREE_SOURCE / "klippy/chelper"
        source = load_source("vo_chelper_under_test", chelper / "__init__.py")
        prepared = (chelper / "_chelper_cdef.py").read_text(encoding="utf-8")
        self.assertIn(f"\nDEFS_SHA256 = {source.defs_sha256()!r}\n", prepared)
        try:
            import cffi
        except ImportError:
            return
        ffi = cffi.FFI()
        for declarations in source.defs_all:
            ffi.cdef(declarations)
        ffi.set_source("_chelper_cdef", None)
        generated = temp_path("vo-chelper-cdef-") / "_chelper_cdef.py"
        ffi.emit_python_code(str(generated))
        self.assertIn(generated.read_text(encoding="utf-8"), prepared)

    def test_the_package_tree_has_moonrakers_config_and_docs_folders(self):
        # Moonraker warns `Supplied path (/home/qidi/vo-klipper/config) for (config_examples) is invalid` without them.
        for name in klipper_tree.MOONRAKER_DIRS:
            with self.subTest(name=name):
                self.assertTrue((klipper_tree.TREE_SOURCE / name / "README.md").is_file())
                self.assertIn(f"{name}/README.md", klipper_tree.SUPPORT_FILES)

    def test_an_update_links_qidis_modules_only_where_the_replaced_tree_holds_their_bytes(self):
        """An update builds the new tree beside the one it replaces. QIDI's modules, about 50 MB, are linked from the
        replaced tree rather than written again, and only when both QIDI's file and the replaced tree's copy hold the
        pinned bytes; a copy that doesn't is never carried into the new tree. Either way the marker is the one a full
        copy writes, and the tree checks as current."""
        root = temp_path("vo-klipper-update-")
        manifest, tree_source = fake_klipper_tree(root, load_manifest(REPO_ROOT / "installer/package.yaml"), FIRMWARE,
                                                  unit=False)
        qidi = root / "home/qidi/klipper/klippy"
        pins = manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE)
        with tree_source:
            def staged(version, name, replacing=None):
                tree = klipper_tree.plan(source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE,
                                         package_version=version, extra_modules=(), qidi_modules=pins)
                target = root / name
                klipper_tree.stage(tree, target, qidi_klippy=qidi, soc=SOC, replacing=replacing)
                self.assertEqual(klipper_tree.state(target, tree), klipper_tree.CURRENT)
                return target, klipper_tree.read_marker(target)

            def without_times(marker):
                return {**marker, "files": {key: {**value, "mtime_ns": 0} for key, value in marker["files"].items()},
                        "package_version": None, "klipper_version": None}

            first, first_marker = staged("1", "first")
            second, second_marker = staged("2", "second", replacing=first)
            copied, copied_marker = staged("2", "copied")
            self.assertEqual(without_times(second_marker), without_times(copied_marker))
            for relative in pins:
                self.assertEqual((second / "klippy" / relative).stat().st_ino, (first / "klippy" / relative).stat().st_ino)
                self.assertNotEqual((copied / "klippy" / relative).stat().st_ino, (qidi / relative).stat().st_ino)
            # The replaced tree's copy changed on the disk, its size and marker as before: QIDI's file is copied.
            damaged = next(iter(pins))
            old = first / "klippy" / damaged
            data = bytearray(old.read_bytes())
            data[0] ^= 0xFF
            old.unlink()
            old.write_bytes(bytes(data))
            third, _ = staged("3", "third", replacing=first)
            self.assertNotEqual((third / "klippy" / damaged).stat().st_ino, old.stat().st_ino)
            self.assertEqual((third / "klippy" / damaged).read_bytes(), (qidi / damaged).read_bytes())
